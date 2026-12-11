"""Sync store with speech recognition engines."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from abstraction.wake_word_recognition_mixin import WakeTrigger
from matching import expand_phrases, match_recognition
from mic_buffer import MicBuffer
from microwakeword_engine import MicroWakeWordEngine
from openwakeword_engine import OpenWakeWordEngine
from vosk_engine import VoskEngine

from ubo_app.constants import DATA_PATH
from ubo_app.logger import logger
from ubo_app.store.main import store
from ubo_app.store.services.audio import AudioReportSampleEvent
from ubo_app.store.services.speech_recognition import (
    SpeechRecognitionIntent,
    SpeechRecognitionReportWakeWordDetectionAction,
    SpeechRecognitionStatus,
    WakeMode,
    WakeWordEngineConfig,
    WakeWordEngineName,
)
from ubo_app.utils.async_ import create_task

if TYPE_CHECKING:
    from collections.abc import Sequence

    from abstraction.speech_recognition_mixin import Recognition, SpeechRecognitionMixin
    from abstraction.wake_word_recognition_mixin import WakeWordRecognitionMixin
    from vosk import Model

    from ubo_app.utils.types import Subscriptions


_MIC_BUFFER_DURATION_SECONDS = 5.0
_MIC_BUFFER_OUTPUT_DIR = DATA_PATH / 'wake_phrase_recordings'

# Suppress *same-mode* detections briefly after one fires so a phrase that matches
# more than one concurrent engine (or repeats) only starts the assistant once.
# STOP_TALKING is exempt (see ``_handle_wake_detection``); the reducer's
# ``status IDLE`` guard is the secondary backstop.
_DETECTION_DEBOUNCE_SECONDS = 1.0




class EnginesManager:
    """Manager for speech recognition engines."""

    def __init__(self) -> None:
        """Initialize `EnginesManager`."""
        # Vosk only serves command/intent speech recognition, and only decodes
        # while a recognition is armed. OpenWakeWord and microWakeWord are the
        # wake engines; all enabled ones run concurrently over the same mic audio.
        # (Register Picovoice here.)
        self._vosk_engine = VoskEngine()
        self._openwakeword_engine = OpenWakeWordEngine()
        self._microwakeword_engine = MicroWakeWordEngine()
        self._wake_engines: dict[WakeWordEngineName, WakeWordRecognitionMixin] = {
            WakeWordEngineName.OPENWAKEWORD: self._openwakeword_engine,
            WakeWordEngineName.MICROWAKEWORD: self._microwakeword_engine,
        }
        self._speech_engine: SpeechRecognitionMixin = self._vosk_engine

        # Per-engine ``trigger id -> (value, mode)`` for the last synced config,
        # so a detection (which carries only the trigger id) resolves to its
        # phrase + mode without a store read in the hot path.
        self._trigger_index: dict[
            WakeWordEngineName,
            dict[str, tuple[str, WakeMode]],
        ] = {}
        self._enabled_engines: set[WakeWordEngineName] = set()
        self._speech_active = False
        # Last detection time *per mode* — debounce de-dupes the same wake (e.g.
        # a word matching both wake engines) without letting one mode's
        # detection suppress another's (notably a STOP_TALKING right after a wake).
        self._last_detection_time: dict[WakeMode, float] = {}

        self.mic_buffer = MicBuffer(
            duration_seconds=_MIC_BUFFER_DURATION_SECONDS,
            output_dir=_MIC_BUFFER_OUTPUT_DIR,
        )

        sync_wake_engines = store.autorun(
            lambda state: (
                state.speech_recognition.wake_engines,
                state.speech_recognition.enabled_wake_modes,
                # Re-sync when either on-disk model pool changes so an engine
                # whose model arrived after startup retries its (previously
                # skipped/failed) load.
                state.speech_recognition.openwakeword_models,
                state.speech_recognition.microwakeword_models,
            ),
        )(self._sync_wake_engines)

        sync_status = store.autorun(
            lambda state: (
                state.speech_recognition.status,
                state.speech_recognition.intents,
                state.speech_recognition.assistant_session_audio_source,
            ),
        )(self._sync_status)

        # ``create_task`` returns the ``call_soon_threadsafe`` scheduling handle,
        # not the long-lived ``asyncio.Task`` — so capture the real task via the
        # callback (mirroring ``BackgroundRunningMixin``) so ``_cleanup`` can
        # cancel the ``while True`` monitor loops on teardown.
        self._monitor_tasks: list[asyncio.Task] = []
        for engine_name in self._wake_engines:
            create_task(
                self._monitor_wake_engine(engine_name),
                callback=self._track_monitor_task,
                name=f'WakeWordMonitor:{engine_name.value}',
            )
        create_task(
            self._monitor_speech_recognitions(),
            callback=self._track_monitor_task,
            name='SpeechRecognitionMonitor',
        )

        self.subscriptions: Subscriptions = [
            store.subscribe_event(AudioReportSampleEvent, self._queue_chunk),
            sync_wake_engines.unsubscribe,
            sync_status.unsubscribe,
            self._cleanup,
        ]

    def vosk_model(self) -> Model | None:
        """Return Vosk's loaded Kaldi model, if any.

        Used by the end-phrase editor to validate words against the Vosk
        vocabulary. Returns None until the model is loaded.
        """
        return self._vosk_engine.current_model()

    async def _queue_chunk(self, event: AudioReportSampleEvent) -> None:
        """Queue audio chunk to the speech engine and all enabled wake engines.

        On-device wake-word/speech recognition only consumes the system mic;
        audio streamed from remote clients (browser, mobile) carries a non-empty
        ``audio_source`` and is ignored here.
        """
        if event.audio_source:
            return
        self.mic_buffer.add(event.timestamp, event.sample)
        if self._speech_active:
            await self._speech_engine.queue_audio_chunk(
                event.sample_speech_recognition,
            )
        for name in self._enabled_engines:
            await self._wake_engines[name].queue_audio_chunk(
                event.sample_speech_recognition,
            )

    async def _sync_wake_engines(
        self,
        data: tuple[
            tuple[WakeWordEngineConfig, ...],
            tuple[WakeMode, ...],
            tuple[str, ...],
            tuple[str, ...],
        ],
    ) -> None:
        """Push each enabled engine its active triggers; stop the rest.

        Engines and triggers are user-editable and arrive from state, so any edit
        re-pushes the active trigger set live and (dis)engages the engine. A trigger
        whose mode is switched off in ``enabled_wake_modes`` is dropped; STOP_TALKING
        (Silence) has no switch and always rides along.
        """
        configs, enabled_wake_modes, _openwakeword_models, _microwakeword_models = data
        enabled: set[WakeWordEngineName] = set()
        index: dict[WakeWordEngineName, dict[str, tuple[str, WakeMode]]] = {}
        for config in configs:
            engine = self._wake_engines.get(config.engine)
            if engine is None:
                # Unknown / not-yet-registered engine (e.g. future Picovoice).
                continue
            active = [
                trigger
                for trigger in config.triggers
                if trigger.mode == WakeMode.STOP_TALKING
                or trigger.mode in enabled_wake_modes
            ]
            if config.enabled and active:
                enabled.add(config.engine)
                engine.set_triggers(
                    [
                        WakeTrigger(
                            id=trigger.id,
                            value=trigger.value,
                            sensitivity=trigger.sensitivity,
                        )
                        for trigger in active
                    ],
                )
                index[config.engine] = {
                    trigger.id: (trigger.value, trigger.mode) for trigger in active
                }
            else:
                engine.set_triggers(None)
                index[config.engine] = {}
        self._enabled_engines = enabled
        self._trigger_index = index
        logger.debug(
            'Synced wake engines',
            extra={'enabled': [name.value for name in enabled]},
        )

    async def _sync_status(
        self,
        data: tuple[
            str,
            Sequence[SpeechRecognitionIntent],
            str,
        ],
    ) -> None:
        """Arm or disarm the Vosk grammar for the current listening status.

        ``ASSISTANT_WAITING`` is stage-1 matching riding alongside a quick-chat
        session, whose lifetime is the assistant's ``is_listening``.
        """
        status, intents, assistant_audio_source = data
        logger.debug(
            'Syncing speech recognition status',
            extra={
                'status': status,
                'intents': [intent.phrases for intent in intents],
                'assistant_audio_source': assistant_audio_source,
            },
        )

        is_remote_session = (
            status == SpeechRecognitionStatus.ASSISTANT_WAITING
            and bool(assistant_audio_source)
        )
        if status == SpeechRecognitionStatus.IDLE or is_remote_session:
            # A remote-mic session's audio is dropped by ``_queue_chunk``, so Vosk
            # can never hear it — leave the grammar disarmed rather than pretend.
            self._speech_active = False
            await self._speech_engine.deactivate_speech_recognition()
            return

        phrases = [
            phrase
            for intent in intents
            for phrase in expand_phrases(intent.phrases)
        ]
        if not phrases:
            # No local commands are configured — leave Vosk disarmed instead of
            # decoding every Short Chat chunk against ``["[unk]"]``.
            self._speech_active = False
            await self._speech_engine.deactivate_speech_recognition()
            return

        # ``activate_speech_recognition`` refuses to re-enter while a recognition
        # is ongoing, and this autorun re-fires on every intent edit.
        await self._speech_engine.deactivate_speech_recognition()
        self._speech_active = True
        await self._speech_engine.activate_speech_recognition(phrases=phrases)

    @store.with_state(
        lambda state: (
            state.speech_recognition.status,
            state.speech_recognition.intents,
        ),
    )
    def handle_speech_recognition(
        self,
        data: tuple[
            SpeechRecognitionStatus,
            Sequence[SpeechRecognitionIntent],
        ],
        recognition: Recognition,
    ) -> None:
        """Dispatch whatever the armed grammar just matched.

        The reducer runs a matched command and ends the quick-chat turn.
        """
        status, intents = data
        if status == SpeechRecognitionStatus.IDLE:
            return

        action = match_recognition(recognition.text, intents)
        if action is None:
            return

        logger.info(
            'Speech recognition matched',
            extra={
                'engine_name': recognition.engine_name,
                'text': recognition.text,
                'status': status,
                'action': type(action).__name__,
            },
        )
        store.dispatch(action)

    async def _monitor_wake_engine(self, engine_name: WakeWordEngineName) -> None:
        """Monitor one wake engine's detections and dispatch reports."""
        engine = self._wake_engines[engine_name]
        while True:
            async for trigger_id in engine.wake_word_recogntions():
                await self._handle_wake_detection(engine_name, trigger_id)
            await asyncio.sleep(0.1)

    async def _handle_wake_detection(
        self,
        engine_name: WakeWordEngineName,
        trigger_id: str,
    ) -> None:
        """Resolve a fired trigger, debounce, dump the buffer and report it."""
        entry = self._trigger_index.get(engine_name, {}).get(trigger_id)
        if entry is None:
            return
        value, mode = entry

        # STOP_TALKING must always get through (e.g. a "stop" right after a wake);
        # other modes debounce per-mode so a phrase matching two concurrent engines
        # only fires once without cross-mode suppression.
        if mode != WakeMode.STOP_TALKING:
            now = asyncio.get_event_loop().time()
            last = self._last_detection_time.get(mode, 0.0)
            if now - last < _DETECTION_DEBOUNCE_SECONDS:
                logger.debug(
                    'Debounced wake detection',
                    extra={
                        'engine_name': engine_name.value,
                        'trigger_id': trigger_id,
                    },
                )
                return
            self._last_detection_time[mode] = now

        # Persist the rolling mic buffer. Run the synchronous WAV write off the
        # loop so the dispatch isn't delayed.
        await asyncio.get_event_loop().run_in_executor(
            None,
            self.mic_buffer.dump,
            value,
        )
        store.dispatch(
            SpeechRecognitionReportWakeWordDetectionAction(
                engine_name=engine_name.value,
                trigger_id=trigger_id,
                phrase=value,
            ),
        )

    async def _monitor_speech_recognitions(self) -> None:
        """Monitor speech recognitions and handle them."""
        while True:
            async for recognition in self._speech_engine.speech_recognitions():
                self.handle_speech_recognition(recognition)
            await asyncio.sleep(0.1)

    def _track_monitor_task(self, task: asyncio.Task) -> None:
        """Store the real monitor ``Task`` so ``_cleanup`` can cancel it.

        ``create_task`` only exposes the long-lived task via this callback (its
        return value is the scheduling handle), so capture it here.
        """
        self._monitor_tasks.append(task)

    def _cleanup(self) -> None:
        """Cleanup function to stop all engines."""
        for task in self._monitor_tasks:
            task.cancel()
        for engine in (self._speech_engine, *self._wake_engines.values()):
            engine.stop()

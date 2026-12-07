"""Tests for ``EnginesManager`` wake-engine synchronization."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

from ubo_app.store.services.speech_recognition import (
    SpeechRecognitionStatus,
    WakeMode,
    WakeWordEngineConfig,
    WakeWordEngineName,
    WakeWordTrigger,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/090-speech-recognition'


async def test_sync_wake_engines_reacts_to_microwakeword_models_updates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Downloading or uploading a microWakeWord model must re-sync its engine."""
    monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
    module = importlib.reload(importlib.import_module('engines_manager'))

    captured_selectors: list[tuple[Callable[[Any], Any], Callable[[Any], Any]]] = []

    class _FakeStore:
        def autorun(
            self,
            selector: Callable[[Any], Any],
        ) -> Callable[[Callable[[Any], Any]], SimpleNamespace]:
            def _decorator(fn: Callable[[Any], Any]) -> SimpleNamespace:
                captured_selectors.append((selector, fn))
                return SimpleNamespace(unsubscribe=lambda: None)

            return _decorator

        def subscribe_event(self, *_args: object, **_kwargs: object) -> object:
            return lambda: None

    fake_vosk = MagicMock()
    fake_oww = MagicMock()
    fake_micro = MagicMock()
    monkeypatch.setattr(module, 'store', _FakeStore())
    monkeypatch.setattr(module, 'VoskEngine', lambda: fake_vosk)
    monkeypatch.setattr(module, 'OpenWakeWordEngine', lambda: fake_oww)
    monkeypatch.setattr(module, 'MicroWakeWordEngine', lambda: fake_micro)
    monkeypatch.setattr(module, 'create_task', lambda coro, **_kwargs: coro.close())

    module.EnginesManager()

    selector, handler = captured_selectors[0]
    trig = WakeWordTrigger(
        id='t1',
        label='Hey Jarvis',
        mode=WakeMode.QUICK_CHAT,
        value='hey_jarvis',
    )
    configs = (
        WakeWordEngineConfig(
            engine=WakeWordEngineName.MICROWAKEWORD,
            enabled=True,
            triggers=(trig,),
        ),
    )
    modes = (WakeMode.QUICK_CHAT,)
    base_sr = SimpleNamespace(
        wake_engines=configs,
        enabled_wake_modes=modes,
        openwakeword_models=(),
        microwakeword_models=(),
        status=SpeechRecognitionStatus.IDLE,
        intents=(),
        assistant_session_audio_source='',
    )
    before = selector(SimpleNamespace(speech_recognition=base_sr))
    after_sr = SimpleNamespace(
        **{**vars(base_sr), 'microwakeword_models': ('hey_jarvis',)},
    )
    after = selector(SimpleNamespace(speech_recognition=after_sr))

    # The autorun selector must produce a distinct value when
    # ``microwakeword_models`` changes so python-redux re-runs
    # ``_sync_wake_engines``.
    assert after != before
    await handler(after)
    fake_micro.set_triggers.assert_called_once()


async def test_empty_intents_leave_vosk_disarmed_and_idle_chunks_skip_vosk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty local-command list must not arm Vosk, and idle audio skips Vosk."""
    from unittest.mock import AsyncMock

    monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
    module = importlib.reload(importlib.import_module('engines_manager'))

    class _FakeStore:
        def autorun(
            self,
            _selector: Callable[[Any], Any],
        ) -> Callable[[Callable[[Any], Any]], SimpleNamespace]:
            def _decorator(_fn: Callable[[Any], Any]) -> SimpleNamespace:
                return SimpleNamespace(unsubscribe=lambda: None)

            return _decorator

        def subscribe_event(self, *_args: object, **_kwargs: object) -> object:
            return lambda: None

    fake_vosk = MagicMock()
    fake_vosk.activate_speech_recognition = AsyncMock()
    fake_vosk.deactivate_speech_recognition = AsyncMock()
    fake_vosk.queue_audio_chunk = AsyncMock()
    fake_oww = MagicMock()
    fake_oww.queue_audio_chunk = AsyncMock()
    fake_micro = MagicMock()
    fake_micro.queue_audio_chunk = AsyncMock()

    monkeypatch.setattr(module, 'store', _FakeStore())
    monkeypatch.setattr(module, 'VoskEngine', lambda: fake_vosk)
    monkeypatch.setattr(module, 'OpenWakeWordEngine', lambda: fake_oww)
    monkeypatch.setattr(module, 'MicroWakeWordEngine', lambda: fake_micro)
    monkeypatch.setattr(module, 'create_task', lambda coro, **_kwargs: coro.close())

    manager = module.EnginesManager()

    # Empty intents during ASSISTANT_WAITING must disarm, not arm with [].
    await manager._sync_status(  # noqa: SLF001
        (SpeechRecognitionStatus.ASSISTANT_WAITING, (), ''),
    )
    fake_vosk.deactivate_speech_recognition.assert_awaited_once()
    fake_vosk.activate_speech_recognition.assert_not_awaited()

    # Audio chunk while speech engine is inactive must not wake Vosk.
    event = SimpleNamespace(
        audio_source='',
        timestamp=1.0,
        sample=SimpleNamespace(data=b'\x00' * 32, channels=1, rate=16_000, width=2),
        sample_speech_recognition=b'\x00' * 32,
    )
    await manager._queue_chunk(event)  # noqa: SLF001
    fake_vosk.queue_audio_chunk.assert_not_awaited()

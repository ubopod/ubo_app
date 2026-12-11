# ruff: noqa: D100, D103
from __future__ import annotations

import asyncio
import functools
import math
import threading
import wave
from pathlib import Path
from typing import TYPE_CHECKING, ParamSpec

from audio_manager import AudioManager
from output_manager import apply_output_with_retry, watch_lineout_jack
from output_menu import register_output_menu

from ubo_app.colors import DANGER_COLOR, SUCCESS_COLOR, WARNING_COLOR
from ubo_app.store.core.view_registry import (
    register_home_view_data_provider,
    register_home_view_dependency,
    register_status_bar_dependency,
)
from ubo_app.store.main import store
from ubo_app.store.services.audio import (
    AudioDevice,
    AudioInstallDriverEvent,
    AudioOutput,
    AudioPlayAudioSampleAction,
    AudioPlayAudioSampleEvent,
    AudioPlayAudioSequenceEvent,
    AudioPlayChimeAction,
    AudioPlayChimeEvent,
    AudioReportLineoutJackAction,
    AudioSample,
    AudioSetMuteStatusAction,
    AudioStopPlaybackEvent,
)
from ubo_app.store.services.notifications import (
    Chime,
    Notification,
    NotificationDisplayType,
    NotificationsAddAction,
)
from ubo_app.utils.async_ import ToThreadOptions, create_task, to_thread
from ubo_app.utils.error_handlers import loop_exception_handler
from ubo_app.utils.persistent_store import (
    read_from_persistent_store,
    register_persistent_store,
)
from ubo_app.utils.server import send_command

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from ubo_app.utils.types import Subscriptions

Args = ParamSpec('Args')


def _run_async_in_thread(
    async_func: Callable[Args, Coroutine],
    *args: Args.args,
    **kwargs: Args.kwargs,
) -> None:
    loop = asyncio.new_event_loop()
    loop.set_exception_handler(
        functools.partial(loop_exception_handler, owner=threading.current_thread()),
    )
    result = loop.run_until_complete(async_func(*args, **kwargs))
    loop.close()
    return result


async def _install_driver() -> None:
    store.dispatch(
        NotificationsAddAction(
            notification=Notification(
                id='audio_install_driver',
                title='Audio',
                content='Installing driver ...',
                display_type=NotificationDisplayType.STICKY,
                color=WARNING_COLOR,
                icon='󱀞',
                show_dismiss_action=False,
                progress=math.nan,
            ),
        ),
    )
    result = await send_command(
        'audio',
        'install',
        has_output=True,
    )
    if result == 'installed':
        store.dispatch(
            NotificationsAddAction(
                notification=Notification(
                    id='audio_install_driver',
                    title='Audio Driver',
                    content='Installed successfully.\nPlease restart the device.',
                    display_type=NotificationDisplayType.FLASH,
                    color=SUCCESS_COLOR,
                    icon='󰄬',
                    chime=Chime.DONE,
                ),
            ),
        )
    else:
        store.dispatch(
            NotificationsAddAction(
                notification=Notification(
                    id='audio_install_driver',
                    title='Audio Driver',
                    content='Failed to install',
                    display_type=NotificationDisplayType.STICKY,
                    color=DANGER_COLOR,
                    icon='󰜺',
                    chime=Chime.FAILURE,
                ),
            ),
        )


def _init_output_routing() -> Subscriptions:
    """Wire up playback-output selection, the lineout jack, and the menu.

    Routing goes entirely through PipeWire, so this needs nothing from the
    ``AudioManager`` — in particular it does not have to wait for the ALSA card
    index, and can be wired up before the card is found.
    """
    persistent_subscriptions = [
        register_persistent_store(
            'audio_state:selected_output',
            lambda state: state.audio.selected_output,
        ),
        register_persistent_store(
            'audio_state:output_volumes',
            lambda state: state.audio.output_volumes,
        ),
        register_persistent_store(
            'audio_state:is_lineout_auto_switch_enabled',
            lambda state: state.audio.is_lineout_auto_switch_enabled,
        ),
    ]

    def no_pending_retry() -> None:
        pass

    cancel_pending_retry: Callable[[], None] = no_pending_retry

    @store.autorun(lambda state: state.audio.selected_output)
    def apply_selected_output(output: AudioOutput) -> None:
        # Fires once at registration too, which re-asserts the persisted choice
        # over whatever port PipeWire restored on its own at boot.
        nonlocal cancel_pending_retry
        cancel_pending_retry()
        cancel_pending_retry = apply_output_with_retry(output)

    stop_watching_lineout_jack = watch_lineout_jack(
        lambda is_inserted: store.dispatch(
            AudioReportLineoutJackAction(is_inserted=is_inserted),
        ),
    )

    return [
        *persistent_subscriptions,
        apply_selected_output.unsubscribe,
        lambda: cancel_pending_retry(),
        stop_watching_lineout_jack,
        register_output_menu(),
    ]


def init_service() -> Subscriptions:
    audio_manager = AudioManager()

    async def _play_ready_chime() -> None:
        await audio_manager.initialized.wait()
        store.dispatch(AudioPlayChimeAction(name='ready'))

    create_task(_play_ready_chime())

    # Register view dependencies for home view and status bar
    unregister_volume = register_home_view_dependency(
        'audio:volume',
        lambda s: s.audio.playback_volume,
    )
    unregister_recording = register_status_bar_dependency(
        'audio:recording',
        lambda s: s.audio.is_recording,
    )
    unregister_sound_level = register_status_bar_dependency(
        'audio:notification_sound_level',
        lambda s: s.audio.notification_sound_level,
    )
    unregister_selected_output = register_status_bar_dependency(
        'audio:selected_output',
        lambda s: s.audio.selected_output,
    )

    # Register home view data provider for decoupled view computation
    unregister_volume_data = register_home_view_data_provider(
        'audio:volume',
        lambda s: ('volume_level', s.audio.playback_volume),
    )

    # Restore persisted mic mute state on RPi; default to muted everywhere
    # for safety/privacy.
    from ubo_app.utils import IS_RPI

    store.dispatch(
        AudioSetMuteStatusAction(
            device=AudioDevice.INPUT,
            is_mute=read_from_persistent_store(
                'audio_state:is_capture_mute',
                default=True,
            )
            if IS_RPI
            else True,
        ),
    )

    @store.autorun(lambda state: state.audio.playback_volume)
    def set_playback_volume(volume: float) -> None:
        audio_manager.set_playback_volume(volume)

    @store.autorun(lambda state: state.audio.capture_volume)
    def set_capture_valume(volume: float) -> None:
        audio_manager.set_capture_volume(volume)

    @store.autorun(lambda state: state.audio.is_playback_mute)
    def set_playback_mute(is_mute: bool) -> None:  # noqa: FBT001
        audio_manager.set_playback_mute(mute=is_mute)

    _ = set_playback_volume, set_capture_valume, set_playback_mute

    def play_chime(event: AudioPlayChimeEvent) -> None:
        filename = Path(__file__).parent.joinpath(f'sounds/{event.name}.wav').as_posix()
        with wave.open(filename, 'rb') as wave_file:
            sample_rate = wave_file.getframerate()
            channels = wave_file.getnchannels()
            sample_width = wave_file.getsampwidth()
            audio_data = wave_file.readframes(wave_file.getnframes())

            store.dispatch(
                AudioPlayAudioSampleAction(
                    sample=AudioSample(
                        data=audio_data,
                        rate=sample_rate,
                        channels=channels,
                        width=sample_width,
                    ),
                ),
            )

    def play_audio(
        event: AudioPlayAudioSampleEvent | AudioPlayAudioSequenceEvent,
    ) -> None:
        if isinstance(event, AudioPlayAudioSequenceEvent):
            to_thread(
                _run_async_in_thread,
                ToThreadOptions(name='AudioManager.play_sequence'),
                audio_manager.play_sequence,
                event.sample,
                id=event.id,
                index=event.index,
                source=event.source,
            )
        else:
            to_thread(
                _run_async_in_thread,
                ToThreadOptions(name='AudioManager.play_sample'),
                audio_manager.play_sample,
                event.sample,
            )

    persistent_subscriptions = [
        register_persistent_store(
            'audio_state:playback_volume',
            lambda state: state.audio.playback_volume,
        ),
        register_persistent_store(
            'audio_state:is_playback_mute',
            lambda state: state.audio.is_playback_mute,
        ),
        register_persistent_store(
            'audio_state:capture_volume',
            lambda state: state.audio.capture_volume,
        ),
        register_persistent_store(
            'audio_state:is_capture_mute',
            lambda state: state.audio.is_capture_mute,
        ),
        register_persistent_store(
            'audio_state:notification_sound_level',
            lambda state: state.audio.notification_sound_level,
        ),
    ]

    output_subscriptions = _init_output_routing()

    def stop_playback(_: AudioStopPlaybackEvent) -> None:
        import simpleaudio

        simpleaudio.stop_all()
        # Also stop any active play_sequence streams by clearing their buffers
        with audio_manager.audio_buffers_lock:
            audio_manager.audio_buffers.clear()
            audio_manager.audio_heads.clear()

    return [
        audio_manager.close,
        *persistent_subscriptions,
        *output_subscriptions,
        store.subscribe_event(AudioInstallDriverEvent, _install_driver),
        store.subscribe_event(AudioPlayChimeEvent, play_chime),
        store.subscribe_event(AudioPlayAudioSampleEvent, play_audio),
        store.subscribe_event(AudioPlayAudioSequenceEvent, play_audio),
        store.subscribe_event(AudioStopPlaybackEvent, stop_playback),
        unregister_volume,
        unregister_recording,
        unregister_sound_level,
        unregister_selected_output,
        unregister_volume_data,
    ]

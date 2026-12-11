"""The notification sound level decides which chimes the audio reducer plays.

A chime carrying an ``importance`` comes from a notification (or the MQTT
``chime`` command) and is filtered by the level. A chime without one confirms
something the user just did — startup, power off, wake word — and always plays,
as does the volume-change chime, which never goes through the action at all.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from tests.service_loader import load_service_modules

if TYPE_CHECKING:
    from redux import BaseEvent

    from ubo_app.store.services.audio import AudioPlayChimeEvent, AudioState

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/000-audio'


def _load() -> SimpleNamespace:
    """Load the audio reducer alongside its store types.

    The store modules are imported, never reloaded: see
    ``test_audio_microphone_icon._load`` for why.
    """
    (reducer,) = load_service_modules(SERVICE_PATH, 'reducer')
    audio = importlib.import_module('ubo_app.store.services.audio')
    notifications = importlib.import_module('ubo_app.store.services.notifications')
    return SimpleNamespace(
        audio=audio,
        notifications=notifications,
        reducer=reducer.reducer,
    )


def _chime_events(result: object) -> list[AudioPlayChimeEvent]:
    """Return the chime events in a reducer result, matched by class name.

    A reducer that drops the chime returns the bare state, which has no events.
    """
    events = cast('list[BaseEvent]', getattr(result, 'events', None) or [])
    return [
        cast('AudioPlayChimeEvent', event)
        for event in events
        if type(event).__name__ == 'AudioPlayChimeEvent'
    ]


def _state(ns: SimpleNamespace, level: str) -> AudioState:
    return cast(
        'AudioState',
        ns.audio.AudioState(
            notification_sound_level=ns.audio.NotificationSoundLevel(level),
        ),
    )


@pytest.mark.parametrize(
    ('level', 'importance', 'plays'),
    [
        ('all', 'low', True),
        ('all', 'medium', True),
        ('all', 'high', True),
        ('all', 'critical', True),
        ('important', 'low', False),
        ('important', 'medium', False),
        ('important', 'high', True),
        ('important', 'critical', True),
        ('silent', 'low', False),
        ('silent', 'medium', False),
        ('silent', 'high', False),
        ('silent', 'critical', False),
    ],
)
def test_level_filters_chimes_by_importance(
    level: str,
    importance: str,
    *,
    plays: bool,
) -> None:
    """Each level lets through exactly the importances it promises."""
    ns = _load()

    result = ns.reducer(
        _state(ns, level),
        ns.audio.AudioPlayChimeAction(
            name='done',
            importance=ns.notifications.Importance(importance),
        ),
    )

    assert len(_chime_events(result)) == (1 if plays else 0)


@pytest.mark.parametrize('level', ['all', 'important', 'silent'])
def test_chime_without_importance_always_plays(level: str) -> None:
    """Startup, power-off and wake-word chimes are never filtered."""
    ns = _load()

    result = ns.reducer(_state(ns, level), ns.audio.AudioPlayChimeAction(name='ready'))

    assert [event.name for event in _chime_events(result)] == ['ready']


def test_volume_chime_plays_when_silent() -> None:
    """Changing the volume still sounds, so the user can judge the new level."""
    ns = _load()

    result = ns.reducer(
        _state(ns, 'silent'),
        ns.audio.AudioSetVolumeAction(
            volume=0.5,
            device=ns.audio.AudioDevice.OUTPUT,
        ),
    )

    assert len(_chime_events(result)) == 1


def test_set_level_updates_state() -> None:
    """The settings menu's action changes the stored level."""
    ns = _load()

    state = ns.reducer(
        _state(ns, 'all'),
        ns.audio.AudioSetNotificationSoundLevelAction(
            level=ns.audio.NotificationSoundLevel.SILENT,
        ),
    )

    assert state.notification_sound_level == ns.audio.NotificationSoundLevel.SILENT


def test_audio_menu_rebuilds_do_not_reregister_action_handlers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Menu builders should only dispatch menu updates; handlers register once."""
    from unittest.mock import MagicMock

    (output_menu,) = load_service_modules(SERVICE_PATH, 'output_menu')
    register_calls: list[str] = []
    monkeypatch.setattr(
        output_menu,
        'register_action',
        lambda action_id, *_args, **_kwargs: register_calls.append(action_id),
    )
    monkeypatch.setattr(output_menu, 'store', MagicMock())
    monkeypatch.setattr(output_menu, 'build_selection_menu', MagicMock())

    output_menu.build_output_menu((next(iter(output_menu.AudioOutput)), True))
    output_menu.build_notification_sounds_menu(
        output_menu.NotificationSoundLevel.ALL,
    )

    assert register_calls == []


def test_notification_sound_level_uses_default_factory_and_falls_back_on_invalid() -> (
    None
):
    """Persisted enum reads happen at instantiation and ignore unknown values."""
    from dataclasses import MISSING, fields

    from ubo_app.store.services.audio import (
        AudioState,
        NotificationSoundLevel,
        _parse_notification_sound_level,
    )

    level_field = next(
        f for f in fields(AudioState) if f.name == 'notification_sound_level'
    )
    assert level_field.default is MISSING
    assert level_field.default_factory is not MISSING
    assert _parse_notification_sound_level('bogus') == NotificationSoundLevel.ALL

"""Tests for where ``AudioManager.play_sequence`` starts playing a sequence.

Every chunk is handled on its own thread, so chunks can reach ``play_sequence``
out of order. The service lives in a hyphenated directory, so it is loaded by
file path, with the native audio libraries replaced by stand-ins.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from threading import Lock
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

AUDIO_MANAGER_PATH = (
    Path(__file__).parents[2] / 'ubo_app/services/000-audio/audio_manager.py'
)


@pytest.fixture
def audio(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Load the audio manager, recording what it plays and dispatches."""
    for name in ('alsaaudio', 'simpleaudio'):
        monkeypatch.setitem(sys.modules, name, MagicMock())

    spec = importlib.util.spec_from_file_location(
        'audio_manager_under_test',
        AUDIO_MANAGER_PATH,
    )
    assert spec is not None
    assert spec.loader is not None
    module: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    played: list[bytes] = []
    module.alsaaudio.PCM.return_value.write.side_effect = played.append
    store = MagicMock()
    monkeypatch.setattr(module, 'store', store)

    # Skip ``__init__``: it reads the EEPROM and looks for a sound card.
    manager = module.AudioManager.__new__(module.AudioManager)
    manager.pa = None
    manager.card_index = 0
    manager.playback_mute = False
    manager.playback_volume = 1.0
    manager.audio_buffers = {}
    manager.audio_heads = {}
    manager.audio_buffers_lock = Lock()

    async def send(index: int, *, is_end: bool = False) -> None:
        sample = (
            None
            if is_end
            else module.AudioSample(
                data=bytes([index, 0]),
                channels=1,
                rate=48_000,
                width=2,
            )
        )
        await manager.play_sequence(sample, id='sequence', index=index)

    return SimpleNamespace(
        module=module,
        manager=manager,
        store=store,
        send=send,
        played_indices=lambda: [data[0] for data in played],
    )


async def test_chunks_that_overtake_the_first_one_do_not_skip_it(
    audio: SimpleNamespace,
) -> None:
    """Chunk 2 arriving before 1 and 0 must not drop them."""
    await asyncio.gather(
        audio.send(2),
        audio.send(1),
        audio.send(0),
        audio.send(3),
        audio.send(4, is_end=True),
    )

    assert audio.played_indices() == [0, 1, 2, 3]


async def test_sequence_resumed_midway_plays_from_its_lowest_chunk(
    audio: SimpleNamespace,
) -> None:
    """After a stop, the rest of a sequence has no chunk 0 and must still play."""
    await asyncio.wait_for(
        asyncio.gather(
            audio.send(57),
            audio.send(56),
            audio.send(58, is_end=True),
        ),
        timeout=5,
    )

    assert audio.played_indices() == [56, 57]


async def test_sequence_that_starts_in_order_does_not_wait(
    audio: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The usual case, chunk 0 first, must not pay for the grace period."""
    monkeypatch.setattr(
        audio.module,
        'SEQUENCE_START_GRACE_SECONDS',
        60,
        raising=False,
    )

    await asyncio.wait_for(
        asyncio.gather(audio.send(0), audio.send(1), audio.send(2, is_end=True)),
        timeout=5,
    )

    assert audio.played_indices() == [0, 1]


async def test_stop_while_waiting_for_the_first_chunk_plays_nothing(
    audio: SimpleNamespace,
) -> None:
    """Stopping during the grace period must not bring the sequence back."""
    playback = asyncio.create_task(audio.send(5))
    await asyncio.sleep(0)
    with audio.manager.audio_buffers_lock:
        audio.manager.audio_buffers.clear()
        audio.manager.audio_heads.clear()
    await asyncio.wait_for(playback, timeout=5)

    assert audio.played_indices() == []
    assert audio.manager.audio_heads == {}
    audio.store.dispatch.assert_called_once()
    (action,) = audio.store.dispatch.call_args.args
    assert isinstance(action, audio.module.AudioPlaybackDoneAction)
    assert action.id == 'sequence'


async def test_end_sentinel_arriving_first_still_plays_following_chunks(
    audio: SimpleNamespace,
) -> None:
    """An end sentinel overtaking chunk 0 must not drop the sequence."""
    await audio.send(1, is_end=True)
    await asyncio.wait_for(audio.send(0), timeout=5)

    assert audio.played_indices() == [0]
    assert audio.manager.audio_buffers == {}
    assert audio.manager.audio_heads == {}
    audio.store.dispatch.assert_called_once()
    (action,) = audio.store.dispatch.call_args.args
    assert isinstance(action, audio.module.AudioPlaybackDoneAction)
    assert action.id == 'sequence'


async def test_stop_and_restart_with_same_id_during_grace_does_not_corrupt_new_sequence(
    audio: SimpleNamespace,
) -> None:
    """Stopping and restarting the same id during grace keeps the new run intact."""
    old_playback = asyncio.create_task(audio.send(5))
    await asyncio.sleep(0)

    with audio.manager.audio_buffers_lock:
        audio.manager.audio_buffers.clear()
        audio.manager.audio_heads.clear()

    # Start a brand-new sequence with the same id while old_playback is still
    # asleep in the grace loop.
    new_playback = asyncio.create_task(audio.send(0))
    await asyncio.sleep(0.02)
    await audio.send(1)
    await audio.send(2, is_end=True)

    await asyncio.wait_for(asyncio.gather(old_playback, new_playback), timeout=5)

    assert audio.played_indices() == [0, 1]
    assert audio.manager.audio_buffers == {}
    assert audio.manager.audio_heads == {}
    audio.store.dispatch.assert_called_once()
    (action,) = audio.store.dispatch.call_args.args
    assert isinstance(action, audio.module.AudioPlaybackDoneAction)
    assert action.id == 'sequence'

"""Tests for ``AudioManager``'s ALSA capture reader lifecycle and queue bounds."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

AUDIO_MANAGER_PATH = (
    Path(__file__).parents[2] / 'ubo_app/services/000-audio/audio_manager.py'
)


class _FakeALSAAudioError(Exception):
    """Stand-in exception class for ``alsaaudio.ALSAAudioError``."""


@pytest.fixture
def capture_env(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Load ``audio_manager`` with mocked native audio libraries."""
    fake_alsa = MagicMock()
    fake_alsa.ALSAAudioError = _FakeALSAAudioError
    monkeypatch.setitem(sys.modules, 'alsaaudio', fake_alsa)
    monkeypatch.setitem(sys.modules, 'simpleaudio', MagicMock())

    spec = importlib.util.spec_from_file_location(
        'audio_manager_capture_under_test',
        AUDIO_MANAGER_PATH,
    )
    assert spec is not None
    assert spec.loader is not None
    module: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    store = MagicMock()
    monkeypatch.setattr(module, 'store', store)
    monkeypatch.setattr(module, 'get_event_loop', asyncio.get_running_loop)

    manager = module.AudioManager.__new__(module.AudioManager)
    manager.pa = None
    manager.card_index = 0
    manager.audio_buffers = {}
    manager.audio_heads = {}
    manager.audio_buffers_lock = Lock()
    manager._is_closed = False  # noqa: SLF001
    manager._input_pcm = None  # noqa: SLF001
    manager._read_executor = None  # noqa: SLF001
    manager._capture_stop = Event()  # noqa: SLF001

    return SimpleNamespace(module=module, manager=manager, store=store)


async def test_close_unblocks_stream_mic_without_hanging(
    capture_env: SimpleNamespace,
) -> None:
    """Calling ``close()`` must wake ``stream_mic`` cleanly from ``chunks.get()``."""
    manager = capture_env.manager
    read_started = threading.Event()
    release_read = threading.Event()

    class _BlockingPCM:
        def read(self) -> tuple[int, bytes]:
            read_started.set()
            release_read.wait(timeout=5)
            return 0, b''

        def close(self) -> None:
            pass

    pcm = _BlockingPCM()
    executor = ThreadPoolExecutor(max_workers=1)
    manager._input_pcm = pcm  # noqa: SLF001
    manager._read_executor = executor  # noqa: SLF001
    reader = manager._alsa_capture_reader(pcm, executor)  # noqa: SLF001

    async def fake_init() -> object:
        return reader

    manager._initialize_input_reader = fake_init  # noqa: SLF001

    stream_task = asyncio.create_task(manager.stream_mic())
    assert await asyncio.to_thread(read_started.wait, 5)

    # Close on a worker thread (close() joins the read executor) while letting
    # the single in-flight read finish.
    release_read.set()
    await asyncio.to_thread(manager.close)

    await asyncio.wait_for(stream_task, timeout=5)


async def test_non_alsa_error_in_capture_propagates_instead_of_hanging(
    capture_env: SimpleNamespace,
) -> None:
    """An unexpected error from ``input_audio.read()`` must surface to the reader."""
    manager = capture_env.manager

    class _ExplodingPCM:
        def read(self) -> tuple[int, bytes]:
            msg = 'unexpected hardware failure'
            raise OSError(msg)

    executor = ThreadPoolExecutor(max_workers=1)
    try:
        reader = manager._alsa_capture_reader(_ExplodingPCM(), executor)  # noqa: SLF001
        with pytest.raises(OSError, match='unexpected hardware failure'):
            await asyncio.wait_for(reader(), timeout=5)
    finally:
        manager._capture_stop.set()  # noqa: SLF001
        executor.shutdown(wait=True)


async def test_capture_queue_is_bounded_and_keeps_latest_chunks(
    capture_env: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stalled consumer must not grow the capture queue past its cap."""
    monkeypatch.setattr(capture_env.module, 'CAPTURE_QUEUE_MAX_CHUNKS', 3)
    manager = capture_env.manager
    produced = threading.Event()
    total_chunks = 10

    class _BurstPCM:
        def __init__(self) -> None:
            self.index = 0

        def read(self) -> tuple[int, bytes]:
            if self.index < total_chunks:
                idx = self.index
                self.index += 1
                if self.index == total_chunks:
                    produced.set()
                return 1, bytes([idx])
            manager._capture_stop.wait(timeout=5)  # noqa: SLF001
            return 0, b''

    executor = ThreadPoolExecutor(max_workers=1)
    try:
        reader = manager._alsa_capture_reader(_BurstPCM(), executor)  # noqa: SLF001
        assert await asyncio.to_thread(produced.wait, 5)
        # Let call_soon_threadsafe callbacks flush on the event loop.
        await asyncio.sleep(0.05)

        received = [
            (await asyncio.wait_for(reader(), timeout=5))[1][0] for _ in range(3)
        ]
        assert received == [7, 8, 9]
    finally:
        manager._capture_stop.set()  # noqa: SLF001
        executor.shutdown(wait=True)


async def test_cancelling_stream_mic_signals_capture_stop(
    capture_env: SimpleNamespace,
) -> None:
    """Cancelling ``stream_mic`` must stop the background capture thread."""
    manager = capture_env.manager
    read_started = threading.Event()

    class _SlowPCM:
        def read(self) -> tuple[int, bytes]:
            read_started.set()
            manager._capture_stop.wait(timeout=5)  # noqa: SLF001
            return 0, b''

    executor = ThreadPoolExecutor(max_workers=1)
    try:
        reader = manager._alsa_capture_reader(_SlowPCM(), executor)  # noqa: SLF001

        async def fake_init() -> object:
            return reader

        manager._initialize_input_reader = fake_init  # noqa: SLF001

        stream_task = asyncio.create_task(manager.stream_mic())
        assert await asyncio.to_thread(read_started.wait, 5)
        await asyncio.sleep(0)

        stream_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(stream_task, timeout=5)
        assert manager._capture_stop.is_set()  # noqa: SLF001
    finally:
        manager._capture_stop.set()  # noqa: SLF001
        executor.shutdown(wait=True)


async def test_overrun_logs_actual_capture_thread_read_gap(
    capture_env: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``since_last_read_ms`` must reflect ALSA read timing, not queue drain."""
    import time

    manager = capture_env.manager
    warnings: list[dict[str, object]] = []
    monkeypatch.setattr(
        capture_env.module.logger,
        'warning',
        lambda _msg, *, extra=None: warnings.append(extra or {}),
    )
    done = threading.Event()

    class _OverrunPCM:
        def __init__(self) -> None:
            self.step = 0

        def read(self) -> tuple[int, bytes]:
            self.step += 1
            if self.step == 1:
                return 1, b'\x01'
            if self.step == 2:
                time.sleep(0.12)
                return -32, b''
            done.set()
            manager._capture_stop.wait(timeout=5)  # noqa: SLF001
            return 0, b''

    executor = ThreadPoolExecutor(max_workers=1)
    try:
        reader = manager._alsa_capture_reader(_OverrunPCM(), executor)  # noqa: SLF001
        assert await asyncio.to_thread(done.wait, 5)
        length, data, _channels = await asyncio.wait_for(reader(), timeout=5)
        assert (length, data) == (1, b'\x01')
    finally:
        manager._capture_stop.set()  # noqa: SLF001
        executor.shutdown(wait=True)

    assert len(warnings) == 1
    assert warnings[0]['error_code'] == -32
    assert isinstance(warnings[0]['since_last_read_ms'], int)
    assert warnings[0]['since_last_read_ms'] >= 100

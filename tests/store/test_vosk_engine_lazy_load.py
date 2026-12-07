"""Lazy-load and arming tests for the core Vosk speech-recognition engine.

On first-time setup the Vosk model is downloaded *after* the engine has already
started (its loop runs from boot). The engine must not require the model at loop
start — an eager
``Model(...)`` load crashes the background task and nothing reliably restarts it
once the download finishes, leaving recognition dead until an app restart.
Instead ``_run`` reconciles before each chunk and builds the recognizer the
moment the model lands on disk.

The loop never stops, but it only decodes audio while a recognition is armed:
the model stays loaded between windows, the recognizer doesn't.

Loads ``vosk_engine.py`` via ``importlib`` (like ``test_mic_buffer.py``) and
drives ``VoskEngine._reconcile`` against a minimal stand-in ``self`` — it only
touches ``grammar_lock``, ``ongoing_recognition`` and ``_phrases`` — so the test
needs neither real Vosk nor a fully constructed engine.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from ubo_app.utils.async_evicting_queue import AsyncEvictingQueue

if TYPE_CHECKING:
    from types import ModuleType

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/090-speech-recognition'


def _load_vosk_engine(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Load ``vosk_engine.py`` in isolation, returning the module object."""
    monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
    spec = importlib.util.spec_from_file_location(
        'vosk_engine_test_module',
        SERVICE_PATH / 'vosk_engine.py',
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _install_fake_vosk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the real ``vosk`` module so model loads return cheap sentinels."""
    fake = types.ModuleType('vosk')
    fake.Model = lambda **_kwargs: SimpleNamespace(kind='model')  # pyright: ignore[reportAttributeAccessIssue]
    fake.KaldiRecognizer = lambda *_args: SimpleNamespace(kind='recognizer')  # pyright: ignore[reportAttributeAccessIssue]
    monkeypatch.setitem(sys.modules, 'vosk', fake)


async def test_reconcile_waits_then_self_heals_when_model_appears(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """No recognizer while the model is missing; built once it's downloaded."""
    module = _load_vosk_engine(monkeypatch)
    _install_fake_vosk(monkeypatch)
    monkeypatch.setattr(module, '_read_selected_model', lambda: 'm1')
    monkeypatch.setattr(module, 'model_path_for', lambda model_id: tmp_path / model_id)

    engine = SimpleNamespace(
        grammar_lock=asyncio.Lock(),
        ongoing_recognition=SimpleNamespace(),
        _phrases=('okay ubo', '[unk]'),
    )
    state = module._RecognizerState(  # noqa: SLF001
        model=None,
        recognizer=None,
        loaded_model_id=None,
        recognition=None,
        retry_at=0.0,
    )

    # Model not downloaded yet: engine stays unloaded, no crash, and
    # ``loaded_model_id`` does NOT advance so the model keeps being retried.
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is None
    assert state.loaded_model_id is None

    # Download lands on disk: the next reconcile builds the recognizer with no
    # app restart — the core of the fix. Reset ``retry_at`` to bypass the
    # back-off throttle (a wall-clock second would otherwise have to elapse).
    (tmp_path / 'm1').mkdir()
    state = state._replace(retry_at=0.0)
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is not None
    assert state.model is not None
    assert state.loaded_model_id == 'm1'


async def test_reconcile_keeps_waiting_while_model_absent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Repeated reconciles with an absent model never build a recognizer."""
    module = _load_vosk_engine(monkeypatch)
    _install_fake_vosk(monkeypatch)
    monkeypatch.setattr(module, '_read_selected_model', lambda: 'absent')
    monkeypatch.setattr(module, 'model_path_for', lambda model_id: tmp_path / model_id)

    engine = SimpleNamespace(
        grammar_lock=asyncio.Lock(),
        ongoing_recognition=SimpleNamespace(),
        _phrases=('okay ubo', '[unk]'),
    )
    state = module._RecognizerState(None, None, None, None, 0.0)  # noqa: SLF001

    for _ in range(3):
        # Reset the back-off each iteration so every pass actually re-attempts
        # the load (instead of being throttled out).
        state = state._replace(retry_at=0.0)
        state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
        assert state.recognizer is None
        assert state.loaded_model_id is None


async def test_reconcile_retries_switched_model_without_abandoning_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Switching to a not-ready model keeps retrying it, not silently stuck.

    Regression guard for the bug where ``loaded_model_id`` advanced to a
    not-yet-ready model, so the previous recognizer lingered and the new model
    was never loaded once it finished downloading.
    """
    module = _load_vosk_engine(monkeypatch)
    _install_fake_vosk(monkeypatch)
    monkeypatch.setattr(module, 'model_path_for', lambda model_id: tmp_path / model_id)

    recognition = SimpleNamespace()
    engine = SimpleNamespace(
        grammar_lock=asyncio.Lock(),
        ongoing_recognition=recognition,
        _phrases=('okay ubo', '[unk]'),
    )

    # Start with model 'a' already loaded; the user then selects 'b' (absent).
    previous_recognizer = SimpleNamespace(kind='recognizer-a')
    state = module._RecognizerState(  # noqa: SLF001
        model=SimpleNamespace(kind='model-a'),
        recognizer=previous_recognizer,
        loaded_model_id='a',
        recognition=recognition,
        retry_at=0.0,
    )
    monkeypatch.setattr(module, '_read_selected_model', lambda: 'b')

    # 'b' isn't on disk yet: keep the working recognizer, do NOT advance
    # loaded_model_id (so 'b' keeps being retried).
    state = state._replace(retry_at=0.0)
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is previous_recognizer
    assert state.loaded_model_id == 'a'

    # 'b' finishes downloading: the retry loads it.
    (tmp_path / 'b').mkdir()
    state = state._replace(retry_at=0.0)
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is not previous_recognizer
    assert state.loaded_model_id == 'b'


async def test_reconcile_arms_on_the_loaded_model_while_another_is_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A selected-but-missing model must not stop a new window from arming.

    Covers both the failed load and the throttled passes that follow it.
    """
    module = _load_vosk_engine(monkeypatch)
    _install_fake_vosk(monkeypatch)
    monkeypatch.setattr(module, '_read_selected_model', lambda: 'b')
    monkeypatch.setattr(module, 'model_path_for', lambda model_id: tmp_path / model_id)

    engine = SimpleNamespace(
        grammar_lock=asyncio.Lock(),
        ongoing_recognition=SimpleNamespace(),
        _phrases=('okay ubo', '[unk]'),
    )
    model = SimpleNamespace(kind='model-a')
    state = module._RecognizerState(model, None, 'a', None, 0.0)  # noqa: SLF001

    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    first = state.recognizer
    assert first is not None
    assert state.model is model

    # Still inside the back-off interval.
    engine.ongoing_recognition = SimpleNamespace()
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is not None
    assert state.recognizer is not first
    assert state.loaded_model_id == 'a'


async def test_reconcile_keeps_the_model_but_no_recognizer_while_idle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Idle holds only the model; each window gets its own recognizer."""
    module = _load_vosk_engine(monkeypatch)
    _install_fake_vosk(monkeypatch)
    monkeypatch.setattr(module, '_read_selected_model', lambda: 'm1')

    engine = SimpleNamespace(
        grammar_lock=asyncio.Lock(),
        ongoing_recognition=None,
        _phrases=('okay ubo', '[unk]'),
    )
    model = SimpleNamespace(kind='model')
    state = module._RecognizerState(model, None, 'm1', None, 0.0)  # noqa: SLF001

    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is None
    assert state.model is model

    engine.ongoing_recognition = SimpleNamespace()
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    first = state.recognizer
    assert first is not None

    # The same window keeps its recognizer from one chunk to the next.
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is first

    # Re-armed between two chunks with identical phrases: the loop never saw the
    # disarm, but the previous window's partial text must not carry over.
    engine.ongoing_recognition = SimpleNamespace()
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is not None
    assert state.recognizer is not first

    engine.ongoing_recognition = None
    state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    assert state.recognizer is None
    assert state.model is model


async def test_rearming_back_to_back_keeps_the_loop_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deactivate-then-activate, as ``_sync_status`` does, never stops the loop.

    ``stop`` only requests cancellation, so a ``run`` right after it would see
    the dying task as still running and leave the engine dead while armed.
    """
    module = _load_vosk_engine(monkeypatch)
    engine = module.VoskEngine()
    started: list[str] = []
    stopped: list[str] = []
    monkeypatch.setattr(engine, 'run', lambda: started.append('run') or True)
    monkeypatch.setattr(
        module.VoskEngine,
        'stop',
        lambda _self: stopped.append('stop'),
    )

    await engine.deactivate_speech_recognition()
    await engine.activate_speech_recognition(phrases=['lights on'])
    first = engine.ongoing_recognition
    await engine.deactivate_speech_recognition()
    await engine.activate_speech_recognition(phrases=['lights on'])

    assert started
    assert stopped == []
    assert engine.ongoing_recognition is not first


class _FakeRecognizer:
    """Stands in for ``KaldiRecognizer``: raises like the real C binding does.

    ``vosk_recognizer_accept_waveform`` calls ``len(data)`` internally, so a
    non-bytes-like chunk raises ``TypeError: object of type 'int' has no
    len()`` — reproduced here without the real native dependency.
    """

    def __init__(self) -> None:
        self.seen: list[bytes] = []

    def AcceptWaveform(self, data: object) -> bool:  # noqa: N802
        if not isinstance(data, (bytes, bytearray)):
            msg = f"object of type '{type(data).__name__}' has no len()"
            raise TypeError(msg)
        self.seen.append(bytes(data))
        return False

    def PartialResult(self) -> str:  # noqa: N802
        return '{}'


async def test_run_survives_malformed_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-bytes-like chunk on the input queue must not kill ``_run``.

    Nothing restarts the loop until the next arm/disarm
    (``decide_running_state``), so a single malformed chunk would otherwise
    silently end the current listening window. Reproduces the crash
    from Sentry issue UBO-APP-RF (``TypeError: object of type 'int' has no
    len()`` from ``AcceptWaveform``).
    """
    module = _load_vosk_engine(monkeypatch)
    _install_fake_vosk(monkeypatch)

    fake_recognizer = _FakeRecognizer()
    voice: list[bytes] = []
    recognition = SimpleNamespace(append_voice=voice.append)
    state = module._RecognizerState(  # noqa: SLF001
        model=SimpleNamespace(kind='model'),
        recognizer=fake_recognizer,
        loaded_model_id='m1',
        recognition=recognition,
        retry_at=0.0,
    )

    async def _reconcile(_state: object) -> object:
        return state

    input_queue: AsyncEvictingQueue[object] = AsyncEvictingQueue(maxsize=5)
    await input_queue.put(5)
    await input_queue.put(b'ab')

    engine = SimpleNamespace(
        name='vosk',
        should_be_running=lambda: True,
        input_queue=input_queue,
        process_executor=None,
        ongoing_recognition=recognition,
        _reconcile=_reconcile,
    )

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(module.VoskEngine._run(engine), timeout=0.05)  # noqa: SLF001

    assert fake_recognizer.seen == [b'ab']
    assert voice == [b'ab']


async def test_run_only_decodes_while_armed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Idle audio never reaches Vosk, even with its model loaded."""
    module = _load_vosk_engine(monkeypatch)
    _install_fake_vosk(monkeypatch)
    monkeypatch.setattr(module, '_read_selected_model', lambda: 'm1')
    monkeypatch.setattr(
        module,
        '_load_model',
        lambda _model_id: SimpleNamespace(kind='model'),
    )
    recognizers: list[_FakeRecognizer] = []

    def _make_recognizer(*_args: object) -> _FakeRecognizer:
        recognizers.append(_FakeRecognizer())
        return recognizers[-1]

    monkeypatch.setattr(module, '_make_recognizer', _make_recognizer)

    engine = SimpleNamespace(
        name='vosk',
        should_be_running=lambda: True,
        input_queue=AsyncEvictingQueue(maxsize=5),
        process_executor=None,
        grammar_lock=asyncio.Lock(),
        ongoing_recognition=None,
        _phrases=('lights on', '[unk]'),
    )
    engine._reconcile = lambda state: module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    task = asyncio.create_task(module.VoskEngine._run(engine))  # noqa: SLF001

    async def _feed(chunk: bytes) -> None:
        await engine.input_queue.put(chunk)
        await asyncio.sleep(0.02)

    try:
        await _feed(b'idle')
        assert engine._loaded_model is not None  # noqa: SLF001
        assert recognizers == []

        engine.ongoing_recognition = SimpleNamespace(append_voice=lambda _data: None)
        await _feed(b'armed')
        engine.ongoing_recognition = None
        await _feed(b'idle again')
    finally:
        task.cancel()

    assert [recognizer.seen for recognizer in recognizers] == [[b'armed']]


async def test_run_drops_a_result_from_a_window_that_already_ended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A decode that outlives its window isn't reported to the next one."""
    module = _load_vosk_engine(monkeypatch)
    old_voice: list[bytes] = []
    new_voice: list[bytes] = []
    old = SimpleNamespace(append_voice=old_voice.append)
    new = SimpleNamespace(append_voice=new_voice.append)
    reported: list[str] = []

    async def _report(*, result: str) -> None:
        reported.append(result)

    class _SlowRecognizer:
        """Re-arms the engine while the chunk is still being decoded."""

        def AcceptWaveform(self, _data: bytes) -> bool:  # noqa: N802
            engine.ongoing_recognition = new
            return True

        def FinalResult(self) -> str:  # noqa: N802
            return '{"text": "lights on"}'

    state = module._RecognizerState(  # noqa: SLF001
        model=SimpleNamespace(kind='model'),
        recognizer=_SlowRecognizer(),
        loaded_model_id='m1',
        recognition=old,
        retry_at=0.0,
    )

    async def _reconcile(_state: object) -> object:
        return state

    input_queue: AsyncEvictingQueue[bytes] = AsyncEvictingQueue(maxsize=5)
    await input_queue.put(b'ab')
    engine = SimpleNamespace(
        name='vosk',
        should_be_running=lambda: True,
        input_queue=input_queue,
        process_executor=None,
        ongoing_recognition=old,
        report=_report,
        _reconcile=_reconcile,
    )

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(module.VoskEngine._run(engine), timeout=0.05)  # noqa: SLF001

    assert engine.ongoing_recognition is new
    assert reported == []
    assert old_voice == []
    assert new_voice == []


async def test_reconcile_loads_model_and_builds_recognizer_off_event_loop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Kaldi model load and grammar compilation must run off the event loop thread."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    module = _load_vosk_engine(monkeypatch)
    event_loop_thread = threading.get_ident()
    call_threads: dict[str, int] = {}

    def fake_load_model(_model_id: str) -> SimpleNamespace:
        call_threads['load_model'] = threading.get_ident()
        return SimpleNamespace(kind='model')

    def fake_make_recognizer(_model: object, _phrases: object) -> SimpleNamespace:
        call_threads['make_recognizer'] = threading.get_ident()
        return SimpleNamespace(kind='recognizer')

    monkeypatch.setattr(module, '_read_selected_model', lambda: 'm1')
    monkeypatch.setattr(module, 'model_path_for', lambda model_id: tmp_path / model_id)
    monkeypatch.setattr(module, '_load_model', fake_load_model)
    monkeypatch.setattr(module, '_make_recognizer', fake_make_recognizer)

    executor = ThreadPoolExecutor(max_workers=1)
    try:
        engine = SimpleNamespace(
            process_executor=executor,
            ongoing_recognition=SimpleNamespace(),
            _phrases=('lights on', '[unk]'),
        )
        state = module._RecognizerState(None, None, None, None, 0.0)  # noqa: SLF001
        state = await module.VoskEngine._reconcile(engine, state)  # noqa: SLF001
    finally:
        executor.shutdown(wait=True)

    assert state.model is not None
    assert state.recognizer is not None
    assert call_threads['load_model'] != event_loop_thread
    assert call_threads['make_recognizer'] != event_loop_thread

"""Filesystem-guard tests for ``microwakeword_engine``'s on-disk helpers.

``delete_model`` runs off-reducer on a ``model_id`` that can originate from a
remote gRPC action, so it must refuse anything but a real model pair living
directly in ``MODELS_DIR`` — in particular any path-traversal id.

``validate_model`` and ``staging_paths`` are covered together because they're
two halves of one invariant: ``from_config`` resolves a model's weights from
the manifest's ``model`` key relative to the *manifest's own directory*, so the
download has to stage the pair under its final names for validation to find
them.

The engine module is a namespace module under the service directory, so it's
loaded the same way ``test_openwakeword_model_files.py`` loads its counterpart.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

MANIFEST = {
    'type': 'micro',
    'wake_word': 'Hey Luna',
    'model': 'hey_luna.tflite',
    'micro': {'probability_cutoff': 0.63, 'sliding_window_size': 5},
}

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/090-speech-recognition'


def _load(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Any, Path]:
    """Load the engine module with ``MODELS_DIR`` pointed at a temp directory."""
    monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
    module = importlib.reload(importlib.import_module('microwakeword_engine'))
    models_dir = tmp_path / 'models'
    models_dir.mkdir()
    monkeypatch.setattr(module, 'MODELS_DIR', models_dir)
    return module, models_dir


def _write_pair(models_dir: Path, model_id: str) -> None:
    (models_dir / f'{model_id}.json').write_text('{}')
    (models_dir / f'{model_id}.tflite').write_bytes(b'x')


def test_delete_model_removes_both_halves(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A model is a ``.json`` + ``.tflite`` pair; both go."""
    module, models_dir = _load(monkeypatch, tmp_path)
    _write_pair(models_dir, 'hey_luna')

    module.delete_model('hey_luna')

    assert not (models_dir / 'hey_luna.json').exists()
    assert not (models_dir / 'hey_luna.tflite').exists()


def test_delete_model_refuses_path_traversal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An id with ``..`` can't escape MODELS_DIR."""
    module, _models_dir = _load(monkeypatch, tmp_path)
    victim = tmp_path / 'victim.json'
    victim.write_text('{}')

    module.delete_model('../victim')

    assert victim.exists()


def test_delete_model_refuses_absolute_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An absolute id is rejected before any filesystem operation."""
    module, _models_dir = _load(monkeypatch, tmp_path)
    victim = tmp_path / 'absolute.json'
    victim.write_text('{}')

    module.delete_model(str(tmp_path / 'absolute'))

    assert victim.exists()


def test_delete_model_refuses_empty_id(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An empty id would resolve to MODELS_DIR itself."""
    module, models_dir = _load(monkeypatch, tmp_path)
    _write_pair(models_dir, 'keep_me')

    module.delete_model('')

    assert (models_dir / 'keep_me.json').exists()


def test_scan_models_requires_both_halves(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A half-downloaded model is not listed — every listed id must be loadable."""
    module, models_dir = _load(monkeypatch, tmp_path)
    (models_dir / 'orphan.json').write_text('{}')
    (models_dir / 'weights_only.tflite').write_bytes(b'x')
    _write_pair(models_dir, 'complete')

    assert module.scan_models() == ['complete']


def test_scan_models_ignores_partial_downloads(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """In-flight ``.part`` files must not surface as available models."""
    module, models_dir = _load(monkeypatch, tmp_path)
    (models_dir / 'hey_luna.json.part').write_text('{}')
    (models_dir / 'hey_luna.tflite.part').write_bytes(b'x')

    assert module.scan_models() == []


def _stub_loader(module: ModuleType, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Replace ``_load_model`` with a faithful stand-in; return its call log.

    Mirrors what ``MicroWakeWord.from_config`` does with the filesystem — read
    the manifest, then open ``config_path.parent / config['model']`` — without
    needing ``pymicro_wakeword`` or real TFLite weights.
    """
    calls: list[Path] = []

    def _load(config_path: Path) -> SimpleNamespace:
        calls.append(config_path)
        config = json.loads(config_path.read_text())
        (config_path.parent / config['model']).read_bytes()
        return SimpleNamespace(close=lambda: None)

    monkeypatch.setattr(module, '_load_model', _load)
    return calls


def test_validate_model_accepts_a_staged_pair(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A download staged by ``staging_paths`` validates before it's installed."""
    module, _models_dir = _load(monkeypatch, tmp_path)
    calls = _stub_loader(module, monkeypatch)
    staging = module.staging_paths('hey_luna')
    staging.directory.mkdir(parents=True)
    staging.config.write_text(json.dumps(MANIFEST))
    staging.weights.write_bytes(b'weights')

    assert module.validate_model(staging.config) is True
    assert calls == [staging.config]


def test_staging_paths_are_hidden_from_scan_models(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An in-flight download must not surface as an available model."""
    module, _models_dir = _load(monkeypatch, tmp_path)
    staging = module.staging_paths('hey_luna')
    staging.directory.mkdir(parents=True)
    staging.config.write_text(json.dumps(MANIFEST))
    staging.weights.write_bytes(b'weights')

    assert module.scan_models() == []


def test_validate_model_rejects_a_manifest_beside_missing_weights(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Reject a manifest whose declared weights aren't beside it.

    The old ``.part``-suffixed layout: the weights are on disk, but not under
    the name the manifest declares. This must fail *before* reaching the
    loader, whose null-interpreter deref segfaults rather than raising.
    """
    module, models_dir = _load(monkeypatch, tmp_path)
    calls = _stub_loader(module, monkeypatch)
    config = models_dir / 'hey_luna.json.part'
    config.write_text(json.dumps(MANIFEST))
    (models_dir / 'hey_luna.tflite.part').write_bytes(b'weights')

    assert module.validate_model(config) is False
    assert calls == []


def test_validate_model_rejects_a_corrupt_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A truncated ``.json`` half can't be parsed for its weights reference."""
    module, models_dir = _load(monkeypatch, tmp_path)
    calls = _stub_loader(module, monkeypatch)
    config = models_dir / 'hey_luna.json'
    config.write_text('{"type": "micro"')

    assert module.validate_model(config) is False
    assert calls == []


def test_install_uploaded_model_installs_the_pair(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A valid upload lands as a ``<id>.json`` + ``<id>.tflite`` pair."""
    module, models_dir = _load(monkeypatch, tmp_path)
    _stub_loader(module, monkeypatch)

    result = module.install_uploaded_model(
        'my_word',
        manifest=json.dumps(MANIFEST).encode(),
        weights=b'weights',
    )

    assert result is True
    assert module.scan_models() == ['my_word']
    assert (models_dir / 'my_word.tflite').read_bytes() == b'weights'


def test_install_uploaded_model_rewrites_the_weights_reference(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The manifest's ``model`` key is normalized to the installed stem.

    An uploaded manifest names whatever file the training run produced. Since
    ``from_config`` resolves the weights from that key, leaving it alone would
    send the loader after a file that was never installed.
    """
    module, models_dir = _load(monkeypatch, tmp_path)
    calls = _stub_loader(module, monkeypatch)
    manifest = {**MANIFEST, 'model': 'something_else.tflite'}

    result = module.install_uploaded_model(
        'my_word',
        manifest=json.dumps(manifest).encode(),
        weights=b'weights',
    )

    assert result is True
    installed = json.loads((models_dir / 'my_word.json').read_text())
    assert installed['model'] == 'my_word.tflite'
    # The loader was reached, i.e. the rewrite happened before validation.
    assert len(calls) == 1


def test_install_uploaded_model_rejects_an_incomplete_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A manifest missing what ``from_config`` reads is refused up front."""
    module, models_dir = _load(monkeypatch, tmp_path)
    calls = _stub_loader(module, monkeypatch)
    manifest = {'type': 'micro', 'model': 'my_word.tflite'}  # no wake_word, no micro

    result = module.install_uploaded_model(
        'my_word',
        manifest=json.dumps(manifest).encode(),
        weights=b'weights',
    )

    assert result is False
    assert calls == []
    assert list(models_dir.iterdir()) == []


def test_install_uploaded_model_rejects_unparsable_manifest_bytes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An empty or truncated ``.json`` half never reaches the loader."""
    module, models_dir = _load(monkeypatch, tmp_path)
    calls = _stub_loader(module, monkeypatch)

    assert (
        module.install_uploaded_model('my_word', manifest=b'', weights=b'weights')
        is False
    )
    assert (
        module.install_uploaded_model(
            'my_word',
            manifest=b'{"type": "micro"',
            weights=b'weights',
        )
        is False
    )
    assert calls == []
    assert list(models_dir.iterdir()) == []


def test_install_uploaded_model_leaves_nothing_when_validation_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A model that parses but won't load leaves no staging dir and no pair."""
    module, models_dir = _load(monkeypatch, tmp_path)

    def _fail(_config_path: Path) -> SimpleNamespace:
        message = 'not a tflite model'
        raise ValueError(message)

    monkeypatch.setattr(module, '_load_model', _fail)

    result = module.install_uploaded_model(
        'my_word',
        manifest=json.dumps(MANIFEST).encode(),
        weights=b'not really weights',
    )

    assert result is False
    assert module.scan_models() == []
    assert list(models_dir.iterdir()) == []


def test_install_uploaded_model_promotes_weights_before_the_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The ``.tflite`` lands before the ``.json`` that points at it.

    ``set_triggers`` builds its reload signature from the manifest alone, so a
    manifest promoted first lets a concurrent sync load a model whose weights
    aren't installed yet — the case upstream segfaults on. Only an ordering
    assertion catches a well-meaning reorder.
    """
    module, _models_dir = _load(monkeypatch, tmp_path)
    _stub_loader(module, monkeypatch)
    promoted: list[str] = []
    original = Path.replace

    def _record(self: Path, target: Path) -> Path:
        promoted.append(Path(target).suffix)
        return original(self, target)

    monkeypatch.setattr(Path, 'replace', _record)

    module.install_uploaded_model(
        'my_word',
        manifest=json.dumps(MANIFEST).encode(),
        weights=b'weights',
    )

    assert promoted == ['.tflite', '.json']


def test_install_uploaded_model_refuses_a_traversal_id(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An id carrying a path can't write outside MODELS_DIR."""
    module, models_dir = _load(monkeypatch, tmp_path)
    _stub_loader(module, monkeypatch)

    result = module.install_uploaded_model(
        '../evil',
        manifest=json.dumps(MANIFEST).encode(),
        weights=b'weights',
    )

    assert result is False
    assert list(models_dir.parent.glob('evil.*')) == []


def test_probability_cutoff_for_reads_the_installed_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An uploaded model's tuned cutoff is recoverable for the sensitivity seed."""
    module, models_dir = _load(monkeypatch, tmp_path)
    (models_dir / 'my_word.json').write_text(json.dumps(MANIFEST))
    (models_dir / 'my_word.tflite').write_bytes(b'weights')

    assert module.probability_cutoff_for('my_word') == 0.63


def test_probability_cutoff_for_missing_or_malformed_model(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """No manifest, or one without a cutoff, yields ``None`` for the caller."""
    module, models_dir = _load(monkeypatch, tmp_path)
    (models_dir / 'no_cutoff.json').write_text(json.dumps({'type': 'micro'}))

    assert module.probability_cutoff_for('absent') is None
    assert module.probability_cutoff_for('no_cutoff') is None


def test_scan_models_on_missing_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Before the first download the directory doesn't exist yet."""
    module, _models_dir = _load(monkeypatch, tmp_path)
    monkeypatch.setattr(module, 'MODELS_DIR', tmp_path / 'nonexistent')

    assert module.scan_models() == []


# ---------- bundled default models ----------


def _default_triggers(module: Any) -> tuple[Any, ...]:  # noqa: ANN401
    return module.DEFAULT_MICROWAKEWORD_TRIGGERS


def test_default_models_are_installed_from_the_package_and_load(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The real bundled pairs install, load, and match the seeded sensitivities."""
    module, models_dir = _load(monkeypatch, tmp_path)
    triggers = _default_triggers(module)

    module.install_default_models(triggers)

    assert module.scan_models() == ['hey_jarvis', 'okay_nabu']
    for trigger in triggers:
        assert module.validate_model(models_dir / f'{trigger.value}.json')
        cutoff = module.probability_cutoff_for(trigger.value)
        assert trigger.sensitivity == 1 - cutoff
    # No staging directories left behind.
    assert all(path.is_file() for path in models_dir.iterdir())


def test_default_models_create_a_missing_models_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A fresh install has no models directory yet."""
    module, models_dir = _load(monkeypatch, tmp_path)
    models_dir.rmdir()

    module.install_default_models(_default_triggers(module))

    assert module.scan_models() == ['hey_jarvis', 'okay_nabu']


def test_default_models_are_promoted_weights_first(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A manifest must never be visible before its weights."""
    module, models_dir = _load(monkeypatch, tmp_path)
    promoted: list[str] = []
    original = Path.replace

    def _replace(self: Path, target: Path) -> Path:
        promoted.append(Path(target).name)
        return original(self, target)

    monkeypatch.setattr(Path, 'replace', _replace)

    module.install_default_models(_default_triggers(module)[:1])

    assert promoted == ['hey_jarvis.tflite', 'hey_jarvis.json']
    assert (models_dir / 'hey_jarvis.json').exists()


def test_default_models_do_not_overwrite_an_installed_model(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A model that's already there, e.g. from the catalog, is left alone."""
    module, models_dir = _load(monkeypatch, tmp_path)
    _write_pair(models_dir, 'okay_nabu')

    module.install_default_models(_default_triggers(module))

    assert (models_dir / 'okay_nabu.tflite').read_bytes() == b'x'
    assert 'hey_jarvis' in module.scan_models()


def test_default_models_are_only_installed_for_the_default_triggers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Neither a user's own trigger nor a deleted default brings a model back.

    A user's ``okay_nabu`` trigger was tuned for the catalog's build, so it must
    not be given the bundled one. Deleting a model drops its triggers, which is
    the empty case here.
    """
    module, _ = _load(monkeypatch, tmp_path)
    default = _default_triggers(module)[1]
    own = SimpleNamespace(id='user-trigger', value=default.value)

    module.install_default_models((own,))
    module.install_default_models(())

    assert module.scan_models() == []


def test_default_models_reject_spoofed_value_with_default_id(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Matching a default trigger id with an unexpected value must be ignored."""
    module, _ = _load(monkeypatch, tmp_path)
    default = _default_triggers(module)[0]
    spoofed = SimpleNamespace(id=default.id, value='../outside')

    module.install_default_models((spoofed,))

    assert module.scan_models() == []


def test_set_triggers_waits_for_in_flight_detect_before_closing_models(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """``set_triggers`` must not close a model while ``_detect`` is using it."""
    import threading
    import time

    module, _ = _load(monkeypatch, tmp_path)
    in_detect = threading.Event()
    allow_finish = threading.Event()
    closed_during_detect = False

    class _FakeModel:
        def __init__(self) -> None:
            self.closed = False
            self.in_streaming = False

        def process_streaming(self, _frame: object) -> bool:
            self.in_streaming = True
            in_detect.set()
            allow_finish.wait(timeout=5)
            self.in_streaming = False
            return True

        def reset(self) -> None:
            pass

        def close(self) -> None:
            nonlocal closed_during_detect
            if self.in_streaming:
                closed_during_detect = True
            self.closed = True

    class _FakeFeatures:
        def process_streaming(self, _chunk: bytes) -> list[bytes]:
            return [b'frame']

    model = _FakeModel()
    engine = module.MicroWakeWordEngine.__new__(module.MicroWakeWordEngine)
    engine._model_lock = threading.Lock()  # noqa: SLF001
    engine._features = _FakeFeatures()  # noqa: SLF001
    engine._models = {'hey_jarvis': model}  # noqa: SLF001
    engine._id_to_trigger = {'hey_jarvis': 't1'}  # noqa: SLF001
    engine._id_to_sensitivity = {'hey_jarvis': 0.5}  # noqa: SLF001
    engine._loaded_signature = ('hey_jarvis@0.5',)  # noqa: SLF001
    engine.triggers = ()
    engine.decide_running_state = lambda: None

    fired: list[str] = []

    def _run_detect() -> None:
        fired.extend(engine._detect(b'\x00' * 320))  # noqa: SLF001

    detect_thread = threading.Thread(target=_run_detect)
    detect_thread.start()
    assert in_detect.wait(timeout=5)

    reload_thread = threading.Thread(target=engine.set_triggers, args=((),))
    reload_thread.start()
    time.sleep(0.05)

    assert not model.closed
    assert reload_thread.is_alive()

    allow_finish.set()
    detect_thread.join(timeout=5)
    reload_thread.join(timeout=5)

    assert not closed_during_detect
    assert model.closed
    assert fired == ['t1']

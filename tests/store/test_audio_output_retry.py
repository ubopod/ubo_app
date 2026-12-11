"""Output routing is retried until PipeWire is there to take it.

At boot the app usually starts before the user's PipeWire session, so the
first attempt to route the persisted selection finds no server. Without a
retry the selection stayed unapplied for the whole run — or, on a boot where
PipeWire happened to win the race, was applied — so the same setting gave
different outputs on different boots.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from tests.service_loader import load_service_modules
from ubo_app.store.services.audio import AudioOutput

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/000-audio'

TIMEOUT = 5


@pytest.fixture
def output_manager(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """Load the module with near-zero retry delays."""
    (module,) = load_service_modules(SERVICE_PATH, 'output_manager')
    monkeypatch.setattr(module, '_APPLY_RETRY_DELAYS', (0.01,) * 5)
    return module


def _fake_apply(
    monkeypatch: pytest.MonkeyPatch,
    module: object,
    results: list[bool],
) -> tuple[list[AudioOutput], threading.Event]:
    """Replace ``apply_output``; it returns ``results`` in turn, then True."""
    calls: list[AudioOutput] = []
    settled = threading.Event()

    def apply_output(output: AudioOutput) -> bool:
        calls.append(output)
        result = results.pop(0) if results else True
        if result:
            settled.set()
        return result

    monkeypatch.setattr(module, 'apply_output', apply_output)
    return calls, settled


def test_applied_first_time_does_not_retry(
    output_manager,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Routing that takes on the first attempt starts no retry."""
    calls, _ = _fake_apply(monkeypatch, output_manager, [True])

    output_manager.apply_output_with_retry(AudioOutput.UBO_SPEAKERS)

    assert calls == [AudioOutput.UBO_SPEAKERS]


def test_retries_until_pipewire_is_up(
    output_manager,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failed attempts are retried until one succeeds."""
    calls, settled = _fake_apply(monkeypatch, output_manager, [False, False, True])

    output_manager.apply_output_with_retry(AudioOutput.UBO_SPEAKERS)

    assert settled.wait(TIMEOUT)
    assert calls == [AudioOutput.UBO_SPEAKERS] * 3


def test_a_newer_selection_cancels_the_retry(
    output_manager,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling stops a pending retry before it fires."""
    calls, _ = _fake_apply(monkeypatch, output_manager, [False] * 10)
    monkeypatch.setattr(output_manager, '_APPLY_RETRY_DELAYS', (0.2,) * 5)

    cancel = output_manager.apply_output_with_retry(AudioOutput.LINEOUT)
    cancel()

    # Longer than the first retry delay: a live retry would have fired by now.
    threading.Event().wait(0.4)
    assert calls == [AudioOutput.LINEOUT]

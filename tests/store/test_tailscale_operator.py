"""Signing back in to Tailscale after signing out.

``tailscale logout`` deletes the login profile, and the operator preference
(which lets the unprivileged ``ubo`` user drive tailscaled) lives in that
profile. The next ``tailscale up`` run as ``ubo`` was then refused with
"checkprefs access denied", so sign-in failed on every device that had signed
out. Sign-in now re-asserts the operator through the root system manager first.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from tests.service_loader import load_service_modules
from ubo_app.constants import USERNAME
from ubo_app.system.system_manager import tailscale as system_tailscale

if TYPE_CHECKING:
    import pytest

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/050-tailscale'


def test_set_operator_grants_the_ubo_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """The root handler sets the operator to the app's user."""
    calls: list[list[str]] = []

    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(system_tailscale.subprocess, 'run', run)

    assert system_tailscale.tailscale_handler('set-operator') == 'operator-set'
    assert calls == [['/usr/bin/env', 'tailscale', 'set', '--operator', USERNAME]]


def test_set_operator_reports_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failing ``tailscale set`` is reported, not raised into the manager."""

    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(system_tailscale.subprocess, 'run', run)

    assert system_tailscale.tailscale_handler('set-operator') == 'error'


async def test_ensure_operator_asks_the_system_manager(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The app side delegates to the system manager, which runs as root."""
    (commands,) = load_service_modules(SERVICE_PATH, 'commands')
    sent: list[tuple[object, ...]] = []

    async def send_command(*args: object, **kwargs: object) -> str:
        sent.append((*args, kwargs))
        return 'operator-set'

    monkeypatch.setattr(commands, 'send_command', send_command)

    assert await commands.ensure_operator() is True
    assert sent == [('tailscale', 'set-operator', {'has_output': True})]

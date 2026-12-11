"""Tests for the VSCode reducer's login feedback.

A logged-out → logged-in status transition adds a green "Successful Login"
notification (its RGB ring blink is the login feedback) and emits the login
event — plus a restart, but only when a tunnel is already running to restart.
Any other transition must stay silent.

NOTE: The VSCode service reducer lives in a non-package service directory, so we
add that directory to ``sys.path`` before importing it, then clean up all newly
loaded modules so integration/flow tests still initialize fresh state.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from redux import CompleteReducerResult, InitAction

from ubo_app.colors import SUCCESS_COLOR
from ubo_app.store.services.notifications import NotificationsAddAction
from ubo_app.store.services.vscode import (
    VSCodeLoginEvent,
    VSCodeRestartEvent,
    VSCodeSetPendingAction,
    VSCodeSetStatusAction,
    VSCodeState,
    VSCodeStatus,
)


def _import_reducer():  # noqa: ANN202
    modules_before = set(sys.modules)

    service_dir = str(
        Path(__file__).resolve().parents[2] / 'ubo_app' / 'services' / '050-vscode',
    )
    if service_dir not in sys.path:
        sys.path.insert(0, service_dir)

    from reducer import reducer  # pyright: ignore[reportMissingImports]

    for mod in set(sys.modules) - modules_before:
        del sys.modules[mod]

    return reducer


reducer = _import_reducer()


def _status(state: VSCodeState, *, is_logged_in: bool) -> VSCodeState:
    result = reducer(
        state,
        VSCodeSetStatusAction(
            is_binary_installed=True,
            is_logged_in=is_logged_in,
            status=None,
        ),
    )
    assert isinstance(result, CompleteReducerResult)
    return result.state


def _login(status: VSCodeStatus | None) -> CompleteReducerResult:
    state = _status(reducer(None, InitAction()), is_logged_in=False)
    state = reducer(state, VSCodeSetPendingAction())  # login flow sets pending
    assert isinstance(state, VSCodeState)

    result = reducer(
        state,
        VSCodeSetStatusAction(
            is_binary_installed=True,
            is_logged_in=True,
            status=status,
        ),
    )
    assert isinstance(result, CompleteReducerResult)
    return result


def test_login_notifies_success_and_emits_events() -> None:
    """Logged out → logged in: green success notification + login event."""
    result = _login(status=None)

    assert isinstance(result, CompleteReducerResult)
    assert result.state.is_logged_in is True
    assert result.actions is not None
    assert len(result.actions) == 1
    action = result.actions[0]
    assert isinstance(action, NotificationsAddAction)
    assert action.notification.content == 'Successful Login'
    assert action.notification.color == SUCCESS_COLOR
    assert result.events is not None
    assert [type(event) for event in result.events] == [VSCodeLoginEvent]


@pytest.mark.parametrize(
    ('is_running', 'events'),
    [
        # No tunnel yet: `service install` (run right after login) starts it,
        # and `code tunnel restart` would fail with "no tunnel process is
        # currently running".
        (False, [VSCodeLoginEvent]),
        # A tunnel from before must restart to pick up the new account.
        (True, [VSCodeLoginEvent, VSCodeRestartEvent]),
    ],
)
def test_login_restarts_only_a_running_tunnel(
    is_running: bool,  # noqa: FBT001
    events: list[type],
) -> None:
    """Restart is requested only when there is a tunnel to restart."""
    result = _login(
        status=VSCodeStatus(
            is_service_installed=is_running,
            is_running=is_running,
            name=None,
        ),
    )

    assert result.events is not None
    assert [type(event) for event in result.events] == events


@pytest.mark.parametrize(
    ('previous', 'is_logged_in'),
    [(None, True), (True, True), (False, False), (True, False)],
)
def test_other_transitions_do_not_notify(
    previous: bool | None,  # noqa: FBT001
    is_logged_in: bool,  # noqa: FBT001
) -> None:
    """First status after boot, steady state and logout are not logins."""
    state = reducer(None, InitAction())
    assert isinstance(state, VSCodeState)
    if previous is not None:
        state = _status(state, is_logged_in=previous)

    result = reducer(
        state,
        VSCodeSetStatusAction(
            is_binary_installed=True,
            is_logged_in=is_logged_in,
            status=None,
        ),
    )

    assert isinstance(result, CompleteReducerResult)
    assert not result.actions
    assert not result.events

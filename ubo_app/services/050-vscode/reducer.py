# ruff: noqa: D100, D103
from __future__ import annotations

from dataclasses import replace

from redux import (
    BaseEvent,
    CompleteReducerResult,
    InitAction,
    InitializationActionError,
)

from ubo_app.colors import SUCCESS_COLOR
from ubo_app.store.services.notifications import (
    Importance,
    Notification,
    NotificationDisplayType,
    NotificationsAddAction,
)
from ubo_app.store.services.vscode import (
    VSCodeAction,
    VSCodeDoneDownloadingAction,
    VSCodeLoginEvent,
    VSCodeRestartEvent,
    VSCodeSetPendingAction,
    VSCodeSetStatusAction,
    VSCodeStartDownloadingAction,
    VSCodeState,
)


def reducer(
    state: VSCodeState | None,
    action: VSCodeAction,
) -> (
    CompleteReducerResult[VSCodeState, NotificationsAddAction, BaseEvent] | VSCodeState
):
    if state is None:
        if isinstance(action, InitAction):
            return VSCodeState()
        raise InitializationActionError(action)

    match action:
        case VSCodeStartDownloadingAction():
            return replace(state, is_downloading=True)

        case VSCodeDoneDownloadingAction():
            return replace(state, is_downloading=False)

        case VSCodeSetPendingAction():
            return replace(state, is_pending=True)

        case VSCodeSetStatusAction():
            actions = []
            events = []
            if state.is_logged_in is False and action.is_logged_in:
                actions.append(
                    NotificationsAddAction(
                        notification=Notification(
                            id='vscode:login',
                            title='VSCode',
                            content='Successful Login',
                            icon='󰨞',
                            importance=Importance.MEDIUM,
                            color=SUCCESS_COLOR,
                            display_type=NotificationDisplayType.FLASH,
                        ),
                    ),
                )
                events.append(VSCodeLoginEvent())
                # Only a tunnel that is already running needs restarting to pick
                # up the new account. Otherwise `service install`, run right
                # after login, starts it, and `code tunnel restart` would fail
                # with "no tunnel process is currently running".
                if action.status and action.status.is_running:
                    events.append(VSCodeRestartEvent())

            state = replace(
                state,
                is_pending=False,
                is_binary_installed=action.is_binary_installed,
                is_logged_in=action.is_logged_in,
                status=action.status,
            )

            return CompleteReducerResult(state=state, actions=actions, events=events)

        case _:
            return state

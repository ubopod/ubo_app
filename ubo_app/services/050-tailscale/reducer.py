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
from ubo_app.store.services.tailscale import (
    TailscaleAction,
    TailscaleDoneDownloadingAction,
    TailscaleSetPendingAction,
    TailscaleSetStatusAction,
    TailscaleStartDownloadingAction,
    TailscaleState,
)


def reducer(
    state: TailscaleState | None,
    action: TailscaleAction,
) -> (
    CompleteReducerResult[TailscaleState, NotificationsAddAction, BaseEvent]
    | TailscaleState
):
    if state is None:
        if isinstance(action, InitAction):
            return TailscaleState()
        raise InitializationActionError(action)

    match action:
        case TailscaleStartDownloadingAction():
            return replace(state, is_downloading=True)

        case TailscaleDoneDownloadingAction():
            return replace(state, is_downloading=False)

        case TailscaleSetPendingAction():
            return replace(
                state,
                is_installed=None,
                backend_state=None,
                is_active=False,
            )

        case TailscaleSetStatusAction():
            new_state = replace(
                state,
                is_installed=action.is_installed,
                backend_state=action.backend_state,
                is_active=action.backend_state == 'Running',
            )
            # Only NeedsLogin → Running is a sign-in; boot (None → Running) and
            # reconnect (Stopped → Running) are not.
            if state.backend_state == 'NeedsLogin' and new_state.is_active:
                return CompleteReducerResult(
                    state=new_state,
                    actions=[
                        NotificationsAddAction(
                            notification=Notification(
                                id='tailscale:login',
                                title='Tailscale',
                                content='Successful Login',
                                icon='󰖂',
                                importance=Importance.MEDIUM,
                                color=SUCCESS_COLOR,
                                display_type=NotificationDisplayType.FLASH,
                            ),
                        ),
                    ],
                )
            return new_state

        case _:
            return state

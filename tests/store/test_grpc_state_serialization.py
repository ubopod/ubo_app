"""Store slices must survive the gRPC ``SubscribeStore`` boundary.

``_pack_to_any`` turns a selected slice into a message with ``build_message``
and then serializes it. A slice that fails either step makes every
subscription to it raise ``Exception in store subscription``, and the client
never gets a value. These guard the shapes that failed in the field (Sentry
UBO-APP-W5, UBO-APP-W8).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from redux import CompleteReducerResult, InitAction

from ubo_app.rpc.object_to_message import build_message
from ubo_app.store.core.reducer import reducer
from ubo_app.store.core.types import (
    MainAction,
    MainState,
    RegisterRegularAppAction,
    RegisterSettingAppAction,
    SettingsCategory,
)
from ubo_app.store.services.assistant import AssistantState

if TYPE_CHECKING:
    import betterproto


def _serialize(state: AssistantState | MainState) -> Any:  # noqa: ANN401
    message = cast('betterproto.Message', build_message(state))
    message.SerializeToString()
    return message


def _reduce(state: MainState | None, action: MainAction) -> MainState:
    result = reducer(state, action)
    if isinstance(result, CompleteReducerResult):
        result = result.state
    assert isinstance(result, MainState)
    return result


def test_default_assistant_state_serializes() -> None:
    """The default slice serializes, as a whole-``state.assistant`` selector needs.

    Two things used to break it. ``moonshine_downloaded_models`` gets a nested
    ``MoonshineDownloadedModels`` wrapper that shadowed the top-level message
    ``moonshine_downloaded_models_wrapper`` is meant to use. And the default
    policies hold ``KeypadMatcher(key=None)``, an unset ``Enum | None`` field.
    """
    message = _serialize(AssistantState())

    assert type(message.moonshine_downloaded_models_wrapper).__name__ == (
        'MoonshineDownloadedModels'
    )


def test_ollama_model_capabilities_serialize() -> None:
    """A ``dict[str, tuple[str, ...]]`` slice packs into its ``items`` wrapper."""
    message = _serialize(
        AssistantState(
            ollama_model_capabilities={
                'gemma3:1b': ('completion', 'vision'),
                'broken:latest': (),
            },
        ),
    )

    capabilities = message.ollama_model_capabilities.items
    assert list(capabilities['gemma3:1b'].items) == ['completion', 'vision']
    assert list(capabilities['broken:latest'].items) == []


def test_apps_registered_without_priority_serialize() -> None:
    """Omitting ``priority`` must not put ``None`` into an ``int64`` map."""
    state = _reduce(None, cast('MainAction', InitAction()))
    state = _reduce(
        state,
        RegisterRegularAppAction(label='App', action_id='a', service='svc', key='a'),
    )
    state = _reduce(
        state,
        RegisterSettingAppAction(
            label='Setting',
            action_id='s',
            service='svc',
            key='s',
            category=SettingsCategory.SYSTEM,
        ),
    )

    message = _serialize(state)

    assert message.apps_items_priorities.items == {'svc:a': 0}
    assert message.settings_items_priorities.items == {'svc:s': 0}

"""Let the user add LLM model names beyond a provider's curated list.

A typed name is tested with one short completion through the assistant
subprocess (the same one-shot pipeline other services use over gRPC) before it
is saved, so a typo, a model the API key can't use, or a model that rejects
tools is caught up front.
"""

from __future__ import annotations

import asyncio
import math
import re
import uuid

from engines_registry import LLM_ENGINES

from ubo_app.colors import DANGER_COLOR, INFO_COLOR
from ubo_app.store.core.action_registry import register_action, unregister_action
from ubo_app.store.core.types import (
    MenuGoBackAction,
    MenuItemData,
    StackPushPromptAction,
)
from ubo_app.store.input.types import (
    InputFieldDescription,
    InputFieldType,
    WebUIInputDescription,
)
from ubo_app.store.main import store
from ubo_app.store.services.assistant import (
    REQUEST_PIPELINE_SOURCE_ID,
    AssistanceErrorFrame,
    AssistanceTextFrame,
    AssistantCancelRequestAction,
    AssistantHandleReportEvent,
    AssistantLLMName,
    AssistantPipelineStage,
    AssistantRunPipelineAction,
    AssistantSetSelectedModelAction,
    CustomLLMModel,
)
from ubo_app.store.services.notifications import (
    Chime,
    Importance,
    Notification,
    NotificationDisplayType,
    NotificationsAddAction,
)
from ubo_app.utils.async_ import create_task
from ubo_app.utils.input import ubo_input

# No whitespace, and no ``*``: an action id ending in ``:*`` registers a
# wildcard handler, and each model's select action id ends with its name.
MODEL_NAME_PATTERN = r'[^\s*]+'
PROBE_TIMEOUT_SECONDS = 60
NOTIFICATION_ID = 'assistant:custom-llm-model'
RETRY_ACTION_ID = 'assistant:custom-llm-model:retry'
USE_ANYWAY_ACTION_ID = 'assistant:custom-llm-model:use-anyway'
CANCEL_ACTION_ID = 'assistant:custom-llm-model:cancel'
_MAX_ERROR_LENGTH = 200
_PROBE_TEXT = 'Reply with the single word OK.'
_PROBE_SYSTEM_PROMPT = 'This is a connection test. Reply with the single word OK.'
# Mirrors `UboSwitchMixin._check_tools_support` in the assistant subprocess:
# live conversations disable tools for these providers, so probing them with a
# tool attached would reject models that work fine in live chat.
_PROVIDERS_WITHOUT_TOOLS = frozenset(
    {
        AssistantLLMName.CEREBRAS,
        AssistantLLMName.OLLAMA,
        AssistantLLMName.OLLAMA_ONPREM,
    },
)


def custom_models_of(
    custom_llm_models: tuple[CustomLLMModel, ...],
    llm_name: AssistantLLMName,
) -> tuple[str, ...]:
    """Return the custom model names added for ``llm_name``, in order."""
    return tuple(
        entry.model for entry in custom_llm_models if entry.llm_name == llm_name
    )


def delete_action(
    *,
    llm_name: AssistantLLMName,
    model: str,
    selected_model: str,
    default_model: str,
    custom_models: tuple[str, ...],
) -> AssistantSetSelectedModelAction:
    """Return the action that removes ``model`` from the provider's custom list.

    The selection is kept, unless it is the removed model, in which case the
    provider goes back to its default model.
    """
    return AssistantSetSelectedModelAction(
        llm_name=llm_name,
        model=default_model if selected_model == model else selected_model,
        custom_models=tuple(name for name in custom_models if name != model),
    )


async def probe_llm_model(llm_name: AssistantLLMName, model: str) -> str | None:
    """Send one short completion to ``model``.

    Returns ``None`` when the model answered, otherwise the error to show.
    """
    loop = asyncio.get_running_loop()
    session_id = uuid.uuid4().hex
    result: asyncio.Future[str | None] = loop.create_future()

    def resolve(value: str | None) -> None:
        if not result.done():
            result.set_result(value)

    def on_report(event: AssistantHandleReportEvent) -> None:
        if (
            event.source_id != REQUEST_PIPELINE_SOURCE_ID
            or event.data.session_id != session_id
        ):
            return
        if isinstance(event.data, AssistanceErrorFrame):
            error = event.data.error or 'The provider returned an error.'
            loop.call_soon_threadsafe(resolve, error)
        elif isinstance(event.data, AssistanceTextFrame):
            if event.data.text:
                loop.call_soon_threadsafe(resolve, None)
            elif event.data.is_last_frame:
                loop.call_soon_threadsafe(
                    resolve,
                    'The model returned an empty reply.',
                )

    subscription = store.subscribe_event(AssistantHandleReportEvent, on_report)
    try:
        store.dispatch(
            AssistantRunPipelineAction(
                session_id=session_id,
                stages=[AssistantPipelineStage.LLM],
                text=_PROBE_TEXT,
                llm_provider=llm_name,
                llm_model=model,
                system_prompt=_PROBE_SYSTEM_PROMPT,
                # Live conversations send tools for tool-capable providers, and
                # some models reject them (e.g. with reasoning on), so probe
                # with a tool only when live chat would actually send tools.
                include_test_tool=llm_name not in _PROVIDERS_WITHOUT_TOOLS,
            ),
        )
        try:
            return await asyncio.wait_for(result, timeout=PROBE_TIMEOUT_SECONDS)
        except TimeoutError:
            return f'No reply within {PROBE_TIMEOUT_SECONDS} seconds.'
    finally:
        subscription.unsubscribe()
        # Stops a request that is still running (after the first words of a
        # reply, or on timeout); does nothing for one that already finished.
        store.dispatch(AssistantCancelRequestAction(session_id=session_id))


@store.with_state(lambda state: state.assistant.custom_llm_models)
def _saved_custom_models(
    custom_llm_models: tuple[CustomLLMModel, ...],
    llm_name: AssistantLLMName,
) -> tuple[str, ...]:
    return custom_models_of(custom_llm_models, llm_name)


def _save(llm_name: AssistantLLMName, model: str) -> None:
    store.dispatch(
        AssistantSetSelectedModelAction(
            llm_name=llm_name,
            model=model,
            custom_models=(*_saved_custom_models(llm_name), model),
        ),
    )


def _notify(
    content: str,
    *,
    display_type: NotificationDisplayType,
    failed: bool = False,
    progress: float | None = None,
) -> None:
    store.dispatch(
        NotificationsAddAction(
            notification=Notification(
                id=NOTIFICATION_ID,
                title='Custom Model',
                content=content,
                display_type=display_type,
                importance=Importance.HIGH if failed else Importance.LOW,
                chime=Chime.FAILURE if failed else None,
                color=DANGER_COLOR if failed else INFO_COLOR,
                icon='󰀦' if failed else '󰧑',
                progress=progress,
                blink=False,
                show_dismiss_action=progress is None,
                dismiss_on_close=progress is None,
            ),
        ),
    )


def _ask_after_failure(llm_name: AssistantLLMName, model: str, error: str) -> None:
    """Show the provider's error and let the user retry, save anyway or cancel."""
    if len(error) > _MAX_ERROR_LENGTH:
        error = error[: _MAX_ERROR_LENGTH - 1].rstrip() + '…'

    token = uuid.uuid4().hex
    retry_action_id = f'{RETRY_ACTION_ID}:{token}'
    use_anyway_action_id = f'{USE_ANYWAY_ACTION_ID}:{token}'
    cancel_action_id = f'{CANCEL_ACTION_ID}:{token}'

    def _cleanup() -> None:
        unregister_action(retry_action_id)
        unregister_action(use_anyway_action_id)
        unregister_action(cancel_action_id)

    def retry() -> None:
        _cleanup()
        store.dispatch(MenuGoBackAction())
        create_task(check_and_save(llm_name, model))

    def use_anyway() -> None:
        _cleanup()
        store.dispatch(MenuGoBackAction())
        _save(llm_name, model)

    def cancel() -> None:
        _cleanup()
        store.dispatch(MenuGoBackAction())

    register_action(retry_action_id, retry, allow_reregister=True)
    register_action(use_anyway_action_id, use_anyway, allow_reregister=True)
    register_action(cancel_action_id, cancel, allow_reregister=True)
    store.dispatch(
        StackPushPromptAction(
            title='Model Test Failed',
            prompt=f'{model}: {error}',
            icon='󰀦',
            items=(
                MenuItemData(
                    key='retry',
                    label='Try Again',
                    icon='󰑐',
                    action_id=retry_action_id,
                ),
                MenuItemData(
                    key='use-anyway',
                    label='Use Anyway',
                    icon='󰄬',
                    action_id=use_anyway_action_id,
                ),
                MenuItemData(
                    key='cancel',
                    label='Cancel',
                    icon='󰜺',
                    action_id=cancel_action_id,
                ),
            ),
        ),
    )


async def check_and_save(llm_name: AssistantLLMName, model: str) -> None:
    """Test ``model`` and save it, or ask the user what to do if it failed."""
    _notify(
        f'Testing {model}…',
        display_type=NotificationDisplayType.STICKY,
        progress=math.nan,
    )
    error = await probe_llm_model(llm_name, model)
    if error is None:
        _save(llm_name, model)
        _notify(
            f'{model} works and is now selected.',
            display_type=NotificationDisplayType.FLASH,
        )
        return
    _notify(
        f'{model} did not answer.',
        display_type=NotificationDisplayType.FLASH,
        failed=True,
    )
    _ask_after_failure(llm_name, model, error)


async def add_custom_model(llm_name: AssistantLLMName) -> None:
    """Ask for a model name in the web UI, test it and add it to the picker."""
    try:
        _, result = await ubo_input(
            title='Custom Model',
            prompt='Enter a model name exactly as the provider spells it.',
            descriptions=[
                WebUIInputDescription(
                    fields=[
                        InputFieldDescription(
                            name='model',
                            type=InputFieldType.TEXT,
                            label='Model name',
                            description='It is tested with one short request '
                            'before it is saved.',
                            required=True,
                            pattern=MODEL_NAME_PATTERN,
                        ),
                    ],
                ),
            ],
        )
    except asyncio.CancelledError:
        return

    model = (result.data.get('model') or '').strip()
    if not re.fullmatch(MODEL_NAME_PATTERN, model):
        _notify(
            'A model name cannot be empty or contain spaces or "*".',
            display_type=NotificationDisplayType.FLASH,
            failed=True,
        )
        return

    if model in LLM_ENGINES[llm_name].CURATED_MODELS or model in (
        _saved_custom_models(llm_name)
    ):
        store.dispatch(AssistantSetSelectedModelAction(llm_name=llm_name, model=model))
        return

    await check_and_save(llm_name, model)

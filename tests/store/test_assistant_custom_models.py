"""Custom LLM model names: state, persistence, the test call and the add flow.

Integration tests earlier in the suite wipe ``sys.modules``, so the service
modules are exec'd from file here and every store class is read off the loaded
module, the same generation its ``isinstance`` checks and ``match`` bind to.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from ubo_bindings.ubo import v1

from ubo_app.rpc.message_to_object import rebuild_object, reduce_group
from ubo_app.rpc.object_to_message import build_message

if TYPE_CHECKING:
    from collections.abc import Callable

    import betterproto

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/090-assistant'


@pytest.fixture(autouse=True)
def _isolated_persistent_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep AssistantState's persistent-store reads off the real file."""
    store_path = tmp_path / 'state.json'
    monkeypatch.setattr('ubo_app.constants.PERSISTENT_STORE_PATH', store_path)
    monkeypatch.setattr(
        'ubo_app.utils.persistent_store.PERSISTENT_STORE_PATH',
        store_path,
    )


def _load(monkeypatch: pytest.MonkeyPatch, file_name: str) -> ModuleType:
    monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
    from ubo_app.store.services import assistant as assistant_module

    importlib.reload(assistant_module)
    spec = importlib.util.spec_from_file_location(
        f'assistant_custom_models_test_{file_name}',
        SERVICE_PATH / f'{file_name}.py',
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- Reducer -----------------------------------------------------------------


def _reduce(reducer: Callable[..., Any], state: Any, action: Any) -> Any:  # noqa: ANN401
    result = reducer(state, action)
    return result.state if hasattr(result, 'events') else result


def test_adding_replaces_only_this_providers_list_and_selects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The list for one provider is replaced; others are untouched."""
    reducer = _load(monkeypatch, 'reducer').reducer
    names = reducer.__globals__
    llm = names['AssistantLLMName']
    action = names['AssistantSetSelectedModelAction']
    custom = names['CustomLLMModel']
    state = reducer(None, names['InitAction']())

    state = _reduce(
        reducer,
        state,
        action(llm_name=llm.MISTRAL, model='m-1', custom_models=('m-1',)),
    )
    result = reducer(
        state,
        action(
            llm_name=llm.OPENAI,
            model='gpt-new',
            custom_models=('gpt-old', 'gpt-new', 'gpt-new'),
        ),
    )

    assert result.state.selected_models[llm.OPENAI] == 'gpt-new'
    assert result.state.custom_llm_models == (
        custom(llm_name=llm.MISTRAL, model='m-1'),
        custom(llm_name=llm.OPENAI, model='gpt-old'),
        custom(llm_name=llm.OPENAI, model='gpt-new'),
    )
    (event,) = result.events
    assert isinstance(event, names['AssistantModelChangedEvent'])
    assert (event.llm_name, event.model) == (llm.OPENAI, 'gpt-new')


def test_selecting_without_custom_models_keeps_the_lists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A plain selection (``custom_models=None``) leaves the lists alone."""
    reducer = _load(monkeypatch, 'reducer').reducer
    names = reducer.__globals__
    llm = names['AssistantLLMName']
    action = names['AssistantSetSelectedModelAction']
    state = _reduce(
        reducer,
        reducer(None, names['InitAction']()),
        action(llm_name=llm.OPENAI, model='gpt-x', custom_models=('gpt-x',)),
    )

    state = _reduce(reducer, state, action(llm_name=llm.OPENAI, model='gpt-4o'))

    assert state.selected_models[llm.OPENAI] == 'gpt-4o'
    assert [entry.model for entry in state.custom_llm_models] == ['gpt-x']


def test_deleting_the_selected_model_falls_back_to_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The delete action resets the selection only when it removes it."""
    custom_models = _load(monkeypatch, 'custom_models')
    llm = custom_models.AssistantLLMName

    selected = custom_models.delete_action(
        llm_name=llm.OPENAI,
        model='a',
        selected_model='a',
        default_model='gpt-4o',
        custom_models=('a', 'b'),
    )
    other = custom_models.delete_action(
        llm_name=llm.OPENAI,
        model='b',
        selected_model='a',
        default_model='gpt-4o',
        custom_models=('a', 'b'),
    )

    assert (selected.model, selected.custom_models) == ('gpt-4o', ('b',))
    assert (other.model, other.custom_models) == ('a', ('a',))


def test_the_test_tool_flag_reaches_the_pipeline_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The subprocess only sees the event, so the flag must be carried over."""
    reducer = _load(monkeypatch, 'reducer').reducer
    names = reducer.__globals__
    run = names['AssistantRunPipelineAction']
    llm_stage = names['AssistantPipelineStage'].LLM
    state = reducer(None, names['InitAction']())

    events = {
        flag: reducer(
            state,
            run(session_id='s', stages=[llm_stage], include_test_tool=flag),
        ).events[0]
        for flag in (False, True)
    }

    assert events[False].include_test_tool is False
    assert events[True].include_test_tool is True


# --- Persistence and the wire --------------------------------------------------


def test_saved_custom_models_load_and_unknown_providers_are_skipped() -> None:
    """Entries load in order; a provider that no longer exists is dropped."""
    from ubo_app.store.services.assistant import (
        AssistantLLMName,
        CustomLLMModel,
        _load_custom_llm_models,
    )

    assert _load_custom_llm_models(
        '[{"llm_name": "openai", "model": "gpt-x"},'
        ' {"llm_name": "gone", "model": "y"},'
        ' {"llm_name": "anthropic", "model": "claude-z"}]',
    ) == (
        CustomLLMModel(llm_name=AssistantLLMName.OPENAI, model='gpt-x'),
        CustomLLMModel(llm_name=AssistantLLMName.ANTHROPIC, model='claude-z'),
    )


@pytest.mark.parametrize(
    'raw',
    [
        'not-json',
        '{}',
        'null',
        '123',
        (
            '[1, "bad", {"llm_name": "openai"}, {"model": "x"},'
            ' {"llm_name": 1, "model": "x"}]'
        ),
    ],
)
def test_corrupt_saved_custom_models_fall_back_safely(raw: str) -> None:
    """Malformed persisted JSON or entry shapes must not crash store startup."""
    from ubo_app.store.services.assistant import _load_custom_llm_models

    assert _load_custom_llm_models(raw) == ()


def test_qwen_curated_models_and_migration_replace_qwen_turbo() -> None:
    """``qwen-turbo`` 404s on international Model Studio; offer/migrate to 3.8-flash."""
    from ubo_app.engines.qwen import QwenEngine
    from ubo_app.store.services.assistant import (
        AssistantLLMName,
        _load_selected_models,
    )

    assert 'qwen-turbo' not in QwenEngine.CURATED_MODELS
    assert 'qwen3.8-flash' in QwenEngine.CURATED_MODELS
    migrated = _load_selected_models('{"qwen": "qwen-turbo"}')
    assert migrated[AssistantLLMName.QWEN] == 'qwen3.8-flash'


@pytest.mark.parametrize('custom_models', [None, (), ('a', 'b')])
def test_custom_models_survive_the_wire(
    custom_models: tuple[str, ...] | None,
) -> None:
    """An empty list stays empty (deleting the last model), not ``None``."""
    from ubo_app.store.services.assistant import (
        AssistantLLMName,
        AssistantSetSelectedModelAction,
    )

    action = AssistantSetSelectedModelAction(
        llm_name=AssistantLLMName.OPENAI,
        model='gpt-4o',
        custom_models=custom_models,
    )
    wrapped = cast(
        'betterproto.Message',
        build_message(action, expected_type=v1.Action),
    )
    # Through real bytes, as a remote client sends it.
    received = v1.Action().parse(bytes(wrapped))
    rebuilt = cast('Any', rebuild_object(reduce_group(received)))

    # Repeated fields come back as lists, which the reducer accepts.
    assert rebuilt.custom_models == (
        None if custom_models is None else list(custom_models)
    )
    assert rebuilt.model == 'gpt-4o'


# --- The test call ---------------------------------------------------------------


class _FakeStore:
    def __init__(self) -> None:
        self.dispatched: list[Any] = []
        self.handler: Callable[[object], None] | None = None
        self.unsubscribed = False
        self.has_dispatched = asyncio.Event()

    def dispatch(self, *actions: object) -> None:
        self.dispatched.extend(actions)
        self.has_dispatched.set()

    def subscribe_event(
        self,
        _event_type: object,
        handler: Callable[[object], None],
    ) -> SimpleNamespace:
        self.handler = handler

        def unsubscribe() -> None:
            self.unsubscribed = True

        return SimpleNamespace(unsubscribe=unsubscribe)


def _with_fake_store(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[ModuleType, _FakeStore]:
    custom_models = _load(monkeypatch, 'custom_models')
    fake = _FakeStore()
    monkeypatch.setattr(custom_models, 'store', fake)
    return custom_models, fake


def _report(
    custom_models: ModuleType,
    session_id: str,
    frame: str,
    *,
    is_last_frame: bool = False,
    **kwargs: Any,  # noqa: ANN401
) -> Any:  # noqa: ANN401
    data = getattr(custom_models, frame)(
        is_last_frame=is_last_frame,
        timestamp=0,
        id='x',
        index=0,
        session_id=session_id,
        **kwargs,
    )
    return custom_models.AssistantHandleReportEvent(
        source_id=custom_models.REQUEST_PIPELINE_SOURCE_ID,
        data=data,
    )


async def _start_probe(
    custom_models: ModuleType,
    fake: _FakeStore,
) -> tuple[asyncio.Task[str | None], str]:
    task = asyncio.ensure_future(
        custom_models.probe_llm_model(custom_models.AssistantLLMName.OPENAI, 'gpt-x'),
    )
    await fake.has_dispatched.wait()
    request = fake.dispatched[0]
    assert isinstance(request, custom_models.AssistantRunPipelineAction)
    assert request.llm_model == 'gpt-x'
    assert request.llm_provider == custom_models.AssistantLLMName.OPENAI
    assert request.stages == [custom_models.AssistantPipelineStage.LLM]
    assert request.include_test_tool
    return task, request.session_id


@pytest.mark.asyncio
async def test_probe_succeeds_on_the_first_words_and_stops_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replies for other sessions are ignored; the first words are enough."""
    custom_models, fake = _with_fake_store(monkeypatch)
    task, session_id = await _start_probe(custom_models, fake)
    assert fake.handler is not None

    fake.handler(
        _report(custom_models, 'someone-else', 'AssistanceErrorFrame', error='no'),
    )
    fake.handler(_report(custom_models, session_id, 'AssistanceTextFrame', text=''))
    fake.handler(_report(custom_models, session_id, 'AssistanceTextFrame', text='OK'))

    assert await task is None
    assert fake.unsubscribed
    cancel = fake.dispatched[-1]
    assert isinstance(cancel, custom_models.AssistantCancelRequestAction)
    assert cancel.session_id == session_id


@pytest.mark.asyncio
async def test_probe_returns_the_providers_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An error frame for this request is what the user is shown."""
    custom_models, fake = _with_fake_store(monkeypatch)
    task, session_id = await _start_probe(custom_models, fake)
    assert fake.handler is not None

    fake.handler(
        _report(
            custom_models,
            session_id,
            'AssistanceErrorFrame',
            error='404 model not found',
        ),
    )

    assert await task == '404 model not found'
    assert fake.unsubscribed


@pytest.mark.asyncio
async def test_probe_times_out_and_stops_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No reply at all ends in a timeout message and a cancel."""
    custom_models, fake = _with_fake_store(monkeypatch)
    monkeypatch.setattr(custom_models, 'PROBE_TIMEOUT_SECONDS', 0.01)
    task, session_id = await _start_probe(custom_models, fake)

    assert await task == 'No reply within 0.01 seconds.'
    cancel = fake.dispatched[-1]
    assert isinstance(cancel, custom_models.AssistantCancelRequestAction)
    assert cancel.session_id == session_id


@pytest.mark.asyncio
async def test_probe_omits_test_tool_for_providers_without_live_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cerebras disables tools in live chat, so its probe must not attach one."""
    custom_models, fake = _with_fake_store(monkeypatch)
    task = asyncio.ensure_future(
        custom_models.probe_llm_model(
            custom_models.AssistantLLMName.CEREBRAS,
            'llama-4-scout',
        ),
    )
    await fake.has_dispatched.wait()
    request = fake.dispatched[0]
    assert isinstance(request, custom_models.AssistantRunPipelineAction)
    assert request.include_test_tool is False
    assert fake.handler is not None
    fake.handler(
        _report(custom_models, request.session_id, 'AssistanceTextFrame', text='OK'),
    )
    assert await task is None


@pytest.mark.asyncio
async def test_probe_fails_fast_on_empty_terminal_text_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty final text frame must fail immediately instead of timing out."""
    custom_models, fake = _with_fake_store(monkeypatch)
    task, session_id = await _start_probe(custom_models, fake)
    assert fake.handler is not None

    fake.handler(
        _report(
            custom_models,
            session_id,
            'AssistanceTextFrame',
            text='',
            is_last_frame=True,
        ),
    )

    assert await asyncio.wait_for(task, timeout=1) == (
        'The model returned an empty reply.'
    )


# --- The add flow ------------------------------------------------------------------


def _setup_flow(
    monkeypatch: pytest.MonkeyPatch,
    *,
    typed: str | None,
    probe_error: str | None = None,
    saved: tuple[str, ...] = (),
) -> tuple[ModuleType, _FakeStore, dict[str, Callable[[], None]], list[str]]:
    custom_models, fake = _with_fake_store(monkeypatch)
    probed: list[str] = []
    actions: dict[str, Callable[[], None]] = {}

    async def ubo_input(**_kwargs: object) -> tuple[None, SimpleNamespace]:
        if typed is None:
            raise asyncio.CancelledError
        return None, SimpleNamespace(data={'model': typed})

    async def probe(_llm_name: object, model: str) -> str | None:
        probed.append(model)
        return probe_error

    def register_action(
        action_id: str,
        handler: Callable[[], None],
        **_kwargs: object,
    ) -> None:
        actions[action_id] = handler

    monkeypatch.setattr(custom_models, 'ubo_input', ubo_input)
    monkeypatch.setattr(custom_models, 'probe_llm_model', probe)
    monkeypatch.setattr(custom_models, 'register_action', register_action)
    monkeypatch.setattr(custom_models, '_saved_custom_models', lambda _llm: saved)
    return custom_models, fake, actions, probed


def _selections(custom_models: ModuleType, fake: _FakeStore) -> list[Any]:
    return [
        action
        for action in fake.dispatched
        if isinstance(action, custom_models.AssistantSetSelectedModelAction)
    ]


@pytest.mark.asyncio
async def test_a_working_model_is_added_and_selected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The name is stripped, tested, then saved after the existing ones."""
    custom_models, fake, _, probed = _setup_flow(
        monkeypatch,
        typed='  gpt-new  ',
        saved=('gpt-old',),
    )

    await custom_models.add_custom_model(custom_models.AssistantLLMName.OPENAI)

    assert probed == ['gpt-new']
    (selection,) = _selections(custom_models, fake)
    assert selection.model == 'gpt-new'
    assert selection.custom_models == ('gpt-old', 'gpt-new')


@pytest.mark.asyncio
async def test_a_failed_model_can_be_used_anyway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure saves nothing until the user picks Use Anyway."""
    custom_models, fake, actions, _ = _setup_flow(
        monkeypatch,
        typed='gpt-typo',
        probe_error='404 model not found',
    )

    await custom_models.add_custom_model(custom_models.AssistantLLMName.OPENAI)

    assert _selections(custom_models, fake) == []
    (prompt,) = [
        action
        for action in fake.dispatched
        if isinstance(action, custom_models.StackPushPromptAction)
    ]
    assert '404 model not found' in prompt.prompt
    assert [item.label for item in prompt.items] == [
        'Try Again',
        'Use Anyway',
        'Cancel',
    ]

    actions[prompt.items[1].action_id]()

    (selection,) = _selections(custom_models, fake)
    assert (selection.model, selection.custom_models) == ('gpt-typo', ('gpt-typo',))


@pytest.mark.asyncio
async def test_concurrent_failure_prompts_do_not_overwrite_each_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two open failure prompts must retain independent Use Anyway actions."""
    custom_models, fake, actions, _ = _setup_flow(
        monkeypatch,
        typed='ignored',
        probe_error='404 not found',
    )
    await custom_models.check_and_save(
        custom_models.AssistantLLMName.OPENAI,
        'model-first',
    )
    await custom_models.check_and_save(
        custom_models.AssistantLLMName.ANTHROPIC,
        'model-second',
    )
    prompts = [
        action
        for action in fake.dispatched
        if isinstance(action, custom_models.StackPushPromptAction)
    ]
    assert len(prompts) == 2
    assert prompts[0].items[1].action_id != prompts[1].items[1].action_id

    actions[prompts[0].items[1].action_id]()

    (selection,) = _selections(custom_models, fake)
    assert selection.llm_name == custom_models.AssistantLLMName.OPENAI
    assert selection.model == 'model-first'


@pytest.mark.asyncio
async def test_cancelling_the_form_does_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closing the web form dispatches nothing and tests nothing."""
    custom_models, fake, _, probed = _setup_flow(monkeypatch, typed=None)

    await custom_models.add_custom_model(custom_models.AssistantLLMName.OPENAI)

    assert probed == []
    assert fake.dispatched == []


@pytest.mark.asyncio
async def test_a_listed_model_is_selected_without_a_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A curated name is just selected, and isn't added to the custom list."""
    custom_models, fake, _, probed = _setup_flow(monkeypatch, typed='gpt-4o')

    await custom_models.add_custom_model(custom_models.AssistantLLMName.OPENAI)

    assert probed == []
    (selection,) = _selections(custom_models, fake)
    assert (selection.model, selection.custom_models) == ('gpt-4o', None)


@pytest.mark.asyncio
@pytest.mark.parametrize('typed', ['gpt 4', 'gpt-*', '   '])
async def test_invalid_names_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
    typed: str,
) -> None:
    """The web form's pattern isn't enforced server-side, so Python checks it."""
    custom_models, fake, _, probed = _setup_flow(monkeypatch, typed=typed)

    await custom_models.add_custom_model(custom_models.AssistantLLMName.OPENAI)

    assert probed == []
    assert _selections(custom_models, fake) == []

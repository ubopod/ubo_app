"""Tests for user-managed assistant system prompts."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

import pytest
from redux import CompleteReducerResult

from ubo_app.store.services.assistant import (
    DEFAULT_SYSTEM_PROMPT_ID,
    AssistantState,
    SystemPrompt,
    _load_system_prompts,
    compose_active_system_prompt,
)
from ubo_app.store.services.notifications import NotificationsAddAction

if TYPE_CHECKING:
    from types import ModuleType

    from redux import BaseAction

SERVICE_PATH = Path(__file__).parents[2] / 'ubo_app/services/090-assistant'


@pytest.fixture(autouse=True)
def _isolated_persistent_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep the developer's own prompts out of these tests' initial state."""
    store_path = tmp_path / 'state.json'
    monkeypatch.setattr('ubo_app.constants.PERSISTENT_STORE_PATH', store_path)
    monkeypatch.setattr(
        'ubo_app.utils.persistent_store.PERSISTENT_STORE_PATH',
        store_path,
    )


class AssistantReducer(Protocol):
    """Protocol for reducer behavior exercised by these tests."""

    __globals__: dict[str, type[BaseAction]]

    def __call__(
        self,
        state: AssistantState | None,
        action: BaseAction,
    ) -> AssistantState | CompleteReducerResult[AssistantState, Any, Any]:
        """Reduce an assistant state with one action."""
        ...


def _load_assistant_reducer(monkeypatch: pytest.MonkeyPatch) -> AssistantReducer:
    monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
    spec = importlib.util.spec_from_file_location(
        'assistant_service_reducer',
        SERVICE_PATH / 'reducer.py',
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast('AssistantReducer', module.reducer)


def _load_system_prompt_menu(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(SERVICE_PATH.as_posix())
    spec = importlib.util.spec_from_file_location(
        'assistant_service_system_prompt_menu',
        SERVICE_PATH / 'system_prompt_menu.py',
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _assistant_types() -> ModuleType:
    return sys.modules['ubo_app.store.services.assistant']


def _init_action(reducer: AssistantReducer) -> BaseAction:
    init_action_type = cast('type[BaseAction]', reducer.__globals__['InitAction'])
    return init_action_type()


def _add(
    reducer: AssistantReducer,
    state: AssistantState,
    prompt_id: str,
    label: str,
    content: str,
) -> AssistantState:
    return cast(
        'AssistantState',
        reducer(
            state,
            _assistant_types().AssistantAddSystemPromptAction(
                prompt_id=prompt_id,
                label=label,
                content=content,
            ),
        ),
    )


def _toggle(
    reducer: AssistantReducer,
    state: AssistantState,
    prompt_id: str,
) -> AssistantState:
    return cast(
        'AssistantState',
        reducer(
            state,
            _assistant_types().AssistantToggleSystemPromptAction(
                prompt_id=prompt_id,
            ),
        ),
    )


def test_malformed_system_prompts_falls_back_to_empty() -> None:
    """Malformed persisted prompt data does not break state startup."""
    assert _load_system_prompts('{') == ()
    assert _load_system_prompts('{"id": "x"}') == ()
    assert _load_system_prompts('[{"label": "no id"}, 42]') == ()
    assert _load_system_prompts(
        '[{"id": "pirate", "label": "Pirate", "content": "Arr.",'
        ' "is_enabled": true}]',
    ) == (
        SystemPrompt(id='pirate', label='Pirate', content='Arr.', is_enabled=True),
    )


def test_load_system_prompts_defaults_enabled_to_false() -> None:
    """A stored entry without the flag is restored disabled, not enabled."""
    assert _load_system_prompts(
        '[{"id": "pirate", "label": "Pirate", "content": "Arr."}]',
    ) == (
        SystemPrompt(id='pirate', label='Pirate', content='Arr.', is_enabled=False),
    )


def test_compose_joins_only_enabled_non_empty_prompts() -> None:
    """Composition skips disabled and whitespace-only prompts."""
    prompts = (
        SystemPrompt(id='a', label='A', content='First.', is_enabled=True),
        SystemPrompt(id='b', label='B', content='Second.', is_enabled=False),
        SystemPrompt(id='c', label='C', content='   ', is_enabled=True),
        SystemPrompt(id='d', label='D', content='Third.', is_enabled=True),
    )
    assert compose_active_system_prompt(prompts) == 'First.\n\nThird.'


def test_initial_state_enables_only_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fresh install has the built-in prompt on and nothing else."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))

    assert state.system_prompts == ()
    assert state.is_default_system_prompt_enabled is True
    assert state.active_system_prompt == ''


def test_added_prompt_starts_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """A newly added prompt takes effect without a second toggle."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))

    state = _add(reducer, state, 'pirate', 'Pirate', 'Answer like a pirate.')

    assert state.system_prompts == (
        SystemPrompt(
            id='pirate',
            label='Pirate',
            content='Answer like a pirate.',
            is_enabled=True,
        ),
    )
    assert state.active_system_prompt == 'Answer like a pirate.'


def test_editing_upserts_and_preserves_enabled_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Editing reuses the id, replaces the entry and keeps it disabled if it was."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))

    state = _add(reducer, state, 'pirate', 'Pirate', 'Answer like a pirate.')
    state = _toggle(reducer, state, 'pirate')
    assert state.system_prompts[0].is_enabled is False

    state = _add(reducer, state, 'pirate', 'Buccaneer', 'Answer like a buccaneer.')

    assert len(state.system_prompts) == 1
    assert state.system_prompts[0].label == 'Buccaneer'
    assert state.system_prompts[0].content == 'Answer like a buccaneer.'
    # Still off, so it must not have crept back into the composed prompt.
    assert state.system_prompts[0].is_enabled is False
    assert state.active_system_prompt == ''


def test_multiple_prompts_compose_in_insertion_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Several prompts can be enabled at once and are joined in order."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))

    state = _add(reducer, state, 'terse', 'Terse', 'Be terse.')
    state = _add(reducer, state, 'pirate', 'Pirate', 'Answer like a pirate.')

    assert state.active_system_prompt == 'Be terse.\n\nAnswer like a pirate.'

    state = _toggle(reducer, state, 'terse')
    assert state.active_system_prompt == 'Answer like a pirate.'


def test_toggling_default_leaves_custom_prompts_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The built-in prompt is a separate flag, not an entry in the list."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))
    state = _add(reducer, state, 'terse', 'Terse', 'Be terse.')

    state = _toggle(reducer, state, DEFAULT_SYSTEM_PROMPT_ID)

    assert state.is_default_system_prompt_enabled is False
    assert state.active_system_prompt == 'Be terse.'
    assert len(state.system_prompts) == 1

    state = _toggle(reducer, state, DEFAULT_SYSTEM_PROMPT_ID)
    assert state.is_default_system_prompt_enabled is True


def test_removing_a_prompt_drops_it_from_the_composed_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Removal is surgical and recomputes the derived prompt."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))
    state = _add(reducer, state, 'terse', 'Terse', 'Be terse.')
    state = _add(reducer, state, 'pirate', 'Pirate', 'Answer like a pirate.')

    state = cast(
        'AssistantState',
        reducer(
            state,
            _assistant_types().AssistantRemoveSystemPromptAction(prompt_id='terse'),
        ),
    )

    assert [prompt.id for prompt in state.system_prompts] == ['pirate']
    assert state.active_system_prompt == 'Answer like a pirate.'


def test_load_system_prompts_skips_reserved_default_and_duplicates() -> None:
    """Persisted entries using the reserved 'default' id or duplicates are dropped."""
    raw = json.dumps(
        [
            {'id': 'default', 'label': 'Default', 'content': 'Bad', 'is_enabled': True},
            {'id': 'pirate', 'label': 'Pirate', 'content': 'First', 'is_enabled': True},
            {'id': 'pirate', 'label': 'Pirate 2', 'content': 'Dup', 'is_enabled': True},
        ],
    )
    assert _load_system_prompts(raw) == (
        SystemPrompt(id='pirate', label='Pirate', content='First', is_enabled=True),
    )


def test_default_enabled_flag_reads_persistent_store_on_instantiation(
    tmp_path: Path,
) -> None:
    """``is_default_system_prompt_enabled`` is evaluated lazily, not at import."""
    store_path = tmp_path / 'state.json'
    store_path.write_text(
        json.dumps({'assistant:is_default_system_prompt_enabled': False}),
    )
    state = AssistantState()
    assert state.is_default_system_prompt_enabled is False


def test_editing_preserves_prompt_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Editing an existing prompt keeps its position in the list and composed text."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))

    state = _add(reducer, state, 'first', 'First', 'Rule one.')
    state = _add(reducer, state, 'second', 'Second', 'Rule two.')
    state = _add(reducer, state, 'third', 'Third', 'Rule three.')

    state = _add(reducer, state, 'first', 'First Edited', 'Updated rule one.')

    assert [prompt.id for prompt in state.system_prompts] == [
        'first',
        'second',
        'third',
    ]
    assert state.active_system_prompt == (
        'Updated rule one.\n\nRule two.\n\nRule three.'
    )


def test_reducer_rejects_reserved_default_and_blank_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct actions with reserved 'default' id or blank fields are ignored."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))

    assert _add(reducer, state, DEFAULT_SYSTEM_PROMPT_ID, 'Default', 'Hi.') == state
    assert _add(reducer, state, '   ', 'Blank id', 'Hi.') == state
    assert _add(reducer, state, 'ok', '   ', 'Hi.') == state
    assert _add(reducer, state, 'ok', 'Blank content', '   ') == state


def test_cannot_disable_last_enabled_default_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disabling Default when no custom prompt is enabled is blocked with a flash."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))

    result = reducer(
        state,
        _assistant_types().AssistantToggleSystemPromptAction(
            prompt_id=DEFAULT_SYSTEM_PROMPT_ID,
        ),
    )

    assert isinstance(result, CompleteReducerResult)
    assert result.state.is_default_system_prompt_enabled is True
    assert result.actions is not None
    assert len(result.actions) == 1
    action = result.actions[0]
    assert isinstance(action, NotificationsAddAction)
    assert action.notification.content == 'At least one system prompt must be enabled.'


def test_cannot_disable_last_enabled_custom_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disabling the only enabled custom prompt when Default is off is blocked."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))
    state = _add(reducer, state, 'pirate', 'Pirate', 'Arr.')
    state = _toggle(reducer, state, DEFAULT_SYSTEM_PROMPT_ID)
    assert state.is_default_system_prompt_enabled is False

    result = reducer(
        state,
        _assistant_types().AssistantToggleSystemPromptAction(prompt_id='pirate'),
    )

    assert isinstance(result, CompleteReducerResult)
    assert result.state.system_prompts[0].is_enabled is True
    assert result.state.active_system_prompt == 'Arr.'
    assert result.actions is not None
    assert len(result.actions) == 1
    action = result.actions[0]
    assert isinstance(action, NotificationsAddAction)
    assert action.notification.content == 'At least one system prompt must be enabled.'


def test_removing_last_enabled_custom_prompt_reenables_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deleting the last enabled custom prompt while Default is off turns Default on."""
    reducer = _load_assistant_reducer(monkeypatch)
    state = cast('AssistantState', reducer(None, _init_action(reducer)))
    state = _add(reducer, state, 'pirate', 'Pirate', 'Arr.')
    state = _toggle(reducer, state, DEFAULT_SYSTEM_PROMPT_ID)
    assert state.is_default_system_prompt_enabled is False

    state = cast(
        'AssistantState',
        reducer(
            state,
            _assistant_types().AssistantRemoveSystemPromptAction(prompt_id='pirate'),
        ),
    )

    assert state.system_prompts == ()
    assert state.active_system_prompt == ''
    assert state.is_default_system_prompt_enabled is True


def test_menu_validation_and_id_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Menu validation reserves 'Default', catches rename dupes, and mints fresh ids."""
    menu = _load_system_prompt_menu(monkeypatch)
    validate = menu._validate_and_resolve_prompt_id  # noqa: SLF001

    pirate = SystemPrompt(
        id='pirate',
        label='Terse',
        content='Be brief.',
        is_enabled=True,
    )
    formal = SystemPrompt(
        id='formal',
        label='Formal',
        content='Be formal.',
        is_enabled=True,
    )
    prompts = (pirate, formal)

    # Blank / punctuation-only inputs
    assert validate('', 'Body', prompts, existing=None)[0] is None
    assert validate('Name', '', prompts, existing=None)[0] is None
    assert validate('!!!', 'Body', prompts, existing=None)[0] is None

    # Reserved "Default" rejected on both add and edit
    pid, err = validate('Default', 'Body', prompts, existing=None)
    assert pid is None
    assert err is not None
    assert 'reserved' in err.lower()
    pid, err = validate(' default! ', 'Body', prompts, existing=pirate)
    assert pid is None
    assert err is not None
    assert 'reserved' in err.lower()

    # Duplicate label rejected on both add and edit
    assert validate('Terse', 'Body', prompts, existing=None)[0] is None
    assert validate('Formal', 'Body', prompts, existing=pirate)[0] is None

    # Keeping own label on edit is allowed and preserves id
    assert validate('Terse', 'Updated', prompts, existing=pirate) == ('pirate', None)

    # Re-using the old label ("Pirate") after rename succeeds with a unique id
    assert validate('Pirate', 'Arr.', prompts, existing=None) == ('pirate_2', None)

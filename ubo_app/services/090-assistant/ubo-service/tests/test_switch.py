"""Tests for Ubo's Pipecat native service switch adapters."""

from __future__ import annotations

import asyncio
import unittest
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar, cast

from betterproto.lib.google.protobuf import BoolValue, StringValue
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import (
    Frame,
    LLMMessagesTransformFrame,
    LLMMessagesUpdateFrame,
    LLMSetToolsFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.llm_service import FunctionCallHandler, LLMService
from pipecat.services.settings import LLMSettings

from ubo_assistant.constants import DEFAULT_TOOLS_MESSAGE
from ubo_assistant.switch import UboLLMSwitchService, UboSwitchService
from ubo_assistant.system_prompt_watcher import SystemPromptWatcher
from ubo_assistant.tools import CombinedTools
from ubo_assistant.ubo_llm import GenericLLMProxy

if TYPE_CHECKING:
    from ubo_bindings.client import UboRPCClient

F = TypeVar('F', bound=Callable[..., object])


class FakeClient:
    """Minimal client surface used by switcher tests."""

    def dispatch(self, *, action: object) -> None:
        """Ignore dispatched assistance reports."""
        _ = action

    def autorun(self, selectors: list[str]) -> Callable[[F], F]:
        """Return a decorator without invoking it."""
        _ = selectors

        def decorator(function: F) -> F:
            return function

        return decorator


class RecordingProcessor(FrameProcessor):
    """Frame processor used as a switch target."""


class TestSwitchService(UboSwitchService[FrameProcessor]):
    """Concrete switcher for unit tests."""

    def __init__(self) -> None:
        """Initialize the test switcher."""
        self.alpha = RecordingProcessor(name='alpha')
        self.beta = RecordingProcessor(name='beta')
        self._services = {
            'alpha': self.alpha,
            'beta': self.beta,
        }
        super().__init__(
            client=cast('UboRPCClient', FakeClient()),
            selector='state.test.selected',
        )


class RecordingLLM(LLMService):
    """LLM fake that records function registrations."""

    def __init__(self) -> None:
        """Initialize the fake LLM."""
        super().__init__(settings=LLMSettings())
        self.registered_functions: list[str | None] = []
        self.queued_frames: list[Frame] = []

    async def queue_frame(
        self,
        frame: Frame,
        direction: FrameDirection = FrameDirection.DOWNSTREAM,
        callback: Any = None,  # noqa: ANN401
    ) -> None:
        """Record queued frames instead of pushing through a pipeline."""
        _ = direction, callback
        self.queued_frames.append(frame)

    def register_function(
        self,
        function_name: str | None,
        handler: FunctionCallHandler,
        *,
        cancel_on_interruption: bool | None = True,
        timeout_secs: float | None = None,
        cancellable_by_llm: bool | None = None,
    ) -> None:
        """Record and delegate function registration."""
        self.registered_functions.append(function_name)
        super().register_function(
            function_name,
            handler,
            cancel_on_interruption=cancel_on_interruption,
            timeout_secs=timeout_secs,
            cancellable_by_llm=cancellable_by_llm,
        )


async def fake_function_handler(_params: object) -> None:
    """Handle a placeholder LLM function."""


class SwitchTests(unittest.IsolatedAsyncioTestCase):
    """Native switch adapter behavior."""

    async def test_noop_service_is_initially_active(self) -> None:
        """Switchers start on the no-op branch until the store selects a provider."""
        switcher = TestSwitchService()

        self.assertIs(  # noqa: PT009
            switcher.strategy.active_service,
            switcher._noop_service,  # noqa: SLF001
        )
        self.assertIsNone(switcher.selected_service)  # noqa: PT009

    async def test_valid_selection_uses_native_switch_frame(self) -> None:
        """Valid Ubo service ids switch to the mapped Pipecat service."""
        switcher = TestSwitchService()

        await switcher.set_selected_service('alpha')

        self.assertIs(switcher.strategy.active_service, switcher.alpha)  # noqa: PT009
        self.assertIs(switcher.selected_service, switcher.alpha)  # noqa: PT009
        self.assertEqual(switcher._current_service_id, 'alpha')  # noqa: PT009, SLF001

    async def test_unavailable_selection_targets_noop(self) -> None:
        """Unavailable selections do not leave the previous provider active."""
        switcher = TestSwitchService()
        await switcher.set_selected_service('alpha')

        await switcher.set_selected_service('missing')

        self.assertIs(  # noqa: PT009
            switcher.strategy.active_service,
            switcher._noop_service,  # noqa: SLF001
        )
        self.assertIsNone(switcher.selected_service)  # noqa: PT009
        self.assertIsNone(switcher._current_service_id)  # noqa: PT009, SLF001

    async def test_generic_llm_proxy_replays_registered_functions(self) -> None:
        """A refreshed generic LLM receives functions registered on the proxy."""
        proxy = GenericLLMProxy()
        llm = RecordingLLM()

        proxy.register_function('draw_image', fake_function_handler)
        await proxy.set_service(llm)

        self.assertEqual(llm.registered_functions, ['draw_image'])  # noqa: PT009
        self.assertIs(proxy.service, llm)  # noqa: PT009

    async def test_generic_llm_proxy_deduplicates_reregistered_functions(self) -> None:
        """Repeated registrations for the same tool name must overwrite, not grow."""
        proxy = GenericLLMProxy()
        llm = RecordingLLM()

        async def replacement_handler(_params: object) -> None:
            pass

        proxy.register_function('brave_search', fake_function_handler)
        proxy.register_function('brave_search', replacement_handler)
        await proxy.set_service(llm)

        self.assertEqual(llm.registered_functions, ['brave_search'])  # noqa: PT009
        self.assertEqual(len(proxy._registered_functions), 1)  # noqa: PT009, SLF001
        self.assertIs(  # noqa: PT009
            proxy._registered_functions['brave_search'][0],  # noqa: SLF001
            replacement_handler,
        )

    async def test_session_lost_refresh_preserves_conversation_history(self) -> None:
        """Mid-turn tool refresh must push tools without resetting messages."""
        llm = RecordingLLM()

        class _LLMSwitcher(UboSwitchService[LLMService[Any]]):
            def __init__(self) -> None:
                self._services = {'openai': llm}
                super().__init__(
                    client=cast('UboRPCClient', FakeClient()),
                    selector='state.assistant.selected_llm',
                )

            async def _get_combined_tools(
                self,
                llm_service: LLMService[Any],
                *,
                mcp_enabled: bool = True,
            ) -> CombinedTools:
                _ = llm_service, mcp_enabled
                return CombinedTools(
                    tools_schema=ToolsSchema(standard_tools=[]),
                    mcp_clients=[],
                )

        switcher = _LLMSwitcher()
        await switcher.set_selected_service('openai')
        llm.queued_frames.clear()

        await switcher._update_llm_tools(  # noqa: SLF001
            service_id='openai',
            llm_service=llm,
            update_messages=False,
        )

        self.assertEqual(  # noqa: PT009
            [type(frame) for frame in llm.queued_frames],
            [LLMSetToolsFrame],
        )
        self.assertFalse(  # noqa: PT009
            any(
                isinstance(
                    frame,
                    (LLMMessagesUpdateFrame, LLMMessagesTransformFrame),
                )
                for frame in llm.queued_frames
            ),
        )

    async def test_system_prompt_refresh_preserves_history_and_skips_tools(
        self,
    ) -> None:
        """Prompt edits update only the system message without touching MCP tools."""
        llm_with_tools = RecordingLLM()
        llm_without_tools = RecordingLLM()
        tools_refresh_calls = 0

        class _CapturingClient(FakeClient):
            def __init__(self) -> None:
                self.callbacks: dict[tuple[str, ...], Callable[[list[Any]], None]] = {}

            def autorun(self, selectors: list[str]) -> Callable[[F], F]:
                def decorator(function: F) -> F:
                    self.callbacks[tuple(selectors)] = cast(
                        'Callable[[list[Any]], None]',
                        function,
                    )
                    return function

                return decorator

        client = _CapturingClient()
        watcher = SystemPromptWatcher(cast('UboRPCClient', client))
        prompt_callback = client.callbacks[
            (
                'state.assistant.active_system_prompt',
                'state.assistant.is_default_system_prompt_enabled',
            )
        ]

        class _LLMSwitcher(UboLLMSwitchService):
            def __init__(self) -> None:
                self._services = {
                    'openai': llm_with_tools,
                    'ollama': llm_without_tools,
                }
                super().__init__(
                    client=cast('UboRPCClient', client),
                    selector='state.assistant.selected_llm',
                    system_prompt_watcher=watcher,
                )

            def create_task(
                self,
                coroutine: Any,  # noqa: ANN401
                name: str | None = None,
                context: Any = None,  # noqa: ANN401
            ) -> asyncio.Task[Any]:
                _ = name, context
                return asyncio.create_task(coroutine)

            async def _get_combined_tools(
                self,
                llm_service: LLMService[Any],
                *,
                mcp_enabled: bool = True,
            ) -> CombinedTools:
                nonlocal tools_refresh_calls
                _ = llm_service, mcp_enabled
                tools_refresh_calls += 1
                return CombinedTools(
                    tools_schema=ToolsSchema(standard_tools=[]),
                    mcp_clients=[],
                )

        switcher = _LLMSwitcher()
        switcher._ensure_autoruns_started()  # noqa: SLF001
        await switcher.set_selected_service('openai')
        llm_with_tools.queued_frames.clear()
        tools_refresh_calls = 0

        prompt_callback(
            [StringValue(value='Answer like a pirate.'), BoolValue(value=False)],
        )
        await asyncio.sleep(0)

        self.assertEqual(tools_refresh_calls, 0)  # noqa: PT009
        self.assertEqual(  # noqa: PT009
            [type(frame) for frame in llm_with_tools.queued_frames],
            [LLMMessagesTransformFrame],
        )
        transform_frame = cast(
            'LLMMessagesTransformFrame',
            llm_with_tools.queued_frames[0],
        )
        updated = transform_frame.transform(
            [
                {'role': 'system', 'content': 'Old prompt'},
                {'role': 'user', 'content': 'Hello'},
                {'role': 'assistant', 'content': 'Hi there'},
            ],
        )
        self.assertEqual(  # noqa: PT009
            updated,
            [
                {
                    'role': 'system',
                    'content': (
                        'Answer like a pirate.\n\n'
                        f'{DEFAULT_TOOLS_MESSAGE.strip()}'
                    ),
                },
                {'role': 'user', 'content': 'Hello'},
                {'role': 'assistant', 'content': 'Hi there'},
            ],
        )

        # Tool-less providers get the prompt without DEFAULT_TOOLS_MESSAGE.
        await switcher.set_selected_service('ollama')
        llm_without_tools.queued_frames.clear()
        prompt_callback([StringValue(value='Be concise.'), BoolValue(value=False)])
        await asyncio.sleep(0)

        self.assertEqual(  # noqa: PT009
            [type(frame) for frame in llm_without_tools.queued_frames],
            [LLMMessagesTransformFrame],
        )
        ollama_frame = cast(
            'LLMMessagesTransformFrame',
            llm_without_tools.queued_frames[0],
        )
        self.assertEqual(  # noqa: PT009
            ollama_frame.transform([{'role': 'user', 'content': 'Ping'}]),
            [
                {'role': 'system', 'content': 'Be concise.'},
                {'role': 'user', 'content': 'Ping'},
            ],
        )

    async def test_stale_tool_update_after_provider_switch_is_discarded(self) -> None:
        """Switching providers mid-connect must close the stale MCP client."""
        llm_a = RecordingLLM()
        llm_b = RecordingLLM()
        started = asyncio.Event()
        proceed = asyncio.Event()
        closed_clients: list[object] = []

        class _FakeMCPClient:
            async def close(self) -> None:
                closed_clients.append(self)

        fake_client = _FakeMCPClient()

        class _LLMSwitcher(UboSwitchService[LLMService[Any]]):
            def __init__(self) -> None:
                self._services = {'openai': llm_a, 'anthropic': llm_b}
                super().__init__(
                    client=cast('UboRPCClient', FakeClient()),
                    selector='state.assistant.selected_llm',
                )

            async def _get_combined_tools(
                self,
                llm_service: LLMService[Any],
                *,
                mcp_enabled: bool = True,
            ) -> CombinedTools:
                _ = llm_service, mcp_enabled
                started.set()
                await proceed.wait()
                return CombinedTools(
                    tools_schema=ToolsSchema(standard_tools=[]),
                    mcp_clients=[cast('Any', fake_client)],
                )

        switcher = _LLMSwitcher()
        await switcher.set_selected_service('openai')
        llm_a.queued_frames.clear()
        update_task = asyncio.create_task(
            switcher._update_llm_tools(  # noqa: SLF001
                service_id='openai',
                llm_service=llm_a,
            ),
        )
        await started.wait()

        await switcher.set_selected_service('anthropic')
        proceed.set()
        await update_task

        self.assertEqual(llm_a.queued_frames, [])  # noqa: PT009
        self.assertEqual(closed_clients, [fake_client])  # noqa: PT009
        self.assertEqual(switcher._mcp_clients, [])  # noqa: PT009, SLF001


if __name__ == '__main__':
    unittest.main()

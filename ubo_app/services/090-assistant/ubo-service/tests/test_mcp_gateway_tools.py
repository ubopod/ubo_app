"""The assistant's MCP gateway connection must recover from a gateway rebuild.

Toggling an MCP server makes the gateway restart its app, which ends every
client session. The assistant reconnects at the same moment; if that connection
lands on the dying server, nothing ever answers it. These tests drive the real
pipecat ``MCPClient`` path against an in-memory fake gateway that can hang,
answer, or report the session as terminated.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Literal

import anyio
import pytest
from mcp import types
from mcp.shared.exceptions import MCPError
from mcp.shared.message import SessionMessage
from pipecat.services.llm_service import LLMService
from pipecat.services.settings import LLMSettings

from ubo_assistant import tools
from ubo_assistant.tools import GatewaySession, create_combined_tools

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from anyio.streams.memory import (
        MemoryObjectReceiveStream,
        MemoryObjectSendStream,
    )

GatewayMode = Literal['answer', 'hang', 'terminated', 'not_found']
GATEWAY_TOOL = 'brave_web_search'
# Generous bound for a test that must *finish*; the bug made it hang forever.
TEST_DEADLINE_SECONDS = 10


def _result(request_id: types.RequestId, result: dict[str, object]) -> SessionMessage:
    return SessionMessage(
        types.JSONRPCResponse(jsonrpc='2.0', id=request_id, result=result),
    )


def _reply(request: types.JSONRPCRequest, mode: GatewayMode) -> SessionMessage:
    if request.method == 'initialize':
        return _result(
            request.id,
            {
                # The gateway's mcp 1.x server answers with a handshake-era
                # revision; mcp 2 clients reject the newer stateless ones here.
                'protocolVersion': '2025-11-25',
                'capabilities': {'tools': {}},
                'serverInfo': {'name': 'fake-gateway', 'version': '0'},
            },
        )
    if request.method == 'tools/list':
        return _result(
            request.id,
            {
                'tools': [
                    {
                        'name': GATEWAY_TOOL,
                        'description': 'Search the web.',
                        'inputSchema': {'type': 'object', 'properties': {}},
                    },
                ],
            },
        )
    if mode in ('terminated', 'not_found'):
        # What mcp's streamable HTTP client reports when the gateway answers
        # 404 for a session id it no longer knows: the gateway's own error, or
        # its stand-in when the 404 carries none.
        message = 'Session terminated' if mode == 'terminated' else 'Session not found'
        return SessionMessage(
            types.JSONRPCError(
                jsonrpc='2.0',
                id=request.id,
                error=types.ErrorData(code=32600, message=message),
            ),
        )
    return _result(
        request.id,
        {'content': [{'type': 'text', 'text': 'results'}], 'isError': False},
    )


async def _serve(
    requests: MemoryObjectReceiveStream[SessionMessage],
    replies: MemoryObjectSendStream[SessionMessage | Exception],
    mode: GatewayMode,
) -> None:
    async for message in requests:
        request = message.message
        if mode == 'hang' or not isinstance(request, types.JSONRPCRequest):
            continue
        await replies.send(_reply(request, mode))


@contextlib.asynccontextmanager
async def _fake_gateway(mode: GatewayMode) -> AsyncIterator[
    tuple[
        MemoryObjectReceiveStream[SessionMessage | Exception],
        MemoryObjectSendStream[SessionMessage],
    ]
]:
    replies_send, replies_receive = anyio.create_memory_object_stream[
        SessionMessage | Exception
    ](8)
    requests_send, requests_receive = anyio.create_memory_object_stream[
        SessionMessage
    ](8)
    async with anyio.create_task_group() as task_group:
        task_group.start_soon(_serve, requests_receive, replies_send, mode)
        try:
            yield replies_receive, requests_send
        finally:
            task_group.cancel_scope.cancel()


def _patch_transport(
    monkeypatch: pytest.MonkeyPatch,
    modes: list[GatewayMode],
) -> list[GatewayMode]:
    """Serve each new gateway connection with the next mode in ``modes``."""
    connections: list[GatewayMode] = []

    @contextlib.asynccontextmanager
    async def fake_streamable_http_transport(
        _params: object,
    ) -> AsyncIterator[
        tuple[
            MemoryObjectReceiveStream[SessionMessage | Exception],
            MemoryObjectSendStream[SessionMessage],
        ]
    ]:
        mode = modes[min(len(connections), len(modes) - 1)]
        connections.append(mode)
        async with _fake_gateway(mode) as (read_stream, write_stream):
            yield read_stream, write_stream

    monkeypatch.setattr(
        tools,
        '_streamable_http_transport',
        fake_streamable_http_transport,
    )
    return connections


@pytest.fixture(autouse=True)
def _fast_gateway_deadlines(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, 'GATEWAY_REQUEST_TIMEOUT_SECONDS', 0.2)
    monkeypatch.setattr(tools, 'GATEWAY_CONNECT_RETRY_DELAY_SECONDS', 0)


class _LLM(LLMService):
    """Bare LLM service that only needs to accept function registrations."""

    def __init__(self) -> None:
        super().__init__(settings=LLMSettings())


async def _combined_tool_names(
    on_session_lost: Callable[[], None] = lambda: None,
) -> tuple[list[str], tools.CombinedTools]:
    # `asyncio.timeout`, not `wait_for`: on Python 3.11 `wait_for` runs the
    # coroutine in a separate task, and the MCP client's anyio task groups must
    # be exited (`client.close()`) in the task that entered them.
    async with asyncio.timeout(TEST_DEADLINE_SECONDS):
        combined = await create_combined_tools(
            llm_service=_LLM(),
            gateway_url='http://localhost:4322/mcp',
            gateway_token='token',  # noqa: S106
            on_gateway_session_lost=on_session_lost,
        )
    names = [tool.name for tool in combined.tools_schema.standard_tools]
    return names, combined


async def test_hung_gateway_gives_up_instead_of_hanging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A gateway that never answers costs a few deadlines, not the assistant."""
    connections = _patch_transport(monkeypatch, ['hang'])

    names, combined = await _combined_tool_names()

    assert GATEWAY_TOOL not in names
    assert names  # the ubo standard tools are still offered
    assert combined.mcp_clients == []
    assert len(connections) == tools.GATEWAY_CONNECT_ATTEMPTS


async def test_retry_after_a_hung_connection_registers_gateway_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reported bug: the first reconnect lands on the dying gateway."""
    connections = _patch_transport(monkeypatch, ['hang', 'answer'])

    names, combined = await _combined_tool_names()

    assert GATEWAY_TOOL in names
    assert connections == ['hang', 'answer']
    for client in combined.mcp_clients:
        await client.close()


@pytest.mark.parametrize(
    ('mode', 'message'),
    [('terminated', 'Session terminated'), ('not_found', 'Session not found')],
)
async def test_terminated_session_reports_the_loss(
    mode: GatewayMode,
    message: str,
) -> None:
    """A dead session must trigger a refresh rather than fail every call."""
    lost: list[None] = []

    async with _fake_gateway(mode) as (read_stream, write_stream):
        session = GatewaySession(
            read_stream,
            write_stream,
            on_session_lost=lambda: lost.append(None),
        )
        async with session:
            await session.initialize()
            with pytest.raises(MCPError, match=message):
                await session.call_tool(GATEWAY_TOOL, {})

    assert lost == [None]


async def test_successful_tool_call_does_not_report_a_lost_session() -> None:
    """Only a terminated session triggers a refresh."""
    lost: list[None] = []

    async with _fake_gateway('answer') as (read_stream, write_stream):
        session = GatewaySession(
            read_stream,
            write_stream,
            on_session_lost=lambda: lost.append(None),
        )
        async with session:
            await session.initialize()
            result = await session.call_tool(GATEWAY_TOOL, {})

    assert not result.is_error
    assert lost == []


async def test_gateway_client_closes_transport_when_closed_from_another_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Closing from a different task than start() must tear down the transport."""
    closed = asyncio.Event()

    @contextlib.asynccontextmanager
    async def tracked_transport(
        _params: object,
    ) -> AsyncIterator[
        tuple[
            MemoryObjectReceiveStream[SessionMessage | Exception],
            MemoryObjectSendStream[SessionMessage],
        ]
    ]:
        try:
            async with _fake_gateway('answer') as streams:
                yield streams
        finally:
            closed.set()

    monkeypatch.setattr(tools, '_streamable_http_transport', tracked_transport)

    # Start in one task (which then exits), mirroring `_update_llm_tools`.
    combined = await asyncio.create_task(
        create_combined_tools(
            llm_service=_LLM(),
            gateway_url='http://localhost:4322/mcp',
            gateway_token='token',  # noqa: S106
            on_gateway_session_lost=lambda: None,
        ),
    )
    assert len(combined.mcp_clients) == 1
    assert not closed.is_set()

    # Close from a separate task, mirroring a subsequent refresh or cleanup().
    await asyncio.create_task(combined.mcp_clients[0].close())
    assert closed.is_set()


async def test_terminated_session_reports_loss_only_once() -> None:
    """Parallel tool calls against one dead session must trigger only one refresh."""
    lost: list[None] = []

    async with _fake_gateway('terminated') as (read_stream, write_stream):
        session = GatewaySession(
            read_stream,
            write_stream,
            on_session_lost=lambda: lost.append(None),
        )
        async with session:
            await session.initialize()
            results = await asyncio.gather(
                session.call_tool(GATEWAY_TOOL, {}),
                session.call_tool(GATEWAY_TOOL, {}),
                session.call_tool(GATEWAY_TOOL, {}),
                return_exceptions=True,
            )

    assert all(isinstance(result, MCPError) for result in results)
    assert lost == [None]

"""Tools management for the UBO Assistant service.

MCP servers are no longer connected to individually here. They live behind the
ubo MCP gateway (a separate service); the assistant connects to that single
gateway endpoint over Streamable HTTP and inherits whatever aggregated tools it
exposes.
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from loguru import logger
from mcp import ClientSession
from mcp.client.session_group import StreamableHttpParameters
from mcp.shared.exceptions import MCPError
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.services.mcp_service import (
    MCPClient,
    _connect_failure_cause,  # pyright: ignore[reportPrivateUsage]
    _streamable_http_transport,  # pyright: ignore[reportPrivateUsage]
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from mcp import types

    # mcp 2 types a session's streams with these protocols and exports them
    # from no public module.
    from mcp.shared._stream_protocols import ReadStream, WriteStream
    from mcp.shared.message import SessionMessage
    from pipecat.services.llm_service import LLMService

# Deadline for every request to the gateway, tool calls included. Listing tools
# goes through to every backend (often a `docker run` or `npx`), which takes up
# to ~20 s on a Pi 4, so this leaves headroom. Without a deadline, a request
# whose connection died is never answered: the mcp client drops transport
# errors instead of failing the pending request.
GATEWAY_REQUEST_TIMEOUT_SECONDS = 60.0
GATEWAY_CONNECT_ATTEMPTS = 3
GATEWAY_CONNECT_RETRY_DELAY_SECONDS = 2.0
# The gateway answers 404 for a session id it no longer knows. mcp's streamable
# HTTP client passes on the gateway's own JSON-RPC error ("Session not found")
# and uses "Session terminated" when the 404 carries none.
SESSION_LOST_MESSAGES = frozenset({'Session not found', 'Session terminated'})


class GatewaySession(ClientSession):
    """MCP session with a request deadline that reports when it has been ended."""

    def __init__(
        self,
        read_stream: ReadStream[SessionMessage | Exception],
        write_stream: WriteStream[SessionMessage],
        *,
        on_session_lost: Callable[[], None],
    ) -> None:
        """Initialize the session over the given transport streams."""
        super().__init__(
            read_stream,
            write_stream,
            read_timeout_seconds=GATEWAY_REQUEST_TIMEOUT_SECONDS,
        )
        self._on_session_lost = on_session_lost
        self._session_lost_reported = False

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *args: Any,  # noqa: ANN401 - forwarded unchanged to mcp
        **kwargs: Any,  # noqa: ANN401 - forwarded unchanged to mcp
    ) -> types.CallToolResult:
        """Call a tool, reporting a session the gateway has ended."""
        try:
            return await super().call_tool(name, arguments, *args, **kwargs)
        except MCPError as error:
            if (
                error.error.message in SESSION_LOST_MESSAGES
                and not self._session_lost_reported
            ):
                self._session_lost_reported = True
                self._on_session_lost()
            raise


class GatewayMCPClient(MCPClient):
    """Pipecat MCP client for the ubo gateway, using a ``GatewaySession``.

    Pipecat builds its ``ClientSession`` without a request deadline and offers
    no way to pass one, so ``_run_session`` mirrors pipecat's single-task
    session owner with ``GatewaySession`` swapped in. Keeping pipecat's
    ``start``/``close`` machinery intact ensures open and close run on the
    same task (as anyio requires) and ``close()`` actually tears down the
    transport across tasks.
    """

    def __init__(
        self,
        *,
        url: str,
        token: str,
        on_session_lost: Callable[[], None],
    ) -> None:
        """Initialize the client for the gateway at ``url``."""
        self._gateway_params = StreamableHttpParameters(
            url=url,
            headers={'Authorization': f'Bearer {token}'},
        )
        super().__init__(server_params=self._gateway_params)
        self._on_session_lost = on_session_lost

    async def _run_session(
        self,
        ready: asyncio.Future[Any],
        closing: asyncio.Event,
    ) -> None:
        """Own the gateway transport and session on one task until closed."""
        exit_stack = AsyncExitStack()
        await exit_stack.__aenter__()
        try:
            read_stream, write_stream = await exit_stack.enter_async_context(
                _streamable_http_transport(self._gateway_params),
            )
            session = await exit_stack.enter_async_context(
                GatewaySession(
                    read_stream,
                    write_stream,
                    on_session_lost=self._on_session_lost,
                ),
            )
            await session.initialize()
        except BaseException as raised:
            unwound: BaseException | None = None
            try:
                await exit_stack.aclose()
            except BaseException as exc:  # noqa: BLE001
                unwound = exc
            if not ready.cancelled():
                ready.set_exception(
                    _connect_failure_cause(unwound, raised)
                    or ConnectionError(f'{self} could not connect to the MCP gateway'),
                )
            if isinstance(raised, asyncio.CancelledError):
                raise
            return

        self._exit_stack = exit_stack
        self._active_session = session
        try:
            if ready.cancelled():
                return
            ready.set_result(None)
            await closing.wait()
        finally:
            self._active_session = None
            self._exit_stack = None
            await exit_stack.aclose()


@dataclass(frozen=True)
class CombinedTools:
    """Tools schema plus live MCP clients backing those tools."""

    tools_schema: ToolsSchema
    mcp_clients: list[MCPClient]


@dataclass(frozen=True)
class DeviceCommand:
    """One voice shortcut, as the LLM sees it.

    Mirrors the core's ``SpeechRecognitionCommandDescriptor``; kept as a plain
    dataclass so the tool schema doesn't depend on the gRPC bindings.
    """

    id: str
    label: str
    sample_phrases: tuple[str, ...] = ()


def _create_run_device_command_function(
    device_commands: Sequence[DeviceCommand],
) -> FunctionSchema:
    """Build the one generic tool that runs any configured voice shortcut.

    A single tool with an id enum, rather than one tool per command: the catalog
    is user-editable and can be long, and re-registering N handlers on every edit
    would be a lot of churn for no gain.
    """
    descriptions = '\n'.join(
        f'- {command.id}: {command.label}'
        + (
            f' (e.g. {", ".join(repr(p) for p in command.sample_phrases)})'
            if command.sample_phrases
            else ''
        )
        for command in device_commands
    )
    return FunctionSchema(
        name='run_device_command',
        description=(
            'Run one of the local commands the user has configured on their '
            'device. Use this when the user asks for something a local command '
            'already does, even if they phrased it differently.\n'
            f'Available commands:\n{descriptions}'
        ),
        properties={
            'command_id': {
                'type': 'string',
                'description': 'The id of the command to run.',
                'enum': [command.id for command in device_commands],
            },
        },
        required=['command_id'],
    )


def create_ubo_standard_tools(
    device_commands: Sequence[DeviceCommand] = (),
) -> ToolsSchema:
    """Create and return standard tools for the assistant.

    ``run_device_command`` is omitted entirely when no commands are configured —
    an enum with no members is not a usable schema.
    """
    draw_image_function = FunctionSchema(
        name='draw_image',
        description='Generate an image based on a text prompt.',
        properties={
            'prompt': {
                'type': 'string',
                'description': 'The text description to generate an image from.',
            },
        },
        required=['prompt'],
    )

    get_image_function = FunctionSchema(
        name='get_image',
        description='Take an image from the video stream and answer a question '
        'about it.',
        properties={
            'source': {
                'type': 'string',
                'description': 'The video stream source to take the image from. '
                'Camera captures the main camera stream, display captures what the '
                'user is seeing on their display.',
                'enum': ['camera', 'display'],
            },
            'prompt': {
                'type': 'string',
                'description': 'The question that is asked about the image.',
                'default': 'What do you see',
            },
        },
        required=['source', 'prompt'],
    )

    get_current_time_function = FunctionSchema(
        name='get_current_time',
        description='Get the current local time, date and timezone at the '
        "device's location. Always use this instead of guessing the time or "
        'date — the model has no clock.',
        properties={},
        required=[],
    )

    get_weather_function = FunctionSchema(
        name='get_weather',
        description="Get the current weather conditions at the device's "
        'location. Always use this instead of guessing the weather.',
        properties={},
        required=[],
    )

    set_location_function = FunctionSchema(
        name='set_location',
        description='Set the location of the device, when the user tells you '
        'where they are (e.g. "I live in Lisbon"). Supply the coordinates and '
        'IANA timezone you know for that city — do not ask the user for them.',
        properties={
            'city': {
                'type': 'string',
                'description': 'The city name, e.g. "Lisbon".',
            },
            'country': {
                'type': 'string',
                'description': 'The country name, e.g. "Portugal".',
            },
            'country_code': {
                'type': 'string',
                'description': 'The ISO 3166-1 alpha-2 country code, e.g. "PT". '
                'Used to resolve Automatic units of measurement (metric vs US '
                'customary) when the user has not picked one explicitly.',
            },
            'latitude': {
                'type': 'number',
                'description': 'Latitude in decimal degrees, e.g. 38.7223.',
            },
            'longitude': {
                'type': 'number',
                'description': 'Longitude in decimal degrees, e.g. -9.1393.',
            },
            'timezone': {
                'type': 'string',
                'description': 'IANA timezone name, e.g. "Europe/Lisbon".',
            },
        },
        required=[
            'city',
            'country',
            'country_code',
            'latitude',
            'longitude',
            'timezone',
        ],
    )

    standard_tools = [
        draw_image_function,
        get_image_function,
        get_current_time_function,
        get_weather_function,
        set_location_function,
    ]
    if device_commands:
        standard_tools.append(_create_run_device_command_function(device_commands))

    return ToolsSchema(standard_tools=standard_tools)


async def create_combined_tools(
    llm_service: LLMService,
    *,
    gateway_url: str | None = None,
    gateway_token: str | None = None,
    device_commands: Sequence[DeviceCommand] = (),
    on_gateway_session_lost: Callable[[], None],
) -> CombinedTools:
    """Create combined tools schema with standard and gateway-provided tools.

    The gateway connection is retried: an MCP server change makes the gateway
    restart, and a connection that lands on the server being shut down gets no
    answer until the request deadline expires.

    Args:
        llm_service: LLM service to register tools with.
        gateway_url: Streamable HTTP endpoint of the MCP gateway, or ``None`` to
            skip MCP tools (e.g. no servers enabled).
        gateway_token: Bearer token for the gateway.
        device_commands: The user's configured local commands, exposed as the
            ``run_device_command`` tool. Empty means the tool is omitted.
        on_gateway_session_lost: Called when a tool call finds that the gateway
            has ended the session, so the caller can reconnect and re-register.

    Returns:
        Tools schema with standard tools plus the gateway's aggregated tools, and
        the live gateway MCP client (empty if not connected).

    """
    ubo_standard_tools = create_ubo_standard_tools(device_commands)
    combined_tools = list(ubo_standard_tools.standard_tools)
    mcp_clients: list[MCPClient] = []

    if gateway_url and gateway_token:
        for attempt in range(1, GATEWAY_CONNECT_ATTEMPTS + 1):
            mcp_client = GatewayMCPClient(
                url=gateway_url,
                token=gateway_token,
                on_session_lost=on_gateway_session_lost,
            )
            try:
                await mcp_client.start()
                mcp_tools = await mcp_client.register_tools(llm_service)
            except asyncio.CancelledError:
                await mcp_client.close()
                raise
            except Exception:
                await mcp_client.close()
                logger.exception(
                    'Failed to connect to MCP gateway {extra}',
                    extra={
                        'attempt': attempt,
                        'attempts': GATEWAY_CONNECT_ATTEMPTS,
                    },
                )
                if attempt < GATEWAY_CONNECT_ATTEMPTS:
                    await asyncio.sleep(GATEWAY_CONNECT_RETRY_DELAY_SECONDS)
                continue
            combined_tools.extend(mcp_tools.standard_tools)
            mcp_clients.append(mcp_client)
            logger.info(
                'Registered MCP gateway tools {extra}',
                extra={
                    'tool_count': len(mcp_tools.standard_tools),
                    'tools': [tool.name for tool in mcp_tools.standard_tools],
                },
            )
            break

    return CombinedTools(
        tools_schema=ToolsSchema(standard_tools=combined_tools),
        mcp_clients=mcp_clients,
    )

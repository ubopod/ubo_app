"""One-shot LLM requests carry the test tool only when asked to.

Testing a model before it is saved sends one harmless tool, because live
conversations always send tools and some models reject them.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from pipecat.services.llm_service import FunctionCallParams, LLMService
from pipecat.services.settings import LLMSettings
from ubo_bindings.ubo.v1 import AssistantRunPipelineEvent

from ubo_assistant import request_handler


class _LLM(LLMService):
    """Bare LLM service that only needs to accept function registrations."""

    def __init__(self) -> None:
        super().__init__(settings=LLMSettings())


def test_requests_carry_no_tools_by_default() -> None:
    """Other one-shot requests are unchanged."""
    llm = _LLM()

    tools = request_handler._request_tools(  # noqa: SLF001
        AssistantRunPipelineEvent(text='hi'),
        llm,
    )

    assert tools.standard_tools == []
    assert not llm.has_function('check_connection')


async def test_the_test_tool_is_sent_and_answers_ok() -> None:
    """The tool is offered, and a model that calls it gets a reply."""
    llm = _LLM()

    tools = request_handler._request_tools(  # noqa: SLF001
        AssistantRunPipelineEvent(text='hi', include_test_tool=True),
        llm,
    )

    assert [tool.name for tool in tools.standard_tools] == ['check_connection']
    assert llm.has_function('check_connection')

    results: list[object] = []

    async def result_callback(result: object, **_: object) -> None:
        results.append(result)

    await request_handler._answer_test_tool(  # noqa: SLF001
        cast('FunctionCallParams', SimpleNamespace(result_callback=result_callback)),
    )

    assert results == ['ok']

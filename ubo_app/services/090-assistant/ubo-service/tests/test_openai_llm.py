# ruff: noqa: PT009
"""Tests for the OpenAI LLM service shared by both pipelines."""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from typing import Any, cast

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.openai.responses.llm import OpenAIResponsesHttpLLMService

from ubo_assistant.openai_llm import create_openai_service
from ubo_assistant.request_providers import _construct_cloud_llm
from ubo_assistant.ubo_llm import UboLLMService


def _request(model: str) -> dict[str, Any]:
    """Build the Responses API request sent for a one-tool conversation."""
    service = create_openai_service(api_key='key', model=model)
    context = LLMContext(
        cast('Any', [{'role': 'user', 'content': 'What time is it?'}]),
        tools=ToolsSchema(
            standard_tools=[
                FunctionSchema(
                    name='get_current_time',
                    description='Get the current time.',
                    properties={},
                    required=[],
                ),
            ],
        ),
    )
    invocation = asyncio.run(
        service.get_llm_adapter().get_llm_invocation_params(context),
    )
    return service._build_response_params(invocation)  # noqa: SLF001


class RequestTests(unittest.TestCase):
    """Requests go to the Responses API with tools and a reasoning effort."""

    def test_reasoning_model_gets_tools_and_lowest_effort(self) -> None:
        """gpt-6-luna rejected tools with reasoning on Chat Completions."""
        params = _request('gpt-6-luna')

        self.assertEqual(params['model'], 'gpt-6-luna')
        self.assertEqual(
            [tool['name'] for tool in params['tools']],
            ['get_current_time'],
        )
        self.assertEqual(params['reasoning'], {'effort': 'none'})

    def test_model_without_reasoning_gets_no_reasoning_setting(self) -> None:
        """gpt-4o, the default, can't reason, so nothing is sent for it."""
        params = _request('gpt-4o')

        self.assertNotIn('reasoning', params)
        self.assertEqual(
            [tool['name'] for tool in params['tools']],
            ['get_current_time'],
        )


class CreateServiceTests(unittest.TestCase):
    """Both pipelines create the service the same way."""

    def test_one_shot_requests_use_the_responses_api(self) -> None:
        """One-shot requests, including the custom model test, use it."""
        service = _construct_cloud_llm('openai', 'gpt-6-luna', 'key')

        if not isinstance(service, OpenAIResponsesHttpLLMService):
            self.fail(f'expected OpenAIResponsesHttpLLMService, got {service!r}')
        self.assertEqual(service._settings.model, 'gpt-6-luna')  # noqa: SLF001

    def test_live_conversations_use_the_responses_api(self) -> None:
        """Live conversations use it."""
        llm = SimpleNamespace(
            _config=SimpleNamespace(openai_api_key='key'),
            _resolve_model=lambda _service_id: 'gpt-6-luna',
        )

        service = UboLLMService._create_openai_service(  # noqa: SLF001
            cast('UboLLMService', llm),
        )

        if not isinstance(service, OpenAIResponsesHttpLLMService):
            self.fail(f'expected OpenAIResponsesHttpLLMService, got {service!r}')
        self.assertEqual(service._settings.model, 'gpt-6-luna')  # noqa: SLF001


if __name__ == '__main__':
    unittest.main()

# ruff: noqa: PT009
"""Tests for the Anthropic LLM service shared by both pipelines."""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from typing import Any, cast

from pipecat.adapters.llm.services.anthropic_adapter import AnthropicLLMAdapter
from pipecat.processors.aggregators.llm_context import (
    LLMContext,
    LLMSpecificMessage,
)
from pipecat.services.anthropic.llm import AnthropicLLMService

from ubo_assistant.anthropic_llm import create_anthropic_service
from ubo_assistant.request_providers import _construct_cloud_llm
from ubo_assistant.ubo_llm import UboLLMService


def _convert(*messages: object) -> list[Any]:
    """Convert a conversation to what is sent to Anthropic."""
    params = asyncio.run(
        AnthropicLLMAdapter().get_llm_invocation_params(
            LLMContext(cast('Any', list(messages))),
            enable_prompt_caching=False,
        ),
    )
    return list(params['messages'])


def _thought(text: str) -> LLMSpecificMessage:
    """Build a thought as pipecat's assistant aggregator stores it."""
    return LLMSpecificMessage(
        llm='anthropic',
        message={'type': 'thought', 'text': text, 'signature': 'signature'},
    )


class ThinkingBlockTests(unittest.TestCase):
    """Thinking blocks go back to Claude unchanged.

    Pipecat 1.4.0 dropped the ``role`` of a thinking block with no text, which
    failed the next request; pipecat fixed it, and these guard against a
    regression.
    """

    def test_empty_thinking_block_is_sent_back_before_the_reply(self) -> None:
        """The next turn must not fail, and must include the block."""
        messages = _convert(
            {'role': 'user', 'content': 'Hi'},
            _thought(''),
            {'role': 'assistant', 'content': 'Hello'},
            {'role': 'user', 'content': 'And again'},
        )

        self.assertEqual(
            [message['role'] for message in messages],
            ['user', 'assistant', 'user'],
        )
        self.assertEqual(
            messages[1]['content'],
            [
                {'type': 'thinking', 'thinking': '', 'signature': 'signature'},
                {'type': 'text', 'text': 'Hello'},
            ],
        )

    def test_empty_thinking_block_is_sent_back_before_its_tool_call(self) -> None:
        """A tool result must follow the same message that led to the call."""
        messages = _convert(
            {'role': 'user', 'content': 'Weather?'},
            _thought(''),
            {
                'role': 'assistant',
                'tool_calls': [
                    {
                        'id': 'call',
                        'type': 'function',
                        'function': {'name': 'get_weather', 'arguments': '{}'},
                    },
                ],
            },
            {'role': 'tool', 'tool_call_id': 'call', 'content': 'Sunny'},
        )

        self.assertEqual(
            [message['role'] for message in messages],
            ['user', 'assistant', 'user'],
        )
        self.assertEqual(
            [block['type'] for block in messages[1]['content']],
            ['thinking', 'tool_use'],
        )
        self.assertEqual(messages[2]['content'][0]['type'], 'tool_result')

    def test_thinking_block_with_text_is_unchanged(self) -> None:
        """Blocks that pipecat already handles keep working."""
        messages = _convert(
            {'role': 'user', 'content': 'Hi'},
            _thought('Some thinking'),
            {'role': 'assistant', 'content': 'Hello'},
        )

        self.assertEqual(
            messages[1]['content'][0],
            {
                'type': 'thinking',
                'thinking': 'Some thinking',
                'signature': 'signature',
            },
        )


class CreateServiceTests(unittest.TestCase):
    """Both pipelines create the service the same way."""

    def test_only_models_that_need_it_run_at_low_effort(self) -> None:
        """Other models use their default, and Claude Haiku 4.5 rejects effort.

        Claude Haiku 4.5 is no longer on the model list, but a one-shot request
        can still ask for it. Pipecat would send Claude Haiku 5.5 ``low``.
        """
        for model, effort, provider_default in (
            ('claude-sonnet-5-5', 'low', False),
            ('claude-haiku-5-5', None, True),
            ('claude-haiku-4-5', None, True),
            ('claude-opus-4-7', None, True),
        ):
            with self.subTest(model=model):
                service = create_anthropic_service(api_key='key', model=model)
                settings = service._settings  # noqa: SLF001

                self.assertEqual(settings.model, model)
                self.assertEqual(settings.effort, effort)
                self.assertEqual(
                    settings.use_provider_thinking_default,
                    provider_default,
                )

    def test_one_shot_requests_use_our_service(self) -> None:
        """One-shot requests get the same settings."""
        service = _construct_cloud_llm('anthropic', 'claude-sonnet-5-5', 'key')

        if not isinstance(service, AnthropicLLMService):
            self.fail(f'expected AnthropicLLMService, got {service!r}')
        self.assertEqual(service._settings.effort, 'low')  # noqa: SLF001

    def test_live_conversations_use_our_service(self) -> None:
        """Live conversations get the same settings."""
        llm = SimpleNamespace(
            _config=SimpleNamespace(anthropic_api_key='key'),
            _resolve_model=lambda _service_id: 'claude-sonnet-5-5',
        )

        service = UboLLMService._create_anthropic_service(  # noqa: SLF001
            cast('UboLLMService', llm),
        )

        if not isinstance(service, AnthropicLLMService):
            self.fail(f'expected AnthropicLLMService, got {service!r}')
        self.assertEqual(service._settings.effort, 'low')  # noqa: SLF001


if __name__ == '__main__':
    unittest.main()

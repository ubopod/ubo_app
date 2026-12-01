"""Anthropic LLM service shared by the live and one-shot pipelines."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pipecat.adapters.services.anthropic_adapter import AnthropicLLMAdapter
from pipecat.services.anthropic.llm import AnthropicLLMService

if TYPE_CHECKING:
    from anthropic.types.message_param import MessageParam
    from pipecat.processors.aggregators.llm_context import LLMSpecificMessage


# Models that run at low effort, to keep voice replies quick. Their default is
# ``high``, which sometimes thinks before answering a simple question. Effort is
# set per model because some, such as Claude Haiku 4.5, reject it. Claude Haiku
# 5.5 isn't included: ``low`` was no faster there than its default, ``medium``,
# and makes it more likely to skip a search it needs.
_LOW_EFFORT_MODELS = frozenset({'claude-sonnet-5-5'})


class UboAnthropicLLMAdapter(AnthropicLLMAdapter):
    """Anthropic adapter that can send back thinking blocks with no text.

    Current Claude models leave a thinking block's text empty by default, and
    need the block back unchanged, with its signature. Pipecat 1.4.0 only
    rebuilds blocks that have text. It sends the others on as they were stored,
    without a ``role``, so the next request fails with ``KeyError: 'role'``.
    """

    def _from_anthropic_specific_message(
        self,
        message: LLMSpecificMessage,
    ) -> MessageParam:
        thought = message.message
        if (
            isinstance(thought, dict)
            and thought.get('type') == 'thought'
            and not thought.get('text')
            and (signature := thought.get('signature'))
        ):
            return {
                'role': 'assistant',
                'content': [
                    {'type': 'thinking', 'thinking': '', 'signature': signature},
                ],
            }
        return super()._from_anthropic_specific_message(message)


class UboAnthropicLLMService(AnthropicLLMService):
    """Anthropic LLM service that uses ``UboAnthropicLLMAdapter``."""

    adapter_class = UboAnthropicLLMAdapter


def create_anthropic_service(*, api_key: str, model: str) -> UboAnthropicLLMService:
    """Create an Anthropic LLM service for *model*."""
    return UboAnthropicLLMService(
        api_key=api_key,
        settings=UboAnthropicLLMService.Settings(
            model=model,
            extra={'output_config': {'effort': 'low'}}
            if model in _LOW_EFFORT_MODELS
            else {},
        ),
    )

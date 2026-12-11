"""Anthropic LLM service shared by the live and one-shot pipelines."""

from __future__ import annotations

from pipecat.services.anthropic.llm import AnthropicLLMService

# Models that run at low effort, to keep voice replies quick. Their default is
# ``high``, which sometimes thinks before answering a simple question. Effort is
# set per model because some, such as Claude Haiku 4.5, reject it. Claude Haiku
# 5.5 isn't included: ``low`` was no faster there than its default, ``medium``,
# and makes it more likely to skip a search it needs.
_LOW_EFFORT_MODELS = frozenset({'claude-sonnet-5-5'})


def create_anthropic_service(*, api_key: str, model: str) -> AnthropicLLMService:
    """Create an Anthropic LLM service for *model*.

    Every other model runs at Anthropic's default: pipecat would otherwise send
    its own low-latency thinking default (``effort="low"`` for Claude Haiku 5.5).
    """
    if model in _LOW_EFFORT_MODELS:
        settings = AnthropicLLMService.Settings(model=model, effort='low')
    else:
        settings = AnthropicLLMService.Settings(
            model=model,
            use_provider_thinking_default=True,
        )
    return AnthropicLLMService(api_key=api_key, settings=settings)

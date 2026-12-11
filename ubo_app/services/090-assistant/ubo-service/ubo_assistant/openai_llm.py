"""OpenAI LLM service shared by the live and one-shot pipelines."""

from __future__ import annotations

from pipecat.services.openai.responses.llm import OpenAIResponsesHttpLLMService


def create_openai_service(*, api_key: str, model: str) -> OpenAIResponsesHttpLLMService:
    """Create an OpenAI LLM service for *model* on the Responses API.

    Newer OpenAI models reject function tools together with reasoning on Chat
    Completions (``/v1/chat/completions``); the Responses API accepts both. The
    HTTP variant is used because each request carries the whole conversation,
    like Chat Completions did, so switching providers or models mid-conversation
    needs no server-side state. Reasoning is left unconfigured: pipecat sends
    each model it lists its lowest effort, and other models run at OpenAI's
    default.
    """
    return OpenAIResponsesHttpLLMService(
        api_key=api_key,
        settings=OpenAIResponsesHttpLLMService.Settings(model=model),
    )

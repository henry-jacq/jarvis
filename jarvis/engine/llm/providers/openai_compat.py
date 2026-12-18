import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from jarvis.engine.llm.base import LLMProvider, LLMRequest
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("openai")
class OpenAICompatibleProvider(LLMProvider):
    """
    OpenAI Chat Completions protocol (`POST {base_url}/chat/completions`), on Pydantic AI's
    `OpenAIChatModel`.

    Covers OpenAI itself plus every OpenAI-compatible endpoint: Groq, OpenRouter,
    DeepSeek, Mistral, Together, xAI, Azure-style gateways, LM Studio, vLLM,
    llama.cpp server, Ollama's `/v1` endpoint, etc.

    Options:
      max_tokens_param: "max_tokens" (default) or "max_completion_tokens"
      send_temperature: bool, default True (some reasoning models reject it)
      native_tools: bool, default True (False: agents use text directives)
      max_retries: int, default 0
    """

    default_base_url = "https://api.openai.com/v1"

    def build_model(self, request: LLMRequest, http_client: httpx2.AsyncClient) -> Model:
        uses_completion_param = self.config.options.get("max_tokens_param", "max_tokens") == "max_completion_tokens"
        return OpenAIChatModel(
            self.resolve_model(request),
            provider=OpenAIProvider(
                base_url=self.config.base_url,
                # The SDK refuses to start without a key; local servers accept any value.
                api_key=self.config.api_key or "not-needed",
                http_client=http_client,
            ),
            profile={"openai_chat_supports_max_completion_tokens": uses_completion_param},
            settings=self.model_settings(request),
        )

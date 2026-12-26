from typing import ClassVar

import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider as PydanticOllamaProvider
from pydantic_ai.settings import ModelSettings

from jarvis.engine.llm.base import LLMProvider, LLMRequest
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("ollama")
class OllamaProvider(LLMProvider):
    """Ollama (local or remote) through its OpenAI-compatible `/v1` API, on Pydantic AI.

    `base_url` is the server root (http://localhost:11434); `/v1` is added here.

    Structured output (such as the assistant's `Intent`) is sent as a JSON schema that Ollama
    enforces while generating. Asked to call an output tool instead, small local models such as
    llama3.2 write their own function-call JSON, which fails validation.

    Every request is capped at `default_max_tokens` unless it sets its own limit. Ollama has
    none: a model that starts looping keeps generating, even after the caller hangs up, and
    blocks every later request until the server is stopped.
    """

    default_base_url = "http://localhost:11434"
    default_max_tokens: ClassVar[int] = 1024

    def build_model(self, request: LLMRequest, http_client: httpx2.AsyncClient) -> Model:
        root = (self.config.base_url or self.default_base_url).rstrip("/")
        if not root.endswith("/v1"):
            root += "/v1"
        return OpenAIChatModel(
            self.resolve_model(request),
            provider=PydanticOllamaProvider(base_url=root, api_key=self.config.api_key, http_client=http_client),
            profile={"openai_chat_supports_max_completion_tokens": False, "default_structured_output_mode": "native"},
            settings=self.model_settings(request),
        )

    def model_settings(self, request: LLMRequest) -> ModelSettings:
        settings = super().model_settings(request)
        settings.setdefault("max_tokens", self.default_max_tokens)
        return settings

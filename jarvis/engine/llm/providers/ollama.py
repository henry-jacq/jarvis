import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider as PydanticOllamaProvider

from jarvis.engine.llm.base import LLMProvider, LLMRequest
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("ollama")
class OllamaProvider(LLMProvider):
    """Ollama (local or remote) through its OpenAI-compatible `/v1` API, on Pydantic AI.

    `base_url` is the server root (http://localhost:11434); `/v1` is added here.
    """

    default_base_url = "http://localhost:11434"

    def build_model(self, request: LLMRequest, http_client: httpx2.AsyncClient) -> Model:
        root = (self.config.base_url or self.default_base_url).rstrip("/")
        if not root.endswith("/v1"):
            root += "/v1"
        return OpenAIChatModel(
            self.resolve_model(request),
            provider=PydanticOllamaProvider(base_url=root, api_key=self.config.api_key, http_client=http_client),
            profile={"openai_chat_supports_max_completion_tokens": False},
            settings=self.model_settings(request),
        )

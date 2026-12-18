import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from jarvis.engine.llm.base import LLMProvider, LLMRequest
from jarvis.engine.llm.registry import register_provider_type

_DEFAULT_API_ROOT = "https://generativelanguage.googleapis.com"


@register_provider_type("gemini")
class GeminiProvider(LLMProvider):
    """Google Gemini API through Pydantic AI's `GoogleModel` (google-genai SDK underneath)."""

    default_base_url = f"{_DEFAULT_API_ROOT}/v1beta"
    requires_api_key = True

    def build_model(self, request: LLMRequest, http_client: httpx2.AsyncClient) -> Model:
        # The SDK adds the API version itself; accept base URLs written with or without it.
        root = (self.config.base_url or _DEFAULT_API_ROOT).rstrip("/")
        for suffix in ("/v1beta", "/v1"):
            root = root.removesuffix(suffix)
        settings = self.model_settings(request)
        settings.pop("extra_body", None)  # not supported by the Google SDK
        return GoogleModel(
            self.resolve_model(request),
            provider=GoogleProvider(
                api_key=self.config.api_key,
                http_client=http_client,
                base_url=None if root == _DEFAULT_API_ROOT else root,
            ),
            settings=settings,
        )

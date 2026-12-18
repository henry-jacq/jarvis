import httpx2
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.providers.anthropic import AnthropicProvider as PydanticAnthropicProvider

from jarvis.engine.llm.base import LLMProvider, LLMRequest
from jarvis.engine.llm.registry import register_provider_type

# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
_FALLBACK_CAPABLE = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


@register_provider_type("anthropic")
class AnthropicProvider(LLMProvider):
    """
    Anthropic Claude through Pydantic AI's `AnthropicModel` (official `anthropic` SDK underneath).

    Options:
      effort: "low" | "medium" | "high" | "xhigh" | "max"
      refusal_fallbacks: bool, default True  (server-side fallback on safety refusals)
      send_temperature: bool, default False  (current Claude models reject sampling params)
      max_tokens: int, default 16000
      max_retries: int, default 2
    """

    default_base_url = None  # SDK default (or ANTHROPIC_BASE_URL)
    default_max_retries = 2

    def model_settings(self, request: LLMRequest) -> AnthropicModelSettings:
        opts = self.config.options
        settings: AnthropicModelSettings = dict(super().model_settings(request))  # type: ignore[assignment]
        if not opts.get("send_temperature", False):
            settings.pop("temperature", None)
        settings["max_tokens"] = request.max_tokens or opts.get("max_tokens", 16000)
        if opts.get("effort"):
            settings["anthropic_effort"] = opts["effort"]
        if opts.get("refusal_fallbacks", True) and self.resolve_model(request) in _FALLBACK_CAPABLE:
            settings["anthropic_betas"] = [_FALLBACK_BETA]
            settings["extra_body"] = {"fallbacks": "default", **settings.get("extra_body", {})}
        return settings

    def build_model(self, request: LLMRequest, http_client: httpx2.AsyncClient) -> Model:
        return AnthropicModel(
            self.resolve_model(request),
            provider=PydanticAnthropicProvider(
                api_key=self.config.api_key, base_url=self.config.base_url, http_client=http_client
            ),
            settings=self.model_settings(request),
        )

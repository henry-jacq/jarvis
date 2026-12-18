from typing import Any, Dict, Optional

from jarvis.engine.llm.base import LLMProvider, LLMRequest, LLMResponse, LLMProviderError, ProviderConfig
from jarvis.engine.llm.registry import register_provider_type

# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
_FALLBACK_CAPABLE = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


@register_provider_type("anthropic")
class AnthropicProvider(LLMProvider):
    """
    Anthropic Claude via the official `anthropic` Python SDK (installed on demand:
    `pip install anthropic`).

    Options:
      effort: "low" | "medium" | "high" | "xhigh" | "max"  (sent as output_config.effort)
      refusal_fallbacks: bool, default True  (server-side fallback on safety refusals)
      send_temperature: bool, default False  (current Claude models reject sampling params)
      max_retries: int, default 2
    """

    default_base_url = None  # SDK default (or ANTHROPIC_BASE_URL)

    def __init__(self, config: ProviderConfig, client: Any = None):
        super().__init__(config)
        self._client = client

    @property
    def client(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as e:
                raise LLMProviderError(
                    "The 'anthropic' package is required for Anthropic providers: pip install anthropic",
                    provider=self.config.name,
                ) from e
            kwargs: Dict[str, Any] = {
                "timeout": self.config.timeout,
                "max_retries": self.config.options.get("max_retries", 2),
            }
            if self.config.api_key:
                kwargs["api_key"] = self.config.api_key
            if self.config.base_url:
                kwargs["base_url"] = self.config.base_url
            if self.config.headers:
                kwargs["default_headers"] = self.config.headers
            self._client = anthropic.Anthropic(**kwargs)
        return self._client

    def generate(self, request: LLMRequest) -> LLMResponse:
        model = self.resolve_model(request)
        opts = self.config.options

        params: Dict[str, Any] = {
            "model": model,
            "max_tokens": request.max_tokens or opts.get("max_tokens", 16000),
            "messages": request.chat_messages(),
        }
        if request.system_prompt:
            params["system"] = request.system_prompt
        if request.stop:
            params["stop_sequences"] = request.stop
        if request.temperature is not None and opts.get("send_temperature", False):
            params["temperature"] = request.temperature
        if opts.get("effort"):
            params["output_config"] = {"effort": opts["effort"]}
        params.update(request.extra)

        use_fallbacks = opts.get("refusal_fallbacks", True) and model in _FALLBACK_CAPABLE

        try:
            if use_fallbacks:
                message = self.client.beta.messages.create(
                    betas=[_FALLBACK_BETA], fallbacks="default", **params
                )
            else:
                message = self.client.messages.create(**params)
        except LLMProviderError:
            raise
        except Exception as e:  # anthropic.APIError hierarchy; SDK already retried 429/5xx/connection errors
            status: Optional[int] = getattr(e, "status_code", None)
            raise LLMProviderError(f"{self.config.name}: {type(e).__name__}: {e}",
                                   provider=self.config.name, status_code=status) from e

        text = "".join(getattr(b, "text", "") for b in message.content if getattr(b, "type", None) == "text")
        usage = getattr(message, "usage", None)

        return LLMResponse(
            text=text,
            provider=self.config.name,
            model=getattr(message, "model", model),
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            stop_reason=getattr(message, "stop_reason", None),
            raw=message.to_dict() if hasattr(message, "to_dict") else None,
        )

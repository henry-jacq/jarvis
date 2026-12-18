"""
Pluggable LLM provider layer.

    from jarvis.engine.llm import generate, LLMRequest
    resp = generate("anthropic", LLMRequest(prompt="Hi", model="claude-opus-5-5"))

Add a new protocol by subclassing LLMProvider and decorating it with
@register_provider_type("name"); add a new endpoint for an existing protocol
via llm_providers.json (see llm_providers.example.json).
"""
from typing import Any, Dict, Optional

from jarvis.engine.llm.base import LLMProvider, LLMProviderError, LLMRequest, LLMResponse, ProviderConfig
from jarvis.engine.llm.registry import (
    generate,
    get_provider,
    get_provider_configs,
    list_provider_types,
    list_providers,
    register_provider,
    register_provider_type,
    reload_providers,
)


class UnifiedLLMProvider:
    """
    Backward-compatible facade used by the executors. Delegates to the registry
    and returns the legacy dict shape.
    """

    def __init__(self, provider: str = "ollama", model_name: Optional[str] = None,
                 temperature: Optional[float] = 0.7, max_tokens: Optional[int] = None):
        self.provider = (provider or "ollama").lower()
        self.model_name = model_name
        self.temperature = temperature
        self.max_tokens = max_tokens

    def generate(self, prompt: str, system_prompt: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
        request = LLMRequest(
            prompt=prompt,
            system_prompt=system_prompt,
            model=self.model_name,
            temperature=self.temperature,
            max_tokens=kwargs.pop("max_tokens", self.max_tokens),
            stop=kwargs.pop("stop", None),
            extra=kwargs,
        )
        return generate(self.provider, request).to_dict()


__all__ = [
    "LLMProvider", "LLMProviderError", "LLMRequest", "LLMResponse", "ProviderConfig",
    "UnifiedLLMProvider", "generate", "get_provider", "get_provider_configs",
    "list_provider_types", "list_providers", "register_provider", "register_provider_type",
    "reload_providers",
]

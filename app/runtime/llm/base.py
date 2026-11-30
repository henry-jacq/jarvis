"""
Core abstractions for pluggable LLM providers.

A provider *type* (e.g. "openai", "anthropic", "ollama") is a class that knows how
to talk to one wire protocol. A provider *instance* is a named configuration of a
type (e.g. "groq" = type "openai" + Groq's base URL + GROQ_API_KEY). Agents refer
to provider instances by name via `AgentVersion.model_provider`.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from typing import Any, ClassVar, Dict, List, Optional

import httpx


class LLMProviderError(Exception):
    """Raised when a provider cannot produce a completion (network, auth, HTTP, config)."""

    def __init__(self, message: str, provider: Optional[str] = None, status_code: Optional[int] = None):
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


@dataclass
class ProviderConfig:
    """Configuration for one named provider instance."""
    name: str
    type: str
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    default_model: Optional[str] = None
    timeout: float = 60.0
    headers: Dict[str, str] = field(default_factory=dict)
    # Provider-specific knobs (e.g. {"max_tokens_param": "max_completion_tokens"})
    options: Dict[str, Any] = field(default_factory=dict)

    def redacted(self) -> Dict[str, Any]:
        data = asdict(self)
        data["api_key"] = "***" if self.api_key else None
        data["headers"] = {k: "***" for k in self.headers}
        return data


@dataclass
class LLMRequest:
    prompt: str
    system_prompt: Optional[str] = None
    model: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    stop: Optional[List[str]] = None
    # Optional full chat history ([{"role": "user"|"assistant", "content": "..."}]).
    # When provided it is used instead of `prompt`.
    messages: Optional[List[Dict[str, str]]] = None
    # Free-form extra body fields merged into the provider request.
    extra: Dict[str, Any] = field(default_factory=dict)

    def chat_messages(self) -> List[Dict[str, str]]:
        if self.messages:
            return list(self.messages)
        return [{"role": "user", "content": self.prompt}]


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: Optional[str] = None
    # Set when this response came from the fallback provider instead of the requested one.
    fallback_reason: Optional[str] = None
    raw: Optional[Dict[str, Any]] = field(default=None, repr=False)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def to_dict(self) -> Dict[str, Any]:
        """Legacy dict shape consumed by the executors."""
        data = {
            "text": self.text,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "provider": self.provider,
            "model": self.model,
            "stop_reason": self.stop_reason,
        }
        if self.fallback_reason:
            data["fallback_reason"] = self.fallback_reason
        return data


class LLMProvider(ABC):
    """Base class for all provider types. Subclass, then register with `@register_provider_type`."""

    type_name: ClassVar[str] = ""
    # Defaults used when a provider instance of this type does not override them.
    default_base_url: ClassVar[Optional[str]] = None
    requires_api_key: ClassVar[bool] = False

    def __init__(self, config: ProviderConfig):
        self.config = config
        if not self.config.base_url:
            self.config.base_url = self.default_base_url
        if self.requires_api_key and not self.config.api_key:
            raise LLMProviderError(
                f"Provider '{config.name}' (type '{self.type_name}') requires an API key.",
                provider=config.name,
            )

    @abstractmethod
    def generate(self, request: LLMRequest) -> LLMResponse:
        ...

    # ── helpers ──────────────────────────────────────────────────────────

    def resolve_model(self, request: LLMRequest) -> str:
        model = request.model or self.config.default_model
        if not model:
            raise LLMProviderError(
                f"No model specified for provider '{self.config.name}' and no default_model configured.",
                provider=self.config.name,
            )
        return model

    def _url(self, path: str) -> str:
        if not self.config.base_url:
            raise LLMProviderError(f"Provider '{self.config.name}' has no base_url.", provider=self.config.name)
        return f"{self.config.base_url.rstrip('/')}/{path.lstrip('/')}"

    def _post_json(self, path: str, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None,
                   params: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        url = self._url(path)
        merged_headers = {"Content-Type": "application/json", **self.config.headers, **(headers or {})}
        try:
            with httpx.Client(timeout=self.config.timeout) as client:
                resp = client.post(url, json=payload, headers=merged_headers, params=params)
        except httpx.HTTPError as e:
            raise LLMProviderError(f"{self.config.name}: request to {url} failed: {e}", provider=self.config.name) from e

        if resp.status_code >= 400:
            body = resp.text[:500]
            raise LLMProviderError(
                f"{self.config.name}: HTTP {resp.status_code} from {url}: {body}",
                provider=self.config.name,
                status_code=resp.status_code,
            )
        try:
            return resp.json()
        except ValueError as e:
            raise LLMProviderError(f"{self.config.name}: invalid JSON response", provider=self.config.name) from e

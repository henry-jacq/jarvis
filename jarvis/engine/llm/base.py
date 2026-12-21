"""
Core abstractions for pluggable LLM providers, running on Pydantic AI.

A provider *type* (e.g. "openai", "anthropic", "ollama") is a class that builds a
Pydantic AI `Model` for one wire protocol. A provider *instance* is a named
configuration of a type (e.g. "groq" = type "openai" + Groq's base URL + GROQ_API_KEY).
Agents refer to provider instances by name via `AgentVersion.model_provider`.

Built-in types implement `build_model()`; `generate()` (plain text) and `request()`
(Pydantic AI messages, with native tool calling) come for free. A plugin type may
instead override `generate()` alone: it then works for text but has no native tool
calling, and agents using it fall back to text directives.
"""
import asyncio
import concurrent.futures
from contextlib import AsyncExitStack
from dataclasses import dataclass, field, asdict
from typing import Any, ClassVar, Coroutine, Dict, List, Optional, Sequence, TypeVar

import httpx2
from pydantic_ai.direct import model_request
from pydantic_ai.retries import AsyncHTTPX2TenacityTransport, RetryConfig, wait_retry_after
from tenacity import retry_if_exception_type, stop_after_attempt, wait_exponential
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError, UserError
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import ToolDefinition

T = TypeVar("T")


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


def run_sync(coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine from synchronous engine code (worker threads, sync endpoints)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # Called from inside an event loop: run on a private loop in another thread.
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def to_messages(request: LLMRequest) -> List[ModelMessage]:
    """An LLMRequest (system prompt plus prompt or chat history) as Pydantic AI messages."""
    messages: List[ModelMessage] = []
    pending: list = [SystemPromptPart(request.system_prompt)] if request.system_prompt else []
    for msg in request.chat_messages():
        if msg.get("role") == "assistant":
            if pending:
                messages.append(ModelRequest(parts=pending))
                pending = []
            messages.append(ModelResponse(parts=[TextPart(msg.get("content", ""))]))
        else:
            pending.append(UserPromptPart(msg.get("content", "")))
    if pending:
        messages.append(ModelRequest(parts=pending))
    return messages


def response_text(response: ModelResponse) -> str:
    return "".join(part.content for part in response.parts if isinstance(part, TextPart))


def response_stop_reason(response: ModelResponse) -> Optional[str]:
    """The provider's own stop reason ("stop", "end_turn", "STOP", ...), as before Pydantic AI."""
    details = response.provider_details or {}
    return details.get("finish_reason") or response.finish_reason


class LLMProvider:
    """Base class for all provider types. Subclass, then register with `@register_provider_type`.

    Implement `build_model()` (preferred: native tool calling, fallback models) or
    override `generate()` for a text-only provider.
    """

    type_name: ClassVar[str] = ""
    # Defaults used when a provider instance of this type does not override them.
    default_base_url: ClassVar[Optional[str]] = None
    requires_api_key: ClassVar[bool] = False
    # SDK retries per request; the registry's fallback provider handles what remains.
    default_max_retries: ClassVar[int] = 0

    def __init__(self, config: ProviderConfig):
        self.config = config
        if not self.config.base_url:
            self.config.base_url = self.default_base_url
        if self.requires_api_key and not self.config.api_key:
            raise LLMProviderError(
                f"Provider '{config.name}' (type '{self.type_name}') requires an API key.",
                provider=config.name,
            )

    # ── to implement ─────────────────────────────────────────────────────

    def build_model(self, request: LLMRequest, http_client: httpx2.AsyncClient) -> Model:
        """A Pydantic AI model for `request` (model name and settings baked in)."""
        raise NotImplementedError

    @property
    def supports_native_tools(self) -> bool:
        """True when this provider builds Pydantic AI models and native tools aren't turned off."""
        return type(self).build_model is not LLMProvider.build_model and self.config.options.get("native_tools", True)

    # ── generation ───────────────────────────────────────────────────────

    def generate(self, request: LLMRequest) -> LLMResponse:
        if type(self).build_model is LLMProvider.build_model:
            raise LLMProviderError(
                f"Provider type '{self.type_name}' implements neither build_model() nor generate().",
                provider=self.config.name,
            )
        response = self.request(to_messages(request), request)
        return self.to_llm_response(response, request)

    def request(
        self, messages: Sequence[ModelMessage], request: LLMRequest, tools: Sequence[ToolDefinition] = ()
    ) -> ModelResponse:
        """One model request with Pydantic AI messages and, optionally, native tool definitions."""
        async def run() -> ModelResponse:
            async with AsyncExitStack() as stack:
                client = await stack.enter_async_context(self.http_client())
                model = self.build_model(request, client)
                return await model_request(
                    model, list(messages), model_request_parameters=ModelRequestParameters(function_tools=list(tools))
                )

        try:
            return run_sync(run())
        except Exception as exc:  # noqa: BLE001 - every failure becomes an LLMProviderError
            raise self.error(exc) from exc

    def to_llm_response(self, response: ModelResponse, request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            text=response_text(response),
            provider=self.config.name,
            model=response.model_name or self.resolve_model(request),
            input_tokens=response.usage.input_tokens or 0,
            output_tokens=response.usage.output_tokens or 0,
            stop_reason=response_stop_reason(response),
            raw={"provider_details": response.provider_details} if response.provider_details else None,
        )

    # ── helpers ──────────────────────────────────────────────────────────

    def http_client(self) -> httpx2.AsyncClient:
        """A fresh HTTP client per request (each sync call runs its own event loop).

        Brief provider hiccups (429 rate limits, 5xx "high demand") are retried a couple of
        times with short waits before the error reaches the fallback logic.
        """
        return httpx2.AsyncClient(
            timeout=self.config.timeout,
            headers=dict(self.config.headers),
            transport=AsyncHTTPX2TenacityTransport(config=retry_config(), validate_response=_raise_if_retryable),
        )

    def model_settings(self, request: LLMRequest) -> ModelSettings:
        """Settings common to every provider type; subclasses add their own."""
        settings: ModelSettings = {
            "timeout": self.config.timeout,
            "max_retries": int(self.config.options.get("max_retries", self.default_max_retries)),
        }
        if request.temperature is not None and self.config.options.get("send_temperature", True):
            settings["temperature"] = request.temperature
        if request.max_tokens:
            settings["max_tokens"] = request.max_tokens
        if request.stop:
            settings["stop_sequences"] = list(request.stop)
        if request.extra:
            settings["extra_body"] = dict(request.extra)
        return settings

    def error(self, exc: BaseException) -> LLMProviderError:
        """Map Pydantic AI, SDK and transport errors to LLMProviderError."""
        name = self.config.name
        if isinstance(exc, LLMProviderError):
            return exc
        if isinstance(exc, ModelHTTPError):
            body = str(exc.body)[:500] if exc.body is not None else ""
            return LLMProviderError(f"{name}: HTTP {exc.status_code} from {exc.model_name}: {body}",
                                    provider=name, status_code=exc.status_code)
        if isinstance(exc, (ModelAPIError, UserError)):
            return LLMProviderError(f"{name}: {type(exc).__name__}: {exc}", provider=name)
        if isinstance(exc, (httpx2.HTTPError, OSError, asyncio.TimeoutError)):
            return LLMProviderError(f"{name}: request failed: {exc}", provider=name)
        return LLMProviderError(f"{name}: {type(exc).__name__}: {exc}", provider=name,
                                status_code=getattr(exc, "status_code", None))

    def resolve_model(self, request: LLMRequest) -> str:
        model = request.model or self.config.default_model
        if not model:
            raise LLMProviderError(
                f"No model specified for provider '{self.config.name}' and no default_model configured.",
                provider=self.config.name,
            )
        return model


# ── transient-error retries ──────────────────────────────────────────────────

#: Statuses worth retrying: rate limited, or the provider briefly overloaded.
RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
#: Attempts in all (1 try + 2 retries) and the longest single wait, in seconds.
RETRY_ATTEMPTS = 3
RETRY_MAX_WAIT_S = 8.0


class _RetryableStatus(httpx2.HTTPStatusError):
    """A response with a retryable status (an HTTPStatusError so Retry-After headers are honoured)."""


def _raise_if_retryable(response: httpx2.Response) -> None:
    if response.status_code in RETRYABLE_STATUSES:
        raise _RetryableStatus(f"HTTP {response.status_code}", request=response.request, response=response)


def _last_response(state: Any) -> httpx2.Response:
    """Out of retries: hand the last error response back, so the SDK reports it as usual."""
    exc = state.outcome.exception()
    if isinstance(exc, _RetryableStatus):
        return exc.response
    raise exc


def retry_config(*, sleep: Any = None) -> RetryConfig:
    config: RetryConfig = {
        "retry": retry_if_exception_type(_RetryableStatus),
        "wait": wait_retry_after(
            fallback_strategy=wait_exponential(multiplier=1, max=RETRY_MAX_WAIT_S), max_wait=RETRY_MAX_WAIT_S
        ),
        "stop": stop_after_attempt(RETRY_ATTEMPTS),
        "retry_error_callback": _last_response,
    }
    if sleep is not None:
        config["sleep"] = sleep
    return config

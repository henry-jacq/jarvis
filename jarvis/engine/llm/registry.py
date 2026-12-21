"""
Provider registry: maps provider *type* names to classes, and provider *instance*
names to configurations, and builds/caches provider instances.

Instance configuration is resolved from (later wins):
  1. Built-in instances (ollama, openai, anthropic, gemini, mock) and OpenAI-compatible presets
  2. JSON file at settings.LLM_PROVIDERS_FILE (default: ./llm_providers.json, optional)
  3. Inline JSON in settings.LLM_PROVIDERS_JSON
  4. Runtime calls to register_provider()
"""
import json
import logging
import os
import threading
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, replace
from typing import Any, Callable, Dict, List, Optional, Sequence, Type

from pydantic_ai.direct import model_request
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.tools import ToolDefinition

from jarvis.engine.llm.base import LLMProvider, LLMProviderError, LLMRequest, LLMResponse, ProviderConfig, run_sync

from jarvis.kernel.secrets import get_secret

logger = logging.getLogger(__name__)

_TYPES: Dict[str, Type[LLMProvider]] = {}
_RUNTIME_CONFIGS: Dict[str, ProviderConfig] = {}
_INSTANCES: Dict[str, LLMProvider] = {}
_CONFIGS: Optional[Dict[str, ProviderConfig]] = None
_LOCK = threading.RLock()

# OpenAI-compatible services available out of the box. API key read from <NAME>_API_KEY.
OPENAI_COMPATIBLE_PRESETS: Dict[str, Dict[str, Any]] = {
    "groq":       {"base_url": "https://api.groq.com/openai/v1"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1"},
    "deepseek":   {"base_url": "https://api.deepseek.com/v1"},
    "mistral":    {"base_url": "https://api.mistral.ai/v1"},
    "together":   {"base_url": "https://api.together.xyz/v1"},
    "xai":        {"base_url": "https://api.x.ai/v1"},
    "lmstudio":   {"base_url": "http://localhost:1234/v1", "api_key_env": None},
}


# ── type registration ───────────────────────────────────────────────────────

def register_provider_type(name: str):
    """Class decorator registering an LLMProvider subclass under a type name."""
    def decorator(cls: Type[LLMProvider]) -> Type[LLMProvider]:
        cls.type_name = name
        _TYPES[name.lower()] = cls
        return cls
    return decorator


def _ensure_builtin_types() -> None:
    import jarvis.engine.llm.providers  # noqa: F401  (registers built-in types on import)


def list_provider_types() -> List[str]:
    _ensure_builtin_types()
    return sorted(_TYPES)


# ── configuration ───────────────────────────────────────────────────────────

def _env(name: Optional[str]) -> Optional[str]:
    """API keys come from the OS keyring first (see jarvis.kernel.secrets)."""
    return get_secret(name)


def api_key_names() -> List[str]:
    """Names of the secrets the built-in providers and presets read (for `jarvis secrets list`)."""
    names = {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"}
    for name, preset in OPENAI_COMPATIBLE_PRESETS.items():
        key_env = preset.get("api_key_env", f"{name.upper()}_API_KEY")
        if key_env:  # local servers such as LM Studio need no key
            names.add(key_env)
    return sorted(names)


def _builtin_configs() -> Dict[str, ProviderConfig]:
    from jarvis.kernel.config import settings
    timeout = float(settings.LLM_TIMEOUT_SECONDS)

    configs = {
        "mock": ProviderConfig(name="mock", type="mock", default_model="mock-model"),
        "test": ProviderConfig(name="test", type="mock", default_model="mock-model"),
        "ollama": ProviderConfig(
            name="ollama", type="ollama", base_url=settings.OLLAMA_BASE_URL,
            default_model=settings.DEFAULT_OLLAMA_MODEL, timeout=timeout,
        ),
        "openai": ProviderConfig(
            name="openai", type="openai", base_url=settings.OPENAI_BASE_URL,
            api_key=_env("OPENAI_API_KEY"),
            default_model=settings.DEFAULT_OPENAI_MODEL, timeout=timeout,
        ),
        "anthropic": ProviderConfig(
            name="anthropic", type="anthropic", base_url=settings.ANTHROPIC_BASE_URL,
            api_key=_env("ANTHROPIC_API_KEY"),
            default_model=settings.DEFAULT_ANTHROPIC_MODEL, timeout=timeout,
        ),
        "gemini": ProviderConfig(
            name="gemini", type="gemini", base_url=settings.GEMINI_BASE_URL,
            api_key=_env("GEMINI_API_KEY"),
            default_model=settings.DEFAULT_GEMINI_MODEL, timeout=timeout,
        ),
    }
    for name, preset in OPENAI_COMPATIBLE_PRESETS.items():
        key_env = preset.get("api_key_env", f"{name.upper()}_API_KEY")
        configs[name] = ProviderConfig(
            name=name, type="openai", base_url=preset["base_url"],
            api_key=_env(key_env), timeout=timeout,
        )
    return configs


def _config_from_dict(name: str, data: Dict[str, Any], base: Optional[ProviderConfig]) -> ProviderConfig:
    if base is None and "type" not in data:
        raise LLMProviderError(f"Provider config '{name}' must declare a 'type'.", provider=name)
    cfg = replace(base) if base else ProviderConfig(name=name, type=data["type"])
    cfg.name = name
    if "type" in data:
        cfg.type = data["type"]
    for key in ("base_url", "api_key", "default_model"):
        if key in data:
            setattr(cfg, key, data[key])
    if data.get("api_key_env"):
        cfg.api_key = _env(data["api_key_env"]) or cfg.api_key
    if "timeout" in data:
        cfg.timeout = float(data["timeout"])
    if "headers" in data:
        cfg.headers = {**cfg.headers, **data["headers"]}
    if "options" in data:
        cfg.options = {**cfg.options, **data["options"]}
    return cfg


def _merge_json(configs: Dict[str, ProviderConfig], raw: Dict[str, Any], source: str) -> None:
    providers = raw.get("providers", raw)
    for name, data in providers.items():
        if not isinstance(data, dict):
            logger.warning(f"Ignoring provider '{name}' in {source}: expected an object.")
            continue
        key = name.lower()
        configs[key] = _config_from_dict(key, data, configs.get(key))


def _load_configs() -> Dict[str, ProviderConfig]:
    from jarvis.kernel.config import settings, BASE_DIR

    configs = _builtin_configs()

    path = settings.LLM_PROVIDERS_FILE
    if path and not os.path.isabs(path):
        path = os.path.join(BASE_DIR, path)
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            _merge_json(configs, json.load(f), path)

    if settings.LLM_PROVIDERS_JSON:
        _merge_json(configs, json.loads(settings.LLM_PROVIDERS_JSON), "LLM_PROVIDERS_JSON")

    configs.update(_RUNTIME_CONFIGS)
    return configs


def get_provider_configs() -> Dict[str, ProviderConfig]:
    global _CONFIGS
    with _LOCK:
        if _CONFIGS is None:
            _CONFIGS = _load_configs()
        return _CONFIGS


def list_providers() -> List[Dict[str, Any]]:
    """Configured provider instances with secrets redacted."""
    return [cfg.redacted() for _, cfg in sorted(get_provider_configs().items())]


def register_provider(config: ProviderConfig) -> None:
    """Register (or replace) a provider instance at runtime."""
    with _LOCK:
        key = config.name.lower()
        _RUNTIME_CONFIGS[key] = config
        if _CONFIGS is not None:
            _CONFIGS[key] = config
        _INSTANCES.pop(key, None)


def reload_providers() -> None:
    """Drop cached configs and instances; next use re-reads env/JSON configuration."""
    global _CONFIGS
    with _LOCK:
        _CONFIGS = None
        _INSTANCES.clear()


# ── instances & generation ──────────────────────────────────────────────────

def get_provider(name: str) -> LLMProvider:
    _ensure_builtin_types()
    key = (name or "").lower()
    with _LOCK:
        if key in _INSTANCES:
            return _INSTANCES[key]
        cfg = get_provider_configs().get(key)
        if cfg is None:
            raise LLMProviderError(
                f"Unknown LLM provider '{name}'. Configured: {sorted(get_provider_configs())}", provider=name
            )
        cls = _TYPES.get(cfg.type.lower())
        if cls is None:
            raise LLMProviderError(
                f"Provider '{name}' has unknown type '{cfg.type}'. Known types: {sorted(_TYPES)}", provider=name
            )
        instance = cls(replace(cfg, headers=dict(cfg.headers), options=dict(cfg.options)))
        _INSTANCES[key] = instance
        return instance


def _generate(provider_name: str, request: LLMRequest, fallback: Optional[str] = None) -> LLMResponse:
    """
    Run `request` on the named provider. On LLMProviderError, retry once on the
    fallback provider (settings.LLM_FALLBACK_PROVIDER unless `fallback` is given;
    empty string disables fallback) and mark the response with `fallback_reason`.
    """
    from jarvis.kernel.config import settings
    fallback_name = settings.LLM_FALLBACK_PROVIDER if fallback is None else fallback

    try:
        return get_provider(provider_name).generate(request)
    except LLMProviderError as e:
        if not fallback_name or fallback_name.lower() == (provider_name or "").lower():
            raise
        logger.warning(f"LLM provider '{provider_name}' failed ({e}); falling back to '{fallback_name}'.")
        # The requested model belongs to the failed provider; let the fallback use its own default.
        response = get_provider(fallback_name).generate(replace(request, model=None))
        response.fallback_reason = str(e)
        return response


@dataclass
class ChatResult:
    """One model turn from `chat()`: the response, who answered, and why the fallback did if it did."""
    response: ModelResponse
    provider: str
    fallback_reason: Optional[str] = None


def _fallback_provider(provider_name: str, fallback: Optional[str]) -> Optional[LLMProvider]:
    from jarvis.kernel.config import settings
    name = settings.LLM_FALLBACK_PROVIDER if fallback is None else fallback
    if not name or name.lower() == (provider_name or "").lower():
        return None
    return get_provider(name)


def _chat(
    provider_name: str,
    messages: Sequence[ModelMessage],
    request: LLMRequest,
    tools: Sequence[ToolDefinition] = (),
    fallback: Optional[str] = None,
) -> ChatResult:
    """
    One request with Pydantic AI messages and native tool definitions (the agent tool loop).

    When a fallback provider is configured (as for `generate`), the request runs on a
    Pydantic AI `FallbackModel`: if the requested provider fails, the fallback answers
    with its own default model and `fallback_reason` says why.
    """
    try:
        primary: Optional[LLMProvider] = get_provider(provider_name)
        config_error: Optional[LLMProviderError] = None
    except LLMProviderError as e:
        primary, config_error = None, e
    backup = _fallback_provider(provider_name, fallback)
    if backup is not None and not backup.supports_native_tools:
        backup = None  # a text-only fallback cannot continue a tool conversation
    if primary is None:
        if backup is None:
            raise config_error
        logger.warning(f"LLM provider '{provider_name}' unavailable ({config_error}); falling back to '{backup.config.name}'.")
        return ChatResult(backup.request(messages, replace(request, model=None), tools), backup.config.name,
                          str(config_error))
    if not primary.supports_native_tools:
        raise LLMProviderError(f"Provider '{primary.config.name}' does not support native tool calling.",
                               provider=primary.config.name)
    if backup is None:
        return ChatResult(primary.request(messages, request, tools), primary.config.name)

    failures: List[BaseException] = []

    def record_failure(exc: Exception) -> bool:
        failures.append(exc)
        return True

    async def run() -> ModelResponse:
        async with AsyncExitStack() as stack:
            backup_model = backup.build_model(replace(request, model=None),
                                              await stack.enter_async_context(backup.http_client()))
            try:
                primary_model = primary.build_model(request, await stack.enter_async_context(primary.http_client()))
            except LLMProviderError as e:  # e.g. no model configured
                failures.append(e)
                model = backup_model
            else:
                model = FallbackModel(primary_model, backup_model, fallback_on=record_failure)
            return await model_request(
                model, list(messages), model_request_parameters=ModelRequestParameters(function_tools=list(tools))
            )

    try:
        response = run_sync(run())
    except Exception as exc:  # noqa: BLE001 - both models failed, or a bug in the request
        cause = failures[0] if failures else exc
        raise primary.error(cause) from exc
    if failures:
        reason = str(primary.error(failures[0]))
        logger.warning(f"LLM provider '{provider_name}' failed ({reason}); fell back to '{backup.config.name}'.")
        return ChatResult(response, backup.config.name, reason)
    return ChatResult(response, primary.config.name)


# ── usage reporting ─────────────────────────────────────────────────────────

@dataclass
class UsageReport:
    """One finished model call through the registry, for usage and cost tracking."""
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    fallback_reason: Optional[str] = None


_USAGE_LISTENERS: List[Callable[[UsageReport], None]] = []


def add_usage_listener(listener: Callable[[UsageReport], None]) -> None:
    """Call `listener` after every successful `generate()` and `chat()` (the service records usage)."""
    with _LOCK:
        if listener not in _USAGE_LISTENERS:
            _USAGE_LISTENERS.append(listener)


def remove_usage_listener(listener: Callable[[UsageReport], None]) -> None:
    with _LOCK:
        if listener in _USAGE_LISTENERS:
            _USAGE_LISTENERS.remove(listener)


def _report(report: UsageReport) -> None:
    for listener in list(_USAGE_LISTENERS):
        try:
            listener(report)
        except Exception:  # noqa: BLE001 - usage tracking must never fail a model call
            logger.exception("LLM usage listener failed")


def generate(provider_name: str, request: LLMRequest, fallback: Optional[str] = None) -> LLMResponse:
    """
    Run `request` on the named provider. On LLMProviderError, retry once on the
    fallback provider (settings.LLM_FALLBACK_PROVIDER unless `fallback` is given;
    empty string disables fallback) and mark the response with `fallback_reason`.
    Usage listeners hear about the call.
    """
    started = time.perf_counter()
    response = _generate(provider_name, request, fallback)
    _report(UsageReport(response.provider, response.model or "", response.input_tokens or 0,
                        response.output_tokens or 0, int((time.perf_counter() - started) * 1000),
                        response.fallback_reason))
    return response


def chat(
    provider_name: str,
    messages: Sequence[ModelMessage],
    request: LLMRequest,
    tools: Sequence[ToolDefinition] = (),
    fallback: Optional[str] = None,
) -> ChatResult:
    """One request with Pydantic AI messages and native tool definitions (see `_chat`); reports usage."""
    started = time.perf_counter()
    result = _chat(provider_name, messages, request, tools, fallback)
    usage = result.response.usage
    _report(UsageReport(result.provider, result.response.model_name or request.model or "",
                        usage.input_tokens or 0, usage.output_tokens or 0,
                        int((time.perf_counter() - started) * 1000), result.fallback_reason))
    return result

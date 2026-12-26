import asyncio
import json
from contextlib import AsyncExitStack
from types import SimpleNamespace

import httpx2
import pytest
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models.fallback import FallbackModel

from jarvis.kernel.config import settings
from jarvis.engine import llm
from jarvis.engine.llm import (
    LLMProvider, LLMProviderError, LLMRequest, LLMResponse, ProviderConfig, UnifiedLLMProvider,
    generate, get_provider, list_providers, register_provider, register_provider_type, reload_providers,
)
from jarvis.engine.llm.providers.anthropic_provider import AnthropicProvider
from jarvis.engine.llm.providers.ollama import OllamaProvider


def chat_completion(content="hi", model="m", prompt_tokens=1, completion_tokens=1, finish="stop", tool_calls=None):
    """A complete OpenAI Chat Completions response body."""
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                  "total_tokens": prompt_tokens + completion_tokens},
    }


@pytest.fixture(autouse=True)
def isolated_registry(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDERS_FILE", None)
    monkeypatch.setattr(settings, "LLM_PROVIDERS_JSON", None)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "mock")
    llm.registry._RUNTIME_CONFIGS.clear()
    reload_providers()
    yield
    llm.registry._RUNTIME_CONFIGS.clear()
    reload_providers()


@pytest.fixture
def http(monkeypatch):
    """Route all provider HTTP calls through a MockTransport; returns the captured requests list.

    A response value may be a list, consumed one per request (for multi-turn tool loops).
    """
    captured = []
    responses = {}

    def handler(request: httpx2.Request):
        captured.append(request)
        for fragment, reply in responses.items():
            if fragment in str(request.url):
                status, body = reply.pop(0) if isinstance(reply, list) else reply
                return httpx2.Response(status, json=body)
        return httpx2.Response(404, json={"error": "no route"})

    def mock_client(self):
        return httpx2.AsyncClient(transport=httpx2.MockTransport(handler), timeout=self.config.timeout,
                                  headers=dict(self.config.headers))

    monkeypatch.setattr(LLMProvider, "http_client", mock_client)
    return SimpleNamespace(captured=captured, responses=responses)


def test_mock_provider_and_legacy_facade():
    res = UnifiedLLMProvider(provider="mock", model_name="mock-model").generate("hello", system_prompt="sys")
    assert res["provider"] == "mock"
    assert res["total_tokens"] == res["input_tokens"] + res["output_tokens"]
    assert "Execution Result" in res["text"]


def test_openai_compatible_request_shape(http):
    http.responses["/chat/completions"] = (200, chat_completion("hi there", "llama-3.3-70b", 12, 3))
    register_provider(ProviderConfig(name="groq", type="openai", base_url="https://api.groq.com/openai/v1",
                                     api_key="sk-test", default_model="llama-3.3-70b"))

    res = generate("groq", LLMRequest(prompt="Hello", system_prompt="Be brief", temperature=0.2, max_tokens=50))

    req = http.captured[0]
    body = json.loads(req.content)
    assert str(req.url) == "https://api.groq.com/openai/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-test"
    assert body["messages"] == [{"role": "system", "content": "Be brief"}, {"role": "user", "content": "Hello"}]
    assert body["max_tokens"] == 50 and body["temperature"] == 0.2
    assert (res.text, res.input_tokens, res.output_tokens, res.stop_reason) == ("hi there", 12, 3, "stop")
    assert res.fallback_reason is None


def test_ollama_request_shape(http):
    http.responses["/v1/chat/completions"] = (200, chat_completion("ok", "llama3.2", 7, 2))
    res = generate("ollama", LLMRequest(prompt="Hi", model="llama3.2", temperature=0.5, max_tokens=10), fallback="")
    req = http.captured[0]
    body = json.loads(req.content)
    assert str(req.url) == f"{settings.OLLAMA_BASE_URL}/v1/chat/completions"  # Ollama's OpenAI-compatible API
    assert (body["model"], body["temperature"], body["max_tokens"]) == ("llama3.2", 0.5, 10)
    assert body["stream"] is False
    assert (res.text, res.total_tokens) == ("ok", 9)


@pytest.mark.parametrize(("asked", "sent"), [(None, OllamaProvider.default_max_tokens), (4000, 4000)])
def test_ollama_output_is_always_capped(http, asked, sent):
    # Ollama has no limit of its own: a model that loops would generate until someone stops the server.
    http.responses["/v1/chat/completions"] = (200, chat_completion("ok", "llama3.2"))
    generate("ollama", LLMRequest(prompt="Hi", model="llama3.2", max_tokens=asked), fallback="")
    assert json.loads(http.captured[0].content)["max_tokens"] == sent


class Reading(BaseModel):
    """A small structured output, standing in for the assistant's Intent."""

    gauge: str
    value: int


def run_for_reading(*provider_names: str) -> Reading:
    """Ask for a `Reading` through the named providers: the first one, then the rest as fallbacks."""

    async def run() -> Reading:
        async with AsyncExitStack() as stack:
            models = []
            for name in provider_names:
                provider = get_provider(name)
                client = await stack.enter_async_context(provider.http_client())
                models.append(provider.build_model(LLMRequest(prompt=""), client))
            model = models[0] if len(models) == 1 else FallbackModel(*models)
            return (await Agent(model, output_type=Reading).run("Read the gauge")).output

    return asyncio.run(run())


def test_ollama_structured_output_follows_a_json_schema(http):
    # Small local models answer in their own function-call JSON unless Ollama holds them to the schema.
    http.responses["/v1/chat/completions"] = (200, chat_completion('{"gauge": "boiler", "value": 42}', "llama3.2"))
    assert run_for_reading("ollama") == Reading(gauge="boiler", value=42)
    body = json.loads(http.captured[0].content)
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"]["required"] == ["gauge", "value"]
    assert "tools" not in body


def test_ollama_follows_the_schema_as_a_fallback_too(http):
    register_provider(ProviderConfig(name="cloud", type="openai", base_url="https://cloud.test/v1", api_key="k",
                                     default_model="big"))
    http.responses["cloud.test"] = (503, {"error": "overloaded"})
    http.responses[settings.OLLAMA_BASE_URL] = (200, chat_completion('{"gauge": "boiler", "value": 7}', "llama3.2"))
    assert run_for_reading("cloud", "ollama") == Reading(gauge="boiler", value=7)
    cloud, local = (json.loads(request.content) for request in http.captured)
    assert "tools" in cloud and "response_format" not in cloud  # other providers keep the output tool
    assert local["response_format"]["type"] == "json_schema" and "tools" not in local


def test_ollama_output_that_misses_the_schema_is_rejected(http):
    # The shape llama3.2 used before Ollama was given the schema: right intent, wrong fields.
    wrong = '{"name": "show_gauge", "parameters": {"gauge": "boiler"}}'
    http.responses["/v1/chat/completions"] = (200, chat_completion(wrong, "llama3.2"))
    with pytest.raises(UnexpectedModelBehavior):
        run_for_reading("ollama")


def test_gemini_request_shape(http):
    http.responses[":generateContent"] = (200, {
        "candidates": [{"content": {"role": "model", "parts": [{"text": "bonjour"}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 1},
    })
    register_provider(ProviderConfig(name="gemini", type="gemini", api_key="g-key", default_model="gemini-x"))
    res = generate("gemini", LLMRequest(prompt="Hi", system_prompt="French"), fallback="")
    req = http.captured[0]
    assert req.url.path.endswith("/models/gemini-x:generateContent")
    assert req.headers["x-goog-api-key"] == "g-key"
    assert json.loads(req.content)["systemInstruction"]["parts"] == [{"text": "French"}]
    assert (res.text, res.input_tokens, res.output_tokens, res.stop_reason) == ("bonjour", 4, 1, "STOP")


def test_failure_falls_back_to_mock_and_is_marked(http):
    http.responses["/v1/chat/completions"] = (500, {"error": "boom"})
    res = generate("ollama", LLMRequest(prompt="Hi", model="llama3.2"))
    assert res.provider == "mock"
    assert "HTTP 500" in res.fallback_reason


def test_failure_raises_when_fallback_disabled(http, monkeypatch):
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "")
    http.responses["/v1/chat/completions"] = (500, {"error": "boom"})
    with pytest.raises(LLMProviderError) as exc:
        generate("ollama", LLMRequest(prompt="Hi", model="llama3.2"))
    assert exc.value.status_code == 500


def test_unknown_provider():
    with pytest.raises(LLMProviderError, match="Unknown LLM provider"):
        generate("nope", LLMRequest(prompt="x"), fallback="")
    assert generate("nope", LLMRequest(prompt="x")).fallback_reason


def test_json_config_overrides_and_redaction(monkeypatch):
    monkeypatch.setenv("MY_GATEWAY_KEY", "secret-123")
    monkeypatch.setattr(settings, "LLM_PROVIDERS_JSON", json.dumps({"providers": {
        "gateway": {"type": "openai", "base_url": "https://gw.local/v1", "api_key_env": "MY_GATEWAY_KEY",
                    "options": {"max_tokens_param": "max_completion_tokens"}},
        "ollama": {"default_model": "qwen2.5"},
    }}))
    reload_providers()

    gw = get_provider("gateway")
    assert gw.config.api_key == "secret-123"
    assert gw.config.options["max_tokens_param"] == "max_completion_tokens"
    assert get_provider("ollama").config.default_model == "qwen2.5"
    assert get_provider("ollama").config.base_url == settings.OLLAMA_BASE_URL  # untouched fields kept

    listed = {p["name"]: p for p in list_providers()}
    assert listed["gateway"]["api_key"] == "***"
    assert "groq" in listed and "anthropic" in listed


def test_custom_provider_type_plugin():
    @register_provider_type("echo")
    class EchoProvider(LLMProvider):
        def generate(self, request):
            return LLMResponse(text=request.prompt[::-1], provider=self.config.name, model="echo")

    register_provider(ProviderConfig(name="my-echo", type="echo"))
    assert UnifiedLLMProvider(provider="my-echo").generate("abc")["text"] == "cba"


def test_anthropic_provider_request_shape(http):
    http.responses["/v1/messages"] = (200, {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": "Hello!"}],
        "stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 4},
    })
    register_provider(ProviderConfig(name="claude", type="anthropic", api_key="ak", default_model="claude-opus-5-5",
                                     options={"effort": "high"}))

    res = generate("claude", LLMRequest(prompt="Hi", system_prompt="sys", temperature=0.7), fallback="")

    req = http.captured[0]
    body = json.loads(req.content)
    assert body["model"] == "claude-opus-5-5"
    assert body["system"] == "sys"
    assert body["output_config"]["effort"] == "high"
    assert "temperature" not in body  # current Claude models reject sampling params
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in req.headers["anthropic-beta"]
    assert (res.text, res.input_tokens, res.output_tokens, res.stop_reason) == ("Hello!", 10, 4, "end_turn")

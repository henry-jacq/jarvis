import json
from types import SimpleNamespace

import httpx
import pytest

from jarvis.kernel.config import settings
from jarvis.engine import llm
from jarvis.engine.llm import (
    LLMProvider, LLMProviderError, LLMRequest, LLMResponse, ProviderConfig, UnifiedLLMProvider,
    generate, get_provider, list_providers, register_provider, register_provider_type, reload_providers,
)
from jarvis.engine.llm.providers.anthropic_provider import AnthropicProvider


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
    """Route all provider HTTP calls through a MockTransport; returns the captured requests list."""
    captured = []
    responses = {}

    def handler(request: httpx.Request):
        captured.append(request)
        for fragment, (status, body) in responses.items():
            if fragment in str(request.url):
                return httpx.Response(status, json=body)
        return httpx.Response(404, json={"error": "no route"})

    real_client = httpx.Client
    monkeypatch.setattr(llm.base.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    return SimpleNamespace(captured=captured, responses=responses)


def test_mock_provider_and_legacy_facade():
    res = UnifiedLLMProvider(provider="mock", model_name="mock-model").generate("hello", system_prompt="sys")
    assert res["provider"] == "mock"
    assert res["total_tokens"] == res["input_tokens"] + res["output_tokens"]
    assert "Execution Result" in res["text"]


def test_openai_compatible_request_shape(http):
    http.responses["/chat/completions"] = (200, {
        "model": "llama-3.3-70b",
        "choices": [{"message": {"content": "hi there"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
    })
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
    http.responses["/api/chat"] = (200, {
        "model": "llama3.2", "message": {"role": "assistant", "content": "ok"},
        "prompt_eval_count": 7, "eval_count": 2, "done_reason": "stop",
    })
    res = generate("ollama", LLMRequest(prompt="Hi", model="llama3.2", temperature=0.5, max_tokens=10), fallback="")
    body = json.loads(http.captured[0].content)
    assert body["options"] == {"temperature": 0.5, "num_predict": 10}
    assert body["stream"] is False
    assert (res.text, res.total_tokens) == ("ok", 9)


def test_gemini_request_shape(http):
    http.responses[":generateContent"] = (200, {
        "candidates": [{"content": {"parts": [{"text": "bonjour"}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 1},
    })
    register_provider(ProviderConfig(name="gemini", type="gemini", api_key="g-key", default_model="gemini-x"))
    res = generate("gemini", LLMRequest(prompt="Hi", system_prompt="French"), fallback="")
    req = http.captured[0]
    assert req.url.path.endswith("/models/gemini-x:generateContent")
    assert req.headers["x-goog-api-key"] == "g-key"
    assert json.loads(req.content)["systemInstruction"] == {"parts": [{"text": "French"}]}
    assert res.text == "bonjour"


def test_failure_falls_back_to_mock_and_is_marked(http):
    http.responses["/api/chat"] = (500, {"error": "boom"})
    res = generate("ollama", LLMRequest(prompt="Hi", model="llama3.2"))
    assert res.provider == "mock"
    assert "HTTP 500" in res.fallback_reason


def test_failure_raises_when_fallback_disabled(http, monkeypatch):
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "")
    http.responses["/api/chat"] = (500, {"error": "boom"})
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


def test_anthropic_provider_uses_sdk_params():
    calls = {}

    def create(**kwargs):
        calls.update(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text="Hello!")],
            usage=SimpleNamespace(input_tokens=10, output_tokens=4),
            model=kwargs["model"], stop_reason="end_turn",
        )

    fake = SimpleNamespace(messages=SimpleNamespace(create=create),
                           beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    provider = AnthropicProvider(ProviderConfig(name="claude", type="anthropic", default_model="claude-opus-5-5",
                                                options={"effort": "high"}), client=fake)

    res = provider.generate(LLMRequest(prompt="Hi", system_prompt="sys", temperature=0.7))

    assert calls["model"] == "claude-opus-5-5"
    assert calls["system"] == "sys"
    assert calls["output_config"] == {"effort": "high"}
    assert "temperature" not in calls  # current Claude models reject sampling params
    assert calls["fallbacks"] == "default" and calls["betas"] == ["server-side-fallback-2026-07-01"]
    assert (res.text, res.input_tokens, res.output_tokens) == ("Hello!", 10, 4)

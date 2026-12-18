from jarvis.engine.llm.base import LLMProvider, LLMRequest, LLMResponse, LLMProviderError
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("openai")
class OpenAICompatibleProvider(LLMProvider):
    """
    OpenAI Chat Completions protocol (`POST {base_url}/chat/completions`).

    Covers OpenAI itself plus every OpenAI-compatible endpoint: Groq, OpenRouter,
    DeepSeek, Mistral, Together, xAI, Azure-style gateways, LM Studio, vLLM,
    llama.cpp server, LiteLLM proxy, Ollama's `/v1` endpoint, etc.

    Options:
      max_tokens_param: "max_tokens" (default) or "max_completion_tokens"
      send_temperature: bool, default True (some reasoning models reject it)
    """

    default_base_url = "https://api.openai.com/v1"

    def generate(self, request: LLMRequest) -> LLMResponse:
        model = self.resolve_model(request)
        messages = request.chat_messages()
        if request.system_prompt:
            messages = [{"role": "system", "content": request.system_prompt}] + messages

        payload = {"model": model, "messages": messages}
        if request.temperature is not None and self.config.options.get("send_temperature", True):
            payload["temperature"] = request.temperature
        if request.max_tokens:
            payload[self.config.options.get("max_tokens_param", "max_tokens")] = request.max_tokens
        if request.stop:
            payload["stop"] = request.stop
        payload.update(request.extra)

        headers = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        data = self._post_json("/chat/completions", payload, headers=headers)

        choices = data.get("choices") or []
        if not choices:
            raise LLMProviderError(f"{self.config.name}: response contained no choices", provider=self.config.name)
        choice = choices[0]
        usage = data.get("usage") or {}

        return LLMResponse(
            text=(choice.get("message") or {}).get("content") or "",
            provider=self.config.name,
            model=data.get("model", model),
            input_tokens=usage.get("prompt_tokens", 0) or 0,
            output_tokens=usage.get("completion_tokens", 0) or 0,
            stop_reason=choice.get("finish_reason"),
            raw=data,
        )

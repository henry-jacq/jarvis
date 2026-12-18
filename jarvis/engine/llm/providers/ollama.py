from jarvis.engine.llm.base import LLMProvider, LLMRequest, LLMResponse
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("ollama")
class OllamaProvider(LLMProvider):
    """Ollama native API (`/api/chat`). Works for local or remote Ollama servers."""

    default_base_url = "http://localhost:11434"

    def generate(self, request: LLMRequest) -> LLMResponse:
        model = self.resolve_model(request)
        messages = request.chat_messages()
        if request.system_prompt:
            messages = [{"role": "system", "content": request.system_prompt}] + messages

        options = dict(self.config.options.get("model_options", {}))
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.max_tokens:
            options["num_predict"] = request.max_tokens
        if request.stop:
            options["stop"] = request.stop

        payload = {"model": model, "messages": messages, "stream": False, "options": options, **request.extra}
        data = self._post_json("/api/chat", payload)

        return LLMResponse(
            text=(data.get("message") or {}).get("content", ""),
            provider=self.config.name,
            model=data.get("model", model),
            input_tokens=data.get("prompt_eval_count", 0) or 0,
            output_tokens=data.get("eval_count", 0) or 0,
            stop_reason=data.get("done_reason"),
            raw=data,
        )

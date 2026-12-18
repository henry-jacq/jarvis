from jarvis.engine.llm.base import LLMProvider, LLMRequest, LLMResponse, LLMProviderError
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("gemini")
class GeminiProvider(LLMProvider):
    """Google Gemini API (`models/{model}:generateContent`)."""

    default_base_url = "https://generativelanguage.googleapis.com/v1beta"
    requires_api_key = True

    def generate(self, request: LLMRequest) -> LLMResponse:
        model = self.resolve_model(request)
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in request.chat_messages()
        ]
        payload = {"contents": contents}
        if request.system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": request.system_prompt}]}

        gen_cfg = {}
        if request.temperature is not None:
            gen_cfg["temperature"] = request.temperature
        if request.max_tokens:
            gen_cfg["maxOutputTokens"] = request.max_tokens
        if request.stop:
            gen_cfg["stopSequences"] = request.stop
        if gen_cfg:
            payload["generationConfig"] = gen_cfg
        payload.update(request.extra)

        data = self._post_json(
            f"/models/{model}:generateContent",
            payload,
            headers={"x-goog-api-key": self.config.api_key},
        )

        candidates = data.get("candidates") or []
        if not candidates:
            feedback = data.get("promptFeedback")
            raise LLMProviderError(f"{self.config.name}: no candidates returned ({feedback})", provider=self.config.name)
        cand = candidates[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
        usage = data.get("usageMetadata") or {}

        return LLMResponse(
            text=text,
            provider=self.config.name,
            model=data.get("modelVersion", model),
            input_tokens=usage.get("promptTokenCount", 0) or 0,
            output_tokens=usage.get("candidatesTokenCount", 0) or 0,
            stop_reason=cand.get("finishReason"),
            raw=data,
        )

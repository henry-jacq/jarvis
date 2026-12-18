from jarvis.engine.llm.base import LLMProvider, LLMRequest, LLMResponse
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("mock")
class MockProvider(LLMProvider):
    """Deterministic offline provider for tests, demos and fallback."""

    def generate(self, request: LLMRequest) -> LLMResponse:
        model = request.model or self.config.default_model or "mock-model"
        reason = self.config.options.get("reason", "Mock execution")
        text = (
            f"[Jarvis Agent Runtime - Execution Result ({reason})]\n"
            f"Processed request using model '{model}' (provider: {self.config.name}).\n"
            f"Task analysis completed successfully."
        )
        prompt_len = sum(len(m.get("content", "")) for m in request.chat_messages())
        return LLMResponse(
            text=text,
            provider=self.config.name,
            model=model,
            input_tokens=prompt_len // 4,
            output_tokens=len(text) // 4,
            stop_reason="end_turn",
        )

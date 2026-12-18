from typing import List

import httpx2
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

from jarvis.engine.llm.base import LLMProvider, LLMRequest
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("mock")
class MockProvider(LLMProvider):
    """Deterministic offline provider for tests, demos and fallback (a Pydantic AI `FunctionModel`).

    It never calls tools, so agents behave as they would with a model that answers directly.
    """

    def build_model(self, request: LLMRequest, http_client: httpx2.AsyncClient) -> Model:
        model = request.model or self.config.default_model or "mock-model"
        reason = self.config.options.get("reason", "Mock execution")
        provider_name = self.config.name

        def respond(messages: List[ModelMessage], _info: AgentInfo) -> ModelResponse:
            text = (
                f"[Jarvis Agent Runtime - Execution Result ({reason})]\n"
                f"Processed request using model '{model}' (provider: {provider_name}).\n"
                f"Task analysis completed successfully."
            )
            prompt_len = sum(
                len(part.content)
                for msg in messages if isinstance(msg, ModelRequest)
                for part in msg.parts if isinstance(part, UserPromptPart) and isinstance(part.content, str)
            )
            return ModelResponse(
                parts=[TextPart(text)],
                usage=RequestUsage(input_tokens=prompt_len // 4, output_tokens=len(text) // 4),
                model_name=model,
                provider_details={"finish_reason": "end_turn"},
            )

        return FunctionModel(respond, model_name=model)

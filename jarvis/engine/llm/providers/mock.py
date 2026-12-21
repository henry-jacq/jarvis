import json
from collections.abc import AsyncIterator
from typing import Any, Dict, List

import httpx2
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, ToolCallPart, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.usage import RequestUsage

from jarvis.engine.llm.base import LLMProvider, LLMRequest
from jarvis.engine.llm.registry import register_provider_type


@register_provider_type("mock")
class MockProvider(LLMProvider):
    """Deterministic offline provider for tests, demos and fallback (a Pydantic AI `FunctionModel`).

    It never calls tools, so agents behave as they would with a model that answers directly.
    When the caller asks for structured output (an output tool, e.g. the assistant's Intent),
    it returns the smallest valid object for that schema, with its text in string fields.
    It supports streamed requests too.
    """

    def build_model(self, request: LLMRequest, http_client: httpx2.AsyncClient) -> Model:
        model = request.model or self.config.default_model or "mock-model"
        reason = self.config.options.get("reason", "Mock execution")
        provider_name = self.config.name

        def text_for() -> str:
            return (
                f"[Jarvis Agent Runtime - Execution Result ({reason})]\n"
                f"Processed request using model '{model}' (provider: {provider_name}).\n"
                f"Task analysis completed successfully."
            )

        def usage_for(messages: List[ModelMessage], text: str) -> RequestUsage:
            prompt_len = sum(
                len(part.content)
                for msg in messages if isinstance(msg, ModelRequest)
                for part in msg.parts if isinstance(part, UserPromptPart) and isinstance(part.content, str)
            )
            return RequestUsage(input_tokens=prompt_len // 4, output_tokens=len(text) // 4)

        def respond(messages: List[ModelMessage], info: AgentInfo) -> ModelResponse:
            text = text_for()
            if info.output_tools:
                tool = info.output_tools[0]
                args = json.dumps(sample_for_schema(tool.parameters_json_schema, text))
                parts: list = [ToolCallPart(tool_name=tool.name, args=args)]
            else:
                parts = [TextPart(text)]
            return ModelResponse(
                parts=parts,
                usage=usage_for(messages, text),
                model_name=model,
                provider_details={"finish_reason": "end_turn"},
            )

        async def stream(messages: List[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
            text = text_for()
            if info.output_tools:
                tool = info.output_tools[0]
                args = json.dumps(sample_for_schema(tool.parameters_json_schema, text))
                step = max(1, len(args) // 4)
                yield {0: DeltaToolCall(name=tool.name, json_args=args[:step])}
                for i in range(step, len(args), step):
                    yield {0: DeltaToolCall(json_args=args[i:i + step])}
                return
            for line in text.splitlines(keepends=True):
                yield line

        return FunctionModel(respond, stream_function=stream, model_name=model)


def sample_for_schema(schema: Dict[str, Any], text: str, defs: Dict[str, Any] | None = None) -> Any:
    """The smallest value that satisfies a JSON schema: enums take their first value, strings the mock text."""
    defs = defs if defs is not None else schema.get("$defs", {})
    if "$ref" in schema:
        return sample_for_schema(defs.get(schema["$ref"].rsplit("/", 1)[-1], {}), text, defs)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [o for o in schema[key] if o.get("type") != "null"] or schema[key]
            return sample_for_schema(options[0], text, defs)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    if "default" in schema:
        return schema["default"]
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        props = schema.get("properties", {})
        filled = {name: sample_for_schema(sub, text, defs) for name, sub in props.items()}
        return {name: (text if value == "" else value) for name, value in filled.items()}
    if kind == "array":
        return []
    if kind in ("number", "integer"):
        low = schema.get("minimum", schema.get("exclusiveMinimum", 0))
        high = schema.get("maximum", schema.get("exclusiveMaximum", 1))
        value = (low + high) / 2
        return int(value) if kind == "integer" else value
    if kind == "boolean":
        return False
    return text

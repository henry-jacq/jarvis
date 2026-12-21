"""The built-in mock provider streams and answers structured-output requests (the assistant relies on both)."""

from pydantic import BaseModel
from pydantic_ai import Agent

from jarvis.engine.llm.base import ProviderConfig, LLMRequest
from jarvis.engine.llm.providers.mock import MockProvider, sample_for_schema


class Answer(BaseModel):
    kind: str = "chat"
    reply: str = ""
    score: float = 0.0


def _model():
    return MockProvider(ProviderConfig(name="mock", type="mock", default_model="mock-model")).build_model(
        LLMRequest(prompt="hi", model="mock-model"), None
    )


async def test_structured_output_streams() -> None:
    agent = Agent(_model(), output_type=Answer)
    async with agent.run_stream("hello") as run:
        out = await run.get_output()
    assert isinstance(out, Answer) and out.reply.startswith("[Jarvis Agent Runtime")


async def test_plain_text_streams() -> None:
    agent = Agent(_model())
    async with agent.run_stream("hello") as run:
        chunks = [c async for c in run.stream_text(delta=True)]
    assert "".join(chunks).startswith("[Jarvis Agent Runtime")  # small chunks may arrive grouped


def test_schema_sample_prefers_first_enum_and_text() -> None:
    schema = {"type": "object", "properties": {"intent": {"enum": ["chat", "unknown"]}, "reply": {"type": "string", "default": ""}}}
    assert sample_for_schema(schema, "t") == {"intent": "chat", "reply": "t"}

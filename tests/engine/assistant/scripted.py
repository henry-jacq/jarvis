"""A scripted assistant model for tests: a Pydantic AI FunctionModel behind a registry provider.

`SCRIPTS[provider_name]` decides each answer from the user's latest text: a dict (the Intent
JSON), a raw string (sent as the output tool's arguments, valid or not), an Exception (the
call fails), or a list of those (one per call, in order).
"""

from __future__ import annotations

import json
from typing import Any, Callable

from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.usage import RequestUsage

from jarvis.engine.llm import LLMProvider, ProviderConfig, register_provider, register_provider_type

Answer = dict[str, Any] | str | Exception
SCRIPTS: dict[str, Callable[[str], Answer] | list[Answer] | Answer] = {}
CALLS: list[tuple[str, str]] = []  # (provider, user text) per model call
PROMPTS: list[str] = []  # everything each call was sent: system prompt, history and the new text
CHUNK = 6


def last_user_text(messages) -> str:
    for message in reversed(messages):
        if isinstance(message, ModelRequest):
            for part in reversed(message.parts):
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    return part.content
    return ""


def _answer(provider: str, text: str) -> Answer:
    CALLS.append((provider, text))
    script = SCRIPTS.get(provider, {"intent": "chat", "reply": "Very good, sir."})
    if isinstance(script, list):
        return script.pop(0) if len(script) > 1 else script[0]
    if callable(script):
        return script(text)
    return script


def _args(answer: Answer) -> str:
    if isinstance(answer, Exception):
        raise answer
    return answer if isinstance(answer, str) else json.dumps(answer)


@register_provider_type("assistant-scripted")
class ScriptedAssistantProvider(LLMProvider):
    def build_model(self, request, http_client):
        name = self.config.name
        model_name = f"{name}-model"

        def respond(messages, info: AgentInfo) -> ModelResponse:
            PROMPTS.append(repr(messages))
            args = _args(_answer(name, last_user_text(messages)))
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, args)],
                                 usage=RequestUsage(input_tokens=100, output_tokens=20), model_name=model_name)

        async def stream(messages, info: AgentInfo):
            PROMPTS.append(repr(messages))
            args = _args(_answer(name, last_user_text(messages)))
            tool = info.output_tools[0].name
            for start in range(0, len(args), CHUNK):
                yield {0: DeltaToolCall(name=tool if start == 0 else None, json_args=args[start:start + CHUNK])}

        return FunctionModel(respond, stream_function=stream, model_name=model_name)


def install(*names: str) -> None:
    for name in names:
        register_provider(ProviderConfig(name=name, type="assistant-scripted", default_model=f"{name}-model"))


def seed(jarvis) -> dict[str, str]:
    """An agent on the offline mock provider, a 'docs index' job and one memory."""
    from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
    from jarvis.engine.schemas.job import JobCreate
    from jarvis.engine.schemas.memory import MemoryCandidateCreate

    agent = jarvis.create_agent(AgentCreate(
        name="Helper", role="Assistant",
        initial_version=AgentVersionCreate(system_prompt="Help.", model_provider="mock", model_name="mock-model"),
    ))
    job = jarvis.submit_job(JobCreate(task="Index the docs"))
    jarvis.propose_memory(MemoryCandidateCreate(scope="global", key="favourite_editor", content="Vim"))
    return {"agent_id": agent.id, "job_id": job.id}

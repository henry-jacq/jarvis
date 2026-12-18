"""Native tool calling on Pydantic AI: tool loop, deferred approval, fallback and the directive path."""
import json
from types import SimpleNamespace

import httpx2
import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.tools import ToolDefinition
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from jarvis.engine import llm
from jarvis.engine.agents.agent_service import AgentService
from jarvis.engine.agents.executor import SimpleAgentExecutor
from jarvis.engine.llm import (
    LLMProvider, LLMRequest, LLMResponse, ProviderConfig, chat, register_provider, register_provider_type,
    reload_providers,
)
from jarvis.engine.models.executions import ExecutionApprovalRequest, ExecutionEvent
from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
from jarvis.engine.workflows.workflow_executor import StaticWorkflowExecutor
from jarvis.kernel.config import settings
from jarvis.kernel.db import Base

TURNS: list = []  # ModelResponses the native model returns, in order
SEEN: list = []   # (messages, tool names) per model request


@register_provider_type("native-scripted")
class NativeScriptedProvider(LLMProvider):
    """A Pydantic AI FunctionModel that replays TURNS; records what each request contained."""

    def build_model(self, request, http_client):
        def respond(messages, info):
            SEEN.append((list(messages), [t.name for t in info.function_tools]))
            return TURNS.pop(0) if TURNS else ModelResponse(parts=[TextPart("Done.")])

        return FunctionModel(respond, model_name="native-scripted")


@register_provider_type("text-only")
class TextOnlyProvider(LLMProvider):
    """A plugin that only overrides generate(): no native tools, so agents use text directives."""

    def generate(self, request):
        SEEN.append((request.prompt, []))
        text = TURNS.pop(0) if TURNS else "Done."
        return LLMResponse(text=text, provider=self.config.name, model="text-only")


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDERS_FILE", None)
    monkeypatch.setattr(settings, "LLM_PROVIDERS_JSON", None)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "")
    llm.registry._RUNTIME_CONFIGS.clear()
    reload_providers()
    register_provider(ProviderConfig(name="native", type="native-scripted"))
    register_provider(ProviderConfig(name="text-only", type="text-only"))
    TURNS.clear()
    SEEN.clear()
    yield
    llm.registry._RUNTIME_CONFIGS.clear()
    reload_providers()


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "TOOL_WORKSPACE_ROOTS", str(tmp_path))
    (tmp_path / "facts.txt").write_text("The answer is 42")
    return tmp_path


def make_agent(db, provider="native", **version_kwargs):
    return AgentService(db).create_agent(AgentCreate(
        name=f"Agent-{provider}", role="Tester",
        initial_version=AgentVersionCreate(system_prompt="Test.", model_provider=provider,
                                           model_name=provider, **version_kwargs),
    ))


def event_payloads(db, execution_id, event_type):
    return [e.payload for e in db.query(ExecutionEvent).filter_by(execution_id=execution_id).all()
            if e.event_type == event_type]


def call(tool, args, call_id="call-1"):
    return ModelResponse(parts=[ToolCallPart(tool_name=tool, args=args, tool_call_id=call_id)])


def tool_returns(messages):
    return [p for m in messages if isinstance(m, ModelRequest) for p in m.parts if isinstance(p, ToolReturnPart)]


# ── executor: native tool loop ──────────────────────────────────────────────

def test_native_tool_call_runs_and_result_is_returned_to_the_model(db, workspace):
    agent = make_agent(db, tool_policy={"allowed": ["read_project_file"]})
    TURNS.extend([call("read_project_file", {"file_path": "facts.txt"}), ModelResponse(parts=[TextPart("It says 42.")])])

    run = SimpleAgentExecutor(db).execute(task="What does facts.txt say?", agent_id=agent.id)

    assert run.status == "COMPLETED"
    assert run.output_data["response"] == "It says 42."
    assert run.output_data["tool_rounds"] == 1
    assert [r["status"] for r in run.output_data["tool_results"]] == ["success"]
    first_messages, tools_offered = SEEN[0]
    assert tools_offered == ["read_project_file"]  # sent as native function definitions
    prompt = first_messages[0].parts[1].content
    assert "function calling" in prompt and "TOOL: tool_name" not in prompt
    returned = tool_returns(SEEN[1][0])
    assert returned[0].tool_call_id == "call-1" and "The answer is 42" in returned[0].content
    assert event_payloads(db, run.id, "context_prepared")[0]["tool_mode"] == "native"


def test_native_tool_needing_review_pauses_then_runs_after_approval(db, workspace):
    agent = make_agent(db, tool_policy={"requires_approval": ["list_directory"]})
    TURNS.append(call("list_directory", {}))

    run = SimpleAgentExecutor(db).execute(task="List files", agent_id=agent.id)

    assert run.status == "WAITING_FOR_APPROVAL"
    assert len(SEEN) == 1  # the model is not called again until a person decides
    approval = db.query(ExecutionApprovalRequest).filter_by(execution_id=run.id).one()
    assert (approval.request_type, approval.tool_name, approval.status) == ("TOOL_EXECUTION", "list_directory", "PENDING")

    resumed = StaticWorkflowExecutor(db).resume_execution(run.id, approval.id, "APPROVED")
    assert resumed.status == "COMPLETED"
    assert [r["status"] for r in resumed.output_data["tool_results"]] == ["success"]


def test_native_tool_outside_policy_is_denied_and_reported_back(db, workspace):
    agent = make_agent(db, tool_policy={"allowed": ["read_project_file"]})
    TURNS.extend([call("list_directory", {}), ModelResponse(parts=[TextPart("Cannot list.")])])

    run = SimpleAgentExecutor(db).execute(task="t", agent_id=agent.id)

    assert run.status == "COMPLETED"
    assert run.output_data["tool_results"][0]["status"] == "denied"
    assert '"denied"' in tool_returns(SEEN[1][0])[0].content


def test_malformed_native_arguments_are_fed_back_as_errors(db, workspace):
    agent = make_agent(db, tool_policy={"allowed": ["read_project_file"]})
    TURNS.extend([call("read_project_file", "{not json"), ModelResponse(parts=[TextPart("Retrying later.")])])

    run = SimpleAgentExecutor(db).execute(task="t", agent_id=agent.id)

    result = run.output_data["tool_results"][0]
    assert result["status"] == "error" and "invalid arguments" in result["error"]
    assert "invalid arguments" in tool_returns(SEEN[1][0])[0].content


def test_native_tool_rounds_are_bounded(db, workspace, monkeypatch):
    monkeypatch.setattr(settings, "MAX_TOOL_ROUNDS", 2)
    agent = make_agent(db, tool_policy={"allowed": ["git_diff"]})
    TURNS.extend([call("git_diff", {}, f"c{i}") for i in range(5)])

    run = SimpleAgentExecutor(db).execute(task="loop", agent_id=agent.id)

    assert run.output_data["tool_rounds"] == 2
    assert len(SEEN) == 2
    assert event_payloads(db, run.id, "tool_round_limit_reached")


def test_memory_directives_still_work_with_native_tools(db, workspace):
    agent = make_agent(db, tool_policy={"allowed": ["git_diff"]})
    TURNS.append(ModelResponse(parts=[TextPart('Noted.\nMEMORY: {"scope": "agent", "key": "pref", "content": "short answers"}')]))
    run = SimpleAgentExecutor(db).execute(task="t", agent_id=agent.id)
    assert event_payloads(db, run.id, "memory_persisted")


# ── directive fallback ──────────────────────────────────────────────────────

def test_text_only_provider_uses_directives(db, workspace):
    agent = make_agent(db, provider="text-only", tool_policy={"allowed": ["read_project_file"]})
    TURNS.extend(['TOOL: read_project_file({"file_path": "facts.txt"})', "It says 42."])

    run = SimpleAgentExecutor(db).execute(task="t", agent_id=agent.id)

    assert run.status == "COMPLETED"
    assert run.output_data["response"] == "It says 42."
    assert "TOOL: tool_name" in SEEN[0][0]  # told to write directives
    assert "The answer is 42" in SEEN[1][0]
    assert event_payloads(db, run.id, "context_prepared")[0]["tool_mode"] == "directives"


def test_native_tools_can_be_turned_off_per_provider(db, workspace):
    register_provider(ProviderConfig(name="native", type="native-scripted", options={"native_tools": False}))
    agent = make_agent(db, tool_policy={"allowed": ["read_project_file"]})
    run = SimpleAgentExecutor(db).execute(task="t", agent_id=agent.id)
    assert event_payloads(db, run.id, "context_prepared")[0]["tool_mode"] == "directives"
    assert SEEN[0][1] == []  # no function definitions sent


def test_agent_without_tools_uses_plain_generation(db):
    agent = make_agent(db)
    run = SimpleAgentExecutor(db).execute(task="t", agent_id=agent.id)
    assert run.status == "COMPLETED" and run.output_data["response"] == "Done."
    assert event_payloads(db, run.id, "context_prepared")[0]["tool_mode"] == "directives"


# ── chat(): wire format and FallbackModel ───────────────────────────────────

@pytest.fixture
def http(monkeypatch):
    captured, responses = [], {}

    def handler(request):
        captured.append(request)
        for fragment, (status, body) in responses.items():
            if fragment in str(request.url):
                return httpx2.Response(status, json=body)
        return httpx2.Response(404, json={"error": "no route"})

    monkeypatch.setattr(LLMProvider, "http_client",
                        lambda self: httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))
    return SimpleNamespace(captured=captured, responses=responses)


GIT_DIFF = ToolDefinition(name="git_diff", description="Show changes",
                          parameters_json_schema={"type": "object", "properties": {}})


def test_openai_tools_go_out_as_functions_and_calls_come_back(http):
    http.responses["/chat/completions"] = (200, {
        "id": "c1", "object": "chat.completion", "created": 1, "model": "gpt-x",
        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": None,
            "tool_calls": [{"id": "call_9", "type": "function",
                            "function": {"name": "git_diff", "arguments": "{}"}}]}}],
        "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
    })
    register_provider(ProviderConfig(name="gw", type="openai", base_url="https://gw.local/v1", api_key="k",
                                     default_model="gpt-x"))

    result = chat("gw", [ModelRequest(parts=[UserPromptPart("diff please")])], LLMRequest(prompt=""), tools=[GIT_DIFF])

    body = json.loads(http.captured[0].content)
    assert body["tools"][0]["function"]["name"] == "git_diff"
    assert [(c.tool_name, c.tool_call_id) for c in result.response.tool_calls] == [("git_diff", "call_9")]
    assert (result.provider, result.fallback_reason) == ("gw", None)


def test_chat_falls_back_through_fallback_model(http, monkeypatch):
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "mock")
    http.responses["/chat/completions"] = (500, {"error": "boom"})
    register_provider(ProviderConfig(name="gw", type="openai", base_url="https://gw.local/v1", api_key="k",
                                     default_model="gpt-x"))

    result = chat("gw", [ModelRequest(parts=[UserPromptPart("hi")])], LLMRequest(prompt=""), tools=[GIT_DIFF])

    assert result.provider == "mock"
    assert "HTTP 500" in result.fallback_reason
    assert "Execution Result" in result.response.text


def test_chat_falls_back_when_the_provider_is_unknown(monkeypatch):
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "mock")
    result = chat("nope", [ModelRequest(parts=[UserPromptPart("hi")])], LLMRequest(prompt=""))
    assert result.provider == "mock" and "Unknown LLM provider" in result.fallback_reason


def test_executor_records_native_fallback(db, workspace, http, monkeypatch):
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "mock")
    http.responses["/chat/completions"] = (503, {"error": "down"})
    register_provider(ProviderConfig(name="gw", type="openai", base_url="https://gw.local/v1", api_key="k",
                                     default_model="gpt-x"))
    agent = make_agent(db, provider="gw", tool_policy={"allowed": ["git_diff"]})

    run = SimpleAgentExecutor(db).execute(task="t", agent_id=agent.id)

    assert run.status == "COMPLETED"
    completed = event_payloads(db, run.id, "llm_call_completed")[0]
    assert completed["provider"] == "mock" and "HTTP 503" in completed["fallback_reason"]

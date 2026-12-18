"""The simple agent executor: one agent invocation with permission-gated tools.

The loop is: build context -> call the model -> run requested tools through the
permission engine -> feed results back -> ... until the model answers without tools,
a tool needs human approval, or MAX_TOOL_ROUNDS is reached.

Two tool modes:
- **native**: the provider runs on Pydantic AI with native tool calling, so tools are
  sent as function definitions and come back as tool calls;
- **directives**: for providers without native tool calling (or `native_tools: false`),
  the model writes `TOOL: name({...})` lines, as before.

Both modes accept `MEMORY: {...}` lines, and a REVIEW decision always creates an
approval request and pauses the execution (WAITING_FOR_APPROVAL) until a person decides.
"""
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.tools import ToolDefinition
from sqlalchemy.orm import Session

from jarvis.kernel.config import settings
from jarvis.engine.models.executions import Execution, ExecutionEvent, ExecutionApprovalRequest
from jarvis.engine.agents.agent_service import AgentService
from jarvis.engine.projects.project_service import ProjectService
from jarvis.engine.agents.context_builder import ContextBuilder
from jarvis.engine.tools.builtin import BUILTIN_TOOL_MAP
from jarvis.engine.tools.tool_registry import ToolRegistry
from jarvis.engine.memory.memory_manager import MemoryManager
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.engine.agents.directives import MAX_TOOL_CALLS_PER_TURN, ToolCall, parse_directives
from jarvis.engine.llm import LLMProviderError, LLMRequest, UnifiedLLMProvider, chat, get_provider
from jarvis.engine.llm.base import response_stop_reason, response_text

# Cap on serialized tool output fed back to the model per round.
MAX_TOOL_RESULT_CHARS = 8000
DEFAULT_MEMORY_WRITE_SCOPES = ["agent", "project"]


@dataclass
class _Run:
    """Mutable state of one execution."""
    execution_id: str
    task: str
    agent_id: str
    project_id: Optional[str]
    composed_prompt: str
    system_prompt: str
    agent_version: Any
    native: bool
    tool_definitions: List[ToolDefinition] = field(default_factory=list)
    messages: List[ModelMessage] = field(default_factory=list)
    last_response: Optional[ModelResponse] = None
    final_response: str = ""
    tool_results: List[Dict[str, Any]] = field(default_factory=list)
    round_tool_results: List[Dict[str, Any]] = field(default_factory=list)
    tool_round: int = 0
    pending_approvals: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class SimpleAgentExecutor:
    """
    Simple Agent Execution Harness.
    Executes a single agent invocation using structured execution context,
    permission-gated tool execution with results fed back to the model
    (bounded by MAX_TOOL_ROUNDS), token accounting, and policy-checked
    memory candidate promotion.
    """

    def __init__(self, db: Session):
        self.db = db
        self.agent_service = AgentService(db)
        self.project_service = ProjectService(db)
        self.context_builder = ContextBuilder(db)
        self.tool_registry = ToolRegistry(db)
        self.memory_manager = MemoryManager(db)

    def execute(
        self,
        task: str,
        agent_id: str,
        project_id: Optional[str] = None,
        override_config: Optional[Dict[str, Any]] = None,
        parent_execution_id: Optional[str] = None,
        prompt_overlay: Optional[str] = None
    ) -> Execution:
        start_time = time.time()

        # 1. Resolve Agent & Version
        agent = self.agent_service.get_agent(agent_id)
        if not agent:
            raise ValueError(f"Agent with ID '{agent_id}' not found.")

        agent_version = self.agent_service.get_active_version(agent)
        if not agent_version:
            raise ValueError(f"Agent '{agent.name}' has no active version.")

        # 2. Resolve Project
        project = None
        if project_id:
            project = self.project_service.get_project(project_id)
            if not project:
                raise ValueError(f"Project with ID '{project_id}' not found.")

        # 3. Create Execution Record in DB
        execution = Execution(
            parent_execution_id=parent_execution_id,
            type="SIMPLE",
            agent_id=agent.id,
            agent_version_id=agent_version.id,
            project_id=project.id if project else None,
            input_data={"task": task, "override_config": override_config or {}},
            status="RUNNING",
            started_at=datetime.now(timezone.utc)
        )
        self.db.add(execution)
        self.db.commit()
        self.db.refresh(execution)

        # 4. Record Initial Event
        self._record_event(execution.id, "execution_started", {"agent_id": agent.id, "version": agent_version.version})

        # 5. Build Execution Context (native tool calling when the provider supports it)
        visible_tools = ContextBuilder._visible_tools(agent_version.tool_policy or {})
        native = bool(visible_tools) and self._supports_native_tools(agent_version.model_provider)
        exec_ctx = self.context_builder.build_context(
            task=task,
            agent=agent,
            agent_version=agent_version,
            project=project,
            override_config=override_config,
            native_tools=native,
        )
        execution.configuration_snapshot = exec_ctx.to_dict()
        self.db.commit()

        system_prompt = agent_version.system_prompt
        if prompt_overlay:
            system_prompt += f"\n\n[WORKFLOW OVERLAY INSTRUCTIONS]\n{prompt_overlay}"

        run = _Run(
            execution_id=execution.id,
            task=task,
            agent_id=agent.id,
            project_id=project.id if project else None,
            composed_prompt=exec_ctx.composed_prompt,
            system_prompt=system_prompt,
            agent_version=agent_version,
            native=native,
            tool_definitions=self._tool_definitions(exec_ctx.tools_allowed) if native else [],
        )
        if native:
            run.messages = [ModelRequest(parts=[SystemPromptPart(system_prompt), UserPromptPart(exec_ctx.composed_prompt)])]

        # 6. Run the loop: call the model, run tools, feed results back
        try:
            self._record_event(run.execution_id, "context_prepared", {
                "composed_prompt_len": len(run.composed_prompt),
                "tool_mode": "native" if native else "directives",
            })
            while True:
                self._call_llm(run)
                self._process_tools_and_memory(run)
                if not self._should_continue(run):
                    break

            execution.status = "WAITING_FOR_APPROVAL" if run.pending_approvals else "COMPLETED"
            execution.output_data = {
                "response": run.final_response,
                "tool_results": run.tool_results,
                "tool_rounds": run.tool_round,
            }
            execution.input_tokens = run.input_tokens
            execution.output_tokens = run.output_tokens
            execution.total_tokens = run.total_tokens

        except Exception as e:
            execution.status = "FAILED"
            execution.error_message = str(e)
            self._record_event(execution.id, "execution_error", {"error": str(e)})

        execution.execution_time_ms = round((time.time() - start_time) * 1000, 2)
        if execution.status != "WAITING_FOR_APPROVAL":
            execution.completed_at = datetime.now(timezone.utc)

        self.db.commit()
        self.db.refresh(execution)
        return execution

    # ── model calls ────────────────────────────────────────────────────────

    @staticmethod
    def _supports_native_tools(provider_name: str) -> bool:
        try:
            return get_provider(provider_name).supports_native_tools
        except LLMProviderError:
            return False  # unknown or misconfigured: the directive path falls back as before

    @staticmethod
    def _tool_definitions(tool_names: List[str]) -> List[ToolDefinition]:
        return [
            ToolDefinition(
                name=name,
                description=BUILTIN_TOOL_MAP[name]["description"],
                parameters_json_schema=BUILTIN_TOOL_MAP[name].get("input_schema") or {"type": "object", "properties": {}},
            )
            for name in tool_names if name in BUILTIN_TOOL_MAP
        ]

    def _call_llm(self, run: _Run) -> None:
        agent_ver = run.agent_version
        self._record_event(run.execution_id, "llm_call_started", {
            "provider": agent_ver.model_provider,
            "model": agent_ver.model_name,
            "round": run.tool_round,
        })
        if run.native:
            result = chat(
                agent_ver.model_provider,
                run.messages,
                LLMRequest(prompt="", model=agent_ver.model_name, temperature=agent_ver.temperature),
                tools=run.tool_definitions,
            )
            response = result.response
            run.last_response = response
            run.messages.append(response)
            res = {
                "text": response_text(response),
                "provider": result.provider,
                "model": response.model_name,
                "input_tokens": response.usage.input_tokens or 0,
                "output_tokens": response.usage.output_tokens or 0,
                "stop_reason": response_stop_reason(response),
                "fallback_reason": result.fallback_reason,
            }
            res["total_tokens"] = res["input_tokens"] + res["output_tokens"]
        else:
            provider = UnifiedLLMProvider(
                provider=agent_ver.model_provider,
                model_name=agent_ver.model_name,
                temperature=agent_ver.temperature
            )
            prompt = run.composed_prompt if run.tool_round == 0 else self._prompt_with_tool_results(run)
            res = provider.generate(prompt=prompt, system_prompt=run.system_prompt)

        completed_payload = {
            "provider": res.get("provider"),
            "model": res.get("model"),
            "tokens": res.get("total_tokens", 0),
            "stop_reason": res.get("stop_reason"),
            "round": run.tool_round,
        }
        if res.get("fallback_reason"):
            completed_payload["fallback_reason"] = res["fallback_reason"]
        self._record_event(run.execution_id, "llm_call_completed", completed_payload)

        run.final_response = res.get("text", "")
        run.input_tokens += res.get("input_tokens", 0)
        run.output_tokens += res.get("output_tokens", 0)

    # ── tools and memory ───────────────────────────────────────────────────

    def _process_tools_and_memory(self, run: _Run) -> None:
        """Runs requested tools through the permission engine and persists permitted memory proposals."""
        execution_id = run.execution_id
        parsed = parse_directives(run.final_response)

        for err in parsed.errors:
            self._record_event(execution_id, "directive_parse_error", {"error": err})

        round_results: List[Dict[str, Any]] = []
        returns: List[ToolReturnPart] = []

        native_calls: List[ToolCallPart] = list(run.last_response.tool_calls) if run.native and run.last_response else []
        for index, part in enumerate(native_calls):
            if index >= MAX_TOOL_CALLS_PER_TURN:
                res = {"status": "error", "tool_name": part.tool_name,
                       "error": f"TOOL {part.tool_name}: more than {MAX_TOOL_CALLS_PER_TURN} tool calls in one turn; ignored."}
            else:
                try:
                    args = part.args_as_dict()
                    if "INVALID_JSON" in args:  # Pydantic AI's marker for arguments that aren't JSON
                        raise ValueError(f"not a JSON object: {str(args['INVALID_JSON'])[:200]}")
                except Exception as e:  # malformed arguments from the model
                    res = {"status": "error", "tool_name": part.tool_name, "error": f"TOOL {part.tool_name}: invalid arguments: {e}"}
                else:
                    res = self._run_tool(run, ToolCall(name=part.tool_name, args=args))
            round_results.append(res)
            returns.append(ToolReturnPart(tool_name=part.tool_name, content=self._clip(res), tool_call_id=part.tool_call_id))

        directive_results = [self._run_tool(run, call) for call in parsed.tool_calls]
        # Malformed tool directives are fed back so the model can correct itself.
        directive_results.extend({"status": "error", "error": err} for err in parsed.errors if err.startswith("TOOL"))
        round_results.extend(directive_results)

        for mem_data in parsed.memories:
            self._persist_memory(run, mem_data)

        if run.native and (returns or directive_results):
            parts: list = list(returns)
            if directive_results:
                parts.append(UserPromptPart(
                    f"=== TOOL RESULTS (round {run.tool_round}) ===\n{self._clip(directive_results)}"
                ))
            run.messages.append(ModelRequest(parts=parts))

        run.tool_results = run.tool_results + round_results
        run.round_tool_results = round_results
        run.tool_round += 1 if round_results else 0

    def _run_tool(self, run: _Run, call: ToolCall) -> Dict[str, Any]:
        self._record_event(run.execution_id, "tool_requested", {"tool_name": call.name, "args": call.args})
        res = self.tool_registry.execute_tool(
            agent_version=run.agent_version,
            tool_name=call.name,
            tool_args=call.args,
            execution_id=run.execution_id,
            project_id=run.project_id
        )
        res = {**res, "args": call.args}
        if res.get("status") == "pending_approval":
            run.pending_approvals += 1
        self._record_event(run.execution_id, "tool_executed", res)
        return res

    def _should_continue(self, run: _Run) -> bool:
        if not run.round_tool_results:
            return False  # model answered without requesting tools
        if run.pending_approvals:
            return False  # wait for a human before continuing
        if run.tool_round >= settings.MAX_TOOL_ROUNDS:
            self._record_event(run.execution_id, "tool_round_limit_reached",
                               {"max_tool_rounds": settings.MAX_TOOL_ROUNDS})
            return False
        return True

    # ── helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _clip(results: Any) -> str:
        text = json.dumps(results, default=str, indent=1)
        if len(text) > MAX_TOOL_RESULT_CHARS:
            text = text[:MAX_TOOL_RESULT_CHARS] + "\n...[truncated]"
        return text

    def _prompt_with_tool_results(self, run: _Run) -> str:
        return (
            f"{run.composed_prompt}\n\n"
            f"=== YOUR PREVIOUS RESPONSE ===\n{run.final_response}\n\n"
            f"=== TOOL RESULTS (round {run.tool_round}) ===\n{self._clip(run.round_tool_results)}\n\n"
            f"Continue the task using these results. Only request another tool if you still need it."
        )

    def _persist_memory(self, run: _Run, mem_data: Dict[str, Any]) -> None:
        execution_id = run.execution_id
        policy = run.agent_version.memory_policy or {}
        scope = str(mem_data.get("scope", "agent")).lower()

        if not policy.get("write", True):
            self._record_event(execution_id, "memory_proposal_rejected",
                               {"reason": "Agent memory policy does not allow writes.", "proposal": mem_data})
            return
        write_scopes = policy.get("write_scopes", DEFAULT_MEMORY_WRITE_SCOPES)
        if scope not in write_scopes:
            self._record_event(execution_id, "memory_proposal_rejected",
                               {"reason": f"Scope '{scope}' not in write_scopes {write_scopes}.", "proposal": mem_data})
            return

        target_id = run.agent_id if scope == "agent" else run.project_id if scope == "project" else None
        try:
            if not (mem_data.get("key") and mem_data.get("content")):
                raise ValueError("Memory proposal requires 'key' and 'content'.")
            importance = float(mem_data.get("importance", 1.0))
            candidate = MemoryCandidateCreate(
                scope=scope,
                target_id=target_id,
                category=mem_data.get("category", "learned_insight"),
                key=str(mem_data["key"]),
                content=str(mem_data["content"]),
                importance=max(0.0, min(importance, 1.0)),
                provenance={"execution_id": execution_id}
            )
            saved = self.memory_manager.save_memory_candidate(candidate)
            self._record_event(execution_id, "memory_persisted", saved)
        except Exception as e:
            self._record_event(execution_id, "memory_proposal_error", {"error": str(e)})

    # ── human approval of a REVIEW-gated tool ──────────────────────────────

    def resolve_tool_approval(
        self,
        execution: Execution,
        approval: ExecutionApprovalRequest,
        feedback: Optional[str] = None
    ) -> Execution:
        """
        Called after a TOOL_EXECUTION approval has been resolved. Runs the tool if approved,
        records the outcome, and completes the execution once no approvals remain pending.
        """
        if approval.status == "APPROVED":
            res = self.tool_registry.execute_preauthorized_tool(
                tool_name=approval.tool_name,
                tool_args=approval.tool_args or {},
                execution_id=execution.id,
                actor="human_approval",
                project_id=execution.project_id,
            )
        else:
            res = {"status": "rejected", "decision": "REJECTED", "tool_name": approval.tool_name,
                   "reason": feedback or "Rejected by reviewer."}
        res = {**res, "args": approval.tool_args or {}, "approval_id": approval.id}
        self._record_event(execution.id, "tool_approval_resolved", res)

        output = dict(execution.output_data or {})
        output["tool_results"] = [
            r for r in output.get("tool_results", [])
            if not (r.get("status") == "pending_approval" and r.get("tool_name") == approval.tool_name
                    and r.get("args") == (approval.tool_args or {}))
        ] + [res]
        execution.output_data = output

        still_pending = self.db.query(ExecutionApprovalRequest).filter(
            ExecutionApprovalRequest.execution_id == execution.id,
            ExecutionApprovalRequest.status == "PENDING",
        ).count()
        if not still_pending:
            execution.status = "COMPLETED"
            execution.completed_at = datetime.now(timezone.utc)

        self.db.commit()
        self.db.refresh(execution)
        return execution

    def _record_event(self, execution_id: str, event_type: str, payload: Dict[str, Any]):
        event = ExecutionEvent(
            execution_id=execution_id,
            event_type=event_type,
            payload=json.loads(json.dumps(payload, default=str))
        )
        self.db.add(event)
        self.db.commit()

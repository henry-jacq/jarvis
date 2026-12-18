import json
import time
from datetime import datetime, timezone
from typing import Dict, Any, Optional, TypedDict, List
from sqlalchemy.orm import Session
from langgraph.graph import StateGraph, END

from jarvis.kernel.config import settings
from jarvis.engine.models.executions import Execution, ExecutionEvent, ExecutionApprovalRequest
from jarvis.engine.agents.agent_service import AgentService
from jarvis.engine.projects.project_service import ProjectService
from jarvis.engine.agents.context_builder import ContextBuilder
from jarvis.engine.tools.tool_registry import ToolRegistry
from jarvis.engine.memory.memory_manager import MemoryManager
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.engine.agents.directives import parse_directives
from jarvis.engine.llm import UnifiedLLMProvider

# Cap on serialized tool output fed back to the model per round.
MAX_TOOL_RESULT_CHARS = 8000
DEFAULT_MEMORY_WRITE_SCOPES = ["agent", "project"]


class SimpleAgentState(TypedDict):
    execution_id: str
    task: str
    agent_id: str
    project_id: Optional[str]
    context: Optional[Dict[str, Any]]
    composed_prompt: str
    system_prompt: str
    agent_version: Any
    llm_output: Optional[Dict[str, Any]]
    tool_results: List[Dict[str, Any]]
    round_tool_results: List[Dict[str, Any]]
    tool_round: int
    pending_approvals: int
    final_response: str
    status: str
    error: Optional[str]
    input_tokens: int
    output_tokens: int
    total_tokens: int


class SimpleAgentExecutor:
    """
    LangGraph-backed Simple Agent Execution Harness.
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

        # 5. Build Execution Context
        exec_ctx = self.context_builder.build_context(
            task=task,
            agent=agent,
            agent_version=agent_version,
            project=project,
            override_config=override_config
        )
        execution.configuration_snapshot = exec_ctx.to_dict()
        self.db.commit()

        system_prompt = agent_version.system_prompt
        if prompt_overlay:
            system_prompt += f"\n\n[WORKFLOW OVERLAY INSTRUCTIONS]\n{prompt_overlay}"

        # 6. Build and Run LangGraph Execution Flow:
        #    prepare_context -> call_llm -> process_tools_and_memory -> (call_llm again | END)
        workflow = StateGraph(SimpleAgentState)
        workflow.add_node("prepare_context", self._node_prepare_context)
        workflow.add_node("call_llm", self._node_call_llm)
        workflow.add_node("process_tools_and_memory", self._node_process_tools_and_memory)

        workflow.set_entry_point("prepare_context")
        workflow.add_edge("prepare_context", "call_llm")
        workflow.add_edge("call_llm", "process_tools_and_memory")
        workflow.add_conditional_edges(
            "process_tools_and_memory",
            self._route_after_tools,
            {"call_llm": "call_llm", "end": END},
        )
        app = workflow.compile()

        initial_state: SimpleAgentState = {
            "execution_id": execution.id,
            "task": task,
            "agent_id": agent.id,
            "project_id": project.id if project else None,
            "context": exec_ctx.to_dict(),
            "composed_prompt": exec_ctx.composed_prompt,
            "system_prompt": system_prompt,
            "agent_version": agent_version,
            "llm_output": None,
            "tool_results": [],
            "round_tool_results": [],
            "tool_round": 0,
            "pending_approvals": 0,
            "final_response": "",
            "status": "RUNNING",
            "error": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0
        }

        try:
            final_state = app.invoke(
                initial_state,
                config={"recursion_limit": 10 + 3 * max(1, settings.MAX_TOOL_ROUNDS)},
            )

            execution.status = "WAITING_FOR_APPROVAL" if final_state["pending_approvals"] else "COMPLETED"
            execution.output_data = {
                "response": final_state["final_response"],
                "tool_results": final_state["tool_results"],
                "tool_rounds": final_state["tool_round"],
            }
            execution.input_tokens = final_state["input_tokens"]
            execution.output_tokens = final_state["output_tokens"]
            execution.total_tokens = final_state["total_tokens"]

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

    # ── graph nodes ────────────────────────────────────────────────────────

    def _node_prepare_context(self, state: SimpleAgentState) -> Dict[str, Any]:
        self._record_event(state["execution_id"], "context_prepared", {"composed_prompt_len": len(state["composed_prompt"])})
        return {"status": "CONTEXT_READY"}

    def _node_call_llm(self, state: SimpleAgentState) -> Dict[str, Any]:
        agent_ver = state["agent_version"]
        provider = UnifiedLLMProvider(
            provider=agent_ver.model_provider,
            model_name=agent_ver.model_name,
            temperature=agent_ver.temperature
        )

        prompt = state["composed_prompt"]
        if state["tool_round"] > 0:
            prompt = self._prompt_with_tool_results(state)

        self._record_event(state["execution_id"], "llm_call_started", {
            "provider": agent_ver.model_provider,
            "model": agent_ver.model_name,
            "round": state["tool_round"],
        })

        res = provider.generate(prompt=prompt, system_prompt=state["system_prompt"])

        completed_payload = {
            "provider": res.get("provider"),
            "model": res.get("model"),
            "tokens": res.get("total_tokens", 0),
            "stop_reason": res.get("stop_reason"),
            "round": state["tool_round"],
        }
        if res.get("fallback_reason"):
            completed_payload["fallback_reason"] = res["fallback_reason"]
        self._record_event(state["execution_id"], "llm_call_completed", completed_payload)

        return {
            "llm_output": res,
            "final_response": res.get("text", ""),
            "input_tokens": state["input_tokens"] + res.get("input_tokens", 0),
            "output_tokens": state["output_tokens"] + res.get("output_tokens", 0),
            "total_tokens": state["total_tokens"] + res.get("total_tokens", 0),
        }

    def _node_process_tools_and_memory(self, state: SimpleAgentState) -> Dict[str, Any]:
        """Runs requested tools through the permission engine and persists permitted memory proposals."""
        execution_id = state["execution_id"]
        project_id = state["project_id"]
        parsed = parse_directives(state["final_response"])

        for err in parsed.errors:
            self._record_event(execution_id, "directive_parse_error", {"error": err})

        round_results: List[Dict[str, Any]] = []
        pending = state["pending_approvals"]
        for call in parsed.tool_calls:
            self._record_event(execution_id, "tool_requested", {"tool_name": call.name, "args": call.args})
            res = self.tool_registry.execute_tool(
                agent_version=state["agent_version"],
                tool_name=call.name,
                tool_args=call.args,
                execution_id=execution_id,
                project_id=project_id
            )
            res = {**res, "args": call.args}
            if res.get("status") == "pending_approval":
                pending += 1
            self._record_event(execution_id, "tool_executed", res)
            round_results.append(res)

        # Malformed tool calls are fed back so the model can correct itself.
        round_results.extend({"status": "error", "error": err} for err in parsed.errors if err.startswith("TOOL"))

        for mem_data in parsed.memories:
            self._persist_memory(state, mem_data)

        return {
            "tool_results": state["tool_results"] + round_results,
            "round_tool_results": round_results,
            "tool_round": state["tool_round"] + (1 if round_results else 0),
            "pending_approvals": pending,
        }

    def _route_after_tools(self, state: SimpleAgentState) -> str:
        if not state["round_tool_results"]:
            return "end"  # model answered without requesting tools
        if state["pending_approvals"]:
            return "end"  # wait for a human before continuing
        if state["tool_round"] >= settings.MAX_TOOL_ROUNDS:
            self._record_event(state["execution_id"], "tool_round_limit_reached",
                               {"max_tool_rounds": settings.MAX_TOOL_ROUNDS})
            return "end"
        return "call_llm"

    # ── helpers ────────────────────────────────────────────────────────────

    def _prompt_with_tool_results(self, state: SimpleAgentState) -> str:
        results = json.dumps(state["round_tool_results"], default=str, indent=1)
        if len(results) > MAX_TOOL_RESULT_CHARS:
            results = results[:MAX_TOOL_RESULT_CHARS] + "\n...[truncated]"
        return (
            f"{state['composed_prompt']}\n\n"
            f"=== YOUR PREVIOUS RESPONSE ===\n{state['final_response']}\n\n"
            f"=== TOOL RESULTS (round {state['tool_round']}) ===\n{results}\n\n"
            f"Continue the task using these results. Only request another tool if you still need it."
        )

    def _persist_memory(self, state: SimpleAgentState, mem_data: Dict[str, Any]) -> None:
        execution_id = state["execution_id"]
        policy = state["agent_version"].memory_policy or {}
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

        target_id = state["agent_id"] if scope == "agent" else state["project_id"] if scope == "project" else None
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

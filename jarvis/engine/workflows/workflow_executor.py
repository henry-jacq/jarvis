import time
import json
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List
from sqlalchemy.orm import Session

from jarvis.kernel.config import settings
from jarvis.engine.models.executions import Execution, ExecutionEvent, ExecutionApprovalRequest
from jarvis.engine.models.workflows import WorkflowNode, WorkflowEdge, WorkflowAgentBinding
from jarvis.engine.workflows.workflow_service import WorkflowService
from jarvis.engine.agents.agent_service import AgentService
from jarvis.engine.tools.tool_registry import ToolRegistry
from jarvis.engine.workflows.workflow_compiler import WorkflowCompiler
from jarvis.engine.workflows.safe_eval import safe_eval
from jarvis.engine.agents.executor import SimpleAgentExecutor
from jarvis.engine.policy.confirm import ConfirmationRequired
from jarvis.engine.policy.effects import is_on_screen_only


class WorkflowExecutionError(RuntimeError):
    pass


class StaticWorkflowExecutor:
    """
    Multi-Agent Static & Dynamic Workflow Execution Engine.

    - Agent nodes run as child SIMPLE executions (tools, memory, approvals, events).
    - Edge conditions are evaluated with a restricted evaluator (no Python eval).
    - human_approval nodes and REVIEW-gated tools inside agent nodes pause the run
      as WAITING_FOR_APPROVAL; resume continues on the version the run started with.
    """

    def __init__(self, db: Session):
        self.db = db
        self.workflow_service = WorkflowService(db)
        self.agent_service = AgentService(db)
        self.tool_registry = ToolRegistry(db)
        self.compiler = WorkflowCompiler()

    # ── public API ─────────────────────────────────────────────────────────

    def execute(
        self,
        workflow_id: str,
        task: str,
        project_id: Optional[str] = None,
        override_config: Optional[Dict[str, Any]] = None,
        parent_execution_id: Optional[str] = None
    ) -> Execution:
        start_time = time.time()

        wf = self.workflow_service.get_workflow(workflow_id)
        if not wf:
            raise ValueError(f"Workflow '{workflow_id}' not found.")
        ver = self.workflow_service.get_active_version(workflow_id)
        if not ver:
            raise ValueError(f"Workflow '{wf.name}' has no active published version.")

        details = self.workflow_service.get_version_details(ver.id)
        val_result = self.compiler.validate_graph(details["nodes"], details["edges"])

        execution = Execution(
            parent_execution_id=parent_execution_id,
            type="STATIC_WORKFLOW",
            project_id=project_id,
            input_data={
                "task": task,
                "workflow_id": wf.id,
                "version": ver.version,
                "version_id": ver.id,  # pinned: resume uses this exact graph
                "override_config": override_config or {},
            },
            status="RUNNING",
            started_at=datetime.now(timezone.utc)
        )
        self.db.add(execution)
        self.db.commit()
        self.db.refresh(execution)

        self._record_event(execution.id, "workflow_started", {"workflow_name": wf.name, "version": ver.version})

        state_dict: Dict[str, Any] = {"task": task, "results": {}, "node_history": []}
        return self._run_execution_loop(execution, details, val_result["entry_node_key"], state_dict, start_time)

    def resume_execution(
        self,
        execution_id: str,
        approval_id: str,
        decision: str,
        feedback: Optional[str] = None,
        confirmed: bool = False,
    ) -> Execution:
        """Resolve a pending approval (workflow node gate or gated tool call) and continue the run.

        `confirmed` says the caller has just spent a ConfirmToken for it (only the facade does).
        """
        execution = self.db.query(Execution).filter(Execution.id == execution_id).first()
        if not execution:
            raise ValueError(f"Execution '{execution_id}' not found.")
        approval = self.workflow_service.get_approval_request(approval_id)
        if not approval or approval.execution_id != execution.id:
            raise ValueError(f"Approval '{approval_id}' does not belong to execution '{execution_id}'.")
        if approval.request_type == "CONNECTOR_ACTION":
            raise ValueError(f"Approval '{approval_id}' is a connector action; decide it through the facade.")
        on_screen_only = approval.on_screen_only or is_on_screen_only(self.db, approval.tool_name)
        if (decision or "").upper() == "APPROVED" and on_screen_only and not confirmed:
            raise ConfirmationRequired(f"Approval '{approval_id}' has to be confirmed on the Jarvis desktop.")
        if execution.status != "WAITING_FOR_APPROVAL":
            raise ValueError(f"Execution '{execution_id}' is not waiting for approval (status {execution.status}).")

        approval = self.workflow_service.resolve_approval_request(approval_id, decision, feedback)

        if approval.request_type == "TOOL_EXECUTION":
            execution = SimpleAgentExecutor(self.db).resolve_tool_approval(execution, approval, feedback)
            if execution.status == "COMPLETED" and execution.parent_execution_id:
                self._continue_parent_after_child(execution)
                self.db.refresh(execution)
            return execution

        # NODE_APPROVAL
        if approval.status == "REJECTED":
            execution.status = "CANCELLED"
            execution.error_message = f"Execution rejected by reviewer. Feedback: {feedback or 'None'}"
            execution.completed_at = datetime.now(timezone.utc)
            self._record_event(execution.id, "workflow_rejected", {"approval_id": approval_id, "feedback": feedback})
            self.db.commit()
            self.db.refresh(execution)
            return execution

        checkpoint = self._find_checkpoint(execution.id, lambda s: s.get("approval_id") == approval.id)
        state_dict = checkpoint.state_snapshot["state"]
        node_key = checkpoint.node_key

        execution.status = "RUNNING"
        self._record_event(execution.id, "workflow_resumed", {"approval_id": approval_id, "node_key": node_key})

        details = self._load_pinned_version(execution)
        state_dict["results"][node_key] = f"Approved by human reviewer. Feedback: {feedback or 'Approved'}"
        state_dict["node_history"].append(node_key)
        next_node =self._select_next_node(execution.id, self._edge_map(details).get(node_key, []), state_dict)
        return self._run_execution_loop(execution, details, next_node, state_dict)

    # ── execution loop ─────────────────────────────────────────────────────

    def _run_execution_loop(
        self,
        execution: Execution,
        details: Dict[str, Any],
        current_node_key: Optional[str],
        state_dict: Dict[str, Any],
        start_time: Optional[float] = None
    ) -> Execution:
        start_time = start_time or time.time()
        node_map = {n.node_key: n for n in details["nodes"]}
        edge_map = self._edge_map(details)
        binding_map = {b.agent_id: b for b in details["bindings"]}
        task = state_dict.get("task", "")
        max_steps = settings.MAX_WORKFLOW_STEPS

        try:
            while current_node_key and current_node_key != "END":
                if len(state_dict["node_history"]) >= max_steps:
                    raise WorkflowExecutionError(
                        f"Workflow exceeded MAX_WORKFLOW_STEPS ({max_steps}); possible routing loop."
                    )
                node = node_map.get(current_node_key)
                if not node:
                    raise WorkflowExecutionError(f"Workflow routed to unknown node '{current_node_key}'.")

                self._record_event(execution.id, "workflow_node_started",
                                   {"node_key": current_node_key, "node_type": node.node_type})

                if node.node_type == "human_approval":
                    approval = self.workflow_service.create_approval_request(
                        execution_id=execution.id, node_key=current_node_key, request_type="NODE_APPROVAL"
                    )
                    return self._pause(execution, current_node_key, state_dict, start_time,
                                       {"approval_id": approval.id}, "human_approval_required")

                if node.node_type == "agent":
                    child = self._run_agent_node(execution, node, binding_map, state_dict, task)
                    execution.input_tokens = (execution.input_tokens or 0) + (child.input_tokens or 0)
                    execution.output_tokens = (execution.output_tokens or 0) + (child.output_tokens or 0)
                    if child.status == "WAITING_FOR_APPROVAL":
                        return self._pause(execution, current_node_key, state_dict, start_time,
                                           {"pending_child_execution_id": child.id}, "tool_approval_required")
                    node_result = (child.output_data or {}).get("response", "")

                elif node.node_type == "tool":
                    node_result = self._run_tool_node(execution, node)

                else:  # "condition" nodes only route
                    node_result = ""

                state_dict["results"][current_node_key] = node_result
                state_dict["node_history"].append(current_node_key)
                self.workflow_service.create_checkpoint(
                    execution_id=execution.id,
                    node_key=current_node_key,
                    state_snapshot={"node_key": current_node_key, "result": node_result, "state": state_dict}
                )
                self._record_event(execution.id, "workflow_node_completed", {"node_key": current_node_key})

                current_node_key = self._select_next_node(execution.id, edge_map.get(current_node_key, []), state_dict)

            execution.status = "COMPLETED"
            execution.output_data = state_dict
            execution.completed_at = datetime.now(timezone.utc)

        except Exception as e:
            execution.status = "FAILED"
            execution.error_message = str(e)
            execution.output_data = state_dict
            execution.completed_at = datetime.now(timezone.utc)
            self._record_event(execution.id, "workflow_error", {"error": str(e)})

        execution.total_tokens = (execution.input_tokens or 0) + (execution.output_tokens or 0)
        execution.execution_time_ms = (execution.execution_time_ms or 0) + round((time.time() - start_time) * 1000, 2)
        self.db.commit()
        self.db.refresh(execution)
        return execution

    def _run_agent_node(self, execution, node, binding_map, state_dict, task) -> Execution:
        if not node.agent_id:
            raise WorkflowExecutionError(f"Agent node '{node.node_key}' has no agent_id.")
        overlays = [o for o in (getattr(binding_map.get(node.agent_id), "prompt_overlay", None), node.prompt_overlay) if o]
        node_task = (
            f"Execute workflow node '{node.node_key}'. Initial Task: {task}\n"
            f"Prior Node Results: {json.dumps(state_dict['results'], default=str)}"
        )
        child = SimpleAgentExecutor(self.db).execute(
            task=node_task,
            agent_id=node.agent_id,
            project_id=execution.project_id,
            override_config=(execution.input_data or {}).get("override_config"),
            parent_execution_id=execution.id,
            prompt_overlay="\n".join(overlays) or None,
        )
        self._record_event(execution.id, "workflow_child_execution",
                           {"node_key": node.node_key, "child_execution_id": child.id, "status": child.status})
        if child.status == "FAILED":
            raise WorkflowExecutionError(f"Agent node '{node.node_key}' failed: {child.error_message}")
        return child

    def _run_tool_node(self, execution, node) -> Any:
        cfg = node.config_override or {}
        tool_name = cfg.get("tool")
        if not tool_name:
            raise WorkflowExecutionError(f"Tool node '{node.node_key}' needs config_override.tool.")
        if is_on_screen_only(self.db, tool_name):
            # A workflow author cannot pre-authorise spending, messaging or irreversible actions.
            raise WorkflowExecutionError(
                f"Tool '{tool_name}' needs on-screen confirmation; run it from an agent whose "
                "tool_policy gates it, so the desktop can confirm it."
            )
        res = self.tool_registry.execute_preauthorized_tool(
            tool_name=tool_name,
            tool_args=cfg.get("args", {}),
            execution_id=execution.id,
            actor=f"workflow:{(execution.input_data or {}).get('workflow_id')}",
            project_id=execution.project_id,
        )
        self._record_event(execution.id, "tool_executed", {**res, "node_key": node.node_key})
        if res.get("status") != "success":
            raise WorkflowExecutionError(f"Tool node '{node.node_key}' failed: {res.get('error')}")
        return res.get("result")

    def _pause(self, execution, node_key, state_dict, start_time, marker: Dict[str, Any], event: str) -> Execution:
        execution.status = "WAITING_FOR_APPROVAL"
        execution.output_data = state_dict
        self.workflow_service.create_checkpoint(
            execution_id=execution.id,
            node_key=node_key,
            state_snapshot={"node_key": node_key, "state": state_dict, **marker}
        )
        self._record_event(execution.id, event, {"node_key": node_key, **marker})
        execution.total_tokens = (execution.input_tokens or 0) + (execution.output_tokens or 0)
        execution.execution_time_ms = (execution.execution_time_ms or 0) + round((time.time() - start_time) * 1000, 2)
        self.db.commit()
        self.db.refresh(execution)
        return execution

    def _continue_parent_after_child(self, child: Execution) -> None:
        parent = self.db.query(Execution).filter(Execution.id == child.parent_execution_id).first()
        if not parent or parent.type != "STATIC_WORKFLOW" or parent.status != "WAITING_FOR_APPROVAL":
            return
        checkpoint = self._find_checkpoint(parent.id, lambda s: s.get("pending_child_execution_id") == child.id)
        state_dict = checkpoint.state_snapshot["state"]
        node_key = checkpoint.node_key

        parent.status = "RUNNING"
        self._record_event(parent.id, "workflow_resumed", {"node_key": node_key, "child_execution_id": child.id})

        node_result = (child.output_data or {}).get("response", "")
        state_dict["results"][node_key] = node_result
        state_dict["node_history"].append(node_key)
        self.workflow_service.create_checkpoint(
            execution_id=parent.id, node_key=node_key,
            state_snapshot={"node_key": node_key, "result": node_result, "state": state_dict}
        )
        details = self._load_pinned_version(parent)
        next_node = self._select_next_node(parent.id, self._edge_map(details).get(node_key, []), state_dict)
        self._run_execution_loop(parent, details, next_node, state_dict)

    # ── helpers ────────────────────────────────────────────────────────────

    def _load_pinned_version(self, execution: Execution) -> Dict[str, Any]:
        data = execution.input_data or {}
        version_id = data.get("version_id")
        if not version_id:  # executions created before version pinning
            ver = self.workflow_service.get_active_version(data.get("workflow_id"))
            if not ver:
                raise ValueError("Workflow has no active version to resume.")
            version_id = ver.id
        return self.workflow_service.get_version_details(version_id)

    def _find_checkpoint(self, execution_id: str, predicate):
        for chk in reversed(self.workflow_service.get_execution_checkpoints(execution_id)):
            if predicate(chk.state_snapshot or {}):
                return chk
        raise ValueError(f"No matching checkpoint found to resume execution '{execution_id}'.")

    @staticmethod
    def _edge_map(details: Dict[str, Any]) -> Dict[str, List[WorkflowEdge]]:
        edge_map: Dict[str, List[WorkflowEdge]] = {}
        for e in details["edges"]:
            edge_map.setdefault(e.source_node_key, []).append(e)
        return edge_map

    def _select_next_node(self, execution_id: str, outgoing_edges: List[WorkflowEdge], state_dict: Dict[str, Any]) -> Optional[str]:
        """
        Conditional edges are checked first, in definition order; the first that evaluates
        truthy wins. Otherwise the (single) unconditional edge is the default. If nothing
        matches, the workflow ends here.
        """
        history = state_dict.get("node_history", [])
        results = state_dict.get("results", {})
        scope = {
            "results": results,
            "state": state_dict,
            "task": state_dict.get("task", ""),
            "last": results.get(history[-1], "") if history else "",
        }
        default_target = None
        for edge in outgoing_edges:
            if not edge.condition_expression:
                default_target = default_target or edge.target_node_key
                continue
            try:
                if safe_eval(edge.condition_expression, scope):
                    return edge.target_node_key
            except Exception as e:
                self._record_event(execution_id, "edge_condition_error", {
                    "source": edge.source_node_key, "target": edge.target_node_key,
                    "condition": edge.condition_expression, "error": str(e),
                })
        return default_target

    def _record_event(self, execution_id: str, event_type: str, payload: Dict[str, Any]):
        event = ExecutionEvent(
            execution_id=execution_id,
            event_type=event_type,
            payload=json.loads(json.dumps(payload, default=str))
        )
        self.db.add(event)
        self.db.commit()

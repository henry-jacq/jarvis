from typing import Dict, Any, Tuple
from sqlalchemy.orm import Session
from jarvis.engine.models.security import PermissionPolicy, AuditEvent
from jarvis.engine.models.agents import AgentVersion
from jarvis.engine.models.executions import ExecutionApprovalRequest
from jarvis.engine.connectors.registry import find_tool
from jarvis.engine.policy.effects import ON_SCREEN_EFFECTS, tool_effect

class PermissionEngine:
    """
    Evaluates tool requests against runtime permission policies outside the LLM.
    Enforces Hard Invariant: LLM instructions never constitute security enforcement.
    """

    def __init__(self, db: Session):
        self.db = db

    def evaluate_tool_request(
        self,
        agent_version: AgentVersion,
        tool_name: str,
        tool_args: Dict[str, Any],
        execution_id: str,
        project_id: str = None
    ) -> Tuple[str, str]:
        """
        Evaluates whether a tool invocation is ALLOWED, DENIED, or requires REVIEW.
        Returns (decision, reason).
        """
        tool_policy = agent_version.tool_policy or {}
        allowed = tool_policy.get("allowed", [])
        denied = tool_policy.get("denied", [])
        requires_approval = tool_policy.get("requires_approval", [])

        # Zero-trust: a tool runs only if the policy names it (or "*") in `allowed`.
        # Precedence: denied > requires_approval > allowed > default deny.
        # Connector actions must be named: "*" covers the builtin tools only. Agents pass results to
        # a model, so private actions and those needing the sheet aren't open to them at all.
        connector_tool = find_tool(tool_name)
        if connector_tool is not None and not connector_tool.agent_usable:
            decision = "DENY"
            reason = f"'{tool_name}' is for the user to ask Jarvis directly; agents can't use it."
        elif tool_name in denied or "*" in denied:
            decision = "DENY"
            reason = f"Tool '{tool_name}' is explicitly denied by agent security policy."
        elif tool_name in requires_approval or "*" in requires_approval:
            decision = "REVIEW"
            reason = f"Tool '{tool_name}' requires human approval before execution."
        elif tool_name in allowed or ("*" in allowed and connector_tool is None):
            decision = "ALLOW"
            reason = "Tool request matches allowed agent policy."
        elif allowed:
            decision = "DENY"
            reason = f"Tool '{tool_name}' is not in allowed tools list {allowed}."
        else:
            decision = "DENY"
            reason = "Agent policy allows no tools (default deny). Add the tool to tool_policy.allowed."

        # Hard rule: spending money, sending a message or anything irreversible always needs
        # on-screen confirmation, whatever the agent's policy allows.
        effect = tool_effect(self.db, tool_name)
        on_screen_only = effect in ON_SCREEN_EFFECTS
        if decision == "ALLOW" and on_screen_only:
            decision = "REVIEW"
            reason = f"Tool '{tool_name}' has effect '{effect}' and needs on-screen confirmation."

        if decision == "REVIEW" and execution_id:
            approval = ExecutionApprovalRequest(
                execution_id=execution_id,
                request_type="TOOL_EXECUTION",
                tool_name=tool_name,
                tool_args=tool_args,
                status="PENDING",
                on_screen_only=on_screen_only,
            )
            self.db.add(approval)

        # Audit event record
        audit_entry = AuditEvent(
            actor=f"agent_version:{agent_version.id}",
            action="tool_permission_evaluated",
            agent_id=agent_version.agent_id,
            project_id=project_id,
            execution_id=execution_id,
            tool_name=tool_name,
            decision=decision,
            details={"args": {} if connector_tool and connector_tool.action.private else tool_args,
                     "reason": reason}
        )
        self.db.add(audit_entry)
        self.db.commit()

        return decision, reason


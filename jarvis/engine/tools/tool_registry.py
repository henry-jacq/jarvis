import os
from typing import Dict, Any, Optional, List
from sqlalchemy.orm import Session
from jarvis.kernel.config import settings, BASE_DIR
from jarvis.engine.models.tools import Tool
from jarvis.engine.models.agents import AgentVersion
from jarvis.engine.models.projects import Project
from jarvis.engine.models.security import AuditEvent
from jarvis.engine.connectors.registry import agent_tool, find_tool
from jarvis.engine.policy.permission_engine import PermissionEngine
from jarvis.engine.tools.builtin import BUILTIN_TOOL_MAP


def agent_tool_spec(name: str) -> Optional[Dict[str, Any]]:
    """What a model is told about a tool: a builtin, or a connector action agents may use."""
    if name in BUILTIN_TOOL_MAP:
        return BUILTIN_TOOL_MAP[name]
    tool = agent_tool(name)
    return {"description": tool.action.description, "input_schema": tool.input_schema()} if tool else None


class ToolSandboxError(ValueError):
    """A tool argument tried to reach outside the allowed workspace roots."""


def _json_type_ok(value: Any, json_type: Optional[str]) -> bool:
    if json_type is None:
        return True
    if json_type == "string":
        return isinstance(value, str)
    if json_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if json_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if json_type == "boolean":
        return isinstance(value, bool)
    if json_type == "object":
        return isinstance(value, dict)
    if json_type == "array":
        return isinstance(value, list)
    return True


class ToolRegistry:
    """
    Central tool management and execution service.
    Direct DB access or tool execution by agents is blocked; all invocations pass through
    ToolRegistry and PermissionEngine, and filesystem arguments are confined to the
    workspace sandbox.
    """

    def __init__(self, db: Session):
        self.db = db
        self.permission_engine = PermissionEngine(db)

    def register_builtin_tools(self):
        """
        Seeds/registers builtin safe tools into the database tool registry if not present.
        """
        for tool_name, tool_info in BUILTIN_TOOL_MAP.items():
            existing = self.db.query(Tool).filter(Tool.name == tool_name).first()
            effect = tool_info.get("effect", "none")
            if not existing:
                tool = Tool(
                    name=tool_name,
                    description=tool_info["description"],
                    input_schema=tool_info["input_schema"],
                    runtime="builtin",
                    risk_level=tool_info["risk_level"],
                    effect=effect,
                    status="active"
                )
                self.db.add(tool)
            elif existing.effect != effect:
                existing.effect = effect  # the code's declaration is authoritative for builtin tools
        self.db.commit()

    # ── sandbox & validation ───────────────────────────────────────────────

    def allowed_roots(self, project_id: Optional[str] = None) -> List[str]:
        """Filesystem roots tools may touch. The project's local repository (if any) comes first."""
        roots: List[str] = []
        if project_id:
            project = self.db.query(Project).filter(Project.id == project_id).first()
            repo = getattr(project, "repository", None) if project else None
            if repo and os.path.isdir(repo):
                roots.append(os.path.realpath(repo))
        configured = settings.TOOL_WORKSPACE_ROOTS
        if configured:
            for part in configured.replace(os.pathsep, ",").split(","):
                if part.strip():
                    roots.append(os.path.realpath(os.path.expanduser(part.strip())))
        if not configured:
            roots.append(os.path.realpath(BASE_DIR))
        # de-duplicate, preserve order
        return list(dict.fromkeys(roots))

    @staticmethod
    def _within(path: str, root: str) -> bool:
        try:
            return os.path.commonpath([os.path.normcase(path), os.path.normcase(root)]) == os.path.normcase(root)
        except ValueError:  # different drives on Windows
            return False

    def _sandbox_path(self, value: str, roots: List[str]) -> str:
        candidate = value if os.path.isabs(value) else os.path.join(roots[0], value)
        resolved = os.path.realpath(candidate)  # resolves '..' and symlinks
        if not any(self._within(resolved, r) for r in roots):
            raise ToolSandboxError(f"Path '{value}' is outside the allowed workspace roots.")
        return resolved

    def prepare_args(self, tool_name: str, tool_args: Dict[str, Any], project_id: Optional[str]) -> Dict[str, Any]:
        """Validate args against the tool's input schema and confine path args to the sandbox."""
        spec = BUILTIN_TOOL_MAP[tool_name]
        schema = spec.get("input_schema", {})
        props = schema.get("properties", {})
        args = dict(tool_args or {})

        unknown = set(args) - set(props)
        if unknown:
            raise ValueError(f"Unexpected argument(s) for '{tool_name}': {sorted(unknown)}")
        missing = [r for r in schema.get("required", []) if r not in args]
        if missing:
            raise ValueError(f"Missing required argument(s) for '{tool_name}': {missing}")
        for key, value in args.items():
            if not _json_type_ok(value, props[key].get("type")):
                raise ValueError(f"Argument '{key}' for '{tool_name}' must be of type {props[key].get('type')}.")

        roots = self.allowed_roots(project_id)
        for key in spec.get("path_args", []):
            args[key] = self._sandbox_path(args.get(key, "."), roots)
        return args

    # ── execution ──────────────────────────────────────────────────────────

    def _run(self, tool_name: str, tool_args: Dict[str, Any], project_id: Optional[str], decision: str) -> Dict[str, Any]:
        if find_tool(tool_name) is not None:
            return self._run_connector(tool_name, tool_args, decision)
        if tool_name not in BUILTIN_TOOL_MAP:
            return {"status": "error", "decision": decision, "tool_name": tool_name,
                    "error": f"Tool '{tool_name}' runtime implementation not found."}
        try:
            args = self.prepare_args(tool_name, tool_args, project_id)
        except ValueError as e:
            return {"status": "error", "decision": decision, "tool_name": tool_name, "error": str(e)}
        try:
            result = BUILTIN_TOOL_MAP[tool_name]["function"](**args)
            return {"status": "success", "decision": decision, "result": result, "tool_name": tool_name}
        except Exception as e:
            return {"status": "error", "decision": decision, "error": str(e), "tool_name": tool_name}

    def _run_connector(self, tool_name: str, tool_args: Dict[str, Any], decision: str) -> Dict[str, Any]:
        """A connector action for an agent or a workflow, through the same path as everyone else's."""
        tool = agent_tool(tool_name)
        if tool is None:
            return {"status": "error", "decision": decision, "tool_name": tool_name,
                    "error": f"'{tool_name}' is for the user to ask Jarvis directly."}
        from jarvis.engine import domain_events
        from jarvis.engine.connectors.service import ConnectorService

        response = ConnectorService(self.db, domain_events.bus).run(tool, tool_args or {}, source="agent")
        if response.status != "done":
            return {"status": "error", "decision": decision, "tool_name": tool_name, "error": response.text}
        result = {"text": response.text, "items": [item.model_dump(mode="json") for item in response.items]}
        return {"status": "success", "decision": decision, "result": result, "tool_name": tool_name}

    def execute_tool(
        self,
        agent_version: AgentVersion,
        tool_name: str,
        tool_args: Dict[str, Any],
        execution_id: str,
        project_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Evaluates permissions via PermissionEngine and invokes the tool if ALLOWED.
        REVIEW decisions create a pending approval and return status "pending_approval".
        """
        decision, reason = self.permission_engine.evaluate_tool_request(
            agent_version=agent_version,
            tool_name=tool_name,
            tool_args=tool_args,
            execution_id=execution_id,
            project_id=project_id
        )

        if decision == "REVIEW":
            return {"status": "pending_approval", "decision": decision, "reason": reason, "tool_name": tool_name}
        if decision != "ALLOW":
            return {"status": "denied", "decision": decision, "reason": reason, "tool_name": tool_name}

        return self._run(tool_name, tool_args, project_id, decision)

    def execute_preauthorized_tool(
        self,
        tool_name: str,
        tool_args: Dict[str, Any],
        execution_id: str,
        actor: str,
        project_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Run a tool whose authorization came from outside the LLM: a human approval, or a
        workflow author's tool node. Skips the agent policy check but keeps sandboxing,
        schema validation and the audit trail.
        """
        self.db.add(AuditEvent(
            actor=actor,
            action="tool_preauthorized_execution",
            project_id=project_id,
            execution_id=execution_id,
            tool_name=tool_name,
            decision="ALLOW",
            details={"args": tool_args},
        ))
        self.db.commit()
        return self._run(tool_name, tool_args, project_id, "ALLOW")

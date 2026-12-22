from typing import Optional, Dict, Any, List
from sqlalchemy.orm import Session
from jarvis.engine.models.agents import Agent, AgentVersion
from jarvis.engine.models.projects import Project
from jarvis.engine.models.conversations import Conversation, Message
from jarvis.engine.memory.memory_manager import MemoryManager
from jarvis.engine.memory.sharing import memories_may_be_sent
from jarvis.engine.settings.settings_service import SettingsService
from jarvis.kernel.config import settings
from jarvis.engine.tools.builtin import BUILTIN_TOOL_MAP
from jarvis.engine.tools.tool_registry import agent_tool_spec

# Share of the token budget that persistent memory may occupy in the prompt.
MEMORY_BUDGET_SHARE = 0.4
CHARS_PER_TOKEN = 4

TOOL_INSTRUCTIONS = """To use a tool, write a line exactly like:
TOOL: tool_name({"arg": "value"})
Arguments must be a JSON object (use () for no arguments). Tool results are returned to you
in a follow-up message; wait for them instead of guessing. To save a durable fact, write:
MEMORY: {"scope": "agent" | "project", "key": "short_key", "content": "the fact", "importance": 0.0-1.0}"""

# For models with native tool calling: tools are passed as function definitions instead.
NATIVE_TOOL_INSTRUCTIONS = """Call these tools through function calling when you need them; their results come back
to you before you answer. Tools marked [requires human approval] pause the task until a person decides.
To save a durable fact, write:
MEMORY: {"scope": "agent" | "project", "key": "short_key", "content": "the fact", "importance": 0.0-1.0}"""


class ExecutionContext:
    def __init__(
        self,
        task: str,
        system_prompt: str,
        composed_prompt: str,
        agent_info: Dict[str, Any],
        project_info: Optional[Dict[str, Any]],
        memory_context: Dict[str, Any],
        token_budget: int,
        tools_allowed: List[str],
        app_settings: Dict[str, Any]
    ):
        self.task = task
        self.system_prompt = system_prompt
        self.composed_prompt = composed_prompt
        self.agent_info = agent_info
        self.project_info = project_info
        self.memory_context = memory_context
        self.token_budget = token_budget
        self.tools_allowed = tools_allowed
        self.app_settings = app_settings

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task": self.task,
            "system_prompt": self.system_prompt,
            "composed_prompt": self.composed_prompt,
            "agent_info": self.agent_info,
            "project_info": self.project_info,
            "memory_context": self.memory_context,
            "token_budget": self.token_budget,
            "tools_allowed": self.tools_allowed,
            "app_settings": self.app_settings,
        }


class ContextBuilder:
    """
    Trusted platform service that constructs bounded execution context.
    Combines System App Settings, Agent Prompts, Project Workspace Knowledge,
    Persistent Memory, and Task context.
    """

    def __init__(self, db: Session):
        self.db = db
        self.memory_manager = MemoryManager(db)
        self.settings_service = SettingsService(db)

    def build_context(
        self,
        task: str,
        agent: Agent,
        agent_version: AgentVersion,
        project: Optional[Project] = None,
        conversation_id: Optional[str] = None,
        override_config: Optional[Dict[str, Any]] = None,
        native_tools: bool = False,
    ) -> ExecutionContext:
        # 1. Fetch App Settings & Defaults
        settings_list = self.settings_service.list_settings()
        app_settings = {s.key: s.value for s in settings_list if not s.is_secret}
        
        # Enforce settings defaults for workflow resource limits
        app_settings.setdefault("MAX_WORKFLOW_DEPTH", str(settings.MAX_WORKFLOW_DEPTH))
        app_settings.setdefault("MAX_NODES", str(settings.MAX_NODES))
        app_settings.setdefault("MAX_PARALLEL_BRANCHES", str(settings.MAX_PARALLEL_BRANCHES))

        # 2. Resolve Memory Scopes
        mem_policy = agent_version.memory_policy or {}
        read_scopes = mem_policy.get("read_scopes", ["global", "agent", "project"])
        
        if not memories_may_be_sent(self.db, agent_version.model_provider):
            read_scopes = []

        project_id = project.id if project else None
        memory_data = self.memory_manager.get_memory_for_context(
            scopes=read_scopes,
            agent_id=agent.id,
            project_id=project_id,
            min_importance=settings.MEMORY_MIN_IMPORTANCE
        )

        ctx_policy = agent_version.context_policy or {}
        token_budget = int(ctx_policy.get(
            "max_tokens", int(app_settings.get("DEFAULT_TOKEN_BUDGET", settings.DEFAULT_TOKEN_BUDGET))
        ))
        memory_data = self._fit_memory_to_budget(
            memory_data, int(token_budget * MEMORY_BUDGET_SHARE * CHARS_PER_TOKEN)
        )

        # 3. Extract Expanded Project Workspace Context
        project_info = None
        if project:
            project_info = {
                "id": project.id,
                "name": project.name,
                "objective": project.objective,
                "repository": project.repository,
                "structured_context": project.structured_context or {},
                "project_settings": project.project_settings or {},
                "project_tasks": project.project_tasks or [],
                "project_documents": project.project_documents or []
            }

        # 4. Layer Prompt Composition
        prompt_layers = [
            f"=== AGENT IDENTITY & ROLE ===",
            f"Agent: {agent.name}",
            f"Role: {agent.role}",
            f"Purpose: {agent.purpose or 'N/A'}\n",
            f"=== INSTRUCTIONS ===",
            agent_version.system_prompt.strip(),
        ]

        if project_info:
            prompt_layers.append(f"\n=== PROJECT WORKSPACE ({project_info['name']}) ===")
            if project_info["objective"]:
                prompt_layers.append(f"Objective: {project_info['objective']}")
            if project_info["repository"]:
                prompt_layers.append(f"Repository: {project_info['repository']}")
            
            struct_ctx = project_info.get("structured_context", {})
            for k, v in struct_ctx.items():
                prompt_layers.append(f"{k}: {v}")

            tasks = project_info.get("project_tasks", [])
            if tasks:
                prompt_layers.append("Active Project Tasks:")
                for t in tasks:
                    status = t.get("status", "pending")
                    prompt_layers.append(f"- [{status.upper()}] {t.get('title', '')}")

        # Add Memory section if memory items exist
        mem_lines = []
        for scope_name, items in memory_data.items():
            if items:
                mem_lines.append(f"[{scope_name.upper()} MEMORY]")
                for item in items:
                    mem_lines.append(f"- {item['key']}: {item['content']}")
        if mem_lines:
            prompt_layers.append("\n=== RELEVANT PERSISTENT MEMORY ===")
            prompt_layers.extend(mem_lines)

        # Add Conversation history if provided (most recent 10, oldest first)
        if conversation_id:
            msgs = self.db.query(Message).filter(
                Message.conversation_id == conversation_id
            ).order_by(Message.created_at.desc()).limit(10).all()
            msgs = list(reversed(msgs))
            if msgs:
                prompt_layers.append("\n=== RECENT CONVERSATION HISTORY ===")
                for m in msgs:
                    prompt_layers.append(f"{m.role.upper()}: {m.content}")

        # 5. Tools the agent may request (allowed or reviewable), with call syntax
        tool_pol = agent_version.tool_policy or {}
        tools_allowed = self._visible_tools(tool_pol)
        if tools_allowed:
            review = set(tool_pol.get("requires_approval", []))
            prompt_layers.append("\n=== AVAILABLE TOOLS ===")
            for name in tools_allowed:
                spec = agent_tool_spec(name)
                params = ", ".join(spec.get("input_schema", {}).get("properties", {}).keys())
                note = " [requires human approval]" if name in review or "*" in review else ""
                prompt_layers.append(f"- {name}({params}): {spec['description']}{note}")
            prompt_layers.append(NATIVE_TOOL_INSTRUCTIONS if native_tools else TOOL_INSTRUCTIONS)

        prompt_layers.append(f"\n=== CURRENT TASK ===")
        prompt_layers.append(task.strip())

        composed_prompt = "\n".join(prompt_layers)

        return ExecutionContext(
            task=task,
            system_prompt=agent_version.system_prompt,
            composed_prompt=composed_prompt,
            agent_info={"id": agent.id, "name": agent.name, "role": agent.role, "version": agent_version.version},
            project_info=project_info,
            memory_context=memory_data,
            token_budget=token_budget,
            tools_allowed=tools_allowed,
            app_settings=app_settings
        )

    @staticmethod
    def _visible_tools(tool_policy: Dict[str, Any]) -> List[str]:
        """Registered tools the policy lets the agent request (allowed or requires_approval, minus denied)."""
        denied = set(tool_policy.get("denied", []))
        if "*" in denied:
            return []
        wanted = set(tool_policy.get("allowed", [])) | set(tool_policy.get("requires_approval", []))
        # "*" means every builtin tool; connector actions have to be named.
        names = wanted | BUILTIN_TOOL_MAP.keys() if "*" in wanted else wanted
        return sorted(n for n in names if agent_tool_spec(n) is not None and n not in denied)

    @staticmethod
    def _fit_memory_to_budget(memory_data: Dict[str, List[Dict[str, Any]]], char_budget: int) -> Dict[str, List[Dict[str, Any]]]:
        """Keep the most important memory items (across scopes) that fit within char_budget."""
        ranked = sorted(
            ((scope, item) for scope, items in memory_data.items() for item in items),
            key=lambda pair: pair[1].get("importance", 0.0),
            reverse=True,
        )
        kept: Dict[str, List[Dict[str, Any]]] = {scope: [] for scope in memory_data}
        used = 0
        for scope, item in ranked:
            cost = len(item["key"]) + len(item["content"]) + 4
            if used + cost > char_budget:
                continue
            kept[scope].append(item)
            used += cost
        return kept

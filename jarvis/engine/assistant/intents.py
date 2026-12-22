"""What the assistant understood: the `Intent` the model returns as structured output.

`Intent.entities` is a plain dict in the output schema so a streamed reply never fails
validation late on a detail; the router then checks it against the per-intent entity
model (`ENTITY_MODELS`) and asks for what is missing.
"""

from __future__ import annotations

from typing import Any, Literal, Optional, get_args

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, field_validator

from jarvis.engine.connectors import registry
from jarvis.kernel.events import PANELS

#: Intents carried out by a connector action: intent -> tool name (from the connectors' manifests).
CONNECTOR_INTENTS: dict[str, str] = registry.builtin_intents()

IntentName = Literal[
    "chat",
    "hud.show_panel",
    "job.list",
    "job.status",
    "job.cancel",
    "task.run",
    "routine.create",
    "memory.remember",
    "memory.forget",
    "approval.list",
    "system.status",
    "connector.request",
    *CONNECTOR_INTENTS,
    "unknown",
]
INTENTS: tuple[str, ...] = get_args(IntentName)

#: Panels the assistant may open: the HUD's panels plus the Usage panel (Phase 3 step 2).
HUD_PANELS: tuple[str, ...] = tuple(dict.fromkeys((*PANELS, "usage")))


def _require_every_field(schema: dict[str, JsonValue]) -> None:
    """Models skip optional fields, `entities` included, and only mention the detail in `reply`."""
    schema["required"] = [*Intent.model_fields]


class Intent(BaseModel):
    """One understood utterance. Field order matters: `intent` streams first, `reply` last."""

    model_config = ConfigDict(json_schema_extra=_require_every_field)

    intent: IntentName = Field(description="What the user wants; see the intent list.")
    entities: dict[str, Any] = Field(default_factory=dict, description="Details for the intent; see the intent list.")
    confidence: float = Field(default=0.5, ge=0.0, le=1.0, description="How sure you are, 0 to 1.")
    reply: str = Field(default="", description="What Jarvis says back, in persona: one or two short sentences.")

    def typed_entities(self) -> BaseModel | None:
        """The entities checked against this intent's model (None if it has none); raises ValidationError."""
        model = ENTITY_MODELS.get(self.intent)
        return model.model_validate(self.entities) if model else None


class _Entities(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class PanelEntities(_Entities):
    panel: str

    @field_validator("panel")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.lower()


class JobListEntities(_Entities):
    #: Optional filter: queued, running, failed, completed or cancelled.
    status: Optional[str] = None


class JobRefEntities(_Entities):
    #: A job id, or words from the job's title; absent means the most recent job.
    job: Optional[str] = None


class TaskEntities(_Entities):
    task: str = Field(min_length=1)
    #: Run as a background job instead of waiting for the result.
    background: bool = False


class RoutineEntities(_Entities):
    task: str = Field(min_length=1)
    #: When to run, in words: "every weekday at 9", "daily at 18:30", "every 2 hours".
    when: str = Field(min_length=1)
    name: Optional[str] = None


class RememberEntities(_Entities):
    key: str = Field(min_length=1)
    content: str = Field(min_length=1)


class ForgetEntities(_Entities):
    key: str = Field(min_length=1)


class ConnectorEntities(_Entities):
    connector: str = Field(min_length=1)
    request: Optional[str] = None


ENTITY_MODELS: dict[str, type[_Entities]] = {
    "hud.show_panel": PanelEntities,
    "job.list": JobListEntities,
    "job.status": JobRefEntities,
    "job.cancel": JobRefEntities,
    "task.run": TaskEntities,
    "routine.create": RoutineEntities,
    "memory.remember": RememberEntities,
    "memory.forget": ForgetEntities,
    "connector.request": ConnectorEntities,
}

#: The intent list given to the model (instructions, not persona text).
INTENT_GUIDE: dict[str, str] = {
    "chat": "Small talk or a question you can answer from general knowledge. Not for work on files, documents or the web. entities: {}",
    "hud.show_panel": f"Open a HUD panel. entities: {{panel: one of {', '.join(HUD_PANELS)}}}",
    "job.list": "List background jobs. entities: {status?: queued|running|failed|completed|cancelled; set it whenever the user names one}",
    "job.status": "Status of one job. entities: {job?: id or words from its title; omit for the latest}",
    "job.cancel": "Cancel a job. entities: {job?: id or words from its title; omit for the latest}",
    "task.run": (
        "Have an agent do a piece of work: summarise, read, write, research, analyse or tidy something "
        "(files, documents, the README, the web). Agents can open the files, so never ask for them. "
        "entities: {task: what to do, background?: true for long work}"
    ),
    "routine.create": (
        "Schedule recurring work. entities: {task: what to do, when: the timing in the user's words, "
        "e.g. 'every weekday at 9', name?: short label}"
    ),
    "memory.remember": "Remember a fact. entities: {key: short snake_case label, content: the fact}",
    "memory.forget": (
        "Forget a remembered fact. entities: {key: its short snake_case label, e.g. 'favourite_editor'; "
        "always give one, guessed from the user's words if no memory matches}"
    ),
    "approval.list": "List pending approvals (actions paused until the user decides). entities: {}",
    "system.status": "Report Jarvis's own status (agents, jobs, routines). entities: {}",
    "connector.request": (
        "Anything needing an outside service that no other intent covers, such as food delivery. "
        "entities: {connector: the service, request?: what was asked}"
    ),
    **{intent: registry.find_tool(name).action.guide for intent, name in CONNECTOR_INTENTS.items()},
    "unknown": "You cannot tell what is wanted. entities: {}",
}


def entity_problem(intent: Intent) -> tuple[BaseModel | None, str | None]:
    """(typed entities, None) or (None, the first missing or invalid field's name)."""
    try:
        return intent.typed_entities(), None
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ())) or "details"
        return None, location

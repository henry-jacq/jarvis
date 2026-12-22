"""Typed events that travel on the bus.

Every layer talks through these models. Keyboard, gesture and voice all
produce the same ``InputEvent`` kinds, so nothing depends on one input method.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: HUD panels, in display order. SHOW_PANEL targets one of these ids.
PANELS: tuple[str, ...] = ("home", "jobs", "connectors", "settings", "usage")


class Event(BaseModel):
    """Base class for everything published on the bus."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: High-rate events (audio levels) set this to False to stay out of the replay log.
    record: ClassVar[bool] = True

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def replayable(self) -> bool:
        """Whether the bus may keep this event for clients that reconnect. Private content must not linger."""
        return self.record


# --- Input -----------------------------------------------------------------


class InputSource(StrEnum):
    KEYBOARD = "keyboard"
    POINTER = "pointer"
    GESTURE = "gesture"
    VOICE = "voice"
    MOCK = "mock"


class InputKind(StrEnum):
    """The shared input vocabulary from the brief.

    Gesture equivalents: open palm = WAKE, pinch = SELECT, swipe = NEXT/PREV_PANEL,
    grab + drag = MOVE, fist = DISMISS, two-hand spread = ZOOM. FOCUS_* moves the
    highlight inside a panel (pointing does this for gestures, Up/Down for keys).
    """

    WAKE = "wake"
    SELECT = "select"
    NEXT_PANEL = "next_panel"
    PREV_PANEL = "prev_panel"
    SHOW_PANEL = "show_panel"
    FOCUS_NEXT = "focus_next"
    FOCUS_PREV = "focus_prev"
    MOVE = "move"
    DISMISS = "dismiss"
    ZOOM = "zoom"


class InputEvent(Event):
    kind: InputKind
    source: InputSource
    #: ZOOM: signed number of zoom steps (+ in, - out).
    value: float = 0.0
    #: MOVE: offset in logical pixels.
    dx: float = 0.0
    dy: float = 0.0
    #: SHOW_PANEL: the panel id.
    target: str | None = None

    @model_validator(mode="after")
    def _target_for_show_panel(self) -> InputEvent:
        if self.kind is InputKind.SHOW_PANEL and not self.target:
            raise ValueError("SHOW_PANEL needs a target panel id")
        return self


class Command(StrEnum):
    """App-level commands that any input method (or a HUD button) can issue."""

    TOGGLE_PIN = "toggle_pin"
    TOGGLE_FPS = "toggle_fps"
    TOGGLE_MIC = "toggle_mic"
    TOGGLE_CAMERA = "toggle_camera"
    #: Voice input: the "hey jarvis" wake word, speech-to-text and spoken replies.
    TOGGLE_VOICE = "toggle_voice"
    TOGGLE_OPAQUE = "toggle_opaque"
    CYCLE_THEME = "cycle_theme"
    QUIT = "quit"
    MOCK_JOB = "mock_job"
    MOCK_NOTICE = "mock_notice"
    MOCK_CONNECTOR = "mock_connector"
    #: Open the HUD's command box (Ctrl+Space; later the wake word).
    OPEN_COMMAND_BOX = "open_command_box"


class CommandEvent(Event):
    command: Command
    source: InputSource


# --- Feedback and domain state shown in the HUD -----------------------------


class NoticeLevel(StrEnum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"


class Notice(Event):
    """A one-line message for the HUD (the persona will speak these from Phase 3)."""

    text: str
    level: NoticeLevel = NoticeLevel.INFO


class JobState(StrEnum):
    SCHEDULED = "scheduled"
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobUpdate(Event):
    job_id: str
    title: str
    state: JobState
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    detail: str = ""
    next_run: datetime | None = None


class ConnectorState(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    UNAVAILABLE = "unavailable"


class ConnectorStatus(Event):
    connector_id: str
    name: str
    tier: Literal["local", "api", "mcp", "browser", "deeplink"]
    state: ConnectorState
    detail: str = ""
    #: True for connectors with a sign-in, so the HUD offers Connect / Disconnect.
    needs_sign_in: bool = False


class ResultItem(BaseModel):
    """One row of a connector's result: an event, a mail, a file, a track."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    title: str
    subtitle: str = ""
    #: Longer text shown when the row is opened (e.g. a mail's body).
    detail: str = ""
    when: datetime | None = None
    #: The connector's own id for the row, so "open the second one" can be resolved locally.
    ref: str = ""


class ConnectorResult(Event):
    """A connector action finished: what the HUD shows (and speaks, locally).

    Streamed live only: it stays out of the replay log because it may hold private data.
    """

    record: ClassVar[bool] = False

    connector_id: str
    #: The action's tool name, e.g. "calendar_list".
    action: str
    title: str
    #: One persona line with the outcome.
    text: str = ""
    items: list[ResultItem] = Field(default_factory=list)
    #: A hand-off link the HUD can also show as a QR code for the phone.
    link: str = ""
    ok: bool = True
    #: Private results (mail, calendar, files, now playing) never go to a cloud model.
    private: bool = False
    #: Set when the action was approved on the confirmation sheet.
    execution_id: str | None = None


class PreviewField(BaseModel):
    """One labelled line on the confirmation sheet, e.g. "To" and a full address."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    value: str


class AudioLevel(Event):
    """Microphone (or synthetic) level for the waveform, published about 30 times a second."""

    record: ClassVar[bool] = False

    level: float = Field(ge=0.0, le=1.0)
    #: True only when the real microphone is the source.
    live: bool = False


class UiStateChanged(Event):
    """Published by the HUD whenever its visible state changes."""

    expanded: bool
    listening: bool
    panel: str
    zoom: float


# --- Engine domain events ----------------------------------------------------
# Published after each database commit (see jarvis.engine.domain_events). The
# execution_events and audit_events rows stay the durable record; these are the
# live view. JobUpdate and ConnectorStatus above are shared with the HUD.


class ExecutionUpdated(Event):
    """An agent or workflow execution changed status or recorded a step."""

    execution_id: str
    #: Set when the execution's status changed: PENDING, RUNNING, COMPLETED, FAILED, ...
    status: str | None = None
    #: Set when the execution recorded a step: agent_start, tool_request, tool_response, ...
    step: str | None = None


class ApprovalRequested(Event):
    """The permission engine wants a person to approve a node or a tool call."""

    approval_id: str
    execution_id: str
    request_type: str
    tool_name: str | None = None
    node_key: str | None = None
    #: Spending, messaging or irreversible: only the desktop confirmation sheet can approve it.
    on_screen_only: bool = False
    #: The tool's arguments in one short line, for the confirmation sheet.
    summary: str = ""
    #: Connector actions carry a full preview instead of the short summary: the sheet must show
    #: every field and the whole body, because this is exactly what will be sent or saved.
    title: str = ""
    fields: list[PreviewField] = Field(default_factory=list)
    body: str = ""
    #: The request can no longer be approved after this time.
    expires_at: datetime | None = None

    @property
    def replayable(self) -> bool:
        """A preview may be a whole email. Clients fetch the pending requests when they connect."""
        has_preview = bool(self.title or self.fields or self.body)
        return self.record and not has_preview


SUMMARY_LENGTH = 160


def summarize_args(args: dict[str, object] | None, limit: int = SUMMARY_LENGTH) -> str:
    """``key: value, key: value`` in one line, shortened to `limit` characters."""
    if not args:
        return ""
    text = ", ".join(f"{key}: {value}" for key, value in args.items()).replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


class ApprovalResolved(Event):
    approval_id: str
    execution_id: str
    #: APPROVED, REJECTED or EXPIRED.
    decision: str


class ScheduleFired(Event):
    schedule_id: str
    name: str
    next_run: datetime | None = None


class MemoryChanged(Event):
    """Memory in one scope changed in one commit (decay can touch many rows at once)."""

    scope: Literal["global", "agent", "project"]
    added: int = 0
    updated: int = 0
    removed: int = 0


# --- Desktop and service link ----------------------------------------------------
# Local to the desktop app: the service bridge and the HUD talk through these.


class ServiceState(StrEnum):
    DEMO = "demo"  # offline mock data (`jarvis desktop --demo`, benchmarks)
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    OFFLINE = "offline"


class ServiceStatus(Event):
    """The desktop's link to the engine service changed."""

    state: ServiceState
    detail: str = ""


class ApprovalDecision(Event):
    """The person decided on the confirmation sheet; the service bridge sends it."""

    approval_id: str
    execution_id: str
    decision: Literal["APPROVED", "REJECTED"]
    on_screen_only: bool = False
    tool_name: str | None = None


class ApprovalDecisionFailed(Event):
    """The decision could not be sent; the approval is still pending."""

    approval_id: str


class ConfirmationShown(Event):
    """The confirmation sheet is on screen for an on-screen-only approval: mint its ConfirmToken."""

    approval_id: str


# --- Assistant (Phase 3) -----------------------------------------------------
# The engine's assistant streams each reply as a series of AssistantReply events
# sharing one reply_id: text deltas while it is generated, then one event with
# done=True carrying the final intent. Clients join deltas in order of `seq`.


class AssistantReply(Event):
    conversation_id: str
    reply_id: str
    #: 0, 1, 2, ... within one reply.
    seq: int = 0
    #: New text since the previous event (may be empty on the final event).
    delta: str = ""
    done: bool = False
    #: Final event only: the recognised intent (e.g. "chat", "job.list") and its outcome.
    intent: str | None = None
    #: Final event only: one-line outcome of any action taken ("" when it only answered).
    outcome: str = ""
    #: True when the reply came from the fallback provider (the HUD shows a small tag, not an error).
    fallback: bool = False
    #: Final event only: set when the reply failed outright (the text then says so in one line).
    error: str | None = None
    #: Final event only, intent "hud.show_panel": the panel id to open (one of PANELS, or "usage").
    panel: str | None = None
    #: Final event only: the outcome holds private data (mail, calendar, files, now playing).
    #: It is for the screen and the local voice, and is never stored in the chat history.
    private: bool = False

    @property
    def replayable(self) -> bool:
        return self.record and not self.private


class UsageRecorded(Event):
    """One LLM call's usage, for the HUD's Usage panel."""

    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    #: Estimated cost in rupees from the price table (0 for local models).
    cost_inr: float = 0.0
    fallback: bool = False
    #: True when the monthly spend cap is reached (later calls use the fallback).
    cap_reached: bool = False


# --- Wire format ---------------------------------------------------------------
# The service streams events as {"type": <class name>, "data": <fields>} and clients
# rebuild the same typed events. Only event types defined in this module decode.


def _event_types() -> dict[str, type[Event]]:
    found: dict[str, type[Event]] = {}
    pending = [Event]
    while pending:
        cls = pending.pop()
        for sub in cls.__subclasses__():
            pending.append(sub)
            if sub.__module__ == __name__:
                found[sub.__name__] = sub
    return found


def event_to_json(event: Event) -> dict[str, object]:
    return {"type": type(event).__name__, "data": event.model_dump(mode="json")}


def event_from_json(envelope: dict[str, object]) -> Event:
    """Rebuild a typed event; raises ValueError for unknown types or invalid fields."""
    name = envelope.get("type")
    cls = _event_types().get(name) if isinstance(name, str) else None
    if cls is None:
        raise ValueError(f"Unknown event type {name!r}")
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise ValueError("Event data must be an object")
    return cls.model_validate(data)


# --- Camera (gesture input) ---------------------------------------------------


class CameraState(StrEnum):
    OFF = "off"
    STARTING = "starting"
    LIVE = "live"
    NO_CAMERA = "no_camera"
    OPEN_FAILED = "open_failed"
    MODEL_MISSING = "model_missing"
    ERROR = "error"


class CameraStatus(Event):
    """Local to the desktop: the gesture camera's state (drives the CAM LIVE privacy indicator)."""

    state: CameraState
    detail: str = ""

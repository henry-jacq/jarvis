"""The connector contract: a manifest plus authenticate, search, act and status.

A connector is one folder under `jarvis/engine/connectors/` with a `Connector` subclass.
It declares everything it can do in its `Manifest`; the core reads the manifest and needs
no other change:

- each `ActionSpec` becomes a tool (`<connector>_<action>`) and, if it names an `intent`,
  something the assistant understands;
- `effect` decides whether the confirmation sheet is needed;
- `private` marks results that never reach a model, the chat history or an MCP client;
- `hosts` are the only hosts it may contact, `opens` the only links it may open.

The flow for one action (`jarvis.engine.connectors.service`):

    args -> prepare() -> [preview() -> confirmation sheet] -> search() or act()

`prepare` turns what the user said into exact values (a name into an address, "Friday at 5"
into a time). What `preview` shows is built from those exact values, and they are what runs.

Connectors are synchronous, like the rest of the engine, and are built per call: keep state
in the database, the keyring or `ctx`, not on the instance.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, Literal

import httpx
from pydantic import BaseModel, ConfigDict

from jarvis.engine.policy.effects import ON_SCREEN_EFFECTS, ToolEffect
from jarvis.kernel.events import ConnectorState, PreviewField, ResultItem

if TYPE_CHECKING:  # these packages import this module
    from jarvis.engine.connectors.media.player import MediaPlayer
    from jarvis.engine.connectors.system.machine import Machine

Tier = Literal["local", "api", "deeplink"]
_NEVER_OPEN = frozenset({"http:", "https:", "file:", "javascript:", "data:", "ms-msdt:", "search-ms:", "shell:"})


class Args(BaseModel):
    """Base for an action's arguments. Unknown fields are refused."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConnectorError(Exception):
    """The action failed. The message is shown to the user: say what to do, leave out private data."""


class NeedsSignIn(ConnectorError):
    """The connector isn't signed in, or the sign-in has expired."""


class NeedsDetail(ConnectorError):
    """More is needed from the user before acting (an unknown name, two matches).

    The message completes "I need ... for that", e.g. "Priya's email address".
    """


class OutcomeUnknown(ConnectorError):
    """The action may or may not have happened (a timeout after sending). It is never retried."""


@dataclass(frozen=True)
class ActionSpec:
    #: Unique within the connector: "list", "send", "volume".
    id: str
    title: str
    #: For models and people: what it does, in one sentence.
    description: str
    args: type[Args]
    effect: ToolEffect = ToolEffect.NONE
    private: bool = False
    #: `private` covers both the arguments and the results.
    #: "search" only reads and calls `search()`; "act" changes something and calls `act()`.
    kind: Literal["search", "act"] = "act"
    #: The assistant intent that triggers it, e.g. "email.send"; None keeps it off the assistant.
    intent: str | None = None
    #: How the model should recognise it and fill the entities (the args' fields).
    guide: str = ""


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    description: str
    tier: Tier
    actions: tuple[ActionSpec, ...]
    auth: Literal["none", "google"] = "none"
    #: Exact host names it may contact over HTTPS.
    hosts: tuple[str, ...] = ()
    #: What it may open: exact HTTPS hosts, or a URI scheme written with its colon ("spotify:").
    opens: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        ids = [action.id for action in self.actions]
        if len(set(ids)) != len(ids):
            raise ValueError(f"{self.id}: duplicate action ids")
        for entry in self.opens:
            # A scheme entry allows every link of that scheme, so web and script schemes are out.
            if entry.lower() in _NEVER_OPEN:
                raise ValueError(f"{self.id}: list exact HTTPS hosts instead of the scheme {entry!r}")
        for action in self.actions:
            if action.kind == "search" and action.effect in ON_SCREEN_EFFECTS:
                raise ValueError(f"{self.id}.{action.id}: a search can't have effect {action.effect}")
            if action.intent and not action.guide:
                raise ValueError(f"{self.id}.{action.id}: an intent needs a guide")

    def action(self, action_id: str) -> ActionSpec:
        for action in self.actions:
            if action.id == action_id:
                return action
        raise KeyError(action_id)

    def tool_name(self, action: ActionSpec) -> str:
        return f"{self.id}_{action.id}"


@dataclass(frozen=True)
class Say:
    """A persona line: a template name from `config/persona/jarvis.toml` and its values."""

    template: str
    values: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ActionResult:
    say: Say
    #: Heading for the result card, plain words: "Today", "Inbox".
    title: str = ""
    items: Sequence[ResultItem] = ()
    #: A hand-off link (also shown as a QR code).
    link: str = ""


@dataclass(frozen=True)
class Preview:
    """What the confirmation sheet shows: everything that will be sent or saved, uncut."""

    #: A question or a heading, e.g. "Send this email?".
    title: str
    fields: Sequence[PreviewField] = ()
    body: str = ""


@dataclass(frozen=True)
class Status:
    state: ConnectorState
    detail: str = ""


class Confirmation:
    """Proof that this exact action was approved on the confirmation sheet.

    Only `jarvis.engine.connectors.service` creates one, after a ConfirmToken was spent.
    """

    __slots__ = ("approval_id", "tool_name")

    def __init__(self, approval_id: str, tool_name: str) -> None:
        self.approval_id = approval_id
        self.tool_name = tool_name


class ConfirmationMissing(PermissionError):
    """An action that spends, sends or can't be undone was called without its Confirmation."""


@dataclass(frozen=True)
class ConnectorContext:
    """What a connector may use. Tests pass fakes for all of it."""

    #: An HTTP client that reaches only the manifest's hosts (jarvis.kernel.net).
    http: Callable[[], httpx.Client]
    #: Opens a link the manifest's `opens` allows, in the browser or its app.
    open_link: Callable[[str], None]
    now: Callable[[], datetime]
    #: The rows this connector last showed in this conversation ("open the second one").
    recent: Sequence[ResultItem] = ()
    #: Global memories by key, for local lookups such as a saved address or playlist link.
    memories: Callable[[], dict[str, str]] = dict
    #: Tells the HUD to show this connector's new status. Safe to call from another thread.
    status_changed: Callable[[], None] = lambda: None
    #: Whichever media player is running; None where Windows' media controls don't exist.
    media_player: MediaPlayer | None = None
    #: This computer's volume, apps and folders; None where it isn't Windows.
    machine: Machine | None = None
    timezone: str = "Asia/Kolkata"


class Connector:
    manifest: ClassVar[Manifest]

    def __init__(self, ctx: ConnectorContext) -> None:
        self.ctx = ctx

    # ── the contract ─────────────────────────────────────────────────────

    def status(self) -> Status:
        """Quick and offline: no network calls."""
        return Status(ConnectorState.CONNECTED)

    def authenticate(self) -> str:
        """Start signing in and return the page to open. Only for manifests with an `auth`."""
        raise ConnectorError(f"{self.manifest.name} needs no sign-in.")

    def disconnect(self) -> None:
        """Revoke and forget the sign-in."""

    def prepare(self, action: ActionSpec, args: Args) -> Args:
        """Resolve what the user said into exact values, returning the same args model."""
        return args

    def preview(self, action: ActionSpec, args: Args) -> Preview:
        """What the sheet shows. Required for any action with an effect."""
        raise NotImplementedError(f"{self.manifest.tool_name(action)} has an effect but no preview")

    def search(self, action: ActionSpec, args: Args) -> ActionResult:
        raise NotImplementedError(self.manifest.tool_name(action))

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        raise NotImplementedError(self.manifest.tool_name(action))

    # ── the only way in ──────────────────────────────────────────────────

    def run(self, action: ActionSpec, args: Args, confirmation: Confirmation | None = None) -> ActionResult:
        """Run a prepared action. Refuses one with an effect unless it carries its Confirmation."""
        name = self.manifest.tool_name(action)
        if action.effect in ON_SCREEN_EFFECTS and (
            not isinstance(confirmation, Confirmation) or confirmation.tool_name != name
        ):
            raise ConfirmationMissing(f"{name} needs on-screen confirmation.")
        return self.search(action, args) if action.kind == "search" else self.act(action, args)

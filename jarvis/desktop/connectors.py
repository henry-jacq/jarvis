"""The desktop side of connectors: local events, and turning engine data into what the HUD shows.

Mail, calendar and file names are untrusted text. `visible` makes hidden characters visible
before anything is shown, and the QML draws every string as plain text, so a message can't
smuggle in markup, load an image or reorder an address on the confirmation sheet.

The events here are desktop-only, like the ones in `jarvis.desktop.assistant`: they are not
in `jarvis.kernel.events`, so they can never arrive from the network. In live mode the service
bridge answers them over REST; with `--demo` the mock source does.

No Qt here, so the rules are testable on their own.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta, timezone
from typing import ClassVar, TypedDict

import segno
from pydantic import Field, JsonValue

from jarvis.kernel.events import ApprovalRequested, ConnectorResult, Event

#: Owner timezone (Asia/Kolkata). IST has no daylight saving, so a fixed offset is exact.
IST = timezone(timedelta(hours=5, minutes=30), "IST")

#: The engine setting behind "Send memories to Gemini". Missing means on.
SEND_MEMORIES = "assistant.send_memories"

TIER_LABELS = {"deeplink": "HAND-OFF", "local": "LOCAL", "api": "API", "mcp": "MCP", "browser": "BROWSER"}

#: Bigger codes than this (QR version 15) have modules too small to scan off the card.
QR_MAX_SIZE = 77


# --- local events ----------------------------------------------------------------


class ActionFields(TypedDict):
    """What the detail view needs of a `ConnectorActionInfo`."""

    name: str
    title: str
    effect: str
    input_schema: dict[str, JsonValue]


class ConnectorFields(TypedDict, total=False):
    """What the detail view needs of a `ConnectorInfo`."""

    description: str
    hosts: list[str]
    opens: list[str]
    actions: list[ActionFields]


class ActivityRow(TypedDict):
    """The fields of a `ConnectorActivity`."""

    #: A time, or its ISO text.
    at: datetime | str
    kind: str
    summary: str
    ok: bool


class ConnectorDetails(Event):
    """What a connector is and may do, for the detail view."""

    connector_id: str
    info: ConnectorFields


class ConnectRequested(Event):
    """The owner pressed Connect: fetch the sign-in page and open it in the browser."""

    connector_id: str


class DisconnectRequested(Event):
    connector_id: str


class ConnectorSettled(Event):
    """A Connect or Disconnect request was answered, one way or the other."""

    connector_id: str


class RunActionRequested(Event):
    """The owner started an action from the Connectors panel."""

    name: str
    args: dict[str, JsonValue] = Field(default_factory=dict)


class ActivityRequested(Event):
    connector_id: str


class ActivityLoaded(Event):
    connector_id: str
    rows: list[ActivityRow] = Field(default_factory=list)
    error: str = ""


class PrivateNotice(Event):
    """A line shown once and kept nowhere: it isn't added to the activity list."""

    record: ClassVar[bool] = False

    text: str
    ok: bool = True


class MemorySwitchRequested(Event):
    """Read the engine's value of the "send memories" setting."""


class MemorySwitchChange(Event):
    """Save a new value of the "send memories" setting in the engine."""

    on: bool


class MemorySwitchState(Event):
    """The engine's value of the "send memories" setting; None when it couldn't be read."""

    on: bool | None


def switch_is_on(value: object) -> bool:
    """A stored boolean setting, read the way the engine reads it."""
    return str(value).strip().lower() in ("true", "1", "yes")


# --- text ------------------------------------------------------------------------------

_JOINERS = "\u200c\u200d"
#: Letters by category that draw nothing.
_BLANK = frozenset("\u115f\u1160\u2800\u3164\uffa0")
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


def visible(text: str, *, lines: bool = False) -> str:
    """`text` with control, invisible and direction-changing characters written out as ‹U+202E›.

    With `lines`, line breaks and tabs stay; otherwise a line break shows as ⏎. The joiners
    that Indian scripts and emoji need are kept between non-ASCII characters.
    """
    if text.isascii() and text.isprintable():
        return text
    text = text.replace("\r\n", "\n")
    out = []
    for i, ch in enumerate(text):
        if ch == "\n":
            out.append(ch if lines else " ⏎ ")
        elif ch == "\t":
            out.append(ch if lines else " ")
        elif ch in _JOINERS and 0 < i < len(text) - 1 and ord(text[i - 1]) > 127 and ord(text[i + 1]) > 127:
            out.append(ch)
        elif ch in _BLANK or unicodedata.category(ch) in _HIDDEN:
            out.append(f"‹U+{ord(ch):04X}›")
        else:
            out.append(ch)
    return "".join(out)


def aware(when: datetime) -> datetime:
    """Times without a zone come from the database, which stores UTC."""
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def when_label(when: datetime | None, now: datetime | None = None) -> str:
    """A time in IST the way a person would say it: "Today 14:30", "Thu 24 Dec 09:00"."""
    if when is None:
        return ""
    local = aware(when).astimezone(IST)
    today = aware(now or datetime.now(UTC)).astimezone(IST).date()
    days = (local.date() - today).days
    if days in (-1, 0, 1):
        return f"{('Yesterday', 'Today', 'Tomorrow')[days + 1]} {local:%H:%M}"
    year = f" {local:%Y}" if local.year != today.year else ""
    return f"{local:%a} {local.day} {local:%b}{year} {local:%H:%M}"


# --- views -----------------------------------------------------------------------------
# What the QML binds to. The names are the QML's, so they are in camel case.


class QrCode(TypedDict, total=False):
    """The modules per side, and the dark runs as [x, y, width]. Empty when there is nothing to scan."""

    size: int
    runs: list[list[int]]


class FieldView(TypedDict):
    label: str
    value: str


class ApprovalView(TypedDict):
    approvalId: str
    executionId: str
    tool: str
    label: str
    summary: str
    requestType: str
    onScreen: bool
    hasPreview: bool
    title: str
    fields: list[FieldView]
    body: str
    expires: str


class ResultRow(TypedDict):
    title: str
    subtitle: str
    when: str
    detail: str


class ResultView(TypedDict):
    connectorId: str
    title: str
    text: str
    ok: bool
    private: bool
    link: str
    qr: QrCode
    timed: bool
    rows: list[ResultRow]


class ActionView(TypedDict):
    name: str
    title: str
    effect: str
    runnable: bool


class DetailsView(TypedDict):
    description: str
    hosts: list[str]
    opens: list[str]
    actions: list[ActionView]


class ActivityView(TypedDict):
    time: str
    kind: str
    summary: str
    ok: bool


def qr_code(link: str) -> QrCode:
    """The QR code for an HTTPS link, or an empty one if it isn't HTTPS or is too long to scan off the screen."""
    if not link.lower().startswith("https://"):
        return {}
    try:
        matrix = segno.make(link, micro=False).matrix
    except ValueError:  # too much data for any QR code
        return {}
    if len(matrix) > QR_MAX_SIZE:
        return {}
    return {"size": len(matrix), "runs": _dark_runs(matrix)}


def _dark_runs(matrix: Sequence[Iterable[int]]) -> list[list[int]]:
    """Neighbouring dark modules joined into [x, y, width], so the QML draws far fewer rectangles."""
    runs = []
    for y, row in enumerate(matrix):
        start = None
        for x, dark in enumerate([*row, 0]):
            if dark and start is None:
                start = x
            elif not dark and start is not None:
                runs.append([start, y, x - start])
                start = None
    return runs


def approval_view(event: ApprovalRequested) -> ApprovalView:
    """An approval as the confirmation sheet shows it, fixed when it arrives."""
    tool = event.tool_name or (f"step {event.node_key}" if event.node_key else "an action")
    has_preview = bool(event.title or event.fields or event.body)
    return {
        "approvalId": event.approval_id,
        "executionId": event.execution_id,
        "tool": event.tool_name or "",
        "label": visible(tool),
        "summary": "" if has_preview else visible(event.summary),
        "requestType": event.request_type,
        "onScreen": event.on_screen_only,
        "hasPreview": has_preview,
        "title": visible(event.title),
        "fields": [{"label": visible(f.label), "value": visible(f.value, lines=True)} for f in event.fields],
        "body": visible(event.body, lines=True),
        "expires": f"{aware(event.expires_at).astimezone(IST):%H:%M} IST" if event.expires_at else "",
    }


def result_view(event: ConnectorResult) -> ResultView:
    """A result as the result card shows it."""
    return {
        "connectorId": event.connector_id,
        "title": visible(event.title) or "Result",
        # Without an execution the assistant's reply already carries this line.
        "text": visible(event.text) if event.execution_id else "",
        "ok": event.ok,
        "private": event.private,
        "link": visible(event.link),
        "qr": qr_code(event.link),
        "timed": any(item.when for item in event.items),
        "rows": [
            {
                "title": visible(item.title),
                "subtitle": visible(item.subtitle),
                "when": when_label(item.when),
                "detail": visible(item.detail, lines=True),
            }
            for item in event.items
        ],
    }


def details_view(info: ConnectorFields) -> DetailsView:
    """The fixed part of a connector's detail view."""
    return {
        "description": visible(info.get("description", "")),
        "hosts": [visible(host) for host in info.get("hosts", [])],
        "opens": [visible(site) for site in info.get("opens", [])],
        "actions": [_action_view(action) for action in info.get("actions", [])],
    }


def _action_view(action: ActionFields) -> ActionView:
    return {
        "name": action["name"],
        "title": visible(action["title"] or action["name"]),
        "effect": action["effect"],
        # Actions that need details are for the assistant; the rest can start from the panel.
        "runnable": not action["input_schema"].get("required"),
    }


def activity_view(rows: Iterable[ActivityRow]) -> list[ActivityView]:
    return [{"time": when_label(_time(row["at"])), "kind": row["kind"], "summary": visible(row["summary"]),
             "ok": row["ok"]} for row in rows]


def _time(at: datetime | str) -> datetime:
    return datetime.fromisoformat(at) if isinstance(at, str) else at

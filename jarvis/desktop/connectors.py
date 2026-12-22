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
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, ClassVar

import segno
from pydantic import Field

from jarvis.kernel.events import ApprovalRequested, ConnectorResult, Event

#: Owner timezone (Asia/Kolkata). IST has no daylight saving, so a fixed offset is exact.
IST = timezone(timedelta(hours=5, minutes=30), "IST")

#: The engine setting behind "Send memories to Gemini". Missing means on.
SEND_MEMORIES = "assistant.send_memories"

TIER_LABELS = {"deeplink": "HAND-OFF", "local": "LOCAL", "api": "API", "mcp": "MCP", "browser": "BROWSER"}

#: Bigger codes than this (QR version 15) have modules too small to scan off the card.
QR_MAX_SIZE = 77


# --- local events ----------------------------------------------------------------


class ConnectorDetails(Event):
    """What a connector is and may do (the fields of `ConnectorInfo`), for the detail view."""

    connector_id: str
    info: dict[str, Any]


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
    args: dict[str, Any] = Field(default_factory=dict)


class ActivityRequested(Event):
    connector_id: str


class ActivityLoaded(Event):
    connector_id: str
    #: Rows with the fields of `ConnectorActivity`.
    rows: list[dict[str, Any]] = Field(default_factory=list)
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


def qr_code(link: str) -> dict[str, Any]:
    """The QR code for an HTTPS link as rows of dark runs, {"size": n, "runs": [[x, y, width], ...]}.

    Empty when the link isn't HTTPS or is too long to scan off the screen.
    """
    if not link.lower().startswith("https://"):
        return {}
    try:
        matrix = segno.make(link, micro=False).matrix
    except ValueError:  # too much data for any QR code
        return {}
    if len(matrix) > QR_MAX_SIZE:
        return {}
    runs = []
    for y, row in enumerate(matrix):
        start = None
        for x, dark in enumerate([*row, 0]):
            if dark and start is None:
                start = x
            elif not dark and start is not None:
                runs.append([start, y, x - start])
                start = None
    return {"size": len(matrix), "runs": runs}


def approval_view(event: ApprovalRequested) -> dict[str, Any]:
    """An approval in the shape the confirmation sheet binds to, fixed when it arrives."""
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


def result_view(event: ConnectorResult) -> dict[str, Any]:
    """A result in the shape the result card binds to."""
    return {
        "connectorId": event.connector_id,
        "title": visible(event.title) or "Result",
        # Without an execution the assistant's reply already carries this line.
        "text": visible(event.text) if event.execution_id else "",
        "ok": event.ok,
        "private": event.private,
        "link": visible(event.link),
        "qr": qr_code(event.link) if event.link else {},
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


def details_view(info: dict[str, Any]) -> dict[str, Any]:
    """The fixed part of a connector's detail view, from its `ConnectorInfo` fields."""
    actions = []
    for action in info.get("actions") or []:
        schema = action.get("input_schema") or {}
        actions.append({
            "name": str(action.get("name", "")),
            "title": visible(str(action.get("title") or action.get("name", ""))),
            "effect": str(action.get("effect") or "none"),
            # Actions that need details are for the assistant; the rest can start from the panel.
            "runnable": not schema.get("required"),
        })
    return {
        "description": visible(str(info.get("description") or "")),
        "hosts": [visible(str(h)) for h in info.get("hosts") or []],
        "opens": [visible(str(h)) for h in info.get("opens") or []],
        "actions": actions,
    }


def activity_view(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        at = row.get("at")
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        out.append({
            "time": when_label(at),
            "kind": str(row.get("kind") or "action"),
            "summary": visible(str(row.get("summary") or "")),
            "ok": bool(row.get("ok", True)),
        })
    return out

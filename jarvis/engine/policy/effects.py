"""What a tool does to the world, declared next to its definition.

`none` tools can be approved from any surface (HUD, REST, MCP, CLI). Tools that
spend money, send a message or cannot be undone are *on-screen only*: the
permission engine always asks for approval, and only the desktop confirmation
sheet can approve them (with a ConfirmToken, see `jarvis.engine.policy.confirm`).
"""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy.orm import Session


class ToolEffect(StrEnum):
    NONE = "none"
    SPEND = "spend"
    MESSAGE = "message"
    IRREVERSIBLE = "irreversible"


ON_SCREEN_EFFECTS = frozenset({ToolEffect.SPEND, ToolEffect.MESSAGE, ToolEffect.IRREVERSIBLE})


def parse_effect(value: str | None) -> ToolEffect:
    """Unknown labels fail closed: they are treated as irreversible."""
    if not value:
        return ToolEffect.NONE
    try:
        return ToolEffect(value.lower())
    except ValueError:
        return ToolEffect.IRREVERSIBLE


def tool_effect(db: Session | None, tool_name: str | None) -> ToolEffect:
    """The declared effect of `tool_name`: the builtin definition, a connector's manifest, then the
    tool registry row. A tool nobody has declared fails closed, as irreversible."""
    if not tool_name:
        return ToolEffect.NONE
    from jarvis.engine.tools.builtin import BUILTIN_TOOL_MAP

    spec = BUILTIN_TOOL_MAP.get(tool_name)
    if spec is not None:
        return parse_effect(spec.get("effect"))
    from jarvis.engine.connectors.registry import find_tool

    connector_tool = find_tool(tool_name)
    if connector_tool is not None:
        return connector_tool.action.effect
    if db is None:
        return ToolEffect.IRREVERSIBLE
    from jarvis.engine.models.tools import Tool

    row = db.query(Tool).filter(Tool.name == tool_name).first()
    return parse_effect(row.effect) if row is not None else ToolEffect.IRREVERSIBLE


def is_on_screen_only(db: Session | None, tool_name: str | None) -> bool:
    return tool_effect(db, tool_name) in ON_SCREEN_EFFECTS

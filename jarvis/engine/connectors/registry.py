"""Which connectors exist, and lookups by tool name or assistant intent.

Built-in connectors are listed in `BUILTIN`. `register` adds one at run time (tests use it
for the mock connector). Loading third-party connectors waits for Phase 7.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from pydantic import JsonValue

from jarvis.engine.connectors.base import ActionSpec, Connector, Manifest
from jarvis.engine.connectors.google_calendar import GoogleCalendarConnector
from jarvis.engine.connectors.google_email import EmailConnector
from jarvis.engine.connectors.media import MediaConnector
from jarvis.engine.connectors.rapido import RapidoConnector
from jarvis.engine.connectors.redbus import RedbusConnector
from jarvis.engine.connectors.system import SystemConnector
from jarvis.engine.connectors.zepto import ZeptoConnector
from jarvis.engine.policy.effects import ON_SCREEN_EFFECTS

#: In the order the HUD shows them.
BUILTIN: tuple[type[Connector], ...] = (
    SystemConnector,
    MediaConnector,
    GoogleCalendarConnector,
    EmailConnector,
    RedbusConnector,
    ZeptoConnector,
    RapidoConnector,
)


@dataclass(frozen=True)
class ConnectorTool:
    """One action of one connector, under its tool name."""

    connector: type[Connector]
    action: ActionSpec

    @property
    def manifest(self) -> Manifest:
        return self.connector.manifest

    @property
    def name(self) -> str:
        return self.manifest.tool_name(self.action)

    @property
    def needs_confirmation(self) -> bool:
        return self.action.effect in ON_SCREEN_EFFECTS

    @property
    def agent_usable(self) -> bool:
        """Agents hand results to a model, so they never get private or confirmed actions."""
        return not self.action.private and not self.needs_confirmation

    def input_schema(self) -> dict[str, JsonValue]:
        return self.action.args.model_json_schema()


_connectors: dict[str, type[Connector]] = {}
_tools: dict[str, ConnectorTool] = {}


def register(connector: type[Connector]) -> None:
    manifest = connector.manifest
    if manifest.id in _connectors:
        raise ValueError(f"Connector '{manifest.id}' is already registered.")
    tools = {manifest.tool_name(action): ConnectorTool(connector, action) for action in manifest.actions}
    if clash := set(tools) & set(_tools):
        raise ValueError(f"Connector '{manifest.id}' reuses tool names: {sorted(clash)}")
    _connectors[manifest.id] = connector
    _tools.update(tools)


@contextmanager
def registered(connector: type[Connector]) -> Iterator[None]:
    """Register a connector for the length of a `with` block (tests)."""
    register(connector)
    try:
        yield
    finally:
        del _connectors[connector.manifest.id]
        for action in connector.manifest.actions:
            del _tools[connector.manifest.tool_name(action)]


def connectors() -> list[type[Connector]]:
    return list(_connectors.values())


def get_connector(connector_id: str) -> type[Connector] | None:
    return _connectors.get(connector_id)


def tools() -> list[ConnectorTool]:
    return list(_tools.values())


def find_tool(name: str | None) -> ConnectorTool | None:
    return _tools.get(name or "")


def intent_tool(intent: str) -> ConnectorTool | None:
    """The registered action an assistant intent triggers, if any."""
    return next((tool for tool in _tools.values() if tool.action.intent == intent), None)


def agent_tool(name: str | None) -> ConnectorTool | None:
    """The action if an agent may use it."""
    tool = find_tool(name)
    return tool if tool is not None and tool.agent_usable else None


def builtin_intents() -> dict[str, str]:
    """Assistant intent -> tool name, for the built-in connectors (fixed at import)."""
    found: dict[str, str] = {}
    for connector in BUILTIN:
        for action in connector.manifest.actions:
            if action.intent:
                if action.intent in found:
                    raise ValueError(f"Two connector actions claim the intent '{action.intent}'.")
                found[action.intent] = connector.manifest.tool_name(action)
    return found


for _connector in BUILTIN:
    register(_connector)

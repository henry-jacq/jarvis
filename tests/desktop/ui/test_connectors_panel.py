"""The Connectors panel and the "send memories" switch, in the real QML."""

from __future__ import annotations

from datetime import UTC, datetime

from jarvis.desktop.connectors import (
    ActivityLoaded,
    ActivityRequested,
    ConnectorDetails,
    ConnectorSettled,
    ConnectRequested,
    DisconnectRequested,
    MemorySwitchChange,
    MemorySwitchRequested,
    MemorySwitchState,
    RunActionRequested,
)
from jarvis.kernel.events import (
    ConnectorResult,
    ConnectorState,
    ConnectorStatus,
    Event,
    InputEvent,
    InputKind,
    InputSource,
    ServiceState,
    ServiceStatus,
)

from tests.desktop.ui.helpers import click, items, shown_window
from tests.desktop.ui.test_command_box import find

S = InputSource.MOCK


def status(cid: str = "calendar", state: ConnectorState = ConnectorState.DISCONNECTED,
           **fields: object) -> ConnectorStatus:
    return ConnectorStatus.model_validate({"connector_id": cid, "name": cid.title(), "tier": "api", "state": state,
                                           "needs_sign_in": True, **fields})


def details(cid: str = "calendar") -> ConnectorDetails:
    return ConnectorDetails(connector_id=cid, info={
        "description": "Your events.", "hosts": ["www.googleapis.com"], "opens": ["accounts.google.com"],
        "actions": [{"name": "calendar_list", "title": "List events", "effect": "none", "input_schema": {}},
                    {"name": "calendar_add", "title": "Add", "effect": "message", "input_schema": {"required": ["x"]}}],
    })


async def panel(make_stack, pump):  # noqa: ANN001, ANN201
    stack = make_stack(live=True)
    stack.mock.detach()
    await stack.bus.publish(ServiceStatus(state=ServiceState.CONNECTED))
    for event in (status("system", ConnectorState.CONNECTED, tier="local", needs_sign_in=False), details(), status(),
                  status("zepto", ConnectorState.CONNECTED, tier="deeplink", needs_sign_in=False),
                  InputEvent(kind=InputKind.SHOW_PANEL, source=S, target="connectors")):
        await stack.bus.publish(event)
    await pump(0.1)
    return stack


async def key(stack, pump, kind: InputKind) -> None:  # noqa: ANN001
    await stack.bus.publish(InputEvent(kind=kind, source=S))
    await stack.bus.drain()
    await pump(0.03)


def seen(stack, *types: type[Event]) -> list[Event]:  # noqa: ANN001
    got: list[Event] = []
    for kind in types:
        stack.bus.subscribe(kind, got.append)
    return got


async def test_the_grid_shows_live_state_and_tiers(make_stack, pump) -> None:  # noqa: ANN001
    stack = await panel(make_stack, pump)
    rows = {r["connectorId"]: r for r in stack.hud.connectors.rows()}
    assert {cid: r["tierLabel"] for cid, r in rows.items()} == {"system": "LOCAL", "calendar": "API",
                                                                "zepto": "HAND-OFF"}
    assert stack.hud.property("connectedConnectors") == 2 and stack.hud.property("totalConnectors") == 3
    assert find(stack, "connectorGrid").property("count") == 3
    assert stack.warnings == []


async def test_keyboard_opens_a_connector_and_connects(make_stack, pump) -> None:  # noqa: ANN001
    stack = await panel(make_stack, pump)
    asked = seen(stack, ActivityRequested, ConnectRequested, DisconnectRequested)
    await key(stack, pump, InputKind.FOCUS_NEXT)  # Calendar
    await key(stack, pump, InputKind.SELECT)
    assert stack.hud.property("connectorDetail")["name"] == "Calendar"
    assert [type(e) for e in asked] == [ActivityRequested]
    assert find(stack, "connectorHosts").property("text") == "www.googleapis.com"
    assert find(stack, "connectorOpens").property("text") == "accounts.google.com"
    button = find(stack, "connectorAuth")
    assert button.property("text") == "Connect" and button.property("focused") is True

    await key(stack, pump, InputKind.SELECT)
    await key(stack, pump, InputKind.SELECT)  # once is enough while the first is on its way
    assert [e.connector_id for e in asked if isinstance(e, ConnectRequested)] == ["calendar"]
    assert button.property("enabled") is False
    await stack.bus.publish(ConnectorSettled(connector_id="calendar"))
    await stack.bus.publish(status(state=ConnectorState.CONNECTED))
    await pump(0.05)
    assert button.property("text") == "Disconnect" and button.property("enabled") is True
    assert button.property("focused") is False  # Back has the focus: a stray Enter can't sign out
    assert find(stack, "connectorBack").property("focused") is True

    await key(stack, pump, InputKind.FOCUS_NEXT)
    await key(stack, pump, InputKind.SELECT)
    assert [e.connector_id for e in asked if isinstance(e, DisconnectRequested)] == ["calendar"]
    await key(stack, pump, InputKind.DISMISS)  # back to the grid, still on the same connector
    assert stack.hud.property("connectorOpen") is False and stack.hud.property("expanded") is True
    assert find(stack, "connectorGrid").property("currentIndex") == 1
    assert stack.warnings == []


async def test_activity_and_actions(make_stack, pump) -> None:  # noqa: ANN001
    stack = await panel(make_stack, pump)
    asked = seen(stack, ActivityRequested, RunActionRequested)
    stack.hud.openConnector("calendar")
    await stack.bus.drain()
    assert stack.hud.property("connectorDetail")["activityNote"] == "Loading…"
    lines = [{"at": datetime(2026, 1, 5, 4, 0, tzinfo=UTC), "kind": "request", "summary": f"<b>GET</b> {i}", "ok": True}
             for i in range(20)]
    await stack.bus.publish(ActivityLoaded(connector_id="calendar", rows=lines))
    await stack.bus.publish(ActivityLoaded(connector_id="zepto", rows=[]))  # late answer for another one: ignored
    await pump(0.05)
    assert len(items(stack, "activityLine")) == 20 and find(stack, "activityNote").property("visible") is False
    assert [a.property("modelData")["name"] for a in items(stack, "connectorAction")] == ["calendar_list"]

    for _ in range(2):  # Connect, Back, then the action
        await key(stack, pump, InputKind.FOCUS_NEXT)
    await key(stack, pump, InputKind.SELECT)
    assert [e.name for e in asked if isinstance(e, RunActionRequested)] == ["calendar_list"]
    stack.hud.runAction("calendar_add")  # needs details: not from here
    await stack.bus.drain()
    assert len([e for e in asked if isinstance(e, RunActionRequested)]) == 1

    before = len([e for e in asked if isinstance(e, ActivityRequested)])
    await stack.bus.publish(ConnectorResult(connector_id="calendar", action="calendar_list", title="Today"))
    await stack.bus.drain()
    assert len([e for e in asked if isinstance(e, ActivityRequested)]) == before + 1  # refreshed after an action
    await stack.bus.publish(ActivityLoaded(connector_id="calendar", error="Service offline"))
    await pump(0.02)
    assert find(stack, "activityNote").property("text") == "Service offline"
    await key(stack, pump, InputKind.NEXT_PANEL)
    assert stack.hud.property("connectorOpen") is False
    assert stack.warnings == []


async def test_connectors_without_a_sign_in_offer_none(make_stack, pump) -> None:  # noqa: ANN001
    stack = await panel(make_stack, pump)
    asked = seen(stack, ConnectRequested, DisconnectRequested)
    stack.hud.openConnector("zepto")
    await pump(0.05)
    assert find(stack, "connectorAuth").property("visible") is False
    assert "Nothing" in find(stack, "connectorHosts").property("text")
    stack.hud.toggleConnection()
    await stack.bus.drain()
    assert asked == []


async def test_real_clicks_open_and_leave_a_connector(make_stack, pump) -> None:  # noqa: ANN001
    stack = shown_window(await panel(make_stack, pump))
    await pump(0.8)
    click(stack, items(stack, "tierChip")[0])
    await pump(0.05)
    assert stack.hud.property("connectorOpen") is True
    click(stack, find(stack, "connectorBack"))
    await pump(0.05)
    assert stack.hud.property("connectorOpen") is False


# --- "send memories" ------------------------------------------------------------------------


def shown_value(stack) -> str:  # noqa: ANN001
    row = find(stack, "setting_memories")
    pending = [row]
    while pending:
        node = pending.pop()
        if node.objectName() == "settingValue":
            return node.property("text")
        pending.extend(node.childItems())
    raise AssertionError("no value")


async def test_the_switch_shows_the_engines_value(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    stack.mock.detach()
    asked = seen(stack, MemorySwitchRequested, MemorySwitchChange)
    await pump(0.02)
    assert shown_value(stack) == "Engine offline"
    stack.hud.toggleMemories()  # off while the engine's value is unknown
    await stack.bus.publish(ServiceStatus(state=ServiceState.CONNECTED))
    await stack.bus.publish(InputEvent(kind=InputKind.SHOW_PANEL, source=S, target="settings"))
    await stack.bus.drain()
    assert [type(e) for e in asked] == [MemorySwitchRequested]
    await stack.bus.publish(MemorySwitchState(on=True))
    await pump(0.02)
    assert shown_value(stack) == "On"
    notes = [n.property("text") for n in items(stack, "settingNote") if n.property("visible")]
    assert notes == ["On the free tier, Google may use what's sent to improve its products."]

    stack.hud.toggleMemories()
    stack.hud.toggleMemories()  # ignored while saving
    await stack.bus.drain()
    await pump(0.02)
    assert [e.on for e in asked if isinstance(e, MemorySwitchChange)] == [False] and shown_value(stack) == "Saving…"
    await stack.bus.publish(MemorySwitchState(on=False))
    await pump(0.02)
    assert shown_value(stack) == "Off"

    await stack.bus.publish(ServiceStatus(state=ServiceState.OFFLINE, detail="gone"))
    await pump(0.02)
    assert shown_value(stack) == "Engine offline" and stack.hud.property("memoriesReady") is False
    assert stack.warnings == []


async def test_enter_flips_the_switch_and_scrolls_to_it(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()  # --demo: the mock keeps the value
    await stack.bus.publish(InputEvent(kind=InputKind.SHOW_PANEL, source=S, target="settings"))
    await stack.bus.drain()
    await key(stack, pump, InputKind.FOCUS_PREV)  # wraps to the last row
    await key(stack, pump, InputKind.SELECT)
    await stack.bus.drain()
    await pump(0.02)
    assert shown_value(stack) == "Off"
    assert find(stack, "setting_memories").property("highlighted") is True

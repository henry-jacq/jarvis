"""The confirmation sheet in the real Main.qml, offscreen."""

from __future__ import annotations

from PySide6.QtCore import QMetaObject
from PySide6.QtQuick import QQuickItem

from jarvis.kernel.events import (
    ApprovalDecision,
    ApprovalRequested,
    ApprovalResolved,
    ConfirmationShown,
    InputEvent,
    InputKind,
    InputSource,
    ServiceState,
    ServiceStatus,
)

S = InputSource.MOCK


def item(stack, name: str) -> QQuickItem:  # noqa: ANN001
    found = stack.window.findChild(QQuickItem, name)
    assert found is not None, name
    return found


async def test_the_sheet_shows_an_on_screen_approval_and_its_buttons_decide(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    decisions: list[ApprovalDecision] = []
    shown: list[ConfirmationShown] = []
    stack.bus.subscribe(ApprovalDecision, decisions.append)
    stack.bus.subscribe(ConfirmationShown, shown.append)

    await stack.bus.publish(ApprovalRequested(
        approval_id="ap1", execution_id="ex1", request_type="TOOL_EXECUTION", tool_name="send_note",
        on_screen_only=True, summary="to: Asha, text: Running late",
    ))
    await pump(0.4)
    await stack.bus.drain()

    sheet = item(stack, "confirmSheet")
    assert sheet.property("opacity") == 1.0 and sheet.isVisible()
    assert item(stack, "confirmTitle").property("text") == "Run send_note?"
    assert item(stack, "onScreenChip").isVisible()
    assert item(stack, "approvalsChip").isVisible()
    assert [e.approval_id for e in shown] == ["ap1"]  # the ConfirmToken is requested when shown

    QMetaObject.invokeMethod(item(stack, "approveButton"), "clicked")
    await stack.bus.drain()
    assert [(d.approval_id, d.decision, d.on_screen_only) for d in decisions] == [("ap1", "APPROVED", True)]
    assert stack.hud.property("sheetBusy") is True
    QMetaObject.invokeMethod(item(stack, "rejectButton"), "clicked")  # ignored while a decision is in flight
    await stack.bus.drain()
    assert len(decisions) == 1

    await stack.bus.publish(ApprovalResolved(approval_id="ap1", execution_id="ex1", decision="APPROVED"))
    await pump(0.4)
    assert stack.hud.property("sheetVisible") is False
    assert not item(stack, "approvalsChip").isVisible()
    assert stack.warnings == []


async def test_keyboard_select_and_dismiss_drive_the_sheet(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    decisions: list[ApprovalDecision] = []
    stack.bus.subscribe(ApprovalDecision, decisions.append)
    await stack.bus.publish(ApprovalRequested(approval_id="ap2", execution_id="ex2", request_type="TOOL_EXECUTION",
                                              tool_name="list_directory"))
    await pump(0.1)

    await stack.bus.publish(InputEvent(kind=InputKind.DISMISS, source=S))  # closes the sheet, panel stays open
    await pump(0.1)
    assert stack.hud.property("sheetVisible") is False
    assert stack.hud.property("expanded") is True and decisions == []

    stack.hud.showApprovals()
    await stack.bus.publish(InputEvent(kind=InputKind.FOCUS_NEXT, source=S))  # Approve -> Reject
    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))
    await stack.bus.drain()
    assert [(d.approval_id, d.decision) for d in decisions] == [("ap2", "REJECTED")]
    assert stack.hud.property("panel") == "home"  # the panel didn't move while the sheet had the keys
    assert stack.warnings == []


async def test_header_shows_the_service_state(make_stack, pump) -> None:  # noqa: ANN001
    demo = make_stack()
    assert item(demo, "serviceChip").property("text") == "DEMO"

    stack = make_stack(live=True)
    chip = item(stack, "serviceChip")
    assert chip.property("text") == "CONNECTING"
    for state, label in [(ServiceState.CONNECTED, "ONLINE"), (ServiceState.RECONNECTING, "RECONNECTING"),
                         (ServiceState.OFFLINE, "OFFLINE")]:
        await stack.bus.publish(ServiceStatus(state=state, detail="x"))
        await pump(0.02)
        assert chip.property("text") == label
    assert stack.warnings == []

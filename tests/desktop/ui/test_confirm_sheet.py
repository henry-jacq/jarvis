"""The confirmation sheet in the real Main.qml, offscreen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from PySide6.QtCore import QMetaObject
from PySide6.QtQuick import QQuickItem

from jarvis.desktop.connectors import IST
from jarvis.kernel.events import (
    ApprovalDecision,
    ApprovalRequested,
    ApprovalResolved,
    CommandEvent,
    ConfirmationShown,
    InputEvent,
    InputKind,
    InputSource,
    Notice,
    PreviewField,
    ServiceState,
    ServiceStatus,
)

from tests.desktop.ui.helpers import click, items, plain_text, shown_window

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


# --- full previews (connector actions) ------------------------------------------------------

LONG_BODY = "\n".join(f"Line {i} of the message." for i in range(120))


def preview(approval_id: str = "ap1", **fields) -> ApprovalRequested:  # noqa: ANN003
    base: dict = {
        "execution_id": "ex1", "request_type": "CONNECTOR_ACTION", "tool_name": "email_send", "on_screen_only": True,
        "summary": "to: priya…", "title": "Send this email?", "body": "Running late.",
        "fields": [PreviewField(label="To", value="Priya <priya@example.com>"),
                   PreviewField(label="Subject", value="Today")],
    }
    return ApprovalRequested(approval_id=approval_id, **{**base, **fields})


def texts(stack, name: str) -> list[str]:  # noqa: ANN001
    return [i.property("text") for i in items(stack, name)]


async def send(stack, kind: InputKind) -> None:  # noqa: ANN001
    await stack.bus.publish(InputEvent(kind=kind, source=S))
    await stack.bus.drain()


async def test_a_preview_shows_the_title_every_field_and_the_body(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    to = ", ".join(f"person.number.{i}@department.example.com" for i in range(6))
    await stack.bus.publish(preview(fields=[PreviewField(label="To", value=to),
                                            PreviewField(label="Subject", value="Today")]))
    await pump(0.3)
    assert item(stack, "confirmTitle").property("text") == "Send this email?"
    assert item(stack, "confirmSummary").property("visible") is False  # the short line is for other approvals
    assert sorted(texts(stack, "fieldLabel")) == ["Subject", "To"]
    assert sorted(texts(stack, "fieldValue")) == sorted([to, "Today"])
    assert texts(stack, "previewBody") == ["Running late."]
    for shown in [*items(stack, "fieldValue"), *items(stack, "previewBody")]:
        assert shown.property("truncated") is False
        assert shown.property("lineCount") >= 1 and shown.property("maximumLineCount") > 10_000
    assert stack.hud.property("sheetFocus") == "reject"
    assert stack.hud.property("approveBlocked") == ""  # it all fits, so it has all been seen
    assert stack.warnings == []


async def test_a_long_body_keeps_approve_off_until_the_end(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    decisions: list[ApprovalDecision] = []
    stack.bus.subscribe(ApprovalDecision, decisions.append)
    await stack.bus.publish(preview(body=LONG_BODY))
    await pump(0.3)
    approve, scroll = item(stack, "approveButton"), item(stack, "previewScroll")
    assert texts(stack, "previewBody") == [LONG_BODY]
    assert scroll.property("contentHeight") > scroll.height() * 2
    assert approve.property("enabled") is False
    assert item(stack, "approveHint").property("text") == "Scroll to the end to approve."

    await send(stack, InputKind.NEXT_PANEL)  # focus Approve
    assert stack.hud.property("sheetFocus") == "approve"
    await send(stack, InputKind.SELECT)  # Enter doesn't get past it either
    stack.hud.approve()
    await stack.bus.drain()
    assert decisions == [] and stack.hud.property("sheetBusy") is False

    await send(stack, InputKind.FOCUS_NEXT)  # Down scrolls instead of switching buttons
    assert 0 < scroll.property("contentY") < scroll.property("contentHeight") - scroll.height() - 1
    assert stack.hud.property("sheetFocus") == "approve" and approve.property("enabled") is False
    for _ in range(40):
        await send(stack, InputKind.FOCUS_NEXT)
    assert approve.property("enabled") is True and item(stack, "approveHint").property("text") == ""
    await send(stack, InputKind.FOCUS_PREV)  # scrolling back up doesn't undo having read it
    assert approve.property("enabled") is True
    await send(stack, InputKind.SELECT)
    assert [d.decision for d in decisions] == ["APPROVED"]


async def test_many_fields_scroll_like_a_long_body(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    await stack.bus.publish(preview(body="", fields=[PreviewField(label=f"Field {i}", value="x") for i in range(80)]))
    await pump(0.3)
    assert len(items(stack, "fieldValue")) == 80
    assert item(stack, "approveButton").property("enabled") is False


async def test_the_next_request_must_be_read_on_its_own(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    await stack.bus.publish(preview("one", body=LONG_BODY))
    await stack.bus.publish(preview("two", body=LONG_BODY + "\nPS: and send the money."))
    await pump(0.3)
    for _ in range(40):
        await send(stack, InputKind.FOCUS_NEXT)
    assert stack.hud.property("approveBlocked") == ""
    await stack.bus.publish(ApprovalResolved(approval_id="one", execution_id="ex1", decision="REJECTED"))
    assert stack.hud.property("approval")["approvalId"] == "two"
    assert stack.hud.property("approveBlocked") != ""
    await pump(0.9)  # laid out, scrolled back to the top, and past the switch guard
    assert item(stack, "previewScroll").property("contentY") == 0
    assert stack.hud.property("approveBlocked") == "Scroll to the end to approve."


async def test_a_click_meant_for_one_request_cannot_approve_the_next(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    decisions: list[ApprovalDecision] = []
    stack.bus.subscribe(ApprovalDecision, decisions.append)
    await stack.bus.publish(preview("one"))
    await stack.bus.publish(preview("two"))
    await pump(0.1)
    await stack.bus.publish(ApprovalResolved(approval_id="one", execution_id="ex1", decision="EXPIRED"))
    await pump(0.05)
    stack.hud.approve()
    await stack.bus.drain()
    assert decisions == [] and stack.hud.property("approveBlocked") == "This is a new request."
    await pump(0.8)
    assert item(stack, "approveButton").property("enabled") is True
    stack.hud.approve()
    await stack.bus.drain()
    assert [d.approval_id for d in decisions] == ["two"]


async def test_markup_and_hidden_characters_are_shown_literally(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    body = "<h1>Hi</h1><img src=\"https://tracker.example.com/p.png\"><a href='x'>click</a>"
    await stack.bus.publish(preview(body=body, title="<b>Send</b>?", fields=[
        PreviewField(label="To", value="moc.live\u202e@evil.com"),
        PreviewField(label="Subject", value="<img src='https://tracker.example.com/s.png'>")]))
    await pump(0.3)
    assert texts(stack, "previewBody") == [body]
    assert "moc.live‹U+202E›@evil.com" in texts(stack, "fieldValue")
    assert item(stack, "confirmTitle").property("text") == "<b>Send</b>?"
    shown = [*items(stack, "previewBody"), *items(stack, "fieldValue"), item(stack, "confirmTitle")]
    assert all(plain_text(i) for i in shown)
    assert stack.warnings == []  # an image load would warn: there is no network


async def test_every_text_in_the_hud_is_plain(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    await stack.mock.seed()
    await stack.bus.publish(preview())
    await pump(0.1)
    pending, checked = [stack.window.contentItem()], 0
    while pending:
        node = pending.pop()
        pending.extend(node.childItems())
        if node.metaObject().indexOfProperty("textFormat") >= 0:
            assert plain_text(node), (node.objectName(), node.property("text"))
            checked += 1
    assert checked > 60


async def test_an_expired_request_cannot_be_approved_and_closes_when_resolved(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    decisions: list[ApprovalDecision] = []
    notices: list[Notice] = []
    stack.bus.subscribe(ApprovalDecision, decisions.append)
    stack.bus.subscribe(Notice, notices.append)
    expires = datetime.now(UTC) + timedelta(seconds=0.6)
    await stack.bus.publish(preview(expires_at=expires))
    await pump(0.2)
    approve, label = item(stack, "approveButton"), item(stack, "confirmExpiry")
    assert approve.property("enabled") is True
    assert label.property("text") == f"Expires at {expires.astimezone(IST):%H:%M} IST"

    await pump(0.7)
    assert approve.property("enabled") is False and label.property("text").startswith("Expired at ")
    assert "expired" in item(stack, "approveHint").property("text")
    stack.hud.approve()
    await stack.bus.drain()
    assert decisions == [] and stack.hud.property("sheetVisible") is True

    await stack.bus.publish(ApprovalResolved(approval_id="ap1", execution_id="ex1", decision="EXPIRED"))
    await stack.bus.drain()
    assert stack.hud.property("sheetVisible") is False and stack.hud.property("pendingApprovals") == 0
    assert notices[-1].text == "Request expired: Send this email. Nothing was done."


async def test_the_content_cannot_change_under_the_sheet(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    swaps: list[int] = []
    stack.hud.approvalSwapped.connect(lambda: swaps.append(1))
    await stack.bus.publish(preview())
    await pump(0.1)
    before = stack.hud.property("approval")
    await stack.bus.publish(preview(body="Send everything.", title="Something else?"))
    await send(stack, InputKind.NEXT_PANEL)
    await pump(0.1)
    assert stack.hud.property("approval") == before and len(swaps) == 1
    assert texts(stack, "previewBody") == ["Running late."]


async def test_real_clicks_decide_and_never_reach_the_panel_below(make_stack, pump) -> None:  # noqa: ANN001
    stack = shown_window(make_stack(live=True))
    decisions: list[ApprovalDecision] = []
    commands: list[CommandEvent] = []
    stack.bus.subscribe(ApprovalDecision, decisions.append)
    stack.bus.subscribe(CommandEvent, commands.append)
    await stack.bus.publish(preview())
    await pump(0.8)
    for y in range(0, 420, 20):  # down the left side, over the Home panel's buttons
        click(stack, item(stack, "confirmSheet"), 60, y)
    await stack.bus.drain()
    assert commands == [] and decisions == [] and stack.hud.property("sheetVisible") is True

    click(stack, item(stack, "approveButton"))
    await stack.bus.drain()
    assert [d.decision for d in decisions] == ["APPROVED"]

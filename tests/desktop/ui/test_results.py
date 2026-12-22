"""The result card: rows, hand-off QR codes, and how private results are kept off everything else."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import segno
from PySide6.QtCore import Qt

from jarvis.desktop.connectors import qr_code
from jarvis.kernel.events import (
    ConnectorResult,
    InputEvent,
    InputKind,
    InputSource,
    Notice,
    ResultItem,
    ServiceState,
    ServiceStatus,
)

from tests.desktop.ui.helpers import click, items, plain_text, shown_window
from tests.desktop.ui.test_command_box import ask_and_accept, engine_only, find, press, reply

S = InputSource.MOCK
SECRET = "Biopsy results at 3 pm"


def rows(count: int = 3) -> list[ResultItem]:
    start = datetime(2026, 1, 5, 4, 0, tzinfo=UTC)
    return [ResultItem(title=f"Event {i}", subtitle=f"Room {i}", detail=f"Notes {i}", when=start + timedelta(days=i))
            for i in range(count)]


def result(**fields: object) -> ConnectorResult:
    return ConnectorResult.model_validate({"connector_id": "calendar", "action": "calendar_list", "title": "Today",
                                           **fields})


async def opened(stack, pump):  # noqa: ANN001, ANN201
    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))
    await pump(0.05)
    return stack


async def key(stack, pump, kind: InputKind) -> None:  # noqa: ANN001
    await stack.bus.publish(InputEvent(kind=kind, source=S))
    await stack.bus.drain()
    await pump(0.03)


async def test_rows_open_and_close_with_the_keyboard(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(make_stack(), pump)
    await stack.bus.publish(result(items=rows()))
    await pump(0.1)
    assert find(stack, "resultCard").isVisible()
    assert find(stack, "resultTitle").property("text") == "Today"
    shown = items(stack, "resultRow")
    assert [r.property("modelData")["title"] for r in shown][::-1] == ["Event 0", "Event 1", "Event 2"]
    whens = [w.property("text") for w in items(stack, "resultWhen")]
    assert any("09:30" in w for w in whens)  # 04:00 UTC in IST

    await key(stack, pump, InputKind.FOCUS_NEXT)
    await key(stack, pump, InputKind.SELECT)
    assert stack.hud.property("resultOpen") is True
    assert find(stack, "resultDetail").property("text") == "Notes 1"
    await key(stack, pump, InputKind.DISMISS)  # back to the rows
    assert stack.hud.property("resultOpen") is False and stack.hud.property("resultVisible") is True
    await key(stack, pump, InputKind.FOCUS_PREV)
    await key(stack, pump, InputKind.FOCUS_PREV)  # wraps
    assert stack.hud.property("resultIndex") == 2
    await key(stack, pump, InputKind.DISMISS)
    assert stack.hud.property("resultVisible") is False and stack.hud.property("result") == {}
    assert stack.hud.property("expanded") is True  # Esc closed the card, not the panel
    assert stack.warnings == []


async def test_real_clicks_open_a_row_and_close_the_card(make_stack, pump) -> None:  # noqa: ANN001
    stack = shown_window(await opened(make_stack(), pump))
    await stack.bus.publish(result(items=rows()))
    await pump(0.8)
    second = next(r for r in items(stack, "resultRow") if r.property("index") == 1)
    click(stack, second)
    await pump(0.05)
    assert stack.hud.property("resultOpen") is True and stack.hud.property("resultIndex") == 1
    click(stack, find(stack, "resultDetail"))  # a click inside does nothing
    assert stack.hud.property("resultVisible") is True
    click(stack, find(stack, "resultClose"))
    assert stack.hud.property("resultVisible") is False


async def test_the_command_box_and_the_card_share_the_keys(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    stack.hud.openCommandBox("")
    await stack.bus.publish(result(items=rows()))
    await pump(0.1)
    field = find(stack, "commandInput")
    press(field, Qt.Key.Key_Down)
    await stack.bus.drain()
    assert stack.hud.property("resultIndex") == 1
    press(field, Qt.Key.Key_Return)  # nothing typed: opens the row
    await stack.bus.drain()
    assert stack.hud.property("resultOpen") is True and stack.hud.exchanges.rows() == []
    card, box = find(stack, "resultView"), find(stack, "commandField")
    assert card.mapToScene(card.boundingRect().bottomLeft()).y() <= box.mapToScene(box.boundingRect().topLeft()).y() + 1

    press(field, Qt.Key.Key_Escape)  # the box first
    await pump(0.05)
    assert stack.hud.property("commandBoxOpen") is False and stack.hud.property("resultVisible") is True


async def test_markup_in_results_is_shown_literally(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(make_stack(), pump)
    nasty = "<img src='https://tracker.example.com/p.png'><b>x</b>"
    await stack.bus.publish(result(title=nasty, items=[ResultItem(title=nasty, subtitle=nasty, detail=nasty + "\u202e")]))
    await key(stack, pump, InputKind.SELECT)
    detail = find(stack, "resultDetail")
    assert detail.property("text") == nasty + "‹U+202E›" and plain_text(detail)
    assert find(stack, "resultTitle").property("text") == nasty and plain_text(find(stack, "resultTitle"))
    assert stack.warnings == []


async def test_a_link_shows_segnos_code_and_the_link(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(make_stack(), pump)
    link = "https://example.com/search?q=milk"
    await stack.bus.publish(result(link=link))
    await pump(0.1)
    code = find(stack, "qrCode")
    assert code.isVisible() and find(stack, "resultLink").property("text") == link

    size, unit, quiet = qr_code(link)["size"], code.property("unit"), code.property("quiet")
    assert unit >= 4 and quiet == 4
    drawn = [[0] * size for _ in range(size)]
    for run in items(stack, "qrRun"):
        x, y = run.x() / unit - quiet, run.y() / unit - quiet
        assert x == int(x) and y == int(y)  # whole modules, whole pixels
        for i in range(round(run.width() / unit)):
            drawn[int(y)][int(x) + i] = 1
    assert drawn == [[int(bool(v)) for v in row] for row in segno.make(link, micro=False).matrix]

    for theme in ("jarvis-blue", "jarvis-ember"):
        stack.theme.use(theme)
        await pump(0.02)
        tokens = stack.theme.theme.color
        assert code.property("color").name() == tokens.qr_light.lower()
        assert items(stack, "qrRun")[0].property("color").name() == tokens.qr_dark.lower()
    assert stack.warnings == []


async def test_a_link_that_is_not_https_gets_no_code(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(make_stack(), pump)
    await stack.bus.publish(result(link="http://example.com"))
    await pump(0.05)
    assert find(stack, "qrCode").property("visible") is False
    assert find(stack, "resultLink").property("text") == "http://example.com"


# --- private results ------------------------------------------------------------------------


def holds(stack, text: str) -> bool:  # noqa: ANN001
    """Whether `text` is anywhere the HUD keeps or shows things."""
    hud = stack.hud
    kept = [hud._result, hud._private_replies, hud._assembler._replies, hud.exchanges.rows(), hud.notices.rows(),
            hud.property("lastReply"), hud._activity]
    pending = [stack.window.contentItem()]
    while pending:
        node = pending.pop()
        pending.extend(node.childItems())
        if node.metaObject().indexOfProperty("text") >= 0:
            kept.append(node.property("text"))
    return any(text in repr(k) for k in kept)


async def private_answer(stack, pump, reply_id: str = "r1") -> None:  # noqa: ANN001
    """The engine's answer to "what's on today": a private card, and a private outcome on the reply."""
    await ask_and_accept(stack, pump, "what's on today", reply_id=reply_id)
    await stack.bus.publish(result(private=True, text=SECRET, items=[ResultItem(title=SECRET, detail=SECRET)]))
    await stack.bus.publish(reply(reply_id, 0, "Your day, sir.", done=True, outcome=SECRET, private=True))
    await pump(0.05)


async def test_closing_a_private_card_forgets_it(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(engine_only(make_stack()), pump)
    await private_answer(stack, pump)
    assert find(stack, "privateChip").isVisible() and holds(stack, SECRET)
    assert stack.hud.exchanges.rows()[0]["outcome"] == SECRET
    assert SECRET not in stack.hud.property("lastReply")
    await key(stack, pump, InputKind.DISMISS)
    assert not holds(stack, SECRET)
    assert stack.hud.exchanges.rows()[0]["text"] == "Your day, sir."  # the rest of the reply stays


async def test_a_new_result_replaces_a_private_one(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(engine_only(make_stack()), pump)
    await stack.bus.publish(result(private=True, items=[ResultItem(title=SECRET)]))
    await stack.bus.publish(result(title="Files", items=rows(1)))
    await pump(0.05)
    assert not holds(stack, SECRET)


async def test_collapsing_hides_and_forgets_private_results(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(engine_only(make_stack()), pump)
    await private_answer(stack, pump)
    stack.hud._set_state(replace(stack.hud.state, expanded=False))  # however it was collapsed
    await pump(0.05)
    assert not holds(stack, SECRET)

    stack.hud.showPanel("home")
    await stack.bus.publish(result(private=True, items=[ResultItem(title=SECRET)]))
    await pump(0.05)
    stack.hud.collapse()  # the header's button closes card and panel in one press
    await stack.bus.drain()
    await pump(0.05)
    assert stack.hud.property("expanded") is False and not holds(stack, SECRET)


async def test_a_public_result_survives_a_collapse_and_a_panel_change_closes_it(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(make_stack(), pump)
    await stack.bus.publish(result(items=rows()))
    stack.hud._set_state(replace(stack.hud.state, expanded=False))
    await stack.bus.drain()
    assert stack.hud.property("resultVisible") is True
    await stack.bus.publish(InputEvent(kind=InputKind.SHOW_PANEL, source=S, target="jobs"))
    assert stack.hud.property("resultVisible") is False


async def test_the_next_question_forgets_the_last_private_answer(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(engine_only(make_stack()), pump)
    await ask_and_accept(stack, pump, "what's on today")
    await stack.bus.publish(reply("r1", 0, "", done=True, outcome=SECRET, private=True))
    await pump(0.05)
    assert stack.hud.property("lastReply") == "Answered privately."
    stack.hud.submit("thanks")
    await pump(0.05)
    assert not holds(stack, SECRET)


# --- results of approved actions ----------------------------------------------------------


async def test_an_approved_action_reports_in_one_line(make_stack, pump) -> None:  # noqa: ANN001
    stack = await opened(make_stack(live=True), pump)
    notices: list[Notice] = []
    toasts: list[tuple[str, str]] = []
    stack.bus.subscribe(Notice, notices.append)
    stack.hud.noticeShown.connect(lambda text, level: toasts.append((text, level)))
    await stack.bus.publish(ServiceStatus(state=ServiceState.CONNECTED))
    await stack.bus.publish(result(text="Sent, sir.", execution_id="ex1"))
    await stack.bus.publish(result(text="It may have gone. Check Sent.", execution_id="ex2", ok=False))
    await stack.bus.drain()
    assert toasts == [("Sent, sir.", "success"), ("It may have gone. Check Sent.", "error")]
    assert [n.text for n in notices] == ["Sent, sir.", "It may have gone. Check Sent."]

    await stack.bus.publish(result(text=f"Sent: {SECRET}", execution_id="ex3", private=True))
    await stack.bus.drain()
    assert toasts[-1] == (f"Sent: {SECRET}", "success") and len(notices) == 2  # shown once, listed nowhere
    assert not any(SECRET in r["text"] for r in stack.hud.notices.rows())

    await stack.bus.publish(result(text="Volume at 40, sir."))  # the assistant's reply carries this line
    await stack.bus.drain()
    assert len(toasts) == 3 and stack.hud.property("resultVisible") is False

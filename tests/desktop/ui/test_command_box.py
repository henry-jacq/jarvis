"""The command box, the streaming reply list and the Usage panel, in the real QML, offscreen."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtQuick import QQuickItem

from jarvis.desktop.assistant import (
    AskAccepted,
    AskFailed,
    AskRequested,
    NewConversation,
    UsageRequested,
    UsageSnapshot,
)
from jarvis.desktop.input import mock_source
from jarvis.kernel.events import (
    ApprovalRequested,
    AssistantReply,
    InputEvent,
    InputKind,
    InputSource,
    ServiceState,
    ServiceStatus,
    UsageRecorded,
)

CTRL = Qt.KeyboardModifier.ControlModifier.value
S = InputSource.MOCK


def press(item: QQuickItem, key: Qt.Key, text: str = "", modifiers=Qt.KeyboardModifier.NoModifier) -> None:  # noqa: ANN001
    QCoreApplication.sendEvent(item, QKeyEvent(QEvent.Type.KeyPress, key, modifiers, text))


def items(stack, name: str) -> list[QQuickItem]:  # noqa: ANN001
    """Items named `name`, delegates included (Repeater delegates aren't QObject children)."""
    found: list[QQuickItem] = []
    pending = [stack.window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            found.append(item)
        pending.extend(item.childItems())
    return found


def find(stack, name: str) -> QQuickItem:  # noqa: ANN001
    found = items(stack, name)
    assert len(found) == 1, (name, len(found))
    return found[0]


def engine_only(stack):  # noqa: ANN001, ANN201
    """The demo mock answers every ask; these tests play the engine themselves."""
    async def silent(_ask) -> None:  # noqa: ANN001
        return None

    stack.mock.reply = silent
    return stack


def asks(stack) -> list[AskRequested]:  # noqa: ANN001
    seen: list[AskRequested] = []
    stack.bus.subscribe(AskRequested, seen.append)
    return seen


def reply(reply_id: str, seq: int, text: str = "", done: bool = False, **final) -> AssistantReply:  # noqa: ANN003
    return AssistantReply(conversation_id="c1", reply_id=reply_id, seq=seq, delta=text, done=done, **final)


async def ask_and_accept(stack, pump, text: str = "status", reply_id: str = "r1") -> str:  # noqa: ANN001
    sent = asks(stack)
    assert stack.hud.submit(text)
    await stack.bus.drain()
    ask_id = sent[-1].ask_id
    await stack.bus.publish(AskAccepted(ask_id=ask_id, conversation_id="c1", reply_id=reply_id))
    await pump(0.02)
    return ask_id


# --- opening and closing ----------------------------------------------------------------


async def test_ctrl_space_opens_the_box(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    assert stack.hud.key(Qt.Key.Key_Space.value, CTRL, False)
    await stack.bus.drain()
    await pump(0.05)
    assert stack.hud.property("commandBoxOpen") is True
    assert stack.hud.property("expanded") is True
    assert stack.hud.property("listening") is False  # Ctrl+Space is not the plain-Space wake
    assert find(stack, "commandField").property("visible") is True
    assert stack.warnings == []


async def test_typing_opens_the_box_with_that_key(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    keys = find(stack, "keys")
    press(keys, Qt.Key.Key_H, "h")  # collapsed: typing does nothing
    assert stack.hud.property("commandBoxOpen") is False

    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))
    await pump(0.02)
    press(keys, Qt.Key.Key_H, "h")
    await pump(0.02)
    assert stack.hud.property("commandBoxOpen") is True
    assert stack.hud.property("commandSeed") == "h"
    assert find(stack, "commandInput").property("text") == "h"


async def test_shortcut_letters_keep_their_shortcuts(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    await stack.bus.publish(InputEvent(kind=InputKind.SELECT, source=S))
    before = stack.theme.theme_id
    press(find(stack, "keys"), Qt.Key.Key_T, "t")
    await stack.bus.drain()
    assert stack.theme.theme_id != before
    assert stack.hud.property("commandBoxOpen") is False


async def test_enter_sends_and_esc_closes(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    sent = asks(stack)
    stack.hud.openCommandBox("")
    await pump(0.02)
    field = find(stack, "commandInput")
    field.setProperty("text", "what's running")
    press(field, Qt.Key.Key_Return)
    await stack.bus.drain()
    assert [a.text for a in sent] == ["what's running"]
    assert field.property("text") == ""  # cleared for the next question
    assert stack.hud.property("commandBoxOpen") is True
    assert stack.hud.exchanges.rows()[0]["prompt"] == "what's running"

    press(field, Qt.Key.Key_Return)  # empty: nothing sent
    await stack.bus.drain()
    assert len(sent) == 1

    press(field, Qt.Key.Key_Escape)
    await pump(0.02)
    assert stack.hud.property("commandBoxOpen") is False
    assert stack.hud.property("expanded") is True  # Esc closes the box only


async def test_a_failed_send_gives_the_question_back(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    sent = asks(stack)
    stack.hud.openCommandBox("")
    stack.hud.submit("remind me at six")
    await stack.bus.drain()
    stack.hud.closeCommandBox()
    await stack.bus.publish(AskFailed(ask_id=sent[0].ask_id, detail="500: boom"))
    await pump(0.02)

    assert stack.hud.property("commandBoxOpen") is True
    assert find(stack, "commandInput").property("text") == "remind me at six"
    assert stack.hud.property("commandError") == "Not sent: 500: boom"
    assert find(stack, "commandStatus").property("text") == "Not sent: 500: boom"
    row = stack.hud.exchanges.rows()[0]
    assert row["done"] and row["error"] == "500: boom"
    assert stack.hud.property("replyActive") is False


async def test_offline_keeps_the_text_and_says_so(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    sent = asks(stack)
    await stack.bus.publish(ServiceStatus(state=ServiceState.OFFLINE, detail="refused"))
    stack.hud.openCommandBox("")
    await pump(0.02)
    assert find(stack, "commandStatus").property("text") == "Service offline"  # from the service-state chip
    assert stack.hud.submit("hello") is False
    await stack.bus.drain()
    assert sent == []
    assert stack.hud.property("commandError") == "Service offline"

    await stack.bus.publish(ServiceStatus(state=ServiceState.CONNECTED))
    assert stack.hud.submit("hello") is True


async def test_an_approval_closes_the_box(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack(live=True)
    stack.hud.openCommandBox("half a")
    await stack.bus.publish(ApprovalRequested(approval_id="ap1", execution_id="ex1", request_type="TOOL_EXECUTION",
                                              tool_name="send_note"))
    await pump(0.02)
    assert stack.hud.property("sheetVisible") is True
    assert stack.hud.property("commandBoxOpen") is False  # Enter must decide the sheet
    stack.hud.openCommandBox("")
    assert stack.hud.property("commandBoxOpen") is False


# --- streaming replies --------------------------------------------------------------------


async def test_reply_streams_into_the_list_with_a_cursor(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    spoken: list[str] = []
    stack.hud.speak = spoken.append  # the TTS hook
    stack.hud.openCommandBox("")
    await ask_and_accept(stack, pump)
    await stack.bus.publish(reply("r1", 0, "All"))
    await stack.bus.publish(reply("r1", 2, " nominal"))
    await stack.bus.publish(reply("r1", 1, " systems"))
    await stack.bus.publish(reply("r1", 1, " systems"))  # duplicate
    await pump(0.02)

    assert stack.hud.property("replyActive") is True
    text_item = find(stack, "replyText")
    assert text_item.property("text").startswith("All systems nominal")
    assert text_item.property("text") != "All systems nominal"  # the typing cursor (or its blink gap)

    await stack.bus.publish(reply("r1", 3, ", sir.", done=True, intent="system.status"))
    await pump(0.02)
    assert text_item.property("text") == "All systems nominal, sir."
    assert stack.hud.property("replyActive") is False
    assert stack.hud.property("lastReply") == "All systems nominal, sir."
    assert find(stack, "lastReply").property("text") == "All systems nominal, sir."
    assert spoken == ["All systems nominal, sir."]
    assert stack.warnings == []


async def test_a_reply_that_beats_the_rest_answer_is_kept(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    sent = asks(stack)
    stack.hud.submit("hi")
    await stack.bus.drain()
    await stack.bus.publish(reply("r9", 0, "Evening.", done=True))  # before AskAccepted
    assert stack.hud.exchanges.rows()[0]["text"] == ""
    await stack.bus.publish(AskAccepted(ask_id=sent[0].ask_id, conversation_id="c1", reply_id="r9"))
    assert stack.hud.exchanges.rows()[0]["text"] == "Evening."


async def test_replies_to_other_sessions_are_not_shown(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    await stack.bus.publish(reply("cli-reply", 0, "From the CLI", done=True))
    await stack.bus.publish(AskAccepted(ask_id="not-ours", conversation_id="c2", reply_id="cli-reply"))
    assert stack.hud.exchanges.rows() == []
    assert stack.hud.property("lastReply") == ""


async def test_fallback_tag_and_error_display(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    stack.hud.openCommandBox("")
    await ask_and_accept(stack, pump, reply_id="r1")
    await stack.bus.publish(reply("r1", 0, "Done.", done=True, fallback=True, outcome="Routine created."))
    await pump(0.05)
    tag = items(stack, "fallbackTag")[0]
    assert tag.property("visible") is True
    assert tag.property("tone") == "dim"  # the muted token, not an error colour
    assert stack.hud.exchanges.rows()[0]["outcome"] == "Routine created."
    assert items(stack, "replyError")[0].property("visible") is False

    await ask_and_accept(stack, pump, "again", reply_id="r2")
    await stack.bus.publish(reply("r2", 0, "I'm offline.", done=True, error="No provider reachable"))
    await pump(0.05)
    rows = stack.hud.exchanges.rows()
    assert rows[-1]["error"] == "No provider reachable"
    errors = [i for i in items(stack, "replyError") if i.property("visible")]
    assert [e.property("text") for e in errors] == ["No provider reachable"]
    assert errors[0].property("color").name().lower() == str(stack.theme.theme.color.danger).lower()


async def test_show_panel_reply_switches_the_panel(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    await ask_and_accept(stack, pump, "show my jobs")
    await stack.bus.publish(reply("r1", 0, "Jobs, sir.", done=True, intent="hud.show_panel", outcome="jobs"))
    await stack.bus.drain()
    assert stack.hud.property("panel") == "jobs"


async def test_show_panel_uses_the_engine_panel_field(make_stack, pump) -> None:  # noqa: ANN001
    """The engine sends the panel id in `panel` and a persona line in `outcome`."""
    from jarvis.kernel.events import AssistantReply

    stack = engine_only(make_stack())
    await ask_and_accept(stack, pump, "open usage")
    await stack.bus.publish(AssistantReply(conversation_id="c1", reply_id="r1", seq=0, delta="Usage panel, sir.",
                                           done=True, intent="hud.show_panel", outcome="Usage panel, sir.", panel="usage"))
    await stack.bus.drain()
    assert stack.hud.property("panel") == "usage"


async def test_new_conversation_clears_the_list(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    resets: list[NewConversation] = []
    stack.bus.subscribe(NewConversation, resets.append)
    await ask_and_accept(stack, pump)
    stack.hud.openCommandBox("")
    await pump(0.02)
    stack.hud.newConversation()
    await stack.bus.drain()
    assert stack.hud.exchanges.rows() == [] and len(resets) == 1
    assert stack.hud.property("exchangeCount") == 0


async def test_show_replies_setting_hides_the_list(make_stack, pump) -> None:  # noqa: ANN001
    stack = engine_only(make_stack())
    assert stack.hud.property("showReplies") is True
    await ask_and_accept(stack, pump)
    stack.hud.openCommandBox("")
    await pump(0.02)
    assert find(stack, "replyLog").property("visible") is True
    stack.hud.toggleReplies()
    await pump(0.02)
    assert find(stack, "replyLog").property("visible") is False
    assert stack.store.load().show_replies is False


# --- the Usage panel ----------------------------------------------------------------------


SUMMARY = {
    "today_inr": 4.2, "month_inr": 180.0, "today_calls": 6, "month_calls": 90,
    "by_provider": [
        {"provider": "gemini", "model": "gemini-2.5-flash", "calls": 80, "input_tokens": 5000, "output_tokens": 1200,
         "cost_inr": 180.0, "fallbacks": 0},
        {"provider": "ollama", "model": "llama3.2", "calls": 10, "input_tokens": 700, "output_tokens": 300,
         "cost_inr": 0.0, "fallbacks": 10},
    ],
    "cap_inr": 200.0, "cap_reached": False,
}


async def test_opening_usage_asks_for_a_summary(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    requests: list[UsageRequested] = []
    stack.bus.subscribe(UsageRequested, requests.append)
    stack.hud.showPanel("usage")
    await stack.bus.drain()
    assert len(requests) == 1
    stack.hud.showPanel("usage")  # already open: no second request
    await stack.bus.drain()
    assert len(requests) == 1
    assert find(stack, "usageEmpty").property("visible") is True


async def test_usage_panel_with_a_cap(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    stack.hud.showPanel("usage")
    await stack.bus.drain()  # the demo mock answers the panel's request first
    await stack.bus.publish(UsageSnapshot(summary=SUMMARY))
    await pump(0.02)
    assert find(stack, "usage_todayInr").property("value") == "₹4.20"
    assert find(stack, "usage_monthCalls").property("value") == "90"
    assert find(stack, "capLabel").property("text") == "Monthly cap: ₹180.00 of ₹200.00"
    assert find(stack, "capBar").property("visible") is True
    assert find(stack, "capWarning").property("visible") is False
    assert find(stack, "providerList").property("count") == 2

    await stack.bus.publish(UsageRecorded(provider="gemini", model="gemini-2.5-flash", cap_reached=True))
    await pump(0.02)
    assert find(stack, "capWarning").property("visible") is True
    assert stack.warnings == []


async def test_usage_panel_without_a_cap(make_stack, pump) -> None:  # noqa: ANN001
    stack = make_stack()
    stack.hud.showPanel("usage")
    await stack.bus.drain()  # the demo mock answers the panel's request first
    await stack.bus.publish(UsageSnapshot(summary={**SUMMARY, "cap_inr": None, "by_provider": []}))
    await pump(0.02)
    assert find(stack, "capLabel").property("text") == "No monthly cap"
    assert find(stack, "capBar").property("visible") is False
    assert find(stack, "usageEmpty").property("text") == "No calls yet."


# --- --demo ---------------------------------------------------------------------------------


async def test_demo_streams_a_labelled_reply(make_stack, pump, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(mock_source, "DEMO_WORD_SECONDS", 0.0)
    stack = make_stack()
    seen: list[AssistantReply] = []
    stack.bus.subscribe(AssistantReply, seen.append)
    stack.hud.openCommandBox("")
    stack.hud.submit("how are you")
    for _ in range(50):
        await pump(0.02)
        if stack.hud.exchanges.rows()[0]["done"]:
            break
    row = stack.hud.exchanges.rows()[0]
    assert row["text"] == mock_source.DEMO_REPLY and row["text"].startswith("Demo reply:")
    assert len(seen) > 3 and seen[-1].done  # streamed word by word
    await stack.mock.stop()


async def test_demo_can_open_a_panel_and_shows_usage(make_stack, pump, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(mock_source, "DEMO_WORD_SECONDS", 0.0)
    stack = make_stack()
    stack.hud.submit("open usage")
    for _ in range(50):
        await pump(0.02)
        if stack.hud.property("panel") == "usage":
            break
    await pump(0.05)
    assert stack.hud.property("panel") == "usage"
    assert stack.hud.property("usage")["monthCalls"] == 1
    assert find(stack, "providerList").property("count") == 1
    await stack.mock.stop()

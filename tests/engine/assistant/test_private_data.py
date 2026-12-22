"""A private outcome is for the screen and the local voice: it never comes back in a prompt."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from jarvis.engine.assistant import service
from jarvis.engine.connectors import registry, runtime
from jarvis.engine.connectors.base import ActionResult, Say
from jarvis.engine.connectors.media.player import Track
from jarvis.engine.connectors.mock import MockConnector
from jarvis.engine.memory.sharing import memories_may_be_sent
from jarvis.engine.models.conversations import Message
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.engine.schemas.setting import AppSettingCreate
from jarvis.kernel.events import ApprovalRequested, AssistantReply, ConnectorResult, ResultItem
from tests.engine.assistant import scripted

MARKER = "ZEBRA-7731"


class Letters(MockConnector):
    """The mock connector, reachable from the assistant through two stand-in intents."""

    manifest = replace(MockConnector.manifest, id="letters", actions=tuple(
        replace(action, intent={"list": "connector.request", "send": "system.status"}.get(action.id), guide="g")
        for action in MockConnector.manifest.actions))

    def search(self, action, args):
        return ActionResult(Say("task_done", {"result": MARKER}), items=[ResultItem(title=MARKER, detail=MARKER)])


@pytest.fixture
def letters(monkeypatch):
    monkeypatch.setattr(MockConnector, "done", [])
    with registry.registered(Letters):
        yield Letters


def say(jarvis, bus, text: str, conversation_id: str | None = None):
    accepted = service.accept_utterance(jarvis, text, conversation_id, background=False)
    finals = [e for e in bus.events if isinstance(e, AssistantReply) and e.done and e.reply_id == accepted.reply_id]
    return accepted.conversation_id, finals[0]


@pytest.mark.parametrize("reply", ["One moment, sir.", ""])
def test_a_private_outcome_is_shown_but_never_sent_to_a_model(jarvis, bus, letters, reply) -> None:
    scripted.SCRIPTS["primary"] = [{"intent": "connector.request", "reply": reply}, {"intent": "chat", "reply": "Yes."}]
    conversation, final = say(jarvis, bus, "What's in my letters?")
    assert final.private and MARKER in final.outcome
    assert any(isinstance(e, ConnectorResult) and e.items[0].detail == MARKER for e in bus.events)

    say(jarvis, bus, "And now?", conversation)
    assert len(scripted.PROMPTS) == 2 and "What's in my letters?" in scripted.PROMPTS[1]
    assert MARKER not in "".join(scripted.PROMPTS)
    stored = [(m.content, m.metadata_info) for m in jarvis.db.query(Message).all()]
    assert MARKER not in str(stored)


def test_a_send_only_asks_on_the_sheet(jarvis, bus, letters) -> None:
    scripted.SCRIPTS["primary"] = {"intent": "system.status", "reply": "",
                                   "entities": {"to": "Priya", "body": "Late.", "mood": "sorry"}}
    _, final = say(jarvis, bus, "Write to Priya that I'm late")
    [asked] = [e for e in bus.events if isinstance(e, ApprovalRequested)]
    assert asked.fields[0].value == "priya@example.com" and asked.body == "Late."
    assert "go-ahead" in final.outcome and MockConnector.done == []


def test_saved_memories_stay_home_when_the_switch_is_off(jarvis, bus) -> None:
    jarvis.propose_memory(MemoryCandidateCreate(scope="global", key="door_code", content=MARKER))
    say(jarvis, bus, "Hello")
    assert MARKER in scripted.PROMPTS[-1]
    jarvis.set_setting(AppSettingCreate(key="assistant.send_memories", value="false", data_type="boolean"))
    say(jarvis, bus, "Hello again")
    assert MARKER not in scripted.PROMPTS[-1]


@pytest.mark.parametrize(("value", "sent"), [("TRUE", True), (" yes ", True), ("1", True), ("off", False),
                                             ("FALSE", False), ("No", False), ("", False)])
def test_only_a_clear_yes_lets_memories_out(jarvis, value, sent) -> None:
    jarvis.set_setting(AppSettingCreate(key="assistant.send_memories", value=value))  # saved by hand, as a string
    assert memories_may_be_sent(jarvis.db) is sent


def test_the_switch_covers_agents_on_cloud_models(jarvis, bus) -> None:
    from jarvis.engine.agents.agent_service import AgentService
    from jarvis.engine.agents.context_builder import ContextBuilder

    ids = scripted.seed(jarvis)
    jarvis.propose_memory(MemoryCandidateCreate(scope="global", key="door_code", content=MARKER))
    jarvis.set_setting(AppSettingCreate(key="assistant.send_memories", value="false", data_type="boolean"))
    agent = jarvis.get_agent(ids["agent_id"])
    version = AgentService(jarvis.db).get_active_version(agent)
    builder = ContextBuilder(jarvis.db)
    assert MARKER in builder.build_context("t", agent, version).composed_prompt  # the offline mock provider
    version.model_provider = "primary"
    assert MARKER not in builder.build_context("t", agent, version).composed_prompt


def test_what_is_playing_is_said_but_never_stored_or_sent(jarvis, bus, monkeypatch) -> None:
    player = SimpleNamespace(now_playing=lambda: Track(MARKER, "", "Spotify", playing=True))
    monkeypatch.setattr(runtime, "current", replace(runtime.current, media_player=player))
    scripted.SCRIPTS["primary"] = [{"intent": "media.now_playing", "reply": ""}, {"intent": "chat", "reply": "Yes."}]
    conversation, final = say(jarvis, bus, "What song is this?")
    assert final.private and MARKER in final.outcome

    say(jarvis, bus, "And now?", conversation)
    assert len(scripted.PROMPTS) == 2 and MARKER not in "".join(scripted.PROMPTS)
    assert MARKER not in str([(m.content, m.metadata_info) for m in jarvis.db.query(Message).all()])

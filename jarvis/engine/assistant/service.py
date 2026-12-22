"""One assistant turn, end to end: store the utterance, understand it, act, stream, store the reply.

`accept_utterance` (behind `Jarvis.assistant_utterance`) stores the user's message and
returns at once with the ids; `run_turn` then runs on a background thread with its own
database session and publishes the reply as `AssistantReply` events on the engine bus:

- one event per text delta (`seq` 0, 1, 2, ...), joined in order they give the reply;
- one final event with `done=True`, the intent, the one-line `outcome`, `fallback`,
  `error` and, for `hud.show_panel`, `panel`.

A final event is always published, whatever fails.
"""

from __future__ import annotations

import itertools
import logging
import threading
import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from jarvis.engine.assistant.agent import HISTORY_TURNS, AssistantAgent, Understanding, build_history, build_system_prompt
from jarvis.engine.assistant.persona import get_persona
from jarvis.engine.assistant.router import RouteResult, Router
from jarvis.engine.assistant.usage import cap_reached, record_usage
from jarvis.engine.memory.sharing import memories_may_be_sent
from jarvis.engine.schemas.assistant import UtteranceAccepted, UtteranceRequest
from jarvis.engine.schemas.conversation import ConversationCreate, MessageCreate
from jarvis.kernel.bus import EventBus
from jarvis.kernel.config import settings
from jarvis.kernel.events import AssistantReply

logger = logging.getLogger(__name__)

TITLE_CHARS = 60
ERROR_CHARS = 500

_turns: dict[str, threading.Thread] = {}
_turns_lock = threading.Lock()
#: The agent used for turns; tests swap it (e.g. one built on test providers).
_agent_factory: Callable[[], AssistantAgent] = AssistantAgent


def set_agent_factory(factory: Callable[[], AssistantAgent] | None) -> None:
    global _agent_factory
    _agent_factory = factory or AssistantAgent


def accept_utterance(jarvis, text: str, conversation_id: str | None = None, source: str = "typed",
                     *, background: bool = True) -> UtteranceAccepted:
    """Store the utterance and start the turn; returns the conversation and reply ids at once."""
    request = UtteranceRequest(text=text, conversation_id=conversation_id, source=source)
    if request.conversation_id:
        conversation = jarvis.get_conversation(request.conversation_id)
    else:
        title = " ".join(request.text.split())[:TITLE_CHARS]
        conversation = jarvis.create_conversation(
            ConversationCreate(title=title, metadata_info={"assistant": True, "source": request.source}))
    jarvis.add_message(conversation.id, MessageCreate(role="user", content=request.text,
                                                      metadata_info={"source": request.source}))
    accepted = UtteranceAccepted(conversation_id=conversation.id, reply_id=str(uuid.uuid4()))
    factory = sessionmaker(bind=jarvis.db.get_bind(), autoflush=False)
    args = (factory, jarvis.bus, accepted.conversation_id, accepted.reply_id, request.text)
    if not background:
        run_turn(*args)
        return accepted
    thread = threading.Thread(target=_run_tracked, args=args, daemon=True, name=f"assistant-{accepted.reply_id[:8]}")
    with _turns_lock:
        _turns[accepted.reply_id] = thread
    thread.start()
    return accepted


def _run_tracked(*args) -> None:
    try:
        run_turn(*args)
    finally:
        with _turns_lock:
            _turns.pop(args[3], None)


def wait_for_turn(reply_id: str, timeout: float = 30.0) -> bool:
    """Block until the turn for `reply_id` has finished (True), or the timeout passes (False)."""
    with _turns_lock:
        thread = _turns.get(reply_id)
    if thread is None:
        return True
    thread.join(timeout)
    return not thread.is_alive()


def run_turn(session_factory: Callable[[], Session], bus: EventBus, conversation_id: str, reply_id: str,
             text: str, agent: AssistantAgent | None = None) -> AssistantReply:
    """Understand, act and answer one utterance; returns the final event (also published)."""
    from jarvis.engine.facade import Jarvis

    seq = itertools.count()
    shown: list[str] = []

    def emit(**fields) -> AssistantReply:
        event = AssistantReply(conversation_id=conversation_id, reply_id=reply_id, seq=next(seq), **fields)
        bus.emit_threadsafe(event)
        return event

    def delta(piece: str) -> None:
        if piece:
            shown.append(piece)
            emit(delta=piece)

    db = session_factory()
    final: AssistantReply | None = None
    try:
        jarvis = Jarvis(db, bus)
        persona = get_persona()
        turns = [(m.role, m.content) for m in jarvis.conversation_messages(conversation_id, limit=1000)]
        history = build_history(turns[:-1][-HISTORY_TURNS:])  # the last turn is this utterance
        memory = {}
        if memories_may_be_sent(db):
            memory = jarvis.memory_context(scopes=("global",), min_importance=settings.MEMORY_MIN_IMPORTANCE)
        capped = cap_reached(db)
        understanding = (agent or _agent_factory()).understand(
            text, system_prompt=build_system_prompt(persona, memory), history=history,
            on_delta=delta, cap_reached=capped)

        if understanding.error:
            logger.warning("Assistant offline: %s", understanding.error)
            line = persona.line("offline")
            delta((" " if shown else "") + line)
            final = emit(done=True, intent=understanding.intent.intent, outcome="",
                         error=understanding.error[:ERROR_CHARS])
            _store(jarvis, conversation_id, reply_id, "".join(shown), understanding, RouteResult(), final)
            return final

        route = Router(jarvis, persona).route(understanding.intent, conversation_id)
        outcome = route.outcome
        if understanding.cap_reached:
            outcome = " ".join(part for part in (persona.line("cap_reached"), outcome) if part)
        record_usage(
            db,
            provider=understanding.provider,
            model=understanding.model,
            input_tokens=understanding.input_tokens,
            output_tokens=understanding.output_tokens,
            latency_ms=understanding.latency_ms,
            fallback=understanding.fallback,
            fallback_reason=understanding.fallback_reason,
            cap_reached=understanding.cap_reached,
            purpose="assistant",
            conversation_id=conversation_id,
        )
        final = emit(done=True, intent=understanding.intent.intent, outcome=outcome,
                     fallback=understanding.fallback, panel=route.panel, private=route.private,
                     error=route.error[:ERROR_CHARS] if route.error else None)
        _store(jarvis, conversation_id, reply_id, "".join(shown), understanding, route, final)
        return final
    except Exception as exc:  # noqa: BLE001 - the client must always get a final event
        logger.exception("Assistant turn %s failed", reply_id)
        db.rollback()
        if final is None:
            try:
                line = get_persona().line("failed", reason=type(exc).__name__)
            except Exception:  # noqa: BLE001
                line = ""
            delta((" " if shown else "") + line)
            final = emit(done=True, intent="unknown", error=(str(exc) or type(exc).__name__)[:ERROR_CHARS])
        return final
    finally:
        db.close()


def _store(jarvis, conversation_id: str, reply_id: str, text: str, understanding: Understanding,
           route: RouteResult, final: AssistantReply) -> None:
    """Keep the assistant's turn in the conversation (text as shown, details in metadata).

    The conversation is sent to the model with the next question, so a private outcome is left out.
    """
    outcome = "" if final.private else final.outcome or ""
    jarvis.add_message(conversation_id, MessageCreate(
        role="assistant",
        content=text or outcome,
        metadata_info={
            "reply_id": reply_id,
            "intent": understanding.intent.intent,
            "entities": understanding.intent.entities,
            "confidence": understanding.intent.confidence,
            "outcome": outcome,
            "private": final.private,
            "panel": final.panel,
            "action": route.action,
            "provider": understanding.provider,
            "model": understanding.model,
            "fallback": understanding.fallback,
            "error": final.error,
        },
    ))

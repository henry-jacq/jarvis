"""The assistant's understanding step: utterance in, validated `Intent` out, reply streamed.

A Pydantic AI `Agent` with `output_type=Intent` runs on models built by the existing
provider registry (no second provider stack): the primary (`ASSISTANT_PROVIDER`, Gemini by
default) behind a `FallbackModel` with the fallback (`ASSISTANT_FALLBACK_PROVIDER`, Ollama).

- **Streaming:** `run_stream` + `stream_output` yield partial `Intent`s as the model writes
  its output; each growth of `reply` becomes a delta (only once `intent` is valid).
- **Validation:** Pydantic AI can't retry inside `run_stream`, so a failed validation is
  retried once with a plain `run`, and a second failure becomes `unknown`.
- **Fallback:** the primary failing (error, timeout, missing key) or the monthly cap sends
  the turn to the fallback with `fallback=True`; with neither answering, `error` is set
  and the caller answers with the persona's offline line. Nothing raises.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from pydantic_ai import Agent
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.models.fallback import FallbackModel

from jarvis.engine.assistant.intents import HUD_PANELS, INTENT_GUIDE, INTENTS, Intent
from jarvis.engine.assistant.persona import Persona
from jarvis.engine.assistant.usage import IST
from jarvis.engine.llm import LLMProviderError, LLMRequest, get_provider
from jarvis.engine.llm.base import run_sync
from jarvis.kernel.config import settings

logger = logging.getLogger(__name__)

#: Used when the primary provider is Gemini and no model is configured anywhere.
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
HISTORY_TURNS = 6
MEMORY_ITEMS = 20

DeltaSink = Callable[[str], None]


@dataclass
class Understanding:
    """What one turn produced, and who produced it."""

    intent: Intent
    #: The reply text exactly as sent in deltas (join of every delta).
    text: str = ""
    provider: str = ""
    model: str = ""
    fallback: bool = False
    fallback_reason: str | None = None
    cap_reached: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    #: Set when no model answered (the caller replies with the offline line).
    error: str | None = None
    attempts: list[str] = field(default_factory=list)


# ── prompt ──────────────────────────────────────────────────────────────────

def build_system_prompt(persona: Persona, memory: dict[str, list[dict[str, Any]]] | None = None,
                        now: datetime | None = None) -> str:
    local = (now or datetime.now(timezone.utc)).astimezone(IST)
    lines = [*persona.style_rules(), ""]
    lines.append(f"Current date and time: {local:%A %d %B %Y, %H:%M} IST (Asia/Kolkata).")
    items = [item for scope in ("global", "project", "agent") for item in (memory or {}).get(scope, [])]
    items.sort(key=lambda item: -float(item.get("importance") or 0))
    if items:
        lines.append("What you remember about the user:")
        lines.extend(f"- {item.get('key')}: {item.get('content')}" for item in items[:MEMORY_ITEMS])
    lines += [
        "",
        "Classify the user's latest message as exactly one intent and fill its entities:",
        *(f"- {name}: {guide}" for name, guide in INTENT_GUIDE.items()),
        "The engine carries out the intent and reports its outcome separately, so for actions keep "
        "`reply` to a short acknowledgement and never claim an action already succeeded.",
        "Times are in IST unless the user says otherwise.",
    ]
    return "\n".join(lines)


def build_history(turns: Sequence[tuple[str, str]]) -> list[ModelMessage]:
    """The last few (role, text) turns as Pydantic AI messages."""
    history: list[ModelMessage] = []
    for role, text in list(turns)[-HISTORY_TURNS:]:
        if not text:
            continue
        if role == "assistant":
            history.append(ModelResponse(parts=[TextPart(text)]))
        else:
            history.append(ModelRequest(parts=[UserPromptPart(text)]))
    return history


# ── models from the registry ────────────────────────────────────────────────

def _model_name(provider_name: str, configured: str | None) -> str | None:
    provider = get_provider(provider_name)
    name = configured or provider.config.default_model
    if not name and provider.type_name == "gemini":
        name = DEFAULT_GEMINI_MODEL
    return name


async def _build(provider_name: str, model_name: str | None, stack: AsyncExitStack) -> Model:
    """A Pydantic AI model for a registry provider instance; raises LLMProviderError."""
    provider = get_provider(provider_name)
    request = LLMRequest(prompt="", model=_model_name(provider_name, model_name))
    try:
        return provider.build_model(request, await stack.enter_async_context(provider.http_client()))
    except NotImplementedError as exc:
        raise LLMProviderError(f"Provider '{provider_name}' can't build a Pydantic AI model.",
                               provider=provider_name) from exc


def _extension(shown: str, reply: str, final: bool) -> str:
    """What to send so the joined deltas read `reply`: its new suffix, or (finally) a fresh sentence."""
    if reply.startswith(shown):
        return reply[len(shown):]
    if final and reply:
        return (" " if shown and not shown.endswith(" ") else "") + reply
    return ""


class AssistantAgent:
    """Understands one utterance at a time. Safe to share between threads (no state per turn)."""

    def __init__(self, provider: str | None = None, model: str | None = None,
                 fallback: str | None = None) -> None:
        self.provider = provider or settings.ASSISTANT_PROVIDER
        self.model = model if model is not None else settings.ASSISTANT_MODEL
        self.fallback = settings.ASSISTANT_FALLBACK_PROVIDER if fallback is None else fallback
        if self.fallback and self.fallback.lower() == self.provider.lower():
            self.fallback = ""

    def understand(
        self,
        text: str,
        *,
        system_prompt: str,
        history: Sequence[ModelMessage] = (),
        on_delta: DeltaSink | None = None,
        cap_reached: bool = False,
    ) -> Understanding:
        """Run one turn (blocking; call it from a worker thread)."""
        started = time.perf_counter()
        try:
            result = run_sync(self._understand(text, system_prompt, list(history), on_delta or (lambda _d: None),
                                               cap_reached))
        except Exception as exc:  # noqa: BLE001 - never let a turn crash the engine
            logger.exception("Assistant turn failed")
            result = Understanding(intent=Intent(intent="unknown", confidence=0.0), error=str(exc) or type(exc).__name__)
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        return result

    async def _understand(self, text: str, system_prompt: str, history: list[ModelMessage],
                          on_delta: DeltaSink, cap_reached: bool) -> Understanding:
        async with AsyncExitStack() as stack:
            primary: Model | None = None
            reasons: list[str] = []
            if cap_reached:
                reasons.append(f"monthly cap reached for {self.provider}")
            else:
                try:
                    primary = await _build(self.provider, self.model, stack)
                except LLMProviderError as exc:
                    reasons.append(str(exc))
            backup: Model | None = None
            if self.fallback:
                try:
                    backup = await _build(self.fallback, None, stack)
                except LLMProviderError as exc:
                    reasons.append(str(exc))

            failures: list[BaseException] = []
            if primary is not None and backup is not None:
                model: Model = FallbackModel(primary, backup, fallback_on=lambda exc: failures.append(exc) or True)
            elif primary is not None or backup is not None:
                model = primary or backup  # type: ignore[assignment]
            else:
                return Understanding(intent=Intent(intent="unknown", confidence=0.0), cap_reached=cap_reached,
                                     error="; ".join(reasons) or "no assistant model is configured")

            outcome = await self._run(model, text, system_prompt, history, on_delta)
            outcome.cap_reached = cap_reached
            used_backup = primary is None or bool(failures)
            if used_backup and outcome.error is None:
                reasons += [str(get_provider(self.provider).error(exc)) for exc in failures]
                outcome.fallback = True
                outcome.fallback_reason = "; ".join(reasons) or None
                outcome.provider = self.fallback
            elif outcome.error is None:
                outcome.provider = self.provider
            elif reasons or failures:
                outcome.error = "; ".join([*reasons, *(str(exc) for exc in failures), outcome.error])
            return outcome

    async def _run(self, model: Model, text: str, system_prompt: str, history: list[ModelMessage],
                   on_delta: DeltaSink) -> Understanding:
        agent: Agent[None, Intent] = Agent(model, output_type=Intent, system_prompt=system_prompt,
                                           retries={"output": 0})
        shown = ""

        def show(reply: str, final: bool) -> None:
            nonlocal shown
            delta = _extension(shown, reply, final)
            if delta:
                shown += delta
                on_delta(delta)

        attempts: list[str] = []
        input_tokens = output_tokens = 0
        try:
            async with agent.run_stream(text, message_history=history) as result:
                async for partial in result.stream_output(debounce_by=None):
                    if getattr(partial, "intent", None) in INTENTS:
                        show(partial.reply or "", final=False)
                intent = await result.get_output()
                usage, model_name = result.usage, result.response.model_name
            attempts.append("stream")
            input_tokens, output_tokens = usage.input_tokens or 0, usage.output_tokens or 0
        except UnexpectedModelBehavior as exc:
            # The output failed validation: retry once without streaming, then give up as unknown.
            attempts.append(f"stream invalid: {exc}")
            try:
                retry = await agent.run(text, message_history=history)
                intent, model_name = retry.output, retry.response.model_name
                input_tokens, output_tokens = retry.usage.input_tokens or 0, retry.usage.output_tokens or 0
                attempts.append("retry")
            except UnexpectedModelBehavior as again:
                attempts.append(f"retry invalid: {again}")
                intent, model_name = Intent(intent="unknown", confidence=0.0), getattr(model, "model_name", "")
        except Exception as exc:  # noqa: BLE001 - every model failed (FallbackModel raises when all do)
            return Understanding(intent=Intent(intent="unknown", confidence=0.0), text=shown,
                                 error=f"{type(exc).__name__}: {exc}", attempts=attempts)
        show(intent.reply or "", final=True)
        intent = fill_from_utterance(intent, text)
        return Understanding(intent=intent, text=shown, model=model_name or "", input_tokens=input_tokens,
                             output_tokens=output_tokens, attempts=attempts)



def fill_from_utterance(intent: Intent, text: str) -> Intent:
    """Fill an entity the model left out when the user's own words settle it (a panel request naming no panel)."""
    if intent.intent == "hud.show_panel" and not intent.entities.get("panel"):
        words = {w.strip(".,:;!?'\"").lower() for w in text.split()}
        panel = next((p for p in HUD_PANELS if p in words), None)
        if panel is not None:
            return intent.model_copy(update={"entities": {**intent.entities, "panel": panel}})
    return intent


__all__ = ["fill_from_utterance", "AssistantAgent", "Understanding", "build_history", "build_system_prompt", "DEFAULT_GEMINI_MODEL"]

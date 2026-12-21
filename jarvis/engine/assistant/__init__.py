"""The engine's assistant (Phase 3): understands an utterance, acts through the facade and
answers in the persona's voice, streaming the reply as AssistantReply events.

- `persona`: the persona file loader (form of address, style, one-line templates).
- `intents`: the `Intent` the model returns, and per-intent entities.
- `agent`: the Pydantic AI agent on the provider registry (primary, fallback, streaming).
- `router`: intent to facade calls and a one-line outcome.
- `usage`: LLM usage, cost in rupees, the monthly cap and the summary.
- `service`: one turn end to end (conversation, events, usage).

Surfaces reach it only through `Jarvis.assistant_utterance` and `Jarvis.assistant_usage`.
"""

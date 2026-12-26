# Ollama: the assistant works on a local model

**Date:** 2026-12-26

The assistant now works with Ollama as its main model or as Gemini's fallback. Before this, every turn on Ollama ended as "I didn't quite catch that", and one looping reply could block Ollama for every later request. Both causes are fixed in `jarvis/engine/llm/providers/ollama.py`. They were found while trying llama3.2 (3B) on the dev laptop's RTX 3050.

## What changed

- **Structured output follows a JSON schema.** Ollama now receives the assistant's `Intent` schema as `response_format` and enforces it while generating. Before, Pydantic AI asked for an output tool call. llama3.2 picked the right intent but wrote its own `{"name": ..., "parameters": ...}` JSON, which failed validation every time. Pydantic AI chooses the output mode per model, so this holds when Ollama is the fallback behind Gemini too. Gemini and the other providers are unchanged.
- **Every Ollama request is capped at 1,024 output tokens** unless it sets its own `max_tokens`. Ollama has no limit of its own. A model that starts looping keeps generating, shifting its context to carry on. It doesn't stop when the caller hangs up, and its single slot stays busy until the server is stopped. A correct intent takes 50 to 150 tokens. On the RTX 3050, a looping one now ends after about 17 seconds, or about 35 when the CPU is busy, and then the assistant's usual retry takes over.

## Results with llama3.2

- **Intent suite** (`tests/engine/assistant/utterances.toml`, 49 phrases): 35, 32 and 39 correct over three runs, with a median of about a second per phrase. Most misses are entities and near intents: send versus reply, "the second email" read as the first, "skip" read as "stop". Replies also tend to claim an action is done, against the persona's rules.
- **Fallback:** with Gemini pointed at an address that refuses connections, three phrases were answered by Ollama, tagged as the fallback, with no error shown.
- **First load:** loading the model into the GPU the first time took about 40 seconds, longer than the 60-second request limit allows once the prompt is added. Later loads took about 4 seconds.

## Trying Ollama instead of Gemini

Install Ollama, run `ollama pull llama3.2`, and add these lines to `jarvis.toml` in `JARVIS_HOME`:

```toml
ASSISTANT_PROVIDER = "ollama"
ASSISTANT_MODEL = "llama3.2"
```

Restart the service to apply it. Remove the lines to go back to Gemini.

## Tests

Four new tests in `tests/engine/test_llm_providers.py` cover the schema on Ollama alone and as a fallback, a reply in the wrong shape, and the cap with and without a request's own limit.

## Not covered

- Gemini is still the default. The Phase 3 fallback check with the owner's real Gemini key, on Windows, is still open.
- `LLM_TIMEOUT_SECONDS` limits the wait between pieces of a streamed reply, not the whole reply. The cap bounds Ollama; other providers rely on their own server limits.

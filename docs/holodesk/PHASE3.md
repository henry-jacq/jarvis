# Phase 3 plan: voice and the LLM core

Status: **approved by the owner on 2026-12-21.** Owner answers: Jarvis says **"sir"**; replies are **shown and spoken** by default (spoken only while voice is on). Monthly Gemini cap: **Rs 1,000** (default, adjustable). Still open: whether the mic works (voice steps wait for it). It refines Phase 3 of `PLAN.md` for the unified architecture in `docs/ARCHITECTURE.md`. Phase 2's webcam steps are deferred until the webcam works; they don't block this phase.

## Goal and exit criteria (from PLAN.md)

You can talk to Jarvis, or type to it. It understands what you want, answers in its own voice and persona, and acts through the engine with the same confirmation rules as everything else. Exit criteria:
- **Intents:** 20 scripted utterances produce the right intent.
- **Fallback:** killing the primary provider (Gemini) switches to the fallback (Ollama) with no visible error.

Added for this phase:
- **Typed input:** everything works from typed text, so the mic is never required; this matters while the hardware isn't ready.
- **Local voice:** with voice on, audio never leaves the laptop.

## How it fits the architecture

```text
desktop (jarvis/desktop/voice/)                engine (jarvis/engine/assistant/)
 mic -> wake word -> VAD -> speech-to-text --+
 typed command box (Ctrl+Space) -------------+--> POST /api/v1/assistant/utterances
                                                   -> intent agent (Pydantic AI, Gemini -> Ollama)
                                                   -> router: answer, or act through the facade
 HUD reply line, waveform, TTS  <------------------ AssistantReply events on /api/v1/events
```

- **Voice is a desktop input, like gestures.** It produces text and plays speech. It runs only when turned on, and never touches the LLM.
- **Understanding and acting live in the engine** (`jarvis/engine/assistant/`), so MCP, the CLI (`jarvis ask "..."`) and the HUD share the same assistant.

## The LLM core (engine)

**Intent schema.** A Pydantic `Intent` with `intent`, `entities`, `confidence` and `reply`. The `intent` field is one of:

| Intent | What it does |
|---|---|
| `chat` | Answer a question |
| `hud.show_panel` | Open a HUD panel |
| `job.list`, `job.status`, `job.cancel` | Report on or cancel jobs |
| `task.run` | Run an agent on a task, immediately or as a background job |
| `routine.create` | Create a schedule, for example "every weekday at 9" |
| `memory.remember`, `memory.forget` | Save or remove a memory |
| `approval.list` | List pending approvals |
| `system.status` | Report system status |
| `connector.*` | Phase 4 territory: Jarvis replies that the connector isn't set up yet |
| `unknown` | Not understood |

**Agent.** A Pydantic AI agent returns validated `Intent` structured output.
- The model comes through the existing provider registry: **Gemini primary, Ollama fallback** via `FallbackModel`, and the mock provider for tests.
- The prompt is built from the persona file plus relevant memory.
- On a validation failure it retries once, then falls back to `unknown`.

**Router.** It maps each intent to facade calls only.
- Anything with an effect other than `none` goes through the existing approval and ConfirmToken flow, so the confirmation sheet appears. The router never acts on model confidence alone.
- `cancel` and `forget` count as undoable here, but still confirm in one line.

**Persona.** `jarvis/config/persona/jarvis.toml` holds:
- the form of address;
- the style rules: crisp, dry, concise, confirms before acting, reports outcomes in one line;
- one-line templates for confirmations and failures;
- the speaking defaults.

Nothing is hard-coded, and the file is hot-reloaded.

**Streaming.**
- The reply streams as `AssistantReply` delta events on the bus and `/api/v1/events`, so the HUD shows text as it arrives.
- Text-to-speech starts at the first sentence boundary.

**Conversation.** Each HUD session is a `Conversation` row with messages, already in the engine. Short-term context is the last few turns.

**Usage and cost.**
- Every assistant and agent call records the provider, model, input and output tokens, latency and any fallback.
- A price table (`jarvis.toml`, editable, in rupees per million tokens) turns tokens into cost.
- A HUD **Usage panel** shows today, this month and per provider.
- **Optional monthly cap:** above it, Gemini calls fall back to Ollama, and Jarvis says so in one line.

**Fallback.**
- Gemini errors, timeouts and the spend cap all switch to Ollama inside the same reply. The HUD shows a small "fallback" tag, not an error.
- With neither provider available, Jarvis answers in one line that it's offline.

## Voice (desktop, fully offline, English)

| Part | Choice | Notes |
|---|---|---|
| Mic capture | `sounddevice` (already installed with mediapipe) | 16 kHz mono; reuses the existing MIC LIVE indicator and the `M` kill switch |
| Wake word | openWakeWord 0.6 with its pre-trained **"hey jarvis"** model | ONNX on CPU, low power; it emits the same `WAKE` InputEvent as the palm and the keyboard |
| End of speech | Silero VAD as an **ONNX model through onnxruntime** | The `silero-vad` package would pull in PyTorch, so it isn't used |
| Speech-to-text | faster-whisper 1.2, `small.en` int8 on CPU (about 300 to 600 ms); optional CUDA on the RTX 3050 | Short utterances only; the transcript becomes an utterance event |
| Text-to-speech | Piper 1.9, a British English male voice (e.g. `en_GB-alan-medium`) | Fast on CPU and small (about 60 MB); Kokoro is an optional higher-quality voice later |

- **Models:** all are fetched only by an explicit `jarvis desktop --get-voice-models`, from pinned URLs with SHA-256 checks, into `JARVIS_HOME/models/`. This is the gesture-model pattern again: no silent downloads.
- **Off by default:** `--voice` or `V` turns voice on, and the choice persists. Wake-word listening shows a subtle indicator; active recording shows MIC LIVE.
- **Barge-in:** speaking or pressing Esc stops text-to-speech.
- **Runs in a separate process,** like gesture capture, so audio processing never blocks the GUI thread.

## The HUD

- **Command box:** `Ctrl+Space`, or the wake word followed by speech, opens it. You type, Jarvis answers.
- **Reply line:** shows streamed text; the waveform follows Jarvis's speech.
- **Usage panel:** a new panel, styled with theme tokens only.
- **Notices:** the persona speaks outcomes in one line; Notices are already in place.

## Tests (no mic, no network, no real keyring)

- **Intent suite:** 20 scripted utterances, the exit criterion. They run in two modes:
  - against the mock model, which proves the plumbing;
  - optionally against the real configured model (`pytest -m live_llm`, skipped by default), which proves the understanding. The owner runs it once with Gemini to sign the exit off.
- **Fallback:** a FunctionModel that fails gets replaced by the fallback with no error shown, the cap fallback is checked, and offline gives a one-line reply.
- **Router:** every intent maps to the right facade call, effects go through approvals, and `connector.*` gives the "not set up" reply.
- **Persona:** the file loads and validates, hot reload works, and no persona text appears in code (a test greps for it).
- **Voice pipeline,** with recorded or generated audio:
  - a text-to-speech then speech-to-text round trip;
  - the wake word fed from a WAV file;
  - VAD endpointing on synthetic silence and speech.

  These run only when the models are present and are skipped otherwise. A fake audio process covers the rest.
- **HUD:** the command box, streaming into the reply line and the Usage panel, driven offscreen.

## Steps (one commit each, tests green)

1. Assistant core in the engine: the Intent schema, persona file, agent, router, conversation, usage recording, the REST route and `jarvis ask`. Text only.
2. Streaming replies over events; HUD command box, reply line, Usage panel, spend cap.
3. Voice: the audio process, wake word, VAD, speech-to-text, the model setup command, `--voice`/`V`.
4. Text-to-speech with Piper, barge-in, waveform from speech.
5. Exit run: the 20-utterance suite live on Gemini, and the fallback test with Gemini made unreachable. Results go into this file.

Steps 1 and 2 need nothing from you; step 3 onwards needs a working mic, and step 5 needs your Gemini key in the keyring (`jarvis secrets set GEMINI_API_KEY`).

## Progress

**Step 1 done 2026-12-21: the assistant core in the engine** (`jarvis/engine/assistant/`).

What was built:
- **Persona file** `jarvis/config/persona/jarvis.toml`: address "sir", the style rules, 26 one-line templates, and replies both shown and spoken. It is validated by `persona.py` and re-read when it changes. `JARVIS_HOME/persona.toml` overrides it key by key.
- **Intents:** `Intent` with the 13 intents, plus per-intent entity models the router checks.
- **Agent:** a Pydantic AI agent on the provider registry. Gemini (`gemini-2.5-flash` unless set) runs behind a `FallbackModel` with Ollama. The prompt holds the persona, global memory, the last 6 turns and the time in IST.
- **Router:** facade calls only, one persona line per action, and an `EFFECTS` hook that refuses anything but `none`.
  - Routines go from words to `cron:`/`interval:` expressions in IST, e.g. "every weekday at 9" becomes `cron:0 9 * * 1-5`.
  - `memory.forget` uses the new `Jarvis.forget_memory`.
- **Service:** `Jarvis.assistant_utterance` and `Jarvis.assistant_usage`.
  - REST: `POST /api/v1/assistant/utterances` (202 with ids) and `GET /api/v1/assistant/usage`.
  - Client: `JarvisClient.ask` and `JarvisClient.usage_summary`.
  - CLI: `jarvis ask "..."`.
- **Usage:** an `llm_usage` table (migration 0003) and `UsageRecorded` events.
  - It records every assistant call, and every engine call through the registry while the service runs.
  - Prices are in rupees per million tokens (`LLM_PRICES_INR`).
  - The monthly cap `ASSISTANT_MONTHLY_CAP_INR` defaults to Rs 1,000 (the owner's choice); 0 or empty turns it off.
- **Fallback:** a primary that errors, times out, has no key or is over the cap goes to the fallback with `fallback=True`. With neither provider answering, the reply is the offline line with `error` set.

Design choices:
- **Streaming:** real structured-output streaming (`run_stream` + `stream_output`).
  - Each growth of `reply` in the partial `Intent` becomes a delta, sent only once `intent` is valid.
  - Pydantic AI can't retry inside `run_stream`, so a failed validation is retried once with a plain `run`, then becomes `unknown`.
- **Panel:** `hud.show_panel` puts the panel id in a new optional `AssistantReply.panel` field. `outcome` stays a persona line ("Jobs panel, sir.").
- **Pydantic AI's banner and daily PyPI version check** are switched off in `jarvis.engine.llm`, because they would be a silent network call.

Tests: 71 new (65 in `tests/engine/assistant/`, 6 in `tests/service/test_assistant_api.py`), plus 20 `live_llm` tests skipped by default. Full suite: 461 passed, 21 skipped.

## Needs from the owner

- **Approval** of this plan and its dependencies:
  - `openwakeword`, `faster-whisper`, `piper-tts` and `onnxruntime`, about 200 MB before models;
  - models of about 600 MB, fetched by an explicit command.
- **Answers:**
  - how Jarvis addresses you;
  - whether replies are spoken, shown or both by default;
  - a monthly Gemini spend cap;
  - whether the mic works.

- **Step 2 (done 2026-12-21):**
  - **Command box:** Ctrl+Space opens it, or typing any letter without a shortcut while the panel is open. Enter sends, Esc closes, and NEW starts a new conversation.
  - **Sending:** questions go to `client.ask(text, conversation_id, "typed")`, one conversation per session. A failed send, or an offline service, gives the question back with the reason.
  - **Replies:** they stream in from `AssistantReply` events, joined by `reply_id` in `seq` order, with a typing cursor; out-of-order and duplicate events are tolerated. After the text come the outcome line, a muted FALLBACK tag and any error. The last 8 exchanges scroll.
  - **`hud.show_panel`:** these replies switch panels, with the panel id in `outcome`.
  - **Usage panel:** a fifth panel (key 5) shows spend in rupees today and this month, call counts, and per provider and model the calls, tokens, cost and fallbacks. It also has a cap bar and a cap-reached warning. It loads on open and refreshes on `UsageRecorded`, at most once a second.
  - **Home:** shows the last reply and an Ask button.
  - **Ready for step 4:** a `show_replies` setting and a no-op `speak()` hook.
  - **Demo:** `--demo` streams a scripted reply labelled as demo text.
  - **Safety:** an approval arriving while the box is open closes it, so Enter can't approve by accident.
  - 420 tests pass; the HUD runs at about 127 fps.
- **Joining steps 1 and 2 (2026-12-21):**
  - **Panel switching:** the HUD now switches panels from the engine's `panel` field, falling back to reading the outcome text.
  - **Mock provider fix:** the built-in `mock` provider now streams, and answers structured-output requests with the smallest valid object for the schema (text in string fields). Without this, the assistant could never answer from the mock. The unit tests missed it because they bring their own model.
  - **End-to-end check:** on a scratch home with the mock provider, `jarvis ask` streams a reply from a real `jarvis serve`, and usage is recorded (one call, Rs 0, cap Rs 1,000).
  - 495 tests pass (21 skipped: the 20 live-Gemini intent tests and the gesture fixture replay); the HUD runs at about 143 fps.
- **Next:**
  - **Steps 3 and 4 (voice):** code done 2026-12-22 (see below); the live microphone session waits for the owner to confirm the mic works.
  - **Step 5 (exit run):** needs `jarvis secrets set GEMINI_API_KEY`, then `uv run pytest -m live_llm` and the fallback test.
- **Known issue found in step 1 (fixed 2026-12-21, see below):** the scheduler's `calculate_next_run` ignored cron fields and the timezone. A routine like "every weekday at 9" is stored correctly (`cron:0 9 * * 1-5`, Asia/Kolkata) but fires every 24 hours from creation. This bug predates Phase 3; fix it before relying on routines (Phase 5 owns the job engine).
- **Step 5, intent exit criterion: met (2026-12-21).**
  - **Result:** all 20 scripted utterances give the right intent and entities on real Gemini (`gemini-2.5-flash`, the owner's key from the keyring). Command: `uv run pytest -m live_llm`.
  - **The key is on Gemini's free tier.** It allows 15 requests a minute, so the live suite waits 4.5 s between tests (`JARVIS_LIVE_LLM_PACE_S`). On the free tier the spend is Rs 0; the Rs 1,000 cap matters only if billing is turned on.
  - **Retries:** the providers' HTTP client now retries 429 and 5xx errors twice, honouring Retry-After and never waiting more than 8 s at a time, before the fallback logic takes over. Google's "high demand" 503s were the main failure before this.
  - **Prompt changes:**
    - the intent guide now sends work on files and documents to `task.run`, sets the job `status` when the user names one, and always gives a `key` to forget;
    - a panel request that names no panel is filled in from the user's words.
  - **Fallback exit criterion: PENDING (owner's call, 2026-12-21).** It needs Ollama, which isn't installed. Until it's tested, Gemini errors that outlast the retries produce the one-line offline reply. To finish it: install Ollama, run `ollama pull llama3.2`, then make Gemini unreachable and check that the reply comes from Ollama with the fallback tag.
- **Scheduler cron fix (2026-12-21).**
  - **The fix:** `jarvis/engine/jobs/cron.py` evaluates standard five-field cron in each schedule's own timezone, with no new dependency. It handles ranges, steps, lists, month and day names, Sunday as 0 or 7, Vixie cron's day-of-month-or-day-of-week rule, and DST gaps. "Every weekday at 9" now fires at 09:00 IST.
  - **Validation:** `ScheduleCreate` checks the expression, so a bad one is a 422 at the API.
  - **Old rows:** a stored schedule with an expression the scheduler can't run is disabled with a warning instead of crashing the loop. Unknown expressions used to run hourly.
  - **Dependency:** `tzdata` is now declared, since `zoneinfo` needs it on Windows.
- **Steps 3 and 4, voice: code done (2026-12-22); live mic session PENDING.** The mic is untested, so nothing here has opened a real microphone or played a sound: every test uses WAV files, synthesised speech or fakes.
  - **Layout:** `jarvis/desktop/voice/`. It mirrors gesture capture:
    - a spawned voice process (`process.py`) with a drop-oldest queue;
    - a GUI-side source that polls it (`source.py`);
    - a lazy controller (`controller.py`);
    - a pure state machine (`pipeline.py`): wake word, then record, then the VAD finds the end of speech (0.8 s of silence, 12 s at most, gives up after 5 s with no speech), then transcribe.
  - **Engines** (`engines.py`):
    - openWakeWord "hey jarvis" through ONNX Runtime;
    - Silero VAD v5 run directly as ONNX (no PyTorch);
    - faster-whisper `small.en`, int8 on the CPU;
    - Piper `en_GB-alan-medium`.

    No PyTorch, TensorFlow or tflite is installed: a `[tool.uv]` override drops openWakeWord's Linux-only `tflite-runtime` requirement. The new packages take about 350 MB.
  - **Models:** `jarvis desktop --get-voice-models` downloads 10 pinned files (555 MB) into `JARVIS_HOME/models/voice/`, each checked against its SHA-256 and size, written atomically, from a release tag or a commit revision. Nothing ever downloads implicitly: the voice process sets the Hugging Face offline variables and loads local paths only.

    | Part | Files | Size |
    |---|---|---|
    | Wake word (openWakeWord v0.5.1) | melspectrogram, embedding, hey_jarvis_v0.1 | 3.7 MB |
    | VAD (Silero v5.1.2) | silero_vad.onnx | 2.3 MB |
    | Speech-to-text (Systran/faster-whisper-small.en) | model.bin, config, tokenizer, vocabulary | 486 MB |
    | Voice (rhasspy/piper-voices, en_GB alan medium) | .onnx and .onnx.json | 63 MB |

  - **HUD:**
    - `--voice` or `V` toggles voice; the setting persists and is off by default;
    - a subtle LISTENING chip shows while waiting for the wake word, and MIC LIVE while recording;
    - `M` is still the hard mic switch, and it stops voice too;
    - the wake word emits the same `WAKE` InputEvent as the palm and the hotkey;
    - a transcript is asked exactly like typed text (`source="voice"`) and appears in the command box;
    - missing models or no mic give one notice with a hint, and everything else keeps working;
    - the Settings panel gains Voice and Speak replies rows.
  - **Speech:**
    - replies are spoken by Piper in a worker thread, starting at the first sentence boundary while a reply streams;
    - they're spoken only while voice is on and the desktop setting `speak_replies` is set (default on; no persona route exists to the desktop yet);
    - barge-in: Esc (which then only silences), a new wake word or a new question stops speech within about one 50 ms block;
    - the waveform follows the speech level.
  - **`--demo`:** V plays a scripted voice turn labelled "Demo voice: …", with no mic. Speech is silent, and only the waveform moves.
  - **Measured on this laptop** (model-backed tests, `JARVIS_VOICE_MODELS=<models folder> uv run pytest tests/desktop/voice/test_real_models.py -s`):
    - Piper to Whisper round trip: "What is the system status?" came back exactly;
    - wake word: 0.996 and 0.998 on two Piper "hey Jarvis" phrasings, under 0.5 on other speech;
    - VAD: found speech within 0.25 s of the true start and end;
    - a whole voice turn from a WAV file (wake word, then "Show me the jobs panel.") gave the right transcript;
    - Whisper takes about 1.5 s per request on the CPU, whatever the thread count, because it always encodes a 30 s window. That's slower than the plan's 300 to 600 ms. If it feels slow in the mic session, the options are `base.en` (about 3 times faster, slightly less accurate) or CUDA on the RTX 3050;
    - Piper speaks 3.9 s of speech in 126 ms.
  - **Tests:** 59 new in `tests/desktop/voice/` (7 of them model-backed, skipped by default). The suite gives 552 passed, 28 skipped; the HUD runs at 132.8 fps.

### Owner mic session (when the microphone is confirmed working)

1. Check the mic in Windows first: Settings → System → Sound → Input → "Test your microphone".
2. Run `uv run jarvis desktop --get-voice-models` once: about 555 MB, SHA-256 verified.
3. Run `uv run jarvis desktop --voice`. The header shows LISTENING.
4. Say "Hey Jarvis", pause briefly, then "what's the system status?". MIC LIVE should light while you speak, the question should appear in the command box, and the reply should be shown and spoken.
5. Barge-in: while Jarvis talks, press Esc, or say "Hey Jarvis" again; speech should stop at once.
6. False triggers: leave voice on for 10 minutes of normal talk, TV or music, and count any wake-ups.
7. Distance: try the wake word from 1 m and 3 m, and note any misses.
8. Record what you find here: wake hits and misses, false wakes, the time from end of speech to reply, and whether the voice is pleasant. If transcription feels slow, try `base.en` or CUDA next.

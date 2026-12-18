
# Holodesk implementation plan

Written 2026-12-17 · Status: approved by the owner 2026-12-18 (see DECISIONS.md)

## Summary

Build Holodesk as a PySide6 (Qt Quick/QML) modular monolith on Windows 11, with Pydantic AI as the LLM layer (Gemini primary, Ollama as the offline fallback) and fully offline English voice. Connectors start with Spotify, then system, calendar and email, then hand-offs to Rapido, redBus and Zepto. Swiggy and Zomato are out of scope. Phase 1 is a runnable UI shell driven by a mock event source, with no camera, LLM or network.

**Decisions confirmed on 2026-12-17:**

- Primary OS is Windows 11; macOS is second; Linux is best effort.
- Google Gemini is the primary LLM; Ollama is optional, used as the offline fallback.
- Voice runs fully offline: wake word, speech-to-text and text-to-speech. English only for now; Tamil is a later addition.
- Spotify is the first real connector. Swiggy and Zomato are skipped entirely; the other services come after.

**Findings that shaped the plan** (checked 2026-12-17):

- [Swiggy MCP](https://mcp.swiggy.com/builders/docs/start/what-is-swiggy-mcp/) offers four servers (Food, Instamart, Dineout, Scenes) with 62 tools over OAuth 2.1 + PKCE. Production access for builders is invite-based.
- [Zomato MCP](https://www.analyticsvidhya.com/blog/2025/11/zomato-mcp-server/) offers search, menu, cart and checkout over OAuth. Payment is a UPI QR the user scans, and only allow-listed redirect URIs work.
- [Zepto Cafe MCP](https://analyticsindiamag.com/ai-news-updates/zepto-cafe-now-lets-you-order-via-ai-models) is an unofficial, engineer-published Playwright tool for Cafe orders only, not the grocery catalogue.
- Rapido and redBus have no public consumer API; redBus sells B2B agent APIs only.
- [Spotify development mode](https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security) now needs a Premium account and caps an app at 5 users; [Player endpoints remain](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide).
- LiteLLM’s PyPI package was compromised twice in 2026 ([March](https://www.sonatype.com/blog/compromised-litellm-pypi-package-delivers-multi-stage-credential-stealer), [October, 1.107.0](https://www.stepsecurity.io/blog/litellm-1-107-0-compromised-pypi-backdoored-wheels-credential-stealer)), which counts against it for an app that holds API keys.

## 1. Recommended tech stack

PySide6 with Qt Quick is the only option that gives GPU shaders, per-pixel transparency, a camera pipeline and a sane installer in one Python stack. Everything else follows from keeping the UI thread free and the core testable without Qt.

### Stack by layer

| Layer | Choice | Why | Rejected |
|---|---|---|---|
| Runtime | Python 3.12, `uv` for env and lockfile | 3.11+ required; 3.12 is the newest version every dependency below ships wheels for. Lockfile with hashes guards against poisoned releases. | Poetry (slower, no Python install management) |
| UI | [PySide6 6.11](https://www.qt.io/blog/qt-for-python-release-6.11-is-out) + Qt Quick/QML, `MultiEffect` and custom `ShaderEffect` | GPU scene graph at 60fps, glow, blur and particles in QML, LGPL licence | Dear PyGui, Kivy, Flet, pywebview (table below) |
| Event bus | In-process async pub/sub on `asyncio`, Pydantic event models; `qasync` bridges the Qt and asyncio loops | One loop, typed events, every layer testable with a fake bus | Redis/ZeroMQ (overkill for one process), Qt signals everywhere (ties core to Qt) |
| Gestures | [MediaPipe Hand Landmarker](https://developers.google.com/edge/mediapipe/solutions/vision/hand_landmarker/python) (Tasks API, `LIVE_STREAM` mode) + OpenCV capture, in a separate process | Two-hand, 21 landmarks, CPU real time; separate process avoids the GIL | Legacy `mp.solutions.hands` (deprecated), custom YOLO-pose (needs training) |
| Voice | openWakeWord (wake word), faster-whisper (speech-to-text), Piper or Kokoro (text-to-speech), Silero VAD | All offline, permissive licences, run on CPU. English now; Whisper models also cover Tamil, so Tamil needs a TTS voice check later | Porcupine (licence keys), cloud STT by default (silent network calls) |
| LLM | [Pydantic AI](https://pydantic.dev/docs/ai/models/overview/) with native OpenAI, Anthropic, Google, Groq and Ollama models and `FallbackModel` | Typed structured output, streaming, fallback and usage tracking built in, MCP client included | LiteLLM (two PyPI compromises in 2026, large dependency surface), LangGraph (graph runtime we do not need yet), thin custom wrapper (rebuilds what Pydantic AI has) |
| Connectors | MCP client (official `mcp` SDK via Pydantic AI) + Playwright for Tier 2 + OS deep links for Tier 3 | Spotify is a plain OAuth API; the MCP client keeps the door open for official servers later | Scraping first |
| Jobs | `asyncio` worker pool + SQLite (WAL) via `aiosqlite`; schedules with APScheduler 4 or a small cron parser | Survives restarts, zero infra | Celery/RQ (need a broker), Huey |
| Secrets | `keyring` (Windows Credential Manager, macOS Keychain, Secret Service) | Never plaintext | `.env` files |
| Memory store | SQLite + `sqlite-vec` for embeddings | One file, offline | Chroma or a vector server |
| Packaging | Nuitka (standalone, onefile) + Inno Setup on Windows, `.app` + DMG on macOS | Smaller and faster than PyInstaller, fewer antivirus false positives | PyInstaller (fallback), Briefcase (weak Qt Quick and native-lib support) |
| Updates | [tufup](https://github.com/dennisvang/tufup) (TUF-signed update archives) | Signed, Python-native | Hand-rolled downloader |

### GUI stack comparison

| Criterion | PySide6 + QML | Dear PyGui | Kivy | Flet | pywebview + web UI |
|---|---|---|---|---|---|
| Custom shaders and blur | Yes: `ShaderEffect`, `MultiEffect`, QSB-compiled shaders | No custom shaders | GLSL possible, low level | No (Flutter shaders not exposed) | CSS `backdrop-filter`, WebGL |
| Transparent frameless window | Win and macOS good, Linux needs a compositor | Limited | Poor on Windows | Partial | Platform-dependent; WebView2 transparency is fragile |
| Animation at 60fps | Yes, scene graph on GPU | Yes for simple widgets | Yes | Yes | Yes, but a second runtime |
| Packaged size (approx.) | 90 to 140 MB | 30 to 50 MB | 40 to 70 MB | 80+ MB plus Flutter runtime | 30 to 60 MB plus OS webview |
| Camera and overlay | Qt Multimedia, or OpenCV frames as a QML image provider | Manual texture upload | Camera widget | Weak | Camera in browser, gesture code split from Python |
| Verdict | **Chosen** | Tool UIs, not HUDs | Mobile-first, dated look | Too little control | Best visuals, but splits the app into two languages and two event loops |

Sizes are approximate, from typical builds, and will be measured in Phase 6.

## 2. Architecture

Every input becomes a typed event on one bus; nothing talks to anything else directly. The UI, the intent router and the job engine all subscribe, so any layer can be tested with a fake bus and recorded events.

```mermaid
flowchart TB
  G["Gesture process<br/>MediaPipe + OpenCV<br/>bounded frame queue"] --> BUS
  V["Voice (offline)<br/>openWakeWord, VAD<br/>faster-whisper, Piper"] --> BUS
  K["Keyboard<br/>global hotkeys<br/>same events as gestures"] --> BUS
  BUS[["Event bus: asyncio pub/sub, typed Pydantic events"]]
  BUS <--> UI["UI shell (QML HUD)<br/>orb, panels, waveform<br/>confirmation sheet, theme tokens"]
  BUS <--> R["Intent router<br/>intent to action<br/>policy + confirm gate<br/>memory (SQLite)"]
  BUS <--> J["Job engine<br/>asyncio worker pool<br/>SQLite queue, retries, scheduler"]
  R <--> LLM["LLM core (Pydantic AI)<br/>Gemini, fallback Ollama<br/>persona, Intent schema"]
  R --> C["Connectors<br/>Spotify, system, calendar<br/>email, app hand-offs"]
  J --> C
```

Inputs only publish; the UI, router and job engine both publish and subscribe; only the router and job engine call connectors, and only through the confirm gate.

### Module and folder structure

Superseded 2026-12-19: the code layout is defined in `docs/ARCHITECTURE.md`. The HUD is `jarvis/desktop/`; the event bus and events are in `jarvis/kernel/`; LLM, connectors, jobs and memory live in `jarvis/engine/`. The tree below is the original plan, kept for reference.

```text
Jarvis/                     # the repo: one pyproject.toml and uv.lock for everything
  holodesk/
    app.py                  # composition root: builds bus, wires layers, starts qasync loop
    config/                 # pydantic-settings; theme.toml, persona.toml, gestures.toml
      themes/holodesk-blue.toml
      persona/jarvis.toml
    core/
      bus.py                # async pub/sub, typed Event models, replay log
      events.py             # InputEvent, IntentEvent, ConfirmRequest, JobUpdate, Notice
      router.py             # intent -> connector/action, confirmation gate
      llm/                  # Pydantic AI agents, schemas.py (Intent), persona.py, usage.py
      memory/               # SQLite + sqlite-vec: preferences, history, "my usual ride"
      policy.py             # money/message/irreversible rules, network allow list
    input/
      gesture/              # capture process, landmarker, classifier, smoothing
      voice/                # wake word, VAD, STT, TTS
      keyboard.py           # global hotkeys emit the same InputEvents
    ui/
      qml/                  # Orb.qml, Panel.qml, HudCard.qml, ConfirmSheet.qml, Waveform.qml
      shaders/              # glow, scanline, particles (.frag -> .qsb)
      theme.py              # token loader exposed to QML as a singleton
      bridge.py             # QObject facades: bus -> QML properties/signals
    connectors/
      base.py               # Connector protocol + Manifest model
      registry.py           # discovers manifests (entry points + plugins dir)
      mock/                 # MockConnector for dev and tests
      spotify/  rapido_link/  redbus_link/  zepto_link/  system/  calendar/  email/
    jobs/
      engine.py             # worker pool, retries, cancellation
      store.py              # SQLite queue schema
      scheduler.py          # cron / one-shot triggers
  tests/holodesk/           # mirrors holodesk/; no test needs a camera, mic or network
```

### Connector contract

```python
class Connector(Protocol):
    manifest: Manifest  # id, tier (api|mcp|browser|deeplink), capabilities, auth kind,
                        # hosts it may contact, actions that need confirmation
    async def authenticate(self, ctx: AuthContext) -> AuthState: ...
    async def search(self, query: SearchQuery) -> list[Result]: ...
    async def act(self, action: Action, confirm: ConfirmToken | None) -> ActionResult: ...
    async def status(self, ref: str) -> Status: ...
```

- `act()` refuses any action the manifest marks `spends_money`, `sends_message` or `irreversible` unless it receives a `ConfirmToken`. Only the UI’s confirmation sheet can mint one, after a visible user tap, pinch or spoken “confirm”.
- Payment is never automated. Checkout ends at a hand-off: a UPI QR, a deep link into the real app, or the provider’s own payment page.
- The manifest’s `hosts` list is the only network the connector may reach; `policy.py` enforces it.
- Connectors load as Python entry points, so a third-party package can add one without touching the core.

## 3. End-to-end example: “play my focus playlist at 9 every weekday”

The routine is confirmed once when it is created, stored as a recurring job in SQLite, and runs every weekday even after a restart.

1. **Wake.** The gesture process sees an open palm held for 300 ms and puts `InputEvent(kind="wake", source="gesture")` on the bus. Saying “Jarvis” or pressing the hotkey emits the same event. The orb expands and the waveform goes live.
2. **Speech.** Silero VAD cuts the utterance; faster-whisper, offline, returns “play my focus playlist at 9 every weekday” in about 300 to 600 ms on CPU.
3. **Intent.** The router calls the Pydantic AI agent (Gemini, falling back to Ollama) with the persona prompt and memory. It returns a validated `Intent(intent="routine.create", entities={action: "spotify.play", target: "focus playlist", schedule: "Mon-Fri 09:00 IST"}, confidence=0.91, requires_confirmation=True)`. Below 0.7 confidence, Holodesk asks a one-line clarifying question instead.
4. **Resolve.** The Spotify connector’s `search()` finds the playlist in your library and returns its name, track count and cover.
5. **Confirm.** Creating a recurring routine needs confirmation. The HUD shows a card: “Deep Focus, weekdays at 9:00.” You pinch Confirm or say “confirm”; a fist or “cancel” dismisses it.
6. **Schedule.** The job engine writes a recurring job to SQLite. The Jobs panel shows it with its next run time.
7. **Run.** At 9:00 on a weekday the scheduler starts the job. A worker calls `act(play, playlist_id)`; if Spotify has no active device, it retries with backoff and then opens the Spotify desktop app.
8. **Feedback.** The job card turns green and the persona speaks one line: “Deep Focus is playing.” On failure: “Spotify isn’t responding. I’ll try again in five minutes.”

### Latency budget

| Stage | Target |
|---|---|
| Camera frame to gesture event | under 50 ms (capture 33 ms at 30 fps is the floor; landmarks about 10 to 20 ms on a modern CPU) |
| Gesture event to UI response | under 16 ms (one frame) |
| End of speech to transcript | under 600 ms |
| Transcript to first streamed LLM token | about 1 s (Gemini); several seconds (Ollama on CPU, fallback only) |
| Spoken reply starts | under 2.5 s after the user stops talking |

The 50 ms gesture target is tight at 30 fps; the plan uses 60 fps capture where the camera supports it and measures the real figure in Phase 2.

## 4. Phased roadmap

Seven phases, each ending in something you can run and demo. Durations assume one developer working with Claude and are rough until Phase 1 sets the pace.

1. **Phase 1: UI shell (about 2 weeks).** Frameless window, floating orb that expands into the panel, draggable, optional always-on-top. Glass panels, glow edges, scan lines, particles, waveform fed by the microphone level (or a fake signal). Theme tokens in `holodesk-blue.toml`, hot-reloaded. Panels: Home, Jobs, Connectors, Settings. A keyboard-driven mock event source on the bus.
  - Exit: runs on Windows at 60 fps on integrated graphics, swapping the theme file restyles everything, all panel transitions work from the keyboard.

2. **Phase 2: Gestures (about 2 weeks).** Capture process, Hand Landmarker, rule-based classifier with hysteresis and smoothing, bounded queue of size 2 (drop oldest). The six gestures from the brief, plus a debug overlay showing landmarks.
  - Exit: measured p95 latency under 50 ms, under 5% false triggers in a 10-minute idle test, app runs normally with no camera.

3. **Phase 3: Voice and LLM core (about 3 weeks).** Wake word, STT, TTS, Pydantic AI agents, Intent schema, persona file, streaming into the HUD, usage and cost panel, fallback chain.
  - Exit: 20 scripted utterances produce the right intent; killing the primary provider switches to the fallback with no visible error.

4. **Phase 4: Connectors, one at a time (about 1 to 2 weeks each).** Mock, then Spotify, System (volume, apps, files), Calendar and Email, then Rapido, redBus and Zepto hand-offs (deep link or QR to your phone). No browser automation unless you opt in later.
  - Exit per connector: contract tests pass against recorded fixtures; every money or message action shows the confirmation sheet.

5. **Phase 5: Job engine (about 2 weeks).** SQLite queue, worker pool, retries with exponential backoff and jitter, cancellation, schedules (“focus playlist at 9 am”), Jobs panel.
  - Exit: kill the app mid-job, restart, and the job resumes; a cancelled job never calls `act()`.

6. **Phase 6: Packaging (about 2 weeks).** Nuitka builds, Windows installer, macOS DMG, first-run wizard (keys to keyring, camera and mic permissions, connector logins), signed auto-update.
  - Exit: clean install on a fresh Windows machine, update from v0.1 to v0.2 works, no secret on disk outside the keyring.

7. **Phase 7: Extras.** Memory and routines, plugin SDK docs, multi-monitor, offline mode polish.

### Additions I recommend

- **Wake word and local voice** (in Phase 3): offline by default, so the mic never streams to a server.
- **Memory store**: preferences, saved “usuals”, conversation summaries, all local SQLite, with a “forget” command.
- **Activity log**: a local, telemetry-free log of every action and network call, visible in the HUD. This makes the “no silent network calls” rule checkable.
- **Offline mode**: Ollama plus local voice; connectors show as unavailable instead of failing.
- **Multi-monitor**: the orb remembers its screen; the panel opens on the screen the cursor is on.
- **Plugin SDK**: connector entry points, a manifest schema and a test kit built from the mock connector.
- **Holodesk as an MCP server** (later): lets other assistants drive your desktop routines.

## 5. Risk register

With Swiggy and Zomato out of scope, the main connector limit is that Rapido, redBus and Zepto can only be hand-offs without scraping. The UI and gesture risks are technical and measurable early.

### Connector feasibility

| Service | Best tier available | What it can do | ToS / legal exposure | Maintenance |
|---|---|---|---|---|
| Spotify | Tier 1: Web API, OAuth PKCE | Playback control, search, playlists via newer endpoints | Low. Dev mode needs Premium and allows 5 users, so fine for personal use, not for distribution | Low, but Spotify changed endpoints twice in 2026 |
| Swiggy (Food, Instamart, Dineout) | Out of scope by your choice (official MCP exists) | Search, menu, cart, order, track | Low for consumer use through supported clients. A custom client may need Swiggy builder approval | Low to medium |
| Zomato | Out of scope by your choice (official MCP exists) | Search, menu, cart, checkout with UPI QR | Low, but our redirect URI may not be allow-listed; may need to request it | Low to medium |
| Zepto | Tier 2: unofficial Playwright tool (Cafe only), or Tier 3 deep link | Cafe orders; grocery only by scraping | Medium to high: automating the web app likely breaches ToS and can get the account blocked | High: breaks on UI changes |
| Rapido | Tier 3: open the app (deep link or intent) | Pre-filled hand-off at best; no booking from Holodesk | Low for a hand-off; high for any scraping | Low |
| redBus | Tier 3: deep link to search results | Search hand-off; booking in the real app | Low for hand-off; the B2B API needs an agent agreement | Low |
| Calendar, email | Tier 1: Google or Microsoft Graph OAuth | Read, draft, send with confirmation | Low | Low |
| System control | Local OS APIs | Volume, apps, files | None; file actions need confirmation | Low, per OS |

Deep links on desktop mostly open the website, not the phone app. A phone hand-off (QR code or push) is the realistic Tier 3 for Rapido.

### Technical and operational risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Translucent window or blur breaks on Linux without a compositor, or on macOS full-screen spaces | High on Linux, medium on macOS | Medium | Fall back to an opaque themed panel; Windows 11 is the reference platform |
| Always-on-top overlay blocked over full-screen games or video on Windows | Medium | Low | Document it; the orb hides in exclusive full-screen |
| Gesture latency above 50 ms on low-end webcams (30 fps floor is 33 ms) | Medium | Medium | 60 fps capture, lite model, measure p95 in Phase 2, accept 70 ms on weak hardware |
| False gesture triggers (wake while typing, fist while resting) | High | Medium | Hold times, hysteresis, an “armed” state after wake, per-user calibration |
| LLM misreads an intent and acts | Medium | High | Confirmation gate on every money, message or irreversible action, regardless of model confidence |
| Poisoned dependency steals API keys (as with LiteLLM in 2026) | Low to medium | High | Locked hashes, few dependencies, keys only in keyring, update dependencies deliberately |
| Scraped connector breaks or account banned | High | Medium | Scraping only by explicit opt-in per connector; marked “experimental” in the HUD |
| Antivirus flags the packaged exe | Medium | Medium | Nuitka, code signing certificate, submit builds to Microsoft for analysis |
| Camera and mic privacy concerns | Low | High | Local processing only, visible indicator when camera or mic is live, one-key kill switch |

## 6. Open questions

None of these block Phase 1; each can be answered before the phase that needs it.

- **Hardware.** Do you have a dedicated GPU? It decides whether Ollama fallback is usable or very slow.
- **Spotify Premium.** Do you have it? The API’s development mode now requires it.
- **Calendar and email.** Google, Microsoft or both?
- **Gemini spend.** Is a monthly cap wanted, for example Rs 1,000?
- **Persona.** “Sir” or your name, and should replies be spoken, shown, or both by default?
- **Tamil.** Roughly when? It affects the voice model size shipped in the installer.
- **Distribution.** Just for you, or for other people too? This decides code signing costs and whether Spotify needs extended quota.
- **Repository.** Private GitHub repo under your account when coding starts?

## Sources

Checked 2026-12-17: [Swiggy MCP docs](https://mcp.swiggy.com/builders/docs/start/what-is-swiggy-mcp/), [Swiggy press release, Jan 2026](https://www.swiggy.com/corporate/press-release/swiggy-now-lets-you-order-food-dineout-and-shop-on-instamart-directly-inside-chatgpt-and-claude/), [Zomato MCP overview](https://www.analyticsvidhya.com/blog/2025/11/zomato-mcp-server/), [Zepto Cafe MCP](https://analyticsindiamag.com/ai-news-updates/zepto-cafe-now-lets-you-order-via-ai-models), [Spotify developer access update](https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security), [Spotify Feb 2026 migration guide](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide), [Qt for Python 6.11](https://www.qt.io/blog/qt-for-python-release-6.11-is-out), [MediaPipe Hand Landmarker for Python](https://developers.google.com/edge/mediapipe/solutions/vision/hand_landmarker/python), [Pydantic AI models](https://pydantic.dev/docs/ai/models/overview/), [LiteLLM October 2026 compromise](https://www.stepsecurity.io/blog/litellm-1-107-0-compromised-pypi-backdoored-wheels-credential-stealer).


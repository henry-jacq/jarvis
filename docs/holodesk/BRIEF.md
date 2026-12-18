# Project Brief: "Holodesk" — a Jarvis-style AI desktop assistant (Python)

_Original brief as written by the project owner on 2026-12-17. Later decisions in DECISIONS.md override parts of it (for example, Swiggy and Zomato were dropped)._

## Role
You are a senior software architect. **Produce a detailed implementation plan
first. Do not write production code until I approve the plan.**

## Goal
A cross-platform desktop application in Python that acts as a Jarvis-style
assistant: a holographic-looking UI, voice + hand-gesture control, an
LLM-agnostic reasoning core, and a connector layer that automates everyday
Indian consumer apps on my behalf.

## Core requirements

### 1. UI shell (build this first, standalone)
- "Holodesk" aesthetic: dark base, **blue accent theme**, translucent/glassy
  panels, depth layering, glow edges, subtle particle/scan-line motion,
  reactive audio waveform, smooth 60fps transitions.
- Frameless, always-on-top optional, draggable HUD; floating orb that expands
  into the full panel.
- Recommend a Python GUI stack and justify it against alternatives — compare at
  minimum **PySide6/Qt (QML + shaders)**, **Dear PyGui**, **Kivy**, **Flet**,
  and a **pywebview + web frontend** hybrid. Judge on: custom shader/blur
  support, transparency per-OS, animation performance, packaging size,
  camera/overlay integration.
- Theming must be token-driven (colors, radii, glow intensity) so the theme can
  be swapped later.

### 2. Gesture control layer
- Real-time hand tracking via webcam (MediaPipe Hands / OpenCV or a better
  current option — evaluate).
- Define a gesture vocabulary: open palm = wake, pinch = select, swipe L/R =
  switch panel, grab + drag = move window, fist = dismiss, two-hand spread =
  zoom.
- Run in a separate process/thread with a bounded frame queue so the UI never
  blocks. Target < 50ms end-to-end latency; degrade gracefully with no camera.
- Gestures emit normalized events into a central event bus — the UI and the
  automation layer both subscribe. Keyboard/voice must be able to emit the same
  events (gesture is an input method, not a dependency).

### 3. LLM abstraction layer
- Provider-agnostic interface: OpenAI, Anthropic, Gemini, Groq, Ollama/local.
  Evaluate using **LiteLLM** or **Pydantic AI / LangGraph** vs a thin custom
  wrapper.
- Structured output enforced with Pydantic schemas (intent, entities,
  confidence, requires_confirmation).
- A **Jarvis persona layer**: crisp, dry, concise, confirms before acting,
  reports outcomes in one line. Persona lives in a config file, not hardcoded.
- Streaming responses, token/cost tracking, and automatic fallback to a backup
  provider on failure.

### 4. Connector / automation layer
Target services: **Zomato, Swiggy, Zepto, Rapido, RedBus, Spotify**, plus
calendar, email, system control (volume, apps, files).

Critical: **audit which of these actually expose public APIs before designing.**
Spotify has a real API; most Indian delivery/mobility apps do not. For those,
plan a tiered strategy and state the trade-offs and ToS/legal risk honestly:
  - Tier 1: official API / OAuth
  - Tier 2: browser automation (Playwright) against the web app, user-driven
    login, session persisted locally
  - Tier 3: deep links / intents that hand off to the real app

Design a **uniform connector contract** — `authenticate()`, `search()`,
`act()`, `status()` — with a manifest per connector so new ones are pluggable
without touching the core. Include a mock connector for development.

Hard rule: **any action that spends money, sends a message, or cannot be undone
requires explicit on-screen user confirmation.** Never store raw payment
details; never auto-complete a payment.

### 5. Async job engine
- Dynamic async worker pool (asyncio-based) for long-running tasks: order
  tracking, bookings, scheduled routines.
- Persistent job queue (SQLite) so jobs survive restarts; retries with
  exponential backoff; cancellation; per-job status surfaced in the HUD.
- Scheduled/recurring jobs ("play focus playlist at 9am", "book my usual ride").

### 6. Packaging
- Single-file installer per OS (evaluate PyInstaller vs Nuitka vs Briefcase).
- First-run setup wizard: API keys, camera permission, mic permission,
  connector logins. Keys in OS keyring, never plaintext.
- Auto-update path.

## Things you should also propose
Suggest additions you think belong here — e.g. wake-word voice input, local
STT/TTS, a memory/context store, a plugin SDK for third-party connectors,
telemetry-free local logging, offline mode, multi-monitor behavior.

## Constraints
- Python 3.11+. Cross-platform, but name the primary target OS and where
  transparency/overlay support will break on the others.
- Modular monolith: `ui/`, `input/`, `core/`, `connectors/`, `jobs/`,
  `config/`. Each layer independently testable.
- No secrets in code. No silent network calls.

## Deliverable (plan only, in this order)
1. Recommended tech stack with justification and rejected alternatives.
2. Architecture diagram (text/mermaid) + module/folder structure.
3. Data flow for one end-to-end example: gesture/voice → intent → connector →
   async job → UI feedback.
4. Phased roadmap with milestones: **Phase 1 = UI shell only, runnable and
   demo-able.** Then gestures, then LLM core, then connectors (one at a time),
   then job engine, then packaging.
5. Risk register: feasibility of each connector, ToS/legal exposure, latency
   budgets, OS-specific UI limitations, maintenance burden of scraped connectors.
6. Open questions you need me to answer before coding.

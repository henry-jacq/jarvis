# Holodesk: decisions and status

Last updated 2026-12-19. These override the original BRIEF.md where they differ.

## Status
- Plan written 2026-12-17 (see PLAN.md). **Approved by the owner on 2026-12-18.**
- Code lives in the Jarvis repo as one codebase (owner decision, 2026-12-19): the `holodesk/` package sits next to the agent runtime in `app/` and shares the repo's `pyproject.toml`, `uv.lock`, `.venv` and `tests/`.
- Phase 1, the UI shell only, was built on 2026-12-19 and meets its exit criteria on the dev laptop (about 143 fps on Intel UHD integrated graphics). Awaiting the owner's review before Phase 2 (gestures) starts.
- 2026-12-19: the owner asked to unify Holodesk and the agent runtime. The target architecture is in `docs/ARCHITECTURE.md`, **approved by the owner on 2026-12-19**; all six migration steps were completed on 2026-12-19 (one engine service; the HUD, MCP, REST and CLI are clients; on-screen ConfirmToken approvals; Pydantic AI providers; SQLite by default). Phase 2 (gestures) builds on it.
- 2026-12-19: the owner approved the Phase 2 (gestures) plan in `docs/holodesk/PHASE2.md`: separate capture process, gestures off by default (`--gestures`, `G`, CAM LIVE indicator), an armed state after wake, the hand model fetched only by an explicit command with a pinned SHA-256, and `mediapipe` plus OpenCV as dependencies.
- 2026-12-21: the owner's webcam isn't working, so Phase 2 steps 3 and 4 (recording fixtures, calibration, latency and idle tests) are **deferred until the webcam is fixed**; come back to them then. Phase 2's code and tooling are complete. The owner asked to move on to Phase 3 meanwhile.
- 2026-12-21: the owner approved the Phase 3 plan (`docs/holodesk/PHASE3.md`, voice and the LLM core). Persona: Jarvis addresses the owner as **"sir"**; replies are **shown and spoken** by default. The Gemini spend cap and mic status are still to be answered: the cap ships as an off-by-default setting.
- 2026-12-21: monthly Gemini spend cap set to **Rs 1,000** (the default; the owner isn't sure which Gemini plan they have). Mic status unknown: the owner will check it; voice steps wait until it's confirmed.
- 2026-12-21: the Phase 3 intent exit criterion passed on real Gemini (20/20, the owner's key is on the free tier). The **fallback exit criterion is pending** until the owner installs Ollama. The owner asked to move on to the next steps meanwhile.
- 2026-12-22: the owner approved the Phase 4 plan (`docs/holodesk/PHASE4.md`, connectors) and its dependencies (`pycaw`, `winrt-*`, `segno`). **Spotify's Web API is dropped**: its developer policy (effective 2027-01-07) bans AI assistants and voice or gesture control. Windows media controls replace it, which overrides "Spotify first" below. **Google** is the account for both calendar and email. Email and calendar contents never go to a cloud model by default.
- 2026-12-22: Phase 4 steps 1 to 5 are built. Step 6 waits for the owner: the Google setup and the live checklist, both in `docs/holodesk/PHASE4.md`.

## Owner decisions (2026-12-17)
- Primary OS: **Windows 11**. macOS second, Linux best effort.
- LLM: **Google Gemini** primary, **Ollama** optional as offline fallback.
- Voice: **fully offline**, **English only** for now. Tamil maybe later.
- Connectors: **drop Swiggy and Zomato.** Keep Spotify (first), system, calendar, email, then Rapido, redBus, Zepto as hand-offs.
- Owner timezone: IST (Asia/Kolkata).

## Owner decisions (2026-12-18)
- Plan approved; build Phase 1 (UI shell only).
- Repository: inside the existing Jarvis repo, not a new repo.

## Owner decisions (2026-12-19)
- One codebase: no Holodesk sub-project with its own `pyproject.toml`, lockfile, virtualenv or tests. Everything shares the repo's; the agent runtime moved from pip and `requirements.txt` on Python 3.11 to uv on Python 3.12 with it.
- The handoff pack in `context/` was removed once its contents were in `docs/holodesk/` and the root `CLAUDE.md`.
- Unify Holodesk and the engine (details in `docs/ARCHITECTURE.md`): **one engine service** that the HUD, MCP server and REST clients connect to; **Pydantic AI underneath** the engine's existing provider registry; **SQLite by default, MySQL opt-in**, with Alembic migrations. Existing work was committed first (`01eb46c`, `afb3826`, `4f7bf9c`).
- Architecture plan approved; start the migration steps.
- Naming: **Jarvis** is the main name everywhere, the desktop app included (`jarvis desktop`, HUD titled JARVIS). Holodesk appears only as subtext, such as the HUD's subtitle.

## Implementation choices in Phase 1 (2026-12-19)
- The waveform is synthetic by default; the microphone is opt-in (M key or `--mic`), reads a level only, and shows a red orb ring plus "MIC LIVE" while open.
- The glass panel is one custom shader (fill, scan lines, border, outer glow) rather than stacked blur effects, to keep integrated graphics at 60 fps. MultiEffect is used only for the clock glow.
- No Python runs on Qt's render thread (frame timing is queued to the GUI thread; Qt keeps its own logging): doing so deadlocked the app during `show()`.

## Plan-level choices made on research (2026-12-17)
- UI: PySide6 6.11 + Qt Quick/QML, MultiEffect + custom ShaderEffect shaders.
- Event bus: asyncio pub/sub with Pydantic event models; qasync bridges Qt and asyncio.
- Gestures: MediaPipe Hand Landmarker (Tasks API, LIVE_STREAM) + OpenCV, in a separate process, bounded queue of 2.
- Voice: openWakeWord, Silero VAD, faster-whisper, Piper or Kokoro.
- LLM layer: **Pydantic AI** (FallbackModel). **LiteLLM rejected**: its PyPI package was compromised in March and October 2026.
- Jobs: asyncio worker pool + SQLite (WAL) via aiosqlite; APScheduler 4 or small cron parser.
- Secrets: keyring. Memory: SQLite + sqlite-vec.
- Packaging: Nuitka + Inno Setup (Windows), DMG (macOS). Updates: tufup.
- Tooling: Python 3.12, uv with hashed lockfile.
- Connector order (superseded 2026-12-22 by PHASE4.md): Mock → Spotify → System → Calendar/Email → Rapido/redBus/Zepto hand-offs (deep link or phone QR). No browser automation unless owner opts in per connector.

## Research findings worth remembering
- Spotify dev mode (2026) needs a Premium account and caps apps at 5 users; Player endpoints remain.
- Rapido and redBus have no public consumer API (redBus B2B agent API only). Zepto only has an unofficial Playwright tool for Cafe.

## Open questions (none block Phase 1)
- Dedicated GPU? (decides whether Ollama fallback is usable.) The dev machine checked on 2026-12-18 has an NVIDIA RTX 3050 Laptop GPU plus Intel UHD integrated graphics; confirm it is the machine Holodesk will run on.
- ~~Spotify Premium?~~ No longer needed (2026-12-22: no Spotify API).
- ~~Calendar/email: Google, Microsoft or both?~~ Google (2026-12-22).
- ~~Monthly Gemini spend cap?~~ Rs 1,000 (2026-12-21).
- ~~Persona?~~ "sir", shown and spoken (2026-12-21).
- When Tamil?
- Just for the owner or for distribution (signing costs, Spotify quota)?
- ~~Private GitHub repo when coding starts?~~ Answered 2026-12-18: inside the existing Jarvis repo (one codebase since 2026-12-19).

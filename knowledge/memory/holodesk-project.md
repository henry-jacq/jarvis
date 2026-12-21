---
name: holodesk-project
description: "Jarvis desktop HUD (Holodesk subtext) + engine; unified-architecture plan approved 2026-12-19, all 6 steps done 2026-12-19; next is Holodesk Phase 2 after owner approval"
metadata:
  node_type: memory
  type: project
  originSessionId: 64e06695-06fb-478e-8ce0-bff5a006a71c
  modified: 2026-12-18T19:27:51.106Z
---

Holodesk (also called JARVIS) is the owner's Jarvis-style desktop assistant: PySide6/QML holographic HUD, webcam gestures, offline voice, Pydantic AI (Gemini primary, Ollama fallback), connectors, Nuitka installer. Its plan was written in a separate claude.ai session that did not know the Jarvis engine (`app/`, FastAPI + SQLAlchemy + MCP server) existed.

- 2026-12-18: owner kept it inside this repo and approved its plan.
- 2026-12-19: Phase 1 (UI shell) built; then merged into one codebase at the owner's request ([[single-codebase]]): `holodesk/` package next to `app/`, one uv/Python 3.12 env, tests in `tests/holodesk/`; `context/` deleted.
- 2026-12-19: owner-approved local commits (not pushed): `01eb46c` their runtime gap fixes, `afb3826` git_diff UTF-8 fix, `4f7bf9c` Holodesk Phase 1 + single codebase.
- 2026-12-19: owner asked to unify the HUD and the engine. Decisions: one engine service (`jarvis serve`) that HUD/MCP/REST connect to; Pydantic AI underneath the engine's existing provider registry; SQLite default, MySQL opt-in, Alembic. Plan written to `docs/ARCHITECTURE.md` (one `jarvis` package: kernel/engine/service/client/mcp/desktop; 6 migration steps).
- 2026-12-19: owner **approved the plan** and set naming: **Jarvis** is the main name everywhere (desktop app included), Holodesk only as subtext. Local commits: `c35b7aa` step 1 (one package), `4236b69` naming, `662fac9` step 2 (kernel: JARVIS_HOME, SQLite+Alembic, keyring secrets, thread-safe bus). `dc8bdf0` step 3 (Jarvis facade + domain events). Owner asked (2026-12-19) to run the remaining steps in parallel subagents: step 6 in its own worktree branch, step 4 in main, then step 5 split into MCP and HUD workers; the main session merges docs and branches.
- The repo's own `.env` still sets DATABASE_URL to MySQL, so the owner's setup stays on MySQL until they change it; don't edit their `.env` unasked. `docs/PROMPTS.txt` is the owner's untracked file: leave it out of commits.
- Source of truth: root `CLAUDE.md`, `docs/ARCHITECTURE.md`, `docs/holodesk/DECISIONS.md` (overrides the brief; update when the owner decides something), `docs/holodesk/PLAN.md`, `docs/holodesk/BRIEF.md`.

**Why:** The owner wants this work continued in the Jarvis repo with its context remembered across sessions.

**How to apply:** Continue `docs/ARCHITECTURE.md` steps in order, one commit each, tests green, marking each step done in the plan and logging it in `docs/changes/2026-12-19-unified-architecture.md`; all before Holodesk Phase 2. Ask before each Holodesk phase. Get answers to the DECISIONS.md open questions before the phase that needs them (Gemini spend cap before Phase 3; Spotify Premium and calendar provider before Phase 4; distribution before Phase 6). Owner details: [[user-profile]].

- 2026-12-19: all six architecture steps done (local commits up to `846825e`, not pushed): step 4 `2c76648` service+token+client, step 6 merge `34accc1` (Pydantic AI), step 5a merge `0cbc427` (MCP SDK client), step 5b merge `846825e` (HUD client + ConfirmToken). Next: ask the owner before Holodesk Phase 2 (gestures).
- 2026-12-19: owner approved the Phase 2 (gestures) plan `docs/holodesk/PHASE2.md` (commit `509d74f`, shared types in jarvis/desktop/gesture/types.py). Steps 1 (classifier) and 2 (capture process + wiring) built in parallel worktrees; steps 3-4 (recording fixtures, calibration, p95 latency and 10-min idle test) need the owner at the webcam. Never open the camera without the owner present and asking.
- 2026-12-19: Phase 2 steps 1-2 merged (`34fb693`) and tooling for steps 3-4 committed (`b596c7c`: --gesture-debug, --gesture-record, --gesture-bench; checklist in PHASE2.md). Waiting for the owner's webcam session; then tune gestures.toml against fixtures and bench results.
- 2026-12-21: owner's webcam is broken, so Phase 2 steps 3-4 (fixtures, calibration, bench) are DEFERRED until they fix it. Remind them and return to it when they say the webcam works (checklist in docs/holodesk/PHASE2.md). Owner asked to move on to Phase 3 (voice + LLM core) meanwhile; its plan needs approval before code.
- 2026-12-21: owner approved Phase 3 plan (docs/holodesk/PHASE3.md). Persona: address owner as "sir"; replies shown + spoken by default. Gemini cap and mic status unanswered (the combined question confused them; ask separately and plainly). Steps 1-2 (engine assistant, HUD command box/streaming/usage) need no mic or key.
- 2026-12-21: Gemini monthly cap = Rs 1,000 (owner unsure of their Gemini plan). Mic status unknown; owner to check (suggested: Windows Sound settings input test, or jarvis desktop --demo --mic). Voice steps wait for a confirmed mic.
- 2026-12-21: Phase 3 steps 1-2 merged (`79dece8`): engine assistant (persona sir, Intent agent Gemini->Ollama, router via facade, streamed AssistantReply, usage/cost, cap Rs 1000, jarvis ask) + HUD command box/reply/Usage panel. Fixed mock provider streaming. Next: voice steps 3-4 wait for mic confirmation; step 5 needs owner's GEMINI_API_KEY in keyring then pytest -m live_llm. Pre-existing bug: scheduler calculate_next_run ignores cron/timezone (offered fix).
- 2026-12-21: owner's GEMINI_API_KEY is in the keyring, FREE TIER (15 req/min; spend Rs 0). Live intent suite 20/20 on gemini-2.5-flash (`d80dcfc`), with 429/5xx retries added. Ollama NOT installed, so the fallback exit criterion is still open. Never ask the owner to paste keys in chat.
- 2026-12-22: Phase 3 voice code merged (`a539013`): wake word/VAD/whisper small.en/Piper, --voice, V, --get-voice-models (555 MB). Scheduler cron fixed (`ff4272a`). PENDING owner items: mic session (checklist in PHASE3.md), Ollama fallback test, webcam (Phase 2). Phase 3 code is complete; ask before Phase 4. hey_jarvis wake model is CC-BY-NC-SA (non-commercial).

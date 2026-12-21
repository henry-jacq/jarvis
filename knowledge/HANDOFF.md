# Jarvis: handoff (as of 2026-12-19)

## 1. What this project is

**Jarvis** is one codebase with two halves that are now unified:

- **The engine:** an agent runtime. Agents, workflows, jobs, schedules, memory, projects, conversations, LLM providers, tools gated by a permission engine, and an audit trail. It runs as one service (`jarvis serve`).
- **The Jarvis desktop app:** a holographic HUD named **Holodesk**, a Jarvis-style desktop assistant. PySide6/QML with glass panels, glow and particles at 60 fps. Webcam gestures are in progress; offline voice, a crisp persona, connectors and a Windows installer come later.

**Naming (owner decision):** "Jarvis" is the main name everywhere, desktop app included. "Holodesk" appears only as subtext, for example the HUD header reads **JARVIS** with "HOLODESK · Standing by" beneath it.

**The owner:** builds Jarvis; based in India (IST); develops on Windows 11 (Intel UHD plus an RTX 3050 Laptop GPU, 144 Hz panel); wants English voice first and Tamil later. The everyday services they want automated are Spotify, Rapido, redBus and Zepto.

## 2. Where the truth lives (read these)

| Document | What |
|---|---|
| `CLAUDE.md` | Layout, commands, working rules and hard rules (authoritative) |
| `docs/ARCHITECTURE.md` | The unified architecture. Approved 2026-12-19; all six migration steps done |
| `docs/changes/2026-12-19-unified-architecture.md` | What every architecture step changed, with behaviour changes |
| `docs/holodesk/BRIEF.md` | The owner's original brief (verbatim) |
| `docs/holodesk/DECISIONS.md` | Owner decisions and status; **overrides the brief** |
| `docs/holodesk/PLAN.md` | The seven-phase Holodesk plan: stack, roadmap, risks, open questions |
| `docs/holodesk/PHASE2.md` | The approved gesture-phase plan, its progress, and the owner's webcam checklist |
| `README.md` | User-facing usage, commands and test overview |

## 3. Layout and commands (summary; CLAUDE.md is authoritative)

```text
jarvis/
  kernel/    config (one Settings, JARVIS_HOME), db (SQLite WAL or MySQL), events, bus, secrets (keyring)
  engine/    facade.py (the one API), domain_events.py, agents/ workflows/ llm/ tools/ policy/ memory/ jobs/ ...
             migrations/ (Alembic: 0001 baseline, 0002 tool effects and on-screen approvals)
  service/   FastAPI app: REST v1, /api/v1/events WebSocket, token auth, single-instance lock
  client/    JarvisClient (typed HTTP client, async event stream), ensure_service(), DesktopClient
  mcp/       MCP server on the official SDK; 38 tools defined once in tools.py; a client of the service
  cli/       the `jarvis` command
  desktop/   the HUD: ui/ (QML, shaders, bridge), input/, config/ (themes, gestures.toml), gesture/, service_bridge.py
tests/       mirrors the package; no test needs a camera, mic, network or MySQL
knowledge/   this pack
```

Commands:
- `uv sync`, then `uv run pytest`
- `uv run jarvis serve | status | token | mcp | desktop [--demo] [--gestures] | db init/upgrade/seed/revision | secrets set/list/import/delete | worker | admin`

**Data folder:** `JARVIS_HOME`, by default `%LOCALAPPDATA%\Jarvis`. It holds:
- `jarvis.db` (SQLite);
- `jarvis.toml` (optional settings);
- `desktop.json` (HUD settings);
- `service.json` and `service.lock` (the running service);
- `models/` (the hand model);
- `logs/` (including gesture benchmark reports).

**Settings priority:** environment, then the repo `.env`, then `jarvis.toml`, then defaults.

**Secrets:** read only through `jarvis.kernel.secrets.get_secret`, which tries the OS keyring first, then the environment, then `.env` with a warning. The service token is `SERVICE_TOKEN` and the desktop pairing key is `DESKTOP_PAIRING_KEY`, both in the keyring.

## 4. Owner rules (must stay in force)

**Hard rules (verbatim from CLAUDE.md):**
- Any action that spends money, sends a message or cannot be undone needs explicit on-screen confirmation (a `ConfirmToken` only the UI confirmation sheet can mint).
- Never store payment details; never auto-complete a payment. Checkout ends in a hand-off.
- No secrets in code or plaintext files; API keys live in the OS keyring.
- No silent network calls: each connector's manifest lists the only hosts it may reach.
- Do not use LiteLLM (compromised on PyPI twice in 2026). Use Pydantic AI.
- Swiggy and Zomato are out of scope. Rapido, redBus and Zepto are hand-offs only; no browser automation unless the owner opts in per connector.

**Working rules:**
- **Plan first:** no production code for a Holodesk phase until the owner approves its plan. Phase 2 is approved; **ask before Phase 3**.
- **One phase at a time:** each phase ends runnable and demo-able, against PLAN.md's exit criteria.
- **Typed bus:** everything talks through the typed event bus. Gesture, voice and keyboard emit the same `InputEvent`s; gestures are never a dependency.
- **Theme:** token-driven, with no hard-coded colours in QML (a test checks this).
- **Persona:** lives in `jarvis/config/persona/jarvis.toml`, never hard-coded.
- **Qt render thread:** never run Python on it (no `DirectConnection` to `frameSwapped`, no Python Qt message handler); it deadlocks.
- **Facade:** surfaces (REST, MCP, CLI) call only `jarvis.engine.facade.Jarvis`. Add a facade method when a surface needs something new.
- **Single codebase:** no nested sub-projects (no second pyproject, lockfile, venv or test suite).
- **Dependencies:** add them with `uv add`; never hand-edit `uv.lock`.
- **Models and migrations:** after an ORM model change, run `jarvis db revision -m ...` and review the result; a test fails on drift.

**Git and docs habits (owner preferences):**
- Commits use Conventional Commits with a scope, a bullet body and a test-status line.
- **Never** add Co-Authored-By or "Generated with Claude Code" lines.
- Commits stay local; don't push unless asked.
- Significant changes get a summary in `docs/changes/YYYY-MM-DD-<slug>.md`, included in the related commit.
- `docs/PROMPTS.txt` is the owner's untracked file: **never commit it**. Stage files explicitly; avoid `git add -A docs`.
- Don't edit the owner's `.env` unasked. Don't stop processes you didn't start.
- **Never open the webcam (or the mic)** unless the owner is present and asks.

## 5. History (local commits on `main`, not pushed)

| Commit | What |
|---|---|
| `01eb46c` | The owner's runtime gap fixes (17) |
| `afb3826` | fix(tools): decode git_diff output as UTF-8 |
| `4f7bf9c` | Holodesk Phase 1 (UI shell) and the merge into one uv / Python 3.12 codebase |
| `e48047d` | Architecture plan (`docs/ARCHITECTURE.md`) |
| `c35b7aa` | Step 1: `app/` and `holodesk/` merged into one `jarvis` package; the `jarvis` CLI |
| `4236b69` | Naming: the desktop app is Jarvis, with Holodesk as subtext |
| `662fac9` | Step 2: kernel (JARVIS_HOME, SQLite by default with Alembic, keyring secrets, thread-safe bus) |
| `dc8bdf0` | Step 3: the `Jarvis` facade; domain events published after commit |
| `2c76648` | Step 4: the service (events WebSocket with replay, token auth, 127.0.0.1, single-instance lock, `jarvis.client`) |
| `34accc1` | Step 6 merge: LLM providers on Pydantic AI, native tool calling, LangGraph and LangChain removed |
| `0cbc427` | Step 5a merge: MCP on the official SDK as a service client |
| `846825e` | Step 5b merge: HUD as a service client, tool effects, on-screen-only approvals with ConfirmToken, confirmation sheet |
| `509d74f` | Phase 2 plan approved, plus the shared gesture types |
| `0374b24` | Phase 2 step 1 merge: features, One Euro filter, `gestures.toml`, the rule-based classifier with an armed state |
| `34fb693` | Phase 2 step 2 merge: MediaPipe capture process, gesture source, pinned model download, `--gestures`, `G`, CAM LIVE |
| `b596c7c` | Phase 2 tooling: `--gesture-debug`, `--gesture-record`, `--gesture-bench`, fixture replay tests, owner checklist |

**Last test status:** 390 passed, 1 skipped (the fixture replay, until recordings exist). The HUD benchmark runs at about 130 to 145 fps (target 60).

## 6. Where things stand and what's next

**Now:** Phase 2's webcam steps are **deferred (2026-12-21): the owner's webcam isn't working.** Come back to them once it's fixed. Phase 3 is being planned meanwhile. The webcam checklist, for when it works, The checklist is in `docs/holodesk/PHASE2.md` → "Owner session checklist":
1. `uv run jarvis desktop --get-gesture-model`
2. `uv run jarvis desktop --gestures --gesture-debug` (try it)
3. `uv run jarvis desktop --gesture-record NAME` for 13 fixtures (`--gesture-record-list` shows them)
4. `uv run jarvis desktop --gesture-bench 60` (target: frame → event p95 under 50 ms, 70 ms accepted)
5. `uv run jarvis desktop --gesture-bench 600 --idle` (target: under 5% of 10-second windows with a false trigger)

**Then:**
- **Phase 2 step 4:** tune `jarvis/desktop/config/gestures.toml` against the recorded fixtures (`tests/desktop/gesture/fixtures/`, replayed by `test_fixtures.py`) and the bench reports in `%LOCALAPPDATA%\Jarvis\logs\`. Record the numbers in PHASE2.md and DECISIONS.md, then close Phase 2.
- **Expected tuning risks (from the classifier author):**
  - a relaxed hand scores close to a fist, so `fist_enter` and `curled_ratio` may need raising;
  - the palm-facing sign is unverified (`require_palm_facing` is off);
  - filter lag puts WAKE about 0.3 to 0.7 s after the pose starts;
  - the pinch and point thresholds come from synthetic hands;
  - swipe distance 0.25 in 0.4 s may be hard on a wide-angle camera;
  - `drag_start` may be too sensitive.

**After Phase 2:** ask the owner before Phase 3 (voice and LLM core). Open questions from PLAN.md and DECISIONS.md, each to be answered before the phase that needs it:
- **Gemini monthly spend cap:** before Phase 3.
- **Persona:** "Sir" or the owner's name, and spoken or shown replies.
- **Tamil timing.**
- **Spotify Premium, and Google or Microsoft calendar and email:** before Phase 4.
- **Distribution and code signing:** before Phase 6.
- **Private GitHub repository.**

**Known loose ends from the architecture upgrade:**
- **The owner's `.env`** still sets `DATABASE_URL` to MySQL and `HOST=0.0.0.0`, so their setup stays on MySQL and the service listens on all interfaces (still behind the token). Recommend removing those lines; don't edit the file unasked.
- **The `/docs` page** doesn't send the service token.
- **`jarvis service start|stop|status`** was not built; `ensure_service` and `jarvis status` cover the need.
- **Out-of-process workers** (`jarvis worker`) don't stream their events to the service bus.
- **Repeated `JobUpdate`s:** the same state can repeat across commits.
- **The pairing key** sits in the user's keyring, so the on-screen guarantee covers API and MCP callers, not malware running as the same user.

## 7. Key design facts (so later work fits)

**Facade and events:**
- `Jarvis(db)` wraps one session; `Jarvis.open()` is a context manager. A missing record raises `NotFound`, which the service maps to 404.
- Domain events (`ExecutionUpdated`, `ApprovalRequested`/`Resolved`, `ScheduleFired`, `MemoryChanged`, and `JobUpdate` shared with the HUD) are built in SQLAlchemy `after_flush` and published in `after_commit` on `domain_events.bus` with `emit_threadsafe`. Nothing is published after a rollback.

**Event wire format:** `{"type", "data"}` via `event_to_json` / `event_from_json` in `jarvis.kernel.events`. `/api/v1/events?after=<id>` replays the history.

**ConfirmToken:**
- Tools declare an `effect`: `none`, `spend`, `message` or `irreversible`. Anything else always needs review and is flagged `on_screen_only`.
- The desktop proves pairing with an HMAC of the approval id. `POST /api/v1/approvals/{id}/confirm-token` then mints a single-use, two-minute token held in memory.
- Approving needs `X-Jarvis-Confirm`, checked in the facade; otherwise 403. Rejecting needs no token.

**LLM layer:**
- Pydantic AI models sit behind the unchanged registry, with `FallbackModel` via `LLM_FALLBACK_PROVIDER`. Native tool calls go through `ToolRegistry.execute_tool` and the permission engine, the same as `TOOL:` lines.
- Ollama is reached through `/v1`. Set `"native_tools": false` for models without tool support.
- `httpx2` is a legitimate shared dependency of the official SDKs.

**Gestures:**
- The capture runs in a spawned process (OpenCV CAP_DSHOW plus the MediaPipe HandLandmarker in LIVE_STREAM mode) and feeds the source through a drop-oldest queue of 2. The classifier is pure Python and deterministic (it uses frame timestamps).
- Only WAKE fires until the HUD is armed. It stays armed for 8 s after the last gesture.
- Swiping to the user's own left goes to the next panel; the classifier un-mirrors x.
- **Model:** `https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task`, SHA-256 `fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1`, 7,819,105 bytes. It is downloaded only by `--get-gesture-model`.
- `mediapipe` 1.5.0 brings `opencv-contrib-python`, so don't add `opencv-python-headless`: both install `cv2`. A cold import takes about 9 s.

## 8. Lessons learned (gotchas)

**Environment:**
- Run `unset VIRTUAL_ENV` before `uv run` in Git Bash, or uv may pick the wrong environment.
- **Git Bash `/tmp`** is not `C:/tmp` for Python; use drive paths such as `C:/...` inside scripts.

**Qt:**
- **PySide6 singletons:** `qmlRegisterSingletonType` rejects `functools.partial`, so use plain provider functions.
- **Shader test:** the reserved-word test strips `//` comments; a word like "output" in a comment once tripped it.

**Engine and FastAPI:**
- **FastAPI 0.168:** `app.routes` contains `_IncludedRouter`. Inspect routes with `app.openapi()["paths"]`.
- **Bus `drain()`:** it once spun forever, because awaiting already-finished tasks never yields. Fixed; keep the done-task pruning.
- **`load_dotenv()` at import** copies every `.env` key into `os.environ` and into child processes. It was removed; Settings and secrets read `.env` directly.
- **Agent worktrees:** `isolation: worktree` subagents have sometimes started on a stale commit (`8a6cdd3`). Tell them to check `git log -1` and `git reset --hard <base>` first.
- **Merging parallel branches:** `pyproject.toml` conflicts are usually "keep both lists". Then `git checkout --ours uv.lock` and run `uv lock`; never merge the lockfile text by hand.
- **Running pytest** for longer than 10 minutes in the foreground means a hang. Run files individually with `timeout` to find it.

# One codebase: Holodesk merged into Jarvis, backend moved to uv

**Date:** 2026-12-19

At the owner's request, Holodesk is no longer a sub-project with its own `pyproject.toml`, lockfile, virtualenv, tests and docs. The repo is now one codebase with one environment and one test suite, and the original handoff folder `context/` is gone. All 186 tests pass on Python 3.12: 59 backend, 127 Holodesk.

## Layout

| Before | After |
|---|---|
| `holodesk/src/holodesk/` | `holodesk/` (package next to `app/`) |
| `holodesk/tests/` | `tests/holodesk/` |
| `holodesk/scripts/build_shaders.py` | `scripts/build_shaders.py` |
| `holodesk/docs/` (brief, decisions, plan) | `docs/holodesk/` |
| `holodesk/CLAUDE.md`, `holodesk/README.md` | merged into the root `CLAUDE.md` and `README.md` |
| `holodesk/pyproject.toml`, `holodesk/uv.lock`, `requirements.txt` | root `pyproject.toml` and `uv.lock` |
| root `conftest.py` (kept the two test suites apart) | removed |
| `context/` (handoff pack) | removed; every file in it was already copied, verified byte for byte |

## Toolchain change for the backend

One environment needs one Python and one dependency list, so the agent runtime moved with Holodesk to the toolchain in the approved Holodesk plan:

- **uv instead of pip:** `uv sync` builds `.venv` from the hashed `uv.lock`. `requirements.txt` is deleted; its dependencies are in `pyproject.toml` with the same lower bounds (pydantic raised to `>=2.9` for Holodesk).
- **Python 3.12 instead of 3.11.**
- **Newer resolved versions:** the fresh lock resolves newer releases than the old `venv/` had, for example SQLAlchemy 2.1.10 (was 2.0.52), FastAPI 0.168 (was 0.141) and LangGraph 1.3.5 (was 1.2.11). The backend tests, imports, admin CLI and MCP server module all work on them.
- **Commands:** now `uv run python main.py`, `uv run python mcp_server.py`, `uv run pytest`, `uv run holodesk`.
- **Packaging:** `pyproject.toml` builds `app` and `holodesk` as modules of one `jarvis` project (`uv_build`), which also installs the `holodesk` command.
- **LiteLLM check:** the lockfile contains no LiteLLM.

## Cleanup

- **Old environments deleted:** the Python 3.11 pip `venv/` and the `holodesk/.venv` left by the sub-project layout. No Claude Desktop config on the dev machine pointed at `venv/`. Any config set up from the old README should point `command` at `D:\Playground\Jarvis\.venv\Scripts\python.exe`.

## Bug fixed along the way

The built-in `git_diff` tool (`app/runtime/tools/builtin.py`) decoded `git diff` output with Windows' default cp1252 encoding. Diffs containing certain UTF-8 characters (the arrows in the README's key table, for example) raised a decode error in the reader thread, `stdout` came back empty, and the tool reported "No changes detected." even when there were changes. It now decodes as UTF-8 with `errors="replace"`, and `tests/test_builtin_tools.py` covers it with arrows, emoji and Tamil text. `scripts/build_shaders.py` got the same fix. All 186 tests pass with no warnings.

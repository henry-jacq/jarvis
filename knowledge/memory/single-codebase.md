---
name: single-codebase
description: "Owner wants the Jarvis repo as one codebase; never create nested sub-projects with their own pyproject, lockfile, venv or tests"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 64e06695-06fb-478e-8ce0-bff5a006a71c
  modified: 2026-12-18T19:07:24.177Z
---

Keep the Jarvis repo as a single codebase: one `pyproject.toml`, one `uv.lock`, one `.venv`, one `tests/` tree, one `docs/` tree, one root `CLAUDE.md` and `README.md`. New features go in as packages or modules inside it, not as nested sub-projects.

**Why:** On 2026-12-19 the owner rejected the `holodesk/` sub-project I had set up (its own pyproject, lockfile, venv, tests, docs, CLAUDE.md) with "dont keep another sub project for holodesk here, merge everything into single codebase", and had it merged, even though the merge moved the backend from pip/Python 3.11 to uv/Python 3.12.

**How to apply:** When adding something big (a new app, a later Holodesk phase, a tool), put it in the existing environment and test suite and add dependencies with `uv add`. If isolation really seems necessary, ask first instead of creating a separate project. Related: [[holodesk-project]].

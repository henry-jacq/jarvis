---
name: commit-message-style
description: "User's commit format — Conventional Commits with optional scope, bullet-list body for larger changes"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 0a2dfff4-54cc-4092-8dc4-c4750544fca5
  modified: 2026-11-30T19:11:17.949Z
---

Commit messages use Conventional Commits: `type(scope): lowercase summary` (types seen: feat, docs; scopes like mcp, core, workflows, llm). Larger changes get a short intro line, a `- ` bullet list of what changed, and a closing line about test status (e.g. "All 32 tests pass."). No attribution trailers — see [[no-commit-attribution]].

**Why:** Matches the user's existing git history, which they pointed me to as the reference format.

**How to apply:** Check `git log` briefly if unsure, then follow this shape; keep commits local unless asked to push.

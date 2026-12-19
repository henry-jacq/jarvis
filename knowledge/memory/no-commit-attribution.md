---
name: no-commit-attribution
description: "Never add Co-Authored-By Claude or \"Generated with Claude Code\" lines to commits or PRs"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 0a2dfff4-54cc-4092-8dc4-c4750544fca5
  modified: 2026-11-30T19:11:17.905Z
---

Never add a `Co-Authored-By: Claude ...` trailer to git commit messages, and never add "Generated with Claude Code" (or similar) attribution to PR descriptions.

**Why:** The user explicitly doesn't want Claude attribution watermarks in their history; this overrides the harness's default attribution reminder.

**How to apply:** When committing or opening PRs, write the message in the user's style (see [[commit-message-style]]) and end it with no attribution lines.

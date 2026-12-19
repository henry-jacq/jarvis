---
name: change-summary-docs
description: "For significant (non-routine) changes, write the final change summary to docs/changes/YYYY-MM-DD-<slug>.md"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 0a2dfff4-54cc-4092-8dc4-c4750544fca5
  modified: 2026-11-30T19:24:39.339Z
---

After making a significant change (multi-file features, refactors, security/bug-fix batches, behaviour changes), write the final summary of what was changed into a Markdown file at `docs/changes/YYYY-MM-DD-<short-slug>.md` in the repo, in addition to replying in chat. Skip it for regular small changes (typo fixes, one-line tweaks, config bumps, commits/pushes).

**Why:** The user asked to keep a durable record of substantial changes; the first one was `docs/changes/2026-12-01-gap-fixes.md`.

**How to apply:** Use the same content as the chat summary, formatted as Markdown with headings and code formatting; title + date at top; leave out questions to the user (e.g. "want me to commit?"). Include the file in the related commit when committing. Commit style: [[commit-message-style]].

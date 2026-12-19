# Knowledge pack

A snapshot of everything Claude Code knew about this project as of 2026-12-19, kept so the context can be restored in a later session or on another machine.

| File | What |
|---|---|
| `HANDOFF.md` | Full working context: project state, owner decisions, rules, commit history, open items, lessons learned. **Read this first.** |
| `memory/` | Verbatim copies of Claude Code's auto-memory files for this repo (`MEMORY.md` is the index). |

## Restoring

1. **Memory:** copy `knowledge/memory/*.md` into Claude Code's memory folder for this repo:
   `%USERPROFILE%\.claude\projects\D--Playground-Jarvis\memory\`
   The folder name follows the repo path. If the repo lives elsewhere, the name changes; look for the folder under `.claude\projects\` that matches.
2. **Context:** in a new session, ask Claude to read `knowledge/HANDOFF.md`, `CLAUDE.md` and the documents HANDOFF.md points to.
3. **Refresh:** this is a snapshot. When the project moves on, ask Claude to refresh this folder.

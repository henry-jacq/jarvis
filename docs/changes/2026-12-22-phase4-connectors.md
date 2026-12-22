# Phase 4: connectors

**Date:** 2026-12-22

Jarvis can now act outside itself: volume, apps, files, music, calendar, email, and hand-offs to redBus, Zepto and Rapido. The code for steps 1 to 5 of `docs/holodesk/PHASE4.md` is done. Step 6, the run with real accounts and players, needs the owner.

## What you can ask for

| Connector | Actions | Waits for the confirmation sheet |
|---|---|---|
| System | Volume, open an app, find a file, open a file | No |
| Media | Play, pause, next, previous, what's playing, open a saved playlist | No |
| Calendar | List events, find free time, add an event | Adding an event |
| Email | List, search and show mail, send, reply | Sending and replying |
| redBus, Zepto, Rapido | Open the site, or show a QR code for the phone | No: you book and pay there |

Try one from the command line with `uv run jarvis connectors list`.

## How it stays safe

- **One path for every action.** The assistant, agents, CLI, REST and MCP all go through the facade. An action that sends or can't be undone becomes a request that only the desktop's confirmation sheet can approve. It runs once and expires after 15 minutes.
- **The sheet shows everything:** full addresses, subject, whole body, or the event's date, time and length.
- **Only listed hosts.** `jarvis/kernel/net.py` refuses any host that isn't in the connector's manifest, redirects included.
- **Private results stay on this PC.** Mail, calendar, files and now playing never reach a cloud model, chat history, the audit log, MCP clients or the event replay log. A test plants a marker and checks each place.
- **Sign-in** uses Google's page in the browser. Refresh tokens live in the OS keyring, one per connector.

## Database

Migration `0004` adds `preview` and `expires_at` to approval requests. It is applied when the service starts.

## Behaviour that changed along the way

- **Memories are sent to Gemini only on a clear yes.** Values such as "off" or "FALSE" in `assistant.send_memories` used to show as Off in the HUD while memories were still sent.
- **Approvals aren't missed while the HUD reconnects,** and old events are no longer replayed.
- **Disconnecting one Google connector signs the other out,** because Google ends every sign-in for a project at once.
- **Agents can't use private or confirmation-needing actions,** and a policy of `"*"` doesn't include connectors.

## Not checked yet

- Nothing has run against a real Google account, player, redBus page or phone. The checklist is in `PHASE4.md`.
- The HUD's frame rate with the new panels hasn't been measured on real graphics.

## Known issues, older than this phase

- The first question after the service starts takes about 4 seconds longer, while the AI libraries load.
- A tool approval that was already answered can flash up briefly when the HUD starts.

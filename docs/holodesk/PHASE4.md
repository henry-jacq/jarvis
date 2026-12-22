# Phase 4 plan: connectors

Status: **approved by the owner on 2026-12-22**, with its order and new dependencies. Owner answers: Windows media controls instead of Spotify's API; Google for both calendar and email. It refines Phase 4 of `PLAN.md` for the architecture in `docs/ARCHITECTURE.md`.

Still open from earlier phases, and not blocked by this one: the webcam session (Phase 2), the mic session and the Ollama fallback check (Phase 3).

## Changelog

- **2026-12-22:** Steps 1 to 5 are built. Added the Google setup steps and the owner's checklist.
- **2026-12-22:** Plan approved.

## Goal and exit criteria

Jarvis can do things outside itself: change the volume, open an app, control music, read and add calendar events, read and send email, and hand you over to redBus, Zepto or Rapido.

- **Contract:** every connector passes the same contract tests against made-up fixtures. No real mail or calendar data is ever stored in the repo.
- **Confirmation:** a test walks every manifest and proves that no action that spends, sends or can't be undone runs without a ConfirmToken from the desktop sheet.
- **Network:** a connector's request to a host outside its manifest is refused, redirects included.
- **Privacy:** a marker string planted in fake email and calendar data never appears in anything sent to a cloud model.
- **Live check:** the owner runs a short checklist once per connector.

## What changed since the original plan (checked 2026-12-22)

**1. Spotify's API can't be used for Jarvis.** `PLAN.md` put Spotify first. Its [developer policy](https://developer.spotify.com/policy), effective 7 January 2027, says: "Do not create an agent or assistant (including any AI agent or AI assistant) or any SDA that enables a user to control Spotify with their voice, eyes, haptics, or any other gesture or biological output". Jarvis is an AI assistant with voice and gesture control. The same policy bars alarm features, which "play my focus playlist at 9" resembles, and feeding Spotify content into an AI model. The API also [needs Premium](https://developer.spotify.com/personal/documentation/web-api/concepts/access-tiers.md).

The replacement is a **Media** connector that uses Windows' own media controls, the ones behind the keyboard's play and pause keys. It works with whichever player is running, needs no developer account, and makes no network calls. Spotify's developer policy covers apps built on its developer platform, which this isn't; that is our reading, not legal advice.

**2. Email and calendar data must stay away from free-tier Gemini.** The owner's key is on the free tier. [Google's terms](https://aistudio.google.com/docs/terms) say it may use free-tier content to improve its products, that "human reviewers may read, annotate, and process your API input and output", and "Do not submit sensitive, confidential, or personal information to the Unpaid Services." India isn't among the regions exempted from this. With billing turned on, prompts aren't used to improve products.

This already applies to Phase 3: what the owner types or says (as text), recent conversation turns and saved memories go to Gemini.

**3. Google now has a "Personal" app type.** [Google says](https://support.google.com/cloud/answer/15549945) personal apps "do not require OAuth app verification", skip the unverified-app warning, and avoid the 7-day sign-in expiry that test apps have. Only the account that created the app can use it, which fits. It must be chosen when the project is created. Step 4 starts by confirming this in Google's console.

**4. Rapido, redBus and Zepto publish no link format that we could find.** Zepto's search link is known only from third parties, redBus's isn't documented, and nothing was found for Rapido, on the web or as an app link. These stay simple hand-offs, and each link is tested by hand before it ships.

## The connectors

| Connector | What it does | Needs confirmation | Needs from the owner |
|---|---|---|---|
| **Mock** | One fake action per effect, for tests and `--demo` | As its fake effects say | Nothing |
| **System** | Volume and mute; open an installed app; find and open a file | No (nothing here deletes, moves or closes) | Nothing |
| **Media** | Play, pause, next, previous, what's playing; open a saved playlist link | No | Playlist links to save |
| **redBus, Zepto, Rapido** | Open the site or app page in the browser, or show a QR code for the phone | No: the owner books and pays there | Nothing |
| **Calendar** (Google) | List events, find free time, add an event | Adding an event | Google sign-in |
| **Email** (Gmail) | List, search and show mail; send and reply | Every send | Google sign-in |

**Limits, on purpose:**
- **System** opens only apps found in the Start menu, matched by name, with no arguments. File search covers Documents, Downloads and Desktop, and it won't open programs or scripts.
- **Media** can't yet promise "play this playlist" in one go. Opening a playlist link may only show it, and play may resume the previous track. Step 2 tests this with the real app; if it's unreliable, Jarvis opens the playlist and says so.
- **Calendar** doesn't invite guests, edit or delete.
- **Email** has no attachments, forwarding or deleting.
- **Rapido** can't be pre-filled with pickup or drop.

## How it works

**Contract.** Each connector lives in `jarvis/engine/connectors/<name>/` and provides `authenticate()`, `search()`, `act()` and `status()`, plus a manifest:
- **identity:** id, name and tier (`local`, `api` or `deeplink`);
- **actions:** each with an input schema and an effect (`none`, `spend`, `message` or `irreversible`);
- **hosts:** the only ones it may contact, and separately the only sites it may open in the browser;
- **private data:** which results count as private.

Connectors are registered in code. Loading third-party plugins waits for Phase 7.

**Every action takes one path.** The assistant, agents, CLI, REST and MCP all go through one new facade method:
- **Effect `none`:** it runs at once and is written to the audit log.
- **Anything else:** it creates an execution with a pending approval, reusing the existing approval flow and ConfirmToken.
- **Expiry:** an unanswered request expires after 15 minutes, so an old email can't be approved by accident.
- **No automatic retries for these actions.** If a send times out, Jarvis says it may have gone and to check Sent, rather than risk sending twice.
- **Unknown actions fail closed.** Today a tool that isn't registered counts as effect `none`; for connectors it will be refused.

**The sheet shows everything.** It now shows arguments as one line cut at 160 characters, which is too little for an email. Connector actions get a full preview: recipients with their complete addresses, subject and whole body, or an event's date, time and length.

**Network.** `jarvis/kernel/net.py` is the only HTTP client connectors may use. It allows HTTPS to the manifest's hosts, checks every redirect, and logs host, path and status, never contents.

**Sign-in.** Connect in the HUD opens Google's page in the browser; the answer returns to a temporary local address (PKCE). The refresh token goes into the OS keyring; access tokens stay in memory. Calendar and Email sign in separately, each with only its own permissions. Disconnect revokes and deletes the token. Google ends every sign-in for a project at once, so disconnecting one of them signs the other out too, and the panel says so.

**Private data stays local.** Email, calendar, file and now-playing results are marked private:
- They're shown in the HUD, and spoken by the local voice, without going through a model.
- They're left out of chat history, memory suggestions and prompts. Today an action's outcome can be stored as chat history and sent with the next question; step 1 fixes that.
- Agents can use private tools only on a provider the owner has allowed for private data. The default is Ollama only, so "summarise my email" waits for Ollama or paid Gemini.
- An agent policy of `"*"` doesn't include private tools; they must be named.
- MCP clients such as Claude Desktop don't receive private results.

**Mail is untrusted text.** An email can contain instructions aimed at an AI. If a model is ever allowed to read mail, that run gets no tools that act.

**Your own words still go to Gemini.** "Email Priya that I'll be late" is understood by Gemini, as every request is now. Step 1 adds a Settings switch that stops saved memories being sent; it stays as it is today unless the owner changes it.

## Assistant and HUD

- **Intents:** `connector.request` is replaced by specific ones for volume, opening apps and files, media, calendar, email and hand-offs. The live Gemini suite grows from 20 to about 35 phrases and must still pass in full.
- **Finding people:** "Priya" is looked up in saved memories and past mail headers, locally. If there's more than one match, Jarvis asks. The full address is always on the sheet.
- **Connectors panel:** real status, Connect and Disconnect, and each connector's recent activity.
- **Results:** a list view for events and mail, and a QR card for hand-offs.

## Steps (one commit each, tests green)

1. **Foundation:** contract, registry, `net.py`, the single action path, full previews on the sheet, the private-data rules, the mock connector and the live Connectors panel.
2. **System and Media.**
3. **Hand-offs:** redBus, Zepto and Rapido.
4. **Google sign-in and Calendar.**
5. **Email.**
6. **Exit run** with the owner, results recorded here.

### Progress

- **Step 1, done (2026-12-22):** every caller shares one action path, and anything that spends, sends or can't be undone waits for the confirmation sheet, which shows the whole request. Private results stay out of models, chat history, MCP clients and the event replay log. The HUD has live connectors, result cards, QR codes and a switch for sending memories to Gemini. 
- **Step 2, done (2026-12-22):** System sets the volume, opens installed apps and finds and opens files. Media controls whichever player is running and opens saved playlist links. Files that could run something (programs, scripts, old Office formats, HTML, archives) are never opened.
- **Step 3, done (2026-12-22):** redBus opens with the route and date filled in for 32 cities; other places open the home page. Zepto and Rapido open their home pages. The redBus link format comes from search results and hasn't been tried on the real site.
- **Step 4, done (2026-12-22):** Google sign-in, then listing events, finding free time and adding an event after confirmation. Main calendar only, up to 31 days at a time.
- **Step 5, done (2026-12-22):** listing, searching and showing mail; sending and replying after confirmation. A send is tried once and never repeated.
- **Not checked yet:** everything above was tested against pretend services only. Step 6 is the first run with real accounts, players and sites.
- **Stricter than planned:** agents can't use private or confirmation-needing actions at all, not even on Ollama, and connector actions must be named in a policy (`"*"` covers builtin tools only).

Steps 1 to 3 need no accounts. Tests never change the real volume, open real apps, use the network or touch the real keyring.

## New dependencies

All resolve on Python 3.12 for Windows (checked, not installed) and would be Windows-only where they apply:
- `pycaw` for volume; it brings `comtypes` and `psutil`.
- `winrt-Windows.Media.Control` and three small companion packages for media controls.
- `segno` for QR codes.

Google is called directly over HTTPS, so its large client library isn't needed.

## Setting up Google (once, about ten minutes)

Based on Google's setup pages as of 2026-12-22. Button names may differ slightly.

1. Open <https://console.cloud.google.com/auth/overview/personal> with the Google account Jarvis should use, and let it create a **new** project. Personal mode can't be added to a project later.
2. Choose **Desktop app** as the application type and accept the terms.
3. Copy the **client ID** and **client secret** before closing the page. Google never shows the secret again.
4. In the project's API Library, enable **Google Calendar API** and **Gmail API**.
5. Save both values in the Windows keyring. Each command asks for its value:

   ```powershell
   uv run jarvis secrets set GOOGLE_CLIENT_ID
   uv run jarvis secrets set GOOGLE_CLIENT_SECRET
   ```

6. In the HUD, open **Connectors**, choose **Calendar**, then **Connect**, and finish in the browser within five minutes. Tick every permission box. Do the same for **Email**.

A sign-in unused for six months stops working, and changing the Google password ends the Email one. Connect again if that happens.

## Step 6: the owner's checklist

Say or type each line, and note what went wrong, if anything.

**No account needed**

- [ ] Start music in any player, then: "pause the music", "play", "skip this song", "what song is this?"
- [ ] "Remember that my focus playlist is" and paste its link. Then "put on my focus playlist". Does it play, or only open?
- [ ] "Set the volume to 40", then "mute".
- [ ] Open one ordinary app and one app from the Microsoft Store.
- [ ] Find a file in Documents, then open it.
- [ ] "Find me a bus from Chennai to Madurai on Friday". Are the route and date right?
- [ ] A bus from a small town. It should open redBus's home page.
- [ ] Open `https://www.zepto.com/search?query=milk` in a browser. If it shows milk, Jarvis can search Zepto for you instead of opening the home page.
- [ ] "Get milk from Zepto" and "get me a Rapido". Does the QR code open on your phone?

**After Google is set up**

- [ ] "What's on my calendar today?" and "when am I free tomorrow?"
- [ ] Add an event. Check that the sheet shows the right date, time and length, then check Google Calendar.
- [ ] "Any new emails?", then open one with pictures and formatting.
- [ ] Send a mail to yourself. Reject the first request and approve the second; only one should arrive.
- [ ] Reply to someone who uses Outlook, and check that it lands in the same thread.
- [ ] Email a name that matches two people. Jarvis should ask which one.
- [ ] Disconnect Email. Calendar should also show as signed out.

## Not in this phase

Spotify's API, browser automation, payments of any kind, deleting or moving files, closing apps, email attachments, calendar guests, Microsoft accounts and third-party plugins. Reliable routines and retry timing are Phase 5.

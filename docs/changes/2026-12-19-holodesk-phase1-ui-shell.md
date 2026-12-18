# Holodesk Phase 1: the UI shell

**Date:** 2026-12-19

The Holodesk handoff pack now lives in the repo, and Phase 1 of its plan is built. Phase 1 is a runnable holographic HUD with no camera, microphone, LLM or network. It meets all three exit criteria on the dev laptop, and all 127 new tests pass alongside the backend's 57.

## Where things went

Holodesk is part of the one Jarvis codebase (see `2026-12-19-single-codebase.md`):

- **`holodesk/`** is the package, next to the agent runtime in `app/`. It shares the repo's `pyproject.toml`, `uv.lock` and `.venv`, and imports nothing from `app/`.
- **`tests/holodesk/`** holds its tests; **`scripts/build_shaders.py`** recompiles its shaders.
- **`docs/holodesk/`** holds the brief, decisions and plan from the owner's handoff pack. They record the plan's approval on 2026-12-18, Phase 1's status and the implementation choices made during it. The root `CLAUDE.md` carries the pack's working rules and hard rules.

## What Phase 1 does

- **Orb and panel:** a frameless, translucent window. Collapsed, it is just the holographic orb (plasma core, rim, rotating ring); click or Space opens the glass panel around it. The orb stays on the same spot of the screen while the window grows and shrinks. It is draggable, can be pinned on top, zooms, and clamps to the screen.
- **Look:** one custom shader draws the glass panel: translucent fill, scan lines with a travelling band, border and outer glow. There are drifting particles, a scrolling waveform and a glowing clock.
- **Panels:** Home (clock, status cards, quick actions, activity feed), Jobs, Connectors and Settings. Jobs, connectors and notices come from a keyboard-driven mock source and are labelled as demo data. Swiggy and Zomato are absent; Rapido, redBus and Zepto show as hand-offs.
- **Event bus:** keyboard, clicks and the mock source all publish typed events on one asyncio bus. Keys map to the same `InputEvent` vocabulary gestures and voice will use: wake, select, swipe, move, dismiss, zoom and focus.
- **Theme tokens:** every colour, radius, glow, timing and size comes from `config/themes/*.toml`, validated by pydantic. Edits hot-reload; a broken edit keeps the last good theme and says why. Two themes ship: Holodesk Blue and Holodesk Ember. A test fails if any QML file contains a colour literal.
- **Microphone:** opt-in only (M or `--mic`). It reads a level for the waveform, never records, and shows a red ring and "MIC LIVE" while open. Otherwise the waveform is synthetic.
- **Benchmark:** `--benchmark N` tours every transition and prints frame timing as JSON.

## Exit criteria

- **60 fps on integrated graphics:** met. Qt chose Intel UHD over the RTX 3050 (Direct3D 11, threaded render loop, DirectComposition transparency). A 10 s benchmark averaged 142.8 fps (vsync-locked at 144 Hz) with a p95 frame time of 10.5 ms and 0.14% of frames over budget.
- **Swapping the theme file restyles everything:** met. Rendering both themes changed every colour, radius and font, and a test checks a bound shader colour changes on swap.
- **Every panel transition works from the keyboard:** met. Tests drive the real QML through every panel, and real key events through `Keys.onPressed`.

## Problems found and fixed while building

- **Deadlock on startup:** a Python Qt message handler and a `DirectConnection` frame-timing slot ran Python on Qt's render thread. The app hung during `show()`. Neither runs there now: frame ticks are queued to the GUI thread, and Qt logs to stderr itself. A rule for this is in the root `CLAUDE.md`.
- **Shader compile error:** `active` is a reserved word in GLSL and broke the orb shader; the uniform is now `listen`, and a test guards against reserved names.
- **Square around the orb:** while listening, the orb's glow didn't reach zero at the item edge, leaving a faint square; it now fades out before the edge.
- **Panel bleed:** the neighbouring panel showed a one-pixel sliver at the carousel's clip edge; the pages now have a gap.
- **Fresh singletons per QML engine:** QML singletons are now registered through providers, so tests can build fresh HUD stacks.

## Not covered yet

- **On-screen check:** the HUD was checked by rendering it on the GPU and by the on-screen benchmark. The screenshot attempt happened while a full-screen video was playing, so it caught nothing. A look at the live window on the desktop is still worth doing.
- **Global hotkey:** keys only work while the HUD window has focus. A global wake hotkey fits Phase 2 or 3.
- **Power use:** the HUD animates continuously, rendering at the display's refresh rate. Idle throttling is a later polish item.

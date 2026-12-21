# Phase 2 plan: gestures

Status: **approved by the owner on 2026-12-19**, including the dependency weight and the explicit model download. Steps 1 and 2 are being built; steps 3 and 4 need the owner at the webcam. It refines Phase 2 of `PLAN.md` for the unified architecture in `docs/ARCHITECTURE.md`.

## Goal and exit criteria (from PLAN.md)

Hand gestures drive the HUD through the same `InputEvent`s as the keyboard. Exit criteria:
- **Latency:** measured p95 from camera frame to gesture event under 50 ms (accept up to 70 ms on a weak webcam, as PLAN.md allows).
- **False triggers:** under 5% in a 10-minute idle test.
- **No camera needed:** with no camera, a refused camera, or gestures turned off, the app runs exactly as it does today.

## Gestures

| Gesture | Event | Recognised when |
|---|---|---|
| Open palm, held | `WAKE` | five fingers extended, palm toward the camera, held 300 ms |
| Pinch | `SELECT` | thumb tip within a hand-size-relative distance of the index tip, then released |
| Swipe left or right | `NEXT_PANEL` / `PREV_PANEL` | wrist travels about 25% of the frame width within 400 ms, while the hand is open |
| Grab and drag | `MOVE` (dx, dy) | fist closes, then the hand moves; the deltas are scaled to screen pixels |
| Fist, held | `DISMISS` | fist held 500 ms without moving |
| Two-hand spread | `ZOOM` (value) | two open hands; the change in distance between them maps to zoom steps |
| Point (index only) | `FOCUS_NEXT` / `FOCUS_PREV` | index finger extended and moved down or up |

These are the six gestures from the brief, plus pointing for focus (the brief's "pointing moves the highlight").

## Design

**Process boundary.**
- The camera and MediaPipe run in a separate process (`multiprocessing`, spawn), so the GIL and frame decoding never touch the GUI thread.
- That process sends only small results (landmarks and timestamps) to the app through a bounded queue of 2 that drops the oldest. Frames never leave it.

**Layers.** Each one can be tested alone; only the first needs a camera.
1. `jarvis/desktop/gesture/capture.py`: OpenCV capture at 60 fps where the camera allows (DirectShow on Windows), and the MediaPipe Hand Landmarker (Tasks API, `LIVE_STREAM`, up to two hands).
2. `jarvis/desktop/gesture/features.py`: pure functions from 21 landmarks to features: finger extension, pinch distance, palm orientation, hand size.
3. `jarvis/desktop/gesture/classifier.py`: a rule-based state machine with smoothing (One Euro filter), hysteresis (separate enter and exit thresholds), hold times, cooldowns, and an **armed** state.
   - Only `WAKE` works until the HUD is armed.
   - The HUD stays armed for 8 s after the last gesture.
   - This is the main defence against false triggers while you type or rest your hands.
4. `jarvis/desktop/gesture/source.py`: runs on the qasync loop, reads the queue and publishes `InputEvent(source=GESTURE)` on the bus. Nothing downstream changes.

**Configuration.**
- `jarvis/desktop/config/gestures.toml` holds thresholds, hold times, the armed timeout and the camera index. It is hot-reloaded like the theme.
- `jarvis desktop --gestures` turns gestures on; they are off by default. Once on, the setting persists in `desktop.json`. `G` toggles the camera at runtime.

**Privacy.**
- All processing is local, and no frame is stored or sent anywhere.
- While the camera is open, the orb shows a ring and a "CAM LIVE" chip, styled with theme tokens. This mirrors "MIC LIVE".
- `G` closes the camera at once (the kill switch).

**Debug overlay.**
- `--gesture-debug` shows a small themed overlay with the landmarks, the recognised pose, the armed state and live latency.
- Landmarks are drawn in QML from the coordinates; no frames are sent to the GUI.

**Model file.**
- MediaPipe needs `hand_landmarker.task` (about 7.8 MB) from Google's model storage.
- Following "no silent network calls", it is fetched only by an explicit `jarvis desktop --get-gesture-model`, from one pinned URL, and checked against a SHA-256 in the code. It is stored in `JARVIS_HOME/models/`.
- Without the file, gestures report "model missing" in the HUD and the app carries on.

**Dependencies.**
- `mediapipe` (1.5.0 resolves for Python 3.12 on Windows) and `opencv-python-headless`.
- MediaPipe also pulls in `opencv-contrib-python` and `matplotlib`, which makes the install heavier (about 150 MB). They are added with `uv add` and stay pinned by hash in `uv.lock`.

## Measurement and tests

**Latency.**
- Every result carries `t_frame` (capture) and the app stamps `t_event`.
- `jarvis desktop --gesture-bench 60` records 60 s of real use and prints p50, p95 and p99 for frame to landmarks, landmarks to event, and event to HUD response.
- The result is written into this file as the exit evidence.

**False-trigger test.**
- `--gesture-bench 600 --idle` runs 10 minutes with the camera on while you work normally. It counts events fired while you weren't gesturing, by event kind.
- The target is under 5% of the 10-second windows with a trigger.

**Unit tests**, with no camera:
- **Recorded landmarks:** short landmark recordings (JSON, recorded once on the dev laptop with `--gesture-record`) for each gesture and for "noise" (typing, resting, scratching your face). They replay through the features, the classifier and the source. Each gesture must fire exactly once, and the noise recordings must fire nothing.
- **Synthetic landmarks:** generated hands for edge cases (one hand leaving the frame, two hands, poor lighting giving jittery landmarks).
- **No camera:** the source with a fake capture process, the queue dropping the oldest, and the no-camera, refused-camera and missing-model paths with the app still running.

## Steps (one commit each, tests green)

1. Features and classifier, with synthetic tests (no dependencies yet).
2. The capture process, model setup and dependencies; the source on the bus; `--gestures`, `G`, the CAM LIVE indicator and the no-camera paths.
3. Debug overlay, `--gesture-record`, and the recorded fixtures with their replay tests.
4. Calibration pass on the dev laptop with `--gesture-bench`, then tuning `gestures.toml` until the exit criteria hold. Numbers are recorded here and in DECISIONS.md.

## Needs from the owner

- **A webcam:** a built-in laptop camera is fine. Steps 3 and 4 need you to perform each gesture for a few seconds while recording, and a 10-minute idle session.
- **Approval** of this plan, the dependency weight and the explicit model download.

## Progress

- **Step 1 (done 2026-12-19, `0374b24`):**
  - hand features, a One Euro filter, `gestures.toml` and `GestureConfig`;
  - the rule-based classifier with hysteresis, hold times, cooldowns and the armed state;
  - 66 tests on synthetic hands.
- **Step 2 (done 2026-12-19):**
  - **Capture process:** OpenCV (CAP_DSHOW) plus the MediaPipe HandLandmarker in LIVE_STREAM mode, in a spawned process, feeding the source through a drop-oldest queue of 2.
  - **Gesture source:** maps classifier hits to `InputEvent(source=GESTURE)` and records latency.
  - **Controls:** `--gestures`, `G` to toggle the camera, the CAM LIVE chip and orb ring, and `CameraStatus` events.
  - **Model download:** `--get-gesture-model` fetches the pinned model. URL: `https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task`, SHA-256 `fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1`, 7,819,105 bytes.
  - **Dependencies:** only `mediapipe` 1.5.0 was added; it brings `opencv-contrib-python`, so `opencv-python-headless` was dropped (both install `cv2`). About 277 MB installed; a cold `import mediapipe` takes about 9 s, and nothing is imported while gestures are off.
  - **Swipe mapping:** swiping to your own left goes to the next panel. The classifier un-mirrors x (`camera.mirror_x`).
  - **Tests:** an end-to-end test sends synthetic frames through the real classifier and the source and gets a gesture WAKE on the bus. 378 tests pass, and the benchmark runs at about 132 fps.
- **Step 3 tooling (done 2026-12-19):**
  - `--gesture-debug`: an overlay with the landmarks (coordinates only), pose, armed state with time left, the last gesture and p50/p95 latency, refreshed at about 30 Hz.
  - `--gesture-record NAME [--seconds N]` and `--gesture-record-list`.
  - `tests/desktop/gesture/test_fixtures.py`: replays every recorded fixture against an expectations table; skipped until fixtures exist.
  - `--gesture-bench SECONDS [--idle]`: p50/p95/p99 for frame → landmarks, landmarks → event, frame → event and frame → HUD (the HUD bridge has applied the event), plus the camera's resolution and fps (requested, reported and achieved). Reports go to `JARVIS_HOME/logs/gesture-bench-*.json` with a PASS or FAIL verdict.
  - Recording and benchmark runs use the offline HUD and never save settings.
- **Steps 3 and 4 (owner sessions): deferred (2026-12-21).** The owner's webcam isn't working yet. All the code and tooling are in place and tested without a camera; when the webcam is fixed, run the owner session checklist below, then tune `gestures.toml` and record the exit numbers. Phase 2 stays open until then; Phase 3 starts meanwhile.

### Owner session checklist

Run these in order from the repo folder. The camera opens only while a command runs; CAM LIVE shows while it's on and `G` turns it off.

1. `uv run jarvis desktop --get-gesture-model`: download and verify the hand model once (about 8 MB).
2. `uv run jarvis desktop --gestures --gesture-debug`: try it. Watch the overlay: open palm to wake (ARMED appears), then pinch, swipe, point and make a fist. Close with Esc or by quitting.
3. Record each fixture with `uv run jarvis desktop --gesture-record NAME`: a 3-second countdown, then 5 seconds of recording (`--seconds 8` gives more time). The full list with hints is `--gesture-record-list`.
   - `open_wake`: raise an open palm toward the camera, hold it still about a second, lower it.
   - `pinch_select`: with a relaxed hand up, pinch thumb and index once, then release.
   - `swipe_left`: open hand up, one quick sweep to your own left.
   - `swipe_right`: open hand up, one quick sweep to your own right.
   - `grab_drag`: close your fist, move it slowly across, open your hand before you stop.
   - `fist_dismiss`: make a fist and hold it still about a second.
   - `two_hand_zoom`: both open hands close together, then spread them apart.
   - `point_down`: index finger only, move the hand down a little.
   - `point_up`: index finger only, move the hand up a little.
   - `noise_typing`: type normally with your hands in view.
   - `noise_resting`: rest your hands on the desk or keyboard.
   - `noise_face_touch`: touch your face, chin, glasses; no gestures.
   - `noise_reach_mouse`: reach for the mouse, use it, come back; no gestures.

   Then run `uv run pytest tests/desktop/gesture/test_fixtures.py` to see which ones the classifier gets right.
4. `uv run jarvis desktop --gesture-bench 60`: one minute of making gestures; reports latency. The target is p95 frame → event under 50 ms (70 ms accepted on a weak webcam).
5. `uv run jarvis desktop --gesture-bench 600 --idle`: ten minutes of normal work without gesturing. The target is under 5% of 10-second windows with any gesture.

The fixtures (landmarks only, no images) land in `tests/desktop/gesture/fixtures/`, and the bench reports in `%LOCALAPPDATA%\Jarvis\logs\`. Step 4 tunes `jarvis/desktop/config/gestures.toml` against them.

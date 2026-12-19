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
- **Steps 3 and 4:** waiting for the owner at the webcam.

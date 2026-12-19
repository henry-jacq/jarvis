# Recorded gesture fixtures

Landmark recordings (no images) made with `uv run jarvis desktop --gesture-record NAME`.
`uv run jarvis desktop --gesture-record-list` lists the names and what to do for each.
`tests/desktop/gesture/test_fixtures.py` replays every `*.json` here through the classifier.

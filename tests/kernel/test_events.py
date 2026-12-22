import pytest
from pydantic import ValidationError

from jarvis.kernel.events import (
    ApprovalRequested,
    AssistantReply,
    AudioLevel,
    InputEvent,
    InputKind,
    InputSource,
    JobState,
    JobUpdate,
    Notice,
)


def test_events_are_immutable() -> None:
    event = InputEvent(kind=InputKind.WAKE, source=InputSource.KEYBOARD)
    with pytest.raises(ValidationError):
        event.kind = InputKind.DISMISS  # type: ignore[misc]


def test_every_event_gets_a_unique_id_and_timestamp() -> None:
    a = Notice(text="one")
    b = Notice(text="two")
    assert a.id != b.id
    assert a.ts.tzinfo is not None


def test_show_panel_needs_a_target() -> None:
    with pytest.raises(ValidationError):
        InputEvent(kind=InputKind.SHOW_PANEL, source=InputSource.VOICE)
    assert InputEvent(kind=InputKind.SHOW_PANEL, source=InputSource.VOICE, target="jobs").target == "jobs"


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Notice(text="hi", colour="red")  # type: ignore[call-arg]


def test_ranges_are_validated() -> None:
    with pytest.raises(ValidationError):
        AudioLevel(level=1.5)
    with pytest.raises(ValidationError):
        JobUpdate(job_id="j", title="t", state=JobState.RUNNING, progress=2.0)


def test_audio_levels_stay_out_of_the_replay_log_but_others_do_not() -> None:
    assert AudioLevel.record is False
    assert InputEvent.record is True
    assert Notice.record is True


def test_events_round_trip_through_json() -> None:
    event = InputEvent(kind=InputKind.MOVE, source=InputSource.GESTURE, dx=12.0, dy=-4.0)
    assert InputEvent.model_validate_json(event.model_dump_json()) == event


def test_events_holding_private_content_are_not_replayable() -> None:
    request = {"approval_id": "a1", "execution_id": "e1", "request_type": "CONNECTOR_ACTION"}
    reply = {"conversation_id": "c1", "reply_id": "r1", "done": True}

    assert not ApprovalRequested(**request, title="Send this email?", body="Dear Priya").replayable
    assert ApprovalRequested(**request, summary="path: notes.txt").replayable
    assert not AssistantReply(**reply, outcome="Lunch with Priya at one.", private=True).replayable
    assert AssistantReply(**reply, outcome="Done, sir.").replayable
    assert not AudioLevel(level=0.5).replayable

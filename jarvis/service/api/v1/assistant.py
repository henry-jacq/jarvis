"""The assistant: take an utterance (the reply streams over /events) and report LLM usage."""

from fastapi import APIRouter, Depends

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.assistant import UsageSummary, UtteranceAccepted, UtteranceRequest
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/assistant", tags=["Assistant"])


@router.post("/utterances", response_model=UtteranceAccepted, status_code=202)
def post_utterance(payload: UtteranceRequest, jarvis: Jarvis = Depends(get_jarvis)) -> UtteranceAccepted:
    """Accepted at once; AssistantReply events with the returned reply_id carry the answer."""
    return jarvis.assistant_utterance(payload.text, payload.conversation_id, payload.source)


@router.get("/usage", response_model=UsageSummary)
def get_usage(jarvis: Jarvis = Depends(get_jarvis)) -> UsageSummary:
    return jarvis.assistant_usage()

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.conversation import (
    ConversationCreate,
    ConversationResponse,
    MessageCreate,
    MessageResponse,
    ProjectSuggestionResponse,
)
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/conversations", tags=["Conversations"])


@router.post("", response_model=ConversationResponse)
def create_conversation(payload: ConversationCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.create_conversation(payload)


@router.get("", response_model=List[ConversationResponse])
def list_conversations(project_id: Optional[str] = None, limit: Optional[int] = None, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.list_conversations(project_id=project_id, limit=limit)


@router.get("/{conversation_id}", response_model=ConversationResponse)
def get_conversation(conversation_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    conv = ConversationResponse.model_validate(jarvis.get_conversation(conversation_id))
    conv.messages = [MessageResponse.model_validate(m) for m in jarvis.conversation_messages(conversation_id)]
    return conv


@router.post("/{conversation_id}/messages", response_model=MessageResponse)
def add_message(conversation_id: str, payload: MessageCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.add_message(conversation_id, payload)


@router.get("/{conversation_id}/messages", response_model=List[MessageResponse])
def get_messages(conversation_id: str, limit: int = 50, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.conversation_messages(conversation_id, limit=limit)


@router.post("/{conversation_id}/attach-project/{project_id}", response_model=ConversationResponse)
def attach_to_project(conversation_id: str, project_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    try:
        return jarvis.attach_conversation(conversation_id, project_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{conversation_id}/suggest-project", response_model=ProjectSuggestionResponse)
def suggest_project(conversation_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    try:
        return jarvis.suggest_project(conversation_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

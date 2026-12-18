from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.conversation import ConversationResponse
from jarvis.engine.schemas.project import ProjectCreate, ProjectResponse
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.post("", response_model=ProjectResponse)
def create_project(payload: ProjectCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.create_project(payload)


@router.get("", response_model=List[ProjectResponse])
def list_projects(jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.list_projects()


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.get_project(project_id)


@router.post("/{project_id}/tasks", response_model=ProjectResponse)
def add_project_task(project_id: str, task: Dict[str, Any], jarvis: Jarvis = Depends(get_jarvis)):
    try:
        return jarvis.add_project_task(project_id, task)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{project_id}/documents", response_model=ProjectResponse)
def add_project_document(project_id: str, document: Dict[str, Any], jarvis: Jarvis = Depends(get_jarvis)):
    try:
        return jarvis.add_project_document(project_id, document)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{project_id}/conversations", response_model=List[ConversationResponse])
def list_attached_conversations(project_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.project_conversations(project_id)

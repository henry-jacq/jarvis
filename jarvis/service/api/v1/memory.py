from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/memory", tags=["Memory"])


@router.post("/candidate")
def propose_memory_candidate(payload: MemoryCandidateCreate, jarvis: Jarvis = Depends(get_jarvis)):
    try:
        return jarvis.propose_memory(payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/context")
def retrieve_memory_context(
    scopes: str = "global,agent,project",
    agent_id: Optional[str] = None,
    project_id: Optional[str] = None,
    jarvis: Jarvis = Depends(get_jarvis),
):
    scope_list = [s.strip().lower() for s in scopes.split(",")]
    return jarvis.memory_context(scopes=scope_list, agent_id=agent_id, project_id=project_id)

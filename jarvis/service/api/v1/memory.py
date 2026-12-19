from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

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
    min_importance: float = 0.0,
    jarvis: Jarvis = Depends(get_jarvis),
):
    return jarvis.memory_context(
        scopes=_scopes(scopes), agent_id=agent_id, project_id=project_id, min_importance=min_importance
    )


@router.get("/search")
def search_memory(query: str, scopes: str = "global,agent,project", jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.search_memory(query=query, scopes=_scopes(scopes))


class MemoryDecayRequest(BaseModel):
    decay_factor: float = Field(0.9, gt=0.0, le=1.0)


@router.post("/decay")
def decay_memory(payload: MemoryDecayRequest, jarvis: Jarvis = Depends(get_jarvis)):
    updated, evicted = jarvis.decay_memory(decay_factor=payload.decay_factor)
    return {"records_updated": updated, "records_evicted": evicted}


def _scopes(value: str) -> list[str]:
    return [s.strip().lower() for s in value.split(",") if s.strip()]

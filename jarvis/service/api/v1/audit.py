from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict

from jarvis.engine.facade import Jarvis
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/audit", tags=["Audit & Security"])


class AuditEventResponse(BaseModel):
    id: str
    actor: str
    action: str
    agent_id: Optional[str]
    project_id: Optional[str]
    execution_id: Optional[str]
    tool_name: Optional[str]
    decision: str
    details: Optional[dict]
    timestamp: datetime

    model_config = ConfigDict(from_attributes=True)


@router.get("", response_model=List[AuditEventResponse])
def list_audit_events(
    action: Optional[str] = Query(None, description="Filter by audit action"),
    decision: Optional[str] = Query(None, description="Filter by decision (ALLOW, DENY, REVIEW)"),
    execution_id: Optional[str] = Query(None, description="Filter by execution ID"),
    project_id: Optional[str] = Query(None, description="Filter by project ID"),
    agent_id: Optional[str] = Query(None, description="Filter by agent ID"),
    tool_name: Optional[str] = Query(None, description="Filter by tool name"),
    limit: int = Query(50, ge=1, le=500),
    jarvis: Jarvis = Depends(get_jarvis),
):
    return jarvis.audit_events(
        action=action, decision=decision, execution_id=execution_id, project_id=project_id,
        agent_id=agent_id, tool_name=tool_name, limit=limit
    )

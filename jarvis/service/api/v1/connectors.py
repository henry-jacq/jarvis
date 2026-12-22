"""Connectors: what's available, sign-in, activity, and running one action."""

from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.connector import (
    ConnectorActionRequest,
    ConnectorActionResponse,
    ConnectorActivity,
    ConnectorInfo,
    ConnectorSignIn,
)
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/connectors", tags=["Connectors"])


@router.get("", response_model=List[ConnectorInfo])
def list_connectors(jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.connectors()


@router.post("/actions/{name}", response_model=ConnectorActionResponse)
def run_action(name: str, payload: ConnectorActionRequest, jarvis: Jarvis = Depends(get_jarvis)):
    """Run it, or return status "waiting" if it needs confirming on the desktop first."""
    return jarvis.run_connector_action(name, payload.args, payload.source, payload.conversation_id)


@router.get("/{connector_id}/activity", response_model=List[ConnectorActivity])
def activity(connector_id: str, limit: int = Query(20, ge=1, le=200), jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.connector_activity(connector_id, limit)


@router.post("/{connector_id}/connect", response_model=ConnectorSignIn)
def connect(connector_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    """Start signing in. Open the returned page; a ConnectorStatus event follows."""
    try:
        return jarvis.connect_connector(connector_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{connector_id}/disconnect", response_model=ConnectorInfo)
def disconnect(connector_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.disconnect_connector(connector_id)

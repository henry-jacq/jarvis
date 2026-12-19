from typing import List, Optional

from fastapi import APIRouter, Depends

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.agent import AgentCreate, AgentResponse, AgentVersionCreate, AgentVersionResponse
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/agents", tags=["Agents"])


@router.post("", response_model=AgentResponse)
def create_agent(payload: AgentCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.create_agent(payload)


@router.get("", response_model=List[AgentResponse])
def list_agents(jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.list_agents()


@router.get("/{agent_id}", response_model=AgentResponse)
def get_agent(agent_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.get_agent(agent_id)


@router.get("/{agent_id}/active-version", response_model=Optional[AgentVersionResponse])
def get_active_agent_version(agent_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.active_agent_version(jarvis.get_agent(agent_id))


@router.post("/{agent_id}/versions", response_model=AgentVersionResponse)
def publish_agent_version(agent_id: str, payload: AgentVersionCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.publish_agent_version(agent_id, payload)

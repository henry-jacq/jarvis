from typing import List

from fastapi import APIRouter, Depends

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.tool import ToolResponse
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/tools", tags=["Tools"])


@router.get("", response_model=List[ToolResponse])
def list_tools(jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.list_tools()


@router.get("/{tool_id}", response_model=ToolResponse)
def get_tool(tool_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.get_tool(tool_id)

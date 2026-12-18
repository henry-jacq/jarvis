from fastapi import APIRouter, Depends

from jarvis.engine.facade import Jarvis
from jarvis.service.deps import get_jarvis

router = APIRouter(tags=["System"])


@router.get("/status")
def get_status(jarvis: Jarvis = Depends(get_jarvis)):
    """Counts across the platform: agents, workflows, projects, jobs, approvals, queue, workers."""
    return jarvis.status()

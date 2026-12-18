from typing import List, Optional

from fastapi import APIRouter, Depends

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.queue import QueueMessageCreate, QueueMessageResponse
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/queue", tags=["Queue"])


@router.post("/enqueue", response_model=QueueMessageResponse)
def enqueue_message(payload: QueueMessageCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.enqueue(payload)


@router.get("/status")
def get_queue_status(jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.queue_status()


@router.get("/messages", response_model=List[QueueMessageResponse])
def list_queue_messages(status: Optional[str] = None, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.queue_messages(status=status)

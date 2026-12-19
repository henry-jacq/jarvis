from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict


class WorkerProcessResponse(BaseModel):
    id: str
    worker_id: str
    pid: int
    hostname: str
    status: str
    started_at: datetime
    last_heartbeat: Optional[datetime] = None
    stopped_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

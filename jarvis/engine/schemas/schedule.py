from typing import Optional, Dict, Any
from datetime import datetime, timezone
from pydantic import BaseModel, ConfigDict, model_validator

from jarvis.engine.jobs.cron import next_run

class ScheduleCreate(BaseModel):
    name: str
    agent_id: str
    project_id: Optional[str] = None
    schedule_expression: str # e.g. "cron:0 9 * * *" or "interval:3600"
    timezone: str = "UTC"
    enabled: bool = True
    task_input: Dict[str, Any]

    @model_validator(mode="after")
    def _check_expression(self) -> "ScheduleCreate":
        """Reject expressions the scheduler can't run (a 422 at the API, not a 500 later)."""
        next_run(self.schedule_expression, datetime.now(timezone.utc), self.timezone)
        return self

class ScheduleResponse(BaseModel):
    id: str
    name: str
    agent_id: str
    project_id: Optional[str] = None
    schedule_expression: str
    timezone: str
    enabled: bool
    next_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
    task_input: Dict[str, Any]
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

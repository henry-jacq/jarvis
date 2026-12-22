from typing import Optional, Dict, Any, List
from datetime import datetime, timezone
from pydantic import BaseModel, ConfigDict, field_validator

class ExecutionRequest(BaseModel):
    task: str
    agent_id: str
    project_id: Optional[str] = None
    input_params: Optional[Dict[str, Any]] = None
    override_config: Optional[Dict[str, Any]] = None

class ExecutionEventResponse(BaseModel):
    id: str
    event_type: str
    payload: Dict[str, Any]
    timestamp: datetime

    model_config = ConfigDict(from_attributes=True)

class ExecutionResponse(BaseModel):
    id: str
    parent_execution_id: Optional[str] = None
    type: str
    agent_id: Optional[str]
    agent_version_id: Optional[str]
    project_id: Optional[str]
    status: str
    input_data: Dict[str, Any]
    output_data: Optional[Dict[str, Any]]
    error_message: Optional[str]
    input_tokens: int
    output_tokens: int
    total_tokens: int
    execution_time_ms: float
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    created_at: datetime
    events: Optional[List[ExecutionEventResponse]] = None

    model_config = ConfigDict(from_attributes=True)

class ApprovalDecisionRequest(BaseModel):
    decision: str # APPROVED, REJECTED
    feedback: Optional[str] = None

class ApprovalRequestResponse(BaseModel):
    id: str
    execution_id: str
    node_key: Optional[str]
    request_type: str
    tool_name: Optional[str]
    tool_args: Optional[Dict[str, Any]]
    status: str
    #: Only the desktop confirmation sheet (with a ConfirmToken) can approve this one.
    on_screen_only: bool = False
    #: Connector actions: what the sheet shows, {"title", "fields": [{"label", "value"}], "body"}.
    preview: Optional[Dict[str, Any]] = None
    expires_at: Optional[datetime] = None
    reviewer_feedback: Optional[str]
    created_at: datetime
    resolved_at: Optional[datetime]

    model_config = ConfigDict(from_attributes=True)

    @field_validator("expires_at")
    @classmethod
    def _utc(cls, value: Optional[datetime]) -> Optional[datetime]:
        """SQLite returns naive UTC times; without the zone the HUD would read them as local."""
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


"""Request and response models for connectors (Phase 4): shared by REST, jarvis.client, the CLI and the HUD."""

from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, JsonValue

from jarvis.kernel.events import ResultItem


class ConnectorActionInfo(BaseModel):
    #: The tool name, e.g. "calendar_list".
    name: str
    title: str
    description: str
    effect: str
    private: bool
    input_schema: Dict[str, JsonValue]


class ConnectorInfo(BaseModel):
    id: str
    name: str
    description: str
    tier: Literal["local", "api", "mcp", "browser", "deeplink"]
    #: connected, disconnected or unavailable (jarvis.kernel.events.ConnectorState).
    state: str
    detail: str = ""
    needs_sign_in: bool = False
    #: The only hosts it may contact, and the only sites it may open in the browser.
    hosts: List[str] = []
    opens: List[str] = []
    actions: List[ConnectorActionInfo] = []


class ConnectorActionRequest(BaseModel):
    args: Dict[str, JsonValue] = Field(default_factory=dict)
    #: Who is asking. Private results go only to the owner's own surfaces, never to "mcp".
    source: Literal["rest", "desktop", "cli", "mcp"] = "rest"
    conversation_id: Optional[str] = None


class ConnectorActionResponse(BaseModel):
    #: done; waiting (for the desktop's confirmation sheet); or failed.
    status: Literal["done", "waiting", "failed"]
    connector_id: str
    action: str
    title: str = ""
    #: One persona line.
    text: str = ""
    items: List[ResultItem] = []
    link: str = ""
    private: bool = False
    error: Optional[str] = None
    execution_id: Optional[str] = None
    approval_id: Optional[str] = None


class ConnectorSignIn(BaseModel):
    """The sign-in page to open in the browser; the connector's status changes once it completes."""

    connector_id: str
    url: str


class ConnectorActivity(BaseModel):
    """One audited line of what a connector did or which host it contacted (never contents)."""

    at: datetime
    #: "action" or "request".
    kind: str
    summary: str
    ok: bool = True

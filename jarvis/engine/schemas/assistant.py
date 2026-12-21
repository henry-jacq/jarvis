"""Request and response models for the assistant (Phase 3): shared by REST, jarvis.client and the HUD."""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class UtteranceRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    #: Continue this conversation; a new one is started when absent.
    conversation_id: Optional[str] = None
    source: Literal["typed", "voice", "cli", "mcp"] = "typed"


class UtteranceAccepted(BaseModel):
    """Returned at once; the reply then streams as AssistantReply events with this reply_id."""

    conversation_id: str
    reply_id: str


class ProviderUsage(BaseModel):
    provider: str
    model: str
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_inr: float = 0.0
    fallbacks: int = 0


class UsageSummary(BaseModel):
    today_inr: float = 0.0
    month_inr: float = 0.0
    today_calls: int = 0
    month_calls: int = 0
    by_provider: List[ProviderUsage] = []
    #: Monthly Gemini cap in rupees; None means no cap (the default until the owner sets one).
    cap_inr: Optional[float] = None
    cap_reached: bool = False

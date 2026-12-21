"""LLM usage: one row per model call, for cost tracking and the HUD's Usage panel."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Text

from jarvis.kernel.db import Base


def generate_uuid() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class LlmUsage(Base):
    __tablename__ = "llm_usage"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)
    #: Who made the call: "assistant" or "engine" (agents and workflows through the registry).
    purpose = Column(String(32), nullable=False, default="engine")
    provider = Column(String(100), nullable=False)
    model = Column(String(255), nullable=False)
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    cost_inr = Column(Float, nullable=False, default=0.0)
    latency_ms = Column(Integer, nullable=False, default=0)
    #: True when the fallback provider answered instead of the requested one.
    fallback = Column(Boolean, nullable=False, default=False)
    fallback_reason = Column(Text, nullable=True)
    #: True when the monthly cap sent this call to the fallback.
    cap_reached = Column(Boolean, nullable=False, default=False)
    conversation_id = Column(String(36), nullable=True)

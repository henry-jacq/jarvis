"""LLM usage and cost: records each call, prices it in rupees, sums it up, and checks the cap.

Rows go to `llm_usage`; each commit publishes a `UsageRecorded` event through the domain
event hooks. Days and months are counted in IST (Asia/Kolkata), the owner's timezone.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from jarvis.engine.models.usage import LlmUsage
from jarvis.engine.schemas.assistant import ProviderUsage, UsageSummary
from jarvis.kernel.config import settings

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")


def price_per_million(provider: str, model: str) -> tuple[float, float]:
    """(input, output) rupees per million tokens; "provider:model" beats "provider"; unlisted is free."""
    table = {key.lower(): value for key, value in (settings.LLM_PRICES_INR or {}).items()}
    entry = table.get(f"{provider}:{model}".lower()) or table.get(provider.lower()) or {}
    return float(entry.get("input", 0.0)), float(entry.get("output", 0.0))


def cost_inr(provider: str, model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = price_per_million(provider, model)
    return round((input_tokens * price_in + output_tokens * price_out) / 1_000_000, 6)


def record_usage(
    db: Session,
    *,
    provider: str,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
    fallback: bool = False,
    fallback_reason: str | None = None,
    cap_reached: bool = False,
    purpose: str = "engine",
    conversation_id: str | None = None,
) -> LlmUsage:
    """Store one call (and commit, which publishes UsageRecorded)."""
    row = LlmUsage(
        provider=provider,
        model=model or "",
        input_tokens=int(input_tokens or 0),
        output_tokens=int(output_tokens or 0),
        cost_inr=cost_inr(provider, model or "", int(input_tokens or 0), int(output_tokens or 0)),
        latency_ms=int(latency_ms or 0),
        fallback=fallback,
        fallback_reason=(fallback_reason or None) and fallback_reason[:2000],
        cap_reached=cap_reached,
        purpose=purpose,
        conversation_id=conversation_id,
    )
    db.add(row)
    db.commit()
    return row


def _boundaries(now: datetime | None) -> tuple[datetime, datetime]:
    """Start of today and of this month in IST, as UTC."""
    local = (now or datetime.now(timezone.utc)).astimezone(IST)
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    month = day.replace(day=1)
    return day.astimezone(timezone.utc), month.astimezone(timezone.utc)


def monthly_cap() -> float | None:
    cap = settings.ASSISTANT_MONTHLY_CAP_INR
    return cap if cap and cap > 0 else None


def month_spend(db: Session, provider: str | None = None, now: datetime | None = None) -> float:
    _, month_start = _boundaries(now)
    query = db.query(func.coalesce(func.sum(LlmUsage.cost_inr), 0.0)).filter(LlmUsage.created_at >= month_start)
    if provider:
        query = query.filter(func.lower(LlmUsage.provider) == provider.lower())
    return float(query.scalar() or 0.0)


def cap_reached(db: Session, provider: str | None = None, now: datetime | None = None) -> bool:
    """True when this month's spend on the assistant's primary provider has reached the cap."""
    cap = monthly_cap()
    if cap is None:
        return False
    return month_spend(db, provider or settings.ASSISTANT_PROVIDER, now) >= cap


def usage_summary(db: Session, now: datetime | None = None) -> UsageSummary:
    day_start, month_start = _boundaries(now)
    rows = db.query(LlmUsage).filter(LlmUsage.created_at >= month_start).all()
    by_key: dict[tuple[str, str], ProviderUsage] = {}
    today_inr = month_inr = 0.0
    today_calls = 0
    for row in rows:
        created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=timezone.utc)
        month_inr += row.cost_inr
        if created >= day_start:
            today_inr += row.cost_inr
            today_calls += 1
        entry = by_key.setdefault((row.provider, row.model), ProviderUsage(provider=row.provider, model=row.model))
        entry.calls += 1
        entry.input_tokens += row.input_tokens
        entry.output_tokens += row.output_tokens
        entry.cost_inr = round(entry.cost_inr + row.cost_inr, 6)
        entry.fallbacks += int(bool(row.fallback))
    return UsageSummary(
        today_inr=round(today_inr, 4),
        month_inr=round(month_inr, 4),
        today_calls=today_calls,
        month_calls=len(rows),
        by_provider=sorted(by_key.values(), key=lambda p: (-p.cost_inr, -p.calls, p.provider, p.model)),
        cap_inr=monthly_cap(),
        cap_reached=cap_reached(db, now=now),
    )


def engine_usage_recorder(session_factory: Callable[[], Session]) -> Callable[..., None]:
    """A registry usage listener that records engine (agent and workflow) calls in their own session."""

    def record(report) -> None:  # report: jarvis.engine.llm.UsageReport
        db = session_factory()
        try:
            record_usage(
                db,
                provider=report.provider,
                model=report.model,
                input_tokens=report.input_tokens,
                output_tokens=report.output_tokens,
                latency_ms=report.latency_ms,
                fallback=bool(report.fallback_reason),
                fallback_reason=report.fallback_reason,
                purpose="engine",
            )
        finally:
            db.close()

    return record


__all__ = [
    "IST", "cap_reached", "cost_inr", "engine_usage_recorder", "month_spend", "monthly_cap",
    "price_per_million", "record_usage", "usage_summary",
]

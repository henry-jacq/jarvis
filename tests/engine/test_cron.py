"""Cron expressions are evaluated properly, in the schedule's timezone (they used to run every 24 hours)."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from jarvis.engine.jobs.cron import CronError, next_after, next_run, parse
from jarvis.engine.schemas.schedule import ScheduleCreate
from jarvis.kernel.db import Base

IST = "Asia/Kolkata"
# Monday 21 December 2026, 15:30 IST.
MONDAY_AFTERNOON = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)


def ist(*args: int) -> datetime:
    return datetime(*args, tzinfo=timezone(timedelta(hours=5, minutes=30))).astimezone(timezone.utc)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("0 9 * * 1-5", ist(2026, 12, 22, 9, 0)),  # weekdays at 9: tomorrow (Tuesday)
        ("0 18 * * *", ist(2026, 12, 21, 18, 0)),  # every day at 6pm: today
        ("30 15 * * *", ist(2026, 12, 22, 15, 30)),  # exactly now: strictly after, so tomorrow
        ("0 10 * * sat,sun", ist(2026, 12, 26, 10, 0)),  # weekends: Saturday
        ("0 9 * * 0", ist(2026, 12, 27, 9, 0)),  # Sunday as 0
        ("0 9 * * 7", ist(2026, 12, 27, 9, 0)),  # Sunday as 7
        ("*/15 * * * *", ist(2026, 12, 21, 15, 45)),
        ("0 0 1 jan *", ist(2027, 1, 1, 0, 0)),
        ("0 12 29 2 *", ist(2028, 2, 29, 12, 0)),  # next leap day
        ("0 8-10/2 * * mon", ist(2026, 12, 28, 8, 0)),
    ],
)
def test_next_run_in_ist(expression: str, expected: datetime) -> None:
    assert next_after(expression, MONDAY_AFTERNOON, IST) == expected


def test_day_of_month_or_day_of_week_when_both_are_set() -> None:
    # Vixie cron: the 25th OR any Friday, whichever comes first.
    assert next_after("0 9 25 * fri", MONDAY_AFTERNOON, IST) == ist(2026, 12, 25, 9, 0)  # the 25th is a Friday
    assert next_after("0 9 31 * mon", MONDAY_AFTERNOON, IST) == ist(2026, 12, 28, 9, 0)  # Monday before the 31st


def test_utc_is_the_default_and_results_are_aware_utc() -> None:
    result = next_after("0 9 * * *", datetime(2026, 12, 21, 10, 0), None)  # naive input counts as UTC
    assert result == datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)
    assert result.utcoffset() == timedelta(0)


def test_dst_gap_is_skipped() -> None:
    # 02:30 doesn't exist in New York on 8 March 2026; the next real 02:30 is the following day.
    base = datetime(2026, 3, 8, 5, 0, tzinfo=timezone.utc)  # 00:00 local
    result = next_after("30 2 * * *", base, "America/New_York")
    assert result == datetime(2026, 3, 9, 6, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "expression",
    ["0 9 * *", "60 9 * * *", "0 24 * * *", "0 9 0 * *", "0 9 * 13 *", "0 9 * * 8", "x 9 * * *", "*/0 * * * *", "5-1 * * * *"],
)
def test_invalid_expressions_are_rejected(expression: str) -> None:
    with pytest.raises(CronError):
        parse(expression)


def test_an_impossible_date_never_matches() -> None:
    with pytest.raises(CronError):
        next_after("0 9 31 2 *", MONDAY_AFTERNOON, IST)


def test_schedule_expressions() -> None:
    assert next_run("interval:7200", MONDAY_AFTERNOON) == MONDAY_AFTERNOON + timedelta(hours=2)
    assert next_run("cron:0 9 * * 1-5", MONDAY_AFTERNOON, IST) == ist(2026, 12, 22, 9, 0)
    for bad in ("interval:0", "interval:abc", "weekly", "cron:nope", "cron:0 9 * * *x"):
        with pytest.raises(CronError):
            next_run(bad, MONDAY_AFTERNOON)
    with pytest.raises(CronError):
        next_run("cron:0 9 * * *", MONDAY_AFTERNOON, "Mars/Olympus")


def test_schedule_create_rejects_bad_expressions() -> None:
    ok = ScheduleCreate(name="n", agent_id="a", schedule_expression="cron:0 9 * * 1-5", timezone=IST, task_input={})
    assert ok.timezone == IST
    with pytest.raises(ValidationError):
        ScheduleCreate(name="n", agent_id="a", schedule_expression="cron:0 25 * * *", task_input={})


def test_the_scheduler_uses_the_schedule_timezone_and_disables_bad_rows() -> None:
    from jarvis.engine.agents.agent_service import AgentService
    from jarvis.engine.jobs.scheduler_service import SchedulerService
    from jarvis.engine.models.jobs import Schedule
    from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    agent = AgentService(db).create_agent(
        AgentCreate(name="A", role="r", initial_version=AgentVersionCreate(system_prompt="p")))
    scheduler = SchedulerService(db)

    sched = scheduler.create_schedule(ScheduleCreate(
        name="Weekday notes", agent_id=agent.id, schedule_expression="cron:0 9 * * 1-5", timezone=IST,
        task_input={"task": "summarise my notes"}))
    next_at = sched.next_run_at if sched.next_run_at.tzinfo else sched.next_run_at.replace(tzinfo=timezone.utc)
    local = next_at.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert (local.hour, local.minute) == (9, 0) and local.isoweekday() <= 5

    # A row saved before validation existed, with an expression the scheduler can't run.
    legacy = Schedule(name="Old", agent_id=agent.id, schedule_expression="weekly", timezone="UTC", enabled=True,
                      next_run_at=datetime.now(timezone.utc) - timedelta(minutes=1), task_input={"task": "x"})
    db.add(legacy)
    db.commit()
    assert scheduler.evaluate_schedules() == []
    db.refresh(legacy)
    assert legacy.enabled is False and legacy.next_run_at is None
    db.close()

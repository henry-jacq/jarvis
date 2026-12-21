import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any
from sqlalchemy.orm import Session
from jarvis.engine.models.jobs import Schedule
from jarvis.engine.schemas.schedule import ScheduleCreate
from jarvis.engine.schemas.job import JobCreate
from jarvis.engine.jobs import cron
from jarvis.engine.jobs.cron import CronError
from jarvis.engine.jobs.job_manager import JobManager

logger = logging.getLogger(__name__)


class SchedulerService:
    """
    Scheduler Service.
    Evaluates active schedules and enqueues background jobs.
    Decoupled: Creates jobs via JobManager rather than calling LLMs directly.
    """

    def __init__(self, db: Session):
        self.db = db
        self.job_manager = JobManager(db)

    def create_schedule(self, payload: ScheduleCreate) -> Schedule:
        now = datetime.now(timezone.utc)
        next_run = self.calculate_next_run(payload.schedule_expression, now, payload.timezone)

        sched = Schedule(
            name=payload.name,
            agent_id=payload.agent_id,
            project_id=payload.project_id,
            schedule_expression=payload.schedule_expression,
            timezone=payload.timezone,
            enabled=payload.enabled,
            next_run_at=next_run,
            task_input=payload.task_input
        )
        self.db.add(sched)
        self.db.commit()
        self.db.refresh(sched)
        return sched

    def calculate_next_run(self, expression: str, base_time: datetime, tz: Optional[str] = "UTC") -> datetime:
        return cron.next_run(expression, base_time, tz)

    def evaluate_schedules(self) -> List[Dict[str, Any]]:
        """
        Scans enabled schedules due for execution and creates corresponding background jobs.
        """
        now = datetime.now(timezone.utc)
        schedules_due = self.db.query(Schedule).filter(
            Schedule.enabled == True,
            Schedule.next_run_at <= now
        ).all()

        triggered = []
        for sched in schedules_due:
            try:
                next_run = self.calculate_next_run(sched.schedule_expression, now, sched.timezone)
            except CronError:
                # A row saved before expressions were validated: stop it rather than crash the loop.
                logger.warning("Disabling schedule %s: bad expression %r", sched.id, sched.schedule_expression)
                sched.enabled = False
                sched.next_run_at = None
                self.db.commit()
                continue
            task_text = sched.task_input.get("task", f"Scheduled execution for {sched.name}")
            
            job = self.job_manager.submit_job(
                JobCreate(
                    task=task_text,
                    agent_id=sched.agent_id,
                    project_id=sched.project_id,
                    job_type="RECURRING",
                    override_config=sched.task_input.get("override_config")
                )
            )

            sched.last_run_at = now
            sched.next_run_at = next_run
            self.db.commit()

            triggered.append({"schedule_id": sched.id, "job_id": job.id, "name": sched.name})

        return triggered

    def list_schedules(self) -> List[Schedule]:
        return self.db.query(Schedule).all()

    def get_schedule(self, schedule_id: str) -> Optional[Schedule]:
        return self.db.query(Schedule).filter(Schedule.id == schedule_id).first()

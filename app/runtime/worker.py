import sys
import os
import time
import socket
import logging
import threading
import argparse
from datetime import datetime, timezone
from typing import Optional
from sqlalchemy.orm import Session

# Ensure project root on path when run as __main__ or -m
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from dotenv import load_dotenv
_env_path = os.path.join(os.path.dirname(__file__), "..", "..", ".env")
if os.path.exists(_env_path):
    load_dotenv(os.path.abspath(_env_path))

from app.core.db import SessionLocal
from app.services.queue_service import QueueService
from app.services.job_manager import JobManager
from app.runtime.executor import SimpleAgentExecutor
from app.runtime.workflow_executor import StaticWorkflowExecutor
from app.models.jobs import Job
from app.models.worker import WorkerProcess

logger = logging.getLogger(__name__)

# Heartbeat interval (seconds)
_HEARTBEAT_INTERVAL = 10


class WorkerEngine:
    """
    Background Worker Execution Engine.
    Claims generic QueueMessage payloads from QueueService, executes agent & workflow tasks,
    handles backoff retries, and records attempt telemetry.

    When run as a subprocess (via WorkerManager), it:
    - Registers itself in the worker_processes table on startup
    - Writes a heartbeat to the DB every _HEARTBEAT_INTERVAL seconds
    - Marks itself STOPPED on clean shutdown
    """

    def __init__(self, worker_id: str = "worker-1"):
        self.worker_id = worker_id
        self._stop_event = threading.Event()
        self._db_worker_id: Optional[str] = None  # PK of our WorkerProcess row

    # ── DB registration & heartbeat ────────────────────────────────────────

    def _register(self, pid: int):
        """Create or update our WorkerProcess record on startup."""
        db = SessionLocal()
        try:
            existing = db.query(WorkerProcess).filter(
                WorkerProcess.worker_id == self.worker_id
            ).first()

            if existing:
                existing.pid            = pid
                existing.hostname       = socket.gethostname()
                existing.status         = "RUNNING"
                existing.started_at     = datetime.now(timezone.utc)
                existing.last_heartbeat = datetime.now(timezone.utc)
                existing.stopped_at     = None
                record = existing
            else:
                record = WorkerProcess(
                    worker_id      = self.worker_id,
                    pid            = pid,
                    hostname       = socket.gethostname(),
                    status         = "RUNNING",
                    started_at     = datetime.now(timezone.utc),
                    last_heartbeat = datetime.now(timezone.utc),
                )
                db.add(record)

            db.commit()
            db.refresh(record)
            self._db_worker_id = record.id
            logger.info("Worker '%s' (PID %s) registered in DB.", self.worker_id, pid)
        except Exception as e:
            logger.error("Failed to register worker in DB: %s", e)
        finally:
            db.close()

    def _heartbeat_loop(self):
        """Thread: updates last_heartbeat in DB every _HEARTBEAT_INTERVAL seconds."""
        while not self._stop_event.is_set():
            try:
                db = SessionLocal()
                try:
                    record = db.query(WorkerProcess).filter(
                        WorkerProcess.worker_id == self.worker_id
                    ).first()
                    if record:
                        record.last_heartbeat = datetime.now(timezone.utc)
                        record.status = "RUNNING"
                        db.commit()
                finally:
                    db.close()
            except Exception as e:
                logger.warning("Heartbeat write failed: %s", e)

            self._stop_event.wait(timeout=_HEARTBEAT_INTERVAL)

    def _mark_stopped(self):
        """Mark this worker as STOPPED in DB on clean exit."""
        db = SessionLocal()
        try:
            record = db.query(WorkerProcess).filter(
                WorkerProcess.worker_id == self.worker_id
            ).first()
            if record:
                record.status     = "STOPPED"
                record.stopped_at = datetime.now(timezone.utc)
                db.commit()
                logger.info("Worker '%s' marked STOPPED.", self.worker_id)
        except Exception as e:
            logger.error("Failed to mark worker stopped: %s", e)
        finally:
            db.close()

    # ── Message processing ─────────────────────────────────────────────────

    def process_one_message(self, db: Session, topic: str = "default") -> bool:
        queue_svc = QueueService(db)
        job_mgr   = JobManager(db)
        executor  = SimpleAgentExecutor(db)

        msg = queue_svc.claim_next_message(worker_id=self.worker_id, topic=topic)
        if not msg:
            return False

        start_time = time.time()
        job_id     = msg.payload.get("job_id")

        # Update Job status to RUNNING (skip jobs cancelled after enqueue)
        if job_id:
            job = job_mgr.get_job(job_id)
            if job and job.status == "CANCELLED":
                queue_svc.dead_letter_message(msg.id, "Job cancelled by user")
                return True
            if job:
                job.status = "RUNNING"
                db.commit()

        try:
            if msg.payload_type == "agent_execution":
                task            = msg.payload.get("task")
                agent_id        = msg.payload.get("agent_id")
                project_id      = msg.payload.get("project_id")
                override_config = msg.payload.get("override_config")

                execution = executor.execute(
                    task            = task,
                    agent_id        = agent_id,
                    project_id      = project_id,
                    override_config = override_config
                )

                latency_ms = round((time.time() - start_time) * 1000, 2)

                # WAITING_FOR_APPROVAL is a successful hand-off to a human, not a failure to retry.
                if execution.status in ["COMPLETED", "WAITING_FOR_APPROVAL"]:
                    queue_svc.complete_message(msg.id)
                    if job_id:
                        job = job_mgr.get_job(job_id)
                        if job:
                            job.execution_id = execution.id
                            db.commit()
                        job_mgr.record_attempt(
                            job_id         = job_id,
                            attempt_number = msg.attempts,
                            status         = "SUCCESS",
                            latency_ms     = latency_ms
                        )
                else:
                    err = execution.error_message or "Agent execution failed"
                    queue_svc.fail_message(msg.id, err)
                    if job_id:
                        job_mgr.record_attempt(
                            job_id         = job_id,
                            attempt_number = msg.attempts,
                            status         = "FAILURE",
                            latency_ms     = latency_ms,
                            error_message  = err
                        )

            elif msg.payload_type == "workflow_execution":
                task            = msg.payload.get("task")
                workflow_id     = msg.payload.get("workflow_id")
                project_id      = msg.payload.get("project_id")
                override_config = msg.payload.get("override_config")

                wf_executor = StaticWorkflowExecutor(db)
                execution   = wf_executor.execute(
                    workflow_id     = workflow_id,
                    task            = task,
                    project_id      = project_id,
                    override_config = override_config
                )

                latency_ms = round((time.time() - start_time) * 1000, 2)

                if execution.status in ["COMPLETED", "WAITING_FOR_APPROVAL"]:
                    queue_svc.complete_message(msg.id)
                    if job_id:
                        job = job_mgr.get_job(job_id)
                        if job:
                            job.execution_id = execution.id
                            db.commit()
                        job_mgr.record_attempt(
                            job_id         = job_id,
                            attempt_number = msg.attempts,
                            status         = "SUCCESS",
                            latency_ms     = latency_ms
                        )
                else:
                    err = execution.error_message or "Workflow execution failed"
                    queue_svc.fail_message(msg.id, err)
                    if job_id:
                        job_mgr.record_attempt(
                            job_id         = job_id,
                            attempt_number = msg.attempts,
                            status         = "FAILURE",
                            latency_ms     = latency_ms,
                            error_message  = err
                        )

            else:
                # Unknown payload types cannot be processed; dead-letter them instead of
                # reporting a success that never happened.
                latency_ms = round((time.time() - start_time) * 1000, 2)
                err = f"Unknown payload_type '{msg.payload_type}'"
                queue_svc.dead_letter_message(msg.id, err)
                if job_id:
                    job_mgr.record_attempt(
                        job_id         = job_id,
                        attempt_number = msg.attempts,
                        status         = "FAILURE",
                        latency_ms     = latency_ms,
                        error_message  = err
                    )
                    job = job_mgr.get_job(job_id)
                    if job and job.status != "CANCELLED":
                        job.status = "FAILED"
                        db.commit()

            return True

        except Exception as e:
            latency_ms = round((time.time() - start_time) * 1000, 2)
            err_msg    = str(e)
            logger.error("Worker error on message '%s': %s", msg.id, err_msg)
            queue_svc.fail_message(msg.id, err_msg)
            if job_id:
                job_mgr.record_attempt(
                    job_id         = job_id,
                    attempt_number = msg.attempts,
                    status         = "FAILURE",
                    latency_ms     = latency_ms,
                    error_message  = err_msg
                )
            return True

    # ── Main run loop ──────────────────────────────────────────────────────

    def run_loop(self, poll_interval: float = 1.0, max_iterations: Optional[int] = None):
        """
        Poll loop: claim → execute → ack.
        When run as a standalone subprocess, call run() instead (sets up heartbeat).
        """
        iterations = 0
        while not self._stop_event.is_set():
            db = SessionLocal()
            try:
                processed = self.process_one_message(db)
                if not processed:
                    time.sleep(poll_interval)
            finally:
                db.close()

            iterations += 1
            if max_iterations and iterations >= max_iterations:
                break

    def run(self, poll_interval: float = 1.0):
        """
        Full lifecycle run: register in DB → start heartbeat thread → poll loop → cleanup.
        Used when spawned as a subprocess by WorkerManager.
        """
        pid = os.getpid()
        self._register(pid)

        hb_thread = threading.Thread(target=self._heartbeat_loop, daemon=True, name="worker-heartbeat")
        hb_thread.start()
        logger.info("Worker '%s' (PID %s) started. Heartbeat thread running.", self.worker_id, pid)

        try:
            self.run_loop(poll_interval=poll_interval)
        except KeyboardInterrupt:
            logger.info("Worker '%s' received shutdown signal.", self.worker_id)
        finally:
            self._stop_event.set()
            hb_thread.join(timeout=5)
            self._mark_stopped()


# ── Entry point (python -m app.runtime.worker) ─────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    parser = argparse.ArgumentParser(description="Jarvis Background Worker")
    parser.add_argument(
        "--worker-id",
        default="worker-standalone",
        help="Logical worker ID (must be unique per running worker)"
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=1.0,
        help="Queue poll interval in seconds"
    )
    args = parser.parse_args()

    worker = WorkerEngine(worker_id=args.worker_id)
    print(f"Jarvis Worker '{args.worker_id}' starting (PID {os.getpid()})...")
    worker.run(poll_interval=args.poll_interval)

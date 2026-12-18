import os
import sys
import subprocess
import socket
import logging
from datetime import datetime, timezone, timedelta
from typing import List, Optional
from sqlalchemy.orm import Session

from jarvis.engine.models.worker import WorkerProcess

logger = logging.getLogger(__name__)

# Root directory of the Jarvis project (parent of this file's package)
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

# How old a heartbeat must be before we consider the worker dead
_STALE_SECONDS = WorkerProcess.STALE_THRESHOLD_SECONDS


class WorkerManager:
    """
    Manages the lifecycle of background WorkerEngine subprocesses.

    Responsibilities:
    - Prune stale/crashed workers in the DB
    - Detect whether any healthy workers are alive
    - Spawn a new worker subprocess when none are running
    - Expose worker status for system health checks
    """

    def __init__(self, db: Session):
        self.db = db

    # ── Internal helpers ───────────────────────────────────────────────────

    def _now(self) -> datetime:
        return datetime.now(timezone.utc)

    def _is_pid_alive(self, pid: int) -> bool:
        """Check if the OS process is still running (cross-platform)."""
        try:
            os.kill(pid, 0)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False

    # ── Core operations ────────────────────────────────────────────────────

    def prune_stale_workers(self) -> int:
        """
        Mark any RUNNING/STARTING workers with a stale heartbeat (or dead PID)
        as CRASHED so the system knows they are gone.
        Returns the number of records updated.
        """
        stale_cutoff = self._now() - timedelta(seconds=_STALE_SECONDS)
        candidates = self.db.query(WorkerProcess).filter(
            WorkerProcess.status.in_(["STARTING", "RUNNING"])
        ).all()

        pruned = 0
        for w in candidates:
            heartbeat_stale = (w.last_heartbeat is None) or (w.last_heartbeat < stale_cutoff)
            pid_dead = not self._is_pid_alive(w.pid)

            if heartbeat_stale or pid_dead:
                w.status     = "CRASHED"
                w.stopped_at = self._now()
                pruned += 1
                logger.warning(
                    "Worker %s (PID %s) marked CRASHED — heartbeat_stale=%s, pid_dead=%s",
                    w.worker_id, w.pid, heartbeat_stale, pid_dead,
                )

        if pruned:
            self.db.commit()
        return pruned

    def get_active_workers(self) -> List[WorkerProcess]:
        """Return workers currently in STARTING or RUNNING state with a fresh heartbeat."""
        stale_cutoff = self._now() - timedelta(seconds=_STALE_SECONDS)
        return self.db.query(WorkerProcess).filter(
            WorkerProcess.status.in_(["STARTING", "RUNNING"]),
            WorkerProcess.last_heartbeat >= stale_cutoff
        ).all()

    def ensure_worker_running(self) -> Optional[WorkerProcess]:
        """
        Main entry-point called before enqueueing background jobs.

        1. Prune stale records
        2. If at least one healthy worker exists → return None (no spawn needed)
        3. Otherwise → spawn a new worker subprocess and record it in DB
        Returns the newly created WorkerProcess if spawned, else None.
        """
        self.prune_stale_workers()

        active = self.get_active_workers()
        if active:
            logger.debug("ensure_worker_running: %d active worker(s) found, skip spawn.", len(active))
            return None

        return self._spawn_worker()

    def _spawn_worker(self) -> WorkerProcess:
        """Spawn a new WorkerEngine subprocess and register it in the DB."""
        import uuid as _uuid
        worker_id = f"worker-mcp-{_uuid.uuid4().hex[:8]}"

        # Build the command: python -m jarvis.engine.jobs.worker --worker-id <id>
        cmd = [
            sys.executable,
            "-m", "jarvis.engine.jobs.worker",
            "--worker-id", worker_id,
        ]

        proc = subprocess.Popen(
            cmd,
            cwd=_PROJECT_ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # Detach from parent process so it survives MCP subprocess lifecycle
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
        )

        record = WorkerProcess(
            worker_id  = worker_id,
            pid        = proc.pid,
            hostname   = socket.gethostname(),
            status     = "STARTING",
            started_at = self._now(),
        )
        self.db.add(record)
        self.db.commit()
        self.db.refresh(record)

        logger.info("Spawned worker %s with PID %s", worker_id, proc.pid)
        return record

    # ── Status helpers ─────────────────────────────────────────────────────

    def get_all_workers(self) -> List[WorkerProcess]:
        """Return all worker records ordered by start time desc."""
        return self.db.query(WorkerProcess).order_by(
            WorkerProcess.started_at.desc()
        ).all()

    def get_worker_summary(self) -> dict:
        """Return a compact summary dict suitable for system status."""
        self.prune_stale_workers()
        active = self.get_active_workers()
        all_wkrs = self.get_all_workers()
        crashed  = [w for w in all_wkrs if w.status == "CRASHED"]
        return {
            "active_count":  len(active),
            "pids":          [w.pid for w in active],
            "worker_ids":    [w.worker_id for w in active],
            "crashed_count": len(crashed),
        }

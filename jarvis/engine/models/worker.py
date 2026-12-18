import uuid
import socket
from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, DateTime
from jarvis.kernel.db import Base


def generate_uuid():
    return str(uuid.uuid4())


def utc_now():
    return datetime.now(timezone.utc)


class WorkerProcess(Base):
    """
    Tracks spawned background worker subprocesses.
    Workers register on startup, update last_heartbeat every ~10s,
    and mark themselves STOPPED on clean shutdown.
    A record with last_heartbeat older than STALE_THRESHOLD_SECONDS is
    considered CRASHED and eligible for replacement.
    """

    __tablename__ = "worker_processes"

    STALE_THRESHOLD_SECONDS = 30  # heartbeats older than this = dead

    id            = Column(String(36),  primary_key=True, default=generate_uuid)
    worker_id     = Column(String(100), nullable=False, unique=True)   # logical name e.g. "worker-mcp-1"
    pid           = Column(Integer,     nullable=False)
    hostname      = Column(String(255), nullable=False, default=socket.gethostname)
    status        = Column(String(50),  nullable=False, default="STARTING")  # STARTING | RUNNING | STOPPED | CRASHED

    started_at      = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    last_heartbeat  = Column(DateTime(timezone=True), nullable=True)
    stopped_at      = Column(DateTime(timezone=True), nullable=True)

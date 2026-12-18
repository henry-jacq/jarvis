import json
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, and_
from jarvis.engine.models.queue import QueueMessage
from jarvis.engine.schemas.queue import QueueMessageCreate
from jarvis.kernel.config import settings

logger = logging.getLogger(__name__)

class QueueService:
    """
    Generic Primary DB Queue Service.
    Manages work payloads in MySQL (`queue_messages` table).
    Optional secondary Redis dispatch notification when REDIS_URL is configured.
    """

    def __init__(self, db: Session):
        self.db = db

    def enqueue(self, payload: QueueMessageCreate) -> QueueMessage:
        now = datetime.now(timezone.utc)
        available_at = now + timedelta(seconds=payload.delay_seconds) if payload.delay_seconds > 0 else now

        msg = QueueMessage(
            topic=payload.topic,
            payload_type=payload.payload_type,
            payload=payload.payload,
            status="PENDING",
            priority=payload.priority,
            max_attempts=payload.max_attempts,
            available_at=available_at
        )
        self.db.add(msg)
        self.db.commit()
        self.db.refresh(msg)

        # Optional Redis secondary dispatch notification
        self._notify_redis_subscribers(msg)

        return msg

    def claim_next_message(self, worker_id: str, topic: str = "default") -> Optional[QueueMessage]:
        """
        Atomically claims the next available message.

        Claimable = PENDING and due, or CLAIMED with a lock older than
        QUEUE_VISIBILITY_TIMEOUT_SECONDS (its worker died mid-processing).
        The claim is a conditional UPDATE guarded by (status, attempts), so two
        workers can never claim the same message on any database backend.
        """
        now = datetime.now(timezone.utc)
        stale_cutoff = now - timedelta(seconds=settings.QUEUE_VISIBILITY_TIMEOUT_SECONDS)

        candidates = self.db.query(QueueMessage).filter(
            QueueMessage.topic == topic,
            or_(
                and_(QueueMessage.status == "PENDING", QueueMessage.available_at <= now),
                and_(QueueMessage.status == "CLAIMED", QueueMessage.locked_at < stale_cutoff),
            )
        ).order_by(QueueMessage.priority.desc(), QueueMessage.created_at.asc()).limit(10).all()

        for msg in candidates:
            prev_status, prev_attempts = msg.status, msg.attempts
            guard = self.db.query(QueueMessage).filter(
                QueueMessage.id == msg.id,
                QueueMessage.status == prev_status,
                QueueMessage.attempts == prev_attempts,
            )

            if prev_status == "CLAIMED" and prev_attempts >= msg.max_attempts:
                # Orphaned on its final attempt: give up rather than run it again.
                if guard.update({
                    QueueMessage.status: "DEAD_LETTER",
                    QueueMessage.locked_at: None,
                    QueueMessage.locked_by: None,
                    QueueMessage.last_error: "Worker lock expired on final attempt.",
                }, synchronize_session=False):
                    logger.warning("Queue message %s dead-lettered after orphaned final attempt.", msg.id)
                self.db.commit()
                continue

            updated = guard.update({
                QueueMessage.status: "CLAIMED",
                QueueMessage.locked_at: now,
                QueueMessage.locked_by: worker_id,
                QueueMessage.attempts: prev_attempts + 1,
            }, synchronize_session=False)
            self.db.commit()
            if updated == 1:
                if prev_status == "CLAIMED":
                    logger.warning("Reclaimed orphaned queue message %s (previous lock expired).", msg.id)
                self.db.refresh(msg)
                return msg
            self.db.expire(msg)  # another worker won the race; try the next candidate
        return None

    def dead_letter_message(self, message_id: str, error_msg: str) -> Optional[QueueMessage]:
        msg = self.db.query(QueueMessage).filter(QueueMessage.id == message_id).first()
        if msg:
            msg.status = "DEAD_LETTER"
            msg.last_error = error_msg
            msg.locked_at = None
            msg.locked_by = None
            self.db.commit()
            self.db.refresh(msg)
        return msg

    def complete_message(self, message_id: str) -> Optional[QueueMessage]:
        msg = self.db.query(QueueMessage).filter(QueueMessage.id == message_id).first()
        if msg:
            msg.status = "COMPLETED"
            msg.locked_at = None
            msg.locked_by = None
            self.db.commit()
            self.db.refresh(msg)
        return msg

    def fail_message(self, message_id: str, error_msg: str) -> Optional[QueueMessage]:
        msg = self.db.query(QueueMessage).filter(QueueMessage.id == message_id).first()
        if msg:
            msg.last_error = error_msg
            now = datetime.now(timezone.utc)
            if msg.attempts >= msg.max_attempts:
                msg.status = "DEAD_LETTER"
                msg.locked_at = None
                msg.locked_by = None
            else:
                # Exponential backoff delay: 5s, 20s, 80s
                backoff_seconds = (4 ** (msg.attempts - 1)) * 5
                msg.status = "PENDING"
                msg.available_at = now + timedelta(seconds=backoff_seconds)
                msg.locked_at = None
                msg.locked_by = None
            self.db.commit()
            self.db.refresh(msg)
        return msg

    def get_queue_status(self) -> Dict[str, Any]:
        counts = self.db.query(QueueMessage.status, func.count(QueueMessage.id)).group_by(QueueMessage.status).all()
        return {status: count for status, count in counts}

    def _notify_redis_subscribers(self, msg: QueueMessage):
        if settings.REDIS_URL:
            try:
                import redis
                r = redis.Redis.from_url(settings.REDIS_URL)
                r.publish(f"jarvis_queue:{msg.topic}", json.dumps({"message_id": msg.id, "type": msg.payload_type}))
            except Exception as e:
                logger.warning(f"Redis notification fallback notice: {e}")

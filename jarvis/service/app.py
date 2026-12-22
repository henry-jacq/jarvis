import os
import threading
import time
import logging
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager

from jarvis.kernel.config import settings
from jarvis.kernel.db import SessionLocal
from jarvis.engine import domain_events
from jarvis.engine.bootstrap import prepare_database
from jarvis.engine.facade import Jarvis, NotFound
from jarvis.engine.policy.confirm import ConfirmationRequired, pairing_key
from jarvis.service.api.v1.router import api_v1_router
from jarvis.service.api.v1.events import router as events_router
from jarvis.service.auth import require_token, service_token
from jarvis.engine.tools.tool_registry import ToolRegistry
from jarvis.engine.jobs.scheduler_service import SchedulerService
from jarvis.engine.jobs.worker import WorkerEngine
import jarvis.engine.models # Ensure all ORM models are loaded into Base.metadata

logger = logging.getLogger(__name__)

# Global flag for background threads
running_flag = True

def background_worker_loop():
    worker = WorkerEngine(worker_id="embedded-worker")
    logger.info("Embedded background worker thread started.")
    while running_flag:
        db = SessionLocal()
        try:
            processed = worker.process_one_message(db)
            if not processed:
                time.sleep(1.0)
        except Exception as e:
            logger.error(f"Embedded worker error: {e}")
            time.sleep(2.0)
        finally:
            db.close()

def background_scheduler_loop():
    logger.info("Embedded scheduler thread started.")
    while running_flag:
        db = SessionLocal()
        try:
            Jarvis(db).expire_approvals()
            scheduler = SchedulerService(db)
            scheduler.evaluate_schedules()
        except Exception as e:
            logger.error(f"Embedded scheduler error: {e}")
        finally:
            db.close()
        time.sleep(10.0) # Evaluate schedules every 10 seconds

@asynccontextmanager
async def lifespan(app: FastAPI):
    global running_flag
    running_flag = True
    
    # 1. Bring the database schema up to date (Alembic; adopts pre-migration databases)
    prepare_database()

    # Domain events from request and worker threads are delivered on this loop.
    domain_events.bus.attach_loop()

    # Create the service token on first run, so clients can read it from the keyring.
    service_token()
    # And the desktop pairing key, so only the desktop can mint ConfirmTokens.
    pairing_key(create=True)
    
    # 2. Register builtin safe tools into DB registry
    db = SessionLocal()
    try:
        tool_registry = ToolRegistry(db)
        tool_registry.register_builtin_tools()
    finally:
        db.close()
        
    # Record every engine LLM call (agents, workflows) for the Usage panel and the spend cap.
    from jarvis.engine.assistant.usage import engine_usage_recorder
    from jarvis.engine.llm import add_usage_listener, remove_usage_listener

    usage_recorder = engine_usage_recorder(SessionLocal)
    add_usage_listener(usage_recorder)

    # 3. Start embedded background worker thread
    worker_thread = threading.Thread(target=background_worker_loop, daemon=True)
    worker_thread.start()

    # 4. Start embedded scheduler thread
    scheduler_thread = threading.Thread(target=background_scheduler_loop, daemon=True)
    scheduler_thread.start()

    yield

    running_flag = False
    remove_usage_listener(usage_recorder)
    domain_events.bus.detach_loop()

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Jarvis: Secure, Context-Aware Agent Runtime & Orchestration Platform",
    lifespan=lifespan
)

@app.exception_handler(ConfirmationRequired)
async def confirmation_required(_request: Request, exc: ConfirmationRequired) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": str(exc)})


@app.exception_handler(NotFound)
async def not_found(_request: Request, exc: NotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.get("/")
def root():
    return {
        "status": "online",
        "platform": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "docs_url": "/docs"
    }


@app.get("/health")
def health():
    """Open (no token): lets clients find out whether the service is up."""
    return {"status": "ok", "version": settings.VERSION, "pid": os.getpid()}


# Every API route needs the service token; the WebSocket route checks it itself.
app.include_router(api_v1_router, prefix=settings.API_V1_STR, dependencies=[Depends(require_token)])
app.include_router(events_router, prefix=settings.API_V1_STR)

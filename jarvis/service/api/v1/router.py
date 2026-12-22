from fastapi import APIRouter
from jarvis.service.api.v1.settings import router as settings_router
from jarvis.service.api.v1.conversations import router as conversations_router
from jarvis.service.api.v1.projects import router as projects_router
from jarvis.service.api.v1.agents import router as agents_router
from jarvis.service.api.v1.memory import router as memory_router
from jarvis.service.api.v1.tools import router as tools_router
from jarvis.service.api.v1.executions import router as executions_router
from jarvis.service.api.v1.queue import router as queue_router
from jarvis.service.api.v1.jobs import router as jobs_router
from jarvis.service.api.v1.schedules import router as schedules_router
from jarvis.service.api.v1.workflows import router as workflows_router
from jarvis.service.api.v1.audit import router as audit_router
from jarvis.service.api.v1.llm import router as llm_router
from jarvis.service.api.v1.system import router as system_router
from jarvis.service.api.v1.approvals import router as approvals_router
from jarvis.service.api.v1.assistant import router as assistant_router
from jarvis.service.api.v1.connectors import router as connectors_router

api_v1_router = APIRouter()
api_v1_router.include_router(settings_router)
api_v1_router.include_router(conversations_router)
api_v1_router.include_router(projects_router)
api_v1_router.include_router(agents_router)
api_v1_router.include_router(memory_router)
api_v1_router.include_router(tools_router)
api_v1_router.include_router(executions_router)
api_v1_router.include_router(queue_router)
api_v1_router.include_router(jobs_router)
api_v1_router.include_router(schedules_router)
api_v1_router.include_router(workflows_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(llm_router)
api_v1_router.include_router(system_router)
api_v1_router.include_router(approvals_router)
api_v1_router.include_router(assistant_router)
api_v1_router.include_router(connectors_router)

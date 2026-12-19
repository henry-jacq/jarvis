from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException

from jarvis.engine.facade import Jarvis
from jarvis.engine.policy.confirm import ConfirmationRequired
from jarvis.engine.schemas.execution import (
    ApprovalDecisionRequest,
    ApprovalRequestResponse,
    ExecutionEventResponse,
    ExecutionRequest,
    ExecutionResponse,
)
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/executions", tags=["Executions"])


@router.get("/approvals/pending", response_model=List[ApprovalRequestResponse])
def list_pending_approvals(jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.pending_approvals()


@router.post("/{execution_id}/approvals/{approval_id}/decision", response_model=ExecutionResponse)
def submit_approval_decision(
    execution_id: str,
    approval_id: str,
    payload: ApprovalDecisionRequest,
    x_jarvis_confirm: Optional[str] = Header(None, description="ConfirmToken, for on-screen-only approvals"),
    jarvis: Jarvis = Depends(get_jarvis),
):
    try:
        return jarvis.decide_approval(
            execution_id=execution_id,
            approval_id=approval_id,
            decision=payload.decision,
            feedback=payload.feedback,
            confirm_token=x_jarvis_confirm,
        )
    except ConfirmationRequired:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to submit decision: {str(e)}")


@router.post("/submit", response_model=ExecutionResponse)
def submit_execution(payload: ExecutionRequest, jarvis: Jarvis = Depends(get_jarvis)):
    try:
        return jarvis.run_task(
            task=payload.task,
            agent_id=payload.agent_id,
            project_id=payload.project_id,
            override_config=payload.override_config,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Execution error: {str(e)}")


@router.get("", response_model=List[ExecutionResponse])
def list_executions(
    status: Optional[str] = None,
    type: Optional[str] = None,
    limit: Optional[int] = None,
    jarvis: Jarvis = Depends(get_jarvis),
):
    return jarvis.list_executions(status=status, type=type, limit=limit)


@router.get("/{execution_id}", response_model=ExecutionResponse)
def get_execution(execution_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.get_execution(execution_id)


@router.get("/{execution_id}/events", response_model=List[ExecutionEventResponse])
def get_execution_events(execution_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.execution_events(execution_id)

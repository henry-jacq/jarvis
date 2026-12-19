from typing import List

from fastapi import APIRouter, Depends, HTTPException

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.execution import ExecutionResponse
from jarvis.engine.schemas.workflow import (
    ExecutionCheckpointResponse,
    WorkflowGraphResponse,
    WorkflowCreate,
    WorkflowExecutionRequest,
    WorkflowResponse,
    WorkflowVersionCreate,
    WorkflowVersionResponse,
)
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/workflows", tags=["Workflows"])


@router.post("", response_model=WorkflowResponse)
def create_workflow(payload: WorkflowCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.create_workflow(payload)


@router.get("", response_model=List[WorkflowResponse])
def list_workflows(jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.list_workflows()


@router.get("/{workflow_id}", response_model=WorkflowResponse)
def get_workflow(workflow_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.get_workflow(workflow_id)


@router.get("/{workflow_id}/graph", response_model=WorkflowGraphResponse)
def get_workflow_graph(workflow_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    workflow, version, details = jarvis.workflow_graph(workflow_id)
    return {
        "workflow": workflow,
        "version": version.version if version else None,
        "nodes": details.get("nodes", []),
        "edges": details.get("edges", []),
        "agent_bindings": details.get("bindings", []),
    }


@router.post("/{workflow_id}/versions", response_model=WorkflowVersionResponse)
def publish_workflow_version(workflow_id: str, payload: WorkflowVersionCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.publish_workflow_version(workflow_id, payload)


@router.post("/submit", response_model=ExecutionResponse)
def submit_workflow_execution(payload: WorkflowExecutionRequest, jarvis: Jarvis = Depends(get_jarvis)):
    try:
        return jarvis.run_workflow(
            workflow_id=payload.workflow_id,
            task=payload.task,
            project_id=payload.project_id,
            override_config=payload.override_config,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Workflow execution error: {str(e)}")


@router.get("/executions/{execution_id}/checkpoints", response_model=List[ExecutionCheckpointResponse])
def get_execution_checkpoints(execution_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.execution_checkpoints(execution_id)

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.job import JobAttemptResponse, JobCreate, JobResponse
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/jobs", tags=["Jobs"])


@router.post("/submit", response_model=JobResponse)
def submit_job(payload: JobCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.submit_job(payload)


@router.get("", response_model=List[JobResponse])
def list_jobs(status: Optional[str] = None, limit: Optional[int] = None, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.list_jobs(status=status, limit=limit)


@router.get("/{job_id}", response_model=JobResponse)
def get_job(job_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    job = JobResponse.model_validate(jarvis.get_job(job_id))
    job.attempts_history = [JobAttemptResponse.model_validate(a) for a in jarvis.job_attempts(job_id)]
    return job


@router.post("/{job_id}/cancel", response_model=JobResponse)
def cancel_job(job_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    try:
        return jarvis.cancel_job(job_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{job_id}/attempts", response_model=List[JobAttemptResponse])
def get_job_attempts(job_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.job_attempts(job_id)

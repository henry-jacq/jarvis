from typing import List

from fastapi import APIRouter, Depends

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.schedule import ScheduleCreate, ScheduleResponse
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/schedules", tags=["Schedules"])


@router.post("", response_model=ScheduleResponse)
def create_schedule(payload: ScheduleCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.create_schedule(payload)


@router.get("", response_model=List[ScheduleResponse])
def list_schedules(jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.list_schedules()


@router.get("/{schedule_id}", response_model=ScheduleResponse)
def get_schedule(schedule_id: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.get_schedule(schedule_id)


@router.post("/evaluate")
def evaluate_schedules(jarvis: Jarvis = Depends(get_jarvis)):
    return {"status": "success", "triggered_jobs": jarvis.evaluate_schedules()}

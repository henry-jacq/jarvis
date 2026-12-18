from typing import List, Optional

from fastapi import APIRouter, Depends

from jarvis.engine.facade import Jarvis
from jarvis.engine.schemas.setting import AppSettingCreate, AppSettingResponse
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/settings", tags=["App Settings"])


@router.post("", response_model=AppSettingResponse)
def create_or_update_setting(payload: AppSettingCreate, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.set_setting(payload)


@router.get("", response_model=List[AppSettingResponse])
def list_settings(category: Optional[str] = None, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.list_settings(category=category)


@router.get("/{key}", response_model=AppSettingResponse)
def get_setting(key: str, jarvis: Jarvis = Depends(get_jarvis)):
    return jarvis.get_setting(key)

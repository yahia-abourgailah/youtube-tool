from fastapi import APIRouter, Depends, HTTPException
from .. import schemas
from .. import auth
from ..roles import Role
from ..utils import settings as settings_util

router = APIRouter()

@router.get("/", response_model=schemas.Settings)
def read_settings():
    return settings_util.get_settings()

@router.post("/", response_model=schemas.Settings, dependencies=[Depends(auth.require_role(Role.ADMIN))])
def update_settings(settings: schemas.Settings):
    if not 0 < settings.min_chunk_len <= settings.max_chunk_len:
        raise HTTPException(status_code=422, detail="min_chunk_len must be positive and not greater than max_chunk_len")
    settings_util.save_settings(settings.model_dump())
    return settings

@router.post("/reset", response_model=schemas.Settings, dependencies=[Depends(auth.require_role(Role.ADMIN))])
def reset_settings():
    settings_util.save_settings(settings_util.DEFAULT_SETTINGS)
    return settings_util.DEFAULT_SETTINGS

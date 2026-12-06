from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session
from . import models, database
from .api import auth as auth_api, channels, videos, chunks, jobs, export, logs, settings, transcribe, qa, users
from . import auth
from .utils import json_logging, logging as activity_log
import os
import logging

json_logging.configure_logging()
logger = logging.getLogger(__name__)

app = FastAPI(title="Egyptian ASR Dataset Builder")


_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]
_allow_all_origins = "*" in _origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _allow_all_origins else _origins,
    allow_credentials=not _allow_all_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _record_change(user_id: int, email: str, description: str) -> None:
    try:
        with database.SessionLocal() as db:
            activity_log.log_activity(db, f"{email}: {description}", user_id=user_id)
    except Exception as exc:
        logger.error(f"Could not record audit entry for {email} ({description}): {exc}")


@app.middleware("http")
async def audit_changes(request: Request, call_next):
    """Record every successful change in the activity log, with the user who made it."""
    response = await call_next(request)
    audit_user = getattr(request.state, "audit_user", None)
    if audit_user is not None and request.method not in auth.READ_METHODS and response.status_code < 400:
        user_id, email = audit_user
        await run_in_threadpool(_record_change, user_id, email, f"{request.method} {request.url.path}")
    return response


@app.exception_handler(DataError)
def invalid_database_value(request: Request, exc: DataError) -> JSONResponse:
    """Values the database rejects (e.g. ids beyond its integer range) are client errors."""
    logger.warning(f"Rejected by the database on {request.url.path}: {exc.orig}")
    return JSONResponse(status_code=422, content={"detail": "Value out of range or invalid for the database"})


API_PREFIX = "/api/v1"
PROTECTED = [Depends(auth.require_access)]

app.include_router(auth_api.router, prefix=f"{API_PREFIX}/auth", tags=["auth"])
app.include_router(users.router, prefix=f"{API_PREFIX}/users", tags=["users"], dependencies=PROTECTED)
app.include_router(channels.router, prefix=f"{API_PREFIX}/channels", tags=["channels"], dependencies=PROTECTED)
app.include_router(videos.router, prefix=f"{API_PREFIX}/videos", tags=["videos"], dependencies=PROTECTED)
app.include_router(chunks.router, prefix=f"{API_PREFIX}/chunks", tags=["chunks"], dependencies=PROTECTED)
app.include_router(jobs.router, prefix=f"{API_PREFIX}/jobs", tags=["jobs"], dependencies=PROTECTED)
app.include_router(export.router, prefix=f"{API_PREFIX}/export", tags=["export"], dependencies=PROTECTED)
app.include_router(logs.router, prefix=f"{API_PREFIX}/logs", tags=["logs"], dependencies=PROTECTED)
app.include_router(settings.router, prefix=f"{API_PREFIX}/settings", tags=["settings"], dependencies=PROTECTED)
app.include_router(transcribe.router, prefix=f"{API_PREFIX}/transcribe", tags=["transcribe"], dependencies=PROTECTED)
app.include_router(qa.router, prefix=f"{API_PREFIX}/qa", tags=["qa"], dependencies=PROTECTED)

@app.get("/")
async def root():
    return {"message": "Egyptian ASR Dataset Builder API"}

@app.get("/health")
def health(db: Session = Depends(database.get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}

@app.get(f"{API_PREFIX}/stats", dependencies=[Depends(auth.require_access)])
def get_stats(db: Session = Depends(database.get_db)):
    total_videos = db.query(models.Video).count()
    processed_videos = db.query(models.Video).filter(models.Video.status == "completed").count()
    failed_videos = db.query(models.Video).filter(models.Video.status == "failed").count()
    total_chunks = db.query(models.AudioChunk).count()
    
    total_duration = db.query(models.func.sum(models.AudioChunk.duration)).scalar() or 0
    
    return {
        "total_videos": total_videos,
        "processed_videos": processed_videos,
        "failed_videos": failed_videos,
        "total_chunks": total_chunks,
        "total_duration_hours": total_duration / 3600
    }

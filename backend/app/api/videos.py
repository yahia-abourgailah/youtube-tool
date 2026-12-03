from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import Session, joinedload
from typing import List, Optional
from .. import models, schemas, database
from ..tasks.download import queue_video_download
from ..utils import storage, deletion
from .. import auth
from ..roles import Role
import logging

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_DB_INTEGER = 2**31 - 1
SORTABLE_COLUMNS = frozenset(models.Video.__table__.columns.keys())

@router.get("/", response_model=schemas.PaginatedVideos)
def read_videos(
    channel_id: Optional[int] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    size: int = 20,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    db: Session = Depends(database.get_db)
):
    query = db.query(models.Video).options(joinedload(models.Video.channel))
    if channel_id:
        query = query.filter(models.Video.channel_id == channel_id)
    if status:
        query = query.filter(models.Video.status == status)
    if search:
        # Search in id, video_id or title
        search_filter = f"%{search}%"
        filters = [
            models.Video.video_id.ilike(search_filter),
            models.Video.title.ilike(search_filter)
        ]
        
        # If search is a number, also search by internal ID
        if search.isascii() and search.isdigit() and int(search) <= MAX_DB_INTEGER:
            filters.append(models.Video.id == int(search))
            
        query = query.filter(or_(*filters))
    
    # Dynamic sorting
    if sort_by in SORTABLE_COLUMNS:
        column = models.Video.__table__.columns[sort_by]
        if sort_order == "desc":
            query = query.order_by(column.desc())
        else:
            query = query.order_by(column.asc())
    else:
        query = query.order_by(models.Video.created_at.desc())

    total = query.count()
    pages = (total + size - 1) // size
    skip = (page - 1) * size
    items = query.offset(skip).limit(size).all()
    
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": pages
    }

def _has_chunks():
    return exists().where(models.AudioChunk.video_id == models.Video.id)


def _require_admin_to_discard_chunks(db: Session, video: models.Video, user: models.User) -> None:
    """Re-downloading a video deletes its chunks and transcripts; only admins may do that."""
    has_chunks = db.query(models.AudioChunk.id).filter(models.AudioChunk.video_id == video.id).first() is not None
    if has_chunks and not auth.has_role(user, Role.ADMIN):
        raise HTTPException(status_code=403, detail="This video has chunks; re-downloading it requires the admin role")


def _requeueable_by(user: models.User):
    """Videos ``user`` may re-queue in bulk: never ones whose chunks a re-download would delete, unless admin."""
    return _requeueable() if auth.has_role(user, Role.ADMIN) else and_(_requeueable(), ~_has_chunks())


def _requeueable():
    """Failed videos, plus pending ones with no live Celery task."""
    return or_(
        models.Video.status == "failed",
        and_(models.Video.status == "pending", models.Video.celery_task_id == None),
    )


@router.post("/retry-all")
def retry_all_videos(db: Session = Depends(database.get_db), user: models.User = Depends(auth.current_user)):
    videos = db.query(models.Video).filter(_requeueable_by(user)).all()
    triggered_count = 0
    for video in videos:
        try:
            queue_video_download(db, video)
            triggered_count += 1
        except Exception as exc:
            logger.error(f"Could not queue video {video.id}: {exc}")

    return {"message": f"Retry triggered for {triggered_count} videos"}

@router.post("/retry-failed")
def retry_failed_videos(db: Session = Depends(database.get_db), user: models.User = Depends(auth.current_user)):
    videos = db.query(models.Video).filter(_requeueable_by(user)).all()
    logger.info(f"Retry failed/pending: Found {len(videos)} videos in list")

    triggered_count = 0
    for video in videos:
        try:
            queue_video_download(db, video)
            triggered_count += 1
        except Exception as exc:
            logger.error(f"Could not queue video {video.id}: {exc}")

    logger.info(f"Retry triggered for {triggered_count} videos")
    return {"message": f"Retry triggered for {triggered_count} videos"}

@router.post("/{video_id}/retry")
def retry_video(video_id: int, force: bool = False, db: Session = Depends(database.get_db),
                user: models.User = Depends(auth.current_user)):
    video = db.query(models.Video).filter(models.Video.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    if video.status == "completed" and not force:
        raise HTTPException(
            status_code=400,
            detail="Video is already completed. Re-downloading deletes its chunks and transcripts; pass force=true to confirm.",
        )
    if video.status == "pending" and video.celery_task_id:
        raise HTTPException(status_code=409, detail="Video is already queued.")
    _require_admin_to_discard_chunks(db, video, user)
    job = queue_video_download(db, video)
    return {"message": "Retry triggered", "task_id": job.celery_task_id, "job_id": job.id}

@router.post("/{video_id}/stop")
def stop_video_task(video_id: int, db: Session = Depends(database.get_db)):
    video = db.query(models.Video).filter(models.Video.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    if video.status == "completed":
        raise HTTPException(status_code=409, detail="Video is completed; there is nothing to stop.")
    
    if video.celery_task_id:
        from ..celery_app import celery_app
        try:
            celery_app.control.revoke(video.celery_task_id, terminate=True)
        except Exception as e:
            # Task might have already finished or be unknown
            pass
    
    video.celery_task_id = None
    video.status = "failed"
    video.error_message = "Stopped by user"
    db.commit()
    return {"message": "Task stopped (force cleared)"}

@router.post("/{video_id}/reset")
def reset_video(video_id: int, force: bool = False, db: Session = Depends(database.get_db),
                user: models.User = Depends(auth.current_user)):
    video = db.query(models.Video).filter(models.Video.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    if video.status == "completed" and not force:
        raise HTTPException(
            status_code=400,
            detail="Video is already completed. Resetting re-downloads it and deletes its chunks and transcripts; pass force=true to confirm.",
        )
    _require_admin_to_discard_chunks(db, video, user)
    
    video.status = "pending"
    video.celery_task_id = None
    video.retry_count = 0
    # Clear the previous error so the auto-retry sweep treats this as a fresh video
    video.error_message = None
    db.commit()
    return {"message": "Video reset"}

@router.post("/{video_id}/refine-vad", dependencies=[Depends(auth.require_role(Role.ADMIN))])
def refine_vad_video(video_id: int, db: Session = Depends(database.get_db)):
    video = db.query(models.Video).filter(models.Video.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
        
    from ..tasks.process import refine_vad_task
    task = refine_vad_task.delay(video.id)
    
    return {"message": "VAD refinement triggered", "task_id": task.id}


@router.post("/cleanup", dependencies=[Depends(auth.require_role(Role.ADMIN))])
def cleanup_storage(db: Session = Depends(database.get_db)):
    """Delete raw downloads and legacy transcript files, keeping processed chunks."""
    videos = db.query(models.Video).filter(models.Video.status.in_(["completed", "failed"])).all()
    deleted_count = 0
    for video in videos:
        deleted_count += storage.cleanup_video_sources(video)
    return {"message": f"Cleanup completed. Deleted {deleted_count} source/auxiliary files."}


@router.delete("/{video_id}", dependencies=[Depends(auth.require_role(Role.ADMIN))])
def delete_video(video_id: int, db: Session = Depends(database.get_db)):
    """Delete a video, its chunks, jobs and audio files."""
    video = db.query(models.Video).filter(models.Video.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    youtube_id = video.video_id
    deletion.delete_video(db, video)
    return {"message": f"Video {youtube_id} deleted"}

@router.get("/{video_id}/logs")
def get_video_logs(video_id: int, db: Session = Depends(database.get_db)):
    logs = db.query(models.ActivityLog).filter(models.ActivityLog.video_id == video_id).order_by(models.ActivityLog.created_at.desc()).all()
    return logs

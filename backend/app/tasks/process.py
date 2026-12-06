import os
from celery.exceptions import SoftTimeLimitExceeded
from ..celery_app import celery_app
from .. import models, database
from ..utils import audio, logging as activity_log, settings as settings_util, paths, storage
import logging

logger = logging.getLogger(__name__)


def _fail_active_download_job(db, video_id: int) -> None:
    """Mark the newest active download job for a video as failed."""
    job = db.query(models.Job).filter(
        models.Job.entity_id == str(video_id),
        models.Job.job_type == "download",
        models.Job.status.in_(["pending", "processing"]),
    ).order_by(models.Job.id.desc()).first()
    if not job:
        job = db.query(models.Job).filter(
            models.Job.entity_id == str(video_id),
            models.Job.job_type == "download",
        ).order_by(models.Job.id.desc()).first()
    if job:
        job.status = "failed"


@celery_app.task(bind=True, loglevel="INFO", time_limit=1800, soft_time_limit=1740)
def split_audio_task(self, video_id: int):
    """Split video audio into chunks based on silence."""
    pid = os.getpid()
    logger.info(f"[PID {pid}] --- split_audio_task STARTED for video_id: {video_id} ---")
    db = database.SessionLocal()
    try:
        video = db.query(models.Video).filter(models.Video.id == video_id).first()
        if not video:
            _fail_active_download_job(db, video_id)
            db.commit()
            return "Video not found"
        
        activity_log.log_activity(db, "Starting audio splitting...", video_id=video_id)
        video.status = "processing"
        for old_chunk in db.query(models.AudioChunk).filter(models.AudioChunk.video_id == video.id).all():
            if old_chunk.file_path:
                old_path = paths.resolve(old_chunk.file_path)
                if os.path.exists(old_path):
                    os.remove(old_path)
                sidecar = paths.transcript_path(old_chunk.file_path)
                if os.path.exists(sidecar):
                    os.remove(sidecar)
        db.query(models.AudioChunk).filter(models.AudioChunk.video_id == video.id).delete()
        db.commit()
    
        base_data_dir = paths.data_path()
        logger.info(f"Checking data path: {base_data_dir}")
        if not os.path.exists(base_data_dir):
            error_msg = f"Data path not found: {base_data_dir}. Is external drive mounted?"
            logger.error(error_msg)
            video.status = "failed"
            video.error_message = error_msg
            _fail_active_download_job(db, video_id)
            db.commit()
            return error_msg
            
        data_dir = os.path.join(base_data_dir, "channels", str(video.channel_id), "videos", str(video.video_id))
        audio_path = os.path.join(data_dir, f"{video.video_id}_audio.wav")
        if not os.path.exists(audio_path):
            for ext in ['mp4', 'webm', 'm4a', 'mp3']:
                test_path = os.path.join(data_dir, f"{video.video_id}_audio.{ext}")
                if os.path.exists(test_path):
                    audio_path = test_path
                    break
        
        if not os.path.exists(audio_path):
            video.status = "failed"
            video.error_message = "Audio file not found for splitting"
            _fail_active_download_job(db, video_id)
            db.commit()
            return "Audio not found"
            
        processing_settings = settings_util.get_settings()
        
        channel_id = video.channel_id if video.channel_id else None
        
        logger.info(f"Calling audio.split_audio_on_vad for video {video.video_id}")
        chunks = audio.split_audio_on_vad(
            audio_path=audio_path,
            output_dir=base_data_dir,
            video_id=video.video_id,
            channel_id=channel_id,
            **processing_settings.split_kwargs(),
        )
        
        transcript_text = ""

        valid_chunks_count = 0
        for c_data in chunks:
            valid_chunks_count += 1
            chunk = models.AudioChunk(
                chunk_id=c_data["chunk_id"],
                video_id=video.id,
                file_path=c_data["file_path"],
                duration=c_data["duration"],
                start_time=c_data["start_time"],
                end_time=c_data["end_time"],
                transcript_text=""
            )
            db.add(chunk)
            
        activity_log.log_activity(db, f"Audio split into {valid_chunks_count} VAD-verified chunks.", video_id=video_id)
        video.status = "completed"
        job = db.query(models.Job).filter(
            models.Job.entity_id == str(video_id),
            models.Job.job_type == "download",
            models.Job.status.in_(["pending", "processing"]),
        ).order_by(models.Job.id.desc()).first()
        if job:
            job.status = "completed"
            job.progress = 100
        db.commit()

        try:
            if valid_chunks_count and settings_util.get_settings().auto_transcribe:
                from .transcribe import queue_video_transcription
                task = queue_video_transcription(db, video.id)
                if task:
                    activity_log.log_activity(
                        db,
                        f"Queued automatic transcription (task {task.id}).",
                        video_id=video_id,
                    )
        except Exception as queue_err:
            logger.warning(f"Could not queue automatic transcription for video {video_id}: {queue_err}")
        
        try:
            storage.delete_source_audio(video)
            logger.info(f"Automated cleanup: Deleted source files for video {video.video_id}")
        except Exception as cleanup_err:
            logger.warning(f"Automated cleanup failed for video {video.video_id}: {cleanup_err}")
            
        logger.info(f"[PID {pid}] --- split_audio_task FINISHED for video_id: {video_id} ---")
            
    except Exception as e:
        db.rollback()
        if 'video' in locals() and video:
            activity_log.log_activity(db, f"Audio splitting failed: {str(e)}", video_id=video_id, level="error")
            video.status = "failed"
            video.error_message = str(e)
            _fail_active_download_job(db, video_id)
            db.commit()
        return str(e)
    finally:
        if 'video' in locals() and video and video.status in ["completed", "failed"]:
            try:
                storage.delete_source_audio(video)
            except Exception as cleanup_err:
                logger.warning(f"Failed to cleanup source files for video {video_id}: {cleanup_err}")
        db.close()
        
    return f"Processed chunks for video {video_id}"

MIN_PIECES_FOR_RESPLIT = 2


def _discard_unsplit_pieces(pieces: list, original_path: str) -> None:
    """Remove the files of a re-split that produced no real split.

    A chunk with no pause comes back as a single piece identical to the original;
    replacing the original with it would only drop its transcript and ASR metadata.
    """
    for piece in pieces:
        piece_path = piece["file_path"]
        if piece_path != original_path and os.path.exists(piece_path):
            os.remove(piece_path)


@celery_app.task(bind=True, loglevel="INFO", time_limit=1800, soft_time_limit=1740)
def reprocess_long_chunks_task(self):
    """Identify and split chunks that exceed the current max_chunk_len."""
    db = database.SessionLocal()
    try:
        settings = settings_util.get_settings()
        max_chunk_len = settings.max_chunk_len
        
        long_chunks = db.query(models.AudioChunk).filter(models.AudioChunk.duration > (max_chunk_len / 1000.0 + 1)).all()
        
        if not long_chunks:
            return "No lengthy chunks found."
            
        activity_log.log_activity(db, f"Starting refinement for {len(long_chunks)} lengthy chunks...", level="info")
        
        processed_ids = []
        for chunk in long_chunks:
            video_id = chunk.video.video_id
            old_file_path = chunk.file_path
            resolved_old_path = paths.resolve(old_file_path) if old_file_path else None
            
            
            channel_id = chunk.video.channel_id if chunk.video.channel_id else None
            
            base_data_dir = paths.data_path()
            
            try:
                new_sub_chunks = audio.split_audio_on_vad(
                    audio_path=resolved_old_path,
                    output_dir=base_data_dir,
                    video_id=f"{chunk.chunk_id}_ref",
                    channel_id=channel_id,
                    **settings.split_kwargs()
                )
            except SoftTimeLimitExceeded:
                raise
            except Exception as exc:
                logger.error(f"Could not re-split chunk {chunk.chunk_id}: {exc}")
                continue
            
            if len(new_sub_chunks) < MIN_PIECES_FOR_RESPLIT:
                _discard_unsplit_pieces(new_sub_chunks, resolved_old_path)
                continue

            if new_sub_chunks:
                for i, c_data in enumerate(new_sub_chunks):
                    new_chunk = models.AudioChunk(
                        chunk_id=c_data["chunk_id"],
                        video_id=chunk.video_id,
                        file_path=c_data["file_path"],
                        duration=c_data["duration"],
                        start_time=chunk.start_time + c_data["start_time"],
                        end_time=chunk.start_time + c_data["end_time"],
                        transcript_text=""
                    )
                    db.add(new_chunk)
                
                db.delete(chunk)
                if resolved_old_path and os.path.exists(resolved_old_path):
                    os.remove(resolved_old_path)
                sidecar = paths.transcript_path(old_file_path) if old_file_path else None
                if sidecar and os.path.exists(sidecar):
                    os.remove(sidecar)
                
                processed_ids.append(chunk.chunk_id)
                db.commit()
                
        activity_log.log_activity(db, f"Chunk refinement completed. Re-split {len(processed_ids)} giant chunks.", level="success")
        
        return f"Refined {len(processed_ids)} chunks."
        
    except Exception as e:
        db.rollback()
        logger.error(f"Error in reprocess_long_chunks: {e}")
        activity_log.log_activity(db, f"Chunk refinement failed: {str(e)}", level="error")
        db.close()
        raise Exception(str(e))
    db.close()
    return f"Refined {len(processed_ids)} chunks."

@celery_app.task(bind=True, loglevel="INFO", time_limit=1800, soft_time_limit=1740)
def refine_vad_task(self, video_id: int):
    """Refine existing chunks using VAD."""
    pid = os.getpid()
    logger.info(f"[PID {pid}] --- refine_vad_task STARTED for video_id: {video_id} ---")
    db = database.SessionLocal()
    try:
        video = db.query(models.Video).filter(models.Video.id == video_id).first()
        if not video:
            return "Video not found"
            
        activity_log.log_activity(db, "Starting VAD refinement...", video_id=video_id)
        
        chunks = db.query(models.AudioChunk).filter(models.AudioChunk.video_id == video.id).all()
        removed_count = 0
        total_count = len(chunks)
        
        for chunk in chunks:
            resolved_path = paths.resolve(chunk.file_path) if chunk.file_path else None
            if not resolved_path or not os.path.exists(resolved_path):
                db.delete(chunk)
                continue
                
            is_valid = audio.validate_speech(resolved_path)
            if not is_valid:
                try:
                    os.remove(resolved_path)
                except Exception:
                    pass
                sidecar = paths.transcript_path(chunk.file_path)
                if os.path.exists(sidecar):
                    try:
                        os.remove(sidecar)
                    except Exception:
                        pass
                db.delete(chunk)
                removed_count += 1
        
        db.commit()
        activity_log.log_activity(db, f"VAD Verification completed. Removed {removed_count}/{total_count} chunks.", video_id=video_id, level="success")
        logger.info(f"[PID {pid}] --- refine_vad_task FINISHED for video_id: {video_id} ---")
        return f"Removed {removed_count} chunks"
    except Exception as e:
        db.rollback()
        activity_log.log_activity(db, f"VAD refinement failed: {str(e)}", video_id=video_id, level="error")
        db.close()
        raise Exception(str(e))

    return f"Removed {removed_count} chunks"
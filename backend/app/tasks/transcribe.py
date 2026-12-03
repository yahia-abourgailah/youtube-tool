import os
import logging
import time
import requests
import redis
import io
import re
import uuid
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from typing import Optional
from pydub import AudioSegment, silence
from concurrent.futures import ThreadPoolExecutor, as_completed
from celery.signals import worker_ready
from ..celery_app import celery_app
from .. import models, database
from ..utils import logging as activity_log, settings as settings_util, paths

logger = logging.getLogger(__name__)

ASR_ENDPOINT = os.getenv("ASR_ENDPOINT", "http://107.170.20.205:8000/transcribe")
ASR_API_KEY = os.getenv("ASR_API_KEY")
ASR_API_SECRET = os.getenv("ASR_API_SECRET")
MAX_WORKERS = int(os.getenv("ASR_WORKERS", "5"))
# ASR server allows ASR_RATE_LIMIT requests per minute; pace calls across all workers via Redis
ASR_RATE_LIMIT = max(1, int(os.getenv("ASR_RATE_LIMIT", "30")))
ASR_MIN_INTERVAL_MS = int(60000 / ASR_RATE_LIMIT * 1.1)
ASR_MODEL_NAME = os.getenv("ASR_MODEL_NAME", "")
ASR_MODEL_VERSION = os.getenv("ASR_MODEL_VERSION", "")
ASR_LANGUAGE = os.getenv("ASR_LANGUAGE", "ar-EG")
# The ASR server drops the last words when speech runs to the very end of the file,
# so append trailing silence to the copy we send (the chunk file itself is unchanged)
ASR_PAD_MS = int(os.getenv("ASR_PAD_MS", "500"))
# Re-check each chunk's ending by transcribing its last ASR_TAIL_MS on its own (costs 1 extra request per chunk)
ASR_TAIL_CHECK = os.getenv("ASR_TAIL_CHECK", "true").lower() == "true"
ASR_TAIL_MS = int(os.getenv("ASR_TAIL_MS", "4000"))
ASR_RETRY_PADS_MS = [0, 1000, 250]
# Share of the tail clip's words that must appear, in order, at the end of the full transcript
ASR_TAIL_MATCH = float(os.getenv("ASR_TAIL_MATCH", "0.7"))
# Failed chunks are retried by the auto-transcription sweep with exponential
# backoff (15m, 30m, 1h, ...) capped here, so a bad chunk can't hammer the server.
MAX_BACKOFF_MINUTES = int(os.getenv("AUTO_TRANSCRIBE_MAX_BACKOFF_MINUTES", "360"))
VIDEO_LOCK_TTL_SECONDS = 24 * 3600
VIDEO_LOCK_REFRESH_SECONDS = 600
PROGRESS_EVERY_CHUNKS = 50
BACKOFF_STATE_TTL_SECONDS = 7 * 24 * 3600
FIRST_BACKOFF_MINUTES = 15
_redis = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))


def _video_lock_key(video_id: int) -> str:
    return f"transcribe:video:{video_id}"


def _video_lock_owner(video_id: int) -> Optional[str]:
    owner = _redis.get(_video_lock_key(video_id))
    return owner.decode() if isinstance(owner, bytes) else owner


def acquire_video_locks(video_ids, owner: str) -> set:
    """Lock videos for one transcription task and return the ids it now owns.

    A video already locked by another task is left out, so two tasks never send
    the same chunks to the ASR server.
    """
    owned = set()
    for video_id in video_ids:
        acquired = _redis.set(_video_lock_key(video_id), owner, nx=True, ex=VIDEO_LOCK_TTL_SECONDS)
        if acquired or _video_lock_owner(video_id) == owner:
            owned.add(video_id)
    return owned


class VideoLockKeeper:
    """Extends ``owner``'s video locks at most every VIDEO_LOCK_REFRESH_SECONDS.

    Call ``tick()`` from a long-running loop so locks outlive tasks that run past the TTL.
    """

    def __init__(self, video_ids, owner: str):
        self.video_ids = video_ids
        self.owner = owner
        self.last_refresh = time.monotonic()

    def tick(self) -> None:
        if time.monotonic() - self.last_refresh < VIDEO_LOCK_REFRESH_SECONDS:
            return
        self.last_refresh = time.monotonic()
        for video_id in self.video_ids:
            if _video_lock_owner(video_id) == self.owner:
                _redis.expire(_video_lock_key(video_id), VIDEO_LOCK_TTL_SECONDS)


def release_video_locks(video_ids, owner: str) -> None:
    """Release only the locks held by ``owner``."""
    for video_id in video_ids:
        if _video_lock_owner(video_id) == owner:
            _redis.delete(_video_lock_key(video_id))


def wait_for_asr_slot():
    """Block until this process may send the next ASR request (shared across processes)."""
    while not _redis.set("asr:rate_slot", 1, nx=True, px=ASR_MIN_INTERVAL_MS):
        time.sleep(0.2)


def _collect_asr_meta(data: dict, meta: dict) -> None:
    """Copy model/confidence/language metadata from an ASR response when present."""
    model = data.get("model") or data.get("model_name") or ASR_MODEL_NAME
    version = data.get("version") or data.get("model_version") or ASR_MODEL_VERSION
    language = data.get("language") or data.get("lang") or ASR_LANGUAGE
    confidence = data.get("confidence", data.get("score", data.get("probability")))

    if model:
        meta["asr_model"] = str(model)[:100]
    if version:
        meta["asr_version"] = str(version)[:100]
    if language:
        meta["language"] = str(language)[:20]
    if confidence is not None:
        try:
            meta["confidence"] = float(confidence)
        except (TypeError, ValueError):
            pass


def _asr_request(segment: AudioSegment, chunk_id: int, max_retries: int, meta_out: Optional[dict] = None) -> Optional[str]:
    """Send one audio segment to the ASR server. Returns the text ('' if none), or None on failure."""
    headers = {
        "X-API-Key": ASR_API_KEY,
        "X-API-Secret": ASR_API_SECRET,
    }
    audio_buffer = io.BytesIO()
    segment.export(audio_buffer, format="wav")

    for attempt in range(max_retries):
        try:
            wait_for_asr_slot()
            audio_buffer.seek(0)
            files = {"audio": ("chunk.raw", audio_buffer, "application/octet-stream")}
            response = requests.post(ASR_ENDPOINT, headers=headers, files=files, timeout=180)

            if response.status_code == 200:
                data = response.json()
                if meta_out is not None:
                    _collect_asr_meta(data, meta_out)
                return data.get("text", data.get("transcription", "")) or ""

            elif response.status_code == 429:
                wait_time = 60
                logger.warning(f"Rate limited on chunk {chunk_id}, waiting {wait_time}s (attempt {attempt + 1}/{max_retries})")
                time.sleep(wait_time)

            elif response.status_code >= 500:
                wait_time = 10 * (attempt + 1)
                logger.warning(f"Server error {response.status_code} on chunk {chunk_id}, waiting {wait_time}s (attempt {attempt + 1}/{max_retries})")
                time.sleep(wait_time)

            else:
                logger.error(f"ASR API error for chunk {chunk_id}: {response.status_code} - {response.text}")
                return None

        except requests.exceptions.Timeout:
            logger.warning(f"Timeout on chunk {chunk_id} (attempt {attempt + 1}/{max_retries})")
            time.sleep(5)
        except Exception as e:
            logger.error(f"Error processing chunk {chunk_id}: {e}")
            return None

    logger.error(f"Chunk {chunk_id} failed after {max_retries} retries")
    return None


def _padded(segment: AudioSegment, pad_ms: int) -> AudioSegment:
    if pad_ms <= 0:
        return segment
    return segment + AudioSegment.silent(duration=pad_ms, frame_rate=segment.frame_rate)


_AR_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_GLUED_PUNCT = re.compile(r"([.,،؛;:!?؟…]+)(?=\w)")
_AR_MARKS = re.compile(r"[\u064B-\u0652\u0640]|[^\w]")


def _tokens(text: str) -> list:
    """(original word, normalized word) pairs, so spelling variants like ة/ه or أ/ا still match."""
    pairs = []
    # "بتغني..كل" -> "بتغني.. كل": punctuation glued to the next word hides that word
    text = _GLUED_PUNCT.sub(r"\1 ", text)
    for word in text.split():
        norm = _AR_MARKS.sub("", word).lower().translate(_AR_LETTERS)
        if norm:
            pairs.append((word, norm))
    return pairs


def _closest_word(word: str, candidates: list) -> str:
    """The most similar candidate (exact match first), or the word itself if none is close enough."""
    if word in candidates:
        return word
    best = max(candidates, key=lambda c: SequenceMatcher(None, word, c).ratio(), default=None)
    return best if best is not None and _same_word(word, best) else word


def _same_word(a: str, b: str) -> bool:
    return a == b or SequenceMatcher(None, a, b).ratio() >= 0.75


def _tail_covered(full_text: str, tail_text: str) -> bool:
    """
    True if the words heard in the tail clip appear, in order, at the end of the full transcript.
    Checking only the last words isn't enough: when the speaker repeats a phrase the ASR keeps
    one copy, and the last words still match while the repetition is missing.
    """
    tail = [n for _, n in _tokens(tail_text)]
    if not tail:
        return True
    window = [n for _, n in _tokens(full_text)][-(len(tail) + 4):]
    if not all(any(_same_word(t, w) for w in window) for t in tail[-2:]):
        return False
    tail_norm = [_closest_word(t, window) for t in tail]
    matched = sum(b.size for b in SequenceMatcher(None, window, tail_norm, autojunk=False).get_matching_blocks())
    return matched / len(tail) >= ASR_TAIL_MATCH


def _stitch(full_text: str, tail_text: str) -> Optional[str]:
    """
    Append the words of the tail clip that come after the end of the full transcript.
    The tail clip starts inside the chunk, so its first words overlap the end of the
    full transcript. The overlap must end on the full transcript's last word, so we try
    each tail word similar to that last word as the end of the overlap, score how well the
    tail words before it agree with the end of the full transcript, and append what
    follows the best one. Returns None if no overlap is found.
    """
    tail = _tokens(tail_text)
    window = [n for _, n in _tokens(full_text)][-(len(tail) + 4):]
    if not tail or not window:
        return None
    tail_norm = [_closest_word(n, window) for _, n in tail]

    best_cut, best_score = None, 0.0
    for cut in range(1, len(tail) + 1):
        if not _same_word(tail_norm[cut - 1], window[-1]):
            continue
        overlap = tail_norm[:cut]
        context = window[-(cut + 2):]
        matched = sum(b.size for b in SequenceMatcher(None, context, overlap, autojunk=False).get_matching_blocks())
        score = matched / cut
        if score >= 0.5 and score >= best_score:
            best_cut, best_score = cut, score
    if best_cut is None:
        return None

    missing = tail[best_cut:]
    head = full_text.rstrip()
    # The full transcript often ends with a half word ("خطو"); replace it with the complete one
    if missing and window[-1] != tail_norm[best_cut - 1] and _same_word(window[-1], missing[0][1]):
        head = head.rsplit(maxsplit=1)[0] if " " in head else ""
    return f"{head} {' '.join(orig for orig, _ in missing)}".strip()


def _tail_clip(segment: AudioSegment) -> AudioSegment:
    """Last ~ASR_TAIL_MS of the chunk, starting at a pause so the first word isn't cut in half."""
    target = len(segment) - ASR_TAIL_MS
    lo, hi = max(0, target - 1500), min(len(segment), target + 1000)
    pauses = silence.detect_silence(segment[lo:hi], min_silence_len=100, silence_thresh=segment.dBFS - 16, seek_step=10)
    if pauses:
        mid = min(pauses, key=lambda p: abs(lo + (p[0] + p[1]) // 2 - target))
        target = lo + (mid[0] + mid[1]) // 2
    return segment[max(0, target):]


def transcribe_audio_file(file_path: str, chunk_id: int, max_retries: int = 5) -> tuple[Optional[str], dict]:
    """
    Transcribe one chunk file. The ASR server sometimes drops the last words of a file,
    so (when ASR_TAIL_CHECK is on) the last few seconds are also transcribed on their own;
    if those words are missing from the full transcript, retry with other paddings and
    finally append the missing words from the tail clip.

    Returns ``(text, metadata)``; metadata holds whatever model/confidence/language
    information the ASR server reported.
    """
    meta: dict = {}
    segment = AudioSegment.from_file(file_path)
    text = _asr_request(_padded(segment, ASR_PAD_MS), chunk_id, max_retries, meta_out=meta)
    if not text or not ASR_TAIL_CHECK or len(segment) < ASR_TAIL_MS + 2000:
        return text, meta

    tail_text = _asr_request(_padded(_tail_clip(segment), ASR_PAD_MS), chunk_id, max_retries)
    if not tail_text or _tail_covered(text, tail_text):
        return text, meta

    logger.info(f"Chunk {chunk_id}: transcript is missing its last words, retrying with other paddings")
    for pad_ms in ASR_RETRY_PADS_MS:
        retry_meta: dict = {}
        retry_text = _asr_request(_padded(segment, pad_ms), chunk_id, max_retries, meta_out=retry_meta)
        if retry_text and _tail_covered(retry_text, tail_text):
            logger.info(f"Chunk {chunk_id}: complete transcript with {pad_ms}ms padding")
            return retry_text, retry_meta

    stitched = _stitch(text, tail_text)
    if stitched is None:
        logger.warning(f"Chunk {chunk_id}: could not recover the missing ending, keeping transcript as is")
        return text, meta
    logger.info(f"Chunk {chunk_id}: appended missing ending from tail clip")
    return stitched, meta


def _already_transcribed(chunk_id: int) -> bool:
    """Whether the chunk already has a transcript, read in its own short transaction.

    Keeps no transaction open across the ASR call, so PgBouncer can reuse the
    server connection meanwhile.
    """
    with database.SessionLocal() as db:
        text = db.query(models.AudioChunk.transcript_text).filter(models.AudioChunk.id == chunk_id).scalar()
    return bool(text)


def process_chunk_transcription(chunk_id: int, file_path: str, max_retries: int = 5, force: bool = False) -> bool:
    """
    Helper function to transcribe a single chunk via external ASR API.
    Creates its own DB session to be thread-safe.
    """
    try:
        if not force and _already_transcribed(chunk_id):
            return True

        if not os.path.exists(paths.resolve(file_path)):
            logger.warning(f"Audio file not found: {file_path}")
            return False

        transcribed_text, meta = transcribe_audio_file(paths.resolve(file_path), chunk_id, max_retries)
        if transcribed_text is None:
            return False
        if not transcribed_text:
            logger.warning(f"Empty transcription for chunk {chunk_id}")
            return False

        return _save_transcript(chunk_id, file_path, transcribed_text, meta)
    except Exception as e:
        logger.error(f"Error processing chunk {chunk_id}: {e}")
        return False


def _save_transcript(chunk_id: int, file_path: str, transcribed_text: str, meta: dict) -> bool:
    """Store the transcript and provenance on the chunk, plus a ``.txt`` sidecar next to its audio."""
    with database.SessionLocal() as db:
        chunk = db.query(models.AudioChunk).filter(models.AudioChunk.id == chunk_id).first()
        if not chunk:
            return False
        chunk.transcript_text = transcribed_text
        if meta.get("asr_model"):
            chunk.asr_model = meta["asr_model"]
        if meta.get("asr_version"):
            chunk.asr_version = meta["asr_version"]
        if meta.get("language"):
            chunk.language = meta["language"]
        if meta.get("confidence") is not None:
            chunk.confidence = meta["confidence"]
        db.commit()
    try:
        with open(paths.transcript_path(file_path), "w", encoding="utf-8") as f:
            f.write(transcribed_text.strip())
    except Exception as e:
        logger.warning(f"Could not write transcript sidecar for chunk {chunk_id}: {e}")
    return True


@dataclass
class TranscriptionOutcome:
    succeeded: int = 0
    failed: int = 0
    failed_video_ids: set = field(default_factory=set)

    def summary(self) -> str:
        return f"Success: {self.succeeded}, Failed: {self.failed}"


def _update_job(db, task_id: str, job_id: Optional[int], status: Optional[str] = None,
                progress: Optional[float] = None) -> None:
    job = _find_job(db, task_id, job_id)
    if job:
        if status is not None:
            job.status = status
        if progress is not None:
            job.progress = progress
    db.commit()


def _transcribe_chunks(db, chunk_rows: list, task_id: str, job_id: Optional[int], force: bool,
                       outcome: TranscriptionOutcome) -> None:
    """Transcribe ``(chunk_id, file_path, video_id)`` rows in parallel, recording results in ``outcome``.

    Keeps the task's video locks alive and reports job progress while it runs.
    """
    total = len(chunk_rows)
    video_id_by_chunk = {chunk_id: video_id for chunk_id, _, video_id in chunk_rows}
    lock_keeper = VideoLockKeeper(set(video_id_by_chunk.values()), task_id)
    logger.info(f"Transcribing {total} chunks. ASR endpoint: {ASR_ENDPOINT}, workers: {MAX_WORKERS}")

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {
            executor.submit(process_chunk_transcription, chunk_id, path, force=force): chunk_id
            for chunk_id, path, _ in chunk_rows
        }
        for processed, future in enumerate(as_completed(futures), start=1):
            lock_keeper.tick()
            chunk_id = futures[future]
            try:
                succeeded = future.result()
            except Exception as exc:
                logger.error(f"Chunk {chunk_id} generated an exception: {exc}")
                succeeded = False
            if succeeded:
                outcome.succeeded += 1
            else:
                outcome.failed += 1
                outcome.failed_video_ids.add(video_id_by_chunk[chunk_id])

            if processed % PROGRESS_EVERY_CHUNKS == 0:
                logger.info(f"Progress: {processed}/{total} chunks processed. {outcome.summary()}")
                _update_job(db, task_id, job_id, progress=round(processed / total * 100, 1))


def _run_transcription_task(task_id: str, job_id: Optional[int], force: bool, label: str, select_chunks,
                            channel_id: Optional[int] = None) -> str:
    """Shared lifecycle of every transcription task.

    ``select_chunks(db, task_id)`` takes the video locks and returns
    ``(owned_video_ids, chunk_rows)``. This runs the chunks, finishes the job, releases
    the locks and records per-video backoff.
    """
    db = database.SessionLocal()
    owned_video_ids = set()
    outcome = TranscriptionOutcome()
    try:
        _update_job(db, task_id, job_id, status="processing")
        owned_video_ids, chunk_rows = select_chunks(db, task_id)
        if not chunk_rows:
            activity_log.log_activity(db, f"No chunks to transcribe ({label}).", channel_id=channel_id)
            _update_job(db, task_id, job_id, status="completed", progress=100)
            return "No chunks to transcribe"

        activity_log.log_activity(db, f"Starting transcription of {len(chunk_rows)} chunks ({label})", channel_id=channel_id)
        _transcribe_chunks(db, chunk_rows, task_id, job_id, force, outcome)
        activity_log.log_activity(db, f"Transcription completed ({label}). {outcome.summary()}", channel_id=channel_id)
        _update_job(db, task_id, job_id, status="completed", progress=100)
        return f"Transcription completed. {outcome.summary()}"
    except Exception as e:
        db.rollback()
        logger.error(f"Transcription task failed ({label}): {e}")
        try:
            _update_job(db, task_id, job_id, status="failed")
        except Exception as job_err:
            logger.error(f"Could not mark transcription job failed: {job_err}")
        return f"Task Failed: {str(e)}"
    finally:
        db.close()
        release_video_locks(owned_video_ids, task_id)
        record_transcription_outcome(owned_video_ids, outcome.failed_video_ids)


def _untranscribed(query):
    return query.filter((models.AudioChunk.transcript_text == None) | (models.AudioChunk.transcript_text == ""))


def _lock_and_select(task_id: str, chunks_query) -> tuple:
    rows = [(c.id, c.file_path, c.video_id) for c in chunks_query.all()]
    owned = acquire_video_locks({video_id for _, _, video_id in rows}, task_id)
    return owned, [row for row in rows if row[2] in owned]


@celery_app.task(bind=True)
def transcribe_channel_task(self, channel_id: int, force_retranscribe: bool = False, job_id: int = None):
    """Transcribe a channel's chunks (only untranscribed ones unless forced)."""
    def select_chunks(db, task_id):
        query = db.query(models.AudioChunk).join(models.Video).filter(models.Video.channel_id == channel_id)
        return _lock_and_select(task_id, query if force_retranscribe else _untranscribed(query))

    return _run_transcription_task(self.request.id, job_id, force_retranscribe, f"channel {channel_id}", select_chunks,
                                   channel_id=channel_id)


@celery_app.task(bind=True)
def transcribe_videos_task(self, video_ids: list, force_retranscribe: bool = False, job_id: int = None):
    """Transcribe specific videos' chunks, skipping videos another task has locked."""
    def select_chunks(db, task_id):
        owned = acquire_video_locks(video_ids, task_id)
        busy = set(video_ids) - owned
        if busy:
            activity_log.log_activity(
                db, f"Skipped {len(busy)} video(s) already being transcribed by another task.", level="warning"
            )
        query = db.query(models.AudioChunk).filter(models.AudioChunk.video_id.in_(list(owned)))
        query = query if force_retranscribe else _untranscribed(query)
        return owned, [(c.id, c.file_path, c.video_id) for c in query.all()]

    return _run_transcription_task(self.request.id, job_id, force_retranscribe, f"{len(video_ids)} video(s)", select_chunks)


def record_transcription_outcome(video_ids, failed_video_ids) -> None:
    """Back off videos with failed chunks and clear the backoff of the rest.

    The delay doubles per failed attempt (15m, 30m, 1h, ...) up to
    MAX_BACKOFF_MINUTES, so a permanently failing chunk is not re-sent to the
    ASR server on every sweep.
    """
    for vid in video_ids:
        attempts_key = f"auto_transcribe:attempts:{vid}"
        retry_key = f"auto_transcribe:retry_at:{vid}"
        if vid in failed_video_ids:
            attempts = _redis.incr(attempts_key)
            _redis.expire(attempts_key, BACKOFF_STATE_TTL_SECONDS)
            delay_minutes = min(FIRST_BACKOFF_MINUTES * (2 ** (attempts - 1)), MAX_BACKOFF_MINUTES)
            _redis.set(retry_key, time.time() + delay_minutes * 60, ex=BACKOFF_STATE_TTL_SECONDS)
        else:
            _redis.delete(attempts_key, retry_key)


def _find_job(db, celery_task_id: str, job_id: int = None):
    """Find a Job by explicit id (preferred) or by Celery task id."""
    if job_id:
        return db.query(models.Job).filter(models.Job.id == job_id).first()
    return db.query(models.Job).filter(models.Job.celery_task_id == celery_task_id).first()


def queue_video_transcription(db, video_id: int, force: bool = False):
    """
    Create a transcription job for one video and dispatch it.
    Returns the Celery task, or None if the video is already queued.

    The video lock is taken here under the pre-generated task id, so the periodic
    sweep cannot queue the same video twice and the task recognises the lock as
    its own. The lock TTL is the safety net if a worker dies without releasing it.
    """
    task_id = str(uuid.uuid4())
    if not _redis.set(_video_lock_key(video_id), task_id, nx=True, ex=VIDEO_LOCK_TTL_SECONDS):
        return None

    job = models.Job(
        job_type="transcription",
        entity_id=f"video_{video_id}",
        status="pending",
        celery_task_id=task_id,
    )
    try:
        db.add(job)
        db.commit()
        db.refresh(job)
    except Exception:
        release_video_locks([video_id], task_id)
        raise

    try:
        return transcribe_videos_task.apply_async(args=[[video_id], force, job.id], task_id=task_id)
    except Exception:
        release_video_locks([video_id], task_id)
        job.status = "failed"
        db.commit()
        raise


@celery_app.task(bind=True)
def auto_transcribe_sweep_task(self):
    """
    Safety net for automatic transcription: find videos that still have untranscribed
    chunks and queue them. Runs periodically via Celery beat; queue_video_transcription
    skips videos that are already in flight.
    """
    if not settings_util.get_settings().auto_transcribe:
        return "Auto transcription disabled"

    # Prevent overlapping sweeps if one takes longer than the beat interval
    if not _redis.set("auto_transcribe:sweep", 1, nx=True, ex=900):
        return "Sweep already running"

    db = database.SessionLocal()
    try:
        rows = db.query(models.AudioChunk.video_id).filter(
            (models.AudioChunk.transcript_text == None) | (models.AudioChunk.transcript_text == "")
        ).distinct().all()
        video_ids = [r[0] for r in rows if r[0] is not None]

        if not video_ids:
            return "No untranscribed chunks"

        queued = 0
        waiting = 0
        batch_size = int(os.getenv("AUTO_TRANSCRIBE_BATCH_SIZE", "20"))
        for video_id in video_ids:
            if queued >= batch_size:
                break
            retry_at = _redis.get(f"auto_transcribe:retry_at:{video_id}")
            try:
                if retry_at and time.time() < float(retry_at):
                    waiting += 1
                    continue
            except (TypeError, ValueError):
                pass
            if queue_video_transcription(db, video_id) is not None:
                queued += 1

        if queued:
            logger.info(f"Auto-transcription sweep queued {queued} video(s), {waiting} backing off")
            activity_log.log_activity(db, f"Auto-transcription sweep queued {queued} video(s) with untranscribed chunks.")
        return f"Queued {queued} video(s) for transcription"

    except Exception as e:
        db.rollback()
        logger.error(f"Auto-transcription sweep failed: {e}", exc_info=True)
        return f"Sweep failed: {str(e)}"
    finally:
        db.close()
        _redis.delete("auto_transcribe:sweep")


@celery_app.task(bind=True)
def transcribe_all_untranscribed_task(self, job_id: int = None):
    """Transcribe every untranscribed chunk across all videos, e.g. after crashes or partial runs."""
    def select_chunks(db, task_id):
        return _lock_and_select(task_id, _untranscribed(db.query(models.AudioChunk)))

    return _run_transcription_task(self.request.id, job_id, False, "all untranscribed", select_chunks)


@worker_ready.connect
def _release_stale_transcription_locks(**kwargs):
    """
    When the worker (re)starts, no transcription task of ours is running any more, but the
    per-video locks of tasks that were stopped by the restart are still in Redis for up to
    24h, so the sweep would skip those videos. Clear them and run a sweep right away.
    Assumes a single worker container; with several workers this would clear locks of
    tasks still running elsewhere.
    """
    stale = list(_redis.scan_iter("transcribe:video:*"))
    if stale:
        _redis.delete(*stale)
    _redis.delete("auto_transcribe:sweep")
    logger.info(f"Worker ready: released {len(stale)} stale transcription lock(s), starting sweep")
    auto_transcribe_sweep_task.delay()

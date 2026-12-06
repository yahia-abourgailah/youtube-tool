"""Regression tests for the pre-merge review findings.

Tests that need the full backend stack skip themselves when it is not installed.
"""

import importlib
import importlib.util
import json
import os
import sys

import pytest

BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO_ROOT = os.path.dirname(BACKEND_ROOT)
sys.path.insert(0, BACKEND_ROOT)
sys.path.insert(0, REPO_ROOT)



class FakeRedis:
    def __init__(self):
        self.store = {}

    def set(self, key, value, nx=False, ex=None, px=None):
        if nx and key in self.store:
            return None
        self.store[key] = str(value).encode()
        return True

    def get(self, key):
        return self.store.get(key)

    def delete(self, *keys):
        for key in keys:
            self.store.pop(key, None)

    def incr(self, key):
        value = int(self.store.get(key, b"0")) + 1
        self.store[key] = str(value).encode()
        return value

    def expire(self, key, seconds):
        self.expired = getattr(self, "expired", []) + [key]
        return True


@pytest.fixture
def db():
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("dotenv")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app import database, models

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    database.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(models.Channel(id=3, url="https://example.com/c3", status="completed"))
    session.commit()
    yield session
    session.close()


def _add_video(db, pk, status="failed", error=None, channel_id=3):
    from app import models

    video = models.Video(id=pk, video_id=f"yt{pk}", channel_id=channel_id, status=status, error_message=error)
    db.add(video)
    db.commit()
    return video


def test_download_audio_raises_the_real_error(monkeypatch, tmp_path):
    pytest.importorskip("pytubefix")
    from pytubefix.exceptions import BotDetection

    from app.utils import youtube

    def blocked(*args, **kwargs):
        raise BotDetection("abc")

    monkeypatch.setattr(youtube, "YouTube", blocked)
    with pytest.raises(BotDetection):
        youtube.download_audio("abc", str(tmp_path))


def test_auto_retry_skips_marked_videos_without_starving_retryable_ones(db):
    pytest.importorskip("celery")
    pytest.importorskip("redis")
    pytest.importorskip("pytubefix")
    from app.tasks import download

    for pk in range(1, 61):
        _add_video(db, pk, error="System Paused: YouTube Bot Detection")
    _add_video(db, 61, error=f"{download.PERMANENT_FAILURE_PREFIX}: yt61 is a private video")
    _add_video(db, 62, error="HTTP Error 503")
    _add_video(db, 63, status="completed")

    assert download.auto_retry_candidate_ids(db) == [62]


@pytest.mark.parametrize(
    "total, val_ratio, test_ratio, expected",
    [
        (100, 0.0, 0.1, (0, 10)),
        (100, 0.1, 0.0, (10, 0)),
        (100, 0.05, 0.05, (5, 5)),
        (20, 0.01, 0.09, (1, 1)),
        (3, 0.45, 0.45, (1, 1)),
        (2, 0.4, 0.4, (0, 0)),
        (100, 0.0, 0.0, (0, 0)),
        (100, 0.6, 0.6, (0, 0)),
    ],
)
def test_split_sizes_never_leave_an_empty_split(total, val_ratio, test_ratio, expected):
    pytest.importorskip("celery")
    pytest.importorskip("datasets")
    from app.tasks import export

    val_count, test_count = export.split_sizes(total, val_ratio, test_ratio)
    assert (val_count, test_count) == expected
    assert total - val_count - test_count >= 1


def test_split_dataset_handles_zero_validation_ratio_and_feeds_the_hub_push(monkeypatch):
    pytest.importorskip("celery")
    datasets = pytest.importorskip("datasets")
    from app.tasks import export
    from app.utils import dataset as dataset_util

    subsets = datasets.DatasetDict({"chan": datasets.Dataset.from_dict({"n": list(range(100))})})
    splits = export.split_dataset(subsets, val_ratio=0.0, test_ratio=0.1)

    assert {name: len(ds) for name, ds in splits["chan"].items()} == {"train": 90, "test": 10}
    assert not set(splits["chan"]["train"]["n"]) & set(splits["chan"]["test"]["n"])

    pushed = {}

    def fake_push(self, repo_id, config_name=None, **kwargs):
        pushed[config_name] = {name: len(ds) for name, ds in self.items()}

    monkeypatch.setattr(datasets.DatasetDict, "push_to_hub", fake_push)
    assert dataset_util.push_splits_to_hub(splits, "org/repo", "token")
    assert pushed == {"chan": {"train": 90, "test": 10}}


def test_export_request_rejects_ratios_that_cannot_be_split():
    pydantic = pytest.importorskip("pydantic")
    from app import schemas

    with pytest.raises(pydantic.ValidationError):
        schemas.ExportRequest(split=True, val_ratio=0.6, test_ratio=0.6)
    with pytest.raises(pydantic.ValidationError):
        schemas.ExportRequest(split=True, val_ratio=-0.1, test_ratio=0.2)
    assert schemas.ExportRequest(split=True, val_ratio=0.0, test_ratio=0.1).test_ratio == 0.1


def test_deleting_a_video_keeps_the_job_of_the_channel_with_the_same_id(db, monkeypatch):
    from app import models
    from app.utils import deletion

    monkeypatch.setattr(deletion, "_revoke", lambda task_id: None)
    monkeypatch.setattr(deletion.storage, "delete_video_dir", lambda *args: None)
    monkeypatch.setattr(deletion.storage, "delete_channel_dir", lambda *args: None)

    video = _add_video(db, 3)
    db.add(models.Job(job_type="channel_process", entity_id="3", status="processing"))
    db.add(models.Job(job_type="download", entity_id="3", status="completed"))
    db.add(models.Job(job_type="transcription", entity_id="video_3", status="completed"))
    db.commit()

    deletion.delete_video(db, video)
    assert [job.job_type for job in db.query(models.Job).all()] == ["channel_process"]

    db.add(models.Job(job_type="download", entity_id="3", status="completed"))
    db.commit()
    deletion.delete_channel(db, db.get(models.Channel, 3))
    assert [job.job_type for job in db.query(models.Job).all()] == ["download"]


@pytest.fixture
def transcribe(monkeypatch):
    pytest.importorskip("celery")
    pytest.importorskip("redis")
    pytest.importorskip("pydub")
    pytest.importorskip("requests")
    from app.tasks import transcribe as module

    monkeypatch.setattr(module, "_redis", FakeRedis())
    return module


def test_video_locks_are_only_taken_and_released_by_their_owner(transcribe):
    assert transcribe.acquire_video_locks([1, 2], "auto-task") == {1, 2}
    assert transcribe.acquire_video_locks([2, 3], "manual-task") == {3}
    assert transcribe.acquire_video_locks([2], "auto-task") == {2}

    transcribe.release_video_locks([1, 2, 3], "manual-task")

    assert transcribe.acquire_video_locks([1, 2], "third-task") == set()
    assert transcribe.acquire_video_locks([3], "third-task") == {3}


def test_only_videos_with_failed_chunks_are_backed_off(transcribe):
    transcribe.record_transcription_outcome({1, 2}, failed_video_ids={2})

    assert transcribe._redis.get("auto_transcribe:retry_at:1") is None
    assert transcribe._redis.get("auto_transcribe:retry_at:2") is not None


def test_confidence_belongs_to_the_transcript_that_is_returned(transcribe, monkeypatch):
    from pydub import AudioSegment

    full_text = "واحد اثنين ثلاثة اربعة"
    responses = iter([(full_text, 0.62), ("ثلاثة اربعة", 0.97)])

    def fake_asr(segment, chunk_id, max_retries, meta_out=None):
        text, confidence = next(responses)
        if meta_out is not None:
            meta_out.confidence = confidence
        return text

    monkeypatch.setattr(transcribe, "_asr_request", fake_asr)
    monkeypatch.setattr(transcribe, "ASR_TAIL_CHECK", True)
    monkeypatch.setattr(transcribe.AudioSegment, "from_file", lambda path: AudioSegment.silent(duration=10_000))

    text, meta = transcribe.transcribe_audio_file("chunk.wav", chunk_id=1)

    assert text == full_text
    assert meta.confidence == 0.62


def test_unsplit_piece_is_discarded_and_the_original_chunk_kept(tmp_path):
    pytest.importorskip("celery")
    pytest.importorskip("redis")
    pytest.importorskip("pydub")
    from app.tasks import process

    original = tmp_path / "abc_chunk_0.wav"
    duplicate = tmp_path / "abc_chunk_0_ref_chunk_0.wav"
    original.write_bytes(b"audio")
    duplicate.write_bytes(b"audio")

    assert process.MIN_PIECES_FOR_RESPLIT == 2
    piece = process.audio.SplitChunk(
        chunk_id="abc_chunk_0_ref_chunk_0", file_path=str(duplicate), duration=1.0, start_time=0.0, end_time=1.0
    )
    process._discard_unsplit_pieces([piece], str(original))

    assert original.exists()
    assert not duplicate.exists()


def test_finetune_path_resolution_handles_every_stored_form(monkeypatch, tmp_path):
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("dotenv")
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("DATA_PATH", str(tmp_path))
    sys.modules.pop("prepare_finetune", None)
    prepare_finetune = importlib.import_module("prepare_finetune")

    expected = os.path.join(str(tmp_path), "channels/2/videos/x/x_chunk_0.wav")
    assert prepare_finetune.resolve_chunk_path("./data/channels/2/videos/x/x_chunk_0.wav") == expected
    assert prepare_finetune.resolve_chunk_path("data/channels/2/videos/x/x_chunk_0.wav") == expected
    assert prepare_finetune.resolve_chunk_path("/app/data/channels/2/videos/x/x_chunk_0.wav") == expected
    assert prepare_finetune.resolve_chunk_path("/home/u/repo/data/x.wav") == "/home/u/repo/data/x.wav"


def test_pause_free_speech_is_capped_at_the_quietest_point():
    pytest.importorskip("pydub")
    from pydub import AudioSegment
    from pydub.generators import Sine

    from app.utils import audio as audio_util

    max_chunk_len = 20_000
    dip_at = 18_500
    tone = Sine(220).to_audio_segment(duration=50_000)
    speech = tone[:dip_at] + AudioSegment.silent(duration=40, frame_rate=tone.frame_rate) + tone[dip_at + 40:]

    pieces = audio_util.split_at_quietest_points(speech, 0, len(speech), max_chunk_len)

    assert pieces[0][0] == 0 and pieces[-1][1] == len(speech)
    assert all(end - start <= max_chunk_len for start, end in pieces)
    assert all(pieces[i][1] == pieces[i + 1][0] for i in range(len(pieces) - 1))
    assert dip_at <= pieces[0][1] <= dip_at + 40
    assert audio_util.split_at_quietest_points(speech, 0, 5_000, max_chunk_len) == [(0, 5_000)]


def _api_stack():
    pytest.importorskip("celery")
    pytest.importorskip("redis")
    pytest.importorskip("pytubefix")
    pytest.importorskip("fastapi")


def test_resetting_a_completed_video_needs_force(db):
    _api_stack()
    from fastapi import HTTPException

    from app.api import videos

    admin = videos.models.User(id=1, role="admin", is_active=True)
    _add_video(db, 1, status="completed")
    with pytest.raises(HTTPException) as refused:
        videos.reset_video(1, db=db, user=admin)
    assert refused.value.status_code == 400
    assert db.get(videos.models.Video, 1).status == "completed"

    videos.reset_video(1, force=True, db=db, user=admin)
    assert db.get(videos.models.Video, 1).status == "pending"


def test_broker_failure_leaves_the_video_retryable(db, monkeypatch):
    _api_stack()
    from app.tasks import download

    def broker_down(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(download.download_video_task, "apply_async", broker_down)
    video = _add_video(db, 1)
    with pytest.raises(ConnectionError):
        download.queue_video_download(db, video)

    assert (video.status, video.celery_task_id) == ("failed", None)
    assert download.auto_retry_candidate_ids(db) == [1]


def test_retry_skips_videos_that_are_already_queued(db, monkeypatch):
    _api_stack()
    from fastapi import HTTPException

    from app.api import videos

    queued = []
    monkeypatch.setattr(videos, "queue_video_download", lambda db, video: queued.append(video.id))
    _add_video(db, 1, status="failed")
    _add_video(db, 2, status="pending")
    live = _add_video(db, 3, status="pending")
    live.celery_task_id = "live-task"
    db.commit()

    admin = videos.models.User(id=1, role="admin", is_active=True)
    videos.retry_all_videos(db=db, user=admin)
    videos.retry_failed_videos(db=db, user=admin)
    assert queued == [1, 2, 1, 2]
    with pytest.raises(HTTPException) as refused:
        videos.retry_video(3, db=db, user=admin)
    assert refused.value.status_code == 409


def test_lock_keeper_extends_only_the_owners_locks(transcribe, monkeypatch):
    transcribe.acquire_video_locks([1], "me")
    transcribe.acquire_video_locks([2], "other")
    monkeypatch.setattr(transcribe, "VIDEO_LOCK_REFRESH_SECONDS", 0)

    transcribe.VideoLockKeeper({1, 2}, "me").tick()

    assert transcribe._redis.expired == [transcribe._video_lock_key(1)]


def test_lock_is_released_when_the_transcription_job_cannot_be_saved(transcribe):
    class BrokenDb:
        def add(self, row):
            pass

        def commit(self):
            raise RuntimeError("db down")

    with pytest.raises(RuntimeError):
        transcribe.queue_video_transcription(BrokenDb(), 7)
    assert transcribe._redis.get(transcribe._video_lock_key(7)) is None


def test_temp_download_is_removed_when_ffmpeg_fails(monkeypatch, tmp_path):
    pytest.importorskip("pytubefix")
    import subprocess

    from app.utils import youtube

    class Stream:
        subtype = "webm"
        bitrate = 1
        is_default_audio_track = True

        def download(self, output_path, filename):
            path = os.path.join(output_path, filename)
            open(path, "wb").close()
            return path

    class Streams:
        def filter(self, **kwargs):
            return [Stream()]

    class FakeYouTube:
        streams = Streams()

        def __init__(self, *args, **kwargs):
            pass

    def ffmpeg_fails(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "ffmpeg")

    monkeypatch.setattr(youtube, "YouTube", FakeYouTube)
    monkeypatch.setattr(youtube.subprocess, "run", ffmpeg_fails)
    with pytest.raises(subprocess.CalledProcessError):
        youtube.download_audio("abc", str(tmp_path))
    assert os.listdir(tmp_path) == []


def test_unauthorized_response_keeps_cors_headers_and_params_are_bounded():
    _api_stack()
    pytest.importorskip("argon2")
    from fastapi.testclient import TestClient

    from app import auth, models
    from app.main import app

    client = TestClient(app)
    origin = "http://localhost:5173"
    denied = client.get("/api/v1/videos/", headers={"Origin": origin})
    assert denied.status_code == 401
    assert denied.headers.get("access-control-allow-origin") == origin

    app.dependency_overrides[auth.current_user] = lambda: models.User(id=1, role="admin", is_active=True)
    try:
        assert client.get("/api/v1/qa/report?sample_limit=-1").status_code == 422
        assert client.post("/api/v1/logs/prune?days=99999999").status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_settings_reject_min_chunk_longer_than_max(monkeypatch):
    _api_stack()
    from fastapi import HTTPException

    from app import schemas
    from app.api import settings as settings_api

    monkeypatch.setattr(settings_api.settings_util, "save_settings", lambda data: pytest.fail("saved"))
    with pytest.raises(HTTPException) as refused:
        settings_api.update_settings(schemas.Settings(min_chunk_len=30000, max_chunk_len=20000))
    assert refused.value.status_code == 422


def test_split_errors_propagate_instead_of_reporting_zero_chunks(tmp_path):
    pytest.importorskip("pydub")
    from app.utils import audio as audio_util

    with pytest.raises(Exception):
        audio_util.split_audio_on_vad(
            str(tmp_path / "missing.wav"), str(tmp_path), "abc", **_settings_module().Settings().split_kwargs()
        )


def test_finetune_db_override_and_repo_relative_data_path(monkeypatch):
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("dotenv")
    monkeypatch.setenv("DATABASE_URL", "mysql+pymysql://u:p@mysql:3306/db")
    monkeypatch.setenv("FINETUNE_DATABASE_URL", "sqlite://")
    monkeypatch.setenv("DATA_PATH", "./data")
    sys.modules.pop("prepare_finetune", None)
    prepare_finetune = importlib.import_module("prepare_finetune")

    assert prepare_finetune.DATABASE_URL == "sqlite://"
    assert prepare_finetune.DATA_PATH == os.path.join(REPO_ROOT, "data")


@pytest.mark.parametrize("task_name", ["transcribe_channel_task", "transcribe_all_untranscribed_task", "transcribe_videos_task"])
def test_every_transcription_task_backs_off_videos_with_failed_chunks(transcribe, db, monkeypatch, task_name):
    from app import models

    _add_video(db, 1, status="completed")
    _add_video(db, 2, status="completed")
    db.add_all([
        models.AudioChunk(chunk_id="ok", video_id=1, file_path="ok.wav", transcript_text=""),
        models.AudioChunk(chunk_id="bad", video_id=2, file_path="bad.wav", transcript_text=""),
    ])
    db.commit()
    monkeypatch.setattr(transcribe.database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(transcribe, "process_chunk_transcription", lambda cid, path, force=False: path == "ok.wav")

    task = getattr(transcribe, task_name)
    args = {"transcribe_channel_task": (3,), "transcribe_all_untranscribed_task": (), "transcribe_videos_task": ([1, 2],)}[task_name]
    result = task.apply(args=args).get()

    assert "Success: 1, Failed: 1" in result
    assert transcribe._redis.get("auto_transcribe:retry_at:1") is None
    assert transcribe._redis.get("auto_transcribe:retry_at:2") is not None
    assert transcribe._redis.get(transcribe._video_lock_key(2)) is None


def _settings_module():
    pytest.importorskip("pydantic")
    from app import schemas

    return schemas


def test_settings_defaults_have_a_single_source(monkeypatch, tmp_path):
    schemas = _settings_module()
    from app.utils import settings as settings_util

    assert settings_util.DEFAULT_SETTINGS == schemas.Settings().model_dump()

    path = tmp_path / "settings.json"
    monkeypatch.setattr(settings_util, "SETTINGS_PATH", str(path))
    assert settings_util.get_settings() == schemas.Settings()
    assert not path.exists()

    path.write_text('{"max_chunk_len": 12000, "unknown_key": 1}')
    loaded = settings_util.get_settings()
    assert (loaded.max_chunk_len, loaded.min_chunk_len) == (12000, schemas.Settings().min_chunk_len)

    path.write_text('{"max_chunk_len": 12')
    assert settings_util.get_settings() == schemas.Settings()

    for not_an_object in ("[1]", "null"):
        path.write_text(not_an_object)
        assert settings_util.get_settings() == schemas.Settings()


def test_every_split_parameter_comes_from_settings():
    pytest.importorskip("pydub")
    import inspect

    schemas = _settings_module()
    from app.utils import audio as audio_util

    keyword_only = {
        name for name, param in inspect.signature(audio_util.split_audio_on_vad).parameters.items()
        if param.kind is param.KEYWORD_ONLY
    }
    assert keyword_only == set(schemas.Settings().split_kwargs())


def test_endpoints_using_the_sync_db_session_do_not_block_the_event_loop():
    _api_stack()
    import inspect

    from fastapi.routing import APIRoute

    from app import database
    from app.main import app

    def uses_db(dependant):
        return any(dep.call is database.get_db or uses_db(dep) for dep in dependant.dependencies)

    blocking = [
        route.path for route in app.routes
        if isinstance(route, APIRoute) and uses_db(route.dependant) and inspect.iscoroutinefunction(route.endpoint)
    ]
    assert blocking == []


def test_channel_upload_skips_duplicates_and_keeps_rows_whose_dispatch_failed(db, monkeypatch):
    _api_stack()
    import io

    from fastapi import HTTPException, UploadFile

    from app.api import channels
    from app.tasks import download

    def broker_down(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(download.process_channel_task, "apply_async", broker_down)
    monkeypatch.setattr(download.download_video_task, "apply_async", broker_down)
    upload = "https://example.com/c3\nhttps://example.com/new\nhttps://youtu.be/abcdefghijk\n"

    created = channels.upload_channels(UploadFile(io.BytesIO(upload.encode())), db=db)

    assert [c.url for c in created] == ["https://example.com/new", "manual://uploads"]
    video = db.query(channels.models.Video).filter_by(video_id="abcdefghijk").one()
    assert (video.status, video.celery_task_id) == ("failed", None)
    with pytest.raises(HTTPException) as refused:
        channels.upload_channels(UploadFile(io.BytesIO(b"\xff\xfe")), db=db)
    assert refused.value.status_code == 400


def _list_videos(db, **params):
    from app.api import videos

    defaults = dict(channel_id=None, status=None, search=None, page=1, size=20,
                    sort_by="created_at", sort_order="desc")
    return videos.read_videos(db=db, **{**defaults, **params})


def test_video_search_ignores_case_and_odd_numbers_and_sort_fields(db):
    _api_stack()
    from app import models

    _add_video(db, 7, status="completed")
    db.get(models.Video, 7).title = "Cairo Street Talk"
    db.commit()

    assert [v.id for v in _list_videos(db, search="cairo")["items"]] == [7]
    assert [v.id for v in _list_videos(db, search="7")["items"]] == [7]
    assert _list_videos(db, search="99999999999999999999")["total"] == 0
    assert _list_videos(db, search="²")["total"] == 0
    for bogus in ("channel", "metadata", "__init__"):
        assert _list_videos(db, sort_by=bogus)["total"] == 1


def test_no_transaction_is_held_open_during_the_asr_call(transcribe, monkeypatch, tmp_path):
    open_sessions = []

    class Session:
        def __init__(self):
            open_sessions.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

        def close(self):
            open_sessions.remove(self)

        def query(self, *entities):
            return self

        def filter(self, *criteria):
            return self

        def scalar(self):
            return None

        def first(self):
            return None

    sessions_open_during_asr = []

    def asr(path, chunk_id, max_retries):
        sessions_open_during_asr.append(len(open_sessions))
        return "نص", transcribe.AsrMeta()

    audio = tmp_path / "a.wav"
    audio.write_bytes(b"")
    monkeypatch.setattr(transcribe.database, "SessionLocal", Session)
    monkeypatch.setattr(transcribe.paths, "resolve", lambda path: path)
    monkeypatch.setattr(transcribe, "transcribe_audio_file", asr)

    transcribe.process_chunk_transcription(1, str(audio))
    assert sessions_open_during_asr == [0]
    assert open_sessions == []


def test_values_the_database_rejects_are_client_errors():
    _api_stack()
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import DataError

    from app import main

    @main.app.get("/test-data-error")
    def raise_data_error():
        raise DataError("SELECT 1", {}, Exception("integer out of range"))

    try:
        response = TestClient(main.app).get("/test-data-error")
    finally:
        main.app.router.routes.pop()
    assert response.status_code == 422


def test_channel_upload_survives_rows_the_database_rejects(db, monkeypatch):
    _api_stack()
    import io

    from fastapi import UploadFile
    from sqlalchemy.exc import DataError

    from app.api import channels

    too_long = "https://example.com/" + "x" * 300
    real_commit = db.commit

    def strict_commit():
        if any(getattr(row, "url", None) == too_long for row in db.new):
            raise DataError("INSERT", {}, Exception("value too long for type character varying(255)"))
        real_commit()

    def dispatch_breaks_the_session(db, row):
        db.add(channels.models.Channel(url="https://example.com/c3"))
        db.flush()

    monkeypatch.setattr(db, "commit", strict_commit)
    monkeypatch.setattr(channels, "queue_channel_process", dispatch_breaks_the_session)
    upload = f"{too_long}\nhttps://example.com/a\nhttps://example.com/b\n"

    created = channels.upload_channels(UploadFile(io.BytesIO(upload.encode())), db=db)

    assert [c.url for c in created] == ["https://example.com/a", "https://example.com/b"]


def test_channel_transcription_logs_are_tagged_with_the_channel(transcribe, db, monkeypatch):
    from app import models

    _add_video(db, 1, status="completed")
    db.add(models.AudioChunk(chunk_id="c", video_id=1, file_path="c.wav", transcript_text=""))
    db.commit()
    monkeypatch.setattr(transcribe.database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(transcribe, "process_chunk_transcription", lambda cid, path, force=False: True)

    transcribe.transcribe_channel_task.apply(args=(3,)).get()

    messages = [log.message for log in db.query(models.ActivityLog).filter_by(channel_id=3)]
    assert any(m.startswith("Starting transcription") for m in messages)
    assert any(m.startswith("Transcription completed") for m in messages)


def test_failed_settings_save_keeps_the_previous_file(monkeypatch, tmp_path):
    schemas = _settings_module()
    from app.utils import settings as settings_util

    path = tmp_path / "settings.json"
    monkeypatch.setattr(settings_util, "SETTINGS_PATH", str(path))

    saved = schemas.Settings(max_chunk_len=12000)
    settings_util.save_settings(saved)
    assert settings_util.get_settings() == saved

    def fail_mid_write(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(settings_util.json, "dump", fail_mid_write)
    with pytest.raises(OSError):
        settings_util.save_settings(schemas.Settings(max_chunk_len=15000))
    monkeypatch.undo()
    monkeypatch.setattr(settings_util, "SETTINGS_PATH", str(path))

    assert settings_util.get_settings() == saved
    assert [entry.name for entry in tmp_path.iterdir()] == ["settings.json"]


def test_query_index_migration_matches_the_models():
    pytest.importorskip("alembic")
    pytest.importorskip("sqlalchemy")
    from app import models

    migration_path = os.path.join(BACKEND_ROOT, "migrations", "versions", "f4a5b6c7d8e9_query_indexes.py")
    spec = importlib.util.spec_from_file_location("query_indexes_migration", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    declared = {
        (index.name, table.name, tuple(column.name for column in index.columns))
        for table in models.Base.metadata.tables.values()
        for index in table.indexes
        if index.name.startswith("idx_")
    }
    assert declared == {(name, table, tuple(columns)) for name, table, columns in migration.INDEXES}


def test_source_cleanup_helpers_each_remove_only_their_own_files(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from app.utils import paths, storage

    monkeypatch.setattr(paths, "data_path", lambda: str(tmp_path))
    video = SimpleNamespace(channel_id=1, video_id="abc")
    video_directory = tmp_path / "channels" / "1" / "videos" / "abc"
    video_directory.mkdir(parents=True)
    kept_chunk = video_directory / "abc_chunk_0001.wav"

    def fill() -> None:
        kept_chunk.write_text("chunk")
        for suffix in storage.DOWNLOAD_SUFFIXES:
            (video_directory / f"abc{suffix}").write_text("x")
            (tmp_path / f"abc{suffix}").write_text("x")

    def remaining(directory) -> set[str]:
        return {entry.name for entry in directory.iterdir() if entry.is_file()}

    fill()
    assert storage.delete_source_audio(video) == len(storage.SOURCE_AUDIO_SUFFIXES)
    assert remaining(video_directory) == {"abc_chunk_0001.wav", "abc_transcript.txt", "abc_metadata.json"}
    assert len(remaining(tmp_path)) == len(storage.DOWNLOAD_SUFFIXES)

    fill()
    assert storage.delete_download_files(video) == len(storage.DOWNLOAD_SUFFIXES)
    assert remaining(video_directory) == {"abc_chunk_0001.wav"}

    fill()
    assert storage.cleanup_video_sources(video) == 2 * len(storage.SOURCE_SUFFIXES)
    assert remaining(video_directory) == {"abc_chunk_0001.wav", "abc_metadata.json"}
    assert remaining(tmp_path) == {"abc_metadata.json"}


def test_log_records_are_single_line_json_with_extras_and_tracebacks():
    import logging

    from app.utils import json_logging

    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.getLogger("app.test").makeRecord(
            "app.test", logging.ERROR, __file__, 1, "failed %s", ("job\n7",), sys.exc_info(), extra={"video_id": 42, "level": "spoofed"}
        )

    line = json_logging.JsonFormatter().format(record)
    entry = json.loads(line)

    assert "\n" not in line
    assert (entry["level"], entry["logger"], entry["message"], entry["video_id"]) == ("ERROR", "app.test", "failed job\n7", 42)
    assert entry["timestamp"].endswith("+00:00")
    assert "ValueError: boom" in entry["exception"]


def test_configure_logging_takes_over_uvicorn_loggers_once(monkeypatch):
    import logging

    from app.utils import json_logging

    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    access_logger = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(access_logger, "handlers", [logging.NullHandler()])
    monkeypatch.setattr(access_logger, "propagate", False)
    monkeypatch.setenv("LOG_LEVEL", "warning")
    original_level = root.level

    try:
        json_logging.configure_logging()
        json_logging.configure_logging()

        assert [type(handler.formatter) for handler in root.handlers] == [json_logging.JsonFormatter]
        assert root.level == logging.WARNING
        assert access_logger.handlers == [] and access_logger.propagate

        monkeypatch.setenv("LOG_LEVEL", "")
        json_logging.configure_logging()
        assert root.level == logging.INFO
    finally:
        root.setLevel(original_level)

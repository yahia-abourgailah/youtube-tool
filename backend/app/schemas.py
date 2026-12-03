from pydantic import BaseModel, Field, HttpUrl, model_validator
from typing import List, Optional
from datetime import datetime

class ChannelBase(BaseModel):
    url: str # More permissive than HttpUrl
    name: Optional[str] = None
    speaker: Optional[str] = None

class ChannelCreate(ChannelBase):
    pass

class ExportRequest(BaseModel):
    repo_id: Optional[str] = None
    hf_token: Optional[str] = None
    private: bool = True
    channel_ids: Optional[List[int]] = None
    channel_names: Optional[dict[str, str]] = None
    split: bool = False
    val_ratio: float = Field(0.05, ge=0, lt=1)
    test_ratio: float = Field(0.05, ge=0, lt=1)

    @model_validator(mode="after")
    def _holdout_leaves_training_data(self):
        if self.split and not 0 < self.val_ratio + self.test_ratio < 1:
            raise ValueError("val_ratio + test_ratio must be greater than 0 and less than 1")
        return self

class TranscribeRequest(BaseModel):
    channel_ids: Optional[List[int]] = None
    video_ids: Optional[List[int]] = None
    force_retranscribe: bool = False

class Channel(ChannelBase):
    id: int
    status: str
    created_at: datetime

    class Config:
        from_attributes = True

class VideoBase(BaseModel):
    video_id: str
    title: Optional[str] = None
    duration: Optional[float] = None
    upload_date: Optional[str] = None

class Video(VideoBase):
    id: int
    channel_id: int
    status: str
    retry_count: int
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    channel: Optional[Channel] = None

    class Config:
        from_attributes = True

class AudioChunkBase(BaseModel):
    chunk_id: str
    video_id: int
    file_path: str
    duration: float
    start_time: float
    end_time: float
    transcript_text: str
    asr_model: Optional[str] = None
    asr_version: Optional[str] = None
    confidence: Optional[float] = None
    language: Optional[str] = None

class AudioChunk(AudioChunkBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True

class AudioChunkTranscriptUpdate(BaseModel):
    transcript_text: str

class AudioChunkTrimRequest(BaseModel):
    trim_start: float  # seconds from beginning to cut
    trim_end: float    # new end point in seconds (from chunk start)

class JobBase(BaseModel):
    job_type: str
    entity_id: str

class Job(JobBase):
    id: int
    celery_task_id: Optional[str] = None
    status: str
    progress: float
    error_log_path: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True

SPLIT_SETTING_FIELDS = (
    "sample_rate", "silence_thresh", "min_silence_len", "min_chunk_len", "max_chunk_len",
    "vad_threshold", "min_speech_duration_ms",
)


class Settings(BaseModel):
    """Processing settings and their defaults; the single source of truth for both."""

    sample_rate: int = 16000
    silence_thresh: int = -40
    min_silence_len: int = 700
    min_chunk_len: int = 5000
    max_chunk_len: int = 30000
    retry_count: int = 3
    vad_threshold: float = 0.25
    min_speech_duration_ms: int = 250
    auto_transcribe: bool = True
    auto_retry: bool = True

    def split_kwargs(self) -> dict:
        """Keyword arguments for ``audio.split_audio_on_vad``."""
        return {name: getattr(self, name) for name in SPLIT_SETTING_FIELDS}

class ActivityLogBase(BaseModel):
    video_id: Optional[int] = None
    channel_id: Optional[int] = None
    message: str
    level: str = "info"

class ActivityLog(ActivityLogBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True

class PaginatedVideos(BaseModel):
    items: List[Video]
    total: int
    page: int
    size: int
    pages: int

class PaginatedChunks(BaseModel):
    items: List[AudioChunk]
    total: int
    page: int
    size: int
    pages: int

class ChunkStats(BaseModel):
    count: int
    avg_duration: float
    p90_duration: float
    p95_duration: float
    min_duration: float
    max_duration: float
    total_duration: float

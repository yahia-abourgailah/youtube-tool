from sqlalchemy import Boolean, Column, Integer, String, Float, DateTime, ForeignKey, Enum, Index, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .database import Base
from .roles import Role
import enum

class Status(str, enum.Enum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

class JobType(str, enum.Enum):
    DOWNLOAD = "download"
    SPLIT = "split"
    TRANSCRIPTION = "transcription"
    EXPORT = "export"
    CHANNEL_PROCESS = "channel_process"
    MAINTENANCE = "maintenance"
    QA = "qa"

class Channel(Base):
    __tablename__ = "channels"
    __table_args__ = (
        Index("idx_channels_status", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    url = Column(String(255), unique=True, index=True)
    name = Column(String(255), nullable=True)
    speaker = Column(String(255), nullable=True)
    status = Column(String(50), default=Status.PENDING)
    celery_task_id = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    videos = relationship("Video", back_populates="channel")

class Video(Base):
    __tablename__ = "videos"
    __table_args__ = (
        Index("idx_videos_status", "status"),
        Index("idx_videos_channel_status", "channel_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    video_id = Column(String(255), unique=True, index=True)
    channel_id = Column(Integer, ForeignKey("channels.id"))
    title = Column(String(255))
    duration = Column(Float)
    upload_date = Column(String(50), nullable=True)
    status = Column(String(50), default=Status.PENDING)
    retry_count = Column(Integer, default=0)
    error_message = Column(Text, nullable=True)
    celery_task_id = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    channel = relationship("Channel", back_populates="videos")
    chunks = relationship("AudioChunk", back_populates="video")

class AudioChunk(Base):
    __tablename__ = "audio_chunks"
    __table_args__ = (
        Index("idx_audio_chunks_video_created", "video_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    chunk_id = Column(String(255), unique=True, index=True)
    video_id = Column(Integer, ForeignKey("videos.id"))
    file_path = Column(String(500))
    duration = Column(Float)
    start_time = Column(Float)
    end_time = Column(Float)
    transcript_text = Column(Text)
    asr_model = Column(String(100), nullable=True)
    asr_version = Column(String(100), nullable=True)
    confidence = Column(Float, nullable=True)
    language = Column(String(20), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    video = relationship("Video", back_populates="chunks")

class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("idx_jobs_status", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    job_type = Column(String(50)) # download, split, export
    entity_id = Column(String(255)) # video_id or export_id
    celery_task_id = Column(String(255), nullable=True)
    status = Column(String(50), default=Status.PENDING)
    progress = Column(Float, default=0)
    error_log_path = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

class ActivityLog(Base):
    __tablename__ = "activity_logs"
    __table_args__ = (
        Index("idx_activity_logs_level", "level"),
        Index("idx_activity_logs_video_created", "video_id", "created_at"),
        Index("idx_activity_logs_channel_created", "channel_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    video_id = Column(Integer, ForeignKey("videos.id"), nullable=True)
    channel_id = Column(Integer, ForeignKey("channels.id"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    message = Column(Text)
    level = Column(String(50), default="info") # info, warning, error
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    video = relationship("Video")
    channel = relationship("Channel")

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default=Role.VIEWER.value)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    last_login_at = Column(DateTime(timezone=True), nullable=True)

"""indexes for status filters and per-video / per-channel listings

Revision ID: f4a5b6c7d8e9
Revises: e3f4a5b6c7d8
Create Date: 2026-12-06
"""
from typing import Sequence, Union

from alembic import op


revision: str = "f4a5b6c7d8e9"
down_revision: Union[str, None] = "e3f4a5b6c7d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("idx_channels_status", "channels", ["status"]),
    ("idx_videos_status", "videos", ["status"]),
    ("idx_videos_channel_status", "videos", ["channel_id", "status"]),
    ("idx_audio_chunks_video_created", "audio_chunks", ["video_id", "created_at"]),
    ("idx_jobs_status", "jobs", ["status"]),
    ("idx_activity_logs_level", "activity_logs", ["level"]),
    ("idx_activity_logs_video_created", "activity_logs", ["video_id", "created_at"]),
    ("idx_activity_logs_channel_created", "activity_logs", ["channel_id", "created_at"]),
)


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns, if_not_exists=True)


def downgrade() -> None:
    for name, table, _columns in reversed(INDEXES):
        op.drop_index(name, table_name=table, if_exists=True)

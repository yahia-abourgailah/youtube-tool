"""Filesystem helpers for deleting video/channel data safely."""

import logging
import os
import shutil

from . import paths

logger = logging.getLogger(__name__)

SOURCE_AUDIO_SUFFIXES = ("_audio.wav", "_audio.mp4", "_audio.webm", "_audio.m4a", "_audio.mp3")
SOURCE_SUFFIXES = (*SOURCE_AUDIO_SUFFIXES, "_transcript.txt")
DOWNLOAD_SUFFIXES = (*SOURCE_SUFFIXES, "_metadata.json")


def remove_file(path: str) -> bool:
    if not path:
        return False
    try:
        if os.path.isfile(path):
            os.remove(path)
            return True
    except OSError as exc:
        logger.warning(f"Could not delete {path}: {exc}")
    return False


def _remove_video_files(directory: str, video_id: str, suffixes: tuple[str, ...]) -> int:
    return sum(remove_file(os.path.join(directory, f"{video_id}{suffix}")) for suffix in suffixes)


def delete_chunk_files(chunk) -> None:
    """Delete a chunk's audio file and its transcript sidecar."""
    if not chunk or not chunk.file_path:
        return
    audio_path = paths.resolve(chunk.file_path)
    remove_file(audio_path)
    remove_file(paths.transcript_path(chunk.file_path))


def delete_video_dir(channel_id, video_id) -> None:
    """Delete a whole per-video directory (chunks, sidecars, metadata)."""
    directory = paths.video_dir(channel_id, video_id)
    if os.path.isdir(directory):
        try:
            shutil.rmtree(directory)
            return
        except OSError as exc:
            logger.warning(f"Could not remove {directory}: {exc}")

    _remove_video_files(paths.data_path(), video_id, DOWNLOAD_SUFFIXES)


def delete_video_files(video) -> None:
    if video:
        delete_video_dir(video.channel_id, video.video_id)


def delete_channel_files(channel) -> None:
    """Delete a channel's whole directory tree."""
    if not channel:
        return
    delete_channel_dir(channel.id)


def delete_channel_dir(channel_id) -> None:
    directory = paths.channel_dir(channel_id)
    if os.path.isdir(directory):
        try:
            shutil.rmtree(directory)
        except OSError as exc:
            logger.warning(f"Could not remove {directory}: {exc}")


def cleanup_video_sources(video) -> int:
    """Remove raw download/legacy files but keep processed chunks and metadata.

    Returns the number of files deleted.
    """
    if not video:
        return 0
    video_directory = paths.video_dir(video.channel_id, video.video_id)
    return sum(
        _remove_video_files(directory, video.video_id, SOURCE_SUFFIXES)
        for directory in (video_directory, paths.data_path())
    )


def delete_source_audio(video) -> int:
    """Remove a video's raw downloaded audio from its directory; returns the number of files deleted."""
    return _remove_video_files(paths.video_dir(video.channel_id, video.video_id), video.video_id, SOURCE_AUDIO_SUFFIXES)


def delete_download_files(video) -> int:
    """Remove everything a download writes into a video's directory; returns the number of files deleted."""
    return _remove_video_files(paths.video_dir(video.channel_id, video.video_id), video.video_id, DOWNLOAD_SUFFIXES)

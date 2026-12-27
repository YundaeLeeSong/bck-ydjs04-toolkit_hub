"""Infrastructure layer adapters for SQLite persistence, storage, and FFmpeg."""

from .database import DatabaseManager, generate_uid, utc_now
from .ffmpeg import FFmpegAdapter
from .filesystem import (
    AUDIO_EXTENSIONS,
    MEDIA_EXTENSIONS,
    VIDEO_EXTENSIONS,
    MediaStorage,
    sanitize_filename_stem,
    sanitize_media_filename,
)

__all__ = [
    "AUDIO_EXTENSIONS",
    "DatabaseManager",
    "FFmpegAdapter",
    "MEDIA_EXTENSIONS",
    "MediaStorage",
    "VIDEO_EXTENSIONS",
    "generate_uid",
    "sanitize_filename_stem",
    "sanitize_media_filename",
    "utc_now",
]

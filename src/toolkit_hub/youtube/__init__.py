"""YouTube URL Queue domain module (repository, download strategies, service, blueprint)."""

from .repository import QueueRepository
from .routes import youtube_bp
from .service import YouTubeQueueService
from .strategies import (
    DownloadStrategy,
    DownloadStrategyRegistry,
    M4aDownloadStrategy,
    Mp3DownloadStrategy,
    Mp4DownloadStrategy,
    YtDlpTitleExtractor,
)

__all__ = [
    "DownloadStrategy",
    "DownloadStrategyRegistry",
    "M4aDownloadStrategy",
    "Mp3DownloadStrategy",
    "Mp4DownloadStrategy",
    "QueueRepository",
    "YouTubeQueueService",
    "YtDlpTitleExtractor",
    "youtube_bp",
]

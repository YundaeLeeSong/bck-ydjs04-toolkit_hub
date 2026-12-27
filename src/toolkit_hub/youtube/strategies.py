from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Callable

import yt_dlp


# [1] Strategy Pattern: declare a common download contract so format branches follow OCP
class DownloadStrategy(ABC):
    """Abstract base strategy for downloading media in a specific container format."""

    format_key: str

    @abstractmethod
    def download(self, youtube_url: str, output_dir: str, ffmpeg_path: str) -> str:
        """Download media from youtube_url into output_dir and return the output file path.

        @param youtube_url Source YouTube video URL.
        @param output_dir Destination local directory path.
        @param ffmpeg_path Resolved path to the FFmpeg executable.
        @returns Filesystem path of the downloaded output file.
        """


# [2] Strategy Pattern: concrete strategy for progressive MP4 video + M4A audio merge
class Mp4DownloadStrategy(DownloadStrategy):
    """Download best H.264 MP4 video up to 2160p merged with M4A audio."""

    format_key = "mp4"

    def download(self, youtube_url: str, output_dir: str, ffmpeg_path: str) -> str:
        """Download progressive MP4 stream into output_dir."""
        ydl_opts = {
            "format": "bestvideo[ext=mp4][vcodec^=avc1][height<=2160]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "outtmpl": os.path.join(output_dir, "%(title)s.%(ext)s"),
            "noplaylist": True,
            "quiet": False,
            "no_warnings": True,
            "ffmpeg_location": ffmpeg_path,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(youtube_url, download=True)
            return ydl.prepare_filename(info)


# [2] Strategy Pattern: concrete strategy for raw M4A audio without transcoding
class M4aDownloadStrategy(DownloadStrategy):
    """Download the best raw audio-only stream (M4A) without re-encoding."""

    format_key = "m4a"

    def download(self, youtube_url: str, output_dir: str, ffmpeg_path: str) -> str:
        """Download raw M4A audio stream into output_dir."""
        ydl_opts = {
            "format": "bestaudio[ext=m4a]/bestaudio",
            "outtmpl": os.path.join(output_dir, "%(title)s.%(ext)s"),
            "noplaylist": True,
            "quiet": False,
            "no_warnings": True,
            "ffmpeg_location": ffmpeg_path,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(youtube_url, download=True)
            return ydl.prepare_filename(info)


# [2] Strategy Pattern: concrete strategy for 192 kbps MP3 transcoding via FFmpeg
class Mp3DownloadStrategy(DownloadStrategy):
    """Download the best audio stream and convert to 192 kbps MP3 via FFmpeg."""

    format_key = "mp3"

    def download(self, youtube_url: str, output_dir: str, ffmpeg_path: str) -> str:
        """Download and transcode audio stream to MP3 inside output_dir."""
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": os.path.join(output_dir, "%(title)s.%(ext)s"),
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ],
            "noplaylist": True,
            "quiet": False,
            "no_warnings": True,
            "ffmpeg_location": ffmpeg_path,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(youtube_url, download=True)
            base, _ = os.path.splitext(ydl.prepare_filename(info))
            return base + ".mp3"


# [3] Registry / Factory Method: resolve format keys to DownloadStrategy instances without if/elif chains
class DownloadStrategyRegistry:
    """Registry mapping format choice keys to concrete DownloadStrategy implementations."""

    def __init__(self, strategies: list[DownloadStrategy] | None = None) -> None:
        """Populate the registry with default or custom download strategies.

        @param strategies Optional iterable of concrete DownloadStrategy objects.
        """
        default_strategies = strategies or [
            Mp4DownloadStrategy(),
            M4aDownloadStrategy(),
            Mp3DownloadStrategy(),
        ]
        self._strategies: dict[str, DownloadStrategy] = {
            s.format_key.lower(): s for s in default_strategies
        }

    def register(self, strategy: DownloadStrategy) -> None:
        """Register or override a download strategy by its format_key.

        @param strategy Concrete DownloadStrategy instance.
        """
        self._strategies[strategy.format_key.lower()] = strategy

    def get(self, format_choice: str) -> DownloadStrategy:
        """Look up the strategy for format_choice.

        @param format_choice Format identifier string (e.g. mp4, m4a, mp3).
        @returns Matching DownloadStrategy instance.
        @raises ValueError If no strategy is registered for format_choice.
        """
        key = (format_choice or "").strip().lower()
        strategy = self._strategies.get(key)
        if strategy is None:
            raise ValueError(f"Unknown format choice: {format_choice}")
        return strategy

    @property
    def supported_formats(self) -> tuple[str, ...]:
        """Return sorted tuple of supported format keys."""
        return tuple(sorted(self._strategies.keys()))


class YtDlpTitleExtractor:
    """Lightweight adapter probing YouTube video titles via yt-dlp without downloading."""

    def __init__(self, ydl_factory: Callable[[dict], yt_dlp.YoutubeDL] = yt_dlp.YoutubeDL) -> None:
        """Initialize the extractor with an injectable yt-dlp client factory.

        @param ydl_factory Callable constructing a YoutubeDL context manager.
        """
        self._ydl_factory = ydl_factory

    def extract_title(self, youtube_url: str) -> str:
        """Probe video metadata and return its title, or 'Unknown Title' on error.

        @param youtube_url Target YouTube URL.
        @returns Extracted title string.
        """
        ydl_opts = {"quiet": True, "no_warnings": True, "extract_flat": True}
        with self._ydl_factory(ydl_opts) as ydl:
            try:
                info = ydl.extract_info(youtube_url, download=False)
                return (info or {}).get("title") or "Unknown Title"
            except Exception:
                return "Unknown Title"

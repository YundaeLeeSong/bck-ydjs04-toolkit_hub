from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Callable

import imageio_ffmpeg

from .filesystem import AUDIO_EXTENSIONS


# [1] Adapter Pattern: wrap the external FFmpeg CLI behind a narrow, testable interface
class FFmpegAdapter:
    """Adapt FFmpeg CLI invocation for media probing, thumbnails, and stream commands.

    Encapsulates subprocess execution and stat-keyed caching so domain strategies
    and services can be unit-tested without spawning real FFmpeg processes.
    """

    def __init__(
        self,
        ffmpeg_path: str | None = None,
        runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    ) -> None:
        """Initialize the adapter with an FFmpeg binary path and subprocess runner.

        @param ffmpeg_path Optional explicit path to the FFmpeg executable.
        @param runner Callable matching subprocess.run (injectable for unit tests).
        """
        self._ffmpeg_path = ffmpeg_path
        self._runner = runner
        self._metadata_cache: dict[tuple[str, float, int], dict] = {}
        self._thumbnail_cache: dict[tuple[str, float, int], bytes] = {}

    # [2] Adapter Pattern: lazily resolve the bundled portable FFmpeg executable
    @property
    def executable(self) -> str:
        """Return the resolved FFmpeg binary path."""
        if not self._ffmpeg_path:
            self._ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
        return self._ffmpeg_path

    # [3] Adapter Pattern: translate high-level command lists into executed FFmpeg subprocesses
    def execute(self, args: list[str], *, capture_output: bool = False) -> subprocess.CompletedProcess:
        """Execute an FFmpeg command with the resolved executable prefix.

        @param args CLI arguments following the ffmpeg binary name.
        @param capture_output True to capture stdout/stderr bytes, False to discard.
        @returns CompletedProcess from the underlying runner.
        """
        command = [self.executable, *args]
        if capture_output:
            return self._runner(command, capture_output=True, check=True)
        return self._runner(
            command,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def probe_metadata(self, file_path: str | Path) -> dict:
        """Probe a local media file for duration, codecs, resolution, and stream type.

        @param file_path Path to the local media file.
        @returns Dictionary of detected stream metadata.
        """
        target = Path(file_path)
        ext_with_dot = target.suffix.lower()
        ext_clean = ext_with_dot.lstrip(".")
        default_type = "audio" if ext_with_dot in AUDIO_EXTENSIONS else "video"

        if not target.is_file():
            return {
                "duration": None,
                "media_type": default_type,
                "ext": ext_clean,
                "format_label": ext_clean.upper(),
                "video_codec": None,
                "audio_codec": None,
                "sample_rate": None,
                "resolution": None,
                "stream_summary": f"{default_type.upper()} / {ext_clean.upper()}",
                "has_thumbnail": False,
            }

        stat = target.stat()
        cache_key = (str(target.resolve()), stat.st_mtime, stat.st_size)
        if cache_key in self._metadata_cache:
            return dict(self._metadata_cache[cache_key])

        duration = None
        video_codec = None
        audio_codec = None
        sample_rate = None
        resolution = None

        try:
            result = self._runner(
                [self.executable, "-hide_banner", "-i", str(target)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            output = f"{result.stdout or ''}\n{result.stderr or ''}"

            dur_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output)
            if dur_match:
                duration = (
                    int(dur_match.group(1)) * 3600.0
                    + int(dur_match.group(2)) * 60.0
                    + float(dur_match.group(3))
                )

            for line in output.splitlines():
                if "Stream #" in line and "Video:" in line and "attached pic" not in line.lower():
                    v_match = re.search(r"Video:\s*([a-zA-Z0-9_]+)", line)
                    if v_match and not video_codec:
                        video_codec = v_match.group(1)
                    res_match = re.search(r"\b(\d{2,5}x\d{2,5})\b", line)
                    if res_match and not resolution:
                        resolution = res_match.group(1)
                elif "Stream #" in line and "Audio:" in line:
                    a_match = re.search(r"Audio:\s*([a-zA-Z0-9_]+)", line)
                    if a_match and not audio_codec:
                        audio_codec = a_match.group(1)
                    sr_match = re.search(r"\b(\d{4,6})\s*Hz\b", line)
                    if sr_match and not sample_rate:
                        sample_rate = int(sr_match.group(1))
        except Exception:
            pass

        if ext_with_dot in AUDIO_EXTENSIONS or (video_codec is None and audio_codec is not None):
            media_type = "audio"
        else:
            media_type = "video"

        codec_parts = []
        if media_type == "video":
            if video_codec:
                codec_parts.append(f"{video_codec}{f' {resolution}' if resolution else ''}")
            if audio_codec:
                codec_parts.append(audio_codec)
        elif audio_codec:
            codec_parts.append(audio_codec)

        detail_suffix = f" ({' / '.join(codec_parts)})" if codec_parts else ""
        metadata = {
            "duration": duration,
            "media_type": media_type,
            "ext": ext_clean,
            "format_label": ext_clean.upper(),
            "video_codec": video_codec,
            "audio_codec": audio_codec,
            "sample_rate": sample_rate,
            "resolution": resolution,
            "stream_summary": f"{media_type.upper()} - {ext_clean.upper()}{detail_suffix}",
            "has_thumbnail": media_type == "video",
        }
        self._metadata_cache[cache_key] = metadata
        return dict(metadata)

    def extract_thumbnail(self, file_path: str | Path) -> bytes | None:
        """Extract a scaled JPEG preview frame from a local video file.

        @param file_path Path to the video file.
        @returns Raw JPEG image bytes, or None for audio files or errors.
        """
        target = Path(file_path)
        if not target.is_file():
            return None

        meta = self.probe_metadata(target)
        if meta.get("media_type") != "video":
            return None

        stat = target.stat()
        cache_key = (str(target.resolve()), stat.st_mtime, stat.st_size)
        if cache_key in self._thumbnail_cache:
            return self._thumbnail_cache[cache_key]

        duration = meta.get("duration") or 0.0
        seek_point = "00:00:01" if duration >= 1.5 else "00:00:00"

        try:
            result = self.execute(
                [
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    seek_point,
                    "-i",
                    str(target),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=240:-1",
                    "-f",
                    "image2",
                    "-vcodec",
                    "mjpeg",
                    "pipe:1",
                ],
                capture_output=True,
            )
            if result.stdout:
                self._thumbnail_cache[cache_key] = result.stdout
                return result.stdout
        except Exception:
            pass
        return None

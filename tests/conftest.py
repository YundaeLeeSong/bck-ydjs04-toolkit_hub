from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from toolkit_hub.app import create_app
from toolkit_hub.config import AppConfig
from toolkit_hub.container import ServiceContainer
from toolkit_hub.infra.ffmpeg import FFmpegAdapter
from toolkit_hub.youtube.strategies import DownloadStrategy, DownloadStrategyRegistry


# [Pytest Collection Hook] Automatically apply positive tier markers based on directory boundary
def pytest_collection_modifyitems(config, items) -> None:
    """Assign positive 'unit' or 'e2e' markers automatically from each test file's directory."""
    for item in items:
        parts = set(item.path.parts)
        if "e2e" in parts:
            item.add_marker(pytest.mark.e2e)
        elif "unit" in parts:
            item.add_marker(pytest.mark.unit)


class FakeFFmpegAdapter(FFmpegAdapter):
    """Deterministic test double for FFmpegAdapter avoiding external process calls."""

    def __init__(self, metadata_by_name: dict[str, dict] | None = None) -> None:
        super().__init__(ffmpeg_path="/fake/ffmpeg")
        self.commands: list[list[str]] = []
        self.metadata_by_name = metadata_by_name or {}

    def execute(self, args: list[str], *, capture_output: bool = False) -> subprocess.CompletedProcess:
        self.commands.append(list(args))
        # Touch the output path (last CLI argument) when creating clip or merged outputs
        if args and not args[-1].startswith("pipe:"):
            out_path = Path(args[-1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"fake-media-bytes")
        return subprocess.CompletedProcess(
            args=[self.executable, *args],
            returncode=0,
            stdout=b"\xff\xd8\xff\xd9" if capture_output else b"",
            stderr=b"",
        )

    def probe_metadata(self, file_path: str | Path) -> dict:
        target = Path(file_path)
        if target.name in self.metadata_by_name:
            return dict(self.metadata_by_name[target.name])
        ext = target.suffix.lower().lstrip(".") or "mp4"
        is_audio = ext in {"mp3", "m4a", "wav", "flac", "ogg", "aac"}
        media_type = "audio" if is_audio else "video"
        return {
            "duration": 120.0,
            "media_type": media_type,
            "ext": ext,
            "format_label": ext.upper(),
            "video_codec": None if is_audio else "h264",
            "audio_codec": "aac" if ext != "mp3" else "mp3",
            "sample_rate": 48000,
            "resolution": None if is_audio else "1920x1080",
            "stream_summary": f"{media_type.upper()} - {ext.upper()}",
            "has_thumbnail": not is_audio,
        }

    def extract_thumbnail(self, file_path: str | Path) -> bytes | None:
        meta = self.probe_metadata(file_path)
        if meta.get("media_type") != "video":
            return None
        return b"\xff\xd8\xff\xe0FAKEJPEG"


class FakeDownloadStrategy(DownloadStrategy):
    """Stub download strategy creating a local media file in output_dir."""

    def __init__(self, format_key: str, *, fail: bool = False) -> None:
        self.format_key = format_key
        self.fail = fail
        self.calls: list[tuple[str, str, str]] = []

    def download(self, youtube_url: str, output_dir: str, ffmpeg_path: str) -> str:
        self.calls.append((youtube_url, output_dir, ffmpeg_path))
        if self.fail:
            raise RuntimeError("Simulated download failure")
        out_path = Path(output_dir) / f"downloaded_sample.{self.format_key}"
        out_path.write_bytes(b"downloaded-bytes")
        return str(out_path)


class FakeTitleExtractor:
    """Stub title extractor returning deterministic titles without network access."""

    def __init__(self, title: str = "Sample Video Title") -> None:
        self.title = title

    def extract_title(self, youtube_url: str) -> str:
        return self.title if youtube_url else "Unknown Title"


@pytest.fixture()
def app_config(tmp_path: Path) -> AppConfig:
    """Provide an isolated temporary AppConfig per test."""
    downloads = tmp_path / "downloads"
    return AppConfig(
        db_path=tmp_path / "toolkit_hub_test.db",
        downloads_dir=downloads,
        exports_dir=downloads / ".exports",
        testing=True,
    )


@pytest.fixture()
def fake_ffmpeg() -> FakeFFmpegAdapter:
    """Provide a fresh FakeFFmpegAdapter per test."""
    return FakeFFmpegAdapter()


@pytest.fixture()
def download_strategy_factory():
    """Factory fixture creating deterministic FakeDownloadStrategy instances."""
    return FakeDownloadStrategy


@pytest.fixture()
def title_extractor_factory():
    """Factory fixture creating deterministic FakeTitleExtractor instances."""
    return FakeTitleExtractor


@pytest.fixture()
def container(app_config: AppConfig, fake_ffmpeg: FakeFFmpegAdapter) -> ServiceContainer:
    """Build a fully wired ServiceContainer backed by isolated temp storage and fakes."""
    registry = DownloadStrategyRegistry(
        [
            FakeDownloadStrategy("mp4"),
            FakeDownloadStrategy("m4a"),
            FakeDownloadStrategy("mp3"),
        ]
    )
    return ServiceContainer.build(
        config=app_config,
        ffmpeg=fake_ffmpeg,
        download_registry=registry,
        title_extractor=FakeTitleExtractor(),
    )


@pytest.fixture()
def app(container: ServiceContainer):
    """Build a Flask application wired to the isolated test container."""
    return create_app(container=container)


@pytest.fixture()
def client(app):
    """Provide a Flask test client bound to the isolated app instance."""
    return app.test_client()

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from toolkit_hub.config import AppConfig, get_os_username
from toolkit_hub.infra.database import DatabaseManager
from toolkit_hub.infra.filesystem import (
    MediaStorage,
    sanitize_filename_stem,
    sanitize_media_filename,
)
from toolkit_hub.scheduler.token_catalog import TOKEN_METADATA_CATALOG


def test_database_initialization_and_legacy_queue_migration(tmp_path: Path):
    """DatabaseManager backfills legacy queue rows and passes PRAGMA foreign_key_check."""
    db_file = tmp_path / "legacy.db"
    raw_conn = sqlite3.connect(db_file)
    raw_conn.execute(
        "CREATE TABLE queue (id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL, title TEXT, format_choice TEXT NOT NULL)"
    )
    raw_conn.execute(
        "INSERT INTO queue (url, title, format_choice) VALUES ('https://youtu.be/abc', 'Legacy', 'mp4')"
    )
    raw_conn.commit()
    raw_conn.close()

    manager = DatabaseManager(db_file)
    manager.initialize(token_catalog=TOKEN_METADATA_CATALOG)

    with manager.transaction() as conn:
        row = conn.execute("SELECT queue_uid, created_at, is_archived FROM queue").fetchone()
        assert row["queue_uid"].startswith("que_")
        assert len(row["queue_uid"]) == 16
        assert row["created_at"]
        assert row["is_archived"] == 0

        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        assert fk_errors == []

        tok_count = conn.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0]
        assert tok_count == len(TOKEN_METADATA_CATALOG)


def test_database_transaction_rolls_back_on_error(tmp_path: Path):
    """Exceptions inside transaction() roll back uncommitted statements cleanly."""
    manager = DatabaseManager(tmp_path / "rollback.db")
    manager.initialize()

    with pytest.raises(RuntimeError):
        with manager.transaction() as conn:
            conn.execute(
                "INSERT INTO queue (queue_uid, url, title, format_choice, created_at) "
                "VALUES ('que_111111111111', 'https://youtu.be/x', 'X', 'mp4', '2026-01-01T00:00:00Z')"
            )
            raise RuntimeError("Force rollback")

    with manager.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM queue").fetchone()[0] == 0


def test_media_storage_path_containment_and_sanitization(tmp_path: Path):
    """MediaStorage rejects traversal payloads and stages valid files safely."""
    storage = MediaStorage(tmp_path / "downloads")

    assert storage.resolve_staged("../secret.mp4") is None
    assert storage.resolve_staged("sub/file.mp4") is None
    assert storage.resolve_staged(r"sub\file.mp4") is None
    assert storage.resolve_staged("") is None
    assert storage.resolve_staged("clip.mp4") == (storage.downloads_dir / "clip.mp4").resolve()

    assert sanitize_media_filename("demo:video?.mp4") == "demo_video_.mp4"
    assert sanitize_filename_stem("custom_clip.mp4", ".mp4") == "custom_clip"
    with pytest.raises(ValueError):
        sanitize_media_filename("malware.exe")

    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"video-bytes")
    staged = storage.stage_from_path(str(outside))
    assert staged.parent == storage.downloads_dir
    assert staged.read_bytes() == b"video-bytes"


def test_app_config_uses_platformdirs_and_supports_overrides(tmp_path: Path, monkeypatch):
    """AppConfig defaults to OS platformdirs user paths (never cwd) and honors env overrides."""
    from platformdirs import user_cache_path, user_data_path

    for key in (
        "TOOLKIT_HUB_DATA_DIR",
        "TOOLKIT_HUB_CACHE_DIR",
        "TOOLKIT_HUB_DB_PATH",
        "TOOLKIT_HUB_DOWNLOADS_DIR",
        "TOOLKIT_HUB_PDFS_DIR",
    ):
        monkeypatch.delenv(key, raising=False)

    default_cfg = AppConfig.from_env(base_dir=tmp_path)
    expected_data = user_data_path("toolkit-hub", appauthor=False).resolve()
    expected_cache = user_cache_path("toolkit-hub", appauthor=False).resolve()

    assert default_cfg.db_path == expected_data / "toolkit_hub.db"
    assert default_cfg.downloads_dir == expected_data / "downloads"
    assert default_cfg.pdfs_dir == expected_data / "pdfs"
    assert default_cfg.exports_dir == expected_cache / "media_exports"
    assert default_cfg.pdf_exports_dir == expected_cache / "pdf_exports"
    assert tmp_path not in default_cfg.db_path.parents

    # Master TOOLKIT_HUB_DATA_DIR override redirects all persistent and cache paths cleanly
    custom_root = tmp_path / "custom_data"
    monkeypatch.setenv("TOOLKIT_HUB_DATA_DIR", str(custom_root))
    override_cfg = AppConfig.from_env()
    assert override_cfg.db_path == custom_root.resolve() / "toolkit_hub.db"
    assert override_cfg.downloads_dir == custom_root.resolve() / "downloads"
    assert override_cfg.pdfs_dir == custom_root.resolve() / "pdfs"
    assert override_cfg.exports_dir == custom_root.resolve() / "cache" / "media_exports"
    assert override_cfg.pdf_exports_dir == custom_root.resolve() / "cache" / "pdf_exports"

    # Fine-grained per-path overrides
    monkeypatch.setenv("TOOLKIT_HUB_DB_PATH", "alt.db")
    monkeypatch.setenv("TOOLKIT_HUB_CACHE_DIR", str(tmp_path / "alt_cache"))
    fine_cfg = AppConfig.from_env()
    assert fine_cfg.db_path == custom_root.resolve() / "alt.db"
    assert fine_cfg.exports_dir == (tmp_path / "alt_cache").resolve() / "media_exports"

    assert isinstance(get_os_username(), str) and len(get_os_username()) > 0


def test_ffmpeg_adapter_parses_probe_output_and_caches(tmp_path: Path):
    """FFmpegAdapter parses duration, codecs, resolution, and sample rate and caches by stat."""
    import subprocess
    from toolkit_hub.infra.ffmpeg import FFmpegAdapter

    sample = tmp_path / "clip.mp4"
    sample.write_bytes(b"mp4-header")
    calls = 0

    def fake_runner(cmd, **kwargs):
        nonlocal calls
        calls += 1
        stderr = (
            "  Duration: 00:02:15.50, start: 0.000000, bitrate: 1200 kb/s\n"
            "  Stream #0:0: Video: h264 (High), yuv420p, 1920x1080, 30 fps\n"
            "  Stream #0:1: Audio: aac (LC), 48000 Hz, stereo, fltp\n"
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr=stderr)

    adapter = FFmpegAdapter(ffmpeg_path="/fake/ffmpeg", runner=fake_runner)
    meta_1 = adapter.probe_metadata(sample)
    meta_2 = adapter.probe_metadata(sample)

    assert calls == 1  # second call served from stat cache
    assert meta_1["duration"] == pytest.approx(135.5)
    assert meta_1["media_type"] == "video"
    assert meta_1["video_codec"] == "h264"
    assert meta_1["audio_codec"] == "aac"
    assert meta_1["resolution"] == "1920x1080"
    assert meta_1["sample_rate"] == 48000
    assert meta_2 == meta_1

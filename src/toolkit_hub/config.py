from __future__ import annotations

import getpass
import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_cache_path, user_data_path

APP_NAME = "toolkit-hub"


def get_os_username() -> str:
    """Resolve the current operating system username with a safe container fallback.

    @returns Non-empty OS account username, or 'User' if unavailable.
    """
    try:
        user = getpass.getuser().strip()
        if user:
            return user
    except Exception:
        pass
    return (os.environ.get("USERNAME") or os.environ.get("USER") or "User").strip() or "User"


def _resolve_path(raw: str, anchor: Path) -> Path:
    """Expand user tilde and resolve relative paths against anchor."""
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = anchor / candidate
    return candidate.resolve()


# [1] Immutable Value Object: freeze OS-separated application data and cache paths at startup
@dataclass(frozen=True)
class AppConfig:
    """Immutable runtime configuration passed into the Flask Application Factory.

    Separates persistent user data (SQLite DB, staged media, staged PDFs) and
    transient export caches into OS-standard user directories via platformdirs:
      - Windows: %LOCALAPPDATA%\\toolkit-hub (and \\Cache)
      - macOS: ~/Library/Application Support/toolkit-hub (and ~/Library/Caches/toolkit-hub)
      - Linux: $XDG_DATA_HOME/toolkit-hub (~/.local/share/toolkit-hub) and $XDG_CACHE_HOME/toolkit-hub

    @param db_path Filesystem path to the SQLite database file.
    @param downloads_dir Directory storing staged local media files.
    @param exports_dir Transient cache directory for non-staged media exports.
    @param pdfs_dir Directory storing staged PDF documents.
    @param pdf_exports_dir Transient cache directory for non-staged PDF/ZIP exports.
    @param testing Flag enabling Flask testing mode.
    """

    db_path: Path
    downloads_dir: Path
    exports_dir: Path
    pdfs_dir: Path | None = None
    pdf_exports_dir: Path | None = None
    testing: bool = False

    def __post_init__(self) -> None:
        """Default PDF workspace paths cleanly when omitted in test fixtures."""
        if self.pdfs_dir is None:
            object.__setattr__(self, "pdfs_dir", (self.downloads_dir / "pdfs").resolve())
        if self.pdf_exports_dir is None:
            object.__setattr__(self, "pdf_exports_dir", (self.pdfs_dir / ".exports").resolve())

    # [2] Factory Method: resolve OS-standard platformdirs defaults with explicit env overrides
    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "AppConfig":
        """Build an AppConfig instance rooted in OS-standard user app-data directories.

        Never writes database or media artifacts into the current working directory
        by default. Supports master overrides (TOOLKIT_HUB_DATA_DIR,
        TOOLKIT_HUB_CACHE_DIR) and per-path overrides (TOOLKIT_HUB_DB_PATH,
        TOOLKIT_HUB_DOWNLOADS_DIR, TOOLKIT_HUB_PDFS_DIR).

        @param base_dir Optional anchor used only when an env override is relative.
        @returns Populated immutable AppConfig instance.
        """
        anchor = (base_dir or Path.cwd()).resolve()

        raw_data_dir = os.environ.get("TOOLKIT_HUB_DATA_DIR", "").strip()
        if raw_data_dir:
            data_dir = _resolve_path(raw_data_dir, anchor)
        else:
            data_dir = user_data_path(appname=APP_NAME, appauthor=False).resolve()

        raw_cache_dir = os.environ.get("TOOLKIT_HUB_CACHE_DIR", "").strip()
        if raw_cache_dir:
            cache_dir = _resolve_path(raw_cache_dir, anchor)
        elif raw_data_dir:
            cache_dir = (data_dir / "cache").resolve()
        else:
            cache_dir = user_cache_path(appname=APP_NAME, appauthor=False).resolve()

        raw_db = os.environ.get("TOOLKIT_HUB_DB_PATH", "").strip()
        db_path = _resolve_path(raw_db, data_dir) if raw_db else (data_dir / "toolkit_hub.db").resolve()

        raw_downloads = os.environ.get("TOOLKIT_HUB_DOWNLOADS_DIR", "").strip()
        downloads_dir = (
            _resolve_path(raw_downloads, data_dir)
            if raw_downloads
            else (data_dir / "downloads").resolve()
        )

        raw_pdfs = os.environ.get("TOOLKIT_HUB_PDFS_DIR", "").strip()
        pdfs_dir = (
            _resolve_path(raw_pdfs, data_dir)
            if raw_pdfs
            else (data_dir / "pdfs").resolve()
        )

        exports_dir = (cache_dir / "media_exports").resolve()
        pdf_exports_dir = (cache_dir / "pdf_exports").resolve()

        return cls(
            db_path=db_path,
            downloads_dir=downloads_dir,
            exports_dir=exports_dir,
            pdfs_dir=pdfs_dir,
            pdf_exports_dir=pdf_exports_dir,
            testing=False,
        )

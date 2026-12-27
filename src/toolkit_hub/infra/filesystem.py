from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mkv", ".mov", ".avi", ".webm"})
AUDIO_EXTENSIONS: frozenset[str] = frozenset({".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac"})
MEDIA_EXTENSIONS: frozenset[str] = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS


def sanitize_media_filename(filename: str) -> str:
    """Sanitize a candidate media filename and validate its container extension.

    @param filename Raw filename string supplied by upload or local path staging.
    @returns Sanitized basename with a supported media extension.
    @raises ValueError If the filename is empty or its extension is unsupported.
    """
    raw_name = os.path.basename((filename or "").strip())
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw_name).strip(" .")
    if not cleaned:
        raise ValueError("A valid filename is required")

    ext = Path(cleaned).suffix.lower()
    if ext not in MEDIA_EXTENSIONS:
        allowed = ", ".join(sorted(MEDIA_EXTENSIONS))
        raise ValueError(f"Unsupported media extension {ext}. Allowed extensions are {allowed}")
    return cleaned


def sanitize_filename_stem(target_filename: str, known_ext: str = "") -> str:
    """Normalize an optional user-supplied target filename into a safe stem.

    @param target_filename User-provided filename or stem.
    @param known_ext Optional source extension to strip if present.
    @returns Sanitized stem string without extension, or empty string.
    """
    raw = os.path.basename((target_filename or "").strip())
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw).strip(" .")
    if not cleaned:
        return ""

    suffix = Path(cleaned).suffix.lower()
    if suffix and (suffix == known_ext.lower() or suffix in MEDIA_EXTENSIONS):
        cleaned = Path(cleaned).stem.strip(" .")
    return cleaned


# [1] Storage Boundary: isolate workspace directories and enforce strict path-traversal containment
class MediaStorage:
    """Manage staged media workspace and transient export directories safely."""

    def __init__(self, downloads_dir: Path | str, exports_dir: Path | str | None = None) -> None:
        """Configure workspace and transient export directory roots.

        @param downloads_dir Directory storing staged media files.
        @param exports_dir Optional transient export buffer (defaults to downloads_dir/.exports).
        """
        self._downloads_dir = Path(downloads_dir).resolve()
        self._exports_dir = (
            Path(exports_dir).resolve()
            if exports_dir is not None
            else (self._downloads_dir / ".exports").resolve()
        )

    @property
    def downloads_dir(self) -> Path:
        """Ensure and return the resolved staged downloads directory."""
        self._downloads_dir.mkdir(parents=True, exist_ok=True)
        return self._downloads_dir

    @property
    def exports_dir(self) -> Path:
        """Ensure and return the resolved transient exports buffer directory."""
        self._exports_dir.mkdir(parents=True, exist_ok=True)
        return self._exports_dir

    # [2] Path Containment Guard: reject directory separators and escape paths outside the target root
    def resolve_staged(self, filename: str) -> Path | None:
        """Resolve a basename strictly inside the staged downloads directory.

        @param filename Candidate file basename.
        @returns Resolved Path if safely contained inside downloads_dir, else None.
        """
        if not filename or "/" in filename or "\\" in filename:
            return None
        base_dir = self.downloads_dir
        candidate = (base_dir / filename).resolve()
        if base_dir not in candidate.parents:
            return None
        return candidate

    def resolve_export(self, filename: str) -> Path | None:
        """Resolve a basename strictly inside the transient exports directory.

        @param filename Candidate file basename.
        @returns Resolved Path if safely contained inside exports_dir, else None.
        """
        if not filename or "/" in filename or "\\" in filename:
            return None
        base_dir = self.exports_dir
        candidate = (base_dir / filename).resolve()
        if base_dir not in candidate.parents:
            return None
        return candidate

    def stage_from_path(self, source_path: str) -> Path:
        """Copy an existing local media file into the staged downloads directory.

        @param source_path Filesystem path to the source media file.
        @returns Resolved destination Path inside downloads_dir.
        @raises ValueError If source_path is empty or extension is unsupported.
        @raises FileNotFoundError If the source file does not exist.
        """
        cleaned = (source_path or "").strip().strip('"').strip("'")
        if not cleaned:
            raise ValueError("A local file path is required")

        src = Path(cleaned).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Local file not found {cleaned}")

        safe_name = sanitize_media_filename(src.name)
        dest = (self.downloads_dir / safe_name).resolve()
        if self.downloads_dir not in dest.parents:
            raise ValueError("Invalid target filename")

        if src != dest:
            shutil.copy2(str(src), str(dest))
        return dest

    def iter_staged_files(self) -> list[Path]:
        """Return all supported media files currently on disk in downloads_dir.

        @returns List of Path objects for supported media files.
        """
        folder = self.downloads_dir
        return [
            entry
            for entry in folder.iterdir()
            if entry.is_file() and entry.suffix.lower() in MEDIA_EXTENSIONS
        ]

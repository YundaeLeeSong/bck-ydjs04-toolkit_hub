from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

PDF_EXTENSION = ".pdf"
EXPORTABLE_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".zip"})


def sanitize_pdf_filename(filename: str) -> str:
    """Sanitize a candidate PDF filename and enforce the .pdf extension.

    @param filename Raw filename string supplied by upload or local path staging.
    @returns Sanitized basename ending in .pdf.
    @raises ValueError If filename is empty or does not have a .pdf extension.
    """
    raw_name = os.path.basename((filename or "").strip())
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw_name).strip(" .")
    if not cleaned:
        raise ValueError("A valid PDF filename is required")

    if Path(cleaned).suffix.lower() != PDF_EXTENSION:
        raise ValueError("Only PDF (.pdf) files are supported in PDF Studio")
    return cleaned


def sanitize_pdf_stem(target_filename: str) -> str:
    """Normalize an optional output filename or suffix stem cleanly without extension.

    @param target_filename User-provided base filename or suffix.
    @returns Sanitized stem string without .pdf suffix or illegal characters.
    """
    raw = os.path.basename((target_filename or "").strip())
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw).strip(" .")
    if not cleaned:
        return ""
    if Path(cleaned).suffix.lower() == PDF_EXTENSION:
        cleaned = Path(cleaned).stem.strip(" .")
    return cleaned


# [1] Storage Boundary: isolate staged PDF files and transient export artifacts with path containment
class PdfStorage:
    """Manage staged PDF documents and transient export buffers safely."""

    def __init__(self, pdfs_dir: Path | str, exports_dir: Path | str | None = None) -> None:
        """Bind storage roots for staged PDFs and transient exports.

        @param pdfs_dir Workspace directory storing staged PDF documents.
        @param exports_dir Optional transient export buffer (defaults to pdfs_dir/.exports).
        """
        self._pdfs_dir = Path(pdfs_dir).resolve()
        self._exports_dir = (
            Path(exports_dir).resolve()
            if exports_dir is not None
            else (self._pdfs_dir / ".exports").resolve()
        )

    @property
    def pdfs_dir(self) -> Path:
        """Ensure and return the resolved staged PDF workspace directory."""
        self._pdfs_dir.mkdir(parents=True, exist_ok=True)
        return self._pdfs_dir

    @property
    def exports_dir(self) -> Path:
        """Ensure and return the resolved transient exports directory."""
        self._exports_dir.mkdir(parents=True, exist_ok=True)
        return self._exports_dir

    # [2] Path Containment Guard: block separators and escape paths outside the target root
    def resolve_staged(self, filename: str) -> Path | None:
        """Resolve a basename strictly inside pdfs_dir."""
        if not filename or "/" in filename or "\\" in filename:
            return None
        base_dir = self.pdfs_dir
        candidate = (base_dir / filename).resolve()
        if base_dir not in candidate.parents:
            return None
        return candidate

    def resolve_export(self, filename: str) -> Path | None:
        """Resolve a basename strictly inside exports_dir for .pdf or .zip downloads."""
        if not filename or "/" in filename or "\\" in filename:
            return None
        if Path(filename).suffix.lower() not in EXPORTABLE_EXTENSIONS:
            return None
        base_dir = self.exports_dir
        candidate = (base_dir / filename).resolve()
        if base_dir not in candidate.parents:
            return None
        return candidate

    def stage_from_path(self, source_path: str) -> Path:
        """Copy an existing local PDF file into the staged pdfs_dir workspace.

        @param source_path Filesystem path to an existing PDF file.
        @returns Destination Path inside pdfs_dir.
        @raises ValueError If source_path is empty or not a .pdf file.
        @raises FileNotFoundError If the source file does not exist.
        """
        cleaned = (source_path or "").strip().strip('"').strip("'")
        if not cleaned:
            raise ValueError("A local PDF file path is required")

        src = Path(cleaned).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Local PDF file not found {cleaned}")

        safe_name = sanitize_pdf_filename(src.name)
        dest = (self.pdfs_dir / safe_name).resolve()
        if self.pdfs_dir not in dest.parents:
            raise ValueError("Invalid PDF filename")
        if src != dest:
            shutil.copy2(str(src), str(dest))
        return dest

    def iter_staged_pdfs(self) -> list[Path]:
        """Return all .pdf files currently on disk in pdfs_dir."""
        return [
            entry
            for entry in self.pdfs_dir.iterdir()
            if entry.is_file() and entry.suffix.lower() == PDF_EXTENSION
        ]

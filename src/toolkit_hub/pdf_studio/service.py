from __future__ import annotations

import uuid
from pathlib import Path
from typing import Iterable

from .pdf_engine import PyPdfEngineAdapter
from .repository import PdfRepository
from .split_strategies import select_pdf_split_strategy
from .stamp_builder import CircularStampBuilder
from .storage import PdfStorage, sanitize_pdf_filename, sanitize_pdf_stem


def _parse_page_scope(total_pages: int, page_scope: str, custom_pages: str = "") -> set[int] | None:
    """Resolve page_scope ('all', 'first', 'last', 'custom') into a 0-based index set."""
    scope = (page_scope or "all").strip().lower()
    if scope == "all":
        return None
    if scope == "first":
        return {0} if total_pages >= 1 else set()
    if scope == "last":
        return {total_pages - 1} if total_pages >= 1 else set()
    if scope == "custom":
        indices: set[int] = set()
        for token in (custom_pages or "").split(","):
            part = token.strip()
            if not part:
                continue
            if "-" in part:
                left, right = part.split("-", 1)
                start, end = int(left.strip()), int(right.strip())
                if start < 1 or end > total_pages or start > end:
                    raise ValueError(f"Custom page range '{part}' is out of bounds (1..{total_pages})")
                indices.update(range(start - 1, end))
            else:
                page = int(part)
                if page < 1 or page > total_pages:
                    raise ValueError(f"Custom page '{page}' is out of bounds (1..{total_pages})")
                indices.add(page - 1)
        if not indices:
            raise ValueError("Provide at least one page number for custom page scope (e.g. 1, 3-5)")
        return indices
    raise ValueError(f"Unsupported page scope: {page_scope}")


# [1] Facade / Service Layer: coordinate PDF storage, SQLite metadata, split strategies, stamp builder, and engine
class PdfStudioService:
    """Application facade orchestrating PDF staging, splitting, merging, and endorsing."""

    def __init__(
        self,
        repository: PdfRepository,
        storage: PdfStorage,
        engine: PyPdfEngineAdapter,
    ) -> None:
        """Inject repository, storage boundary, and pypdf/reportlab engine adapter."""
        self._repo = repository
        self._storage = storage
        self._engine = engine

    def list_disk_pdfs(self) -> list[dict]:
        """Scan pdfs_dir and inspect page counts for all staged PDF files."""
        items: list[dict] = []
        for entry in self._storage.iter_staged_pdfs():
            stat = entry.stat()
            try:
                meta = self._engine.inspect(entry)
                page_count = meta["page_count"]
            except Exception:
                page_count = 0
            items.append(
                {
                    "name": entry.name,
                    "size_bytes": stat.st_size,
                    "modified_at": stat.st_mtime,
                    "page_count": page_count,
                }
            )
        items.sort(key=lambda item: item["modified_at"], reverse=True)
        return items

    def sync_and_list(self) -> list[dict]:
        """Synchronize staged PDFs on disk with SQLite and return active records."""
        return self._repo.sync_workspace(self.list_disk_pdfs(), self._storage.pdfs_dir)

    def stage_uploads(self, uploaded_files: Iterable) -> tuple[list[str], list[dict]]:
        """Persist uploaded PDF files into pdfs_dir and register metadata in SQLite."""
        staged_names: list[str] = []
        staged_docs: list[dict] = []
        base_dir = self._storage.pdfs_dir

        for storage in uploaded_files:
            if not storage or not getattr(storage, "filename", None):
                continue
            safe_name = sanitize_pdf_filename(storage.filename)
            dest = (base_dir / safe_name).resolve()
            if base_dir not in dest.parents:
                raise ValueError("Invalid target PDF filename")
            storage.save(str(dest))
            meta = self._engine.inspect(dest)
            doc = self._repo.upsert(
                filename=dest.name,
                file_path=str(dest),
                page_count=meta["page_count"],
                size_bytes=dest.stat().st_size,
                source_type="manual_stage",
                is_staged=True,
            )
            staged_names.append(dest.name)
            staged_docs.append(doc)
        return staged_names, staged_docs

    def stage_local_path(self, source_path: str) -> tuple[list[str], list[dict]]:
        """Copy an existing host PDF file into pdfs_dir and register it in SQLite."""
        dest = self._storage.stage_from_path(source_path)
        meta = self._engine.inspect(dest)
        doc = self._repo.upsert(
            filename=dest.name,
            file_path=str(dest),
            page_count=meta["page_count"],
            size_bytes=dest.stat().st_size,
            source_type="manual_stage",
            is_staged=True,
        )
        return [dest.name], [doc]

    def resolve_view_target(self, filename: str) -> tuple[Path, Path] | None:
        """Locate a staged PDF for inline browser viewing."""
        staged = self._storage.resolve_staged(filename)
        if staged and staged.is_file():
            return self._storage.pdfs_dir, staged
        return None

    def resolve_download_target(self, filename: str) -> tuple[Path, Path] | None:
        """Locate a downloadable PDF or ZIP archive in pdfs_dir or exports_dir."""
        staged = self._storage.resolve_staged(filename)
        if staged and staged.is_file():
            return self._storage.pdfs_dir, staged
        exported = self._storage.resolve_export(filename)
        if exported and exported.is_file():
            return self._storage.exports_dir, exported
        return None

    def delete_pdf(self, identifier: str) -> bool:
        """Remove a PDF from disk and delete its persisted SQLite record."""
        existing = self._repo.get(identifier)
        actual_name = existing["filename"] if existing else identifier
        target = self._storage.resolve_staged(actual_name)
        removed_file = False
        if target and target.is_file():
            target.unlink()
            removed_file = True
        removed_db = self._repo.delete(identifier)
        return removed_file or removed_db

    # [2] Strategy Delegation (Split): dispatch to CutPointSplitStrategy or PageRangeSplitStrategy
    def split_pdf(
        self,
        filename: str,
        *,
        mode: str = "cut_points",
        spec: dict | None = None,
        target_filename: str = "",
        stage_output: bool = False,
    ) -> dict:
        """Split a staged PDF into parts and bundle them into an optional ZIP archive."""
        source = self._storage.resolve_staged(filename)
        if not source or not source.is_file():
            raise ValueError("Please choose a valid staged PDF file first")

        meta = self._engine.inspect(source)
        total_pages = meta["page_count"]
        parent_doc = self._repo.upsert(
            filename=source.name,
            file_path=str(source),
            page_count=total_pages,
            size_bytes=source.stat().st_size,
            source_type="filesystem_sync",
            is_staged=True,
        )

        strategy = select_pdf_split_strategy(mode)
        slices = strategy.plan_slices(total_pages, spec or {})

        custom_stem = sanitize_pdf_stem(target_filename)
        base_stem = custom_stem or source.stem
        dest_dir = self._storage.pdfs_dir if stage_output else self._storage.exports_dir

        created_paths = self._engine.split(source, slices, dest_dir, base_stem)
        part_names = [p.name for p in created_paths]

        staged_docs: list[dict] = []
        if stage_output:
            for part_path in created_paths:
                part_meta = self._engine.inspect(part_path)
                staged_docs.append(
                    self._repo.upsert(
                        filename=part_path.name,
                        file_path=str(part_path),
                        page_count=part_meta["page_count"],
                        size_bytes=part_path.stat().st_size,
                        source_type="split_part",
                        parent_pdf_id=parent_doc["id"],
                        is_staged=True,
                    )
                )

        zip_url = None
        if len(created_paths) > 1:
            zip_name = f"{base_stem}_split_{uuid.uuid4().hex[:6]}.zip"
            zip_path = self._storage.exports_dir / zip_name
            self._engine.package_zip(created_paths, zip_path)
            zip_url = f"/api/pdf/files/{zip_name}/download"

        return {
            "success": True,
            "mode": strategy.mode_key,
            "parent_pdf_uid": parent_doc["pdf_uid"],
            "source_pages": total_pages,
            "files": part_names,
            "download_urls": [f"/api/pdf/files/{name}/download" for name in part_names],
            "zip_download_url": zip_url,
            "staged": stage_output,
            "staged_documents": staged_docs,
            "message": f"Split {source.name} ({total_pages} pages) into {len(part_names)} PDF part(s)",
        }

    def merge_pdfs(
        self,
        filenames: list[str],
        *,
        target_filename: str = "",
        stage_output: bool = False,
    ) -> dict:
        """Merge two or more staged PDFs in order into a single output document."""
        if not isinstance(filenames, list) or len(filenames) < 2:
            raise ValueError("Please select at least two staged PDF files to merge")

        sources: list[Path] = []
        for name in filenames:
            candidate = self._storage.resolve_staged(name)
            if not candidate or not candidate.is_file():
                raise ValueError(f"Staged PDF file not found: {name}")
            sources.append(candidate)

        custom_stem = sanitize_pdf_stem(target_filename)
        base_stem = custom_stem or f"{sources[0].stem}_merged"
        dest_dir = self._storage.pdfs_dir if stage_output else self._storage.exports_dir
        out_path = (dest_dir / f"{base_stem}.pdf").resolve()
        if any(out_path == src for src in sources):
            out_path = (dest_dir / f"{base_stem}_merged.pdf").resolve()

        self._engine.merge(sources, out_path)
        meta = self._engine.inspect(out_path)

        staged_doc = None
        if stage_output:
            staged_doc = self._repo.upsert(
                filename=out_path.name,
                file_path=str(out_path),
                page_count=meta["page_count"],
                size_bytes=out_path.stat().st_size,
                source_type="merged_pdf",
                is_staged=True,
            )

        return {
            "success": True,
            "output": out_path.name,
            "page_count": meta["page_count"],
            "download_url": f"/api/pdf/files/{out_path.name}/download",
            "staged": stage_output,
            "staged_document": staged_doc,
            "message": f"Merged {len(sources)} PDF files into {out_path.name} ({meta['page_count']} pages)",
        }

    # [3] Builder Delegation (Stamp Preview): render live circular stamp PNG in memory
    def render_stamp_preview(
        self,
        *,
        text: str = "ENDORSED",
        color: str = "red",
        rotation: int = -25,
    ) -> bytes:
        """Render a transparent PNG preview of the circular endorsement stamp."""
        label = (text or "").strip() or "ENDORSED"
        return (
            CircularStampBuilder()
            .with_text(label)
            .with_color(color)
            .with_rotation(rotation)
            .build_png_bytes()
        )

    def endorse_pdfs(
        self,
        filenames: list[str],
        *,
        stamp_text: str,
        color: str = "red",
        rotation: int = -25,
        margin_inch: float = 0.15,
        stamp_scale: float = 0.8,
        page_scope: str = "all",
        custom_pages: str = "",
        stage_output: bool = False,
    ) -> dict:
        """Apply a circular endorsement stamp overlay to one or more staged PDFs."""
        if not isinstance(filenames, list) or not filenames:
            raise ValueError("Please select at least one staged PDF file to endorse")

        stamp_png = (
            CircularStampBuilder()
            .with_text(stamp_text)
            .with_color(color)
            .with_rotation(rotation)
            .build_png_bytes()
        )

        dest_dir = self._storage.pdfs_dir if stage_output else self._storage.exports_dir
        created_paths: list[Path] = []
        staged_docs: list[dict] = []

        for name in filenames:
            source = self._storage.resolve_staged(name)
            if not source or not source.is_file():
                raise ValueError(f"Staged PDF file not found: {name}")
            meta = self._engine.inspect(source)
            page_indices = _parse_page_scope(meta["page_count"], page_scope, custom_pages)
            parent_doc = self._repo.get(source.name)

            out_path = (dest_dir / f"{source.stem}_endorsed.pdf").resolve()
            self._engine.stamp_overlay(
                source,
                out_path,
                stamp_png,
                margin_inch=margin_inch,
                stamp_scale=stamp_scale,
                page_indices=page_indices,
            )
            created_paths.append(out_path)

            if stage_output:
                out_meta = self._engine.inspect(out_path)
                staged_docs.append(
                    self._repo.upsert(
                        filename=out_path.name,
                        file_path=str(out_path),
                        page_count=out_meta["page_count"],
                        size_bytes=out_path.stat().st_size,
                        source_type="endorsed_pdf",
                        parent_pdf_id=parent_doc["id"] if parent_doc else None,
                        is_staged=True,
                    )
                )

        names = [p.name for p in created_paths]
        zip_url = None
        if len(created_paths) > 1:
            zip_name = f"endorsed_batch_{uuid.uuid4().hex[:6]}.zip"
            zip_path = self._storage.exports_dir / zip_name
            self._engine.package_zip(created_paths, zip_path)
            zip_url = f"/api/pdf/files/{zip_name}/download"

        return {
            "success": True,
            "files": names,
            "download_urls": [f"/api/pdf/files/{n}/download" for n in names],
            "zip_download_url": zip_url,
            "staged": stage_output,
            "staged_documents": staged_docs,
            "message": f"Endorsed {len(names)} PDF file(s) with stamp '{stamp_text.strip().upper()}'",
        }

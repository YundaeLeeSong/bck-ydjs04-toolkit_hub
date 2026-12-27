from __future__ import annotations

import io
import os
import uuid
import zipfile
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from .split_strategies import PageSlice


# [1] Adapter Pattern: wrap pypdf and reportlab PDF manipulation strictly in memory without CWD temp files
class PyPdfEngineAdapter:
    """Adapter encapsulating pypdf and reportlab operations with atomic file output."""

    def inspect(self, pdf_path: Path | str) -> dict:
        """Inspect a PDF file and return page count and encryption status.

        @param pdf_path Path to an existing PDF document.
        @returns Dictionary containing page_count and is_encrypted fields.
        """
        with Path(pdf_path).open("rb") as fp:
            reader = PdfReader(fp)
            return {
                "page_count": len(reader.pages),
                "is_encrypted": bool(reader.is_encrypted),
            }

    # [2] Adapter Pattern: merge PDFs via pypdf PdfWriter.append() (replaces deprecated PyPDF2.PdfMerger)
    def merge(self, sources: list[Path], output_path: Path) -> Path:
        """Append two or more PDF documents in order and write atomically to output_path.

        @param sources Ordered list of source PDF paths.
        @param output_path Destination path for the merged PDF.
        @returns Resolved output_path.
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = output_path.parent / f"._tmp_merge_{uuid.uuid4().hex[:10]}.pdf"
        writer = PdfWriter()
        try:
            for src in sources:
                writer.append(io.BytesIO(src.read_bytes()))
            with tmp_path.open("wb") as fp:
                writer.write(fp)
            os.replace(str(tmp_path), str(output_path))
        finally:
            writer.close()
            tmp_path.unlink(missing_ok=True)
        return output_path

    def split(
        self,
        source: Path,
        slices: list[PageSlice],
        dest_dir: Path,
        base_stem: str,
    ) -> list[Path]:
        """Write one output PDF per PageSlice into dest_dir.

        @param source Source PDF file path.
        @param slices Validated 0-based PageSlice list from PdfSplitStrategy.
        @param dest_dir Target directory for output PDFs.
        @param base_stem Base filename stem before each slice's suffix.
        @returns List of created output PDF Path objects.
        """
        dest_dir.mkdir(parents=True, exist_ok=True)
        reader = PdfReader(io.BytesIO(source.read_bytes()))
        created: list[Path] = []

        for page_slice in slices:
            writer = PdfWriter()
            for page_idx in range(page_slice.start_index, page_slice.end_index):
                writer.add_page(reader.pages[page_idx])

            out_path = (dest_dir / f"{base_stem}{page_slice.suffix}.pdf").resolve()
            tmp_path = dest_dir / f"._tmp_split_{uuid.uuid4().hex[:10]}.pdf"
            try:
                with tmp_path.open("wb") as fp:
                    writer.write(fp)
                os.replace(str(tmp_path), str(out_path))
            finally:
                writer.close()
                tmp_path.unlink(missing_ok=True)
            created.append(out_path)
        return created

    # [3] Adapter Pattern: render top-right stamp overlay in memory via ReportLab BytesIO and pypdf merge_page
    def stamp_overlay(
        self,
        source: Path,
        output_path: Path,
        stamp_png_bytes: bytes,
        *,
        margin_inch: float = 0.15,
        stamp_scale: float = 0.8,
        page_indices: set[int] | None = None,
    ) -> Path:
        """Overlay a transparent PNG stamp onto selected pages of source PDF.

        @param source Source PDF file path.
        @param output_path Destination path for the endorsed PDF.
        @param stamp_png_bytes Raw transparent PNG stamp bytes from CircularStampBuilder.
        @param margin_inch Top-right margin in inches (default 0.15).
        @param stamp_scale Scale multiplier relative to 150pt base diameter (default 0.8).
        @param page_indices Optional 0-based set of page indices to stamp (None stamps all pages).
        @returns Resolved output_path.
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Clone from in-memory BytesIO so pages are writer-attached (pypdf >= 7) with zero open OS locks
        writer = PdfWriter(clone_from=io.BytesIO(source.read_bytes()))
        margin_pt = max(0.0, float(margin_inch)) * 72.0
        stamp_size = max(24.0, 150.0 * max(0.2, min(2.5, float(stamp_scale))))

        # Cache overlay pages per (page_w, page_h) so identical-sized pages render once
        overlay_cache: dict[tuple[float, float], object] = {}

        for idx, page in enumerate(writer.pages):
            if page_indices is None or idx in page_indices:
                page_w = float(page.mediabox.width)
                page_h = float(page.mediabox.height)
                dim_key = (round(page_w, 2), round(page_h, 2))

                if dim_key not in overlay_cache:
                    overlay_buf = io.BytesIO()
                    c = canvas.Canvas(overlay_buf, pagesize=(page_w, page_h))
                    tx = max(0.0, page_w - margin_pt - stamp_size)
                    ty = max(0.0, page_h - margin_pt - stamp_size)
                    c.drawImage(
                        ImageReader(io.BytesIO(stamp_png_bytes)),
                        tx,
                        ty,
                        width=stamp_size,
                        height=stamp_size,
                        preserveAspectRatio=True,
                        mask="auto",
                    )
                    c.save()
                    overlay_buf.seek(0)
                    overlay_cache[dim_key] = PdfReader(overlay_buf).pages[0]

                page.merge_page(overlay_cache[dim_key], over=True)

        tmp_path = output_path.parent / f"._tmp_endorse_{uuid.uuid4().hex[:10]}.pdf"
        try:
            with tmp_path.open("wb") as fp:
                writer.write(fp)
            os.replace(str(tmp_path), str(output_path))
        finally:
            writer.close()
            tmp_path.unlink(missing_ok=True)
        return output_path

    @staticmethod
    def package_zip(paths: list[Path], zip_path: Path) -> Path:
        """Bundle multiple output PDFs into a single downloadable ZIP archive.

        @param paths List of existing PDF file paths to include.
        @param zip_path Target destination ZIP path.
        @returns Resolved zip_path.
        """
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = zip_path.parent / f"._tmp_zip_{uuid.uuid4().hex[:10]}.zip"
        try:
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for path in paths:
                    zf.write(path, arcname=path.name)
            os.replace(str(tmp_zip), str(zip_path))
        finally:
            tmp_zip.unlink(missing_ok=True)
        return zip_path

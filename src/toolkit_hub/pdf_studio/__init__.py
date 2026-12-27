"""PDF Studio domain module (split, merge, and circular stamp endorsement)."""

from .pdf_engine import PyPdfEngineAdapter
from .repository import PdfRepository
from .routes import pdf_bp
from .service import PdfStudioService
from .split_strategies import (
    CutPointSplitStrategy,
    PageRangeSplitStrategy,
    PageSlice,
    PdfSplitStrategy,
    select_pdf_split_strategy,
)
from .stamp_builder import STAMP_COLOR_PRESETS, CircularStampBuilder, parse_stamp_color
from .storage import PdfStorage, sanitize_pdf_filename, sanitize_pdf_stem

__all__ = [
    "CircularStampBuilder",
    "CutPointSplitStrategy",
    "PageRangeSplitStrategy",
    "PageSlice",
    "PdfRepository",
    "PdfSplitStrategy",
    "PdfStorage",
    "PdfStudioService",
    "PyPdfEngineAdapter",
    "STAMP_COLOR_PRESETS",
    "parse_stamp_color",
    "pdf_bp",
    "sanitize_pdf_filename",
    "sanitize_pdf_stem",
    "select_pdf_split_strategy",
]

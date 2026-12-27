from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from .storage import sanitize_pdf_stem


@dataclass(frozen=True)
class PageSlice:
    """Immutable 0-based half-open page range [start_index, end_index) with output suffix."""

    start_index: int
    end_index: int
    suffix: str


def _normalize_suffix(raw_suffix: str, fallback: str) -> str:
    cleaned = sanitize_pdf_stem(raw_suffix or "")
    if not cleaned:
        cleaned = fallback
    return cleaned if cleaned.startswith("_") else f"_{cleaned}"


# [1] Strategy Pattern (PDF Split): encapsulate cut-point partitioning vs explicit page-range extraction
class PdfSplitStrategy(ABC):
    """Abstract strategy translating user split specifications into validated PageSlice objects."""

    mode_key: str

    @abstractmethod
    def plan_slices(self, total_pages: int, spec: dict) -> list[PageSlice]:
        """Compute ordered 0-based PageSlice objects for a PDF with total_pages pages.

        @param total_pages Total page count of the source PDF (1-based upper bound).
        @param spec Mode-specific split specification dictionary.
        @returns Non-empty list of validated PageSlice instances.
        @raises ValueError If total_pages < 1 or the specification is invalid.
        """


# [2] Strategy Pattern (Cut Points): preserves legacy PDFSplitApp cut-point + suffix semantics
class CutPointSplitStrategy(PdfSplitStrategy):
    """Split a PDF at 1-based starting cut pages with optional per-partition suffixes.

    If the first cut point is greater than page 1, automatically emits a leading
    '_first' segment covering pages 1..(first_cut - 1), followed by each partition
    from its starting cut page up to the next cut page (or end of document).
    """

    mode_key = "cut_points"

    def plan_slices(self, total_pages: int, spec: dict) -> list[PageSlice]:
        """Convert cut_points list into contiguous non-overlapping PageSlice segments."""
        if total_pages < 1:
            raise ValueError("Source PDF contains no pages")

        raw_points = spec.get("cut_points") or []
        if not isinstance(raw_points, list) or not raw_points:
            raise ValueError("Please provide at least one split cut point")

        deduped: dict[int, str] = {}
        for idx, entry in enumerate(raw_points, start=1):
            if isinstance(entry, dict):
                raw_page = entry.get("page", entry.get("page_number"))
                raw_suffix = str(entry.get("suffix", "") or "")
            else:
                raw_page = entry
                raw_suffix = ""
            try:
                page_num = int(raw_page)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid cut point page number: {raw_page}") from exc

            if page_num < 1 or page_num > total_pages:
                raise ValueError(
                    f"Cut point page {page_num} is out of range (1..{total_pages})"
                )
            deduped[page_num] = _normalize_suffix(raw_suffix, f"part{idx}")

        ordered = sorted(deduped.items(), key=lambda pair: pair[0])
        slices: list[PageSlice] = []

        if ordered[0][0] > 1:
            slices.append(PageSlice(0, ordered[0][0] - 1, "_first"))

        used_suffixes: dict[str, int] = {s.suffix: 1 for s in slices}
        for i, (page_num, suffix) in enumerate(ordered):
            start_idx = page_num - 1
            end_idx = ordered[i + 1][0] - 1 if i + 1 < len(ordered) else total_pages
            if start_idx >= end_idx:
                continue
            unique_suffix = suffix
            if unique_suffix in used_suffixes:
                used_suffixes[unique_suffix] += 1
                unique_suffix = f"{suffix}_{used_suffixes[suffix]}"
            else:
                used_suffixes[unique_suffix] = 1
            slices.append(PageSlice(start_idx, end_idx, unique_suffix))

        if not slices:
            raise ValueError("No valid page slices were produced from the provided cut points")
        return slices


# [2] Strategy Pattern (Page Ranges): preserves legacy pdf_split.py explicit range extraction
class PageRangeSplitStrategy(PdfSplitStrategy):
    """Extract explicit 1-based inclusive page ranges (start..end) with optional tail remainder."""

    mode_key = "page_ranges"

    def plan_slices(self, total_pages: int, spec: dict) -> list[PageSlice]:
        """Convert explicit 1-based inclusive page_ranges into PageSlice objects."""
        if total_pages < 1:
            raise ValueError("Source PDF contains no pages")

        raw_ranges = spec.get("page_ranges") or []
        if not isinstance(raw_ranges, list) or not raw_ranges:
            raise ValueError("Please provide at least one page range (start and end page)")

        include_remaining = bool(spec.get("include_remaining", False))
        slices: list[PageSlice] = []
        used_suffixes: dict[str, int] = {}
        max_end_seen = 0

        for idx, entry in enumerate(raw_ranges, start=1):
            if not isinstance(entry, dict):
                raise ValueError("Each page range entry must be an object with start and end")
            try:
                start_page = int(entry.get("start", entry.get("start_page")))
                end_page = int(entry.get("end", entry.get("end_page")))
            except (TypeError, ValueError) as exc:
                raise ValueError("Range start and end must be integers") from exc

            if start_page < 1 or end_page > total_pages or start_page > end_page:
                raise ValueError(
                    f"Page range {start_page}-{end_page} is invalid for a {total_pages}-page PDF"
                )
            max_end_seen = max(max_end_seen, end_page)
            suffix = _normalize_suffix(str(entry.get("suffix", "") or ""), f"part{idx:02d}")
            if suffix in used_suffixes:
                used_suffixes[suffix] += 1
                suffix = f"{suffix}_{used_suffixes[suffix]}"
            else:
                used_suffixes[suffix] = 1
            slices.append(PageSlice(start_page - 1, end_page, suffix))

        if include_remaining and max_end_seen < total_pages:
            rem_suffix = _normalize_suffix("remaining", "remaining")
            slices.append(PageSlice(max_end_seen, total_pages, rem_suffix))

        return slices


# [3] Factory Method (PDF Split): resolve split mode string to concrete PdfSplitStrategy
def select_pdf_split_strategy(mode: str) -> PdfSplitStrategy:
    """Return the concrete PdfSplitStrategy matching mode ('cut_points' or 'page_ranges').

    @param mode Split mode key.
    @returns Concrete PdfSplitStrategy instance.
    @raises ValueError If mode is unsupported.
    """
    normalized = (mode or "cut_points").strip().lower()
    if normalized == "cut_points":
        return CutPointSplitStrategy()
    if normalized == "page_ranges":
        return PageRangeSplitStrategy()
    raise ValueError(f"Unsupported PDF split mode: {mode}")

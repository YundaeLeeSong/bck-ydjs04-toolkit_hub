from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from toolkit_hub.pdf_studio.split_strategies import (
    CutPointSplitStrategy,
    PageRangeSplitStrategy,
    select_pdf_split_strategy,
)
from toolkit_hub.pdf_studio.stamp_builder import CircularStampBuilder, parse_stamp_color
from toolkit_hub.pdf_studio.storage import PdfStorage, sanitize_pdf_filename, sanitize_pdf_stem


def _make_pdf_bytes(num_pages: int, label_prefix: str = "Page") -> bytes:
    """Generate a real multi-page PDF document strictly in memory via ReportLab."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(612, 792))
    for i in range(1, num_pages + 1):
        c.drawString(72, 720, f"{label_prefix} {i} of {num_pages}")
        c.showPage()
    c.save()
    return buf.getvalue()


def test_pdf_storage_containment_and_sanitization(tmp_path: Path):
    """PdfStorage blocks path traversal and rejects non-PDF extensions."""
    storage = PdfStorage(tmp_path / "pdfs")
    assert storage.resolve_staged("../escape.pdf") is None
    assert storage.resolve_staged("sub/file.pdf") is None
    assert storage.resolve_staged(r"sub\file.pdf") is None
    assert storage.resolve_export("bundle.zip") == (storage.exports_dir / "bundle.zip").resolve()
    assert storage.resolve_export("malware.exe") is None

    assert sanitize_pdf_filename("report:final?.pdf") == "report_final_.pdf"
    assert sanitize_pdf_stem("packet.pdf") == "packet"
    with pytest.raises(ValueError):
        sanitize_pdf_filename("notes.txt")


def test_pdf_split_strategies_cut_points_and_page_ranges():
    """CutPointSplitStrategy and PageRangeSplitStrategy produce exact validated slices."""
    cut_strat = select_pdf_split_strategy("cut_points")
    assert isinstance(cut_strat, CutPointSplitStrategy)
    slices = cut_strat.plan_slices(
        10,
        {"cut_points": [{"page": 4, "suffix": "part2"}, {"page": 8, "suffix": "_appendix"}]},
    )
    assert [(s.start_index, s.end_index, s.suffix) for s in slices] == [
        (0, 3, "_first"),
        (3, 7, "_part2"),
        (7, 10, "_appendix"),
    ]

    with pytest.raises(ValueError):
        cut_strat.plan_slices(5, {"cut_points": [{"page": 6}]})

    range_strat = select_pdf_split_strategy("page_ranges")
    assert isinstance(range_strat, PageRangeSplitStrategy)
    r_slices = range_strat.plan_slices(
        8,
        {
            "page_ranges": [{"start": 1, "end": 2, "suffix": "intro"}, {"start": 4, "end": 5}],
            "include_remaining": True,
        },
    )
    assert [(s.start_index, s.end_index, s.suffix) for s in r_slices] == [
        (0, 2, "_intro"),
        (3, 5, "_part02"),
        (5, 8, "_remaining"),
    ]

    with pytest.raises(ValueError):
        range_strat.plan_slices(5, {"page_ranges": [{"start": 4, "end": 2}]})
    with pytest.raises(ValueError):
        select_pdf_split_strategy("invalid")


def test_circular_stamp_builder_renders_png_in_memory():
    """CircularStampBuilder produces valid PNG bytes with color presets and hex parsing."""
    assert parse_stamp_color("blue") == (29, 78, 216)
    assert parse_stamp_color("#112233") == (17, 34, 51)

    png_bytes = (
        CircularStampBuilder()
        .with_text("WEEK 3.4 APPROVED")
        .with_color("red")
        .with_rotation(-25)
        .build_png_bytes()
    )
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png_bytes) > 500

    with pytest.raises(ValueError):
        CircularStampBuilder().with_text("   ")


def test_pdf_repository_idempotent_sync_preserves_updated_at(container):
    """Repeated read-only sync_and_list calls do not mutate updated_at when files are unchanged."""
    pdf_path = container.pdf_storage.pdfs_dir / "deck.pdf"
    pdf_path.write_bytes(_make_pdf_bytes(3))

    first = container.pdf_service.sync_and_list()
    assert len(first) == 1
    assert first[0]["page_count"] == 3
    first_ts = first[0]["updated_at"]

    time.sleep(1.1)
    second = container.pdf_service.sync_and_list()
    assert second[0]["updated_at"] == first_ts


def test_pdf_studio_http_stage_split_merge_endorse_and_delete(client, container, tmp_path: Path):
    """End-to-end HTTP test for staging, viewing, splitting, merging, endorsing, and deleting PDFs."""
    # 1. Stage 5-page PDF via multipart upload
    up_res = client.post(
        "/api/pdf/stage",
        data={"files": (io.BytesIO(_make_pdf_bytes(5, "DocA")), "doc_a.pdf")},
        content_type="multipart/form-data",
    )
    assert up_res.status_code == 201
    doc_a_uid = up_res.get_json()["documents"][0]["pdf_uid"]
    assert up_res.get_json()["documents"][0]["page_count"] == 5

    # 2. Stage 3-page PDF via local disk path
    src_b = tmp_path / "doc_b.pdf"
    src_b.write_bytes(_make_pdf_bytes(3, "DocB"))
    path_res = client.post("/api/pdf/stage", json={"path": str(src_b)})
    assert path_res.status_code == 201
    assert path_res.get_json()["documents"][0]["page_count"] == 3

    # 3. Inline PDF view
    with client.get("/api/pdf/files/doc_a.pdf/view") as view_res:
        assert view_res.status_code == 200
        assert view_res.mimetype == "application/pdf"

    # 4. Split doc_a (5 pages) by cut points -> _first (p1-2) + _tail (p3-5) + ZIP bundle
    split_res = client.post(
        "/api/pdf/split",
        json={
            "filename": "doc_a.pdf",
            "mode": "cut_points",
            "cut_points": [{"page": 3, "suffix": "tail"}],
            "target_filename": "lesson",
            "stage_output": True,
        },
    )
    assert split_res.status_code == 200
    split_data = split_res.get_json()
    assert split_data["files"] == ["lesson_first.pdf", "lesson_tail.pdf"]
    assert split_data["zip_download_url"] is not None
    assert [d["page_count"] for d in split_data["staged_documents"]] == [2, 3]
    assert all(d["parent_pdf_id"] is not None for d in split_data["staged_documents"])

    # Verify ZIP archive contains both split PDFs
    zip_resp = client.get(split_data["zip_download_url"])
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.data)) as zf:
        assert sorted(zf.namelist()) == ["lesson_first.pdf", "lesson_tail.pdf"]

    # 5. Split doc_a by explicit page ranges (p1-2 and p4-5)
    range_res = client.post(
        "/api/pdf/split",
        json={
            "filename": "doc_a.pdf",
            "mode": "page_ranges",
            "page_ranges": [{"start": 1, "end": 2, "suffix": "r1"}, {"start": 4, "end": 5, "suffix": "r2"}],
            "stage_output": False,
        },
    )
    assert range_res.status_code == 200
    assert range_res.get_json()["files"] == ["doc_a_r1.pdf", "doc_a_r2.pdf"]
    dl_r1 = client.get("/api/pdf/files/doc_a_r1.pdf/download")
    assert dl_r1.status_code == 200
    assert len(PdfReader(io.BytesIO(dl_r1.data)).pages) == 2

    # 6. Merge doc_a (5p) + doc_b (3p) -> 8 pages
    assert client.post("/api/pdf/merge", json={"filenames": ["doc_a.pdf"]}).status_code == 400
    merge_res = client.post(
        "/api/pdf/merge",
        json={"filenames": ["doc_a.pdf", "doc_b.pdf"], "target_filename": "packet", "stage_output": True},
    )
    assert merge_res.status_code == 200
    assert merge_res.get_json()["output"] == "packet.pdf"
    assert merge_res.get_json()["page_count"] == 8

    # 7. Live circular stamp preview PNG
    prev_res = client.get("/api/pdf/stamp-preview?text=APPROVED&color=blue&rotation=-20")
    assert prev_res.status_code == 200
    assert prev_res.mimetype == "image/png"
    assert prev_res.data[:8] == b"\x89PNG\r\n\x1a\n"

    # 8. Batch endorse doc_a + doc_b (custom pages + ZIP download)
    assert client.post("/api/pdf/endorse", json={"filenames": ["doc_a.pdf"], "stamp_text": ""}).status_code == 400
    end_res = client.post(
        "/api/pdf/endorse",
        json={
            "filenames": ["doc_a.pdf", "doc_b.pdf"],
            "stamp_text": "WEEK 4",
            "color": "red",
            "rotation": -25,
            "margin_inch": 0.1,
            "stamp_scale": 0.8,
            "page_scope": "first",
            "stage_output": False,
        },
    )
    assert end_res.status_code == 200
    end_data = end_res.get_json()
    assert end_data["files"] == ["doc_a_endorsed.pdf", "doc_b_endorsed.pdf"]
    assert end_data["zip_download_url"] is not None

    endorsed_dl = client.get("/api/pdf/files/doc_a_endorsed.pdf/download")
    assert endorsed_dl.status_code == 200
    assert len(PdfReader(io.BytesIO(endorsed_dl.data)).pages) == 5

    # 9. Delete doc_a removes disk file and SQLite record
    assert client.delete(f"/api/pdf/files/{doc_a_uid}").status_code == 200
    assert client.get("/api/pdf/files/doc_a.pdf/view").status_code == 404

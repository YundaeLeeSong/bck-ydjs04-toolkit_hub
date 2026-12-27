from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from pypdf import PdfReader

from toolkit_hub.app import create_app
from toolkit_hub.config import AppConfig

if TYPE_CHECKING:
    from conftest import LiveServerContext

pytestmark = pytest.mark.e2e_api


def _http_request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    json_body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Execute a real HTTP request against the live Werkzeug server."""
    url = f"{base_url}{path}"
    req_headers = dict(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _http_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    json_body: dict | None = None,
) -> tuple[int, dict | list]:
    """Execute a real HTTP request and decode its JSON payload."""
    status, _, raw = _http_request(base_url, path, method=method, json_body=json_body)
    return status, json.loads(raw.decode("utf-8"))


# [TC-E2E-01] Verify temp app-data boundary isolation and persistence across application restarts
def test_temp_appdata_isolation_and_restart_persistence(live_server: LiveServerContext):
    """All runtime artifacts live inside the temp sandbox root and survive a full app restart."""
    ws = live_server.workspace
    cfg = live_server.container.config
    repo_root = Path(__file__).resolve().parents[2]

    # Verify DB, media, PDFs, and caches live strictly inside the temp sandbox tree
    assert ws.data_dir in cfg.db_path.parents
    assert ws.data_dir in cfg.downloads_dir.parents
    assert ws.data_dir in cfg.pdfs_dir.parents
    assert ws.cache_dir in cfg.exports_dir.parents
    assert ws.cache_dir in cfg.pdf_exports_dir.parents
    assert cfg.db_path.is_file()

    # Verify repository root remains 100% free of runtime artifacts
    assert not (repo_root / "toolkit_hub.db").exists()
    assert not (repo_root / "downloads").exists()

    # Simulate an application restart against the same TOOLKIT_HUB_DATA_DIR
    restarted_app = create_app(config=AppConfig.from_env())
    restarted_container = restarted_app.extensions["toolkit_hub"]
    assert len(restarted_container.media_service.sync_and_list_media()) >= 5
    assert len(restarted_container.pdf_service.sync_and_list()) >= 2
    assert len(restarted_container.scheduler_service.students.list_students()) >= 2
    assert len(restarted_container.queue_repo.list_items()) >= 2


# [TC-E2E-02] Verify real FFmpeg probing, JPEG thumbnails, HTTP Range streaming, and lossless partition
def test_real_ffmpeg_probe_thumbnail_stream_and_partition(live_server: LiveServerContext):
    """Real FFmpeg probes seeded media, serves Range streams and thumbnails, and splits MP4 clips."""
    base = live_server.base_url

    status, media_list = _http_json(base, "/api/files")
    assert status == 200
    by_name = {item["name"]: item for item in media_list}
    assert "demo_clip_a.mp4" in by_name
    clip_a = by_name["demo_clip_a.mp4"]
    assert clip_a["media_type"] == "video"
    assert clip_a["resolution"] == "320x240"
    assert clip_a["duration"] == pytest.approx(4.0, abs=0.5)
    assert len(clip_a["partition_points"]) == 1

    # Stage an external video from disk path
    status, stage_res = _http_json(
        base,
        "/api/media",
        method="POST",
        json_body={"path": str(live_server.manifest.external_video_path)},
    )
    assert status == 201
    assert "external_sample.mp4" in stage_res["staged"]

    # Real FFmpeg JPEG thumbnail frame extraction
    thumb_status, thumb_headers, thumb_bytes = _http_request(base, "/api/files/demo_clip_a.mp4/thumbnail")
    assert thumb_status == 200
    assert "image/jpeg" in thumb_headers.get("content-type", "")
    assert thumb_bytes[:2] == b"\xff\xd8"

    # Real HTTP Range byte streaming (206 Partial Content)
    rng_status, rng_headers, rng_bytes = _http_request(
        base,
        "/api/files/demo_clip_a.mp4/stream",
        headers={"Range": "bytes=0-511"},
    )
    assert rng_status == 206
    assert len(rng_bytes) == 512
    assert rng_headers.get("content-range", "").startswith("bytes 0-511/")

    # Real FFmpeg lossless video partition into OS cache directory (not downloads/)
    split_status, split_res = _http_json(
        base,
        "/api/split",
        method="POST",
        json_body={
            "filename": "demo_clip_a.mp4",
            "timestamps": [2.0],
            "target_filename": "e2e_part",
            "stage_output": False,
        },
    )
    assert split_status == 200
    assert len(split_res["download_urls"]) == 2
    for dl_url in split_res["download_urls"]:
        dl_status, _, dl_bytes = _http_request(base, dl_url)
        assert dl_status == 200
        assert len(dl_bytes) > 1000
    assert any(live_server.container.config.exports_dir.glob("e2e_part-*.mp4"))

    # Clean up the externally staged sample to leave seeded inventory predictable
    del_status, _ = _http_json(base, "/api/media/external_sample.mp4", method="DELETE")
    assert del_status == 200


# [TC-E2E-03] Verify real FFmpeg Tier-1 Lossless Video, Tier-2 Mixed-Res Video, and Audio Merge
def test_real_ffmpeg_tier1_lossless_tier2_mixed_and_audio_merge(live_server: LiveServerContext):
    """Real FFmpeg executes Tier-1 lossless merge, Tier-2 mixed-res merge, and MP3 audio merge."""
    base = live_server.base_url
    ffmpeg = live_server.container.ffmpeg
    exports_dir = live_server.container.config.exports_dir

    # 1. Tier-1 Lossless Video Merge (matching 320x240 H.264/AAC: 4s + 3s = ~7s)
    t1_status, t1_res = _http_json(
        base,
        "/api/merge",
        method="POST",
        json_body={
            "filenames": ["demo_clip_a.mp4", "demo_clip_b.mp4"],
            "target_filename": "e2e_tier1_lossless",
            "stage_output": False,
        },
    )
    assert t1_status == 200
    t1_file = exports_dir / "e2e_tier1_lossless.mp4"
    assert t1_file.is_file()
    t1_meta = ffmpeg.probe_metadata(t1_file)
    assert t1_meta["resolution"] == "320x240"
    assert t1_meta["duration"] == pytest.approx(7.0, abs=0.8)

    # 2. Tier-2 Mixed-Resolution Video Merge (320x240 + 640x360: 4s + 2s = ~6s)
    t2_status, t2_res = _http_json(
        base,
        "/api/merge",
        method="POST",
        json_body={
            "filenames": ["demo_clip_a.mp4", "demo_clip_hd.mp4"],
            "target_filename": "e2e_tier2_mixed",
            "stage_output": False,
        },
    )
    assert t2_status == 200
    t2_file = exports_dir / "e2e_tier2_mixed.mp4"
    assert t2_file.is_file()
    t2_meta = ffmpeg.probe_metadata(t2_file)
    assert t2_meta["duration"] == pytest.approx(6.0, abs=0.8)

    # 3. Audio Merge (4s MP3 + 2s MP3 = ~6s MP3)
    aud_status, aud_res = _http_json(
        base,
        "/api/merge",
        method="POST",
        json_body={
            "filenames": ["demo_audio_a.mp3", "demo_audio_b.mp3"],
            "target_filename": "e2e_merged_audio",
            "stage_output": False,
        },
    )
    assert aud_status == 200
    dl_status, _, dl_bytes = _http_request(base, aud_res["download_url"])
    assert dl_status == 200
    assert len(dl_bytes) > 5000
    aud_file = exports_dir / "e2e_merged_audio.mp3"
    aud_meta = ffmpeg.probe_metadata(aud_file)
    assert aud_meta["media_type"] == "audio"
    assert aud_meta["duration"] == pytest.approx(6.0, abs=0.8)


# [TC-E2E-04] Verify real PDF Studio staging, dual-mode split, merge, circular stamp, ZIP, and unlock delete
def test_real_pdf_studio_stage_split_merge_stamp_and_delete(live_server: LiveServerContext):
    """Real pypdf, Pillow, and ReportLab execute full PDF Studio workflows over live HTTP."""
    base = live_server.base_url

    # Stage external PDF by local disk path
    st_status, st_res = _http_json(
        base,
        "/api/pdf/stage",
        method="POST",
        json_body={"path": str(live_server.manifest.external_pdf_path)},
    )
    assert st_status == 201
    staged_doc = st_res["documents"][0]
    assert staged_doc["filename"] == "external_doc.pdf"
    assert staged_doc["page_count"] == 3

    # Dual-mode Split: cut_points on 5-page packet_alpha.pdf at pages 2 and 4 -> 1p, 2p, 2p + ZIP
    sp_status, sp_res = _http_json(
        base,
        "/api/pdf/split",
        method="POST",
        json_body={
            "filename": "packet_alpha.pdf",
            "mode": "cut_points",
            "cut_points": [{"page": 2, "suffix": "_mid"}, {"page": 4, "suffix": "_end"}],
            "target_filename": "e2e_alpha",
            "stage_output": False,
        },
    )
    assert sp_status == 200
    assert len(sp_res["download_urls"]) == 3
    assert sp_res["zip_download_url"]
    zip_status, _, zip_bytes = _http_request(base, sp_res["zip_download_url"])
    assert zip_status == 200
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = sorted(zf.namelist())
        assert len(names) == 3
        page_counts = sorted(len(PdfReader(io.BytesIO(zf.read(n))).pages) for n in names)
        assert page_counts == [1, 2, 2]

    # Merge packet_alpha.pdf (5p) + packet_beta.pdf (2p) = 7 pages
    mg_status, mg_res = _http_json(
        base,
        "/api/pdf/merge",
        method="POST",
        json_body={
            "filenames": ["packet_alpha.pdf", "packet_beta.pdf"],
            "target_filename": "e2e_combined_packet",
            "stage_output": False,
        },
    )
    assert mg_status == 200
    mg_dl_status, _, mg_bytes = _http_request(base, mg_res["download_url"])
    assert mg_dl_status == 200
    assert len(PdfReader(io.BytesIO(mg_bytes)).pages) == 7

    # Live PNG circular stamp preview
    prev_status, prev_headers, prev_bytes = _http_request(
        base,
        "/api/pdf/stamp-preview?text=E2E+VERIFIED&color=blue&rotation=-20",
    )
    assert prev_status == 200
    assert "image/png" in prev_headers.get("content-type", "")
    assert prev_bytes[:8] == b"\x89PNG\r\n\x1a\n"

    # Batch circular stamp endorsement across 2 PDFs -> ZIP archive with 2 stamped PDFs
    end_status, end_res = _http_json(
        base,
        "/api/pdf/endorse",
        method="POST",
        json_body={
            "filenames": ["packet_alpha.pdf", "packet_beta.pdf"],
            "stamp_text": "E2E APPROVED",
            "color": "green",
            "rotation": -25,
            "page_scope": "first",
            "stage_output": False,
        },
    )
    assert end_status == 200
    assert len(end_res["download_urls"]) == 2
    assert end_res["zip_download_url"]
    ezip_status, _, ezip_bytes = _http_request(base, end_res["zip_download_url"])
    assert ezip_status == 200
    with zipfile.ZipFile(io.BytesIO(ezip_bytes)) as zf:
        assert len(zf.namelist()) == 2

    # View inline then delete external_doc.pdf cleanly on Windows (verifies no lingering file lock)
    view_status, _, view_bytes = _http_request(base, "/api/pdf/files/external_doc.pdf/view")
    assert view_status == 200
    assert view_bytes.startswith(b"%PDF")
    del_status, _ = _http_json(base, f"/api/pdf/files/{staged_doc['pdf_uid']}", method="DELETE")
    assert del_status == 200


# [TC-E2E-05] Verify Scheduler RFC 5545 ICS privacy, HTML report preview, and HTTP 428 token guards
def test_scheduler_ics_report_and_missing_token_guard_live(live_server: LiveServerContext):
    """Scheduler exports clean local-TZ ICS and HTML previews without leaking notes, guarding unconfigured APIs."""
    base = live_server.base_url

    # 1. RFC 5545 ICS download excludes internal notes
    ics_status, _, ics_raw = _http_request(base, "/api/scheduler/ics?tz=America/New_York")
    assert ics_status == 200
    ics_text = ics_raw.decode("utf-8")
    assert "BEGIN:VCALENDAR" in ics_text
    assert "BEGIN:VTIMEZONE" in ics_text
    assert "DTSTART;TZID=" in ics_text
    assert "INTERNAL-ONLY-" not in ics_text

    # 2. Student HTML report preview omits internal notes and uses dynamic OS username (zero PII)
    student_uid = live_server.manifest.student_uids[0]
    rep_status, rep_res = _http_json(
        base,
        "/api/scheduler/report-preview",
        method="POST",
        json_body={"student_id": student_uid, "comment": "Completed E2E verification smoothly."},
    )
    assert rep_status == 200
    html_body = rep_res["report"]["body_html"]
    assert "Alex Rivera" in html_body
    assert "Completed E2E verification smoothly." in html_body
    assert "INTERNAL-ONLY-" not in html_body

    # 3. Unconfigured Zoom and SMTP return HTTP 428 Precondition Required with setup metadata
    sched_uid = live_server.manifest.schedule_uids[0]
    zoom_status, zoom_res = _http_json(base, f"/api/scheduler/sessions/{sched_uid}/zoom", method="POST")
    assert zoom_status == 428
    assert zoom_res.get("prompt_setup") is True

    smtp_status, smtp_res = _http_json(
        base,
        "/api/scheduler/send-report",
        method="POST",
        json_body={"student_id": student_uid, "comment": "Should require SMTP config"},
    )
    assert smtp_status == 428
    assert smtp_res.get("prompt_setup") is True


# [TC-E2E-06] Verify YouTube Queue live CRUD, archive toggle, and text export
def test_youtube_queue_crud_archive_and_export_live(live_server: LiveServerContext):
    """YouTube Queue supports add, archive, restore, plain-text export, and delete over live HTTP."""
    base = live_server.base_url

    add_status, created = _http_json(
        base,
        "/api/queue",
        method="POST",
        json_body={"url": "https://youtu.be/e2eLiveCheck99", "format_choice": "m4a"},
    )
    assert add_status == 201
    item_id = created["id"]

    # Archive and confirm it leaves active queue and enters archive view
    arch_status, _ = _http_json(
        base,
        f"/api/queue/{item_id}",
        method="PATCH",
        json_body={"is_archived": True},
    )
    assert arch_status == 200
    _, archived_list = _http_json(base, "/api/queue?archived=true")
    assert any(row["id"] == item_id for row in archived_list)

    # Restore and verify export includes URL
    rest_status, _ = _http_json(
        base,
        f"/api/queue/{item_id}",
        method="PATCH",
        json_body={"is_archived": False},
    )
    assert rest_status == 200
    exp_status, _, exp_bytes = _http_request(base, "/api/export")
    assert exp_status == 200
    assert "e2eLiveCheck99" in exp_bytes.decode("utf-8")

    # Clean up added row
    del_status, _ = _http_json(base, f"/api/queue/{item_id}", method="DELETE")
    assert del_status == 200

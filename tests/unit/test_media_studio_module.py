from __future__ import annotations

import io
import time
from pathlib import Path

import pytest

from toolkit_hub.media_studio.strategies import (
    AudioMergeStrategy,
    AudioPartitionStrategy,
    LosslessVideoMergeStrategy,
    MixedResolutionVideoMergeStrategy,
    VideoPartitionStrategy,
    parse_timestamp_to_seconds,
    select_merge_strategy,
    select_partition_strategy,
)


def test_timestamp_parsing_and_strategy_selection():
    """Timestamp parser and Partition/Merge Strategy selectors behave deterministically."""
    assert parse_timestamp_to_seconds(45) == 45.0
    assert parse_timestamp_to_seconds("01:30") == 90.0
    assert parse_timestamp_to_seconds("01:02:03.5") == 3723.5
    assert parse_timestamp_to_seconds({"hours": 0, "minutes": 2, "seconds": 15}) == 135.0
    assert parse_timestamp_to_seconds({"time": "00:00:10"}) == 10.0

    with pytest.raises(ValueError):
        parse_timestamp_to_seconds(["bad"])

    assert isinstance(select_partition_strategy("audio"), AudioPartitionStrategy)
    assert isinstance(select_partition_strategy("video"), VideoPartitionStrategy)

    audio_cmd = AudioPartitionStrategy().build_command(Path("a.mp3"), 0.0, 10.0, Path("a-1.mp3"))
    assert "-vn" in audio_cmd and "-c:a" in audio_cmd

    video_cmd = VideoPartitionStrategy().build_command(Path("v.mp4"), 0.0, 10.0, Path("v-1.mp4"))
    assert "-avoid_negative_ts" in video_cmd and "make_zero" in video_cmd

    assert isinstance(select_merge_strategy([{"media_type": "audio"}], ".mp3"), AudioMergeStrategy)
    same_video = [
        {"media_type": "video", "resolution": "1920x1080", "video_codec": "h264"},
        {"media_type": "video", "resolution": "1920x1080", "video_codec": "h264"},
    ]
    assert isinstance(select_merge_strategy(same_video, ".mp4"), LosslessVideoMergeStrategy)

    mixed_video = [
        {"media_type": "video", "resolution": "1920x1080", "video_codec": "h264"},
        {"media_type": "video", "resolution": "1280x720", "video_codec": "h264"},
    ]
    assert isinstance(select_merge_strategy(mixed_video, ".mp4"), MixedResolutionVideoMergeStrategy)


def test_media_repository_preserves_point_uids_and_idempotent_sync(container):
    """Verifies QAQC D-03 (point_uid stability on drag) and D-04 (updated_at unchanged on read poll)."""
    clip = container.storage.downloads_dir / "lecture.mp4"
    clip.write_bytes(b"video-content")

    # Initial sync registers the file
    first_sync = container.media_service.sync_and_list_media()
    assert len(first_sync) == 1
    media_uid = first_sync[0]["media_uid"]
    initial_updated_at = first_sync[0]["updated_at"]

    # Repeated read-only poll after >= 1s must NOT mutate updated_at (QAQC TC-05 / D-04)
    time.sleep(1.1)
    second_sync = container.media_service.sync_and_list_media()
    assert second_sync[0]["updated_at"] == initial_updated_at

    # Mark 2 cut points, then simulate 3 pointer drags preserving point_uid (QAQC TC-04 / D-03)
    saved = container.media_service.save_work_state(
        media_uid,
        target_filename="custom_clip",
        partition_points=[{"time": 10.0, "stage": False}, {"time": 30.0, "stage": True}],
    )
    orig_uids = [pt["point_uid"] for pt in saved["partition_points"]]
    assert len(orig_uids) == 2

    for moved_sec in (12.0, 14.5, 16.0):
        saved = container.media_service.save_work_state(
            media_uid,
            partition_points=[
                {"point_uid": orig_uids[0], "time": moved_sec, "stage": False},
                {"point_uid": orig_uids[1], "time": 30.0, "stage": True},
            ],
        )
    assert [pt["point_uid"] for pt in saved["partition_points"]] == orig_uids
    assert saved["partition_points"][0]["time"] == 16.0


def test_media_studio_stage_split_merge_download_and_delete_routes(client, container, tmp_path: Path):
    """Exercises staging, streaming, thumbnail, unstaged vs staged split (TC-06), merge, and delete."""
    # Stage via multipart upload
    upload = client.post(
        "/api/files/stage",
        data={"files": (io.BytesIO(b"video-data-1"), "part_a.mp4")},
        content_type="multipart/form-data",
    )
    assert upload.status_code == 201
    parent_uid = upload.get_json()["media_objects"][0]["media_uid"]

    # Stage second file via local disk path
    src_b = tmp_path / "part_b.mp4"
    src_b.write_bytes(b"video-data-2")
    stage_b = client.post("/api/media", json={"path": str(src_b)})
    assert stage_b.status_code == 201

    # Thumbnail & inline stream
    assert client.get("/api/files/part_a.mp4/thumbnail").status_code == 200
    assert client.get("/api/files/part_a.mp4/stream").status_code == 200

    # Unstaged split writes to .exports without adding rows to GET /api/files (TC-06)
    split_unstaged = client.post(
        "/api/split",
        json={"filename": "part_a.mp4", "timestamps": [40.0], "target_filename": "cut", "stage_output": False},
    )
    assert split_unstaged.status_code == 200
    payload = split_unstaged.get_json()
    assert payload["parent_media_uid"] == parent_uid
    assert payload["clips"] == ["cut-1.mp4", "cut-2.mp4"]
    assert payload["staged_clips"] == []
    assert client.get("/api/files/cut-1.mp4/download").status_code == 200

    # Staged split registers child media objects with parent_media_id lineage (TC-06)
    split_staged = client.post(
        "/api/split",
        json={"filename": "part_a.mp4", "timestamps": [60.0], "target_filename": "kept", "stage_output": True},
    )
    assert split_staged.status_code == 200
    staged_children = split_staged.get_json()["staged_media_objects"]
    assert len(staged_children) == 2
    assert all(child["source_type"] == "partition_clip" and child["parent_media_id"] is not None for child in staged_children)

    # Merge two MP4s into staged output
    merge_resp = client.post(
        "/api/merge",
        json={"filenames": ["part_a.mp4", "part_b.mp4"], "target_filename": "combined", "stage_output": True},
    )
    assert merge_resp.status_code == 200
    assert merge_resp.get_json()["output"] == "combined.mp4"
    assert container.media_repo.get("combined.mp4")["source_type"] == "merge_output"

    # Mismatched type merge rejected with 400
    audio_src = tmp_path / "track.mp3"
    audio_src.write_bytes(b"mp3-bytes")
    client.post("/api/media", json={"path": str(audio_src)})
    bad_merge = client.post("/api/merge", json={"filenames": ["part_a.mp4", "track.mp3"]})
    assert bad_merge.status_code == 400

    # Delete removes both file and DB row
    assert client.delete(f"/api/media/{parent_uid}").status_code == 200
    assert client.get(f"/api/media/{parent_uid}").status_code == 404


def test_merge_strategies_execute_tier1_tier2_and_audio_pipelines(tmp_path: Path, fake_ffmpeg):
    """Verifies Audio, Tier-1 Lossless Video, and Tier-2 Mixed-Resolution MergeStrategies."""
    exports = tmp_path / ".exports"
    exports.mkdir()

    # Audio merge strategy
    a1, a2 = tmp_path / "a1.mp3", tmp_path / "a2.mp3"
    a1.write_bytes(b"1")
    a2.write_bytes(b"2")
    out_a = exports / "out.mp3"
    AudioMergeStrategy().execute(
        fake_ffmpeg, [a1, a2], [{"media_type": "audio"}, {"media_type": "audio"}],
        ".mp3", exports, out_a, "run1", []
    )
    assert any("-filter_complex" in cmd and "libmp3lame" in cmd for cmd in fake_ffmpeg.commands)

    # Tier-1 lossless video strategy
    v1, v2 = tmp_path / "v1.mp4", tmp_path / "v2.mp4"
    v1.write_bytes(b"1")
    v2.write_bytes(b"2")
    out_v1 = exports / "out_v1.mp4"
    temps: list[Path] = []
    LosslessVideoMergeStrategy().execute(
        fake_ffmpeg, [v1, v2],
        [{"media_type": "video", "sample_rate": 48000}, {"media_type": "video", "sample_rate": 44100}],
        ".mp4", exports, out_v1, "run2", temps
    )
    assert any("-video_track_timescale" in cmd for cmd in fake_ffmpeg.commands)
    assert any("-f" in cmd and "concat" in cmd for cmd in fake_ffmpeg.commands)

    # Tier-2 mixed-resolution video strategy (1080p + 720p)
    out_v2 = exports / "out_v2.mp4"
    MixedResolutionVideoMergeStrategy().execute(
        fake_ffmpeg, [v1, v2],
        [
            {"media_type": "video", "resolution": "1920x1080", "audio_codec": "aac", "duration": 10.0},
            {"media_type": "video", "resolution": "1280x720", "audio_codec": None, "duration": 5.0},
        ],
        ".mp4", exports, out_v2, "run3", []
    )
    assert any("scale=1280:720" in " ".join(cmd) and "libx264" in cmd for cmd in fake_ffmpeg.commands)

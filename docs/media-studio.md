# Module 2 -- Local Media Studio (`toolkit_hub.media_studio`)

The **Local Media Studio** module stages local video and audio files into the
OS user app-data workspace (`<data_dir>/downloads/`), streams media inline with
HTTP Range support, extracts video preview thumbnails, persists interactive
timeline cut points in SQLite, and executes FFmpeg partitioning and same-type
media merging.

## Package Structure

| File (`src/toolkit_hub/`) | Responsibility |
| --- | --- |
| `media_studio/repository.py` | `MediaRepository` for `media_objects` (`med_`) and `partition_points` (`cut_`) |
| `media_studio/strategies.py` | `PartitionStrategy` and two-tier `MergeStrategy` FFmpeg pipelines |
| `media_studio/service.py` | `MediaStudioService` orchestrating sync, staging, split, and merge |
| `media_studio/routes.py` | `media_bp` Blueprint for `/studio/*`, `/api/files*`, `/api/split`, `/api/merge` |

## FFmpeg Processing Strategies

### Partition Strategies (`select_partition_strategy`)

Clips are split losslessly without re-encoding and written to the OS cache
directory (`<cache_dir>/media_exports/`) for direct browser download unless the
user explicitly checks `stage_output` or per-point `stage` flags (which
register child rows linked by `parent_media_id`).

- **`VideoPartitionStrategy`** -- Copies video and audio streams (`-c copy`)
  with `-avoid_negative_ts make_zero` for clean browser playback.
- **`AudioPartitionStrategy`** -- Strips embedded album-art video tracks (`-vn`)
  and copies the audio stream (`-c:a copy`).

### Merge Strategies (`select_merge_strategy`)

Merging requires at least two staged files sharing identical `media_type` and
container extension, writing atomically through a temporary file before
`os.replace()`.

- **`AudioMergeStrategy`** -- Normalizes inputs to 48 kHz stereo float audio via
  `filter_complex concat` and encodes using the matching container codec.
- **`LosslessVideoMergeStrategy` (Tier 1)** -- Activated when all `.mp4`,
  `.mov`, or `.mkv` clips share identical resolution and video codec. Aligns
  video timescale to 90 kHz (`-video_track_timescale 90000`) and concatenates
  via the FFmpeg concat demuxer without video re-encoding.
- **`MixedResolutionVideoMergeStrategy` (Tier 2)** -- Activated for mixed
  resolutions (such as 1080p + 720p) or `.webm`. Scales and pads streams onto a
  common even-dimension canvas, synthesizes silent audio if any clip lacks an
  audio track, and encodes via `libx264` or `libvpx-vp9`.

## Storage Safety and Persistence Integrity

- **Path containment (`infra/filesystem.py`)** -- `MediaStorage.resolve_staged()`
  and `resolve_export()` reject path separators (`/`, `\`) and resolve parent
  containment so traversal payloads cannot escape `downloads/` or the export
  cache directory.
- **Idempotent polling (`D-04`)** -- `MediaRepository.upsert()` skips SQLite
  `UPDATE` statements during `filesystem_sync` when physical file attributes are
  unchanged, preserving accurate `updated_at` timestamps.
- **Stable cut-point UIDs (`D-03`)** -- `MediaRepository.update_work_state()`
  updates existing `partition_points` rows in place by `point_uid` instead of
  deleting and regenerating keys on every timeline pointer drag.

## REST API Contract

| Method | Endpoint | Behavior |
| --- | --- | --- |
| `GET` | `/studio`, `/studio/partition` | Renders Partition Studio (`studio.html`) |
| `GET` | `/studio/merge` | Renders Merge Studio (`merge.html`) |
| `GET` | `/api/files`, `/api/media` | Syncs staged media dir with SQLite and lists files |
| `GET` | `/api/media/<id>` | Retrieves one media object and its `partition_points` |
| `PUT`, `PATCH` | `/api/media/<id>/state` | Persists `target_filename`, `stage_all_flag`, and cut points |
| `POST` | `/api/files/stage`, `/api/media` | Stages multipart uploads or a local filesystem path (`201`) |
| `GET` | `/api/files/<name>/thumbnail` | Returns cached 240px JPEG preview frame |
| `GET` | `/api/files/<name>/stream` | Streams staged media inline with HTTP Range support |
| `GET` | `/api/files/<name>/download` | Downloads staged or cached export clip as attachment |
| `DELETE` | `/api/files/<id>`, `/api/media/<id>` | Deletes disk file and SQLite record |
| `POST` | `/api/split` | Runs `PartitionStrategy` and returns clip download URLs |
| `POST` | `/api/merge` | Runs `MergeStrategy` and returns merged download URL |

## Automated Verification

Covered in [tests/unit/test_media_studio_module.py](../tests/unit/test_media_studio_module.py)
via `uv run pytest tests/unit/test_media_studio_module.py -v`.

---

[Return to README.md](../README.md)

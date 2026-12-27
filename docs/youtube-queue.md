# Module 1 -- YouTube URL Queue (`toolkit_hub.youtube`)

The **YouTube URL Queue** module manages a persistent SQLite queue of YouTube
URLs, downloads media asynchronously in background daemon threads via `yt-dlp`
and portable FFmpeg, and registers completed outputs as Media Objects in the
Local Media Studio workspace.

## Package Structure

| File (`src/toolkit_hub/`) | Responsibility |
| --- | --- |
| `youtube/repository.py` | `QueueRepository` SQLite CRUD for `queue` (`que_<12-hex>`) |
| `youtube/strategies.py` | `DownloadStrategy` ABC, `Mp4`/`M4a`/`Mp3` strategies, `DownloadStrategyRegistry` |
| `youtube/service.py` | `YouTubeQueueService` worker dispatch, bulk ops, `.txt` export |
| `youtube/routes.py` | `youtube_bp` Flask Blueprint for `/youtube` and `/api/queue*` |

## Design Highlights

- **Strategy Pattern + Registry (`strategies.py`)** -- Each output format
  implements `DownloadStrategy.download(url, output_dir, ffmpeg_path)`.
  `DownloadStrategyRegistry` maps format keys (`mp4`, `m4a`, `mp3`) without
  `if/elif` chains, allowing new formats to be added via `.register()` without
  modifying `YouTubeQueueService` (Open/Closed Principle).
  - `Mp4DownloadStrategy` -- Best H.264 MP4 video up to 2160p merged with M4A
    audio.
  - `M4aDownloadStrategy` -- Best raw audio stream without transcoding.
  - `Mp3DownloadStrategy` -- Extracts audio and converts to 192 kbps MP3 via
    FFmpeg.
- **Decoupled Media Lineage (`service.py`)** -- Upon download completion,
  `YouTubeQueueService` invokes the injected `on_media_downloaded(path, item_id)`
  callback wired by `ServiceContainer`, linking the saved file into
  `media_objects.source_queue_id` while keeping `youtube` independent of
  `media_studio`.
- **Non-Blocking Dispatch** -- `start_download_async()` guards against
  re-running `downloading` or `completed` items, persists `status='downloading'`,
  and spawns a daemon thread executing `execute_download()`.

## REST API Contract

| Method | Endpoint | Behavior |
| --- | --- | --- |
| `GET` | `/youtube` | Renders `youtube.html` |
| `GET` | `/api/queue?archived=false` | Lists active (`false`) or archived (`true`) queue rows |
| `POST` | `/api/queue` | Probes title via `YtDlpTitleExtractor` and inserts queue item (`201`) |
| `PATCH` | `/api/queue/<id>` | Updates `format_choice` and/or `is_archived` |
| `DELETE` | `/api/queue/<id>` | Deletes a queue item permanently |
| `POST` | `/api/queue/<id>/reset` | Resets status back to `pending` |
| `POST` | `/api/download/<id>` | Starts background download thread (`400` if already running/done) |
| `POST` | `/api/bulk` | Bulk `download`, `archive`, `unarchive`, or `delete` |
| `GET` | `/api/export` | Downloads plain-text `youtube_queue_export.txt` backup |

## Automated Verification

Covered in [tests/unit/test_youtube_module.py](../tests/unit/test_youtube_module.py) via
`uv run pytest tests/unit/test_youtube_module.py -v`, validating strategy registry
extension, download-to-media lineage (`TC-07`), failure error-state recovery,
bulk operations, and text export without hitting the network.

---

[Return to README.md](../README.md)

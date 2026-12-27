# Quality Assurance and Quality Control (`docs/qaqc.md`)

This document tracks persistence audit findings, defect resolution status, and
the automated QA/QC verification matrix for **Toolkit Hub** (`toolkit_hub`).

## 1. Scope and System Under Test

The verification suite validates persistence integrity, design-pattern
isolation, credential safety, and HTTP API contracts across all hub modules.

- **Web Entrypoints**: `/` (Hub), `/youtube`, `/studio/partition`,
  `/studio/merge`, `/pdf`, `/scheduler/sessions`, `/scheduler/students`.
- **Storage Boundaries**: `<data_dir>/downloads/` (staged media),
  `<cache_dir>/media_exports/` (transient media exports), `<data_dir>/pdfs/`
  (staged PDFs), and `<cache_dir>/pdf_exports/` (transient PDF and ZIP
  exports), resolved outside the repository via `platformdirs`.
- **SQLite Tables**: `queue`, `media_objects`, `partition_points`,
  `pdf_documents`, `students`, `schedules`, and `api_tokens` managed by
  `DatabaseManager`.

## 2. Persistence Defect Status

| ID | Defect Summary | Status | Resolution in `toolkit_hub` |
| --- | --- | --- | --- |
| D-01 | Hard delete drops work state | By design | `DELETE /api/media/<id>` removes disk file and row |
| D-02 | Poll vs. delete race | Mitigated | Repository transactions serialize SQLite writes |
| D-03 | Cut-point replace burns UIDs | **Resolved** | `update_work_state()` updates `point_uid` in place |
| D-04 | Poll overwrites `updated_at` | **Resolved** | `MediaRepository.upsert()` skips unchanged syncs |
| D-05 | Orphaned queue rows | Tracked | `YouTubeQueueService` sets `source_queue_id` |

## 3. Automated QA/QC Verification Matrix

All test cases below execute automatically through `uv run pytest -v` using
isolated temporary SQLite databases and deterministic adapter fakes.

| Case | Category | Test Module | Pass Criteria |
| --- | --- | --- | --- |
| TC-01 | Schema and FK Integrity | `test_database_and_infra.py` | Prefixed UIDs valid; `foreign_key_check` is empty |
| TC-02 | Isolation and Rollback | `test_app_factory.py` | Isolated apps; failed transactions roll back |
| TC-03 | Path Containment | `test_database_and_infra.py` | Rejects `../`, `/`, `\`, and bad extensions |
| TC-04 | Cut-Point Drag (D-03) | `test_media_studio_module.py` | Pointer drags keep all `point_uid` values stable |
| TC-05 | Idempotent Poll (D-04) | `test_media_studio_module.py` | Repeated syncs leave `updated_at` unchanged |
| TC-06 | Staged vs. Export Split | `test_media_studio_module.py` | Default writes export cache; staged sets parent FK |
| TC-07 | Queue-to-Media Lineage | `test_youtube_module.py` | Download creates `media_objects.source_queue_id` |
| TC-08 | Zero-PII & HTTP 428 | `test_scheduler_module.py` | Uses OS username; missing creds return HTTP `428` |
| TC-09 | PDF Split & Merge Parity | `test_pdf_studio_module.py` | Cut points, ranges, merge counts, and ZIP match |
| TC-10 | PDF Stamp & Lock Safety | `test_pdf_studio_module.py` | Circular stamp overlays cleanly; delete unlocks |
| TC-11 | OS App-Data Separation | `test_database_and_infra.py` | Defaults use `platformdirs`; env overrides isolate |

### 3.2 Automated E2E Verification Matrix (`tests/e2e/`)

End-to-end tests boot a live threaded Werkzeug server wired to an isolated
temporary app-data directory seeded by `TempSandboxWorkspace` with real
FFmpeg 7.1 clips, ReportLab PDFs, and RFC 2606 synthetic records. See
[docs/e2e-testing.md](./e2e-testing.md) for the complete architecture guide.

| Case | Marker | Test Module | Pass Criteria |
| --- | --- | --- | --- |
| TC-E2E-01 | `e2e_api` | `test_fullstack_api.py` | Temp app-data isolates writes; restart keeps state |
| TC-E2E-02 | `e2e_api` | `test_fullstack_api.py` | Real FFmpeg probe, JPEG thumb, HTTP 206, split |
| TC-E2E-03 | `e2e_api` | `test_fullstack_api.py` | Real FFmpeg Tier-1 lossless, Tier-2 mixed, MP3 |
| TC-E2E-04 | `e2e_api` | `test_fullstack_api.py` | Real PDF stage, split+ZIP, merge, stamp, delete |
| TC-E2E-05 | `e2e_api` | `test_fullstack_api.py` | Live ICS & report omit notes; missing creds 428 |
| TC-E2E-06 | `e2e_api` | `test_fullstack_api.py` | Live YouTube CRUD, archive, restore, `.txt` export |
| TC-E2E-07 | `e2e_ui` | `test_browser_ui.py` | Hub live badges match seeds; 6 pages load 0 errors |
| TC-E2E-08 | `e2e_ui` | `test_browser_ui.py` | Partition click + Merge right-click produce files |
| TC-E2E-09 | `e2e_ui` | `test_browser_ui.py` | PDF Studio split, merge, and stamp preview UI pass |
| TC-E2E-10 | `e2e_ui` | `test_browser_ui.py` | Student form, HTML preview, and token modal pass |

## 4. Legacy Application Migration Parity

The four superseded desktop/CLI folders were audited and removed after parity
verification against the integrated Flask hub modules.

| Legacy Directory | Legacy Features | Integrated Replacement |
| --- | --- | --- |
| `_ref_python02-vid_splitter` | Video split (`ffmpeg -c copy`), YT CLI | `media_studio` + `youtube` (superseded) |
| `_pdf-manager` | CSV scheduler, YouTube CLI, toy scripts | `scheduler` + `youtube` (superseded) |
| `_pdf_manager_2` | PySide6/PyQt5 PDF split, merge, stamp endorser | `pdf_studio` (`pypdf` + `Pillow` + `ReportLab`) |
| `_pdf_manager3` | Combined `pdf_manager`, `ca_schedular`, `ytube` | `pdf_studio` + `scheduler` + `youtube` |

## 5. Running Verification Commands

```bash
# Tier 1: Fast unit and isolated API suite (tests/unit/)
uv run poe test

# Tier 2: Full-stack live-server E2E suite (real FFmpeg, PDF, SQLite)
uv run poe e2e-api

# Tier 3: Headless Playwright browser UI E2E suite (requires --group e2e)
uv sync --group e2e
uv run poe e2e-ui

# Complete 37-test pyramid (unit + live E2E + browser UI)
uv run poe test-all

# Launch an interactive temporary sandbox seeded with dummy local data
uv run poe sandbox

# Validate Docker Compose configuration syntax
docker compose -f compose.yaml config --quiet

# Build distribution artifacts and verify packaged assets
uv run poe build
```

---

[Return to README.md](../README.md) | [E2E Testing Guide](./e2e-testing.md)

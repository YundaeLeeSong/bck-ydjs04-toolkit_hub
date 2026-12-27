# Architecture and Design Patterns

This guide documents the layered architecture, design patterns, dependency
boundaries, and SQLite relational schema of **Toolkit Hub** (`toolkit_hub`).

## Layered Architecture

Each domain utility (`youtube`, `media_studio`, `pdf_studio`, `scheduler`) is
structured as a vertical slice split cleanly across HTTP Blueprints, Service
Facades, Strategies/Builders/Gateways, Repositories, and shared Infrastructure
adapters.

```mermaid
flowchart TB
    subgraph http["HTTP Presentation Layer (Flask Blueprints)"]
        HubBP["hub_bp (/)"]
        YtBP["youtube_bp (/youtube, /api/queue*)"]
        MediaBP["media_bp (/studio*, /api/files*, /api/split, /api/merge)"]
        PdfBP["pdf_bp (/pdf, /api/pdf/*)"]
        SchedBP["scheduler_bp (/scheduler*, /api/scheduler/*)"]
    end

    subgraph appLayer["Application Factory and Composition Root"]
        Factory["create_app(config)"]
        Container["ServiceContainer (DI Wiring)"]
    end

    subgraph serviceLayer["Domain Service and Strategy Layer"]
        YtSvc["YouTubeQueueService + DownloadStrategyRegistry"]
        MediaSvc["MediaStudioService + Partition/Merge Strategies"]
        PdfSvc["PdfStudioService + SplitStrategies + CircularStampBuilder"]
        SchedSvc["SchedulerService + IcsBuilder + ReportBuilder"]
    end

    subgraph repoLayer["Persistence and External Gateway Layer"]
        Repos["Queue | Media | Pdf | Token/Student/Schedule Repositories"]
        Gateways["PyPdfEngineAdapter | ZoomOAuthClient | SmtpMailGateway"]
    end

    subgraph infraLayer["Infrastructure Adapters"]
        DB["DatabaseManager (SQLite + Unit of Work)"]
        FS["MediaStorage & PdfStorage (Path Containment)"]
        FF["FFmpegAdapter (Subprocess + Cache)"]
    end

    Factory --> Container
    HubBP & YtBP & MediaBP & PdfBP & SchedBP --> Container
    Container --> YtSvc & MediaSvc & PdfSvc & SchedSvc
    YtSvc --> Repos & FS & FF
    YtSvc -. "on_media_downloaded callback" .-> MediaSvc
    MediaSvc --> Repos & FS & FF
    PdfSvc --> Repos & FS & Gateways
    SchedSvc --> Repos & Gateways
    Repos --> DB
```

## Applied Design Patterns

Every pattern in `toolkit_hub` is applied strictly where its intent solves a
concrete coupling, extensibility, or testability problem.

| Pattern | Location | Concrete Problem Solved |
| --- | --- | --- |
| Application Factory | `app.py` (`create_app`) | Removes import-time globals and isolates test apps |
| Composition Root (DI) | `container.py` | Centralizes object wiring and injects callbacks |
| Blueprint | `*/routes.py` | Separates thin HTTP routing per hub module |
| Repository | `*/repository*.py` | Isolates SQLite SQL per aggregate with FK rules |
| Unit of Work | `infra/database.py` | Guarantees atomic commit, rollback, and close |
| Strategy + Registry | `youtube/`, `media_studio/`, `pdf_studio/` | Replaces format, FFmpeg, and split branches |
| Adapter / Gateway | `infra/ffmpeg.py`, `pdf_studio/`, `scheduler/` | Wraps CLI, pypdf, Zoom HTTP, and SMTP I/O |
| Builder | `pdf_studio/`, `scheduler/` | Assembles PNG stamps, `.ics`, and HTML reports |
| Facade | `*/service.py` | Exposes cohesive workflows to thin HTTP routes |

### Cross-Module Decoupling

- **Zero circular imports** -- Timezone resolution lives in pure
  `scheduler/timezone.py`, breaking the historical circular dependency between
  database helpers and scheduling logic.
- **Callback-based lineage** -- `YouTubeQueueService` never imports
  `MediaRepository` directly; `ServiceContainer.build()` injects
  `media_service.register_downloaded_file` as `on_media_downloaded`.
- **Zero hardcoded PII** -- `config.py` exposes `get_os_username()` so report
  signatures resolve dynamically from the OS user when `REPORT_SENDER_NAME` is
  unset.
- **OS user app-data isolation** -- `AppConfig.from_env()` delegates default
  storage roots to `platformdirs` (`user_data_path` and `user_cache_path` with
  `appname="toolkit-hub", appauthor=False`), keeping SQLite state, staged
  media, PDFs, and transient export caches out of the Git repository.

## SQLite Relational Schema

All seven relational tables live in one SQLite database configured by
`TOOLKIT_HUB_DB_PATH` (default `<data_dir>/toolkit_hub.db` under the OS user
app-data directory) with `PRAGMA foreign_keys = ON` and prefixed 12-character
hex UIDs (`que_`, `med_`, `cut_`, `pdf_`, `std_`, `sch_`, `tok_`).

```mermaid
erDiagram
    YOUTUBE_QUEUE ||--o| MEDIA_OBJECT : "registers download"
    MEDIA_OBJECT ||--o{ MEDIA_OBJECT : "stages partition clip"
    MEDIA_OBJECT ||--o{ PARTITION_CUT_POINT : "persists cut state"
    PDF_DOCUMENT ||--o{ PDF_DOCUMENT : "splits or endorses"
    TUTOR_STUDENT ||--o{ TUTOR_SCHEDULE : "owns sessions"

    YOUTUBE_QUEUE {
        INTEGER id PK
        TEXT queue_uid UK
        TEXT url
        TEXT title
        TEXT format_choice
        TEXT status
        TEXT file_path
        INTEGER is_archived
        TEXT created_at
    }

    MEDIA_OBJECT {
        INTEGER id PK
        TEXT media_uid UK
        TEXT filename UK
        TEXT media_type
        REAL duration
        TEXT source_type
        INTEGER source_queue_id FK
        INTEGER parent_media_id FK
        INTEGER is_staged
        TEXT updated_at
    }

    PARTITION_CUT_POINT {
        INTEGER id PK
        TEXT point_uid UK
        INTEGER media_id FK
        REAL timestamp_sec
        INTEGER is_staged
    }

    PDF_DOCUMENT {
        INTEGER id PK
        TEXT pdf_uid UK
        TEXT filename UK
        INTEGER page_count
        INTEGER size_bytes
        TEXT source_type
        INTEGER parent_pdf_id FK
        INTEGER is_staged
    }

    TUTOR_STUDENT {
        INTEGER id PK
        TEXT student_uid UK
        TEXT name
        TEXT username
        TEXT emails_json
        TEXT timezone
        INTEGER is_archived
    }

    TUTOR_SCHEDULE {
        INTEGER id PK
        TEXT schedule_uid UK
        INTEGER student_id FK
        TEXT start_time_local
        TEXT timezone
        INTEGER duration_min
        INTEGER is_paid
        INTEGER is_done
        INTEGER is_archived
        TEXT zoom_join_url
    }

    API_TOKEN {
        INTEGER id PK
        TEXT token_uid UK
        TEXT service_name
        TEXT token_key UK
        TEXT token_value
        INTEGER is_secret
        TEXT expires_at
    }
```

---

[Return to README.md](../README.md)

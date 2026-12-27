# Toolkit Hub (`bck-ydjs04-toolkit_hub`)

A locally hosted, modular Python web application hub unifying four independent
productivity utilities inside a single Flask dashboard backed by SQLite,
`yt-dlp`, portable `imageio-ffmpeg`, `pypdf`, `Pillow`, `ReportLab`, and `uv`
packaging.

## Hub Modules

Each functional domain is implemented as an isolated vertical package under
`src/toolkit_hub/` with its own repository, domain services, Flask Blueprint,
automated unit tests, and dedicated reference guide under `docs/`.

| Module | Package | Web Routes | Documentation |
| --- | --- | --- | --- |
| Service Hub | `toolkit_hub.hub` | `/` | [Architecture Guide](./docs/architecture.md) |
| YouTube URL Queue | `toolkit_hub.youtube` | `/youtube` | [YouTube Queue](./docs/youtube-queue.md) |
| Local Media Studio | `toolkit_hub.media_studio` | `/studio/partition`, `/studio/merge` | [Media Studio](./docs/media-studio.md) |
| PDF Studio | `toolkit_hub.pdf_studio` | `/pdf`, `/pdf/studio` | [PDF Studio](./docs/pdf-studio.md) |
| Time & Schedule Manager | `toolkit_hub.scheduler` | `/scheduler/sessions`, `/scheduler/students` | [Time Scheduler](./docs/time-scheduler.md) |
| QA/QC Verification | `tests/unit/` | Automated via `pytest` | [QA/QC Matrix](./docs/qaqc.md) |
| E2E Automation & Sandbox | `tests/e2e/`, `sandbox.py` | `--sandbox`, Playwright | [E2E Testing Guide](./docs/e2e-testing.md) |

## Repository Layout

Built with the official Astral `uv` packaged `src/` layout (`uv_build`) and the
Flask Application Factory pattern. Templates and static assets live inside
`src/toolkit_hub/` so `uv build` produces a self-contained installable wheel.

```text
bck-ydjs04-toolkit_hub/
├── Dockerfile                   # Python 3.14 + uv + ffmpeg container image
├── LICENSE
├── README.md
├── compose.yaml                 # Canonical Docker Compose Specification file
├── pyproject.toml               # uv_build metadata, CLI entrypoint, pytest opts
├── uv.lock                      # Cross-platform dependency lockfile
├── docs/                        # Per-module architecture and operational guides
│   ├── architecture.md
│   ├── e2e-testing.md
│   ├── media-studio.md
│   ├── pdf-studio.md
│   ├── qaqc.md
│   ├── time-scheduler.md
│   └── youtube-queue.md
├── scripts/
│   ├── run.bat                  # Windows launcher delegating to `poe serve`
│   └── run_sandbox.bat          # Windows launcher delegating to `poe sandbox`
├── src/
│   └── toolkit_hub/
│       ├── __init__.py          # Exports create_app, AppConfig, TempSandboxWorkspace
│       ├── __main__.py          # `uv run python -m toolkit_hub` entrypoint
│       ├── app.py               # Flask Application Factory (`create_app`)
│       ├── cli.py               # HTTP server entrypoint (`toolkit-hub`, `--sandbox`)
│       ├── config.py            # Immutable `AppConfig`, `platformdirs`, OS user
│       ├── container.py         # Composition Root (`ServiceContainer`)
│       ├── sandbox.py           # Temp app-data builder and synthetic dummy seeder
│       ├── infra/               # DatabaseManager, MediaStorage, FFmpegAdapter
│       ├── hub/                 # Central landing Blueprint (`/`)
│       ├── youtube/             # QueueRepository, DownloadStrategies, Blueprint
│       ├── media_studio/        # MediaRepository, Partition/Merge Strategies
│       ├── pdf_studio/          # PdfRepository, Split Strategies, Stamp Builder
│       ├── scheduler/           # Timezone, ICS Builder, Zoom, SMTP Reports
│       ├── templates/           # Packaged Jinja2 HTML templates
│       └── static/              # Packaged CSS and JavaScript assets
└── tests/                       # Pytest test pyramid (tests-outside layout)
    ├── conftest.py              # Shared fixtures + auto-marker collection hook
    ├── unit/                    # Tier 1: Fast unit and isolated API tests (27)
    └── e2e/                     # Tiers 2-3: Live Werkzeug server + Playwright UI (10)
```

## Prerequisites

- **Python 3.14+** (pinned via `.python-version`)
- **[uv](https://docs.astral.sh/uv/)** (Python package and project manager)
- **Docker** (optional, for containerized deployment via `compose.yaml`)

## Quick Start (`uv`)

```bash
# 1. Enter the repository root
cd bck-ydjs04-toolkit_hub

# 2. Install runtime and development dependencies into .venv
uv sync

# 3. Start the web server (binds 0.0.0.0:5000 by default)
uv run poe serve
```

Alternative launch options are listed below.

- **Direct CLI or module** -- `uv run toolkit-hub` or `uv run python -m toolkit_hub`
- **Seeded temporary sandbox** -- `uv run poe sandbox` (provisions an isolated OS
  temp app-data directory seeded with synthetic MP4/MP3 media, multi-page PDFs,
  queue items, and schedules; cleans up on exit unless `--keep-sandbox` is
  passed)
- **Windows batch launchers** -- `scripts\run.bat` (`poe serve`) and
  `scripts\run_sandbox.bat` (`poe sandbox`), forwarding extra CLI flags via `%*`
- **Browser URL** -- `http://127.0.0.1:5000`

### User App-Data Storage (`platformdirs`)

Persistent user data (`toolkit_hub.db`, `downloads/`, `pdfs/`) and transient
export caches (`media_exports/`, `pdf_exports/`) are never written inside the
repository tree. Default paths follow OS standards via `platformdirs`
(`appname="toolkit-hub", appauthor=False`) and are printed on startup.

| Platform | Persistent Data Directory | Transient Export Cache Directory |
| --- | --- | --- |
| Windows | `%LOCALAPPDATA%\toolkit-hub` | `%LOCALAPPDATA%\toolkit-hub\Cache` |
| macOS | `~/Library/Application Support/toolkit-hub` | `~/Library/Caches/toolkit-hub` |
| Linux (XDG) | `$XDG_DATA_HOME/toolkit-hub` (`~/.local/share/...`) | `$XDG_CACHE_HOME/toolkit-hub` (`~/.cache/...`) |
| Docker | `/var/lib/toolkit-hub` (`toolkit-hub-data` volume) | `/var/cache/toolkit-hub` |

### Runtime Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `HOST` | `0.0.0.0` | Network interface bound by Flask |
| `PORT` | `5000` | TCP port exposed by Flask |
| `FLASK_DEBUG` | `1` | Enables Flask reloader (`0` in Docker) |
| `TOOLKIT_HUB_DATA_DIR` | OS `user_data_path` | Master root for DB, `downloads/`, and `pdfs/` |
| `TOOLKIT_HUB_CACHE_DIR` | OS `user_cache_path` | Master root for `media_exports/` and `pdf_exports/` |
| `TOOLKIT_HUB_DB_PATH` | `<data_dir>/toolkit_hub.db` | Override path for the SQLite database file |
| `TOOLKIT_HUB_DOWNLOADS_DIR` | `<data_dir>/downloads` | Override directory for staged local media |
| `TOOLKIT_HUB_PDFS_DIR` | `<data_dir>/pdfs` | Override directory for staged PDF files |

## Running Tests and Building Distributions

The verification suite is organized into three physical and marker-isolated
tiers (`unit`, `e2e_api`, `e2e_ui`) backed by PEP 735 dependency groups (`dev`
and `e2e`) and self-documenting **Poe the Poet** (`poe`) tasks in
[pyproject.toml](./pyproject.toml). See the
[E2E Testing Guide](./docs/e2e-testing.md) for full architecture details.

| Tier | Poe Task | Direct Pytest Command | Scope |
| --- | --- | --- | --- |
| Unit & API (27) | `uv run poe test` | `uv run pytest tests/unit` | Hermetic SQLite + adapter fakes |
| Live-Server E2E (6) | `uv run poe e2e-api` | `uv run pytest -m e2e_api` | Real FFmpeg, PDF, SQLite, temp app-data |
| Browser UI E2E (4) | `uv run poe e2e-ui` | `uv run pytest -m e2e_ui` | Headless Playwright Chromium/Chrome/Edge |
| All E2E (10) | `uv run poe e2e` | `uv run pytest tests/e2e` | Live-server API + browser UI suites |
| Full Pyramid (37) | `uv run poe test-all` | `uv run pytest` | Every test tier combined |

```bash
# Install dev + Playwright E2E dependencies (one-time setup for browser tests)
uv sync --group e2e

# Run individual tiers cleanly via Poe
uv run poe test
uv run poe e2e-api
uv run poe e2e-ui
uv run poe test-all

# Launch seeded temporary sandbox or build wheel distributions
uv run poe sandbox
uv run poe build
```

## Containerization (Docker Compose)

The root [Dockerfile](./Dockerfile) and [compose.yaml](./compose.yaml) package
Python 3.14, `uv`, `ffmpeg`, and `tzdata` while isolating persistent state in
the Docker named volume `toolkit-hub-data` mounted at `/var/lib/toolkit-hub`
and transient exports under `/var/cache/toolkit-hub`.

```bash
# Build and start the hub container in detached mode
docker compose up --build -d

# Stream container logs
docker compose logs -f

# Stop and remove the container
docker compose down
```

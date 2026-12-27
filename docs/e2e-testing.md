# End-to-End Testing and Temporary Sandbox Architecture (`docs/e2e-testing.md`)

This guide documents how **Toolkit Hub** implements isolated temporary
application-data sandboxing, offline synthetic fixture generation, live-server
**E2E** (**E**nd-to-**E**nd) automation, headless **Playwright** browser UI
testing, and positive **pytest** tier selection via **Poe the Poet** (`poe`).

## 1. Test Pyramid and Positive Marker Taxonomy

The test suite follows the official `pytest` tests-outside layout with
`--import-mode=importlib` and `--strict-markers` configured in
[pyproject.toml](../pyproject.toml). Physical directory boundaries separate
fast isolated tests from live-server end-to-end suites so every tier is
invoked by a single directory path, a single positive marker, or a
self-documenting `poe` task without negated boolean filter expressions.

```mermaid
flowchart TB
    subgraph runner["Developer and CI Entrypoints (pyproject.toml)"]
        Poe["uv run poe test | e2e-api | e2e-ui | e2e | test-all | sandbox"]
        Hook["tests/conftest.py :: pytest_collection_modifyitems"]
    end

    subgraph tier1["Tier 1 -- Unit and Isolated API (tests/unit/, marker: unit)"]
        Unit["27 tests -- tmp_path SQLite + FakeFFmpegAdapter + stub downloads"]
    end

    subgraph tier23["Tiers 2 and 3 -- Live-Server E2E (tests/e2e/, marker: e2e)"]
        Sandbox["TempSandboxWorkspace (OS temp appdata/ + cache/ + external_drop/)"]
        Server["Threaded Werkzeug HTTP Server (127.0.0.1:0)"]
        E2EApi["Tier 2 (e2e_api) -- test_fullstack_api.py (6 live HTTP + real binary tests)"]
        E2EUi["Tier 3 (e2e_ui) -- test_browser_ui.py (4 Playwright Chromium/Chrome/Edge tests)"]
    end

    Poe --> Hook
    Hook --> Unit
    Hook --> E2EApi
    Hook --> E2EUi
    E2EApi --> Server
    E2EUi --> Server
    Server --> Sandbox
```

### Automatic Directory-Based Markers (`tests/conftest.py`)

Rather than repeating `@pytest.mark.unit` or `@pytest.mark.e2e` across every
test file, `pytest_collection_modifyitems` in [tests/conftest.py](../tests/conftest.py)
inspects each collected item's `pathlib.Path` parts and applies positive
top-level markers automatically. Sub-tier modules declare only their leaf
positive marker (`e2e_api` or `e2e_ui`).

| Tier | Path | Positive Marker | Poe Task | Direct Pytest |
| --- | --- | --- | --- | --- |
| Unit & API | `tests/unit/` (27) | `unit` | `uv run poe test` | `uv run pytest tests/unit` |
| Live-Server E2E | `test_fullstack_api.py` (6) | `e2e_api` | `uv run poe e2e-api` | `uv run pytest -m e2e_api` |
| Browser UI E2E | `test_browser_ui.py` (4) | `e2e_ui` | `uv run poe e2e-ui` | `uv run pytest -m e2e_ui` |
| Full E2E | `tests/e2e/` (10) | `e2e` | `uv run poe e2e` | `uv run pytest tests/e2e` |
| Full Pyramid | `tests/` (37) | All | `uv run poe test-all` | `uv run pytest` |

> [!NOTE]
> Browser UI E2E tests (`e2e_ui`) require the PEP 735 `e2e` dependency group
> (`uv sync --group e2e`). When Playwright is absent in minimal environments,
> `pytest.importorskip("playwright.sync_api")` skips `e2e_ui` cleanly while
> all 27 `unit` tests and all 6 `e2e_api` live-server tests still execute.

## 2. Temporary App-Data Sandbox and Dummy Data Seeder

Both automated E2E tests and interactive manual sandbox launches share a single
zero-test-dependency seeder in [sandbox.py](../src/toolkit_hub/sandbox.py).
All runtime artifacts are created under an isolated OS temporary directory
(`tempfile.mkdtemp(prefix="toolkit-hub-sandbox-")`), leaving both the Git
repository working tree and the user's real `%LOCALAPPDATA%\toolkit-hub`
(or macOS/XDG equivalent) completely untouched.

### Provisioned Temp Directory Structure

```text
<os-temp>/toolkit-hub-sandbox-<random>/
├── appdata/
│   ├── toolkit_hub.db           # Seeded 7-table SQLite database
│   ├── downloads/               # Synthetic MP4 and MP3 media clips
│   └── pdfs/                    # Synthetic multi-page ReportLab PDFs
├── cache/
│   ├── media_exports/           # Transient FFmpeg split and merge outputs
│   └── pdf_exports/             # Transient PDF split, merge, stamp, and ZIP outputs
└── external_drop/
    ├── external_sample.mp4      # Un-staged video for disk-path staging checks
    └── external_doc.pdf         # Un-staged PDF for disk-path staging checks
```

### Offline Synthetic Artifact Inventory (`SandboxSeedManifest`)

Every dummy file and database row is synthesized deterministically offline
using packages already present in runtime dependencies (`imageio-ffmpeg`
FFmpeg 7.1 and `reportlab`) with zero network calls and zero personal data.

| Domain | Seeded Items | Synthesis | Coverage |
| --- | --- | --- | --- |
| Videos | `demo_clip_a.mp4` (4s), `demo_clip_b.mp4` (3s) | FFmpeg 320x240 H.264/AAC | Probe, thumb, 206, Tier-1 |
| HD Video | `demo_clip_hd.mp4` (2s) | FFmpeg `lavfi` 640x360 H.264/AAC | Tier-2 mixed-res merge |
| Audio | `demo_audio_a.mp3` (4s), `demo_audio_b.mp3` (2s) | FFmpeg 48 kHz MP3 128k | Probe, split, concat merge |
| PDFs | `packet_alpha.pdf` (5p), `packet_beta.pdf` (2p) | ReportLab multi-page PDF | Split, ZIP, merge, stamp |
| Drop | `external_sample.mp4`, `external_doc.pdf` | Un-staged sibling files | Disk staging and delete |
| SQLite | 2 queue, 2 students, 3 sessions, 1 cut | RFC 2606 `@example.com`, IANA TZ | Timeline, privacy, 428 |

### Launching an Interactive Sandbox

For manual exploratory testing or demonstrations against seeded temporary data
without touching real OS user data, launch the sandbox CLI directly.

```bash
# Start a seeded temporary sandbox (auto-deletes temp dir on Ctrl+C)
uv run poe sandbox

# Or invoke the CLI directly and retain the temp folder after shutdown
uv run toolkit-hub --sandbox --keep-sandbox
```

On Windows, [scripts/run_sandbox.bat](../scripts/run_sandbox.bat) launches the
same sandbox workflow. Werkzeug's reloader is automatically disabled in
sandbox mode (`use_reloader=False`) so `TempSandboxWorkspace.__exit__` cleans
up the temporary directory deterministically on shutdown.

## 3. Live Werkzeug Server and Hermetic Boundary

The module-scoped `live_server` fixture in
[tests/e2e/conftest.py](../tests/e2e/conftest.py) provisions the application
under production-identical configuration:

1. **Environment Isolation** -- Saves existing `TOOLKIT_HUB_*` environment
   variables, exports `TOOLKIT_HUB_DATA_DIR` and `TOOLKIT_HUB_CACHE_DIR`
   pointing to the `TempSandboxWorkspace` roots, and constructs configuration
   through real `AppConfig.from_env()`.
2. **Real Internal Subsystems** -- Uses real `DatabaseManager` (SQLite), real
   `FFmpegAdapter` (bundled FFmpeg 7.1), real `PyPdfEngineAdapter` (`pypdf`,
   `Pillow`, `ReportLab`), and real `MediaStorage` / `PdfStorage`.
3. **Offline Network Boundary** -- Injects only
   `_OfflineDeterministicTitleExtractor` at the `ServiceContainer` composition
   root so adding YouTube queue URLs never stalls on outbound network calls.
4. **Threaded Ephemeral Server** -- Starts
   `werkzeug.serving.make_server("127.0.0.1", 0, app, threaded=True)` in a
   daemon thread. Binding port `0` lets the OS allocate a free loopback port,
   preventing collisions with any developer server listening on port `5000`,
   while `threaded=True` prevents deadlocks during concurrent AJAX fetches.
5. **Deterministic Teardown** -- Calls `server.shutdown()`, joins the server
   thread, removes the temp directory tree, and restores all prior environment
   variables in a `finally` block.

## 4. Playwright Browser Automation Harness

Browser UI tests in [tests/e2e/test_browser_ui.py](../tests/e2e/test_browser_ui.py)
exercise real DOM rendering, JavaScript `fetch()` lifecycles, Bootstrap tab
transitions, context-menu interactions, and dynamic file downloads.

- **PEP 735 Dependency Isolation** -- `playwright>=1.50.0` lives in
  `[dependency-groups] e2e` so production Docker builds (`uv sync --frozen --no-dev`)
  and standard unit installs remain minimal.
- **Browser Channel Cascade** -- `_launch_available_chromium()` resolves a
  browser automatically in priority order: explicit `E2E_BROWSER_CHANNEL`
  environment override, Playwright bundled Chromium, installed Google Chrome
  (`channel="chrome"`), and installed Microsoft Edge (`channel="msedge"`). On
  minimal CI images without a browser installed, run
  `uv run --group e2e playwright install --with-deps chromium`.
- **Per-Test Context Isolation and Strict Runtime Guards** -- The `e2e_page`
  fixture opens a fresh `BrowserContext` (`1440x900`) per test so
  `localStorage` and cookies never leak across cases. Event listeners capture
  every uncaught `pageerror` and every local server HTTP `5xx` response,
  failing the test immediately if any frontend exception or server error occurs.
- **Visible Debugging** -- Run `uv run poe e2e-ui-headed` (or set
  `E2E_HEADED=1`) to watch browser interactions live.

## 5. E2E Verification Case Reference

| Case ID | Marker | Test Scope | Key End-to-End Assertions |
| --- | --- | --- | --- |
| TC-E2E-01 | `e2e_api` | Temp App-Data & Restart | Writes stay in temp root; fresh `create_app()` keeps state |
| TC-E2E-02 | `e2e_api` | FFmpeg Probe & Partition | Probes 320x240/4s, JPEG thumb, HTTP 206 Range, cache split |
| TC-E2E-03 | `e2e_api` | FFmpeg 3-Mode Merge | Tier-1 lossless (~7s), Tier-2 mixed (~6s), MP3 (~6s) merge |
| TC-E2E-04 | `e2e_api` | PDF Full Lifecycle | Disk stage, split+ZIP `[1,2,2]`, 7p merge, stamp, delete |
| TC-E2E-05 | `e2e_api` | Scheduler Privacy & 428 | Local-TZ ICS & HTML omit internal notes; missing creds 428 |
| TC-E2E-06 | `e2e_api` | YouTube Queue Live CRUD | Live `POST`, `PATCH` archive/restore, `/api/export`, `DELETE` |
| TC-E2E-07 | `e2e_ui` | Hub Navigation & Badges | Badges match seeds (`2`, `5`, `2`, `3`); 6 routes 0 errors |
| TC-E2E-08 | `e2e_ui` | Media Studio UI | Click partition + right-click merge emit real output links |
| TC-E2E-09 | `e2e_ui` | PDF Studio UI | Split+ZIP, merge, live stamp (`naturalWidth > 0`), endorse |
| TC-E2E-10 | `e2e_ui` | Scheduler & Token Modal | Student form, HTML preview, and guided SQLite token modal |

## 6. Clean Command Reference

```bash
# List all configured Poe tasks with descriptions
uv run poe --help

# One-time sync including Playwright for browser UI E2E tests
uv sync --group e2e

# Tier 1: Fast unit and isolated API suite (27 tests)
uv run poe test

# Tier 2: Full-stack live-server E2E (6 tests, no browser required)
uv run poe e2e-api

# Tier 3: Headless Playwright browser UI E2E (4 tests)
uv run poe e2e-ui

# Tier 3 (Debug): Visible browser window playback
uv run poe e2e-ui-headed

# All E2E tests (Tiers 2 + 3, 10 tests)
uv run poe e2e

# Complete test pyramid (all 37 tests)
uv run poe test-all
```

---

[Return to README.md](../README.md) | [QA/QC Matrix](./qaqc.md)

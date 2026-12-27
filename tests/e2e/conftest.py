from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Iterator

import pytest
from flask import Flask
from werkzeug.serving import make_server

from toolkit_hub.app import create_app
from toolkit_hub.config import AppConfig
from toolkit_hub.container import ServiceContainer
from toolkit_hub.sandbox import SandboxSeedManifest, TempSandboxWorkspace, seed_sandbox_workspace


class _OfflineDeterministicTitleExtractor:
    """Fast deterministic title extractor preventing outbound YouTube network calls in E2E."""

    def extract_title(self, youtube_url: str) -> str:
        slug = (youtube_url or "video").rstrip("/").split("/")[-1].split("=")[-1]
        return f"E2E Title ({slug})"


@dataclass(frozen=True)
class LiveServerContext:
    """Handle exposing the running live HTTP server, temp workspace, and seed manifest."""

    base_url: str
    workspace: TempSandboxWorkspace
    manifest: SandboxSeedManifest
    container: ServiceContainer
    app: Flask


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServerContext]:
    """Start a threaded Werkzeug HTTP server wired to an isolated seeded temp app-data workspace.

    Exercises real AppConfig.from_env() resolution via TOOLKIT_HUB_DATA_DIR and
    TOOLKIT_HUB_CACHE_DIR, real SQLite persistence, real bundled FFmpeg 7.1,
    and real pypdf/Pillow/ReportLab engines while never touching the user's real
    OS app-data directory or the Git repository working tree.
    """
    env_keys = (
        "TOOLKIT_HUB_DATA_DIR",
        "TOOLKIT_HUB_CACHE_DIR",
        "TOOLKIT_HUB_DB_PATH",
        "TOOLKIT_HUB_DOWNLOADS_DIR",
        "TOOLKIT_HUB_PDFS_DIR",
    )
    previous_env = {k: os.environ.get(k) for k in env_keys}

    with TempSandboxWorkspace(prefix="toolkit-hub-e2e-") as workspace:
        try:
            for k in env_keys:
                os.environ.pop(k, None)
            os.environ["TOOLKIT_HUB_DATA_DIR"] = str(workspace.data_dir)
            os.environ["TOOLKIT_HUB_CACHE_DIR"] = str(workspace.cache_dir)

            resolved_cfg = AppConfig.from_env()
            container = ServiceContainer.build(
                config=resolved_cfg,
                title_extractor=_OfflineDeterministicTitleExtractor(),
            )
            manifest = seed_sandbox_workspace(
                container,
                external_drop_dir=workspace.external_drop_dir,
            )
            app = create_app(container=container)

            # [Threaded Live Server] Port 0 allocates a free ephemeral loopback port safely
            server = make_server("127.0.0.1", 0, app, threaded=True)
            host, port = server.server_address
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            try:
                yield LiveServerContext(
                    base_url=f"http://{host}:{port}",
                    workspace=workspace,
                    manifest=manifest,
                    container=container,
                    app=app,
                )
            finally:
                server.shutdown()
                thread.join(timeout=5)
        finally:
            for k, val in previous_env.items():
                if val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = val


def _launch_available_chromium(playwright_obj):
    """Launch Playwright Chromium, falling back cleanly to installed Chrome or Edge channels."""
    headless = os.environ.get("E2E_HEADED", "0").strip().lower() not in ("1", "true", "yes")
    preferred_channel = os.environ.get("E2E_BROWSER_CHANNEL", "").strip()

    candidates: list[dict] = []
    if preferred_channel:
        candidates.append({"headless": headless, "channel": preferred_channel})
    else:
        candidates.extend(
            [
                {"headless": headless},
                {"headless": headless, "channel": "chrome"},
                {"headless": headless, "channel": "msedge"},
            ]
        )

    errors: list[str] = []
    for kwargs in candidates:
        try:
            return playwright_obj.chromium.launch(**kwargs)
        except Exception as exc:
            errors.append(f"{kwargs}: {exc}")

    pytest.skip(
        "No Chromium, Chrome, or Edge browser binary is available for browser E2E tests. "
        "Run 'uv run --group e2e playwright install chromium' to install bundled Chromium. "
        f"Attempts: {' | '.join(errors[:2])}"
    )


@pytest.fixture(scope="module")
def e2e_browser():
    """Provide a module-scoped Playwright Chromium browser instance."""
    sync_api = pytest.importorskip(
        "playwright.sync_api",
        reason="Playwright is not installed; run 'uv sync --group e2e' then 'uv run poe e2e-ui'.",
    )
    with sync_api.sync_playwright() as p:
        browser = _launch_available_chromium(p)
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture()
def e2e_page(e2e_browser, live_server: LiveServerContext):
    """Provide an isolated Playwright Page per test and assert zero uncaught runtime JS errors."""
    context = e2e_browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    page.set_default_timeout(15000)

    page_errors: list[str] = []
    local_http_5xx: list[str] = []

    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.on(
        "response",
        lambda resp: local_http_5xx.append(f"{resp.status} {resp.url}")
        if resp.url.startswith(live_server.base_url) and resp.status >= 500
        else None,
    )

    try:
        yield page
    finally:
        context.close()

    assert not page_errors, f"Uncaught browser pageerror(s): {page_errors}"
    assert not local_http_5xx, f"Local server returned HTTP 5xx during browser E2E: {local_http_5xx}"

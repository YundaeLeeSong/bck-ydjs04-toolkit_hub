from __future__ import annotations

from pathlib import Path

from toolkit_hub import AppConfig, create_app


def test_application_factory_creates_isolated_instances(tmp_path: Path):
    """Two create_app() calls with distinct configs maintain completely separate databases."""
    cfg_a = AppConfig(
        db_path=tmp_path / "a.db",
        downloads_dir=tmp_path / "dl_a",
        exports_dir=tmp_path / "dl_a" / ".exports",
        testing=True,
    )
    cfg_b = AppConfig(
        db_path=tmp_path / "b.db",
        downloads_dir=tmp_path / "dl_b",
        exports_dir=tmp_path / "dl_b" / ".exports",
        testing=True,
    )
    app_a = create_app(cfg_a)
    app_b = create_app(cfg_b)

    app_a.extensions["toolkit_hub"].queue_repo.add_item("https://example.com/1", "A", "mp4")
    assert len(app_a.extensions["toolkit_hub"].queue_repo.list_items()) == 1
    assert len(app_b.extensions["toolkit_hub"].queue_repo.list_items()) == 0


def test_all_page_and_static_routes_render_ok(client):
    """All HTML page routes and packaged static assets return HTTP 200."""
    for path in (
        "/",
        "/youtube",
        "/studio",
        "/studio/partition",
        "/studio/merge",
        "/pdf",
        "/pdf/studio",
        "/scheduler",
        "/scheduler/sessions",
        "/scheduler/students",
        "/static/css/style.css",
        "/static/js/app.js",
        "/static/js/pdf_studio.js",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, f"Expected 200 for {path}, got {resp.status_code}"


def test_all_domain_blueprints_are_registered(app):
    """Flask registers hub, youtube, media_studio, pdf_studio, and scheduler Blueprints."""
    assert {"hub", "youtube", "media_studio", "pdf_studio", "scheduler"}.issubset(
        set(app.blueprints.keys())
    )

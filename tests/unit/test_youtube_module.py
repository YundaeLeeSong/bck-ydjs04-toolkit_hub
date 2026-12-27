from __future__ import annotations

import pytest

from toolkit_hub.youtube.strategies import DownloadStrategy, DownloadStrategyRegistry


class _CustomWebmStrategy(DownloadStrategy):
    format_key = "webm"

    def download(self, youtube_url: str, output_dir: str, ffmpeg_path: str) -> str:
        return f"{output_dir}/custom.webm"


def test_download_strategy_registry_resolves_and_extends():
    """DownloadStrategyRegistry resolves defaults and supports OCP registration."""
    registry = DownloadStrategyRegistry()
    assert registry.supported_formats == ("m4a", "mp3", "mp4")
    assert registry.get("MP4").format_key == "mp4"

    registry.register(_CustomWebmStrategy())
    assert registry.get("webm").format_key == "webm"

    with pytest.raises(ValueError):
        registry.get("avi")


def test_youtube_service_download_registers_media_lineage(container):
    """Completed download marks queue completed and links media_objects via source_queue_id (TC-07)."""
    created = container.youtube_service.enqueue("https://youtu.be/demo123", "mp4")
    item_id = created["id"]
    assert created["queue_uid"].startswith("que_")

    assert container.youtube_service.execute_download(item_id) is True

    queue_item = container.queue_repo.get_item(item_id)
    assert queue_item["status"] == "completed"
    assert queue_item["file_path"].endswith("downloaded_sample.mp4")

    media_obj = container.media_repo.get("downloaded_sample.mp4")
    assert media_obj is not None
    assert media_obj["source_type"] == "youtube_queue"
    assert media_obj["source_queue_id"] == item_id


def test_youtube_http_crud_bulk_and_export(client):
    """All YouTube REST endpoints handle CRUD, bulk actions, reset, and text export."""
    assert client.post("/api/queue", json={}).status_code == 400

    res = client.post("/api/queue", json={"url": "https://youtu.be/vid1", "format_choice": "mp3"})
    assert res.status_code == 201
    item_id = res.get_json()["id"]

    active = client.get("/api/queue").get_json()
    assert len(active) == 1
    assert active[0]["format_choice"] == "mp3"

    assert client.patch(f"/api/queue/{item_id}", json={"format_choice": "m4a", "is_archived": 1}).status_code == 200
    assert len(client.get("/api/queue").get_json()) == 0
    assert len(client.get("/api/queue?archived=true").get_json()) == 1

    assert client.post("/api/bulk", json={"action": "unarchive", "item_ids": [item_id]}).status_code == 200
    assert len(client.get("/api/queue").get_json()) == 1

    assert client.post(f"/api/queue/{item_id}/reset").status_code == 200
    export_resp = client.get("/api/export")
    assert export_resp.status_code == 200
    assert "https://youtu.be/vid1 - Sample Video Title" in export_resp.get_data(as_text=True)

    assert client.delete(f"/api/queue/{item_id}").status_code == 200
    assert client.get("/api/queue").get_json() == []


def test_youtube_download_failure_sets_error_and_rejects_completed_restart(
    app_config,
    fake_ffmpeg,
    download_strategy_factory,
    title_extractor_factory,
):
    """Failed strategy transitions status to error; completed items reject /api/download."""
    from toolkit_hub.app import create_app
    from toolkit_hub.container import ServiceContainer
    from toolkit_hub.youtube.strategies import DownloadStrategyRegistry

    failing_registry = DownloadStrategyRegistry(
        [download_strategy_factory("mp4", fail=True), download_strategy_factory("mp3", fail=False)]
    )
    wired = ServiceContainer.build(
        config=app_config,
        ffmpeg=fake_ffmpeg,
        download_registry=failing_registry,
        title_extractor=title_extractor_factory("Fail Test"),
    )
    item = wired.youtube_service.enqueue("https://youtu.be/bad", "mp4")
    assert wired.youtube_service.execute_download(item["id"]) is False
    assert wired.queue_repo.get_item(item["id"])["status"] == "error"

    ok_item = wired.youtube_service.enqueue("https://youtu.be/good", "mp3")
    assert wired.youtube_service.execute_download(ok_item["id"]) is True
    client = create_app(container=wired).test_client()
    assert client.post(f"/api/download/{ok_item['id']}").status_code == 400

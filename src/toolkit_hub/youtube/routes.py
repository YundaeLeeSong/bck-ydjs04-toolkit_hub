from __future__ import annotations

from flask import Blueprint, Response, current_app, jsonify, render_template, request

from .service import YouTubeQueueService

# [1] Blueprint Pattern: group YouTube Queue page and REST routes into a thin HTTP layer
youtube_bp = Blueprint("youtube", __name__)


def _service() -> YouTubeQueueService:
    """Resolve the YouTubeQueueService instance from the current Flask app container."""
    return current_app.extensions["toolkit_hub"].youtube_service


@youtube_bp.route("/youtube", methods=["GET"])
def youtube_page() -> str:
    """Render the dedicated YouTube URL Queue page."""
    return render_template("youtube.html", active_page="youtube")


@youtube_bp.route("/api/queue", methods=["GET"])
def get_queue():
    """Return active or archived YouTube queue items as JSON."""
    include_archived = request.args.get("archived", "false").lower() == "true"
    return jsonify(_service().list_queue(include_archived=include_archived))


@youtube_bp.route("/api/queue", methods=["POST"])
def add_to_queue():
    """Add a new YouTube URL to the persistent download queue."""
    data = request.json or {}
    url = data.get("url")
    format_choice = data.get("format_choice", "mp4")
    try:
        created = _service().enqueue(url=url, format_choice=format_choice)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"success": True, **created}), 201


@youtube_bp.route("/api/queue/<int:item_id>", methods=["PATCH"])
def update_queue_item(item_id: int):
    """Update format choice or archive state on a queue record."""
    data = request.json or {}
    _service().update_item(
        item_id,
        format_choice=data["format_choice"] if "format_choice" in data else None,
        is_archived=data["is_archived"] if "is_archived" in data else None,
    )
    return jsonify({"success": True})


@youtube_bp.route("/api/queue/<int:item_id>", methods=["DELETE"])
def delete_queue_item(item_id: int):
    """Remove a queue item permanently."""
    _service().delete_item(item_id)
    return jsonify({"success": True})


@youtube_bp.route("/api/queue/<int:item_id>/reset", methods=["POST"])
def reset_queue_item(item_id: int):
    """Reset a queue item back to pending state."""
    _service().reset_item(item_id)
    return jsonify({"success": True})


@youtube_bp.route("/api/download/<int:item_id>", methods=["POST"])
def start_download(item_id: int):
    """Dispatch an asynchronous background download for an eligible queue item."""
    if _service().start_download_async(item_id):
        return jsonify({"success": True, "message": "Download started"})
    return jsonify({"error": "Cannot start download"}), 400


@youtube_bp.route("/api/bulk", methods=["POST"])
def bulk_action():
    """Execute a bulk queue action across selected item IDs."""
    data = request.json or {}
    action = data.get("action")
    item_ids = data.get("item_ids", [])
    try:
        _service().bulk_action(action, item_ids)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"success": True, "message": f"Bulk {action} processed"})


@youtube_bp.route("/api/export", methods=["GET"])
def export_urls():
    """Download all queued YouTube URLs and titles as a plain-text attachment."""
    return Response(
        _service().build_export_text(),
        mimetype="text/plain",
        headers={"Content-disposition": "attachment; filename=youtube_queue_export.txt"},
    )

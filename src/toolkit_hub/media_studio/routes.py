from __future__ import annotations

from flask import (
    Blueprint,
    Response,
    current_app,
    jsonify,
    render_template,
    request,
    send_from_directory,
)

from .service import MediaStudioService

# [1] Blueprint Pattern: isolate Local Media Studio pages and REST endpoints
media_bp = Blueprint("media_studio", __name__)


def _service() -> MediaStudioService:
    """Resolve the MediaStudioService instance from the current Flask app container."""
    return current_app.extensions["toolkit_hub"].media_service


@media_bp.route("/studio", methods=["GET"])
@media_bp.route("/studio/partition", methods=["GET"])
def studio_page() -> str:
    """Render the Local Media Studio Partition page."""
    return render_template("studio.html", active_page="studio_partition")


@media_bp.route("/studio/merge", methods=["GET"])
def studio_merge_page() -> str:
    """Render the Local Media Studio Merge page."""
    return render_template("merge.html", active_page="studio_merge")


@media_bp.route("/api/files", methods=["GET"])
@media_bp.route("/api/media", methods=["GET"])
def get_local_files():
    """Sync downloads/ with SQLite and return all active staged media objects."""
    return jsonify(_service().sync_and_list_media())


@media_bp.route("/api/media/<path:identifier>", methods=["GET"])
def get_single_media_object(identifier: str):
    """Retrieve one persisted media object by id, media_uid, or filename."""
    media_obj = _service().get_media(identifier)
    if not media_obj:
        return jsonify({"error": "Media object not found"}), 404
    return jsonify(media_obj)


@media_bp.route("/api/media/<path:identifier>/state", methods=["PUT", "PATCH"])
def save_media_object_state(identifier: str):
    """Persist target filename, stage_all_flag, and partition cut points."""
    data = request.json or {}
    updated = _service().save_work_state(
        identifier=identifier,
        target_filename=data.get("target_filename"),
        stage_all_flag=data.get("stage_all_flag"),
        partition_points=data.get("partition_points"),
    )
    if not updated:
        return jsonify({"error": "Media object not found"}), 404
    return jsonify({"success": True, "media_object": updated})


@media_bp.route("/api/files/<path:filename>/thumbnail", methods=["GET"])
def get_local_file_thumbnail(filename: str):
    """Serve an extracted JPEG thumbnail frame for a staged video file."""
    jpeg_bytes = _service().extract_thumbnail(filename)
    if not jpeg_bytes:
        return jsonify({"error": "Thumbnail not available for this media type"}), 404
    return Response(jpeg_bytes, mimetype="image/jpeg")


@media_bp.route("/api/files/stage", methods=["POST"])
@media_bp.route("/api/media", methods=["POST"])
def stage_local_files():
    """Stage uploaded files or a local disk path into downloads/ and register in SQLite."""
    try:
        staged_names: list[str] = []
        staged_objects: list[dict] = []
        if request.files:
            staged_names, staged_objects = _service().stage_uploads(request.files.getlist("files"))
        elif request.is_json:
            data = request.json or {}
            staged_names, staged_objects = _service().stage_local_path(data.get("path", ""))

        if not staged_names:
            return jsonify({"error": "No valid media files provided to stage"}), 400
        return (
            jsonify(
                {
                    "success": True,
                    "staged": staged_names,
                    "media_objects": staged_objects,
                    "message": f"Staged and registered {len(staged_names)} media object(s)",
                }
            ),
            201,
        )
    except (ValueError, FileNotFoundError) as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"Failed to stage media {exc}"}), 500


@media_bp.route("/api/files/<path:filename>/download", methods=["GET"])
def download_local_file(filename: str):
    """Download a staged or transiently exported media file as an attachment."""
    if not filename or "/" in filename or "\\" in filename:
        return jsonify({"error": "Invalid filename"}), 400
    resolved = _service().resolve_download_target(filename)
    if not resolved:
        return jsonify({"error": "File not found"}), 404
    parent_dir, target = resolved
    return send_from_directory(str(parent_dir), target.name, as_attachment=True)


@media_bp.route("/api/files/<path:filename>/stream", methods=["GET"])
def stream_local_file(filename: str):
    """Stream a staged media file inline with HTTP Range support."""
    resolved = _service().resolve_stream_target(filename)
    if not resolved:
        return jsonify({"error": "File not found"}), 404
    parent_dir, target = resolved
    return send_from_directory(str(parent_dir), target.name, as_attachment=False, conditional=True)


@media_bp.route("/api/files/<path:filename>", methods=["DELETE"])
@media_bp.route("/api/media/<path:filename>", methods=["DELETE"])
def delete_local_file(filename: str):
    """Delete a media file from disk and its record from SQLite."""
    try:
        removed = _service().delete_media(filename)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500
    if not removed:
        return jsonify({"error": "Media object not found"}), 404
    return jsonify({"success": True})


@media_bp.route("/api/split", methods=["POST"])
def split_local_media():
    """Partition a staged media file at specified timestamps via FFmpeg."""
    data = request.json or {}
    try:
        payload = _service().partition_media(
            filename=data.get("filename", ""),
            timestamps=data.get("timestamps", []),
            target_filename=data.get("target_filename", ""),
            stage_output=bool(data.get("stage_output", False)),
        )
        return jsonify(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"FFmpeg partition error {exc}"}), 500


@media_bp.route("/api/merge", methods=["POST"])
def merge_local_media():
    """Merge two or more same-type staged media files in sequence via FFmpeg."""
    data = request.json or {}
    try:
        payload = _service().merge_media(
            filenames=data.get("filenames", []),
            target_filename=data.get("target_filename", ""),
            stage_output=bool(data.get("stage_output", False)),
        )
        return jsonify(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"FFmpeg merge error {exc}"}), 500

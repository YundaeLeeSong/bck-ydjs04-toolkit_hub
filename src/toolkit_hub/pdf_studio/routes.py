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

from .service import PdfStudioService

# [1] Blueprint Pattern: group PDF Studio page and REST endpoints into a thin HTTP layer
pdf_bp = Blueprint("pdf_studio", __name__)


def _service() -> PdfStudioService:
    """Resolve the PdfStudioService facade from the current Flask app container."""
    return current_app.extensions["toolkit_hub"].pdf_service


@pdf_bp.route("/pdf", methods=["GET"])
@pdf_bp.route("/pdf/studio", methods=["GET"])
def pdf_studio_page() -> str:
    """Render the unified PDF Studio dashboard (Split, Merge, and Endorse)."""
    return render_template("pdf_studio.html", active_page="pdf_studio")


@pdf_bp.route("/api/pdf/files", methods=["GET"])
def api_list_pdfs():
    """Sync staged PDF workspace with SQLite and list all active PDF documents."""
    return jsonify(_service().sync_and_list())


@pdf_bp.route("/api/pdf/stage", methods=["POST"])
def api_stage_pdfs():
    """Stage uploaded PDF files or a local disk path into the PDF workspace."""
    try:
        staged_names: list[str] = []
        staged_docs: list[dict] = []
        if request.files:
            staged_names, staged_docs = _service().stage_uploads(request.files.getlist("files"))
        elif request.is_json:
            data = request.json or {}
            staged_names, staged_docs = _service().stage_local_path(data.get("path", ""))

        if not staged_names:
            return jsonify({"error": "No valid PDF files provided to stage"}), 400
        return (
            jsonify(
                {
                    "success": True,
                    "staged": staged_names,
                    "documents": staged_docs,
                    "message": f"Staged {len(staged_names)} PDF document(s)",
                }
            ),
            201,
        )
    except (ValueError, FileNotFoundError) as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"Failed to stage PDF: {exc}"}), 500


@pdf_bp.route("/api/pdf/files/<path:filename>/view", methods=["GET"])
def api_view_pdf(filename: str):
    """Serve a staged PDF inline for in-browser preview."""
    resolved = _service().resolve_view_target(filename)
    if not resolved:
        return jsonify({"error": "PDF file not found"}), 404
    parent_dir, target = resolved
    return send_from_directory(str(parent_dir), target.name, as_attachment=False, mimetype="application/pdf")


@pdf_bp.route("/api/pdf/files/<path:filename>/download", methods=["GET"])
def api_download_pdf(filename: str):
    """Download a staged or exported PDF or ZIP archive as a file attachment."""
    if not filename or "/" in filename or "\\" in filename:
        return jsonify({"error": "Invalid filename"}), 400
    resolved = _service().resolve_download_target(filename)
    if not resolved:
        return jsonify({"error": "File not found"}), 404
    parent_dir, target = resolved
    return send_from_directory(str(parent_dir), target.name, as_attachment=True)


@pdf_bp.route("/api/pdf/files/<path:identifier>", methods=["DELETE"])
def api_delete_pdf(identifier: str):
    """Remove a PDF document from disk and SQLite."""
    if not _service().delete_pdf(identifier):
        return jsonify({"error": "PDF document not found"}), 404
    return jsonify({"success": True})


@pdf_bp.route("/api/pdf/split", methods=["POST"])
def api_split_pdf():
    """Split a staged PDF using CutPointSplitStrategy or PageRangeSplitStrategy."""
    data = request.json or {}
    try:
        payload = _service().split_pdf(
            filename=data.get("filename", ""),
            mode=data.get("mode", "cut_points"),
            spec=data,
            target_filename=data.get("target_filename", ""),
            stage_output=bool(data.get("stage_output", False)),
        )
        return jsonify(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"PDF split error: {exc}"}), 500


@pdf_bp.route("/api/pdf/merge", methods=["POST"])
def api_merge_pdfs():
    """Merge two or more staged PDFs in sequence."""
    data = request.json or {}
    try:
        payload = _service().merge_pdfs(
            filenames=data.get("filenames", []),
            target_filename=data.get("target_filename", ""),
            stage_output=bool(data.get("stage_output", False)),
        )
        return jsonify(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"PDF merge error: {exc}"}), 500


@pdf_bp.route("/api/pdf/stamp-preview", methods=["GET"])
def api_stamp_preview():
    """Render a live transparent PNG preview of the circular endorsement stamp."""
    text = request.args.get("text", "ENDORSED")
    color = request.args.get("color", "red")
    try:
        rotation = int(request.args.get("rotation", "-25") or -25)
    except ValueError:
        rotation = -25
    png_bytes = _service().render_stamp_preview(text=text, color=color, rotation=rotation)
    return Response(png_bytes, mimetype="image/png")


@pdf_bp.route("/api/pdf/endorse", methods=["POST"])
def api_endorse_pdfs():
    """Apply a circular endorsement stamp overlay to one or more staged PDFs."""
    data = request.json or {}
    try:
        payload = _service().endorse_pdfs(
            filenames=data.get("filenames", []),
            stamp_text=data.get("stamp_text", ""),
            color=data.get("color", "red"),
            rotation=int(data.get("rotation", -25) if data.get("rotation") is not None else -25),
            margin_inch=float(data.get("margin_inch", 0.15) if data.get("margin_inch") is not None else 0.15),
            stamp_scale=float(data.get("stamp_scale", 0.8) if data.get("stamp_scale") is not None else 0.8),
            page_scope=data.get("page_scope", "all"),
            custom_pages=data.get("custom_pages", ""),
            stage_output=bool(data.get("stage_output", False)),
        )
        return jsonify(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"PDF endorse error: {exc}"}), 500

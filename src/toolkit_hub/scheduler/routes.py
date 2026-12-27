from __future__ import annotations

from flask import Blueprint, Response, current_app, jsonify, render_template, request

from .service import SchedulerService

# [1] Blueprint Pattern: group Time & Schedule Manager pages and REST endpoints
scheduler_bp = Blueprint("scheduler", __name__)


def _service() -> SchedulerService:
    """Resolve the SchedulerService facade from the current Flask app container."""
    return current_app.extensions["toolkit_hub"].scheduler_service


@scheduler_bp.route("/scheduler", methods=["GET"])
@scheduler_bp.route("/scheduler/sessions", methods=["GET"])
def scheduler_sessions_page() -> str:
    """Render the Schedules, Local-TZ ICS & Zoom page."""
    return render_template("scheduler.html", active_page="scheduler_sessions")


@scheduler_bp.route("/scheduler/students", methods=["GET"])
def scheduler_students_page() -> str:
    """Render the Students Directory & HTML Email Reports page."""
    return render_template("students.html", active_page="scheduler_students")


@scheduler_bp.route("/api/scheduler/tokens", methods=["GET"])
def api_get_tokens():
    """List persisted API tokens with optional secret masking."""
    mask = request.args.get("mask", "true").lower() != "false"
    return jsonify(_service().tokens.list_tokens(mask_secrets=mask))


@scheduler_bp.route("/api/scheduler/tokens/status", methods=["GET"])
def api_get_token_status():
    """Return Zoom OAuth and Gmail SMTP credential readiness status."""
    mask = request.args.get("mask", "true").lower() != "false"
    return jsonify(_service().tokens.get_readiness_status(mask_secrets=mask))


@scheduler_bp.route("/api/scheduler/tokens/reset", methods=["POST"])
def api_reset_tokens_to_defaults():
    """Clear sensitive tokens while preserving catalog trivial defaults."""
    data = request.json or {}
    readiness = _service().tokens.reset_to_defaults(service_name=data.get("service_name"))
    return jsonify(
        {
            "success": True,
            "readiness": readiness,
            "tokens": readiness["tokens"],
            "message": "Sensitive tokens cleared in SQLite while keeping trivial default values",
        }
    )


@scheduler_bp.route("/api/scheduler/tokens", methods=["POST", "PUT"])
def api_upsert_tokens():
    """Persist one or multiple API tokens in SQLite."""
    data = request.json or {}
    svc = _service()
    try:
        if "tokens" in data and isinstance(data["tokens"], dict):
            svc.tokens.upsert_bulk(data["tokens"])
            readiness = svc.tokens.get_readiness_status(mask_secrets=True)
            return jsonify(
                {
                    "success": True,
                    "tokens": readiness["tokens"],
                    "readiness": readiness,
                    "message": "API tokens and credentials persisted to SQLite database",
                }
            )
        tok = svc.tokens.upsert_token(
            token_key=data.get("token_key", ""),
            token_value=data.get("token_value", ""),
            service_name=data.get("service_name"),
            is_secret=data.get("is_secret"),
            expires_at=data.get("expires_at"),
        )
        readiness = svc.tokens.get_readiness_status(mask_secrets=True)
        return jsonify(
            {
                "success": True,
                "token": tok,
                "tokens": readiness["tokens"],
                "readiness": readiness,
                "message": f"Persisted {tok['token_key']} ({tok['token_uid']}) in SQLite",
            }
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@scheduler_bp.route("/api/scheduler/tokens/<path:identifier>", methods=["DELETE"])
def api_delete_token(identifier: str):
    """Clear or delete a persisted API token by id, token_uid, or token_key."""
    svc = _service()
    if not svc.tokens.delete_token(identifier):
        return jsonify({"error": "Token record not found"}), 404
    readiness = svc.tokens.get_readiness_status(mask_secrets=True)
    return jsonify(
        {
            "success": True,
            "tokens": readiness["tokens"],
            "readiness": readiness,
            "message": f"Deleted / cleared credential {identifier} in SQLite",
        }
    )


@scheduler_bp.route("/api/scheduler/students", methods=["GET"])
def api_get_students():
    """List students filtered by active or archive view."""
    archived_param = request.args.get("archived")
    if archived_param is not None:
        return jsonify(
            _service().students.list_students(
                include_archived=True,
                archived_only=(archived_param.lower() == "true"),
            )
        )
    include_archived = request.args.get("include_archived", "true").lower() != "false"
    return jsonify(_service().students.list_students(include_archived=include_archived))


@scheduler_bp.route("/api/scheduler/students/bulk", methods=["POST"])
def api_bulk_students():
    """Execute bulk archive, unarchive, or delete on selected students."""
    data = request.json or {}
    try:
        affected = _service().students.bulk_action(
            action=data.get("action", ""),
            student_ids=data.get("item_ids", []),
        )
        return jsonify({"success": True, "affected": affected})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@scheduler_bp.route("/api/scheduler/students", methods=["POST"])
def api_create_student():
    """Register a new student record."""
    data = request.json or {}
    try:
        student = _service().create_student(
            name=data.get("name", ""),
            username=data.get("username", ""),
            emails=data.get("emails", []),
            timezone=data.get("timezone", "America/New_York"),
            is_archived=bool(data.get("is_archived", False)),
            auto_create_initial_session=bool(data.get("auto_create_initial_session", False)),
        )
        return jsonify({"success": True, "student": student}), 201
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@scheduler_bp.route("/api/scheduler/students/<path:identifier>", methods=["PUT", "PATCH"])
def api_update_student(identifier: str):
    """Update an existing student record."""
    data = request.json or {}
    updated = _service().students.update(
        identifier,
        name=data.get("name"),
        username=data.get("username"),
        emails=data.get("emails"),
        timezone=data.get("timezone"),
        is_archived=data.get("is_archived"),
    )
    if not updated:
        return jsonify({"error": "Student not found"}), 404
    return jsonify({"success": True, "student": updated})


@scheduler_bp.route("/api/scheduler/students/<path:identifier>", methods=["DELETE"])
def api_delete_student(identifier: str):
    """Delete a student record and cascade to their sessions."""
    if not _service().students.delete(identifier):
        return jsonify({"error": "Student not found"}), 404
    return jsonify({"success": True})


@scheduler_bp.route("/api/scheduler/sessions", methods=["GET"])
def api_get_schedules():
    """List scheduled sessions with optional student and archive filters."""
    student_filter = request.args.get("student_id")
    archived_param = request.args.get("archived")
    archived_only = (archived_param.lower() == "true") if archived_param is not None else None
    return jsonify(
        _service().schedules.list_schedules(
            student_identifier=student_filter,
            archived_only=archived_only,
        )
    )


@scheduler_bp.route("/api/scheduler/sessions/bulk", methods=["POST"])
def api_bulk_schedules():
    """Execute bulk archive, unarchive, or delete across selected sessions."""
    data = request.json or {}
    try:
        affected = _service().schedules.bulk_action(
            action=data.get("action", ""),
            schedule_ids=data.get("item_ids", []),
        )
        return jsonify({"success": True, "affected": affected})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@scheduler_bp.route("/api/scheduler/sessions", methods=["POST"])
def api_create_schedule():
    """Create a new localized schedule session."""
    data = request.json or {}
    try:
        sched = _service().schedules.create(
            student_id=data.get("student_id", ""),
            start_time_local=data.get("start_time_local", ""),
            timezone=data.get("timezone", "America/New_York"),
            duration_min=int(data.get("duration_min", 60) or 60),
            note=data.get("note", ""),
            is_paid=bool(data.get("is_paid", False)),
            is_done=bool(data.get("is_done", False)),
        )
        return jsonify({"success": True, "schedule": sched}), 201
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@scheduler_bp.route("/api/scheduler/sessions/<path:identifier>", methods=["PUT", "PATCH"])
def api_update_schedule(identifier: str):
    """Update an existing scheduled session."""
    data = request.json or {}
    updated = _service().schedules.update(
        identifier,
        student_id=data.get("student_id"),
        start_time_local=data.get("start_time_local"),
        timezone=data.get("timezone"),
        duration_min=data.get("duration_min"),
        note=data.get("note"),
        is_paid=data.get("is_paid"),
        is_done=data.get("is_done"),
        is_archived=data.get("is_archived"),
        zoom_meeting_id=data.get("zoom_meeting_id"),
        zoom_join_url=data.get("zoom_join_url"),
    )
    if not updated:
        return jsonify({"error": "Schedule not found"}), 404
    return jsonify({"success": True, "schedule": updated})


@scheduler_bp.route("/api/scheduler/sessions/<path:identifier>/duplicate", methods=["POST"])
def api_duplicate_schedule(identifier: str):
    """Duplicate an existing schedule shifted forward by days_offset."""
    data = request.json or {}
    days_offset = int(data.get("days_offset", 7) or 7)
    duplicated = _service().schedules.duplicate(identifier, days_offset=days_offset)
    if not duplicated:
        return jsonify({"error": "Schedule not found"}), 404
    return jsonify({"success": True, "schedule": duplicated}), 201


@scheduler_bp.route("/api/scheduler/sessions/<path:identifier>", methods=["DELETE"])
def api_delete_schedule(identifier: str):
    """Delete a scheduled session permanently."""
    if not _service().schedules.delete(identifier):
        return jsonify({"error": "Schedule not found"}), 404
    return jsonify({"success": True})


@scheduler_bp.route("/api/scheduler/ics", methods=["GET"])
def api_export_local_ics():
    """Export scheduled sessions as a downloadable RFC 5545 local-timezone .ics file."""
    ics_content = _service().export_ics(
        student_identifier=request.args.get("student_id"),
        default_timezone=request.args.get("timezone", "America/New_York").strip() or "America/New_York",
        only_pending=request.args.get("only_pending", "false").lower() == "true",
    )
    return Response(
        ics_content,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=tutor_schedule_local.ics"},
    )


@scheduler_bp.route("/api/scheduler/sessions/<path:identifier>/zoom", methods=["POST"])
def api_create_single_zoom(identifier: str):
    """Create a Zoom meeting for one schedule entry."""
    payload, status = _service().create_zoom_for_schedule(identifier)
    return jsonify(payload), status


@scheduler_bp.route("/api/scheduler/zoom-sync", methods=["POST"])
def api_batch_zoom_sync():
    """Idempotently sync Zoom meeting links for pending sessions."""
    data = request.json or {}
    payload, status = _service().batch_zoom_sync(
        student_identifier=data.get("student_id"),
        force_all=bool(data.get("force_all", False)),
    )
    return jsonify(payload), status


@scheduler_bp.route("/api/scheduler/report-preview", methods=["POST"])
def api_report_preview():
    """Render an HTML progress report preview for a student."""
    data = request.json or {}
    payload, status = _service().preview_report(
        data.get("student_id", ""),
        comment=data.get("comment", ""),
        custom_subject=data.get("subject", ""),
    )
    return jsonify(payload), status


@scheduler_bp.route("/api/scheduler/send-report", methods=["POST"])
def api_send_report():
    """Transmit a compiled student progress report via SMTP with optional attachments."""
    attachments: list[tuple[str, bytes]] = []
    if request.content_type and "multipart/form-data" in request.content_type:
        student_id = request.form.get("student_id", "")
        subject = request.form.get("subject", "")
        comment = request.form.get("comment", "")
        for storage in request.files.getlist("attachments"):
            if storage and storage.filename:
                attachments.append((storage.filename, storage.read()))
    else:
        data = request.json or {}
        student_id = data.get("student_id", "")
        subject = data.get("subject", "")
        comment = data.get("comment", "")

    payload, status = _service().send_report(
        student_id,
        comment=comment,
        custom_subject=subject,
        attachments=attachments,
    )
    return jsonify(payload), status

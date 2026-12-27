from __future__ import annotations

from datetime import datetime

from .ics_builder import IcsCalendarBuilder
from .report_service import SmtpMailGateway, StudentReportBuilder
from .repositories import ScheduleRepository, StudentRepository, TokenRepository
from .zoom_client import ZoomOAuthClient


# [1] Facade / Service Layer: present one cohesive entry point over tokens, students, schedules, ICS, Zoom, and SMTP
class SchedulerService:
    """Application facade orchestrating the Time & Schedule Manager domain."""

    def __init__(
        self,
        tokens: TokenRepository,
        students: StudentRepository,
        schedules: ScheduleRepository,
        zoom_client: ZoomOAuthClient,
        report_builder: StudentReportBuilder,
        mail_gateway: SmtpMailGateway,
    ) -> None:
        """Inject repositories, builders, and external gateways."""
        self.tokens = tokens
        self.students = students
        self.schedules = schedules
        self._zoom = zoom_client
        self._reports = report_builder
        self._mail = mail_gateway

    def create_student(
        self,
        *,
        name: str,
        username: str = "",
        emails: list[str] | str | None = None,
        timezone: str = "America/New_York",
        is_archived: bool = False,
        auto_create_initial_session: bool = False,
    ) -> dict:
        """Register a student and optionally seed an initial 60-minute schedule entry."""
        student = self.students.create(
            name=name,
            username=username,
            emails=emails,
            timezone=timezone,
            is_archived=is_archived,
        )
        if auto_create_initial_session and not is_archived:
            now_local = datetime.now().replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M")
            self.schedules.create(
                student_id=student["id"],
                start_time_local=now_local,
                timezone=student["timezone"],
                duration_min=60,
            )
            return self.students.get(student["id"]) or student
        return student

    def export_ics(
        self,
        *,
        student_identifier: int | str | None = None,
        default_timezone: str = "America/New_York",
        only_pending: bool = False,
    ) -> str:
        """Build an RFC 5545 local-timezone .ics calendar for matching schedules."""
        items = self.schedules.list_schedules(student_identifier=student_identifier)
        if only_pending:
            items = [s for s in items if not s.get("is_done")]
        return IcsCalendarBuilder(default_timezone=default_timezone).add_events(items).build()

    def create_zoom_for_schedule(self, identifier: int | str) -> tuple[dict, int]:
        """Create and persist a Zoom meeting for one schedule, returning (payload, status_code)."""
        readiness = self.tokens.get_readiness_status(mask_secrets=True)
        if not readiness["zoom_ready"]:
            return (
                {
                    "error": (
                        "Zoom OAuth credentials are not yet persisted in SQLite "
                        f"({', '.join(readiness['missing_zoom_keys'])})"
                    ),
                    "prompt_setup": True,
                    "service": "zoom",
                    "missing_tokens": readiness["missing_zoom_keys"],
                    "readiness": readiness,
                },
                428,
            )

        sched = self.schedules.get(identifier)
        if not sched:
            return {"error": "Schedule not found"}, 404

        res = self._zoom.create_meeting(
            topic=sched["topic_code"],
            start_time_local=sched["start_time_local"],
            timezone_name=sched["timezone"],
            duration_min=sched["duration_min"],
        )
        if "error" in res:
            return res, (428 if res.get("prompt_setup") else 400)

        updated = self.schedules.update(
            sched["id"],
            zoom_meeting_id=res.get("zoom_meeting_id"),
            zoom_join_url=res.get("zoom_join_url"),
        )
        return (
            {
                "success": True,
                "schedule": updated,
                "zoom": {
                    "meeting_id": res.get("zoom_meeting_id"),
                    "join_url": res.get("zoom_join_url"),
                },
                "zoom_join_url": res.get("zoom_join_url"),
                "message": f"Created Zoom meeting for {sched['topic_code']}",
            },
            200,
        )

    def batch_zoom_sync(
        self,
        *,
        student_identifier: int | str | None = None,
        force_all: bool = False,
    ) -> tuple[dict, int]:
        """Idempotently create Zoom links for pending sessions missing a persisted join URL."""
        readiness = self.tokens.get_readiness_status(mask_secrets=True)
        if not readiness["zoom_ready"]:
            return (
                {
                    "error": (
                        "Zoom OAuth credentials are not yet persisted in SQLite "
                        f"({', '.join(readiness['missing_zoom_keys'])})"
                    ),
                    "prompt_setup": True,
                    "service": "zoom",
                    "missing_tokens": readiness["missing_zoom_keys"],
                    "readiness": readiness,
                },
                428,
            )

        items = self.schedules.list_schedules(student_identifier=student_identifier)
        eligible = [
            s for s in items if (force_all or (not s.get("is_done") and not s.get("zoom_join_url")))
        ]
        if not eligible:
            return (
                {
                    "success": True,
                    "created_count": 0,
                    "results": [],
                    "message": "All pending sessions already have Zoom links (0 new meetings needed)",
                },
                200,
            )

        created_count = 0
        results: list[dict] = []
        for sched in eligible:
            res = self._zoom.create_meeting(
                topic=sched["topic_code"],
                start_time_local=sched["start_time_local"],
                timezone_name=sched["timezone"],
                duration_min=sched["duration_min"],
            )
            if res.get("zoom_join_url"):
                self.schedules.update(
                    sched["id"],
                    zoom_meeting_id=res.get("zoom_meeting_id"),
                    zoom_join_url=res.get("zoom_join_url"),
                )
                created_count += 1
                results.append(
                    {"topic": sched["topic_code"], "status": "created", "join_url": res["zoom_join_url"]}
                )
            else:
                results.append(
                    {"topic": sched["topic_code"], "status": "error", "error": res.get("error", "Failed")}
                )

        return (
            {
                "success": True,
                "created_count": created_count,
                "results": results,
                "message": f"Processed {len(eligible)} session(s): {created_count} Zoom meeting(s) created",
            },
            200,
        )

    def preview_report(
        self,
        student_identifier: int | str,
        *,
        comment: str = "",
        custom_subject: str = "",
    ) -> tuple[dict, int]:
        """Generate an HTML progress report preview paired with SMTP readiness metadata."""
        student = self.students.get(student_identifier)
        if not student:
            return {"error": "Please select a valid student"}, 404

        items = self.schedules.list_schedules(student_identifier=student["id"])
        report = self._reports.build(
            student=student,
            student_schedules=items,
            comment=comment,
            custom_subject=custom_subject,
        )
        readiness = self.tokens.get_readiness_status(mask_secrets=True)
        return (
            {
                "success": True,
                "report": report,
                "readiness": readiness,
                "prompt_setup": not readiness["smtp_ready"],
                "service": "smtp",
                "missing_tokens": readiness["missing_smtp_keys"],
            },
            200,
        )

    def send_report(
        self,
        student_identifier: int | str,
        *,
        comment: str = "",
        custom_subject: str = "",
        attachments: list[tuple[str, bytes]] | None = None,
    ) -> tuple[dict, int]:
        """Compile and send a student progress report via the SMTP mail gateway."""
        readiness = self.tokens.get_readiness_status(mask_secrets=True)
        if not readiness["smtp_ready"]:
            return (
                {
                    "error": (
                        "Gmail SMTP credentials are not yet persisted in SQLite "
                        f"({', '.join(readiness['missing_smtp_keys'])})"
                    ),
                    "prompt_setup": True,
                    "service": "smtp",
                    "missing_tokens": readiness["missing_smtp_keys"],
                    "readiness": readiness,
                },
                428,
            )

        student = self.students.get(student_identifier)
        if not student:
            return {"error": "Student not found"}, 404
        if not student.get("emails"):
            return (
                {"error": f"Student {student['name']} has no recipient email addresses registered"},
                400,
            )

        items = self.schedules.list_schedules(student_identifier=student["id"])
        report = self._reports.build(
            student=student,
            student_schedules=items,
            comment=comment,
            custom_subject=custom_subject,
        )
        ok, err = self._mail.send_html(
            recipients=student["emails"],
            subject=report["subject"],
            body_html=report["body_html"],
            attachments=attachments,
        )
        if not ok:
            is_auth_failure = bool(err and "authentication failed" in err.lower())
            return (
                {
                    "error": err or "Failed to send email",
                    "prompt_setup": is_auth_failure,
                    "service": "smtp",
                },
                (428 if is_auth_failure else 400),
            )

        return (
            {
                "success": True,
                "message": f"Sent progress report to {', '.join(student['emails'])}",
            },
            200,
        )

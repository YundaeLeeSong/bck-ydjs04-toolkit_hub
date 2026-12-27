from __future__ import annotations

import io
import json
import smtplib
import urllib.error
from datetime import datetime, timedelta, timezone

from toolkit_hub.app import create_app
from toolkit_hub.container import ServiceContainer
from toolkit_hub.scheduler.ics_builder import IcsCalendarBuilder, escape_ics_text
from toolkit_hub.scheduler.report_service import SmtpMailGateway, StudentReportBuilder
from toolkit_hub.scheduler.timezone import is_us_dst, resolve_local_datetime_info
from toolkit_hub.scheduler.zoom_client import ZoomOAuthClient


class _FakeHttpResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeSmtpServer:
    sent_messages: list = []

    def __init__(self, host, port, **kwargs):
        self.host = host
        self.port = port
        self.logged_in = None
        self.started_tls = False

    def ehlo(self):
        return None

    def starttls(self, context=None):
        self.started_tls = True

    def login(self, user, pwd):
        self.logged_in = (user, pwd)

    def send_message(self, msg):
        self.sent_messages.append(msg)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_timezone_dst_and_ics_builder():
    """Timezone resolution handles EST/EDT/KST and IcsCalendarBuilder emits RFC 5545 CRLF."""
    assert is_us_dst(datetime(2026, 7, 1, 12, 0)) is True
    assert is_us_dst(datetime(2026, 1, 15, 12, 0)) is False

    summer = resolve_local_datetime_info("2026-07-01T14:00", "America/New_York", 60)
    assert summer["utc_offset"] == "-04:00"
    assert summer["ics_dtstart"] == "20260701T140000"

    seoul = resolve_local_datetime_info("2026-07-01T14:00", "Asia/Seoul", 90)
    assert seoul["utc_offset"] == "+09:00"
    assert seoul["end_time_local"] == "2026-07-01T15:30"

    assert escape_ics_text("a;b,c\nd") == r"a\;b\,c\nd"

    ics = (
        IcsCalendarBuilder("America/New_York")
        .add_events(
            [
                {
                    "schedule_uid": "sch_1234567890ab",
                    "student_name": "Alex",
                    "topic_code": "Alex01",
                    "start_time_local": "2026-07-01T14:00",
                    "timezone": "America/New_York",
                    "duration_min": 60,
                    "is_done": False,
                    "zoom_join_url": "https://zoom.us/j/123456",
                }
            ]
        )
        .build()
    )
    assert "\r\n" in ics
    assert "BEGIN:VTIMEZONE" in ics
    assert "DTSTART;TZID=America/New_York:20260701T140000" in ics
    assert "LOCATION:https://zoom.us/j/123456" in ics


def test_zoom_oauth_client_caches_and_retries_on_401(container):
    """ZoomOAuthClient caches bearer tokens in SQLite and refreshes once on HTTP 401."""
    container.token_repo.upsert_bulk(
        {
            "ZOOM_ACCOUNT_ID": "acct_test_123",
            "ZOOM_CLIENT_ID": "client_test_123",
            "ZOOM_CLIENT_SECRET": "secret_test_123",
        }
    )
    # Seed a stale cached token that triggers a 401 on the first meeting call
    future_exp = (datetime.now(timezone.utc) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    container.token_repo.upsert_token(
        "ZOOM_ACCESS_TOKEN",
        "stale-token",
        service_name="zoom",
        is_secret=True,
        expires_at=future_exp,
    )

    calls: list[str] = []

    def fake_urlopen(req, timeout=12):
        calls.append(req.full_url)
        if "oauth/token" in req.full_url:
            return _FakeHttpResponse({"access_token": "fresh-token", "expires_in": 3600})
        if req.headers.get("Authorization") == "Bearer stale-token":
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"expired"))
        return _FakeHttpResponse({"id": 987654321, "join_url": "https://zoom.us/j/987654321"})

    zoom = ZoomOAuthClient(container.token_repo, http_opener=fake_urlopen)
    res = zoom.create_meeting(
        topic="Alex01",
        start_time_local="2026-07-01T14:00",
        timezone_name="America/New_York",
        duration_min=60,
    )
    assert res["zoom_meeting_id"] == "987654321"
    assert res["zoom_join_url"] == "https://zoom.us/j/987654321"
    assert container.token_repo.get_token("ZOOM_ACCESS_TOKEN")["token_value"] == "fresh-token"
    assert len(calls) == 3  # 1st 401 -> oauth refresh -> 2nd success

    # Updating ZOOM_CLIENT_SECRET must invalidate cached ZOOM_ACCESS_TOKEN
    container.token_repo.upsert_token("ZOOM_CLIENT_SECRET", "rotated-secret")
    assert container.token_repo.get_token("ZOOM_ACCESS_TOKEN")["token_value"] == ""


def test_report_builder_os_fallback_and_smtp_gateway(container):
    """ReportBuilder falls back to OS username with zero PII and SmtpMailGateway supports SSL/STARTTLS."""
    builder = StudentReportBuilder(container.token_repo, os_user_provider=lambda: "testuser")
    student = {"name": "Alex", "username": "alex01", "emails": ["alex@example.com"], "timezone": "America/New_York"}
    schedules = [
        {
            "start_time_local": "2026-07-01T14:00",
            "timezone": "America/New_York",
            "duration_min": 60,
            "is_paid": True,
            "is_done": True,
        }
    ]
    report = builder.build(student, schedules)
    html = report["body_html"]
    assert "testuser" in html
    assert ">TE<" in html.replace(" ", "").replace("\n", "")
    assert "mailto:" not in html
    assert "tel:" not in html
    assert "[COMPLETED]" in html
    assert "Paid" not in html

    # Configure SMTP and custom sender signature
    _FakeSmtpServer.sent_messages = []
    container.token_repo.upsert_bulk(
        {
            "SMTP_USERNAME": "sender@example.com",
            "SMTP_PASSWORD": "app-password-16ch",
            "SMTP_SECURITY": "STARTTLS",
            "REPORT_SENDER_NAME": "Jane Doe",
            "REPORT_SENDER_PHONE": "+1 (555) 010-0199",
        }
    )
    custom_html = builder.build(student, schedules)["body_html"]
    assert "Jane Doe" in custom_html
    assert "mailto:sender@example.com" in custom_html
    assert "tel:+1 (555) 010-0199" in custom_html

    gateway = SmtpMailGateway(container.token_repo, smtp_ssl_cls=_FakeSmtpServer, smtp_cls=_FakeSmtpServer)
    ok, err = gateway.send_html(
        recipients=["alex@example.com"],
        subject=report["subject"],
        body_html=custom_html,
        attachments=[("notes.txt", b"session notes")],
    )
    assert ok is True and err is None
    assert len(_FakeSmtpServer.sent_messages) == 1


def test_scheduler_http_api_lifecycle_and_readiness_gates(app_config, fake_ffmpeg):
    """Full scheduler HTTP workflow: 428 readiness prompts, CRUD, ICS, Zoom sync, and report send."""
    _FakeSmtpServer.sent_messages = []

    def fake_urlopen(req, timeout=12):
        if "oauth/token" in req.full_url:
            return _FakeHttpResponse({"access_token": "tok_abc", "expires_in": 3600})
        return _FakeHttpResponse({"id": 555001, "join_url": "https://zoom.us/j/555001"})

    base_container = ServiceContainer.build(config=app_config, ffmpeg=fake_ffmpeg)
    zoom = ZoomOAuthClient(base_container.token_repo, http_opener=fake_urlopen)
    mail = SmtpMailGateway(base_container.token_repo, smtp_ssl_cls=_FakeSmtpServer, smtp_cls=_FakeSmtpServer)
    wired = ServiceContainer.build(
        config=app_config,
        ffmpeg=fake_ffmpeg,
        zoom_client=zoom,
        mail_gateway=mail,
    )
    client = create_app(container=wired).test_client()

    # 1. Create student with auto initial session
    st_res = client.post(
        "/api/scheduler/students",
        json={
            "name": "Alex",
            "username": "alex01",
            "emails": ["alex@example.com"],
            "timezone": "America/New_York",
            "auto_create_initial_session": True,
        },
    )
    assert st_res.status_code == 201
    student_id = st_res.get_json()["student"]["id"]
    assert st_res.get_json()["student"]["total_sessions"] == 1

    # 2. Duplicate schedule (+7 days)
    sessions = client.get("/api/scheduler/sessions").get_json()
    sched_id = sessions[0]["id"]
    dup = client.post(f"/api/scheduler/sessions/{sched_id}/duplicate", json={"days_offset": 7})
    assert dup.status_code == 201

    # 3. Export local-TZ ICS
    ics_resp = client.get("/api/scheduler/ics?timezone=America/New_York")
    assert ics_resp.status_code == 200
    assert "BEGIN:VCALENDAR" in ics_resp.get_data(as_text=True)

    # 4. Zoom & SMTP endpoints return 428 prompt_setup when credentials are absent
    assert client.post(f"/api/scheduler/sessions/{sched_id}/zoom").status_code == 428
    assert client.post("/api/scheduler/zoom-sync", json={}).status_code == 428
    assert client.post("/api/scheduler/send-report", json={"student_id": student_id}).status_code == 428

    # 5. Persist Zoom + SMTP credentials via API
    tok_res = client.put(
        "/api/scheduler/tokens",
        json={
            "tokens": {
                "ZOOM_ACCOUNT_ID": "acct_1",
                "ZOOM_CLIENT_ID": "cid_1",
                "ZOOM_CLIENT_SECRET": "csec_1",
                "SMTP_USERNAME": "tutor@example.com",
                "SMTP_PASSWORD": "secret-app-password",
            }
        },
    )
    assert tok_res.status_code == 200
    assert tok_res.get_json()["readiness"]["zoom_ready"] is True
    assert tok_res.get_json()["readiness"]["smtp_ready"] is True

    # 6. Idempotent batch Zoom sync creates meetings once, then 0 on second run
    sync_1 = client.post("/api/scheduler/zoom-sync", json={})
    assert sync_1.status_code == 200
    assert sync_1.get_json()["created_count"] == 2
    sync_2 = client.post("/api/scheduler/zoom-sync", json={})
    assert sync_2.get_json()["created_count"] == 0

    # 7. Preview & send report (multipart with attachment)
    preview = client.post("/api/scheduler/report-preview", json={"student_id": student_id})
    assert preview.status_code == 200
    assert preview.get_json()["prompt_setup"] is False

    send_resp = client.post(
        "/api/scheduler/send-report",
        data={
            "student_id": str(student_id),
            "subject": "Weekly Progress",
            "comment": "Great work!",
            "attachments": (io.BytesIO(b"pdf-bytes"), "scribe.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert send_resp.status_code == 200
    assert len(_FakeSmtpServer.sent_messages) == 1

    # 8. Reset clears sensitive creds while keeping trivial defaults
    reset_resp = client.post("/api/scheduler/tokens/reset", json={})
    assert reset_resp.status_code == 200
    assert reset_resp.get_json()["readiness"]["zoom_ready"] is False
    assert reset_resp.get_json()["readiness"]["smtp_ready"] is False


def test_token_bulk_preserves_secret_on_blank_and_smtp_auth_error_returns_428(app_config, fake_ffmpeg):
    """Bulk upsert retains existing secret when blank string submitted; SMTP auth failure yields 428."""

    class _AuthFailSmtp(_FakeSmtpServer):
        def login(self, user, pwd):
            raise smtplib.SMTPAuthenticationError(535, b"Bad credentials")

    base = ServiceContainer.build(config=app_config, ffmpeg=fake_ffmpeg)
    fail_mail = SmtpMailGateway(base.token_repo, smtp_ssl_cls=_AuthFailSmtp, smtp_cls=_AuthFailSmtp)
    wired = ServiceContainer.build(config=app_config, ffmpeg=fake_ffmpeg, mail_gateway=fail_mail)

    wired.token_repo.upsert_bulk({"SMTP_USERNAME": "u@example.com", "SMTP_PASSWORD": "real-password"})
    # Submitting empty password from UI must preserve existing persisted secret
    wired.token_repo.upsert_bulk({"SMTP_USERNAME": "u@example.com", "SMTP_PASSWORD": ""})
    assert wired.token_repo.get_token("SMTP_PASSWORD")["token_value"] == "real-password"

    client = create_app(container=wired).test_client()
    st_id = client.post(
        "/api/scheduler/students",
        json={"name": "Sam", "emails": ["sam@example.com"]},
    ).get_json()["student"]["id"]
    send_res = client.post("/api/scheduler/send-report", json={"student_id": st_id})
    assert send_res.status_code == 428
    assert send_res.get_json()["prompt_setup"] is True


def test_student_and_schedule_bulk_archive_and_delete(client):
    """Bulk archive, unarchive, and delete actions work on both students and schedules."""
    s1 = client.post("/api/scheduler/students", json={"name": "StuA", "emails": ["a@example.com"]}).get_json()["student"]["id"]
    s2 = client.post("/api/scheduler/students", json={"name": "StuB", "emails": ["b@example.com"]}).get_json()["student"]["id"]

    assert client.post("/api/scheduler/students/bulk", json={"action": "archive", "item_ids": [s1]}).status_code == 200
    assert len(client.get("/api/scheduler/students?archived=true").get_json()) == 1
    assert len(client.get("/api/scheduler/students?archived=false").get_json()) == 1

    sc1 = client.post(
        "/api/scheduler/sessions",
        json={"student_id": s2, "start_time_local": "2026-08-01T10:00", "duration_min": 60},
    ).get_json()["schedule"]["id"]
    assert client.post("/api/scheduler/sessions/bulk", json={"action": "archive", "item_ids": [sc1]}).status_code == 200
    assert len(client.get("/api/scheduler/sessions?archived=true").get_json()) == 1
    assert client.post("/api/scheduler/sessions/bulk", json={"action": "delete", "item_ids": [sc1]}).status_code == 200
    assert client.get("/api/scheduler/sessions").get_json() == []

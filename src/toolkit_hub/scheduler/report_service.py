from __future__ import annotations

import mimetypes
import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from typing import Callable

from ..config import get_os_username
from .repositories import TokenRepository
from .timezone import resolve_local_datetime_info


def format_session_status_tag(is_paid: bool, is_done: bool) -> str:
    """Return completion status tag for external reports while hiding internal Paid status.

    @param is_paid Internal payment flag (intentionally excluded from outgoing reports).
    @param is_done Whether the session is completed.
    @returns '[COMPLETED]' or '[PENDING]'.
    """
    _ = is_paid
    return "[COMPLETED]" if is_done else "[PENDING]"


# [1] Builder Pattern: assemble responsive HTML progress reports without hardcoded PII
class StudentReportBuilder:
    """Construct localized HTML progress reports and plain-text status lists."""

    def __init__(
        self,
        token_repo: TokenRepository,
        os_user_provider: Callable[[], str] = get_os_username,
    ) -> None:
        """Bind token settings and an injectable OS username provider.

        @param token_repo TokenRepository supplying SMTP and report signature settings.
        @param os_user_provider Callable returning the dynamic OS system username fallback.
        """
        self._tokens = token_repo
        self._os_user_provider = os_user_provider

    @staticmethod
    def _derive_initials(sender_name: str) -> str:
        """Compute two-letter uppercase monogram initials from a full name or OS username."""
        parts = [part for part in sender_name.split() if part]
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        return sender_name[:2].upper() if sender_name else "US"

    # [2] Builder Pattern: compile session rows, dynamic signature, and responsive HTML document
    def build(
        self,
        student: dict,
        student_schedules: list[dict],
        *,
        comment: str = "",
        custom_subject: str = "",
    ) -> dict:
        """Compile a student's schedule history into a structured HTML report payload.

        @param student Student dictionary from StudentRepository.get.
        @param student_schedules Ordered schedule dicts belonging to the student.
        @param comment Optional custom tutor comment overriding REPORT_DEFAULT_COMMENT.
        @param custom_subject Optional custom email subject line.
        @returns Dictionary with subject, report_date, latest_runtime, recipients, and body_html.
        """
        now_local = datetime.now()
        today_iso = now_local.strftime("%Y-%m-%d")
        report_date_short = now_local.strftime("%m/%d/%y")
        student_name = student.get("name", "Student")
        username = student.get("username", "")

        env = self._tokens.get_effective_env_map()
        default_comment = (env.get("REPORT_DEFAULT_COMMENT") or "Scribes are attached...").strip()
        subject = (custom_subject or "").strip() or f"[{today_iso}] {student_name} - Session Report"
        effective_comment = (comment or "").strip() or default_comment

        status_lines: list[str] = []
        table_rows_html: list[str] = []
        latest_runtime = 60

        for idx, sched in enumerate(student_schedules, start=1):
            t_info = resolve_local_datetime_info(
                sched.get("start_time_local", ""),
                sched.get("timezone", student.get("timezone", "America/New_York")),
                int(sched.get("duration_min", 60) or 60),
            )
            enum_name = f"{student_name}{idx:02d}"
            full_ref = f"{enum_name}({username})" if username else enum_name
            is_paid = bool(sched.get("is_paid"))
            is_done = bool(sched.get("is_done"))
            status_tag = format_session_status_tag(is_paid, is_done)
            dur_min = int(sched.get("duration_min", 60) or 60)
            latest_runtime = dur_min

            status_lines.append(
                f"{t_info['date_str']},{t_info['time_str']} ({t_info['tz_abbr']}),"
                f"{full_ref},{dur_min}m {status_tag}"
            )

            badge_bg = "#dcfce7" if is_done else "#f1f5f9"
            badge_fg = "#166534" if is_done else "#475569"
            zoom_cell = (
                f'<a href="{sched["zoom_join_url"]}" target="_blank" rel="noopener" '
                f'style="display:inline-block;background:#eff6ff;color:#1d4ed8;border:1px solid #bfdbfe;'
                f'padding:4px 10px;border-radius:6px;font-size:12px;font-weight:600;text-decoration:none;white-space:nowrap;">'
                f"Join Zoom</a>"
                if sched.get("zoom_join_url")
                else "<span style='color:#94a3b8;'>-</span>"
            )
            session_cell_html = (
                f"<div style='font-family:monospace;font-weight:700;font-size:13px;color:#0f172a;white-space:nowrap;'>{enum_name}</div>"
                + (
                    f"<div style='font-family:monospace;font-size:11px;color:#64748b;white-space:nowrap;'>{username}</div>"
                    if username
                    else ""
                )
            )
            date_parts = t_info["display_local"].split(" | ", 1)
            date_top = date_parts[0]
            time_bottom = (
                date_parts[1]
                if len(date_parts) > 1
                else f"{t_info['time_str']} - {t_info['end_time_str']} {t_info['tz_abbr']}"
            )
            datetime_cell_html = (
                f"<div style='font-weight:600;font-size:13px;color:#0f172a;white-space:nowrap;'>{date_top}</div>"
                f"<div style='font-family:monospace;font-size:11px;color:#64748b;white-space:nowrap;'>{time_bottom}</div>"
            )
            table_rows_html.append(
                "<tr>"
                f"<td class='email-td' style='padding:10px 10px;border-bottom:1px solid #e2e8f0;vertical-align:middle;'>{session_cell_html}</td>"
                f"<td class='email-td' style='padding:10px 10px;border-bottom:1px solid #e2e8f0;vertical-align:middle;'>{datetime_cell_html}</td>"
                f"<td class='email-td' style='padding:10px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;vertical-align:middle;text-align:center;font-weight:500;'>{dur_min}m</td>"
                f"<td class='email-td' style='padding:10px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;vertical-align:middle;text-align:center;'>"
                f"<span style='display:inline-block;background:{badge_bg};color:{badge_fg};padding:3px 9px;border-radius:12px;font-size:11px;font-weight:700;white-space:nowrap;'>"
                f"{status_tag}</span></td>"
                f"<td class='email-td' style='padding:10px 10px;border-bottom:1px solid #e2e8f0;white-space:nowrap;vertical-align:middle;text-align:center;'>{zoom_cell}</td>"
                "</tr>"
            )

        status_list_text = "\n".join(status_lines) if status_lines else "No sessions scheduled yet."
        comment_html = (
            effective_comment.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("\n", "<br>")
        )
        rows_joined = (
            "".join(table_rows_html)
            if table_rows_html
            else "<tr><td colspan='5' style='padding:14px;text-align:center;color:#64748b;'>No sessions recorded</td></tr>"
        )

        # Dynamic OS username fallback with zero hardcoded personal email or phone values
        sender_email = (env.get("SMTP_SENDER") or env.get("SMTP_USERNAME") or "").strip()
        sender_name = (env.get("REPORT_SENDER_NAME") or self._os_user_provider()).strip()
        sender_phone = (env.get("REPORT_SENDER_PHONE") or "").strip()
        initials = self._derive_initials(sender_name)

        total_cnt = len(student_schedules)
        done_cnt = sum(1 for s in student_schedules if s.get("is_done"))
        upcoming_cnt = total_cnt - done_cnt

        contact_items: list[str] = []
        if sender_email:
            contact_items.append(
                f'<span style="white-space:nowrap;">Email: <a href="mailto:{sender_email}" '
                f'style="color:#2563eb;text-decoration:none;font-weight:600;">{sender_email}</a></span>'
            )
        if sender_phone:
            contact_items.append(
                f'<span style="white-space:nowrap;">Phone: <a href="tel:{sender_phone}" '
                f'style="color:#334155;text-decoration:none;font-weight:600;">{sender_phone}</a></span>'
            )
        contact_line_html = " &nbsp;&middot;&nbsp; ".join(contact_items)

        body_html = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    @media only screen and (max-width: 600px) {{
      .email-outer {{ padding: 6px !important; }}
      .email-inner {{ padding: 14px !important; }}
      .email-header {{ padding: 14px 16px !important; }}
      .email-title {{ font-size: 16px !important; }}
      .email-td {{ padding: 8px 6px !important; }}
      .email-th {{ padding: 8px 6px !important; font-size: 10px !important; }}
      .email-meta-left, .email-meta-right {{
        display: block !important;
        width: 100% !important;
        text-align: left !important;
      }}
      .email-meta-right {{ margin-top: 4px !important; }}
    }}
  </style>
</head>
<body class="email-outer" style="font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;color:#0f172a;line-height:1.5;margin:0;padding:16px;background-color:#f8fafc;-webkit-text-size-adjust:100%;">
  <div style="max-width:740px;width:100%;margin:0 auto;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;background:#ffffff;box-sizing:border-box;">
    <div class="email-header" style="background:#0f172a;color:#ffffff;padding:16px 20px;">
      <h2 class="email-title" style="margin:0;font-size:18px;line-height:1.3;">Session Progress &amp; Schedule Report - {student_name}</h2>
      <div style="font-size:12px;color:#94a3b8;margin-top:4px;">Report Date: {report_date_short} &nbsp;|&nbsp; Runtime ({student_name}): {latest_runtime} min</div>
    </div>
    <div class="email-inner" style="padding:20px;box-sizing:border-box;">
      <div style="background:#f8fafc;border-left:4px solid #4CAF50;padding:12px 16px;border-radius:6px;margin-bottom:20px;">
        <div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.04em;color:#166534;margin-bottom:4px;">Comment</div>
        <div style="font-size:14px;color:#0f172a;word-break:break-word;">{comment_html}</div>
      </div>
      <table style="width:100%;border-collapse:collapse;margin-bottom:10px;">
        <tr>
          <td class="email-meta-left" style="padding:0;font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:0.03em;color:#475569;">
            Session Schedule
          </td>
          <td class="email-meta-right" style="padding:0;font-size:12px;color:#64748b;text-align:right;white-space:nowrap;">
            Total: <strong>{total_cnt}</strong> &nbsp;&middot;&nbsp;
            Completed: <strong style="color:#166534;">{done_cnt}</strong> &nbsp;&middot;&nbsp;
            Upcoming: <strong style="color:#b45309;">{upcoming_cnt}</strong>
          </td>
        </tr>
      </table>
      <div style="width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid #e2e8f0;border-radius:8px;">
        <table style="width:100%;min-width:440px;border-collapse:collapse;font-size:13px;text-align:left;">
          <thead>
            <tr style="background:#f1f5f9;color:#475569;font-size:11px;text-transform:uppercase;">
              <th class="email-th" style="padding:10px 10px;border-bottom:1px solid #cbd5e1;white-space:nowrap;text-align:left;">Session</th>
              <th class="email-th" style="padding:10px 10px;border-bottom:1px solid #cbd5e1;white-space:nowrap;text-align:left;">Date &amp; Time</th>
              <th class="email-th" style="padding:10px 8px;border-bottom:1px solid #cbd5e1;white-space:nowrap;text-align:center;">Duration</th>
              <th class="email-th" style="padding:10px 8px;border-bottom:1px solid #cbd5e1;white-space:nowrap;text-align:center;">Status</th>
              <th class="email-th" style="padding:10px 10px;border-bottom:1px solid #cbd5e1;white-space:nowrap;text-align:center;">Zoom</th>
            </tr>
          </thead>
          <tbody>{rows_joined}</tbody>
        </table>
      </div>
      <div style="margin-top:22px;padding:16px 18px;background:#f8fafc;border:1px solid #e2e8f0;border-left:4px solid #0f172a;border-radius:8px;">
        <table style="width:100%;border-collapse:collapse;">
          <tr>
            <td style="width:46px;vertical-align:top;padding-right:14px;">
              <div style="width:42px;height:42px;line-height:42px;border-radius:10px;background:#0f172a;color:#ffffff;font-weight:700;font-size:15px;text-align:center;font-family:'Inter',Arial,sans-serif;">
                {initials}
              </div>
            </td>
            <td style="vertical-align:middle;">
              <div style="font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.05em;color:#64748b;margin-bottom:2px;">
                Best Regards,
              </div>
              <div style="font-size:15px;font-weight:700;color:#0f172a;margin-bottom:3px;">
                {sender_name}
              </div>
              <div style="font-size:12px;color:#475569;line-height:1.6;">
                {contact_line_html}
              </div>
            </td>
          </tr>
        </table>
      </div>
    </div>
  </div>
</body>
</html>"""

        return {
            "subject": subject,
            "report_date": report_date_short,
            "latest_runtime": latest_runtime,
            "student_name": student_name,
            "recipients": student.get("emails", []),
            "default_comment": default_comment,
            "status_list_text": status_list_text,
            "body_html": body_html,
        }


# [1] Adapter / Gateway Pattern: isolate smtplib network transport behind an injectable mail gateway
class SmtpMailGateway:
    """Deliver HTML emails and optional binary attachments over SSL or STARTTLS SMTP."""

    def __init__(
        self,
        token_repo: TokenRepository,
        smtp_ssl_cls: type = smtplib.SMTP_SSL,
        smtp_cls: type = smtplib.SMTP,
    ) -> None:
        """Wire token persistence and injectable SMTP client classes for unit testing."""
        self._tokens = token_repo
        self._smtp_ssl_cls = smtp_ssl_cls
        self._smtp_cls = smtp_cls

    def send_html(
        self,
        *,
        recipients: list[str],
        subject: str,
        body_html: str,
        attachments: list[tuple[str, bytes]] | None = None,
    ) -> tuple[bool, str | None]:
        """Compose and transmit a MIME HTML email message over configured SMTP.

        @param recipients Non-empty list of destination email addresses.
        @param subject Email subject header.
        @param body_html Rendered HTML email content.
        @param attachments Optional list of (filename, raw_bytes) attachments.
        @returns Tuple of (success_bool, error_message_or_none).
        """
        if not recipients:
            return False, "At least one recipient email address is required"

        env = self._tokens.get_effective_env_map()
        smtp_host = env.get("SMTP_HOST", "smtp.gmail.com").strip()
        smtp_port = int(env.get("SMTP_PORT", "465") or 465)
        username = env.get("SMTP_USERNAME", "").strip()
        password = env.get("SMTP_PASSWORD", "").strip()
        sender = env.get("SMTP_SENDER", "").strip() or username
        security = env.get("SMTP_SECURITY", "SSL").strip().upper()
        timeout = int(env.get("EMAIL_TIMEOUT", "12") or 12)

        if not username or not password:
            return False, "Missing SMTP_USERNAME or SMTP_PASSWORD in SQLite configuration"

        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = ", ".join(recipients)
        msg["Subject"] = subject
        msg.set_content(body_html, subtype="html")

        for att_name, att_bytes in attachments or []:
            safe_name = os.path.basename(att_name or "attachment.bin")
            ctype, _ = mimetypes.guess_type(safe_name)
            if not ctype or "/" not in ctype:
                ctype = "application/octet-stream"
            maintype, subtype = ctype.split("/", 1)
            msg.add_attachment(att_bytes, maintype=maintype, subtype=subtype, filename=safe_name)

        try:
            if security == "SSL":
                context = ssl.create_default_context()
                with self._smtp_ssl_cls(smtp_host, smtp_port, context=context, timeout=timeout) as server:
                    server.login(username, password)
                    server.send_message(msg)
            elif security == "STARTTLS":
                with self._smtp_cls(smtp_host, smtp_port, timeout=timeout) as server:
                    server.ehlo()
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                    server.login(username, password)
                    server.send_message(msg)
            else:
                with self._smtp_cls(smtp_host, smtp_port, timeout=timeout) as server:
                    server.login(username, password)
                    server.send_message(msg)
            return True, None
        except smtplib.SMTPAuthenticationError:
            return False, "SMTP authentication failed. Verify SMTP_USERNAME and App Password in SQLite."
        except Exception as exc:
            return False, f"SMTP error {exc}"

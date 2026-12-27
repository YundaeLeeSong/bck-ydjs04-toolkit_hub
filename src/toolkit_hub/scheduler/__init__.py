"""Time & Schedule Manager domain module (timezone, repositories, ICS, Zoom, SMTP reports)."""

from .ics_builder import IcsCalendarBuilder, escape_ics_text
from .report_service import SmtpMailGateway, StudentReportBuilder, format_session_status_tag
from .repositories import ScheduleRepository, StudentRepository, TokenRepository
from .routes import scheduler_bp
from .service import SchedulerService
from .timezone import (
    IANA_FALLBACK_OFFSETS,
    US_DST_ZONES,
    format_offset_minutes,
    is_us_dst,
    resolve_local_datetime_info,
)
from .token_catalog import TOKEN_METADATA_CATALOG
from .zoom_client import ZoomOAuthClient

__all__ = [
    "IANA_FALLBACK_OFFSETS",
    "IcsCalendarBuilder",
    "ScheduleRepository",
    "SchedulerService",
    "SmtpMailGateway",
    "StudentReportBuilder",
    "StudentRepository",
    "TOKEN_METADATA_CATALOG",
    "TokenRepository",
    "US_DST_ZONES",
    "ZoomOAuthClient",
    "escape_ics_text",
    "format_offset_minutes",
    "format_session_status_tag",
    "is_us_dst",
    "resolve_local_datetime_info",
    "scheduler_bp",
]

from __future__ import annotations

from datetime import datetime

from .timezone import US_DST_ZONES, format_offset_minutes, resolve_local_datetime_info


def escape_ics_text(text: str) -> str:
    """Escape RFC 5545 reserved characters in an iCalendar text value.

    @param text Raw text string.
    @returns Escaped RFC 5545 text string.
    """
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


# [1] Builder Pattern: assemble multi-section RFC 5545 iCalendar output step by step
class IcsCalendarBuilder:
    """Fluent builder producing RFC 5545 .ics calendars with local VTIMEZONE blocks."""

    def __init__(self, default_timezone: str = "America/New_York") -> None:
        """Initialize the calendar builder with a fallback IANA timezone.

        @param default_timezone Default IANA timezone identifier for calendar metadata.
        """
        self._default_tz = (default_timezone or "America/New_York").strip() or "America/New_York"
        self._events: list[dict] = []

    # [2] Builder Pattern: accumulate event records prior to final serialization
    def add_events(self, schedules: list[dict]) -> "IcsCalendarBuilder":
        """Append enriched schedule dictionaries to be serialized as VEVENT blocks.

        @param schedules List of schedule dicts from ScheduleRepository.list_schedules.
        @returns Self for fluent chaining.
        """
        self._events.extend(schedules)
        return self

    @staticmethod
    def _build_vtimezone_block(tz_name: str, sample_dt_str: str) -> list[str]:
        """Construct an RFC 5545 VTIMEZONE definition for tz_name."""
        if tz_name in US_DST_ZONES:
            std_off, std_abbr, dst_off, dst_abbr = US_DST_ZONES[tz_name]
            std_str = format_offset_minutes(std_off, with_colon=False)
            dst_str = format_offset_minutes(dst_off, with_colon=False)
            return [
                "BEGIN:VTIMEZONE",
                f"TZID:{tz_name}",
                f"X-LIC-LOCATION:{tz_name}",
                "BEGIN:DAYLIGHT",
                f"TZOFFSETFROM:{std_str}",
                f"TZOFFSETTO:{dst_str}",
                f"TZNAME:{dst_abbr}",
                "DTSTART:19700308T020000",
                "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU",
                "END:DAYLIGHT",
                "BEGIN:STANDARD",
                f"TZOFFSETFROM:{dst_str}",
                f"TZOFFSETTO:{std_str}",
                f"TZNAME:{std_abbr}",
                "DTSTART:19701101T020000",
                "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU",
                "END:STANDARD",
                "END:VTIMEZONE",
            ]

        info = resolve_local_datetime_info(sample_dt_str, tz_name, 60)
        off_str = info["utc_offset_compact"]
        return [
            "BEGIN:VTIMEZONE",
            f"TZID:{tz_name}",
            f"X-LIC-LOCATION:{tz_name}",
            "BEGIN:STANDARD",
            f"TZOFFSETFROM:{off_str}",
            f"TZOFFSETTO:{off_str}",
            f"TZNAME:{info['tz_abbr']}",
            "DTSTART:19700101T000000",
            "END:STANDARD",
            "END:VTIMEZONE",
        ]

    # [3] Builder Pattern: emit the finalized CRLF-delimited VCALENDAR document
    def build(self) -> str:
        """Serialize headers, deduplicated VTIMEZONE definitions, and VEVENT blocks.

        @returns Complete RFC 5545 iCalendar string with CRLF line endings.
        """
        primary_tz = self._default_tz
        if self._events and self._events[0].get("timezone"):
            primary_tz = self._events[0]["timezone"]

        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Toolkit Hub//Time and Schedule Manager//EN",
            "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH",
            f"X-WR-CALNAME:Tutoring & Session Schedule ({primary_tz})",
            f"X-WR-TIMEZONE:{primary_tz}",
        ]

        seen_tz: dict[str, str] = {}
        fallback_dt = datetime.now().strftime("%Y-%m-%dT%H:%M")
        for entry in self._events:
            tz_id = (entry.get("timezone") or primary_tz).strip() or primary_tz
            if tz_id not in seen_tz:
                seen_tz[tz_id] = entry.get("start_time_local") or fallback_dt
        if not seen_tz:
            seen_tz[primary_tz] = fallback_dt

        for tz_id, sample_dt in seen_tz.items():
            lines.extend(self._build_vtimezone_block(tz_id, sample_dt))

        for entry in self._events:
            tz_id = (entry.get("timezone") or primary_tz).strip() or primary_tz
            dur = int(entry.get("duration_min", 60) or 60)
            t_info = resolve_local_datetime_info(entry.get("start_time_local", ""), tz_id, dur)
            uid = entry.get("schedule_uid") or f"sch_{entry.get('id', '0')}"
            topic = entry.get("topic_code") or entry.get("student_name") or "Session"

            desc_parts = [
                f"Student: {entry.get('student_name', '')}",
                f"Local Time: {t_info['display_local']}",
                f"Duration: {dur} min",
                f"Status: {'Completed' if entry.get('is_done') else 'Pending'}",
            ]
            if entry.get("zoom_join_url"):
                desc_parts.append(f"Zoom Link: {entry['zoom_join_url']}")

            lines.extend(
                [
                    "BEGIN:VEVENT",
                    f"UID:{uid}@toolkit-hub.local",
                    f"DTSTAMP:{t_info['ics_dtstart']}",
                    f"DTSTART;TZID={tz_id}:{t_info['ics_dtstart']}",
                    f"DTEND;TZID={tz_id}:{t_info['ics_dtend']}",
                    f"SUMMARY:{escape_ics_text(topic)}",
                    f"DESCRIPTION:{escape_ics_text(chr(10).join(desc_parts))}",
                    *(
                        [f"LOCATION:{escape_ics_text(entry['zoom_join_url'])}"]
                        if entry.get("zoom_join_url")
                        else []
                    ),
                    "STATUS:CONFIRMED",
                    "END:VEVENT",
                ]
            )

        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"

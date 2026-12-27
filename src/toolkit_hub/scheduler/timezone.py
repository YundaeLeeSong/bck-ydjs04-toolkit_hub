from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Standard fallback UTC offsets (minutes, abbreviation) when tzdata is absent on Windows
IANA_FALLBACK_OFFSETS: dict[str, tuple[int, str]] = {
    "UTC": (0, "UTC"),
    "Etc/UTC": (0, "UTC"),
    "America/New_York": (-300, "EST"),
    "America/Detroit": (-300, "EST"),
    "America/Toronto": (-300, "EST"),
    "America/Chicago": (-360, "CST"),
    "America/Mexico_City": (-360, "CST"),
    "America/Denver": (-420, "MST"),
    "America/Phoenix": (-420, "MST"),
    "America/Los_Angeles": (-480, "PST"),
    "America/Vancouver": (-480, "PST"),
    "America/Anchorage": (-540, "AKST"),
    "Pacific/Honolulu": (-600, "HST"),
    "America/Sao_Paulo": (-180, "BRT"),
    "Europe/London": (0, "GMT"),
    "Europe/Dublin": (0, "GMT"),
    "Europe/Paris": (60, "CET"),
    "Europe/Berlin": (60, "CET"),
    "Europe/Madrid": (60, "CET"),
    "Europe/Rome": (60, "CET"),
    "Asia/Seoul": (540, "KST"),
    "Asia/Tokyo": (540, "JST"),
    "Asia/Shanghai": (480, "CST"),
    "Asia/Hong_Kong": (480, "HKT"),
    "Asia/Taipei": (480, "CST"),
    "Asia/Singapore": (480, "SGT"),
    "Asia/Kolkata": (330, "IST"),
    "Asia/Dubai": (240, "GST"),
    "Australia/Sydney": (600, "AEST"),
    "Pacific/Auckland": (720, "NZST"),
}

# US DST zones shifting +60 minutes between 2nd Sunday in March and 1st Sunday in November
US_DST_ZONES: dict[str, tuple[int, str, int, str]] = {
    "America/New_York": (-300, "EST", -240, "EDT"),
    "America/Detroit": (-300, "EST", -240, "EDT"),
    "America/Toronto": (-300, "EST", -240, "EDT"),
    "America/Chicago": (-360, "CST", -300, "CDT"),
    "America/Denver": (-420, "MST", -360, "MDT"),
    "America/Los_Angeles": (-480, "PST", -420, "PDT"),
    "America/Vancouver": (-480, "PST", -420, "PDT"),
    "America/Anchorage": (-540, "AKST", -480, "AKDT"),
}


def is_us_dst(dt_naive: datetime) -> bool:
    """Determine whether a naive local datetime falls within US Daylight Saving Time.

    @param dt_naive Naive local datetime object.
    @returns True if within the US DST window, else False.
    """
    year = dt_naive.year
    march_first = datetime(year, 3, 1)
    first_sun_march = 1 + ((6 - march_first.weekday()) % 7)
    dst_start = datetime(year, 3, first_sun_march + 7, 2, 0)

    nov_first = datetime(year, 11, 1)
    first_sun_nov = 1 + ((6 - nov_first.weekday()) % 7)
    dst_end = datetime(year, 11, first_sun_nov, 2, 0)
    return dst_start <= dt_naive < dst_end


def format_offset_minutes(total_minutes: int, *, with_colon: bool = True) -> str:
    """Format a signed UTC offset in minutes into +HH:MM or +HHMM notation.

    @param total_minutes Signed offset from UTC in minutes.
    @param with_colon True for '+HH:MM', False for '+HHMM'.
    @returns Formatted UTC offset string.
    """
    sign = "+" if total_minutes >= 0 else "-"
    abs_min = abs(total_minutes)
    hrs, mins = divmod(abs_min, 60)
    return f"{sign}{hrs:02d}:{mins:02d}" if with_colon else f"{sign}{hrs:02d}{mins:02d}"


def resolve_local_datetime_info(
    start_time_local: str,
    tz_name: str = "America/New_York",
    duration_min: int = 60,
) -> dict:
    """Resolve a naive local datetime and IANA timezone into offset and display metadata.

    @param start_time_local Local wall-clock string ('YYYY-MM-DDTHH:MM' or 'YYYY-MM-DD HH:MM').
    @param tz_name IANA timezone identifier (e.g. 'America/New_York', 'Asia/Seoul').
    @param duration_min Session duration in minutes (minimum 1).
    @returns Dictionary containing normalized start/end times, offsets, ICS stamps, and display string.
    """
    cleaned = (start_time_local or "").strip().replace(" ", "T")
    if len(cleaned) == 19 and cleaned[16] == ":":
        cleaned = cleaned[:16]
    try:
        dt_start = datetime.strptime(cleaned, "%Y-%m-%dT%H:%M")
    except ValueError:
        dt_start = datetime.now().replace(second=0, microsecond=0)

    dur = max(1, int(duration_min or 60))
    dt_end = dt_start + timedelta(minutes=dur)
    clean_tz = (tz_name or "America/New_York").strip() or "America/New_York"

    offset_minutes = -300
    tz_abbr = "LOC"
    try:
        z_info = ZoneInfo(clean_tz)
        dt_aware = dt_start.replace(tzinfo=z_info)
        utcoff = dt_aware.utcoffset()
        if utcoff is not None:
            offset_minutes = int(utcoff.total_seconds() // 60)
        tz_abbr = dt_aware.tzname() or clean_tz
    except (ZoneInfoNotFoundError, Exception):
        if clean_tz in US_DST_ZONES:
            std_off, std_abbr, dst_off, dst_abbr = US_DST_ZONES[clean_tz]
            offset_minutes, tz_abbr = (dst_off, dst_abbr) if is_us_dst(dt_start) else (std_off, std_abbr)
        elif clean_tz in IANA_FALLBACK_OFFSETS:
            offset_minutes, tz_abbr = IANA_FALLBACK_OFFSETS[clean_tz]
        else:
            local_aware = dt_start.astimezone()
            utcoff = local_aware.utcoffset()
            if utcoff is not None:
                offset_minutes = int(utcoff.total_seconds() // 60)
            tz_abbr = local_aware.tzname() or "LOC"

    offset_colon = format_offset_minutes(offset_minutes, with_colon=True)
    offset_compact = format_offset_minutes(offset_minutes, with_colon=False)

    same_day = dt_start.date() == dt_end.date()
    weekday_date = dt_start.strftime("%a, %b %d, %Y")
    start_hm = dt_start.strftime("%H:%M")
    end_hm = dt_end.strftime("%H:%M") if same_day else dt_end.strftime("%Y-%m-%d %H:%M")
    display_local = f"{weekday_date} | {start_hm} - {end_hm} {tz_abbr} (UTC{offset_colon})"

    return {
        "start_time_local": dt_start.strftime("%Y-%m-%dT%H:%M"),
        "end_time_local": dt_end.strftime("%Y-%m-%dT%H:%M"),
        "date_str": dt_start.strftime("%Y-%m-%d"),
        "time_str": start_hm,
        "end_time_str": end_hm,
        "weekday": dt_start.strftime("%a"),
        "timezone": clean_tz,
        "tz_abbr": tz_abbr,
        "utc_offset": offset_colon,
        "utc_offset_compact": offset_compact,
        "offset_minutes": offset_minutes,
        "ics_dtstart": dt_start.strftime("%Y%m%dT%H%M%S"),
        "ics_dtend": dt_end.strftime("%Y%m%dT%H%M%S"),
        "display_local": display_local,
    }

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from ..infra.database import DatabaseManager, generate_uid, utc_now
from .timezone import resolve_local_datetime_info
from .token_catalog import TOKEN_METADATA_CATALOG


# [1] Repository Pattern (Tokens): encapsulate SQLite persistence and masking for api_tokens
class TokenRepository:
    """SQLite repository for Zoom OAuth and Gmail SMTP configuration and cached tokens."""

    def __init__(self, db: DatabaseManager, catalog: dict[str, dict] | None = None) -> None:
        """Bind the token repository to a DatabaseManager and metadata catalog.

        @param db Shared DatabaseManager instance.
        @param catalog Optional metadata catalog (defaults to TOKEN_METADATA_CATALOG).
        """
        self._db = db
        self._catalog = catalog or TOKEN_METADATA_CATALOG

    def _format_row(self, row: sqlite3.Row | dict, *, mask_secrets: bool = False) -> dict:
        """Enrich an api_tokens row with catalog UX labels and optional secret masking."""
        item = dict(row)
        t_key = item.get("token_key", "")
        spec = self._catalog.get(t_key, {})

        default_val = spec.get("default_value", "")
        raw_val = item.get("token_value") or ""

        item["label"] = spec.get("label", t_key)
        item["category"] = spec.get("category", "optional_setting")
        item["is_required"] = bool(spec.get("is_required", False))
        item["default_value"] = default_val
        item["input_type"] = spec.get("input_type", "password" if item.get("is_secret") else "text")
        item["options"] = spec.get("options", [])
        item["placeholder"] = spec.get("placeholder", "")
        item["help_text"] = spec.get("help_text", "")
        item["is_secret"] = bool(item.get("is_secret", 0))
        item["is_configured"] = bool(raw_val.strip())

        if mask_secrets and item["is_secret"] and raw_val:
            item["masked_value"] = f"{raw_val[:4]}...{raw_val[-4:]}" if len(raw_val) > 8 else "********"
            item["token_value"] = ""
        else:
            item["masked_value"] = raw_val
        return item

    def list_tokens(self, *, mask_secrets: bool = False) -> list[dict]:
        """List all persisted API tokens ordered according to the catalog definition."""
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM api_tokens ORDER BY id ASC")
            rows = cursor.fetchall()

        catalog_keys = list(self._catalog.keys())
        formatted = [self._format_row(r, mask_secrets=mask_secrets) for r in rows]
        formatted.sort(
            key=lambda x: catalog_keys.index(x["token_key"]) if x["token_key"] in catalog_keys else 999
        )
        return formatted

    def get_readiness_status(self, *, mask_secrets: bool = True) -> dict:
        """Evaluate whether required Zoom OAuth and Gmail SMTP keys are configured."""
        tokens = self.list_tokens(mask_secrets=mask_secrets)
        by_key = {t["token_key"]: t for t in tokens}

        missing_zoom = [
            k
            for k, spec in self._catalog.items()
            if spec["service_name"] == "zoom"
            and spec["is_required"]
            and not by_key.get(k, {}).get("is_configured")
        ]
        missing_smtp = [
            k
            for k, spec in self._catalog.items()
            if spec["service_name"] == "smtp"
            and spec["is_required"]
            and not by_key.get(k, {}).get("is_configured")
        ]
        non_interactive = by_key.get("EMAIL_NONINTERACTIVE", {}).get("token_value", "0")

        return {
            "zoom_ready": len(missing_zoom) == 0,
            "smtp_ready": len(missing_smtp) == 0,
            "missing_zoom_keys": missing_zoom,
            "missing_smtp_keys": missing_smtp,
            "email_noninteractive": str(non_interactive).strip() == "1",
            "configured_count": sum(1 for t in tokens if t["is_configured"]),
            "total_count": len(tokens),
            "tokens": tokens,
        }

    def reset_to_defaults(self, service_name: str | None = None) -> dict:
        """Clear persisted credentials while restoring catalog defaults for trivial settings."""
        now = utc_now()
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            for t_key, spec in self._catalog.items():
                if service_name and spec["service_name"] != service_name:
                    continue
                cursor.execute(
                    "UPDATE api_tokens SET token_value = ?, expires_at = NULL, updated_at = ? WHERE token_key = ?",
                    (spec.get("default_value", ""), now, t_key),
                )
        return self.get_readiness_status(mask_secrets=True)

    def get_token(self, identifier: int | str, *, mask_secrets: bool = False) -> dict | None:
        """Retrieve a single API token record by integer id, token_uid, or token_key."""
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            row = None
            if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
                cursor.execute("SELECT * FROM api_tokens WHERE id = ?", (int(identifier),))
                row = cursor.fetchone()
            if not row and isinstance(identifier, str):
                cleaned = identifier.strip()
                cursor.execute(
                    "SELECT * FROM api_tokens WHERE token_uid = ? OR UPPER(token_key) = UPPER(?)",
                    (cleaned, cleaned),
                )
                row = cursor.fetchone()
            return self._format_row(row, mask_secrets=mask_secrets) if row else None

    def get_effective_env_map(self) -> dict[str, str]:
        """Build a merged dictionary of catalog trivial defaults overridden by SQLite values."""
        env_map: dict[str, str] = {
            k: spec["default_value"]
            for k, spec in self._catalog.items()
            if spec.get("default_value")
        }
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT token_key, token_value FROM api_tokens")
            for row in cursor.fetchall():
                val = row["token_value"]
                if val is not None and str(val).strip() != "":
                    env_map[row["token_key"]] = str(val).strip()
        return env_map

    def upsert_token(
        self,
        token_key: str,
        token_value: str,
        *,
        service_name: str | None = None,
        is_secret: bool | None = None,
        expires_at: str | None = None,
    ) -> dict:
        """Insert or update an API token and invalidate cached Zoom OAuth token on credential change."""
        clean_key = (token_key or "").strip().upper()
        if not clean_key:
            raise ValueError("token_key is required")

        inferred_service = service_name or ("zoom" if clean_key.startswith("ZOOM_") else "smtp")
        inferred_secret = (
            int(bool(is_secret))
            if is_secret is not None
            else (1 if any(s in clean_key for s in ("SECRET", "PASSWORD", "TOKEN")) else 0)
        )
        now = utc_now()

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM api_tokens WHERE UPPER(token_key) = ?", (clean_key,))
            existing = cursor.fetchone()

            if existing:
                eff_service = service_name if service_name is not None else existing["service_name"]
                eff_secret = int(bool(is_secret)) if is_secret is not None else existing["is_secret"]
                eff_expires = expires_at if expires_at is not None else existing["expires_at"]
                cursor.execute(
                    """
                    UPDATE api_tokens
                    SET token_value = ?, service_name = ?, is_secret = ?, expires_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (str(token_value).strip(), eff_service, eff_secret, eff_expires, now, existing["id"]),
                )
                target_id = existing["id"]
            else:
                cursor.execute(
                    """
                    INSERT INTO api_tokens (
                        token_uid, service_name, token_key, token_value,
                        is_secret, expires_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        generate_uid("tok"),
                        inferred_service,
                        clean_key,
                        str(token_value).strip(),
                        inferred_secret,
                        expires_at,
                        now,
                        now,
                    ),
                )
                target_id = int(cursor.lastrowid)

            if clean_key in ("ZOOM_ACCOUNT_ID", "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET"):
                cursor.execute(
                    "UPDATE api_tokens SET token_value = '', expires_at = NULL, updated_at = ? "
                    "WHERE token_key = 'ZOOM_ACCESS_TOKEN'",
                    (now,),
                )

            cursor.execute("SELECT * FROM api_tokens WHERE id = ?", (target_id,))
            return self._format_row(cursor.fetchone(), mask_secrets=False)

    def upsert_bulk(self, tokens_dict: dict[str, str]) -> list[dict]:
        """Batch-upsert tokens while preserving existing secrets when UI submits blank strings."""
        for key, val in (tokens_dict or {}).items():
            if val is None:
                continue
            clean_key = str(key).strip().upper()
            if not clean_key:
                continue
            existing = self.get_token(clean_key, mask_secrets=False)
            if existing and existing["is_secret"] and str(val).strip() == "" and existing["token_value"]:
                continue
            self.upsert_token(clean_key, str(val).strip())
        return self.list_tokens(mask_secrets=True)

    def delete_token(self, identifier: int | str) -> bool:
        """Clear a catalog token or delete a custom token, cascading Zoom token invalidation."""
        existing = self.get_token(identifier, mask_secrets=False)
        if not existing:
            return False
        now = utc_now()
        t_key = existing["token_key"]
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            if t_key in self._catalog:
                cursor.execute(
                    "UPDATE api_tokens SET token_value = '', expires_at = NULL, updated_at = ? WHERE id = ?",
                    (now, existing["id"]),
                )
                if t_key in ("ZOOM_ACCOUNT_ID", "ZOOM_CLIENT_ID", "ZOOM_CLIENT_SECRET"):
                    cursor.execute(
                        "UPDATE api_tokens SET token_value = '', expires_at = NULL, updated_at = ? "
                        "WHERE token_key = 'ZOOM_ACCESS_TOKEN'",
                        (now,),
                    )
            else:
                cursor.execute("DELETE FROM api_tokens WHERE id = ?", (existing["id"],))
        return True


# [1] Repository Pattern (Students): encapsulate SQLite persistence for the students table
class StudentRepository:
    """SQLite persistence repository for student directory records."""

    def __init__(self, db: DatabaseManager) -> None:
        """Bind the student repository to an injected DatabaseManager."""
        self._db = db

    @staticmethod
    def _parse_emails(emails: list[str] | str | None) -> list[str]:
        if isinstance(emails, str):
            return [e.strip() for e in emails.replace(";", ",").split(",") if e.strip()]
        if isinstance(emails, list):
            return [str(e).strip() for e in emails if str(e).strip()]
        return []

    @staticmethod
    def _format_row(conn: sqlite3.Connection, row: sqlite3.Row | dict) -> dict:
        item = dict(row)
        try:
            parsed = json.loads(item.get("emails_json") or "[]")
            item["emails"] = [str(e).strip() for e in parsed if str(e).strip()]
        except Exception:
            item["emails"] = []

        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT COUNT(*) AS total_sessions,
                   SUM(CASE WHEN is_done = 1 THEN 1 ELSE 0 END) AS done_sessions,
                   SUM(CASE WHEN is_paid = 1 THEN 1 ELSE 0 END) AS paid_sessions
            FROM schedules
            WHERE student_id = ?
            """,
            (item["id"],),
        )
        stats = cursor.fetchone()
        item["total_sessions"] = int(stats["total_sessions"] or 0) if stats else 0
        item["done_sessions"] = int(stats["done_sessions"] or 0) if stats else 0
        item["paid_sessions"] = int(stats["paid_sessions"] or 0) if stats else 0
        item["is_archived"] = bool(item.get("is_archived", 0))
        return item

    def create(
        self,
        name: str,
        *,
        username: str = "",
        emails: list[str] | str | None = None,
        timezone: str = "America/New_York",
        is_archived: bool = False,
    ) -> dict:
        """Create a new student record with a unique std_<12-hex> identifier."""
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Student name is required")

        email_list = self._parse_emails(emails)
        clean_tz = (timezone or "America/New_York").strip() or "America/New_York"
        now = utc_now()

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO students (
                    student_uid, name, username, emails_json, timezone,
                    is_archived, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    generate_uid("std"),
                    clean_name,
                    (username or "").strip(),
                    json.dumps(email_list),
                    clean_tz,
                    1 if is_archived else 0,
                    now,
                    now,
                ),
            )
            student_id = int(cursor.lastrowid)
            cursor.execute("SELECT * FROM students WHERE id = ?", (student_id,))
            return self._format_row(conn, cursor.fetchone())

    def list_students(
        self,
        *,
        include_archived: bool = True,
        archived_only: bool | None = None,
    ) -> list[dict]:
        """List students filtered by active/archive view and ordered by name."""
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            if archived_only is True:
                cursor.execute("SELECT * FROM students WHERE is_archived = 1 ORDER BY LOWER(name) ASC, id ASC")
            elif archived_only is False or not include_archived:
                cursor.execute("SELECT * FROM students WHERE is_archived = 0 ORDER BY LOWER(name) ASC, id ASC")
            else:
                cursor.execute("SELECT * FROM students ORDER BY is_archived ASC, LOWER(name) ASC, id ASC")
            return [self._format_row(conn, row) for row in cursor.fetchall()]

    def get(self, identifier: int | str) -> dict | None:
        """Retrieve a single student by integer id, student_uid, or case-insensitive name."""
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            row = None
            if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
                cursor.execute("SELECT * FROM students WHERE id = ?", (int(identifier),))
                row = cursor.fetchone()
            if not row and isinstance(identifier, str):
                cursor.execute(
                    "SELECT * FROM students WHERE student_uid = ? OR LOWER(name) = LOWER(?)",
                    (identifier, identifier.strip()),
                )
                row = cursor.fetchone()
            return self._format_row(conn, row) if row else None

    def update(
        self,
        identifier: int | str,
        *,
        name: str | None = None,
        username: str | None = None,
        emails: list[str] | str | None = None,
        timezone: str | None = None,
        is_archived: bool | None = None,
    ) -> dict | None:
        """Update an existing student record and return the enriched row."""
        existing = self.get(identifier)
        if not existing:
            return None

        new_name = (name.strip() if name is not None else existing["name"]) or existing["name"]
        new_user = username.strip() if username is not None else existing["username"]
        new_tz = (timezone.strip() if timezone is not None else existing["timezone"]) or existing["timezone"]
        new_arch = (1 if is_archived else 0) if is_archived is not None else (1 if existing["is_archived"] else 0)
        email_list = self._parse_emails(emails) if emails is not None else existing["emails"]

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE students
                SET name = ?, username = ?, emails_json = ?, timezone = ?, is_archived = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_name, new_user, json.dumps(email_list), new_tz, new_arch, utc_now(), existing["id"]),
            )
            cursor.execute("SELECT * FROM students WHERE id = ?", (existing["id"],))
            return self._format_row(conn, cursor.fetchone())

    def delete(self, identifier: int | str) -> bool:
        """Delete a student record (cascading to child schedules)."""
        existing = self.get(identifier)
        if not existing:
            return False
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM students WHERE id = ?", (existing["id"],))
        return True

    def bulk_action(self, action: str, student_ids: list[int]) -> int:
        """Execute bulk archive, unarchive, or delete across student IDs."""
        clean_ids = [int(i) for i in (student_ids or []) if str(i).isdigit()]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            if action == "archive":
                cursor.execute(
                    f"UPDATE students SET is_archived = 1, updated_at = ? WHERE id IN ({placeholders})",
                    [utc_now(), *clean_ids],
                )
            elif action == "unarchive":
                cursor.execute(
                    f"UPDATE students SET is_archived = 0, updated_at = ? WHERE id IN ({placeholders})",
                    [utc_now(), *clean_ids],
                )
            elif action == "delete":
                cursor.execute(f"DELETE FROM students WHERE id IN ({placeholders})", clean_ids)
            else:
                raise ValueError(f"Unsupported bulk student action {action}")
            return cursor.rowcount


# [1] Repository Pattern (Schedules): encapsulate SQLite persistence for localized schedules
class ScheduleRepository:
    """SQLite persistence repository for student session schedules."""

    def __init__(self, db: DatabaseManager, student_repo: StudentRepository) -> None:
        """Bind the schedule repository to a DatabaseManager and StudentRepository."""
        self._db = db
        self._students = student_repo

    def create(
        self,
        student_id: int | str,
        start_time_local: str,
        *,
        timezone: str = "America/New_York",
        duration_min: int = 60,
        note: str = "",
        is_paid: bool = False,
        is_done: bool = False,
    ) -> dict:
        """Create a new localized schedule record with a unique sch_<12-hex> ID."""
        student = self._students.get(student_id)
        if not student:
            raise ValueError("Valid student is required to create a schedule")

        dur = max(1, int(duration_min or 60))
        tz_id = (timezone or student.get("timezone") or "America/New_York").strip()
        t_info = resolve_local_datetime_info(start_time_local, tz_id, dur)
        now = utc_now()

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO schedules (
                    schedule_uid, student_id, start_time_local, timezone, utc_offset,
                    duration_min, note, is_paid, is_done, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    generate_uid("sch"),
                    student["id"],
                    t_info["start_time_local"],
                    t_info["timezone"],
                    t_info["utc_offset"],
                    dur,
                    (note or "").strip(),
                    1 if is_paid else 0,
                    1 if is_done else 0,
                    now,
                    now,
                ),
            )
            new_id = int(cursor.lastrowid)
        return self.get(new_id)  # type: ignore[return-value]

    def list_schedules(
        self,
        *,
        student_identifier: int | str | None = None,
        archived_only: bool | None = None,
    ) -> list[dict]:
        """List schedules enriched with sequential topic codes and local timezone metadata."""
        filter_student_id = None
        if student_identifier is not None and str(student_identifier).strip() != "":
            st = self._students.get(student_identifier)
            if not st:
                return []
            filter_student_id = st["id"]

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT sc.*,
                       st.student_uid,
                       st.name AS student_name,
                       st.username AS student_username,
                       st.emails_json AS student_emails_json,
                       st.is_archived AS student_is_archived
                FROM schedules sc
                JOIN students st ON st.id = sc.student_id
                ORDER BY LOWER(st.name) ASC, sc.start_time_local ASC, sc.id ASC
                """
            )
            rows = cursor.fetchall()

        per_student_counter: dict[int, int] = {}
        results: list[dict] = []
        for row in rows:
            item = dict(row)
            s_id = item["student_id"]
            per_student_counter[s_id] = per_student_counter.get(s_id, 0) + 1
            seq_num = per_student_counter[s_id]

            if filter_student_id is not None and s_id != filter_student_id:
                continue

            is_arch = bool(item.get("is_archived", 0))
            if archived_only is True and not is_arch:
                continue
            if archived_only is False and is_arch:
                continue

            item["session_number"] = seq_num
            item["topic_code"] = f"{item['student_name']}{seq_num:02d}"
            item["is_paid"] = bool(item.get("is_paid", 0))
            item["is_done"] = bool(item.get("is_done", 0))
            item["is_archived"] = is_arch
            item["student_is_archived"] = bool(item.get("student_is_archived", 0))
            try:
                item["student_emails"] = json.loads(item.get("student_emails_json") or "[]")
            except Exception:
                item["student_emails"] = []

            t_info = resolve_local_datetime_info(
                item["start_time_local"],
                item["timezone"],
                item["duration_min"],
            )
            item.update(
                {
                    "end_time_local": t_info["end_time_local"],
                    "date_str": t_info["date_str"],
                    "time_str": t_info["time_str"],
                    "end_time_str": t_info["end_time_str"],
                    "weekday": t_info["weekday"],
                    "tz_abbr": t_info["tz_abbr"],
                    "utc_offset": t_info["utc_offset"],
                    "display_local": t_info["display_local"],
                }
            )
            results.append(item)
        return results

    def get(self, identifier: int | str) -> dict | None:
        """Retrieve a single enriched schedule by integer id or schedule_uid."""
        for item in self.list_schedules():
            if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
                if item["id"] == int(identifier):
                    return item
            if isinstance(identifier, str) and item["schedule_uid"] == identifier:
                return item
        return None

    def update(
        self,
        identifier: int | str,
        *,
        student_id: int | str | None = None,
        start_time_local: str | None = None,
        timezone: str | None = None,
        duration_min: int | None = None,
        note: str | None = None,
        is_paid: bool | None = None,
        is_done: bool | None = None,
        is_archived: bool | None = None,
        zoom_meeting_id: str | None = None,
        zoom_join_url: str | None = None,
    ) -> dict | None:
        """Update a schedule record and recalculate local UTC offset if time changes."""
        existing = self.get(identifier)
        if not existing:
            return None

        eff_student_id = existing["student_id"]
        if student_id is not None:
            st = self._students.get(student_id)
            if st:
                eff_student_id = st["id"]

        eff_start = start_time_local if start_time_local is not None else existing["start_time_local"]
        eff_tz = timezone if timezone is not None else existing["timezone"]
        eff_dur = max(1, int(duration_min if duration_min is not None else existing["duration_min"]))
        t_info = resolve_local_datetime_info(eff_start, eff_tz, eff_dur)

        eff_note = note.strip() if note is not None else existing["note"]
        eff_paid = (1 if is_paid else 0) if is_paid is not None else (1 if existing["is_paid"] else 0)
        eff_done = (1 if is_done else 0) if is_done is not None else (1 if existing["is_done"] else 0)
        eff_arch = (1 if is_archived else 0) if is_archived is not None else (1 if existing["is_archived"] else 0)
        eff_z_id = zoom_meeting_id if zoom_meeting_id is not None else existing.get("zoom_meeting_id")
        eff_z_url = zoom_join_url if zoom_join_url is not None else existing.get("zoom_join_url")

        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE schedules
                SET student_id = ?, start_time_local = ?, timezone = ?, utc_offset = ?,
                    duration_min = ?, note = ?, is_paid = ?, is_done = ?, is_archived = ?,
                    zoom_meeting_id = ?, zoom_join_url = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    eff_student_id,
                    t_info["start_time_local"],
                    t_info["timezone"],
                    t_info["utc_offset"],
                    eff_dur,
                    eff_note,
                    eff_paid,
                    eff_done,
                    eff_arch,
                    eff_z_id,
                    eff_z_url,
                    utc_now(),
                    existing["id"],
                ),
            )
        return self.get(existing["id"])

    def delete(self, identifier: int | str) -> bool:
        """Delete a single schedule record."""
        existing = self.get(identifier)
        if not existing:
            return False
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM schedules WHERE id = ?", (existing["id"],))
        return True

    def duplicate(self, identifier: int | str, *, days_offset: int = 7) -> dict | None:
        """Clone an existing schedule shifted forward by days_offset preserving local time."""
        existing = self.get(identifier)
        if not existing:
            return None
        try:
            dt = datetime.strptime(existing["start_time_local"], "%Y-%m-%dT%H:%M")
        except ValueError:
            dt = datetime.now().replace(second=0, microsecond=0)
        next_dt = dt + timedelta(days=int(days_offset or 7))
        return self.create(
            student_id=existing["student_id"],
            start_time_local=next_dt.strftime("%Y-%m-%dT%H:%M"),
            timezone=existing["timezone"],
            duration_min=existing["duration_min"],
            note=existing.get("note", ""),
            is_paid=False,
            is_done=False,
        )

    def bulk_action(self, action: str, schedule_ids: list[int]) -> int:
        """Execute bulk archive, unarchive, or delete across schedule IDs."""
        clean_ids = [int(i) for i in (schedule_ids or []) if str(i).isdigit()]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            if action == "archive":
                cursor.execute(
                    f"UPDATE schedules SET is_archived = 1, updated_at = ? WHERE id IN ({placeholders})",
                    [utc_now(), *clean_ids],
                )
            elif action == "unarchive":
                cursor.execute(
                    f"UPDATE schedules SET is_archived = 0, updated_at = ? WHERE id IN ({placeholders})",
                    [utc_now(), *clean_ids],
                )
            elif action == "delete":
                cursor.execute(f"DELETE FROM schedules WHERE id IN ({placeholders})", clean_ids)
            else:
                raise ValueError(f"Unsupported bulk schedule action {action}")
            return cursor.rowcount

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


def utc_now() -> str:
    """Return the current UTC time formatted as an ISO-8601 timestamp string.

    @returns UTC timestamp string in YYYY-MM-DDTHH:MM:SSZ format.
    """
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_uid(prefix: str) -> str:
    """Generate a prefixed 12-character hexadecimal domain identifier.

    @param prefix Short entity prefix such as que, med, cut, std, sch, or tok.
    @returns Prefixed unique identifier string (<prefix>_<12-hex-chars>).
    """
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


# [1] Connection Factory and Unit of Work: centralize SQLite configuration, PRAGMA enforcement, and schema lifecycle
class DatabaseManager:
    """Manage SQLite connections, relational foreign keys, and schema migrations.

    Each domain repository depends on an injected DatabaseManager rather than
    opening global module-level connections, keeping tests and deployments isolated.
    """

    def __init__(self, db_path: Path | str) -> None:
        """Bind the database manager to a target SQLite file path.

        @param db_path Filesystem path to the SQLite database file.
        """
        self.db_path = Path(db_path)

    # [2] Connection Factory: produce Row-mapped connections with foreign key constraints enabled
    def connect(self) -> sqlite3.Connection:
        """Open a configured SQLite connection with foreign key checks enabled.

        @returns Configured sqlite3.Connection instance.
        """
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    # [3] Unit of Work: commit automatically on success and roll back on exception
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Provide a transactional SQLite connection context manager.

        @returns Context manager yielding an open sqlite3.Connection.
        """
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self, token_catalog: dict[str, dict] | None = None) -> None:
        """Create and migrate all relational tables idempotently.

        @param token_catalog Optional API token metadata catalog used to seed trivial defaults.
        """
        with self.transaction() as conn:
            cursor = conn.cursor()

            # [Table 1] YouTube download queue
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    queue_uid TEXT UNIQUE,
                    url TEXT NOT NULL,
                    title TEXT,
                    format_choice TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    file_path TEXT,
                    is_archived INTEGER DEFAULT 0,
                    created_at TEXT
                )
                """
            )
            for alter_sql in (
                "ALTER TABLE queue ADD COLUMN is_archived INTEGER DEFAULT 0",
                "ALTER TABLE queue ADD COLUMN queue_uid TEXT",
                "ALTER TABLE queue ADD COLUMN created_at TEXT",
            ):
                try:
                    cursor.execute(alter_sql)
                except sqlite3.OperationalError:
                    pass

            cursor.execute("SELECT id, queue_uid, created_at FROM queue")
            for row in cursor.fetchall():
                q_uid = row["queue_uid"] or generate_uid("que")
                c_at = row["created_at"] or utc_now()
                if not row["queue_uid"] or not row["created_at"]:
                    cursor.execute(
                        "UPDATE queue SET queue_uid = ?, created_at = ? WHERE id = ?",
                        (q_uid, c_at, row["id"]),
                    )

            # [Table 2] Persisted media objects
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS media_objects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    media_uid TEXT UNIQUE NOT NULL,
                    filename TEXT UNIQUE NOT NULL,
                    file_path TEXT NOT NULL,
                    stem TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    format_label TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    duration REAL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    video_codec TEXT,
                    audio_codec TEXT,
                    resolution TEXT,
                    stream_summary TEXT,
                    source_type TEXT NOT NULL DEFAULT 'manual_stage',
                    source_queue_id INTEGER,
                    parent_media_id INTEGER,
                    target_filename TEXT NOT NULL DEFAULT '',
                    stage_all_flag INTEGER NOT NULL DEFAULT 0,
                    last_partitioned_at TEXT,
                    is_staged INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (source_queue_id) REFERENCES queue(id) ON DELETE SET NULL,
                    FOREIGN KEY (parent_media_id) REFERENCES media_objects(id) ON DELETE SET NULL
                )
                """
            )

            # [Table 3] Persisted partition cut points
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS partition_points (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    point_uid TEXT UNIQUE NOT NULL,
                    media_id INTEGER NOT NULL,
                    timestamp_sec REAL NOT NULL,
                    is_staged INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (media_id) REFERENCES media_objects(id) ON DELETE CASCADE
                )
                """
            )

            # [Table 4] Students directory
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS students (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    student_uid TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    username TEXT NOT NULL DEFAULT '',
                    emails_json TEXT NOT NULL DEFAULT '[]',
                    timezone TEXT NOT NULL DEFAULT 'America/New_York',
                    is_archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            try:
                cursor.execute("ALTER TABLE students ADD COLUMN is_archived INTEGER NOT NULL DEFAULT 0")
            except sqlite3.OperationalError:
                pass

            # [Table 5] Localized session schedules
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    schedule_uid TEXT UNIQUE NOT NULL,
                    student_id INTEGER NOT NULL,
                    start_time_local TEXT NOT NULL,
                    timezone TEXT NOT NULL DEFAULT 'America/New_York',
                    utc_offset TEXT NOT NULL DEFAULT '-05:00',
                    duration_min INTEGER NOT NULL DEFAULT 60,
                    note TEXT NOT NULL DEFAULT '',
                    is_paid INTEGER NOT NULL DEFAULT 0,
                    is_done INTEGER NOT NULL DEFAULT 0,
                    is_archived INTEGER NOT NULL DEFAULT 0,
                    zoom_meeting_id TEXT,
                    zoom_join_url TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
                )
                """
            )
            try:
                cursor.execute("ALTER TABLE schedules ADD COLUMN is_archived INTEGER NOT NULL DEFAULT 0")
            except sqlite3.OperationalError:
                pass

            # [Table 6] Persisted API tokens and service settings
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS api_tokens (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    token_uid TEXT UNIQUE NOT NULL,
                    service_name TEXT NOT NULL,
                    token_key TEXT UNIQUE NOT NULL,
                    token_value TEXT NOT NULL DEFAULT '',
                    is_secret INTEGER NOT NULL DEFAULT 1,
                    expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

            # [Table 7] Persisted PDF documents for PDF Studio
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS pdf_documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pdf_uid TEXT UNIQUE NOT NULL,
                    filename TEXT UNIQUE NOT NULL,
                    file_path TEXT NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    source_type TEXT NOT NULL DEFAULT 'manual_stage',
                    parent_pdf_id INTEGER,
                    is_staged INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (parent_pdf_id) REFERENCES pdf_documents(id) ON DELETE SET NULL
                )
                """
            )

            if token_catalog:
                now_iso = utc_now()
                for t_key, spec in token_catalog.items():
                    cursor.execute(
                        "SELECT id, token_value FROM api_tokens WHERE token_key = ?",
                        (t_key,),
                    )
                    existing = cursor.fetchone()
                    default_val = spec.get("default_value", "")
                    if not existing:
                        cursor.execute(
                            """
                            INSERT INTO api_tokens (
                                token_uid, service_name, token_key, token_value,
                                is_secret, expires_at, created_at, updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
                            """,
                            (
                                generate_uid("tok"),
                                spec["service_name"],
                                t_key,
                                default_val,
                                1 if spec["is_secret"] else 0,
                                now_iso,
                                now_iso,
                            ),
                        )
                    elif not existing["token_value"] and default_val:
                        cursor.execute(
                            "UPDATE api_tokens SET token_value = ?, updated_at = ? WHERE id = ?",
                            (default_val, now_iso, existing["id"]),
                        )

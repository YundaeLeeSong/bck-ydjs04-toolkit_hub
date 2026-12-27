from __future__ import annotations

from ..infra.database import DatabaseManager, generate_uid, utc_now


# [1] Repository Pattern: encapsulate all SQL operations on the `queue` table
class QueueRepository:
    """SQLite persistence repository for YouTube URL queue entries."""

    def __init__(self, db: DatabaseManager) -> None:
        """Bind the repository to an injected DatabaseManager.

        @param db Shared DatabaseManager providing transactional connections.
        """
        self._db = db

    def add_item(self, url: str, title: str, format_choice: str) -> int:
        """Insert a new YouTube download queue record with a unique queue_uid.

        @param url Target YouTube video URL.
        @param title Extracted video title.
        @param format_choice Requested format key (mp4, mp3, or m4a).
        @returns Integer primary key of the inserted queue record.
        """
        queue_uid = generate_uid("que")
        now = utc_now()
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO queue (queue_uid, url, title, format_choice, status, is_archived, created_at)
                VALUES (?, ?, ?, ?, 'pending', 0, ?)
                """,
                (queue_uid, url, title, format_choice, now),
            )
            return int(cursor.lastrowid)

    def list_items(self, include_archived: bool = False) -> list[dict]:
        """List active or archived queue records ordered newest first.

        @param include_archived True to return archived records, False for active records.
        @returns List of queue record dictionaries.
        """
        flag = 1 if include_archived else 0
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM queue WHERE is_archived = ? ORDER BY id DESC",
                (flag,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def list_all_urls(self) -> list[dict]:
        """Return all stored URLs and titles ordered newest first for backup export.

        @returns List of dictionaries containing url and title keys.
        """
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT url, title FROM queue ORDER BY id DESC")
            return [dict(row) for row in cursor.fetchall()]

    def get_item(self, item_id: int) -> dict | None:
        """Retrieve a single queue record by primary key.

        @param item_id Integer primary key of the queue item.
        @returns Queue record dictionary, or None if not found.
        """
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM queue WHERE id = ?", (item_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_status(self, item_id: int, status: str, file_path: str | None = None) -> None:
        """Update the download status and optional saved file path of a queue record.

        @param item_id Integer primary key of the queue item.
        @param status Lifecycle status (pending, downloading, completed, or error).
        @param file_path Optional local filesystem path of the downloaded media file.
        """
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            if file_path:
                cursor.execute(
                    "UPDATE queue SET status = ?, file_path = ? WHERE id = ?",
                    (status, file_path, item_id),
                )
            else:
                cursor.execute(
                    "UPDATE queue SET status = ? WHERE id = ?",
                    (status, item_id),
                )

    def update_format(self, item_id: int, new_format: str) -> None:
        """Update the target output format of a queue record.

        @param item_id Integer primary key of the queue item.
        @param new_format Format key (mp4, mp3, or m4a).
        """
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE queue SET format_choice = ? WHERE id = ?",
                (new_format, item_id),
            )

    def update_archive(self, item_id: int, is_archived: int | bool) -> None:
        """Set or clear the archive flag on a queue record.

        @param item_id Integer primary key of the queue item.
        @param is_archived Truthy value for archived (1), falsy for active (0).
        """
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE queue SET is_archived = ? WHERE id = ?",
                (1 if is_archived else 0, item_id),
            )

    def delete_item(self, item_id: int) -> None:
        """Delete a queue record permanently by primary key.

        @param item_id Integer primary key of the queue item.
        """
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM queue WHERE id = ?", (item_id,))

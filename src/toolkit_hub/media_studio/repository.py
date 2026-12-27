from __future__ import annotations

import sqlite3
from pathlib import Path

from ..infra.database import DatabaseManager, generate_uid, utc_now


# [1] Repository Pattern: encapsulate SQL persistence for media_objects and partition_points
class MediaRepository:
    """SQLite persistence repository for staged media objects and partition cut points.

    Implements idempotent filesystem-sync updates (QAQC D-04) and in-place
    partition_points UID preservation (QAQC D-03).
    """

    def __init__(self, db: DatabaseManager) -> None:
        """Bind the repository to an injected DatabaseManager.

        @param db Shared DatabaseManager providing transactional connections.
        """
        self._db = db

    @staticmethod
    def _attach_partition_points(conn: sqlite3.Connection, media_row: sqlite3.Row | dict) -> dict:
        """Attach ordered child partition_points to a media_objects row dictionary."""
        item = dict(media_row)
        item["name"] = item["filename"]
        item["has_thumbnail"] = item["media_type"] == "video"
        item["stage_all_flag"] = bool(item.get("stage_all_flag", 0))
        item["is_staged"] = bool(item.get("is_staged", 1))

        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, point_uid, timestamp_sec, is_staged, created_at
            FROM partition_points
            WHERE media_id = ?
            ORDER BY timestamp_sec ASC, id ASC
            """,
            (item["id"],),
        )
        item["partition_points"] = [
            {
                "id": pt["id"],
                "point_uid": pt["point_uid"],
                "time": pt["timestamp_sec"],
                "stage": bool(pt["is_staged"]),
                "created_at": pt["created_at"],
            }
            for pt in cursor.fetchall()
        ]
        return item

    def upsert(
        self,
        filename: str,
        file_path: str,
        meta: dict,
        size_bytes: int = 0,
        source_type: str = "manual_stage",
        source_queue_id: int | None = None,
        parent_media_id: int | None = None,
        is_staged: bool = True,
    ) -> dict:
        """Create or update a persisted media object record idempotently.

        During filesystem_sync polls, skips SQLite writes when physical attributes
        are unchanged so audit updated_at timestamps remain accurate (D-04).

        @param filename Basename of the media file.
        @param file_path Resolved filesystem path.
        @param meta Stream metadata dictionary from FFmpegAdapter.probe_metadata.
        @param size_bytes File size in bytes.
        @param source_type Origin tag (youtube_queue, manual_stage, partition_clip, merge_output, filesystem_sync).
        @param source_queue_id Optional queue.id foreign key.
        @param parent_media_id Optional parent media_objects.id foreign key.
        @param is_staged Whether the file is staged in downloads/.
        @returns Enriched media object dictionary including partition_points.
        """
        now = utc_now()
        stem = Path(filename).stem
        ext = meta.get("ext") or Path(filename).suffix.lower().lstrip(".")
        format_label = meta.get("format_label") or ext.upper()
        media_type = meta.get("media_type") or "video"
        duration = meta.get("duration")
        video_codec = meta.get("video_codec")
        audio_codec = meta.get("audio_codec")
        resolution = meta.get("resolution")
        stream_summary = meta.get("stream_summary") or f"{media_type.upper()} - {format_label}"
        staged_int = 1 if is_staged else 0

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM media_objects WHERE filename = ?", (filename,))
            existing = cursor.fetchone()

            if existing:
                eff_source_type = existing["source_type"] if source_type == "filesystem_sync" else source_type
                eff_queue_id = source_queue_id if source_queue_id is not None else existing["source_queue_id"]
                eff_parent_id = parent_media_id if parent_media_id is not None else existing["parent_media_id"]

                # Skip redundant UPDATE during read-only polling when attributes match (QAQC D-04)
                unchanged = (
                    source_type == "filesystem_sync"
                    and existing["file_path"] == file_path
                    and existing["size_bytes"] == size_bytes
                    and existing["duration"] == duration
                    and existing["video_codec"] == video_codec
                    and existing["audio_codec"] == audio_codec
                    and existing["resolution"] == resolution
                    and existing["stream_summary"] == stream_summary
                    and existing["is_staged"] == staged_int
                )
                if not unchanged:
                    cursor.execute(
                        """
                        UPDATE media_objects
                        SET file_path = ?, stem = ?, ext = ?, format_label = ?, media_type = ?,
                            duration = ?, size_bytes = ?, video_codec = ?, audio_codec = ?,
                            resolution = ?, stream_summary = ?, source_type = ?,
                            source_queue_id = ?, parent_media_id = ?, is_staged = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            file_path,
                            stem,
                            ext,
                            format_label,
                            media_type,
                            duration,
                            size_bytes,
                            video_codec,
                            audio_codec,
                            resolution,
                            stream_summary,
                            eff_source_type,
                            eff_queue_id,
                            eff_parent_id,
                            staged_int,
                            now,
                            existing["id"],
                        ),
                    )
                media_id = existing["id"]
            else:
                media_uid = generate_uid("med")
                eff_source_type = "manual_stage" if source_type == "filesystem_sync" else source_type
                cursor.execute(
                    """
                    INSERT INTO media_objects (
                        media_uid, filename, file_path, stem, ext, format_label, media_type,
                        duration, size_bytes, video_codec, audio_codec, resolution, stream_summary,
                        source_type, source_queue_id, parent_media_id, target_filename,
                        stage_all_flag, is_staged, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, ?, ?, ?)
                    """,
                    (
                        media_uid,
                        filename,
                        file_path,
                        stem,
                        ext,
                        format_label,
                        media_type,
                        duration,
                        size_bytes,
                        video_codec,
                        audio_codec,
                        resolution,
                        stream_summary,
                        eff_source_type,
                        source_queue_id,
                        parent_media_id,
                        staged_int,
                        now,
                        now,
                    ),
                )
                media_id = int(cursor.lastrowid)

            cursor.execute("SELECT * FROM media_objects WHERE id = ?", (media_id,))
            return self._attach_partition_points(conn, cursor.fetchone())

    def get(self, identifier: int | str) -> dict | None:
        """Retrieve a single media object by integer id, media_uid, or filename.

        @param identifier Integer primary key, med_ UID, or filename.
        @returns Enriched media object dictionary, or None if not found.
        """
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            row = None
            if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
                cursor.execute("SELECT * FROM media_objects WHERE id = ?", (int(identifier),))
                row = cursor.fetchone()
            if not row and isinstance(identifier, str):
                cursor.execute(
                    "SELECT * FROM media_objects WHERE media_uid = ? OR filename = ?",
                    (identifier, identifier),
                )
                row = cursor.fetchone()
            return self._attach_partition_points(conn, row) if row else None

    def list_staged(self, include_unstaged: bool = False) -> list[dict]:
        """List persisted media objects ordered newest first.

        @param include_unstaged True to include historical unstaged rows.
        @returns List of enriched media object dictionaries.
        """
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            if include_unstaged:
                cursor.execute("SELECT * FROM media_objects ORDER BY updated_at DESC, id DESC")
            else:
                cursor.execute("SELECT * FROM media_objects WHERE is_staged = 1 ORDER BY id DESC")
            return [self._attach_partition_points(conn, row) for row in cursor.fetchall()]

    def sync_workspace(self, disk_files: list[dict], output_dir: Path | str) -> list[dict]:
        """Reconcile scanned workspace files with media_objects and return active items.

        @param disk_files List of metadata dicts scanned from downloads/.
        @param output_dir Workspace downloads directory path.
        @returns Enriched active media objects ordered by modified_at descending.
        """
        disk_map = {item["name"]: item for item in disk_files}
        out_path = Path(output_dir)

        for name, info in disk_map.items():
            self.upsert(
                filename=name,
                file_path=str((out_path / name).resolve()),
                meta=info,
                size_bytes=info.get("size_bytes", 0),
                source_type="filesystem_sync",
                is_staged=True,
            )

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, filename FROM media_objects WHERE is_staged = 1")
            for row in cursor.fetchall():
                if row["filename"] not in disk_map:
                    cursor.execute(
                        "UPDATE media_objects SET is_staged = 0, updated_at = ? WHERE id = ?",
                        (utc_now(), row["id"]),
                    )

            cursor.execute("SELECT * FROM media_objects WHERE is_staged = 1")
            enriched = []
            for row in cursor.fetchall():
                obj = self._attach_partition_points(conn, row)
                obj["modified_at"] = disk_map.get(obj["filename"], {}).get("modified_at", 0)
                enriched.append(obj)

        enriched.sort(key=lambda item: item.get("modified_at", 0), reverse=True)
        return enriched

    def update_work_state(
        self,
        identifier: int | str,
        target_filename: str | None = None,
        stage_all_flag: bool | None = None,
        partition_points: list | None = None,
    ) -> dict | None:
        """Persist target filename, stage flag, and partition cut points in place.

        Preserves existing point_uid rows on pointer drag updates instead of
        regenerating primary keys and UIDs on every save (QAQC D-03).

        @param identifier Media object id, media_uid, or filename.
        @param target_filename Optional target stem string.
        @param stage_all_flag Optional master staging boolean.
        @param partition_points Optional list of cut point numbers or dicts.
        @returns Updated enriched media object dictionary, or None if not found.
        """
        existing = self.get(identifier)
        if not existing:
            return None

        media_id = existing["id"]
        now = utc_now()
        eff_target = target_filename if target_filename is not None else existing.get("target_filename", "")
        eff_stage_all = (
            (1 if stage_all_flag else 0)
            if stage_all_flag is not None
            else (1 if existing.get("stage_all_flag") else 0)
        )

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE media_objects
                SET target_filename = ?, stage_all_flag = ?, updated_at = ?
                WHERE id = ?
                """,
                (eff_target.strip(), eff_stage_all, now, media_id),
            )

            if partition_points is not None:
                cursor.execute(
                    "SELECT id, point_uid FROM partition_points WHERE media_id = ?",
                    (media_id,),
                )
                existing_by_uid = {r["point_uid"]: r["id"] for r in cursor.fetchall()}

                normalized: list[tuple[str, float, int]] = []
                seen_times: set[float] = set()
                for pt in partition_points:
                    if isinstance(pt, (int, float)):
                        t_sec = float(pt)
                        is_stg = eff_stage_all
                        p_uid = generate_uid("cut")
                    else:
                        t_sec = float(pt.get("time", pt.get("timestamp_sec", 0)) or 0)
                        is_stg = 1 if (pt.get("stage") or pt.get("is_staged") or eff_stage_all) else 0
                        p_uid = pt.get("point_uid") or generate_uid("cut")
                    if t_sec <= 0:
                        continue
                    rounded = round(t_sec, 2)
                    if rounded in seen_times:
                        continue
                    seen_times.add(rounded)
                    normalized.append((p_uid, t_sec, is_stg))

                retained_uids = {p_uid for p_uid, _, _ in normalized if p_uid in existing_by_uid}
                stale_ids = [
                    row_id for uid, row_id in existing_by_uid.items() if uid not in retained_uids
                ]
                if stale_ids:
                    placeholders = ",".join("?" for _ in stale_ids)
                    cursor.execute(
                        f"DELETE FROM partition_points WHERE id IN ({placeholders})",
                        stale_ids,
                    )

                for p_uid, t_sec, is_stg in normalized:
                    if p_uid in existing_by_uid:
                        cursor.execute(
                            """
                            UPDATE partition_points
                            SET timestamp_sec = ?, is_staged = ?
                            WHERE id = ?
                            """,
                            (t_sec, is_stg, existing_by_uid[p_uid]),
                        )
                    else:
                        cursor.execute(
                            """
                            INSERT INTO partition_points (
                                point_uid, media_id, timestamp_sec, is_staged, created_at
                            )
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (p_uid, media_id, t_sec, is_stg, now),
                        )

            cursor.execute("SELECT * FROM media_objects WHERE id = ?", (media_id,))
            return self._attach_partition_points(conn, cursor.fetchone())

    def mark_partitioned(self, identifier: int | str) -> dict | None:
        """Record the UTC timestamp when a media object was last partitioned."""
        existing = self.get(identifier)
        if not existing:
            return None
        now = utc_now()
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE media_objects SET last_partitioned_at = ?, updated_at = ? WHERE id = ?",
                (now, now, existing["id"]),
            )
            cursor.execute("SELECT * FROM media_objects WHERE id = ?", (existing["id"],))
            return self._attach_partition_points(conn, cursor.fetchone())

    def delete(self, identifier: int | str) -> bool:
        """Delete a media object and cascade deletion to its partition cut points."""
        existing = self.get(identifier)
        if not existing:
            return False
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM media_objects WHERE id = ?", (existing["id"],))
        return True

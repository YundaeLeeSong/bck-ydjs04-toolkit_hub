from __future__ import annotations

from pathlib import Path

from ..infra.database import DatabaseManager, generate_uid, utc_now


# [1] Repository Pattern: encapsulate SQLite CRUD and idempotent sync for pdf_documents
class PdfRepository:
    """SQLite persistence repository for staged PDF documents."""

    def __init__(self, db: DatabaseManager) -> None:
        """Bind the repository to an injected DatabaseManager."""
        self._db = db

    @staticmethod
    def _format_row(row) -> dict:
        item = dict(row)
        item["name"] = item["filename"]
        item["is_staged"] = bool(item.get("is_staged", 1))
        return item

    def upsert(
        self,
        filename: str,
        file_path: str,
        *,
        page_count: int = 0,
        size_bytes: int = 0,
        source_type: str = "manual_stage",
        parent_pdf_id: int | None = None,
        is_staged: bool = True,
    ) -> dict:
        """Create or update a persisted PDF document record idempotently.

        Skips UPDATE during filesystem_sync polls when physical size and page_count
        match, preserving accurate audit updated_at timestamps.
        """
        now = utc_now()
        staged_int = 1 if is_staged else 0

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM pdf_documents WHERE filename = ?", (filename,))
            existing = cursor.fetchone()

            if existing:
                eff_source = existing["source_type"] if source_type == "filesystem_sync" else source_type
                eff_parent = parent_pdf_id if parent_pdf_id is not None else existing["parent_pdf_id"]
                unchanged = (
                    source_type == "filesystem_sync"
                    and existing["file_path"] == file_path
                    and existing["page_count"] == page_count
                    and existing["size_bytes"] == size_bytes
                    and existing["is_staged"] == staged_int
                )
                if not unchanged:
                    cursor.execute(
                        """
                        UPDATE pdf_documents
                        SET file_path = ?, page_count = ?, size_bytes = ?,
                            source_type = ?, parent_pdf_id = ?, is_staged = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (file_path, page_count, size_bytes, eff_source, eff_parent, staged_int, now, existing["id"]),
                    )
                pdf_id = existing["id"]
            else:
                eff_source = "manual_stage" if source_type == "filesystem_sync" else source_type
                cursor.execute(
                    """
                    INSERT INTO pdf_documents (
                        pdf_uid, filename, file_path, page_count, size_bytes,
                        source_type, parent_pdf_id, is_staged, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        generate_uid("pdf"),
                        filename,
                        file_path,
                        page_count,
                        size_bytes,
                        eff_source,
                        parent_pdf_id,
                        staged_int,
                        now,
                        now,
                    ),
                )
                pdf_id = int(cursor.lastrowid)

            cursor.execute("SELECT * FROM pdf_documents WHERE id = ?", (pdf_id,))
            return self._format_row(cursor.fetchone())

    def get(self, identifier: int | str) -> dict | None:
        """Retrieve a PDF document by integer id, pdf_uid, or filename."""
        with self._db.transaction() as conn:
            cursor = conn.cursor()
            row = None
            if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
                cursor.execute("SELECT * FROM pdf_documents WHERE id = ?", (int(identifier),))
                row = cursor.fetchone()
            if not row and isinstance(identifier, str):
                cursor.execute(
                    "SELECT * FROM pdf_documents WHERE pdf_uid = ? OR filename = ?",
                    (identifier, identifier),
                )
                row = cursor.fetchone()
            return self._format_row(row) if row else None

    def sync_workspace(self, disk_files: list[dict], pdfs_dir: Path | str) -> list[dict]:
        """Reconcile staged PDF files on disk with pdf_documents and return active items."""
        disk_map = {item["name"]: item for item in disk_files}
        root = Path(pdfs_dir)

        for name, info in disk_map.items():
            self.upsert(
                filename=name,
                file_path=str((root / name).resolve()),
                page_count=int(info.get("page_count", 0)),
                size_bytes=int(info.get("size_bytes", 0)),
                source_type="filesystem_sync",
                is_staged=True,
            )

        with self._db.transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, filename FROM pdf_documents WHERE is_staged = 1")
            for row in cursor.fetchall():
                if row["filename"] not in disk_map:
                    cursor.execute(
                        "UPDATE pdf_documents SET is_staged = 0, updated_at = ? WHERE id = ?",
                        (utc_now(), row["id"]),
                    )

            cursor.execute("SELECT * FROM pdf_documents WHERE is_staged = 1")
            enriched = []
            for row in cursor.fetchall():
                obj = self._format_row(row)
                obj["modified_at"] = disk_map.get(obj["filename"], {}).get("modified_at", 0)
                enriched.append(obj)

        enriched.sort(key=lambda item: item.get("modified_at", 0), reverse=True)
        return enriched

    def delete(self, identifier: int | str) -> bool:
        """Delete a PDF document record from SQLite."""
        existing = self.get(identifier)
        if not existing:
            return False
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM pdf_documents WHERE id = ?", (existing["id"],))
        return True

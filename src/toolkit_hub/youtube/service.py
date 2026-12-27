from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from ..infra.ffmpeg import FFmpegAdapter
from ..infra.filesystem import MediaStorage
from .repository import QueueRepository
from .strategies import DownloadStrategyRegistry, YtDlpTitleExtractor


# [1] Service Layer / Facade: coordinate queue persistence, Strategy execution, and async worker threads
class YouTubeQueueService:
    """Application service orchestrating YouTube queue lifecycle and downloads.

    Decouples the YouTube module from the Media Studio module via an optional
    on_media_downloaded callback injected by the composition root.
    """

    def __init__(
        self,
        repository: QueueRepository,
        storage: MediaStorage,
        ffmpeg: FFmpegAdapter,
        registry: DownloadStrategyRegistry | None = None,
        title_extractor: YtDlpTitleExtractor | None = None,
        on_media_downloaded: Callable[[Path, int], None] | None = None,
    ) -> None:
        """Wire dependencies via constructor injection.

        @param repository QueueRepository for SQLite persistence.
        @param storage MediaStorage providing the downloads output directory.
        @param ffmpeg FFmpegAdapter supplying the portable FFmpeg path.
        @param registry DownloadStrategyRegistry resolving mp4/m4a/mp3 strategies.
        @param title_extractor Metadata title prober for new URLs.
        @param on_media_downloaded Optional hook called after a completed download.
        """
        self._repo = repository
        self._storage = storage
        self._ffmpeg = ffmpeg
        self._registry = registry or DownloadStrategyRegistry()
        self._title_extractor = title_extractor or YtDlpTitleExtractor()
        self._on_media_downloaded = on_media_downloaded

    def list_queue(self, include_archived: bool = False) -> list[dict]:
        """Return active or archived queue items."""
        return self._repo.list_items(include_archived=include_archived)

    def enqueue(self, url: str, format_choice: str = "mp4") -> dict:
        """Probe video title and insert a new queue entry.

        @param url YouTube video URL.
        @param format_choice Target format key (default 'mp4').
        @returns Dictionary with id and queue_uid of the created entry.
        @raises ValueError If url is empty.
        """
        if not url:
            raise ValueError("URL is required")
        title = self._title_extractor.extract_title(url)
        item_id = self._repo.add_item(url, title, format_choice)
        item = self._repo.get_item(item_id)
        return {
            "id": item_id,
            "queue_uid": item["queue_uid"] if item else None,
        }

    def update_item(
        self,
        item_id: int,
        *,
        format_choice: str | None = None,
        is_archived: int | bool | None = None,
    ) -> None:
        """Update format choice and/or archive flag on a queue record."""
        if format_choice is not None:
            self._repo.update_format(item_id, format_choice)
        if is_archived is not None:
            self._repo.update_archive(item_id, is_archived)

    def delete_item(self, item_id: int) -> None:
        """Delete a queue record by primary key."""
        self._repo.delete_item(item_id)

    def reset_item(self, item_id: int) -> None:
        """Reset a queue item back to pending status."""
        self._repo.update_status(item_id, "pending", None)

    # [2] Strategy Invocation: delegate format-specific downloading to the registered strategy
    def execute_download(self, item_id: int) -> bool:
        """Run a download synchronously for item_id and update its status in SQLite.

        @param item_id Primary key of the queue item to download.
        @returns True on successful completion, False otherwise.
        """
        item = self._repo.get_item(item_id)
        if not item:
            return False

        url = item["url"]
        format_choice = item["format_choice"]
        output_dir = str(self._storage.downloads_dir)

        try:
            strategy = self._registry.get(format_choice)
            filepath = strategy.download(url, output_dir, self._ffmpeg.executable)
            self._repo.update_status(item_id, "completed", filepath)

            target = Path(filepath).resolve()
            if target.is_file() and self._on_media_downloaded is not None:
                self._on_media_downloaded(target, item_id)
            return True
        except Exception as exc:
            print(f"Error downloading {url}: {exc}")
            self._repo.update_status(item_id, "error", None)
            return False

    def start_download_async(self, item_id: int) -> bool:
        """Transition an eligible queue item to downloading and spawn a daemon thread.

        @param item_id Primary key of the queue item.
        @returns True if a background download started, False if ineligible.
        """
        item = self._repo.get_item(item_id)
        if not item or item["status"] in ("downloading", "completed"):
            return False

        self._repo.update_status(item_id, "downloading")
        worker = threading.Thread(target=self.execute_download, args=(item_id,), daemon=True)
        worker.start()
        return True

    def bulk_action(self, action: str, item_ids: list[int]) -> None:
        """Apply download, delete, archive, or unarchive across multiple queue IDs.

        @param action Bulk operation name.
        @param item_ids List of queue primary keys.
        @raises ValueError If action or item_ids is missing.
        """
        if not action or not item_ids:
            raise ValueError("Action and item_ids required")

        for item_id in item_ids:
            if action == "download":
                self.start_download_async(item_id)
            elif action == "delete":
                self._repo.delete_item(item_id)
            elif action == "archive":
                self._repo.update_archive(item_id, 1)
            elif action == "unarchive":
                self._repo.update_archive(item_id, 0)

    def build_export_text(self) -> str:
        """Format all queued URLs and titles as a plain-text backup string.

        @returns Newline-delimited '<url> - <title>' export text.
        """
        lines = []
        for entry in self._repo.list_all_urls():
            title = entry["title"] if entry["title"] and entry["title"] != "Unknown Title" else "Unknown"
            lines.append(f"{entry['url']} - {title}\n")
        return "".join(lines)

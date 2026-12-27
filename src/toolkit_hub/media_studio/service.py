from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Iterable

from ..infra.ffmpeg import FFmpegAdapter
from ..infra.filesystem import MediaStorage, sanitize_filename_stem, sanitize_media_filename
from .repository import MediaRepository
from .strategies import (
    parse_timestamp_to_seconds,
    select_merge_strategy,
    select_partition_strategy,
)


# [1] Service Layer / Facade: coordinate filesystem staging, MediaRepository, and FFmpeg strategies
class MediaStudioService:
    """Application service for local media staging, streaming, partitioning, and merging."""

    def __init__(
        self,
        repository: MediaRepository,
        storage: MediaStorage,
        ffmpeg: FFmpegAdapter,
    ) -> None:
        """Wire storage, persistence, and FFmpeg dependencies via constructor injection.

        @param repository MediaRepository managing SQLite media_objects and partition_points.
        @param storage MediaStorage enforcing staged downloads and exports containment.
        @param ffmpeg FFmpegAdapter executing probe, thumbnail, split, and merge operations.
        """
        self._repo = repository
        self._storage = storage
        self._ffmpeg = ffmpeg

    def list_disk_files(self) -> list[dict]:
        """Scan staged downloads directory and probe metadata for each supported media file."""
        files = []
        for entry in self._storage.iter_staged_files():
            stat = entry.stat()
            meta = self._ffmpeg.probe_metadata(entry)
            files.append(
                {
                    "name": entry.name,
                    "stem": entry.stem,
                    "size_bytes": stat.st_size,
                    "modified_at": stat.st_mtime,
                    **meta,
                }
            )
        files.sort(key=lambda item: item["modified_at"], reverse=True)
        return files

    def sync_and_list_media(self) -> list[dict]:
        """Synchronize disk workspace with SQLite and return enriched active media objects."""
        disk_files = self.list_disk_files()
        return self._repo.sync_workspace(disk_files, self._storage.downloads_dir)

    def get_media(self, identifier: int | str) -> dict | None:
        """Retrieve a single persisted media object by id, media_uid, or filename."""
        return self._repo.get(identifier)

    def register_downloaded_file(self, target_path: Path, source_queue_id: int) -> dict | None:
        """Register a completed YouTube download as a persisted staged Media Object.

        @param target_path Path to the downloaded media file on disk.
        @param source_queue_id Foreign key referencing queue.id.
        @returns Enriched media object dict, or None if target_path does not exist.
        """
        resolved = target_path.resolve()
        if not resolved.is_file():
            return None
        meta = self._ffmpeg.probe_metadata(resolved)
        return self._repo.upsert(
            filename=resolved.name,
            file_path=str(resolved),
            meta=meta,
            size_bytes=resolved.stat().st_size,
            source_type="youtube_queue",
            source_queue_id=source_queue_id,
            is_staged=True,
        )

    def save_work_state(
        self,
        identifier: int | str,
        *,
        target_filename: str | None = None,
        stage_all_flag: bool | None = None,
        partition_points: list | None = None,
    ) -> dict | None:
        """Persist partition studio work state for a media object."""
        return self._repo.update_work_state(
            identifier=identifier,
            target_filename=target_filename,
            stage_all_flag=stage_all_flag,
            partition_points=partition_points,
        )

    def extract_thumbnail(self, filename: str) -> bytes | None:
        """Extract a JPEG thumbnail frame for a validated staged video file."""
        target = self._storage.resolve_staged(filename)
        if not target or not target.is_file():
            return None
        return self._ffmpeg.extract_thumbnail(target)

    def stage_uploads(self, uploaded_files: Iterable) -> tuple[list[str], list[dict]]:
        """Save multipart uploaded media files into downloads/ and register them in SQLite."""
        staged_names: list[str] = []
        staged_objects: list[dict] = []
        base_dir = self._storage.downloads_dir

        for storage in uploaded_files:
            if not storage or not getattr(storage, "filename", None):
                continue
            safe_name = sanitize_media_filename(storage.filename)
            dest = (base_dir / safe_name).resolve()
            if base_dir not in dest.parents:
                raise ValueError("Invalid target filename")
            storage.save(str(dest))
            meta = self._ffmpeg.probe_metadata(dest)
            obj = self._repo.upsert(
                filename=dest.name,
                file_path=str(dest),
                meta=meta,
                size_bytes=dest.stat().st_size,
                source_type="manual_stage",
                is_staged=True,
            )
            staged_names.append(dest.name)
            staged_objects.append(obj)
        return staged_names, staged_objects

    def stage_local_path(self, source_path: str) -> tuple[list[str], list[dict]]:
        """Copy an arbitrary host file into downloads/ and register it in SQLite."""
        dest = self._storage.stage_from_path(source_path)
        meta = self._ffmpeg.probe_metadata(dest)
        obj = self._repo.upsert(
            filename=dest.name,
            file_path=str(dest),
            meta=meta,
            size_bytes=dest.stat().st_size,
            source_type="manual_stage",
            is_staged=True,
        )
        return [dest.name], [obj]

    def resolve_download_target(self, filename: str) -> tuple[Path, Path] | None:
        """Locate a downloadable file in staged downloads or the transient export cache.

        @param filename Basename requested by the client.
        @returns Tuple of (parent_dir, resolved_file_path), or None if absent/unsafe.
        """
        staged = self._storage.resolve_staged(filename)
        if staged and staged.is_file():
            return self._storage.downloads_dir, staged

        exported = self._storage.resolve_export(filename)
        if exported and exported.is_file():
            return self._storage.exports_dir, exported
        return None

    def resolve_stream_target(self, filename: str) -> tuple[Path, Path] | None:
        """Locate a staged media file for inline HTTP Range streaming."""
        staged = self._storage.resolve_staged(filename)
        if staged and staged.is_file():
            return self._storage.downloads_dir, staged
        return None

    def delete_media(self, identifier: str) -> bool:
        """Remove a media file from disk and delete its persisted SQLite record."""
        media_obj = self._repo.get(identifier)
        actual_filename = media_obj["filename"] if media_obj else identifier
        target = self._storage.resolve_staged(actual_filename)

        removed_file = False
        if target and target.is_file():
            target.unlink()
            removed_file = True

        removed_db = self._repo.delete(identifier)
        return removed_file or removed_db

    # [2] Strategy Delegation (Partition): select AudioPartitionStrategy or VideoPartitionStrategy
    def partition_media(
        self,
        filename: str,
        timestamps: list,
        *,
        target_filename: str = "",
        stage_output: bool = False,
    ) -> dict:
        """Partition a staged media file at cut points and persist parent/child lineage.

        @param filename Staged source media basename.
        @param timestamps Ordered or unordered list of timestamps or {time, stage} dicts.
        @param target_filename Optional target stem prefix for clip names.
        @param stage_output True to stage all clips into downloads/, False for the export cache.
        @returns Result dictionary matching the /api/split JSON response contract.
        """
        target = self._storage.resolve_staged(filename)
        if not target or not target.is_file():
            raise ValueError("Please choose a valid staged media file first")

        point_stage_map: dict[float, bool] = {}
        for raw_ts in timestamps:
            sec = parse_timestamp_to_seconds(raw_ts)
            if sec <= 0:
                continue
            item_stage = bool(stage_output)
            if isinstance(raw_ts, dict) and "stage" in raw_ts:
                item_stage = bool(raw_ts.get("stage")) or bool(stage_output)
            point_stage_map[sec] = point_stage_map.get(sec, False) or item_stage

        parsed_seconds = sorted(point_stage_map.keys())
        if not parsed_seconds:
            raise ValueError("At least one valid timestamp greater than 00:00:00 is required")

        meta = self._ffmpeg.probe_metadata(target)
        media_duration = meta.get("duration")
        media_type = meta.get("media_type", "video")
        if media_duration is None or media_duration <= 0:
            raise RuntimeError("Could not read media duration from file")

        in_range_points = [t for t in parsed_seconds if t < media_duration]
        if not in_range_points:
            raise ValueError("At least one timestamp must be less than the media duration")

        parent_obj = self._repo.upsert(
            filename=target.name,
            file_path=str(target),
            meta=meta,
            size_bytes=target.stat().st_size,
            source_type="filesystem_sync",
            is_staged=True,
        )
        self._repo.update_work_state(
            identifier=parent_obj["id"],
            target_filename=target_filename,
            stage_all_flag=stage_output,
            partition_points=timestamps,
        )

        strategy = select_partition_strategy(media_type)
        split_points = [0.0, *in_range_points, media_duration]
        staged_dir = target.parent
        exports_dir = self._storage.exports_dir
        file_ext = target.suffix
        custom_stem = sanitize_filename_stem(target_filename or "", file_ext)
        file_base = custom_stem if custom_stem else target.stem

        created_paths: list[Path] = []
        for idx in range(len(split_points) - 1):
            start_time = split_points[idx]
            end_time = split_points[idx + 1]
            if start_time >= end_time:
                continue

            if stage_output:
                should_stage = True
            elif idx < len(in_range_points):
                should_stage = point_stage_map.get(in_range_points[idx], False)
            else:
                should_stage = point_stage_map.get(in_range_points[-1], False)

            dest_folder = staged_dir if should_stage else exports_dir
            output_path = (dest_folder / f"{file_base}-{idx + 1}{file_ext}").resolve()
            args = strategy.build_command(target, start_time, end_time, output_path)
            self._ffmpeg.execute(args)
            created_paths.append(output_path)

        self._repo.mark_partitioned(parent_obj["id"])

        clip_names = [p.name for p in created_paths]
        staged_dir_resolved = self._storage.downloads_dir
        staged_clips: list[str] = []
        staged_child_objects: list[dict] = []

        for clip_path in created_paths:
            if clip_path.parent == staged_dir_resolved and clip_path.is_file():
                staged_clips.append(clip_path.name)
                clip_meta = self._ffmpeg.probe_metadata(clip_path)
                child = self._repo.upsert(
                    filename=clip_path.name,
                    file_path=str(clip_path),
                    meta=clip_meta,
                    size_bytes=clip_path.stat().st_size,
                    source_type="partition_clip",
                    parent_media_id=parent_obj["id"],
                    is_staged=True,
                )
                staged_child_objects.append(child)

        download_urls = [f"/api/files/{name}/download" for name in clip_names]
        stage_note = (
            f" ({len(staged_clips)} staged and registered in DB)"
            if staged_clips
            else " (downloaded only, not staged in workspace)"
        )
        return {
            "success": True,
            "parent_media_uid": parent_obj["media_uid"],
            "media_type": media_type,
            "format_label": meta.get("format_label"),
            "clips": clip_names,
            "staged_clips": staged_clips,
            "staged_media_objects": staged_child_objects,
            "download_urls": download_urls,
            "message": f"Partitioned {media_type} into {len(clip_names)} {meta.get('format_label', '')} clips{stage_note}",
        }

    # [2] Strategy Delegation (Merge): select Audio, Tier-1 Lossless Video, or Tier-2 Mixed Video strategy
    def merge_media(
        self,
        filenames: list[str],
        *,
        target_filename: str = "",
        stage_output: bool = False,
    ) -> dict:
        """Append two or more homogeneous staged media files into one output file.

        @param filenames Ordered list of two or more staged basenames.
        @param target_filename Optional output stem prefix.
        @param stage_output True to save output in downloads/ and register in SQLite.
        @returns Result dictionary matching the /api/merge JSON response contract.
        """
        if not isinstance(filenames, list) or len(filenames) < 2:
            raise ValueError("Please add at least two media files of the same type to merge")

        resolved_targets: list[Path] = []
        metas: list[dict] = []
        for name in filenames:
            target = self._storage.resolve_staged(name)
            if not target or not target.is_file():
                raise ValueError(f"Staged media file not found {name}")
            resolved_targets.append(target)
            metas.append(self._ffmpeg.probe_metadata(target))

        ref_type = metas[0].get("media_type", "video")
        ref_ext = resolved_targets[0].suffix.lower()
        for idx, item_path in enumerate(resolved_targets[1:], start=1):
            if metas[idx].get("media_type") != ref_type or item_path.suffix.lower() != ref_ext:
                raise ValueError(
                    f"Only media files of the same type and format ({ref_type.upper()} {ref_ext.upper()}) can be merged"
                )

        custom_stem = sanitize_filename_stem(target_filename or "", ref_ext)
        file_base = custom_stem if custom_stem else f"{resolved_targets[0].stem}-merged"
        dest_folder = self._storage.downloads_dir if stage_output else self._storage.exports_dir

        output_path = (dest_folder / f"{file_base}{ref_ext}").resolve()
        if any(output_path == src for src in resolved_targets):
            output_path = (dest_folder / f"{file_base}-merged{ref_ext}").resolve()

        run_uid = uuid.uuid4().hex[:10]
        exports_dir = self._storage.exports_dir
        tmp_output = (exports_dir / f"_tmp_merge_{run_uid}{ref_ext}").resolve()
        temp_artifacts: list[Path] = [tmp_output]

        strategy = select_merge_strategy(metas, ref_ext)
        try:
            strategy.execute(
                ffmpeg=self._ffmpeg,
                sources=resolved_targets,
                metas=metas,
                ref_ext=ref_ext,
                exports_dir=exports_dir,
                tmp_output=tmp_output,
                run_uid=run_uid,
                temp_artifacts=temp_artifacts,
            )
            os.replace(str(tmp_output), str(output_path))
        finally:
            for artifact in temp_artifacts:
                artifact.unlink(missing_ok=True)

        merged_name = output_path.name
        out_meta = self._ffmpeg.probe_metadata(output_path)
        staged_obj = None
        if stage_output:
            staged_obj = self._repo.upsert(
                filename=merged_name,
                file_path=str(output_path),
                meta=out_meta,
                size_bytes=output_path.stat().st_size,
                source_type="merge_output",
                is_staged=True,
            )

        stage_note = (
            " (staged in workspace and registered in DB)"
            if stage_output
            else " (downloaded only, not staged in workspace)"
        )
        return {
            "success": True,
            "output": merged_name,
            "media_type": out_meta.get("media_type"),
            "format_label": out_meta.get("format_label"),
            "staged": stage_output,
            "staged_media_object": staged_obj,
            "download_url": f"/api/files/{merged_name}/download",
            "message": f"Merged {len(resolved_targets)} {out_meta.get('format_label', '')} files into {merged_name}{stage_note}",
        }

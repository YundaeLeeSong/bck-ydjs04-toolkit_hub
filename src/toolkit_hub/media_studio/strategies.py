from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..infra.ffmpeg import FFmpegAdapter


def parse_timestamp_to_seconds(value) -> float:
    """Convert numeric seconds, HH:MM:SS / MM:SS strings, or dicts to total seconds.

    @param value Numeric seconds, dict with time or hours/minutes/seconds, or time string.
    @returns Total seconds as a float.
    @raises ValueError If the timestamp value cannot be parsed.
    """
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        if "time" in value and value["time"] is not None:
            return parse_timestamp_to_seconds(value["time"])
        hours = int(value.get("hours", 0) or 0)
        minutes = int(value.get("minutes", 0) or 0)
        seconds = float(value.get("seconds", 0) or 0)
        return (hours * 3600.0) + (minutes * 60.0) + seconds
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0.0
        parts = text.split(":")
        if len(parts) == 3:
            return (int(parts[0]) * 3600.0) + (int(parts[1]) * 60.0) + float(parts[2])
        if len(parts) == 2:
            return (int(parts[0]) * 60.0) + float(parts[1])
        return float(parts[0])
    raise ValueError("Unsupported timestamp format")


# [1] Strategy Pattern (Partition): decouple stream-copy FFmpeg flags by media type
class PartitionStrategy(ABC):
    """Abstract strategy constructing FFmpeg arguments for lossless clip partitioning."""

    @abstractmethod
    def build_command(
        self,
        source: Path,
        start_time: float,
        end_time: float,
        output_path: Path,
    ) -> list[str]:
        """Build FFmpeg CLI arguments (excluding binary name) for one clip segment."""


# [2] Strategy Pattern (Partition): pure audio strategy stripping cover-art video tracks
class AudioPartitionStrategy(PartitionStrategy):
    """Losslessly copy audio streams while stripping attached album-art streams."""

    def build_command(
        self,
        source: Path,
        start_time: float,
        end_time: float,
        output_path: Path,
    ) -> list[str]:
        """Construct audio-only stream-copy FFmpeg arguments."""
        return [
            "-y",
            "-i",
            str(source),
            "-ss",
            f"{start_time:.3f}",
            "-to",
            f"{end_time:.3f}",
            "-vn",
            "-c:a",
            "copy",
            str(output_path),
        ]


# [2] Strategy Pattern (Partition): video container stream-copy with non-negative timestamps
class VideoPartitionStrategy(PartitionStrategy):
    """Losslessly copy video and audio streams with reset negative timestamps."""

    def build_command(
        self,
        source: Path,
        start_time: float,
        end_time: float,
        output_path: Path,
    ) -> list[str]:
        """Construct video + audio stream-copy FFmpeg arguments."""
        return [
            "-y",
            "-i",
            str(source),
            "-ss",
            f"{start_time:.3f}",
            "-to",
            f"{end_time:.3f}",
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            str(output_path),
        ]


# [3] Factory Method (Partition): select the matching PartitionStrategy for a media_type
def select_partition_strategy(media_type: str) -> PartitionStrategy:
    """Select the appropriate PartitionStrategy for video or audio media.

    @param media_type Detected media classification ('audio' or 'video').
    @returns Concrete PartitionStrategy instance.
    """
    return AudioPartitionStrategy() if media_type == "audio" else VideoPartitionStrategy()


# [1] Strategy Pattern (Merge): separate audio, Tier-1 lossless video, and Tier-2 mixed-resolution video merging
class MergeStrategy(ABC):
    """Abstract strategy executing FFmpeg concatenation for homogeneous media inputs."""

    tier_name: str

    @abstractmethod
    def execute(
        self,
        ffmpeg: FFmpegAdapter,
        sources: list[Path],
        metas: list[dict],
        ref_ext: str,
        exports_dir: Path,
        tmp_output: Path,
        run_uid: str,
        temp_artifacts: list[Path],
    ) -> None:
        """Execute FFmpeg merge writing the concatenated result into tmp_output."""


# [2] Strategy Pattern (Merge): resampled stereo filter_complex concatenation for audio files
class AudioMergeStrategy(MergeStrategy):
    """Normalize audio inputs to 48 kHz stereo and concatenate via filter_complex."""

    tier_name = "audio_filter_concat"

    @staticmethod
    def _codec_args(ref_ext: str) -> list[str]:
        if ref_ext == ".mp3":
            return ["-c:a", "libmp3lame", "-b:a", "192k"]
        if ref_ext in {".m4a", ".aac"}:
            return ["-c:a", "aac", "-b:a", "192k"]
        if ref_ext == ".wav":
            return ["-c:a", "pcm_s16le"]
        if ref_ext == ".flac":
            return ["-c:a", "flac"]
        return ["-c:a", "libvorbis", "-q:a", "5"]

    def execute(
        self,
        ffmpeg: FFmpegAdapter,
        sources: list[Path],
        metas: list[dict],
        ref_ext: str,
        exports_dir: Path,
        tmp_output: Path,
        run_uid: str,
        temp_artifacts: list[Path],
    ) -> None:
        """Build and execute the audio concat filter graph."""
        input_args: list[str] = []
        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        for idx, src in enumerate(sources):
            input_args.extend(["-i", str(src)])
            filter_parts.append(
                f"[{idx}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS[a{idx}]"
            )
            concat_inputs.append(f"[a{idx}]")
        filter_parts.append(f"{''.join(concat_inputs)}concat=n={len(sources)}:v=0:a=1[outa]")

        ffmpeg.execute(
            [
                "-y",
                *input_args,
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "[outa]",
                "-vn",
                *self._codec_args(ref_ext),
                str(tmp_output),
            ]
        )


# [2] Strategy Pattern (Merge Tier 1): lossless video stream copy with 90 kHz timescale normalization
class LosslessVideoMergeStrategy(MergeStrategy):
    """Align video timescales to 90 kHz and concatenate identical-codec clips without re-encoding."""

    tier_name = "tier1_lossless_video"

    def execute(
        self,
        ffmpeg: FFmpegAdapter,
        sources: list[Path],
        metas: list[dict],
        ref_ext: str,
        exports_dir: Path,
        tmp_output: Path,
        run_uid: str,
        temp_artifacts: list[Path],
    ) -> None:
        """Normalize segment timescales and invoke the FFmpeg concat demuxer."""
        detected_srs = [m.get("sample_rate") for m in metas if m.get("sample_rate")]
        target_sr = max(detected_srs) if detected_srs else 48000
        norm_paths: list[Path] = []

        for idx, src in enumerate(sources):
            norm_seg = (exports_dir / f"_tmp_norm_{run_uid}_{idx}{ref_ext}").resolve()
            temp_artifacts.append(norm_seg)
            clip_sr = metas[idx].get("sample_rate")
            if clip_sr is not None and clip_sr != target_sr:
                audio_norm_args = ["-c:a", "aac", "-ar", str(target_sr), "-ac", "2", "-b:a", "192k"]
            else:
                audio_norm_args = ["-c:a", "copy"]

            ffmpeg.execute(
                [
                    "-y",
                    "-i",
                    str(src),
                    "-c:v",
                    "copy",
                    "-video_track_timescale",
                    "90000",
                    *audio_norm_args,
                    str(norm_seg),
                ]
            )
            norm_paths.append(norm_seg)

        concat_list = (exports_dir / f"_tmp_list_{run_uid}.txt").resolve()
        temp_artifacts.append(concat_list)
        lines = [
            f"file '{str(seg).replace(chr(92), '/').replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'"
            for seg in norm_paths
        ]
        concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

        faststart_args = ["-movflags", "+faststart"] if ref_ext in {".mp4", ".mov"} else []
        ffmpeg.execute(
            [
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                *faststart_args,
                str(tmp_output),
            ]
        )


# [2] Strategy Pattern (Merge Tier 2): scale, pad, and re-encode mixed-resolution video inputs
class MixedResolutionVideoMergeStrategy(MergeStrategy):
    """Scale and letterbox mixed-resolution video clips onto a unified even-dimension canvas."""

    tier_name = "tier2_mixed_resolution_video"

    def execute(
        self,
        ffmpeg: FFmpegAdapter,
        sources: list[Path],
        metas: list[dict],
        ref_ext: str,
        exports_dir: Path,
        tmp_output: Path,
        run_uid: str,
        temp_artifacts: list[Path],
    ) -> None:
        """Build a multi-stream scale/pad filter_complex graph and encode into tmp_output."""
        widths: list[int] = []
        heights: list[int] = []
        for meta in metas:
            res_str = meta.get("resolution") or ""
            if "x" in res_str:
                try:
                    w_str, h_str = res_str.lower().split("x", 1)
                    widths.append(int(w_str))
                    heights.append(int(h_str))
                except ValueError:
                    pass

        min_w = min(widths) if widths else 1280
        min_h = min(heights) if heights else 720
        target_w = min_w + (min_w % 2)
        target_h = min_h + (min_h % 2)

        input_args: list[str] = []
        for src in sources:
            input_args.extend(["-i", str(src)])

        any_has_audio = any(m.get("audio_codec") is not None for m in metas)
        filter_parts: list[str] = []
        concat_inputs: list[str] = []

        for idx in range(len(sources)):
            filter_parts.append(
                f"[{idx}:v:0]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,"
                f"format=yuv420p,setpts=PTS-STARTPTS[v{idx}]"
            )
            if any_has_audio:
                if metas[idx].get("audio_codec") is not None:
                    filter_parts.append(
                        f"[{idx}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                        f"asetpts=PTS-STARTPTS[a{idx}]"
                    )
                else:
                    clip_dur = max(0.1, float(metas[idx].get("duration") or 1.0))
                    filter_parts.append(
                        f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                        f"atrim=0:{clip_dur:.3f},asetpts=PTS-STARTPTS[a{idx}]"
                    )
                concat_inputs.append(f"[v{idx}][a{idx}]")
            else:
                concat_inputs.append(f"[v{idx}]")

        if any_has_audio:
            filter_parts.append(f"{''.join(concat_inputs)}concat=n={len(sources)}:v=1:a=1[outv][outa]")
            map_args = ["-map", "[outv]", "-map", "[outa]"]
        else:
            filter_parts.append(f"{''.join(concat_inputs)}concat=n={len(sources)}:v=1:a=0[outv]")
            map_args = ["-map", "[outv]"]

        if ref_ext == ".webm":
            v_codec_args = ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "2M"]
            a_codec_args = ["-c:a", "libopus", "-b:a", "160k"] if any_has_audio else []
        else:
            v_codec_args = [
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "22",
                "-pix_fmt",
                "yuv420p",
                "-threads",
                "0",
            ]
            if ref_ext in {".mp4", ".mov"}:
                v_codec_args.extend(["-movflags", "+faststart"])
            a_codec_args = ["-c:a", "aac", "-b:a", "192k"] if any_has_audio else []

        ffmpeg.execute(
            [
                "-y",
                *input_args,
                "-filter_complex",
                ";".join(filter_parts),
                *map_args,
                *v_codec_args,
                *a_codec_args,
                str(tmp_output),
            ]
        )


# [3] Factory Method (Merge): choose optimal MergeStrategy based on media_type, codecs, and resolutions
def select_merge_strategy(metas: list[dict], ref_ext: str) -> MergeStrategy:
    """Select the optimal MergeStrategy for a homogeneous set of media files.

    @param metas Detected metadata dictionaries for all input files.
    @param ref_ext Lowercase container extension (e.g. '.mp4', '.mp3').
    @returns Concrete MergeStrategy instance.
    """
    ref_type = metas[0].get("media_type", "video")
    if ref_type == "audio":
        return AudioMergeStrategy()

    resolutions = {m.get("resolution") for m in metas}
    v_codecs = {m.get("video_codec") for m in metas}
    same_res_and_codec = (
        len(resolutions) == 1
        and None not in resolutions
        and len(v_codecs) == 1
        and None not in v_codecs
        and ref_ext in {".mp4", ".mov", ".mkv"}
    )
    if same_res_and_codec:
        return LosslessVideoMergeStrategy()
    return MixedResolutionVideoMergeStrategy()

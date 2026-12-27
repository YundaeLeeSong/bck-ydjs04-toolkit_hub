from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from .config import AppConfig
from .container import ServiceContainer


# [1] Value Object: immutable manifest summarizing every seeded artifact in a temporary sandbox
@dataclass(frozen=True)
class SandboxSeedManifest:
    """Structured inventory of deterministic dummy artifacts created inside a sandbox."""

    data_dir: Path
    cache_dir: Path
    external_drop_dir: Path
    video_files: tuple[str, ...]
    audio_files: tuple[str, ...]
    pdf_files: tuple[str, ...]
    external_video_path: Path
    external_pdf_path: Path
    queue_uids: tuple[str, ...]
    student_uids: tuple[str, ...]
    schedule_uids: tuple[str, ...]


def generate_synthetic_video(
    output_path: Path,
    ffmpeg_exe: str,
    *,
    duration_sec: int = 4,
    size: str = "320x240",
    freq_hz: int = 440,
    pattern: str = "testsrc",
) -> Path:
    """Synthesize a small, browser-playable H.264/AAC MP4 clip using FFmpeg lavfi sources.

    @param output_path Destination MP4 file path.
    @param ffmpeg_exe Path to the FFmpeg executable (portable imageio-ffmpeg binary).
    @param duration_sec Clip duration in whole seconds.
    @param size Video frame dimensions in WxH notation.
    @param freq_hz Sine-wave audio frequency in Hz.
    @param pattern FFmpeg lavfi video source generator (e.g. testsrc, smptebars, testsrc2).
    @returns Resolved destination path.
    """
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"{pattern}=duration={duration_sec}:size={size}:rate=15",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq_hz}:sample_rate=48000:duration={duration_sec}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            "-shortest",
            str(output_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return output_path


def generate_synthetic_audio(
    output_path: Path,
    ffmpeg_exe: str,
    *,
    duration_sec: int = 4,
    freq_hz: int = 523,
) -> Path:
    """Synthesize a small, valid MP3 audio clip using an FFmpeg lavfi sine source.

    @param output_path Destination MP3 file path.
    @param ffmpeg_exe Path to the FFmpeg executable.
    @param duration_sec Clip duration in whole seconds.
    @param freq_hz Sine-wave tone frequency in Hz.
    @returns Resolved destination path.
    """
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq_hz}:sample_rate=48000:duration={duration_sec}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(output_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return output_path


def generate_synthetic_pdf(output_path: Path, title: str, page_count: int) -> Path:
    """Create a deterministic multi-page PDF document using ReportLab.

    @param output_path Destination PDF file path.
    @param title Document heading rendered on each page.
    @param page_count Number of pages to emit.
    @returns Resolved destination path.
    """
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(output_path), pagesize=letter)
    for page_num in range(1, page_count + 1):
        pdf.setFont("Helvetica-Bold", 16)
        pdf.drawString(72, 720, title)
        pdf.setFont("Helvetica", 12)
        pdf.drawString(72, 690, f"Synthetic Sandbox Page {page_num} of {page_count}")
        pdf.drawString(72, 665, "Generated locally for Toolkit Hub E2E validation.")
        pdf.showPage()
    pdf.save()
    return output_path


# [2] Builder / Seeder: populate a ServiceContainer with realistic offline dummy data across all four modules
def seed_sandbox_workspace(
    container: ServiceContainer,
    external_drop_dir: Path | None = None,
) -> SandboxSeedManifest:
    """Populate a temporary Toolkit Hub container with deterministic, zero-PII dummy data.

    Generates real playable MP4/MP3 media via bundled FFmpeg, multi-page PDFs via
    ReportLab, sample YouTube queue entries, RFC 2606 synthetic students, localized
    schedules, and pre-saved partition cut points with zero network dependencies.

    @param container Wired ServiceContainer pointing at a temporary AppConfig.
    @param external_drop_dir Optional sibling folder holding un-staged files for staging tests.
    @returns SandboxSeedManifest describing every generated asset and record UID.
    """
    downloads_dir = container.storage.downloads_dir
    pdfs_dir = container.pdf_storage.pdfs_dir
    drop_dir = (
        Path(external_drop_dir).resolve()
        if external_drop_dir is not None
        else (container.config.db_path.parent.parent / "external_drop").resolve()
    )
    drop_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg_exe = container.ffmpeg.executable

    # [Media Studio Fixtures] Two matching 320x240 clips (Tier-1 lossless merge), one 640x360 clip (Tier-2), two MP3s
    video_specs = (
        ("demo_clip_a.mp4", 4, "320x240", 440, "testsrc"),
        ("demo_clip_b.mp4", 3, "320x240", 660, "smptebars"),
        ("demo_clip_hd.mp4", 2, "640x360", 880, "testsrc2"),
    )
    for name, dur, size, freq, pattern in video_specs:
        target = downloads_dir / name
        if not target.is_file():
            generate_synthetic_video(
                target,
                ffmpeg_exe,
                duration_sec=dur,
                size=size,
                freq_hz=freq,
                pattern=pattern,
            )

    audio_specs = (
        ("demo_audio_a.mp3", 4, 523),
        ("demo_audio_b.mp3", 2, 659),
    )
    for name, dur, freq in audio_specs:
        target = downloads_dir / name
        if not target.is_file():
            generate_synthetic_audio(target, ffmpeg_exe, duration_sec=dur, freq_hz=freq)

    external_video = drop_dir / "external_sample.mp4"
    if not external_video.is_file():
        generate_synthetic_video(
            external_video,
            ffmpeg_exe,
            duration_sec=2,
            size="320x240",
            freq_hz=330,
            pattern="testsrc",
        )

    # [PDF Studio Fixtures] 5-page alpha packet, 2-page beta packet, and 3-page un-staged external PDF
    pdf_specs = (
        ("packet_alpha.pdf", "Toolkit Hub Sandbox - Packet Alpha", 5),
        ("packet_beta.pdf", "Toolkit Hub Sandbox - Packet Beta", 2),
    )
    for name, title, pages in pdf_specs:
        target = pdfs_dir / name
        if not target.is_file():
            generate_synthetic_pdf(target, title, pages)

    external_pdf = drop_dir / "external_doc.pdf"
    if not external_pdf.is_file():
        generate_synthetic_pdf(external_pdf, "Toolkit Hub Sandbox - External Drop PDF", 3)

    # Sync disk media and PDFs into SQLite and pre-seed one cut point on demo_clip_a.mp4
    container.media_service.sync_and_list_media()
    clip_a = container.media_service.get_media("demo_clip_a.mp4")
    if clip_a and not clip_a.get("partition_points"):
        container.media_service.save_work_state(
            clip_a["media_uid"],
            partition_points=[{"time": 2.0, "stage": False}],
        )
    container.pdf_service.sync_and_list()

    # [YouTube Queue Fixtures] Offline synthetic entries exercising queue list, archive, and export
    existing_queue = container.queue_repo.list_items(include_archived=False)
    queue_uids: list[str] = [item["queue_uid"] for item in existing_queue]
    if not queue_uids:
        sample_queue = (
            ("https://www.youtube.com/watch?v=e2eSampleVid01", "Sandbox Lecture Clip 01", "mp4"),
            ("https://youtu.be/e2eSampleAud02", "Sandbox Podcast Audio 02", "mp3"),
        )
        for url, title, fmt in sample_queue:
            q_id = container.queue_repo.add_item(url, title, fmt)
            row = container.queue_repo.get_item(q_id)
            if row:
                queue_uids.append(row["queue_uid"])

    # [Time Scheduler Fixtures] RFC 2606 @example.com synthetic students and multi-timezone sessions
    existing_students = container.scheduler_service.students.list_students(include_archived=False)
    student_uids: list[str] = [s["student_uid"] for s in existing_students]
    schedule_uids: list[str] = [
        sc["schedule_uid"]
        for sc in container.scheduler_service.schedules.list_schedules(archived_only=False)
    ]

    if not student_uids:
        s1 = container.scheduler_service.create_student(
            name="Alex Rivera",
            username="arivera",
            emails=["alex.rivera@example.com", "parent.rivera@example.com"],
            timezone="America/New_York",
            auto_create_initial_session=False,
        )
        s2 = container.scheduler_service.create_student(
            name="Jordan Kim",
            username="jkim",
            emails=["jordan.kim@example.com"],
            timezone="Asia/Seoul",
            auto_create_initial_session=False,
        )
        student_uids = [s1["student_uid"], s2["student_uid"]]

        base_day = (datetime.now() + timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)
        sc1 = container.scheduler_service.schedules.create(
            student_id=s1["id"],
            start_time_local=base_day.strftime("%Y-%m-%dT%H:%M"),
            timezone="America/New_York",
            duration_min=60,
            note="INTERNAL-ONLY-FEE-$45 Chapter 3 review",
            is_paid=True,
            is_done=False,
        )
        sc2 = container.scheduler_service.schedules.create(
            student_id=s1["id"],
            start_time_local=(base_day - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M"),
            timezone="America/New_York",
            duration_min=90,
            note="INTERNAL-ONLY-COMPLETED Diagnostic session",
            is_paid=True,
            is_done=True,
        )
        sc3 = container.scheduler_service.schedules.create(
            student_id=s2["id"],
            start_time_local=(base_day + timedelta(days=1, hours=5)).strftime("%Y-%m-%dT%H:%M"),
            timezone="Asia/Seoul",
            duration_min=60,
            note="INTERNAL-ONLY-SEOUL Algorithms drill",
            is_paid=False,
            is_done=False,
        )
        schedule_uids = [sc1["schedule_uid"], sc2["schedule_uid"], sc3["schedule_uid"]]

    return SandboxSeedManifest(
        data_dir=container.config.db_path.parent,
        cache_dir=container.config.exports_dir.parent,
        external_drop_dir=drop_dir,
        video_files=tuple(spec[0] for spec in video_specs),
        audio_files=tuple(spec[0] for spec in audio_specs),
        pdf_files=tuple(spec[0] for spec in pdf_specs),
        external_video_path=external_video,
        external_pdf_path=external_pdf,
        queue_uids=tuple(queue_uids),
        student_uids=tuple(student_uids),
        schedule_uids=tuple(schedule_uids),
    )


# [3] Context Manager: provision and tear down an OS-temp sandbox AppConfig without touching real app-data
class TempSandboxWorkspace:
    """Temporary OS app-data and cache workspace for E2E tests and interactive sandbox launches."""

    def __init__(self, *, prefix: str = "toolkit-hub-sandbox-", keep: bool = False) -> None:
        """Create an isolated temporary directory tree for app-data, cache, and drop files.

        @param prefix Prefix for the temporary directory created under the OS temp root.
        @param keep True to preserve the temp folder on cleanup for manual inspection.
        """
        self.keep = keep
        self.root_dir = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
        self.data_dir = (self.root_dir / "appdata").resolve()
        self.cache_dir = (self.root_dir / "cache").resolve()
        self.external_drop_dir = (self.root_dir / "external_drop").resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.external_drop_dir.mkdir(parents=True, exist_ok=True)

        self.config = AppConfig(
            db_path=self.data_dir / "toolkit_hub.db",
            downloads_dir=self.data_dir / "downloads",
            exports_dir=self.cache_dir / "media_exports",
            pdfs_dir=self.data_dir / "pdfs",
            pdf_exports_dir=self.cache_dir / "pdf_exports",
            testing=False,
        )

    def build_and_seed(self, **container_overrides) -> tuple[ServiceContainer, SandboxSeedManifest]:
        """Construct a ServiceContainer bound to this temp sandbox and seed synthetic data.

        @param container_overrides Optional keyword overrides forwarded to ServiceContainer.build().
        @returns Tuple of (ServiceContainer, SandboxSeedManifest).
        """
        container = ServiceContainer.build(config=self.config, **container_overrides)
        manifest = seed_sandbox_workspace(container, external_drop_dir=self.external_drop_dir)
        return container, manifest

    def cleanup(self) -> None:
        """Delete the temporary workspace tree unless keep=True was configured."""
        if not self.keep and self.root_dir.exists():
            shutil.rmtree(self.root_dir, ignore_errors=True)

    def __enter__(self) -> "TempSandboxWorkspace":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.cleanup()

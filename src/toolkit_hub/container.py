from __future__ import annotations

from dataclasses import dataclass

from .config import AppConfig, get_os_username
from .infra.database import DatabaseManager
from .infra.ffmpeg import FFmpegAdapter
from .infra.filesystem import MediaStorage
from .media_studio.repository import MediaRepository
from .media_studio.service import MediaStudioService
from .pdf_studio.pdf_engine import PyPdfEngineAdapter
from .pdf_studio.repository import PdfRepository
from .pdf_studio.service import PdfStudioService
from .pdf_studio.storage import PdfStorage
from .scheduler.report_service import SmtpMailGateway, StudentReportBuilder
from .scheduler.repositories import ScheduleRepository, StudentRepository, TokenRepository
from .scheduler.service import SchedulerService
from .scheduler.token_catalog import TOKEN_METADATA_CATALOG
from .scheduler.zoom_client import ZoomOAuthClient
from .youtube.repository import QueueRepository
from .youtube.service import YouTubeQueueService
from .youtube.strategies import DownloadStrategyRegistry, YtDlpTitleExtractor


# [1] Composition Root / Dependency Injection Container: assemble and own the full object graph in one place
@dataclass
class ServiceContainer:
    """Centralized dependency container wiring infrastructure, repositories, and domain services.

    Constructing every repository and service through build() enforces Dependency
    Inversion and allows tests to substitute individual adapters cleanly.
    """

    config: AppConfig
    db: DatabaseManager
    storage: MediaStorage
    pdf_storage: PdfStorage
    ffmpeg: FFmpegAdapter
    pdf_engine: PyPdfEngineAdapter
    queue_repo: QueueRepository
    media_repo: MediaRepository
    pdf_repo: PdfRepository
    token_repo: TokenRepository
    student_repo: StudentRepository
    schedule_repo: ScheduleRepository
    media_service: MediaStudioService
    pdf_service: PdfStudioService
    youtube_service: YouTubeQueueService
    scheduler_service: SchedulerService

    # [2] Composition Root: initialize schema and bind decoupled domain callbacks
    @classmethod
    def build(
        cls,
        config: AppConfig | None = None,
        *,
        ffmpeg: FFmpegAdapter | None = None,
        download_registry: DownloadStrategyRegistry | None = None,
        title_extractor: YtDlpTitleExtractor | None = None,
        zoom_client: ZoomOAuthClient | None = None,
        mail_gateway: SmtpMailGateway | None = None,
        report_builder: StudentReportBuilder | None = None,
    ) -> "ServiceContainer":
        """Construct a fully initialized ServiceContainer for production or testing.

        @param config Optional AppConfig (defaults to AppConfig.from_env()).
        @param ffmpeg Optional FFmpegAdapter override for tests.
        @param download_registry Optional DownloadStrategyRegistry override.
        @param title_extractor Optional YtDlpTitleExtractor override.
        @param zoom_client Optional ZoomOAuthClient override.
        @param mail_gateway Optional SmtpMailGateway override.
        @param report_builder Optional StudentReportBuilder override.
        @returns Wired ServiceContainer ready to attach to a Flask application.
        """
        eff_config = config or AppConfig.from_env()
        db = DatabaseManager(eff_config.db_path)
        db.initialize(token_catalog=TOKEN_METADATA_CATALOG)

        storage = MediaStorage(eff_config.downloads_dir, eff_config.exports_dir)
        pdf_storage = PdfStorage(eff_config.pdfs_dir, eff_config.pdf_exports_dir)
        eff_ffmpeg = ffmpeg or FFmpegAdapter()
        pdf_engine = PyPdfEngineAdapter()

        queue_repo = QueueRepository(db)
        media_repo = MediaRepository(db)
        pdf_repo = PdfRepository(db)
        token_repo = TokenRepository(db, catalog=TOKEN_METADATA_CATALOG)
        student_repo = StudentRepository(db)
        schedule_repo = ScheduleRepository(db, student_repo)

        media_service = MediaStudioService(
            repository=media_repo,
            storage=storage,
            ffmpeg=eff_ffmpeg,
        )
        pdf_service = PdfStudioService(
            repository=pdf_repo,
            storage=pdf_storage,
            engine=pdf_engine,
        )
        # Inject cross-module callback at composition root so youtube stays decoupled from media_studio
        youtube_service = YouTubeQueueService(
            repository=queue_repo,
            storage=storage,
            ffmpeg=eff_ffmpeg,
            registry=download_registry or DownloadStrategyRegistry(),
            title_extractor=title_extractor or YtDlpTitleExtractor(),
            on_media_downloaded=media_service.register_downloaded_file,
        )
        scheduler_service = SchedulerService(
            tokens=token_repo,
            students=student_repo,
            schedules=schedule_repo,
            zoom_client=zoom_client or ZoomOAuthClient(token_repo),
            report_builder=report_builder or StudentReportBuilder(token_repo, get_os_username),
            mail_gateway=mail_gateway or SmtpMailGateway(token_repo),
        )

        return cls(
            config=eff_config,
            db=db,
            storage=storage,
            pdf_storage=pdf_storage,
            ffmpeg=eff_ffmpeg,
            pdf_engine=pdf_engine,
            queue_repo=queue_repo,
            media_repo=media_repo,
            pdf_repo=pdf_repo,
            token_repo=token_repo,
            student_repo=student_repo,
            schedule_repo=schedule_repo,
            media_service=media_service,
            pdf_service=pdf_service,
            youtube_service=youtube_service,
            scheduler_service=scheduler_service,
        )

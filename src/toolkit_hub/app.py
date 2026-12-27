from __future__ import annotations

from flask import Flask

from .config import AppConfig
from .container import ServiceContainer
from .hub.routes import hub_bp
from .media_studio.routes import media_bp
from .pdf_studio.routes import pdf_bp
from .scheduler.routes import scheduler_bp
from .youtube.routes import youtube_bp


# [1] Application Factory Pattern: construct isolated Flask instances on demand with zero import side effects
def create_app(
    config: AppConfig | None = None,
    *,
    container: ServiceContainer | None = None,
) -> Flask:
    """Create and configure a Flask application instance wired to a ServiceContainer.

    Templates and static assets live inside the installable toolkit_hub package
    so Flask resolves them automatically in both editable checkouts and wheels.

    @param config Optional AppConfig overriding environment defaults.
    @param container Optional pre-built ServiceContainer (useful for injecting mocks in tests).
    @returns Configured Flask WSGI application.
    """
    # [2] Application Factory Pattern: bind Flask to package-relative templates/ and static/
    app = Flask(__name__)

    eff_container = container or ServiceContainer.build(config=config)
    app.config["TESTING"] = eff_container.config.testing
    app.config["TOOLKIT_HUB_DB_PATH"] = str(eff_container.config.db_path)

    # [3] Application Factory Pattern: store wired services on app.extensions and register Blueprints
    app.extensions["toolkit_hub"] = eff_container
    app.register_blueprint(hub_bp)
    app.register_blueprint(youtube_bp)
    app.register_blueprint(media_bp)
    app.register_blueprint(pdf_bp)
    app.register_blueprint(scheduler_bp)

    return app

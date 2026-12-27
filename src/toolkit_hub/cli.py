from __future__ import annotations

import argparse
import os
from typing import Sequence

from .app import create_app
from .sandbox import TempSandboxWorkspace


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for Toolkit Hub."""
    parser = argparse.ArgumentParser(
        prog="toolkit-hub",
        description="Run Toolkit Hub against OS user app-data or an isolated seeded temporary sandbox.",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Network interface to bind (overrides HOST env var; default 0.0.0.0).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="TCP port to listen on (overrides PORT env var; default 5000).",
    )
    parser.add_argument(
        "--no-debug",
        action="store_true",
        help="Disable Flask debug mode and reloader.",
    )
    parser.add_argument(
        "--sandbox",
        action="store_true",
        help="Launch against a temporary app-data directory pre-seeded with dummy media, PDFs, and schedules.",
    )
    parser.add_argument(
        "--keep-sandbox",
        action="store_true",
        help="Preserve the temporary sandbox directory after shutdown (requires --sandbox).",
    )
    return parser


def _print_startup_banner(cfg, *, sandbox_root=None) -> None:
    """Print resolved storage boundaries once on server startup."""
    if sandbox_root is not None:
        print(f"[Toolkit Hub] Mode:        SANDBOX (isolated temp app-data at {sandbox_root})")
    print(f"[Toolkit Hub] Database:    {cfg.db_path}")
    print(f"[Toolkit Hub] Media Dir:   {cfg.downloads_dir}")
    print(f"[Toolkit Hub] PDFs Dir:    {cfg.pdfs_dir}")
    print(f"[Toolkit Hub] Cache Dir:   {cfg.exports_dir.parent}")


def run(argv: Sequence[str] | None = None) -> None:
    """Create the Toolkit Hub Flask application and start the HTTP server.

    Reads HOST (default '0.0.0.0'), PORT (default '5000'), and FLASK_DEBUG
    (default '1') from process environment variables unless overridden by CLI
    flags. When --sandbox is passed, boots against a seeded temporary workspace
    without touching the user's real OS app-data directory.

    @param argv Optional argument list for programmatic or test invocation.
    """
    args = _build_parser().parse_args(argv)
    host = args.host or os.environ.get("HOST", "0.0.0.0")
    port = args.port if args.port is not None else int(os.environ.get("PORT", "5000") or 5000)
    env_debug = os.environ.get("FLASK_DEBUG", "1").strip().lower() not in ("0", "false", "no")
    debug_flag = False if args.no_debug else env_debug

    if args.sandbox:
        with TempSandboxWorkspace(keep=args.keep_sandbox) as workspace:
            container, manifest = workspace.build_and_seed()
            app = create_app(container=container)
            _print_startup_banner(workspace.config, sandbox_root=workspace.root_dir)
            print(
                "[Toolkit Hub] Seeded:      "
                f"{len(manifest.video_files)} videos, {len(manifest.audio_files)} audio, "
                f"{len(manifest.pdf_files)} PDFs, {len(manifest.student_uids)} students, "
                f"{len(manifest.schedule_uids)} sessions"
            )
            print(f"[Toolkit Hub] Drop Folder: {manifest.external_drop_dir}")
            # Disable Werkzeug reloader in sandbox mode so the temp directory cleans up deterministically
            app.run(host=host, port=port, debug=debug_flag, use_reloader=False)
        return

    app = create_app()
    cfg = app.extensions["toolkit_hub"].config
    if os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        _print_startup_banner(cfg)
    app.run(host=host, port=port, debug=debug_flag)

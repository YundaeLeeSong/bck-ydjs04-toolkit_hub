from __future__ import annotations

from flask import Blueprint, render_template

# [1] Blueprint Pattern: isolate the top-level hub landing route from domain APIs
hub_bp = Blueprint("hub", __name__)


@hub_bp.route("/", methods=["GET"])
def index() -> str:
    """Render the central Toolkit Hub landing page with module navigation cards.

    @returns Rendered HTML response for the service hub page.
    """
    return render_template("index.html", active_page="hub")

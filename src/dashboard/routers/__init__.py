"""Dashboard API routers.

Each module owns one resource area and is mounted by
:func:`src.dashboard.app.create_app`.
"""

from src.dashboard.routers import (
    ai_keys,
    application_download,
    auth,
    billing,
    dismissals,
    documents,
    extension_dist,
    generation,
    gmail_sync,
    inbound_email,
    jobs,
    legal,
    scraper,
    seeds,
    sync,
    tracker,
)

ALL_ROUTERS = [
    auth.router,
    billing.router,
    ai_keys.router,
    jobs.router,
    tracker.router,
    documents.router,
    application_download.router,
    seeds.router,
    dismissals.router,
    scraper.router,
    legal.router,
    generation.router,
    sync.router,
    gmail_sync.router,
    inbound_email.router,
    extension_dist.router,
]

__all__ = ["ALL_ROUTERS"]

"""Background worker for Gmail polling floor and watch renewal.

Push notifications are the primary path; this worker calls the same
``sync_user_gmail`` path every 30 minutes (configurable) as a correctness
floor and renews ``users.watch`` before its 7-day expiry (default renewal
window: 24 hours before expiry). Renewal failures stay visible in per-user
sync health and structured logs.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime
from typing import Any, Dict, Optional

from src.core.logger import get_logger
from src.db.database import get_db_connection
from src.integrations.gmail_service import (
    get_oauth_client_credentials,
    run_due_polling,
    run_due_watch_renewals,
)

logger = get_logger(__name__)


def run_gmail_maintenance(
    conn: Any = None,
    *,
    now: Optional[datetime] = None,
    client: Any = None,
    interval_seconds: Optional[int] = None,
    watch_window_seconds: Optional[int] = None,
    route_fn: Any = None,
    key_resolver: Any = None,
    notifier: Any = None,
) -> Dict[str, Any]:
    """Run one maintenance pass: watch renewals + due polling."""
    owns_conn = conn is None
    if conn is None:
        conn = get_db_connection()
    try:
        oauth_config = get_oauth_client_credentials()
        watch_result = run_due_watch_renewals(
            conn,
            now=now,
            client=client,
            oauth_config=oauth_config,
            window_seconds=watch_window_seconds,
        )
        poll_result = run_due_polling(
            conn,
            now=now,
            client=client,
            oauth_config=oauth_config,
            interval_seconds=interval_seconds,
            route_fn=route_fn,
            key_resolver=key_resolver,
            notifier=notifier,
        )
        return {"watch": watch_result, "poll": poll_result}
    finally:
        if owns_conn:
            try:
                conn.close()
            except Exception:
                pass


def _worker_tick_seconds() -> int:
    try:
        return max(5, int(os.environ.get("GMAIL_WORKER_TICK_SECONDS", "60")))
    except ValueError:
        return 60


def gmail_worker_loop(stop_event: threading.Event, startup_delay_seconds: Optional[float] = None) -> None:
    if startup_delay_seconds is None:
        try:
            startup_delay_seconds = float(os.environ.get("GMAIL_WORKER_STARTUP_DELAY_SECONDS", "15"))
        except ValueError:
            startup_delay_seconds = 15.0
    if startup_delay_seconds > 0 and stop_event.wait(startup_delay_seconds):
        return
    tick = _worker_tick_seconds()
    while not stop_event.is_set():
        try:
            run_gmail_maintenance()
        except Exception as exc:
            logger.error("gmail_worker_pass_failed error=%s", type(exc).__name__)
        stop_event.wait(tick)


def start_gmail_worker() -> tuple[threading.Thread, threading.Event]:
    stop_event = threading.Event()
    thread = threading.Thread(target=gmail_worker_loop, args=(stop_event,), name="gmail-sync-worker", daemon=True)
    thread.start()
    return thread, stop_event

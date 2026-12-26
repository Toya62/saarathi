"""Gmail sync Phase 1 service/worker tests with mocked Gmail API and fake data."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import pytest

from gmail_phase1_helpers import (
    FAKE_REFRESH,
    FakeGmailClient,
    byok_resolver,
    payload,
    pubsub_body,
    raw_gmail_message,
    route_by_marker,
    seed_application,
    seed_connection,
    setup_phase1,
)
from src.db.database import get_db_connection
from src.integrations.gmail_client import GmailApiError
from src.integrations.gmail_service import (
    GmailReconnectRequired,
    GmailSyncError,
    build_gmail_status,
    handle_gmail_pubsub_push,
    run_due_polling,
    run_due_watch_renewals,
    sync_user_gmail,
)
from src.integrations.gmail_worker import run_gmail_maintenance

SERVICE_LOGGER = "src.integrations.gmail_service"


def _service_events(caplog) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for rec in caplog.records:
        try:
            parsed = json.loads(rec.message)
        except Exception:
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events


def _table_rows(conn, table: str) -> List[tuple]:
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM {table}")
    return cur.fetchall()


def test_mocked_gmail_push_sync_queues_review_without_writing_status_or_full_body(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    body_marker = "FULL_BODY_MARKER_1_DO_NOT_PERSIST"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
        seed_application(
            conn,
            app_id=10,
            job_id=10,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            status="Applied",
            url="https://acme.example/job/1",
        )

    messages = {
        "m1": raw_gmail_message(
            "m1",
            sender="Recruiting <recruiting@acme.example>",
            subject="Interview invitation",
            body=(
                "Hello,\n\nWe would like to invite you to an interview for the Backend Engineer role at Acme GmbH.\n\n"
                f"{body_marker}\n\nBest regards"
            ),
        ),
        "m2": raw_gmail_message(
            "m2",
            sender="deals@shop.example",
            subject="Black Friday sale",
            body="Use this coupon for 30% off your next purchase.",
        ),
    }
    route, route_calls = route_by_marker(
        {
            body_marker: payload(
                "interview_invite",
                company="Acme GmbH",
                role="Backend Engineer",
                action="Choose an interview time",
                deadline="2027-01-05",
                confidence=0.92,
                evidence="We would like to invite you to an interview for the Backend Engineer role.",
            )
        }
    )
    fake = FakeGmailClient(
        messages=messages,
        history_refs=[{"id": "m1", "threadId": "t1"}, {"id": "m2", "threadId": "t2"}],
        latest_history_id="200",
    )
    caplog.set_level(logging.INFO)

    with get_db_connection(db_file) as conn:
        summary = handle_gmail_pubsub_push(
            conn,
            pubsub_body("candidate@example.com", "200"),
            client=fake,
            oauth_config=("fake-client-id", "fake-client-secret"),
            route_fn=route,
            key_resolver=byok_resolver,
            now=datetime(2026, 12, 26, 10, 5, tzinfo=timezone.utc),
        )

        assert summary["ok"] is True
        assert summary["queued"] == 1
        assert summary["dropped"] == 1
        assert summary["messages_seen"] == 2
        assert summary["resync"] is False
        assert summary["pushed_history_id"] == "200"
        assert summary["watermark_before"] == "100"
        assert summary["watermark_after"] == "200"
        assert fake.refreshed_tokens == [FAKE_REFRESH]
        assert fake.history_calls == ["100"]
        assert fake.message_fetches == ["m1", "m2"]
        assert len(route_calls) == 1
        assert all(call["kwargs"]["user_id"] == 1 and call["kwargs"]["byok_only"] is True for call in route_calls)
        assert body_marker in route_calls[0]["user"]

        cur = conn.cursor()
        cur.execute(
            """
            SELECT pe.pre_filter_result, pe.pre_filter_reason, pe.classification_status, pe.classification_reason,
                   pe.gmail_message_id
            FROM processed_emails pe WHERE pe.user_id = 1 ORDER BY pe.id
            """
        )
        processed = cur.fetchall()
        assert len(processed) == 2
        kept = [row for row in processed if row[0] == "KEPT"]
        dropped = [row for row in processed if row[0] == "DROPPED"]
        assert len(kept) == 1 and kept[0][1].startswith("keep:")
        assert kept[0][2] == "classified"
        assert len(dropped) == 1 and dropped[0][1].startswith("drop:promotion")
        assert dropped[0][2] == "dropped"

        cur.execute(
            """
            SELECT q.id, q.event_type, q.classification_status, q.confidence, q.extracted_company,
                   q.extracted_role, q.action, q.deadline, q.evidence_quote, q.application_id,
                   q.match_confidence, q.match_basis, q.priority, q.notified_at, q.review_state,
                   q.raw_category, q.suggested_status, q.unclassified_reason
            FROM email_review_queue q WHERE q.user_id = 1
            """
        )
        rows = cur.fetchall()
        assert len(rows) == 1
        row = rows[0]
        assert row[1] == "interview_invite"
        assert row[2] == "classified"
        assert row[3] == pytest.approx(0.92)
        assert row[4] == "Acme GmbH"
        assert row[5] == "Backend Engineer"
        assert row[6] == "Choose an interview time"
        assert row[7] == "2027-01-05"
        assert "invite you to an interview" in row[8]
        assert len(row[8]) <= 500
        assert row[9] == 10
        assert row[10] > 0
        assert row[11] == "COMPANY_ROLE"
        assert row[12] == "important"
        assert row[13] is not None  # in-app notification marker for important events
        assert row[14] == "PENDING"
        assert row[15] == "INTERVIEWED"
        assert row[16] == "Interview"
        assert row[17] is None

        # Phase 1 must not touch application status/notes/timeline automatically.
        cur.execute("SELECT status, notes, follow_up_at FROM applications WHERE id = 10 AND user_id = 1")
        assert cur.fetchone() == ("Applied", "", None)
        cur.execute("SELECT COUNT(*) FROM application_timeline WHERE user_id = 1")
        assert cur.fetchone()[0] == 0

        # Privacy: no full body in any stored table.
        stored_dump = []
        for table in ("processed_emails", "email_review_queue", "gmail_sync_state", "applications", "application_timeline"):
            stored_dump.extend(str(r) for r in _table_rows(conn, table))
        assert all(body_marker not in text for text in stored_dump)
        assert body_marker not in caplog.text

        state = build_gmail_status(conn, 1, now=datetime(2026, 12, 26, 10, 5, tzinfo=timezone.utc))
        assert state["connected"] is True
        assert state["pending_review_count"] == 1
        assert state["important_review_count"] == 1
        assert state["sync_health"] == "connected"
        assert state["last_sync_status"] == "success"
        cur.execute("SELECT history_id, last_error FROM gmail_sync_state WHERE user_id = 1")
        assert cur.fetchone() == ("200", None)
        cur.execute("SELECT last_synced_at FROM user_oauth_tokens WHERE user_id = 1 AND provider = 'google_gmail'")
        assert cur.fetchone()[0] is not None

    events = _service_events(caplog)
    assert any(e["event"] == "gmail_prefilter" and e["action"] == "drop" and e["reason"].startswith("drop:promotion") for e in events)
    assert any(e["event"] == "gmail_review_queued" and e["event_type"] == "interview_invite" for e in events)
    assert any(e["event"] == "gmail_sync_completed" and e["queued"] == 1 and e["watermark_after"] == "200" for e in events)


def test_polling_uses_same_path_and_reruns_create_zero_duplicates(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-telegram-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "fake-chat-id")
    marker = "UNIQUE_REJECTION_BODY_MARKER"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100", last_poll_at="2026-12-26T10:00:00+00:00")
        seed_application(
            conn,
            app_id=20,
            job_id=20,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            url="https://acme.example/job/2",
        )

    messages = {
        "m-rej": raw_gmail_message(
            "m-rej",
            sender="Recruiting <recruiting@personio.example>",
            subject="Your application at Personio",
            body=(
                "Hello,\n\nThank you for your interest. After careful consideration we regret to inform you that "
                f"we will not be moving forward with your application.\n\n{marker}\n"
            ),
        )
    }
    route, _ = route_by_marker(
        {
            marker: payload(
                "rejection",
                company="Personio",
                role="Data Analyst",
                confidence=0.88,
                evidence="We will not be moving forward with your application.",
            )
        }
    )
    fake = FakeGmailClient(
        messages=messages,
        history_refs=[{"id": "m-rej", "threadId": "t-rej"}],
        latest_history_id="200",
    )
    alerts: List[str] = []

    def notifier(text: str) -> bool:
        alerts.append(text)
        return True

    caplog.set_level(logging.INFO)
    never = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
    poll_time = datetime(2026, 12, 26, 10, 31, tzinfo=timezone.utc)

    with get_db_connection(db_file) as conn:
        # Polling floor runs first and uses the exact same sync code path.
        poll_result = run_due_polling(
            conn,
            now=poll_time,
            client=fake,
            oauth_config=("cid", "secret"),
            interval_seconds=1800,
            route_fn=route,
            key_resolver=byok_resolver,
            notifier=notifier,
        )
        assert poll_result == {"checked": 1, "polled": 1, "skipped": 0, "failed": 0}
        assert fake.history_calls == ["100"]
        assert len(alerts) == 1
        assert "Saarathi needs your review" in alerts[0]
        assert marker not in alerts[0]
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM processed_emails WHERE user_id = 1 AND gmail_message_id = 'm-rej'")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT COUNT(*) FROM email_review_queue WHERE user_id = 1")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT history_id, last_poll_at FROM gmail_sync_state WHERE user_id = 1")
        state_after_poll = cur.fetchone()
        assert state_after_poll[0] == "200"
        assert state_after_poll[1] == poll_time.isoformat()

        # Polling again inside the 30-minute interval is skipped.
        skipped = run_due_polling(
            conn,
            now=poll_time + timedelta(minutes=5),
            client=fake,
            oauth_config=("cid", "secret"),
            interval_seconds=1800,
            route_fn=route,
            key_resolver=byok_resolver,
            notifier=notifier,
        )
        assert skipped == {"checked": 1, "polled": 0, "skipped": 1, "failed": 0}

        # Push replay with the same history + message IDs creates zero duplicates
        # and does not notify again.
        replay = sync_user_gmail(
            conn,
            1,
            trigger="push",
            client=fake,
            oauth_config=("cid", "secret"),
            now=poll_time + timedelta(minutes=6),
            route_fn=route,
            key_resolver=byok_resolver,
            notifier=notifier,
        )
        assert replay["ok"] is True
        assert replay["already_processed"] == 1
        assert replay["queued"] == 0
        assert replay["notifications_sent"] == 0
        assert replay["watermark_before"] == "200"
        assert replay["watermark_after"] == "200"
        assert fake.message_fetches == ["m-rej"]  # message fetched once total
        assert len(alerts) == 1
        cur.execute("SELECT COUNT(*) FROM processed_emails WHERE user_id = 1 AND gmail_message_id = 'm-rej'")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT COUNT(*) FROM email_review_queue WHERE user_id = 1")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT history_id FROM gmail_sync_state WHERE user_id = 1")
        assert cur.fetchone()[0] == "200"

        # A later polling tick with the same Gmail history also stays duplicate-free.
        poll_later = run_due_polling(
            conn,
            now=poll_time + timedelta(minutes=31),
            client=fake,
            oauth_config=("cid", "secret"),
            interval_seconds=1800,
            route_fn=route,
            key_resolver=byok_resolver,
            notifier=notifier,
        )
        assert poll_later["polled"] == 1
        cur.execute("SELECT COUNT(*) FROM email_review_queue WHERE user_id = 1")
        assert cur.fetchone()[0] == 1
    assert events_have(caplog, "gmail_sync_completed", trigger="poll")
    assert events_have(caplog, "gmail_sync_completed", trigger="push")
    _ = never


def events_have(caplog, event: str, **fields: Any) -> bool:
    for item in _service_events(caplog):
        if item.get("event") == event and all(item.get(k) == v for k, v in fields.items()):
            return True
    return False


def test_gmail_history_404_resyncs_last_14_days_and_updates_watermark(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    marker = "RESYNC_CONFIRMATION_MARKER"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100", last_poll_at="2026-12-26T10:00:00+00:00")
        seed_application(
            conn,
            app_id=30,
            job_id=30,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            url="https://acme.example/job/3",
        )

    messages = {
        "m-resync": raw_gmail_message(
            "m-resync",
            sender="Greenhouse <no-reply@greenhouse.io>",
            subject="Application received",
            body=f"Thank you for applying. We received your application successfully. {marker}",
        )
    }
    route, _ = route_by_marker(
        {
            marker: payload(
                "confirmation",
                company="Acme GmbH",
                role="Backend Engineer",
                confidence=0.9,
                evidence="We received your application successfully.",
            )
        }
    )
    fake = FakeGmailClient(
        messages=messages,
        history_error=GmailApiError("history expired", status_code=404, error_code="history_expired"),
        resync_refs=[{"id": "m-resync", "threadId": "t-resync"}],
        profile_history_id="900",
        latest_history_id="500",
    )
    caplog.set_level(logging.INFO)
    with get_db_connection(db_file) as conn:
        summary = sync_user_gmail(
            conn,
            1,
            trigger="poll",
            client=fake,
            oauth_config=("cid", "secret"),
            now=datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc),
            route_fn=route,
            key_resolver=byok_resolver,
        )
        assert summary["ok"] is True
        assert summary["resync"] is True
        assert summary["messages_seen"] == 1
        assert summary["queued"] == 1
        assert summary["watermark_before"] == "100"
        assert summary["watermark_after"] == "900"
        assert fake.history_calls == ["100"]
        assert fake.resync_queries == ["newer_than:14d"]
        assert fake.profile_calls == 1
        assert fake.message_fetches == ["m-resync"]

        cur = conn.cursor()
        cur.execute(
            "SELECT history_id, last_sync_status, last_resync_at, health_state, health_reason "
            "FROM gmail_sync_state WHERE user_id = 1"
        )
        state = cur.fetchone()
        assert state[0] == "900"
        assert state[1] == "resynced"
        assert state[2] is not None
        assert state[3] == "connected"
        assert "14 days" in state[4]
        status = build_gmail_status(conn, 1, now=datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc))
        assert status["last_sync_status"] == "resynced"
        assert status["last_error_code"] is None
    assert events_have(caplog, "gmail_history_resync_started", user_id=1, bounded_days=14)
    assert events_have(caplog, "gmail_sync_completed", user_id=1, resync=True)


def test_gmail_history_resync_failure_is_visible_and_keeps_watermark(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
    fake = FakeGmailClient(
        history_error=GmailApiError("history expired", status_code=404, error_code="history_expired"),
        resync_error=GmailApiError("server down", status_code=500, error_code="server_error"),
    )
    caplog.set_level(logging.INFO)
    with get_db_connection(db_file) as conn:
        with pytest.raises(GmailSyncError) as exc:
            sync_user_gmail(
                conn,
                1,
                trigger="poll",
                client=fake,
                oauth_config=("cid", "secret"),
                now=datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc),
                route_fn=route_by_marker({})[0],
                key_resolver=byok_resolver,
            )
        assert "14" in exc.value.message or "resync" in exc.value.message.lower()
        cur = conn.cursor()
        cur.execute("SELECT history_id, health_state, last_error_code, health_reason FROM gmail_sync_state WHERE user_id = 1")
        row = cur.fetchone()
        assert row[0] == "100"
        assert row[1] == "error"
        assert row[2] == "resync_server_error"
        assert "resync failed" in row[3].lower()
        status = build_gmail_status(conn, 1)
        assert status["sync_health"] == "error"
        assert status["sync_health_reason"]
    assert events_have(caplog, "gmail_history_resync_failed", user_id=1, error_code="server_error")


def test_gmail_watermark_advances_only_after_successful_batch(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    marker_a = "BATCH_MESSAGE_A"
    marker_b = "BATCH_MESSAGE_B"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
        seed_application(
            conn,
            app_id=40,
            job_id=40,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            url="https://acme.example/job/4",
        )
    messages = {
        "ma": raw_gmail_message(
            "ma", sender="recruiting@acme.example", subject="Interview", body=f"Can we invite you to an interview? {marker_a}"
        ),
        "mb": raw_gmail_message(
            "mb", sender="recruiting@acme.example", subject="Update", body=f"Your application update. {marker_b}"
        ),
    }
    route, _ = route_by_marker(
        {
            marker_a: payload("interview_invite", confidence=0.9, evidence="Can we invite you to an interview?"),
            marker_b: payload("rejection", confidence=0.9, evidence="We will not move forward."),
        }
    )
    fake = FakeGmailClient(
        messages=messages,
        history_refs=[{"id": "ma", "threadId": "ta"}, {"id": "mb", "threadId": "tb"}],
        latest_history_id="300",
        fetch_errors={"mb": GmailApiError("server error", status_code=500, error_code="server_error")},
    )
    caplog.set_level(logging.INFO)
    with get_db_connection(db_file) as conn:
        first = sync_user_gmail(
            conn,
            1,
            trigger="push",
            client=fake,
            oauth_config=("cid", "secret"),
            now=datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc),
            route_fn=route,
            key_resolver=byok_resolver,
        )
        assert first["ok"] is False
        assert "could not be fetched" in (first["error"] or "")
        assert first["queued"] == 1
        assert first["watermark_before"] == "100"
        assert first["watermark_after"] == "100"
        cur = conn.cursor()
        cur.execute("SELECT history_id, health_state, last_error_code FROM gmail_sync_state WHERE user_id = 1")
        assert cur.fetchone() == ("100", "error", "message_fetch_failed")
        cur.execute("SELECT COUNT(*) FROM email_review_queue WHERE user_id = 1")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT COUNT(*) FROM processed_emails WHERE user_id = 1 AND gmail_message_id = 'mb'")
        assert cur.fetchone()[0] == 0

        fake.fetch_errors.clear()
        second = sync_user_gmail(
            conn,
            1,
            trigger="push",
            client=fake,
            oauth_config=("cid", "secret"),
            now=datetime(2026, 12, 26, 11, 1, tzinfo=timezone.utc),
            route_fn=route,
            key_resolver=byok_resolver,
        )
        assert second["ok"] is True
        assert second["already_processed"] == 1
        assert second["queued"] == 1
        assert second["watermark_before"] == "100"
        assert second["watermark_after"] == "300"
        assert fake.message_fetches == ["ma", "mb", "mb"]  # ma not fetched again
        cur.execute("SELECT history_id, health_state, last_error_code FROM gmail_sync_state WHERE user_id = 1")
        assert cur.fetchone() == ("300", "connected", None)
        cur.execute("SELECT COUNT(*) FROM processed_emails WHERE user_id = 1")
        assert cur.fetchone()[0] == 2
        cur.execute("SELECT COUNT(*) FROM email_review_queue WHERE user_id = 1")
        assert cur.fetchone()[0] == 2
    assert events_have(caplog, "gmail_sync_batch_failed", user_id=1, fetch_errors=1)


def test_gmail_revoked_token_sets_needs_reconnect_and_logs(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
    fake = FakeGmailClient(refresh_error=GmailApiError("invalid_grant", status_code=400, error_code="invalid_grant"))
    caplog.set_level(logging.INFO)
    with get_db_connection(db_file) as conn:
        with pytest.raises(GmailReconnectRequired) as exc:
            sync_user_gmail(
                conn,
                1,
                trigger="poll",
                client=fake,
                oauth_config=("cid", "secret"),
                route_fn=route_by_marker({})[0],
                key_resolver=byok_resolver,
            )
        assert "reconnect" in exc.value.message.lower()
        assert fake.history_calls == []
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM user_oauth_tokens WHERE user_id = 1 AND provider = 'google_gmail'")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT health_state, last_error_code, health_reason, watch_error FROM gmail_sync_state WHERE user_id = 1")
        row = cur.fetchone()
        assert row[0] == "needs_reconnect"
        assert row[1] == "invalid_grant"
        assert "reconnect" in row[2].lower()
        assert row[3] is None
        status = build_gmail_status(conn, 1)
        assert status["connected"] is False
        assert status["sync_health"] == "needs_reconnect"
        assert "reconnect" in status["sync_health_reason"].lower()
    assert events_have(caplog, "gmail_needs_reconnect", user_id=1, error_code="invalid_grant")


def test_gmail_missing_byok_key_queues_unclassified_with_visible_reason(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    marker = "MISSING_KEY_MARKER"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
        seed_application(
            conn,
            app_id=50,
            job_id=50,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            url="https://acme.example/job/5",
        )
    fake = FakeGmailClient(
        messages={
            "m-nokey": raw_gmail_message(
                "m-nokey",
                sender="recruiting@acme.example",
                subject="Interview invite",
                body=f"We would like to invite you to an interview for our team. {marker}",
            )
        },
        history_refs=[{"id": "m-nokey", "threadId": "t-nokey"}],
        latest_history_id="200",
    )
    route, calls = route_by_marker({marker: payload("interview_invite")})
    caplog.set_level(logging.INFO)
    with get_db_connection(db_file) as conn:
        summary = sync_user_gmail(
            conn,
            1,
            trigger="push",
            client=fake,
            oauth_config=("cid", "secret"),
            now=datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc),
            route_fn=route,
            key_resolver=lambda _uid: (None, "server"),
        )
        assert summary["ok"] is True
        assert summary["queued"] == 1
        assert summary["unclassified"] == 1
        assert summary["important"] == 0
        assert calls == []  # server key/model is never called without a BYOK key
        cur = conn.cursor()
        cur.execute(
            "SELECT pre_filter_result, classification_status, event_type, classification_reason "
            "FROM processed_emails WHERE user_id = 1 AND gmail_message_id = 'm-nokey'"
        )
        pe = cur.fetchone()
        assert pe[0] == "KEPT"
        assert pe[1] == "unclassified"
        assert pe[2] is None
        assert "Gemini key" in pe[3]
        cur.execute(
            "SELECT event_type, classification_status, unclassified_reason, priority, notified_at, "
            "application_id, confidence, raw_category, review_state "
            "FROM email_review_queue WHERE user_id = 1"
        )
        review = cur.fetchone()
        assert review[0] is None
        assert review[1] == "unclassified"
        assert "Gemini key" in review[2]
        assert review[3] == "normal"
        assert review[4] is None
        assert review[5] is None
        assert review[6] == 0.0
        assert review[7] == "UNCLASSIFIED"
        assert review[8] == "PENDING"
        cur.execute("SELECT history_id, health_state, last_error_code, health_reason FROM gmail_sync_state WHERE user_id = 1")
        state = cur.fetchone()
        assert state[0] == "200"
        assert state[1] == "error"
        assert state[2] == "ai_unclassified"
        assert "Gemini key" in state[3]
        status = build_gmail_status(conn, 1)
        assert status["sync_health"] == "error"
        assert "Gemini key" in status["sync_health_reason"]
        cur.execute("SELECT status FROM applications WHERE id = 50 AND user_id = 1")
        assert cur.fetchone()[0] == "Applied"
    assert events_have(caplog, "gmail_ai_classification_failed", user_id=1, event_type="unclassified")


def test_gmail_notifications_immediate_for_important_and_low_priority_confirmation(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-telegram-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "fake-chat-id")
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
        seed_application(
            conn,
            app_id=60,
            job_id=60,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            url="https://acme.example/job/6",
        )

    markers = {
        "MARK_INTERVIEW": "interview_invite",
        "MARK_REJECTION": "rejection",
        "MARK_ACTION": "action_required",
        "MARK_DEADLINE": "deadline",
        "MARK_CONFIRM": "confirmation",
    }
    route_map: Dict[str, Any] = {}
    messages: Dict[str, Any] = {}
    refs: List[Dict[str, str]] = []
    for marker, event_type in markers.items():
        mid = f"m-{marker.lower()}"
        refs.append({"id": mid, "threadId": f"t-{mid}"})
        messages[mid] = raw_gmail_message(
            mid,
            sender="recruiting@acme.example",
            subject="Your application update",
            body=f"Your application update from Acme GmbH. {marker}",
        )
        route_map[marker] = payload(
            event_type,
            company="Acme GmbH",
            role="Backend Engineer",
            action="Send documents" if event_type in ("action_required", "deadline") else None,
            deadline="2027-01-10" if event_type == "deadline" else None,
            confidence=0.9,
            evidence="Your application update from Acme GmbH.",
        )
    route, _ = route_by_marker(route_map)
    fake = FakeGmailClient(messages=messages, history_refs=refs, latest_history_id="200")
    alerts: List[str] = []

    def notifier(text: str) -> bool:
        alerts.append(text)
        return True

    caplog.set_level(logging.INFO)
    with get_db_connection(db_file) as conn:
        summary = sync_user_gmail(
            conn,
            1,
            trigger="push",
            client=fake,
            oauth_config=("cid", "secret"),
            now=datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc),
            route_fn=route,
            key_resolver=byok_resolver,
            notifier=notifier,
        )
        assert summary["queued"] == 5
        assert summary["important"] == 4
        assert summary["notifications_sent"] == 4
        assert summary["notifications_failed"] == 0
        assert len(alerts) == 4
        for alert in alerts:
            assert "Saarathi needs your review" in alert
            assert "No status changed" in alert
            assert "MARK_" not in alert
        cur = conn.cursor()
        cur.execute("SELECT event_type, priority, notified_at FROM email_review_queue WHERE user_id = 1")
        rows = {row[0]: row for row in cur.fetchall()}
        for important in ("interview_invite", "rejection", "action_required", "deadline"):
            assert rows[important][1] == "important"
            assert rows[important][2] is not None
        assert rows["confirmation"][1] == "low"
        assert rows["confirmation"][2] is None
        cur.execute("SELECT status, notes FROM applications WHERE id = 60 AND user_id = 1")
        assert cur.fetchone() == ("Applied", "")
        cur.execute("SELECT COUNT(*) FROM application_timeline WHERE user_id = 1")
        assert cur.fetchone()[0] == 0
    sent_events = [e for e in _service_events(caplog) if e["event"] == "gmail_notification_sent"]
    assert len(sent_events) == 4
    assert all(e["user_id"] == 1 and e["channel"] == "telegram" for e in sent_events)
    assert not any(e.get("event_type") == "confirmation" for e in sent_events)


def test_gmail_notification_failure_is_logged_and_visible(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    fake_token = "fake-telegram-secret-token"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", fake_token)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "fake-chat-id")
    marker = "NOTIFY_FAIL_MARKER"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
    fake = FakeGmailClient(
        messages={
            "m-fail": raw_gmail_message(
                "m-fail",
                sender="recruiting@acme.example",
                subject="Interview invite",
                body=f"We would like to invite you to an interview. {marker}",
            )
        },
        history_refs=[{"id": "m-fail", "threadId": "t-fail"}],
        latest_history_id="200",
    )
    route, _ = route_by_marker({marker: payload("interview_invite", evidence="We would like to invite you to an interview.")})
    caplog.set_level(logging.INFO)

    def broken_notifier(_text: str) -> bool:
        raise RuntimeError("telegram network down")

    with get_db_connection(db_file) as conn:
        summary = sync_user_gmail(
            conn,
            1,
            trigger="push",
            client=fake,
            oauth_config=("cid", "secret"),
            now=datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc),
            route_fn=route,
            key_resolver=byok_resolver,
            notifier=broken_notifier,
        )
        assert summary["queued"] == 1
        assert summary["notifications_sent"] == 0
        assert summary["notifications_failed"] == 1
        cur = conn.cursor()
        cur.execute("SELECT notification_error, priority, notified_at FROM email_review_queue WHERE user_id = 1")
        row = cur.fetchone()
        assert row[0] == "Telegram delivery failed"
        assert row[1] == "important"
        assert row[2] is not None  # in-app notification still recorded
    failure_events = [e for e in _service_events(caplog) if e["event"] == "gmail_notification_failed"]
    assert len(failure_events) == 1
    assert failure_events[0]["channel"] == "telegram"
    assert failure_events[0]["user_id"] == 1
    assert failure_events[0]["review_id"] is not None
    assert fake_token not in caplog.text


def test_watch_renewal_success_and_failure_visible_in_health(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    monkeypatch.setenv("GMAIL_PUBSUB_TOPIC", "projects/example/topics/gmail-push")
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    caplog.set_level(logging.INFO)
    with get_db_connection(db_file) as conn:
        seed_connection(
            conn,
            1,
            "candidate@example.com",
            history_id="100",
            watch_expiration=(now + timedelta(hours=12)).isoformat(),
        )
        new_exp_ms = int((now + timedelta(days=7)).timestamp() * 1000)
        fake_ok = FakeGmailClient(watch_expiration_ms=new_exp_ms)
        result = run_due_watch_renewals(conn, now=now, client=fake_ok, oauth_config=("cid", "secret"))
        assert result == {"checked": 1, "renewed": 1, "failed": 0}
        assert fake_ok.watch_calls and fake_ok.watch_calls[0][1] == "projects/example/topics/gmail-push"
        assert fake_ok.refreshed_tokens == [FAKE_REFRESH]
        cur = conn.cursor()
        cur.execute("SELECT watch_expiration, watch_error, health_state, health_reason FROM gmail_sync_state WHERE user_id = 1")
        row = cur.fetchone()
        assert row[0] == (now + timedelta(days=7)).isoformat()
        assert row[1] is None
        assert row[2] == "connected"
        assert row[3] is None
        status = build_gmail_status(conn, 1, now=now)
        assert status["watch"]["status"] == "active"
        assert status["watch"]["active"] is True
        assert status["sync_health"] == "connected"

        # Renewal failure: stale expiration + Google rejection must be visible.
        now2 = now + timedelta(hours=1)
        cur.execute(
            "UPDATE gmail_sync_state SET watch_expiration = ?, watch_error = NULL, last_watch_attempt_at = NULL WHERE user_id = 1",
            ((now2 + timedelta(hours=6)).isoformat(),),
        )
        conn.commit()
        fake_fail = FakeGmailClient(
            watch_error=GmailApiError("push watch denied", status_code=403, error_code="unauthorized")
        )
        result2 = run_due_watch_renewals(conn, now=now2, client=fake_fail, oauth_config=("cid", "secret"))
        assert result2 == {"checked": 1, "renewed": 0, "failed": 1}
        cur.execute("SELECT watch_error, health_state, health_reason, last_error_code FROM gmail_sync_state WHERE user_id = 1")
        row = cur.fetchone()
        assert "could not be renewed" in row[0]
        assert row[1] == "error"
        assert "could not be renewed" in row[2]
        assert row[3].startswith("watch_")
        status2 = build_gmail_status(conn, 1, now=now2)
        assert status2["watch"]["status"] == "error"
        assert status2["watch"]["active"] is False
        assert status2["sync_health"] == "error"
        assert "could not be renewed" in status2["sync_health_reason"]
        assert events_have(caplog, "gmail_watch_renewal_failed", user_id=1)
        assert events_have(caplog, "gmail_watch_renewed", user_id=1)


def test_gmail_worker_maintenance_runs_watch_and_polling_same_path(tmp_path, monkeypatch):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    monkeypatch.setenv("GMAIL_PUBSUB_TOPIC", "projects/example/topics/gmail-push")
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_ID", "fake-client-id")
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_SECRET", "fake-client-secret")
    marker = "WORKER_POLL_MARKER"
    now = datetime(2026, 12, 26, 10, 31, tzinfo=timezone.utc)
    with get_db_connection(db_file) as conn:
        seed_connection(
            conn,
            1,
            "candidate@example.com",
            history_id="100",
            last_poll_at="2026-12-26T10:00:00+00:00",
            watch_expiration=(now + timedelta(days=6)).isoformat(),
        )
    fake = FakeGmailClient(
        messages={
            "m-poll": raw_gmail_message(
                "m-poll",
                sender="Personio <jobs@personio.de>",
                subject="Application update",
                body=f"Your application update. {marker}",
            )
        },
        history_refs=[{"id": "m-poll", "threadId": "t-poll"}],
        latest_history_id="250",
        profile_history_id="250",
    )
    route, _ = route_by_marker(
        {marker: payload("rejection", company="Personio", role="Data Analyst", evidence="Your application update.")}
    )
    with get_db_connection(db_file) as conn:
        result = run_gmail_maintenance(
            conn,
            now=now,
            client=fake,
            interval_seconds=1800,
            route_fn=route,
            key_resolver=byok_resolver,
        )
        assert result["watch"]["checked"] == 1
        assert result["watch"]["renewed"] == 0  # watch expires in 6 days; renewal window default 24h
        assert result["poll"]["polled"] == 1
        assert result["poll"]["failed"] == 0
        assert fake.history_calls == ["100"]
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM email_review_queue WHERE user_id = 1")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT history_id FROM gmail_sync_state WHERE user_id = 1")
        assert cur.fetchone()[0] == "250"


def test_pubsub_unknown_mailbox_and_sync_error_are_visible(tmp_path, monkeypatch, caplog):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    caplog.set_level(logging.INFO)
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
        fake = FakeGmailClient(
            history_error=GmailApiError("gmail server down", status_code=500, error_code="server_error")
        )
        with pytest.raises(GmailSyncError) as exc:
            handle_gmail_pubsub_push(
                conn,
                pubsub_body("candidate@example.com", "200"),
                client=fake,
                oauth_config=("cid", "secret"),
                route_fn=route_by_marker({})[0],
                key_resolver=byok_resolver,
            )
        assert exc.value.error_code == "history_failed"
        cur = conn.cursor()
        cur.execute("SELECT history_id, health_state, health_reason, last_error_code FROM gmail_sync_state WHERE user_id = 1")
        row = cur.fetchone()
        assert row[0] == "100"
        assert row[1] == "error"
        assert "Gmail history check failed" in row[2]
        assert row[3] == "history_server_error"
        status = build_gmail_status(conn, 1)
        assert status["sync_health"] == "error"
        assert "Gmail history check failed" in status["sync_health_reason"]

        unknown = handle_gmail_pubsub_push(
            conn,
            pubsub_body("nobody@example.com", "300"),
            client=fake,
            oauth_config=("cid", "secret"),
        )
        assert unknown == {"ok": False, "unknown_mailbox": True, "email": "nobody@example.com"}

        with pytest.raises(ValueError):
            handle_gmail_pubsub_push(conn, {"message": {}}, client=fake, oauth_config=("cid", "secret"))
    assert events_have(caplog, "gmail_sync_failed", user_id=1, error_code="history_server_error")
    assert events_have(caplog, "gmail_pubsub_unknown_mailbox")

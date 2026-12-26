"""Gmail sync Phase 1 API/OAuth/PubSub/review queue tests with fake data/mocks."""

from __future__ import annotations

import json
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from unittest.mock import patch

import pytest

from gmail_phase1_helpers import (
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
from src.integrations.gmail_client import (
    GMAIL_SCOPE,
    GOOGLE_REVOKE_URL,
    GOOGLE_TOKEN_URL,
)
from src.integrations.gmail_classifier import ClassificationResult
from src.integrations.gmail_service import sync_user_gmail


def _router_fake_http(
    *,
    profile_email: str = "candidate@example.com",
    profile_history_id: str = "555",
    history_response: Dict[str, Any] | None = None,
    messages: Dict[str, Dict[str, Any]] | None = None,
    message_list: List[Dict[str, str]] | None = None,
    watch_expiration_ms: int | None = None,
):
    calls: Dict[str, List[Any]] = {"post_form": [], "get": [], "post_json": []}
    messages = messages or {}
    if watch_expiration_ms is None:
        watch_expiration_ms = int((datetime.now(timezone.utc) + timedelta(days=7)).timestamp() * 1000)

    def fake_post_form(url: str, data: Dict[str, str]) -> Dict[str, Any]:
        calls["post_form"].append((url, dict(data)))
        if url == GOOGLE_REVOKE_URL:
            return {}
        if url == GOOGLE_TOKEN_URL:
            if data.get("grant_type") == "refresh_token":
                return {"access_token": "access-fake"}
            return {"access_token": "access-fake", "refresh_token": "refresh-secret-xyz"}
        return {}

    def fake_get_json(url: str, access_token: str) -> Dict[str, Any]:
        calls["get"].append((url, access_token))
        if url.endswith("/profile"):
            return {"emailAddress": profile_email, "historyId": profile_history_id}
        if "/history?" in url:
            if history_response is not None:
                return history_response
            return {"history": [], "historyId": profile_history_id}
        if "/messages/" in url:
            for mid, raw in messages.items():
                if f"/messages/{mid}" in url:
                    return raw
            return {}
        if "/messages?" in url:
            return {"messages": message_list or []}
        return {}

    def fake_post_json(url: str, payload_data: Dict[str, Any], access_token: str | None = None) -> Dict[str, Any]:
        calls["post_json"].append((url, dict(payload_data), access_token))
        if url.endswith("/watch"):
            return {"historyId": profile_history_id, "expiration": str(watch_expiration_ms)}
        return {}

    return calls, fake_post_form, fake_get_json, fake_post_json


def test_oauth_connect_callback_stores_history_id_watch_token_and_disconnect_revokes(tmp_path, monkeypatch):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_ID", "fake-gmail-client-id")
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_SECRET", "fake-gmail-client-secret")
    monkeypatch.setenv("GOOGLE_GMAIL_REDIRECT_URI", "https://saarathi.example/api/integrations/gmail/callback")
    monkeypatch.setenv("APP_BASE_URL", "https://saarathi.example")
    monkeypatch.setenv("GMAIL_PUBSUB_TOPIC", "projects/example/topics/gmail-push")
    calls, fake_post_form, fake_get_json, fake_post_json = _router_fake_http(profile_history_id="555")

    connect = client.get("/api/integrations/gmail/connect")
    assert connect.status_code == 200
    auth_url = connect.json()["auth_url"]
    parsed = urllib.parse.urlparse(auth_url)
    query = urllib.parse.parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert query["scope"] == [GMAIL_SCOPE]
    assert "gmail.modify" not in auth_url
    assert "gmail.send" not in auth_url
    assert "gmail.readonly" in auth_url
    assert query["access_type"] == ["offline"]
    assert "httponly" in connect.headers.get("set-cookie", "").lower()
    assert "samesite=lax" in connect.headers.get("set-cookie", "").lower()
    state = query["state"][0]

    with patch("src.dashboard.routers.gmail_sync._http_post_form", side_effect=fake_post_form), patch(
        "src.dashboard.routers.gmail_sync._http_get_json", side_effect=fake_get_json
    ), patch("src.dashboard.routers.gmail_sync._http_post_json", side_effect=fake_post_json):
        callback = client.get(f"/api/integrations/gmail/callback?code=fake-code&state={state}", follow_redirects=False)
        assert callback.status_code in (302, 307)
        assert callback.headers["location"] == "https://saarathi.example/?view=applications&gmail=connected"

    # Only the profile endpoint was called during connect: no full inbox import.
    get_urls = [url for url, _token in calls["get"]]
    assert len(get_urls) == 1
    assert get_urls[0].endswith("/profile")
    assert not any("/history" in url or "/messages" in url for url in get_urls)
    assert len(calls["post_json"]) == 1
    assert calls["post_json"][0][0].endswith("/watch")
    assert calls["post_json"][0][1]["topicName"] == "projects/example/topics/gmail-push"

    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT email_address, encrypted_refresh_token, scopes FROM user_oauth_tokens "
            "WHERE user_id = 1 AND provider = 'google_gmail'"
        )
        email_addr, encrypted, scopes = cur.fetchone()
        assert email_addr == "candidate@example.com"
        assert encrypted != "refresh-secret-xyz"
        assert "refresh-secret-xyz" not in encrypted
        assert decrypt_key_compat(encrypted) == "refresh-secret-xyz"
        assert scopes == GMAIL_SCOPE
        cur.execute(
            "SELECT history_id, watch_expiration, watch_error, health_state, last_sync_status "
            "FROM gmail_sync_state WHERE user_id = 1"
        )
        state_row = cur.fetchone()
        assert state_row[0] == "555"
        assert state_row[1] is not None
        assert state_row[2] is None
        assert state_row[3] == "connected"
        assert state_row[4] == "connected"
        cur.execute("SELECT COUNT(*) FROM processed_emails")
        assert cur.fetchone()[0] == 0

    status_resp = client.get("/api/integrations/gmail/status")
    assert status_resp.status_code == 200
    status = status_resp.json()
    assert status["connected"] is True
    assert status["email"] == "candidate@example.com"
    assert status["sync_health"] == "connected"
    assert status["watch"]["status"] == "active"
    assert status["watch"]["active"] is True
    assert status["polling"]["interval_minutes"] == 30
    status_text = json.dumps(status)
    assert "refresh-secret-xyz" not in status_text
    assert "access-fake" not in status_text
    assert "encrypted_refresh" not in status_text
    assert "client_id_prefix" in status
    assert status["redirect_uri"] == "https://saarathi.example/api/integrations/gmail/callback"

    with patch("src.dashboard.routers.gmail_sync._http_post_form", side_effect=fake_post_form):
        disconnect = client.delete("/api/integrations/gmail")
    assert disconnect.status_code == 200
    body = disconnect.json()
    assert body["disconnected"] is True
    assert body["revoked"] is True
    revoke_calls = [(url, data) for url, data in calls["post_form"] if url == GOOGLE_REVOKE_URL]
    assert len(revoke_calls) == 1
    assert revoke_calls[0][1]["token"] == "refresh-secret-xyz"
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM user_oauth_tokens WHERE user_id = 1 AND provider = 'google_gmail'")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT COUNT(*) FROM gmail_sync_state WHERE user_id = 1")
        assert cur.fetchone()[0] == 0
    final_status = client.get("/api/integrations/gmail/status").json()
    assert final_status["connected"] is False
    assert final_status["sync_health"] == "disconnected"


def decrypt_key_compat(value: str) -> str:
    from src.core.key_vault import decrypt_key

    return decrypt_key(value)


def test_oauth_callback_rejects_state_not_bound_to_browser_cookie(tmp_path, monkeypatch):
    client, _db_file, _ = setup_phase1(tmp_path, monkeypatch)
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_ID", "fake-gmail-client-id")
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_SECRET", "fake-gmail-client-secret")
    monkeypatch.setenv("GOOGLE_GMAIL_REDIRECT_URI", "https://saarathi.example/api/integrations/gmail/callback")
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    auth_url = client.get("/api/integrations/gmail/connect").json()["auth_url"]
    state = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)["state"][0]

    # Drop the browser-bound nonce cookie and replay the state token.
    client.cookies.clear()
    resp = client.get(f"/api/integrations/gmail/callback?code=fake-code&state={state}", follow_redirects=False)
    assert resp.status_code in (302, 307)
    assert resp.headers["location"] == "/?view=applications&gmail_error=invalid_state"

    resp_bad = client.get("/api/integrations/gmail/callback?code=fake-code&state=not-a-jwt", follow_redirects=False)
    assert resp_bad.headers["location"] == "/?view=applications&gmail_error=invalid_state"


def test_pubsub_endpoint_security_errors_and_unknown_mailbox(tmp_path, monkeypatch):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    monkeypatch.setenv("GMAIL_PUBSUB_WEBHOOK_SECRET", "fake-webhook-secret")

    malformed = client.post(
        "/api/integrations/gmail/pubsub?token=fake-webhook-secret",
        content="{not-json",
        headers={"Content-Type": "application/json"},
    )
    assert malformed.status_code == 400

    no_token = client.post("/api/integrations/gmail/pubsub", json=pubsub_body("candidate@example.com", "200"))
    assert no_token.status_code == 401
    wrong_token = client.post(
        "/api/integrations/gmail/pubsub?token=wrong-secret",
        json=pubsub_body("candidate@example.com", "200"),
    )
    assert wrong_token.status_code == 401

    unknown = client.post(
        "/api/integrations/gmail/pubsub?token=fake-webhook-secret",
        json=pubsub_body("nobody@example.com", "300"),
    )
    assert unknown.status_code == 200
    assert unknown.json() == {"ok": False, "unknown_mailbox": True, "email": "nobody@example.com"}

    missing_data = client.post(
        "/api/integrations/gmail/pubsub?token=fake-webhook-secret",
        json={"message": {}},
    )
    assert missing_data.status_code == 400
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM gmail_sync_state")
        assert cur.fetchone()[0] == 0


def test_pubsub_endpoint_push_sync_mocked_gmail_queues_review(tmp_path, monkeypatch):
    client, db_file, _ = setup_phase1(tmp_path, monkeypatch)
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_ID", "fake-gmail-client-id")
    monkeypatch.setenv("GOOGLE_GMAIL_CLIENT_SECRET", "fake-gmail-client-secret")
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    marker = "PUSH_ENDPOINT_BODY_MARKER"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
        seed_application(
            conn,
            app_id=70,
            job_id=70,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            url="https://acme.example/job/7",
        )
    messages = {
        "m-push": raw_gmail_message(
            "m-push",
            sender="Recruiting <recruiting@acme.example>",
            subject="Interview invitation",
            body=f"We would like to invite you to an interview. {marker}",
        )
    }
    calls, fake_post_form, fake_get_json, fake_post_json = _router_fake_http(
        history_response={
            "history": [{"id": "200", "messagesAdded": [{"message": {"id": "m-push", "threadId": "t-push"}}]}],
            "historyId": "200",
        },
        messages=messages,
    )
    classify_calls: List[Dict[str, Any]] = []

    def fake_classify(message: Dict[str, Any], **kwargs: Any) -> ClassificationResult:
        classify_calls.append({"message": message, **kwargs})
        return ClassificationResult(
            event_type="interview_invite",
            company="Acme GmbH",
            role="Backend Engineer",
            action="Choose an interview time",
            deadline=None,
            confidence=0.91,
            evidence_quote="We would like to invite you to an interview.",
            status="classified",
            ai_failed=False,
            attempts=1,
        )

    with patch("src.dashboard.routers.gmail_sync._http_post_form", side_effect=fake_post_form), patch(
        "src.dashboard.routers.gmail_sync._http_get_json", side_effect=fake_get_json
    ), patch("src.dashboard.routers.gmail_sync._http_post_json", side_effect=fake_post_json), patch(
        "src.integrations.gmail_service.classify_email", side_effect=fake_classify
    ):
        resp = client.post("/api/integrations/gmail/pubsub", json=pubsub_body("candidate@example.com", "200"))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    assert data["queued"] == 1
    assert data["trigger"] == "push"
    assert data["watermark_before"] == "100"
    assert data["watermark_after"] == "200"
    assert "FULL" not in json.dumps(data)
    assert marker not in resp.text
    assert len(classify_calls) == 1
    assert classify_calls[0]["user_id"] == 1
    get_urls = [url for url, _token in calls["get"]]
    assert any("/history?" in url and "startHistoryId=100" in url for url in get_urls)
    assert any("/messages/m-push" in url for url in get_urls)
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT history_id, last_sync_status, health_state FROM gmail_sync_state WHERE user_id = 1")
        assert cur.fetchone() == ("200", "success", "connected")
        cur.execute("SELECT event_type, review_state, evidence_quote FROM email_review_queue WHERE user_id = 1")
        row = cur.fetchone()
        assert row[0] == "interview_invite"
        assert row[1] == "PENDING"
        assert "invite you to an interview" in row[2]
        cur.execute("SELECT status FROM applications WHERE id = 70")
        assert cur.fetchone()[0] == "Applied"


def _sync_for_user(
    db_file: str,
    *,
    user_id: int,
    email_address: str,
    history_refs: List[Dict[str, str]],
    messages: Dict[str, Any],
    route_map: Dict[str, Any],
    latest_history_id: str = "200",
):
    with get_db_connection(db_file) as conn:
        seed_connection(conn, user_id, email_address, history_id="100")
    route, calls = route_by_marker(route_map)
    fake = FakeGmailClient(messages=messages, history_refs=history_refs, latest_history_id=latest_history_id)
    with get_db_connection(db_file) as conn:
        summary = sync_user_gmail(
            conn,
            user_id,
            trigger="push",
            client=fake,
            oauth_config=("cid", "secret"),
            now=datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc),
            route_fn=route,
            key_resolver=byok_resolver,
        )
    return summary, calls


def test_review_queue_api_fields_and_confirm_status_timeline_with_changed_application(tmp_path, monkeypatch):
    client, db_file, _user_state = setup_phase1(tmp_path, monkeypatch)
    marker = "REVIEW_API_MARKER"
    with get_db_connection(db_file) as conn:
        seed_application(
            conn,
            app_id=100,
            job_id=100,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            status="Applied",
            url="https://acme.example/job/100",
        )
        seed_application(
            conn,
            app_id=101,
            job_id=101,
            user_id=1,
            company="Beta Systems",
            title="Platform Engineer",
            status="Applied",
            url="https://beta.example/job/101",
        )
    messages = {
        "m-review": raw_gmail_message(
            "m-review",
            sender="Recruiting <recruiting@acme.example>",
            subject="Interview invitation",
            body=f"We would like to invite you to an interview for Backend Engineer. {marker}",
            date="2026-12-26T09:30:00+00:00",
        )
    }
    summary, _ = _sync_for_user(
        db_file,
        user_id=1,
        email_address="candidate@example.com",
        history_refs=[{"id": "m-review", "threadId": "t-review"}],
        messages=messages,
        route_map={
            marker: payload(
                "interview_invite",
                company="Acme GmbH",
                role="Backend Engineer",
                action="Choose an interview time",
                deadline="2027-01-05",
                confidence=0.92,
                evidence="We would like to invite you to an interview for Backend Engineer.",
            )
        },
    )
    assert summary["queued"] == 1

    resp = client.get("/api/email-reviews")
    assert resp.status_code == 200
    data = resp.json()
    assert data["pending_count"] == 1
    assert data["important_count"] == 1
    assert len(data["items"]) == 1
    item = data["items"][0]
    review_id = item["id"]
    assert item["event_type"] == "interview_invite"
    assert item["type_label"] == "Interview invite"
    assert item["extracted_company"] == "Acme GmbH"
    assert item["extracted_role"] == "Backend Engineer"
    assert item["action"] == "Choose an interview time"
    assert item["deadline"] == "2027-01-05"
    assert item["received_at"] == "2026-12-26T09:30:00+00:00"
    assert "invite you to an interview" in item["evidence_quote"]
    assert item["sender"] == "Recruiting <recruiting@acme.example>"
    assert item["subject"] == "Interview invitation"
    assert item["application_id"] == 100
    assert item["matched_company"] == "Acme GmbH"
    assert item["matched_role"] == "Backend Engineer"
    assert item["match_confidence"] > 0.5
    assert item["match_basis"] == "COMPANY_ROLE"
    assert item["classification_status"] == "classified"
    assert item["low_confidence"] is False
    assert item["requires_application"] is True
    assert item["priority"] == "important"
    assert item["notified_at"] is not None
    assert item["review_state"] == "PENDING"
    assert [(a["id"], a["company"], a["role"], a["status"]) for a in data["applications"]] == [
        (101, "Beta Systems", "Platform Engineer", "Applied"),
        (100, "Acme GmbH", "Backend Engineer", "Applied"),
    ]
    assert marker not in resp.text
    assert "FULL_BODY" not in resp.text

    # Phase 1: still no automatic status/timeline changes before Confirm.
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes, follow_up_at FROM applications WHERE id = 100")
        assert cur.fetchone() == ("Applied", "", None)
        cur.execute("SELECT status, notes FROM applications WHERE id = 101")
        assert cur.fetchone() == ("Applied", "")
        cur.execute("SELECT COUNT(*) FROM application_timeline")
        assert cur.fetchone()[0] == 0

    # User changes the matched application before confirming.
    confirm = client.post(f"/api/email-reviews/{review_id}/confirm", json={"application_id": 101})
    assert confirm.status_code == 200, confirm.text
    result = confirm.json()
    assert result["confirmed"] is True
    assert result["application_id"] == 101
    assert result["applied_status"] == "Interview"
    assert result["timeline_added"] is True

    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes, follow_up_at FROM applications WHERE id = 101")
        chosen_status, chosen_notes, chosen_follow = cur.fetchone()
        assert chosen_status == "Interview"
        assert "Choose an interview time" in chosen_notes
        assert "Gmail" in chosen_notes
        assert chosen_follow is None
        cur.execute("SELECT status, notes FROM applications WHERE id = 100")
        assert cur.fetchone() == ("Applied", "")
        cur.execute(
            "SELECT user_id, application_id, review_id, event_type, summary, evidence_quote, deadline "
            "FROM application_timeline WHERE review_id = ?",
            (review_id,),
        )
        timeline = cur.fetchone()
        assert timeline[0] == 1
        assert timeline[1] == 101
        assert timeline[2] == review_id
        assert timeline[3] == "interview_invite"
        assert timeline[4] == "Choose an interview time"
        assert timeline[6] == "2027-01-05"
        cur.execute("SELECT review_state, resolved_at, application_id FROM email_review_queue WHERE id = ?", (review_id,))
        q = cur.fetchone()
        assert q[0] == "APPROVED"
        assert q[1] is not None
        assert q[2] == 101

    assert client.get("/api/email-reviews").json()["items"] == []
    all_items = client.get("/api/email-reviews?state=ALL").json()["items"]
    assert len(all_items) == 1
    assert all_items[0]["review_state"] == "APPROVED"
    again = client.post(f"/api/email-reviews/{review_id}/confirm", json={"application_id": 101})
    assert again.status_code == 409


def test_review_queue_low_confidence_and_unclassified_are_flagged_never_preconfirmed(tmp_path, monkeypatch):
    client, db_file, _user_state = setup_phase1(tmp_path, monkeypatch)
    low_marker = "LOW_CONFIDENCE_ITEM_MARKER"
    unclassified_marker = "UNCLASSIFIED_ITEM_MARKER"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
        seed_application(
            conn,
            app_id=120,
            job_id=120,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            status="Applied",
            url="https://acme.example/job/120",
        )
    messages = {
        "m-low": raw_gmail_message(
            "m-low",
            sender="recruiting@acme.example",
            subject="Next steps",
            body=f"Please upload your transcript to continue. {low_marker}",
        ),
        "m-un": raw_gmail_message(
            "m-un",
            sender="recruiting@acme.example",
            subject="Application update",
            body=f"Unclear message content for manual review. {unclassified_marker}",
        ),
    }
    route, _calls = route_by_marker(
        {
            low_marker: payload(
                "action_required",
                company="Acme GmbH",
                role="Backend Engineer",
                action="Upload your transcript",
                deadline=None,
                confidence=0.55,
                evidence="Please upload your transcript to continue.",
            )
        },
        default="this is not valid json",
    )
    fake = FakeGmailClient(
        messages=messages,
        history_refs=[{"id": "m-low", "threadId": "t-low"}, {"id": "m-un", "threadId": "t-un"}],
        latest_history_id="200",
    )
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
        )
    assert summary["queued"] == 2
    assert summary["unclassified"] == 1

    data = client.get("/api/email-reviews").json()
    assert len(data["items"]) == 2
    low = next(i for i in data["items"] if i["event_type"] == "action_required")
    unclassified = next(i for i in data["items"] if i["classification_status"] == "unclassified")
    assert low["low_confidence"] is True
    assert low["confidence"] == pytest.approx(0.55)
    assert low["requires_application"] is False
    assert low["action"] == "Upload your transcript"
    assert low["review_state"] == "PENDING"
    assert unclassified["event_type"] is None
    assert unclassified["type_label"] == "Unclassified"
    assert unclassified["low_confidence"] is False
    assert unclassified["evidence_quote"] is None
    assert unclassified["application_id"] is None
    assert "invalid JSON" in unclassified["unclassified_reason"]
    assert unclassified["review_state"] == "PENDING"

    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes, follow_up_at FROM applications WHERE id = 120")
        assert cur.fetchone() == ("Applied", "", None)
        cur.execute("SELECT COUNT(*) FROM application_timeline")
        assert cur.fetchone()[0] == 0

    # Confirm the unclassified item without an application: queue resolves as a
    # manual review record, but no application status or timeline changes.
    confirm_unclassified = client.post(f"/api/email-reviews/{unclassified['id']}/confirm", json={"application_id": None})
    assert confirm_unclassified.status_code == 200, confirm_unclassified.text
    assert confirm_unclassified.json()["applied_status"] is None
    assert confirm_unclassified.json()["timeline_added"] is False
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes FROM applications WHERE id = 120")
        assert cur.fetchone() == ("Applied", "")
        cur.execute("SELECT review_state, application_id FROM email_review_queue WHERE id = ?", (unclassified["id"],))
        assert cur.fetchone() == ("APPROVED", None)

    # Low-confidence item still needs an explicit Confirm; it was not pre-confirmed.
    assert client.post(f"/api/email-reviews/{low['id']}/dismiss").status_code == 200
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes FROM applications WHERE id = 120")
        assert cur.fetchone() == ("Applied", "")
        cur.execute("SELECT COUNT(*) FROM application_timeline")
        assert cur.fetchone()[0] == 0


def test_review_confirmation_timeline_only_and_action_deadline_do_not_change_status(tmp_path, monkeypatch):
    client, db_file, _user_state = setup_phase1(tmp_path, monkeypatch)
    conf_marker = "CONFIRMATION_TIMELINE_MARKER"
    deadline_marker = "DEADLINE_FOLLOWUP_MARKER"
    with get_db_connection(db_file) as conn:
        seed_connection(conn, 1, "candidate@example.com", history_id="100")
        seed_application(
            conn,
            app_id=130,
            job_id=130,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            status="Applied",
            url="https://acme.example/job/130",
        )
    messages = {
        "m-conf": raw_gmail_message(
            "m-conf",
            sender="recruiting@acme.example",
            subject="Application received",
            body=f"We received your application successfully. {conf_marker}",
        ),
        "m-dead": raw_gmail_message(
            "m-dead",
            sender="recruiting@acme.example",
            subject="Documents needed",
            body=f"Please send your documents by 2027-01-15. {deadline_marker}",
        ),
    }
    route, _ = route_by_marker(
        {
            conf_marker: payload(
                "confirmation",
                company="Acme GmbH",
                role="Backend Engineer",
                confidence=0.9,
                evidence="We received your application successfully.",
            ),
            deadline_marker: payload(
                "deadline",
                company="Acme GmbH",
                role="Backend Engineer",
                action="Send documents",
                deadline="2027-01-15",
                confidence=0.9,
                evidence="Please send your documents by 2027-01-15.",
            ),
        }
    )
    fake = FakeGmailClient(
        messages=messages,
        history_refs=[{"id": "m-conf", "threadId": "t-conf"}, {"id": "m-dead", "threadId": "t-dead"}],
        latest_history_id="200",
    )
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
        )
    assert summary["queued"] == 2
    items = client.get("/api/email-reviews").json()["items"]
    conf_item = next(i for i in items if i["event_type"] == "confirmation")
    dead_item = next(i for i in items if i["event_type"] == "deadline")
    assert conf_item["priority"] == "low"
    assert conf_item["notified_at"] is None
    assert dead_item["priority"] == "important"

    conf_confirm = client.post(f"/api/email-reviews/{conf_item['id']}/confirm")
    assert conf_confirm.status_code == 200
    conf_result = conf_confirm.json()
    assert conf_result["applied_status"] is None
    assert conf_result["timeline_added"] is True
    assert conf_result["application_id"] == 130

    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes, follow_up_at FROM applications WHERE id = 130")
        row = cur.fetchone()
        assert row[0] == "Applied"  # confirmation is timeline-only, never a status write
        assert "Gmail" in row[1]
        assert row[2] is None
        cur.execute("SELECT event_type, application_id FROM application_timeline WHERE review_id = ?", (conf_item["id"],))
        assert cur.fetchone() == ("confirmation", 130)

    dead_confirm = client.post(f"/api/email-reviews/{dead_item['id']}/confirm")
    assert dead_confirm.status_code == 200
    dead_result = dead_confirm.json()
    assert dead_result["applied_status"] is None
    assert dead_result["timeline_added"] is True
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes, follow_up_at FROM applications WHERE id = 130")
        row = cur.fetchone()
        assert row[0] == "Applied"
        assert "Gmail Action" in row[1]
        assert "Send documents" in row[1]
        assert row[2] == "2027-01-15"
        cur.execute("SELECT event_type, deadline, summary FROM application_timeline WHERE review_id = ?", (dead_item["id"],))
        assert cur.fetchone() == ("deadline", "2027-01-15", "Send documents")


def test_review_dismiss_never_reappears_and_cross_tenant_access_is_blocked(tmp_path, monkeypatch):
    client, db_file, user_state = setup_phase1(tmp_path, monkeypatch)
    marker_one = "TENANT_ONE_REJECTION_MARKER"
    marker_two = "TENANT_TWO_REJECTION_MARKER"
    with get_db_connection(db_file) as conn:
        seed_application(
            conn,
            app_id=100,
            job_id=100,
            user_id=1,
            company="Acme GmbH",
            title="Backend Engineer",
            status="Applied",
            url="https://acme.example/job/100",
        )
        seed_application(
            conn,
            app_id=200,
            job_id=200,
            user_id=2,
            company="Acme GmbH",
            title="Backend Engineer",
            status="Applied",
            url="https://acme.example/job/200",
        )
    # Build real messages with per-tenant bodies.
    raw_one = raw_gmail_message(
        "m-one", sender="recruiting@acme.example", subject="Application update", body=f"Your application update. {marker_one}"
    )
    raw_two = raw_gmail_message(
        "m-two",
        sender="recruiting@acme.example",
        subject="Application update",
        body=f"Your application update. {marker_two}",
    )

    summary_one, _ = _sync_for_user(
        db_file,
        user_id=1,
        email_address="candidate@example.com",
        history_refs=[{"id": "m-one", "threadId": "t-one"}],
        messages={"m-one": raw_one},
        route_map={marker_one: payload("rejection", evidence="We will not move forward.")},
    )
    summary_two, _ = _sync_for_user(
        db_file,
        user_id=2,
        email_address="tenant-two@example.com",
        history_refs=[{"id": "m-two", "threadId": "t-two"}],
        messages={"m-two": raw_two},
        route_map={marker_two: payload("rejection", evidence="We will not move forward.")},
    )
    assert summary_one["queued"] == 1 and summary_two["queued"] == 1

    user1_items = client.get("/api/email-reviews").json()["items"]
    assert len(user1_items) == 1
    assert user1_items[0]["gmail_message_id"] == "m-one"
    item_one_id = user1_items[0]["id"]
    assert client.get("/api/integrations/gmail/status").json()["pending_review_count"] == 1

    # Switch to tenant 2.
    user_state["user"] = {"id": 2, "email": "tenant-two@example.com", "role": "user"}
    user2_items = client.get("/api/email-reviews").json()["items"]
    assert len(user2_items) == 1
    assert user2_items[0]["gmail_message_id"] == "m-two"
    item_two_id = user2_items[0]["id"]
    status_two = client.get("/api/integrations/gmail/status").json()
    assert status_two["pending_review_count"] == 1
    assert status_two["email"] == "tenant-two@example.com"
    app_ids_user2 = [a["id"] for a in client.get("/api/email-reviews").json()["applications"]]
    assert app_ids_user2 == [200]

    # Cross-tenant review actions and application targets are blocked.
    assert client.post(f"/api/email-reviews/{item_one_id}/dismiss").status_code == 404
    assert client.post(f"/api/email-reviews/{item_one_id}/confirm", json={}).status_code == 404
    cross_app = client.post(f"/api/email-reviews/{item_two_id}/confirm", json={"application_id": 100})
    assert cross_app.status_code == 404

    # Switch back to tenant 1; own item still pending.
    user_state["user"] = {"id": 1, "email": "pandeytoya22@gmail.com", "role": "admin"}
    own = client.get("/api/email-reviews").json()["items"]
    assert len(own) == 1 and own[0]["id"] == item_one_id
    assert own[0]["review_state"] == "PENDING"

    # Tenant 1 cannot confirm into tenant 2's application.
    assert client.post(f"/api/email-reviews/{item_one_id}/confirm", json={"application_id": 200}).status_code == 404
    assert client.post(f"/api/email-reviews/{item_two_id}/dismiss").status_code == 404

    # Dismiss is terminal and does not change any application.
    dismissed = client.post(f"/api/email-reviews/{item_one_id}/dismiss")
    assert dismissed.status_code == 200
    assert dismissed.json()["dismissed"] is True
    assert client.get("/api/email-reviews").json()["items"] == []
    assert client.post(f"/api/email-reviews/{item_one_id}/dismiss").status_code == 200  # idempotent
    assert client.post(f"/api/email-reviews/{item_one_id}/confirm", json={}).status_code == 409
    all_one = client.get("/api/email-reviews?state=ALL").json()["items"]
    assert len(all_one) == 1 and all_one[0]["review_state"] == "DISMISSED"
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes FROM applications WHERE id = 100")
        assert cur.fetchone() == ("Applied", "")
        cur.execute("SELECT COUNT(*) FROM application_timeline WHERE user_id = 1")
        assert cur.fetchone()[0] == 0

    # Re-running Gmail sync for the same message never resurrects the dismissed review.
    replay, _ = _sync_for_user(
        db_file,
        user_id=1,
        email_address="candidate@example.com",
        history_refs=[{"id": "m-one", "threadId": "t-one"}],
        messages={"m-one": raw_one},
        route_map={marker_one: payload("rejection", evidence="We will not move forward.")},
    )
    assert replay["queued"] == 0
    assert replay["already_processed"] == 1
    after_replay = client.get("/api/email-reviews?state=ALL").json()["items"]
    assert len(after_replay) == 1 and after_replay[0]["review_state"] == "DISMISSED"
    assert client.get("/api/email-reviews").json()["items"] == []

    # Tenant 2 item is untouched and can only be resolved by tenant 2.
    user_state["user"] = {"id": 2, "email": "tenant-two@example.com", "role": "user"}
    confirm_two = client.post(f"/api/email-reviews/{item_two_id}/confirm", json={"application_id": 200})
    assert confirm_two.status_code == 200
    with get_db_connection(db_file) as conn:
        cur = conn.cursor()
        cur.execute("SELECT status, notes FROM applications WHERE id = 200")
        row = cur.fetchone()
        assert row[0] == "Rejected"
        cur.execute("SELECT status FROM applications WHERE id = 100 AND user_id = 1")
        assert cur.fetchone()[0] == "Applied"
        cur.execute("SELECT user_id, application_id, event_type FROM application_timeline")
        rows = cur.fetchall()
        assert rows == [(2, 200, "rejection")]

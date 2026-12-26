"""Shared fakes/helpers for Gmail Phase 1 tests. Fake data only."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient

from src.core.key_vault import encrypt_key, fingerprint
from src.dashboard.app import create_app
from src.dashboard.routers.auth import require_authenticated_user
from src.dashboard.routers.tracker import get_current_user
from src.db.database import get_db_connection, setup_db
from src.integrations.gmail_client import GmailApiError, GMAIL_SCOPE

FAKE_USER_ID = 501
OTHER_USER_ID = 502
FAKE_USER_KEY = "AIzaSyFakeNonAdminGmailKey1234567890"
FAKE_SERVER_KEY = "AIzaSyFakeServerGmailKey1234567890"
FAKE_REFRESH = "refresh-fake-example-token"


def b64url(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def raw_gmail_message(
    mid: str,
    *,
    sender: str,
    subject: str,
    body: str,
    thread_id: str = "thread-1",
    label_ids: Optional[List[str]] = None,
    date: str = "2026-12-26T09:30:00+00:00",
    html: bool = False,
    extra_headers: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    headers = [
        {"name": "From", "value": sender},
        {"name": "To", "value": "candidate@example.com"},
        {"name": "Subject", "value": subject},
        {"name": "Date", "value": date},
        {"name": "Message-ID", "value": f"<{mid}@example.com>"},
    ]
    for item in extra_headers or []:
        headers.append(item)
    return {
        "id": mid,
        "threadId": thread_id,
        "labelIds": label_ids if label_ids is not None else ["INBOX"],
        "snippet": subject,
        "payload": {
            "mimeType": "text/html" if html else "text/plain",
            "headers": headers,
            "body": {"data": b64url(body)},
        },
    }


def payload(
    event_type: str,
    *,
    company: Optional[str] = "Acme GmbH",
    role: Optional[str] = "Backend Engineer",
    action: Optional[str] = None,
    deadline: Optional[str] = None,
    confidence: float = 0.9,
    evidence: str = "We would like to invite you to an interview.",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "event_type": event_type,
        "company": company,
        "role": role,
        "action": action,
        "deadline": deadline,
        "confidence": confidence,
        "evidence_quote": evidence,
    }
    if extra:
        data.update(extra)
    return data


def route_by_marker(result_map: Dict[str, Any], default: Any = None):
    calls: List[Dict[str, Any]] = []

    def route(system_prompt: str, user_prompt: str, **kwargs: Any) -> Any:
        calls.append({"system": system_prompt, "user": user_prompt, "kwargs": kwargs})
        for marker, value in result_map.items():
            if marker in user_prompt:
                if callable(value):
                    return value(user_prompt, len(calls))
                if isinstance(value, str):
                    return value
                return json.dumps(value)
        if default is None:
            return json.dumps(
                payload(
                    "other_job_mail",
                    company="Acme GmbH",
                    role="Backend Engineer",
                    confidence=0.8,
                    evidence="General application update.",
                )
            )
        if callable(default):
            return default(user_prompt, len(calls))
        if isinstance(default, str):
            return default
        return json.dumps(default)

    return route, calls


def byok_resolver(user_id: int):
    return "fake-gemini-key", "byok"


def setup_phase1(tmp_path, monkeypatch, current: Optional[Dict[str, Any]] = None):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir(exist_ok=True)
    db_file = str(tmp_path / "data" / "karriere.db")
    monkeypatch.setattr("src.db.database.DB_PATH", db_file)
    setup_db(db_file)

    with get_db_connection(db_file) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users (id, email, full_name, role, tier, is_verified) "
            "VALUES (2, 'tenant-two@example.com', 'Tenant Two', 'user', 'free', 1)"
        )
        conn.commit()

    app = create_app()
    user_state = {"user": current or {"id": 1, "email": "pandeytoya22@gmail.com", "role": "admin"}}
    app.dependency_overrides[require_authenticated_user] = lambda: user_state["user"]
    app.dependency_overrides[get_current_user] = lambda: user_state["user"]
    return TestClient(app), db_file, user_state


def seed_connection(
    conn: Any,
    user_id: int,
    email_address: str,
    *,
    refresh_token: str = FAKE_REFRESH,
    history_id: str = "100",
    last_poll_at: str = "2026-12-26T10:00:00+00:00",
    watch_expiration: Optional[str] = None,
    watch_error: Optional[str] = None,
    health_state: str = "connected",
    last_sync_status: str = "connected",
) -> None:
    cur = conn.cursor()
    cur.execute("DELETE FROM user_oauth_tokens WHERE user_id = ? AND provider = 'google_gmail'", (user_id,))
    cur.execute(
        "INSERT INTO user_oauth_tokens (user_id, provider, email_address, encrypted_refresh_token, scopes) "
        "VALUES (?, 'google_gmail', ?, ?, ?)",
        (user_id, email_address, encrypt_key(refresh_token), GMAIL_SCOPE),
    )
    cur.execute("DELETE FROM gmail_sync_state WHERE user_id = ?", (user_id,))
    cur.execute(
        """
        INSERT INTO gmail_sync_state
            (user_id, email_address, history_id, last_poll_at, last_sync_status,
             health_state, watch_expiration, watch_error)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, email_address, history_id, last_poll_at, last_sync_status, health_state, watch_expiration, watch_error),
    )
    conn.commit()


def seed_application(
    conn: Any,
    *,
    app_id: int,
    job_id: int,
    user_id: int,
    company: str,
    title: str,
    status: str = "Applied",
    url: str = "https://acme.example/job/1",
    notes: str = "",
    sent_to: Optional[str] = None,
) -> None:
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO jobs (id, title, company, url) VALUES (?, ?, ?, ?)",
        (job_id, title, company, url),
    )
    cur.execute(
        """
        INSERT OR REPLACE INTO applications
            (id, user_id, job_id, status, applied_at, notes, sent_to)
        VALUES (?, ?, ?, ?, '2026-12-01', ?, ?)
        """,
        (app_id, user_id, job_id, status, notes, sent_to),
    )
    conn.commit()


def seed_byok_key(conn: Any, user_id: int, key: str = FAKE_USER_KEY) -> None:
    cur = conn.cursor()
    cur.execute("DELETE FROM user_ai_keys WHERE user_id = ?", (user_id,))
    cur.execute(
        """
        INSERT INTO user_ai_keys
            (user_id, provider, key_ciphertext, key_fingerprint, key_last4, status, last_validated_at)
        VALUES (?, 'gemini', ?, ?, ?, 'active', CURRENT_TIMESTAMP)
        """,
        (user_id, encrypt_key(key), fingerprint(key), key[-4:]),
    )
    conn.commit()


def pubsub_body(email_address: str, history_id: str = "500") -> Dict[str, Any]:
    data = b64url(json.dumps({"emailAddress": email_address, "historyId": history_id}))
    return {"message": {"data": data, "messageId": "pubsub-msg-1"}, "subscription": "projects/test/subscriptions/gmail"}


class FakeGmailClient:
    """In-memory stand-in for GmailClient. Never performs network I/O."""

    def __init__(
        self,
        *,
        messages: Optional[Dict[str, Dict[str, Any]]] = None,
        history_refs: Optional[List[Dict[str, str]]] = None,
        latest_history_id: str = "500",
        resync_refs: Optional[List[Dict[str, str]]] = None,
        profile_email: str = "candidate@example.com",
        profile_history_id: str = "500",
        history_error: Optional[GmailApiError] = None,
        resync_error: Optional[GmailApiError] = None,
        refresh_error: Optional[GmailApiError] = None,
        watch_error: Optional[GmailApiError] = None,
        watch_expiration_ms: Optional[int] = None,
        revoke_error: Optional[GmailApiError] = None,
        fetch_errors: Optional[Dict[str, GmailApiError]] = None,
    ) -> None:
        self.messages = messages or {}
        self.history_refs = history_refs if history_refs is not None else []
        self.latest_history_id = latest_history_id
        self.resync_refs = resync_refs or []
        self.profile_email = profile_email
        self.profile_history_id = profile_history_id
        self.history_error = history_error
        self.resync_error = resync_error
        self.refresh_error = refresh_error
        self.watch_error = watch_error
        self.watch_expiration_ms = watch_expiration_ms
        self.revoke_error = revoke_error
        self.fetch_errors = fetch_errors or {}
        self.history_calls: List[str] = []
        self.resync_queries: List[str] = []
        self.message_fetches: List[str] = []
        self.profile_calls = 0
        self.watch_calls: List[tuple] = []
        self.refreshed_tokens: List[str] = []
        self.revoked_tokens: List[str] = []

    def refresh_access_token(self, client_id: str, client_secret: str, refresh_token: str) -> Dict[str, Any]:
        self.refreshed_tokens.append(refresh_token)
        if self.refresh_error:
            raise self.refresh_error
        return {"access_token": "fake-access-token"}

    def start_watch(self, access_token: str, topic_name: str, label_ids=("INBOX",)) -> Dict[str, Any]:
        self.watch_calls.append((access_token, topic_name, tuple(label_ids)))
        if self.watch_error:
            raise self.watch_error
        expiration = self.watch_expiration_ms
        if expiration is None:
            expiration = int((datetime.now(timezone.utc) + timedelta(days=7)).timestamp() * 1000)
        return {"historyId": self.latest_history_id, "expiration": str(expiration)}

    def revoke_token(self, refresh_token: str) -> None:
        self.revoked_tokens.append(refresh_token)
        if self.revoke_error:
            raise self.revoke_error

    def get_profile(self, access_token: str) -> Dict[str, Any]:
        self.profile_calls += 1
        return {"emailAddress": self.profile_email, "historyId": self.profile_history_id}

    def list_history(self, access_token: str, start_history_id: str):
        self.history_calls.append(str(start_history_id))
        if self.history_error:
            raise self.history_error
        return list(self.history_refs), self.latest_history_id

    def list_messages(self, access_token: str, query: str = "newer_than:14d"):
        self.resync_queries.append(query)
        if self.resync_error:
            raise self.resync_error
        return list(self.resync_refs)

    def get_message(self, access_token: str, message_id: str) -> Dict[str, Any]:
        self.message_fetches.append(message_id)
        if message_id in self.fetch_errors:
            raise self.fetch_errors[message_id]
        if message_id not in self.messages:
            raise GmailApiError("Gmail message not found.", status_code=404, error_code="not_found")
        return self.messages[message_id]

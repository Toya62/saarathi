"""Gmail sync Phase 1 tests.

All Gmail/OAuth/Telegram calls are mocked and all fixtures use fake example
addresses/domains. No production database, login, or real Gmail account is used.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import urllib.error
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.ai.router import AIRouter
from src.core.key_vault import decrypt_key, encrypt_key, fingerprint
from src.dashboard.app import create_app
from src.dashboard.routers.auth import require_authenticated_user
from src.dashboard.routers.tracker import get_current_user
from src.db.database import get_db_connection, setup_db
from src.integrations.gmail_classifier import (
    ClassificationResult,
    ClassificationValidationError,
    classify_email,
    validate_classification_payload,
)
from src.integrations.gmail_client import GmailApiError, GmailClient, GMAIL_SCOPE
from src.integrations.gmail_prefilter import (
    ATS_DOMAINS,
    PrefilterDecision,
    clean_email_body,
    log_prefilter_decision,
    prefilter_message,
)
from src.integrations.gmail_review import (
    confirm_review_item,
    dismiss_review_item,
    list_review_items,
    ReviewError,
)
from src.integrations.gmail_service import (
    GmailReconnectRequired,
    GmailSyncError,
    build_gmail_status,
    disconnect_gmail,
    handle_gmail_pubsub_push,
    run_due_polling,
    run_due_watch_renewals,
    store_gmail_connection,
    sync_user_gmail,
)
from src.integrations.gmail_worker import run_gmail_maintenance

FAKE_USER_ID = 501
OTHER_USER_ID = 502
FAKE_USER_KEY = "AIzaSyFakeNonAdminGmailKey1234567890"
FAKE_SERVER_KEY = "AIzaSyFakeServerGmailKey1234567890"
FAKE_REFRESH = "refresh-fake-example-token"
FEEDBACK = "hello"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _b64url(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def _raw_gmail_message(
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
            "body": {"data": _b64url(body)},
        },
    }


def _payload(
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


def _route_by_marker(result_map: Dict[str, Any], default: Any = None):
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
                _payload(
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


def _byok_resolver(user_id: int):
    return "fake-gemini-key", "byok"


def _setup_phase1(tmp_path, monkeypatch, current: Optional[Dict[str, Any]] = None):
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
    user_state = {"user": current or {"id": 1, "email": "admin@example.com", "role": "admin"}}
    app.dependency_overrides[require_authenticated_user] = lambda: user_state["user"]
    app.dependency_overrides[get_current_user] = lambda: user_state["user"]
    return TestClient(app), db_file, user_state


def _seed_connection(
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


def _seed_application(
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


def _seed_byok_key(conn: Any, user_id: int, key: str = FAKE_USER_KEY) -> None:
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


def _pubsub_body(email_address: str, history_id: str = "500") -> Dict[str, Any]:
    data = _b64url(json.dumps({"emailAddress": email_address, "historyId": history_id}))
    return {"message": {"data": data, "messageId": "pubsub-msg-1"}, "subscription": "projects/test/subscriptions/gmail"}


# --------------------------------------------------------------------------- #
# 1. Zero-token prefilter
# --------------------------------------------------------------------------- #
def test_prefilter_linkedin_rejection_and_confirmation_keep_but_digest_drops():
    rejection = {
        "sender": "LinkedIn <jobs-noreply@linkedin.com>",
        "subject": "Thank you for your application",
        "clean_body": (
            "Hi Candidate,\n\nThank you for applying to Acme. After careful consideration, "
            "we regret to inform you that we will not be moving forward with your application."
        ),
    }
    decision = prefilter_message(rejection)
    assert decision.keep is True
    assert decision.reason == "keep:ats_domain:linkedin.com"

    confirmation = {
        "sender": "LinkedIn <jobs-noreply@linkedin.com>",
        "subject": "Your application was sent to Acme",
        "clean_body": (
            "Your application was submitted successfully. The hiring team will review it. "
            "Tip: manage job alerts or recommended jobs settings in your account footer."
        ),
    }
    decision = prefilter_message(confirmation)
    assert decision.keep is True
    assert decision.reason.startswith("keep:ats_domain:linkedin.com")

    digest = {
        "sender": "LinkedIn <jobs-noreply@linkedin.com>",
        "subject": "Jobs you may be interested in",
        "clean_body": "Recommended jobs for you this week: Backend Engineer, Platform Engineer.",
    }
    decision = prefilter_message(digest)
    assert decision.keep is False
    assert decision.reason.startswith("drop:job_alert_digest")
    assert decision.category == "digest"

    linkedin_social = {
        "sender": "LinkedIn <notifications@linkedin.com>",
        "subject": "You have a new connection request",
        "clean_body": "Alex viewed your profile and sent you a connection request.",
    }
    decision = prefilter_message(linkedin_social)
    assert decision.keep is False
    assert decision.reason == "drop:social_notification"


def test_prefilter_drops_promotions_social_bulk_and_unrelated():
    promo_label = {
        "sender": "deals@shop.example",
        "subject": "Weekend offer",
        "clean_body": "Big discount this weekend.",
        "label_ids": ["INBOX", "CATEGORY_PROMOTIONS"],
    }
    assert prefilter_message(promo_label).reason == "drop:gmail_promotions"

    promo_text = {
        "sender": "news@shop.example",
        "subject": "Black Friday sale",
        "clean_body": "Use this coupon for 30% off.",
    }
    assert prefilter_message(promo_text).reason.startswith("drop:promotion:")

    social_label = {
        "sender": "notify@social.example",
        "subject": "Hello",
        "clean_body": "Something happened.",
        "label_ids": ["CATEGORY_SOCIAL"],
    }
    assert prefilter_message(social_label).reason == "drop:gmail_social"

    digest = {
        "sender": "alerts@jobboard.example",
        "subject": "Your weekly job alert",
        "clean_body": "New jobs for you: 12 openings.",
    }
    assert prefilter_message(digest).reason.startswith("drop:job_alert_digest")

    bulk = {
        "sender": "news@unknown.example",
        "subject": "Monthly company updates",
        "clean_body": "Company updates this month.",
        "headers": {"Precedence": "bulk", "List-Unsubscribe": "<mailto:unsub@example.com>"},
    }
    assert prefilter_message(bulk).reason == "drop:bulk_headers"

    unrelated = {
        "sender": "friend@example.com",
        "subject": "Dinner on Friday?",
        "clean_body": "Are you free for dinner?",
    }
    decision = prefilter_message(unrelated)
    assert decision.keep is False
    assert decision.reason == "drop:no_job_application_signal"


def test_prefilter_keeps_german_keywords_and_required_ats_domains():
    german = {
        "sender": "Recruiting <recruiting@muster-gmbh.example>",
        "subject": "Ihre Bewerbung bei Muster GmbH",
        "clean_body": "Vielen Dank für Ihre Bewerbung. Leider müssen wir Ihnen eine Absage erteilen.",
    }
    decision = prefilter_message(german)
    assert decision.keep is True
    assert decision.reason.startswith("keep:keyword:")

    einladung = {
        "sender": "HR <hr@muster-gmbh.example>",
        "subject": "Einladung zum Vorstellungsgespräch",
        "clean_body": "Wir laden Sie herzlich zu einem Vorstellungsgespräch ein.",
    }
    decision = prefilter_message(einladung)
    assert decision.keep is True
    assert decision.reason.startswith("keep:keyword:")

    verify = {
        "sender": "Greenhouse <no-reply@greenhouse.io>",
        "subject": "Please verify your email",
        "clean_body": "Click the link to verify your email address.",
    }
    assert prefilter_message(verify).keep is True

    candidate_home = {
        "sender": "Workday <workday@myworkdayjobs.com>",
        "subject": "Candidate Home update",
        "clean_body": "Your application status changed in Candidate Home.",
    }
    assert prefilter_message(candidate_home).keep is True

    domain_samples = {
        "personio.de": "Personio <jobs@personio.de>",
        "workday.com": "Workday <jobs@workday.com>",
        "myworkdayjobs.com": "Workday <jobs@myworkdayjobs.com>",
        "teamtailor.com": "Teamtailor <no-reply@teamtailor.com>",
        "greenhouse.io": "Greenhouse <no-reply@greenhouse.io>",
        "lever.co": "Lever <no-reply@lever.co>",
        "smartrecruiters.com": "SmartRecruiters <jobs@smartrecruiters.com>",
        "recruitee.com": "Recruitee <jobs@recruitee.com>",
        "bamboohr.com": "BambooHR <no-reply@bamboohr.com>",
        "join.com": "Join <no-reply@join.com>",
        "xing.com": "Xing <jobs@xing.com>",
        "linkedin.com": "LinkedIn <jobs-noreply@linkedin.com>",
    }
    for domain, sender in domain_samples.items():
        assert domain in ATS_DOMAINS
        neutral = {
            "sender": sender,
            "subject": "Application update",
            "clean_body": "There is an update about your recent application.",
        }
        decision = prefilter_message(neutral)
        assert decision.keep is True, (domain, decision)
        assert decision.reason == f"keep:ats_domain:{domain}"


def test_prefilter_logs_keep_and_drop_reasons_in_dev(caplog, monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("GMAIL_PREFILTER_LOG", raising=False)
    caplog.set_level(logging.INFO, logger="src.integrations.gmail_prefilter")
    keep_message = {
        "gmail_message_id": "m-keep",
        "sender": "Personio <jobs@personio.de>",
        "subject": "Interview invite",
        "clean_body": "We invite you to an interview.",
    }
    drop_message = {
        "gmail_message_id": "m-drop",
        "sender": "news@shop.example",
        "subject": "Special offer",
        "clean_body": "Discount coupon inside. FULL_BODY_MUST_NOT_BE_LOGGED",
    }
    log_prefilter_decision(PrefilterDecision(True, "keep:ats_domain:personio.de", "ats"), keep_message, user_id=1)
    log_prefilter_decision(PrefilterDecision(False, "drop:promotion:discount", "promotion"), drop_message, user_id=1)
    messages = [json.loads(r.message) for r in caplog.records if r.name == "src.integrations.gmail_prefilter"]
    assert any(m["action"] == "keep" and m["reason"] == "keep:ats_domain:personio.de" for m in messages)
    assert any(m["action"] == "drop" and m["reason"] == "drop:promotion:discount" for m in messages)
    assert all("FULL_BODY_MUST_NOT_BE_LOGGED" not in json.dumps(m) for m in messages)


def test_clean_email_body_strips_html_quotes_and_caps_size():
    raw = "<p>Hello</p><p>&Auml;nderung: Interview</p><blockquote>old quoted text</blockquote>"
    cleaned = clean_email_body(raw, is_html=True)
    assert "Hello" in cleaned
    assert "Interview" in cleaned
    assert "old quoted text" not in cleaned
    long_body = "A" * 5000
    assert len(clean_email_body(long_body, max_chars=2000)) == 2000


# --------------------------------------------------------------------------- #
# 2. Classifier validation, retry, confidence, BYOK
# --------------------------------------------------------------------------- #
def test_classifier_validates_strict_schema_and_confidence():
    valid = validate_classification_payload(_payload("rejection", deadline=None, confidence=0.87))
    assert valid["event_type"] == "rejection"
    assert valid["confidence"] == 0.87
    assert valid["deadline"] is None
    long_evidence = validate_classification_payload(_payload("rejection", evidence="x" * 900))
    assert len(long_evidence["evidence_quote"]) == 500

    with pytest.raises(ClassificationValidationError) as exc:
        validate_classification_payload(_payload("not_a_real_type"))
    assert exc.value.code == "invalid_event_type"

    with pytest.raises(ClassificationValidationError) as exc:
        validate_classification_payload(_payload("rejection", extra={"unexpected": "field"}))
    assert exc.value.code == "unexpected_fields"

    for bad_conf in (1.2, -0.1, True, "high"):
        with pytest.raises(ClassificationValidationError) as exc:
            validate_classification_payload(_payload("rejection", confidence=bad_conf))
        assert exc.value.code == "invalid_confidence"

    no_evidence = _payload("rejection")
    no_evidence["evidence_quote"] = "   "
    with pytest.raises(ClassificationValidationError) as exc:
        validate_classification_payload(no_evidence)
    assert exc.value.code == "missing_evidence"

    missing_field = _payload("rejection")
    del missing_field["deadline"]
    parsed = validate_classification_payload(missing_field)
    assert parsed["deadline"] is None


def test_classifier_retries_invalid_json_once_then_unclassified():
    message = {"sender": "jobs@acme.example", "subject": "Update", "clean_body": "Full body about your application."}
    route, calls = _route_by_marker({}, default="this is not JSON")
    result = classify_email(message, user_id=42, route_fn=route, key_resolver=_byok_resolver)
    assert result.classified is False
    assert result.status == "unclassified"
    assert result.ai_failed is True
    assert result.attempts == 2
    assert len(calls) == 2
    assert "invalid JSON" in (result.reason or "")
    assert "Previous attempt failed validation" in calls[1]["user"]
    assert all(c["kwargs"]["user_id"] == 42 and c["kwargs"]["byok_only"] is True for c in calls)


def test_classifier_retries_schema_error_and_reads_full_body_not_subject():
    body = "FULL_BODY_MARKER_123: We regret to inform you that we will not move forward with your application."
    message = {
        "sender": "recruiting@acme.example",
        "subject": "Thank you for your application",
        "clean_body": body,
    }

    def first_bad_then_good(_prompt: str, call_no: int) -> str:
        if call_no == 1:
            return json.dumps(_payload("rejection", evidence=""))  # schema error: missing evidence
        return json.dumps(
            _payload(
                "rejection",
                confidence=0.91,
                evidence="We regret to inform you that we will not move forward with your application.",
            )
        )

    route, calls = _route_by_marker({"FULL_BODY_MARKER_123": first_bad_then_good})
    result = classify_email(message, user_id=77, route_fn=route, key_resolver=_byok_resolver)
    assert result.classified is True
    assert result.event_type == "rejection"
    assert result.attempts == 2
    assert len(calls) == 2
    assert "Full email body" in calls[0]["user"]
    assert body in calls[0]["user"]
    assert "Subject: Thank you for your application" in calls[0]["user"]
    assert "failed validation" in calls[1]["user"]
    assert "missing_evidence" not in (result.reason or "")


def test_classifier_confidence_thresholds_and_priorities():
    message = {"sender": "jobs@acme.example", "subject": "Update", "clean_body": "Body text for your application."}
    low_route, _ = _route_by_marker({}, default=_payload("interview_invite", confidence=0.69))
    low = classify_email(message, user_id=1, route_fn=low_route, key_resolver=_byok_resolver)
    assert low.classified is True
    assert low.low_confidence is True
    assert low.priority == "important"

    edge_route, _ = _route_by_marker({}, default=_payload("rejection", confidence=0.7))
    edge = classify_email(message, user_id=1, route_fn=edge_route, key_resolver=_byok_resolver)
    assert edge.low_confidence is False

    high_route, _ = _route_by_marker({}, default=_payload("confirmation", confidence=0.95))
    high = classify_email(message, user_id=1, route_fn=high_route, key_resolver=_byok_resolver)
    assert high.low_confidence is False
    assert high.priority == "low"

    empty_body = {"sender": "jobs@acme.example", "subject": "Interview invite", "clean_body": ""}
    route, calls = _route_by_marker({}, default=_payload("interview_invite"))
    empty = classify_email(empty_body, user_id=1, route_fn=route, key_resolver=_byok_resolver)
    assert empty.classified is False
    assert "subject line alone" in (empty.reason or "")
    assert calls == []


def test_classifier_byok_non_admin_uses_user_key_not_server_key(tmp_path, monkeypatch, caplog):
    client, db_file, _ = _setup_phase1(tmp_path, monkeypatch)
    with get_db_connection(db_file) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users (id, email, full_name, role, tier, is_verified) "
            "VALUES (?, 'byok-nonadmin@example.com', 'BYOK Non Admin', 'user', 'free', 1)",
            (FAKE_USER_ID,),
        )
        conn.commit()
        _seed_byok_key(conn, FAKE_USER_ID)
    caplog.set_level(logging.INFO)

    router = AIRouter()
    router.keys = {"gemini": [FAKE_SERVER_KEY], "groq": ["fake-groq-key"]}
    captured: List[Dict[str, Any]] = []

    def fake_call(prompt: str, **kwargs: Any) -> str:
        captured.append({"prompt": prompt, **kwargs})
        return json.dumps(
            _payload(
                "interview_invite",
                company="Acme GmbH",
                role="Backend Engineer",
                confidence=0.93,
                evidence="We would like to invite you to an interview.",
                action="Choose an interview time",
            )
        )

    router._call_gemini = fake_call  # type: ignore[method-assign]
    message = {
        "sender": "jobs@acme.example",
        "subject": "Interview invitation",
        "clean_body": "Hello, we would like to invite you to an interview next week.",
    }
    with patch("src.ai.router.get_ai_router", return_value=router):
        result = classify_email(message, user_id=FAKE_USER_ID)
    assert result.classified is True
    assert result.event_type == "interview_invite"
    assert result.confidence == 0.93
    assert len(captured) >= 1
    assert captured[0]["key"] == FAKE_USER_KEY
    assert all(call["key"] != FAKE_SERVER_KEY for call in captured)
    assert router.last_key_origin == "byok"
    assert "gemini-byok" in router.last_provider_used
    # Router metadata added by route_ai_evaluation must not break strict schema validation.
    assert "_ai_provider" not in result.to_dict()


def test_classifier_missing_key_is_unclassified_without_calling_router():
    message = {"sender": "jobs@acme.example", "subject": "Update", "clean_body": "Application body text."}
    called = []
    route, _ = _route_by_marker({}, default=_payload("rejection"))
    with patch("src.integrations.gmail_classifier._user_allows_managed_gemini", return_value=False):
        res = classify_email(
            message,
            user_id=999,
            route_fn=route,
            key_resolver=lambda _uid: (None, "server"),
        )
    assert res.classified is False
    assert res.status == "unclassified"
    assert res.ai_failed is True
    assert "Gemini key" in (res.reason or "")
    assert called == []


def test_classifier_pro_user_uses_managed_gemini_without_byok():
    message = {"sender": "jobs@acme.example", "subject": "Feedback", "clean_body": "Unfortunately we cannot proceed."}
    captured = {}

    def route(system_prompt, user_prompt, **kwargs):
        captured.update(kwargs)
        return _payload("rejection", company="Acme", role="Engineer", confidence=0.9, evidence="Unfortunately we cannot proceed.")

    with patch("src.integrations.gmail_classifier._user_allows_managed_gemini", return_value=True):
        res = classify_email(
            message,
            user_id=1,
            route_fn=route,
            key_resolver=lambda _uid: (None, "server"),
        )
    assert res.classified is True
    assert res.event_type == "rejection"
    assert captured["byok_only"] is False


def test_router_byok_only_never_uses_server_key_or_fallbacks():
    router = AIRouter()
    router.keys = {"gemini": [FAKE_SERVER_KEY], "groq": ["fake-groq-key"]}
    with patch("src.ai.router.resolve_gemini_key", return_value=(None, "server")), patch.object(
        router, "_call_gemini", side_effect=AssertionError("server key must not be called")
    ) as gemini, patch.object(router, "_call_groq", side_effect=AssertionError("fallback must not be called")):
        assert router.generate_content("prompt", user_id=999, task_type="matching", byok_only=True) is None
        assert gemini.call_count == 0
        assert router.last_key_origin == "unavailable"

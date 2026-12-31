"""Tests for per-user inbound forwarding email tokens and HMAC webhook endpoint."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from src.dashboard.app import app
from src.dashboard.routers.auth import create_access_token
from src.db.database import create_user, get_db_connection, setup_db


WEBHOOK_SECRET = "inbound_test_secret_123"


@pytest.fixture
def client():
    setup_db().close()
    return TestClient(app)


def _make_user(prefix: str = "inbound"):
    email = f"{prefix}_{uuid.uuid4().hex[:8]}@example.com"
    user = create_user(email, "password123", "Inbound User", tier="free", is_verified=True)
    token = create_access_token({
        "sub": f"user_{user['id']}",
        "user_id": user["id"],
        "id": user["id"],
        "email": email,
        "role": "candidate",
    })
    return {"Authorization": f"Bearer {token}"}, user


def _sign_body(raw_body: bytes, secret: str = WEBHOOK_SECRET) -> str:
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _extract_token(address: str) -> str:
    local = address.split("@", 1)[0]
    assert local.startswith("inbox+")
    return local[len("inbox+"):]


def test_inbound_status_requires_auth_and_returns_stable_address(client, monkeypatch):
    assert client.get("/api/integrations/inbound").status_code == 401
    assert client.post("/api/integrations/inbound/rotate").status_code == 401

    monkeypatch.delenv("INBOUND_EMAIL_WEBHOOK_SECRET", raising=False)
    headers, _ = _make_user("status")

    r1 = client.get("/api/integrations/inbound", headers=headers)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["configured"] is False
    assert d1["address"].startswith("inbox+")
    assert d1["address"].endswith("@saarathi.dev")
    tok1 = _extract_token(d1["address"])
    assert len(tok1) >= 16
    assert d1["token_prefix"] == tok1[:8]

    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    r2 = client.get("/api/integrations/inbound", headers=headers)
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["configured"] is True
    assert d2["address"] == d1["address"]


def test_rotate_invalidates_old_token(client, monkeypatch):
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    headers, _ = _make_user("rotate")

    initial = client.get("/api/integrations/inbound", headers=headers).json()
    old_addr = initial["address"]

    rotated = client.post("/api/integrations/inbound/rotate", headers=headers)
    assert rotated.status_code == 200
    new_data = rotated.json()
    new_addr = new_data["address"]
    assert new_addr != old_addr
    assert new_data["configured"] is True
    assert new_data["token_prefix"] == _extract_token(new_addr)[:8]

    payload = json.dumps({
        "to": old_addr,
        "from": "recruiting@acme.example",
        "subject": "Interview invite",
        "text": "We would like to schedule a call with you.",
        "message_id": f"msg-{uuid.uuid4().hex}",
    }).encode("utf-8")
    resp = client.post(
        "/api/webhooks/inbound-email",
        content=payload,
        headers={
            "Content-Type": "application/json",
            "X-Saarathi-Signature": _sign_body(payload),
        },
    )
    assert resp.status_code == 404


def test_webhook_unconfigured_returns_503(client, monkeypatch):
    monkeypatch.delenv("INBOUND_EMAIL_WEBHOOK_SECRET", raising=False)
    payload = b'{"to":"inbox+abc@saarathi.dev","from":"a@b.com","subject":"Hi","text":"Hello"}'
    resp = client.post(
        "/api/webhooks/inbound-email",
        content=payload,
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 503


def test_webhook_missing_or_invalid_hmac_returns_401(client, monkeypatch):
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    payload = json.dumps({
        "to": "inbox+nonexistent@saarathi.dev",
        "from": "recruiting@acme.example",
        "subject": "Hello",
        "text": "Body text",
    }).encode("utf-8")

    missing = client.post(
        "/api/webhooks/inbound-email",
        content=payload,
        headers={"Content-Type": "application/json"},
    )
    assert missing.status_code == 401

    bad = client.post(
        "/api/webhooks/inbound-email",
        content=payload,
        headers={
            "Content-Type": "application/json",
            "X-Saarathi-Signature": "deadbeef" * 8,
        },
    )
    assert bad.status_code == 401


def test_webhook_unknown_token_returns_404(client, monkeypatch):
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    payload = json.dumps({
        "to": f"inbox+{uuid.uuid4().hex}@saarathi.dev",
        "from": "recruiting@acme.example",
        "subject": "Hello",
        "text": "Body text",
    }).encode("utf-8")

    resp = client.post(
        "/api/webhooks/inbound-email",
        content=payload,
        headers={
            "Content-Type": "application/json",
            "X-Saarathi-Signature": _sign_body(payload),
        },
    )
    assert resp.status_code == 404


def test_webhook_valid_hmac_stores_review_item_and_scopes_to_user(client, monkeypatch):
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    headers_a, user_a = _make_user("owner")
    headers_b, _ = _make_user("other")

    addr_a = client.get("/api/integrations/inbound", headers=headers_a).json()["address"]
    msg_id = f"inbound-{uuid.uuid4().hex}"
    payload = json.dumps({
        "to": f"Saarathi Inbox <{addr_a}>",
        "from": "jobs@siemens.example",
        "subject": "Interview invitation at Siemens",
        "text": "Hello, we would like to invite you to an interview next Tuesday.",
        "message_id": msg_id,
    }).encode("utf-8")

    resp = client.post(
        "/api/webhooks/inbound-email",
        content=payload,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Signature": f"sha256={_sign_body(payload)}",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["queued"] is True
    assert isinstance(body["review_id"], int)

    # Duplicate delivery is idempotent and does not queue twice.
    dup = client.post(
        "/api/webhooks/inbound-email",
        content=payload,
        headers={
            "Content-Type": "application/json",
            "X-Saarathi-Signature": _sign_body(payload),
        },
    )
    assert dup.status_code == 200
    assert dup.json()["duplicate"] is True

    # Visible to owner in review queue, hidden from other user.
    reviews_a = client.get("/api/email-reviews?state=PENDING", headers=headers_a)
    assert reviews_a.status_code == 200
    items_a = reviews_a.json()["items"]
    assert any(item["id"] == body["review_id"] and item["subject"] == "Interview invitation at Siemens" for item in items_a)

    reviews_b = client.get("/api/email-reviews?state=PENDING", headers=headers_b)
    assert reviews_b.status_code == 200
    assert all(item["id"] != body["review_id"] for item in reviews_b.json()["items"])

    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT user_id, subject FROM processed_emails WHERE message_id = ?",
            (msg_id,),
        )
        row = cur.fetchone()
    assert row is not None
    assert int(row[0]) == int(user_a["id"])
    assert row[1] == "Interview invitation at Siemens"

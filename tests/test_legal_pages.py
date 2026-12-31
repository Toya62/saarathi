"""Tests for public warm-ledger legal pages (/privacy and /terms)."""

from fastapi.testclient import TestClient

from src.dashboard.app import create_app


def test_privacy_page_is_public_and_warm_ledger(monkeypatch):
    monkeypatch.setenv("SUPPORT_EMAIL", "privacy-test@example.org")
    app = create_app()
    client = TestClient(app)

    res = client.get("/privacy")
    assert res.status_code == 200
    assert "text/html" in res.headers.get("content-type", "")
    body = res.text
    assert "Saarathi" in body
    assert "#F5F1E8" in body
    assert "#FFFCF5" in body
    assert "#1D1A15" in body
    assert "#9A3D29" in body
    assert "privacy-test@example.org" in body
    assert "GDPR" in body or "DSGVO" in body
    assert "tenant" in body.lower()
    assert "\u2014" not in body


def test_terms_page_is_public_and_warm_ledger(monkeypatch):
    monkeypatch.setenv("SUPPORT_EMAIL", "support-test@example.org")
    app = create_app()
    client = TestClient(app)

    res = client.get("/terms")
    assert res.status_code == 200
    assert "text/html" in res.headers.get("content-type", "")
    body = res.text
    assert "Saarathi" in body
    assert "#F5F1E8" in body
    assert "#FFFCF5" in body
    assert "#1D1A15" in body
    assert "#9A3D29" in body
    assert "support-test@example.org" in body
    assert "\u2014" not in body


def test_legal_pages_escape_support_email(monkeypatch):
    monkeypatch.setenv("SUPPORT_EMAIL", '<script>alert(1)</script>@example.org')
    app = create_app()
    client = TestClient(app)

    for path in ("/privacy", "/terms"):
        res = client.get(path)
        assert res.status_code == 200
        assert "<script>" not in res.text

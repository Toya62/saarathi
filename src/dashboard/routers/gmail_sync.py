"""Gmail OAuth2 (gmail.readonly) + Pub/Sub push + sync endpoints.

The dashboard never receives a refresh/access token. Tokens are encrypted at
rest, bound to the authenticated user, and never logged. The OAuth state is
bound to a short-lived HttpOnly cookie nonce to stop login-CSRF token binding.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import urllib.parse
from datetime import timedelta
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse

from src.core.security import create_access_token, decode_access_token
from src.dashboard.routers.auth import require_authenticated_user
from src.db.database import get_db_connection
from src.integrations.gmail_client import (
    GMAIL_SCOPE,
    GmailApiError,
    GmailClient,
    raw_get_json,
    raw_post_form,
    raw_post_json,
)
from src.integrations.gmail_service import (
    GmailNotConnected,
    GmailReconnectRequired,
    GmailSyncError,
    build_gmail_status,
    disconnect_gmail,
    handle_gmail_pubsub_push,
    store_gmail_connection,
    sync_user_gmail,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/integrations/gmail", tags=["gmail-sync"])

GMAIL_OAUTH_COOKIE = "saarathi_gmail_oauth_nonce"

_KNOWN_OAUTH_ERRORS = {
    "invalid_client",
    "invalid_grant",
    "redirect_uri_mismatch",
    "access_denied",
    "unauthorized_client",
    "invalid_scope",
    "invalid_request",
    "invalid_state",
    "missing_code",
    "missing_refresh_token",
    "not_configured",
    "token_exchange_failed",
    "profile_failed",
    "connection_failed",
}


def _oauth_config(request: Optional[Request] = None) -> tuple[str, str, str]:
    """Return Gmail OAuth client id, secret, and callback URL from env config."""
    client_id = (
        os.environ.get("GOOGLE_GMAIL_CLIENT_ID", "").strip()
        or os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    )
    client_secret = (
        os.environ.get("GOOGLE_GMAIL_CLIENT_SECRET", "").strip()
        or os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    )
    redirect_uri = os.environ.get("GOOGLE_GMAIL_REDIRECT_URI", "").strip()
    if not redirect_uri:
        if request is not None:
            proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
            host = (
                request.headers.get("x-forwarded-host")
                or request.headers.get("host")
                or request.url.netloc
            ).split(",")[0].strip()
            redirect_uri = f"{proto}://{host}/api/integrations/gmail/callback"
        else:
            redirect_uri = "http://localhost:8000/api/integrations/gmail/callback"
    return client_id, client_secret, redirect_uri


def _request_is_https(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").split(",")[0].strip().lower()
    return proto == "https"


def _http_post_form(url: str, data: Dict[str, str]) -> Dict[str, Any]:
    """Raw form POST helper. Kept at module level so tests can mock it."""
    return raw_post_form(url, data)


def _http_get_json(url: str, access_token: str) -> Dict[str, Any]:
    """Raw Gmail GET helper. Kept at module level so tests can mock it."""
    return raw_get_json(url, access_token)


def _http_post_json(
    url: str,
    payload: Dict[str, Any],
    access_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Raw Gmail POST helper (used for users.watch)."""
    return raw_post_json(url, payload, access_token)


def _gmail_client() -> GmailClient:
    return GmailClient(post_form=_http_post_form, get_json=_http_get_json, post_json=_http_post_json)


def _frontend_base() -> str:
    """Use configured dashboard base, never a hardcoded domain."""
    return os.environ.get("APP_BASE_URL", "").strip().rstrip("/")


def _gmail_redirect(*, gmail: Optional[str] = None, error: Optional[str] = None) -> RedirectResponse:
    params = {"view": "applications"}
    if gmail:
        params["gmail"] = gmail
    if error:
        params["gmail_error"] = error
    query = urllib.parse.urlencode(params)
    base = _frontend_base()
    # Existing deployments/tests with no APP_BASE_URL use a relative redirect.
    url = f"{base}/?{query}" if base else f"/?{query}"
    return RedirectResponse(url=url)


def _safe_oauth_error(code: Optional[str], default: str = "token_exchange_failed") -> str:
    value = str(code or "").strip().lower()
    if value in _KNOWN_OAUTH_ERRORS:
        return value
    return default


def _extract_oauth_error_code(err_body: str) -> str:
    """Backward-compatible safe error code parser (no raw bodies returned)."""
    try:
        parsed = json.loads(err_body or "{}")
        code = str(parsed.get("error") or "").strip().lower()
        if code in _KNOWN_OAUTH_ERRORS:
            return code
    except Exception:
        pass
    return "token_exchange_failed"


@router.get("/status")
def gmail_status(request: Request, current_user: dict = Depends(require_authenticated_user)):
    """Return current user's Gmail connection, sync health, watch, and queue state."""
    user_id = int(current_user["id"])
    client_id, client_secret, redirect_uri = _oauth_config(request)
    with get_db_connection() as conn:
        resp = build_gmail_status(conn, user_id)
    resp["oauth_configured"] = bool(client_id and client_secret)
    if current_user.get("role") == "admin" or user_id == 1:
        resp["redirect_uri"] = redirect_uri
        resp["client_id_prefix"] = client_id[:12] if client_id else None
    return resp


@router.get("/connect")
def gmail_connect(
    request: Request,
    response: Response,
    current_user: dict = Depends(require_authenticated_user),
):
    """Return a Google OAuth2 authorization URL for gmail.readonly only."""
    client_id, client_secret, redirect_uri = _oauth_config(request)
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Gmail OAuth is not configured (missing GOOGLE_GMAIL_CLIENT_ID / GOOGLE_GMAIL_CLIENT_SECRET).",
        )

    nonce = secrets.token_urlsafe(32)
    state = create_access_token(
        {"sub": str(current_user["id"]), "purpose": "gmail_oauth", "nonce": nonce},
        expires_delta=timedelta(minutes=10),
    )
    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GMAIL_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    response.set_cookie(
        key=GMAIL_OAUTH_COOKIE,
        value=nonce,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=_request_is_https(request),
        path="/api/integrations/gmail",
    )
    return {"auth_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}"}


@router.get("/callback")
def gmail_callback(
    request: Request,
    code: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
):
    """Handle Google OAuth callback, encrypt refresh token, store historyId."""
    if error:
        logger.warning("Gmail OAuth callback returned error code=%s", _safe_oauth_error(error, "access_denied"))
        return _gmail_redirect(error=_safe_oauth_error(error, "access_denied"))
    if not code or not state:
        return _gmail_redirect(error="missing_code")

    payload = decode_access_token(state)
    cookie_nonce = request.cookies.get(GMAIL_OAUTH_COOKIE) or ""
    state_nonce = str((payload or {}).get("nonce") or "")
    if (
        not payload
        or payload.get("purpose") != "gmail_oauth"
        or not payload.get("sub")
        or not cookie_nonce
        or not state_nonce
        or not hmac.compare_digest(cookie_nonce, state_nonce)
    ):
        logger.warning("Gmail OAuth callback rejected: invalid or unbound state")
        return _gmail_redirect(error="invalid_state")
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        return _gmail_redirect(error="invalid_state")

    client_id, client_secret, redirect_uri = _oauth_config(request)
    if not client_id or not client_secret:
        return _gmail_redirect(error="not_configured")

    client = _gmail_client()
    try:
        token_data = client.exchange_code(client_id, client_secret, redirect_uri, code)
    except GmailApiError as exc:
        err_code = _safe_oauth_error(exc.error_code)
        logger.error(
            "Gmail OAuth token exchange failed: user_id=%s http_status=%s code=%s",
            user_id,
            exc.status_code,
            err_code,
        )
        response = _gmail_redirect(error=err_code)
        response.delete_cookie(GMAIL_OAUTH_COOKIE, path="/api/integrations/gmail")
        return response

    refresh_token = str(token_data.get("refresh_token") or "").strip()
    access_token = str(token_data.get("access_token") or "").strip()
    if not refresh_token or not access_token:
        response = _gmail_redirect(error="missing_refresh_token")
        response.delete_cookie(GMAIL_OAUTH_COOKIE, path="/api/integrations/gmail")
        return response

    try:
        profile = client.get_profile(access_token)
    except GmailApiError as exc:
        logger.error(
            "Gmail profile read failed: user_id=%s http_status=%s code=%s",
            user_id,
            exc.status_code,
            exc.error_code,
        )
        response = _gmail_redirect(error="profile_failed")
        response.delete_cookie(GMAIL_OAUTH_COOKIE, path="/api/integrations/gmail")
        return response

    email_address = str(profile.get("emailAddress") or "").strip().lower()
    history_id = str(profile.get("historyId") or "").strip() or None
    if not email_address:
        response = _gmail_redirect(error="profile_failed")
        response.delete_cookie(GMAIL_OAUTH_COOKIE, path="/api/integrations/gmail")
        return response

    try:
        with get_db_connection() as conn:
            store_gmail_connection(
                conn,
                user_id=user_id,
                email_address=email_address,
                refresh_token=refresh_token,
                history_id=history_id,
                client=client,
                access_token=access_token,
            )
    except Exception as exc:
        logger.error("Gmail connection save failed: user_id=%s error=%s", user_id, type(exc).__name__)
        response = _gmail_redirect(error="connection_failed")
        response.delete_cookie(GMAIL_OAUTH_COOKIE, path="/api/integrations/gmail")
        return response

    response = _gmail_redirect(gmail="connected")
    response.delete_cookie(GMAIL_OAUTH_COOKIE, path="/api/integrations/gmail")
    return response


@router.delete("")
def gmail_disconnect(current_user: dict = Depends(require_authenticated_user)):
    """Revoke Gmail access at Google and delete our token + sync state."""
    user_id = int(current_user["id"])
    with get_db_connection() as conn:
        result = disconnect_gmail(conn, user_id, client=_gmail_client())
    return result


@router.post("/sync")
def gmail_sync_now(
    days: int = Query(7, ge=1, le=30),
    current_user: dict = Depends(require_authenticated_user),
):
    """Run an incremental sync now through the same code path as push/polling."""
    # ``days`` is accepted for old clients; sync is incremental via historyId.
    _ = days
    user_id = int(current_user["id"])
    client_id, client_secret, _ = _oauth_config()
    try:
        with get_db_connection() as conn:
            summary = sync_user_gmail(
                conn,
                user_id,
                trigger="manual",
                client=_gmail_client(),
                oauth_config=(client_id, client_secret),
            )
    except GmailNotConnected as exc:
        raise HTTPException(status_code=404, detail=exc.message) from None
    except GmailReconnectRequired as exc:
        raise HTTPException(status_code=401, detail=exc.message) from None
    except GmailSyncError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=exc.message) from None
    return summary


@router.post("/pubsub")
async def gmail_pubsub_push(request: Request):
    """Google Pub/Sub push endpoint. Optional shared-secret query token check."""
    secret = os.environ.get("GMAIL_PUBSUB_WEBHOOK_SECRET", "").strip()
    if secret:
        supplied = request.query_params.get("token", "")
        if not supplied or not hmac.compare_digest(supplied, secret):
            logger.warning("Gmail Pub/Sub push rejected: invalid shared secret")
            raise HTTPException(status_code=401, detail="Invalid Pub/Sub token.")

    try:
        body = await request.json()
    except Exception:
        logger.warning("Gmail Pub/Sub push rejected: invalid JSON body")
        raise HTTPException(status_code=400, detail="Invalid Pub/Sub payload.") from None

    client_id, client_secret, _ = _oauth_config()
    try:
        with get_db_connection() as conn:
            summary = handle_gmail_pubsub_push(
                conn,
                body,
                client=_gmail_client(),
                oauth_config=(client_id, client_secret),
            )
    except ValueError as exc:
        logger.warning("Gmail Pub/Sub push rejected: %s", str(exc))
        raise HTTPException(status_code=400, detail="Invalid Pub/Sub payload.") from None
    except GmailReconnectRequired as exc:
        # Store the visible needs-reconnect state; acknowledge so Pub/Sub does
        # not retry forever for a mailbox only the user can reconnect.
        return JSONResponse(status_code=200, content={"ok": False, "needs_reconnect": True, "error": exc.message})
    except GmailSyncError as exc:
        logger.error("Gmail Pub/Sub sync failed: code=%s", exc.error_code)
        raise HTTPException(status_code=503, detail=exc.message) from None

    if summary.get("unknown_mailbox"):
        return JSONResponse(status_code=200, content=summary)
    if summary.get("ok") is False:
        # Transient fetch failure: return 503 so Pub/Sub retries; polling is
        # the correctness floor and the watermark did not advance.
        return JSONResponse(status_code=503, content=summary)
    return summary

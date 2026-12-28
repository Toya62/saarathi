"""Gmail REST API client used by Phase 1 Gmail sync.

Only the ``gmail.readonly`` scope is requested. The client never logs tokens,
authorization codes, raw response bodies, or message bodies.
"""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

import certifi

from src.core.logger import get_logger

logger = get_logger(__name__)

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

DEFAULT_TIMEOUT_SECONDS = 20


class GmailApiError(Exception):
    """Sanitized Gmail/OAuth error.

    ``error_code`` is a short machine-readable code. The message never carries
    access tokens, refresh tokens, raw request bodies, or raw Google responses.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        error_code: str = "gmail_api_error",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = int(status_code or 0)
        self.error_code = error_code
        self.retryable = retryable


def _ssl_context() -> ssl.SSLContext:
    try:
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _parse_error_code(body: bytes | str | None) -> str:
    text = ""
    if isinstance(body, bytes):
        text = body.decode("utf-8", errors="replace")
    elif isinstance(body, str):
        text = body
    if not text.strip():
        return ""
    try:
        parsed = json.loads(text)
    except Exception:
        return ""
    if not isinstance(parsed, dict):
        return ""
    err = parsed.get("error")
    if isinstance(err, str):
        return err.strip().lower()[:80]
    if isinstance(err, dict):
        for key in ("status", "message", "code"):
            val = err.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()[:80]
    return ""


def _from_http_error(exc: urllib.error.HTTPError) -> GmailApiError:
    status = int(getattr(exc, "code", 0) or 0)
    body = b""
    try:
        if hasattr(exc, "read"):
            body = exc.read() or b""
    except Exception:
        body = b""
    raw_code = _parse_error_code(body)
    if raw_code == "invalid_grant":
        code = "invalid_grant"
    elif raw_code in ("invalid_client", "unauthorized_client"):
        code = "invalid_client"
    elif raw_code == "invalid_token":
        code = "invalid_token"
    elif raw_code == "invalid_scope":
        code = "invalid_scope"
    elif status == 404:
        code = "not_found"
    elif status == 429:
        code = "rate_limited"
    elif status in (401, 403):
        code = "unauthorized"
    elif status >= 500:
        code = "server_error"
    else:
        code = raw_code or "http_error"
    retryable = status == 429 or status >= 500 or status == 0
    return GmailApiError(
        f"Google API request failed (HTTP {status}, {code}).",
        status_code=status,
        error_code=code,
        retryable=retryable,
    )


def _wrap_call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except GmailApiError:
        raise
    except urllib.error.HTTPError as exc:
        raise _from_http_error(exc) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        logger.warning("Google API network error: %s", type(exc).__name__)
        raise GmailApiError(
            "Could not reach Google. Check the server network connection and try again.",
            error_code="network_error",
            retryable=True,
        ) from None
    except (ValueError, json.JSONDecodeError):
        raise GmailApiError(
            "Google returned a response Saarathi could not read.",
            error_code="invalid_response",
        ) from None


# --------------------------------------------------------------------------- #
# Raw HTTP helpers (also passed in by the router so tests can patch them)
# --------------------------------------------------------------------------- #
def raw_post_form(url: str, data: Dict[str, str], timeout: int = DEFAULT_TIMEOUT_SECONDS) -> Dict[str, Any]:
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    if not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object from Google")
    return parsed


def raw_get_json(url: str, access_token: str, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> Dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(raw) if raw.strip() else {}
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object from Gmail")
    return parsed


def raw_post_json(
    url: str,
    payload: Dict[str, Any],
    access_token: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    if not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object from Google")
    return parsed


def _max_history_id(current: Optional[str], candidate: Any) -> Optional[str]:
    if candidate is None:
        return current
    cand = str(candidate).strip()
    if not cand:
        return current
    if current is None:
        return cand
    try:
        return cand if int(cand) >= int(current) else current
    except (TypeError, ValueError):
        return cand if cand > current else current


class GmailClient:
    """Thin, mockable wrapper around the Gmail and Google OAuth endpoints."""

    def __init__(
        self,
        *,
        post_form: Optional[Callable[..., Dict[str, Any]]] = None,
        get_json: Optional[Callable[..., Dict[str, Any]]] = None,
        post_json: Optional[Callable[..., Dict[str, Any]]] = None,
        timeout: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._post_form = post_form or raw_post_form
        self._get_json = get_json or raw_get_json
        self._post_json = post_json or raw_post_json
        self._timeout = timeout

    # OAuth -----------------------------------------------------------------
    def exchange_code(self, client_id: str, client_secret: str, redirect_uri: str, code: str) -> Dict[str, Any]:
        data = _wrap_call(
            self._post_form,
            GOOGLE_TOKEN_URL,
            {
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        return data if isinstance(data, dict) else {}

    def refresh_access_token(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
    ) -> Dict[str, Any]:
        data = _wrap_call(
            self._post_form,
            GOOGLE_TOKEN_URL,
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        return data if isinstance(data, dict) else {}

    def revoke_token(self, refresh_token: str) -> None:
        _wrap_call(self._post_form, GOOGLE_REVOKE_URL, {"token": refresh_token})

    # Gmail API -------------------------------------------------------------
    def get_profile(self, access_token: str) -> Dict[str, Any]:
        data = _wrap_call(self._get_json, f"{GMAIL_API_BASE}/profile", access_token)
        return data if isinstance(data, dict) else {}

    def start_watch(
        self,
        access_token: str,
        topic_name: str,
        label_ids: Tuple[str, ...] = ("INBOX",),
    ) -> Dict[str, Any]:
        data = _wrap_call(
            self._post_json,
            f"{GMAIL_API_BASE}/watch",
            {"topicName": topic_name, "labelIds": list(label_ids)},
            access_token,
        )
        return data if isinstance(data, dict) else {}

    def list_history_page(
        self,
        access_token: str,
        start_history_id: str,
        page_token: Optional[str] = None,
        max_results: int = 100,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "startHistoryId": str(start_history_id),
            "historyTypes": "messageAdded",
            "labelId": "INBOX",
            "maxResults": max(1, min(int(max_results), 500)),
        }
        if page_token:
            params["pageToken"] = page_token
        url = f"{GMAIL_API_BASE}/history?{urllib.parse.urlencode(params)}"
        try:
            data = _wrap_call(self._get_json, url, access_token)
        except GmailApiError as exc:
            if exc.status_code == 404 or exc.error_code == "not_found":
                raise GmailApiError(
                    "Gmail history is older than the available history window.",
                    status_code=404,
                    error_code="history_expired",
                ) from None
            raise
        return data if isinstance(data, dict) else {}

    def list_history(
        self,
        access_token: str,
        start_history_id: str,
        max_pages: int = 20,
    ) -> Tuple[List[Dict[str, str]], Optional[str]]:
        """Return unique message refs added since ``start_history_id`` and the
        highest history id seen. Raises ``history_expired`` on a 404."""
        refs: List[Dict[str, str]] = []
        seen: set[str] = set()
        latest: Optional[str] = start_history_id
        page_token: Optional[str] = None
        pages = 0
        while True:
            pages += 1
            if pages > max_pages:
                break
            data = self.list_history_page(access_token, start_history_id, page_token)
            latest = _max_history_id(latest, data.get("historyId"))
            for entry in data.get("history") or []:
                if not isinstance(entry, dict):
                    continue
                latest = _max_history_id(latest, entry.get("id"))
                for added in entry.get("messagesAdded") or []:
                    if not isinstance(added, dict):
                        continue
                    msg = added.get("message") or {}
                    if not isinstance(msg, dict):
                        continue
                    mid = str(msg.get("id") or "").strip()
                    if not mid or mid in seen:
                        continue
                    seen.add(mid)
                    refs.append({"id": mid, "threadId": str(msg.get("threadId") or "")})
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return refs, latest

    def list_messages_page(
        self,
        access_token: str,
        query: str,
        page_token: Optional[str] = None,
        max_results: int = 100,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"q": query, "maxResults": max(1, min(int(max_results), 500))}
        if page_token:
            params["pageToken"] = page_token
        url = f"{GMAIL_API_BASE}/messages?{urllib.parse.urlencode(params)}"
        data = _wrap_call(self._get_json, url, access_token)
        return data if isinstance(data, dict) else {}

    def list_messages(
        self,
        access_token: str,
        query: str = "newer_than:14d",
        max_pages: int = 20,
    ) -> List[Dict[str, str]]:
        refs: List[Dict[str, str]] = []
        seen: set[str] = set()
        page_token: Optional[str] = None
        pages = 0
        while True:
            pages += 1
            if pages > max_pages:
                break
            data = self.list_messages_page(access_token, query, page_token)
            for item in data.get("messages") or []:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("id") or "").strip()
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                refs.append({"id": mid, "threadId": str(item.get("threadId") or "")})
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return refs

    def get_message(self, access_token: str, message_id: str) -> Dict[str, Any]:
        safe_id = urllib.parse.quote(str(message_id), safe="")
        url = f"{GMAIL_API_BASE}/messages/{safe_id}?format=full"
        data = _wrap_call(self._get_json, url, access_token)
        return data if isinstance(data, dict) else {}

    def send_test_request(self) -> None:  # pragma: no cover - reserved for diagnostics
        raise NotImplementedError


def build_default_client() -> GmailClient:
    timeout = int(os.environ.get("GMAIL_HTTP_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))
    return GmailClient(timeout=timeout)

"""Phase 1 Gmail sync service: OAuth connection state, Gmail history sync,
prefilter → BYOK classification → review queue, watch renewal, and sync health.

All queries are tenant-scoped by ``user_id``. Full email bodies are cleaned in
memory only; Saarathi stores message/thread IDs, sender, subject, received time,
classification, an evidence quote (max 500 chars), application match, and queue
state. No full body is persisted.
"""

from __future__ import annotations

import base64
import difflib
import json
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from src.core.key_vault import decrypt_key, encrypt_key
from src.core.logger import get_logger
from src.core.notifier import send_telegram_alert
from src.integrations.gmail_classifier import (
    EVENT_LABELS,
    EVENT_STATUS,
    IMPORTANT_EVENTS,
    LEGACY_RAW_CATEGORY,
    LOW_PRIORITY_EVENTS,
    ClassificationResult,
    classify_email,
)
from src.integrations.gmail_client import (
    GMAIL_SCOPE,
    GmailApiError,
    GmailClient,
    build_default_client,
)
from src.integrations.gmail_prefilter import (
    clean_email_body,
    extract_domain,
    extract_email_address,
    log_prefilter_decision,
    prefilter_message,
)

logger = get_logger(__name__)

# In-process per-user lock prevents a push and a poll for the same user from
# running interleaved in one worker process. Database unique constraints are
# the final duplicate guard across processes.
_USER_LOCKS: Dict[int, threading.Lock] = {}
_USER_LOCKS_GUARD = threading.Lock()

STATE_COLUMNS = (
    "user_id",
    "email_address",
    "history_id",
    "watch_expiration",
    "watch_topic",
    "watch_error",
    "last_watch_attempt_at",
    "last_poll_at",
    "last_sync_at",
    "last_sync_status",
    "last_error",
    "last_error_code",
    "last_resync_at",
    "health_state",
    "health_reason",
    "created_at",
    "updated_at",
)

_MAX_RESYNC_DAYS = 14
_GENERIC_BOARD_DOMAINS = {
    "linkedin.com",
    "indeed.com",
    "stepstone.de",
    "xing.com",
    "glassdoor.com",
    "glassdoor.de",
    "google.com",
}
_GENERIC_MAIL_DOMAINS = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com"}


class GmailSyncError(Exception):
    """Sync failed and the user-visible health state was updated."""

    def __init__(self, message: str, *, status_code: int = 502, error_code: str = "sync_failed") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code


class GmailNotConnected(GmailSyncError):
    def __init__(self, message: str = "Gmail account is not connected") -> None:
        super().__init__(message, status_code=404, error_code="not_connected")


class GmailReconnectRequired(GmailSyncError):
    def __init__(self, message: str = "Gmail access was revoked or expired. Please reconnect Gmail.") -> None:
        super().__init__(message, status_code=401, error_code="invalid_grant")


def _utcnow(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _iso(dt: Optional[datetime] = None) -> str:
    return _utcnow(dt).isoformat()


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _get_user_lock(user_id: int) -> threading.Lock:
    with _USER_LOCKS_GUARD:
        lock = _USER_LOCKS.get(int(user_id))
        if lock is None:
            lock = threading.Lock()
            _USER_LOCKS[int(user_id)] = lock
        return lock


def get_oauth_client_credentials() -> Tuple[str, str]:
    """Return Gmail OAuth client credentials from existing env config only."""
    client_id = (
        os.environ.get("GOOGLE_GMAIL_CLIENT_ID", "").strip()
        or os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    )
    client_secret = (
        os.environ.get("GOOGLE_GMAIL_CLIENT_SECRET", "").strip()
        or os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    )
    return client_id, client_secret


def get_pubsub_topic() -> str:
    return os.environ.get("GMAIL_PUBSUB_TOPIC", "").strip()


def get_poll_interval_seconds() -> int:
    try:
        return max(60, int(os.environ.get("GMAIL_POLL_INTERVAL_SECONDS", "1800")))
    except ValueError:
        return 1800


def get_watch_renew_window_seconds() -> int:
    try:
        return max(300, int(os.environ.get("GMAIL_WATCH_RENEW_WINDOW_SECONDS", "86400")))
    except ValueError:
        return 86400


def _structured(event: str, **fields: Any) -> None:
    payload = {"event": event, **fields}
    logger.info(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))


def _structured_error(event: str, **fields: Any) -> None:
    payload = {"event": event, **fields}
    logger.error(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))


# --------------------------------------------------------------------------- #
# Database state helpers
# --------------------------------------------------------------------------- #
def _token_row(conn: Any, user_id: int) -> Optional[Tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT email_address, encrypted_refresh_token, scopes, last_synced_at
        FROM user_oauth_tokens
        WHERE user_id = ? AND provider = 'google_gmail'
        LIMIT 1
        """,
        (int(user_id),),
    )
    return cur.fetchone()


def _state_row(conn: Any, user_id: int) -> Optional[Dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        f"SELECT {', '.join(STATE_COLUMNS)} FROM gmail_sync_state WHERE user_id = ? LIMIT 1",
        (int(user_id),),
    )
    row = cur.fetchone()
    if not row:
        return None
    return {col: row[idx] for idx, col in enumerate(STATE_COLUMNS)}


def _write_state_fields(conn: Any, user_id: int, fields: Dict[str, Any], now_iso: str) -> None:
    """Insert or update the Gmail sync state row without dialect-specific upserts."""
    allowed = set(STATE_COLUMNS) - {"user_id", "created_at"}
    clean = {k: v for k, v in fields.items() if k in allowed}
    clean["updated_at"] = now_iso
    existing = _state_row(conn, user_id)
    cur = conn.cursor()
    if existing is None:
        cols = ["user_id", *clean.keys(), "created_at"]
        vals = [int(user_id), *clean.values(), now_iso]
        placeholders = ", ".join("?" for _ in cols)
        cur.execute(
            f"INSERT INTO gmail_sync_state ({', '.join(cols)}) VALUES ({placeholders})",
            tuple(vals),
        )
    else:
        assignments = ", ".join(f"{k} = ?" for k in clean.keys())
        vals = [*clean.values(), int(user_id)]
        cur.execute(f"UPDATE gmail_sync_state SET {assignments} WHERE user_id = ?", tuple(vals))


def _delete_connection_state(conn: Any, user_id: int) -> None:
    cur = conn.cursor()
    cur.execute("DELETE FROM user_oauth_tokens WHERE user_id = ? AND provider = 'google_gmail'", (int(user_id),))
    cur.execute("DELETE FROM gmail_sync_state WHERE user_id = ?", (int(user_id),))


def _history_to_iso(last_history_id: Optional[str]) -> Optional[str]:
    if not last_history_id:
        return None
    return str(last_history_id)


def _watch_expiration_iso(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        millis = int(text)
        return datetime.fromtimestamp(millis / 1000.0, tz=timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        parsed = _parse_iso(text)
        return parsed.isoformat() if parsed else None


# --------------------------------------------------------------------------- #
# Message parsing and application matching
# --------------------------------------------------------------------------- #
def _decode_b64url(data: str) -> str:
    raw = (data or "").strip()
    if not raw:
        return ""
    padded = raw + "=" * ((4 - len(raw) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _extract_body_from_payload(payload: Dict[str, Any]) -> str:
    plain = ""
    html_part = ""

    def _walk(node: Dict[str, Any]) -> None:
        nonlocal plain, html_part
        if not isinstance(node, dict):
            return
        filename = str(node.get("filename") or "")
        body = node.get("body") or {}
        mime = str(node.get("mimeType") or "").lower()
        disposition = ""
        for h in node.get("headers") or []:
            if isinstance(h, dict) and str(h.get("name") or "").lower() == "content-disposition":
                disposition = str(h.get("value") or "").lower()
        data = body.get("data") if isinstance(body, dict) else None
        if data and not filename and "attachment" not in disposition:
            text = _decode_b64url(str(data))
            if mime == "text/plain" and not plain:
                plain = text
            elif mime == "text/html" and not html_part:
                html_part = text
        for child in node.get("parts") or []:
            _walk(child)

    _walk(payload or {})
    if plain.strip():
        return clean_email_body(plain, is_html=False)
    if html_part.strip():
        return clean_email_body(html_part, is_html=True)
    return ""


def parse_gmail_message(raw: Dict[str, Any], fallback_id: str = "") -> Dict[str, Any]:
    """Convert a Gmail ``messages.get(format=full)`` response into sync input.

    The full cleaned body stays in memory for prefilter and classification and
    is never written to the database.
    """
    raw = raw or {}
    payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
    headers: Dict[str, str] = {}
    for item in (payload or {}).get("headers") or []:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip().lower()
            if name:
                headers[name] = str(item.get("value") or "").strip()
    gmail_message_id = str(raw.get("id") or fallback_id or "").strip()
    thread_id = str(raw.get("threadId") or "").strip()
    sender = headers.get("from", "")
    reply_to = headers.get("reply-to", "")
    subject = headers.get("subject", "")
    received_at = headers.get("date", "")
    if not received_at and raw.get("internalDate"):
        try:
            received_at = datetime.fromtimestamp(int(raw["internalDate"]) / 1000.0, tz=timezone.utc).isoformat()
        except (TypeError, ValueError, OSError):
            received_at = ""
    rfc_message_id = headers.get("message-id", "").strip()
    label_ids = [str(x) for x in (raw.get("labelIds") or [])]
    clean_body = _extract_body_from_payload(payload)
    return {
        "gmail_message_id": gmail_message_id,
        "gmail_thread_id": thread_id,
        "rfc_message_id": rfc_message_id,
        "sender": sender,
        "reply_to": reply_to,
        "subject": subject,
        "received_at": received_at,
        "label_ids": label_ids,
        "headers": {
            k: v
            for k, v in headers.items()
            if k in ("list-unsubscribe", "list-id", "precedence", "auto-submitted")
        },
        "clean_body": clean_body,
    }


def _normalize_company(value: Optional[str]) -> str:
    text = str(value or "").lower().strip()
    text = text.replace("&", " and ")
    text = re.sub(r"\b(gmbh|mbh|ag|kg|ug|se|inc|inc\.|ltd|llc|co\.|corp|corporation|plc|group|gruppe)\b", " ", text)
    text = re.sub(r"[^a-z0-9äöüß\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _normalize_role(value: Optional[str]) -> str:
    text = str(value or "").lower().strip()
    text = re.sub(r"\((m|w|d|x|f|m/w/d|w/m/d)\)", " ", text)
    text = re.sub(r"[^a-z0-9äöüß\s+#]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def load_user_applications(conn: Any, user_id: int) -> List[Dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT a.id, a.status, a.sent_to, j.company, j.title, j.url
        FROM applications a
        JOIN jobs j ON a.job_id = j.id
        WHERE a.user_id = ?
        ORDER BY a.id DESC
        """,
        (int(user_id),),
    )
    apps: List[Dict[str, Any]] = []
    for row in cur.fetchall():
        app_id, status, sent_to, company, title, url = row
        job_domain = extract_domain(url)
        if job_domain in _GENERIC_BOARD_DOMAINS:
            job_domain = ""
        apps.append(
            {
                "application_id": int(app_id),
                "status": str(status or ""),
                "sent_to": str(sent_to or "").strip().lower(),
                "company": str(company or "").strip(),
                "title": str(title or "").strip(),
                "job_domain": job_domain,
            }
        )
    return apps


def match_application(
    message: Dict[str, Any],
    classification: ClassificationResult,
    applications: Iterable[Dict[str, Any]],
) -> Tuple[Optional[int], str, float]:
    """Match company + role to the user's existing applications with confidence.

    Unmatched mail is allowed and stays in the queue with no selected app.
    The review UI lets the user change the matched application before confirming.
    """
    apps = list(applications)
    ext_company = _normalize_company(classification.company)
    ext_role = _normalize_role(classification.role)
    if not apps or not ext_company:
        return None, "UNMATCHED", 0.0

    sender_domains = {
        extract_domain(message.get("sender")),
        extract_domain(message.get("reply_to")),
    }
    sender_domains = {d for d in sender_domains if d and d not in _GENERIC_MAIL_DOMAINS}

    best: Optional[Tuple[float, int, str]] = None
    for app in apps:
        app_company = _normalize_company(app.get("company"))
        app_role = _normalize_role(app.get("title"))
        if not app_company:
            continue
        if ext_company == app_company:
            c_score = 1.0
        elif len(ext_company) >= 4 and len(app_company) >= 4 and (ext_company in app_company or app_company in ext_company):
            c_score = 0.86
        else:
            ratio = _ratio(ext_company, app_company)
            c_score = ratio * 0.9 if ratio >= 0.82 else 0.0
        if c_score <= 0:
            continue

        r_score = 0.0
        if ext_role and app_role:
            if ext_role == app_role:
                r_score = 1.0
            else:
                ratio = _ratio(ext_role, app_role)
                if ratio >= 0.78:
                    r_score = ratio * 0.9
                else:
                    ext_tokens = {t for t in ext_role.split() if len(t) >= 3}
                    app_tokens = {t for t in app_role.split() if len(t) >= 3}
                    if ext_tokens and app_tokens and (ext_tokens <= app_tokens or app_tokens <= ext_tokens):
                        r_score = 0.8
        if r_score > 0:
            score = 0.6 * c_score + 0.4 * r_score
            basis = "COMPANY_ROLE"
        else:
            # Company-only match is lower confidence and shown for review.
            score = c_score * 0.65
            basis = "COMPANY_ONLY"

        app_domain = str(app.get("job_domain") or "")
        if app_domain and any(dom == app_domain or dom.endswith("." + app_domain) for dom in sender_domains):
            score = min(0.98, score + 0.05)
            if basis == "COMPANY_ONLY":
                basis = "COMPANY_DOMAIN"

        if best is None or score > best[0]:
            best = (score, int(app["application_id"]), basis)

    if best is None or best[0] < 0.5:
        return None, "UNMATCHED", 0.0
    return best[1], best[2], round(min(best[0], 0.99), 3)


# --------------------------------------------------------------------------- #
# Processed/review storage
# --------------------------------------------------------------------------- #
def _message_already_processed(conn: Any, user_id: int, gmail_message_id: str) -> bool:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT 1 FROM processed_emails
        WHERE user_id = ? AND (gmail_message_id = ? OR message_id = ?)
        LIMIT 1
        """,
        (int(user_id), gmail_message_id, gmail_message_id),
    )
    return cur.fetchone() is not None


def _insert_processed(
    conn: Any,
    *,
    user_id: int,
    message: Dict[str, Any],
    pre_filter_result: str,
    pre_filter_reason: Optional[str],
    event_type: Optional[str],
    classification_status: Optional[str],
    classification_reason: Optional[str],
) -> Tuple[bool, Optional[int]]:
    cur = conn.cursor()
    gmail_id = str(message.get("gmail_message_id") or "").strip()
    rfc_id = str(message.get("rfc_message_id") or "").strip()
    # message_id remains populated for backward compatibility; gmail_message_id
    # is the stable unique key for new rows.
    message_id = gmail_id or rfc_id
    cur.execute(
        """
        INSERT OR IGNORE INTO processed_emails (
            user_id, message_id, gmail_message_id, gmail_thread_id,
            sender, subject, received_at, pre_filter_result, pre_filter_reason,
            event_type, classification_status, classification_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(user_id),
            message_id,
            gmail_id or None,
            str(message.get("gmail_thread_id") or "") or None,
            str(message.get("sender") or "")[:500],
            str(message.get("subject") or "")[:1000],
            str(message.get("received_at") or "")[:200],
            pre_filter_result,
            pre_filter_reason,
            event_type,
            classification_status,
            classification_reason,
        ),
    )
    inserted = cur.rowcount > 0
    if not inserted and gmail_id:
        # A race or a previously stored row may exist; look it up for callers.
        cur.execute(
            "SELECT id FROM processed_emails WHERE user_id = ? AND gmail_message_id = ? LIMIT 1",
            (int(user_id), gmail_id),
        )
    elif inserted:
        cur.execute(
            "SELECT id FROM processed_emails WHERE user_id = ? AND gmail_message_id = ? LIMIT 1",
            (int(user_id), gmail_id),
        )
    else:
        cur.execute(
            "SELECT id FROM processed_emails WHERE user_id = ? AND message_id = ? LIMIT 1",
            (int(user_id), message_id),
        )
    row = cur.fetchone()
    return inserted, int(row[0]) if row else None


def _insert_review_item(conn: Any, *, user_id: int, processed_email_id: int, item: Dict[str, Any]) -> Tuple[bool, Optional[int]]:
    cur = conn.cursor()
    cur.execute(
        """
        INSERT OR IGNORE INTO email_review_queue (
            user_id, processed_email_id, application_id, raw_category, suggested_status,
            confidence, extracted_company, extracted_role, reason, email_snippet,
            review_state, event_type, action, deadline, evidence_quote,
            match_confidence, match_basis, classification_status, unclassified_reason,
            priority, notified_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(user_id),
            int(processed_email_id),
            item.get("application_id"),
            item.get("raw_category"),
            item.get("suggested_status"),
            float(item.get("confidence") or 0.0),
            item.get("extracted_company"),
            item.get("extracted_role"),
            item.get("reason"),
            item.get("evidence_quote"),
            item.get("event_type"),
            item.get("action"),
            item.get("deadline"),
            item.get("evidence_quote"),
            item.get("match_confidence"),
            item.get("match_basis"),
            item.get("classification_status") or "classified",
            item.get("unclassified_reason"),
            item.get("priority") or "normal",
            item.get("notified_at"),
        ),
    )
    inserted = cur.rowcount > 0
    cur.execute(
        "SELECT id FROM email_review_queue WHERE processed_email_id = ? LIMIT 1",
        (int(processed_email_id),),
    )
    row = cur.fetchone()
    return inserted, int(row[0]) if row else None


def _maybe_notify_telegram(
    conn: Any,
    *,
    user_id: int,
    review_id: int,
    message: Dict[str, Any],
    result: ClassificationResult,
    now_iso: str,
    notifier: Optional[Callable[[str], bool]],
) -> Tuple[bool, Optional[str]]:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        _structured("gmail_notification_skipped", user_id=int(user_id), review_id=review_id, reason="telegram_not_configured")
        return False, None
    label = EVENT_LABELS.get(result.event_type or "", "Job mail")
    lines = [
        "Saarathi needs your review",
        f"Type: {label}",
        f"Company: {result.company or 'Not identified'}",
        f"Role: {result.role or 'Not identified'}",
    ]
    if result.action:
        lines.append(f"Action: {result.action}")
    if result.deadline:
        lines.append(f"Deadline: {result.deadline}")
    if result.low_confidence:
        lines.append(f"Low confidence: {round(result.confidence * 100)}%")
    lines.append("Open Applications > Review queue to confirm or dismiss. No status changed.")
    alert_text = "\n".join(lines)[:1500]
    notify_fn = notifier or send_telegram_alert
    try:
        ok = bool(notify_fn(alert_text))
    except Exception as exc:
        ok = False
        _structured_error(
            "gmail_notification_failed",
            user_id=int(user_id),
            review_id=review_id,
            event_type=result.event_type,
            channel="telegram",
            error=type(exc).__name__,
        )
        cur = conn.cursor()
        cur.execute(
            "UPDATE email_review_queue SET notification_error = ? WHERE id = ? AND user_id = ?",
            ("Telegram delivery failed", int(review_id), int(user_id)),
        )
        return False, "Telegram delivery failed"
    if ok:
        _structured("gmail_notification_sent", user_id=int(user_id), review_id=review_id, event_type=result.event_type, channel="telegram")
        return True, None
    _structured_error(
        "gmail_notification_failed",
        user_id=int(user_id),
        review_id=review_id,
        event_type=result.event_type,
        channel="telegram",
        reason="telegram_api_failed",
    )
    cur = conn.cursor()
    cur.execute(
        "UPDATE email_review_queue SET notification_error = ? WHERE id = ? AND user_id = ?",
        ("Telegram delivery failed", int(review_id), int(user_id)),
    )
    return False, "Telegram delivery failed"


# --------------------------------------------------------------------------- #
# Connection lifecycle
# --------------------------------------------------------------------------- #
def apply_watch(
    conn: Any,
    *,
    user_id: int,
    client: GmailClient,
    access_token: str,
    now: Optional[datetime] = None,
    event_name: str = "gmail_watch_started",
) -> Tuple[bool, Optional[str]]:
    """Call ``users.watch`` and store expiration or a visible failure."""
    now_iso = _iso(now)
    topic = get_pubsub_topic()
    if not topic:
        reason = "Gmail push notifications are not configured. Saarathi checks every 30 minutes."
        _write_state_fields(
            conn,
            user_id,
            {
                "watch_error": reason,
                "last_watch_attempt_at": now_iso,
                "health_state": "error",
                "health_reason": reason,
                "last_error": reason,
                "last_error_code": "watch_not_configured",
            },
            now_iso,
        )
        _structured_error("gmail_watch_failed", user_id=int(user_id), error_code="watch_not_configured")
        return False, reason
    try:
        response = client.start_watch(access_token, topic)
    except GmailApiError as exc:
        reason = f"Gmail push watch could not be renewed ({exc.error_code})."
        _write_state_fields(
            conn,
            user_id,
            {
                "watch_error": reason,
                "last_watch_attempt_at": now_iso,
                "health_state": "error",
                "health_reason": reason,
                "last_error": reason,
                "last_error_code": f"watch_{exc.error_code}",
            },
            now_iso,
        )
        _structured_error(
            "gmail_watch_failed",
            user_id=int(user_id),
            error_code=exc.error_code,
            status_code=exc.status_code,
        )
        return False, reason

    expiration_iso = _watch_expiration_iso(response.get("expiration"))
    fields: Dict[str, Any] = {
        "watch_expiration": expiration_iso,
        "watch_topic": topic,
        "watch_error": None,
        "last_watch_attempt_at": now_iso,
    }
    if response.get("historyId"):
        fields["history_id"] = str(response.get("historyId"))
    _write_state_fields(conn, user_id, fields, now_iso)
    state = _state_row(conn, user_id) or {}
    # Clear a watch-only error; keep revocation/AI/sync errors visible.
    if state.get("last_sync_status") not in ("ai_error", "error", "revoked"):
        _write_state_fields(conn, user_id, {"health_state": "connected", "health_reason": None}, now_iso)
    _structured(event_name, user_id=int(user_id), watch_expiration=expiration_iso)
    return True, None


def store_gmail_connection(
    conn: Any,
    *,
    user_id: int,
    email_address: str,
    refresh_token: str,
    history_id: Optional[str],
    client: Optional[GmailClient] = None,
    access_token: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Tuple[bool, Optional[str]]:
    """Store encrypted refresh token + initial history checkpoint (no inbox import).

    Also starts Gmail ``users.watch`` when a Pub/Sub topic is configured. Watch
    failure stays visible in sync health and never silently passes.
    """
    now_dt = _utcnow(now)
    now_iso = now_dt.isoformat()
    encrypted = encrypt_key(refresh_token)
    cur = conn.cursor()
    cur.execute("DELETE FROM user_oauth_tokens WHERE user_id = ? AND provider = 'google_gmail'", (int(user_id),))
    cur.execute(
        """
        INSERT INTO user_oauth_tokens (user_id, provider, email_address, encrypted_refresh_token, scopes, last_synced_at)
        VALUES (?, 'google_gmail', ?, ?, ?, NULL)
        """,
        (int(user_id), (email_address or "").strip().lower(), encrypted, GMAIL_SCOPE),
    )
    _write_state_fields(
        conn,
        user_id,
        {
            "email_address": (email_address or "").strip().lower(),
            "history_id": str(history_id) if history_id else None,
            "watch_expiration": None,
            "watch_topic": get_pubsub_topic() or None,
            "watch_error": None,
            "last_watch_attempt_at": None,
            "last_poll_at": now_iso,
            "last_sync_at": None,
            "last_sync_status": "connected",
            "last_error": None,
            "last_error_code": None,
            "last_resync_at": None,
            "health_state": "connected",
            "health_reason": None,
        },
        now_iso,
    )
    watch_ok = True
    watch_reason: Optional[str] = None
    if client is not None and access_token:
        watch_ok, watch_reason = apply_watch(
            conn,
            user_id=user_id,
            client=client,
            access_token=access_token,
            now=now_dt,
            event_name="gmail_watch_started",
        )
    conn.commit()
    _structured("gmail_connected", user_id=int(user_id), history_checkpoint=bool(history_id), watch_ok=watch_ok)
    return watch_ok, watch_reason


def mark_needs_reconnect(
    conn: Any,
    user_id: int,
    reason: str,
    *,
    now: Optional[datetime] = None,
    error_code: str = "invalid_grant",
) -> None:
    """Drop the unusable token but keep a visible needs-reconnect health row."""
    now_iso = _iso(now)
    state = _state_row(conn, user_id) or {}
    token = _token_row(conn, user_id)
    email = state.get("email_address") or (token[0] if token else None)
    cur = conn.cursor()
    cur.execute("DELETE FROM user_oauth_tokens WHERE user_id = ? AND provider = 'google_gmail'", (int(user_id),))
    _write_state_fields(
        conn,
        user_id,
        {
            "email_address": email,
            "watch_error": None,
            "last_sync_status": "revoked",
            "last_error": reason,
            "last_error_code": error_code,
            "health_state": "needs_reconnect",
            "health_reason": reason,
        },
        now_iso,
    )
    _structured_error("gmail_needs_reconnect", user_id=int(user_id), error_code=error_code)
    conn.commit()


def disconnect_gmail(
    conn: Any,
    user_id: int,
    *,
    client: Optional[GmailClient] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Revoke the refresh token at Google and delete token + sync state."""
    client = client or build_default_client()
    token = _token_row(conn, user_id)
    revoked = False
    warning: Optional[str] = None
    if token and token[1]:
        try:
            refresh_token = decrypt_key(token[1])
        except Exception:
            refresh_token = ""
            warning = "Stored Gmail token could not be read. Local connection data was removed."
        if refresh_token:
            try:
                client.revoke_token(refresh_token)
                revoked = True
            except GmailApiError as exc:
                if exc.error_code == "invalid_token":
                    # Google already considers the token revoked/expired.
                    revoked = True
                else:
                    warning = (
                        "Local Gmail connection was removed, but Google did not confirm revocation. "
                        "Remove Saarathi access in your Google Account if needed."
                    )
                    _structured_error(
                        "gmail_revoke_failed",
                        user_id=int(user_id),
                        error_code=exc.error_code,
                        status_code=exc.status_code,
                    )
            except Exception as exc:
                warning = (
                    "Local Gmail connection was removed, but Google did not confirm revocation. "
                    "Remove Saarathi access in your Google Account if needed."
                )
                _structured_error("gmail_revoke_failed", user_id=int(user_id), error_code=type(exc).__name__)
    _delete_connection_state(conn, user_id)
    conn.commit()
    _structured("gmail_disconnected", user_id=int(user_id), revoked=revoked)
    result: Dict[str, Any] = {"disconnected": True, "revoked": revoked}
    if warning:
        result["warning"] = warning
    return result


# --------------------------------------------------------------------------- #
# Gmail sync
# --------------------------------------------------------------------------- #
def _refresh_access_token_or_raise(
    conn: Any,
    *,
    user_id: int,
    client: GmailClient,
    oauth_config: Optional[Tuple[str, str]],
    now_dt: datetime,
) -> str:
    token = _token_row(conn, user_id)
    if not token:
        raise GmailNotConnected()
    stored_refresh = token[1]
    try:
        refresh_token = decrypt_key(stored_refresh)
    except Exception:
        reason = "Stored Gmail token could not be read. Reconnect Gmail."
        mark_needs_reconnect(conn, user_id, reason, now=now_dt, error_code="token_unreadable")
        raise GmailReconnectRequired(reason) from None

    client_id, client_secret = oauth_config or get_oauth_client_credentials()
    if not client_id or not client_secret:
        reason = "Gmail OAuth is not configured on this server."
        _write_state_fields(
            conn,
            user_id,
            {
                "last_sync_status": "error",
                "last_error": reason,
                "last_error_code": "oauth_not_configured",
                "health_state": "error",
                "health_reason": reason,
            },
            now_dt.isoformat(),
        )
        conn.commit()
        _structured_error("gmail_sync_failed", user_id=int(user_id), error_code="oauth_not_configured")
        raise GmailSyncError(reason, status_code=503, error_code="oauth_not_configured")

    try:
        tok = client.refresh_access_token(client_id, client_secret, refresh_token)
    except GmailApiError as exc:
        if exc.error_code == "invalid_grant":
            reason = "Gmail access was revoked or expired. Please reconnect Gmail."
            mark_needs_reconnect(conn, user_id, reason, now=now_dt, error_code="invalid_grant")
            raise GmailReconnectRequired(reason) from None
        if exc.error_code == "invalid_client":
            reason = "Gmail OAuth client credentials are invalid. Check the server configuration."
            _write_state_fields(
                conn,
                user_id,
                {
                    "last_sync_status": "error",
                    "last_error": reason,
                    "last_error_code": "invalid_client",
                    "health_state": "error",
                    "health_reason": reason,
                },
                now_dt.isoformat(),
            )
            conn.commit()
            _structured_error("gmail_sync_failed", user_id=int(user_id), error_code="invalid_client")
            raise GmailSyncError(reason, status_code=502, error_code="invalid_client") from None
        reason = "Could not refresh Gmail access with Google. Saarathi will retry."
        _write_state_fields(
            conn,
            user_id,
            {
                "last_sync_status": "error",
                "last_error": reason,
                "last_error_code": f"token_{exc.error_code}",
                "health_state": "error",
                "health_reason": reason,
            },
            now_dt.isoformat(),
        )
        conn.commit()
        _structured_error(
            "gmail_sync_failed",
            user_id=int(user_id),
            error_code=exc.error_code,
            status_code=exc.status_code,
        )
        raise GmailSyncError(reason, status_code=502, error_code=exc.error_code) from None

    access_token = str(tok.get("access_token") or "").strip()
    if not access_token:
        reason = "Google did not return a Gmail access token. Saarathi will retry."
        _write_state_fields(
            conn,
            user_id,
            {
                "last_sync_status": "error",
                "last_error": reason,
                "last_error_code": "missing_access_token",
                "health_state": "error",
                "health_reason": reason,
            },
            now_dt.isoformat(),
        )
        conn.commit()
        _structured_error("gmail_sync_failed", user_id=int(user_id), error_code="missing_access_token")
        raise GmailSyncError(reason, status_code=502, error_code="missing_access_token")
    return access_token


def _set_sync_error_state(
    conn: Any,
    user_id: int,
    reason: str,
    error_code: str,
    now_iso: str,
    *,
    trigger: str,
) -> None:
    fields: Dict[str, Any] = {
        "last_sync_status": "error",
        "last_error": reason,
        "last_error_code": error_code,
        "health_state": "error",
        "health_reason": reason,
    }
    if trigger in ("poll", "manual"):
        fields["last_poll_at"] = now_iso
    _write_state_fields(conn, user_id, fields, now_iso)


def sync_user_gmail(
    conn: Any,
    user_id: int,
    *,
    trigger: str = "poll",
    client: Optional[GmailClient] = None,
    oauth_config: Optional[Tuple[str, str]] = None,
    now: Optional[datetime] = None,
    route_fn: Optional[Callable[..., Any]] = None,
    key_resolver: Optional[Callable[[int], tuple[Optional[str], str]]] = None,
    notifier: Optional[Callable[[str], bool]] = None,
) -> Dict[str, Any]:
    """Run one incremental Gmail sync for ``user_id``.

    Push and polling use this same function. The watermark (``history_id``)
    advances only after every message in the batch is handled. Reruns are
    idempotent through ``(user_id, gmail_message_id)`` and the review queue's
    unique processed-email key.
    """
    user_id = int(user_id)
    lock = _get_user_lock(user_id)
    with lock:
        return _sync_user_gmail_locked(
            conn,
            user_id,
            trigger=trigger,
            client=client,
            oauth_config=oauth_config,
            now=now,
            route_fn=route_fn,
            key_resolver=key_resolver,
            notifier=notifier,
        )


def _sync_user_gmail_locked(
    conn: Any,
    user_id: int,
    *,
    trigger: str,
    client: Optional[GmailClient],
    oauth_config: Optional[Tuple[str, str]],
    now: Optional[datetime],
    route_fn: Optional[Callable[..., Any]],
    key_resolver: Optional[Callable[[int], tuple[Optional[str], str]]],
    notifier: Optional[Callable[[str], bool]],
) -> Dict[str, Any]:
    now_dt = _utcnow(now)
    now_iso = now_dt.isoformat()
    trigger = (trigger or "poll").strip().lower()
    client = client or build_default_client()
    summary: Dict[str, Any] = {
        "user_id": user_id,
        "trigger": trigger,
        "ok": True,
        "messages_seen": 0,
        "already_processed": 0,
        "dropped": 0,
        "ignored": 0,
        "queued": 0,
        "unclassified": 0,
        "important": 0,
        "notifications_sent": 0,
        "notifications_failed": 0,
        "resync": False,
        "watermark_before": None,
        "watermark_after": None,
        "health_state": "connected",
        "health_reason": None,
        "error": None,
    }

    access_token = _refresh_access_token_or_raise(
        conn, user_id=user_id, client=client, oauth_config=oauth_config, now_dt=now_dt
    )
    token = _token_row(conn, user_id) or (None, None, None, None)
    state = _state_row(conn, user_id)
    if state is None:
        _write_state_fields(
            conn,
            user_id,
            {
                "email_address": token[0],
                "history_id": None,
                "last_poll_at": now_iso,
                "last_sync_status": "connected",
                "health_state": "connected",
            },
            now_iso,
        )
        state = _state_row(conn, user_id) or {}

    if not state.get("history_id"):
        # Establish the initial checkpoint without importing the inbox.
        try:
            profile = client.get_profile(access_token)
        except GmailApiError as exc:
            reason = f"Could not read the Gmail history checkpoint ({exc.error_code}). Saarathi will retry."
            _set_sync_error_state(conn, user_id, reason, f"profile_{exc.error_code}", now_iso, trigger=trigger)
            conn.commit()
            _structured_error("gmail_sync_failed", user_id=user_id, error_code=f"profile_{exc.error_code}")
            raise GmailSyncError(reason, status_code=502, error_code="profile_failed") from None
        initial_history = str(profile.get("historyId") or "").strip()
        email_address = str(profile.get("emailAddress") or token[0] or "").strip().lower()
        if not initial_history:
            reason = "Google did not return a Gmail history checkpoint. Saarathi will retry."
            _set_sync_error_state(conn, user_id, reason, "missing_history_id", now_iso, trigger=trigger)
            conn.commit()
            _structured_error("gmail_sync_failed", user_id=user_id, error_code="missing_history_id")
            raise GmailSyncError(reason, status_code=502, error_code="missing_history_id")
        _write_state_fields(conn, user_id, {"history_id": initial_history, "email_address": email_address}, now_iso)
        state = _state_row(conn, user_id) or {}
        summary["watermark_before"] = initial_history
        summary["watermark_after"] = initial_history
        # A checkpoint alone is a successful no-op: no old inbox messages are read.
        if trigger in ("poll", "manual"):
            _write_state_fields(conn, user_id, {"last_poll_at": now_iso}, now_iso)
        conn.commit()
        return summary

    watermark_before = str(state.get("history_id"))
    summary["watermark_before"] = watermark_before
    summary["watermark_after"] = watermark_before

    refs: List[Dict[str, str]] = []
    latest_history_id: Optional[str] = None
    resync = False
    try:
        refs, latest_history_id = client.list_history(access_token, watermark_before)
        if not latest_history_id:
            latest_history_id = watermark_before
    except GmailApiError as exc:
        if exc.status_code == 404 or exc.error_code in ("history_expired", "not_found"):
            resync = True
            _structured("gmail_history_resync_started", user_id=user_id, error_code=exc.error_code, bounded_days=_MAX_RESYNC_DAYS)
            try:
                refs = client.list_messages(access_token, query=f"newer_than:{_MAX_RESYNC_DAYS}d")
                profile = client.get_profile(access_token)
                latest_history_id = str(profile.get("historyId") or "").strip() or None
            except GmailApiError as resync_exc:
                reason = "Gmail history expired and the last-14-days resync failed. Saarathi will retry."
                _set_sync_error_state(conn, user_id, reason, f"resync_{resync_exc.error_code}", now_iso, trigger=trigger)
                conn.commit()
                _structured_error(
                    "gmail_history_resync_failed",
                    user_id=user_id,
                    error_code=resync_exc.error_code,
                    status_code=resync_exc.status_code,
                )
                raise GmailSyncError(reason, status_code=502, error_code="resync_failed") from None
        else:
            reason = f"Gmail history check failed ({exc.error_code}). Saarathi will retry."
            _set_sync_error_state(conn, user_id, reason, f"history_{exc.error_code}", now_iso, trigger=trigger)
            conn.commit()
            _structured_error(
                "gmail_sync_failed",
                user_id=user_id,
                error_code=f"history_{exc.error_code}",
                status_code=exc.status_code,
            )
            raise GmailSyncError(reason, status_code=502, error_code="history_failed") from None

    summary["resync"] = resync
    summary["messages_seen"] = len(refs)
    applications = load_user_applications(conn, user_id)
    known_emails: Set[str] = {a["sent_to"] for a in applications if a.get("sent_to")}
    known_domains: Set[str] = {a["job_domain"] for a in applications if a.get("job_domain")}
    watch_error = state.get("watch_error")

    batch_ok = True
    fetch_errors = 0
    ai_failed_count = 0
    resync_note: Optional[str] = None

    for ref in refs:
        gmail_id = str(ref.get("id") or "").strip()
        if not gmail_id:
            continue
        if _message_already_processed(conn, user_id, gmail_id):
            summary["already_processed"] += 1
            continue
        try:
            raw_message = client.get_message(access_token, gmail_id)
        except GmailApiError as exc:
            if exc.status_code == 404 or exc.error_code == "not_found":
                # Message deleted between history and fetch: record the drop,
                # with a visible reason, so it does not retry forever.
                deleted = {
                    "gmail_message_id": gmail_id,
                    "gmail_thread_id": str(ref.get("threadId") or ""),
                    "rfc_message_id": "",
                    "sender": "",
                    "subject": "",
                    "received_at": "",
                }
                inserted, _ = _insert_processed(
                    conn,
                    user_id=user_id,
                    message=deleted,
                    pre_filter_result="DROPPED",
                    pre_filter_reason="drop:message_not_found",
                    event_type=None,
                    classification_status="dropped",
                    classification_reason="Message no longer exists in Gmail.",
                )
                if inserted:
                    summary["dropped"] += 1
                _structured("gmail_prefilter", user_id=user_id, gmail_message_id=gmail_id, action="drop", reason="drop:message_not_found")
                continue
            batch_ok = False
            fetch_errors += 1
            _structured_error(
                "gmail_message_fetch_failed",
                user_id=user_id,
                gmail_message_id=gmail_id,
                error_code=exc.error_code,
                status_code=exc.status_code,
            )
            continue

        message = parse_gmail_message(raw_message, fallback_id=gmail_id)
        if not message.get("gmail_message_id"):
            message["gmail_message_id"] = gmail_id
        if not message.get("gmail_thread_id"):
            message["gmail_thread_id"] = str(ref.get("threadId") or "")

        decision = prefilter_message(
            message,
            known_sender_emails=known_emails,
            known_sender_domains=known_domains,
        )
        log_prefilter_decision(decision, message, user_id=user_id)

        if not decision.keep:
            inserted, _ = _insert_processed(
                conn,
                user_id=user_id,
                message=message,
                pre_filter_result="DROPPED",
                pre_filter_reason=decision.reason,
                event_type=None,
                classification_status="dropped",
                classification_reason=decision.reason,
            )
            if inserted:
                summary["dropped"] += 1
            else:
                summary["already_processed"] += 1
            continue

        result = classify_email(
            message,
            user_id=user_id,
            route_fn=route_fn,
            key_resolver=key_resolver,
        )

        if result.classified and result.event_type == "not_job_mail":
            inserted, _ = _insert_processed(
                conn,
                user_id=user_id,
                message=message,
                pre_filter_result="KEPT",
                pre_filter_reason=decision.reason,
                event_type="not_job_mail",
                classification_status="classified",
                classification_reason="AI classified as not job mail.",
            )
            if inserted:
                summary["ignored"] += 1
            else:
                summary["already_processed"] += 1
            _structured(
                "gmail_event",
                user_id=user_id,
                gmail_message_id=message.get("gmail_message_id"),
                event_type="not_job_mail",
                action="ignored",
            )
            continue

        classification_status = "classified" if result.classified else "unclassified"
        inserted, processed_id = _insert_processed(
            conn,
            user_id=user_id,
            message=message,
            pre_filter_result="KEPT",
            pre_filter_reason=decision.reason,
            event_type=result.event_type,
            classification_status=classification_status,
            classification_reason=result.reason,
        )
        if not inserted or processed_id is None:
            summary["already_processed"] += 1
            continue

        if not result.classified:
            ai_failed_count += 1
            summary["unclassified"] += 1
            _structured_error(
                "gmail_ai_classification_failed",
                user_id=user_id,
                gmail_message_id=message.get("gmail_message_id"),
                event_type="unclassified",
                reason=result.reason,
                attempts=result.attempts,
            )

        app_id, match_basis, match_confidence = match_application(message, result, applications)
        event_type = result.event_type if result.classified else None
        priority = "important" if event_type in IMPORTANT_EVENTS else ("low" if event_type in LOW_PRIORITY_EVENTS else "normal")
        in_app_notified_at = now_iso if priority == "important" else None
        queue_item = {
            "application_id": app_id,
            "raw_category": LEGACY_RAW_CATEGORY.get(event_type or "", "UNCLASSIFIED"),
            "suggested_status": EVENT_STATUS.get(event_type) if event_type else None,
            "confidence": result.confidence if result.classified else 0.0,
            "extracted_company": result.company,
            "extracted_role": result.role,
            "reason": result.reason if not result.classified else (result.action or EVENT_LABELS.get(event_type or "", "Job mail")),
            "evidence_quote": result.evidence_quote if result.classified else None,
            "event_type": event_type,
            "action": result.action,
            "deadline": result.deadline,
            "match_confidence": match_confidence,
            "match_basis": match_basis,
            "classification_status": classification_status,
            "unclassified_reason": result.reason if not result.classified else None,
            "priority": priority,
            "notified_at": in_app_notified_at,
        }
        created, review_id = _insert_review_item(
            conn,
            user_id=user_id,
            processed_email_id=processed_id,
            item=queue_item,
        )
        if not created or review_id is None:
            # Defensive: unique processed key already existed.
            continue
        summary["queued"] += 1
        if priority == "important":
            summary["important"] += 1
        _structured(
            "gmail_review_queued",
            user_id=user_id,
            review_id=review_id,
            gmail_message_id=message.get("gmail_message_id"),
            event_type=event_type or "unclassified",
            classification_status=classification_status,
            priority=priority,
            low_confidence=bool(result.low_confidence),
        )

        if event_type in IMPORTANT_EVENTS and result.classified:
            sent, notify_err = _maybe_notify_telegram(
                conn,
                user_id=user_id,
                review_id=review_id,
                message=message,
                result=result,
                now_iso=now_iso,
                notifier=notifier,
            )
            if sent:
                summary["notifications_sent"] += 1
            elif notify_err:
                summary["notifications_failed"] += 1

    # Advance the watermark only after the whole batch succeeded.
    if resync and latest_history_id:
        resync_note = f"Gmail history expired. Saarathi rechecked the last {_MAX_RESYNC_DAYS} days."
    if not batch_ok:
        reason = f"{fetch_errors} Gmail message(s) could not be fetched. The next check will retry them."
        fields: Dict[str, Any] = {
            "last_sync_status": "error",
            "last_error": reason,
            "last_error_code": "message_fetch_failed",
            "health_state": "error",
            "health_reason": reason,
        }
        if trigger in ("poll", "manual"):
            fields["last_poll_at"] = now_iso
        _write_state_fields(conn, user_id, fields, now_iso)
        conn.commit()
        _structured_error(
            "gmail_sync_batch_failed",
            user_id=user_id,
            trigger=trigger,
            fetch_errors=fetch_errors,
            watermark_unchanged=watermark_before,
        )
        summary["ok"] = False
        summary["error"] = reason
        summary["health_state"] = "error"
        summary["health_reason"] = reason
        return summary

    new_history_id = str(latest_history_id or watermark_before)
    fields = {
        "history_id": new_history_id,
        "last_sync_at": now_iso,
        "last_sync_status": "success",
        "last_error": None,
        "last_error_code": None,
        "health_state": "connected",
        "health_reason": None,
    }
    if trigger in ("poll", "manual"):
        fields["last_poll_at"] = now_iso
    if resync:
        fields["last_resync_at"] = now_iso
        fields["last_sync_status"] = "resynced"
        fields["health_reason"] = resync_note
    if ai_failed_count:
        ai_reason = (
            f"{ai_failed_count} message(s) could not be classified. "
            "Add or check your Gemini key in Settings > AI keys."
        )
        fields["last_sync_status"] = "ai_error"
        fields["health_state"] = "error"
        fields["health_reason"] = ai_reason
        fields["last_error"] = ai_reason
        fields["last_error_code"] = "ai_unclassified"
    if watch_error:
        fields["health_state"] = "error"
        fields["health_reason"] = watch_error
        fields["last_error"] = watch_error
        fields["last_error_code"] = "watch_error"
    _write_state_fields(conn, user_id, fields, now_iso)
    cur = conn.cursor()
    cur.execute(
        "UPDATE user_oauth_tokens SET last_synced_at = ? WHERE user_id = ? AND provider = 'google_gmail'",
        (now_iso, user_id),
    )
    conn.commit()
    summary["watermark_after"] = new_history_id
    summary["health_state"] = fields["health_state"]
    summary["health_reason"] = fields["health_reason"]
    _structured(
        "gmail_sync_completed",
        user_id=user_id,
        trigger=trigger,
        ok=True,
        messages_seen=summary["messages_seen"],
        queued=summary["queued"],
        unclassified=summary["unclassified"],
        dropped=summary["dropped"],
        resync=resync,
        watermark_after=new_history_id,
        health_state=fields["health_state"],
    )
    return summary


# --------------------------------------------------------------------------- #
# Pub/Sub push + polling/watch maintenance
# --------------------------------------------------------------------------- #
def decode_pubsub_payload(body: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """Decode a Google Pub/Sub push body. Raises ValueError on malformed input."""
    if not isinstance(body, dict):
        raise ValueError("Pub/Sub body must be a JSON object.")
    message = body.get("message")
    if not isinstance(message, dict):
        raise ValueError("Pub/Sub body is missing message.")
    data = message.get("data")
    if not isinstance(data, str) or not data.strip():
        raise ValueError("Pub/Sub message is missing data.")
    try:
        padded = data + "=" * ((4 - len(data) % 4) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        parsed = json.loads(decoded)
    except Exception as exc:
        raise ValueError("Pub/Sub message data is not valid base64 JSON.") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Pub/Sub message data must be a JSON object.")
    email_address = str(parsed.get("emailAddress") or "").strip().lower()
    if not email_address:
        raise ValueError("Pub/Sub message data is missing emailAddress.")
    history_id = parsed.get("historyId")
    return email_address, str(history_id) if history_id is not None else None


def find_connected_user_by_email(conn: Any, email_address: str) -> Optional[int]:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT user_id FROM user_oauth_tokens
        WHERE provider = 'google_gmail' AND LOWER(email_address) = LOWER(?)
        LIMIT 1
        """,
        ((email_address or "").strip(),),
    )
    row = cur.fetchone()
    return int(row[0]) if row else None


def handle_gmail_pubsub_push(
    conn: Any,
    body: Dict[str, Any],
    *,
    client: Optional[GmailClient] = None,
    oauth_config: Optional[Tuple[str, str]] = None,
    now: Optional[datetime] = None,
    route_fn: Optional[Callable[..., Any]] = None,
    key_resolver: Optional[Callable[[int], tuple[Optional[str], str]]] = None,
    notifier: Optional[Callable[[str], bool]] = None,
) -> Dict[str, Any]:
    """Handle one Pub/Sub push and run the same sync path as polling."""
    email_address, pushed_history_id = decode_pubsub_payload(body)
    user_id = find_connected_user_by_email(conn, email_address)
    if user_id is None:
        _structured_error("gmail_pubsub_unknown_mailbox", sender_domain=extract_domain(email_address))
        return {"ok": False, "unknown_mailbox": True, "email": email_address}
    _structured("gmail_pubsub_received", user_id=user_id, pushed_history_id=pushed_history_id)
    summary = sync_user_gmail(
        conn,
        user_id,
        trigger="push",
        client=client,
        oauth_config=oauth_config,
        now=now,
        route_fn=route_fn,
        key_resolver=key_resolver,
        notifier=notifier,
    )
    summary["pushed_history_id"] = pushed_history_id
    return summary


def renew_watch_for_user(
    conn: Any,
    user_id: int,
    *,
    client: Optional[GmailClient] = None,
    oauth_config: Optional[Tuple[str, str]] = None,
    now: Optional[datetime] = None,
) -> Tuple[bool, Optional[str]]:
    """Refresh access token and renew ``users.watch`` for one user."""
    user_id = int(user_id)
    client = client or build_default_client()
    now_dt = _utcnow(now)
    now_iso = now_dt.isoformat()
    state = _state_row(conn, user_id) or {}
    _write_state_fields(conn, user_id, {"last_watch_attempt_at": now_iso}, now_iso)
    try:
        access_token = _refresh_access_token_or_raise(
            conn, user_id=user_id, client=client, oauth_config=oauth_config, now_dt=now_dt
        )
    except GmailReconnectRequired:
        return False, "needs_reconnect"
    except GmailSyncError:
        return False, state.get("watch_error") or "watch_renew_failed"
    ok, reason = apply_watch(
        conn,
        user_id=user_id,
        client=client,
        access_token=access_token,
        now=now_dt,
        event_name="gmail_watch_renewed",
    )
    conn.commit()
    return ok, reason


def run_due_watch_renewals(
    conn: Any,
    *,
    now: Optional[datetime] = None,
    client: Optional[GmailClient] = None,
    oauth_config: Optional[Tuple[str, str]] = None,
    window_seconds: Optional[int] = None,
) -> Dict[str, Any]:
    """Renew watches that expire inside the renewal window (default 24h before
    the 7-day Gmail watch expiry) or that previously failed and are due a retry."""
    now_dt = _utcnow(now)
    window = window_seconds if window_seconds is not None else get_watch_renew_window_seconds()
    client = client or build_default_client()
    if not get_pubsub_topic():
        return {"checked": 0, "renewed": 0, "failed": 0, "skipped_reason": "pubsub_topic_not_configured"}
    cur = conn.cursor()
    cur.execute(
        """
        SELECT t.user_id, s.watch_expiration, s.watch_error, s.last_watch_attempt_at
        FROM user_oauth_tokens t
        LEFT JOIN gmail_sync_state s ON s.user_id = t.user_id
        WHERE t.provider = 'google_gmail'
        """
    )
    rows = cur.fetchall()
    checked = renewed = failed = 0
    for user_id, watch_expiration, watch_error, last_attempt in rows:
        checked += 1
        exp_dt = _parse_iso(watch_expiration)
        last_attempt_dt = _parse_iso(last_attempt)
        retry_due = True
        if watch_error and last_attempt_dt is not None and (now_dt - last_attempt_dt).total_seconds() < 900:
            retry_due = False
        if exp_dt is not None and exp_dt > now_dt + timedelta(seconds=window) and not watch_error:
            continue
        if watch_error and not retry_due:
            continue
        ok, reason = renew_watch_for_user(
            conn,
            int(user_id),
            client=client,
            oauth_config=oauth_config,
            now=now_dt,
        )
        if ok:
            renewed += 1
        else:
            failed += 1
            _structured_error("gmail_watch_renewal_failed", user_id=int(user_id), reason=reason)
    return {"checked": checked, "renewed": renewed, "failed": failed}


def run_due_polling(
    conn: Any,
    *,
    now: Optional[datetime] = None,
    client: Optional[GmailClient] = None,
    oauth_config: Optional[Tuple[str, str]] = None,
    interval_seconds: Optional[int] = None,
    route_fn: Optional[Callable[..., Any]] = None,
    key_resolver: Optional[Callable[[int], tuple[Optional[str], str]]] = None,
    notifier: Optional[Callable[[str], bool]] = None,
) -> Dict[str, Any]:
    """Correctness floor: poll connected accounts every ``GMAIL_POLL_INTERVAL_SECONDS``
    through the exact same ``sync_user_gmail`` path as push."""
    now_dt = _utcnow(now)
    interval = interval_seconds if interval_seconds is not None else get_poll_interval_seconds()
    client = client or build_default_client()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT t.user_id, s.last_poll_at
        FROM user_oauth_tokens t
        LEFT JOIN gmail_sync_state s ON s.user_id = t.user_id
        WHERE t.provider = 'google_gmail'
        """
    )
    rows = cur.fetchall()
    polled = failed = skipped = 0
    for user_id, last_poll_at in rows:
        last_dt = _parse_iso(last_poll_at)
        if last_dt is not None and (now_dt - last_dt).total_seconds() < interval:
            skipped += 1
            continue
        polled += 1
        try:
            sync_user_gmail(
                conn,
                int(user_id),
                trigger="poll",
                client=client,
                oauth_config=oauth_config,
                now=now_dt,
                route_fn=route_fn,
                key_resolver=key_resolver,
                notifier=notifier,
            )
        except GmailSyncError as exc:
            failed += 1
            _structured_error("gmail_poll_failed", user_id=int(user_id), error_code=exc.error_code)
        except Exception as exc:
            failed += 1
            _structured_error("gmail_poll_failed", user_id=int(user_id), error_code=type(exc).__name__)
    return {"checked": len(rows), "polled": polled, "skipped": skipped, "failed": failed}


# --------------------------------------------------------------------------- #
# Status
# --------------------------------------------------------------------------- #
def build_gmail_status(conn: Any, user_id: int, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return tenant-scoped Gmail connection, sync health, watch, and queue state."""
    user_id = int(user_id)
    now_dt = _utcnow(now)
    token = _token_row(conn, user_id)
    state = _state_row(conn, user_id)
    connected = token is not None

    if connected:
        health_state = str((state or {}).get("health_state") or "connected")
        if health_state not in ("connected", "error", "needs_reconnect"):
            health_state = "connected"
        health_reason = (state or {}).get("health_reason") or (state or {}).get("watch_error")
    elif state and (state.get("health_state") == "needs_reconnect" or state.get("last_error_code") == "invalid_grant"):
        health_state = "needs_reconnect"
        health_reason = state.get("health_reason") or "Gmail access was revoked or expired. Reconnect Gmail."
    elif state and state.get("health_state") == "error":
        health_state = "error"
        health_reason = state.get("health_reason") or state.get("last_error")
    else:
        health_state = "disconnected"
        health_reason = None

    watch_exp = _parse_iso((state or {}).get("watch_expiration"))
    topic_configured = bool(get_pubsub_topic())
    watch_error = (state or {}).get("watch_error")
    watch_active = bool(connected and watch_exp and watch_exp > now_dt and not watch_error)
    if watch_error:
        watch_status = "error"
    elif watch_active:
        watch_status = "active"
    elif not topic_configured:
        watch_status = "not_configured"
    else:
        watch_status = "inactive"

    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*), SUM(CASE WHEN priority = 'important' THEN 1 ELSE 0 END) FROM email_review_queue WHERE user_id = ? AND review_state = 'PENDING'",
        (user_id,),
    )
    count_row = cur.fetchone()
    pending_count = int(count_row[0] or 0) if count_row else 0
    important_count = int(count_row[1] or 0) if count_row and count_row[1] is not None else 0

    last_synced_at = token[3] if token and token[3] else (state or {}).get("last_sync_at")
    return {
        "connected": connected,
        "email": (token[0] if token else (state or {}).get("email_address")),
        "last_synced_at": last_synced_at,
        "sync_health": health_state,
        "sync_health_reason": health_reason,
        "last_error": (state or {}).get("last_error"),
        "last_error_code": (state or {}).get("last_error_code"),
        "last_sync_status": (state or {}).get("last_sync_status"),
        "last_resync_at": (state or {}).get("last_resync_at"),
        "watch": {
            "status": watch_status,
            "active": watch_active,
            "expiration": (state or {}).get("watch_expiration"),
            "error": watch_error,
            "topic_configured": topic_configured,
            "last_attempt_at": (state or {}).get("last_watch_attempt_at"),
        },
        "polling": {
            "interval_seconds": get_poll_interval_seconds(),
            "interval_minutes": max(1, get_poll_interval_seconds() // 60),
            "last_poll_at": (state or {}).get("last_poll_at"),
        },
        "pending_review_count": pending_count,
        "important_review_count": important_count,
    }

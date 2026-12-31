"""Inbound forwarding email integration and HMAC-verified webhook router.

Allows candidates to forward job emails to a private per-user address
(``inbox+<token>@saarathi.dev``) without granting Google OAuth access.
Incoming webhooks are authenticated via HMAC-SHA256 using
``INBOUND_EMAIL_WEBHOOK_SECRET`` and routed into the existing email review queue
using the shared Gmail classifier and matching helpers.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status

from src.core.logger import get_logger
from src.dashboard.routers.auth import require_authenticated_user
from src.db.database import (
    get_db_connection,
    get_or_create_inbound_token,
    get_user_by_inbound_token,
    rotate_inbound_token,
)
from src.integrations.gmail_classifier import (
    EVENT_LABELS,
    EVENT_STATUS,
    IMPORTANT_EVENTS,
    LEGACY_RAW_CATEGORY,
    LOW_PRIORITY_EVENTS,
    classify_email,
)
from src.integrations.gmail_prefilter import clean_email_body
from src.integrations.gmail_service import (
    _insert_processed,
    _insert_review_item,
    load_user_applications,
    match_application,
)

logger = get_logger(__name__)

router = APIRouter(tags=["inbound-email"])

_INBOUND_DOMAIN = "saarathi.dev"
_TOKEN_RE = re.compile(r"inbox\+([a-zA-Z0-9_-]+)@", re.IGNORECASE)


def _webhook_secret() -> str:
    return os.environ.get("INBOUND_EMAIL_WEBHOOK_SECRET", "").strip()


def _format_address(token: str) -> str:
    return f"inbox+{token}@{_INBOUND_DOMAIN}"


def _build_status_payload(token: str) -> Dict[str, Any]:
    return {
        "address": _format_address(token),
        "token_prefix": token[:8],
        "configured": bool(_webhook_secret()),
    }


def _verify_hmac_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    sig = (signature_header or "").strip()
    if not sig:
        return False
    if sig.lower().startswith("sha256="):
        sig = sig[7:].strip()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.lower(), sig.lower())


def _extract_recipient_candidates(payload: Dict[str, Any]) -> List[str]:
    candidates: List[str] = []
    for key in ("to", "recipient", "delivered_to", "to_email"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val)
        elif isinstance(val, list):
            candidates.extend(str(item) for item in val if item)
    envelope = payload.get("envelope")
    if isinstance(envelope, dict):
        env_to = envelope.get("to")
        if isinstance(env_to, str) and env_to.strip():
            candidates.append(env_to)
        elif isinstance(env_to, list):
            candidates.extend(str(item) for item in env_to if item)
    return candidates


def _extract_inbound_token(payload: Dict[str, Any]) -> Optional[str]:
    for candidate in _extract_recipient_candidates(payload):
        match = _TOKEN_RE.search(candidate)
        if match:
            return match.group(1).strip()
    return None


def _extract_clean_body(payload: Dict[str, Any]) -> str:
    for key in ("text", "body_text", "plain", "body"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return clean_email_body(val, is_html=False)
    for key in ("html", "body_html"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return clean_email_body(val, is_html=True)
    return ""


@router.get("/api/integrations/inbound")
def get_inbound_status(current_user: dict = Depends(require_authenticated_user)):
    """Return the authenticated user's unique inbound forwarding address."""
    user_id = int(current_user["id"])
    with get_db_connection() as conn:
        token = get_or_create_inbound_token(user_id, conn=conn)
    return _build_status_payload(token)


@router.post("/api/integrations/inbound/rotate")
def rotate_inbound_address(current_user: dict = Depends(require_authenticated_user)):
    """Rotate the authenticated user's inbound forwarding address."""
    user_id = int(current_user["id"])
    with get_db_connection() as conn:
        token = rotate_inbound_token(user_id, conn=conn)
    return _build_status_payload(token)


@router.post("/api/webhooks/inbound-email")
async def inbound_email_webhook(request: Request):
    """Receive HMAC-signed forwarded emails and queue them for human review."""
    secret = _webhook_secret()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Inbound email webhook is not configured.",
        )

    raw_body = await request.body()
    signature = (
        request.headers.get("X-Saarathi-Signature")
        or request.headers.get("X-Webhook-Signature")
        or ""
    )
    if not _verify_hmac_signature(raw_body, signature, secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook signature.",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload.",
        ) from exc

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook payload must be a JSON object.",
        )

    token = _extract_inbound_token(payload)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inbound forwarding token not found.",
        )

    with get_db_connection() as conn:
        user = get_user_by_inbound_token(token, conn=conn)
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Inbound forwarding token not found.",
            )
        user_id = int(user["id"])

        now_iso = datetime.now(timezone.utc).isoformat()
        raw_message_id = str(
            payload.get("message_id")
            or payload.get("Message-ID")
            or payload.get("id")
            or f"inbound-{uuid.uuid4().hex}"
        ).strip()
        sender = str(payload.get("from") or payload.get("sender") or "").strip()
        subject = str(payload.get("subject") or "").strip()
        received_at = str(payload.get("date") or payload.get("received_at") or now_iso).strip()
        clean_body = _extract_clean_body(payload)

        message: Dict[str, Any] = {
            "gmail_message_id": raw_message_id,
            "rfc_message_id": raw_message_id,
            "gmail_thread_id": str(payload.get("thread_id") or "").strip() or None,
            "sender": sender,
            "reply_to": str(payload.get("reply_to") or "").strip(),
            "subject": subject,
            "received_at": received_at,
            "clean_body": clean_body,
        }

        result = classify_email(message, user_id=user_id)
        classification_status = "classified" if result.classified else "unclassified"

        inserted, processed_id = _insert_processed(
            conn,
            user_id=user_id,
            message=message,
            pre_filter_result="KEPT",
            pre_filter_reason="inbound_forward",
            event_type=result.event_type,
            classification_status=classification_status,
            classification_reason=result.reason,
        )
        if not inserted or processed_id is None:
            conn.commit()
            return {"ok": True, "queued": False, "duplicate": True, "review_id": None}

        applications = load_user_applications(conn, user_id)
        app_id, match_basis, match_confidence = match_application(message, result, applications)
        event_type = result.event_type if result.classified else None
        priority = (
            "important"
            if event_type in IMPORTANT_EVENTS
            else ("low" if event_type in LOW_PRIORITY_EVENTS else "normal")
        )
        queue_item = {
            "application_id": app_id,
            "raw_category": LEGACY_RAW_CATEGORY.get(event_type or "", "UNCLASSIFIED"),
            "suggested_status": EVENT_STATUS.get(event_type) if event_type else None,
            "confidence": result.confidence if result.classified else 0.0,
            "extracted_company": result.company,
            "extracted_role": result.role,
            "reason": (
                result.reason
                if not result.classified
                else (result.action or EVENT_LABELS.get(event_type or "", "Job mail"))
            ),
            "evidence_quote": result.evidence_quote if result.classified else None,
            "event_type": event_type,
            "action": result.action,
            "deadline": result.deadline,
            "match_confidence": match_confidence,
            "match_basis": match_basis,
            "classification_status": classification_status,
            "unclassified_reason": result.reason if not result.classified else None,
            "priority": priority,
            "notified_at": now_iso if priority == "important" else None,
        }
        created, review_id = _insert_review_item(
            conn,
            user_id=user_id,
            processed_email_id=processed_id,
            item=queue_item,
        )
        conn.commit()
        logger.info(
            json.dumps(
                {
                    "event": "inbound_email_queued",
                    "user_id": user_id,
                    "review_id": review_id,
                    "classification_status": classification_status,
                    "event_type": event_type or "unclassified",
                },
                sort_keys=True,
            )
        )
        return {
            "ok": True,
            "queued": bool(created),
            "duplicate": False,
            "review_id": review_id,
        }

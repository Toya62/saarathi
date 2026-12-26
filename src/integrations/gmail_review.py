"""Review queue API logic for Gmail application events.

Phase 1 never writes application status automatically. All events wait in the
review queue; only an explicit, tenant-checked Confirm changes status/timeline.
Dismiss is terminal and the same message never appears again because processed
message keys and queue rows are unique per user.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from src.core.logger import get_logger
from src.integrations.gmail_classifier import (
    EVENT_LABELS,
    EVENT_STATUS,
    EVENT_TYPES,
    LOW_CONFIDENCE_THRESHOLD,
)
from src.integrations.gmail_service import load_user_applications

logger = get_logger(__name__)

_VALID_STATES = {"PENDING", "APPROVED", "DISMISSED", "ALL"}

_LEGACY_EVENT_FROM_RAW = {
    "INTERVIEWED": "interview_invite",
    "REJECTED": "rejection",
    "ACTION_REQUIRED": "action_required",
    "ACKNOWLEDGED": "confirmation",
    "DEADLINE": "deadline",
    "OTHER_JOB_MAIL": "other_job_mail",
    "IGNORE": "not_job_mail",
}


class ReviewError(Exception):
    def __init__(self, message: str, *, status_code: int = 400, code: str = "review_error") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def resolve_event_type(raw_event_type: Optional[str], raw_category: Optional[str]) -> Optional[str]:
    """Return a Phase 1 event type for new rows and legacy prototypes."""
    ev = (raw_event_type or "").strip().lower()
    if ev in EVENT_TYPES:
        return ev
    if ev in ("", "unclassified", "none", "null"):
        cat = (raw_category or "").strip().upper()
        return _LEGACY_EVENT_FROM_RAW.get(cat, None)
    return None


def _event_label(event_type: Optional[str], raw_category: Optional[str], classification_status: str) -> str:
    if classification_status == "unclassified" or not event_type:
        return "Unclassified"
    if event_type in EVENT_LABELS:
        return EVENT_LABELS[event_type]
    raw = (raw_category or "").strip().replace("_", " ").title()
    return raw or "Job mail"


def _row_value(row: Any, idx: int) -> Any:
    try:
        return row[idx]
    except (IndexError, TypeError):
        return None


def list_review_items(conn: Any, user_id: int, state: str = "PENDING") -> Dict[str, Any]:
    user_id = int(user_id)
    state_upper = (state or "PENDING").strip().upper()
    if state_upper not in _VALID_STATES:
        raise ReviewError("Unknown review state.", status_code=400, code="invalid_state")
    cur = conn.cursor()
    where_state = "" if state_upper == "ALL" else " AND q.review_state = ?"
    params: Tuple[Any, ...] = (user_id,) if state_upper == "ALL" else (user_id, state_upper)
    cur.execute(
        f"""
        SELECT q.id, q.application_id, q.raw_category, q.suggested_status, q.confidence,
               q.extracted_company, q.extracted_role, q.reason, q.email_snippet, q.review_state,
               q.created_at, pe.sender, pe.subject, pe.received_at, pe.gmail_message_id,
               j.company, j.title, a.status,
               q.event_type, q.action, q.deadline, q.evidence_quote, q.match_confidence,
               q.match_basis, q.classification_status, q.unclassified_reason, q.priority,
               q.notified_at, q.notification_error, q.resolved_at
        FROM email_review_queue q
        JOIN processed_emails pe ON q.processed_email_id = pe.id AND pe.user_id = q.user_id
        LEFT JOIN applications a ON q.application_id = a.id AND a.user_id = q.user_id
        LEFT JOIN jobs j ON a.job_id = j.id
        WHERE q.user_id = ?{where_state}
        ORDER BY
            CASE q.priority WHEN 'important' THEN 0 WHEN 'low' THEN 2 ELSE 1 END,
            q.id DESC
        """,
        params,
    )
    items: List[Dict[str, Any]] = []
    for row in cur.fetchall():
        raw_cat = _row_value(row, 2)
        stored_event_type = _row_value(row, 18)
        event_type = resolve_event_type(stored_event_type, raw_cat)
        classification_status = _row_value(row, 24) or ("classified" if event_type else "unclassified")
        if stored_event_type in (None, "", "unclassified") and raw_cat:
            classification_status = "unclassified" if event_type is None else "classified"
        confidence = float(_row_value(row, 4) or 0.0)
        low_confidence = bool(
            classification_status == "classified"
            and event_type
            and event_type != "not_job_mail"
            and confidence < LOW_CONFIDENCE_THRESHOLD
        )
        requires_app = event_type in ("interview_invite", "rejection") or (
            not stored_event_type and str(raw_cat or "").upper() in ("INTERVIEWED", "REJECTED")
        )
        evidence = _row_value(row, 21) or _row_value(row, 8)
        priority = _row_value(row, 26) or ("important" if event_type in ("interview_invite", "rejection", "action_required", "deadline") else "normal")
        items.append(
            {
                "id": int(_row_value(row, 0)),
                "application_id": _row_value(row, 1),
                "raw_category": raw_cat,
                "suggested_status": _row_value(row, 3),
                "confidence": confidence,
                "extracted_company": _row_value(row, 5),
                "extracted_role": _row_value(row, 6),
                "reason": _row_value(row, 7),
                "email_snippet": _row_value(row, 8),
                "review_state": _row_value(row, 9),
                "created_at": _row_value(row, 10),
                "sender": _row_value(row, 11),
                "subject": _row_value(row, 12),
                "received_at": _row_value(row, 13),
                "gmail_message_id": _row_value(row, 14),
                "matched_company": _row_value(row, 15),
                "matched_role": _row_value(row, 16),
                "current_status": _row_value(row, 17),
                "event_type": event_type,
                "type_label": _event_label(event_type, raw_cat, classification_status),
                "action": _row_value(row, 19),
                "deadline": _row_value(row, 20),
                "evidence_quote": evidence,
                "match_confidence": float(_row_value(row, 22) or 0.0),
                "match_basis": _row_value(row, 23),
                "classification_status": classification_status,
                "unclassified_reason": _row_value(row, 25),
                "priority": priority,
                "low_confidence": low_confidence,
                "requires_application": requires_app,
                "notified_at": _row_value(row, 27),
                "notification_error": _row_value(row, 28),
                "resolved_at": _row_value(row, 29),
            }
        )

    apps = [
        {
            "id": app["application_id"],
            "company": app["company"],
            "role": app["title"],
            "status": app["status"],
        }
        for app in load_user_applications(conn, user_id)
    ]
    pending_count = sum(1 for item in items if item["review_state"] == "PENDING") if state_upper == "ALL" else len(items)
    important_count = sum(1 for item in items if item["review_state"] == "PENDING" and item["priority"] == "important")
    return {
        "items": items,
        "applications": apps,
        "pending_count": pending_count,
        "important_count": important_count,
    }


def _load_review_row(conn: Any, user_id: int, review_id: int) -> Optional[Dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        """
        SELECT q.id, q.application_id, q.raw_category, q.suggested_status, q.reason,
               q.review_state, q.event_type, q.action, q.deadline, q.evidence_quote,
               q.extracted_company, q.extracted_role, q.confidence, q.classification_status,
               pe.received_at, pe.subject
        FROM email_review_queue q
        JOIN processed_emails pe ON q.processed_email_id = pe.id AND pe.user_id = q.user_id
        WHERE q.id = ? AND q.user_id = ?
        LIMIT 1
        """,
        (int(review_id), int(user_id)),
    )
    row = cur.fetchone()
    if not row:
        return None
    keys = (
        "id",
        "application_id",
        "raw_category",
        "suggested_status",
        "reason",
        "review_state",
        "event_type",
        "action",
        "deadline",
        "evidence_quote",
        "extracted_company",
        "extracted_role",
        "confidence",
        "classification_status",
        "received_at",
        "subject",
    )
    return {k: row[i] for i, k in enumerate(keys)}


def _follow_up_date(deadline: Optional[str], today: str) -> str:
    text = (deadline or "").strip()
    match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if match:
        return match.group(1)
    return today


def _append_note(existing: Optional[str], line: str) -> str:
    base = (existing or "").strip()
    if line in base:
        return base
    return f"{base}\n{line}".strip() if base else line


def confirm_review_item(
    conn: Any,
    user_id: int,
    review_id: int,
    *,
    application_id: Optional[int] = None,
    application_id_provided: bool = False,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Confirm one review item and apply its status/timeline update.

    Only an explicit call changes an application. An optional ``application_id``
    lets the user change the matched application before confirming.
    """
    user_id = int(user_id)
    row = _load_review_row(conn, user_id, int(review_id))
    if row is None:
        raise ReviewError("Review item not found.", status_code=404, code="not_found")
    if row["review_state"] != "PENDING":
        raise ReviewError(f"Review item is already {row['review_state']}.", status_code=409, code="already_resolved")

    stored_event_type = (row.get("event_type") or "").strip().lower()
    event_type = resolve_event_type(stored_event_type, row.get("raw_category"))
    classification_status = row.get("classification_status") or ("classified" if event_type else "unclassified")
    if not stored_event_type and classification_status == "unclassified":
        event_type = None
    raw_cat = str(row.get("raw_category") or "").upper()
    target_app_id = application_id if application_id_provided else row.get("application_id")
    if target_app_id is not None:
        try:
            target_app_id = int(target_app_id)
        except (TypeError, ValueError):
            raise ReviewError("Select a valid application.", status_code=400, code="invalid_application") from None

    requires_app = event_type in ("interview_invite", "rejection") or (
        not stored_event_type and raw_cat in ("INTERVIEWED", "REJECTED")
    )
    if requires_app and target_app_id is None:
        raise ReviewError(
            "Select an application before confirming this update.",
            status_code=400,
            code="application_required",
        )

    app_row = None
    cur = conn.cursor()
    if target_app_id is not None:
        cur.execute(
            "SELECT id, status, notes FROM applications WHERE id = ? AND user_id = ? LIMIT 1",
            (target_app_id, user_id),
        )
        app_row = cur.fetchone()
        if not app_row:
            raise ReviewError("Selected application was not found.", status_code=404, code="application_not_found")

    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    now_iso = now_dt.isoformat()
    today = now_dt.strftime("%Y-%m-%d")

    new_status: Optional[str] = None
    # Legacy prototype rows used the "Interviewed" spelling. Preserve that
    # compatibility only when the Phase 1 event_type column is empty.
    if not stored_event_type and raw_cat == "INTERVIEWED":
        new_status = "Interviewed"
    elif not stored_event_type and raw_cat == "REJECTED":
        new_status = "Rejected"
    elif event_type == "interview_invite":
        new_status = "Interview"
    elif event_type == "rejection":
        new_status = "Rejected"
    elif event_type in EVENT_TYPES:
        new_status = EVENT_STATUS.get(event_type)
    else:
        new_status = row.get("suggested_status")

    label = _event_label(event_type, row.get("raw_category"), classification_status)
    reason_text = (row.get("reason") or "").strip()
    evidence = (row.get("evidence_quote") or row.get("subject") or "").strip()
    summary = reason_text or label
    if event_type in ("action_required", "deadline") or raw_cat == "ACTION_REQUIRED":
        note_prefix = "Gmail Action"
    else:
        note_prefix = "Gmail"
    note_line = f"[{today} {note_prefix}] {reason_text or label}".strip()
    timeline_added = False
    applied_status: Optional[str] = None

    if app_row is not None:
        existing_notes = app_row[2] or ""
        updated_notes = _append_note(existing_notes, note_line)
        if new_status:
            cur.execute(
                "UPDATE applications SET status = ?, notes = ? WHERE id = ? AND user_id = ?",
                (new_status, updated_notes, target_app_id, user_id),
            )
            applied_status = new_status
        elif event_type in ("action_required", "deadline") or raw_cat == "ACTION_REQUIRED":
            follow_up = _follow_up_date(row.get("deadline"), today)
            cur.execute(
                "UPDATE applications SET notes = ?, follow_up_at = ? WHERE id = ? AND user_id = ?",
                (updated_notes, follow_up, target_app_id, user_id),
            )
        elif event_type == "confirmation":
            # Confirmations are timeline-only: never change status.
            cur.execute(
                "UPDATE applications SET notes = ? WHERE id = ? AND user_id = ?",
                (updated_notes, target_app_id, user_id),
            )
        else:
            cur.execute(
                "UPDATE applications SET notes = ? WHERE id = ? AND user_id = ?",
                (updated_notes, target_app_id, user_id),
            )

        cur.execute(
            """
            INSERT OR IGNORE INTO application_timeline
                (user_id, application_id, review_id, event_type, summary, evidence_quote, deadline, occurred_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                target_app_id,
                int(review_id),
                event_type or "unclassified",
                summary,
                evidence[:500] if evidence else None,
                row.get("deadline"),
                row.get("received_at") or now_iso,
                now_iso,
            ),
        )
        timeline_added = cur.rowcount > 0

    cur.execute(
        """
        UPDATE email_review_queue
        SET review_state = 'APPROVED', application_id = ?, resolved_at = ?
        WHERE id = ? AND user_id = ? AND review_state = 'PENDING'
        """,
        (target_app_id, now_iso, int(review_id), user_id),
    )
    if cur.rowcount <= 0:
        conn.rollback()
        raise ReviewError("Review item was already resolved.", status_code=409, code="already_resolved")
    conn.commit()
    logger.info(
        json.dumps(
            {
                "event": "gmail_review_confirmed",
                "user_id": user_id,
                "review_id": int(review_id),
                "application_id": target_app_id,
                "event_type": event_type or "unclassified",
                "applied_status": applied_status,
                "timeline_added": timeline_added,
            },
            sort_keys=True,
        )
    )
    return {
        "confirmed": True,
        "approved": True,
        "review_id": int(review_id),
        "application_id": target_app_id,
        "applied_status": applied_status,
        "timeline_added": timeline_added,
    }


def dismiss_review_item(
    conn: Any,
    user_id: int,
    review_id: int,
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Dismiss one review item. Dismissed items are terminal and never reappear."""
    user_id = int(user_id)
    cur = conn.cursor()
    cur.execute(
        "SELECT review_state FROM email_review_queue WHERE id = ? AND user_id = ? LIMIT 1",
        (int(review_id), user_id),
    )
    row = cur.fetchone()
    if not row:
        raise ReviewError("Review item not found.", status_code=404, code="not_found")
    state = str(row[0] or "")
    if state == "DISMISSED":
        return {"dismissed": True, "review_id": int(review_id)}
    if state != "PENDING":
        raise ReviewError(f"Review item is already {state}.", status_code=409, code="already_resolved")
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    cur.execute(
        """
        UPDATE email_review_queue
        SET review_state = 'DISMISSED', resolved_at = ?
        WHERE id = ? AND user_id = ? AND review_state = 'PENDING'
        """,
        (now_dt.isoformat(), int(review_id), user_id),
    )
    conn.commit()
    logger.info(
        json.dumps(
            {"event": "gmail_review_dismissed", "user_id": user_id, "review_id": int(review_id)},
            sort_keys=True,
        )
    )
    return {"dismissed": True, "review_id": int(review_id)}

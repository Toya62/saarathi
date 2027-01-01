"""Strict AI classification for Gmail application mail.

Classification uses the user's own Gemini key (BYOK) only through the existing
AI router. It reads the full cleaned body, never the subject or snippet alone.
Invalid JSON/schema gets one retry, then the message is queued as unclassified
with a visible reason. No full body is persisted.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from src.ai.router import resolve_gemini_key, route_ai_evaluation

EVENT_TYPES = (
    "interview_invite",
    "rejection",
    "action_required",
    "confirmation",
    "deadline",
    "other_job_mail",
    "not_job_mail",
)

IMPORTANT_EVENTS = frozenset({"interview_invite", "rejection", "action_required", "deadline"})
LOW_PRIORITY_EVENTS = frozenset({"confirmation", "other_job_mail"})
LOW_CONFIDENCE_THRESHOLD = 0.7
MAX_EVIDENCE_QUOTE_CHARS = 500

EVENT_LABELS = {
    "interview_invite": "Interview invite",
    "rejection": "Rejection",
    "action_required": "Action needed",
    "deadline": "Deadline",
    "confirmation": "Confirmation",
    "other_job_mail": "Other job mail",
    "not_job_mail": "Not job mail",
    "unclassified": "Unclassified",
}

EVENT_STATUS = {
    "interview_invite": "Interview",
    "rejection": "Rejected",
}

# Legacy raw_category values keep older code paths (including Ghosted) readable.
LEGACY_RAW_CATEGORY = {
    "interview_invite": "INTERVIEWED",
    "rejection": "REJECTED",
    "action_required": "ACTION_REQUIRED",
    "deadline": "DEADLINE",
    "confirmation": "ACKNOWLEDGED",
    "other_job_mail": "OTHER_JOB_MAIL",
    "not_job_mail": "IGNORE",
}

_CLASSIFIER_SYSTEM_PROMPT = """You classify incoming job-application emails for a candidate's application tracker.

Read the FULL EMAIL BODY carefully. Never classify from the subject line or snippet alone:
a rejection email can have a friendly subject such as "Thank you for your application".

Return ONLY a JSON object with this exact schema and no extra keys:
{
  "event_type": "interview_invite | rejection | action_required | confirmation | deadline | other_job_mail | not_job_mail",
  "company": "string or null",
  "role": "string or null",
  "action": "string or null",
  "deadline": "string or null",
  "confidence": 0.0,
  "evidence_quote": "short quote from the email body"
}

Definitions:
- interview_invite: invites the candidate to an interview, screening call, technical call, or scheduling step.
- rejection: declines or rejects the application (for example Absage, leider, other candidates, not moving forward).
- action_required: asks the candidate to send missing documents, salary expectations, availability, or similar next steps without an interview invite.
- confirmation: confirms receipt of the application without a next-step request.
- deadline: states a submission, response, or document deadline as the main point of the email.
- other_job_mail: other mail about a real job application that does not fit the types above.
- not_job_mail: newsletters, alerts, marketing, or unrelated mail.

Rules:
- company and role: copy the names from the email when present; otherwise null.
- action: a short imperative summary if the email asks the candidate to do something, otherwise null.
- deadline: ONLY when the email explicitly states a date or deadline. Never infer a date. Otherwise null.
- confidence: number from 0.0 to 1.0. Use a lower value when the body is ambiguous.
- evidence_quote: an exact short quote (at most 300 characters) copied from the email body that supports event_type.
"""


class ClassificationValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ClassificationResult:
    event_type: Optional[str]
    company: Optional[str] = None
    role: Optional[str] = None
    action: Optional[str] = None
    deadline: Optional[str] = None
    confidence: float = 0.0
    evidence_quote: Optional[str] = None
    status: str = "unclassified"
    reason: Optional[str] = None
    ai_failed: bool = False
    attempts: int = 0

    @property
    def classified(self) -> bool:
        return self.status == "classified" and self.event_type in EVENT_TYPES

    @property
    def low_confidence(self) -> bool:
        return self.classified and self.confidence < LOW_CONFIDENCE_THRESHOLD

    @property
    def priority(self) -> str:
        if self.event_type in IMPORTANT_EVENTS and self.classified:
            return "important"
        if self.event_type in LOW_PRIORITY_EVENTS:
            return "low"
        return "normal"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_type": self.event_type,
            "company": self.company,
            "role": self.role,
            "action": self.action,
            "deadline": self.deadline,
            "confidence": self.confidence,
            "evidence_quote": self.evidence_quote,
            "status": self.status,
            "reason": self.reason,
            "ai_failed": self.ai_failed,
            "attempts": self.attempts,
        }


def _clean_optional_text(value: Any, field: str, max_len: int = 300) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ClassificationValidationError("invalid_schema", f"{field} must be a string or null.")
    text = value.strip()
    if not text:
        return None
    return text[:max_len]


def validate_classification_payload(raw: Any) -> Dict[str, Any]:
    """Validate the strict classifier response and normalize it.

    Raises :class:`ClassificationValidationError` with a stable code.
    """
    if not isinstance(raw, dict):
        raise ClassificationValidationError("invalid_json", "AI response was not a JSON object.")
    allowed = {"event_type", "company", "role", "action", "deadline", "confidence", "evidence_quote"}
    extra = sorted(set(raw.keys()) - allowed)
    if extra:
        raise ClassificationValidationError("unexpected_fields", f"AI response had unexpected fields: {', '.join(extra)}")
    event_type = raw.get("event_type")
    if not isinstance(event_type, str) or event_type.strip() not in EVENT_TYPES:
        raise ClassificationValidationError("invalid_event_type", "AI response used an unknown event_type.")
    event_type = event_type.strip()

    confidence = raw.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise ClassificationValidationError("invalid_confidence", "confidence must be a number between 0 and 1.")
    confidence_float = float(confidence)
    if not math.isfinite(confidence_float) or not 0.0 <= confidence_float <= 1.0:
        raise ClassificationValidationError("invalid_confidence", "confidence must be between 0 and 1.")

    evidence = raw.get("evidence_quote")
    if not isinstance(evidence, str) or not evidence.strip():
        raise ClassificationValidationError("missing_evidence", "evidence_quote must be a non-empty string.")
    evidence = evidence.strip()[:MAX_EVIDENCE_QUOTE_CHARS]

    company = _clean_optional_text(raw.get("company"), "company", 200)
    role = _clean_optional_text(raw.get("role"), "role", 200)
    action = _clean_optional_text(raw.get("action"), "action", 500)
    deadline = _clean_optional_text(raw.get("deadline"), "deadline", 200)

    return {
        "event_type": event_type,
        "company": company,
        "role": role,
        "action": action,
        "deadline": deadline,
        "confidence": confidence_float,
        "evidence_quote": evidence,
    }


def _build_user_prompt(message: Dict[str, Any], retry_note: Optional[str] = None) -> str:
    sender = str(message.get("sender") or "")
    subject = str(message.get("subject") or "")
    body = str(message.get("clean_body") or "")[:20000]
    prompt = (
        f"Sender: {sender}\n"
        f"Subject: {subject}\n\n"
        f"Full email body:\n{body}\n\n"
        "Use the full email body above, not the subject line alone. "
        "Return only the JSON object."
    )
    if retry_note:
        prompt += f"\n\nPrevious attempt failed validation: {retry_note}. Return valid JSON matching the schema."
    return prompt


def _user_allows_managed_gemini(user_id: int) -> bool:
    """Return True for Pro or admin users who may use the server Gemini key."""
    if not os.getenv("GEMINI_API_KEY", "").strip():
        return False
    try:
        from src.db.database import get_db_connection

        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT role, tier FROM users WHERE id = ?", (int(user_id),))
            row = cur.fetchone()
        finally:
            conn.close()
        if not row:
            return False
        role = str(row[0] or "").strip().lower()
        tier = str(row[1] or "").strip().lower()
        return tier == "pro" or role == "admin"
    except Exception:
        return False


def classify_email(
    message: Dict[str, Any],
    *,
    user_id: int,
    route_fn: Optional[Callable[..., Any]] = None,
    key_resolver: Optional[Callable[[int], tuple[Optional[str], str]]] = None,
) -> ClassificationResult:
    """Classify one prefiltered message using BYOK Gemini, or managed key for Pro/admin.

    Reads the full cleaned body. Retries once on invalid JSON/schema or provider
    error; after that returns an unclassified result with a visible reason.
    Free users without a BYOK key never consume the shared server key.
    """
    body = str(message.get("clean_body") or "").strip()
    if not body:
        return ClassificationResult(
            event_type=None,
            status="unclassified",
            reason="Email body is empty. Saarathi does not classify from the subject line alone.",
            ai_failed=False,
        )

    resolver = key_resolver or resolve_gemini_key
    try:
        key, origin = resolver(int(user_id))
    except Exception:
        key, origin = None, "unavailable"
    use_byok_only = True
    if not key or origin != "byok":
        if _user_allows_managed_gemini(int(user_id)):
            use_byok_only = False
        else:
            return ClassificationResult(
                event_type=None,
                status="unclassified",
                reason="No active personal Gemini key. Add a Gemini key in Settings > AI keys to classify Gmail mail.",
                ai_failed=True,
            )

    route = route_fn or route_ai_evaluation
    last_reason = "AI classification failed."
    for attempt in (1, 2):
        retry_note = last_reason if attempt == 2 else None
        try:
            raw = route(
                _CLASSIFIER_SYSTEM_PROMPT,
                _build_user_prompt(message, retry_note=retry_note),
                user_id=int(user_id),
                task_type="matching",
                byok_only=use_byok_only,
            )
        except Exception as exc:
            last_reason = f"AI request failed ({type(exc).__name__})."
            continue
        if raw is None:
            last_reason = "AI classification returned no usable response. Check your Gemini key or quota."
            continue
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                last_reason = "AI returned invalid JSON."
                continue
        if isinstance(raw, dict):
            # route_ai_evaluation attaches provider metadata for cost tracking;
            # it is not part of the model's JSON schema.
            raw = {k: v for k, v in raw.items() if k != "_ai_provider"}
        try:
            parsed = validate_classification_payload(raw)
        except ClassificationValidationError as exc:
            last_reason = f"AI response failed validation: {exc.message}"
            continue
        return ClassificationResult(
            event_type=parsed["event_type"],
            company=parsed["company"],
            role=parsed["role"],
            action=parsed["action"],
            deadline=parsed["deadline"],
            confidence=parsed["confidence"],
            evidence_quote=parsed["evidence_quote"],
            status="classified",
            reason=None,
            ai_failed=False,
            attempts=attempt,
        )

    return ClassificationResult(
        event_type=None,
        status="unclassified",
        reason=f"{last_reason} The message is in the review queue for manual handling.",
        ai_failed=True,
        attempts=2,
    )

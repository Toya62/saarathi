"""Zero-token Gmail prefilter and clean-body extraction.

Drops promotions, social notifications, bulk mail, and job-alert digests before
any AI call. Keeps application-related messages from known ATS domains,
application correspondents, or EN/DE application keywords. Every keep/drop
decision carries a reason that is stored and logged; drops are never silent.

Full bodies are cleaned in memory for classification only. Saarathi does not
persist full email bodies. The classifier keeps only an evidence quote
(capped at 500 characters); an optional stored excerpt is capped at 2,000
characters if a future feature needs one.
"""

from __future__ import annotations

import html
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Set, Tuple
from urllib.parse import urlparse

from src.core.logger import get_logger

logger = get_logger(__name__)

MAX_CLASSIFY_BODY_CHARS = 20_000
MAX_STORED_EXCERPT_CHARS = 2_000
MAX_EVIDENCE_QUOTE_CHARS = 500

# Required ATS/application domains from the product spec plus existing boards.
ATS_DOMAINS: Set[str] = {
    "personio.de",
    "personio.com",
    "workday.com",
    "myworkdayjobs.com",
    "teamtailor.com",
    "greenhouse.io",
    "lever.co",
    "smartrecruiters.com",
    "recruitee.com",
    "bamboohr.com",
    "join.com",
    "xing.com",
    "linkedin.com",
    "ashbyhq.com",
    "softgarden.io",
    "davinci.de",
    "factorial.app",
    "stepstone.de",
}

# EN/DE application-mail keywords. Order matters for readable reasons.
APPLICATION_KEYWORDS: Tuple[str, ...] = (
    "vorstellungsgespräch",
    "vorstellungsgespraech",
    "candidate home",
    "verify your email",
    "thank you for applying",
    "we received your application",
    "application received",
    "application status",
    "application update",
    "your application",
    "einladung",
    "absage",
    "bewerbung",
    "bewerbungen",
    "beworben",
    "abgelehnt",
    "kennenlernen",
    "gespräch",
    "interview",
    "rejected",
    "rejection",
    "unfortunately",
    "leider",
)

_DIGEST_PATTERNS = re.compile(
    r"(job\s*alerts?|jobs?\s+alert|jobalert|jobs\s+you\s+may\s+like|recommended\s+jobs|"
    r"new\s+jobs\s+for\s+you|weekly\s+digest|daily\s+digest|job\s+digest|job\s+notifications?|"
    r"stellenangebote|stellen\s*alert|stellenalert|suchagent|jobagent|jobs\s+für\s+dich|"
    r"jobangebote|jobs\s+matching\s+your\s+search|top\s+jobs\s+for\s+you|"
    r"new\s+job\s+opportunities|deine\s+jobangebote|job\s+empfehlungen)",
    re.IGNORECASE,
)

# Body-only digest signals. Generic phrases such as "job alerts" can appear in
# the footer of a real LinkedIn/ATS application confirmation, so body matching
# requires a phrase that describes a digest/list itself. Subject matching
# above still catches every variant.
_STRONG_DIGEST_BODY_PATTERNS = re.compile(
    r"(jobs\s+you\s+may\s+like|recommended\s+jobs|new\s+jobs\s+for\s+you|"
    r"weekly\s+digest|daily\s+digest|job\s+digest|stellenangebote|stellen\s*alert|"
    r"stellenalert|suchagent|jobagent|jobs\s+für\s+dich|jobangebote|"
    r"jobs\s+matching\s+your\s+search|top\s+jobs\s+for\s+you|"
    r"new\s+job\s+opportunities|deine\s+jobangebote|job\s+empfehlungen)",
    re.IGNORECASE,
)

# A genuine application confirmation/reply can include a "recommended jobs" or
# "job alerts" footer. Keep it even if the footer matches a digest phrase, as
# long as the body clearly talks about the candidate's own application.
_APPLICATION_SIGNAL_BODY_PATTERNS = re.compile(
    r"(application\s+(was|has\s+been|is)\s+(sent|submitted|received)|"
    r"thank\s+you\s+for\s+applying|thanks\s+for\s+applying|"
    r"we\s+received\s+your\s+application|application\s+received|"
    r"your\s+application\s+(at|for|with|to)\b|"
    r"your\s+application\s+(status|update|was|has|is)\b)",
    re.IGNORECASE,
)

_SOCIAL_PATTERNS = re.compile(
    r"(new\s+connection|connection\s+request|viewed\s+your\s+profile|profile\s+views|"
    r"people\s+viewed\s+your\s+profile|commented\s+on|liked\s+your|started\s+following|"
    r"followers|search\s+appearance|new\s+message\s+from|sent\s+you\s+a\s+message|"
    r"hat\s+Ihnen\s+geschrieben|neue\s+Kontaktanfrage|Profilbesuche)",
    re.IGNORECASE,
)

_PROMO_PATTERNS = re.compile(
    r"(newsletter|webinar|free\s+trial|%\s*off|\bsale\b|discount|coupon|gutschein|rabatt|"
    r"special\s+offer|limited\s+time\s+offer|black\s+friday|cyber\s+monday|"
    r"jetzt\s+sparen|sonderangebot|aktionswoche)",
    re.IGNORECASE,
)

_GENERIC_SOCIAL_DOMAINS = {
    "facebookmail.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "tiktok.com",
}

_DIGEST_SENDERS = {
    "linkedin.com",
    "xing.com",
    "indeed.com",
    "stepstone.de",
    "glassdoor.com",
    "glassdoor.de",
}


@dataclass(frozen=True)
class PrefilterDecision:
    keep: bool
    reason: str
    category: str

    def to_dict(self) -> Dict[str, Any]:
        return {"keep": self.keep, "reason": self.reason, "category": self.category}


def _domain_matches(domain: str, candidate: str) -> bool:
    if not domain or not candidate:
        return False
    return domain == candidate or domain.endswith("." + candidate)


def extract_email_address(value: Optional[str]) -> str:
    """Return a lowercased email address from a header like ``HR <hr@acme.de>``."""
    import email.utils

    _, addr = email.utils.parseaddr(value or "")
    return addr.strip().lower()


def extract_domain(value: Optional[str]) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    if "@" in raw and "://" not in raw:
        return raw.rsplit("@", 1)[1].strip("> ").strip()
    if "://" in raw:
        host = (urlparse(raw).netloc or "").lower().split(":", 1)[0]
        return host[4:] if host.startswith("www.") else host
    return ""


def matches_any_domain(domain: str, candidates: Iterable[str]) -> Optional[str]:
    dom = (domain or "").strip().lower()
    if not dom:
        return None
    for candidate in candidates:
        cand = (candidate or "").strip().lower()
        if cand and _domain_matches(dom, cand):
            return cand
    return None


def clean_email_body(raw_text: str, *, is_html: bool = False, max_chars: int = MAX_CLASSIFY_BODY_CHARS) -> str:
    """Convert an email body to clean plain text and remove quoted replies.

    This runs in memory for prefilter + classification. The result is not
    stored in the database.
    """
    text = raw_text or ""
    if is_html:
        text = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", text)
        text = re.sub(r"(?is)<blockquote[^>]*>.*?</blockquote>", " ", text)
        text = re.sub(r"(?is)<div[^>]*class=[\"'][^\"']*gmail_quote[^\"']*[\"'][^>]*>.*", " ", text)
        text = re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>|</tr>|</h[1-6]>", "\n", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        text = html.unescape(text)

    cleaned_lines = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(">"):
            continue
        if re.match(
            r"^(On .+ wrote:|Am .+ schrieb .+:|-----Original Message-----|Von: .+Gesendet:|\s*From: .+\s*Sent:)",
            stripped,
            re.IGNORECASE,
        ):
            break
        if re.match(r"^--\s*$", stripped):
            break
        cleaned_lines.append(stripped)
    cleaned = re.sub(r"[ \t]+", " ", "\n".join(cleaned_lines)).strip()
    return cleaned[:max_chars]


def _sender_local_part(sender: str) -> str:
    addr = extract_email_address(sender)
    return addr.split("@", 1)[0] if addr else ""


def _has_bulk_headers(headers: Optional[Dict[str, str]]) -> bool:
    if not headers:
        return False
    lowered = {str(k).lower(): str(v).strip().lower() for k, v in headers.items()}
    precedence = lowered.get("precedence", "")
    if precedence in ("bulk", "list", "junk"):
        return True
    if lowered.get("list-unsubscribe"):
        return True
    if lowered.get("list-id"):
        return True
    return False


def prefilter_message(
    message: Dict[str, Any],
    *,
    known_sender_emails: Optional[Set[str]] = None,
    known_sender_domains: Optional[Set[str]] = None,
) -> PrefilterDecision:
    """Deterministically decide whether an email may reach the AI classifier."""
    sender = str(message.get("sender") or "")
    reply_to = str(message.get("reply_to") or "")
    subject = str(message.get("subject") or "")
    body = str(message.get("clean_body") or message.get("body_text") or "")
    label_ids = {str(x).upper() for x in (message.get("label_ids") or [])}
    headers = message.get("headers") or {}

    sender_addr = extract_email_address(sender)
    reply_addr = extract_email_address(reply_to)
    candidate_addrs = {a for a in (sender_addr, reply_addr) if a}
    candidate_domains = {extract_domain(a) for a in candidate_addrs if extract_domain(a)}
    known_emails = {e.lower() for e in (known_sender_emails or set()) if e}
    known_domains = {d.lower() for d in (known_sender_domains or set()) if d}

    # 1. Gmail labels are the strongest promotion/social signal.
    if "SPAM" in label_ids:
        return PrefilterDecision(False, "drop:spam_label", "spam")
    if "TRASH" in label_ids:
        return PrefilterDecision(False, "drop:trash_label", "spam")
    if "CATEGORY_PROMOTIONS" in label_ids:
        return PrefilterDecision(False, "drop:gmail_promotions", "promotion")
    if "CATEGORY_SOCIAL" in label_ids:
        return PrefilterDecision(False, "drop:gmail_social", "social")
    if "CATEGORY_FORUMS" in label_ids:
        return PrefilterDecision(False, "drop:gmail_forums", "bulk")

    # 2. Social notifications (especially from LinkedIn/Xing/Facebook). A
    # LinkedIn application reply does not match these subject patterns.
    if _SOCIAL_PATTERNS.search(subject):
        return PrefilterDecision(False, "drop:social_notification", "social")
    if any(d in _GENERIC_SOCIAL_DOMAINS for d in candidate_domains) and _SOCIAL_PATTERNS.search(body[:1200]):
        return PrefilterDecision(False, "drop:social_notification", "social")

    # 3. Job-alert digests, before ATS allowlisting, so LinkedIn/Xing digests
    # never leak through just because their domain is on the ATS list. Body
    # matching uses strong digest phrases so a genuine application mail with
    # "manage job alerts" in its footer is not dropped.
    subject_digest = _DIGEST_PATTERNS.search(subject)
    body_digest = _STRONG_DIGEST_BODY_PATTERNS.search(body[:1500])
    application_signal = bool(_APPLICATION_SIGNAL_BODY_PATTERNS.search(body[:2500]))
    digest_match = subject_digest or (body_digest if not application_signal else None)
    if digest_match:
        return PrefilterDecision(False, f"drop:job_alert_digest:{digest_match.group(1).lower()[:40]}", "digest")

    # 4. Promotions / marketing.
    promo_match = _PROMO_PATTERNS.search(f"{subject}\n{body[:1800]}")
    if promo_match:
        return PrefilterDecision(False, f"drop:promotion:{promo_match.group(1).lower()[:40]}", "promotion")

    ats_domain = None
    for dom in candidate_domains:
        matched = matches_any_domain(dom, ATS_DOMAINS)
        if matched:
            ats_domain = matched
            break

    known_domain_match = next((dom for dom in known_domains if any(_domain_matches(cd, dom) for cd in candidate_domains)), None)
    known_email_match = any(addr in known_emails for addr in candidate_addrs)

    # 5. Generic bulk headers drop non-ATS/non-application senders. Genuine ATS
    # or known application senders can still carry list headers.
    if _has_bulk_headers(headers) and not (ats_domain or known_domain_match or known_email_match):
        return PrefilterDecision(False, "drop:bulk_headers", "bulk")

    if ats_domain:
        return PrefilterDecision(True, f"keep:ats_domain:{ats_domain}", "ats")
    if known_email_match:
        return PrefilterDecision(True, "keep:known_application_sender", "known_sender")
    if known_domain_match:
        return PrefilterDecision(True, f"keep:known_application_domain:{known_domain_match}", "known_sender")

    lowered = f"{subject}\n{body}".lower()
    for keyword in APPLICATION_KEYWORDS:
        if keyword in lowered:
            return PrefilterDecision(True, f"keep:keyword:{keyword}", "keyword")

    return PrefilterDecision(False, "drop:no_job_application_signal", "no_signal")


def _prefilter_logging_enabled() -> bool:
    explicit = os.environ.get("GMAIL_PREFILTER_LOG", "").strip().lower()
    if explicit in ("1", "true", "yes", "on"):
        return True
    if explicit in ("0", "false", "no", "off"):
        return False
    return os.environ.get("ENV", "development").strip().lower() in ("development", "dev", "local", "test", "testing")


def log_prefilter_decision(decision: PrefilterDecision, message: Dict[str, Any], user_id: Optional[int] = None) -> None:
    """Structured prefilter log. Drops are always logged; keeps log in dev.

    No body text and no credentials are logged.
    """
    event = {
        "event": "gmail_prefilter",
        "action": "keep" if decision.keep else "drop",
        "reason": decision.reason,
        "category": decision.category,
        "user_id": user_id,
        "gmail_message_id": message.get("gmail_message_id") or message.get("id"),
        "sender_domain": extract_domain(message.get("sender")) or extract_domain(message.get("reply_to")),
    }
    line = json.dumps(event, ensure_ascii=False, sort_keys=True)
    if not decision.keep:
        logger.info(line)
    elif _prefilter_logging_enabled():
        logger.info(line)
    else:
        logger.debug(line)

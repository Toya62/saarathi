"""Public warm-ledger legal pages (/privacy and /terms)."""

import html
import os

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["legal"])


def _support_email() -> str:
    raw = os.environ.get("SUPPORT_EMAIL", "").strip()
    return raw if raw else "support@saarathi.invalid"


def _render_legal_page(title: str, active_path: str, body_html: str) -> str:
    escaped_title = html.escape(title)
    privacy_current = ' aria-current="page"' if active_path == "/privacy" else ""
    terms_current = ' aria-current="page"' if active_path == "/terms" else ""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{escaped_title} | Saarathi</title>
  <style>
    :root {{
      --bg: #F5F1E8;
      --surface: #FFFCF5;
      --ink: #1D1A15;
      --muted: #5F584D;
      --border: #DED6C6;
      --accent: #9A3D29;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      font-size: 16px;
      line-height: 1.65;
      -webkit-font-smoothing: antialiased;
    }}
    .shell {{
      max-width: 720px;
      margin: 0 auto;
      padding: 36px 20px 64px;
    }}
    .topbar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      padding-bottom: 18px;
      margin-bottom: 28px;
      border-bottom: 1px solid var(--border);
    }}
    .brand {{
      font-family: Fraunces, Georgia, "Times New Roman", serif;
      font-size: 20px;
      font-weight: 600;
      color: var(--ink);
      text-decoration: none;
      letter-spacing: -0.01em;
    }}
    .nav {{
      display: flex;
      gap: 16px;
      font-size: 14px;
    }}
    .nav a {{
      color: var(--muted);
      text-decoration: none;
      padding-bottom: 2px;
      border-bottom: 1px solid transparent;
    }}
    .nav a:hover,
    .nav a[aria-current="page"] {{
      color: var(--accent);
      border-bottom-color: var(--accent);
    }}
    main {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 32px 28px;
    }}
    h1 {{
      font-family: Fraunces, Georgia, "Times New Roman", serif;
      font-size: 32px;
      font-weight: 600;
      line-height: 1.2;
      margin: 0 0 8px;
      letter-spacing: -0.02em;
    }}
    .updated {{
      color: var(--muted);
      font-size: 13px;
      margin: 0 0 24px;
    }}
    h2 {{
      font-family: Fraunces, Georgia, "Times New Roman", serif;
      font-size: 20px;
      font-weight: 600;
      margin: 28px 0 8px;
      padding-top: 16px;
      border-top: 1px solid var(--border);
    }}
    h2:first-of-type {{
      margin-top: 16px;
    }}
    p, li {{
      margin: 0 0 12px;
      color: var(--ink);
    }}
    ul {{
      padding-left: 20px;
      margin: 0 0 14px;
    }}
    a {{
      color: var(--accent);
      text-decoration: underline;
      text-underline-offset: 2px;
    }}
    footer {{
      margin-top: 24px;
      padding-top: 16px;
      border-top: 1px solid var(--border);
      font-size: 13px;
      color: var(--muted);
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
    }}
    @media (max-width: 600px) {{
      .shell {{ padding: 24px 14px 48px; }}
      main {{ padding: 22px 18px; }}
      h1 {{ font-size: 26px; }}
    }}
  </style>
</head>
<body>
  <div class="shell">
    <header class="topbar">
      <a class="brand" href="/">Saarathi</a>
      <nav class="nav" aria-label="Legal navigation">
        <a href="/privacy"{privacy_current}>Privacy</a>
        <a href="/terms"{terms_current}>Terms</a>
      </nav>
    </header>
    <main>
      {body_html}
    </main>
    <footer>
      <span>Saarathi</span>
      <span><a href="/privacy">Privacy Policy</a> | <a href="/terms">Terms of Service</a></span>
    </footer>
  </div>
</body>
</html>
"""


@router.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
def privacy_policy() -> HTMLResponse:
    """Serve the public Privacy Policy page in Saarathi's warm-ledger theme."""
    contact = html.escape(_support_email())
    body = f"""
      <h1>Privacy Policy</h1>
      <p class="updated">Last updated: December 31, 2026</p>
      <p>Saarathi helps you track job applications, evaluate role fit, and prepare tailored application documents. This notice explains what personal data is processed, how it is isolated, and what rights you hold.</p>

      <h2>1. Data We Collect</h2>
      <ul>
        <li><strong>Account email and credentials:</strong> Your email address, display name, and hashed password (or Google sign-in identifier if you choose OAuth).</li>
        <li><strong>Candidate profile and CV:</strong> Career history, target roles, skills, uploaded resume text, and generated application materials that you save to your workspace.</li>
        <li><strong>Optional job email forwarding and Gmail sync:</strong> Only if you explicitly enable forwarding or connect Gmail OAuth, Saarathi processes relevant job-application messages to update your application status and review queue.</li>
        <li><strong>Operational records:</strong> Scraper run history, usage quotas, and security logs needed to operate the service reliably.</li>
      </ul>

      <h2>2. How We Use Your Data</h2>
      <p>Your data is used strictly to provide the features you request: matching jobs against your profile, drafting tailored CVs and cover letters, tracking application status, and enforcing account limits.</p>
      <p><strong>No selling of personal data:</strong> Saarathi does not sell, rent, or broker your personal data or CV content to third parties or advertisers.</p>

      <h2>3. Tenant Isolation</h2>
      <p>Each user account is isolated by tenant scope. Profiles, uploaded CVs, application documents, review queue items, and run histories are scoped to your account ID so other users cannot access your records.</p>

      <h2>4. Deletion and GDPR / DSGVO Rights</h2>
      <p>Under the GDPR / DSGVO, you may request access to, correction of, export of, or permanent deletion of your personal data at any time. You can also disconnect optional Gmail sync or stop email forwarding at any time to halt further ingestion.</p>
      <p>To exercise these rights or request account deletion, contact <a href="mailto:{contact}">{contact}</a>.</p>

      <h2>5. Contact</h2>
      <p>For privacy questions or data protection requests, email <a href="mailto:{contact}">{contact}</a>.</p>
    """
    return HTMLResponse(content=_render_legal_page("Privacy Policy", "/privacy", body))


@router.get("/terms", response_class=HTMLResponse, include_in_schema=False)
def terms_of_service() -> HTMLResponse:
    """Serve the public Terms of Service page in Saarathi's warm-ledger theme."""
    contact = html.escape(_support_email())
    body = f"""
      <h1>Terms of Service</h1>
      <p class="updated">Last updated: December 31, 2026</p>
      <p>These terms govern your use of Saarathi, a workspace for discovering job listings, tracking applications, and preparing application documents.</p>

      <h2>1. Your Account and Responsibility</h2>
      <p>You are responsible for maintaining the confidentiality of your login credentials and for verifying any job listing, deadline, CV, or cover letter before submitting it to an employer.</p>

      <h2>2. Acceptable Use</h2>
      <ul>
        <li>Do not attempt to access another user's tenant-scoped data, documents, or logs.</li>
        <li>Do not abuse scraping, AI generation, or email-sync endpoints beyond your plan limits.</li>
        <li>Only connect Gmail accounts or forward messages that you are authorized to access.</li>
      </ul>

      <h2>3. Data Ownership and Privacy</h2>
      <p>You retain ownership of the profile details, CVs, and application materials you provide. Saarathi does not sell your personal data. See the <a href="/privacy">Privacy Policy</a> for details on data collected, tenant isolation, and GDPR / DSGVO deletion rights.</p>

      <h2>4. Service Availability</h2>
      <p>External job portals and third-party APIs can change or experience downtime. Saarathi is provided as-is without guaranteeing uninterrupted availability of third-party feeds or employment outcomes.</p>

      <h2>5. Account Termination and Contact</h2>
      <p>You may stop using Saarathi and request deletion of your account data at any time. For support or legal questions, contact <a href="mailto:{contact}">{contact}</a>.</p>
    """
    return HTMLResponse(content=_render_legal_page("Terms of Service", "/terms", body))

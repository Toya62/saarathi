# Gmail job-mail sync (Phase 1)

Saarathi connects to Gmail with OAuth (`gmail.readonly`), watches for job-application mail, and puts every suggested event into a human review queue. **Phase 1 never changes an application status automatically.** Only the user's Confirm or Dismiss action changes status and timeline data.

Out of scope for Phase 1: sending, marking, labelling or deleting mail; automatic status writes; full inbox import; Outlook (provider interface only, not implemented).

## What is stored

- `user_oauth_tokens`: Gmail address, encrypted refresh token (Fernet via `AI_KEYS_ENCRYPTION_KEY`), granted scope, last sync timestamp. The refresh token is bound to `user_id`, is never logged, and is never returned to the frontend.
- `gmail_sync_state`: `history_id` watermark, watch expiration/topic/error, last watch attempt, polling timestamp, sync health (`connected` / `needs_reconnect` / `error`) and reason.
- `processed_emails` (unique on `user_id, gmail_message_id`): Gmail message and thread IDs, sender, subject, received time, prefilter keep/drop reason, classification status and event type.
- `email_review_queue`: event type, extracted company/role, action, stated deadline, confidence, evidence quote, suggested status, application match and match confidence/basis, queue state (`PENDING` / `CONFIRMED` / `DISMISSED`), priority, notification state/error, and unclassified reason.
- `application_timeline`: review-driven timeline entries added on Confirm.

Full message bodies are **not stored**. Evidence quotes are capped at 500 characters. An optional stored excerpt is capped at 2,000 characters. All data queries are scoped to the authenticated tenant; cross-tenant access is rejected and covered by tests. Tests, fixtures and preview data use fake addresses and companies only.

## Sync flow

1. **Connect**: OAuth requests only `https://www.googleapis.com/auth/gmail.readonly`. State is a short-lived signed token bound to the browser with an HttpOnly `SameSite=Lax` cookie. On callback, Saarathi stores the encrypted refresh token and the mailbox's current `historyId`; it does **not** import the existing inbox. `users.watch` is registered when `GMAIL_PUBSUB_TOPIC` is configured.
2. **Push (primary)**: Google Pub/Sub push hits `POST /api/integrations/gmail/pubsub` (optional shared secret via `?token=...` matching `GMAIL_PUBSUB_WEBHOOK_SECRET`). The endpoint resolves the mailbox, then runs the same sync path.
3. **Polling (correctness floor)**: The background worker checks every 30 minutes by default (`GMAIL_POLL_INTERVAL_SECONDS`), using the same `sync_user_gmail` code path. It also renews `users.watch` before the 7-day expiry (`GMAIL_WATCH_RENEW_WINDOW_SECONDS`, default 24 hours before expiry). Renewal failures are stored in `gmail_sync_state.watch_error`, reflected in sync health, and logged.
4. **Incremental sync**: `users.history.list` is read from the stored watermark. If Gmail returns 404 for an expired history cursor, Saarathi performs a bounded 14-day resync instead of a full inbox import. The watermark advances only after a batch is processed successfully. Any failed batch leaves the watermark unchanged.
5. **Duplicates**: `processed_emails` has a unique `(user_id, gmail_message_id)` constraint, so reruns and overlapping push/poll events create zero duplicates.
6. **Disconnect**: Revokes the token at Google and deletes the stored token plus sync state. The review queue history for the tenant remains unless the user deletes it separately.

## Prefilter and classification

Before any AI call, the zero-token prefilter drops promotions, social/bulk mail and job-alert digests. It keeps application-related mail from ATS domains (Personio, Workday, Teamtailor, Greenhouse, Lever, SmartRecruiters, Recruitee, BambooHR, Join, Xing, LinkedIn application mail) and mail with English/German application keywords (for example `Bewerbung`, `Absage`, `Einladung`, `Vorstellungsgespräch`, `interview`, `rejected`, `verify your email`, `Candidate Home`). Every decision stores a keep/drop reason; drops are always logged and keep/drop details are logged at INFO when `GMAIL_PREFILTER_LOG=true` (development). No silent drops.

Classification uses the existing BYOK Gemini path only:

- The router passes the requesting `user_id` so a non-admin user's own Gemini key is used; no server fallback key is used.
- The classifier reads the cleaned full message body, never the subject or snippet alone (a LinkedIn rejection can look like a confirmation in the subject).
- The model must return strict JSON: `event_type` (`interview_invite`, `rejection`, `action_required`, `confirmation`, `deadline`, `other_job_mail`, `not_job_mail`), `company`, `role`, `action`, `deadline` (only when explicitly stated), `confidence`, and `evidence_quote`.
- Output is schema-validated; invalid output is retried once, then the message is queued as **unclassified** with a visible reason.
- Missing BYOK key or quota/auth failure queues the message as unclassified with a visible reason. It is never silently dropped.
- Company and role are matched to existing applications with a confidence and basis; unmatched mail is allowed and can be matched manually in review.

## Review queue, notifications and health

- Review UI lives in **Applications** (`Gmail job-mail sync` panel) on desktop and 390px layouts, light and dark themes.
- Each card shows the type badge, company, role, action/deadline, received time, evidence quote, matched application selector, and Confirm/Dismiss. Low confidence (`< 0.7`) and unclassified items have distinct styling and are never pre-confirmed.
- Confirm applies the suggested status change (or adds timeline/note data for action/deadline/confirmation events) and adds a timeline entry. Dismissed items never reappear.
- Interview, rejection, action-required and deadline events are marked important and notified in-app immediately (`notified_at`); Telegram is also called when wired. Confirmations are low-priority timeline-only items. Notification failures are stored in `notification_error` and logged.
- Per-user sync health is visible in the panel and API (`connected`, `needs_reconnect`, `error` with reason). Revoked tokens, watch renewal failures, Pub/Sub errors, history resyncs and AI failures are all visible in health and structured JSON logs.

## Setup (environment variable names only)

Existing values are not repeated here. Configure these in the deployment environment:

- `GOOGLE_GMAIL_CLIENT_ID`, `GOOGLE_GMAIL_CLIENT_SECRET` (or `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`)
- `GOOGLE_GMAIL_REDIRECT_URI` (use the configured dashboard origin, not a hardcoded domain)
- `GMAIL_PUBSUB_TOPIC`, `GMAIL_PUBSUB_WEBHOOK_SECRET`
- `GMAIL_WORKER_ENABLED`, `GMAIL_WORKER_TICK_SECONDS`, `GMAIL_WORKER_STARTUP_DELAY_SECONDS`
- `GMAIL_POLL_INTERVAL_SECONDS`, `GMAIL_WATCH_RENEW_WINDOW_SECONDS`
- `GMAIL_PREFILTER_LOG`, `GMAIL_HTTP_TIMEOUT_SECONDS`
- Existing `AI_KEYS_ENCRYPTION_KEY` (token encryption) and `JWT_SECRET_KEY` (OAuth state signing)

Google Cloud setup:

1. Enable the Gmail API for the OAuth project.
2. Create an OAuth web client with the authorized redirect URI from `GOOGLE_GMAIL_REDIRECT_URI` (`/api/integrations/gmail/callback` on the configured dashboard origin).
3. Create a Pub/Sub topic and a push subscription to `POST /api/integrations/gmail/pubsub` on the configured dashboard origin, with `?token=...` if `GMAIL_PUBSUB_WEBHOOK_SECRET` is set. Grant Gmail's push service account publish permission on the topic.
4. Add beta test users in the OAuth consent screen while the app is unverified.

**Restricted scope note:** `gmail.readonly` is a restricted Gmail scope. Public launch requires Google OAuth app verification (including the restricted-scope review and privacy/security requirements). Beta test users can use the app before verification.

## Migration notes

- Schema is applied automatically by `setup_db()` in `src/db/database.py`; database migration version `017_gmail_sync_phase1` adds `gmail_sync_state` and `application_timeline` and extends `processed_emails`/`email_review_queue` columns.
- `migrations/017_gmail_sync_phase1.sql` is a reference snapshot only; do not run it blindly. Compare it with `setup_db()` before applying to an existing database, and take a backup first.
- Existing legacy Gmail IMAP code and legacy email review rows are left in place. Confirm keeps backward compatibility for old `raw_category` rows (`Interviewed` status); new `interview_invite` rows use `Interview`.
- No production data was used in development or tests.

## Provider interface

Phase 1 implements Gmail only (`src/integrations/gmail_client.py` plus the service boundary in `gmail_service.py`). An Outlook provider is future work and would implement the equivalent list-messages/history/watch/revoke operations behind that boundary; no Outlook code or credentials are included.

## Known limits

- Phase 1 never writes application status automatically; every event awaits user confirmation.
- Classification requires a working BYOK Gemini key. Without one, mail is queued as unclassified with a visible reason.
- One Gmail mailbox per user account. No full inbox backfill; resync after an expired history cursor is bounded to 14 days.
- Push delivery depends on Pub/Sub setup and `users.watch`; the 30-minute polling floor is the fallback. Renewal failures are visible but require user reconnect if Gmail invalidates access.
- Attachments and full message bodies are not stored or parsed beyond text needed for classification/evidence.
- Telegram notifications require existing Telegram env wiring; in-app review items are always created.
- Live Gmail OAuth/push behavior was verified with mocked Gmail API tests and local fake data only; a manual test Gmail account on dev is required (checklist below).
- Screenshots in the PR were captured from the built dashboard with local fake data and a local preview database; no real account or production host was used.

## Manual test checklist (dev, test Gmail account only)

Use a dedicated test Gmail account and the dev environment. Never use production data.

1. Configure the Google OAuth client and Pub/Sub env names above on dev; add the test Gmail account as a beta test user.
2. Open Applications and click **Connect Gmail**. Confirm the Google consent screen shows read-only Gmail access only and the panel shows the connected test address.
3. Confirm connect stored a `historyId` and did not import existing inbox mail (no flood of old messages in the review queue).
4. From another test account (or an ATS-simulated sender), send a test interview invite to the connected account. Verify push triggers a sync or use **Check for new mail**; the item appears in review with an evidence quote and important notice.
5. Send a rejection with a deceptive subject (similar to a confirmation) in the full body, and a German `Absage`/`Einladung` test message. Verify the rejection/type comes from the body, not the subject.
6. Send a newsletter/digest and a promotion. Verify they are dropped; check dev logs for the keep/drop reason.
7. Confirm an interview card and verify the matched application status becomes `Interview` and a timeline entry appears. Dismiss another card and verify it never reappears after refresh.
8. Verify low-confidence (`< 0.7`) and unclassified cards are visually distinct and not pre-confirmed. With no Gemini key for the user, verify a kept message becomes unclassified with the visible reason.
9. Change the matched application on a card, confirm, and verify the status applies to the selected application.
10. Check sync health details and logs: renewal before expiry, polling timestamp, and visible reasons for renewal failure or AI failure. Trigger a 404 history cursor test if feasible and verify bounded 14-day resync visibility.
11. Revoke the app's access in the test Google account and run a sync. Verify health becomes `needs_reconnect` with a visible reason and structured logs.
12. Click **Disconnect**. Verify access is revoked at Google and token/sync state are deleted; reconnect works afterward.
13. Check desktop and 390px layouts in light and dark themes, and confirm no console errors (excluding static preview-proxy manifest responses if using the local preview tunnel).

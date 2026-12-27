## Summary

Adds Gmail sync Phase 1 for Saarathi on top of `dev`:

- OAuth connection using only `gmail.readonly`. Refresh token is encrypted, bound to `user_id`, never logged or returned to the frontend. Disconnect revokes at Google and deletes token/sync state.
- Incremental sync with stored `historyId` on connect (no full inbox import), `users.watch` + Pub/Sub push as the primary path, watch renewal before the 7-day expiry, and a 30-minute polling floor using the same `sync_user_gmail` code path. `users.history.list` is incremental; an expired cursor (404) triggers a bounded 14-day resync. Unique `(user_id, gmail_message_id)` prevents duplicates; watermarks advance only after a successful batch.
- Zero-token prefilter drops promotions/social/bulk/digests and keeps ATS domains (Personio, Workday, Teamtailor, Greenhouse, Lever, SmartRecruiters, Recruitee, BambooHR, Join, Xing, LinkedIn application mail) plus EN/DE keywords. Keep/drop reasons are stored and logged; no silent drops.
- BYOK-only Gemini classification with the requesting `user_id` (non-admin key test included). Full cleaned body is classified, never subject/snippet alone. Strict JSON schema (`event_type`, company, role, action, deadline only when stated, confidence, evidence_quote), validation, one retry, then unclassified. Missing key/quota queues as unclassified with a visible reason. Company/role matching to applications with confidence/basis; unmatched allowed.
- Review queue UI + API: type badge, company, role, action/deadline, received time, evidence quote, changeable matched application, Confirm/Dismiss. Low-confidence (`< 0.7`) and unclassified items are visually distinct and never pre-confirmed. Empty/loading/error states, plain language, desktop + 390px, light/dark.
- Notifications: interview/rejection/action-required/deadline events are important and notified immediately (in-app `notified_at`, Telegram if wired); confirmations are low-priority/timeline-only; notification failures are stored and logged.
- Per-user sync health (`connected` / `needs_reconnect` / `error` with reason) plus structured logs for revoked token, watch renewal failure, Pub/Sub errors, history resync, and AI failures.
- **Phase 1 never writes application status automatically.** Every event goes to the review queue; only user Confirm/Dismiss changes status/timeline. Out of scope: sending/marking/labelling/deleting mail, automatic status writes, full inbox import, Outlook (provider boundary only; no Outlook implementation).
- Privacy: stores message/thread IDs, sender, subject, received time, classification, evidence quote (max 500 chars), match, queue state; no full bodies. Optional stored excerpt capped at 2,000 chars. Tenant-scoped queries with cross-tenant tests. Fake data only in code/fixtures/tests.
- Docs: `docs/gmail-sync.md` covers architecture, setup, privacy, migration, limits, provider boundary, and the manual test checklist.
- Branch now includes `dev` (`55a1a9a`) so the Cloudflare build support (`npm run build:cf`, `WORKERS_CI` detection) and the dev auth-modal test fix are present.

## Review blocker fixes

### 1. Personal email/name sweep — fixed

- Replaced the real personal email in Gmail Phase 1 fixtures with the fake fixture address `admin@example.com` in:
  - `tests/gmail_phase1_helpers.py`
  - `tests/test_gmail_sync_phase1.py`
  - `tests/test_gmail_sync_phase1_api.py`
  (commit `e5d96ad`).
- Swept the whole PR diff for the terms `pandeytoya22`, `pandeytoya`, `pandey`, `Toyanath`, `toyanath`, `Toya`, `toya` (case-insensitive) and for email addresses. Result: **0 matches** in the PR diff and **0 matches** in the committed screenshot bytes.
- Added-email inventory: 37 addresses; all are reserved example domains (`@example.com`, `.example`, `.example.org`) or generic ATS/vendor role addresses required by the allowlist tests (for example `jobs@personio.de`, `no-reply@greenhouse.io`, `jobs-noreply@linkedin.com`). No personal addresses and no `@gmail.com` addresses remain in the diff.
- **History note:** the removed personal address remains in git history. It was introduced in commit `44ebcef`; history was not rewritten.

### 2. Cloudflare Workers Builds — blocked on Cloudflare account access

- `44ebcef`: failed in 9s — Build ID `7d359f89-9f41-4123-b6bd-58c483a3d3f5`.
- `35ea71a` (after merging `dev` / Cloudflare build support): failed in 12s — Build ID `1087f7e9-e065-4f80-96da-645bc9f65331`.
- `efe2fa3` (tried `frontend/wrangler.jsonc` with `assets` + `previews: {}`): failed in 9s — Build ID `80d13f9d-5883-4da3-9b46-f18d16587686`.
- `86e0aaa` (tried root `wrangler.jsonc` with `assets` + `previews: {}`): failed in 10s — Build ID `7ba899e9-ea89-44df-a1af-148cef6d1952`.
- The temporary Wrangler config experiments were reverted. They did not change the Workers failure.
- The GitHub check run exposes only Build ID and Script. The detailed build log and build settings are behind Cloudflare dashboard/API login; this environment has no Cloudflare session or API token. I could not read the exact Cloudflare error text or change Cloudflare build settings.
- Comparison: production-branch builds on `dev` (`c75280c`, `55a1a9a`) are green (81s / 71s), while every non-production PR head seen fails in 9-13s. Local Cloudflare build path passes: `WORKERS_CI=1 VITE_API_BASE=https://api.saarathi.dev npm run build:cf` exits 0; `npx wrangler deploy --dry-run` reads 111 files from `frontend/dist`.
- This matches a known Cloudflare Workers Builds non-production preview-trigger behavior (per-branch `npx wrangler preview` from repo root without a build step). Fixing it requires a Cloudflare account change (configure the preview trigger with build + preview commands, or disable preview builds for this Worker).
- To finish this blocker I need the failed Cloudflare build log text or a Cloudflare API token (Workers Builds read/edit) so I can quote the exact error, fix the preview build configuration, and show a green Workers run on the final head.

### 3. CI

- GitHub Actions CI (`Run Pytest Suite`, `Frontend Typecheck, Test, Build`) is green on the current code head; for example run `52082306538` on `efe2fa3` passed both jobs in 1m32s. See the Checks tab for the latest run on the current head.
- Local after merging `dev` and the email fix: backend `DATABASE_URL="" .venv/bin/pytest -q tests/` → **921 passed, 9 skipped, 245 warnings in 44.58s**; frontend `npm test` → **40 files, 303 tests passed**; `npm run build` and `npm run build:cf` → passed.

### 4. Rendered proof (mocked Gmail API, synthetic data)

Screenshots are from the built dashboard on head `35ea71a` served against a seeded fake SQLite DB in local preview. Gmail OAuth/API/Pub/Sub are mocked; every email, company and application is synthetic test data. Each screenshot carries the visible banner **"MOCKED GMAIL API · SYNTHETIC TEST DATA · LOCAL PREVIEW ONLY"**. Confirm/Dismiss were real browser clicks on the UI buttons, backed by the local FastAPI review endpoints.

**Desktop 1440px (dark and light)** — all 4 cards visible:

| Dark | Light |
| --- | --- |
| ![Desktop 1440 dark](https://raw.githubusercontent.com/Toya62/saarathi/35ea71a/docs/assets/gmail-review-proof/desktop-dark.png) | ![Desktop 1440 light](https://raw.githubusercontent.com/Toya62/saarathi/35ea71a/docs/assets/gmail-review-proof/desktop-light.png) |

**Phone 390px (dark and light)** — top of panel and lower cards (unclassified and low-confidence are distinct):

| 390 dark (top) | 390 light (top) |
| --- | --- |
| ![Phone 390 dark top](https://raw.githubusercontent.com/Toya62/saarathi/35ea71a/docs/assets/gmail-review-proof/phone-dark.png) | ![Phone 390 light top](https://raw.githubusercontent.com/Toya62/saarathi/35ea71a/docs/assets/gmail-review-proof/phone-light.png) |

| 390 dark (lower cards) | 390 light (lower cards) |
| --- | --- |
| ![Phone 390 dark cards](https://raw.githubusercontent.com/Toya62/saarathi/35ea71a/docs/assets/gmail-review-proof/phone-dark-cards.png) | ![Phone 390 light cards](https://raw.githubusercontent.com/Toya62/saarathi/35ea71a/docs/assets/gmail-review-proof/phone-light-cards.png) |

**After real Confirm + Dismiss clicks** — queue reduced from 4 to 2 cards; state persists after reload:

![After confirm and dismiss](https://raw.githubusercontent.com/Toya62/saarathi/35ea71a/docs/assets/gmail-review-proof/after-confirm-dismiss.png)

Click evidence:
- Confirm on card `301` (matched interview invite): request `{"application_id":101}` → HTTP 200 `{"confirmed":true,"approved":true,"review_id":301,"application_id":101,"applied_status":"Interview","timeline_added":true}`. Cards went 4 → 3. DB check: application `101` status `Applied` → `Interview`, notes set, one `application_timeline` row created. Notice: "Confirmed. The application is now marked as Interview."
- Dismiss on card `304` (unclassified): request `{}` → HTTP 200 `{"dismissed":true,"review_id":304}`. Cards went 3 → 2. DB check: review `304` state `DISMISSED`; application statuses untouched. Notice: "Dismissed. This message will not appear in the review queue again."
- Reload: cards `302` and `303` remain; confirmed `301` and dismissed `304` stay gone.
- Console check: the preview tunnel returns 403 for `/app/site.webmanifest` (the local FastAPI server returns 200 for the same file). With that one static manifest request routed to the local manifest during the check, fresh reloads at 1440px and 390px reported **0 console errors, 0 console warnings, 0 page errors, 0 failed requests, 0 HTTP >=400 responses**. Without the route, the only console error is the preview-proxy 403 for that manifest static file.
- Overflow check: desktop 1440px `document.scrollWidth = 1440` (`innerWidth = 1440`) and scroller `1434 = 1434`; phone 390px `document.scrollWidth = 384` (`<= 390`) and scroller `358 = 358`; no horizontal overflow in light or dark.
- Screenshot files are committed at `docs/assets/gmail-review-proof/` (1.5 MB total, PNG optimized).

## Restricted scope (Google OAuth)

`gmail.readonly` is a restricted Gmail scope. Public launch requires Google OAuth app verification (including restricted-scope review and privacy/security requirements). Beta test users can use the app before verification. No production credentials, real user login, production data, or real Gmail account were used.

## Environment variable names (names only)

- `GOOGLE_GMAIL_CLIENT_ID`, `GOOGLE_GMAIL_CLIENT_SECRET` (or existing `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`)
- `GOOGLE_GMAIL_REDIRECT_URI` (configured dashboard origin; no hardcoded domain)
- `GMAIL_PUBSUB_TOPIC`, `GMAIL_PUBSUB_WEBHOOK_SECRET`
- `GMAIL_WORKER_ENABLED`, `GMAIL_WORKER_TICK_SECONDS`, `GMAIL_WORKER_STARTUP_DELAY_SECONDS`
- `GMAIL_POLL_INTERVAL_SECONDS`, `GMAIL_WATCH_RENEW_WINDOW_SECONDS`
- `GMAIL_PREFILTER_LOG`, `GMAIL_HTTP_TIMEOUT_SECONDS`
- Existing `AI_KEYS_ENCRYPTION_KEY` (token encryption) and `JWT_SECRET_KEY` (OAuth state signing)

`.env.example` includes placeholders for the new Gmail worker/tick/timeout names. No secret values are in this PR.

## Migration notes

- Schema is created/evolved automatically by `setup_db()` in `src/db/database.py`; database migration version `017_gmail_sync_phase1` adds `gmail_sync_state` and `application_timeline` and extends `processed_emails` / `email_review_queue`.
- `migrations/017_gmail_sync_phase1.sql` is a reference snapshot only. Do not apply it blindly; compare with `setup_db()` and take a backup before applying to an existing database.
- Legacy Gmail IMAP code and legacy review rows remain; old `raw_category` rows keep `Interviewed`, new `interview_invite` rows use `Interview`.
- No production data was used.

## Tests added

- `tests/test_gmail_sync_phase1.py`: prefilter (LinkedIn rejection vs confirmation bodies, digest drop, German keywords, ATS keep, logging), classifier JSON validation/invalid JSON/retry/unclassified, confidence handling, BYOK non-admin key use, missing key visible unclassified, router BYOK-only path.
- `tests/test_gmail_sync_phase1_service.py`: mocked Gmail connect/history watch, push sync, polling sync, duplicate run, history 404 bounded resync + visible failure, watermark batch failure, revoked token, missing key unclassified, notifications + notification failure, watch renewal success/failure, worker maintenance, Pub/Sub errors.
- `tests/test_gmail_sync_phase1_api.py`: OAuth scope/state cookie/historyId/watch/disconnect revoke, state cookie rejection, Pub/Sub security/errors, Pub/Sub push sync, review API fields/confirm/change application, low-confidence/unclassified, confirmation/deadline, dismiss never reappears, tenant isolation (cross-tenant access rejected).
- `frontend/src/views/crm/gmailReviewPanel.test.ts`: 10 tests covering real Confirm/Dismiss clicks, application select change, empty/loading/error states, low-confidence/unclassified styling, XSS escaping, callback error, sync notice.
- Existing legacy Gmail tests remain green.

### Not verified / unverified parts

- Live Google OAuth consent, real Gmail API calls, real Pub/Sub push delivery, and `users.watch` renewal against Google were **not** exercised; covered by mocked Gmail API tests only.
- Telegram notification delivery was not exercised against a real bot; notification failure paths are covered by tests.
- Cloudflare Workers Builds on PR heads could not be made green without Cloudflare account access; see blocker 2 above.
- No real Gmail account, production deployment, production data, or real login was used.
- A manual test Gmail account run on dev is still required (checklist in `docs/gmail-sync.md` and below).

## Known limits

- Phase 1 never auto-writes status; every event awaits user Confirm.
- Classification requires a working BYOK Gemini key; otherwise mail is queued as unclassified with a visible reason.
- One Gmail mailbox per user; no full inbox backfill; expired-history resync is bounded to 14 days.
- Push depends on Pub/Sub and `users.watch`; 30-minute polling is the correctness floor. Renewal failures are visible but may require user reconnect.
- Full bodies/attachments are not stored or parsed beyond text needed for classification/evidence.
- Outlook is not implemented (provider boundary only).
- Rendered proof screenshots use synthetic fake data and a local preview DB with the Gmail API mocked.

## Manual test checklist (dev, dedicated test Gmail account only)

Never use production data or a real user's mailbox. Full checklist is in `docs/gmail-sync.md`.

1. Configure the Google OAuth client, redirect URI (configured dashboard origin), Pub/Sub env names on dev; add the test Gmail account as a beta test user.
2. Open Applications → Connect Gmail; verify Google consent shows read-only Gmail access only and panel shows the test address.
3. Verify connect stored `historyId` and no old inbox messages were imported.
4. Send a test interview invite to the connected account; verify push or "Check for new mail" adds one review item with evidence quote and important notice.
5. Send a rejection with a confirmation-like subject plus German `Absage`/`Einladung` test mail; verify classification uses the full body.
6. Send a newsletter/digest and promotion; verify drop and keep/drop reason in dev logs.
7. Confirm an interview card → application becomes Interview + timeline entry. Dismiss another card → it never reappears after refresh.
8. Verify low-confidence (`< 0.7`) and unclassified cards are distinct and never pre-confirmed. With no user Gemini key, verify a kept message becomes unclassified with visible reason.
9. Change the matched application on a card, confirm, verify status applies to the selected application.
10. Check health details and logs: watch renewal/polling timestamps, visible failure reasons for renewal/AI/revoked token; trigger 404 history cursor if feasible and verify bounded resync visibility.
11. Revoke app access in the test Google account and sync → `needs_reconnect` visible + structured log.
12. Disconnect → verify Google access revoked and token/sync state deleted; reconnect works.
13. Check desktop and 390px in light/dark, and no console errors on the real dev deployment.

Please review and merge when ready. **Do not merge from this task.**

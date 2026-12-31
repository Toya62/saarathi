# Clean autofill extension — plan and delivery (2026-12-30)

Branch: `feat/extension-clean-autofill-2026-12-30` → `dev`.

## Goal

Make the Saarathi browser extension fill job applications cleanly and safely:

- Find the real company, role, portal and posting ID before using CRM documents.
- Fill verified profile facts first, then use AI only for unanswered fields.
- Never auto-tick legal/consent checkboxes. Never fill protected EEO answers from profile data.
- Show every result in a review panel with an Undo action. Never submit or auto-advance.
- Work in top pages and ATS iframes, including open and closed shadow roots.
- Attach PDF and DOCX documents only when the upload field accepts that file type and the CRM match is confident.

## Plan and order

1. **Shared rules module** — move pure safety, identity, phone, document and AI validation rules into `extension/autofill_core.js`.
2. **Safety fixes** — consent boxes, EEO policy, phone country, AI confidence gate, option validation, prompt-injection isolation.
3. **Identity and documents** — JSON-LD `JobPosting` plus visible H1, ATS job IDs, lookup confidence and alternatives, PDF/DOCX checks.
4. **Frames and shadow DOM** — frame registry in the background worker, frame routing from the popup, deep query for open/closed shadow roots.
5. **Review panel and Undo** — highlight filled/AI/check/needs-you fields, list review items, show identity, restore previous values.
6. **Portal adapters** — config for every known portal, detailed selectors for the first six portals, Workday marked as multi-step.
7. **Tests and docs** — new core and integration tests, backend guard tests, this record.

## What changed

### Extension

- `extension/autofill_core.js` (new): pure helpers shared by the content script, popup and tests.
  - Identity: `extractJsonLdJobPosting`, `extractJobIdFromUrl`, `resolveJobIdentity` with confidence and conflict flag. Visible H1 wins over stale JSON-LD.
  - Safety: red-tier detection, consent detection, `validateAiResolution` with two gates (`0.60` minimum to show as a review suggestion, `0.85` minimum to apply) and option/email/number/url checks.
  - Phone: profile-country dial code parsing instead of fixed `+49`.
  - Documents: PDF/DOCX acceptance per field and MIME inference.
  - Adapters: `PORTAL_ADAPTERS` covers every rule in `form_engine.js`; Workday has `multiStep: true`; aggregators are review-only.
- `extension/content.js`:
  - `handleCheckboxes` never clicks. It marks consent/legal boxes as "need you".
  - EEO policy `fill` is retired. Legacy stored `fill` becomes `decline`; EEO is never filled from profile gender or other demographics.
  - Phone country picker and phone number use the profile country.
  - AI input never includes red-tier fields. AI output is validated before use; low-confidence or invalid values become amber review items and stay empty.
  - `lookupAppData` sends portal, job ID and page identity; weak CRM matches do not auto-attach documents.
  - `queryAllDeep` finds fields in open and closed shadow roots. `getActiveFormContainers` uses portal adapter selectors.
  - Review panel (`#sarathi-review-panel`) shows identity, counts and review items. Undo restores values and files.
  - Frame score registration on load and URL change.
  - Multi-step portals show a review note and never click Next or Submit.
- `extension/popup.js` / `popup.html`:
  - Identity-aware lookup request; company/role shown with a `(check)` hint when page data is uncertain.
  - Fill banner reports review and "need you" counts.
  - EEO settings have only Skip and Decline. Legacy `fill` is migrated.
  - Frame-aware message routing through `find_form_frame`. Injection fallback includes `autofill_core.js`.
  - Version 1.5.0.
- `extension/background.js`:
  - Frame registry (`register_frame`, `find_form_frame`) and cleanup on tab close/reload.
  - Lookup forwards `portal` and `job_id`.
- `extension/manifest.json`:
  - Adds `autofill_core.js` before `form_engine.js` and `content.js`.
  - Adds `match_origin_as_fallback: true`; keeps `all_frames: true`.
  - Version 1.5.0.
- `extension/content.css`: green/amber/red field markers and review panel styles.

### Backend

- `src/ai/form_resolver.py`:
  - Red-tier fields are forced to `skip` after parsing, even if the model tries to fill them.
  - Select options must exist on the form; invalid options become `skip`.
  - Prompt isolates job description and fields as untrusted page data and forbids clicking legal/consent boxes.
- `src/generators/form_copilot.py`: job description and question are isolated as untrusted page data.
- `src/dashboard/routers/tracker.py`:
  - Lookup accepts `portal` and `job_id`; UUID job IDs are extracted from URLs.
  - Found responses include `match_confidence`, `match_reason` and up to three `alternatives`.

## Review fixes (same branch, 30 Dec 2026)

- **German consent detection**: `CONSENT_RE` in `extension/autofill_core.js` and `_RED_TIER_CONSENT_RE` in `src/ai/form_resolver.py` now match German stems and compounds without ASCII word-boundary gaps. Covered phrases include `Datenschutzerklärung` / `Datenschutzhinweise`, `akzeptiere`, `Ich stimme ... zu`, `Einwilligung`, `bestätige` / `Richtigkeit`, `AGB`, `gelesen`, `Datenverarbeitung` and `Geschäftsbedingungen`. The fallback regex in `content.js` also includes these terms. A German legal checkbox is marked "need you" and is never sent to AI.
- **AI checkbox toggle**: `extension/content.js` now clicks an unchecked checkbox once instead of setting `checked = true` and clicking (which toggled it back off). A fallback keeps `checked = true` if a page click handler cancels the toggle. A regression test asserts the final state is checked.
- **Missing or invalid AI confidence**: `validateAiResolution` treats a missing, null, boolean, non-numeric or out-of-range confidence as `skip` (`missing_confidence` / `invalid_confidence`). `FieldResolution.confidence` in `form_resolver.py` has no default (`Optional[float] = None`), and the backend sanitizer converts missing/invalid confidence to `skip`.
- **Prompt marker isolation**: `src/core/prompt_armor.py` strips all `<untrusted_*>` tags, and `form_resolver.py` / `form_copilot.py` sanitize description, fields, question, company and position before inserting them into prompts.
- **Select with no options**: `validateAiResolution` returns `review` with `options_unavailable` instead of applying an unvalidated value.
- Added unit and integration tests for all fixes in frontend and backend test files.

## Default choices used

- First six portals with detailed adapters: Personio, Greenhouse, Lever, Ashby, SmartRecruiters, Workable.
- Multi-step forms: stop at each step. Workday is marked multi-step; the extension never clicks Next.
- Missing required fields: shown in the review panel for the user. One-click document generation is not in this PR.
- EEO "fill" option removed; consent checkboxes never auto-ticked.

## Checks run

- `node --check extension/autofill_core.js extension/content.js extension/popup.js extension/background.js` — passed.
- `python3 -m py_compile src/ai/form_resolver.py src/generators/form_copilot.py src/core/prompt_armor.py src/dashboard/routers/tracker.py tests/test_extension_clean_autofill_guards.py` — passed.
- `cd frontend && npx vitest run` — 42 files, 329 tests passed. Extension subset: 5 files, 81 tests passed (existing 57 + 15 core + 9 integration).
- `cd frontend && npm run build` — passed.
- `python -m pytest tests/test_extension_clean_autofill_guards.py -q` — 7 passed (in a local virtualenv with project dependencies installed).
- Focused backend regression subset: `tests/test_ai_form_resolver.py`, `tests/test_prompt_injection_security.py`, `tests/test_form_copilot.py`, `tests/test_candidate_memory_retention.py`, `tests/test_extension_clean_autofill_guards.py` — 24 passed.
- Existing Python tests updated for intentional packaging/version/call changes: `tests/test_extension_auto_mark.py` (manifest 1.5.0), `tests/test_extension_ai_speed.py` (core script order), `tests/test_extension_contract.py` (`handlePhoneCountry(profileCountryIso, ...)`).

## Not verified yet

- Live authenticated ATS forms were not tested in this workspace. Portal selectors and JSON-LD behavior still need the Phase 0 fixture audit on the first six portals.
- Real Chrome closed shadow roots and cross-origin ATS iframes were tested with mocks only.
- Full Workday multi-step flow and missing-document generation remain follow-up work.

## Next steps

1. Phase 0 live audit: capture two real forms per portal, save sanitized fixtures, verify selectors and JSON-LD/identity confidence.
2. Workday multi-step UI support: fill one step, stop, show step number, rerun on the next step after the user clicks Next.
3. Missing-document flow: one-click tailored CV/cover letter generation when no CRM document exists, then re-run attachment.
4. Per-portal field corrections and an answer bank for repeated custom questions.

# Saarathi premium UI audit and change record - 2026-12-28

> **Update (2026-12-30):** PR #83 was a temporary Apple-clean trial on `dev`. Warm ledger (this audit) remains the production design direction; `DESIGN.md` now documents warm ledger plus the `1120px` width, `44px` controls, `--border-control` contrast, and guest Gmail 401 fixes.

Branch: `feat/premium-ui-2026-12-28` (created from `dev` head `55a1a9a`, "fix(scraper): compact Run History cards for long query lists (#79)").
Target PR: into `dev`. Not merged by this change.
Scope: UI and presentation only. No backend logic, API contract, database, scraper, Gmail sync,
e-mail or extension workflow changes. `frontend/src/views/crm/gmailReviewPanel.ts` and its
test are untouched. PR #80 (Gmail sync) is an independent open PR and was not rebased onto.

## 1. Method

- Live audit of `https://saarathi.dev` (guest/zero workspace, five workspaces, light and dark,
  1440px desktop and 390px phone) before any edit. The 20 "before" screenshots are in
  [`docs/assets/premium-ui-proof/before/`](../assets/premium-ui-proof/before/).
- Local preview of this branch at 1440px and 390px, light and dark. The 44 "after" screenshots
  are in [`docs/assets/premium-ui-proof/after/`](../assets/premium-ui-proof/after/).
- Zero-state runs use locally mocked empty API responses. Populated-flow screenshots use
  Playwright API route mocks with fake sample records only (Example / Sample companies) and a
  visible `LOCAL PREVIEW - SAMPLE DATA` badge burned into the screenshot. No real personal data,
  production credentials or production writes were used.
- Every change below is implemented in the files named in section 3 and covered by the existing
  frontend test suite where behavior changed.

## 2. Live audit defects mapped to fixes

| ID | Live defect found before the change | Fix in this branch | Primary files |
|---|---|---|---|
| D1 | No deliberate type hierarchy; headings, labels and numbers used the old system sans stack with no tabular numerals, so KPI columns and dates shifted. | Display serif Fraunces 500/600 for page titles, KPI numbers and section headings; Inter for body; JetBrains Mono for eyebrows/labels; `font-variant-numeric: tabular-nums` on metrics, dates and counters. | `ui` tokens, `styles/tokens.css`, `styles/premium.css`, `main.ts`, `package.json` |
| D2 | Metadata and helper labels at 10-11px failed AA on several surfaces; low-contrast cyan-on-slate text. | New warm paper/ink palette; tertiary text verified at >= 5.1:1 light and >= 6.2:1 dark across raised/sunken surfaces; all small labels use AA-safe `--fg-3`; rendered-page scan reported 0 failures (section 5). | `styles/tokens.css`, `styles/premium.css` |
| D3 | Overview showed a "Good evening, <name>" greeting and generic copy even when the workspace had no profile or data; copy contained em dashes and internal jargon. | Greeting only renders when a usable profile name exists; otherwise "Overview" / neutral subline. Em dashes removed from visible strings in jobs, CRM, overview, drawers, profile AI and system views. Plain copy: zero state says what to do next. | `views/overview/overviewView.ts`, `views/common/onboardingChecklist.ts`, `views/jobs/*`, `views/crm/*`, `views/system/systemView.ts`, `views/profile/ai*.ts`, `views/profile/filterRulesEditor.ts` |
| D4 | No spacing rhythm; sections and filters used arbitrary gaps and tall chrome, with viewport voids on empty workspaces. | 4/8 spacing scale on sections, toolbars, cards and empty states; one centred zero-state panel per workspace; zero-state chrome (filters, table head, stage summary, Gmail bar, status, hint, actions) is hidden; compact mobile rhythm. | `styles/premium.css`, `views/jobs/jobs.css`, `views/crm/crm.css`, `views/dashboard/dashboard.css`, `views/scraper/scraper.css`, `views/profile/profile.css` |
| D5 | Zero workspace showed a dismissible onboarding checklist mixed with live controls, so a new user saw filters, KPI zeroes and an empty table at the same time. | One guided zero-state path: (1) Upload your resume, (2) Add your first role, (3) Connect Gmail (optional, clearly tagged); progress text "0 of 2 required steps complete"; no dismiss; labelled sample pipeline preview with fake rows. Overview renders only this panel at zero. | `views/common/onboardingChecklist.ts` (+ test), `views/overview/overviewView.ts` (+ test), `views/dashboard/dashboard.css` |
| D6 | Accent and charts used bright cyan/purple gradients and ambient glows; dozens of unrelated decorative colours. | Warm paper/ink surfaces with one restrained oxide accent (light `#9A3D29`, dark `#E28B6C`, ink `#FFF9F2` / `#24120B`); semantic green/amber/red/steel; KPI meters now use semantic tokens; no gradients, glow, glass or ambient blobs. | `styles/tokens.css`, `styles/premium.css`, `views/dashboard/dashboard.css`, `views/scraper/scraper.css` |
| D7 | Progress bars rendered a coloured sliver at 0% (zero-value bars looked like progress). | Zero values render `width: 0%` with no fill; verified for KPI meters and the onboarding progress/sample bars; zero-state progress reads 0 of 2 required steps. | `views/overview/overviewView.ts`, `views/common/onboardingChecklist.ts`, `views/dashboard/dashboard.css` |
| D8 | Unconfigured/unavailable Gmail used an alarming warning treatment; sync failures were visually loud next to the pipeline. | Gmail bar restyled in `crm.css` only to a calm neutral hairline surface with neutral status dot for unconfigured/unavailable/error; source panel untouched. Visible text: "Gmail sync is not configured on this server." / "Gmail sync is unavailable right now." | `views/crm/crm.css` |
| D9 | Surfaces were glassy, blurred cards with glow shadows and nested cards inside cards; radii were inconsistent. | Flat hairline surfaces (no blur, no ambient shadow); elevation only on sheets, modals, menus, drawers and toasts; consistent radius scale 4/6/8/10/12/16/pill; nested education/project/funnel/conversion blocks flattened to hairline rows or dividers. | `styles/premium.css`, `views/dashboard/dashboard.css`, `views/profile/profile.css`, `views/jobs/jobs.css`, `views/crm/crm.css` |
| D10 | Sparkle-soup and emoji iconography mixed with stock-style visuals; no real-shape preview of the pipeline or parsed resume. | Single Lucide line-icon family; Sparkles replaced with Zap/KeyRound/CheckCircle2 where it meant action/status; emoji check marks removed; labelled fake sample pipeline preview in overview empty state, sample row in Opportunities/Applications empty states, and sample parsed-resume preview beside the uploader. No stock photos. | `ui/icons.ts`, `views/common/onboardingChecklist.ts`, `views/jobs/jobsView.ts`, `views/crm/crmView.ts`, `views/profile/resumeUploader.ts`, `views/scraper/scraperView.ts` |
| D11 | View changes could flash blank while a chunk/data loaded; skeletons were a single generic shape. | Per-view skeletons (overview, opportunities, applications, scraper, profile) painted immediately on navigation; overview skeleton has a 4-column KPI row matching the final bento; jobs/apps skeletons show toolbar plus 7 table rows. `renderViewSkeleton(canonical)` is called by the router. | `ui/skeleton.ts`, `main.ts`, `styles/premium.css` |
| D12 | Two nav items could appear active (desktop `active` class plus mobile current state); transitions were abrupt and ignored reduced motion. | Exactly one active nav item (desktop `.active` only; mobile uses `aria-current="page"` and its own style); subtle colour/border transitions only; `prefers-reduced-motion: reduce` reduces animations/transitions/smooth scrolling to near-zero. | `ui/shell.ts`, `styles/premium.css`, `views/common/onboardingChecklist.ts` |
| D13 | Mobile header crowded and overflowed at 390px; brand link was under 44px; Extension pill competed with primary actions. | Header collapses to brand, Sign In pill, theme toggle and 44px menu button; Extension trigger hidden on mobile and moved into the mobile menu footer; brand min-height 44px; shell padding fixed to remove 10px page offset; `.kjc-app` padding reset; 390px overflow is 0. | `ui/shell.ts`, `styles/premium.css` |
| D14 | Mobile filter bars expanded permanently and consumed most of the first screen. | Filter/search/date/location controls collapse behind a 44px `Filters` toggle at <=767px for Opportunities and Applications; opening exposes the filters (212px / 221px measured) and sets `aria-expanded`; stage chips scroll horizontally in their own rail. | `views/jobs/jobsView.ts`, `views/jobs/jobs.css`, `views/crm/crmView.ts`, `views/crm/crm.css` |
| D15 | Tables at 390px required horizontal scrolling or clipped columns; mobile rows were not readable as cards. | At <=640px, Opportunities and Applications render every row as a stacked card list (grid areas: select/title/score, company/location/date/actions), hiding the grid head and virtual spacer; page overflow is 0 at 390px with 6 rows. | `views/jobs/jobsView.ts`, `views/jobs/jobs.css`, `views/crm/crmView.ts`, `views/crm/crm.css` |
| D16 | Many mobile tap targets were 19-36px; checkboxes and action links were below 44px. | Mobile controls are >=44px high, including card title buttons, Open/Apply links, Queue CV, status selects, stage chips, view toggles, dataset/portal selects and the custom 44px checkbox hit area. Measured minimum is 44px on populated Opportunities/Applications at 390px. | `views/jobs/jobs.css`, `views/crm/crm.css`, `styles/premium.css`, `views/scraper/scraper.css`, `views/profile/profile.css` |
| D17 | Guest Job Scraper showed utility chrome and two competing sign-in prompts. | Guest shell shows one sign-in card ("Sign in to run job discovery", single "Sign In / Register" button plus Upload Resume), hides the target banner and activity card in markup and `applyGuestMode()`, and adds a single primary path back to the workspace. | `views/scraper/scraperView.ts`, `views/scraper/scraper.css` |
| D18 | Applications zero state still showed export and chrome; guest could not tell why the table was empty. | Zero/guest panels replace the table; header actions are hidden and `#kjc-export-batch` is disabled (`disabled = true` verified in DOM) and not visible. Sample row labelled fake data. | `views/crm/crmView.ts`, `views/crm/crm.css` |
| D19 | Jobs error state was not reachable cleanly; silent load failures left empty tables/loading text. | Explicit error panels with retry for overview, Opportunities ("Could not load jobs" + Retry) and Applications ("Could not load applications" + Retry); toolbar/table chrome hidden in error state; guest load failure falls back to the sign-in zero state instead of an error. | `views/jobs/jobsView.ts`, `views/crm/crmView.ts`, `views/overview/overviewView.ts`, view CSS |
| D20 | Fallback avatar initials were hard-coded "TP"; empty cells used em dash placeholders. | Signed-out fallback initials "S"; signed-in initials derive from the user's name/email; placeholders use `-` or "Set status"/"No status"; mobile zero-state auth pill styling isolated with `.is-signed-in` class. | `views/common/authModal.ts`, `views/crm/crmView.ts`, `views/crm/columns.ts`, `views/crm/crmDrawer.ts`, `views/jobs/drawer.ts` |

## 3. The six design decisions as built

### Typography
- Fraunces 500/600 (self-hosted via `@fontsource/fraunces`) for display headings and KPI numbers; Inter for body; JetBrains Mono 500/600 for eyebrow labels, counts and shortcuts.
- Type scale: display 30-40px fluid on desktop, 24-28px mobile; section titles 18-20px; body 13-15px; meta 12px; eyebrow 10-11px mono uppercase with letter spacing.
- Tabular numerals on KPI values, funnel numbers, scores, dates and counters.
- No greeting without a profile name. Copy is plain and free of em dashes on the surfaces in scope.

### Spacing and zero-state onboarding
- Spacing uses a 4/8 rhythm across cards, toolbars, grids, empty states and mobile cards.
- One zero-state path on Overview: Upload your resume -> Add your first role -> Connect Gmail (optional). Each action navigates on a real click (verified below).
- Zero state hides non-actionable chrome: KPI grid, funnel, health pill, date control, refresh, hints, table head, stage summary, Gmail bar, export and status lines.
- Opportunities and Applications empty states each show one panel with a primary path and a labelled sample preview row, so the empty screen teaches the layout without fake live data.
- No viewport voids: zero panels are top-aligned inside the content column at a readable width, with mobile stacking; the overview onboarding uses a two-column intro + sample preview at >=900px and one column below that.

### Colour
- Light: `--bg #F5F1E8`, `--bg-raised #FFFCF5`, `--bg-sunken #ECE6DA`, text `#1D1A15` with `--fg-3` verified AA on all three surfaces.
- Dark: `--bg #12100D`, `--bg-raised #1A1713`, `--bg-sunken #0C0A08`, text `#F4EFE6` with `--fg-3` verified AA on all three surfaces.
- Accent: oxide/terracotta, light `#9A3D29` (hover `#7C2F1E`, ink `#FFF9F2`), dark `#E28B6C` (hover `#F0A58A`, ink `#24120B`).
- Semantic tokens: green `#1E6A48` / `#7BCFA6`, amber `#84560F` / `#E3B25F`, red `#A3352F` / `#F2938B`, steel/info `#9BBFC7` dark / `#3D5F69` light via legacy `--cyan` bridge.
- Legacy bright/glow/purple tokens are bridged to the new palette so old surfaces cannot reintroduce cyan/purple accents. KPI meters use steel, oxide, amber and green by metric.
- Gmail unavailable is a neutral hairline surface with neutral text, not a red/amber warning.
- Zero progress bars have 0% fill (no sliver); nonzero values use proportional widths.

### Depth
- Flat hairline surfaces with no backdrop blur, gradients or ambient glow on cards, header, toolbar, table and zero panels.
- Elevation is reserved for modal/drawer/menu/toast layers (`.kjc-modal-overlay`, drawer, dropdown, mobile menu, toast).
- No cards inside cards: funnel steps and conversion tiles are transparent with dividers; profile education/project items are flat hairline rows inside their section.
- Radii: 4px chips/labels, 6px small controls, 8px inputs/buttons, 10px cards, 12px panels, 16px sheets/drawers, pill avatars/status pills.

### Imagery
- One line-icon family (Lucide via `ui/icons.ts`): added `ArrowRight`, `CheckCircle2`, `ChevronDown`, `Inbox`, `Mail`, `SlidersHorizontal`, `KeyRound`; removed Sparkles in favour of Zap/KeyRound/CheckCircle2; removed emoji check marks.
- Real-shape pipeline imagery: the overview empty state shows a "Sample pipeline" preview with 24/6/2/1 rows and progress tracks, labelled "Sample preview - fake data".
- Resume upload empty state shows a "What we build for you" parsed-resume sample (Sample Candidate, grounded education/skills/target titles/rules) labelled "Sample preview - fake data".
- Empty Opportunities/Applications rows are explicitly labelled `Sample preview - fake data`; populated proof screenshots carry a visible `LOCAL PREVIEW - SAMPLE DATA` badge because the data is mocked.
- No stock photos, emoji icon buttons, sparkle soup or decorative gradients.

### Motion
- Layout-matching skeleton per view, rendered synchronously in `main.ts` before the dynamic view module loads: overview shows a 4-card KPI row (298px x 160px cards at 1440px) plus two widget cards; Opportunities/Applications show a header skeleton, toolbar skeleton and 7 skeleton rows (844px shell).
- Single active nav item in every state. Desktop uses `.active` only; mobile marks `aria-current="page"` and styles that state, never both.
- Subtle 120-160ms colour/border transitions; no decorative movement or transform jumps on hover.
- `prefers-reduced-motion: reduce` reduces transitions/animations to near-zero (`1e-05s` measured on buttons and nav tabs) and disables smooth scrolling.
- Skeleton pulse is a gentle opacity loop and is disabled by the reduced-motion rule.

### Mobile (390px)
- Topbar: brand (min-height 44px), Sign In pill (44px), theme toggle (44px), menu button (44px); page width 390px, scroll width 390px, no horizontal overflow.
- Mobile menu footer exposes Extension; header Extension pill is hidden at <=900px. Menu links are 48px high.
- Opportunities and Applications collapse filter bars behind a 44px Filters toggle and switch tables to card lists below 640px. Every card control is >=44px high (custom checkbox hit area 44px with an 18px visual box).
- Profile hero stacks without desktop flex-basis gaps; tabs fit one row; uploader and sample preview stack; buttons are 44px high.

## 4. Before / after evidence

All images live under [`docs/assets/premium-ui-proof/`](../assets/premium-ui-proof/).

| Flow | Before (live `saarathi.dev`) | After (branch local preview) |
|---|---|---|
| Overview zero, light, 1440 | [before/overview-light-desktop.png](../assets/premium-ui-proof/before/overview-light-desktop.png) | [after/overview-zero-light-desktop.png](../assets/premium-ui-proof/after/overview-zero-light-desktop.png) |
| Overview zero, dark, 1440 | [before/overview-dark-desktop.png](../assets/premium-ui-proof/before/overview-dark-desktop.png) | [after/overview-zero-dark-desktop.png](../assets/premium-ui-proof/after/overview-zero-dark-desktop.png) |
| Overview zero, light, 390 | [before/overview-light-phone.png](../assets/premium-ui-proof/before/overview-light-phone.png) | [after/overview-zero-light-phone.png](../assets/premium-ui-proof/after/overview-zero-light-phone.png) |
| Overview zero, dark, 390 | [before/overview-dark-phone.png](../assets/premium-ui-proof/before/overview-dark-phone.png) | [after/overview-zero-dark-phone.png](../assets/premium-ui-proof/after/overview-zero-dark-phone.png) |
| Overview active (mocked sample), light/dark, 1440 + 390 | [before/overview-light-desktop.png](../assets/premium-ui-proof/before/overview-light-desktop.png) | [light 1440](../assets/premium-ui-proof/after/overview-active-light-desktop.png), [dark 1440](../assets/premium-ui-proof/after/overview-active-dark-desktop.png), [light 390](../assets/premium-ui-proof/after/overview-active-light-phone.png), [dark 390](../assets/premium-ui-proof/after/overview-active-dark-phone.png) |
| Opportunities zero, light/dark, 1440 + 390 | [before light 1440](../assets/premium-ui-proof/before/opportunities-light-desktop.png), [before dark 1440](../assets/premium-ui-proof/before/opportunities-dark-desktop.png), [before light 390](../assets/premium-ui-proof/before/opportunities-light-phone.png), [before dark 390](../assets/premium-ui-proof/before/opportunities-dark-phone.png) | [light 1440](../assets/premium-ui-proof/after/opportunities-zero-light-desktop.png), [light 390](../assets/premium-ui-proof/after/opportunities-zero-light-phone.png), [dark 1440](../assets/premium-ui-proof/after/opportunities-zero-dark-desktop.png), [dark 390](../assets/premium-ui-proof/after/opportunities-zero-dark-phone.png) |
| Opportunities populated cards/table, light/dark, 1440 + 390 | [before light 1440](../assets/premium-ui-proof/before/opportunities-light-desktop.png) | [light 1440](../assets/premium-ui-proof/after/opportunities-populated-light-desktop.png), [dark 1440](../assets/premium-ui-proof/after/opportunities-populated-dark-desktop.png), [light 390 cards](../assets/premium-ui-proof/after/opportunities-populated-light-phone.png), [dark 390 cards](../assets/premium-ui-proof/after/opportunities-populated-dark-phone.png), [mobile filters open](../assets/premium-ui-proof/after/opportunities-filters-light-phone.png) |
| Applications zero, light/dark, 1440 + 390 | [before light 1440](../assets/premium-ui-proof/before/applications-light-desktop.png), [before dark 1440](../assets/premium-ui-proof/before/applications-dark-desktop.png), [before light 390](../assets/premium-ui-proof/before/applications-light-phone.png), [before dark 390](../assets/premium-ui-proof/before/applications-dark-phone.png) | [light 1440](../assets/premium-ui-proof/after/applications-zero-light-desktop.png), [light 390](../assets/premium-ui-proof/after/applications-zero-light-phone.png), [dark 1440](../assets/premium-ui-proof/after/applications-zero-dark-desktop.png), [dark 390](../assets/premium-ui-proof/after/applications-zero-dark-phone.png) |
| Applications populated + calm Gmail unconfigured, light/dark, 1440 + 390 | [before light 1440](../assets/premium-ui-proof/before/applications-light-desktop.png) | [light 1440](../assets/premium-ui-proof/after/applications-populated-light-desktop.png), [dark 1440](../assets/premium-ui-proof/after/applications-populated-dark-desktop.png), [light 390 cards](../assets/premium-ui-proof/after/applications-populated-light-phone.png), [dark 390 cards](../assets/premium-ui-proof/after/applications-populated-dark-phone.png), [mobile filters open](../assets/premium-ui-proof/after/applications-filters-light-phone.png) |
| Scraper guest, light/dark, 1440 + 390 | [before light 1440](../assets/premium-ui-proof/before/scraper-light-desktop.png), [before dark 1440](../assets/premium-ui-proof/before/scraper-dark-desktop.png), [before light 390](../assets/premium-ui-proof/before/scraper-light-phone.png), [before dark 390](../assets/premium-ui-proof/before/scraper-dark-phone.png) | [light 1440](../assets/premium-ui-proof/after/scraper-guest-light-desktop.png), [dark 1440](../assets/premium-ui-proof/after/scraper-guest-dark-desktop.png), [light 390](../assets/premium-ui-proof/after/scraper-guest-light-phone.png), [dark 390](../assets/premium-ui-proof/after/scraper-guest-dark-phone.png) |
| Profile upload + sample preview, light/dark, 1440 + 390 | [before light 1440](../assets/premium-ui-proof/before/profile-light-desktop.png), [before dark 1440](../assets/premium-ui-proof/before/profile-dark-desktop.png), [before light 390](../assets/premium-ui-proof/before/profile-light-phone.png), [before dark 390](../assets/premium-ui-proof/before/profile-dark-phone.png) | [light 1440](../assets/premium-ui-proof/after/profile-upload-light-desktop.png), [dark 1440](../assets/premium-ui-proof/after/profile-upload-dark-desktop.png), [light 390](../assets/premium-ui-proof/after/profile-upload-light-phone.png), [dark 390](../assets/premium-ui-proof/after/profile-upload-dark-phone.png) |
| Profile populated, light/dark, 1440 + 390 | [before light 1440](../assets/premium-ui-proof/before/profile-light-desktop.png) | [light 1440](../assets/premium-ui-proof/after/profile-populated-light-desktop.png), [dark 1440](../assets/premium-ui-proof/after/profile-populated-dark-desktop.png), [light 390](../assets/premium-ui-proof/after/profile-populated-light-phone.png) |
| Mobile menu with Extension footer, dark 390 | [before dark 390](../assets/premium-ui-proof/before/overview-dark-phone.png) | [after/mobile-menu-dark-phone.png](../assets/premium-ui-proof/after/mobile-menu-dark-phone.png) |
| Skeleton loading | none (blank/loading state) | [overview skeleton](../assets/premium-ui-proof/after/skeleton-overview-light-desktop.png), [opportunities skeleton](../assets/premium-ui-proof/after/skeleton-opportunities-light-desktop.png), [applications skeleton](../assets/premium-ui-proof/after/skeleton-applications-light-desktop.png) |
| Error states (mocked 500 responses) | not explicit | [overview error](../assets/premium-ui-proof/after/error-overview-light-desktop.png), [opportunities error + Retry](../assets/premium-ui-proof/after/error-opportunities-light-desktop.png), [applications error + Retry](../assets/premium-ui-proof/after/error-applications-light-desktop.png) |

Populated flows are mock-backed local previews. Zero-state "after" screenshots are mock-backed
empty API responses on the real branch UI. Every populated "after" file has the sample-data
badge drawn in the bottom-right corner.

## 5. Verification results

### 5.1 Checks run on this branch

Run from `frontend/`:

| Command | Result |
|---|---|
| `npx tsc --noEmit` | exit 0 |
| `npx vitest run` | 39 test files passed, 295 tests passed |
| `npm run build` (`tsc --noEmit && vite build`) | exit 0, built to gitignored `dashboard/app/` (455ms) |

GitHub Actions `CI Tests` (`.github/workflows/ci.yml`) runs on the pull request into `dev`:
`pytest` (SQLite + PostgreSQL layer) and frontend `npm test` + `npm run build`. The newest run
on the PR head must be green before merge; the run URL is recorded in the PR conversation. This
PR does not merge itself.

### 5.2 Real interaction checks (Playwright against local branch preview)

- Zero-state onboarding clicks:
  - `Upload resume` -> URL `?view=profile`, Profile upload view mounted.
  - `Find your first role` -> URL `?view=opportunities`, Opportunities zero panel mounted.
  - `Open Gmail sync` -> URL `?view=applications`, Applications zero panel mounted.
  - All three returned to Overview via the main nav click.
- Active nav count is 1 on every view on desktop and mobile.
- Mobile menu: opens with 5 links (48px high), one active, Extension trigger visible in the footer; choosing a view closes the menu and navigates.
- Mobile filters: Opportunities `Filters` toggle opens the panel (212px high, `aria-expanded="true"`); Applications `Filters` toggle opens its panel (221px high). Table head is hidden when cards are active; 6 rows render as 6 cards.
- Zero-state chrome: Opportunities and Applications hide their toolbar, header actions, filters, grid head, status and hint; Applications `#kjc-export-batch` exists with `disabled === true` and is not visible; Gmail bar is hidden; Scraper has exactly 1 visible "Sign in" button and `hidden` target banner/activity card.
- Overview zero panel: 3 steps present, progress text `0 of 2 required steps complete`, labelled sample pipeline preview.
- Reduced motion: media query matches under `prefers-reduced-motion: reduce`; computed transition/animation durations are `1e-05s` on `.kjc-btn` and `.kjc-nav-tab`.

### 5.3 Layout, overflow and tap targets

- Horizontal overflow (`documentElement.scrollWidth - clientWidth`) is 0 at 1440px and 390px on Overview, Opportunities, Applications, Scraper and Profile in both themes and in zero, populated, skeleton and error states.
- 390px populated Opportunities: 6 cards, min interactive height 44px.
- 390px populated Applications: 6 cards, min interactive height 44px.
- 390px Overview and Profile: tap minimum 44px; header elements are 44px high (Sign In, theme, menu, brand).
- Desktop topbar height 64px; mobile topbar height 56px; app main padding 16px 12px 40px on mobile; shell x = 0 at 390px.
- Profile mobile hero is 351px high and tabs sit directly after it (one 45px row), no flex-basis void.

### 5.4 Contrast checks

A rendered-text contrast scan (WCAG relative luminance, composited backgrounds, AA thresholds
4.5:1 for text below 18.66px and 3:1 for large text) was run in the browser on rendered pages:

| State | Text nodes scanned | AA failures | Lowest ratio | Sign In pill |
|---|---|---|---|---|
| Overview zero, light, 1440 | 38 | 0 | 4.68:1 | 6.53:1 (`#FFF9F2` on `#9A3D29`) |
| Overview zero, dark, 1440 | 38 | 0 | 6.26:1 | 6.98:1 (`#24120B` on `#E28B6C`) |
| Applications populated, light, 390 | 55 | 0 | 5.16:1 | n/a (signed in) |
| Applications populated, dark, 390 | 55 | 0 | 5.54:1 | n/a (signed in) |

An initial scan caught the signed-out "Sign In" label inheriting `--fg` on the accent pill
(2.54:1 light, 2.25:1 dark). It now uses `--accent-ink`, yielding the 6.53:1 / 6.98:1 ratios
above. Token-level checks confirm `--fg-3` is at least 5.1:1 on all light surfaces and 6.2:1 on
all dark surfaces; accent, green, amber and red status colours pass AA on all three surfaces in
both themes.

### 5.5 Loading, error and console

- Overview skeleton: 4 KPI skeleton cards in 4 equal columns (298px wide, 160px high at 1440px)
  plus 2 widget cards; main shell is 636px high and `aria-busy="true"`.
- Opportunities / Applications loading shell: 7 skeleton rows, 844px high; no blank white main.
- Error panels: Overview shows "Could not load the overview" + Retry; Opportunities shows
  "Could not load jobs" + "Server error" + Retry with toolbar `display: none`; Applications
  shows "Could not load applications" + "Server error" + Retry and gmail bar state
  "unavailable" with calm neutral styling.
- No page errors were recorded in mocked flows. Console entries were limited to expected guest
  401s, mocked 500 responses in the error test, and the Vite preview server's 403 for
  `site.webmanifest` (not an app resource failure).

## 6. Unverified, limits and out of scope

- No live authenticated production account was used. Populated Overview, Opportunities,
  Applications and Profile were verified against Playwright API route mocks only; they are
  labelled `LOCAL PREVIEW - SAMPLE DATA`. Real backend response variance (large result sets,
  unusual field shapes) was not exercised.
- Gmail OAuth connect, sync and review actions were not clicked. `gmailReviewPanel.ts` and its
  test are untouched by design; only the neutral unconfigured/unavailable bar styling was
  verified, and an `/api/integrations/gmail/status` 401/500 response was checked to confirm the
  calm unavailable treatment.
- Resume PDF upload/parse, AI copilot generation, AI key validation, document deletion and
  job application generation were not run end-to-end. The upload empty state and sample preview
  were verified; existing flows were left intact.
- Populated Job Scraper runs, logs and schedule were not visually exercised; only the guest
  state and its single sign-in prompt were verified.
- The first-login welcome modal (`views/common/welcomeModal.ts`) was not restyled or verified in
  this PR; it remains out of the six audited surfaces and its behavior is unchanged.
- Accessibility was checked by automated rendering contrast scan, DOM labels/roles and
  reduced-motion emulation. No screen reader (NVDA/VoiceOver), keyboard-only full walkthrough or
  real iOS/Android device pass was performed.
- The Cloudflare Workers preview check for PR #80 (Gmail sync) was already red. This branch does
  not touch Gmail sync files, does not rebase on PR #80, and does not attempt to fix that
  preview. No workflow files were changed.

## 7. Deploy consequence

- No file under `.github/workflows/` is modified by this PR. There is no `deploy.yml` in the
  repository; the existing deploy workflow is `.github/workflows/deploy-dev.yml`.
- This PR branch itself deploys nothing when pushed. Opening the PR runs only `CI Tests`
  (pytest + frontend test/build); it does not run a deploy workflow.
- If this PR is later merged into `dev`, the push to `dev` triggers `deploy-dev.yml`:
  it pushes `dev` to the Oracle dev server at `/opt/karriere-pipeline-dev`, runs
  `npm ci --silent && npm run build` in `frontend/` there, and restarts
  `docker-compose.dev.yml`. That is the development deployment only.
- Production (`saarathi.dev` frontend and `api.saarathi.dev`) is not changed by this PR or by a
  merge to `dev`. `docker.yml` and `live-portal-smoke.yml` are unchanged.
- This PR is not merged by the author; merge is left to the repository owner after the newest
  `CI Tests` run on the PR head is green.

## 8. File map

- Design system tokens and global layer: `frontend/src/styles/tokens.css`,
  `frontend/src/styles/premium.css`, `frontend/src/main.ts`.
- Shell, icons, skeletons: `frontend/src/ui/shell.ts`, `frontend/src/ui/icons.ts`,
  `frontend/src/ui/skeleton.ts`.
- Zero state: `frontend/src/views/common/onboardingChecklist.ts` (+ test),
  `frontend/src/views/overview/overviewView.ts` (+ test),
  `frontend/src/views/dashboard/dashboard.css`.
- Opportunities: `frontend/src/views/jobs/jobsView.ts` (+ tests unchanged except placeholders),
  `frontend/src/views/jobs/jobs.css`, `frontend/src/views/jobs/drawer.ts`.
- Applications: `frontend/src/views/crm/crmView.ts` (+ tests), `frontend/src/views/crm/crm.css`,
  `frontend/src/views/crm/columns.ts` (+ test), `frontend/src/views/crm/crmDrawer.ts`.
  `frontend/src/views/crm/gmailReviewPanel.ts` and its test are NOT modified.
- Scraper: `frontend/src/views/scraper/scraperView.ts` (+ test), `scraper.css`.
- Profile: `frontend/src/views/profile/resumeUploader.ts`, `profile.css`,
  `aiCopilotDialog.ts`, `aiKeysManager.ts`, `filterRulesEditor.ts`.
- Auth fallback and system view: `frontend/src/views/common/authModal.ts`,
  `frontend/src/views/system/systemView.ts` (+ test).
- Dependency: `frontend/package.json`, `frontend/package-lock.json` add `@fontsource/fraunces`
  only.
- Proof: `docs/assets/premium-ui-proof/before/` (20 live screenshots) and
  `docs/assets/premium-ui-proof/after/` (44 branch screenshots).

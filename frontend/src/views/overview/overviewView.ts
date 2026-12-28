import "../dashboard/dashboard.css";

import { api } from "../../api/client";
import { renderIcon } from "../../ui/icons";
import type { FunnelStatsResponse } from "../../api/types";
import { escapeHtml } from "../../utils";
import { renderKpiSkeletonStrip, renderWidgetSkeleton } from "../../ui/skeleton";
import { renderOnboardingChecklist } from "../common/onboardingChecklist";
import {
  getGlobalDateRange,
  setGlobalDateRange,
  onGlobalDateRangeChanged,
  renderDateRangeControl,
  type DateRange,
} from "../../ui/dateRange";
import { createDrawer, type Drawer } from "../jobs/drawer";

export interface OverviewState {
  dateOverride: DateRange | null;
}

export type OverviewNavView = "overview" | "opportunities" | "applications" | "profile" | "scraper" | "system";

/**
 * Move between workspaces with the same URL + history contract the shell uses.
 * Pushes the new URL first, then dispatches popstate so the app router mounts
 * the target view with its query parameters intact (no stale section params).
 */
export function navigateToView(view: OverviewNavView, params: Record<string, string> = {}): void {
  const url = new URL(window.location.href);
  const keep = new Set(["token", "verified"]);
  for (const key of Array.from(url.searchParams.keys())) {
    if (!keep.has(key)) url.searchParams.delete(key);
  }
  if (view !== "overview") {
    url.searchParams.set("view", view);
  }
  for (const [key, value] of Object.entries(params)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  if (view !== "profile") url.hash = "";
  window.history.pushState({ view }, "", `${url.pathname}${url.search ? url.search : ""}${url.hash}`);
  window.dispatchEvent(new PopStateEvent("popstate", { state: { view } }));
}

export function formatCandidateGreeting(
  name?: string,
  hour: number = new Date().getHours()
): string {
  let salutation = "Good day";
  if (hour < 12) salutation = "Good morning";
  else if (hour < 18) salutation = "Good afternoon";
  else salutation = "Good evening";

  const cleaned = (name || "").trim();
  // Seeded/blank profiles use "Your Name" as a placeholder; never greet the user as "Your".
  const isPlaceholder = /^your(\s+full)?\s+name$/i.test(cleaned) || cleaned.includes("@");
  const firstName = cleaned && !isPlaceholder ? cleaned.split(/\s+/)[0] : "";
  return firstName ? `${salutation}, ${firstName}` : `${salutation}`;
}

export interface OverviewStageRow {
  key: "applied" | "screening" | "interview" | "offer" | "rejected";
  label: string;
  count: number;
}

/** Real application stages from the tracker snapshot, zero-safe. */
export function buildStageRows(stats: FunnelStatsResponse): OverviewStageRow[] {
  const stages = stats.stages;
  return [
    { key: "applied", label: "Applied", count: Number(stages?.applied ?? 0) },
    { key: "screening", label: "Screening", count: Number(stages?.screening ?? 0) },
    { key: "interview", label: "Interview", count: Number(stages?.interview ?? 0) },
    { key: "offer", label: "Offer", count: Number(stages?.offer ?? 0) },
    { key: "rejected", label: "Rejected", count: Number(stages?.rejected ?? 0) },
  ];
}

export function overviewHeading(
  name?: string,
  hour: number = new Date().getHours()
): string {
  const cleaned = (name || "").trim();
  const isPlaceholder = /^your(\s+full)?\s+name$/i.test(cleaned) || cleaned.includes("@");
  return cleaned && !isPlaceholder ? formatCandidateGreeting(cleaned, hour) : "Overview";
}

export async function mountOverviewView(root: HTMLElement): Promise<() => void> {
  const drawer = createDrawer();

  root.innerHTML = `
    <div class="kjc-dash-shell">
      <header class="kjc-dash-header kjc-page-header">
        <div class="kjc-dash-title-group kjc-title-block">
          <span class="kjc-eyebrow">Workspace overview</span>
          <div class="kjc-dash-title-row">
            <h1 id="kjc-overview-title">Overview</h1>
            <span class="kjc-health-pill kjc-health-pill--idle" id="kjc-health-pill" title="Live status from your pipeline data">
              <span class="kjc-health-dot"><span class="kjc-pulse-ring"></span></span>
              <span id="kjc-health-label">Checking pipeline…</span>
            </span>
          </div>
          <p class="kjc-dash-subtitle" id="kjc-overview-subtitle">Your roles, applications and next steps in one place.</p>
        </div>
        <div class="kjc-dash-header-actions">
          <div id="kjc-overview-date-slot" class="kjc-dash-date-slot"></div>
          <button type="button" class="kjc-dash-refresh-btn" id="kjc-overview-refresh">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/></svg>
            <span>Refresh</span>
          </button>
        </div>
      </header>

      <div id="kjc-overview-onboarding-slot" class="kjc-dash-slot kjc-dash-slot--onboarding" hidden></div>
      <div id="kjc-overview-content" class="kjc-dash-content">
        ${renderKpiSkeletonStrip(4)}
        <div class="kjc-dash-skeleton-row">${renderWidgetSkeleton(4, 38)}</div>
      </div>
    </div>
  `;

  root.appendChild(drawer.element);

  const dateSlot = root.querySelector<HTMLDivElement>("#kjc-overview-date-slot")!;
  const contentEl = root.querySelector<HTMLDivElement>("#kjc-overview-content")!;
  const refreshBtn = root.querySelector<HTMLButtonElement>("#kjc-overview-refresh");
  const titleEl = root.querySelector<HTMLHeadingElement>("#kjc-overview-title");
  const subtitleEl = root.querySelector<HTMLParagraphElement>("#kjc-overview-subtitle");
  const healthPill = root.querySelector<HTMLSpanElement>("#kjc-health-pill");
  const healthLabel = root.querySelector<HTMLSpanElement>("#kjc-health-label");
  const onboardingSlot = root.querySelector<HTMLDivElement>("#kjc-overview-onboarding-slot");

  const DEFAULT_SUBTITLE = "Your roles, applications and next steps in one place.";
  const ZERO_SUBTITLE = "Set up your workspace in three clear steps.";

  const setHealth = (state: "active" | "idle" | "error"): void => {
    if (!healthPill || !healthLabel) return;
    healthPill.classList.toggle("kjc-health-pill--idle", state !== "active");
    healthLabel.textContent =
      state === "active" ? "Pipeline active" : state === "idle" ? "No roles yet" : "Status unavailable";
  };

  const renderDateSlot = () => {
    dateSlot.replaceChildren(
      renderDateRangeControl({
        currentRange: getGlobalDateRange(),
        onSelect: (newRange) => {
          setGlobalDateRange(newRange);
        },
      })
    );
  };

  renderDateSlot();
  const unsubscribeGlobal = onGlobalDateRangeChanged(() => {
    renderDateSlot();
    void loadData();
  });

  async function loadData(): Promise<void> {
    if (!contentEl) return;
    try {
      contentEl.hidden = false;
      contentEl.innerHTML = `
        ${renderKpiSkeletonStrip(4)}
        <div class="kjc-dash-skeleton-row">${renderWidgetSkeleton(4, 38)}</div>
      `;
      if (onboardingSlot) {
        onboardingSlot.hidden = true;
        onboardingSlot.innerHTML = "";
      }

      const activeRange = getGlobalDateRange();
      const params: { start_date?: string | null; end_date?: string | null; days?: number | null } = {};
      if (activeRange.preset === "7d") {
        params.days = 7;
      } else if (activeRange.preset === "30d") {
        params.days = 30;
      } else if (activeRange.preset === "today") {
        params.days = 1;
      } else if (activeRange.preset === "custom") {
        if (activeRange.start) params.start_date = activeRange.start;
        if (activeRange.end) params.end_date = activeRange.end;
      }

      let stats: FunnelStatsResponse;
      try {
        stats = await api.funnelStats(params);
      } catch (err) {
        setHealth("error");
        if (healthPill) healthPill.hidden = false;
        if (subtitleEl) subtitleEl.textContent = DEFAULT_SUBTITLE;
        contentEl.innerHTML = `
          <div class="kjc-empty-state kjc-dash-error-state">
            <div class="kjc-empty-title">Could not load the overview</div>
            <div class="kjc-empty-sub">${escapeHtml(err instanceof Error ? err.message : String(err))}</div>
            <button type="button" class="kjc-btn kjc-btn-primary" id="kjc-overview-retry">Retry</button>
          </div>`;
        contentEl.querySelector("#kjc-overview-retry")?.addEventListener("click", () => void loadData());
        return;
      }
      const profile = await api.candidateProfile().catch(() => null);

      const candidateName = profile?.personal_info?.name;
      if (titleEl) {
        titleEl.textContent = overviewHeading(candidateName);
      }

      const totalJobs = stats.counts?.total_jobs ?? 0;
      const totalApproved = stats.counts?.total_approved ?? 0;
      const totalApplied = stats.counts?.total_applied ?? (stats.stages?.applied ?? 0);
      const readySubmitCount = stats.counts?.ready_to_submit_count ?? (stats.ready_to_submit?.length ?? 0);
      const readyGenCount = stats.counts?.uncompiled_approved_count ?? (stats.ready_to_generate?.length ?? 0);
      const isZeroWorkspace =
        totalJobs === 0 &&
        totalApproved === 0 &&
        totalApplied === 0 &&
        readySubmitCount === 0 &&
        readyGenCount === 0;

      if (isZeroWorkspace) {
        setHealth("idle");
        if (healthPill) healthPill.hidden = true;
        if (dateSlot) dateSlot.hidden = true;
        if (refreshBtn) refreshBtn.hidden = true;
        if (subtitleEl) subtitleEl.textContent = ZERO_SUBTITLE;
        contentEl.hidden = true;
        contentEl.innerHTML = "";
        if (onboardingSlot) {
          onboardingSlot.hidden = false;
          onboardingSlot.innerHTML = "";
          const checklist = renderOnboardingChecklist(
            {
              hasCv: profile?.has_profile ?? false,
              hasJobs: false,
              hasMatchScore: false,
              hasApplication: false,
            },
            {
              onUploadCv: () => navigateToView("profile"),
              onImportJobs: () => navigateToView("opportunities"),
              onOpenQueue: () => navigateToView("applications"),
              onConnectGmail: () => navigateToView("applications"),
            }
          );
          if (checklist) onboardingSlot.appendChild(checklist);
        }
        return;
      }

      setHealth("active");
      if (healthPill) healthPill.hidden = false;
      if (dateSlot) dateSlot.hidden = false;
      if (refreshBtn) refreshBtn.hidden = false;
      if (subtitleEl) subtitleEl.textContent = DEFAULT_SUBTITLE;
      if (onboardingSlot) {
        onboardingSlot.hidden = true;
        onboardingSlot.innerHTML = "";
      }
      contentEl.hidden = false;

      renderOverview(contentEl, stats, activeRange, drawer);
    } catch (error) {
      setHealth("error");
      contentEl.innerHTML = `
        <div class="kjc-dash-error kjc-dash-error-state">
          <div>Could not load overview metrics (${escapeHtml(String(error))}).</div>
          <button type="button" class="kjc-dash-refresh-btn" id="kjc-overview-retry">Retry</button>
        </div>
      `;
      contentEl.querySelector("#kjc-overview-retry")?.addEventListener("click", () => {
        void loadData();
      });
    }
  }

  refreshBtn?.addEventListener("click", () => {
    void loadData();
  });

  await loadData();
  return () => {
    unsubscribeGlobal();
  };
}

export function renderOverview(
  container: HTMLElement,
  stats: FunnelStatsResponse,
  range: DateRange,
  drawer?: Drawer
): void {
  const counts = {
    total_jobs: stats.counts?.total_jobs ?? 0,
    total_approved: stats.counts?.total_approved ?? 0,
    ready_to_submit: stats.counts?.ready_to_submit_count ?? (stats.ready_to_submit?.length ?? 0),
    total_applied: stats.counts?.total_applied ?? (stats.stages?.applied ?? 0),
  };

  const readySubmit = stats.ready_to_submit ?? [];
  const readyGen = stats.ready_to_generate ?? [];
  const clampPct = (value: number) => Math.max(0, Math.min(100, Math.round(value)));
  const matchRate = counts.total_jobs > 0 ? clampPct((counts.total_approved / counts.total_jobs) * 100) : 0;
  const progressBase = counts.total_approved > 0 ? counts.total_approved : counts.total_jobs;
  const submitRate = progressBase > 0 ? clampPct((counts.ready_to_submit / progressBase) * 100) : 0;
  const appliedRate = progressBase > 0 ? clampPct((counts.total_applied / progressBase) * 100) : 0;
  // Funnel bars share one base (the largest step) so a later stage can never
  // render wider than an earlier stage with more records.
  const funnelMax = Math.max(counts.total_jobs, counts.total_approved, counts.total_applied);
  const funnelWidth = (value: number) => (funnelMax > 0 ? clampPct((value / funnelMax) * 100) : 0);

  const stageRows = buildStageRows(stats);
  const stageMax = Math.max(1, ...stageRows.map((row) => row.count));
  const stageTotal = stageRows.reduce((sum, row) => sum + row.count, 0);

  container.innerHTML = `
    <div class="kjc-kpi-grid kjc-kpi-bento">
      <button type="button" class="kjc-kpi-card kjc-kpi-card--discovered" data-nav-view="opportunities" aria-label="Open Opportunities. ${counts.total_jobs.toLocaleString()} discovered roles.">
        <span class="kjc-kpi-header">
          <span class="kjc-kpi-label">Discovered Roles</span>
          <span class="kjc-kpi-icon-chip" aria-hidden="true">${renderIcon("Search", { size: 15 })}</span>
        </span>
        <span class="kjc-kpi-num">${counts.total_jobs.toLocaleString()}</span>
        <span class="kjc-kpi-sub">${range.preset === "all" ? "Total roles in database" : `${(stats.counts?.total_jobs_all_time ?? counts.total_jobs).toLocaleString()} all time`}</span>
        <span class="kjc-kpi-meter" aria-hidden="true"><span style="width: ${counts.total_jobs > 0 ? 100 : 0}%"></span></span>
        <span class="kjc-kpi-go">View roles <span aria-hidden="true">→</span></span>
      </button>

      <button type="button" class="kjc-kpi-card kjc-kpi-card--matches" data-nav-view="opportunities" aria-label="Open Opportunities. ${counts.total_approved.toLocaleString()} AI matches.">
        <span class="kjc-kpi-header">
          <span class="kjc-kpi-label">AI Matches</span>
          <span class="kjc-kpi-icon-chip" aria-hidden="true">${renderIcon("Target", { size: 15 })}</span>
        </span>
        <span class="kjc-kpi-num">${counts.total_approved.toLocaleString()}</span>
        <span class="kjc-kpi-sub">Fit score ≥ 80% · ${matchRate}% match rate</span>
        <span class="kjc-kpi-meter" aria-hidden="true"><span style="width: ${matchRate}%"></span></span>
        <span class="kjc-kpi-go">View matches <span aria-hidden="true">→</span></span>
      </button>

      <button type="button" class="kjc-kpi-card kjc-kpi-card--ready" data-nav-view="applications" data-nav-status="prepared" data-nav-date="all" aria-label="Open Applications. ${counts.ready_to_submit.toLocaleString()} ready to submit.">
        <span class="kjc-kpi-header">
          <span class="kjc-kpi-label">Ready to Submit</span>
          <span class="kjc-kpi-icon-chip" aria-hidden="true">${renderIcon("FileText", { size: 15 })}</span>
        </span>
        <span class="kjc-kpi-num">${counts.ready_to_submit.toLocaleString()}</span>
        <span class="kjc-kpi-sub">Application materials ready</span>
        <span class="kjc-kpi-meter" aria-hidden="true"><span style="width: ${submitRate}%"></span></span>
        <span class="kjc-kpi-go">Review queue <span aria-hidden="true">→</span></span>
      </button>

      <button type="button" class="kjc-kpi-card kjc-kpi-card--applied" data-nav-view="applications" data-nav-status="applied" data-nav-date="all" aria-label="Open Applications. ${counts.total_applied.toLocaleString()} marked as applied.">
        <span class="kjc-kpi-header">
          <span class="kjc-kpi-label">Marked as applied</span>
          <span class="kjc-kpi-icon-chip" aria-hidden="true">${renderIcon("CheckCircle2", { size: 15 })}</span>
        </span>
        <span class="kjc-kpi-num">${counts.total_applied.toLocaleString()}</span>
        <span class="kjc-kpi-sub">Marked as sent in your CRM (your own record, not proof of delivery)</span>
        <span class="kjc-kpi-meter" aria-hidden="true"><span style="width: ${appliedRate}%"></span></span>
        <span class="kjc-kpi-go">Open tracker <span aria-hidden="true">→</span></span>
      </button>
    </div>

    ${stats.computed_at ? `<div class="kjc-overview-updated" title="Metrics computed at ${escapeHtml(stats.computed_at)}">Updated ${escapeHtml(new Date(stats.computed_at).toLocaleTimeString())}</div>` : ""}

    <div class="kjc-dash-grid">
      <div class="kjc-dash-col">
        <section class="kjc-dash-card kjc-dash-actions" aria-labelledby="kjc-actions-title">
          <div class="kjc-dash-card-header">
            <div>
              <h2 class="kjc-dash-card-title" id="kjc-actions-title">Priority Actions</h2>
              <div class="kjc-dash-card-desc">Applications ready for submission or tailored generation</div>
            </div>
            <button type="button" class="kjc-card-link-btn" id="kjc-view-all-apps">
              View Applications ↗
            </button>
          </div>

          <div class="kjc-dash-items-list">
            ${
              readySubmit.length === 0
                ? `
                <div class="kjc-empty-state">
                  <div class="kjc-empty-icon" aria-hidden="true">${renderIcon("Check", { size: 18 })}</div>
                  <div class="kjc-empty-title">All caught up</div>
                  <div class="kjc-empty-sub">No applications are waiting for review.</div>
                </div>`
                : readySubmit
                    .slice(0, 5)
                    .map(
                      (app) => `
                <div class="kjc-dash-row-item kjc-dash-submit-row">
                  <span class="kjc-row-avatar" aria-hidden="true">${escapeHtml((app.company || "?").charAt(0).toUpperCase())}</span>
                  <div class="kjc-dash-item-info">
                    <div class="kjc-dash-item-title">${escapeHtml(app.position || "Application")}</div>
                    <div class="kjc-dash-item-sub">${escapeHtml(app.company || "Company")}</div>
                  </div>
                  <span class="kjc-stage-pill accent kjc-row-stage">${escapeHtml(app.status || "Prepared")}</span>
                  <button type="button" class="kjc-dash-action-btn kjc-overview-submit-btn" data-id="${app.id ?? ""}" data-company="${escapeHtml(app.company || "")}">Review ↗</button>
                </div>
              `
                    )
                    .join("")
            }
          </div>
        </section>

        <section class="kjc-dash-card kjc-dash-stages" aria-labelledby="kjc-stages-title">
          <div class="kjc-dash-card-header">
            <div>
              <h2 class="kjc-dash-card-title" id="kjc-stages-title">Pipeline stages</h2>
              <div class="kjc-dash-card-desc">Tracked records by stage in Applications</div>
            </div>
            <button type="button" class="kjc-card-link-btn" id="kjc-view-stages-apps">
              Open Applications ↗
            </button>
          </div>

          <div class="kjc-dash-items-list">
            <div class="kjc-stage-rows" role="list" aria-label="Applications by stage">
              ${stageRows
                .map((row) => {
                  const width = row.count > 0 ? Math.max(4, clampPct((row.count / stageMax) * 100)) : 0;
                  return `
                <div class="kjc-stage-row" role="listitem" data-stage="${row.key}">
                  <span class="kjc-stage-name">${row.label}</span>
                  <span class="kjc-stage-track" aria-hidden="true"><span class="kjc-stage-bar kjc-stage-bar--${row.key}" style="width: ${width}%"></span></span>
                  <span class="kjc-stage-count">${row.count.toLocaleString()}</span>
                </div>`;
                })
                .join("")}
            </div>
            <div class="kjc-stage-foot">${stageTotal > 0 ? `${stageTotal.toLocaleString()} records across tracked stages` : "No tracked application records yet."}</div>
          </div>
        </section>
      </div>

      <div class="kjc-dash-col">
        <section class="kjc-dash-card kjc-dash-conversion" aria-labelledby="kjc-conversion-title">
          <div class="kjc-dash-card-header">
            <div>
              <h2 class="kjc-dash-card-title" id="kjc-conversion-title">Pipeline Conversion</h2>
              <div class="kjc-dash-card-desc">Funnel performance (${escapeHtml(range.label)})</div>
            </div>
            <button type="button" class="kjc-card-link-btn" id="kjc-view-all-opps">
              View Opportunities ↗
            </button>
          </div>

          <div class="kjc-dash-items-list">
            <div class="kjc-funnel-strip">
              <div class="kjc-funnel-step">
                <span class="kjc-funnel-label">Discovered Roles</span>
                <span class="kjc-funnel-num">${counts.total_jobs.toLocaleString()}</span>
                <span class="kjc-funnel-bar"><span style="width: ${funnelWidth(counts.total_jobs)}%"></span></span>
              </div>
              <span class="kjc-funnel-arrow" aria-hidden="true">→</span>
              <div class="kjc-funnel-step">
                <span class="kjc-funnel-label">AI Approved</span>
                <span class="kjc-funnel-num">${counts.total_approved.toLocaleString()}</span>
                <span class="kjc-funnel-bar"><span style="width: ${funnelWidth(counts.total_approved)}%"></span></span>
              </div>
              <span class="kjc-funnel-arrow" aria-hidden="true">→</span>
              <div class="kjc-funnel-step">
                <span class="kjc-funnel-label">Marked applied</span>
                <span class="kjc-funnel-num">${counts.total_applied.toLocaleString()}</span>
                <span class="kjc-funnel-bar"><span style="width: ${funnelWidth(counts.total_applied)}%"></span></span>
              </div>
            </div>
            <div class="kjc-funnel-meta">
              <span><strong>${matchRate}%</strong> match rate</span>
              <span><strong>${submitRate}%</strong> materials ready</span>
              <span><strong>${appliedRate}%</strong> marked applied</span>
            </div>
            ${
              counts.total_jobs === 0 && counts.total_approved === 0 && counts.total_applied === 0
                ? `<div class="kjc-dash-note">No pipeline activity recorded in this period (${escapeHtml(range.label)}). Select "All time" in the top bar to view full history.</div>`
                : ""
            }

            ${
              readyGen.length > 0
                ? `
                <div class="kjc-dash-subsection">
                  <div class="kjc-dash-subsection-title">Top High-Match Opportunities</div>
                  ${readyGen
                    .slice(0, 4)
                    .map(
                      (j) => `
                    <div class="kjc-dash-row-item kjc-dash-match-row" data-id="${escapeHtml(String(j.id || ""))}" title="${escapeHtml(j.title || "")}">
                      <span class="kjc-row-avatar" aria-hidden="true">${escapeHtml((j.company || "?").charAt(0).toUpperCase())}</span>
                      <div class="kjc-dash-item-info">
                        <div class="kjc-dash-item-title" title="${escapeHtml(j.title || "")}">${escapeHtml(j.title || "Job")}</div>
                        <div class="kjc-dash-item-sub">${escapeHtml(j.company || "")}${j.location ? ` · ${escapeHtml(String(j.location))}` : ""}</div>
                      </div>
                      <span class="kjc-score-pill ${Number(j.score ?? 0) >= 80 ? "hi" : Number(j.score ?? 0) >= 60 ? "md" : "lo"}" title="AI fit score">${j.score != null ? `${j.score}%` : "-"}</span>
                      <button type="button" class="kjc-dash-action-btn kjc-overview-review-btn" data-query="${escapeHtml(j.title || j.company || "")}" data-id="${escapeHtml(String(j.id || ""))}" aria-label="Review ${escapeHtml(j.title || "Job")}">Review ↗</button>
                    </div>
                  `
                    )
                    .join("")}
                </div>
              `
                : ""
            }
          </div>
        </section>
      </div>
    </div>
  `;

  // KPI cards double as navigation entry points into the matching workspace.
  container.querySelectorAll<HTMLButtonElement>(".kjc-kpi-card[data-nav-view]").forEach((card) => {
    card.addEventListener("click", () => {
      const view = card.dataset.navView as OverviewNavView | undefined;
      if (!view) return;
      const params: Record<string, string> = {};
      if (card.dataset.navStatus) params.status = card.dataset.navStatus;
      if (card.dataset.navDate) params.date = card.dataset.navDate;
      navigateToView(view, params);
    });
  });

  container.querySelector("#kjc-view-all-apps")?.addEventListener("click", () => {
    navigateToView("applications", { date: "all" });
  });
  container.querySelector("#kjc-view-stages-apps")?.addEventListener("click", () => {
    navigateToView("applications", { date: "all" });
  });
  container.querySelector("#kjc-view-all-opps")?.addEventListener("click", () => {
    navigateToView("opportunities");
  });

  container.querySelectorAll<HTMLButtonElement>(".kjc-overview-submit-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const company = btn.dataset.company || "";
      navigateToView("applications", company ? { q: company, date: "all" } : { date: "all" });
    });
  });

  const handleOpenJob = (idStr?: string, queryStr?: string) => {
    if (drawer && idStr) {
      const match = readyGen.find((item) => String(item.id) === idStr);
      if (match) {
        drawer.open(match as any);
        return;
      }
    }
    const q = queryStr || "";
    navigateToView("opportunities", q ? { q } : {});
  };

  container.querySelectorAll<HTMLButtonElement>(".kjc-overview-review-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      handleOpenJob(btn.dataset.id, btn.dataset.query);
    });
  });
}

/** Gmail job-mail sync + human review queue panel for the CRM view.
 *
 * Phase 1 is review-only: Saarathi classifies job emails and waits. Every
 * status or timeline change requires an explicit Confirm click by the user;
 * Dismiss is terminal. The UI keeps health, watch/polling state, AI
 * confidence, and unclassified reasons visible instead of hiding failures.
 */

import { api } from "../../api/client";
import { escapeHtml } from "../../utils";

interface GmailWatchStatus {
  status?: string;
  active?: boolean;
  expiration?: string | null;
  error?: string | null;
  topic_configured?: boolean;
  last_attempt_at?: string | null;
}

interface GmailStatusResponse {
  connected: boolean;
  email: string | null;
  last_synced_at: string | null;
  oauth_configured?: boolean;
  sync_health?: string;
  sync_health_reason?: string | null;
  last_error?: string | null;
  last_error_code?: string | null;
  last_sync_status?: string | null;
  watch?: GmailWatchStatus;
  polling?: { interval_seconds?: number; interval_minutes?: number; last_poll_at?: string | null };
  pending_review_count?: number;
  important_review_count?: number;
}

interface ReviewApplication {
  id: number;
  company?: string | null;
  role?: string | null;
  status?: string | null;
}

interface EmailReviewItem {
  id: number;
  application_id: number | null;
  raw_category?: string | null;
  suggested_status?: string | null;
  confidence?: number;
  extracted_company?: string | null;
  extracted_role?: string | null;
  reason?: string | null;
  sender?: string | null;
  subject?: string | null;
  received_at?: string | null;
  matched_company?: string | null;
  matched_role?: string | null;
  current_status?: string | null;
  event_type?: string | null;
  type_label?: string | null;
  action?: string | null;
  deadline?: string | null;
  evidence_quote?: string | null;
  email_snippet?: string | null;
  match_confidence?: number;
  classification_status?: string | null;
  unclassified_reason?: string | null;
  priority?: string | null;
  low_confidence?: boolean;
  requires_application?: boolean;
  notification_error?: string | null;
}

interface ReviewsResponse {
  items: EmailReviewItem[];
  applications?: ReviewApplication[];
  pending_count?: number;
  important_count?: number;
}

interface InboundStatusResponse {
  address: string;
  token_prefix: string;
  configured: boolean;
}

const MAIL_ICON = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>`;

const GMAIL_ERROR_MESSAGES: Record<string, string> = {
  invalid_client: "Gmail sign-in is not configured correctly on the server. Check the Google OAuth client credentials.",
  redirect_uri_mismatch: "Google rejected the callback address. Add this site's Gmail callback URL in Google Cloud Console.",
  invalid_grant: "Gmail access expired or was revoked. Click Reconnect Gmail to authorize again.",
  missing_refresh_token: "Google did not send a long-lived permission. Remove Saarathi from your Google account permissions, then connect again.",
  access_denied: "Gmail connection was cancelled. No mail was accessed.",
  invalid_state: "The Gmail connection session expired. Click Connect Gmail and try again.",
  missing_code: "Google did not return a sign-in code. Please try again.",
  not_configured: "Gmail sync is not configured on this server.",
  token_exchange_failed: "Could not finish Gmail sign-in with Google. Please try again.",
  profile_failed: "Could not read your Gmail address from Google. Please try again.",
  connection_failed: "Could not save the Gmail connection. Please try again.",
};

type PanelBarState =
  | "loading"
  | "connected"
  | "available"
  | "needs_reconnect"
  | "unconfigured"
  | "error";

function consumeGmailCallbackParam(): { error?: string; connected?: boolean } {
  if (typeof window === "undefined") return {};
  try {
    const url = new URL(window.location.href);
    const err = url.searchParams.get("gmail_error");
    const gmail = url.searchParams.get("gmail");
    if (!err && !gmail) return {};
    url.searchParams.delete("gmail_error");
    url.searchParams.delete("gmail");
    window.history.replaceState({}, "", url.pathname + url.search + url.hash);
    return { error: err || undefined, connected: gmail === "connected" };
  } catch {
    return {};
  }
}

function errorMessage(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  return String(err || "Unknown error");
}

function formatWhen(value: string | null | undefined, fallback = "Not yet"): string {
  if (!value) return fallback;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  try {
    return new Intl.DateTimeFormat(undefined, {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(date);
  } catch {
    return date.toISOString().slice(0, 16).replace("T", " ");
  }
}

function plainReason(raw: string | null | undefined): string {
  const text = String(raw || "").trim();
  if (!text) return "Unknown problem. Try again or reconnect Gmail.";
  const lower = text.toLowerCase();
  if (lower.includes("watch_not_configured") || lower.includes("pubsub_topic")) {
    return "Push updates are not set up. Polling still checks mail on a schedule.";
  }
  if (lower.includes("invalid_grant") || lower.includes("revoked") || lower.includes("expired") || lower.includes("reconnect")) {
    return "Gmail access was revoked or expired. Reconnect Gmail to keep syncing.";
  }
  if (lower.includes("watch")) {
    return "Automatic Gmail updates could not be renewed. Polling still checks mail, and the server logs record the failure.";
  }
  if (lower.includes("pubsub") || lower.includes("pub/sub") || lower.includes("webhook")) {
    return "Gmail push notifications reported an error. Polling still checks mail, and the server logs record the failure.";
  }
  if (lower.includes("resync") || lower.includes("history")) {
    return "Gmail history needed a reset. Saarathi rechecked the last 14 days and kept only new messages.";
  }
  if (lower.includes("quota") || lower.includes("rate limit") || lower.includes("429")) {
    return "The AI quota or rate limit blocked classification. Messages wait as unclassified.";
  }
  if (lower.includes("missing") && lower.includes("key")) {
    return "No Gemini key is connected. Messages wait as unclassified until you add your own key in Settings > AI keys.";
  }
  if (lower.includes("key") || lower.includes("byok") || lower.includes("gemini")) {
    return "Classification needs a working Gemini key in Settings > AI keys. Messages wait as unclassified.";
  }
  if (lower.includes("classif") || lower.includes("ai_")) {
    return "AI classification failed for at least one message. It waits as unclassified for manual review.";
  }
  return text.length > 240 ? `${text.slice(0, 237)}...` : text;
}

function unclassifiedCopy(reason: string | null | undefined): string {
  const text = String(reason || "").trim();
  const lower = text.toLowerCase();
  if (lower.includes("key") || lower.includes("byok") || lower.includes("gemini")) {
    return "No working Gemini key was available, so Saarathi could not classify this message. Add or check your own key in Settings > AI keys, or review it manually below.";
  }
  if (lower.includes("quota") || lower.includes("rate") || lower.includes("429")) {
    return "The Gemini key hit its quota or rate limit, so Saarathi could not classify this message. Review it manually or try again later.";
  }
  if (lower.includes("json") || lower.includes("schema") || lower.includes("invalid") || lower.includes("validat")) {
    return "The AI answer could not be read reliably, so this message is unclassified. Please review it manually.";
  }
  if (text) {
    return `Saarathi could not classify this message (${plainReason(text)}). Please review it manually.`;
  }
  return "Saarathi could not classify this message. Please review it manually.";
}

function isUnclassifiedItem(item: EmailReviewItem): boolean {
  return item.classification_status === "unclassified" || !item.event_type;
}

function isLowConfidenceItem(item: EmailReviewItem): boolean {
  if (isUnclassifiedItem(item)) return false;
  if (item.event_type === "not_job_mail") return false;
  if (typeof item.low_confidence === "boolean") return item.low_confidence;
  return Number(item.confidence || 0) < 0.7;
}

function requiresApplication(item: EmailReviewItem): boolean {
  if (typeof item.requires_application === "boolean") return item.requires_application;
  return item.event_type === "interview_invite" || item.event_type === "rejection";
}

function typeKeyFor(item: EmailReviewItem): string {
  if (isUnclassifiedItem(item)) return "unclassified";
  return item.event_type || "unclassified";
}

function typeLabelFor(item: EmailReviewItem): string {
  if (isUnclassifiedItem(item)) return item.type_label || "Unclassified";
  if (item.type_label) return item.type_label;
  return String(item.event_type || "Job mail").replace(/_/g, " ");
}

function companyFor(item: EmailReviewItem): string {
  return item.extracted_company || item.matched_company || "Company not identified";
}

function roleFor(item: EmailReviewItem): string {
  return item.extracted_role || item.matched_role || "Role not specified";
}

function applicationOptionLabel(app: ReviewApplication): string {
  const company = app.company || "Untitled company";
  const role = app.role || "Untitled role";
  return app.status ? `${company}: ${role} (${app.status})` : `${company}: ${role}`;
}

function confirmEffectText(item: EmailReviewItem, selectedAppId: number | null): string {
  const appChosen = selectedAppId != null;
  switch (item.event_type) {
    case "interview_invite":
      return appChosen ? "Marks the selected application as Interview." : "Choose an application to mark it as Interview.";
    case "rejection":
      return appChosen ? "Marks the selected application as Rejected." : "Choose an application to mark it as Rejected.";
    case "action_required":
      return appChosen
        ? "Adds a note and a follow-up reminder. The application status stays the same."
        : "Adds the event to your review history only. No status changes.";
    case "deadline":
      return appChosen
        ? "Adds a note and a follow-up reminder for the stated deadline. The application status stays the same."
        : "Adds the event to your review history only. No status changes.";
    case "confirmation":
      return appChosen
        ? "Adds this confirmation to the application timeline only. The status stays the same."
        : "Adds the event to your review history only. No status changes.";
    default:
      return appChosen
        ? "Adds a note to the application timeline. The status stays the same."
        : "Adds the event to your review history only. No status changes.";
  }
}

function confirmHintText(item: EmailReviewItem, selectedAppId: number | null): string {
  if (requiresApplication(item) && selectedAppId == null) {
    return "Choose an application before confirming this status change.";
  }
  return "";
}

function makeButton(label: string, className: string, action: string): HTMLButtonElement {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  btn.dataset.action = action;
  btn.textContent = label;
  return btn;
}

export function mountGmailReviewPanel(container: HTMLElement, onRecordsChanged: () => void): void {
  container.innerHTML = `
    <section class="kjc-gmail-panel" aria-labelledby="kjc-gmail-title">
      <div id="kjc-gmail-bar" class="kjc-gmail-bar" data-state="loading">
        <div class="kjc-gmail-info">
          <span class="kjc-gmail-icon" aria-hidden="true">${MAIL_ICON}</span>
          <div class="kjc-gmail-text">
            <span class="kjc-gmail-title" id="kjc-gmail-title">Gmail job-mail sync</span>
            <div id="kjc-gmail-status-text" class="kjc-gmail-status" role="status" aria-live="polite">Checking Gmail connection…</div>
          </div>
        </div>
        <div id="kjc-gmail-actions" class="kjc-gmail-actions"></div>
      </div>
      <dl id="kjc-gmail-health" class="kjc-gmail-health" aria-label="Gmail sync details" hidden></dl>
      <section id="kjc-inbound-card" class="kjc-inbound-card" aria-label="Forwarding email setup" hidden></section>
      <div id="kjc-gmail-notice" class="kjc-gmail-notice" role="status" aria-live="polite" hidden></div>
      <div id="kjc-email-review-list" class="kjc-gmail-reviews" aria-live="polite">
        <div class="kjc-gmail-state kjc-gmail-state--loading" role="status">Checking Gmail and loading messages that need review…</div>
      </div>
    </section>
  `;

  const barEl = container.querySelector<HTMLElement>("#kjc-gmail-bar")!;
  const statusTextEl = container.querySelector<HTMLElement>("#kjc-gmail-status-text")!;
  const actionsEl = container.querySelector<HTMLElement>("#kjc-gmail-actions")!;
  const healthEl = container.querySelector<HTMLElement>("#kjc-gmail-health")!;
  const inboundEl = container.querySelector<HTMLElement>("#kjc-inbound-card")!;
  const noticeEl = container.querySelector<HTMLElement>("#kjc-gmail-notice")!;
  const reviewListEl = container.querySelector<HTMLElement>("#kjc-email-review-list")!;

  if (!barEl || !statusTextEl || !actionsEl || !healthEl || !inboundEl || !noticeEl || !reviewListEl) return;

  const callbackNotice = consumeGmailCallbackParam();
  let statusData: GmailStatusResponse | null = null;
  let inboundData: InboundStatusResponse | null = null;
  let inboundCopied = false;
  let inboundRotating = false;
  let reviewsData: ReviewsResponse | null = null;
  let loadError = "";
  let loadingReviews = true;
  const selectedApplications = new Map<number, number | null>();
  const busy = new Set<string>();
  let itemsById = new Map<number, EmailReviewItem>();
  let applications: ReviewApplication[] = [];
  let panelNotice: { kind: "success" | "error"; text: string } | null = null;
  let callbackApplied = false;
  let callbackBarError = "";

  function setBarState(state: PanelBarState, message: string): void {
    barEl.dataset.state = state;
    statusTextEl.textContent = message;
  }

  function setNotice(kind: "success" | "error", text: string): void {
    panelNotice = { kind, text };
    renderNotice();
  }

  function renderNotice(): void {
    if (!panelNotice) {
      noticeEl.hidden = true;
      noticeEl.textContent = "";
      noticeEl.removeAttribute("role");
      return;
    }
    noticeEl.hidden = false;
    noticeEl.className = `kjc-gmail-notice kjc-gmail-notice--${panelNotice.kind}`;
    noticeEl.setAttribute("role", panelNotice.kind === "error" ? "alert" : "status");
    noticeEl.textContent = panelNotice.text;
  }

  function renderHealth(): void {
    if (!statusData) {
      healthEl.hidden = true;
      healthEl.innerHTML = "";
      return;
    }
    const s = statusData;
    const health = s.sync_health || (s.connected ? "connected" : "disconnected");
    const attention = health === "needs_reconnect" || health === "error";
    const watch = s.watch || {};
    const polling = s.polling || {};
    let watchText = "Polling still checks mail on a schedule.";
    let watchAttention = false;
    if (watch.status === "active") {
      watchText = watch.expiration
        ? `Push updates are on. Renews before ${formatWhen(watch.expiration)}.`
        : "Push updates are on.";
    } else if (watch.status === "error") {
      watchText = `Push updates need attention: ${plainReason(watch.error || s.sync_health_reason || "watch renewal failed")}`;
      watchAttention = true;
    } else if (watch.status === "not_configured") {
      watchText = "Push updates are not set up. Polling still checks mail on a schedule.";
    } else if (watch.status === "inactive") {
      watchText = watch.expiration
        ? `Push updates are not active (last expiry ${formatWhen(watch.expiration)}). Polling still checks mail.`
        : "Push updates are not active yet. Polling still checks mail.";
    }

    let healthText = "Connected and working normally.";
    if (health === "needs_reconnect") {
      healthText = `Needs reconnect: ${plainReason(s.sync_health_reason || s.last_error || "Gmail access was revoked or expired.")}`;
    } else if (health === "error") {
      healthText = `Problem: ${plainReason(s.sync_health_reason || s.last_error || s.last_error_code)}`;
    } else if (health === "disconnected") {
      healthText = s.connected ? "Connected." : "Not connected.";
    } else if (s.last_sync_status === "resynced" || (s.sync_health_reason && s.sync_health_reason.toLowerCase().includes("resync"))) {
      healthText = `Connected. History was reset and the last 14 days were rechecked. ${plainReason(s.sync_health_reason || "Gmail history resync")}`;
    }

    const intervalMinutes = Number(polling.interval_minutes || 0) || Math.max(1, Math.round(Number(polling.interval_seconds || 1800) / 60));
    const pendingCount = Number(s.pending_review_count ?? reviewsData?.items?.length ?? 0);
    const rows: Array<{ label: string; value: string; attention?: boolean }> = [
      {
        label: "Connection",
        value: s.connected ? `Connected as ${s.email || "your Gmail account"}` : health === "needs_reconnect" ? "Needs reconnect" : "Not connected",
      },
      { label: "Sync health", value: healthText, attention },
      { label: "Automatic checks", value: watchText, attention: watchAttention },
      { label: "Polling fallback", value: `Checks at least every ${intervalMinutes} minutes` },
      { label: "Last successful check", value: formatWhen(s.last_synced_at) },
      { label: "Waiting for your review", value: `${pendingCount} ${pendingCount === 1 ? "message" : "messages"}` },
    ];
    healthEl.hidden = false;
    healthEl.className = `kjc-gmail-health${attention ? " kjc-gmail-health--attention" : ""}`;
    healthEl.innerHTML = rows
      .map(
        (row) => `
        <div class="kjc-gmail-health-item${row.attention ? " kjc-gmail-health-item--attention" : ""}">
          <dt>${escapeHtml(row.label)}</dt>
          <dd>${escapeHtml(row.value)}</dd>
        </div>`
      )
      .join("");
  }

  function renderInboundCard(): void {
    if (!inboundData?.address) {
      inboundEl.hidden = true;
      inboundEl.innerHTML = "";
      return;
    }
    inboundEl.hidden = false;
    inboundEl.innerHTML = `
      <div class="kjc-inbound-head">
        <span class="kjc-inbound-title">Forwarding email (no Google sign-in required)</span>
      </div>
      <div class="kjc-inbound-row">
        <code class="kjc-inbound-address" data-role="inbound-address">${escapeHtml(inboundData.address)}</code>
        <div class="kjc-inbound-actions">
          <button type="button" class="kjc-btn" data-action="copy-inbound">${inboundCopied ? "Copied" : "Copy"}</button>
          <button type="button" class="kjc-btn" data-action="rotate-inbound"${inboundRotating ? " disabled" : ""}>${inboundRotating ? "Rotating..." : "Rotate"}</button>
        </div>
      </div>
      <p class="kjc-inbound-tip">Tip: In Gmail Settings, add a filter for job emails and forward matches to this address.</p>
    `;
    const copyBtn = inboundEl.querySelector<HTMLButtonElement>('button[data-action="copy-inbound"]');
    if (copyBtn) {
      copyBtn.onclick = () => {
        const address = inboundData?.address;
        if (!address) return;
        const markCopied = () => {
          inboundCopied = true;
          renderInboundCard();
        };
        if (navigator.clipboard?.writeText) {
          void navigator.clipboard.writeText(address).then(markCopied).catch(() => {
            setNotice("error", "Could not copy the forwarding address. Select it manually.");
          });
        } else {
          markCopied();
        }
      };
    }
    const rotateBtn = inboundEl.querySelector<HTMLButtonElement>('button[data-action="rotate-inbound"]');
    if (rotateBtn) {
      rotateBtn.onclick = () => void rotateInboundAddress();
    }
  }

  async function rotateInboundAddress(): Promise<void> {
    if (inboundRotating || !api.inbound?.rotate) return;
    inboundRotating = true;
    inboundCopied = false;
    renderInboundCard();
    try {
      inboundData = await api.inbound.rotate();
      inboundRotating = false;
      renderInboundCard();
      setNotice("success", "Forwarding address rotated. The old address is now inactive.");
    } catch (err) {
      inboundRotating = false;
      renderInboundCard();
      setNotice("error", `Could not rotate forwarding address: ${errorMessage(err)}`);
    }
  }

  async function startConnect(btn?: HTMLButtonElement): Promise<void> {
    if (btn) btn.disabled = true;
    try {
      const data = await api.gmail.connect();
      if (data && data.auth_url) {
        window.location.href = data.auth_url;
        return;
      }
      throw new Error("The server did not return a Google sign-in link.");
    } catch (err) {
      setNotice("error", `Could not start Gmail connection: ${errorMessage(err)}`);
      if (btn) btn.disabled = false;
    }
  }

  async function syncNow(btn?: HTMLButtonElement): Promise<void> {
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Checking…";
    }
    try {
      const result = await api.gmail.sync();
      const newForReview = Number(result?.queued ?? result?.new_review_items ?? 0);
      const resynced = Boolean(result?.resync ?? result?.resynced);
      if (result && result.ok === false) {
        setNotice("error", `Gmail check did not finish: ${plainReason(result.error || result.error_code || "sync failed")}`);
      } else if (newForReview > 0) {
        setNotice("success", `Checked Gmail. ${newForReview} ${newForReview === 1 ? "message needs" : "messages need"} your review.`);
      } else if (resynced) {
        setNotice("success", "Checked Gmail. History was reset and the last 14 days were rechecked; no new messages need review.");
      } else {
        setNotice("success", "Checked Gmail. Nothing new needs your review.");
      }
      await refreshPanel({ showLoading: false });
    } catch (err) {
      setNotice("error", `Gmail check failed: ${errorMessage(err)}`);
      await refreshPanel({ showLoading: false });
    }
  }

  async function disconnect(btn?: HTMLButtonElement): Promise<void> {
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Disconnecting…";
    }
    try {
      const result = await api.gmail.disconnect();
      const warning = result?.warning ? ` ${result.warning}` : "";
      setNotice("success", `Gmail disconnected. The stored token and sync state were deleted.${warning}`);
      await refreshPanel({ showLoading: false });
    } catch (err) {
      setNotice("error", `Could not disconnect Gmail: ${errorMessage(err)}`);
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Disconnect";
      }
    }
  }

  function renderBar(): void {
    actionsEl.innerHTML = "";
    if (!statusData) {
      if (loadError) {
        setBarState("error", "Gmail sync is unavailable right now.");
        const retry = makeButton("Try again", "kjc-btn", "retry-status");
        retry.onclick = () => void refreshPanel({ showLoading: true });
        actionsEl.append(retry);
      } else {
        setBarState("loading", "Checking Gmail connection…");
      }
      return;
    }

    const s = statusData;
    let state: PanelBarState = "available";
    let message = "";
    const oauthReady = Boolean(s.oauth_configured);

    if (s.connected) {
      const email = s.email || "your Gmail account";
      if (s.sync_health === "needs_reconnect") {
        state = "needs_reconnect";
        message = `${email} needs to be reconnected before mail can be checked again.`;
        const reconnect = makeButton("Reconnect Gmail", "kjc-btn kjc-btn-primary", "connect");
        reconnect.onclick = () => void startConnect(reconnect);
        const disc = makeButton("Disconnect", "kjc-btn", "disconnect");
        disc.onclick = () => void disconnect(disc);
        actionsEl.append(reconnect, disc);
      } else if (s.sync_health === "error") {
        state = "error";
        message = `Connected as ${email}, but automatic sync needs attention.`;
        if (oauthReady) {
          const reconnect = makeButton("Reconnect Gmail", "kjc-btn", "connect");
          reconnect.onclick = () => void startConnect(reconnect);
          actionsEl.append(reconnect);
        }
        const syncBtn = makeButton("Check for new mail", "kjc-btn kjc-btn-primary", "sync");
        syncBtn.onclick = () => void syncNow(syncBtn);
        const disc = makeButton("Disconnect", "kjc-btn", "disconnect");
        disc.onclick = () => void disconnect(disc);
        actionsEl.append(syncBtn, disc);
      } else {
        state = "connected";
        message = `Connected as ${email}`;
        if (s.sync_health === "connected") {
          // Healthy state is also explained in the details strip below.
        }
        const syncBtn = makeButton("Check for new mail", "kjc-btn kjc-btn-primary", "sync");
        syncBtn.onclick = () => void syncNow(syncBtn);
        const disc = makeButton("Disconnect", "kjc-btn", "disconnect");
        disc.onclick = () => void disconnect(disc);
        actionsEl.append(syncBtn, disc);
      }
    } else if (s.sync_health === "needs_reconnect") {
      state = "needs_reconnect";
      message = "Gmail needs to be reconnected before mail can be checked.";
      if (oauthReady) {
        const reconnect = makeButton("Reconnect Gmail", "kjc-btn kjc-btn-primary", "connect");
        reconnect.onclick = () => void startConnect(reconnect);
        actionsEl.append(reconnect);
      }
    } else if (oauthReady) {
      state = "available";
      message = "Not connected yet. Saarathi finds job emails and asks you before changing anything.";
      const connect = makeButton("Connect Gmail", "kjc-btn kjc-btn-primary", "connect");
      connect.onclick = () => void startConnect(connect);
      actionsEl.append(connect);
    } else {
      state = "unconfigured";
      message = "Gmail sync is not configured on this server.";
    }

    if (!callbackApplied) {
      callbackApplied = true;
      if (callbackNotice.error) {
        callbackBarError =
          GMAIL_ERROR_MESSAGES[callbackNotice.error] ||
          `Gmail connection failed (${callbackNotice.error}). Please try again.`;
        setNotice("error", callbackBarError);
      } else if (callbackNotice.connected) {
        if (s.connected) {
          setNotice("success", `Gmail connected as ${s.email || "your Gmail account"}. New job mail will be checked automatically.`);
        } else {
          callbackBarError = "Gmail connection did not finish. Please try Connect Gmail again.";
          setNotice("error", callbackBarError);
        }
      }
    }
    if (callbackBarError) {
      state = "error";
      message = callbackBarError;
    }
    setBarState(state, message);
  }

  async function confirmItem(item: EmailReviewItem, btn?: HTMLButtonElement): Promise<void> {
    const id = Number(item.id);
    if (busy.has(`${id}:confirm`) || busy.has(`${id}:dismiss`)) return;
    const appId = selectedApplications.get(id) ?? null;
    if (requiresApplication(item) && appId == null) return;
    busy.add(`${id}:confirm`);
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Confirming…";
    }
    try {
      const result = await api.gmail.confirm(id, appId);
      const appliedStatus = result?.applied_status ? String(result.applied_status) : "";
      if (appliedStatus) {
        setNotice("success", `Confirmed. The application is now marked as ${appliedStatus}.`);
      } else if (result?.timeline_added) {
        setNotice("success", "Confirmed. Added to the application timeline. No status was changed.");
      } else if (result?.application_id != null) {
        setNotice("success", "Confirmed. No status was changed.");
      } else {
        setNotice("success", "Confirmed. No application was changed.");
      }
      busy.delete(`${id}:confirm`);
      onRecordsChanged();
      await refreshPanel({ showLoading: false });
    } catch (err) {
      busy.delete(`${id}:confirm`);
      setNotice("error", `Could not confirm this message: ${errorMessage(err)}`);
      renderReviewArea();
    }
  }

  async function dismissItem(item: EmailReviewItem, btn?: HTMLButtonElement): Promise<void> {
    const id = Number(item.id);
    if (busy.has(`${id}:confirm`) || busy.has(`${id}:dismiss`)) return;
    busy.add(`${id}:dismiss`);
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Dismissing…";
    }
    try {
      await api.gmail.dismiss(id);
      busy.delete(`${id}:dismiss`);
      setNotice("success", "Dismissed. This message will not appear in the review queue again.");
      await refreshPanel({ showLoading: false });
    } catch (err) {
      busy.delete(`${id}:dismiss`);
      setNotice("error", `Could not dismiss this message: ${errorMessage(err)}`);
      renderReviewArea();
    }
  }

  function applicationSelectHtml(item: EmailReviewItem): string {
    const id = Number(item.id);
    const needsApp = requiresApplication(item);
    const selected = selectedApplications.get(id) ?? null;
    const options: string[] = [
      `<option value=""${selected == null ? " selected" : ""}>${needsApp ? "Select an application" : "No application selected"}</option>`,
      ...applications.map((app) => {
        const appId = Number(app.id);
        return `<option value="${appId}"${selected === appId ? " selected" : ""}>${escapeHtml(applicationOptionLabel(app))}</option>`;
      }),
    ];
    const disabled = applications.length === 0 ? " disabled" : "";
    return `
      <label class="kjc-gmail-app-label" for="kjc-gmail-app-${id}">Matched application</label>
      <select id="kjc-gmail-app-${id}" class="kjc-gmail-app-select" data-role="application-select" data-id="${id}"${disabled}>
        ${options.join("")}
      </select>
      ${applications.length === 0 ? `<p class="kjc-gmail-source">No applications yet. Dismiss this message or add an application first to apply a status change.</p>` : ""}
    `;
  }

  function reviewCardHtml(item: EmailReviewItem): string {
    const id = Number(item.id);
    const unclassified = isUnclassifiedItem(item);
    const lowConfidence = isLowConfidenceItem(item);
    const needsApp = requiresApplication(item);
    const selected = selectedApplications.get(id) ?? null;
    const confidencePct = Math.round(Number(item.confidence || 0) * 100);
    const typeKey = typeKeyFor(item);
    const typeLabel = typeLabelFor(item);
    const company = companyFor(item);
    const role = roleFor(item);
    const evidence = String(item.evidence_quote || item.email_snippet || "").trim();
    const sender = item.sender ? String(item.sender) : "";
    const subject = item.subject ? String(item.subject) : "";
    const sourceBits = [sender ? `From ${sender}` : "", subject ? `Subject: ${subject}` : ""].filter(Boolean);
    const cardClasses = [
      "kjc-gmail-review",
      `kjc-gmail-review--${typeKey}`,
      unclassified ? "kjc-gmail-review--unclassified" : "",
      lowConfidence ? "kjc-gmail-review--low-confidence" : "",
    ]
      .filter(Boolean)
      .join(" ");
    const flags: string[] = [];
    if (unclassified) {
      flags.push(`<span class="kjc-gmail-flag kjc-gmail-flag--unclassified">Unclassified, needs manual review</span>`);
    }
    if (lowConfidence) {
      flags.push(`<span class="kjc-gmail-flag kjc-gmail-flag--low">Low confidence ${confidencePct}%, check before confirming</span>`);
    }
    if (!unclassified && !lowConfidence && item.priority === "important") {
      flags.push(`<span class="kjc-gmail-flag kjc-gmail-flag--important">Important, notified</span>`);
    }
    if (item.priority === "low") {
      flags.push(`<span class="kjc-gmail-flag kjc-gmail-flag--quiet">Low priority, timeline only</span>`);
    }
    const isConfirmBusy = busy.has(`${id}:confirm`);
    const isDismissBusy = busy.has(`${id}:dismiss`);
    const confirmDisabled = isConfirmBusy || isDismissBusy || (needsApp && selected == null);
    const hint = confirmHintText(item, selected);
    const effect = confirmEffectText(item, selected);

    const facts: string[] = [];
    if (item.action) {
      facts.push(`<div><dt>Action requested</dt><dd>${escapeHtml(item.action)}</dd></div>`);
    }
    if (item.deadline) {
      facts.push(`<div><dt>Deadline stated in mail</dt><dd>${escapeHtml(item.deadline)}</dd></div>`);
    }
    facts.push(`<div><dt>If you confirm</dt><dd data-role="confirm-effect">${escapeHtml(effect)}</dd></div>`);
    if (!unclassified && item.event_type !== "not_job_mail" && item.confidence != null) {
      facts.push(`<div><dt>AI confidence</dt><dd>${confidencePct}%</dd></div>`);
    }
    if (item.matched_company || item.matched_role) {
      const matchPct = Math.round(Number(item.match_confidence || 0) * 100);
      const matchBits = [item.matched_company, item.matched_role].filter(Boolean).join(" · ");
      facts.push(
        `<div><dt>Current match</dt><dd>${escapeHtml(matchBits)}${matchPct > 0 ? ` (${matchPct}% match)` : ""}</dd></div>`
      );
    }

    return `
      <article class="${cardClasses}" data-review-id="${id}" data-event-type="${escapeHtml(typeKey)}" data-classification="${unclassified ? "unclassified" : "classified"}" data-low-confidence="${lowConfidence ? "true" : "false"}">
        <header class="kjc-gmail-review-top">
          <div class="kjc-gmail-review-badges">
            <span class="kjc-gmail-type-badge kjc-gmail-type--${escapeHtml(typeKey)}">${escapeHtml(typeLabel)}</span>
            ${flags.join("")}
          </div>
          <time class="kjc-gmail-review-time" datetime="${escapeHtml(item.received_at || "")}">${escapeHtml(formatWhen(item.received_at, "Received time unknown"))}</time>
        </header>
        <div class="kjc-gmail-review-identity">
          <strong class="kjc-gmail-review-company">${escapeHtml(company)}</strong>
          <span class="kjc-gmail-review-role">${escapeHtml(role)}</span>
        </div>
        ${sourceBits.length ? `<p class="kjc-gmail-source">${escapeHtml(sourceBits.join(" · "))}</p>` : ""}
        ${unclassified ? `<p class="kjc-gmail-review-note kjc-gmail-review-note--unclassified">${escapeHtml(unclassifiedCopy(item.unclassified_reason))}</p>` : ""}
        ${lowConfidence ? `<p class="kjc-gmail-review-note kjc-gmail-review-note--low">The AI is less than 70% sure about this classification. Check the email evidence before you confirm.</p>` : ""}
        ${
          evidence
            ? `<blockquote class="kjc-gmail-evidence"><span class="kjc-gmail-evidence-label">Evidence from the email</span><p>${escapeHtml(evidence)}</p></blockquote>`
            : `<p class="kjc-gmail-source">No evidence quote was stored for this message.</p>`
        }
        ${
          item.reason && !unclassified
            ? `<p class="kjc-gmail-source">Why Saarathi suggested this: ${escapeHtml(item.reason)}</p>`
            : ""
        }
        <dl class="kjc-gmail-review-facts">${facts.join("")}</dl>
        ${
          item.notification_error
            ? `<p class="kjc-gmail-review-note kjc-gmail-review-note--low">Telegram notification failed. The message is still waiting here. Details were written to the server log.</p>`
            : ""
        }
        <div class="kjc-gmail-review-control">
          ${applicationSelectHtml(item)}
        </div>
        <div class="kjc-gmail-review-actions">
          <button type="button" class="kjc-btn kjc-btn-primary" data-action="confirm" data-id="${id}"${confirmDisabled ? " disabled" : ""} aria-describedby="kjc-gmail-hint-${id}">${isConfirmBusy ? "Confirming…" : "Confirm"}</button>
          <button type="button" class="kjc-btn" data-action="dismiss" data-id="${id}"${isDismissBusy || isConfirmBusy ? " disabled" : ""}>${isDismissBusy ? "Dismissing…" : "Dismiss"}</button>
        </div>
        <p id="kjc-gmail-hint-${id}" class="kjc-gmail-hint" data-role="confirm-hint"${hint ? "" : " hidden"}>${escapeHtml(hint)}</p>
      </article>
    `;
  }

  function renderReviewArea(): void {
    const items = reviewsData?.items || [];
    itemsById = new Map(items.map((item) => [Number(item.id), item]));
    const importantCount = Number(reviewsData?.important_count ?? 0);

    if (loadingReviews) {
      reviewListEl.innerHTML = `
        <div class="kjc-gmail-reviews-head">
          <span>Waiting for your review</span>
        </div>
        <div class="kjc-gmail-state kjc-gmail-state--loading" role="status">Loading messages that need review…</div>
      `;
      return;
    }

    if (loadError) {
      reviewListEl.innerHTML = `
        <div class="kjc-gmail-reviews-head">
          <span>Waiting for your review</span>
        </div>
        <div class="kjc-gmail-state kjc-gmail-state--error" role="alert">
          <strong>Could not load the review queue.</strong>
          <p>${escapeHtml(loadError)}</p>
          <button type="button" class="kjc-btn kjc-btn-primary" data-action="retry-reviews">Try again</button>
        </div>
      `;
      const retry = reviewListEl.querySelector<HTMLButtonElement>('button[data-action="retry-reviews"]');
      if (retry) retry.onclick = () => void refreshPanel({ showLoading: true });
      return;
    }

    const head = `
      <div class="kjc-gmail-reviews-head">
        <span>Waiting for your review</span>
        <span class="kjc-gmail-reviews-count" aria-label="${items.length} pending">${items.length}</span>
        ${importantCount > 0 ? `<span class="kjc-gmail-flag kjc-gmail-flag--important">${importantCount} important</span>` : ""}
      </div>
      <p class="kjc-gmail-reviews-intro">Saarathi reads job emails and suggests updates. Nothing changes until you click Confirm.</p>
    `;

    if (items.length === 0) {
      reviewListEl.innerHTML = `
        ${head}
        <div class="kjc-gmail-state kjc-gmail-state--empty">
          <strong>No messages need review</strong>
          <p>When a job email arrives, it will wait here for you to confirm or dismiss. Saarathi never changes an application on its own.</p>
        </div>
      `;
      return;
    }

    reviewListEl.innerHTML = `${head}<div class="kjc-gmail-cards">${items.map(reviewCardHtml).join("")}</div>`;

    reviewListEl.querySelectorAll<HTMLSelectElement>('select[data-role="application-select"]').forEach((select) => {
      select.onchange = () => {
        const id = Number(select.dataset.id);
        const item = itemsById.get(id);
        if (!item) return;
        const value = select.value === "" ? null : Number(select.value);
        selectedApplications.set(id, value);
        const card = select.closest<HTMLElement>(".kjc-gmail-review");
        if (!card) return;
        const confirmBtn = card.querySelector<HTMLButtonElement>('button[data-action="confirm"]');
        if (confirmBtn) {
          const isBusy = busy.has(`${id}:confirm`) || busy.has(`${id}:dismiss`);
          confirmBtn.disabled = isBusy || (requiresApplication(item) && value == null);
        }
        const effectEl = card.querySelector<HTMLElement>('[data-role="confirm-effect"]');
        if (effectEl) effectEl.textContent = confirmEffectText(item, value);
        const hintEl = card.querySelector<HTMLElement>('[data-role="confirm-hint"]');
        if (hintEl) {
          const hint = confirmHintText(item, value);
          hintEl.textContent = hint;
          hintEl.hidden = !hint;
        }
      };
    });

    reviewListEl.querySelectorAll<HTMLButtonElement>('button[data-action="confirm"]').forEach((btn) => {
      btn.onclick = () => {
        const item = itemsById.get(Number(btn.dataset.id));
        if (item) void confirmItem(item, btn);
      };
    });

    reviewListEl.querySelectorAll<HTMLButtonElement>('button[data-action="dismiss"]').forEach((btn) => {
      btn.onclick = () => {
        const item = itemsById.get(Number(btn.dataset.id));
        if (item) void dismissItem(item, btn);
      };
    });
  }

  async function refreshPanel(options: { showLoading?: boolean } = {}): Promise<void> {
    if (!container.isConnected) return;
    const showLoading = options.showLoading ?? !statusData;
    if (showLoading) {
      loadingReviews = true;
      loadError = "";
      renderBar();
      renderReviewArea();
    }
    try {
      const inboundPromise = api.inbound?.status
        ? api.inbound.status().catch(() => null)
        : Promise.resolve(null);
      const [status, reviews, inbound] = await Promise.all([
        api.gmail.status(),
        api.gmail.reviews("PENDING"),
        inboundPromise,
      ]);
      statusData = status;
      if (inbound && inbound.address) {
        inboundData = inbound;
      }
      reviewsData = reviews || { items: [], applications: [] };
      applications = Array.isArray(reviewsData.applications) ? reviewsData.applications : [];
      loadError = "";
      loadingReviews = false;
      const appIds = new Set(applications.map((app) => Number(app.id)));
      selectedApplications.clear();
      for (const item of reviewsData.items || []) {
        const id = Number(item.id);
        const matchedId = item.application_id != null ? Number(item.application_id) : null;
        selectedApplications.set(id, matchedId != null && appIds.has(matchedId) ? matchedId : null);
      }
      busy.clear();
      renderBar();
      renderHealth();
      renderInboundCard();
      renderNotice();
      renderReviewArea();
    } catch (err) {
      loadingReviews = false;
      loadError = errorMessage(err);
      renderBar();
      renderHealth();
      renderInboundCard();
      renderNotice();
      renderReviewArea();
    }
  }

  // Initial loading state is already shown in markup; the notice is filled
  // once status arrives after OAuth callback.
  void refreshPanel({ showLoading: true });
}

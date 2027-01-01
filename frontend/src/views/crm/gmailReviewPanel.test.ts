// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  gmail: {
    status: vi.fn(),
    connect: vi.fn(),
    disconnect: vi.fn(),
    sync: vi.fn(),
    reviews: vi.fn(),
    confirm: vi.fn(),
    dismiss: vi.fn(),
  },
  inbound: {
    status: vi.fn(),
    rotate: vi.fn(),
  },
}));

vi.mock("../../api/client", () => ({
  api: { gmail: mocks.gmail, inbound: mocks.inbound },
  getAuthToken: vi.fn().mockReturnValue("test-token"),
}));

import { mountGmailReviewPanel } from "./gmailReviewPanel";

const APPLICATIONS = [
  { id: 10, company: "Siemens", role: "Embedded C++ Developer", status: "Applied" },
  { id: 11, company: "Bosch", role: "Platform Engineer", status: "Applied" },
];

const CONNECTED_STATUS = {
  connected: true,
  email: "job-test@example.com",
  last_synced_at: "2026-12-26T10:15:00Z",
  oauth_configured: true,
  sync_health: "connected",
  sync_health_reason: null,
  last_error: null,
  last_error_code: null,
  last_sync_status: "success",
  watch: {
    status: "active",
    active: true,
    expiration: "2027-01-02T10:15:00Z",
    error: null,
    topic_configured: true,
  },
  polling: { interval_seconds: 1800, interval_minutes: 30, last_poll_at: "2026-12-26T10:00:00Z" },
  pending_review_count: 3,
  important_review_count: 1,
};

const ITEMS = [
  {
    id: 1,
    application_id: 10,
    event_type: "interview_invite",
    type_label: "Interview invite",
    classification_status: "classified",
    confidence: 0.92,
    low_confidence: false,
    requires_application: true,
    extracted_company: "Siemens",
    extracted_role: "Embedded C++ Developer",
    action: "Choose an interview slot",
    deadline: "2027-01-05",
    evidence_quote: "We would like to invite you to a technical interview.",
    sender: "recruiting@siemens.example",
    subject: "Interview invitation",
    received_at: "2026-12-26T09:30:00Z",
    priority: "important",
    matched_company: "Siemens",
    matched_role: "Embedded C++ Developer",
    match_confidence: 0.9,
  },
  {
    id: 2,
    application_id: null,
    event_type: "rejection",
    type_label: "Rejection",
    classification_status: "classified",
    confidence: 0.88,
    low_confidence: false,
    requires_application: true,
    extracted_company: "Personio",
    extracted_role: "Backend Engineer",
    action: null,
    deadline: null,
    evidence_quote: "After careful consideration we will not move forward with your application.",
    sender: "jobs@personio.example",
    subject: "Your application at Personio",
    received_at: "2026-12-26T08:00:00Z",
    priority: "important",
  },
  {
    id: 3,
    application_id: 11,
    event_type: "action_required",
    type_label: "Action required",
    classification_status: "classified",
    confidence: 0.55,
    low_confidence: true,
    requires_application: false,
    extracted_company: "Bosch",
    extracted_role: "Platform Engineer",
    action: "Upload your transcript",
    deadline: null,
    evidence_quote: "Please upload your latest transcript to the candidate portal.",
    sender: "careers@bosch.example",
    subject: "Next steps",
    received_at: "2026-12-25T16:45:00Z",
    priority: "normal",
  },
  {
    id: 4,
    application_id: null,
    event_type: null,
    type_label: "Unclassified",
    classification_status: "unclassified",
    confidence: 0,
    low_confidence: false,
    requires_application: false,
    extracted_company: "StepStone",
    extracted_role: null,
    action: null,
    deadline: null,
    evidence_quote: null,
    email_snippet: "",
    unclassified_reason: "No Gemini key is connected (missing_gemini_key).",
    sender: "alerts@example.org",
    subject: "Your weekly job alert",
    received_at: "2026-12-24T12:00:00Z",
    priority: "normal",
  },
];

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function card(root: HTMLElement, id: number): HTMLElement {
  const el = root.querySelector<HTMLElement>(`.kjc-gmail-review[data-review-id="${id}"]`);
  if (!el) throw new Error(`card ${id} not found`);
  return el;
}

describe("Gmail review panel", () => {
  let root: HTMLElement;
  let onRecordsChanged: () => void;

  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/");
    root = document.createElement("div");
    document.body.appendChild(root);
    onRecordsChanged = vi.fn(() => {});
    mocks.gmail.status.mockResolvedValue(CONNECTED_STATUS);
    mocks.gmail.reviews.mockResolvedValue({
      items: ITEMS,
      applications: APPLICATIONS,
      pending_count: ITEMS.length,
      important_count: 1,
    });
    mocks.gmail.sync.mockResolvedValue({ ok: true, queued: 0, resync: false });
    mocks.gmail.disconnect.mockResolvedValue({ disconnected: true, revoked: true });
    mocks.gmail.confirm.mockResolvedValue({
      confirmed: true,
      review_id: 1,
      application_id: 11,
      applied_status: "Interview",
      timeline_added: true,
    });
    mocks.gmail.dismiss.mockResolvedValue({ dismissed: true, review_id: 1 });
    mocks.inbound.status.mockResolvedValue({
      address: "inbox+abc12345def67890@saarathi.dev",
      token_prefix: "abc12345",
      configured: true,
    });
    mocks.inbound.rotate.mockResolvedValue({
      address: "inbox+newtoken98765432@saarathi.dev",
      token_prefix: "newtoken",
      configured: true,
    });
  });

  afterEach(() => {
    root.remove();
    document.body.innerHTML = "";
  });

  it("shows a loading state while Gmail status and reviews are loading", async () => {
    const statusDeferred = deferred<typeof CONNECTED_STATUS>();
    const reviewsDeferred = deferred<{ items: typeof ITEMS; applications: typeof APPLICATIONS }>();
    mocks.gmail.status.mockReturnValueOnce(statusDeferred.promise);
    mocks.gmail.reviews.mockReturnValueOnce(reviewsDeferred.promise);

    mountGmailReviewPanel(root, onRecordsChanged);

    expect(root.querySelector(".kjc-gmail-bar")?.getAttribute("data-state")).toBe("loading");
    expect(root.querySelector(".kjc-gmail-state--loading")?.textContent).toContain("Loading messages");

    statusDeferred.resolve(CONNECTED_STATUS);
    reviewsDeferred.resolve({ items: ITEMS, applications: APPLICATIONS });
    await vi.waitFor(() => {
      expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(ITEMS.length);
    });
    expect(root.querySelector(".kjc-gmail-state--loading")).toBeNull();
    expect(mocks.gmail.confirm).not.toHaveBeenCalled();
  });

  it("renders the review queue with type, company, role, action, deadline, received time, evidence, and distinct low-confidence and unclassified styles", async () => {
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => {
      expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(4);
    });

    const interview = card(root, 1);
    expect(interview.querySelector(".kjc-gmail-type-badge")?.textContent).toBe("Interview invite");
    expect(interview.textContent).toContain("Siemens");
    expect(interview.textContent).toContain("Embedded C++ Developer");
    expect(interview.textContent).toContain("Choose an interview slot");
    expect(interview.textContent).toContain("2027-01-05");
    expect(interview.textContent).toContain("We would like to invite you");
    expect(interview.querySelector("time")?.getAttribute("datetime")).toBe("2026-12-26T09:30:00Z");
    expect(interview.textContent).toContain("Interview invitation");
    expect(interview.querySelector<HTMLSelectElement>("select")?.value).toBe("10");

    const low = card(root, 3);
    expect(low.classList.contains("kjc-gmail-review--low-confidence")).toBe(true);
    expect(low.getAttribute("data-low-confidence")).toBe("true");
    expect(low.querySelector(".kjc-gmail-flag--low")?.textContent).toContain("Low confidence 55%");
    expect(low.textContent).toContain("less than 70% sure");

    const unclassified = card(root, 4);
    expect(unclassified.classList.contains("kjc-gmail-review--unclassified")).toBe(true);
    expect(unclassified.getAttribute("data-classification")).toBe("unclassified");
    expect(unclassified.querySelector(".kjc-gmail-type--unclassified")?.textContent).toBe("Unclassified");
    expect(unclassified.textContent).toContain("No working Gemini key was available");
    expect(unclassified.textContent).not.toContain("AI confidence");

    // Nothing is pre-confirmed; every pending item still needs an explicit click.
    expect(root.querySelectorAll('button[data-action="confirm"]')).toHaveLength(4);
    expect(root.querySelectorAll('button[data-action="confirm"]:disabled')).toHaveLength(1);
    expect(mocks.gmail.confirm).not.toHaveBeenCalled();

    // Healthy state is summarized in one compact header line (no orphan 5+1 grid).
    expect(root.querySelector<HTMLElement>("#kjc-gmail-health")?.hidden).toBe(true);
    const statusText = root.querySelector("#kjc-gmail-status-text")?.textContent || "";
    expect(statusText).toContain("Connected as job-test@example.com");
    expect(statusText).toContain("Checks every 30 min");
    expect(statusText).toContain("4 to review");
  });

  it("changes the matched application and confirms with the chosen application id (real click)", async () => {
    mocks.gmail.reviews
      .mockResolvedValueOnce({ items: [ITEMS[0]], applications: APPLICATIONS })
      .mockResolvedValue({ items: [], applications: APPLICATIONS });
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(1));

    const select = card(root, 1).querySelector<HTMLSelectElement>("select")!;
    expect(select.value).toBe("10");
    select.value = "11";
    select.dispatchEvent(new Event("change", { bubbles: true }));
    const confirmBtn = card(root, 1).querySelector<HTMLButtonElement>('button[data-action="confirm"]')!;
    expect(confirmBtn.disabled).toBe(false);
    expect(card(root, 1).querySelector('[data-role="confirm-effect"]')?.textContent).toContain("selected application as Interview");

    confirmBtn.click();
    await vi.waitFor(() => {
      expect(mocks.gmail.confirm).toHaveBeenCalledWith(1, 11);
    });
    await vi.waitFor(() => {
      expect(onRecordsChanged).toHaveBeenCalledTimes(1);
    });
    await vi.waitFor(() => {
      expect(root.querySelector<HTMLElement>("#kjc-email-review-list")?.hidden).toBe(true);
    });
    expect(root.querySelector("#kjc-gmail-notice")?.textContent).toContain("marked as Interview");
    expect(mocks.gmail.reviews).toHaveBeenCalledTimes(2);
  });

  it("keeps Confirm disabled for an unmatched status event until an application is chosen", async () => {
    mocks.gmail.reviews
      .mockResolvedValueOnce({ items: [ITEMS[1]], applications: APPLICATIONS })
      .mockResolvedValue({ items: [], applications: APPLICATIONS });
    mocks.gmail.confirm.mockResolvedValueOnce({
      confirmed: true,
      review_id: 2,
      application_id: 10,
      applied_status: "Rejected",
      timeline_added: true,
    });
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(1));

    let confirmBtn = card(root, 2).querySelector<HTMLButtonElement>('button[data-action="confirm"]')!;
    expect(confirmBtn.disabled).toBe(true);
    expect(card(root, 2).querySelector('[data-role="confirm-hint"]')?.hasAttribute("hidden")).toBe(false);

    const select = card(root, 2).querySelector<HTMLSelectElement>("select")!;
    select.value = "10";
    select.dispatchEvent(new Event("change", { bubbles: true }));
    confirmBtn = card(root, 2).querySelector<HTMLButtonElement>('button[data-action="confirm"]')!;
    expect(confirmBtn.disabled).toBe(false);

    confirmBtn.click();
    await vi.waitFor(() => expect(mocks.gmail.confirm).toHaveBeenCalledWith(2, 10));
    await vi.waitFor(() => expect(root.querySelector<HTMLElement>("#kjc-email-review-list")?.hidden).toBe(true));
    expect(root.querySelector("#kjc-gmail-notice")?.textContent).toContain("marked as Rejected");
  });

  it("dismisses a review item with a real click, calls dismiss, and removes it from the queue", async () => {
    mocks.gmail.reviews
      .mockResolvedValueOnce({ items: [ITEMS[2]], applications: APPLICATIONS })
      .mockResolvedValue({ items: [], applications: APPLICATIONS });
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(1));

    const dismissBtn = card(root, 3).querySelector<HTMLButtonElement>('button[data-action="dismiss"]')!;
    dismissBtn.click();
    await vi.waitFor(() => expect(mocks.gmail.dismiss).toHaveBeenCalledWith(3));
    await vi.waitFor(() => {
      expect(root.querySelector<HTMLElement>("#kjc-email-review-list")?.hidden).toBe(true);
    });
    expect(root.querySelector("#kjc-gmail-notice")?.textContent).toContain("will not appear in the review queue again");
    expect(mocks.gmail.confirm).not.toHaveBeenCalled();
    expect(onRecordsChanged).not.toHaveBeenCalled();
  });

  it("shows an error state with a working retry button", async () => {
    mocks.gmail.status.mockRejectedValueOnce(new Error("Could not reach the server."));
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => {
      expect(root.querySelector(".kjc-gmail-state--error")?.textContent).toContain("Could not load the review queue");
    });
    expect(root.querySelector(".kjc-gmail-bar")?.getAttribute("data-state")).toBe("error");

    const retry = root.querySelector<HTMLButtonElement>('button[data-action="retry-reviews"]')!;
    retry.click();
    await vi.waitFor(() => expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(4));
    expect(root.querySelector(".kjc-gmail-state--error")).toBeNull();
    expect(root.querySelector("#kjc-gmail-notice")?.textContent).not.toContain("Could not load");
  });

  it("hides the empty review queue box when 0 messages need review and keeps watch_not_configured calm even with watch_error code", async () => {
    mocks.gmail.status.mockResolvedValue({
      ...CONNECTED_STATUS,
      sync_health: "error",
      sync_health_reason: "Gmail push notifications are not configured. Saarathi checks every 30 minutes.",
      last_error_code: "watch_error",
      watch: { status: "error", active: false, error: "Gmail push notifications are not configured. Saarathi checks every 30 minutes.", topic_configured: false },
      pending_review_count: 0,
    });
    mocks.gmail.reviews.mockResolvedValue({ items: [], applications: APPLICATIONS, pending_count: 0 });
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => {
      expect(root.querySelector(".kjc-gmail-bar")?.getAttribute("data-state")).toBe("connected");
    });
    expect(root.querySelector<HTMLElement>("#kjc-gmail-health")?.hidden).toBe(true);
    expect(root.querySelector<HTMLElement>("#kjc-email-review-list")?.hidden).toBe(true);
    expect(root.querySelector("#kjc-gmail-status-text")?.textContent).toContain("Checks every 30 min");
    expect(root.querySelector("#kjc-gmail-status-text")?.textContent).toContain("0 to review");
    expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(0);
  });

  it("escapes untrusted email data and shows visible health failures", async () => {
    mocks.gmail.status.mockResolvedValue({
      ...CONNECTED_STATUS,
      sync_health: "error",
      sync_health_reason: "watch_renewal_failed: push watch expired",
      watch: { status: "error", active: false, error: "watch_renewal_failed", topic_configured: true },
    });
    mocks.gmail.reviews.mockResolvedValue({
      items: [
        {
          ...ITEMS[0],
          extracted_company: '<img src=x onerror="window.__xss=1">',
          extracted_role: "<script>window.__xss=2</script>",
          evidence_quote: '<b>bold</b> & "quoted"',
          subject: "<iframe src=javascript:alert(1)>",
        },
      ],
      applications: APPLICATIONS,
    });
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(1));

    const interview = card(root, 1);
    expect(interview.querySelector("img")).toBeNull();
    expect(interview.querySelector("script")).toBeNull();
    expect(interview.querySelector("iframe")).toBeNull();
    expect(interview.querySelector("b")).toBeNull();
    expect(interview.textContent).toContain('<img src=x onerror="window.__xss=1">');
    expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();

    expect(root.querySelector(".kjc-gmail-bar")?.getAttribute("data-state")).toBe("error");
    const health = root.querySelector("#kjc-gmail-health")?.textContent || "";
    expect(health).toContain("Problem");
    expect(health).toContain("could not be renewed");
  });

  it("shows the OAuth callback error in plain language and consumes the URL parameter", async () => {
    window.history.replaceState({}, "", "/?view=applications&gmail_error=access_denied");
    mocks.gmail.status.mockResolvedValue({
      ...CONNECTED_STATUS,
      connected: false,
      email: null,
      sync_health: "disconnected",
      pending_review_count: 0,
    });
    mocks.gmail.reviews.mockResolvedValue({ items: [], applications: [] });
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => {
      expect(root.querySelector("#kjc-gmail-notice")?.textContent).toContain("Gmail connection was cancelled");
    });
    expect(root.querySelector(".kjc-gmail-bar")?.getAttribute("data-state")).toBe("error");
    expect(window.location.search).not.toContain("gmail_error");
    expect(root.querySelector('button[data-action="connect"]')?.textContent).toBe("Connect Gmail");
  });

  it("uses the header Check for new mail action and reports new review items", async () => {
    mocks.gmail.sync.mockResolvedValue({ ok: true, queued: 2, resync: false });
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(4));

    const syncBtn = root.querySelector<HTMLButtonElement>('#kjc-gmail-actions button[data-action="sync"]')!;
    syncBtn.click();
    await vi.waitFor(() => expect(mocks.gmail.sync).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => {
      expect(root.querySelector("#kjc-gmail-notice")?.textContent).toContain("2 messages need your review");
    });
    expect(mocks.gmail.reviews).toHaveBeenCalledTimes(2);
  });

  it("renders the forwarding email setup card with Copy, Rotate, and Gmail filter tip", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => {
      expect(root.querySelector('[data-role="inbound-address"]')?.textContent).toBe(
        "inbox+abc12345def67890@saarathi.dev",
      );
    });

    const cardEl = root.querySelector("#kjc-inbound-card")!;
    expect(cardEl.textContent).toContain("Gmail Settings");
    expect(cardEl.textContent).not.toContain("\u2014");

    const copyBtn = cardEl.querySelector<HTMLButtonElement>('button[data-action="copy-inbound"]')!;
    copyBtn.click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith("inbox+abc12345def67890@saarathi.dev"));
    await vi.waitFor(() => {
      expect(cardEl.querySelector('button[data-action="copy-inbound"]')?.textContent).toBe("Copied");
    });

    const rotateBtn = cardEl.querySelector<HTMLButtonElement>('button[data-action="rotate-inbound"]')!;
    rotateBtn.click();
    await vi.waitFor(() => expect(mocks.inbound.rotate).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => {
      expect(root.querySelector('[data-role="inbound-address"]')?.textContent).toBe(
        "inbox+newtoken98765432@saarathi.dev",
      );
    });
    expect(root.querySelector("#kjc-gmail-notice")?.textContent).toContain("old address is now inactive");
  });

  it("keeps the Gmail review queue working when inbound status fails", async () => {
    mocks.inbound.status.mockRejectedValueOnce(new Error("Inbound offline"));
    mountGmailReviewPanel(root, onRecordsChanged);
    await vi.waitFor(() => expect(root.querySelectorAll(".kjc-gmail-review")).toHaveLength(4));
    expect(root.querySelector<HTMLElement>("#kjc-inbound-card")?.hidden).toBe(true);
  });
});

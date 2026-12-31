import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";

const extensionDir = new URL("../../../extension/", import.meta.url);
const autofillCoreCode = readFileSync(new URL("autofill_core.js", extensionDir), "utf8");
const formEngineCode = readFileSync(new URL("form_engine.js", extensionDir), "utf8");
const contentCode = readFileSync(new URL("content.js", extensionDir), "utf8");
const manifest = JSON.parse(readFileSync(new URL("manifest.json", extensionDir), "utf8"));
const popupHtml = readFileSync(new URL("popup.html", extensionDir), "utf8");

const ATS_URL = "https://boards.greenhouse.io/acme/jobs/123";

const PROFILE = {
  personal_info: {
    name: "Test User",
    email: "test.user@example.org",
    phone: "+43 664 1234567",
    location: "Teststrasse 1, 1010 Wien, Austria",
    country: "Austria",
    city: "Wien",
    postal_code: "1010",
    linkedin_url: "https://linkedin.com/in/testuser",
    github_url: "https://github.com/testuser",
    gender: "female",
  },
};

const JOB_LD = JSON.stringify({
  "@context": "https://schema.org",
  "@type": "JobPosting",
  title: "Software Engineer",
  hiringOrganization: { "@type": "Organization", name: "Acme" },
  identifier: { "@type": "PropertyValue", value: "123" },
});

interface LoadOptions {
  profile?: any;
  appData?: any;
  storage?: Record<string, any>;
  messageHandler?: (msg: any) => any;
  openOrClosedShadowRoot?: (el: any) => any;
}

function loadExtension(url: string, bodyHtml: string, options: LoadOptions = {}) {
  const dom = new JSDOM(
    `<!doctype html><html><head><title>Software Engineer</title></head><body>${bodyHtml}</body></html>`,
    { url, runScripts: "outside-only", pretendToBeVisual: true }
  );
  const w = dom.window as any;

  Object.defineProperty(w.HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get(this: any) {
      return this.style && this.style.display === "none" ? 0 : 120;
    },
  });
  Object.defineProperty(w.HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: any) {
      return this.style && this.style.display === "none" ? 0 : 32;
    },
  });
  w.HTMLElement.prototype.scrollIntoView = function () {};
  w.CSS = {
    escape: (value: string) => String(value).replace(/[^a-zA-Z0-9_-]/g, (c) => `\\${c}`),
  };

  class FakeDataTransfer {
    _files: any[] = [];
    items = {
      add: (file: any) => {
        this._files.push(file);
      },
      clear: () => {
        this._files = [];
      },
    };
    get files() {
      return this._files;
    }
  }
  w.DataTransfer = FakeDataTransfer;
  Object.defineProperty(w.HTMLInputElement.prototype, "files", {
    configurable: true,
    get(this: any) {
      return this._sarathiFiles || [];
    },
    set(this: any, value: any) {
      this._sarathiFiles = Array.from(value || []);
    },
  });

  const messages: any[] = [];
  const listeners: any[] = [];
  const profile = options.profile || PROFILE;
  const appData = options.appData === undefined ? { found: false } : options.appData;
  const storageData = options.storage || {};
  const chrome = {
    runtime: {
      sendMessage: async (msg: any) => {
        messages.push(msg);
        if (options.messageHandler) {
          const custom = await options.messageHandler(msg);
          if (custom !== undefined) return custom;
        }
        switch (msg.action) {
          case "fetch_profile":
            return { success: true, data: profile };
          case "get_learned_fields":
            return { success: true, fields: {} };
          case "lookup_application":
            return appData ? { success: true, data: appData } : { success: false };
          case "fetch_pdf_base64":
            return { success: true, base64: Buffer.from(`%PDF-1.4 ${msg.path}`).toString("base64") };
          case "ai_form_autofill":
            return { success: true, resolutions: [] };
          case "discover_seed":
            return { success: true, data: { added: false } };
          default:
            return { success: true };
        }
      },
      onMessage: {
        addListener: (fn: any) => listeners.push(fn),
      },
    },
    storage: {
      local: { get: async () => storageData, set: async () => undefined },
      session: { get: async () => ({}), set: async () => undefined, remove: async () => undefined },
    },
    dom: options.openOrClosedShadowRoot ? { openOrClosedShadowRoot: options.openOrClosedShadowRoot } : undefined,
  };
  w.chrome = chrome;

  Object.defineProperty(w.document, "readyState", { configurable: true, get: () => "complete" });

  w.eval(autofillCoreCode);
  w.eval(formEngineCode);
  w.eval(contentCode);
  // Simulate a portal confirming uploads in the DOM (filename + uploaded).
  w.document.addEventListener("change", (ev: any) => {
    const el = ev.composedPath?.()[0] || ev.target;
    if (el?.type === "file" && el.files?.length && !el.dataset.testUploadSuccess) {
      el.dataset.testUploadSuccess = "1";
      const note = w.document.createElement("span");
      note.className = "sarathi-test-upload-success";
      note.textContent = Array.from(el.files).map((f: any) => `${f.name} uploaded`).join(" ");
      el.parentElement?.appendChild(note);
    }
  });
  return { dom, window: w, messages, listeners };
}

function trigger(listeners: any[], message: any): Promise<any> {
  return new Promise((resolve) => {
    const handled = listeners[0](message, {}, resolve);
    expect(handled).toBe(true);
  });
}

describe("clean autofill — safety flow, review panel and undo", () => {
  it("fills safe fields, skips consent/EEO, gates AI by confidence/options, and can undo", async () => {
    const html = `
      <script type="application/ld+json">${JOB_LD}</script>
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="first_name">First Name *</label>
        <input id="first_name" name="first_name" type="text" required />
        <label for="city">City</label>
        <input id="city" name="city" type="text" />
        <label for="gender">Gender</label>
        <select id="gender" name="gender">
          <option value="">Select...</option>
          <option value="Male">Male</option>
          <option value="Decline">Decline to state</option>
        </select>
        <label for="consent"><input id="consent" name="consent" type="checkbox" required /> I agree to the privacy policy and acknowledge the declaration</label>
        <label for="notice_period">Notice period *</label>
        <input id="notice_period" name="notice_period" type="text" required />
        <label for="salary_currency">Salary currency *</label>
        <select id="salary_currency" name="salary_currency" required>
          <option value="">Select...</option>
          <option value="EUR">EUR</option>
          <option value="USD">USD</option>
        </select>
        <label for="custom_note">Why do you want this role? *</label>
        <textarea id="custom_note" name="custom_note" required></textarea>
        <div id="open-shadow-host"></div>
        <div id="closed-shadow-host"></div>
      </form>
    `;
    const closedRoots = new WeakMap<object, any>();
    let aiRequest: any = null;
    const loaded = loadExtension(ATS_URL, html, {
      storage: { eeo_policy: "fill" }, // legacy value must never fill demographics
      openOrClosedShadowRoot: (el: any) => closedRoots.get(el) || null,
      messageHandler: (msg: any) => {
        if (msg.action !== "ai_form_autofill") return undefined;
        aiRequest = msg;
        const byName: Record<string, any> = {};
        for (const field of msg.fields) byName[field.name] = field;
        const resolutions: any[] = [];
        if (byName.notice_period) {
          resolutions.push({
            field_id: byName.notice_period.field_id,
            action: "set_value",
            value: "4 weeks",
            confidence: 0.72,
            semantic_intent: "notice_period",
          });
        }
        if (byName.salary_currency) {
          resolutions.push({
            field_id: byName.salary_currency.field_id,
            action: "select_option",
            value: "GBP",
            confidence: 0.96,
            semantic_intent: "salary_currency",
          });
        }
        if (byName.custom_note) {
          resolutions.push({
            field_id: byName.custom_note.field_id,
            action: "set_value",
            value: "I like the team and the role.",
            confidence: 0.92,
            semantic_intent: "screening_question",
          });
        }
        return { success: true, resolutions };
      },
    });
    try {
      const doc = loaded.window.document;
      const openHost = doc.getElementById("open-shadow-host")!;
      const openShadow = openHost.attachShadow({ mode: "open" });
      openShadow.innerHTML = `<label for="linkedin">LinkedIn Profile</label><input id="linkedin" name="linkedin" type="url" />`;
      const closedHost = doc.getElementById("closed-shadow-host")!;
      const closedShadow = closedHost.attachShadow({ mode: "closed" });
      closedShadow.innerHTML = `<label for="github">GitHub Profile</label><input id="github" name="github" type="url" />`;
      closedRoots.set(closedHost, closedShadow);

      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });

      expect(res.success).toBe(true);
      expect(res.aiAttempted).toBe(true);
      expect(res.aiFilledCount).toBe(1);
      expect(res.identity).toMatchObject({
        portal: "greenhouse",
        company: "Acme",
        position: "Software Engineer",
        jobId: "123",
        needsConfirm: false,
      });

      // Deterministic safe fills.
      expect(doc.getElementById("first_name")!.value).toBe("Test");
      expect(doc.getElementById("city")!.value).toBe("Wien");

      // EEO legacy "fill" never uses the profile gender; it selects an explicit decline option.
      const gender = doc.getElementById("gender") as HTMLSelectElement;
      expect(gender.value).not.toBe("Male");
      expect(gender.value).toBe("Decline");

      // Legal consent is never auto-ticked and is marked for the user.
      const consent = doc.getElementById("consent") as HTMLInputElement;
      expect(consent.checked).toBe(false);
      expect(consent.classList.contains("sarathi-needs-user")).toBe(true);

      // Shadow DOM fields (open and closed) are found and filled.
      expect(openShadow.getElementById("linkedin")!.value).toBe("https://linkedin.com/in/testuser");
      expect(closedShadow.getElementById("github")!.value).toBe("https://github.com/testuser");

      // AI request never contains the legal checkbox or demographic select.
      expect(aiRequest).not.toBeNull();
      const sentNames = aiRequest.fields.map((f: any) => f.name);
      expect(sentNames).toContain("notice_period");
      expect(sentNames).toContain("salary_currency");
      expect(sentNames).toContain("custom_note");
      expect(sentNames).not.toContain("consent");
      expect(sentNames).not.toContain("gender");

      // Low-confidence AI answer is not applied; it becomes an amber suggestion.
      const notice = doc.getElementById("notice_period") as HTMLInputElement;
      expect(notice.value).toBe("");
      expect(notice.classList.contains("sarathi-needs-review")).toBe(true);
      expect(notice.dataset.sarathiSuggestion).toBe("4 weeks");

      // High-confidence but invalid option is rejected and becomes a review item.
      const salary = doc.getElementById("salary_currency") as HTMLSelectElement;
      expect(salary.value).toBe("");
      expect(salary.classList.contains("sarathi-needs-review")).toBe(true);

      // High-confidence valid AI answer is applied and marked as AI.
      const note = doc.getElementById("custom_note") as HTMLTextAreaElement;
      expect(note.value).toBe("I like the team and the role.");
      expect(note.classList.contains("sarathi-ai-filled")).toBe(true);

      // Review panel summarizes the run with identity and counts.
      const panel = doc.getElementById("sarathi-review-panel")!;
      expect(panel).not.toBeNull();
      expect(panel.textContent).toContain("Review before you submit");
      expect(panel.textContent).toContain("Acme — Software Engineer");
      expect(panel.textContent).toContain("2 to check");
      expect(panel.textContent).toContain("1 need you");
      expect(panel.textContent).toContain("Notice period");
      expect(panel.textContent).toContain("Salary currency");

      // Undo restores the previous values and removes the review panel.
      (doc.getElementById("sarathi-undo-btn") as HTMLButtonElement).click();
      expect(doc.getElementById("first_name")!.value).toBe("");
      expect(doc.getElementById("city")!.value).toBe("");
      expect(gender.value).toBe("");
      expect(note.value).toBe("");
      expect(openShadow.getElementById("linkedin")!.value).toBe("");
      expect(closedShadow.getElementById("github")!.value).toBe("");
      expect(consent.checked).toBe(false);
      expect(doc.getElementById("sarathi-review-panel")).toBeNull();
      expect(doc.getElementById("sarathi-toast")!.textContent).toContain("Fill undone");
    } finally {
      loaded.dom.window.close();
    }
  });

  it("sends only safe fields to AI-only fill and marks empty required fields for the user", async () => {
    const html = `
      <script type="application/ld+json">${JOB_LD}</script>
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="first_name">First Name</label>
        <input id="first_name" name="first_name" type="text" />
        <label for="gender">Gender *</label>
        <select id="gender" name="gender" required>
          <option value="">Select...</option>
          <option value="Male">Male</option>
          <option value="Female">Female</option>
        </select>
        <label for="consent"><input id="consent" name="consent" type="checkbox" required /> I consent to the privacy policy and acknowledge the declaration</label>
        <label for="hours">Available hours per week *</label>
        <input id="hours" name="hours" type="text" required />
      </form>
    `;
    let aiRequest: any = null;
    const loaded = loadExtension(ATS_URL, html, {
      messageHandler: (msg: any) => {
        if (msg.action !== "ai_form_autofill") return undefined;
        aiRequest = msg;
        const hours = msg.fields.find((f: any) => f.name === "hours");
        return {
          success: true,
          resolutions: hours
            ? [{ field_id: hours.field_id, action: "set_value", value: "40", confidence: 0.9, semantic_intent: "custom" }]
            : [],
        };
      },
    });
    try {
      const doc = loaded.window.document;
      const res = await trigger(loaded.listeners, { action: "trigger_ai_auto_fill" });

      expect(res.success).toBe(true);
      expect(res.aiFilledCount).toBeUndefined();
      expect(res.filledCount).toBe(1);
      expect(aiRequest.fields.map((f: any) => f.name)).toContain("hours");
      expect(aiRequest.fields.map((f: any) => f.name)).not.toContain("gender");
      expect(aiRequest.fields.map((f: any) => f.name)).not.toContain("consent");

      expect((doc.getElementById("hours") as HTMLInputElement).value).toBe("40");
      const gender = doc.getElementById("gender") as HTMLSelectElement;
      const consent = doc.getElementById("consent") as HTMLInputElement;
      expect(gender.value).toBe("");
      expect(consent.checked).toBe(false);
      expect(gender.classList.contains("sarathi-needs-user")).toBe(true);
      expect(consent.classList.contains("sarathi-needs-user")).toBe(true);

      const panel = doc.getElementById("sarathi-review-panel")!;
      expect(panel.textContent).toContain("2 need you");
    } finally {
      loaded.dom.window.close();
    }
  });

  it("marks German legal checkboxes as need-you and keeps them out of AI input", async () => {
    const phrases: Array<[string, string]> = [
      ["de_privacy", "Ich habe die Datenschutzerklärung gelesen und akzeptiere sie"],
      ["de_processing", "Ich stimme der Verarbeitung meiner Daten zu"],
      ["de_agb", "Ich akzeptiere die AGB"],
      ["de_accuracy", "Hiermit bestätige ich die Richtigkeit meiner Angaben"],
      ["de_einwilligung", "Einwilligung zur Speicherung meiner Daten"],
    ];
    const boxes = phrases
      .map(([id, text]) => `<label for="${id}">${text}</label><input id="${id}" name="${id}" type="checkbox" required />`)
      .join("\n");
    const html = `
      <script type="application/ld+json">${JOB_LD}</script>
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="first_name">First Name *</label>
        <input id="first_name" name="first_name" type="text" required />
        ${boxes}
        <label for="notice_period">Notice period *</label>
        <input id="notice_period" name="notice_period" type="text" required />
      </form>
    `;
    let aiRequest: any = null;
    const loaded = loadExtension(ATS_URL, html, {
      messageHandler: (msg: any) => {
        if (msg.action !== "ai_form_autofill") return undefined;
        aiRequest = msg;
        return { success: true, resolutions: [] };
      },
    });
    try {
      const doc = loaded.window.document;
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      expect(res.success).toBe(true);
      expect((doc.getElementById("first_name") as HTMLInputElement).value).toBe("Test");

      for (const [id] of phrases) {
        const box = doc.getElementById(id) as HTMLInputElement;
        expect(box.checked).toBe(false);
        expect(box.classList.contains("sarathi-needs-user")).toBe(true);
      }

      expect(aiRequest).not.toBeNull();
      const sentNames = aiRequest.fields.map((f: any) => f.name);
      expect(sentNames).toContain("notice_period");
      for (const [id] of phrases) {
        expect(sentNames).not.toContain(id);
      }
    } finally {
      loaded.dom.window.close();
    }
  });

  it("leaves an AI-clicked checkbox checked", async () => {
    const html = `
      <script type="application/ld+json">${JOB_LD}</script>
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="relocate">I am willing to relocate for this role *</label>
        <input id="relocate" name="relocate" type="checkbox" required />
      </form>
    `;
    const loaded = loadExtension(ATS_URL, html, {
      messageHandler: (msg: any) => {
        if (msg.action !== "ai_form_autofill") return undefined;
        const box = msg.fields.find((f: any) => f.name === "relocate");
        return {
          success: true,
          resolutions: box
            ? [{ field_id: box.field_id, action: "click", value: "yes", confidence: 0.9, semantic_intent: "relocation" }]
            : [],
        };
      },
    });
    try {
      const doc = loaded.window.document;
      const box = doc.getElementById("relocate") as HTMLInputElement;
      const res = await trigger(loaded.listeners, { action: "trigger_ai_auto_fill" });
      expect(res.success).toBe(true);
      expect(res.filledCount).toBe(1);
      expect(box.checked).toBe(true);
      expect(box.classList.contains("sarathi-ai-filled")).toBe(true);
      expect(box.classList.contains("sarathi-needs-review")).toBe(false);
    } finally {
      loaded.dom.window.close();
    }
  });
});

describe("clean autofill — phone country, low-confidence documents and DOCX uploads", () => {
  it("selects the phone country from the profile and fills the number with that dial code", async () => {
    const html = `
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="phone">Phone</label>
        <div class="iti">
          <div class="iti__flag-container">
            <div class="iti__selected-flag"></div>
            <span class="iti__selected-dial-code">+49</span>
          </div>
          <ul>
            <li class="iti__country" data-country-code="de" data-dial-code="49">Germany</li>
            <li class="iti__country" data-country-code="at" data-dial-code="43">Austria</li>
          </ul>
          <input id="phone" name="phone" type="tel" />
        </div>
      </form>
    `;
    const loaded = loadExtension(ATS_URL, html);
    try {
      const w = loaded.window as any;
      const doc = w.document;
      const dial = doc.querySelector(".iti__selected-dial-code");
      w.__pickedCountry = "";
      doc.querySelectorAll(".iti__country").forEach((opt: any) => {
        opt.addEventListener("click", () => {
          w.__pickedCountry = opt.getAttribute("data-country-code");
          dial.textContent = `+${opt.getAttribute("data-dial-code")}`;
        });
      });

      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      expect(res.success).toBe(true);
      expect(w.__pickedCountry).toBe("at");
      expect(dial.textContent).toBe("+43");
      expect((doc.getElementById("phone") as HTMLInputElement).value.startsWith("+43")).toBe(true);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("does not attach documents when the CRM match confidence is below the threshold", async () => {
    const html = `
      <script type="application/ld+json">${JOB_LD}</script>
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="resume-input">Resume/CV</label>
        <input id="resume-input" name="resume" type="file" />
      </form>
    `;
    const loaded = loadExtension(ATS_URL, html, {
      appData: {
        found: true,
        company: "Acme",
        position: "Software Engineer",
        job_url: ATS_URL,
        match_confidence: 0.5,
        cv_path: "/applications/2026-12-30/acme_cv.pdf",
        cv_filename: "acme_cv.pdf",
      },
    });
    try {
      const doc = loaded.window.document;
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.attachedCount).toBe(0);
      expect((doc.getElementById("resume-input") as HTMLInputElement).files?.length || 0).toBe(0);
      expect(loaded.messages.some((m) => m.action === "fetch_pdf_base64")).toBe(false);
      const panel = doc.getElementById("sarathi-review-panel")!;
      expect(panel.textContent).toContain("Documents");
      expect(panel.textContent).toContain("CRM match is weak");
    } finally {
      loaded.dom.window.close();
    }
  });

  it("attaches a DOCX document when the upload field accepts DOCX", async () => {
    const html = `
      <script type="application/ld+json">${JOB_LD}</script>
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="resume-input">Resume/CV</label>
        <input id="resume-input" name="resume" type="file" accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" />
      </form>
    `;
    const loaded = loadExtension(ATS_URL, html, {
      appData: {
        found: true,
        company: "Acme",
        position: "Software Engineer",
        job_url: ATS_URL,
        match_confidence: 1.0,
        cv_path: "/applications/2026-12-30/acme_cv.docx",
        cv_filename: "acme_cv.docx",
      },
    });
    try {
      const input = loaded.window.document.getElementById("resume-input") as HTMLInputElement;
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.success).toBe(true);
      expect(res.attachedCount).toBe(1);
      const files = Array.from(input.files || []) as any[];
      expect(files.map((f) => f.name)).toEqual(["acme_cv.docx"]);
      expect(files[0].type).toBe("application/vnd.openxmlformats-officedocument.wordprocessingml.document");
      expect(res.attachedFiles).toContain("acme_cv.docx");
    } finally {
      loaded.dom.window.close();
    }
  });

  it("skips a DOCX document when the upload field accepts only PDF", async () => {
    const html = `
      <script type="application/ld+json">${JOB_LD}</script>
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="resume-input">Resume/CV</label>
        <input id="resume-input" name="resume" type="file" accept=".pdf,application/pdf" />
      </form>
    `;
    const loaded = loadExtension(ATS_URL, html, {
      appData: {
        found: true,
        company: "Acme",
        position: "Software Engineer",
        job_url: ATS_URL,
        match_confidence: 1.0,
        cv_path: "/applications/2026-12-30/acme_cv.docx",
        cv_filename: "acme_cv.docx",
      },
    });
    try {
      const doc = loaded.window.document;
      const input = doc.getElementById("resume-input") as HTMLInputElement;
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });
      expect(res.attachedCount).toBe(0);
      expect(input.files?.length || 0).toBe(0);
      const panel = doc.getElementById("sarathi-review-panel")!;
      expect(panel.textContent).toContain("does not accept this file type");
    } finally {
      loaded.dom.window.close();
    }
  });
});

describe("clean autofill — extension packaging and frame registration", () => {
  it("loads autofill_core before form_engine/content, supports frames, and registers the frame", async () => {
    const scripts = manifest.content_scripts?.[0]?.js || [];
    expect(manifest.version).toBe("1.5.2");
    expect(manifest.content_scripts?.[0]?.all_frames).toBe(true);
    expect(manifest.content_scripts?.[0]?.match_origin_as_fallback).toBe(true);
    expect(scripts.indexOf("autofill_core.js")).toBeGreaterThanOrEqual(0);
    expect(scripts.indexOf("autofill_core.js")).toBeLessThan(scripts.indexOf("form_engine.js"));
    expect(scripts.indexOf("form_engine.js")).toBeLessThan(scripts.indexOf("content.js"));
    expect(popupHtml).toContain('<script src="autofill_core.js"></script>');
    expect(popupHtml).toContain("Saarathi v1.5.2");
    expect(popupHtml).not.toContain('value="fill"');

    const html = `
      <form id="apply-form">
        <label for="first_name">First Name</label>
        <input id="first_name" name="first_name" type="text" />
        <label for="email">Email</label>
        <input id="email" name="email" type="email" />
        <label for="resume">Resume</label>
        <input id="resume" name="resume" type="file" />
      </form>
    `;
    const loaded = loadExtension(ATS_URL, html);
    try {
      const reg = loaded.messages.find((m) => m.action === "register_frame");
      expect(reg).toBeTruthy();
      expect(reg.hasForm).toBe(true);
      expect(reg.score).toBeGreaterThanOrEqual(40);
      expect(reg.url).toBe(ATS_URL);
    } finally {
      loaded.dom.window.close();
    }
  });
});

describe("v1.5.2 roadmap features — Personio matcher, Workday step banner, Generate CV", () => {
  it("matches German Personio labels deterministically and excludes them from AI input", async () => {
    const personioUrl = "https://acme.jobs.personio.de/job/42/apply";
    const profile = {
      personal_info: {
        name: "Max Mustermann",
        email: "max.mustermann@example.org",
        phone: "+49 170 1234567",
        location: "Musterstrasse 1, 10115 Berlin, Germany",
        available_from: "2027-02-01",
        salary_expectations: "65000 EUR",
      },
    };
    const html = `
      <h1>Backend Engineer</h1>
      <form data-testid="application-form">
        <div class="field"><label for="p_fn">Vorname *</label><input id="p_fn" name="f1" type="text" required /></div>
        <div class="field"><label for="p_ln">Nachname *</label><input id="p_ln" name="f2" type="text" required /></div>
        <div class="field"><label for="p_em">E-Mail-Adresse *</label><input id="p_em" name="f3" type="text" required /></div>
        <div class="field"><label for="p_ph">Telefonnummer *</label><input id="p_ph" name="f4" type="text" required /></div>
        <div class="field"><label for="p_av">Verfügbar ab *</label><input id="p_av" name="f5" type="text" required /></div>
        <div class="field"><label for="p_sal">Gehaltsvorstellung *</label><input id="p_sal" name="f6" type="text" required /></div>
        <div class="field"><label for="p_q">Warum möchten Sie bei uns arbeiten? *</label><textarea id="p_q" name="f7" required></textarea></div>
      </form>
    `;
    let aiRequest: any = null;
    const loaded = loadExtension(personioUrl, html, {
      profile,
      messageHandler: (msg: any) => {
        if (msg.action !== "ai_form_autofill") return undefined;
        aiRequest = msg;
        return { success: true, resolutions: [] };
      },
    });
    try {
      const doc = loaded.window.document;
      const res = await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      expect(res.success).toBe(true);
      const standardFilled = doc.querySelectorAll(".sarathi-auto-filled:not(.sarathi-ai-filled)").length;
      expect(standardFilled).toBeGreaterThanOrEqual(4);
      expect(standardFilled).toBe(6);

      expect((doc.getElementById("p_fn") as HTMLInputElement).value).toBe("Max");
      expect((doc.getElementById("p_ln") as HTMLInputElement).value).toBe("Mustermann");
      expect((doc.getElementById("p_em") as HTMLInputElement).value).toBe("max.mustermann@example.org");
      expect((doc.getElementById("p_ph") as HTMLInputElement).value).toContain("170");
      expect((doc.getElementById("p_av") as HTMLInputElement).value).toBe("2027-02-01");
      expect((doc.getElementById("p_sal") as HTMLInputElement).value).toBe("65000 EUR");

      expect(aiRequest).not.toBeNull();
      const sentNames = aiRequest.fields.map((f: any) => f.name);
      expect(sentNames).toEqual(["f7"]);
    } finally {
      loaded.dom.window.close();
    }
  });

  it("shows Workday step indicator banner in review panel and never clicks Next or Submit", async () => {
    const workdayUrl = "https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/Berlin/Backend-Engineer_R123/apply";
    let nextClicked = 0;
    let submitClicked = 0;
    const html = `
      <div data-automation-id="progressBar" aria-label="Step 2 of 5">Step 2 of 5</div>
      <form data-automation-id="applyFlowPage">
        <label for="wd_fn">First Name</label>
        <input id="wd_fn" name="firstName" type="text" />
        <button type="button" id="wd-next">Next</button>
        <button type="submit" id="wd-submit">Submit</button>
      </form>
    `;
    const loaded = loadExtension(workdayUrl, html);
    try {
      const doc = loaded.window.document;
      doc.getElementById("wd-next")!.addEventListener("click", () => { nextClicked += 1; });
      doc.getElementById("wd-submit")!.addEventListener("click", (e: Event) => { e.preventDefault(); submitClicked += 1; });

      await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "full" });
      expect(nextClicked).toBe(0);
      expect(submitClicked).toBe(0);

      const panel = doc.getElementById("sarathi-review-panel")!;
      expect(panel).not.toBeNull();
      expect(panel.textContent).toContain("Step 2 of 5");
    } finally {
      loaded.dom.window.close();
    }
  });

  it("renders Generate CV button for missing tailored CV and sends generate_missing_cv only on click", async () => {
    const html = `
      <script type="application/ld+json">${JOB_LD}</script>
      <h1>Software Engineer</h1>
      <form id="apply-form">
        <label for="cv">Resume/CV</label>
        <input id="cv" name="resume" type="file" />
      </form>
    `;
    const loaded = loadExtension(ATS_URL, html, {
      appData: {
        found: true,
        is_tailored: false,
        company: "Acme",
        position: "Software Engineer",
        job_url: ATS_URL,
        cv_path: "/api/documents/download/master_cv.pdf",
        cv_filename: "master_cv.pdf",
      },
    });
    try {
      const doc = loaded.window.document;
      await trigger(loaded.listeners, { action: "trigger_auto_fill", mode: "files_only" });

      // Never auto-runs.
      expect(loaded.messages.some((m) => m.action === "generate_missing_cv")).toBe(false);

      const genBtn = doc.querySelector('#sarathi-review-panel button[data-sarathi-action="generate-cv"]') as HTMLButtonElement | null;
      expect(genBtn).not.toBeNull();
      expect(genBtn!.textContent).toContain("Generate CV");

      genBtn!.click();
      await new Promise((r) => setTimeout(r, 10));

      const genMsg = loaded.messages.find((m) => m.action === "generate_missing_cv");
      expect(genMsg).toBeTruthy();
      expect(genMsg.company).toBe("Acme");
      expect(genMsg.position).toBe("Software Engineer");
      expect(genMsg.job_url).toBe(ATS_URL);
    } finally {
      loaded.dom.window.close();
    }
  });
});

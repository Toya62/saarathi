import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";

const extensionDir = new URL("../../../extension/", import.meta.url);
const coreCode = readFileSync(new URL("autofill_core.js", extensionDir), "utf8");
const engineCode = readFileSync(new URL("form_engine.js", extensionDir), "utf8");

function loadModule(code: string): any {
  const mod = { exports: {} as any };
  new Function("module", "exports", code)(mod, mod.exports);
  return mod.exports;
}

const Core = loadModule(coreCode);
const Engine = loadModule(engineCode);

describe("autofill core — identity resolution", () => {
  it("uses JSON-LD JobPosting, job ID and ATS portal for a high-confidence identity", () => {
    const jsonLd = Core.extractJsonLdJobPosting([
      JSON.stringify({
        "@context": "https://schema.org",
        "@graph": [
          { "@type": "Organization", name: "Ignored Org" },
          {
            "@type": "JobPosting",
            title: "Senior Backend Engineer (m/f/d)",
            hiringOrganization: { "@type": "Organization", name: "Acme GmbH" },
            identifier: { "@type": "PropertyValue", value: "123456" },
            jobLocation: { address: { addressLocality: "Berlin", addressCountry: "DE" } },
          },
        ],
      }),
      "not json",
    ]);
    expect(jsonLd.company).toBe("Acme GmbH");
    expect(jsonLd.title).toBe("Senior Backend Engineer (m/f/d)");
    expect(jsonLd.location).toContain("Berlin");

    const identity = Core.resolveJobIdentity({
      url: "https://boards.greenhouse.io/acme/jobs/123456",
      portal: "greenhouse",
      jsonLd,
      h1: "Senior Backend Engineer",
      domCompany: "acme",
      domPosition: "Senior Backend Engineer",
      isAggregator: () => false,
    });
    expect(identity.company).toBe("Acme GmbH");
    expect(identity.position).toBe("Senior Backend Engineer (m/f/d)");
    expect(identity.jobId).toBe("123456");
    expect(identity.conflict).toBe(false);
    expect(identity.needsConfirm).toBe(false);
    expect(identity.confidence).toBeGreaterThanOrEqual(0.9);
  });

  it("trusts the visible H1 over stale JSON-LD and asks for confirmation on conflict", () => {
    const identity = Core.resolveJobIdentity({
      url: "https://jobs.lever.co/acme",
      portal: "lever",
      jsonLd: { title: "Data Engineer", company: "Acme" },
      h1: "Senior Software Engineer",
      domCompany: "Acme",
      domPosition: "Senior Software Engineer",
      isAggregator: () => false,
    });
    expect(identity.position).toBe("Senior Software Engineer");
    expect(identity.source.position).toBe("h1");
    expect(identity.conflict).toBe(true);
    expect(identity.needsConfirm).toBe(true);
    expect(identity.confidence).toBeLessThan(0.8);
  });

  it("asks for confirmation when the page has no reliable company or role", () => {
    const identity = Core.resolveJobIdentity({
      url: "https://example.org/careers/apply",
      portal: "generic",
      jsonLd: {},
      h1: "",
      domCompany: "",
      domPosition: "",
      isAggregator: () => false,
    });
    expect(identity.company).toBe("");
    expect(identity.position).toBe("");
    expect(identity.needsConfirm).toBe(true);
    expect(identity.confidence).toBeLessThan(0.5);
  });

  it("extracts posting IDs from each main ATS URL shape", () => {
    expect(Core.extractJobIdFromUrl("https://boards.greenhouse.io/acme/jobs/123456?gh_src=x", "greenhouse")).toBe("123456");
    expect(Core.extractJobIdFromUrl("https://jobs.lever.co/acme/0f8fad5b-d9cb-469f-a165-70867728950e", "lever")).toBe("0f8fad5b-d9cb-469f-a165-70867728950e");
    expect(Core.extractJobIdFromUrl("https://jobs.ashbyhq.com/acme/0f8fad5b-d9cb-469f-a165-70867728950e", "ashby")).toBe("0f8fad5b-d9cb-469f-a165-70867728950e");
    expect(Core.extractJobIdFromUrl("https://acme.jobs.personio.de/job/98765", "personio")).toBe("98765");
    expect(Core.extractJobIdFromUrl("https://apply.workable.com/acme/j/ABC123XYZ/", "workable")).toBe("ABC123XYZ");
    expect(Core.extractJobIdFromUrl("https://jobs.smartrecruiters.com/Acme/744000012345", "smartrecruiters")).toBe("744000012345");
    expect(Core.extractJobIdFromUrl("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/Berlin/Software-Engineer_R12345", "workday")).toBe("R12345");
  });
});

describe("autofill core — safety tiers and AI validation", () => {
  it("marks legal, consent, EEO and sensitive fields as red tier", () => {
    expect(Core.isRedTierField({ label: "I acknowledge the privacy policy", type: "checkbox" })).toBe(true);
    expect(Core.isRedTierField({ label: "I consent to the declaration", type: "checkbox" })).toBe(true);
    expect(Core.isRedTierField({ label: "Gender", type: "select" })).toBe(true);
    expect(Core.isRedTierField({ label: "Date of birth", type: "input" })).toBe(true);
    expect(Core.isRedTierField({ label: "Are you authorized to work?", type: "radio" })).toBe(false);
    expect(Core.isRedTierField({ label: "Preferred start date", type: "date" })).toBe(false);
    expect(Core.isConsentCheckbox("I agree to the privacy policy")).toBe(true);
  });

  it("detects German legal and consent checkbox phrases", () => {
    const phrases = [
      "Ich habe die Datenschutzerklärung gelesen und akzeptiere sie",
      "Datenschutzhinweise zur Kenntnis genommen",
      "Ich stimme der Verarbeitung meiner Daten zu",
      "Ich akzeptiere die AGB",
      "Hiermit bestätige ich die Richtigkeit meiner Angaben",
      "Einwilligung zur Speicherung meiner Daten",
    ];
    for (const phrase of phrases) {
      expect(Core.isConsentCheckbox(phrase)).toBe(true);
      expect(Core.isRedTierField({ label: phrase, type: "checkbox" })).toBe(true);
    }
    expect(Core.isConsentCheckbox("Ich bin bereit umzuziehen")).toBe(false);
    expect(Core.isRedTierField({ label: "Ich bin bereit umzuziehen", type: "checkbox" })).toBe(false);
  });

  it("skips AI answers when confidence is missing or invalid", () => {
    const textField = { field_id: "f1", type: "text", tag: "input", label: "Notice period" };
    expect(Core.validateAiResolution(textField, { action: "set_value", value: "4 weeks" })).toMatchObject({
      apply: false,
      status: "skip",
      reason: "missing_confidence",
    });
    expect(Core.validateAiResolution(textField, { action: "set_value", value: "4 weeks", confidence: null })).toMatchObject({
      apply: false,
      status: "skip",
      reason: "missing_confidence",
    });
    expect(Core.validateAiResolution(textField, { action: "set_value", value: "4 weeks", confidence: "abc" })).toMatchObject({
      apply: false,
      status: "skip",
      reason: "invalid_confidence",
    });
    expect(Core.validateAiResolution(textField, { action: "set_value", value: "4 weeks", confidence: 1.5 })).toMatchObject({
      apply: false,
      status: "skip",
      reason: "invalid_confidence",
    });
    expect(Core.validateAiResolution(textField, { action: "set_value", value: "4 weeks", confidence: -0.1 })).toMatchObject({
      apply: false,
      status: "skip",
      reason: "invalid_confidence",
    });
  });

  it("applies only high-confidence, valid AI resolutions", () => {
    const textField = { field_id: "f1", type: "text", tag: "input", label: "Notice period" };
    expect(Core.validateAiResolution(textField, { action: "set_value", value: "4 weeks", confidence: 0.92 })).toMatchObject({
      apply: true,
      status: "apply",
    });
    expect(Core.validateAiResolution(textField, { action: "set_value", value: "4 weeks", confidence: 0.72 })).toMatchObject({
      apply: false,
      status: "review",
      reason: "needs_confirmation",
      suggestion: "4 weeks",
    });
    expect(Core.validateAiResolution(textField, { action: "set_value", value: "4 weeks", confidence: 0.45 })).toMatchObject({
      apply: false,
      status: "skip",
      reason: "low_confidence",
    });
  });

  it("never applies AI answers to red-tier fields", () => {
    const consent = { field_id: "c1", type: "checkbox", tag: "input", label: "I consent to the privacy policy" };
    expect(Core.validateAiResolution(consent, { action: "click", value: "yes", confidence: 0.99 })).toMatchObject({
      apply: false,
      status: "needs_user",
      reason: "protected_or_legal_field",
    });
    const gender = { field_id: "g1", type: "select", tag: "select", label: "Gender", options: ["Male", "Female", "Decline to state"] };
    expect(Core.validateAiResolution(gender, { action: "select_option", value: "Male", confidence: 0.99 })).toMatchObject({
      apply: false,
      status: "needs_user",
    });
  });

  it("rejects AI options that are not on the form and canonicalizes real options", () => {
    const select = { field_id: "s1", type: "select", tag: "select", label: "Salary currency *", options: ["Select...", "EUR", "USD"] };
    expect(Core.validateAiResolution(select, { action: "select_option", value: "GBP", confidence: 0.96 })).toMatchObject({
      apply: false,
      status: "review",
      reason: "option_not_found",
    });
    expect(Core.validateAiResolution(select, { action: "select_option", value: "eur", confidence: 0.96 })).toMatchObject({
      apply: true,
      status: "apply",
      canonicalValue: "EUR",
    });
    expect(Core.validateAiResolution(select, { action: "select_option", value: "EUR", selected_option_index: 2, confidence: 0.96 })).toMatchObject({
      apply: true,
      canonicalValue: "EUR",
    });
    expect(Core.validateAiResolution(select, { action: "select_option", value: "GBP", selected_option_index: 2, confidence: 0.96 })).toMatchObject({
      apply: false,
      status: "review",
      reason: "option_not_found",
    });
    const noOptions = { field_id: "s2", type: "select", tag: "select", label: "Country", options: [] };
    expect(Core.validateAiResolution(noOptions, { action: "select_option", value: "Germany", confidence: 0.96 })).toMatchObject({
      apply: false,
      status: "review",
      reason: "options_unavailable",
    });
  });

  it("validates email and number formats", () => {
    expect(Core.validateAiResolution(
      { field_id: "e1", type: "email", tag: "input", label: "Email" },
      { action: "set_value", value: "not-an-email", confidence: 0.95 }
    )).toMatchObject({ apply: false, status: "review", reason: "invalid_email" });
    expect(Core.validateAiResolution(
      { field_id: "n1", type: "number", tag: "input", label: "Years" },
      { action: "set_value", value: "abc", confidence: 0.95 }
    )).toMatchObject({ apply: false, status: "review", reason: "invalid_number" });
  });
});

describe("autofill core — phone, documents and portal adapters", () => {
  it("parses local phone numbers with the profile country instead of a fixed +49", () => {
    const at = Core.parsePhoneNumber("0664 1234567", "AT");
    expect(at.dialCode).toBe("+43");
    expect(at.e164).toBe("+436641234567");
    const india = Core.parsePhoneNumber("09876543210", "IN");
    expect(india.dialCode).toBe("+91");
    expect(india.e164).toBe("+919876543210");
    const intl = Core.parsePhoneNumber("+43 664 1234567", "DE");
    expect(intl.dialCode).toBe("+43");
    expect(intl.nationalDigits).toBe("6641234567");
    expect(Core.getDialCode("AT")).toBe("43");
  });

  it("handles PDF and DOCX acceptance per upload field", () => {
    const el = (accept: string) => ({ getAttribute: (name: string) => (name === "accept" ? accept : null) });
    expect(Core.isDocumentAccepted(el(".pdf"), "cv.pdf")).toBe(true);
    expect(Core.isDocumentAccepted(el(".pdf"), "cv.docx")).toBe(false);
    expect(Core.isDocumentAccepted(el(".docx"), "cv.docx")).toBe(true);
    expect(Core.isDocumentAccepted(el(".docx"), "cv.pdf")).toBe(false);
    expect(Core.isDocumentAccepted(el(""), "cv.docx")).toBe(true);
    expect(Core.isDocumentAccepted(el("*/*"), "cv.docx")).toBe(true);
    expect(Core.isDocumentAccepted(el("application/vnd.openxmlformats-officedocument.wordprocessingml.document"), "cv.docx")).toBe(true);
    expect(Core.inferMimeType("cv.docx")).toBe("application/vnd.openxmlformats-officedocument.wordprocessingml.document");
    expect(Core.hasDocumentExtension("cv.docx")).toBe(true);
    expect(Core.hasDocumentExtension("photo.png")).toBe(false);
  });

  it("covers every portal rule with an adapter and marks Workday as multi-step", () => {
    for (const rule of Engine.PORTAL_RULES) {
      const adapter = Core.getPortalAdapter(rule.id);
      expect(adapter, `missing adapter for ${rule.id}`).toBeTruthy();
      expect(Array.isArray(adapter.formSelectors)).toBe(true);
    }
    for (const id of ["greenhouse", "personio", "lever", "ashby", "smartrecruiters", "workable"]) {
      const adapter = Core.getPortalAdapter(id);
      expect(adapter.label).toBeTruthy();
      expect(adapter.positionSelectors.length).toBeGreaterThan(0);
    }
    expect(Core.getPortalAdapter("workday").multiStep).toBe(true);
    expect(Core.getPortalAdapter("greenhouse").multiStep).toBe(false);
    expect(Core.getPortalAdapter("linkedin").aggregator).toBe(true);
    expect(Core.PORTAL_ADAPTERS.greenhouse.aggregator).toBeUndefined();
  });

  it("treats weak lookup matches as not confident for document attachment", () => {
    expect(Core.isLookupMatchConfident({ found: false })).toBe(true);
    expect(Core.isLookupMatchConfident({ found: true, match_confidence: 0.9 })).toBe(true);
    expect(Core.isLookupMatchConfident({ found: true, match_confidence: 0.5 })).toBe(false);
    expect(Core.isLookupMatchConfident({ found: true })).toBe(true);
  });
});

describe("autofill hardening helpers", () => {
  it("catches willige, talent-pool, storage and newsletter consent variants", () => {
    for (const label of [
      "Ich willige in die Verarbeitung meiner Daten ein",
      "Aufnahme in den Talentpool",
      "Speicherung meiner Bewerbungsdaten für 12 Monate",
      "Newsletter abonnieren (Opt-in)",
      "Ich bin mit der Aufbewahrung einverstanden",
    ]) {
      expect(Core.isRedTierField({ type: "checkbox", label }), label).toBe(true);
      expect(Core.isCorrectionStorable({ type: "text", label }), label).toBe(false);
    }
  });
  it("classifies upload signals, slots and size limits", () => {
    expect(Core.classifyUploadSignal("acme_cv.pdf uploaded", ["acme_cv.pdf"])).toBe("success");
    expect(Core.classifyUploadSignal("Uploading 40%", ["acme_cv.pdf"])).toBe("progress");
    expect(Core.classifyUploadSignal("Upload failed: file too large", ["acme_cv.pdf"])).toBe("error");
    expect(Core.classifyUploadSignal("acme_cv.pdf", ["acme_cv.pdf"])).toBe("named");
    expect(Core.classifyDocumentSlot("Anschreiben")).toBe("cover");
    expect(Core.documentSlotAllows("cover", "cv")).toBe(false);
    expect(Core.documentSlotAllows("certificates", "degree")).toBe(true);
    expect(Core.parseUploadSizeLimit("Maximum file size 5 MB")).toBe(5 * 1024 * 1024);
    expect(Core.parseUploadSizeLimit("bis zu 2,5 MB")).toBe(Math.floor(2.5 * 1024 * 1024));
  });
  it("read-back matching and correction keys are stable and label-scoped", () => {
    expect(Core.valuesMatch("Germany", "Deutschland (Germany)", "select")).toBe(true);
    expect(Core.valuesMatch("2027-01-06", "06.01.2027", "date")).toBe(true);
    expect(Core.valuesMatch("4 weeks", "8 weeks", "text")).toBe(false);
    expect(Core.correctionKey("personio", "Notice period", "text", "u_test")).toBe(Core.correctionKey("personio", "Notice  period", "text", "u_test"));
    expect(Core.correctionKey("personio", "Notice period", "text", "u_test")).not.toBe(Core.correctionKey("lever", "Notice period", "text", "u_test"));
  });
});

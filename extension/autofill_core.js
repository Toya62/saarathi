/**
 * Saarathi shared autofill rules.
 *
 * Pure helpers used by content.js, popup.js and tests. No DOM access and no
 * network calls. Keeping the safety rules here makes them easy to test and
 * keeps the content script and popup in agreement.
 */
(function (root) {
  "use strict";

  const AI_APPLY_MIN = 0.85;
  const AI_REVIEW_MIN = 0.60;
  const IDENTITY_CONFIRM_BELOW = 0.80;
  const DOC_MATCH_CONFIRM_BELOW = 0.70;

  // ISO-3166 alpha-2 -> international dial code (without "+").
  const DIAL_CODES = {
    DE: "49", AT: "43", CH: "41", GB: "44", US: "1", CA: "1", IN: "91", NP: "977",
    FR: "33", NL: "31", PL: "48", ES: "34", IT: "39", BE: "32", SE: "46", DK: "45",
    NO: "47", FI: "358", CZ: "420", PT: "351", IE: "353", AU: "61", NZ: "64",
    SG: "65", JP: "81", CN: "86", BR: "55", TR: "90", UA: "380", RO: "40", GR: "30",
    HU: "36", LU: "352", BG: "359", HR: "385", SK: "421", SI: "386", EE: "372",
    LV: "371", LT: "370", IS: "354",
  };

  const COUNTRY_NAMES = {
    DE: "Germany", AT: "Austria", CH: "Switzerland", GB: "United Kingdom",
    US: "United States", CA: "Canada", IN: "India", NP: "Nepal", FR: "France",
    NL: "Netherlands", PL: "Poland", ES: "Spain", IT: "Italy", BE: "Belgium",
    SE: "Sweden", DK: "Denmark", NO: "Norway", FI: "Finland", CZ: "Czechia",
    PT: "Portugal", IE: "Ireland", AU: "Australia", NZ: "New Zealand",
    SG: "Singapore", JP: "Japan", CN: "China", BR: "Brazil", TR: "Turkey",
    UA: "Ukraine", RO: "Romania", GR: "Greece", HU: "Hungary", LU: "Luxembourg",
    BG: "Bulgaria", HR: "Croatia", SK: "Slovakia", SI: "Slovenia", EE: "Estonia",
    LV: "Latvia", LT: "Lithuania", IS: "Iceland",
  };

  const COUNTRY_SEARCH_ALIASES = {
    DE: ["Germany", "Deutschland"],
    AT: ["Austria", "Österreich"],
    CH: ["Switzerland", "Schweiz", "Suisse"],
    GB: ["United Kingdom", "UK", "Great Britain"],
    US: ["United States", "USA"],
    IN: ["India"],
    NP: ["Nepal"],
  };

  function normalizeIso(country) {
    const raw = String(country || "").trim().toUpperCase();
    if (DIAL_CODES[raw]) return raw;
    for (const [iso, aliases] of Object.entries(COUNTRY_SEARCH_ALIASES)) {
      if (aliases.some((a) => a.toUpperCase() === raw)) return iso;
    }
    return "";
  }

  function getDialCode(country) {
    const iso = normalizeIso(country);
    return (iso && DIAL_CODES[iso]) || "49";
  }

  function getCountryName(country) {
    const iso = normalizeIso(country);
    return (iso && COUNTRY_NAMES[iso]) || String(country || "").trim();
  }

  function getCountryAliases(country) {
    const iso = normalizeIso(country);
    if (!iso) {
      const text = String(country || "").trim();
      return text ? [text] : [];
    }
    const out = [iso, DIAL_CODES[iso]];
    for (const alias of COUNTRY_SEARCH_ALIASES[iso] || []) out.push(alias);
    const name = COUNTRY_NAMES[iso];
    if (name) out.push(name);
    return Array.from(new Set(out.filter(Boolean)));
  }

  // ── Phone parsing ────────────────────────────────────────────────────

  function parsePhoneNumber(rawPhone, defaultCountry = "DE") {
    const raw = String(rawPhone || "").trim();
    const cleaned = raw.replace(/[^\d+]/g, "");
    const iso = normalizeIso(defaultCountry) || "DE";
    const defaultDial = DIAL_CODES[iso] || "49";

    let dialCodeDigits = defaultDial;
    let nationalDigits = "";
    let normalized = cleaned;

    if (normalized.startsWith("00")) normalized = "+" + normalized.slice(2);

    if (normalized.startsWith("+")) {
      const bare = normalized.slice(1);
      const knownCodes = Array.from(new Set(Object.values(DIAL_CODES))).sort((a, b) => b.length - a.length);
      let matched = "";
      for (const code of knownCodes) {
        if (bare.startsWith(code)) {
          matched = code;
          break;
        }
      }
      if (!matched) {
        const m = bare.match(/^(\d{1,3})(\d+)$/);
        matched = m ? m[1] : defaultDial;
      }
      dialCodeDigits = matched;
      nationalDigits = bare.slice(matched.length).replace(/^0+/, "");
    } else if (normalized.startsWith("0")) {
      nationalDigits = normalized.slice(1);
    } else {
      nationalDigits = normalized;
    }

    const dialCode = `+${dialCodeDigits}`;
    const formattedNational = nationalDigits.length >= 10
      ? `${nationalDigits.slice(0, 3)} ${nationalDigits.slice(3, 6)} ${nationalDigits.slice(6)}`
      : nationalDigits;

    return {
      raw,
      countryIso: iso,
      dialCode,
      dialCodeDigits,
      nationalNumber: formattedNational,
      nationalDigits,
      leadingZero: nationalDigits ? `0${nationalDigits}` : "",
      e164: nationalDigits ? `${dialCode}${nationalDigits}` : raw,
      international: nationalDigits ? `${dialCode} ${formattedNational}` : raw,
    };
  }

  // ── Identity resolution ──────────────────────────────────────────────

  function cleanText(value) {
    return String(value || "").replace(/\s+/g, " ").trim();
  }

  function normalizeKey(value) {
    return cleanText(value)
      .toLowerCase()
      .replace(/[^a-z0-9äöüß]+/g, " ")
      .trim();
  }

  function normalizeCompanyKey(value) {
    const drop = new Set([
      "gmbh", "mbh", "ag", "se", "inc", "ltd", "limited", "llc", "corp",
      "corporation", "co", "kg", "ohg", "ug", "plc", "sarl", "srl", "bv",
      "nv", "pvt", "private", "group", "holding", "deutschland", "germany",
    ]);
    return normalizeKey(value).split(" ").filter((w) => w && !drop.has(w)).join(" ");
  }

  function companiesAgree(a, b) {
    const na = normalizeCompanyKey(a);
    const nb = normalizeCompanyKey(b);
    if (!na || !nb) return true;
    return na === nb || na.includes(nb) || nb.includes(na);
  }

  function cleanJobTitle(value) {
    let text = cleanText(value);
    text = text.replace(
      /^(?:job\s+application\s+for|application\s+for|apply\s+(?:now\s+)?(?:for|to)\s+(?:the\s+)?(?:position\s+of\s+)?|apply\s+for\s+(?:this\s+)?(?:job|position|role)\s*[:\-–]?\s*|bewerbung\s+(?:als|für)\s+)/i,
      ""
    );
    return cleanText(text);
  }

  const TITLE_STOP_WORDS = new Set([
    "the", "a", "an", "of", "and", "for", "in", "to", "with", "at", "on", "or",
    "apply", "application", "job", "position", "role", "career", "careers",
  ]);

  function titleTokens(value) {
    return normalizeKey(cleanJobTitle(value))
      .split(" ")
      .filter((w) => w.length > 1 && !TITLE_STOP_WORDS.has(w));
  }

  function titlesAgree(a, b) {
    const ta = titleTokens(a);
    const tb = titleTokens(b);
    if (ta.length === 0 || tb.length === 0) return true;
    const sa = ta.join(" ");
    const sb = tb.join(" ");
    if (sa === sb || sa.includes(sb) || sb.includes(sa)) return true;
    const setB = new Set(tb);
    const overlap = ta.filter((w) => setB.has(w)).length;
    if (overlap === 0) return false;
    return overlap / Math.min(ta.length, tb.length) >= 0.6;
  }

  function isGenericHeading(value) {
    const key = normalizeKey(value);
    if (!key) return true;
    return /^(?:apply|apply now|application|application form|bewerbung|bewerbungsformular|jobs?|careers?|karriere|open positions?|home|start application|submit application)$/.test(key);
  }

  function humanizeSlug(slug) {
    const text = cleanText(String(slug || "").replace(/[-_]+/g, " "));
    if (!text) return "";
    return text.split(" ").map((w) => w ? w.charAt(0).toUpperCase() + w.slice(1) : w).join(" ");
  }

  function extractJobIdFromUrl(url, portal) {
    const raw = String(url || "");
    if (!raw) return "";
    const p = String(portal || "").toLowerCase();
    let m;
    if ((m = raw.match(/[?&]gh_jid=([^&#]+)/i))) return decodeURIComponent(m[1]);
    if (p === "greenhouse") {
      m = raw.match(/\/jobs?\/(\d+)/i) || raw.match(/\/jobs\/([^/?#]+)/i);
      if (m) return m[1];
    }
    if (p === "lever" || p === "ashby") {
      m = raw.match(/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/i)
        || raw.match(/\/jobs\/([^/?#]+)/i);
      if (m) return m[1];
    }
    if (p === "workable") {
      m = raw.match(/\/j\/([A-Za-z0-9_-]+)/i) || raw.match(/\/([A-Za-z0-9_-]{4,})\/apply/i);
      if (m) return m[1];
    }
    if (p === "personio") {
      m = raw.match(/\/job\/(\d+)/i) || raw.match(/(?:jobId|job_id)=(\d+)/i);
      if (m) return m[1];
    }
    if (p === "smartrecruiters") {
      m = raw.match(/\/jobs\/([A-Za-z0-9-]+)/i)
        || raw.match(/\/postings\/([A-Za-z0-9-]+)/i)
        || raw.match(/\/(\d{6,})(?:[/?#]|$)/);
      if (m) return m[1];
    }
    if (p === "workday") {
      m = raw.match(/_([A-Za-z0-9]+?)(?:[/?#]|$)/)
        || raw.match(/(?:jobReqId|reqId)=([^&#]+)/i)
        || raw.match(/\/job\/[^/]+\/([^/?#]+)/i);
      if (m) return m[1];
    }
    m = raw.match(/[?&](?:jobId|job_id|jid|jk|posting_id)=([^&#]+)/i)
      || raw.match(/\/(?:jobs?|postings?)\/([0-9a-f-]{8,}|\d{4,})/i);
    return m ? m[1] : "";
  }

  function flattenJsonLd(value, out) {
    if (!value) return;
    if (Array.isArray(value)) {
      value.forEach((item) => flattenJsonLd(item, out));
      return;
    }
    if (typeof value !== "object") return;
    const types = Array.isArray(value["@type"]) ? value["@type"] : [value["@type"]];
    if (types.some((t) => String(t || "").toLowerCase() === "jobposting")) out.push(value);
    if (value["@graph"]) flattenJsonLd(value["@graph"], out);
  }

  function extractJsonLdJobPosting(scriptTexts) {
    const postings = [];
    for (const text of scriptTexts || []) {
      if (!text) continue;
      try {
        flattenJsonLd(JSON.parse(String(text).trim()), postings);
      } catch {
        // Malformed or non-JSON-LD block. Ignore it.
      }
    }
    const posting = postings[0];
    if (!posting) return {};
    let jobId = "";
    const ident = posting.identifier;
    if (typeof ident === "string") jobId = ident;
    else if (ident && typeof ident === "object") jobId = ident.value || ident.name || "";
    const org = posting.hiringOrganization;
    const company = typeof org === "string" ? org : (org && (org.name || org.legalName)) || "";
    let location = "";
    const loc = posting.jobLocation;
    if (loc) {
      const first = Array.isArray(loc) ? loc[0] : loc;
      const addr = (first && first.address) || first || {};
      location = [addr.addressLocality, addr.addressRegion, addr.addressCountry]
        .filter(Boolean)
        .map((v) => (typeof v === "object" ? v.name || "" : String(v)))
        .filter(Boolean)
        .join(", ");
    }
    return {
      title: cleanJobTitle(posting.title || ""),
      company: cleanText(company),
      location: cleanText(location),
      jobId: cleanText(jobId),
      url: String(posting.url || ""),
      description: String(posting.description || ""),
    };
  }

  function resolveJobIdentity(evidence = {}) {
    const url = String(evidence.url || "");
    const portal = String(evidence.portal || "generic").toLowerCase() || "generic";
    const jsonLd = evidence.jsonLd && typeof evidence.jsonLd === "object" ? evidence.jsonLd : {};
    const rawH1 = cleanJobTitle(evidence.h1 || "");
    const h1 = isGenericHeading(rawH1) ? "" : rawH1;
    const domCompany = cleanText(evidence.domCompany || "");
    const domPositionRaw = cleanJobTitle(evidence.domPosition || "");
    const domPosition = isGenericHeading(domPositionRaw) ? "" : domPositionRaw;
    const slugCompany = humanizeSlug(evidence.slug || "");
    const jsonTitle = cleanJobTitle(jsonLd.title || "");
    const jsonCompany = cleanText(jsonLd.company || "");

    let conflict = false;
    let position = "";
    let positionSource = "none";
    if (jsonTitle && h1 && !titlesAgree(jsonTitle, h1)) {
      position = h1;
      positionSource = "h1";
      conflict = true;
    } else if (jsonTitle) {
      position = jsonTitle;
      positionSource = "jsonld";
    } else if (h1) {
      position = h1;
      positionSource = "h1";
    } else if (domPosition) {
      position = domPosition;
      positionSource = "dom";
    }

    let company = "";
    let companySource = "none";
    if (jsonCompany && domCompany && !companiesAgree(jsonCompany, domCompany)) {
      company = jsonCompany;
      companySource = "jsonld";
      conflict = true;
    } else if (jsonCompany) {
      company = jsonCompany;
      companySource = "jsonld";
    } else if (domCompany) {
      company = domCompany;
      companySource = "dom";
    } else if (slugCompany) {
      company = slugCompany;
      companySource = "slug";
    }

    const jobId = extractJobIdFromUrl(url, portal) || cleanText(jsonLd.jobId || "");

    let confidence = 0.35;
    const isAggregator = typeof evidence.isAggregator === "function"
      ? Boolean(evidence.isAggregator(portal))
      : portal !== "generic";
    if (portal !== "generic" && !isAggregator) confidence += 0.10;
    if (jobId) confidence += 0.10;
    if (company) {
      if (companySource === "jsonld") confidence += 0.20;
      else if (companySource === "dom") confidence += 0.15;
      else if (companySource === "slug" && portal !== "generic" && !isAggregator) confidence += 0.10;
      else confidence += 0.05;
    }
    if (position) {
      if (positionSource === "jsonld") confidence += 0.20;
      else if (positionSource === "h1") confidence += 0.20;
      else confidence += 0.10;
    }
    if (company && position) confidence += 0.10;
    if (conflict) confidence -= 0.20;
    if (!company || !position) confidence -= 0.25;
    confidence = Math.max(0.05, Math.min(0.98, Number(confidence.toFixed(2))));

    return {
      portal,
      url,
      company,
      position,
      jobId,
      location: cleanText(jsonLd.location || ""),
      confidence,
      source: { company: companySource, position: positionSource, jsonLd: Boolean(jsonCompany || jsonTitle) },
      conflict,
      needsConfirm: Boolean(conflict || !company || !position || confidence < IDENTITY_CONFIRM_BELOW),
    };
  }

  // ── Field safety tiers ───────────────────────────────────────────────

  // Legal statements, consent checkboxes and signatures always belong to the user.
  // Match German consent stems without ASCII word boundaries so compounds and
  // umlaut endings (Datenschutzerklärung, bestätige, wahrheitsgemäß) are caught.
  const CONSENT_RE = new RegExp(
    [
      "\\b(?:acknowledge(?:ment)?|confirm(?:ation)?|privacy|terms|conditions?|consent|declaration|accurate|certify|signature|agree(?:ment)?|einverstanden|unterschrift|gelesen|akzeptier\\w*|best(?:ä|ae)tig\\w*|richtigkeit|einwilligung|zustimm\\w*|willig\\w*|newsletter)\\b",
      "wahrheitsgem(?:äß|aess)",
      "datenschutz",
      "datenverarbeitung",
      "talent[\\s-]*pool",
      "\\bopt[\\s-]*in\\b",
      "speicher(?:ung|n)?",
      "aufbewahr(?:ung|en)?",
      "\\bagb\\b",
      "\\bgesch(?:ä|ae)ftsbedingungen\\b",
      "\\bstimme\\b[\\s\\S]{0,80}\\bzu\\b",
    ].join("|"),
    "i"
  );

  // Sensitive categories that AI must not guess. Deterministic code handles EEO
  // decline/skip separately and never fills them from profile demographics.
  const SENSITIVE_RE = /\b(gender|geschlecht|race|ethnicity|ethnic|hispanic|latino|latina|veteran|military\s+service|disability|disabled|behinderung|schwerbehindert|religion|religious|sexual\s+orientation|date\s+of\s+birth|geburtsdatum|birth\s*date|birthday|\bdob\b|criminal|conviction|führungszeugnis|fuehrungszeugnis|polizeiliches|health|gesundheit|medical|schwangerschaft|pregnan)\b/i;

  function fieldText(field) {
    if (!field) return "";
    if (typeof field === "string") return field;
    return [
      field.combined, field.key, field.label, field.name, field.id, field.context,
      field.placeholder, field.automationId, field.semantic_intent, field.semanticIntent,
    ].filter(Boolean).join(" ");
  }

  function isConsentCheckbox(field) {
    return CONSENT_RE.test(fieldText(field));
  }

  function isRedTierField(field) {
    const text = fieldText(field);
    if (!text) return false;
    if (SENSITIVE_RE.test(text)) return true;
    const type = String((field && (field.type || field.tag)) || "").toLowerCase();
    if (CONSENT_RE.test(text) && (type === "checkbox" || type === "radio" || /consent|legal|declaration|acknowledg|signature|unterschrift/i.test(text))) {
      return true;
    }
    if (/\b(signature|unterschrift|sign\s+here)\b/i.test(text)) return true;
    return false;
  }

  function optionMatches(value, option) {
    const v = normalizeKey(value);
    const o = normalizeKey(option);
    if (!v || !o) return false;
    if (v === o) return true;
    const escaped = v.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp(`(^|\\s)${escaped}(\\s|$)`, "i").test(o);
  }

  const ALLOWED_AI_ACTIONS = new Set(["set_value", "select_option", "click", "attach_document", "skip"]);

  function validateAiResolution(field, resolution) {
    const rawConfidence = resolution ? resolution.confidence : undefined;
    const hasConfidence = rawConfidence !== undefined && rawConfidence !== null &&
      typeof rawConfidence !== "boolean" && String(rawConfidence).trim() !== "";
    const confidenceRaw = hasConfidence ? Number(rawConfidence) : NaN;
    const confidence = Number.isFinite(confidenceRaw) ? confidenceRaw : 0;
    const action = String((resolution && resolution.action) || "set_value").toLowerCase();
    const value = resolution && resolution.value !== undefined && resolution.value !== null ? String(resolution.value) : "";
    const base = { apply: false, status: "skip", confidence, value, reason: "", canonicalValue: value };

    if (!field || !resolution) return { ...base, reason: "missing_field" };
    if (isRedTierField(field)) return { ...base, status: "needs_user", reason: "protected_or_legal_field" };
    if (action === "skip" || !ALLOWED_AI_ACTIONS.has(action)) return { ...base, reason: action === "skip" ? "skipped_by_ai" : "unsupported_action" };
    if (!hasConfidence) return { ...base, reason: "missing_confidence" };
    if (!Number.isFinite(confidenceRaw) || confidenceRaw < 0 || confidenceRaw > 1) {
      return { ...base, reason: "invalid_confidence" };
    }
    if (confidence < AI_REVIEW_MIN) return { ...base, reason: "low_confidence" };

    const type = String(field.type || "").toLowerCase();
    const tag = String(field.tag || "").toLowerCase();
    const options = Array.isArray(field.options) ? field.options.filter((o) => String(o || "").trim()) : [];

    if (type === "file" || tag === "file") {
      if (action !== "attach_document") return { ...base, status: "review", reason: "file_action_mismatch" };
    } else if (action === "attach_document") {
      return { ...base, status: "review", reason: "not_a_file_field" };
    }

    if (confidence < AI_APPLY_MIN) {
      return {
        ...base,
        status: "review",
        reason: "needs_confirmation",
        suggestion: value || action,
      };
    }

    if (action === "set_value" || action === "select_option") {
      if (!value.trim()) return { ...base, status: "review", reason: "missing_value" };
    }

    if (type === "select" || tag === "select" || action === "select_option" || (options.length > 0 && (type === "radio" || type === "checkbox" || type === "combobox"))) {
      if (options.length === 0) {
        // No scraped option list: do not apply a value that cannot be checked.
        return { ...base, status: "review", reason: "options_unavailable", suggestion: value || action };
      }
      const idx = Number.isInteger(resolution.selected_option_index) ? resolution.selected_option_index : -1;
      // Prefer the explicit value. A stale or conflicting index must not pick another option.
      if (value) {
        const match = options.find((opt) => optionMatches(value, opt));
        if (!match) {
          return { ...base, status: "review", reason: "option_not_found", suggestion: value };
        }
        return { ...base, apply: true, status: "apply", canonicalValue: match, reason: "validated_option" };
      }
      if (idx >= 0 && idx < options.length) {
        return { ...base, apply: true, status: "apply", canonicalValue: options[idx], reason: "validated_option_index" };
      }
      return { ...base, status: "review", reason: "option_not_found", suggestion: action };
    }

    if (type === "radio") {
      if (options.length > 0 && value) {
        const match = options.find((opt) => optionMatches(value, opt));
        if (!match) return { ...base, status: "review", reason: "option_not_found", suggestion: value };
        return { ...base, apply: true, status: "apply", canonicalValue: match, reason: "validated_radio" };
      }
    }

    if (type === "email" && value && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)) {
      return { ...base, status: "review", reason: "invalid_email", suggestion: value };
    }
    if (type === "number" && value && !Number.isFinite(Number(value))) {
      return { ...base, status: "review", reason: "invalid_number", suggestion: value };
    }
    if (type === "url" && value && !/^https?:\/\//i.test(value)) {
      return { ...base, status: "review", reason: "invalid_url", suggestion: value };
    }

    return { ...base, apply: true, status: "apply", reason: "validated" };
  }

  // ── Document rules ───────────────────────────────────────────────────

  const DOC_MIME_BY_EXT = {
    pdf: "application/pdf",
    docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    doc: "application/msword",
  };

  function getFileExtension(filename) {
    const m = String(filename || "").split("?")[0].split("#")[0].match(/\.([a-z0-9]+)$/i);
    return m ? m[1].toLowerCase() : "";
  }

  function inferMimeType(filename) {
    return DOC_MIME_BY_EXT[getFileExtension(filename)] || "application/pdf";
  }

  function hasDocumentExtension(filename) {
    return Boolean(DOC_MIME_BY_EXT[getFileExtension(filename)]);
  }

  function inputAcceptsAnyDocument(fileInput) {
    const accept = String((fileInput && fileInput.getAttribute && fileInput.getAttribute("accept")) || "").toLowerCase().trim();
    if (!accept) return true;
    const parts = accept.split(",").map((p) => p.trim()).filter(Boolean);
    if (parts.length === 0) return true;
    return parts.some((p) =>
      p === "*/*" || p === "application/*" || p.includes("octet-stream") ||
      p.includes("pdf") || p.includes("doc") || p.includes("word") ||
      p === ".pdf" || p === ".doc" || p === ".docx"
    );
  }

  function isDocumentAccepted(fileInput, filename) {
    const accept = String((fileInput && fileInput.getAttribute && fileInput.getAttribute("accept")) || "").toLowerCase().trim();
    if (!accept) return true;
    const parts = accept.split(",").map((p) => p.trim()).filter(Boolean);
    if (parts.length === 0) return true;
    if (parts.some((p) => p === "*/*" || p === "application/*" || p === "application/octet-stream")) return true;
    const ext = getFileExtension(filename) || "pdf";
    if (!DOC_MIME_BY_EXT[ext]) return false;
    const mime = inferMimeType(filename);
    return parts.some((p) => {
      if (p === mime) return true;
      if (p.startsWith(".")) return p === `.${ext}`;
      if (p === "application/pdf") return ext === "pdf";
      if (p.includes("pdf")) return ext === "pdf";
      if (p.includes("wordprocessingml")) return ext === "docx";
      if (p === "application/msword") {
        return ext === "doc" || parts.includes(".docx") || parts.includes(DOC_MIME_BY_EXT.docx);
      }
      return false;
    });
  }

  function isLookupMatchConfident(appData) {
    if (!appData || !appData.found) return true;
    const mc = appData.match_confidence;
    if (mc === undefined || mc === null) return true;
    const n = Number(mc);
    return Number.isFinite(n) ? n >= DOC_MATCH_CONFIRM_BELOW : true;
  }


  // ── Upload verification, read-back, corrections ─────────────────────

  function parseUploadSizeLimit(text) {
    const t = String(text || "").replace(/,/g, ".");
    const m = t.match(/(?:max(?:imum)?|up to|bis zu|höchstens|maximal|limit|größe|size)[^0-9]{0,24}(\d+(?:\.\d+)?)\s*(kb|mb|gb|bytes?)\b/i)
      || t.match(/(\d+(?:\.\d+)?)\s*(kb|mb|gb)\b[^.]{0,24}(?:max|limit|maximum|höchstens|maximal)/i);
    if (!m) return 0;
    const n = Number(m[1]); const unit = m[2].toLowerCase();
    const mult = unit.startsWith("g") ? 1024**3 : unit.startsWith("m") ? 1024**2 : unit.startsWith("k") ? 1024 : 1;
    return Math.floor(n * mult);
  }

  function classifyDocumentSlot(text) {
    const t = normalizeKey(text);
    if (/(cover letter|anschreiben|motivationsschreiben)/.test(t)) return "cover";
    if (/(certificate|certification|zeugnis|zertifikat|urkunde|degree|abschluss|transcript|notenspiegel|reference|arbeitszeugnis)/.test(t)) return "certificates";
    if (/(resume|curriculum vitae|\bcv\b|lebenslauf)/.test(t)) return "cv";
    if (/(other|additional|weitere|sonstige|attachment|anlage|document|unterlage|upload)/.test(t)) return "other";
    return "unknown";
  }

  function documentSlotAllows(slot, docKind) {
    const s = String(slot || "unknown"); const d = String(docKind || "");
    if (!d) return false;
    if (s === "other" || s === "unknown") return true;
    if (s === "certificates") return ["certificates","degree","transcripts","references"].includes(d);
    return s === d;
  }

  const UPLOAD_ACTION_CONFIRM_RE = /(remove|delete|clear|replace|entfernen|l(?:ö|oe)schen|ersetzen|uploaded|hochgeladen)/i;

  function classifyUploadSignal(text, filenames, meta = {}) {
    const t = String(text || "").toLowerCase();
    const names = (filenames || []).map((n) => String(n || "").toLowerCase()).filter(Boolean);
    const hasName = names.length > 0 && names.every((n) => t.includes(n));
    const busy = Boolean(meta && meta.busy);
    const actionLabels = Array.isArray(meta && meta.actionLabels) ? meta.actionLabels : [];
    const hasConfirmAction = actionLabels.some((lbl) => UPLOAD_ACTION_CONFIRM_RE.test(String(lbl || "")));
    if (/(upload failed|failed to upload|error uploading|invalid file|file too large|datei zu groß|fehler beim hochladen|hochladen fehlgeschlagen|nicht unterstützt|unsupported file)/i.test(t)) return "error";
    if (busy || /(uploading|please wait|wird hochgeladen|hochladen läuft|processing file|verarbeitung läuft)/i.test(t) || /\b\d{1,3}\s*%/.test(t) && !/(100\s*%|complete|completed|erfolgreich)/i.test(t)) return "progress";
    if (hasName && /(uploaded|upload complete|successfully|erfolgreich|hochgeladen|remove|delete|replace|entfernen|löschen|ersetzen|change file|datei ändern)/i.test(t)) return "success";
    if (hasConfirmAction) return "success";
    if (hasName) return "named";
    return "pending";
  }

  function valuesMatch(expected, actual, type) {
    const exp = Array.isArray(expected) ? expected : [expected];
    const act = String(actual ?? "").trim();
    if (!act) return false;
    const ty = String(type || "").toLowerCase();
    return exp.some((raw) => {
      const e = String(raw ?? "").trim(); if (!e) return false;
      if (normalizeKey(e) === normalizeKey(act)) return true;
      if (ty === "tel" || ty === "phone") {
        const ed = e.replace(/\D/g, ""); const ad = act.replace(/\D/g, "");
        return ed.length >= 7 && (ad.endsWith(ed.slice(-9)) || ed.endsWith(ad.slice(-9)));
      }
      if (ty === "number") return Number(e.replace(",", ".")) === Number(act.replace(",", "."));
      if (ty === "date") {
        const norm = (v) => { const m=v.match(/(\d{4})[-./](\d{1,2})[-./](\d{1,2})/)||v.match(/(\d{1,2})[-./](\d{1,2})[-./](\d{4})/); if(!m) return v; return m[1].length===4?`${m[1]}-${m[2].padStart(2,"0")}-${m[3].padStart(2,"0")}`:`${m[3]}-${m[2].padStart(2,"0")}-${m[1].padStart(2,"0")}`; };
        return norm(e) === norm(act);
      }
      return normalizeKey(act).includes(normalizeKey(e)) || normalizeKey(e).includes(normalizeKey(act));
    });
  }

  function correctionKey(portal, label, type, userScope) {
    if (!userScope) return "";
    const raw = `${String(userScope)}|${String(portal||"generic").toLowerCase()}|${normalizeKey(label)}|${String(type||"text").toLowerCase()}`;
    let h = 0x811c9dc5;
    for (let i=0;i<raw.length;i++){ h ^= raw.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
    return `corr_${h.toString(16).padStart(8,"0")}`;
  }

  function isCorrectionStorable(field) {
    const type = String((field && field.type) || "").toLowerCase();
    if (["password","file","hidden","checkbox","radio"].includes(type)) return false;
    return !isRedTierField(field) && !isConsentCheckbox(field);
  }

  // Per-field language: German question gets German answer, English gets English.
  function detectFieldLanguage(text) {
    const t = String(text || "").toLowerCase();
    if (!t.trim()) return "";
    const de = (t.match(/\b(warum|möchtest|moechtest|wieso|weshalb|wie|was|welche|ihre|deine|sie|du|und|oder|nicht|mit|für|fuer|bei|uns|bewerbung|lebenslauf|anschreiben|geburtsdatum|anrede|geschlecht|staatsangehörigkeit|familienstand|führerschein|sprachkenntnisse|kündigungsfrist|gehaltsvorstellung|verfügbar|erfahren|kenntnisse|erfahrung|arbeitgeber|stelle|unternehmen)\b/g) || []).length + (/[äöüß]/.test(t) ? 2 : 0);
    const en = (t.match(/\b(why|how|what|which|your|you|and|or|not|with|for|at|us|application|resume|cover|letter|date|birth|salutation|gender|nationality|marital|driving|license|language|notice|salary|available|hear|about|experience|employer|role|company)\b/g) || []).length;
    if (de === en) return "";
    return de > en ? "de" : "en";
  }

  // ── Portal adapters ──────────────────────────────────────────────────

  const ADAPTER_DEFAULTS = {
    formSelectors: ["form"],
    positionSelectors: ["h1"],
    companySelectors: [],
    multiStep: false,
  };

  const PORTAL_ADAPTERS = {
    greenhouse: {
      label: "Greenhouse",
      formSelectors: ["form#application_form", "form[action*='/apply']", "[data-testid='application-form']", "form"],
      positionSelectors: ["h1.app-title", "[data-testid='job-title']", "h1"],
      companySelectors: ["[data-testid='company-name']", ".company-name"],
    },
    personio: {
      label: "Personio",
      formSelectors: ["form[data-testid='application-form']", "form.application-form", "form"],
      positionSelectors: ["h1", "[data-testid='job-title']"],
      companySelectors: ["[data-testid='company-name']", ".company-name"],
    },
    lever: {
      label: "Lever",
      formSelectors: ["form#application-form", "form[action*='/apply']", "form"],
      positionSelectors: [".posting-headline h2", "h1"],
      companySelectors: [".posting-headline .company"],
    },
    ashby: {
      label: "Ashby",
      formSelectors: ["form", "[class*='_applicationForm_']"],
      positionSelectors: ["h1", "[class*='_title_']"],
      companySelectors: ["[class*='_companyName_']"],
    },
    smartrecruiters: {
      label: "SmartRecruiters",
      formSelectors: ["form", "[data-testid='application-form']"],
      positionSelectors: ["h1", "[data-testid='job-title']"],
      companySelectors: ["[data-testid='company-name']", ".company-name"],
    },
    workable: {
      label: "Workable",
      formSelectors: ["form", "[data-ui='application-form']"],
      positionSelectors: ["h1", "[data-ui='job-title']"],
      companySelectors: ["[data-ui='company-name']", ".company"],
    },
    workday: {
      label: "Workday",
      multiStep: true,
      formSelectors: ["form[data-automation-id='applyFlowPage']", "[data-automation-id='applyFlowPage']", "form"],
      positionSelectors: ["[data-automation-id='jobPostingHeader'] h1", "[data-automation-id='jobPostingHeader']", "h1"],
      companySelectors: ["[data-automation-id='company-name']"],
    },
    bamboohr: { label: "BambooHR" },
    recruitee: { label: "Recruitee" },
    taleo: { label: "Taleo" },
    successfactors: { label: "SuccessFactors" },
    icims: { label: "iCIMS" },
    rexx: { label: "Rexx" },
    dvinci: { label: "d.vinci" },
    softgarden: { label: "Softgarden" },
    join: { label: "JOIN" },
    breezy: { label: "Breezy HR" },
    teamtailor: { label: "Teamtailor" },
    jobvite: { label: "Jobvite" },
    // Aggregators: review/assist only. The real application form is usually on an ATS page.
    linkedin: { label: "LinkedIn", aggregator: true },
    indeed: { label: "Indeed", aggregator: true },
    xing: { label: "Xing", aggregator: true },
    stepstone: { label: "StepStone", aggregator: true },
    ba: { label: "Arbeitsagentur", aggregator: true },
    bund: { label: "Bund.de", aggregator: true },
    arbeitnow: { label: "Arbeitnow", aggregator: true },
    freehire: { label: "Freehire", aggregator: true },
  };

  function getPortalAdapter(portal) {
    const id = String(portal || "").toLowerCase();
    const adapter = PORTAL_ADAPTERS[id];
    if (!adapter) return null;
    return { ...ADAPTER_DEFAULTS, ...adapter };
  }

  const api = {
    AI_APPLY_MIN,
    AI_REVIEW_MIN,
    IDENTITY_CONFIRM_BELOW,
    DOC_MATCH_CONFIRM_BELOW,
    DIAL_CODES,
    PORTAL_ADAPTERS,
    getDialCode,
    getCountryName,
    getCountryAliases,
    parsePhoneNumber,
    cleanText,
    cleanJobTitle,
    companiesAgree,
    titlesAgree,
    humanizeSlug,
    extractJobIdFromUrl,
    extractJsonLdJobPosting,
    resolveJobIdentity,
    isConsentCheckbox,
    isRedTierField,
    validateAiResolution,
    getFileExtension,
    inferMimeType,
    hasDocumentExtension,
    inputAcceptsAnyDocument,
    isDocumentAccepted,
    isLookupMatchConfident,
    parseUploadSizeLimit,
    classifyDocumentSlot,
    documentSlotAllows,
    classifyUploadSignal,
    valuesMatch,
    correctionKey,
    detectFieldLanguage,
    isCorrectionStorable,
    getPortalAdapter,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else {
    root.SarathiAutofillCore = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);

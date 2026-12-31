/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, beforeEach } from "vitest";
import { openWelcomeModal, closeWelcomeModal, shouldShowWelcome, welcomeKey } from "./welcomeModal";

describe("welcomeModal", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
    localStorage.clear();
  });

  it("renders welcome header, engine tour, and Pro tier comparison CTA", () => {
    openWelcomeModal({
      id: 12,
      email: "newcandidate@example.com",
      full_name: "Sarah Connor",
      role: "candidate",
      tier: "free",
    });

    const overlay = document.querySelector("#kjc-welcome-modal-overlay");
    expect(overlay).not.toBeNull();
    expect(overlay?.textContent).toContain("Welcome to Saarathi");
    expect(overlay?.textContent).toContain("Sarah Connor");
    expect(overlay?.textContent).toContain("FREE Tier Active");
    expect(overlay?.textContent).toContain("PRO Tier");

    closeWelcomeModal();
    expect(document.querySelector("#kjc-welcome-modal-overlay")).toBeNull();
  });

  it("does not upsell PRO to a PRO user", () => {
    openWelcomeModal({
      id: 1371,
      email: "admin@example.com",
      full_name: "Test Admin",
      role: "admin",
      tier: "pro",
    });

    const overlay = document.querySelector("#kjc-welcome-modal-overlay");
    expect(overlay?.textContent).toContain("PRO Tier Active");
    expect(overlay?.textContent).not.toContain("Unlock PRO Tier");
    expect(overlay?.querySelector("#kjc-welcome-btn-pro")).toBeNull();
  });

  it("closes with Escape, Skip and backdrop and remembers dismissal", () => {
    const user={id:99,email:"a@example.com",full_name:"A",role:"candidate",tier:"free"};
    expect(shouldShowWelcome(99)).toBe(true);
    openWelcomeModal(user);
    expect(document.querySelector('[role="dialog"]')?.getAttribute("aria-modal")).toBe("true");
    document.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
    expect(document.querySelector("#kjc-welcome-modal-overlay")).toBeNull();
    expect(localStorage.getItem(welcomeKey(99))).toBe("true");
    expect(shouldShowWelcome(99)).toBe(false);
    openWelcomeModal(user);
    (document.querySelector("#kjc-welcome-btn-skip") as HTMLButtonElement).click();
    expect(document.querySelector("#kjc-welcome-modal-overlay")).toBeNull();
    openWelcomeModal(user);
    (document.querySelector("#kjc-welcome-modal-overlay") as HTMLElement).click();
    expect(document.querySelector("#kjc-welcome-modal-overlay")).toBeNull();
  });
  it("migrates old dismissal so it does not reopen every login",()=>{
    localStorage.setItem("kjc_welcomed_7","true");
    expect(shouldShowWelcome(7)).toBe(false);
    expect(localStorage.getItem(welcomeKey(7))).toBe("true");
  });
});

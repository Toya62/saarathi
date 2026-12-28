// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi } from "vitest";
import { renderOnboardingChecklist } from "./onboardingChecklist";

describe("guided onboarding checklist", () => {
  beforeEach(() => localStorage.clear());

  it("renders one guided path with three steps and a labelled sample preview", () => {
    const el = renderOnboardingChecklist(
      { hasCv: true, hasJobs: false, hasMatchScore: false, hasApplication: false },
      { onUploadCv: () => {}, onImportJobs: () => {}, onOpenQueue: () => {}, onConnectGmail: () => {} }
    );
    expect(el).not.toBeNull();
    expect(el?.querySelectorAll(".kjc-onboarding-step").length).toBe(3);
    expect(el?.querySelectorAll(".kjc-onboarding-step.is-done").length).toBe(1);
    expect(el?.textContent).toContain("Upload your resume");
    expect(el?.textContent).toContain("Add your first role");
    expect(el?.textContent).toContain("Connect Gmail");
    expect(el?.textContent).toContain("Optional");
    expect(el?.querySelector(".kjc-sample-badge")?.textContent).toContain("Sample preview");
    expect(el?.querySelector(".kjc-sample-preview")?.getAttribute("aria-label")).toContain("fake data");
    expect(el?.querySelector(".kjc-dismiss-checklist")).toBeNull();
  });

  it("shows the next required step as active and wires each action", () => {
    const onUploadCv = vi.fn();
    const onImportJobs = vi.fn();
    const onConnectGmail = vi.fn();
    const el = renderOnboardingChecklist(
      { hasCv: false, hasJobs: false, hasMatchScore: false, hasApplication: false },
      { onUploadCv, onImportJobs, onOpenQueue: () => {}, onConnectGmail }
    );
    expect(el?.querySelector('[data-step="resume"]')?.classList.contains("is-active")).toBe(true);
    expect(el?.querySelector('[data-step="gmail"]')?.classList.contains("is-optional")).toBe(true);

    el?.querySelector<HTMLButtonElement>('[data-step-action="resume"]')?.click();
    el?.querySelector<HTMLButtonElement>('[data-step-action="role"]')?.click();
    el?.querySelector<HTMLButtonElement>('[data-step-action="gmail"]')?.click();
    expect(onUploadCv).toHaveBeenCalledTimes(1);
    expect(onImportJobs).toHaveBeenCalledTimes(1);
    expect(onConnectGmail).toHaveBeenCalledTimes(1);
  });

  it("advances to the role step once a resume exists and never hides the path", () => {
    localStorage.setItem("kjc_onboarding_dismissed", "true");
    const el = renderOnboardingChecklist(
      { hasCv: true, hasJobs: false, hasMatchScore: false, hasApplication: false },
      { onUploadCv: () => {}, onImportJobs: () => {}, onOpenQueue: () => {} }
    );
    expect(el).not.toBeNull();
    expect(el?.querySelector('[data-step="role"]')?.classList.contains("is-active")).toBe(true);
    expect(el?.textContent).toContain("1 of 2 required steps complete");
  });
});

import { renderIcon } from "../../ui/icons";

export interface ActivationState {
  hasCv: boolean;
  hasJobs: boolean;
  hasMatchScore: boolean;
  hasApplication: boolean;
}

export interface OnboardingHandlers {
  onUploadCv: () => void;
  onImportJobs: () => void;
  onOpenQueue: () => void;
  onConnectGmail?: () => void;
}

interface GuidedStep {
  id: string;
  title: string;
  desc: string;
  actionLabel: string;
  done: boolean;
  optional?: boolean;
  icon: "Upload" | "Briefcase" | "Mail" | "Search";
  onClick: () => void;
}

/**
 * One guided first-run path for an empty workspace:
 * 1) upload resume, 2) add a first role, 3) connect Gmail (optional).
 * No dismiss: the empty workspace always has a clear next step.
 */
export function renderOnboardingChecklist(
  state: ActivationState,
  handlers: OnboardingHandlers
): HTMLElement | null {
  const steps: GuidedStep[] = [
    {
      id: "resume",
      title: "Upload your resume",
      desc: "We extract your experience, skills and target titles from your CV.",
      actionLabel: state.hasCv ? "Resume added" : "Upload resume",
      done: state.hasCv,
      icon: "Upload",
      onClick: handlers.onUploadCv,
    },
    {
      id: "role",
      title: "Add your first role",
      desc: "Find a role in Opportunities or run job discovery on the Job Scraper.",
      actionLabel: state.hasJobs ? "Role added" : "Find your first role",
      done: state.hasJobs,
      icon: "Briefcase",
      onClick: handlers.onImportJobs,
    },
    {
      id: "gmail",
      title: "Connect Gmail",
      desc: "Optional. Bring interview invites and replies into one review queue.",
      actionLabel: "Open Gmail sync",
      done: false,
      optional: true,
      icon: "Mail",
      onClick: handlers.onConnectGmail ?? handlers.onOpenQueue,
    },
  ];

  const required = steps.filter((step) => !step.optional);
  const completedCount = required.filter((step) => step.done).length;
  const nextStep = required.find((step) => !step.done);
  const activeId = nextStep?.id || "gmail";

  const wrap = document.createElement("section");
  wrap.className = "kjc-onboarding-panel";
  wrap.setAttribute("aria-labelledby", "kjc-onboarding-title");

  wrap.innerHTML = `
    <div class="kjc-onboarding-main">
      <header class="kjc-onboarding-head">
        <span class="kjc-eyebrow">Getting started</span>
        <h2 id="kjc-onboarding-title">Start with three clear steps</h2>
        <p>Upload your resume, add your first role, then connect Gmail if you want replies in one queue. You can do these in any order.</p>
        <p class="kjc-onboarding-count">${completedCount} of ${required.length} required steps complete</p>
      </header>

      <ol class="kjc-onboarding-steps">
        ${steps
          .map((step, index) => {
            const isActive = step.id === activeId;
            const stateClass = step.done ? " is-done" : step.optional ? " is-optional" : isActive ? " is-active" : "";
            const marker = step.done
              ? renderIcon("Check", { size: 16 })
              : step.optional
                ? renderIcon("Mail", { size: 16 })
                : String(index + 1);
            return `
          <li class="kjc-onboarding-step${stateClass}" data-step="${step.id}">
            <span class="kjc-onboarding-marker" aria-hidden="true">${marker}</span>
            <div class="kjc-onboarding-step-body">
              <div class="kjc-onboarding-step-title-row">
                <h3>${step.title}</h3>
                ${step.optional ? `<span class="kjc-optional-tag">Optional</span>` : ""}
                ${step.done ? `<span class="kjc-done-tag">${renderIcon("Check", { size: 12 })} Done</span>` : ""}
              </div>
              <p>${step.desc}</p>
              ${
                step.done
                  ? ""
                  : `<button type="button" class="kjc-btn ${isActive ? "kjc-btn-primary" : ""} kjc-onboarding-action" data-step-action="${step.id}">
                      ${step.actionLabel}
                      <span aria-hidden="true" class="kjc-onboarding-action-icon">${renderIcon(step.icon, { size: 14 })}</span>
                    </button>`
              }
            </div>
          </li>`;
          })
          .join("")}
      </ol>
    </div>

    <aside class="kjc-sample-preview" aria-label="Sample pipeline preview with fake data">
      <div class="kjc-sample-preview-head">
        <span class="kjc-sample-preview-title">Sample pipeline</span>
        <span class="kjc-sample-badge">Sample preview · fake data</span>
      </div>
      <div class="kjc-sample-preview-rows" aria-hidden="true">
        <div class="kjc-sample-preview-row">
          <span>Discovered roles</span>
          <span class="kjc-sample-preview-count">24</span>
          <span class="kjc-sample-preview-track"><span style="width:100%"></span></span>
        </div>
        <div class="kjc-sample-preview-row">
          <span>AI matches</span>
          <span class="kjc-sample-preview-count">6</span>
          <span class="kjc-sample-preview-track"><span style="width:25%"></span></span>
        </div>
        <div class="kjc-sample-preview-row">
          <span>Applied</span>
          <span class="kjc-sample-preview-count">2</span>
          <span class="kjc-sample-preview-track"><span style="width:8%"></span></span>
        </div>
        <div class="kjc-sample-preview-row">
          <span>Interview</span>
          <span class="kjc-sample-preview-count">1</span>
          <span class="kjc-sample-preview-track"><span style="width:4%"></span></span>
        </div>
      </div>
      <p class="kjc-sample-preview-note">Fake counts show how a role moves from discovery to interview. Your real pipeline appears here after your first application.</p>
    </aside>
  `;

  wrap.querySelectorAll<HTMLButtonElement>("[data-step-action]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const step = steps.find((item) => item.id === btn.dataset.stepAction);
      step?.onClick();
    });
  });

  return wrap;
}

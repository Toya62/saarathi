export function renderWidgetSkeleton(rows = 3, heightPx = 18): string {
  const bars = Array.from({ length: rows }, (_, idx) => {
    const width = idx === rows - 1 ? "68%" : "100%";
    return `<div class="kjc-skel-bar" style="width:${width};height:${heightPx}px"></div>`;
  }).join("");
  return `<div class="kjc-skeleton-wrap" aria-hidden="true" aria-busy="true">${bars}</div>`;
}

export function renderKpiSkeletonStrip(count = 4): string {
  const cards = Array.from({ length: count }, () =>
    `<div class="kjc-stat-card kjc-skeleton-wrap" aria-hidden="true" aria-busy="true">
      <div class="kjc-skel-bar" style="width:55%;height:12px"></div>
      <div class="kjc-skel-bar" style="width:45%;height:28px;margin-top:8px"></div>
      <div class="kjc-skel-bar" style="width:75%;height:16px;margin-top:8px"></div>
    </div>`
  ).join("");
  return `<div class="kjc-kpi-grid">${cards}</div>`;
}

function renderSkeletonHeader(): string {
  return `<div class="kjc-skel-header" aria-hidden="true">
    <div class="kjc-skel-bar" style="width:96px;height:10px"></div>
    <div class="kjc-skel-bar" style="width:min(280px,58vw);height:34px;margin-top:12px"></div>
    <div class="kjc-skel-bar" style="width:min(420px,76vw);height:14px;margin-top:10px"></div>
  </div>`;
}

function renderSkeletonRows(rows = 6): string {
  const items = Array.from({ length: rows }, () =>
    `<div class="kjc-skel-row" aria-hidden="true">
      <div class="kjc-skel-bar" style="width:24px;height:24px;border-radius:6px"></div>
      <div class="kjc-skel-bar" style="flex:1;height:14px"></div>
      <div class="kjc-skel-bar" style="width:88px;height:14px;display:none"></div>
      <div class="kjc-skel-bar" style="width:56px;height:22px;border-radius:999px"></div>
    </div>`
  ).join("");
  return `<div class="kjc-skel-table" aria-hidden="true">${items}</div>`;
}

/** Full-section loading shell painted instantly on navigation (bug #10).
 *  The shape follows the target workspace so a view change never shows a
 *  blank main panel and the swap from skeleton to content is calm. */
export function renderViewSkeleton(view?: string): string {
  const key = (view || "").toLowerCase();
  if (key === "overview") {
    return `<div class="kjc-dash-shell kjc-skel-shell" aria-busy="true">
      ${renderSkeletonHeader()}
      ${renderKpiSkeletonStrip(4)}
      <div class="kjc-skel-cards">
        <div class="kjc-skel-card">${renderWidgetSkeleton(4, 22)}</div>
        <div class="kjc-skel-card">${renderWidgetSkeleton(4, 22)}</div>
      </div>
    </div>`;
  }
  if (key === "opportunities" || key === "applications") {
    return `<div class="kjc-view-shell kjc-skel-shell" aria-busy="true">
      ${renderSkeletonHeader()}
      <div class="kjc-skel-toolbar">
        <div class="kjc-skel-bar" style="flex:1;min-width:140px;height:38px"></div>
        <div class="kjc-skel-bar" style="width:120px;height:38px"></div>
        <div class="kjc-skel-bar" style="width:120px;height:38px"></div>
      </div>
      ${renderSkeletonRows(7)}
    </div>`;
  }
  if (key === "scraper") {
    return `<div class="kjs-shell kjc-skel-shell" aria-busy="true">
      ${renderSkeletonHeader()}
      <div class="kjc-skel-card" style="min-height:230px">${renderWidgetSkeleton(5, 20)}</div>
      <div class="kjc-skel-card" style="min-height:180px;margin-top:16px">${renderWidgetSkeleton(4, 20)}</div>
    </div>`;
  }
  if (key === "profile") {
    return `<div class="kjc-profile-shell kjc-skel-shell" aria-busy="true">
      ${renderSkeletonHeader()}
      <div class="kjc-skel-cards">
        <div class="kjc-skel-card">${renderWidgetSkeleton(5, 20)}</div>
        <div class="kjc-skel-card">${renderWidgetSkeleton(5, 20)}</div>
      </div>
    </div>`;
  }
  return `<div class="kjc-skel-shell" aria-busy="true">
    ${renderSkeletonHeader()}
    ${renderKpiSkeletonStrip(4)}
    <div class="kjc-skel-table" style="margin-top: 16px;">${renderWidgetSkeleton(6, 38)}</div>
  </div>`;
}

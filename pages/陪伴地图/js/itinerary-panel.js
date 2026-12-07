/**
 * 陪伴地图 v2.6 · 伙伴今日自主行程面板控制器 (ItineraryPanelController)
 * ----------------------------------------------------------------------------
 * - 挂载于左侧边栏「🚆 前往下一站」卡片下方 (`#sidebar-itinerary-panel`)。
 * - 展示由自主日常规划、陪伴日程联动或对话工具生成的待执行/进行中/已抵达行程站，
 *   支持一键「✨ 规划今日行程」、「清空」与单站取消。
 */

import { apiClient } from "./api-client.js";
import { resolveTransitModeMeta } from "./mc-icons.js";
import { store } from "./state-store.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export const ITINERARY_MODE_ICONS = Object.freeze({
  walk: "🚶",
  bike: "🚲",
  transit: "🚇",
  drive: "🚗",
  train: "🚆",
  flight: "✈️",
  stay: "📍",
});

export const ITINERARY_STATUS_META = Object.freeze({
  planned: { label: "待出发", cls: "" },
  departed: { label: "通勤中", cls: "mc-badge-accent" },
  arrived: { label: "已抵达", cls: "mc-badge-ok" },
  completed: { label: "已完成", cls: "" },
  skipped: { label: "已跳过", cls: "" },
});

export const ITINERARY_SOURCE_META = Object.freeze({
  autonomous_daily: "自主行程",
  companion_schedule: "日程联动",
  llm_tool: "对话规划",
  user_queue: "手动预约",
});

export function formatItineraryTime(isoStr) {
  const raw = String(isoStr || "").trim();
  if (!raw) return "--:--";
  const dt = new Date(raw);
  if (!Number.isNaN(dt.getTime())) {
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    return `${hh}:${mm}`;
  }
  const m = raw.match(/(\d{2}:\d{2})/);
  return m ? m[1] : "--:--";
}

export class ItineraryPanelController {
  constructor(app) {
    this.app = app;
    this.legs = [];
    this.enabled = true;
    this.loading = false;
    this._busy = false;
  }

  applyPayload(payload) {
    if (!payload || typeof payload !== "object") return;
    if (Array.isArray(payload.legs)) {
      this.legs = payload.legs.filter((l) => l && l.status !== "cancelled");
    }
    if (typeof payload.autonomous_itinerary_enabled === "boolean") {
      this.enabled = payload.autonomous_itinerary_enabled;
    }
    this.render();
  }

  async refresh({ silent = true } = {}) {
    if (store.state.scope === "group") {
      this.legs = [];
      this.render();
      return [];
    }
    if (this.loading) return this.legs;
    this.loading = true;
    try {
      const res = await apiClient.getItinerary({
        role_id: store.state.world?.role_id || "",
        world_id: store.state.world?.world_id || "",
      });
      this.applyPayload(res);
      return this.legs;
    } catch (err) {
      if (!silent) {
        this.app?.ui?.toast?.(err?.message || "读取自主行程失败", "warn");
      }
      return this.legs;
    } finally {
      this.loading = false;
    }
  }

  async planToday() {
    if (this._busy) return;
    this._busy = true;
    this.render();
    try {
      const res = await apiClient.planItinerary({
        role_id: store.state.world?.role_id || "",
        world_id: store.state.world?.world_id || "",
      });
      this.applyPayload(res);
      const activeCount = this.legs.filter((l) => l.status === "planned" || l.status === "departed").length;
      this.app?.ui?.toast?.(
        activeCount ? `已规划今日 ${activeCount} 站自主行程，到点自动出发` : "当前时段暂无需外出行程（如深夜休息或地标不足）"
      );
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "规划今日行程失败", "risk");
    } finally {
      this._busy = false;
      this.render();
    }
  }

  async cancelLeg(legId = null) {
    if (this._busy) return;
    this._busy = true;
    this.render();
    try {
      const res = await apiClient.cancelItinerary({
        role_id: store.state.world?.role_id || "",
        world_id: store.state.world?.world_id || "",
        ...(legId ? { leg_id: legId } : {}),
      });
      this.applyPayload(res);
      this.app?.ui?.toast?.(legId ? "已取消该站行程" : "已清空待出发行程");
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "取消行程失败", "risk");
    } finally {
      this._busy = false;
      this.render();
    }
  }

  render() {
    if (typeof document === "undefined") return;
    const host = document.getElementById("sidebar-itinerary-panel");
    if (!host) return;
    if (store.state.scope === "group") {
      host.hidden = true;
      host.innerHTML = "";
      return;
    }
    host.hidden = false;

    const activeLegs = this.legs.filter((l) => l && l.status !== "cancelled");
    const ongoingOrUpcoming = activeLegs.filter((l) => l.status === "departed" || l.status === "arrived" || l.status === "planned");
    const doneLegs = activeLegs.filter((l) => l.status === "completed" || l.status === "skipped");
    const visibleLegs = ongoingOrUpcoming.length
      ? [...doneLegs.slice(-1), ...ongoingOrUpcoming].slice(0, 6)
      : activeLegs.slice(-6);
    const hasPlanned = visibleLegs.some((l) => l.status === "planned" || l.status === "departed");
    const hasSyncedSchedule = activeLegs.some((l) => l.source === "companion_schedule");
    const panelTitle = hasSyncedSchedule ? "🗓️ 今日行程安排" : "🗓️ 今日自主行程";

    host.innerHTML = `
      <div class="mc-itin-head">
        <span class="mc-itin-title">${panelTitle}</span>
        <div class="mc-itin-actions">
          <button type="button" class="mc-btn mc-btn-xs" id="btn-itin-plan" ${this._busy ? "disabled" : ""} title="根据时间、天气与心境规划今日 2~4 站行程">✨ 规划</button>
          ${
            hasPlanned
              ? `<button type="button" class="mc-btn mc-btn-xs mc-btn-ghost" id="btn-itin-clear" ${this._busy ? "disabled" : ""}>清空</button>`
              : ""
          }
        </div>
      </div>
      ${
        visibleLegs.length
          ? `<div class="mc-itin-list">
              ${visibleLegs
                .map((leg) => {
                  const baseSt = ITINERARY_STATUS_META[leg.status] || ITINERARY_STATUS_META.planned;
                  const st =
                    leg.status === "arrived" && leg.source === "companion_schedule"
                      ? { label: "进行中", cls: "mc-badge-ok" }
                      : baseSt;
                  const src = ITINERARY_SOURCE_META[leg.source] || "自主行程";
                  const ico = resolveTransitModeMeta(leg.transit_mode).icon;
                  const timeStr = formatItineraryTime(leg.planned_depart_at);
                  const roomPart = leg.room_name ? ` · ${leg.room_name}` : "";
                  const canCancel = leg.status === "planned";
                  return `
                    <div class="mc-itin-leg is-${esc(leg.status || "planned")}">
                      <div class="mc-itin-leg-top">
                        <span class="mc-itin-time">${esc(timeStr)}</span>
                        <span class="mc-itin-place">${ico} ${esc(leg.place_name || leg.place_id)}${esc(roomPart)}</span>
                        <span class="mc-badge ${st.cls}">${esc(st.label)}</span>
                        ${
                          canCancel
                            ? `<button type="button" class="mc-itin-del" data-cancel-leg="${esc(leg.id)}" title="取消此站" aria-label="取消此站">✕</button>`
                            : ""
                        }
                      </div>
                      <div class="mc-itin-leg-sub">
                        <span class="mc-itin-leg-title" title="${esc(leg.title || "日常行程")}">${esc(leg.title || "日常行程")}</span>
                        <span class="mc-itin-meta">${esc(src)} · 约停留 ${Number(leg.dwell_minutes || 45)} 分</span>
                      </div>
                    </div>
                  `;
                })
                .join("")}
            </div>`
          : `<div class="mc-itin-empty">暂未排定后续行程，点「✨ 规划」即可按天气与心境自动安排今日去处。</div>`
      }
    `;

    host.querySelector("#btn-itin-plan")?.addEventListener("click", () => this.planToday());
    host.querySelector("#btn-itin-clear")?.addEventListener("click", () => this.cancelLeg(null));
    host.querySelectorAll("[data-cancel-leg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const lid = btn.getAttribute("data-cancel-leg");
        if (lid) this.cancelLeg(lid);
      });
    });
  }
}

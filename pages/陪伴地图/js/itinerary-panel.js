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
import { describe, reviewDialog } from "./review-dialog.js";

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

export function formatItineraryTime(isoStr, timeZone = "") {
  const raw = String(isoStr || "").trim();
  if (!raw) return "--:--";
  const dt = new Date(raw);
  if (!Number.isNaN(dt.getTime())) {
    if (timeZone) {
      try {
        return new Intl.DateTimeFormat("zh-CN", { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(dt);
      } catch { return "--:--"; }
    }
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
    this.target = store.target;
    this.view = null;
    this._read = 0;
    this._pending = null;
    this._busy = false;
    this._unsubscribe = store.subscribe(() => {
      if (store.target === this.target) return;
      this.target = store.target;
      this.view = this._pending = null;
      this._busy = this.failed = false;
      this._read++;
      this.legs = [];
      this.render();
      void this.refresh();
    });
  }

  _applies(payload, target) {
    return target === store.target && target.scope === "private" && payload?.world_id === target.world_id &&
      payload.role_id === target.role_id && Array.isArray(payload.legs) && !!payload.plan_revision;
  }

  _show(data, target) {
    if (!this._applies(data, target)) return false;
    this.legs = data.legs.filter(leg => leg && leg.status !== "cancelled");
    this.view = { target, legs: this.legs, revision: data.plan_revision,
      count: data.cancelable_count, timezone: data.timezone, date: data.local_date,
      tomorrow: data.tomorrow || [], enabled: data.autonomous_itinerary_enabled !== false };
    this.failed = false;
    this.render();
    this.app.textCompanionPanel?.syncState?.(store.state);
    return true;
  }

  // A push may be a partial update or an old replay. Re-read the selected
  // plan once rather than using the revision from a delayed notification.
  applyPayload(payload) {
    if (payload?.role_id && payload.role_id !== this.target.role_id ||
        payload?.world_id && payload.world_id !== this.target.world_id) return;
    if (payload?.plan_revision && payload.plan_revision === this.view?.revision) return;
    return this.refresh({ force: true });
  }

  async refresh({ silent = true, force = false } = {}) {
    const target = store.target;
    if (target.scope !== "private" || !target.world_id || !target.role_id) return [];
    if (this._pending && !force) {
      try { await this._pending; } catch { /* the original read reports the error */ }
      return this.legs;
    }
    const read = ++this._read;
    const pending = this._pending = apiClient.getItinerary(target);
    try {
      const response = await pending;
      if (read !== this._read || target !== store.target) return [];
      if (!this._show(response, target)) throw new Error("无法确认行程版本，请刷新。");
      return this.legs;
    } catch (error) {
      if (read === this._read && target === store.target) {
        this.failed = true;
        this.render();
        if (!silent) this.app.ui.toast(error.message || "读取行程失败", "warn");
      }
      return [];
    } finally {
      if (this._pending === pending) this._pending = null;
    }
  }

  async _submit(view, task) {
    if (!view || view !== this.view || view.target !== store.target || this._busy || this.failed) return false;
    this._busy = true;
    this._read++;
    this._pending = null;
    this.render();
    try {
      const message = await task({ ...view.target, plan_revision: view.revision });
      if (store.target !== view.target) return false;
      if (message) this.app.ui.toast(message);
      await this.refresh({ force: true });
      return true;
    } catch (error) {
      if (store.target === view.target) {
        this.app.ui.toast(error.message || "行程更新失败，请重新确认。", "risk");
        await this.refresh({ force: true });
      }
      return false;
    } finally {
      if (store.target === view.target) {
        this._busy = false;
        this.render();
      }
    }
  }

  planToday(view = this.view) {
    if (store.state.itinerary_version !== 1 || !view?.enabled) return;
    return this._submit(view, async params => {
      const result = await apiClient.planItinerary({ ...params, action: "plan_today" });
      if (result?.ok === false || !this._applies(result, view.target)) throw new Error(result?.message || "未能确认规划结果。");
      if (!result.planned) {
        const reasons = {
          disabled: "尚未启用自主行程。",
          sleeping: "伙伴正在休息，未添加新行程。",
          companion_agenda_authoritative: "今日行程已由小屋日程安排。",
          already_planned: "今天已有安排，原行程已保留。",
        };
        return result.message || reasons[result.reason] || "本次没有新增安排。";
      }
      return "已新增 " + result.added + " 站，保留 " + result.preserved + " 站，取消 " + result.cancelled + " 站。";
    });
  }

  startLeg(id, view) {
    if (store.state.itinerary_version !== 1 || !id || !view?.legs.some(leg => leg.id === id && leg.status === "planned")) return;
    return this._submit(view, async params => {
      const result = await apiClient.startTravel({ ...params, leg_id: id, action: "start_leg" });
      if (view.target !== store.target) return;
      if (result?.leg_id !== id || !result.presence || !result.scene_snapshot) throw new Error("行程已变化，请重新查看。");
      store.applyLivePatch(result, "itinerary_start");
      return "已按所选日程出发。";
    });
  }

  cancelLeg(id, view) {
    if (view !== this.view || !view || this.failed || this._busy || view.target !== store.target) return;
    const single = view.legs.find(leg => leg.id === id);
    if (id && !["planned", "departed"].includes(single?.status)) return;
    if (!id && !(view.count > 0)) return;
    const execute = () => this._submit(view, async params => {
      const result = await apiClient.cancelItinerary({ ...params, action: id ? "single" : "all", ...(id ? { leg_id: id } : {}) });
      if (!this._applies(result, view.target) || result?.cancelled !== (id ? 1 : view.count)) {
        throw new Error(result?.message || "行程已有变化，请确认最新列表。");
      }
      if (store.target === view.target) await this.app.refreshState?.({ silent: true });
      return "已取消 " + result.cancelled + " 站行程。";
    });
    if (id && single.status !== "departed") return execute();
    const review = reviewDialog(id ? "取消在途行程" : "清空行程", view.target);
    const world = store.state.world;
    describe(review.fields, (world.role_name || world.role_id) + " · " + world.name, "strong");
    describe(review.fields, id ? "将停止前往「" + single.place_name + "」的行程。" :
      "将取消全部 " + view.count + " 站，包括在途和未展开的待出发安排。已完成的记录会保留。");
    review.next("确认取消", async () => {
      if (view !== this.view) throw new Error("列表已更新，请退出后重新确认。");
      await execute();
      review.dialog.close();
    }, "正在核对行程…", true);
  }

  render() {
    if (typeof document === "undefined") return;
    const host = document.getElementById("sidebar-itinerary-panel");
    if (!host) return;
    if (store.state.scope === "group") {
      host.hidden = true;
      host.innerHTML = "";
      this.app?.ui?.syncActiveSchedule?.(store.state, []);
      return;
    }

    const view = this.view;
    const snap = store.state.scene_snapshot || {};
    const presence = store.state.presence || {};
    const isActuallyCommuting =
      String(presence.state || snap.status || "").toLowerCase() === "commuting" && Boolean(presence.transit || snap.transit);
    const activeTransitLegId = String((presence.transit || snap.transit || {}).itinerary_leg_id || "").trim();
    const isStaleDeparted = (leg) =>
      leg.status === "departed" && (!isActuallyCommuting || (Boolean(activeTransitLegId) && activeTransitLegId !== leg.id));

    const activeLegs = this.legs.filter(leg => leg && leg.status !== "cancelled");
    const hasSyncedSchedule = activeLegs.some((l) => l.source === "companion_schedule");
    const sanitizedLegs = activeLegs
      .filter((leg) => !(leg.source === "autonomous_daily" && isStaleDeparted(leg)))
      .map((leg) => (isStaleDeparted(leg) ? { ...leg, status: "completed", _staleDemoted: true } : leg));
    const ongoing = sanitizedLegs.filter(leg => ["planned", "departed", "arrived"].includes(leg.status));
    const done = sanitizedLegs.filter(leg => !["planned", "departed", "arrived"].includes(leg.status));
    const visibleLegs = [...ongoing, ...done];
    const hasPlanned = view?.count > 0;
    const disabled = this.failed || this._busy || !view;
    const panelTitle = hasSyncedSchedule ? "🗓️ 今日行程安排" : "🗓️ 今日自主行程";
    const countBadge = document.getElementById("sidebar-itin-count");
    if (countBadge) {
      countBadge.textContent = String(visibleLegs.length);
      countBadge.hidden = visibleLegs.length === 0;
    }
    this.app?.ui?.syncActiveSchedule?.(store.state, activeLegs);

    host.innerHTML = `
      <div class="mc-itin-head">
        <span class="mc-itin-title">${panelTitle}</span>
        <div class="mc-itin-actions">
          <button type="button" class="mc-btn mc-btn-xs" id="btn-itin-plan" ${disabled || !view.enabled || store.state.itinerary_version !== 1 ? "disabled" : ""} title="根据时间、天气与心境规划今日 2~4 站行程">✨ 规划</button>
          ${
            hasPlanned
              ? `<button type="button" class="mc-btn mc-btn-xs mc-btn-ghost" id="btn-itin-clear" ${disabled ? "disabled" : ""}>清空 ${view.count} 站</button>`
              : ""
          }
        </div>
      </div>
      ${this.failed ? '<button type="button" class="mc-btn" id="btn-itin-retry">读取失败，重新加载</button>' : ""}
      ${view?.date ? '<p class="mc-hint">' + esc(view.date) + ' · ' + esc(view.timezone || "当地时间") + '</p>' : ""}
      ${
        visibleLegs.length
          ? `<div class="mc-itin-list">
              ${visibleLegs
                .map((leg) => {
                  const baseSt = ITINERARY_STATUS_META[leg.status] || ITINERARY_STATUS_META.planned;
                  const st =
                    leg._staleDemoted
                      ? { label: "已结束", cls: "" }
                      : leg.status === "arrived" && leg.source === "companion_schedule"
                      ? { label: "进行中", cls: "mc-badge-ok" }
                      : baseSt;
                  const src = ITINERARY_SOURCE_META[leg.source] || "自主行程";
                  const ico = resolveTransitModeMeta(leg.transit_mode).icon;
                  const timeStr = formatItineraryTime(leg.departure_local || leg.planned_depart_at, view?.timezone);
                  const roomPart = leg.room_name ? ` · ${leg.room_name}` : "";
                  const canCancel = leg.id && !leg._staleDemoted && ["planned", "departed"].includes(leg.status);
                  return `
                    <div class="mc-itin-leg is-${esc(leg.status || "planned")}">
                      <div class="mc-itin-leg-top">
                        <span class="mc-itin-time">${esc(timeStr)}</span>
                        <span class="mc-itin-place">${ico} ${esc(leg.place_name || leg.place_id)}${esc(roomPart)}</span>
                        <span class="mc-badge ${st.cls}">${esc(st.label)}</span>
                        ${
                          canCancel
                            ? `<button type="button" class="mc-itin-del" data-cancel-leg="${esc(leg.id)}" ${disabled ? "disabled" : ""} title="取消此站" aria-label="取消${esc(leg.place_name || leg.place_id)}">✕</button>`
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
            </div>${
              view?.truncated || view?.calendar_complete === false || Number(view?.total_count || 0) > visibleLegs.length || visibleLegs.length >= 48
                ? `<p class="mc-itin-trunc-note">今日日程较密集，已优先展示进行中与即将出发的行程（最多显示 48 条）。</p>`
                : ""
            }`
          : `<div class="mc-itin-empty">暂未排定后续行程，点「✨ 规划」即可按天气与心境自动安排今日去处。</div>`
      }
    `;

    host.querySelector("#btn-itin-retry")?.addEventListener("click", () => this.refresh({ silent: false }));
    host.querySelector("#btn-itin-plan")?.addEventListener("click", () => this.planToday(view));
    host.querySelector("#btn-itin-clear")?.addEventListener("click", () => this.cancelLeg(null, view));
    host.querySelectorAll("[data-cancel-leg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const lid = btn.getAttribute("data-cancel-leg");
        if (lid) this.cancelLeg(lid, view);
      });
    });
  }
}

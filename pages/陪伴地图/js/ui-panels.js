/**
 * 陪伴地图 · 桌面侧栏、360px 移动端底部抽屉、世界工坊与全套模态窗管理 (v2 Flagship)
 */

import { roleMonogram } from "./avatar-state.js";
import { closeQuickChat, toggleQuickChat } from "./quick-chat-slot.js";
import { mergeMemories } from "./memory-records.js";
import { resolveUserFocusLatLng, safeStorageRemove, store } from "./state-store.js";
import { displayTheme, resolveCanonicalTheme } from "./ecosystem-bridge.js";
import { mcIcon, resolveTransitModeMeta } from "./mc-icons.js";
import { apiClient, resolveSafeAvatarSrc } from "./api-client.js";
import { estimateGeodesicDestinationLite, formatJourneyProgress, formatRouteDurationZh, isPlaceUndiscovered, journeySignature, renderJourneyStatusAndQueue, stopSelection } from "./journey-planner.js";
import { syncBrandIconDom, TopbarController } from "./topbar-controller.js";

function esc(str) { return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }
function quickPhotoSrc(pin) {
  if (!pin || typeof pin !== "object") return "";
  if (typeof window !== "undefined" && window.MapCompanionPhotoHydrator?.resolvePhotoSrc) return window.MapCompanionPhotoHydrator.resolvePhotoSrc(pin, apiClient);
  if (typeof pin.data_url === "string" && pin.data_url.startsWith("data:image/")) return pin.data_url;
  const raw = String(pin.thumb_ref || "").trim();
  if (!raw || raw.startsWith("companion_media:") || apiClient.isDashboardHost) return "";
  return raw.startsWith("./") || raw.startsWith("/") || raw.startsWith("http") ? apiClient.resolveAssetUrl(raw) : "";
}

const REALISM_COPY = {
  1: "1 · 意境轻享档（默认推荐）：保留实时通勤动画与临场感，绝不硬锁聊天。",
  2: "2 · 标准生活档：遵循真实电车/航班时长，遇恶劣天气自动提示转室内。",
  3: "3 · 硬核拟真档：完整航班起降窗口、跨时区精力波动与三日行程表。",
};

const MODE_LABELS = { walk: "步行", tram: "电车", subway: "地铁", rail: "铁路", flight: "航班", car: "乘车", ferry: "渡轮" };

const AVATAR_SOURCE_DETAIL_ZH = {
  role_profile: "陪伴小屋「自我 → 角色档案」头像",
  companion_brand_icon: "陪伴小屋插件图标",
  together_bot: "陪伴联动账号头像",
  reference_asset: "角色参考立绘",
};

export class UiPanels {
  constructor(callbacks = {}) {
    this.callbacks = callbacks;
    this.state = null;
    this._sheetSnap = "peek";
    this._topbar = new TopbarController();
    this._initMobileSheetGesture();
    this._bindStaticModals();
  }

  // ==================== Toast 轻提示（全局去重 + 最多显示 2 条） ====================

  toast(message, tone = "info", durationMs = 3400) {
    const stack = document.getElementById("toast-stack");
    const text = String(message || "").trim();
    if (!stack || !text) return;
    if (!this._toastRecords) this._toastRecords = new Map();

    // 相同文案去重：如果当前已有完全相同的提示，刷新计时器并轻微高亮而非堆叠两条
    const existing = this._toastRecords.get(text);
    if (existing && existing.el && existing.el.isConnected) {
      clearTimeout(existing.timer);
      existing.el.className = `mc-toast${tone === "warn" ? " is-warn" : tone === "risk" ? " is-risk" : ""} is-refreshed`;
      setTimeout(() => existing.el?.classList?.remove("is-refreshed"), 260);
      existing.timer = setTimeout(() => this._dismissToast(text, existing.el), durationMs);
      return;
    }

    // 限制同时最多展示 2 条，避免遮挡视口
    while (stack.children.length >= 2) {
      const oldest = stack.firstElementChild;
      if (!oldest) break;
      const oldKey = oldest.dataset.toastKey;
      if (oldKey && this._toastRecords.has(oldKey)) {
        clearTimeout(this._toastRecords.get(oldKey).timer);
        this._toastRecords.delete(oldKey);
      }
      oldest.remove();
    }

    const item = document.createElement("div");
    item.className = `mc-toast${tone === "warn" ? " is-warn" : tone === "risk" ? " is-risk" : ""}`;
    item.dataset.toastKey = text;
    item.textContent = text;
    stack.appendChild(item);

    const timer = setTimeout(() => this._dismissToast(text, item), durationMs);
    this._toastRecords.set(text, { el: item, timer });
  }

  dismissToast(message) {
    const key = String(message || "").trim();
    const rec = key ? this._toastRecords?.get(key) : null;
    if (rec) { clearTimeout(rec.timer); this._dismissToast(key, rec.el); }
  }

  _dismissToast(key, el) {
    if (this._toastRecords?.get(key)?.el === el) {
      this._toastRecords.delete(key);
    }
    if (!el || !el.isConnected) return;
    el.style.opacity = "0";
    el.style.transform = "translateY(8px)";
    el.style.transition = "all 220ms ease";
    setTimeout(() => el.remove(), 240);
  }

  // ==================== 模态窗开关 ====================

  isSettingsModalOpen() {
    return Boolean(typeof document !== "undefined" && document.getElementById("modal-settings")?.classList.contains("is-open"));
  }

  syncSettingsForm(state = this.state) {
    if (state) this._renderSettingsValues(state, { forceForm: true });
  }

  openModal(modalId) {
    const el = document.getElementById(modalId);
    if (!el) return;
    if (modalId === "modal-settings" && !el.classList.contains("is-open")) {
      const app = this._photoPinAppRef;
      const target = store.target;
      app?.ensureSettingsMedia?.().then(() => {
        if (el.classList.contains("is-open") && store.target === target) app.beginSettingsEdit?.();
      });
      if (store.target.scope !== "group") {
        app?.ensureUserAvatar?.()?.then?.((u) => u?.renderSettings?.(this.state || store.state)).catch?.(() => {});
      }
      if (this.state) this._renderSettingsValues(this.state, { forceForm: true });
      app?.beginSettingsEdit?.();
    }
    el.classList.add("is-open");
    el.querySelector("input:not([type=hidden]), textarea, select, button")?.focus?.();
  }

  closeModal(modalId) {
    const modal = document.getElementById(modalId);
    if (modal?._mcClose) modal._mcClose();
    else modal?.classList.remove("is-open");
    if (modalId === "modal-preview-gate") {
      this._previewOrigin?.focus?.({ preventScroll: true });
      this._previewOrigin = null;
    }
  }

  closeAllModals() {
    document.querySelectorAll(".mc-modal-backdrop.is-open").forEach(modal => {
      if (modal.id) this.closeModal(modal.id);
      else modal.classList.remove("is-open");
    });
  }

  _bindStaticModals() {
    document.querySelectorAll("[data-close-modal]").forEach((btn) => btn.addEventListener("click", () => this.closeModal(btn.getAttribute("data-close-modal"))));
    document.querySelectorAll(".mc-modal-backdrop").forEach((backdrop) => backdrop.addEventListener("click", (e) => { if (e.target === backdrop) backdrop.classList.remove("is-open"); }));
  }

  _initMobileSheetGesture() {
    const sheet = document.getElementById("mobile-sheet"), handle = document.getElementById("mobile-sheet-handle");
    if (!sheet || !handle) return;
    let startY = 0, moved = false;
    handle.addEventListener("pointerdown", (e) => { startY = e.clientY; moved = false; handle.setPointerCapture?.(e.pointerId); });
    handle.addEventListener("pointermove", (e) => { if (Math.abs(e.clientY - startY) > 12) moved = true; });
    handle.addEventListener("pointerup", (e) => {
      const dy = e.clientY - startY, order = ["peek", "half", "full"], idx = order.indexOf(this._sheetSnap);
      this._sheetSnap = !moved ? order[(idx + 1) % order.length] : dy < -28 ? order[Math.min(order.length - 1, idx + 1)] : dy > 28 ? order[Math.max(0, idx - 1)] : this._sheetSnap;
      sheet.dataset.snap = this._sheetSnap;
    });
  }

  // ==================== 主渲染入口 ====================

  render(state) {
    this.state = state;
    this._renderTopbar(state);
    this._renderSidebar(state);
    this._renderMobileSheet(state);
    this._renderPlacePopover(state);
    this._renderMapSubControls(state);
    this._renderWorkshop(state);
    this._renderSettingsValues(state);
  }

  /**
   * 高频 presence_tick 快速更新通道：仅就地更新 <=5 个文本/进度节点，零 .innerHTML 重建，保持 <2ms 帧耗时。
   */
  updatePresenceTick(state) {
    const previous = this.state;
    this.state = state;
    if (previous && journeySignature(previous) !== journeySignature(state)) {
      this._renderSidebar(state);
      this._renderMobileSheet(state);
      this._renderPlacePopover(state);
      return;
    }
    const snap = state?.scene_snapshot;
    if (!snap || typeof document === "undefined") return;
    const setText = (id, text) => {
      const el = document.getElementById(id);
      if (el && el.textContent !== text) el.textContent = text;
    };
    setText("sidebar-place-line", `${snap.place_name || ""}${snap.room_name ? ` · ${snap.room_name}` : ""}`);
    setText("sidebar-status-quote", snap.status_line || snap.activity || "");
    const transitBox = document.getElementById("sidebar-transit-box");
    const transit = snap.transit;
    if (transitBox) {
      const inTransit = Boolean(transit && (snap.status === "commuting" || snap.status === "in_transit"));
      transitBox.hidden = !inTransit;
      if (inTransit) {
        const prog = formatJourneyProgress(transit);
        const pct = Math.round(prog.pct * 100);
        setText("sidebar-transit-label", `${MODE_LABELS[transit.mode] || "通勤"}前往 ${transit.to_place_name || "下一站"}`);
        setText("sidebar-transit-eta", prog.pillText || `${pct}%`);
        const fill = document.getElementById("sidebar-transit-progress");
        if (fill) fill.style.width = `${pct}%`;
        const hFill = document.getElementById("hud-travel-eta-fill"); if (hFill) hFill.style.width = `${pct}%`;
        const hArc = document.getElementById("hud-travel-eta-arc-fg"); if (hArc) hArc.setAttribute("stroke-dashoffset", (87.96 * (1 - pct / 100)).toFixed(2));
        setText("hud-travel-eta-pct", `${pct}%`); setText("hud-travel-eta-text", prog.pillText || `${pct}%`);
      }
    }
  }

  _syncBrandIconDom(src) {
    syncBrandIconDom(src);
  }

  _renderTopbar(state) {
    this._topbar.render(state);
  }

  _renderSidebar(state) {
    const snap = state.scene_snapshot;
    if (!snap) return;

    const roleName = snap.role_name || state.world?.role_name || "你的伙伴";
    const avatarFace = document.getElementById("sidebar-role-avatar-face");
    const avatarSrc = resolveSafeAvatarSrc(state, snap, apiClient);
    this._renderAvatarNode(avatarFace || document.getElementById("sidebar-role-avatar"), avatarSrc, roleName);

    const setText = (id, text) => {
      const el = document.getElementById(id);
      if (el) el.textContent = text;
    };

    setText("sidebar-role-name", roleName);
    const moodBadge = document.getElementById("sidebar-mood-badge");
    if (moodBadge) {
      const lm = snap.live_mood;
      const synced = Boolean(lm && lm.synced && !lm.manual_override);
      moodBadge.textContent = snap.mood_label || snap.mood || "平静";
      moodBadge.classList.toggle("is-live-synced", synced);
      moodBadge.classList.add("mc-mood-pill-btn");
      moodBadge.title = lm?.mood_summary
        ? `${synced ? "已实时同步陪伴心情：" : "当前心情参考："}${lm.mood_summary}（点击查看四维情绪详情）`
        : "点击查看当前情绪详情";
    }
    setText("sidebar-presence-badge", snap.co_present ? "同行陪伴中" : "悄悄旁观中");
    const isCoPresent = Boolean(snap.co_present);
    for (const [jId, oId] of [["btn-sidebar-join", "btn-sidebar-observe"], ["sheet-btn-join", "sheet-btn-observe"]]) {
      const jb = document.getElementById(jId), ob = document.getElementById(oId);
      if (jb) jb.hidden = state.scope === "group";
      if (ob) ob.hidden = state.scope === "group";
      jb?.classList.toggle("mc-btn-primary", isCoPresent); jb?.classList.toggle("is-active", isCoPresent);
      ob?.classList.toggle("mc-btn-primary", !isCoPresent); ob?.classList.toggle("is-active", !isCoPresent);
    }
    setText("sidebar-place-line", `${snap.place_name || ""}${snap.room_name ? ` · ${snap.room_name}` : ""}`);
    const famBase = String(snap.familiarity_label || "").trim(), actLine = String(snap.activity || "").trim();
    const showActMeta = Boolean(actLine && !actLine.startsWith("抵达") && actLine !== String(snap.status_line || "").trim());
    const famLineEl = document.getElementById("sidebar-familiarity-line");
    if (famLineEl) { famLineEl.textContent = famLineEl.title = showActMeta ? (famBase ? `${actLine} · ${famBase}` : actLine) : famBase; }
    setText("sidebar-status-quote", snap.status_line || actLine || "");

    const indoorBtn = document.getElementById("btn-sidebar-indoor");
    const curPlace = (state.places || []).find((p) => p.place_id === snap.place_id);
    const hasIndoor = Boolean(snap.has_indoor_floorplan || snap.indoor_space_id || curPlace?.indoor_space_id || (state.indoor_spaces || []).length > 0);
    if (indoorBtn) indoorBtn.hidden = !hasIndoor || state.activeView === "indoor";

    // 你的实时手机定位、天气对比与活动状态（仅私聊主人可见，群聊严格隐藏）
    const isGroup = state.scope === "group";
    const liveCtx = isGroup ? null : state.user_live_context || snap.user_live_context || null;
    const userCard = document.getElementById("sidebar-user-live-card");
    const fabUser = document.getElementById("fab-locate-user");
    const uHome = isGroup ? null : state.user_home || null;
    const focus = resolveUserFocusLatLng(state);
    if (fabUser) {
      fabUser.hidden = !focus;
      fabUser.title = focus ? (focus.staleHint || "飞往手机实时定位 · " + focus.label) : "";
    }
    if (userCard) {
      const stayMode = String(uHome?.stay_mode || liveCtx?.location?.stay_mode || "").trim().toLowerCase();
      const isTravelingAway = stayMode === "traveling_away";
      const distHomeKm = Number(uHome?.distance_from_home_km ?? liveCtx?.location?.distance_from_home_km ?? 0);
      const homeBaseCity = String(uHome?.home_base?.city || state.config?.user_home_city || "").trim();
      const showCard = Boolean(focus && (liveCtx?.available || isTravelingAway));
      userCard.hidden = !showCard;
      if (showCard) {
        const loc = liveCtx?.location || uHome?.current_presence || {};
        const isStaleTravel = loc.freshness === "stale_travel" || uHome?.freshness === "stale_travel";
        const badgeText = isStaleTravel
          ? "上次旅途定位"
          : isTravelingAway
            ? `旅途中${Number.isFinite(distHomeKm) && distHomeKm >= 1 ? ` · 距家 ${Math.round(distHomeKm)} km` : ""}`
            : loc.stale
              ? "上次定位"
              : (loc.precision_label || "手机已连接");
        setText("sidebar-user-precision-badge", badgeText);
        const placeText = loc.available || uHome?.city
          ? (loc.stale && loc.stale_hint
              ? loc.stale_hint
              : `${loc.display_label || loc.city || uHome?.city || "实时定位中"}${Number.isFinite(loc.accuracy_m) && loc.accuracy_m > 0 ? ` · ±${Math.round(loc.accuracy_m)}m` : ""}`)
          : "手机状态已同步（未共享定位）";
        setText("sidebar-user-place-line", placeText);

        const retRow = document.getElementById("sidebar-user-return-home-row"), retBtn = document.getElementById("btn-user-returned-home");
        const showReturnBtn = Boolean(isTravelingAway && homeBaseCity && homeBaseCity !== "你的城市");
        if (retRow) retRow.hidden = !showReturnBtn;
        if (retBtn && showReturnBtn) {
          retBtn.textContent = `🏠 我已回到${homeBaseCity.replace(/市$/, "") || homeBaseCity}`;
          retBtn.title = `清除异地旅途定位缓存，切回常驻地「${homeBaseCity}」`;
          if (!retBtn._mcReturnHomeBound) {
            retBtn._mcReturnHomeBound = true;
            retBtn.addEventListener("click", async () => {
              retBtn.disabled = true;
              try {
                const res = await apiClient.confirmUserReturnedHome({ role_id: store.state.world?.role_id, world_id: store.state.world?.world_id });
                if (res) { store.applyLivePatch(res, "user_returned_home"); this.toast(`已切回常驻地「${res.home_city || homeBaseCity}」`); }
              } catch (err) { this.toast(err?.message || "切换常驻地失败", "warn"); } finally { retBtn.disabled = false; }
            });
          }
        }

        const cmpEl = document.getElementById("sidebar-weather-compare");
        const uw = liveCtx?.weather || snap.distance_arc?.user_weather;
        const rw = snap.weather;
        if (cmpEl) {
          if (uw?.condition && rw?.condition) {
            cmpEl.hidden = false;
            const uTemp = Number.isFinite(uw.temperature_c) ? `${Math.round(uw.temperature_c)}°C` : "";
            const rTemp = Number.isFinite(rw.temperature_c) ? `${Math.round(rw.temperature_c)}°C` : "";
            cmpEl.textContent = `你：${uw.condition} ${uTemp}  ↔  ${roleName}：${rw.condition} ${rTemp}`;
          } else {
            cmpEl.hidden = true;
          }
        }

        const chipsEl = document.getElementById("sidebar-user-hud-chips");
        if (chipsEl) {
          const badges = Array.isArray(liveCtx?.hud_badges) ? liveCtx.hud_badges : [];
          chipsEl.innerHTML = badges
            .slice(0, 4)
            .map((b) => `<span class="mc-user-hud-chip">${esc(b.icon || "•")} ${esc(b.label || "")}</span>`)
            .join("");
          chipsEl.hidden = badges.length === 0;
        }
      }
    }

    // 通勤进度栏（清晰区分多日行进进度与路线预估）
    const transitBox = document.getElementById("sidebar-transit-box");
    const transit = snap.transit;
    if (transitBox) {
      const inTransit = Boolean(transit && (snap.status === "commuting" || snap.status === "in_transit"));
      transitBox.hidden = !inTransit;
      if (inTransit) {
        const prog = formatJourneyProgress(transit);
        const pct = Math.round(prog.pct * 100);
        setText(
          "sidebar-transit-label",
          `${MODE_LABELS[transit.mode] || resolveTransitModeMeta(transit.active_leg_mode || transit.mode).label || "通勤"}前往 ${transit.to_place_name || "下一站"}`
        );
        setText("sidebar-transit-eta", prog.pillText || `${pct}%`);
        const fill = document.getElementById("sidebar-transit-progress");
        if (fill) fill.style.width = `${pct}%`;
        const hFill = document.getElementById("hud-travel-eta-fill"); if (hFill) hFill.style.width = `${pct}%`;
        const hArc = document.getElementById("hud-travel-eta-arc-fg"); if (hArc) hArc.setAttribute("stroke-dashoffset", (87.96 * (1 - pct / 100)).toFixed(2));
        setText("hud-travel-eta-pct", `${pct}%`); setText("hud-travel-eta-text", prog.pillText || `${pct}%`);
      }
    }
    renderJourneyStatusAndQueue(state, this.callbacks);

    // 下一站出行列表（支持立即出发 + 预约下一站）
    const destList = document.getElementById("sidebar-dest-list");
    const edgeCount = document.getElementById("sidebar-edge-count");
    const outgoing = this._collectDestinations(state, snap.place_id);
    const selection = stopSelection(state);
    const queuedNextId = selection.expected_next_place_id;
    if (edgeCount) edgeCount.textContent = `${outgoing.length} 条路线`;
    if (destList) {
      if (!outgoing.length) {
        destList.innerHTML = `<p class="mc-hint">当前地点暂无预设路线，可在「工坊」中自由连接或新增地点。</p>`;
      } else {
        destList.innerHTML = outgoing
          .slice(0, 6)
          .map((item) => {
            const isQueued = queuedNextId === item.place.place_id;
            const isFog = isPlaceUndiscovered(item.place, state.world, state.showFog !== false);
            return `
            <div class="mc-dest-item" data-hover-route="${esc(item.place.place_id)}">
              <div class="mc-dest-info">
                <div class="mc-dest-name">${esc(item.place.name.replace(/\s*\([^)]*\)/g, ""))}${isFog ? ` <span class="mc-badge">未访</span>` : ""}</div>
                <div class="mc-dest-meta" title="${esc(`${item.label || MODE_LABELS[item.mode] || "前往"} · ${formatRouteDurationZh(item.duration_min || 10)}`)}"><span class="mc-dest-meta-label">${esc(item.label || MODE_LABELS[item.mode] || "前往")}</span><span class="mc-dest-meta-sep" aria-hidden="true">·</span><span class="mc-dest-duration">${esc(formatRouteDurationZh(item.duration_min || 10))}</span></div>
              </div>
              <div class="mc-dest-actions">
                <button type="button" class="mc-btn mc-btn-sm ${isQueued ? "mc-btn-primary" : "mc-btn-ghost"}" data-queue-next="${esc(item.place.place_id)}" title="预约为抵达后的下一站">${isQueued ? "已预约" : "预约"}</button>
                <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-travel-to="${esc(item.place.place_id)}" data-travel-mode="${esc(item.mode || "walk")}">出发</button>
              </div>
            </div>
          `;
          })
          .join("");
        destList.querySelectorAll("[data-hover-route]").forEach((row) => {
          row.addEventListener("mouseenter", () => this.callbacks.onHoverRoute?.(row.getAttribute("data-hover-route")));
          row.addEventListener("mouseleave", () => this.callbacks.onHoverRoute?.(null));
        });
        destList.querySelectorAll("[data-travel-to]").forEach((btn) => {
          btn.addEventListener("click", () => this.callbacks.onStartTravel?.(btn.getAttribute("data-travel-to"), btn.getAttribute("data-travel-mode")));
        });
        destList.querySelectorAll("[data-queue-next]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const pid = btn.getAttribute("data-queue-next");
            if (btn.isConnected) this.callbacks.onQueueNextStop?.(queuedNextId === pid ? null : pid, { clear: queuedNextId === pid, selection });
          });
        });
      }
    }

    // 三档通勤拟真度
    const realism = Number(state.config?.commute_realism_level ?? state.world?.realism_level ?? 1);
    document.querySelectorAll(".mc-realism-btn[data-realism]").forEach((btn) => {
      btn.classList.toggle("is-active", Number(btn.getAttribute("data-realism")) === realism);
    });
    setText("sidebar-realism-desc", REALISM_COPY[realism] || REALISM_COPY[1]);

    // 昨 / 今 / 明 三日轨迹时间线
    const dayOffset = Number(state.timelineDayOffset ?? 0);
    document.querySelectorAll(".mc-day-tab[data-day]").forEach((b) => b.classList.toggle("is-active", Number(b.getAttribute("data-day")) === dayOffset));
    const tlEl = document.getElementById("sidebar-timeline-list");
    if (tlEl) {
      const items = (state.timeline || []).filter((t) => { const d = Number(t.day_offset ?? 0); return dayOffset < 0 ? d < 0 : dayOffset > 0 ? d > 0 : d === 0; });
      if (!items.length) {
        tlEl.innerHTML = `<p class="mc-hint">${dayOffset === 1 ? "明日行程尚未排定，可前往目标地点自动生成计划。" : "该日暂无足迹记录。"}</p>`;
      } else {
        tlEl.innerHTML = items
          .map(
            (t, idx) => `<div class="mc-timeline-row">
              <button type="button" class="mc-timeline-item" data-focus-place="${esc(t.place_id || "")}">
                <span class="mc-timeline-time">${esc(t.time_label || "--:--")}</span>
                <span class="mc-timeline-body">
                  <div class="mc-timeline-summary">${esc(t.summary || "")}</div>
                  ${t.slice_text ? `<div class="mc-timeline-slice">${esc(t.slice_text)}</div>` : ""}
                </span>
              </button>
              <button type="button" class="mc-btn mc-btn-xs mc-btn-ghost mc-timeline-postcard-btn" data-timeline-postcard-idx="${idx}" title="为这条足迹制作 3D 时光明信片" aria-label="制作 3D 时光明信片">💌</button>
            </div>`
          )
          .join("");
        tlEl.querySelectorAll("[data-focus-place]").forEach((btn) =>
          btn.addEventListener("click", () => {
            const pid = btn.getAttribute("data-focus-place");
            if (pid) this.callbacks.onFocusPlaceId?.(pid);
          })
        );
        const timelineTarget = store.target;
        tlEl.querySelectorAll("[data-timeline-postcard-idx]").forEach((btn) =>
          btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const entry = items[Number(btn.getAttribute("data-timeline-postcard-idx"))];
            if (entry && btn.isConnected && timelineTarget === store.target) this.callbacks.onOpenTimelinePostcard?.(entry);
          })
        );
      }
    }

    // 地点照片钉画廊（只展示真实照片，彻底杜绝空渐变色块！）
    const photoStrip = document.getElementById("sidebar-photo-strip");
    if (photoStrip) {
      const pins = (state.photo_pins || []).filter((p) => p && (p.thumb_ref || p.data_url));
      if (!pins.length) {
        photoStrip.innerHTML = `<div class="mc-empty-gallery"><div class="mc-empty-gallery-icon">📷</div><p class="mc-hint">还没有真实照片钉，点「＋ 钉一张」可调用生图绘制、上传本地照片或同步陪伴生活照。</p></div>`;
      } else {
        photoStrip.innerHTML = pins.slice(0, 6).map((pin) => {
          const imgSrc = quickPhotoSrc(pin);
          const thumbBody = imgSrc ? `<img class="mc-polaroid-img" src="${esc(imgSrc)}" alt="${esc(pin.caption || "")}" />` : `<span class="mc-polaroid-fallback" aria-hidden="true">📷</span>`;
          return `<button type="button" class="mc-polaroid-mini" data-pin-id="${esc(pin.pin_id)}"><div class="mc-polaroid-thumb">${thumbBody}<span class="mc-polaroid-date">${esc(String(pin.taken_at || "").slice(5, 10))}</span></div><div class="mc-polaroid-caption">${esc(pin.caption || "")}</div></button>`;
        }).join("");
        photoStrip.querySelectorAll("img.mc-polaroid-img").forEach((img) => img.addEventListener("error", () => { img.hidden = true; }, { once: true }));
        photoStrip.querySelectorAll("[data-pin-id]").forEach((btn) => btn.addEventListener("click", () => { const p = pins.find((x) => x.pin_id === btn.getAttribute("data-pin-id")); if (p) this.openPhotoLightbox(p); }));
      }
    }

    // 地点记忆胶囊（融合「我会牢牢记住你」实时记忆桥接 + 本地封存胶囊）
    const memList = document.getElementById("sidebar-memory-list");
    if (memList) {
      const liveMems = state.scope === "group" ? [] : state.memory_capsules || [];
      const mems = state.scope === "group" ? [] : mergeMemories(liveMems, state.place_memories);
      if (!mems.length) {
        memList.innerHTML = `<p class="mc-hint">暂未封存地点记忆。</p>`;
      } else {
        const shown = mems.slice(0, 5);
        memList.innerHTML = shown.map((m, idx) => {
          const pName = m.place_name || (state.places || []).find((p) => p.place_id === m.place_id)?.name?.replace(/\s*\([^)]*\)/g, "") || m.city || "共同记忆";
          const mid = m.memory_id || m.id || "";
          const hi = state.highlightedMemoryId && mid === state.highlightedMemoryId ? " is-deeplink-highlight" : "";
          return `<button type="button" class="mc-memory-card mc-memory-card-btn${m.source === "memory_companion" ? " is-live-memory" : ""}${hi}" data-mem-idx="${idx}" data-memory-id="${esc(mid)}"><div class="mc-memory-title">${esc(m.title || "地点记忆")}</div><div class="mc-memory-text">${esc(m.summary || m.content || "")}</div><div class="mc-memory-foot"><span>${m.source === "memory_companion" ? "🧠" : "📍"} ${esc(pName)}</span><span>${esc(String(m.created_at || "").slice(0, 10))}</span></div></button>`;
        }).join("");
        memList.querySelectorAll("[data-mem-idx]").forEach((btn) => btn.addEventListener("click", () => {
          const item = shown[Number(btn.getAttribute("data-mem-idx"))];
          if (item) this.callbacks.onOpenMemoryDetail?.(item);
        }));
      }
    }
  }

  _renderMobileSheet(state) {
    const snap = state.scene_snapshot;
    if (!snap) return;

    const setText = (id, text) => {
      const el = document.getElementById(id);
      if (el) el.textContent = text;
    };

    const w = snap.weather || {};
    const temp = Number.isFinite(w.temperature_c) ? `${w.temperature_c}°C` : "";
    const followUserTz =
      snap.distance_arc?.timezone_mode === "follow_user" ||
      snap.timezone_mode === "follow_user" ||
      state.config?.role_timezone_mode === "follow_user";
    const rawTime = String(snap.local_time_label || "").trim();
    const timeText = rawTime && followUserTz && !rawTime.includes("同频") ? `${rawTime} · 同频` : rawTime;
    const place = (snap.place_name || "").replace(/\s*\([^)]*\)/g, "");
    const weather = `${snap.city || ""} · ${w.condition || ""} ${temp} · ${timeText}`;
    setText("sheet-place-title", place);
    setText("sheet-place-detail", place);
    setText("sheet-weather-line", weather);
    setText("sheet-weather-detail", weather);
    const sheetMood = document.getElementById("sheet-mood-badge");
    if (sheetMood) {
      const lm = snap.live_mood;
      const synced = Boolean(lm && lm.synced && !lm.manual_override);
      sheetMood.textContent = snap.mood_label || "平静";
      sheetMood.classList.toggle("is-live-synced", synced);
      sheetMood.classList.add("mc-mood-pill-btn");
    }
    setText("sheet-status-quote", snap.status_line || snap.activity || "");

    const isGroup = state.scope === "group";
    const mobileStrip = document.getElementById("mobile-user-live-strip");
    const liveCtx = isGroup ? null : state.user_live_context || snap.user_live_context || null;
    if (mobileStrip) {
      const showStrip = Boolean(!isGroup && liveCtx && liveCtx.available);
      mobileStrip.hidden = !showStrip;
      if (showStrip) {
        const loc = liveCtx.location || {};
        const roleName = snap.role_name || state.world?.role_name || "她";
        setText("mobile-user-precision-badge", loc.precision_label || "手机已连接");
        const placeText = loc.available
          ? `📱 ${loc.display_label || loc.city || "实时定位中"}${Number.isFinite(loc.accuracy_m) && loc.accuracy_m > 0 ? ` · ±${Math.round(loc.accuracy_m)}m` : ""}`
          : "📱 手机状态已同步";
        setText("mobile-user-place-line", placeText);

        const mCmp = document.getElementById("mobile-weather-compare");
        const uw = liveCtx.weather || snap.distance_arc?.user_weather;
        if (mCmp) {
          if (uw?.condition && w?.condition) {
            mCmp.hidden = false;
            const uT = Number.isFinite(uw.temperature_c) ? `${Math.round(uw.temperature_c)}°C` : "";
            const rT = Number.isFinite(w.temperature_c) ? `${Math.round(w.temperature_c)}°C` : "";
            mCmp.textContent = `你：${uw.condition} ${uT}  ↔  ${roleName}：${w.condition} ${rT}`;
          } else {
            mCmp.hidden = true;
          }
        }
        const mChips = document.getElementById("mobile-user-hud-chips");
        if (mChips) {
          const badges = Array.isArray(liveCtx.hud_badges) ? liveCtx.hud_badges : [];
          mChips.innerHTML = badges
            .slice(0, 4)
            .map((b) => `<span class="mc-user-hud-chip">${esc(b.icon || "•")} ${esc(b.label || "")}</span>`)
            .join("");
          mChips.hidden = badges.length === 0;
        }
      }
    }

    const chips = document.getElementById("sheet-quick-chips");
    if (chips) {
      const pinCount = (state.photo_pins || []).filter((p) => p && (p.thumb_ref || p.data_url)).length;
      const memCount = (state.place_memories || []).length;
      const distLabel = isGroup ? "" : snap.distance_arc?.compact_label || snap.distance_arc?.label || "";
      chips.innerHTML = `
        ${distLabel ? `<span class="mc-sheet-chip">${mcIcon("compass")} ${esc(distLabel)}</span>` : ""}
        <button type="button" class="mc-sheet-chip" id="sheet-chip-photo">${mcIcon("camera")} 照片钉 (${pinCount})</button>
        <button type="button" class="mc-sheet-chip" id="sheet-chip-memory">${mcIcon("mail")} 记忆 (${memCount})</button>
        <button type="button" class="mc-sheet-chip" id="sheet-chip-indoor">${mcIcon("home")} 室内平面</button>
      `;
      chips.querySelector("#sheet-chip-photo")?.addEventListener("click", () => this.openAddPhotoModal());
      chips.querySelector("#sheet-chip-memory")?.addEventListener("click", () => this.openAddMemoryModal());
      chips.querySelector("#sheet-chip-indoor")?.addEventListener("click", () => this.callbacks.onSwitchView?.("indoor"));
    }

    const destEl = document.getElementById("sheet-dest-list");
    if (destEl) {
      const outgoing = this._collectDestinations(state, snap.place_id).slice(0, 4);
      destEl.innerHTML = outgoing
        .map(
          (item) => `
          <div class="mc-dest-item">
            <div class="mc-dest-info">
              <div class="mc-dest-name">${esc(item.place.name.replace(/\s*\([^)]*\)/g, ""))}</div>
              <div class="mc-dest-meta">${esc(item.label || MODE_LABELS[item.mode] || "前往")} · ${esc(item.duration_min || 10)}m</div>
            </div>
            <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-sheet-travel="${esc(item.place.place_id)}" data-sheet-mode="${esc(item.mode || "walk")}">出发</button>
          </div>
        `
        )
        .join("");
      destEl.querySelectorAll("[data-sheet-travel]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.callbacks.onStartTravel?.(
            btn.getAttribute("data-sheet-travel"),
            btn.getAttribute("data-sheet-mode")
          );
        });
      });
    }

    const tlEl = document.getElementById("sheet-timeline-list");
    if (tlEl) {
      const today = (state.timeline || []).filter((t) => Number(t.day_offset ?? 0) === 0).slice(0, 4);
      tlEl.innerHTML = today.length
        ? today
            .map(
              (t) => `
            <div class="mc-timeline-item">
              <span class="mc-timeline-time">${esc(t.time_label || "")}</span>
              <span class="mc-timeline-body">
                <div class="mc-timeline-summary">${esc(t.summary || "")}</div>
              </span>
            </div>
          `
            )
            .join("")
        : `<p class="mc-hint">今日行程记录同步中…</p>`;
    }
  }

  closePlaceChat() {
    closeQuickChat(document.getElementById("pop-quick-chat-slot"));
  }

  _renderPlacePopover(state) {
    const pop = document.getElementById("map-place-popover");
    if (!pop) return;
    const place = (state.places || []).find((p) => p.place_id === state.selectedPlaceId);
    const qcSlot = document.getElementById("pop-quick-chat-slot");
    if (!place || state.activeView !== "map") {
      pop.classList.remove("is-open");
      pop.inert = true;
      closeQuickChat(qcSlot);
      this._popQcPlaceId = null;
      return;
    }
    pop.classList.add("is-open");
    pop.inert = false;
    if (this._popQcPlaceId !== place.place_id) closeQuickChat(qcSlot);
    this._popQcPlaceId = place.place_id;
    document.getElementById("pop-place-name").textContent = place.name || "";
    const isGroup = state.scope === "group", isFog = isPlaceUndiscovered(place, state.world, state.showFog !== false);
    const fogTag = isFog ? " · 待探索迷雾" : ` · 到访 ${place.visit_count ?? 0} 次`;
    const wishSt = isGroup ? "" : (place.wishlist_status || ((place.tags || []).includes("wishlist:visited") ? "visited" : ((place.tags || []).includes("wishlist:want") || place.kind === "wishlist") ? "want" : ""));
    const wishTag = wishSt === "visited" ? " · ✓ 已打卡" : wishSt === "want" ? " · ♡ 愿望清单" : "";
    document.getElementById("pop-place-sub").textContent = `${place.city || place.region_name || ""}${place.subtitle ? ` · ${place.subtitle}` : ""}${fogTag}${wishTag}`;
    document.getElementById("pop-place-desc").textContent = place.summary || place.visual_brief || "";
    const actions = document.getElementById("pop-place-actions");
    const isCurrent = state.scene_snapshot?.place_id === place.place_id;
    const selection = stopSelection(state);
    const isQueued = selection.expected_next_place_id === place.place_id;
    const hasIndoor = Boolean(place.indoor_space_id || (state.indoor_spaces || []).some((s) => s.is_mobile_base));
    const wishBtnLabel = wishSt === "want" ? "✓ 打卡愿望" : wishSt === "visited" ? "✓ 已打卡 · 移出愿望" : "♡ 想去";
    const wishNextAct = wishSt === "want" ? "checkin" : wishSt === "visited" ? "remove" : "add";
    const hasCoords = Number.isFinite(Number(place.lat)) && Number.isFinite(Number(place.lng)) && state.world?.mode !== "custom";
    const isEditing = Boolean(state.workshopEditMode);
    actions.innerHTML = `${!isCurrent ? `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="pop-btn-travel">前往这里</button><button type="button" class="mc-btn mc-btn-sm ${isQueued ? "is-active" : ""}" id="pop-btn-queue-next">${isQueued ? "已预约下一站" : "预约下一站"}</button>` : `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="pop-btn-scene">此刻场景</button>`}<button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="pop-btn-quick-chat">💬 聊这里</button>${!isGroup ? `<button type="button" class="mc-btn mc-btn-sm${wishSt ? " is-active" : ""}" id="pop-btn-wishlist" data-wishlist-status="${esc(wishSt)}">${wishBtnLabel}</button>` : ""}${hasIndoor ? `<button type="button" class="mc-btn mc-btn-quiet mc-btn-sm" id="pop-btn-indoor">进屋平面</button>` : ""}<button type="button" class="mc-btn mc-btn-sm" id="pop-btn-photo">钉照片</button>${hasCoords ? `<button type="button" class="mc-btn mc-btn-sm" id="pop-btn-ext-nav">🧭 导航</button>` : ""}<button type="button" class="mc-btn mc-btn-sm ${isEditing ? "is-active" : "mc-btn-quiet"}" id="pop-btn-drag-edit" title="在地图上拖拽调整地标与居所位置">${isEditing ? "✓ 完成拖移" : "✋ 拖移位置"}</button>`;
    if (isGroup) {
      for (const id of ["travel", "queue-next", "wishlist", "photo", "drag-edit", "quick-chat"]) {
        actions.querySelector("#pop-btn-" + id)?.remove();
      }
    }
    actions.querySelector("#pop-btn-travel")?.addEventListener("click", () => this.callbacks.onStartTravel?.(place.place_id));
    actions.querySelector("#pop-btn-queue-next")?.addEventListener("click", () => this.callbacks.onQueueNextStop?.(isQueued ? null : place.place_id, { clear: isQueued, selection }));
    actions.querySelector("#pop-btn-scene")?.addEventListener("click", () => this.callbacks.onSwitchView?.("scene"));
    actions.querySelector("#pop-btn-indoor")?.addEventListener("click", () => this.callbacks.onEnterIndoor?.(place));
    actions.querySelector("#pop-btn-photo")?.addEventListener("click", () => this.openAddPhotoModal(place.place_id));
    actions.querySelector("#pop-btn-wishlist")?.addEventListener("click", async event => {
      const button = event.currentTarget;
      if (chatTarget !== store.target || !button.isConnected || button.disabled) return;
      button.disabled = true;
      try { await this.callbacks.onManageWishlist?.(place, wishNextAct); }
      finally { button.disabled = false; }
    });
    actions.querySelector("#pop-btn-ext-nav")?.addEventListener("click", () => this.callbacks.onOpenExternalNavigation?.(place));
    actions.querySelector("#pop-btn-drag-edit")?.addEventListener("click", () => document.getElementById("btn-toggle-drag-edit")?.click());
    const chatTarget = store.target;
    actions.querySelector("#pop-btn-quick-chat")?.addEventListener("click", event => {
      if (chatTarget !== store.target || !event.currentTarget.isConnected || store.state.selectedPlaceId !== place.place_id) return;
      const ctx = { surface: "landmark", landmark_id: place.place_id, landmark_name: place.name, place_name: place.name, city: place.city || "", lat: place.lat, lng: place.lng, summary: place.summary || "" };
      if (this.callbacks.onOpenQuickChat?.(ctx) || !qcSlot) return;
      void toggleQuickChat(qcSlot, event.currentTarget, () => import("./quick-chat-composer.js?v=1.1.0"), {
        context: ctx, apiClient, store, placeholder: `就「${place.name}」聊两句…`, onToast: (m, t) => this.toast(m, t),
      });
    });
  }

  _renderMapSubControls(state) {
    const isCustom = state.mapSubView === "custom";
    const isSat = !isCustom && state.mapLayerMode === "satellite";
    const isNight = !isCustom && state.mapLayerMode === "night";
    const isVec3d = !isCustom && !isSat && !isNight;

    document.getElementById("btn-layer-vector3d")?.classList.toggle("is-active", isVec3d);
    document.getElementById("btn-layer-satellite")?.classList.toggle("is-active", isSat);
    document.getElementById("btn-layer-night")?.classList.toggle("is-active", isNight);
    document.getElementById("btn-sub-custom")?.classList.toggle("is-active", isCustom);

    document.getElementById("map-layer-world")?.classList.toggle("is-active", !isCustom);
    document.getElementById("map-layer-custom")?.classList.toggle("is-active", isCustom);
    document.getElementById("world-edit-banner")?.classList.toggle("is-active", !isCustom && Boolean(state.workshopEditMode));

    const geNav = document.getElementById("ge-nav-cluster");
    const worldLayerEl = document.getElementById("map-layer-world");
    if (geNav) {
      const allowLegacyNav = !isCustom && Boolean(worldLayerEl?.classList?.contains("is-tier0-fallback")) && !worldLayerEl?.classList?.contains("has-ge-hud");
      geNav.hidden = !allowLegacyNav;
    }

    document.getElementById("fab-trails")?.classList.toggle("is-active", state.showTrails !== false);
    document.getElementById("fab-fog")?.classList.toggle("is-active", Boolean(state.showFog));
    document.getElementById("fab-photos")?.classList.toggle("is-active", Boolean(state.photoWallOpen));

    const fabIndoor = document.getElementById("fab-indoor");
    if (fabIndoor) {
      const hasAnyIndoor = (state.indoor_spaces || []).length > 0;
      fabIndoor.hidden = !hasAnyIndoor;
    }
  }

  _renderWorkshop(state) {
    const drawer = document.getElementById("workshop-drawer");
    const backdrop = document.getElementById("workshop-backdrop");
    const open = Boolean(state.workshopOpen);
    drawer?.classList.toggle("is-open", open);
    drawer?.setAttribute("aria-hidden", String(!open));
    if (drawer) drawer.inert = !open;
    backdrop?.classList.toggle("is-open", open);

    if (!open) return;
    const select = document.getElementById("workshop-world-select");
    if (select && (this._worldOptions !== state.worlds || this._worldPresets !== state.presets || this._worldTarget !== store.target)) {
      this._worldOptions = state.worlds;
      this._worldPresets = state.presets;
      this._worldTarget = store.target;
      select.replaceChildren();
      const worlds = state.worlds || [];
      const add = (kind, label, rows) => {
        if (!rows.length) return;
        const group = document.createElement("optgroup");
        group.label = label;
        for (const row of rows) {
          const id = kind === "world" ? row.world_id : row.preset_id || row.template_id;
          if (!id) continue;
          const option = new Option(row.name || id, id, false, kind === "world" && id === store.target.world_id);
          option.dataset.kind = kind;
          group.appendChild(option);
        }
        select.appendChild(group);
      };
      add("world", "已载入世界", worlds);
      const existing = new Set(worlds.map(w => w.world_id));
      add("preset", "开箱预设包", (state.presets || []).filter(p => !existing.has(p.preset_id || p.template_id)));
      select.disabled = state.scope !== "private" || !!this._photoPinAppRef?._switching;
    }

    const dragBtn = document.getElementById("btn-toggle-drag-edit");
    if (dragBtn) {
      dragBtn.classList.toggle("is-active", Boolean(state.workshopEditMode));
      dragBtn.textContent = state.workshopEditMode ? "✅ 退出拖拽编辑" : "✋ 开启拖拽编辑";
    }
    document.getElementById("fab-drag-edit")?.classList.toggle("is-active", Boolean(state.workshopEditMode));
    const connBtn = document.getElementById("btn-toggle-connect-mode");
    if (connBtn) {
      connBtn.classList.toggle("is-active", Boolean(state.connectingFromPlaceId));
      connBtn.textContent = state.connectingFromPlaceId ? "🔗 取消连线模式" : "🔗 连接路线模式";
    }

    const placeList = document.getElementById("workshop-place-list");
    const placeCount = document.getElementById("workshop-place-count");
    const places = state.places || [];
    if (placeCount) placeCount.textContent = `${places.length} 处`;
    const calBtn = document.getElementById("btn-calibrate-world-places");
    if (calBtn) calBtn.hidden = state.world?.mode === "custom" || !places.length;
    if (placeList && (this._workshopPlaces !== places || this._placeTarget !== store.target)) {
      this._workshopPlaces = places;
      const target = this._placeTarget = store.target;
      placeList.innerHTML = places
        .map(
          (p) => `
          <div class="mc-dest-item">
            <div class="mc-dest-info">
              <div class="mc-dest-name">${esc(p.name)}</div>
              <div class="mc-dest-meta">${esc(p.city || p.region_name || "")} · ${esc(p.kind || "地标")}</div>
            </div>
            <button type="button" class="mc-btn mc-btn-sm" data-edit-place="${esc(p.place_id)}">编辑</button>
          </div>
        `
        )
        .join("");
      placeList.querySelectorAll("[data-edit-place]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const p = places.find((item) => item.place_id === btn.getAttribute("data-edit-place"));
          if (p && target === store.target && btn.isConnected) this._photoPinAppRef?.placeEditor?.edit(p);
        });
      });
    }
  }

  _renderAvatarNode(el, src, roleName) {
    if (!el) return;
    const mono = roleMonogram(roleName);
    const cleanSrc = typeof src === "string" ? src.trim() : "";
    const existingImg = el.querySelector("img.mc-avatar-img");
    if (cleanSrc && el.dataset.avatarSrc === cleanSrc && existingImg) {
      return;
    }
    const sig = `${cleanSrc}|${mono}`;
    if (!cleanSrc && el.dataset.avatarSig === sig && !existingImg) return;
    el.dataset.avatarSig = sig;
    el.dataset.avatarReq = String(Number(el.dataset.avatarReq || 0) + 1);
    if (!cleanSrc) {
      delete el.dataset.avatarSrc;
      el.textContent = mono;
      return;
    }
    const reqToken = el.dataset.avatarReq;
    if (existingImg) {
      delete el.dataset.avatarSrc;
      el.textContent = mono;
    }
    const preloader = new Image();
    const commit = () => {
      if (el.dataset.avatarReq !== reqToken) return;
      if (el.dataset.avatarSrc === cleanSrc && el.querySelector("img.mc-avatar-img")) return;
      el.dataset.avatarSrc = cleanSrc;
      el.textContent = "";
      const img = document.createElement("img");
      img.className = "mc-avatar-img";
      img.alt = roleName || "角色头像";
      img.src = cleanSrc;
      img.addEventListener("error", () => {
        if (img.parentNode !== el || el.dataset.avatarReq !== reqToken) return;
        delete el.dataset.avatarSrc;
        el.textContent = mono;
        if (typeof document !== "undefined") document.documentElement.dataset.avatarState = "default";
      });
      el.appendChild(img);
      requestAnimationFrame(() => img.classList.add("is-loaded"));
    };
    const fallback = () => {
      if (el.dataset.avatarReq !== reqToken) return;
      delete el.dataset.avatarSrc;
      el.textContent = mono;
      safeStorageRemove("mc_char_avatar_v1");
      if (typeof document !== "undefined") document.documentElement.dataset.avatarState = "default";
    };
    preloader.src = cleanSrc;
    if (typeof preloader.decode === "function") {
      preloader.decode().then(commit, () => {
        if (preloader.complete && preloader.naturalWidth > 0) commit();
        else fallback();
      });
    } else {
      preloader.onload = commit;
      preloader.onerror = fallback;
    }
  }

  setProxyTestStatus(message, tone = "info") {
    const statusEl = document.getElementById("settings-proxy-status");
    const badgeEl = document.getElementById("settings-proxy-badge");
    if (statusEl) statusEl.textContent = message || "";
    if (badgeEl) {
      badgeEl.className = `mc-badge ${
        tone === "ok" ? "mc-badge-ok" : tone === "risk" ? "mc-badge-risk" : tone === "warn" ? "mc-badge-warn" : ""
      }`;
      badgeEl.textContent = tone === "ok" ? "代理连通" : tone === "risk" ? "连通异常" : tone === "warn" ? "检测中…" : "已配置";
    }
  }

  _renderSettingsValues(state, { forceForm = false } = {}) {
    const cfg = state.config || {};
    const freezeForm = !forceForm && this.isSettingsModalOpen();
    const activeTheme = displayTheme(state);

    document.querySelectorAll("[data-pick-theme]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.getAttribute("data-pick-theme") === activeTheme);
    });

    if (!freezeForm) {
      const setVal = (id, v) => {
        const el = document.getElementById(id);
        if (el && (forceForm || document.activeElement !== el)) el.value = v ?? "";
      };
      setVal("settings-engine-tier", cfg.map_engine_tier || "auto");
      setVal("settings-default-map-style", cfg.default_map_style || "3d_buildings");
      setVal("settings-route-line-mode", state.ui_prefs?.route_line_mode || cfg.route_line_mode || "arc_3d");
      setVal("settings-realism", String(cfg.commute_realism_level ?? 1));
      setVal("settings-world-familiarity", state.world?.world_familiarity || cfg.world_familiarity || "mostly_known");
      setVal("settings-home-city", cfg.user_home_city || "");
      setVal("settings-home-tz", cfg.user_home_timezone || state.user_home?.timezone || "Asia/Shanghai");
      setVal("settings-role-tz-mode", cfg.role_timezone_mode || "follow_user");
      const homeConfigured = Boolean(cfg.user_home_city || state.user_home?.city_configured);
      setVal("settings-home-lat", homeConfigured ? (cfg.user_home_lat ?? state.user_home?.lat ?? "") : (cfg.user_home_lat ?? ""));
      setVal("settings-home-lng", homeConfigured ? (cfg.user_home_lng ?? state.user_home?.lng ?? "") : (cfg.user_home_lng ?? ""));
      setVal("settings-proxy-url", cfg.proxy_url ?? cfg.http_proxy ?? "");
      const bypassArr = Array.isArray(cfg.proxy_bypass_domains)
        ? cfg.proxy_bypass_domains
        : ["localhost", "127.0.0.1", "::1", ".amap.com", "restapi.amap.com"];
      setVal("settings-proxy-bypass", bypassArr.join(", "));
      setVal("settings-avatar-mode", cfg.character_avatar_mode || state.avatar?.mode || "auto_sync");
      setVal("settings-avatar-url", cfg.character_avatar_url ?? state.avatar?.custom_url ?? "");
      setVal("settings-custom-image-url", cfg.custom_image_api_url || "");
      setVal("settings-custom-image-model", cfg.custom_image_model || "");
    }

    // 插件图标预览与状态
    const brandCustom = Boolean(state.brand_icon?.custom);
    const brandBadge = document.getElementById("settings-brand-icon-badge");
    const brandStatus = document.getElementById("settings-brand-icon-status");
    if (brandBadge) {
      brandBadge.textContent = brandCustom ? "已使用自定义图标" : "内置默认图标";
      brandBadge.className = `mc-badge ${brandCustom ? "mc-badge-ok" : ""}`;
    }
    if (brandStatus) {
      brandStatus.textContent = brandCustom
        ? "当前左上角展示你的自定义插件图标（已开启首帧无闪烁缓存），点「恢复默认图标」可随时还原。"
        : "当前使用默认插件图标；支持上传 PNG / JPEG / WebP（≤ 5 MB），点击左上角图标亦可直达更换。";
    }

    // 角色头像预览与来源标签
    const roleName = state.scene_snapshot?.role_name || state.world?.role_name || "你的伙伴";
    const avatarSrc = resolveSafeAvatarSrc(state, state.scene_snapshot, apiClient);
    this._renderAvatarNode(document.getElementById("settings-avatar-preview"), avatarSrc, roleName);
    const avBadge = document.getElementById("settings-avatar-badge");
    const avStatus = document.getElementById("settings-avatar-status");
    const avSource = state.avatar?.source || "monogram";
    const avDetail = state.avatar?.source_detail || "";
    const avMode = cfg.character_avatar_mode || state.avatar?.mode || "auto_sync";
    if (avBadge) {
      const sourceText =
        avSource === "companion_sync"
          ? avDetail === "role_profile" || avDetail.includes("角色档案")
            ? "已同步角色档案头像"
            : "已同步陪伴头像"
          : avSource === "custom_upload"
          ? "自定义本地上传"
          : avSource === "custom_url"
          ? "自定义图片链接"
          : "首字徽章";
      avBadge.textContent = sourceText;
      avBadge.className = `mc-badge ${avSource === "monogram" ? "" : "mc-badge-ok"}`;
    }
    if (avStatus) {
      if (avMode === "custom") {
        avStatus.textContent =
          avSource === "custom_upload"
            ? "当前正在使用本地上传的自定义头像；也可切换回「自动同步陪伴插件」。"
            : avSource === "custom_url"
            ? "当前正在使用自定义链接头像；加载失败时自动优雅回退为首字徽章。"
            : "自定义模式尚未上传图片或填写链接，请上传 PNG/JPG/WebP（≤5 MB）或填写链接。";
      } else {
        const detailName = AVATAR_SOURCE_DETAIL_ZH[avDetail] || avDetail || "陪伴插件";
        avStatus.textContent =
          avSource === "companion_sync"
            ? `已自动同步来自${detailName}的真实头像，点「同步成功后切为自动」可刷新。`
            : state.companion_connected
            ? "已连接陪伴插件，暂未在角色档案中检测到头像；可重试同步或改用自定义头像。"
            : "当前未检测到陪伴插件，暂显示雅致首字徽章；连接后自动同步或可直接自定义上传。";
      }
    }

    // 代理状态徽章
    const proxyBadge = document.getElementById("settings-proxy-badge");
    if (proxyBadge) {
      const pUrl = String(cfg.proxy_url ?? cfg.http_proxy ?? "").trim();
      const reachable = Boolean(state.engine_status?.proxy_reachable);
      if (pUrl || cfg.proxy_configured) {
        proxyBadge.textContent = reachable ? "代理已就绪" : "已填代理";
        proxyBadge.className = `mc-badge ${reachable ? "mc-badge-ok" : "mc-badge-warn"}`;
      } else {
        proxyBadge.textContent = reachable ? "系统代理可用" : "自动检测/直连";
        proxyBadge.className = `mc-badge ${reachable ? "mc-badge-ok" : ""}`;
      }
    }

    if (!freezeForm) {
      const autoArtCheck = document.getElementById("settings-auto-scene-art");
      if (autoArtCheck) autoArtCheck.checked = Boolean(cfg.scene_auto_generate ?? cfg.auto_generate_scene_art);
      const autoCooldownEl = document.getElementById("settings-scene-auto-cooldown");
      if (autoCooldownEl) autoCooldownEl.value = String(cfg.scene_auto_generate_cooldown_minutes ?? 30);
      const autoDailyEl = document.getElementById("settings-scene-auto-daily-limit");
      if (autoDailyEl) autoDailyEl.value = String(cfg.scene_auto_generate_daily_limit ?? 8);
      const liteCheck = document.getElementById("settings-lite-mode");
      if (liteCheck) liteCheck.checked = Boolean(cfg.lite_performance_mode);
    }

    // 谷歌实景 3D 800 次安全熔断仪
    const quota = state.quota || {};
    const used = Number(quota.used_count ?? 0);
    const cap = Math.max(1, Number(quota.hard_cap ?? cfg.google_3d_monthly_cap ?? 800));
    const pct = Math.min(100, Math.round((used / cap) * 100));

    const badge = document.getElementById("settings-fuse-badge");
    const fill = document.getElementById("settings-fuse-fill");
    if (badge) {
      badge.textContent = `${used} / ${cap} 会话`;
      badge.className = `mc-badge ${pct >= 100 ? "mc-badge-risk" : pct >= 80 ? "mc-badge-warn" : "mc-badge-ok"}`;
    }
    if (fill) {
      fill.style.width = `${pct}%`;
      fill.className = `mc-fuse-fill${pct >= 100 ? " is-tripped" : pct >= 80 ? " is-warn" : ""}`;
    }

    const amapNote = document.getElementById("settings-amap-proxy-note");
    if (amapNote) {
      const proxyReady = Boolean(state.engine_status?.tiers?.tier2_china_direct?.amap_proxy_available || cfg.amap_proxy_available);
      amapNote.hidden = !proxyReady;
    }
    if (!freezeForm) this.callbacks.onSyncModelSettings?.(state);
  }

  // ==================== 照片钉灯箱 / 新增照片 / 封存记忆 / 360px 预览 ====================

  openPhotoLightbox(pin) {
    const body = document.getElementById("photo-lightbox-body");
    if (!body || !pin) return;
    const openSeq = String((this._photoLightboxOpenSeq = (this._photoLightboxOpenSeq || 0) + 1));
    if (body.dataset) { body.dataset.lightboxSeq = openSeq; body.dataset.lightboxPinId = String(pin.pin_id || pin.photo_id || ""); }
    const placeName = (this.state?.places || []).find((p) => p.place_id === pin.place_id)?.name || pin.place_id;
    const imgSrc = quickPhotoSrc(pin);
    const fbHtml = `<div class="mc-photo-fallback" style="text-align:center;padding:24px;${imgSrc ? "display:none;" : ""}"><div style="font-size:28px;margin-bottom:6px;">📷</div><div style="font-family:var(--mc-font-serif);font-size:16px;">${esc(placeName)}</div></div>`;
    body.innerHTML = `<div style="border-radius:var(--mc-r-md);overflow:hidden;aspect-ratio:16/10;background:var(--mc-surface-sunken);display:flex;align-items:center;justify-content:center;color:var(--mc-text-soft);position:relative;"><img id="photo-lightbox-img" ${imgSrc ? `src="${esc(imgSrc)}"` : "hidden"} alt="${esc(pin.caption || "")}" style="width:100%;height:100%;object-fit:cover;" />${fbHtml}</div><p data-lightbox-caption style="font-family:var(--mc-font-serif);font-size:16px;color:var(--mc-text-strong);">“${esc(pin.caption || "")}”</p><div class="mc-hint">📍 ${esc(placeName)} · 拍摄于 ${esc(String(pin.taken_at || "").replace("T", " ").slice(0, 16))}</div>`;
    const imgEl = body.querySelector("#photo-lightbox-img");
    if (imgEl) imgEl.onerror = () => { if (body.dataset?.lightboxSeq !== openSeq) return; imgEl.hidden = true; const fb = body.querySelector(".mc-photo-fallback"); if (fb) fb.style.display = "block"; };
    if (!imgSrc || !pin.data_url) {
      const hydP = typeof window !== "undefined" && window.MapCompanionPhotoHydrator?.hydratePin ? Promise.resolve(window.MapCompanionPhotoHydrator.hydratePin(pin, apiClient)) : import("./photo-pin-hydrator.js?v=1.1.0").then((m) => m.hydratePin(pin, apiClient));
      hydP.then((u) => { if (u && imgEl && body.dataset?.lightboxSeq === openSeq) { imgEl.hidden = false; imgEl.src = u; const fb = body.querySelector(".mc-photo-fallback"); if (fb) fb.style.display = "none"; } }).catch(() => {});
    }
    import("./photo-lightbox-actions.js?v=1.1.0")
      .then(({ attachPhotoLightboxActions }) => {
        if (body.dataset?.lightboxSeq === openSeq) {
          attachPhotoLightboxActions(body, pin, { apiClient, store, app: this._photoPinAppRef, onClose: () => this.closeModal("modal-photo-lightbox"), openSeq });
        }
      })
      .catch(() => {});
    this.openModal("modal-photo-lightbox");
  }

  openAddPhotoModal(placeId) { return this._openPlaceForm("photo", placeId); }
  openAddMemoryModal(placeId) { return this._openPlaceForm("memory", placeId); }

  async _openPlaceForm(kind, placeId = store.state.scene_snapshot?.place_id) {
    const target = store.target;
    try {
      const mod = await import("./place-records.js?v=1.1.0");
      if (target === store.target) mod.openPlaceForm(this._photoPinAppRef, kind, placeId, target);
    } catch (error) {
      this.toast(error.message || "表单暂时无法打开，请稍后重试。", "risk");
    }
  }

  openPreviewGateModal() {
    this._previewOrigin = document.activeElement;
    const mapSlot = document.getElementById("preview-gate-map-slot");
    const portraitSlot = document.getElementById("preview-gate-portrait-slot");
    const tag = document.getElementById("preview-gate-world-tag");
    if (tag) tag.textContent = this.state?.world?.name || "当前世界";
    if (mapSlot && this.state) {
      const snapState = this.state;
      const target = store.target;
      const render = async () => {
        mapSlot.textContent = "正在准备预览…";
        try {
          const module = await import("./custom-world-canvas.js?v=1.1.0");
          if (target === store.target) module.renderCustomWorldPreview(mapSlot, snapState);
        } catch {
          if (target !== store.target) return;
          const retry = document.createElement("button");
          retry.className = "mc-btn";
          retry.textContent = "预览加载失败，重新载入";
          retry.onclick = render;
          mapSlot.replaceChildren(retry);
        }
      };
      void render();
    }
    if (portraitSlot && this.state) {
      const snap = this.state.scene_snapshot || {};
      const roleName = snap.role_name || this.state.world?.role_name || "你的伙伴";
      const avatarSrc = resolveSafeAvatarSrc(this.state, snap, apiClient);
      portraitSlot.innerHTML = `<div style="display:flex;flex-direction:column;align-items:center;gap:10px;padding:16px;text-align:center;"><div style="width:112px;height:112px;border-radius:50%;overflow:hidden;border:3px solid var(--mc-accent);background:var(--mc-accent-quiet);display:flex;align-items:center;justify-content:center;box-shadow:var(--mc-shadow);">${
        avatarSrc
          ? `<img src="${esc(avatarSrc)}" alt="${esc(roleName)}" style="width:100%;height:100%;object-fit:cover;" />`
          : `<span style="font-family:var(--mc-font-serif);font-size:36px;font-weight:700;color:var(--mc-accent-ink);">${esc(roleMonogram(roleName))}</span>`
      }</div><div style="font-family:var(--mc-font-serif);font-size:15px;font-weight:600;color:var(--mc-text-strong);">${esc(roleName)}</div><span class="mc-badge mc-badge-accent">${esc(snap.mood_label || "专注")}</span></div>`;
    }
    this.openModal("modal-preview-gate");
  }

  _collectDestinations(state, currentPlaceId) {
    const places = state.places || [], placeMap = new Map(places.map((p) => [p.place_id, p])), out = [], seen = new Set();
    for (const edge of state.edges || []) {
      const targetId = edge.from_place_id === currentPlaceId ? edge.to_place_id : (edge.to_place_id === currentPlaceId ? edge.from_place_id : null);
      const target = targetId && !seen.has(targetId) ? placeMap.get(targetId) : null;
      if (!target) continue;
      seen.add(targetId);
      out.push({ place: target, mode: edge.mode || "walk", label: edge.label || "", duration_min: edge.duration_min || 12 });
    }
    if (out.length < 3) {
      const origin = placeMap.get(currentPlaceId);
      const wMode = state.world?.mode || "real";
      for (const p of places) {
        if (p.place_id === currentPlaceId || seen.has(p.place_id)) continue;
        seen.add(p.place_id);
        out.push(estimateGeodesicDestinationLite(origin, p, wMode));
      }
    }
    return out;
  }
}

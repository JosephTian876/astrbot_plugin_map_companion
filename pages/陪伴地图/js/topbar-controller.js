// Topbar live status, 4-state linkage pill & desktop overflow menu controller.

import { isImeEventGuarded } from "./ime-guard.js";
import { formatLiveClockHHMM, formatUnifiedTemp, resolveLinkageStatus, resolveWeatherSourceMeta } from "./linkage-core.js";

export function buildTopbarLiveParts(snap, config = null, { nowDate = null, userTimezone = "" } = {}) {
  if (!snap || typeof snap !== "object") {
    return {
      city: "",
      weather: "",
      time: "",
      fullText: "",
      isTransit: false,
      weatherSourceCode: "unknown",
      weatherSourceLabel: "",
      weatherSourceDetail: "",
    };
  }
  const w = snap.weather || {};
  const city = String(snap.city || "").trim();
  const cond = String(w.condition || "晴").trim();
  const temp = formatUnifiedTemp(w.temperature_c);
  const weather = [cond, temp].filter(Boolean).join(" ");
  const weatherSrc = resolveWeatherSourceMeta(w);
  const followUserTz =
    snap.distance_arc?.timezone_mode === "follow_user" ||
    snap.timezone_mode === "follow_user" ||
    config?.role_timezone_mode === "follow_user";
  const rawTime = String(snap.local_time_label || "").trim();
  const tz = userTimezone || snap.distance_arc?.user_timezone || config?.user_home_timezone || "Asia/Shanghai";
  const baseTime = followUserTz && nowDate instanceof Date ? formatLiveClockHHMM(tz, nowDate) : rawTime;
  const time = baseTime && followUserTz && !baseTime.includes("同频") ? `${baseTime} · 同频` : baseTime;
  const fullText = [city, weather, time].filter(Boolean).join(" · ");
  const status = String(snap.status || "").trim().toLowerCase();
  const isTransit =
    status === "commuting" ||
    status === "in_transit" ||
    Boolean(snap.transit && snap.transit.active !== false);
  return {
    city,
    weather,
    time,
    fullText,
    isTransit,
    weatherSourceCode: weatherSrc.code,
    weatherSourceLabel: weatherSrc.label,
    weatherSourceDetail: weatherSrc.detail,
  };
}

export function syncBrandIconDom(src) {
  if (typeof document === "undefined") return;
  const clean = typeof src === "string" && src.trim() ? src.trim() : "./assets/plugin-icon.png";
  const topImg = document.getElementById("topbar-brand-icon");
  if (topImg && topImg.dataset.renderedSrc !== clean) {
    topImg.dataset.renderedSrc = clean;
    topImg.src = clean;
  }
  const setImg = document.getElementById("settings-brand-icon-img");
  if (setImg && setImg.dataset.renderedSrc !== clean) {
    setImg.dataset.renderedSrc = clean;
    setImg.src = clean;
  }
  const fav = document.getElementById("mc-favicon");
  if (fav && fav.getAttribute("href") !== clean) {
    fav.setAttribute("href", clean);
  }
}

export class TopbarController {
  constructor(callbacks = {}) {
    this._callbacks = callbacks || {};
    this._overflowBound = false;
    this._overflowOpen = false;
    this._linkageBound = false;
    this._latestState = null;
    this._ac = typeof AbortController === "function" ? new AbortController() : null;
    this._cleanups = [];
    this.bindOverflowMenu();
    this.bindLinkagePill();
  }

  _bind(el, ev, fn, opts) {
    if (!el?.addEventListener) return;
    if (!this._ac && typeof AbortController === "function") this._ac = new AbortController();
    const o = this._ac ? { ...(opts && typeof opts === "object" ? opts : {}), signal: this._ac.signal } : opts;
    el.addEventListener(ev, fn, o);
    this._cleanups.push(() => el.removeEventListener(ev, fn, opts));
  }

  bindLinkagePill() {
    if (this._linkageBound || typeof document === "undefined") return;
    const subEl = document.getElementById("topbar-world-sub");
    if (!subEl) return;
    this._linkageBound = true;
    const openFrom = (anchor) => (ev) => {
      ev?.stopPropagation?.();
      this.setOverflowOpen(false);
      const opts = {
        onNavigateCottage: () => this._callbacks.onOpenCottageAuth?.(),
        onSyncNow: () => this._callbacks.onSyncLinkage?.(),
        onApplyStandardPreset: (preset) => this._callbacks.onApplyLinkagePreset?.(preset),
        onOpenWeatherSettings: () => this._callbacks.onOpenWeatherSettings?.(),
      };
      if (typeof this._callbacks.openPopover === "function") { this._callbacks.openPopover(anchor, this._latestState || {}, opts); return; }
      void import("./linkage-diagnostics.js?v=1.3.2").then((m) => m.openLinkageDiagnosticPopover(anchor, this._latestState || {}, opts));
    };
    this._bind(subEl, "click", openFrom(subEl));
    const ovDiag = document.getElementById("btn-overflow-linkage-diag");
    if (ovDiag) this._bind(ovDiag, "click", openFrom(document.getElementById("btn-topbar-overflow") || subEl));
  }

  setOverflowOpen(open) {
    if (typeof document === "undefined") return;
    const btn = document.getElementById("btn-topbar-overflow");
    const menu = document.getElementById("topbar-overflow-menu");
    if (!btn || !menu) return;
    this._overflowOpen = Boolean(open);
    menu.hidden = !this._overflowOpen;
    btn.setAttribute("aria-expanded", String(this._overflowOpen));
    btn.classList.toggle("is-active", this._overflowOpen);
  }

  bindOverflowMenu() {
    if (this._overflowBound || typeof document === "undefined") return;
    const wrap = document.getElementById("topbar-overflow-wrap");
    const btn = document.getElementById("btn-topbar-overflow");
    const menu = document.getElementById("topbar-overflow-menu");
    if (!wrap || !btn || !menu) return;
    this._overflowBound = true;

    const onToggle = (ev) => { ev?.stopPropagation?.(); this.setOverflowOpen(!this._overflowOpen); };
    const onMenuClick = (ev) => {
      if (ev?.target?.closest?.(".mc-overflow-item") || ev?.target?.classList?.contains?.("mc-overflow-item")) this.setOverflowOpen(false);
    };
    const onDocClick = (ev) => {
      if (this._overflowOpen && !(typeof wrap.contains === "function" && wrap.contains(ev?.target))) this.setOverflowOpen(false);
    };
    const onKeyDown = (ev) => {
      if (!isImeEventGuarded(ev) && ev?.key === "Escape" && this._overflowOpen) { this.setOverflowOpen(false); btn.focus?.(); }
    };

    this._bind(btn, "click", onToggle);
    this._bind(menu, "click", onMenuClick);
    this._bind(document, "click", onDocClick);
    this._bind(document, "keydown", onKeyDown);
  }

  render(state) {
    if (!state || typeof document === "undefined") return;
    this._latestState = state;
    this.bindOverflowMenu();
    this.bindLinkagePill();
    const world = state.world;
    const snap = state.scene_snapshot;

    syncBrandIconDom(state.resolvedBrandIconSrc);

    const titleEl = document.getElementById("topbar-world-name");
    const subEl = document.getElementById("topbar-world-sub");
    const worldTitle = world?.name || "陪伴地图 · 世界伴侣";
    if (titleEl) {
      titleEl.textContent = worldTitle;
      titleEl.title = worldTitle;
    }
    if (subEl) {
      const modeTag = world?.mode === "custom" ? "手绘世界" : "真实地球";
      const diag = resolveLinkageStatus(state);
      const subText = `${modeTag} · ${diag.badgeLabel}`;
      subEl.classList?.remove?.("is-standalone", "is-pending", "is-partial", "is-full");
      subEl.classList?.add?.("mc-linkage-pill", diag.cls);
      if (subEl.dataset) subEl.dataset.linkageStatus = diag.status;
      subEl.textContent = subText;
      subEl.title = `${subText}（点击查看逐项同步诊断）`;
      const brandBtn = document.getElementById("btn-brand-icon");
      if (brandBtn) {
        brandBtn.classList?.remove?.("is-linkage-standalone", "is-linkage-pending", "is-linkage-partial", "is-linkage-full");
        brandBtn.classList?.add?.(`is-linkage-${diag.status === "pending_authorization" ? "pending" : diag.status}`);
        if (brandBtn.dataset) brandBtn.dataset.linkageStatus = diag.status;
      }
      const ovSub = document.getElementById("overflow-linkage-sub");
      if (ovSub) ovSub.textContent = `${subText} · 点击诊断`;
      document.getElementById("mc-linkage-popover")?._mcUpdate?.(state);
    }

    // 核心三视图导航高亮：3D 地图 / 此刻场景 / 室内空间
    document.querySelectorAll(".mc-triad-btn[data-view]").forEach((btn) => {
      const active = btn.getAttribute("data-view") === state.activeView;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    const viewMap = {
      map: document.getElementById("view-map"),
      scene: document.getElementById("view-scene"),
      indoor: document.getElementById("view-indoor"),
    };
    const scenePendingHydration = Boolean(
      state.activeView === "scene" &&
      viewMap.scene &&
      !viewMap.scene.querySelector?.("[data-chunk-retry]") &&
      (viewMap.scene.hasAttribute?.("data-lazy-view") || !viewMap.scene.children?.length)
    );
    if (!scenePendingHydration) {
      for (const [k, el] of Object.entries(viewMap)) {
        el?.classList.toggle("is-active", k === state.activeView);
      }
    }

    // 移动端 Bottom Sheet 仅在地图视图展示
    const sheet = document.getElementById("mobile-sheet");
    if (sheet) {
      sheet.classList.toggle("is-hidden", state.activeView !== "map");
    }

    // 顶部实时天气 / 城市 / 当地时钟胶囊（城市按需省略，天气与时间零截断 + 完整 tooltip）
    const livePill = document.getElementById("topbar-live-pill");
    const liveText = document.getElementById("topbar-live-text");
    if (snap && liveText) {
      const isFollowMode = Boolean(
        snap.distance_arc?.timezone_mode === "follow_user" ||
        snap.timezone_mode === "follow_user" ||
        state.config?.role_timezone_mode === "follow_user"
      );
      const userTz = snap.distance_arc?.user_timezone || state.user_home?.timezone || state.config?.user_home_timezone || "Asia/Shanghai";
      const parts = buildTopbarLiveParts(snap, state.config, {
        nowDate: isFollowMode ? new Date() : null,
        userTimezone: userTz,
      });
      livePill?.classList.toggle("is-transit", parts.isTransit);
      livePill?.classList.toggle("is-weather-fallback", parts.weatherSourceCode === "fallback");
      const cityEl = document.getElementById("topbar-live-city");
      const weatherEl = document.getElementById("topbar-live-weather");
      const timeEl = document.getElementById("topbar-live-time");
      const sep1 = document.getElementById("topbar-live-sep-1");
      const sep2 = document.getElementById("topbar-live-sep-2");
      const weatherText = parts.weather && parts.weatherSourceCode === "fallback"
        ? `${parts.weather}（离线估算）`
        : parts.weather;
      if (cityEl && weatherEl && timeEl) {
        cityEl.textContent = parts.city || snap.place_name || "当前世界";
        weatherEl.textContent = weatherText;
        timeEl.textContent = parts.time;
        if (sep1) sep1.hidden = !(cityEl.textContent && weatherText);
        if (sep2) sep2.hidden = !(parts.time && (cityEl.textContent || weatherText));
      } else {
        liveText.textContent = parts.fullText;
      }
      const placeNote = snap.place_name && snap.place_name !== parts.city ? `（${snap.place_name}）` : "";
      const srcNote = parts.weatherSourceLabel ? ` · 天气来源：${parts.weatherSourceLabel}` : "";
      let realLocalClock = "";
      if (isFollowMode && typeof Intl !== "undefined") {
        const cityTz = (state.places || []).find((p) => p?.place_id === snap.place_id)?.timezone || "";
        if (cityTz && cityTz !== snap.timezone) realLocalClock = formatLiveClockHHMM(cityTz);
      }
      const followNote = isFollowMode
        ? ` · 作息同频你的时区${realLocalClock ? `（${parts.city || "当地"}真实时刻 ${realLocalClock}）` : "（保留当地风景与天气）"}`
        : "";
      const isGroupScope = state.scope === "group";
      const tip = `${parts.fullText}${placeNote}${srcNote}${followNote}${isGroupScope ? "" : "（点击查看或调整天气同步）"}`;
      if (livePill) {
        livePill.title = tip;
        livePill.classList?.toggle?.("is-clickable", !isGroupScope);
        if (isGroupScope) {
          livePill.removeAttribute?.("role");
          livePill.removeAttribute?.("tabindex");
        } else {
          if (!livePill.getAttribute?.("role")) livePill.setAttribute?.("role", "button");
          if (!livePill.getAttribute?.("tabindex")) livePill.setAttribute?.("tabindex", "0");
        }
      }
      if (timeEl) timeEl.title = tip;
      liveText.title = tip;
    }

    // 顶部精简距离与时差胶囊（完整悬停提示）
    const distPill = document.getElementById("topbar-distance-pill");
    const distText = document.getElementById("topbar-distance-text");
    if (distPill && distText) {
      const isGroup = state.scope === "group";
      const arc = isGroup ? null : snap?.distance_arc;
      const compactLabel = arc?.compact_label || arc?.label;
      const fullLabel = arc?.label || compactLabel;
      distPill.hidden = !compactLabel;
      distPill.classList.toggle("is-live-phone", arc?.source === "reality_phone");
      if (compactLabel) {
        distText.textContent = compactLabel;
        const uw = arc?.user_weather;
        const uTempStr = formatUnifiedTemp(uw?.temperature_c);
        const weatherTip = uw?.condition ? ` · 你那边 ${uw.condition}${uTempStr ? ` ${uTempStr}` : ""}` : "";
        const isFollowTz = arc?.timezone_mode === "follow_user";
        distPill.title =
          arc?.source === "reality_phone"
            ? `${fullLabel}（来自手机实时定位，点击飞往我的位置）${weatherTip}`
            : isFollowTz
              ? `${fullLabel}（同频陪伴模式：保留异地风光与天气，作息时间与你同频）`
              : `${fullLabel}（与你所在城市的真实球面距离与时差）`;
      }
    }

    // 工坊与 ⋯ 菜单展开状态
    const wsBtn = document.getElementById("btn-open-workshop");
    if (wsBtn) {
      wsBtn.setAttribute("aria-expanded", String(Boolean(state.workshopOpen)));
      wsBtn.classList.toggle("is-active", Boolean(state.workshopOpen));
    }
    const overflowBtn = document.getElementById("btn-topbar-overflow");
    if (overflowBtn) {
      overflowBtn.classList.toggle("has-active-item", Boolean(state.workshopOpen));
    }
  }

  destroy() {
    this._ac?.abort?.();
    this._ac = null;
    for (const fn of this._cleanups) { try { fn(); } catch (_) {} }
    this._cleanups = [];
    this._overflowBound = this._linkageBound = false;
    document.getElementById("mc-linkage-popover")?._mcClose?.();
  }
  dispose() { this.destroy(); }
}

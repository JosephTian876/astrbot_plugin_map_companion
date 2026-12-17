/**
 * 陪伴地图 · 纯文字陪伴面板 (Pure-Text Render Tier)
 * ----------------------------------------------------------------------------
 * - 零 MapLibre / WebGL / 瓦片引擎依赖，在低配设备、无 WebGL 浏览器或省流模式下秒开。
 * - 实时展示城市/地点/房间氛围、天气昼夜、私聊距离时差、在途进度、日程、日记/留影与房间清单。
 * - 严格尊重 `scope === "group"` 隐私隔离（群聊不显示距离、时差、共处与个人留影）。
 * - 全语义 CSS Token 排版（0 硬编码 #hex，0 裸 px 圆角，0 直接浏览器存储访问）。
 */

import { resolveTransitModeMeta } from "./mc-icons.js";
import { RENDER_TIER_META } from "./render-tier-manager.js";
import { renderSkyResonanceRibbon } from "./sky-resonance-ribbon.js";

function escHtml(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const STYLE_ID = "mc-text-companion-style";

const PANEL_CSS = `
:root[data-render-tier="text"] #view-map .mc-map-top-controls,
:root[data-render-tier="text"] #view-map .mc-map-fab-stack,
:root[data-render-tier="text"] #mc-map-boot-veil,
:root[data-render-tier="text"] #mobile-sheet,
:root[data-render-tier="text"] #mc-mobile-map-rail,
:root[data-render-tier="text"] #mc-mobile-search-fallback,
:root[data-render-tier="text"] #mc-m-search-fallback,
:root[data-render-tier="text"] .mc-ge-search-shell,
:root[data-render-tier="text"] #hud-travel-eta,
:root[data-render-tier="text"] #mc-mobile-measure-bar {
  display: none !important;
}
:root[data-render-tier="text"] .mc-m-top-stack {
  top: calc(8px + env(safe-area-inset-top, 0px));
  right: calc(12px + env(safe-area-inset-right, 0px));
  z-index: 50;
}
.mc-text-companion-panel {
  position: absolute;
  inset: 0;
  z-index: 48;
  overflow-y: auto;
  padding: 1.5rem 1.25rem 2.25rem;
  background: var(--mc-canvas, var(--t-canvas, Canvas));
  color: var(--mc-text, var(--t-text, CanvasText));
  font-family: var(--mc-font-sans, inherit);
}
.mc-tcp-shell {
  max-width: 52rem;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
.mc-tcp-card {
  background: var(--mc-surface, var(--t-surface, Canvas));
  border: 1px solid var(--mc-line, var(--t-line, ButtonBorder));
  border-radius: var(--mc-radius-panel);
  padding: 1.15rem 1.25rem;
  box-shadow: var(--mc-shadow-sm, var(--t-shadow, none));
}
.mc-tcp-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 0.75rem;
}
.mc-tcp-title {
  margin: 0;
  font-size: 1.25rem;
  line-height: 1.35;
  color: var(--mc-text-strong, var(--t-text-strong, inherit));
  font-family: var(--mc-font-serif, inherit);
}
.mc-tcp-sub {
  margin: 0.25rem 0 0;
  font-size: 0.875rem;
  color: var(--mc-text-soft, var(--t-text-soft, GrayText));
}
.mc-tcp-pills, .mc-tcp-actions, .mc-tcp-tier-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  align-items: center;
}
.mc-tcp-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.22rem 0.65rem;
  border-radius: var(--mc-radius-micro);
  border: 1px solid var(--mc-line, var(--t-line, ButtonBorder));
  background: var(--mc-surface-soft, var(--t-surface-soft, transparent));
  color: var(--mc-text, var(--t-text, inherit));
  font-size: 0.8125rem;
}
.mc-tcp-quote {
  position: relative;
  margin: 0.75rem 0 0;
  padding: 0.65rem 0.85rem 0.65rem 1.25rem;
  background: var(--mc-surface-soft, var(--t-surface-soft, transparent));
  border-radius: var(--mc-radius-control);
  color: var(--mc-text, var(--t-text, inherit));
  font-size: 0.92rem;
  line-height: 1.55;
}
.mc-tcp-quote::before {
  content: "";
  position: absolute;
  left: 0.45rem;
  top: 0.5rem;
  bottom: 0.5rem;
  width: 3px;
  border-radius: var(--mc-radius-pill);
  background: var(--mc-accent, var(--t-accent, Highlight));
  pointer-events: none;
}
.mc-tcp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr));
  gap: 1rem;
}
.mc-tcp-section-title {
  margin: 0 0 0.65rem;
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--mc-text-strong, var(--t-text-strong, inherit));
}
.mc-tcp-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.mc-tcp-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.5rem;
  padding: 0.5rem 0.65rem;
  border-radius: var(--mc-radius-control);
  border: 1px solid var(--mc-line, var(--t-line, ButtonBorder));
  font-size: 0.85rem;
}
.mc-tcp-progress {
  width: 100%;
  height: 0.45rem;
  border-radius: var(--mc-radius-pill);
  background: var(--mc-line, var(--t-line, ButtonBorder));
  overflow: hidden;
  margin: 0.5rem 0;
}
.mc-tcp-progress-bar {
  height: 100%;
  background: var(--mc-accent-solid, var(--t-accent-solid, Highlight));
}
.mc-tcp-tier-btn.is-active {
  background: var(--mc-accent-solid, var(--t-accent-solid, Highlight));
  color: var(--mc-on-solid, var(--t-on-solid, HighlightText));
  border-color: transparent;
}
`;

function ensurePanelStylesheet(doc) {
  if (!doc?.head || doc.getElementById(STYLE_ID)) return;
  const style = doc.createElement("style");
  style.id = STYLE_ID;
  style.textContent = PANEL_CSS;
  doc.head.appendChild(style);
}

const CANVAS_SLOT_IDS = [
  "slot-tier0-canvas",
  "slot-tier1-maplibre",
  "slot-tier2-china",
  "slot-tier3-cesium",
];

export class TextCompanionPanel {
  constructor(app = null, { store = null, apiClient = null, onSwitchTier = null, doc = null } = {}) {
    this.app = app;
    this.store = store;
    this.apiClient = apiClient;
    this.onSwitchTier = onSwitchTier;
    this.doc = doc;
    this.host = null;
    this.el = null;
    this.mounted = false;
    this._summary = null;
    this._lastStateSig = "";
    this._hiddenMapEls = [];
    this._onClick = null;
  }

  _doc() {
    return this.doc || (typeof document !== "undefined" ? document : null);
  }

  mount(hostEl) {
    const doc = this._doc();
    if (!doc || !hostEl) return null;
    ensurePanelStylesheet(doc);
    if (this.mounted && this.host === hostEl && this.el) return this.el;
    this.unmount();
    this.host = hostEl;

    this._hiddenMapEls = [];
    for (const id of CANVAS_SLOT_IDS) {
      const slot = doc.getElementById(id);
      if (slot && !slot.hidden) {
        slot.hidden = true;
        this._hiddenMapEls.push(slot);
      }
    }

    const panel = doc.createElement("section");
    panel.id = "mc-text-companion-panel";
    panel.className = "mc-text-companion-panel";
    panel.setAttribute("aria-label", "纯文字陪伴模式");
    this._onClick = (ev) => this._handleClick(ev);
    panel.addEventListener("click", this._onClick);
    hostEl.appendChild(panel);
    this.el = panel;
    this.mounted = true;
    this.render(this.store?.state || {});
    return panel;
  }

  unmount() {
    if (this.el) {
      if (this._onClick) this.el.removeEventListener("click", this._onClick);
      this.el.remove?.();
    }
    for (const slot of this._hiddenMapEls) {
      slot.hidden = false;
    }
    this._hiddenMapEls = [];
    this.el = null;
    this.host = null;
    this.mounted = false;
    this._read = this._summary = this._lastStateSig = this._rendered = null;
  }

  async refreshSummary() {
    if (!this.apiClient || typeof this.apiClient.getTextSummary !== "function") return null;
    const st = this.store?.state || {};
    const target = this.store?.target;
    const token = this._read = {};
    const live = () => this.mounted && this._read === token && this.store?.target === target;
    this._lastStateSig = this._signature(st);
    try {
      const data = await this.apiClient.getTextSummary({
        scope: st.scope || "private",
        role_id: st.world?.role_id || "",
        world_id: st.world?.world_id || "",
      });
      if (!live()) return null;
      if (!data || typeof data !== "object" || (data.world_id && data.world_id !== st.world?.world_id) ||
          (data.role_id && data.role_id !== st.world?.role_id) || (data.scope && data.scope !== st.scope) ||
          (data.place_id && data.place_id !== st.scene_snapshot?.place_id)) throw new Error("地点已变化。");
      this._summary = data;
      this._loadError = false;
      this.render(this.store?.state || {});
      return data;
    } catch {
      if (live()) {
        this._loadError = true;
        this.render(this.store?.state || {});
      }
      return null;
    }
  }

  _signature(st) {
    const snap = st.scene_snapshot || {};
    return JSON.stringify([st.authEpoch, st.scope, st.world?.role_id, st.world?.world_id, snap.place_id, snap.room_id, snap.status]);
  }

  syncState(state = null) {
    if (!this.mounted) return;
    const st = state || this.store?.state || {};
    const sig = this._signature(st);
    if (sig !== this._lastStateSig) {
      this._lastStateSig = sig;
      this._summary = this._read = null;
      this._loadError = false;
      void this.refreshSummary();
    }
    this.render(st);
  }

  _buildViewModel(state = {}) {
    const sum = this._summary || {};
    const snap = state.scene_snapshot || {};
    const isGroup = String(state.scope || sum.scope || "private").toLowerCase() === "group";
    const weather = snap.weather || sum.weather || {};
    const transit = ["commuting", "in_transit"].includes(snap.status) ? snap.transit || sum.transit : null;

    const currentSpace = state.indoor_spaces?.find(space => space.place_id === snap.place_id &&
      (!snap.indoor_space_id || snap.indoor_space_id === space.space_id));
    const rooms = isGroup ? [] : (currentSpace?.rooms || []).map(room => ({
      room_id: room.room_id, name: room.name,
      is_current: !transit && room.room_id === snap.room_id,
      furniture_count: room.furniture?.length || 0,
    }));
    return {
      isGroup,
      roleName: snap.role_name || sum.role_name || state.world?.role_name || "你的伙伴",
      worldName: state.world?.name || sum.world_name || "陪伴世界",
      placeName: snap.place_name || sum.place_name || "当前地点",
      cityLabel: snap.city || snap.region || sum.city || sum.region || "",
      roomName: snap.status === "commuting" ? "" : (snap.room_name || sum.room_name || ""),
      roomAtmosphere: isGroup ? "" : sum.room_atmosphere || "",
      recentRoomChange: isGroup ? "" : sum.recent_room_change || "",
      localTime: snap.local_time_label || sum.local_time_label || "",
      weatherText: `${weather.condition || "晴朗"} ${Number.isFinite(Number(weather.temperature_c)) ? `${Math.round(Number(weather.temperature_c))}°C` : ""}`.trim(),
      solarPhase: snap.solar_phase || sum.solar_phase || "",
      activity: snap.activity || sum.activity || "休息中",
      statusLine: snap.status_line || sum.status_line || "",
      moodLabel: snap.mood_label || sum.mood_label || "",
      coPresent: isGroup ? false : Boolean(snap.co_present ?? sum.co_present),
      distanceLabel: isGroup ? "" : String(snap.distance_arc?.label || sum.distance_arc?.label || ""),
      pastVisitHint: isGroup ? "" : String(sum.past_visit_hint || ""),
      transit: transit && typeof transit === "object" ? transit : null,
      itinerary: isGroup ? [] : this.app?.itineraryPanel?.view?.legs || sum.itinerary || state.itinerary || [],
      currentSpace,
      recentDiary: !isGroup && Array.isArray(sum.recent_diary) ? sum.recent_diary : [],
      recentAlbum: isGroup ? [] : (Array.isArray(sum.recent_album) ? sum.recent_album : []),
      rooms,
      places: Array.isArray(sum.places) && sum.places.length ? sum.places : (state.places || []),
      activeTier: state.requestedRenderTier || state.renderTier || "text",
    };
  }

  render(state = {}) {
    if (!this.el) return;
    const vm = this._buildViewModel(state);
    const tierBtns = ["full", "flat", "text", "auto"].map((tid) => {
      const active = vm.activeTier === tid || (tid === "text" && vm.activeTier !== "auto" && vm.activeTier !== "full" && vm.activeTier !== "flat");
      const meta = RENDER_TIER_META[tid] || { shortLabel: tid, desc: "" };
      return `<button type="button" class="mc-btn mc-btn-sm mc-tcp-tier-btn${active ? " is-active" : ""}" data-tcp-tier="${escHtml(tid)}" title="${escHtml(meta.desc)}">${escHtml(meta.shortLabel)}</button>`;
    }).join("");

    const transitMeta = vm.transit
      ? resolveTransitModeMeta(vm.transit.active_leg_mode || vm.transit.mode)
      : null;
    const transitHtml = vm.transit
      ? `<section class="mc-tcp-card" aria-label="正在通勤">
          <h3 class="mc-tcp-section-title">${transitMeta.icon} 正在前往 ${escHtml(vm.transit.to_place_name || "下一站")}</h3>
          <div class="mc-tcp-sub">${escHtml(vm.transit.from_place_name || "")} → ${escHtml(vm.transit.to_place_name || "")} · ${escHtml(vm.transit.mode_label || transitMeta.label)} · 预计 ${escHtml(vm.transit.eta_minutes ?? 1)} 分钟</div>
          <div class="mc-tcp-progress"><div class="mc-tcp-progress-bar" style="width:${Math.max(4, Math.min(100, Math.round((Number(vm.transit.progress) || 0) * 100)))}%"></div></div>
          <div class="mc-tcp-actions"><button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-tcp-action="arrive">立即抵达</button></div>
        </section>`
      : "";

    const plan = this.app?.itineraryPanel?.view;
    const linked = plan?.target && plan.target === this.store.target && state.itinerary_version === 1;
    this._plan = linked ? plan : null;
    const itineraryHtml = vm.itinerary.length
      ? '<ul class="mc-tcp-list">' + vm.itinerary.map(item => {
          const name = [item.place_name || item.title, item.room_name].filter(Boolean).map(escHtml).join(" · ");
          const depart = linked && item.status === "planned" && item.id && !this.app.itineraryPanel.failed;
          return '<li class="mc-tcp-item"><span><strong>' + name + '</strong> ' + escHtml(item.scheduled_time || "") +
            '</span>' + (depart ? '<button type="button" class="mc-btn mc-btn-sm" data-tcp-leg="' +
            escHtml(item.id) + '">按计划出发</button>' : "") + '</li>';
        }).join("") + '</ul>'
      : '<p class="mc-tcp-sub">当前没有待出发的安排。</p>';
    this._roomTarget = this.store?.target;
    this._roomSpace = vm.currentSpace;
    const roomsHtml = vm.rooms.length
      ? `<div class="mc-tcp-pills">${vm.rooms.slice(0, 10).map((rm) =>
          `<button type="button" class="mc-btn mc-btn-sm${rm.is_current ? " mc-btn-primary" : ""}" data-tcp-room="${escHtml(rm.room_id)}">${rm.is_current ? "● " : ""}${escHtml(rm.name)}（${escHtml(rm.furniture_count ?? 0)}）</button>`
        ).join("")}</div>`
      : `<p class="mc-tcp-sub">当前地点暂无室内房间平面。</p>`;

    const diaryHtml = vm.recentDiary.length || vm.recentAlbum.length
      ? `<ul class="mc-tcp-list">${vm.recentDiary.slice(0, 4).map((d) => {
          const title = d.title || d.place_name || "足迹";
          const body = String(d.text || d.summary || d.slice_text || "").trim().slice(0, 64);
          const timeTag = d.time_label ? ` · ${escHtml(d.time_label)}` : "";
          return `<li class="mc-tcp-item"><span>✍️ <strong>${escHtml(title)}</strong>${timeTag}${body ? ` — ${escHtml(body)}` : ""}</span></li>`;
        }).join("")}${vm.recentAlbum.slice(0, 3).map((a) =>
          `<li class="mc-tcp-item"><span>📷 <strong>${escHtml(a.place_name || a.city || "留影")}</strong> ${escHtml(String(a.caption || "").slice(0, 42))}</span></li>`
        ).join("")}</ul>`
      : `<p class="mc-tcp-sub">还没有记录下近期日记或留影。</p>`;

    const html = `<div class="mc-tcp-shell">
      ${this._loadError ? '<p class="mc-tcp-sub" role="status">摘要暂时无法更新，请点「刷新动态」重试。</p>' : ""}
      <header class="mc-tcp-card">
        <div class="mc-tcp-head">
          <div>
            <h2 class="mc-tcp-title">${escHtml(vm.roleName)} · ${escHtml(vm.placeName)}${vm.roomName ? `（${escHtml(vm.roomName)}）` : ""}</h2>
            <p class="mc-tcp-sub">${escHtml(vm.worldName)}${vm.cityLabel ? ` · ${escHtml(vm.cityLabel)}` : ""}${vm.localTime ? ` · ${escHtml(vm.localTime)}` : ""}</p>
          </div>
          <div class="mc-tcp-tier-row" role="group" aria-label="渲染档位切换">${tierBtns}</div>
        </div>
        <div class="mc-tcp-pills" style="margin-top:0.75rem;">
          <span class="mc-tcp-pill">🌤️ ${escHtml(vm.weatherText)}</span>
          <span class="mc-tcp-pill">✨ ${escHtml(vm.activity)}</span>
          ${vm.moodLabel ? `<span class="mc-tcp-pill">💭 ${escHtml(vm.moodLabel)}</span>` : ""}
          ${vm.coPresent ? `<span class="mc-tcp-pill">🤝 正在同行</span>` : ""}
          ${vm.distanceLabel ? `<span class="mc-tcp-pill">✈️ ${escHtml(vm.distanceLabel)}</span>` : ""}
          ${vm.pastVisitHint ? `<span class="mc-tcp-pill">🫧 ${escHtml(vm.pastVisitHint)}</span>` : ""}
        </div>
        ${vm.statusLine ? `<p class="mc-tcp-quote">${escHtml(vm.statusLine)}</p>` : ""}
        ${vm.roomAtmosphere ? `<p class="mc-tcp-sub" style="margin-top:0.5rem;">🏡 房间氛围：${escHtml(vm.roomAtmosphere)}</p>` : ""}
        ${vm.recentRoomChange ? `<p class="mc-tcp-sub">🪄 最近改动：${escHtml(vm.recentRoomChange)}</p>` : ""}
        <div class="mc-tcp-actions" style="margin-top:0.85rem;">
          ${vm.isGroup ? "" : `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-tcp-action="join">同行</button>
          <button type="button" class="mc-btn mc-btn-sm" data-tcp-action="observe">旁观</button>`}
          <button type="button" class="mc-btn mc-btn-sm" data-tcp-action="scene">此刻场景</button>
          <button type="button" class="mc-btn mc-btn-sm" data-tcp-action="refresh">刷新动态</button>
        </div>
      </header>
      ${vm.isGroup ? "" : '<div id="mc-tcp-sky-ribbon-slot" class="mc-tcp-sky-ribbon-slot"></div>'}
      ${transitHtml}
      ${vm.isGroup ? "" : `<div class="mc-tcp-grid">
        <section class="mc-tcp-card"><h3 class="mc-tcp-section-title">🗓️ 今日行程</h3>${itineraryHtml}</section>
        <section class="mc-tcp-card"><h3 class="mc-tcp-section-title">🏡 房间动态</h3>${roomsHtml}</section>
      </div>
      <section class="mc-tcp-card"><h3 class="mc-tcp-section-title">📓 近期日记与足迹</h3>${diaryHtml}</section>`}
    </div>`;

    if (html === this._rendered) return;
    this._rendered = html;
    this.el.innerHTML = html;
    if (!vm.isGroup) {
      const ribbonHost = this.el.querySelector?.("#mc-tcp-sky-ribbon-slot");
      if (ribbonHost) {
        renderSkyResonanceRibbon(ribbonHost, state, {
          onOpenQuickChat: (ctx) => this.app?.mobileUx?.bridge?.openQuickChat?.(ctx) || false,
          apiClient: this.apiClient,
          store: this.store,
          onToast: (m, t) => this.app?.ui?.toast?.(m, t),
        });
      }
    }
  }

  _handleClick(ev) {
    const btn = ev.target?.closest?.("button");
    if (!btn || btn.isConnected === false || this._roomTarget !== this.store?.target) return;
    const leg = btn.getAttribute("data-tcp-leg");
    if (leg) {
      this.app.itineraryPanel?.startLeg(leg, this._plan);
      return;
    }
    const tier = btn.getAttribute("data-tcp-tier");
    if (tier) {
      this.onSwitchTier?.(tier);
      return;
    }
    const travelPid = btn.getAttribute("data-tcp-travel");
    if (travelPid) {
      this.app?.startTravel?.(travelPid);
      return;
    }
    const roomId = btn.getAttribute("data-tcp-room");
    if (roomId) {
      if (btn.isConnected && this._roomTarget === this.store?.target &&
          this.store?.state?.scene_snapshot?.place_id === this._roomSpace?.place_id) {
        this.app?.inviteToIndoorRoom?.(roomId, this._roomSpace);
      }
      return;
    }
    const action = btn.getAttribute("data-tcp-action");
    if (action === "join") this.app?.performPresenceAction?.("join");
    else if (action === "observe") this.app?.performPresenceAction?.("observe");
    else if (action === "arrive") this.app?.arriveTravel?.();
    else if (action === "scene") this.app?.switchView?.("scene");
    else if (action === "refresh") {
      this.refreshSummary();
      this.app?.itineraryPanel?.refresh({ silent: false });
    }
  }
}

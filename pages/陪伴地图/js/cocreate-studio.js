/**
 * 陪伴地图 · 共创工作室与零刷新试穿预览条控制器 (cocreate-studio.js)
 * ----------------------------------------------------------------------------
 * - 零裸 HTML 注入 / 零 eval：所有小组件、便签、提案与账本均使用安全 DOM API + textContent 渲染
 * - L1：双人「一起布置」热协作开关、纸感便利贴墙、旅途故事线、时光机一键回滚
 * - L2：白名单 --mc-* 主题试穿预览条（[采纳合并 / 再柔和点 / 取消]，丢弃 0 DB 写入）、绘本粒子、MCBP2 蓝图
 * - L3：A2UI 白名单安全小组件坞与确定性 Trigger-Action 温柔小机关列表
 */

import { apiClient } from "./api-client.js";

export const ALLOWED_FRONTEND_THEME_TOKENS = Object.freeze([
  "--mc-canvas",
  "--mc-surface",
  "--mc-surface-soft",
  "--mc-surface-raised",
  "--mc-surface-sunken",
  "--mc-veil",
  "--mc-veil-strong",
  "--mc-text",
  "--mc-text-strong",
  "--mc-text-soft",
  "--mc-text-faint",
  "--mc-text-invert",
  "--mc-accent",
  "--mc-accent-hover",
  "--mc-accent-quiet",
  "--mc-accent-ink",
  "--mc-accent-solid",
  "--mc-on-solid",
  "--mc-brand",
  "--mc-line",
  "--mc-line-firm",
  "--mc-window-glow",
  "--mc-map-ocean",
  "--mc-sky-dawn",
  "--mc-sky-dusk",
  "--mc-sky-night",
]);

const ALLOWED_TOKEN_SET = new Set(ALLOWED_FRONTEND_THEME_TOKENS);
const CANONICAL_BASE_THEMES = new Set(["dawn", "courtyard", "dusk", "night", "walnut", "contrast"]);
const SAFE_COLOR_RE = /^(?:#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}(?:\s*,\s*(?:0|1|0?\.\d+|1\.0+))?\s*\))$/;

function parseColorRgb(colorStr) {
  const s = String(colorStr || "").trim();
  const h6 = /^#([0-9a-fA-F]{6})$/.exec(s);
  if (h6) {
    return [parseInt(h6[1].slice(0, 2), 16), parseInt(h6[1].slice(2, 4), 16), parseInt(h6[1].slice(4, 6), 16)];
  }
  const h3 = /^#([0-9a-fA-F]{3})$/.exec(s);
  if (h3) {
    return [parseInt(h3[1][0] + h3[1][0], 16), parseInt(h3[1][1] + h3[1][1], 16), parseInt(h3[1][2] + h3[1][2], 16)];
  }
  const rgb = /^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})/.exec(s);
  if (rgb) {
    return [Math.min(255, Number(rgb[1])), Math.min(255, Number(rgb[2])), Math.min(255, Number(rgb[3]))];
  }
  return null;
}

export function applySafeThemeOverlay(overlay, rootEl = typeof document !== "undefined" ? document.documentElement : null) {
  if (!rootEl || !rootEl.style) return 0;
  // Clear previous inline overrides while preserving original host theme baseline across consecutive try-ons
  for (const tok of ALLOWED_FRONTEND_THEME_TOKENS) {
    rootEl.style.removeProperty(tok);
  }
  if (!overlay || typeof overlay !== "object" || overlay.enabled === false) {
    clearSafeThemeOverlay(rootEl);
    return 0;
  }
  const baseTheme = String(overlay.base_theme || "").trim().toLowerCase();
  if (rootEl.dataset && CANONICAL_BASE_THEMES.has(baseTheme)) {
    if (!("mcPreOverlayTheme" in rootEl.dataset)) {
      rootEl.dataset.mcPreOverlayTheme = String(rootEl.dataset.theme || "dawn");
    }
    rootEl.dataset.theme = baseTheme;
  }
  const tokens = overlay.effective_tokens && typeof overlay.effective_tokens === "object"
    ? overlay.effective_tokens
    : overlay.tokens;
  if (!tokens || typeof tokens !== "object") return 0;
  let count = 0;
  const applied = Object.create(null);
  for (const [key, val] of Object.entries(tokens)) {
    if (!ALLOWED_TOKEN_SET.has(key)) continue;
    const clean = String(val || "").trim();
    if (!SAFE_COLOR_RE.test(clean)) continue;
    rootEl.style.setProperty(key, clean);
    applied[key] = clean;
    count += 1;
  }
  // Auto-derive glass veil & crisp border tokens if surface/text overridden without explicit veil/line
  const surfRgb = parseColorRgb(applied["--mc-surface"] || applied["--mc-surface-raised"] || applied["--mc-canvas"]);
  if (surfRgb && applied["--mc-surface"]) {
    if (!applied["--mc-veil"]) {
      rootEl.style.setProperty("--mc-veil", `rgba(${surfRgb[0]}, ${surfRgb[1]}, ${surfRgb[2]}, 0.88)`);
      count += 1;
    }
    if (!applied["--mc-veil-strong"]) {
      rootEl.style.setProperty("--mc-veil-strong", `rgba(${surfRgb[0]}, ${surfRgb[1]}, ${surfRgb[2]}, 0.96)`);
      count += 1;
    }
  }
  const textRgb = parseColorRgb(applied["--mc-text"] || applied["--mc-text-strong"]);
  if (textRgb && applied["--mc-text"]) {
    if (!applied["--mc-line"]) {
      rootEl.style.setProperty("--mc-line", `rgba(${textRgb[0]}, ${textRgb[1]}, ${textRgb[2]}, 0.14)`);
      count += 1;
    }
    if (!applied["--mc-line-firm"]) {
      rootEl.style.setProperty("--mc-line-firm", `rgba(${textRgb[0]}, ${textRgb[1]}, ${textRgb[2]}, 0.24)`);
      count += 1;
    }
  }
  return count;
}

export function clearSafeThemeOverlay(rootEl = typeof document !== "undefined" ? document.documentElement : null) {
  if (!rootEl || !rootEl.style) return;
  for (const tok of ALLOWED_FRONTEND_THEME_TOKENS) {
    rootEl.style.removeProperty(tok);
  }
  if (rootEl.dataset && "mcPreOverlayTheme" in rootEl.dataset) {
    rootEl.dataset.theme = rootEl.dataset.mcPreOverlayTheme;
    delete rootEl.dataset.mcPreOverlayTheme;
  }
}

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== "" && text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

function daysBetweenToday(yyyyMmDd) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(yyyyMmDd || "").trim());
  if (!m) return null;
  const target = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((target.getTime() - today.getTime()) / 86_400_000);
}

export function renderSafeWidgetNode(widget, { onToggleCheck } = {}) {
  if (!widget || typeof widget !== "object" || widget.enabled === false) return null;
  const tile = el("div", "mc-widget-tile");
  tile.dataset.widgetId = String(widget.widget_id || "");
  tile.dataset.widgetType = String(widget.type || "");

  const head = el("div", "mc-widget-tile-head");
  head.appendChild(el("span", "", widget.title || "共创小组件"));
  head.appendChild(el("span", "mc-hint", widget.author === "bot" ? "TA" : "你"));
  tile.appendChild(head);

  const cfg = widget.config && typeof widget.config === "object" ? widget.config : {};
  const wtype = String(widget.type || "");

  if (wtype === "anniversary_plaque") {
    const diff = daysBetweenToday(cfg.target_date);
    const label = diff === null
      ? String(cfg.target_date || "")
      : diff > 0
        ? `还有 ${diff} 天`
        : diff === 0
          ? "就是今天 ✨"
          : `已走过 ${Math.abs(diff)} 天`;
    tile.appendChild(el("div", "mc-widget-countdown", label));
    tile.appendChild(el("div", "mc-hint", `${cfg.target_date || ""} · ${cfg.subtitle || ""}`));
  } else if (wtype === "mood_weather_jar") {
    tile.appendChild(el("div", "mc-sticky-text", `🫙 ${cfg.caption || "晴雨心情玻璃瓶"}`));
  } else if (wtype === "co_checklist_card") {
    const items = Array.isArray(cfg.items) ? cfg.items.slice(0, 6) : [];
    for (const item of items) {
      const row = el("label", `mc-widget-check-row${item.done ? " is-done" : ""}`);
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = Boolean(item.done);
      cb.addEventListener("change", () => onToggleCheck?.(widget.widget_id, item.id, cb.checked));
      row.appendChild(cb);
      row.appendChild(el("span", "", item.text || ""));
      tile.appendChild(row);
    }
  } else if (wtype === "vinyl_playlist_shelf") {
    const tracks = Array.isArray(cfg.tracks) ? cfg.tracks.slice(0, 4) : [];
    for (const tr of tracks) {
      tile.appendChild(el("div", "mc-hint", `💿 ${tr.title || ""}${tr.artist ? ` · ${tr.artist}` : ""}`));
    }
  } else if (wtype === "desk_plant_pet") {
    const iconMap = { monstera: "🪴", succulent: "🌵", bonsai: "🌳", cat: "🐱", shiba: "🐕" };
    const ico = iconMap[cfg.species] || "🪴";
    tile.appendChild(el("div", "mc-sticky-text", `${ico} ${cfg.name || "窗台伙伴"} · Lv.${cfg.stage || 1}`));
    if (cfg.care_note) tile.appendChild(el("div", "mc-hint", cfg.care_note));
  } else {
    return null;
  }
  return tile;
}

export class CoCreateStudioController {
  constructor(app, store = null, client = apiClient) {
    this.app = app;
    this.store = store;
    this._api = client || apiClient;
    this.isOpen = false;
    this.activeTab = "l1";
    this.overview = null;
    this.activeProposal = null;
    this._ephemeralThemePatch = null;
    this._mounted = false;
    this._drawerEl = null;
    this._tryonEl = null;
    this._dockEl = null;
    this._particlesEl = null;
  }

  mount() {
    if (this._mounted || typeof document === "undefined") return;
    this._mounted = true;

    const appRoot = document.getElementById("mc-app") || document.body;

    // 1. Frosted-glass zero-reload Try-On Preview Bar
    const tryon = el("div", "mc-tryon-bar");
    tryon.id = "mc-cocreate-tryon-bar";
    tryon.setAttribute("role", "region");
    tryon.setAttribute("aria-label", "共创试穿预览条");
    appRoot.appendChild(tryon);
    this._tryonEl = tryon;

    // 2. Co-Creation Studio Drawer
    const drawer = el("aside", "mc-cocreate-drawer");
    drawer.id = "mc-cocreate-drawer";
    drawer.setAttribute("aria-label", "地图共创工作室");
    appRoot.appendChild(drawer);
    this._drawerEl = drawer;

    // 3. Safe Widget Dock (sidebar/corner)
    const dock = el("div", "mc-widget-dock");
    dock.id = "mc-cocreate-widget-dock";
    appRoot.appendChild(dock);
    this._dockEl = dock;

    // 4. Atmosphere Particles Layer
    const particles = el("div", "mc-particles-layer");
    particles.id = "mc-cocreate-particles-layer";
    particles.setAttribute("aria-hidden", "true");
    appRoot.appendChild(particles);
    this._particlesEl = particles;

    // Auto-check hash deep-link `#cocreate-proposal=<id>`
    this.refresh({ silent: true }).then(() => this._checkProposalDeepLink()).catch(() => {});
  }

  _checkProposalDeepLink() {
    if (typeof window === "undefined") return;
    const hash = String(window.location?.hash || "");
    const m = /cocreate-proposal=([a-zA-Z0-9_-]+)/.exec(hash);
    if (!m) return;
    const pid = m[1];
    const proposals = this.overview?.proposals || [];
    const hit = proposals.find((p) => p.proposal_id === pid);
    if (hit) this.enterTryOn(hit);
  }

  _syncBodyLayoutClasses() {
    if (typeof document === "undefined" || !document.body?.classList) return;
    if (this.isOpen) document.body.classList.add("mc-cocreate-drawer-open");
    else document.body.classList.remove("mc-cocreate-drawer-open");
    const rootStyle = document.documentElement?.style;
    if (this.activeProposal) {
      document.body.classList.add("mc-tryon-active");
      const measure = () => {
        if (!this._tryonEl || typeof this._tryonEl.getBoundingClientRect !== "function") return;
        const h = Math.ceil(this._tryonEl.getBoundingClientRect().height || 0);
        if (h >= 36 && rootStyle?.setProperty) rootStyle.setProperty("--mc-tryon-bar-h", `${h}px`);
      };
      measure();
      if (typeof requestAnimationFrame === "function") requestAnimationFrame(measure);
      if (!this._tryonResizeObserver && this._tryonEl && typeof ResizeObserver === "function") {
        this._tryonResizeObserver = new ResizeObserver(measure);
        this._tryonResizeObserver.observe(this._tryonEl);
      }
    } else {
      document.body.classList.remove("mc-tryon-active");
      this._tryonResizeObserver?.disconnect?.();
      this._tryonResizeObserver = null;
      rootStyle?.removeProperty?.("--mc-tryon-bar-h");
    }
  }

  async open(tab = null) {
    this.mount();
    if (tab) this.activeTab = tab;
    this.isOpen = true;
    this._drawerEl?.classList.add("is-open");
    this._syncBodyLayoutClasses();
    await this.refresh({ silent: true });
    this.renderDrawer();
  }

  close() {
    this.isOpen = false;
    this._drawerEl?.classList.remove("is-open");
    this._syncBodyLayoutClasses();
  }

  toggle() {
    if (this.isOpen) this.close();
    else this.open();
  }

  async refresh({ silent = false } = {}) {
    try {
      const scope = this.store?.state?.scope || this.app?.store?.state?.scope || "private";
      const data = await this._api.get("cocreate/state", { scope });
      this.overview = data;
      if (!this.activeProposal) {
        this._syncLiveVisuals(data?.state);
      }
      this.renderWidgetDock();
      if (this.isOpen) this.renderDrawer();
      const pending = Array.isArray(data?.proposals) ? data.proposals : [];
      if (pending.length && !this.activeProposal && scope !== "group") {
        this.enterTryOn(pending[0]);
      }
      return data;
    } catch (err) {
      if (!silent) this.app?.ui?.toast?.(err?.message || "加载共创状态失败", "warn");
      return null;
    }
  }

  _syncLiveVisuals(state) {
    if (!state || typeof state !== "object") return;
    if (state.theme_overlay && state.theme_overlay.enabled) {
      applySafeThemeOverlay(state.theme_overlay);
    } else {
      clearSafeThemeOverlay();
    }
    this._renderParticles(state.atmosphere);
  }

  _renderParticles(atmo) {
    if (!this._particlesEl) return;
    this._particlesEl.textContent = "";
    const kind = String(atmo?.particles || "none");
    if (kind === "none") return;
    const density = Math.max(0.1, Math.min(1.0, Number(atmo?.particle_density ?? 0.45)));
    const count = Math.max(4, Math.min(20, Math.round(density * 18)));
    for (let i = 0; i < count; i += 1) {
      const dot = el("span", "mc-particle-dot");
      dot.style.left = `${((i * 37 + 11) % 94) + 3}%`;
      dot.style.animationDelay = `${(i * 0.7) % 8}s`;
      dot.style.animationDuration = `${7 + (i % 5)}s`;
      this._particlesEl.appendChild(dot);
    }
  }

  enterTryOn(proposal) {
    if (!proposal || typeof proposal !== "object") return;
    this.mount();
    this.activeProposal = proposal;
    this._ephemeralThemePatch = null;
    const previewState = proposal.preview_state || {};
    this._syncLiveVisuals(previewState);
    this.renderTryOnBar();
    this._syncBodyLayoutClasses();
  }

  exitTryOn({ restore = true } = {}) {
    this.activeProposal = null;
    this._ephemeralThemePatch = null;
    this._tryonEl?.classList.remove("is-visible");
    this._syncBodyLayoutClasses();
    if (restore) {
      this._syncLiveVisuals(this.overview?.state || {});
    }
  }

  renderTryOnBar() {
    if (!this._tryonEl) return;
    this._tryonEl.textContent = "";
    const prop = this.activeProposal;
    if (!prop) {
      this._tryonEl.classList.remove("is-visible");
      return;
    }

    this._tryonEl.appendChild(el("span", "mc-tryon-dot"));
    const copy = el("div", "mc-tryon-copy");
    copy.appendChild(el("div", "mc-tryon-title", `试穿预览中 · ${prop.title || "地图共创提案"}`));
    const baseSub = String(prop.summary || prop.narration || "尚未写入数据库");
    const wcagMin = prop.wcag?.wcag_min_ratio && !baseSub.includes("WCAG")
      ? ` · WCAG ${prop.wcag.wcag_min_ratio}:1`
      : "";
    copy.appendChild(el("div", "mc-tryon-sub", `${baseSub}${wcagMin}`));
    this._tryonEl.appendChild(copy);

    const actions = el("div", "mc-tryon-actions");
    const btnApprove = el("button", "mc-cocreate-btn is-primary", "采纳合并");
    btnApprove.type = "button";
    btnApprove.addEventListener("click", () => this.approveActiveProposal());

    const btnSoften = el("button", "mc-cocreate-btn", "再柔和点");
    btnSoften.type = "button";
    btnSoften.addEventListener("click", () => this.softenActiveProposal());

    const btnCancel = el("button", "mc-cocreate-btn is-quiet", "取消");
    btnCancel.type = "button";
    btnCancel.addEventListener("click", () => this.rejectActiveProposal());

    actions.appendChild(btnApprove);
    if (prop.domain === "theme" || prop.domain === "bundle") {
      actions.appendChild(btnSoften);
    }
    actions.appendChild(btnCancel);
    this._tryonEl.appendChild(actions);
    this._tryonEl.classList.add("is-visible");
  }

  async softenActiveProposal() {
    const prop = this.activeProposal;
    if (!prop) return;
    const baseOverlay = this._ephemeralThemePatch || prop.preview_state?.theme_overlay || prop.patch?.theme || prop.patch;
    if (!baseOverlay || typeof baseOverlay !== "object") return;
    try {
      const res = await this._api.post("cocreate/preview", {
        domain: "theme",
        patch: { ...baseOverlay, soften: true },
      });
      const nextOverlay = res?.preview_state?.theme_overlay;
      if (nextOverlay) {
        this._ephemeralThemePatch = nextOverlay;
        applySafeThemeOverlay(nextOverlay);
        this.app?.ui?.toast?.(`已柔和化预览（WCAG ${nextOverlay.wcag_min_ratio}:1，未写库）`, "info", 2600);
      }
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "柔化预览失败", "warn");
    }
  }

  async _runAction(fn, fallbackMsg = "共创操作失败，请稍后重试") {
    try {
      return await fn();
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || fallbackMsg, "warn");
      return null;
    }
  }

  async approveActiveProposal() {
    const prop = this.activeProposal;
    if (!prop) return;
    try {
      if (this._ephemeralThemePatch && (prop.domain === "theme" || prop.domain === "bundle")) {
        // User softened or previewed a theme (standalone or inside bundle) -> commit merged overlay cleanly
        const commitDomain = prop.domain === "bundle" ? "bundle" : "theme";
        const commitPatch = prop.domain === "bundle"
          ? { ...(prop.patch && typeof prop.patch === "object" ? prop.patch : {}), theme: this._ephemeralThemePatch }
          : this._ephemeralThemePatch;
        await this._api.post("cocreate/draft", {
          domain: commitDomain,
          patch: commitPatch,
          base_rev: prop.base_rev ?? this.overview?.rev,
          actor: "user",
          user_approved: true,
        });
        if (prop.proposal_id) {
          await this._api.post("cocreate/proposals/decide", {
            proposal_id: prop.proposal_id,
            decision: "reject",
          });
        }
      } else if (prop.proposal_id) {
        await this._api.post("cocreate/proposals/decide", {
          proposal_id: prop.proposal_id,
          decision: "approve",
          expected_rev: prop.base_rev,
        });
      }
      this.exitTryOn({ restore: false });
      this.app?.ui?.toast?.(`已采纳「${prop.title || "共创提案"}」并写入时光机账本`, "ok", 3200);
      await this.refresh({ silent: true });
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "采纳提案失败", "warn");
    }
  }

  async rejectActiveProposal() {
    const prop = this.activeProposal;
    if (!prop) {
      this.exitTryOn({ restore: true });
      return;
    }
    this.exitTryOn({ restore: true });
    if (!prop.proposal_id) {
      this.app?.ui?.toast?.("已取消试穿预览，原世界零改动", "info", 2400);
      return;
    }
    try {
      await this._api.post("cocreate/proposals/decide", {
        proposal_id: prop.proposal_id,
        decision: "reject",
      });
      this.app?.ui?.toast?.("已取消试穿预览，原世界零改动", "info", 2400);
      await this.refresh({ silent: true });
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "取消提案失败", "warn");
    }
  }

  handleSseEvent(type, payload) {
    if (type === "cocreate_proposal_created" && payload?.proposal) {
      this.enterTryOn(payload.proposal);
      if (this.isOpen) this.refresh({ silent: true });
      return;
    }
    if (type === "cocreate_proposal_decided") {
      if (this.activeProposal?.proposal_id === payload?.proposal_id) {
        this.exitTryOn({ restore: payload?.decision !== "approved" });
      }
      this.refresh({ silent: true });
      return;
    }
    if (type === "cocreate_scene_delta" || type === "cocreate_session_changed") {
      this.refresh({ silent: true });
      return;
    }
    if (type === "cocreate_rule_fired" && Array.isArray(payload?.fired) && payload.fired.length) {
      const first = payload.fired[0];
      this.app?.ui?.toast?.(`✨ 温柔小机关「${first.name || ""}」已轻声触发`, "info", 3200);
    }
  }

  renderWidgetDock() {
    if (!this._dockEl) return;
    this._dockEl.textContent = "";
    const widgets = Array.isArray(this.overview?.state?.widgets) ? this.overview.state.widgets : [];
    for (const w of widgets.slice(0, 4)) {
      const node = renderSafeWidgetNode(w, {
        onToggleCheck: (widgetId, itemId, done) =>
          this._runAction(async () => {
            await this._api.post("cocreate/draft", {
              domain: "widget",
              patch: { op: "toggle_checklist_item", widget_id: widgetId, item_id: itemId, done },
              actor: "user",
            });
            await this.refresh({ silent: true });
          }, "更新清单状态失败"),
      });
      if (node) this._dockEl.appendChild(node);
    }
  }

  renderDrawer() {
    if (!this._drawerEl) return;
    this._drawerEl.textContent = "";
    const ov = this.overview || { rev: 1, state: {}, proposals: [], ledger: [], session_active: false };
    const st = ov.state || {};

    const head = el("div", "mc-cocreate-head");
    head.appendChild(el("h3", "mc-cocreate-heading", `✨ 地图共创工作室 · rev.${ov.rev || 1}`));
    const closeBtn = el("button", "mc-cocreate-btn is-quiet", "✕");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => this.close());
    head.appendChild(closeBtn);
    this._drawerEl.appendChild(head);

    const tabs = el("div", "mc-cocreate-tabs");
    const tabDefs = [
      ["l1", "L1 实时共创"],
      ["l2", "L2 主题氛围"],
      ["l3", "L3 积木机关"],
      ["mcp", "MCP & 账本"],
    ];
    for (const [id, label] of tabDefs) {
      const btn = el("button", `mc-cocreate-tab${this.activeTab === id ? " is-active" : ""}`, label);
      btn.type = "button";
      btn.addEventListener("click", () => {
        this.activeTab = id;
        this.renderDrawer();
      });
      tabs.appendChild(btn);
    }
    this._drawerEl.appendChild(tabs);

    const body = el("div", "mc-cocreate-body");
    if (this.activeTab === "l1") this._renderTabL1(body, ov, st);
    else if (this.activeTab === "l2") this._renderTabL2(body, st);
    else if (this.activeTab === "l3") this._renderTabL3(body, st);
    else this._renderTabMcpAndLedger(body, ov);
    this._drawerEl.appendChild(body);
  }

  _renderTabL1(body, ov, st) {
    // Active 5-minute live co-build session switch
    const cardSession = el("div", "mc-cocreate-card");
    const title = el("div", "mc-cocreate-card-title");
    title.appendChild(el("span", "", "🤝 双人热协作模式"));
    const pill = el(
      "button",
      `mc-cocreate-session-pill${ov.session_active ? " is-live" : ""}`,
      ov.session_active ? "● 一起布置中（5 分钟）" : "✨ 开启「一起布置」"
    );
    pill.type = "button";
    pill.addEventListener("click", () =>
      this._runAction(async () => {
        await this._api.post("cocreate/session", { active: !ov.session_active, ttl_seconds: 300 });
        await this.refresh({ silent: true });
      }, "切换双人热协作模式失败")
    );
    title.appendChild(pill);
    cardSession.appendChild(title);
    cardSession.appendChild(el("div", "mc-hint", "开启后 5 分钟内，你和伙伴可丝滑双向实时布置房间并彼此看见署名高亮。"));
    body.appendChild(cardSession);

    // Sticky notes wall
    const cardNotes = el("div", "mc-cocreate-card");
    cardNotes.appendChild(el("div", "mc-cocreate-card-title", `🗒️ 纸感便利贴墙（${(st.sticky_notes || []).length}）`));
    const row = el("div", "mc-cocreate-row");
    const inp = el("input", "mc-cocreate-input");
    inp.type = "text";
    inp.placeholder = "留一张纸感小便签给 TA…";
    const addBtn = el("button", "mc-cocreate-btn is-primary", "贴上");
    addBtn.type = "button";
    addBtn.addEventListener("click", () =>
      this._runAction(async () => {
        const txt = inp.value.trim();
        if (!txt) return;
        await this._api.post("cocreate/draft", {
          domain: "sticky_note",
          patch: { op: "add", text: txt, color_tone: "warm", anchor: "desk" },
          actor: "user",
        });
        inp.value = "";
        await this.refresh({ silent: true });
      }, "贴上便利贴失败")
    );
    row.appendChild(inp);
    row.appendChild(addBtn);
    cardNotes.appendChild(row);

    const grid = el("div", "mc-sticky-grid");
    for (const note of (st.sticky_notes || []).slice(0, 8)) {
      const box = el("div", "mc-sticky-item");
      box.dataset.tone = note.color_tone || "warm";
      box.appendChild(el("div", "mc-sticky-text", note.text || ""));
      const meta = el("div", "mc-sticky-meta");
      meta.appendChild(el("span", "", `${note.author === "bot" ? "TA" : "你"} · ${note.anchor || "桌角"}`));
      const rm = el("button", "mc-cocreate-btn is-quiet", "撕下");
      rm.type = "button";
      rm.addEventListener("click", () =>
        this._runAction(async () => {
          await this._api.post("cocreate/draft", {
            domain: "sticky_note",
            patch: { op: "remove", note_id: note.note_id },
            actor: "user",
          });
          await this.refresh({ silent: true });
        }, "撕下便利贴失败")
      );
      meta.appendChild(rm);
      box.appendChild(meta);
      grid.appendChild(box);
    }
    cardNotes.appendChild(grid);
    body.appendChild(cardNotes);
  }

  _renderTabL2(body, st) {
    const cardTheme = el("div", "mc-cocreate-card");
    cardTheme.appendChild(el("div", "mc-cocreate-card-title", "🎨 声明式主题试穿与氛围（WCAG AA 自动保底）"));
    const curOv = st.theme_overlay || {};
    cardTheme.appendChild(el("div", "mc-hint", curOv.name ? `当前主题：${curOv.name}（最低对比度 ${curOv.wcag_min_ratio || "4.5"}:1）` : "当前使用官方默认纸感主题"));

    const row = el("div", "mc-cocreate-row");
    const presets = [
      ["梅雨青瓷", { name: "梅雨青瓷", base_theme: "courtyard", tokens: { "--mc-canvas": "#eef3f4", "--mc-accent": "#c86d3b", "--mc-window-glow": "#ffbe6b" } }],
      ["奶油蜜桃", { name: "奶油蜜桃", base_theme: "dusk", tokens: { "--mc-canvas": "#f8f0ea", "--mc-accent": "#b85d48", "--mc-window-glow": "#ffd08a" } }],
      ["星夜书房", { name: "星夜书房", base_theme: "night", tokens: { "--mc-canvas": "#111827", "--mc-accent": "#8bc5f8", "--mc-window-glow": "#ffe08c" } }],
    ];
    for (const [lbl, patch] of presets) {
      const btn = el("button", "mc-cocreate-btn", `试穿·${lbl}`);
      btn.type = "button";
      btn.addEventListener("click", () =>
        this._runAction(async () => {
          const res = await this._api.post("cocreate/preview", { domain: "theme", patch });
          this.enterTryOn({
            proposal_id: "",
            domain: "theme",
            base_rev: this.overview?.rev || 1,
            title: lbl,
            summary: (res?.diff_summary || []).join("；"),
            patch,
            preview_state: res?.preview_state || {},
            wcag: res?.wcag || {},
          });
          this._ephemeralThemePatch = res?.preview_state?.theme_overlay || patch;
        }, "试穿主题预览失败")
      );
      row.appendChild(btn);
    }
    const resetBtn = el("button", "mc-cocreate-btn is-quiet", "还原默认");
    resetBtn.type = "button";
    resetBtn.addEventListener("click", () =>
      this._runAction(async () => {
        await this._api.post("cocreate/draft", { domain: "theme", patch: { reset: true }, actor: "user" });
        await this.refresh({ silent: true });
      }, "还原默认主题失败")
    );
    row.appendChild(resetBtn);
    cardTheme.appendChild(row);
    body.appendChild(cardTheme);

    // MCBP2 blueprint card
    const cardBp = el("div", "mc-cocreate-card");
    cardBp.appendChild(el("div", "mc-cocreate-card-title", "📦 MCBP2 共创蓝图码（一键导出/导入）"));
    const bpRow = el("div", "mc-cocreate-row");
    const bpInput = el("input", "mc-cocreate-input");
    bpInput.placeholder = "粘贴 MCBP2:... 蓝图码";
    const expBtn = el("button", "mc-cocreate-btn", "导出蓝图");
    expBtn.type = "button";
    expBtn.addEventListener("click", () =>
      this._runAction(async () => {
        const res = await this._api.get("cocreate/blueprint/export");
        bpInput.value = res?.blueprint || "";
        this.app?.ui?.toast?.(`已生成 MCBP2 蓝图（${res?.length || 0} 字符）`, "ok", 2600);
      }, "导出 MCBP2 蓝图失败")
    );
    const impBtn = el("button", "mc-cocreate-btn is-primary", "导入");
    impBtn.type = "button";
    impBtn.addEventListener("click", () =>
      this._runAction(async () => {
        if (!bpInput.value.trim()) return;
        await this._api.post("cocreate/blueprint/import", { blueprint: bpInput.value.trim() });
        this.app?.ui?.toast?.("已校验并导入 MCBP2 蓝图", "ok", 2600);
        await this.refresh({ silent: true });
      }, "导入 MCBP2 蓝图失败")
    );
    bpRow.appendChild(bpInput);
    bpRow.appendChild(expBtn);
    bpRow.appendChild(impBtn);
    cardBp.appendChild(bpRow);
    body.appendChild(cardBp);
  }

  _renderTabL3(body, st) {
    const cardW = el("div", "mc-cocreate-card");
    cardW.appendChild(el("div", "mc-cocreate-card-title", `🧩 白名单安全小组件（${(st.widgets || []).length}/8）`));
    const quickRow = el("div", "mc-cocreate-row");
    const addPlant = el("button", "mc-cocreate-btn", "+ 窗台龟背竹");
    addPlant.type = "button";
    addPlant.addEventListener("click", () =>
      this._runAction(async () => {
        await this._api.post("cocreate/draft", {
          domain: "widget",
          patch: { op: "upsert", widget: { type: "desk_plant_pet", title: "窗台小绿植", config: { species: "monstera", name: "小龟背竹", stage: 2 } } },
          actor: "user",
        });
        await this.refresh({ silent: true });
      }, "添加窗台绿植小组件失败")
    );
    const addJar = el("button", "mc-cocreate-btn", "+ 晴雨心情瓶");
    addJar.type = "button";
    addJar.addEventListener("click", () =>
      this._runAction(async () => {
        await this._api.post("cocreate/draft", {
          domain: "widget",
          patch: { op: "upsert", widget: { type: "mood_weather_jar", title: "晴雨玻璃瓶", config: { caption: "收集每一份晴朗与细雨" } } },
          actor: "user",
        });
        await this.refresh({ silent: true });
      }, "添加晴雨心情瓶小组件失败")
    );
    quickRow.appendChild(addPlant);
    quickRow.appendChild(addJar);
    cardW.appendChild(quickRow);
    for (const w of st.widgets || []) {
      const row = el("div", "mc-ledger-row");
      row.appendChild(el("span", "", `${w.title}（${w.type}）`));
      const rm = el("button", "mc-cocreate-btn is-quiet", "移除");
      rm.type = "button";
      rm.addEventListener("click", () =>
        this._runAction(async () => {
          await this._api.post("cocreate/draft", { domain: "widget", patch: { op: "remove", widget_id: w.widget_id }, actor: "user" });
          await this.refresh({ silent: true });
        }, "移除小组件失败")
      );
      row.appendChild(rm);
      cardW.appendChild(row);
    }
    body.appendChild(cardW);

    const cardR = el("div", "mc-cocreate-card");
    cardR.appendChild(el("div", "mc-cocreate-card-title", `⚙️ 温柔小机关（${(st.rules || []).length}/12 · 冷却>=30分）`));
    for (const r of st.rules || []) {
      const row = el("div", "mc-ledger-row");
      row.appendChild(el("span", "", `${r.enabled ? "●" : "○"} ${r.name}（${r.cooldown_minutes}m）`));
      const tog = el("button", "mc-cocreate-btn is-quiet", r.enabled ? "暂停" : "启用");
      tog.type = "button";
      tog.addEventListener("click", () =>
        this._runAction(async () => {
          await this._api.post("cocreate/draft", { domain: "rule", patch: { op: "toggle", rule_id: r.rule_id, enabled: !r.enabled }, actor: "user" });
          await this.refresh({ silent: true });
        }, "切换温柔小机关状态失败")
      );
      row.appendChild(tog);
      cardR.appendChild(row);
    }
    if (!(st.rules || []).length) {
      cardR.appendChild(el("div", "mc-hint", "对伙伴说「以后我这边下雨且你在书房时，自动开暖灯放细雨声并留便签」即可共创规则！"));
    }
    body.appendChild(cardR);
  }

  _renderTabMcpAndLedger(body, ov) {
    // Time-Machine Ledger
    const cardLed = el("div", "mc-cocreate-card");
    cardLed.appendChild(el("div", "mc-cocreate-card-title", "🕰️ 全域时光机账本（一键无损回滚）"));
    for (const entry of (ov.ledger || []).slice(0, 10)) {
      const row = el("div", "mc-ledger-row");
      row.appendChild(el("span", "", `rev.${entry.rev} · ${entry.summary}`));
      const rb = el("button", "mc-cocreate-btn is-quiet", "回滚至此");
      rb.type = "button";
      rb.addEventListener("click", () =>
        this._runAction(async () => {
          await this._api.post("cocreate/rollback", { target_rev: entry.rev });
          this.app?.ui?.toast?.(`已无损回滚至 rev.${entry.rev}`, "ok", 2600);
          await this.refresh({ silent: true });
        }, "时光机回滚失败")
      );
      row.appendChild(rb);
      cardLed.appendChild(row);
    }
    if (!(ov.ledger || []).length) {
      cardLed.appendChild(el("div", "mc-hint", "暂无历史变更记录；每次共创都会自动留存无损回滚快照。"));
    }
    body.appendChild(cardLed);

    // Optional External MCP Card
    const cardMcp = el("div", "mc-cocreate-card");
    cardMcp.appendChild(el("div", "mc-cocreate-card-title", `🔌 对外 Stateless MCP 端点（${ov.mcp_enabled ? "已开启" : "默认关闭"}）`));
    cardMcp.appendChild(el("div", "mc-hint", "供 Claude Desktop / IDE / DSH 等外部客户端通过 Bearer Token 接入 POST /mcp（纯 Python 零 mcp SDK 依赖）。请勿在 AstrBot 自身 mcp_server.json 回连本端点！"));
    const btnMcp = el("button", `mc-cocreate-btn${ov.mcp_enabled ? "" : " is-primary"}`, ov.mcp_enabled ? "关闭对外 MCP" : "一键开启对外 MCP");
    btnMcp.type = "button";
    btnMcp.addEventListener("click", () =>
      this._runAction(async () => {
        await this._api.updateSettings({ enable_mcp_server: !ov.mcp_enabled });
        await this.refresh({ silent: true });
      }, "切换对外 MCP 状态失败")
    );
    cardMcp.appendChild(btnMcp);
    body.appendChild(cardMcp);
  }
}

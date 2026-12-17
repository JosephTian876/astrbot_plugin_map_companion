/**
 * 陪伴地图 · 共创工作室与零刷新试穿预览条控制器 (cocreate-studio.js)
 * ----------------------------------------------------------------------------
 * - 零裸 HTML 注入 / 零 eval：所有小组件、便签、提案与账本均使用安全 DOM API + textContent 渲染
 * - L1：双人「一起布置」热协作开关、纸感便利贴墙、旅途故事线、时光机一键回滚
 * - L2：白名单 --mc-* 主题试穿预览条（[采纳合并 / 再柔和点 / 取消]，丢弃 0 DB 写入）、绘本粒子、MCBP2 蓝图
 * - L3：A2UI 白名单安全小组件坞与确定性 Trigger-Action 温柔小机关列表
 */

import { apiClient } from "./api-client.js";
import { reviewBlueprint } from "./blueprint-review.js";
import { describe, reviewDialog } from "./review-dialog.js";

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
const DARK_BASE_THEMES = new Set(["night", "walnut"]);
const SAFE_COLOR_RE = /^(?:#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}(?:\s*,\s*(?:0|1|0?\.\d+|1\.0+))?\s*\))$/;
export const COCREATE_OVERLAY_STYLE_ID = "mc-cocreate-overlay-style";

const _inlineOverlayState = new WeakMap();

function canUseIsolatedStyleOverlay(rootEl) {
  return Boolean(
    typeof document !== "undefined" &&
      document.head &&
      typeof document.createElement === "function" &&
      typeof document.head.appendChild === "function" &&
      rootEl === document.documentElement
  );
}

function removeOverlayStyleSheet() {
  if (typeof document === "undefined") return;
  const existing = document.getElementById?.(COCREATE_OVERLAY_STYLE_ID);
  if (existing) {
    if (typeof existing.remove === "function") existing.remove();
    else existing.parentNode?.removeChild?.(existing);
  }
}

function writeOverlayStyleSheet(appliedMap) {
  if (typeof document === "undefined" || !document.head) return false;
  const entries = Object.entries(appliedMap || {});
  if (!entries.length) {
    removeOverlayStyleSheet();
    return false;
  }
  let styleEl = document.getElementById?.(COCREATE_OVERLAY_STYLE_ID);
  if (!styleEl) {
    styleEl = document.createElement("style");
    styleEl.id = COCREATE_OVERLAY_STYLE_ID;
    document.head.appendChild(styleEl);
  }
  const decls = entries.map(([k, v]) => `${k}: ${v} !important;`).join(" ");
  styleEl.textContent = `:root[data-mc-overlay-active="true"] { ${decls} }`;
  return true;
}

function restoreInlineOverlayTokens(rootEl) {
  const rec = _inlineOverlayState.get(rootEl);
  if (!rec || !rootEl?.style) return;
  for (const key of rec.written) {
    if (rec.savedHost.has(key)) rootEl.style.setProperty(key, rec.savedHost.get(key));
    else rootEl.style.removeProperty(key);
  }
  _inlineOverlayState.delete(rootEl);
}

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
  if (!overlay || typeof overlay !== "object" || overlay.enabled === false) {
    if (rootEl.dataset?.mcOverlayActive === "true") clearSafeThemeOverlay(rootEl);
    return 0;
  }

  const tokens = overlay.effective_tokens && typeof overlay.effective_tokens === "object"
    ? overlay.effective_tokens
    : overlay.tokens;
  const applied = Object.create(null);
  let count = 0;
  if (tokens && typeof tokens === "object") {
    for (const [key, val] of Object.entries(tokens)) {
      if (!ALLOWED_TOKEN_SET.has(key)) continue;
      const clean = String(val || "").trim();
      if (!SAFE_COLOR_RE.test(clean)) continue;
      applied[key] = clean;
      count += 1;
    }
  }

  // Auto-derive glass veil & crisp border tokens if surface/text overridden without explicit veil/line
  const surfRgb = parseColorRgb(applied["--mc-surface"] || applied["--mc-surface-raised"] || applied["--mc-canvas"]);
  if (surfRgb && applied["--mc-surface"]) {
    if (!applied["--mc-veil"]) {
      applied["--mc-veil"] = `rgba(${surfRgb[0]}, ${surfRgb[1]}, ${surfRgb[2]}, 0.88)`;
      count += 1;
    }
    if (!applied["--mc-veil-strong"]) {
      applied["--mc-veil-strong"] = `rgba(${surfRgb[0]}, ${surfRgb[1]}, ${surfRgb[2]}, 0.96)`;
      count += 1;
    }
  }
  const textRgb = parseColorRgb(applied["--mc-text"] || applied["--mc-text-strong"]);
  if (textRgb && applied["--mc-text"]) {
    if (!applied["--mc-line"]) {
      applied["--mc-line"] = `rgba(${textRgb[0]}, ${textRgb[1]}, ${textRgb[2]}, 0.14)`;
      count += 1;
    }
    if (!applied["--mc-line-firm"]) {
      applied["--mc-line-firm"] = `rgba(${textRgb[0]}, ${textRgb[1]}, ${textRgb[2]}, 0.24)`;
      count += 1;
    }
  }

  const baseTheme = String(overlay.base_theme || "").trim().toLowerCase();
  const hasBase = Boolean(rootEl.dataset && CANONICAL_BASE_THEMES.has(baseTheme));
  if (!hasBase && count === 0) {
    if (rootEl.dataset?.mcOverlayActive === "true") clearSafeThemeOverlay(rootEl);
    return 0;
  }

  try {
    if (hasBase) {
      if (!("mcPreOverlayTheme" in rootEl.dataset)) {
        rootEl.dataset.mcPreOverlayTheme = String(rootEl.dataset.theme || "dawn");
      }
      if (!("mcPreOverlayEmbedTheme" in rootEl.dataset) && "embedTheme" in rootEl.dataset) {
        rootEl.dataset.mcPreOverlayEmbedTheme = String(rootEl.dataset.embedTheme || "");
      }
      rootEl.dataset.theme = baseTheme;
      if ("embedTheme" in rootEl.dataset || rootEl.dataset.embed === "android") {
        rootEl.dataset.embedTheme = DARK_BASE_THEMES.has(baseTheme) ? "dark" : "light";
      }
    }

    if (canUseIsolatedStyleOverlay(rootEl)) {
      // 独立 <style> 覆层：绝不写入或清除 document.documentElement.style 上安卓宿主注入的内联令牌
      writeOverlayStyleSheet(applied);
    } else {
      // 无头单测或独立元素回退：先保存宿主既有内联令牌，再仅覆写本次白名单键，清除时原样复原
      let rec = _inlineOverlayState.get(rootEl);
      if (!rec) {
        const savedHost = new Map();
        for (const tok of ALLOWED_FRONTEND_THEME_TOKENS) {
          const prevVal = rootEl.style.getPropertyValue?.(tok);
          if (prevVal) savedHost.set(tok, prevVal);
        }
        rec = { savedHost, written: new Set() };
        _inlineOverlayState.set(rootEl, rec);
      } else {
        for (const key of rec.written) {
          if (rec.savedHost.has(key)) rootEl.style.setProperty(key, rec.savedHost.get(key));
          else rootEl.style.removeProperty(key);
        }
        rec.written.clear();
      }
      for (const [key, val] of Object.entries(applied)) {
        rootEl.style.setProperty(key, val);
        rec.written.add(key);
      }
    }
  } catch (_) {
    if (rootEl.dataset) rootEl.dataset.mcOverlayActive = "true";
    clearSafeThemeOverlay(rootEl);
    return 0;
  }

  if (rootEl.dataset) rootEl.dataset.mcOverlayActive = "true";
  return count;
}

export function clearSafeThemeOverlay(rootEl = typeof document !== "undefined" ? document.documentElement : null) {
  // 严格守卫：仅当共创覆层确实处于激活态时才执行清除，绝不误清安卓宿主注入的内联主题令牌！
  if (!rootEl || rootEl.dataset?.mcOverlayActive !== "true") return;
  if (canUseIsolatedStyleOverlay(rootEl)) {
    removeOverlayStyleSheet();
  } else {
    restoreInlineOverlayTokens(rootEl);
  }
  delete rootEl.dataset.mcOverlayActive;
  if ("mcPreOverlayTheme" in rootEl.dataset) {
    rootEl.dataset.theme = rootEl.dataset.mcPreOverlayTheme;
    delete rootEl.dataset.mcPreOverlayTheme;
  }
  if ("mcPreOverlayEmbedTheme" in rootEl.dataset) {
    if (rootEl.dataset.mcPreOverlayEmbedTheme) rootEl.dataset.embedTheme = rootEl.dataset.mcPreOverlayEmbedTheme;
    else delete rootEl.dataset.embedTheme;
    delete rootEl.dataset.mcPreOverlayEmbedTheme;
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
    this._readId = 0;
    this._previewId = 0;
    this._busy = new Set();
    this._scroll = new Map();
    this._noteInputs = new Map();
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

    const backdrop = el("div", "mc-cocreate-backdrop");
    backdrop.setAttribute("aria-hidden", "true");
    backdrop.addEventListener("click", () => this.close());
    appRoot.appendChild(backdrop);
    // 2. Co-Creation Studio Drawer
    const drawer = el("aside", "mc-cocreate-drawer");
    drawer.id = "mc-cocreate-drawer";
    drawer.inert = true;
    drawer.setAttribute("aria-hidden", "true");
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

    let target = this.store?.target;
    this.store?.subscribe?.((state, _, prev) => {
      if (this.store.target === target) return;
      target = this.store.target;
      if (state.authEpoch !== prev.authEpoch || target.scope !== "private" || target.role_id !== prev.world?.role_id) {
        this._noteInputs.clear();
        this._scroll.clear();
      }
      this.close();
      this._readId++;
      this.overview = this._view = null;
      this.exitTryOn();
      this._drawerEl.textContent = "";
      this.renderWidgetDock();
      if (target.world_id) void this.refresh({ silent: true });
    });
    window.addEventListener?.("hashchange", () => this._checkProposalDeepLink());
    void this.refresh({ silent: true }).then(() => this._checkProposalDeepLink());
  }

  async _checkProposalDeepLink() {
    if (typeof window === "undefined") return;
    const hash = window.location.hash || "";
    const params = new URLSearchParams(hash.slice(1));
    const id = params.get("cocreate-proposal");
    const target = this.store.target;
    if (!id || target?.scope !== "private") return;
    const matches = item => item.proposal_id === id && (!item.status || item.status === "pending");
    let hit = this.overview?.proposals?.find(matches);
    if (!hit && this.store.state.edit_version === 1) {
      try {
        const result = await this._api.get("cocreate/proposals", { ...target, proposal_id: id });
        if (result?.world_id === target.world_id) hit = result.proposals?.find(matches);
      } catch (error) {
        if (target === this.store.target && hash === window.location.hash) this.app.ui.toast(error.message || "提案加载失败，请重试。", "risk");
        return;
      }
    }
    if (target !== this.store.target || hash !== window.location.hash) return;
    if (hit) this.enterTryOn(hit);
    else {
      this.app.ui.toast("未找到这份待处理的提案，可能已处理或不在当前世界。", "risk");
      await this.open("l1");
    }
  }

  _writable() {
    const target = this.store?.target;
    return target?.scope === "private" && target.role_id && target.world_id &&
      this.overview?.world_id === target.world_id && this.store.state.edit_version === 1;
  }

  async _post(path, body) {
    const target = this.store.target;
    if (!this._writable()) throw new Error("请在已更新的私人窗口中重新载入此世界。");
    const result = await this._api.post(path, { ...target, base_rev: this.overview.rev, ...body });
    if (this.store.target !== target) throw new Error("世界已切换。");
    if (!result?.ok || result.conflict || result.blocked || result.refused ||
        (result.world_id && result.world_id !== target.world_id)) {
      throw new Error(result?.message || "未能确认共创结果，请刷新。");
    }
    if (path === "cocreate/draft" && result.applied !== true) {
      void this.refresh({ silent: true });
      throw new Error(result.message || "提案仍待处理，尚未应用。");
    }
    return result;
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
    if (!this.isOpen) this._origin = document.activeElement;
    this.isOpen = true;
    this._drawerEl.inert = false;
    this._drawerEl.setAttribute("aria-hidden", "false");
    this._drawerEl.classList.add("is-open");
    this._syncBodyLayoutClasses();
    this.renderDrawer();
    this._drawerEl.querySelector?.(".mc-cocreate-head button")?.focus();
    await this.refresh();
  }

  close() {
    this.isOpen = false;
    this._drawerEl?.classList.remove("is-open");
    if (this._drawerEl) {
      if (this._drawerEl.contains?.(document.activeElement)) {
        const origin = this._origin?.getClientRects?.().length ? this._origin : document.querySelector?.("#btn-mobile-overflow:not([hidden])") || document.getElementById("btn-topbar-overflow");
        origin?.focus?.();
      }
      this._previewId++;
      this._drawerEl.inert = true;
      this._drawerEl.setAttribute("aria-hidden", "true");
    }
    this._syncBodyLayoutClasses();
  }

  toggle() {
    if (this.isOpen) this.close();
    else this.open();
  }

  async refresh({ silent = false } = {}) {
    const target = this.store.target;
    if (!target?.world_id) return null;
    const read = ++this._readId;
    const current = () => read === this._readId && target === this.store.target;
    try {
      const data = await this._api.get("cocreate/state", target);
      if (!current()) return null;
      if (data?.world_id !== target.world_id || data.scope !== target.scope || !Number.isInteger(data.rev)) {
        throw new Error("共创状态已变更，请重新载入。");
      }
      const previous = this.overview;
      if (previous && previous.rev > data.rev) return previous;
      this.overview = data;
      if (!this.activeProposal && previous?.rev !== data.rev) this._syncLiveVisuals(data.state);
      if (previous?.rev !== data.rev) this.renderWidgetDock();
      if (this.isOpen) this.renderDrawer();
      return data;
    } catch (err) {
      if (current() && !silent) this.app.ui.toast(err.message || "加载共创状态失败", "warn");
      return null;
    }
  }

  _syncLiveVisuals(state) {
    if (!state || typeof state !== "object") return;
    if (state.theme_overlay && state.theme_overlay.enabled) {
      applySafeThemeOverlay(state.theme_overlay);
    } else if (typeof document !== "undefined" && document.documentElement?.dataset?.mcOverlayActive === "true") {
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
    if (!proposal || this._deciding || typeof proposal !== "object" || this.store?.target?.scope !== "private") return;
    if (proposal.world_id && proposal.world_id !== this.store.target.world_id) return;
    if (proposal.status && proposal.status !== "pending") return;
    this._previewId++;
    this.mount();
    this.activeProposal = proposal;
    this._ephemeralThemePatch = null;
    const previewState = proposal.preview_state || {};
    this._syncLiveVisuals(previewState);
    this.renderTryOnBar();
    this._syncBodyLayoutClasses();
  }

  exitTryOn({ restore = true } = {}) {
    this._previewId++;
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
    copy.tabIndex = 0;
    copy.setAttribute("aria-label", "提案内容");
    copy.appendChild(el("div", "mc-tryon-title", `试穿预览中 · ${prop.title || "地图共创提案"}`));
    const baseSub = String(prop.summary || prop.narration || "尚未写入数据库");
    const wcagMin = prop.wcag?.wcag_min_ratio && !baseSub.includes("WCAG")
      ? ` · WCAG ${prop.wcag.wcag_min_ratio}:1`
      : "";
    const detail = el("div", "mc-tryon-sub", baseSub + wcagMin);
    copy.appendChild(detail);
    const more = el("button", "mc-tryon-more", "展开全文");
    more.type = "button";
    more.setAttribute("aria-expanded", "false");
    more.addEventListener("click", () => {
      const expanded = more.getAttribute("aria-expanded") !== "true";
      more.setAttribute("aria-expanded", String(expanded));
      more.textContent = expanded ? "收起" : "展开全文";
      detail.classList.toggle("is-expanded", expanded);
    });
    copy.appendChild(more);
    this._tryonEl.appendChild(copy);

    const actions = el("div", "mc-tryon-actions");
    const btnApprove = el("button", "mc-cocreate-btn is-primary", "采纳合并");
    btnApprove.type = "button";
    btnApprove.addEventListener("click", () => this.approveActiveProposal());

    const btnSoften = el("button", "mc-cocreate-btn", "再柔和点");
    btnSoften.type = "button";
    btnSoften.addEventListener("click", () => this.softenActiveProposal());

    const btnCancel = el("button", "mc-cocreate-btn is-quiet", "退出预览");
    btnCancel.type = "button";
    btnCancel.addEventListener("click", () => this.exitTryOn());

    if (this._writable()) {
      actions.appendChild(btnApprove);
      const theme = prop.domain === "theme" || prop.domain === "theme_overlay" ||
        (prop.domain === "bundle" && prop.patch?.theme);
      if (theme) actions.appendChild(btnSoften);
      if (prop.proposal_id) {
        const reject = el("button", "mc-cocreate-btn", "拒绝提案");
        reject.type = "button";
        reject.addEventListener("click", () => this.rejectActiveProposal());
        actions.appendChild(reject);
      }
    }
    actions.appendChild(btnCancel);
    this._tryonEl.appendChild(actions);
    this._tryonEl.classList.add("is-visible");
  }

  async softenActiveProposal() {
    const prop = this.activeProposal;
    if (!prop) return;
    const baseOverlay = prop.preview_state?.theme_overlay || prop.patch?.theme || prop.patch;
    if (!baseOverlay || typeof baseOverlay !== "object") return;
    try {
      const id = ++this._previewId;
      const res = await this._post("cocreate/preview", {
        domain: "theme",
        patch: { ...baseOverlay, soften: true },
      });
      if (id !== this._previewId || prop !== this.activeProposal) return;
      if (res.base_rev !== prop.base_rev) throw new Error("主题已更新，请重新预览。");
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
    const target = this.store.target;
    if (!target?.world_id) return null;
    const key = target.world_id + "/" + fallbackMsg;
    if (this._busy.has(key)) return null;
    this._busy.add(key);
    try {
      return await fn();
    } catch (err) {
      if (target === this.store.target) this.app.ui.toast(err.message || fallbackMsg, "warn");
      return null;
    } finally {
      this._busy.delete(key);
    }
  }

  approveActiveProposal() {
    return this._decide("approve");
  }

  rejectActiveProposal() {
    return this._decide("reject");
  }

  async _decide(action) {
    const prop = this.activeProposal;
    if (!prop || this._deciding) return;
    if (!prop.proposal_id && action === "reject") return this.exitTryOn();
    this._deciding = true;
    this._previewId++;
    const controls = this._tryonEl?.querySelectorAll?.(".mc-tryon-actions button") || [];
    for (const control of controls) control.disabled = true;
    try {
      await this._runAction(async () => {
        let result;
        if (!prop.proposal_id) {
          result = await this._post("cocreate/draft", {
            domain: "theme", patch: this._ephemeralThemePatch || prop.patch, actor: "user",
            user_approved: true, base_rev: prop.base_rev,
          });
        } else {
          const decision = this._ephemeralThemePatch && action === "approve" ? "approve_softened" : action;
          result = await this._post("cocreate/proposals/decide", {
            proposal_id: prop.proposal_id, decision, expected_rev: prop.base_rev, base_rev: prop.base_rev,
          });
          if ((result.proposal && result.proposal.proposal_id !== prop.proposal_id) ||
              !["approved", "rejected"].includes(result.decision)) {
            throw new Error("未收到这份提案的处理结果，请刷新。");
          }
        }
        if (prop !== this.activeProposal) return;
        this.exitTryOn();
        const outcome = result.decision === "rejected" ? "拒绝" : "采纳";
        this.app.ui.toast((result.already_decided ? "其他窗口已" : "已") + outcome + "「" + prop.title + "」。");
        await this.refresh({ silent: true });
      }, "处理提案失败，请重试。");
    } finally {
      this._deciding = false;
      for (const control of controls) control.disabled = false;
    }
  }

  handleSseEvent(type, payload) {
    const target = this.store.target;
    if (payload?.world_id && payload.world_id !== target.world_id) return;
    if (payload?.role_id && payload.role_id !== target.role_id) return;
    if (type === "cocreate_proposal_decided" && this.activeProposal?.proposal_id &&
        this.activeProposal.proposal_id === payload?.proposal_id && !this._deciding &&
        ["approved", "rejected"].includes(payload.decision)) {
      this.exitTryOn();
      this.app.ui.toast(payload.decision === "approved" ? "其他窗口已采纳该提案。" : "其他窗口已拒绝该提案。");
    }
    if (["cocreate_proposal_created", "cocreate_proposal_decided", "cocreate_scene_delta", "cocreate_session_changed"].includes(type)) {
      return this.refresh({ silent: true });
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
            await this._post("cocreate/draft", {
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
    const ov = this.overview;
    const key = JSON.stringify([this.store.target.world_id, this.activeTab]);
    const previous = this._view;
    if (previous) this._scroll.set(previous.key, previous.body.scrollTop);
    if (previous && previous.key === key && this.activeTab === "l1" && ov && this._live) {
      this._updateLiveTab(ov);
      return;
    }
    if (previous?.key === key && this.activeTab !== "l1" && previous.overview === ov) return;
    const focusInside = this._drawerEl.contains?.(document.activeElement);
    this._drawerEl.textContent = "";
    this._live = null;
    const st = ov?.state || {};

    const head = el("div", "mc-cocreate-head");
    this._heading = el("h3", "mc-cocreate-heading", "地图共创工作室" + (ov ? " · 版本 " + ov.rev : ""));
    head.appendChild(this._heading);
    const closeBtn = el("button", "mc-cocreate-btn is-quiet", "✕");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", "关闭共创工作室");
    closeBtn.addEventListener("click", () => this.close());
    head.appendChild(closeBtn);
    this._drawerEl.appendChild(head);

    const tabs = el("div", "mc-cocreate-tabs");
    const tabDefs = [
      ["l1", "一起布置"],
      ["l2", "主题氛围"],
      ["l3", "小组件"],
      ["mcp", "变更记录"],
    ];
    for (const [id, label] of tabDefs) {
      const btn = el("button", `mc-cocreate-tab${this.activeTab === id ? " is-active" : ""}`, label);
      btn.type = "button";
      btn.addEventListener("click", () => {
        this.activeTab = id;
        this.renderDrawer();
        this._drawerEl.querySelector?.(".mc-cocreate-tab.is-active")?.focus();
      });
      btn.setAttribute("aria-pressed", String(this.activeTab === id));
      tabs.appendChild(btn);
    }
    this._drawerEl.appendChild(tabs);

    const body = el("div", "mc-cocreate-body");
    this._view = { key, overview: ov, body };
    if (!ov) body.appendChild(el("p", "mc-hint", "正在载入当前世界…"));
    else if (ov.scope === "group") body.appendChild(el("p", "mc-hint", "群展示仅提供公开主题。请在私人窗口中管理共创内容。"));
    else if (this.activeTab === "l1") this._renderTabL1(body, ov);
    else if (this.activeTab === "l2") this._renderTabL2(body, st);
    else if (this.activeTab === "l3") this._renderTabL3(body, st);
    else this._renderTabMcpAndLedger(body, ov);
    this._drawerEl.appendChild(body);
    body.scrollTop = this._scroll.get(key) || 0;
    if (focusInside) closeBtn.focus?.();
  }

  _renderTabL1(body, ov) {
    const session = el("div", "mc-cocreate-card");
    const pill = el("button", "mc-cocreate-session-pill");
    pill.type = "button";
    pill.addEventListener("click", () => this._runAction(async () => {
      const active = !this.overview.session_active;
      const result = await this._post("cocreate/session", { active, ttl_seconds: 300 });
      if (active !== result.active) throw new Error("尚未确认协作状态。");
      await this.refresh();
    }, "切换一起布置失败"));
    session.appendChild(pill);
    session.appendChild(el("div", "mc-hint", "开启后可与伙伴一起布置 5 分钟，期间仍需确认重大改动。"));
    body.appendChild(session);
    const pending = el("div", "mc-cocreate-card");
    body.appendChild(pending);
    const card = el("div", "mc-cocreate-card");
    const title = el("div", "mc-cocreate-card-title");
    card.appendChild(title);
    const row = el("div", "mc-cocreate-row");
    const key = this.store.target.world_id;
    let input = this._noteInputs.get(key);
    if (!input) {
      input = el("input", "mc-cocreate-input");
      input.type = "text";
      input.placeholder = "留一张便签…";
      input.setAttribute("aria-label", "新便签");
      this._noteInputs.set(key, input);
    }
    const add = el("button", "mc-cocreate-btn is-primary", "贴上");
    add.type = "button";
    add.addEventListener("click", () => this._runAction(async () => {
      const text = input.value.trim();
      if (!text || key !== this.store.target.world_id) return;
      await this._post("cocreate/draft", { domain: "sticky_note", actor: "user",
        patch: { op: "add", text, color_tone: "warm", anchor: "desk" } });
      if (input.value.trim() === text) input.value = "";
      await this.refresh();
    }, "贴上便签失败"));
    row.appendChild(input);
    row.appendChild(add);
    card.appendChild(row);
    const grid = el("div", "mc-sticky-grid");
    card.appendChild(grid);
    body.appendChild(card);
    this._live = { pill, pending, title, add, grid, notes: new Map() };
    this._updateLiveTab(ov);
  }

  _updateLiveTab(ov) {
    const { pill, pending, title, add, grid, notes } = this._live;
    this._heading.textContent = "地图共创工作室 · 版本 " + ov.rev;
    pill.disabled = add.disabled = !this._writable();
    pill.className = "mc-cocreate-session-pill" + (ov.session_active ? " is-live" : "");
    pill.textContent = ov.session_active ? "结束一起布置" : "开启一起布置";
    const items = ov.proposals || [];
    pending.hidden = !items.length;
    const pendingKey = JSON.stringify(items.map(p => [p.proposal_id, p.base_rev, p.status]));
    if (this._live.pendingKey !== pendingKey) {
      this._live.pendingKey = pendingKey;
      pending.textContent = "";
      pending.appendChild(el("div", "mc-cocreate-card-title", "待处理提案 · " + items.length));
      for (const proposal of items) {
        const btn = el("button", "mc-cocreate-btn", "预览「" + proposal.title + "」");
        btn.type = "button";
        btn.addEventListener("click", () => {
          if (btn.isConnected) this.enterTryOn(proposal);
        });
        pending.appendChild(btn);
      }
    }
    const list = ov.state?.sticky_notes || [];
    title.textContent = "便签墙 · " + list.length;
    const ids = new Set(list.map(note => note.note_id));
    for (const [id, row] of notes) {
      if (ids.has(id)) continue;
      row.box.remove();
      notes.delete(id);
    }
    for (const note of list) {
      const id = note.note_id;
      let row = notes.get(id);
      if (!row) {
        const box = el("div", "mc-sticky-item");
        const text = el("div", "mc-sticky-text");
        const meta = el("div", "mc-sticky-meta");
        const author = el("span");
        const remove = el("button", "mc-cocreate-btn is-quiet", "撕下");
        remove.type = "button";
        remove.addEventListener("click", () => this._runAction(async () => {
          if (!remove.isConnected) return;
          await this._post("cocreate/draft", { domain: "sticky_note", actor: "user", patch: { op: "remove", note_id: id } });
          await this.refresh();
        }, "撕下便签失败"));
        meta.appendChild(author);
        meta.appendChild(remove);
        box.appendChild(text);
        box.appendChild(meta);
        grid.appendChild(box);
        row = { box, text, author, remove };
        notes.set(id, row);
      }
      row.remove.disabled = !this._writable();
      row.box.dataset.tone = note.color_tone || "warm";
      if (row.text.textContent !== note.text) row.text.textContent = note.text || "";
      row.author.textContent = note.author === "bot" ? "伙伴" : "你";
    }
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
          const id = ++this._previewId;
          const res = await this._post("cocreate/preview", { domain: "theme", patch });
          if (id !== this._previewId || !this.isOpen || !btn.isConnected) return;
          if (res.base_rev !== this.overview.rev) throw new Error("主题已更新，请重新选择。");
          this.enterTryOn({
            proposal_id: "",
            domain: "theme",
            base_rev: res.base_rev,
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
        await this._post("cocreate/draft", { domain: "theme", patch: { reset: true }, actor: "user" });
        await this.refresh({ silent: true });
      }, "还原默认主题失败")
    );
    row.appendChild(resetBtn);
    cardTheme.appendChild(row);
    body.appendChild(cardTheme);

    const card = el("div", "mc-cocreate-card");
    card.appendChild(el("div", "mc-cocreate-card-title", "📦 共创蓝图码"));
    card.appendChild(el("p", "mc-hint", "分享前可以逐项检查内容。导入默认创建副本。"));
    const controls = el("div", "mc-cocreate-row");
    const overview = this.overview;
    for (const importing of [false, true]) {
      const button = el("button", "mc-cocreate-btn", importing ? "导入蓝图" : "分享蓝图");
      button.type = "button";
      button.addEventListener("click", () => {
        if (!button.isConnected || this.overview !== overview) return;
        reviewBlueprint({ app: this.app, api: this._api, overview, importing, onApplied: () => this.refresh() });
      });
      controls.appendChild(button);
    }
    card.appendChild(controls);
    body.appendChild(card);
  }

  _renderTabL3(body, st) {
    const cardW = el("div", "mc-cocreate-card");
    cardW.appendChild(el("div", "mc-cocreate-card-title", `🧩 白名单安全小组件（${(st.widgets || []).length}/8）`));
    const quickRow = el("div", "mc-cocreate-row");
    const addPlant = el("button", "mc-cocreate-btn", "+ 窗台龟背竹");
    addPlant.type = "button";
    addPlant.addEventListener("click", () =>
      this._runAction(async () => {
        await this._post("cocreate/draft", {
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
        await this._post("cocreate/draft", {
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
          await this._post("cocreate/draft", { domain: "widget", patch: { op: "remove", widget_id: w.widget_id }, actor: "user" });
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
          await this._post("cocreate/draft", { domain: "rule", patch: { op: "toggle", rule_id: r.rule_id, enabled: !r.enabled }, actor: "user" });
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
    const target = this.store.target;
    cardLed.appendChild(el("div", "mc-cocreate-card-title", (ov.world_name || "当前世界") + " · 共创版本 " + ov.rev));
    if (!this._writable()) cardLed.appendChild(el("p", "mc-hint", "当前只能查看，更新地图服务后可恢复历史。"));
    for (const entry of (ov.ledger || []).slice(0, 10)) {
      const row = el("div", "mc-ledger-row");
      row.appendChild(el("span", "", `rev.${entry.rev} · ${entry.summary}`));
      const rb = el("button", "mc-cocreate-btn is-quiet", "回滚至此");
      rb.type = "button";
      rb.disabled = !this._writable() || entry.rev === ov.rev;
      rb.addEventListener("click", () => {
        if (!rb.isConnected || !this._writable() || this.store.target !== target || this.overview !== ov) return;
        const review = reviewDialog("恢复共创内容", target);
        describe(review.fields, (ov.world_name || target.world_id) + " · 版本 " + ov.rev + " → 版本 " + entry.rev, "strong");
        describe(review.fields, entry.summary || "所选变更");
        describe(review.fields, "将恢复该版的主题、氛围、便签、组件、路线和规则，保留现有历史。");
        review.next("确认恢复", async live => {
          if (this.overview.rev !== ov.rev) throw new Error("当前版本已变化，请重新查看变更记录。");
          const result = await this._post("cocreate/rollback", { target_rev: entry.rev, base_rev: ov.rev });
          if (!live()) return;
          if (result.restored_from_rev !== entry.rev || !(result.rev > ov.rev)) throw new Error("未收到有效恢复结果，请刷新。");
          review.dialog.close();
          this.app.ui.toast("已恢复版本 " + entry.rev + " 的内容，当前版本为 " + result.rev + "。");
          await this.refresh();
        }, "正在恢复…", true);
      });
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
        if (!this._writable() || this.store.target !== target || this.overview !== ov) return;
        const res = await this._api.updateSettings({ ...target, enable_mcp_server: !ov.mcp_enabled,
          base_settings_revision: this.store.state.config?.settings_revision });
        if (target !== this.store.target) return;
        if (res?.host_status === "pending") this.app.ui.toast("已在本机保存，宿主尚未确认。", "warn");
        await this.refresh({ silent: true });
      }, "切换对外 MCP 状态失败")
    );
    cardMcp.appendChild(btnMcp);
    body.appendChild(cardMcp);
  }
}

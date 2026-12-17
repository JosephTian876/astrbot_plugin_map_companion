/**
 * 陪伴地图 v2.4.1 · 可复用 6 步交互式聚光灯新手引导 (Spotlight Onboarding Tour)
 * ----------------------------------------------------------------------------
 * - 纸感木作 / 苹果地图级视觉语言：柔和遮罩、目标发光聚光环、视口自适应防截断卡片。
 * - 支持全 6 步核心功能导览，实时步骤计数 (1 / 6)、「上一步 / 下一步 / 跳过引导」与键盘操控。
 * - 通过 `POST /api/ui/prefs` (`onboarding_completed: true`, `onboarding_version: 1`) 服务端永久记住，
 *   彻底解决 AstrBot 沙盒 iframe 刷新后状态丢失问题，并支持随时经由 `?` 帮助、设置项或 `Ctrl+K` 重播。
 * - 严守性能与无障碍红线：零 WebGL 画布 backdrop-filter 模糊，全 6 套主题 WCAG AA >= 4.5:1。
 */

import { safeStorageGet, safeStorageSet } from "./state-store.js";
import { isImeEventGuarded } from "./ime-guard.js";

export const ONBOARDING_TOUR_VERSION = 1;
const TOUR_LOCAL_DONE_KEY = "mc_onboarding_tour_done_v1";

export const ONBOARDING_TOUR_STEPS = Object.freeze([
  {
    id: "globe_orbit",
    title: "3D 地球与自由视角",
    body: "左键拖拽漫游全球，右键或 Shift + 左键拖动可 360° 自由旋转与 0°–80° 立体倾斜；滚轮拉远可直达深空星空，点击底部 🎯 靶子或 🩷 爱心可体验电影级抛物线飞越。",
    tip: "快捷键：O 切换 3D 倾斜 · N 回正北方 · X 飞向太空地球",
    mobileTip: "触控手势：单指拖动漫游 · 双指捏合缩放 · 双指扭转旋转 · 双指上下推切 3D 倾角",
    targetSelectors: ["#btn-ge-hud-tilt", "#btn-globe-overview", "#map-engine-host"],
    placement: "top",
    icon: "🌍",
  },
  {
    id: "layers_3d_arcs",
    title: "图层与 3D 凌空光弧",
    body: "点击左下角精致底图卡片，即可在 3D 建筑、卫星实景、实景夜景与无云影像之间切换，并自由选择「3D 凌空光弧 / 贴地透视 / 悬停升弧」路线样式，让旅途轨迹优雅跃过所有立体建筑屋顶。",
    tip: "快捷键：Ctrl + B 随时展开或收起图层面板",
    mobileTip: "触控小贴士：滑动顶部底图模式胶囊可秒切 3D 建筑、卫星地球、实景夜景与全球视角",
    targetSelectors: ["#btn-ge-layer-thumb", "#ge-layer-deck", "#btn-layer-vector3d"],
    placement: "right",
    icon: "✨",
  },
  {
    id: "scene_mood",
    title: "此刻场景与心情同步",
    body: "切换到「此刻场景」即可欣赏当前地点的实时天气、光照氛围与 AI 实景画作，点击心情标签查看实时陪伴情绪，侧边场景记录抽屉还会呈现当前地点的真实记忆胶囊与旅途手账。",
    tip: "快捷键：按数字键 2 直达此刻场景舞台",
    mobileTip: "触控小贴士：轻点顶部「此刻场景」即可查看实时天气氛围与 AI 场景画作",
    targetSelectors: ['.mc-triad-btn[data-view="scene"]', "#btn-sidebar-join"],
    placement: "bottom",
    icon: "🖼️",
  },
  {
    id: "indoor_studio",
    title: "室内平面与户型工坊",
    body: "点击「室内空间」或地图右侧「进入空间」按钮进入多楼层活态居所：昼夜阳光与窗外雨雪实时联动，轻点钢琴、沙发或书桌可触发家具记忆互动，打开工坊还能自由摆放家具与改造户型。",
    tip: "快捷键：按数字键 3 直达当前居所室内空间",
    mobileTip: "触控小贴士：轻点右侧小房子图标即可推门进入室内空间，点击家具互动或布置小家",
    targetSelectors: ['.mc-triad-btn[data-view="indoor"]', "#fab-indoor"],
    placement: "bottom",
    icon: "🏠",
  },
  {
    id: "search_album",
    title: "Ctrl+K 全局搜索与手账",
    body: "随时呼出 6 层全局命令面板，支持中文、拼音首字母与同义词秒搜地标、室内家具、旅途手账、工坊工具与全部设置项；点击「手账」还可装裱并导出复古邮戳明信片。",
    tip: "小贴士：按 Ctrl+K 输入「新手引导」或「光弧」即可直达对应功能",
    mobileTip: "触控小贴士：轻点顶部 🔍 搜索图标搜地标与功能，点 ☰ 菜单打开旅途手账与明信片",
    targetSelectors: ["#btn-open-global-search", "#btn-open-album"],
    placement: "bottom",
    icon: "🔍",
  },
  {
    id: "offline_settings",
    title: "离线地图包与个性设置",
    body: "在设置中可自由切换 6 套美术主题、配置自动同步平台头像与自定义插件图标、管理离线高清地球与双语地名检索拓展包；随时可从这里重新播放本次新手引导。",
    tip: "小贴士：点击右下角 ? 按钮亦可随时查看快捷键与重播引导",
    mobileTip: "触控小贴士：轻点顶部 ☰ 菜单进入「设置」切换 6 套主题、管理离线包或重播引导",
    targetSelectors: ["#btn-open-settings", "#btn-ge-shortcuts"],
    placement: "bottom",
    icon: "⚙️",
  },
]);

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function isRectVisibleInViewport(rect, vw, vh) {
  if (!rect) return false;
  if (rect.width < 4 || rect.height < 4) return false;
  if (rect.right <= 0 || rect.left >= vw || rect.bottom <= 0 || rect.top >= vh) return false;
  return true;
}

/**
 * 纯几何视口防截断弹窗定位算法：
 * 根据目标元素矩形、偏好方向与当前视口宽高 (1440×900 / 390×844)，
 * 自动选择无碰撞位置并严格钳位在视口安全边距内，保证 0 溢出、0 截断。
 */
export function computeSpotlightPopoverRect({
  targetRect = null,
  viewportWidth = 1440,
  viewportHeight = 900,
  popoverWidth = 340,
  popoverHeight = 236,
  preferredPlacement = "bottom",
  margin = 14,
  gap = 14,
} = {}) {
  const vw = Math.max(240, Number(viewportWidth) || 1440);
  const vh = Math.max(120, Number(viewportHeight) || 900);
  const safeMargin = vh <= 360 ? 8 : vw <= 480 ? 10 : margin;
  const maxW = Math.max(200, vw - safeMargin * 2);
  const maxH = Math.max(100, vh - safeMargin * 2);
  const pw = Math.min(Number(popoverWidth) || 340, maxW);
  const ph = Math.min(Number(popoverHeight) || 236, maxH);

  if (!targetRect || !isRectVisibleInViewport(targetRect, vw, vh)) {
    return {
      left: Math.round(clamp((vw - pw) * 0.5, safeMargin, Math.max(safeMargin, vw - pw - safeMargin))),
      top: Math.round(clamp((vh - ph) * 0.5, safeMargin, Math.max(safeMargin, vh - ph - safeMargin))),
      width: Math.round(pw),
      maxHeight: Math.round(maxH),
      placement: "center",
      spotlight: null,
    };
  }

  const pad = 6;
  const spotLeft = clamp(targetRect.left - pad, 4, vw - 12);
  const spotTop = clamp(targetRect.top - pad, 4, vh - 12);
  const spotRight = clamp(targetRect.right + pad, spotLeft + 12, vw - 4);
  const spotBottom = clamp(targetRect.bottom + pad, spotTop + 12, vh - 4);
  const spot = {
    left: Math.round(spotLeft),
    top: Math.round(spotTop),
    width: Math.round(spotRight - spotLeft),
    height: Math.round(spotBottom - spotTop),
  };

  const spaceBottom = vh - spotBottom - safeMargin;
  const spaceTop = spotTop - safeMargin;
  const spaceRight = vw - spotRight - safeMargin;
  const spaceLeft = spotLeft - safeMargin;

  // Compact mobile screens prefer vertical placement so card stays centered & clean
  const order =
    vw <= 640
      ? [preferredPlacement === "top" ? "top" : "bottom", preferredPlacement === "top" ? "bottom" : "top", "center"]
      : [preferredPlacement, "bottom", "top", "right", "left", "center"];

  const fits = {
    bottom: spaceBottom >= ph + gap,
    top: spaceTop >= ph + gap,
    right: spaceRight >= pw + gap,
    left: spaceLeft >= pw + gap,
    center: true,
  };

  let chosen = "center";
  for (const cand of order) {
    if (fits[cand]) {
      chosen = cand;
      break;
    }
  }

  const targetCenterX = (spotLeft + spotRight) * 0.5;
  const targetCenterY = (spotTop + spotBottom) * 0.5;
  let left = (vw - pw) * 0.5;
  let top = (vh - ph) * 0.5;

  if (chosen === "bottom") {
    left = clamp(targetCenterX - pw * 0.5, safeMargin, vw - pw - safeMargin);
    top = clamp(spotBottom + gap, safeMargin, vh - ph - safeMargin);
  } else if (chosen === "top") {
    left = clamp(targetCenterX - pw * 0.5, safeMargin, vw - pw - safeMargin);
    top = clamp(spotTop - gap - ph, safeMargin, vh - ph - safeMargin);
  } else if (chosen === "right") {
    left = clamp(spotRight + gap, safeMargin, vw - pw - safeMargin);
    top = clamp(targetCenterY - ph * 0.5, safeMargin, vh - ph - safeMargin);
  } else if (chosen === "left") {
    left = clamp(spotLeft - gap - pw, safeMargin, vw - pw - safeMargin);
    top = clamp(targetCenterY - ph * 0.5, safeMargin, vh - ph - safeMargin);
  } else {
    left = clamp((vw - pw) * 0.5, safeMargin, vw - pw - safeMargin);
    top = clamp((vh - ph) * 0.5, safeMargin, vh - ph - safeMargin);
  }

  return {
    left: Math.round(left),
    top: Math.round(top),
    width: Math.round(pw),
    maxHeight: Math.round(maxH),
    placement: chosen,
    spotlight: spot,
  };
}

export class OnboardingTourController {
  constructor(app, { steps = ONBOARDING_TOUR_STEPS, onComplete = null } = {}) {
    this.app = app;
    this.steps = Array.isArray(steps) && steps.length ? steps : ONBOARDING_TOUR_STEPS;
    this.onComplete = onComplete;
    this.active = false;
    this.stepIndex = 0;
    this._root = null;
    this._spotlightEl = null;
    this._cardEl = null;
    this._boundKeyDown = null;
    this._boundResize = null;
    this._autoStarted = false;
    this._autoStartTimer = null;
    this._originEl = null;
    this._deferredForWelcome = false;
    this._deferredPrefs = null;
  }

  _canAutoStartNow() {
    if (this._isWelcomeCardBlocking()) return false;
    if (this.app?.isTextRenderTier?.()) return false;
    if (typeof document === "undefined") return true;
    const docEl = document.documentElement;
    if (docEl?.dataset?.renderTier === "text" || docEl?.classList?.contains?.("mc-tier-text")) return false;
    const mapView = document.getElementById("view-map");
    if (mapView && (mapView.hidden || mapView.classList?.contains?.("is-hidden"))) return false;
    const active = document.activeElement;
    if (active && (/^(INPUT|TEXTAREA|SELECT)$/.test(String(active.tagName || "")) || active.isContentEditable)) return false;
    if (
      document.querySelector?.(".mc-modal-backdrop.is-open") ||
      document.querySelector?.("#modal-global-search.is-open") ||
      document.getElementById("mc-search-guide-modal")
    ) {
      return false;
    }
    return true;
  }

  cancelAutoStart() {
    if (this._autoStartTimer) {
      clearTimeout(this._autoStartTimer);
      this._autoStartTimer = null;
    }
  }

  _isWelcomeCardBlocking() {
    if (this.app?.worldWelcome?.isVisible?.()) return true;
    if (typeof document !== "undefined") {
      const card = document.getElementById("world-welcome-card");
      if (card && !card.hidden) return true;
    }
    return false;
  }

  _isMobileTouchContext() {
    if (typeof document !== "undefined") {
      const root = document.documentElement;
      if (root?.dataset?.embed === "android" || root?.classList?.contains?.("mc-mobile-ui")) return true;
    }
    if (typeof window !== "undefined" && Number(window.innerWidth) > 0 && Number(window.innerWidth) <= 768) {
      return true;
    }
    return false;
  }

  isCompleted(uiPrefs = null) {
    if (uiPrefs && typeof uiPrefs === "object") {
      if (uiPrefs.onboarding_completed === true) {
        const v = Number(uiPrefs.onboarding_version || 0);
        return v === 0 || v >= ONBOARDING_TOUR_VERSION;
      }
      if (uiPrefs.onboarding_completed === false) return false;
    }
    return safeStorageGet(TOUR_LOCAL_DONE_KEY) === "1";
  }

  maybeAutoStart(uiPrefs = null) {
    if (this._autoStarted || this.active) return false;
    if (this.isCompleted(uiPrefs)) {
      this._autoStarted = true;
      return false;
    }
    if (!this._canAutoStartNow()) {
      this._deferredForWelcome = true;
      this._deferredPrefs = uiPrefs;
      return false;
    }
    this._autoStarted = true;
    this._deferredForWelcome = false;
    this.cancelAutoStart();
    // Slight delay so initial layout, map HUD and topbar pills finish mounting cleanly
    this._autoStartTimer = setTimeout(() => {
      this._autoStartTimer = null;
      if (!this._canAutoStartNow()) {
        this._autoStarted = false;
        this._deferredForWelcome = true;
        this._deferredPrefs = uiPrefs;
        return;
      }
      if (!this.active && !this.isCompleted(this.app?.getUiPrefs?.() || uiPrefs)) {
        this.start(0);
      }
    }, 680);
    this._autoStartTimer?.unref?.();
    return true;
  }

  resumeAfterWelcome() {
    if (!this._deferredForWelcome || this.active) return false;
    this._deferredForWelcome = false;
    const prefs = this.app?.getUiPrefs?.() || this._deferredPrefs;
    if (this.isCompleted(prefs)) return false;
    this._autoStarted = true;
    this.cancelAutoStart();
    this._autoStartTimer = setTimeout(() => {
      this._autoStartTimer = null;
      if (!this.active && this._canAutoStartNow() && !this.isCompleted(this.app?.getUiPrefs?.() || prefs)) {
        this.start(0);
      }
    }, 320);
    this._autoStartTimer?.unref?.();
    return true;
  }

  start(startIdx = 0) {
    if (typeof document === "undefined") return false;
    this.cancelAutoStart();
    const prevOrigin = document.activeElement;
    this.stop({ persist: false, restoreFocus: false });
    this._originEl = prevOrigin && prevOrigin !== document.body ? prevOrigin : null;
    this.active = true;
    this.stepIndex = clamp(Number(startIdx) || 0, 0, this.steps.length - 1);
    this._mountDom();
    this._renderStep();
    return true;
  }

  next() {
    if (!this.active) return;
    if (this.stepIndex >= this.steps.length - 1) {
      this.finish({ skipped: false });
      return;
    }
    this.stepIndex += 1;
    this._renderStep();
  }

  prev() {
    if (!this.active) return;
    if (this.stepIndex <= 0) return;
    this.stepIndex -= 1;
    this._renderStep();
  }

  finish({ skipped = false } = {}) {
    this.stop({ persist: true });
    if (typeof this.onComplete === "function") {
      try {
        this.onComplete({
          onboarding_completed: true,
          onboarding_version: ONBOARDING_TOUR_VERSION,
          skipped: Boolean(skipped),
        });
      } catch (_) {
        /* ignore */
      }
    }
  }

  stop({ persist = false, restoreFocus = true } = {}) {
    this.cancelAutoStart();
    this.active = false;
    if (persist) {
      safeStorageSet(TOUR_LOCAL_DONE_KEY, "1");
    }
    if (this._boundKeyDown && typeof window !== "undefined") {
      window.removeEventListener("keydown", this._boundKeyDown, true);
      this._boundKeyDown = null;
    }
    if (this._boundResize && typeof window !== "undefined") {
      window.removeEventListener("resize", this._boundResize);
      this._boundResize = null;
    }
    if (this._root) {
      this._root.remove();
      this._root = null;
      this._spotlightEl = null;
      this._cardEl = null;
    }
    if (restoreFocus && this._originEl?.isConnected) {
      this._originEl.focus?.({ preventScroll: true });
      this._originEl = null;
    }
  }

  _findTargetElement(step) {
    if (typeof document === "undefined" || !step) return null;
    const vw = window.innerWidth || 1440;
    const vh = window.innerHeight || 900;
    for (const sel of step.targetSelectors || []) {
      try {
        const el = document.querySelector(sel);
        if (!el) continue;
        const rect = el.getBoundingClientRect();
        if (isRectVisibleInViewport(rect, vw, vh)) return el;
      } catch (_) {
        /* ignore invalid selector */
      }
    }
    return null;
  }

  _mountDom() {
    const root = document.createElement("div");
    root.className = "mc-tour-overlay";
    root.id = "mc-onboarding-tour";
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-modal", "true");
    root.setAttribute("aria-label", "陪伴地图新手引导");

    const scrim = document.createElement("div");
    scrim.className = "mc-tour-scrim";
    scrim.addEventListener("click", () => this.finish({ skipped: true }));

    const spotlight = document.createElement("div");
    spotlight.className = "mc-tour-spotlight";
    spotlight.id = "mc-tour-spotlight";
    spotlight.setAttribute("aria-hidden", "true");

    const card = document.createElement("div");
    card.className = "mc-tour-card";
    card.id = "mc-tour-card";

    root.append(scrim, spotlight, card);
    document.body.appendChild(root);

    this._root = root;
    this._spotlightEl = spotlight;
    this._cardEl = card;

    this._boundKeyDown = (ev) => {
      if (!this.active || isImeEventGuarded(ev)) return;
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        this.finish({ skipped: true });
      } else if (ev.key === "ArrowRight") {
        ev.preventDefault();
        ev.stopPropagation();
        this.next();
      } else if (ev.key === "ArrowLeft") {
        ev.preventDefault();
        ev.stopPropagation();
        this.prev();
      } else if (ev.key === "Tab" && this._cardEl) {
        const focusables = [...this._cardEl.querySelectorAll("button:not([disabled]), [tabindex]:not([tabindex='-1'])")];
        if (!focusables.length) return;
        const first = focusables[0], last = focusables[focusables.length - 1];
        if (ev.shiftKey ? ev.target === first || !this._cardEl.contains(ev.target) : ev.target === last || !this._cardEl.contains(ev.target)) {
          ev.preventDefault();
          (ev.shiftKey ? last : first)?.focus?.();
        }
      }
    };
    this._boundResize = () => {
      if (this.active) this._positionCurrentStep();
    };
    window.addEventListener("keydown", this._boundKeyDown, true);
    window.addEventListener("resize", this._boundResize);
  }

  _renderStep() {
    if (!this._cardEl) return;
    const step = this.steps[this.stepIndex];
    const total = this.steps.length;
    const isFirst = this.stepIndex === 0;
    const isLast = this.stepIndex === total - 1;

    this._cardEl.textContent = "";

    const head = document.createElement("div");
    head.className = "mc-tour-head";

    const titleWrap = document.createElement("div");
    titleWrap.className = "mc-tour-title-wrap";
    const ico = document.createElement("span");
    ico.className = "mc-tour-ico";
    ico.setAttribute("aria-hidden", "true");
    ico.textContent = step.icon || "✦";
    const title = document.createElement("h3");
    title.className = "mc-tour-title";
    title.textContent = step.title;
    titleWrap.append(ico, title);

    const counter = document.createElement("span");
    counter.className = "mc-tour-counter";
    counter.id = "mc-tour-step-counter";
    counter.textContent = `${this.stepIndex + 1} / ${total}`;

    head.append(titleWrap, counter);

    const body = document.createElement("p");
    body.className = "mc-tour-body";
    body.textContent = step.body;

    const tip = document.createElement("div");
    tip.className = "mc-tour-tip";
    tip.textContent = (this._isMobileTouchContext() ? step.mobileTip : step.tip) || step.tip || "";

    const dots = document.createElement("div");
    dots.className = "mc-tour-dots";
    dots.setAttribute("aria-hidden", "true");
    for (let i = 0; i < total; i += 1) {
      const dot = document.createElement("span");
      dot.className = `mc-tour-dot${i === this.stepIndex ? " is-active" : i < this.stepIndex ? " is-done" : ""}`;
      dots.appendChild(dot);
    }

    const foot = document.createElement("div");
    foot.className = "mc-tour-foot";

    const btnSkip = document.createElement("button");
    btnSkip.type = "button";
    btnSkip.className = "mc-tour-btn mc-tour-btn-ghost";
    btnSkip.id = "btn-tour-skip";
    btnSkip.textContent = "跳过引导";
    btnSkip.addEventListener("click", () => this.finish({ skipped: true }));

    const nav = document.createElement("div");
    nav.className = "mc-tour-nav";

    const btnPrev = document.createElement("button");
    btnPrev.type = "button";
    btnPrev.className = "mc-tour-btn";
    btnPrev.id = "btn-tour-prev";
    btnPrev.textContent = "上一步";
    btnPrev.disabled = isFirst;
    btnPrev.addEventListener("click", () => this.prev());

    const btnNext = document.createElement("button");
    btnNext.type = "button";
    btnNext.className = "mc-tour-btn mc-tour-btn-primary";
    btnNext.id = "btn-tour-next";
    btnNext.textContent = isLast ? "完成引导" : "下一步";
    btnNext.addEventListener("click", () => this.next());

    nav.append(btnPrev, btnNext);
    foot.append(btnSkip, nav);

    const scrollWrap = document.createElement("div");
    scrollWrap.className = "mc-tour-scroll";
    scrollWrap.appendChild(body);
    if (step.tip) scrollWrap.appendChild(tip);

    this._cardEl.append(head, scrollWrap, dots, foot);

    this._positionCurrentStep();
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(() => this._positionCurrentStep());
    btnNext.focus?.({ preventScroll: true });
  }

  _positionCurrentStep() {
    if (!this._cardEl || !this._spotlightEl || !this._root) return;
    const step = this.steps[this.stepIndex];
    const targetEl = this._findTargetElement(step);
    const targetRect = targetEl ? targetEl.getBoundingClientRect() : null;
    const vw = window.innerWidth || 1440;
    const vh = window.innerHeight || 900;
    const margin = vw <= 480 || vh <= 360 ? 8 : 14;
    const targetW = Math.min(368, Math.max(200, vw - margin * 2));
    const maxH = Math.max(100, vh - margin * 2);
    this._cardEl.style.width = `${targetW}px`;
    this._cardEl.style.maxHeight = `${maxH}px`;
    const cardRect = this._cardEl.getBoundingClientRect();
    const measuredW = targetW;
    const measuredH = Math.min(maxH, cardRect.height > 80 ? cardRect.height : 244);

    const layout = computeSpotlightPopoverRect({
      targetRect,
      viewportWidth: vw,
      viewportHeight: vh,
      popoverWidth: measuredW,
      popoverHeight: measuredH,
      preferredPlacement: step.placement || "bottom",
    });

    this._cardEl.style.left = `${layout.left}px`;
    this._cardEl.style.top = `${layout.top}px`;
    this._cardEl.style.width = `${layout.width}px`;
    this._cardEl.style.maxHeight = `${layout.maxHeight}px`;
    this._cardEl.dataset.placement = layout.placement;

    if (layout.spotlight) {
      this._spotlightEl.hidden = false;
      this._spotlightEl.style.left = `${layout.spotlight.left}px`;
      this._spotlightEl.style.top = `${layout.spotlight.top}px`;
      this._spotlightEl.style.width = `${layout.spotlight.width}px`;
      this._spotlightEl.style.height = `${layout.spotlight.height}px`;
      this._root.classList.add("has-spotlight");
    } else {
      this._spotlightEl.hidden = true;
      this._root.classList.remove("has-spotlight");
    }
  }
}

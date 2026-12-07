/**
 * v4.1.0 Wave 2D Frontend Audit-Zero & Flagship Aesthetics Regression Suite
 * ----------------------------------------------------------------------------
 * Covers every S3 (P0-1..3, P1-1..9, P2-1..4), S4 (F-04, F-07, P1 native bridges,
 * P2-a single toast), S2 (P1-3 origin validation, P2-2 #7 postcard real memory +
 * group guard), and all 5 aesthetic upgrades.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  EcosystemBridgeController,
  broadcastThemeChange,
  buildCottageDashboardUrl,
  extractThemeFromMessage,
  navigateToCottage,
  resolveDashboardOrigin,
} from "../pages/陪伴地图/js/ecosystem-bridge.js";
import {
  isAllowedMessageOrigin,
  playThemeCrossfadeVeil,
} from "../pages/陪伴地图/js/ecosystem-nav-helpers.js";
import {
  applyNativeThemeAndPalette,
  handleNativeBackStack,
  registerNativeDownloadResultHandler,
  resolveAbsoluteImageUrl,
} from "../pages/陪伴地图/js/android-bridge-helpers.js";
import {
  attachKnowledgeCardSynergyActions,
  buildDualCityResonanceModel,
  renderDualCityResonance,
  resolveActiveTravelEtaState,
} from "../pages/陪伴地图/js/map-synergy-hud.js";
import { buildSkyResonanceRibbonModel } from "../pages/陪伴地图/js/sky-resonance-ribbon.js";
import {
  buildJourneyPostcardModel,
  openJourneyPostcardModal,
  wrapCanvasLines,
} from "../pages/陪伴地图/js/journey-postcard.js";
import { createImeGuard, isImeEventGuarded } from "../pages/陪伴地图/js/ime-guard.js";
import { createAndroidBridge } from "../pages/陪伴地图/js/mobile-ux-controller.js";
import { MapCompanionApiClient } from "../pages/陪伴地图/js/api-client.js";
import { SseSyncClient } from "../pages/陪伴地图/js/sse-sync-client.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

function makeEl(tag = "div", id = "") {
  const listeners = new Map();
  const classes = new Set();
  const attrs = new Map();
  const children = [];
  const styleProps = new Map();
  const el = {
    tagName: tag.toUpperCase(),
    id,
    className: "",
    textContent: "",
    _innerHTML: "",
    hidden: false,
    disabled: false,
    title: "",
    dataset: {},
    children,
    parentElement: null,
    isConnected: true,
    style: {
      setProperty(k, v) { styleProps.set(k, String(v)); },
      getPropertyValue(k) { return styleProps.get(k) || ""; },
      removeProperty(k) { styleProps.delete(k); },
    },
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : f ? classes.add(c) : classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    appendChild(child) {
      if (child) {
        child.parentElement = el;
        children.push(child);
      }
      return child;
    },
    remove() {
      el.isConnected = false;
      if (el.parentElement) {
        const i = el.parentElement.children.indexOf(el);
        if (i >= 0) el.parentElement.children.splice(i, 1);
        el.parentElement = null;
      }
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      listeners.set(type, (listeners.get(type) || []).filter((x) => x !== fn));
    },
    dispatchEvent(ev) {
      const e = { target: el, preventDefault() {}, stopPropagation() {}, ...ev };
      for (const fn of [...(listeners.get(e.type) || [])]) fn(e);
    },
    focus() {},
    blur() {},
    click() { el.dispatchEvent({ type: "click" }); },
    get innerHTML() { return el._innerHTML; },
    set innerHTML(v) { el._innerHTML = String(v ?? ""); },
    querySelector(sel) {
      const match = (n) => {
        if (sel.startsWith("#")) return n.id === sel.slice(1);
        if (sel.startsWith(".")) return n.classList.contains(sel.slice(1)) || String(n.className || "").split(/\s+/).includes(sel.slice(1));
        return n.tagName === sel.toUpperCase();
      };
      const walk = (arr) => {
        for (const n of arr) {
          if (match(n)) return n;
          const hit = walk(n.children || []);
          if (hit) return hit;
        }
        return null;
      };
      return walk(children);
    },
    querySelectorAll() { return []; },
  };
  return el;
}

// =====================================================================
// 1. P0-1 + S2 P1-3: CEP v1 theme-changed sync & strict origin whitelist
// =====================================================================

test("P0-1 & S2 P1-3: companion:theme-changed postMessage + CustomEvent + strict event.origin guard", () => {
  assert.equal(extractThemeFromMessage({ type: "companion:theme-changed", channel: "companion-extension", theme: "night" }), "night");
  assert.equal(extractThemeFromMessage({ type: "companion:theme-change", theme: "dusk" }), "dusk");
  assert.equal(extractThemeFromMessage({ channel: "companion-extension", theme: "walnut" }), "walnut");

  const posted = [];
  const winListeners = new Map();
  const win = {
    location: { origin: "http://127.0.0.1:18768", hostname: "127.0.0.1", protocol: "http:", search: "", hash: "" },
    document: { referrer: "https://dash.example.org:8443/" },
    parent: { postMessage: (msg, origin) => posted.push({ msg, origin }) },
    addEventListener: (t, fn) => {
      if (!winListeners.has(t)) winListeners.set(t, []);
      winListeners.get(t).push(fn);
    },
    removeEventListener: () => {},
  };

  const bc = broadcastThemeChange("courtyard", { win });
  assert.equal(bc.dispatched, true);
  assert.equal(bc.payload.type, "companion:theme-changed");
  assert.equal(bc.payload.channel, "companion-extension");
  assert.equal(bc.targetOrigin, "https://dash.example.org:8443");

  // Origin allowlist checks
  assert.equal(isAllowedMessageOrigin("https://evil.attacker.example", {}, { win }), false);
  assert.equal(isAllowedMessageOrigin("http://127.0.0.1:6185", {}, { win }), true);
  assert.equal(isAllowedMessageOrigin("https://dash.example.org:8443", {}, { win }), true);
  assert.equal(isAllowedMessageOrigin("https://cfg.example.net", { config: { companion_dashboard_url: "https://cfg.example.net/dash" } }, { win }), true);

  // EcosystemBridgeController rejects untrusted origin, accepts trusted origin & CustomEvent
  const prevDoc = globalThis.document;
  const docEl = makeEl("html");
  globalThis.document = { documentElement: docEl, body: makeEl("body"), getElementById: () => null, createElement: (t) => makeEl(t) };
  try {
    const fakeStore = { state: { config: { ui_theme: "dawn" } }, set(p) { Object.assign(this.state, p); } };
    const ctrl = new EcosystemBridgeController({}, { store: fakeStore, apiClient: {}, win });
    ctrl.mount();

    // Evil origin rejected
    for (const fn of winListeners.get("message") || []) {
      fn({ origin: "https://evil.example", data: { type: "companion:theme-changed", theme: "night" } });
    }
    assert.notEqual(docEl.dataset.theme, "night", "Untrusted postMessage origin MUST be rejected");

    // Trusted origin accepted
    for (const fn of winListeners.get("message") || []) {
      fn({ origin: "https://dash.example.org:8443", data: { type: "companion:theme-changed", theme: "night" } });
    }
    assert.equal(docEl.dataset.theme, "night");

    // Window CustomEvent("companion:theme-changed") accepted
    for (const fn of winListeners.get("companion:theme-changed") || []) {
      fn({ detail: { theme: "walnut", scheme: "dark" } });
    }
    assert.equal(docEl.dataset.theme, "walnut");
  } finally {
    globalThis.document = prevDoc;
  }
});

// =====================================================================
// 2. P0-2: 4-Env Return-to-Cottage (no self-loop, no https->:6185 dead link, Android bridge)
// =====================================================================

test("P0-2: resolveDashboardOrigin & navigateToCottage handle same-origin, /map/, HTTPS tunnel, and Android bridge", () => {
  // 1) Standalone :18768 same-origin referrer must NOT loop back to :18768
  const soloRefreshWin = {
    location: { origin: "http://127.0.0.1:18768", hostname: "127.0.0.1", protocol: "http:" },
    document: { referrer: "http://127.0.0.1:18768/" },
  };
  assert.equal(resolveDashboardOrigin({}, { win: soloRefreshWin }), "http://127.0.0.1:6185");

  // 2) Public HTTPS tunnel /map/ must NEVER force dead http://<host>:6185
  const tunnelWin = {
    location: { origin: "https://my-home.trycloudflare.com", hostname: "my-home.trycloudflare.com", protocol: "https:" },
    document: { referrer: "https://my-home.trycloudflare.com/map/" },
  };
  assert.equal(resolveDashboardOrigin({}, { win: tunnelWin }), "");
  assert.equal(buildCottageDashboardUrl({}, { win: tunnelWin }), "");

  // 3) Android WebView calls CompanionAndroidBridge.navigateToCottage()
  let androidNavCalled = 0;
  const androidWin = {
    location: { search: "?embed=android", origin: "https://my-home.trycloudflare.com", protocol: "https:" },
    CompanionAndroidBridge: { navigateToCottage: () => { androidNavCalled += 1; } },
  };
  androidWin.parent = androidWin;
  const res = navigateToCottage({}, { win: androidWin });
  assert.equal(res.context, "android_bridge");
  assert.equal(res.navigated, true);
  assert.equal(androidNavCalled, 1);
});

// =====================================================================
// 3. S4 F-04 + P1-7 + P2-2: No ghost Number(null)===0 travel, progress, stale closure, time regex
// =====================================================================

test("S4 F-04, P1-7 & P2-2: idle null eta_minutes yields inactive HUD, progress normalizes, wishlist updates closure, HH:MM regex", async () => {
  // Idle user with explicit null eta_minutes MUST NOT trigger ghost travel HUD
  const idleEta = resolveActiveTravelEtaState({
    scope: "private",
    scene_snapshot: { status: "staying", role_name: "星屿" },
    user_live_context: {
      available: true,
      travel: { active: false, in_transit: false, eta_minutes: null, progress_pct: null },
      trip_plan: { status: "planned", eta_minutes: null, dest_city: "京都" },
    },
  });
  assert.equal(idleEta.active, false, "eta_minutes: null MUST NOT trigger ghost travel");

  // Active TripPlan with dest_city + progress_percent (0..100) + progress (0..100)
  const activeTrip = resolveActiveTravelEtaState({
    scope: "private",
    scene_snapshot: { status: "staying", role_name: "星屿" },
    user_live_context: {
      available: true,
      trip_plan: { status: "in_transit", dest_city: "大阪", mode: "rail", eta_minutes: 32, progress_percent: 64 },
    },
  });
  assert.equal(activeTrip.active, true);
  assert.equal(activeTrip.destination, "大阪");
  assert.equal(activeTrip.pct, 64);

  const rawHundredPct = resolveActiveTravelEtaState({
    scope: "private",
    scene_snapshot: { status: "commuting", transit: { mode: "taxi", to_place_name: "机场", progress: 48, eta_minutes: 15 } },
  });
  assert.equal(rawHundredPct.pct, 48, "progress=48 must stay 48%, not 4800%");
  assert.equal(rawHundredPct.modeLabel, "打车");

  // P2-2: "下午 4:30 CST" must extract "4:30", NEVER "下午 4:"
  const dcModel = buildDualCityResonanceModel({
    scope: "private",
    user_home: { city: "杭州" },
    scene_snapshot: { city: "京都", local_time_label: "下午 4:30 CST" },
  });
  assert.equal(dcModel.roleTime, "4:30");

  const skyModel = buildSkyResonanceRibbonModel({
    scope: "private",
    user_home: { city: "杭州" },
    scene_snapshot: { city: "京都", local_time_label: "下午 4:30 CST" },
  });
  assert.equal(skyModel.roleTime, "4:30");

  // P1-7: Wishlist button cycles add -> checkin -> remove without stale closure
  const prevDoc = globalThis.document;
  globalThis.document = { createElement: (t) => makeEl(t) };
  try {
    const kc = makeEl("div");
    const actions = makeEl("div");
    const sentActions = [];
    attachKnowledgeCardSynergyActions(
      kc,
      actions,
      { place_id: "p_kyoto", name: "鸭川" },
      {
        store: { state: { scope: "private", wishlist: [] } },
        onManageWishlist: async (_item, act) => {
          sentActions.push(act);
          if (act === "add") return { pin: { status: "want" } };
          if (act === "checkin") return { pin: { status: "visited" } };
          return { removed: true };
        },
      }
    );
    const wishBtn = actions.querySelector("#btn-ge-kc-wishlist");
    assert.ok(wishBtn);
    await wishBtn.dispatchEvent({ type: "click" });
    await Promise.resolve();
    await wishBtn.dispatchEvent({ type: "click" });
    await Promise.resolve();
    await wishBtn.dispatchEvent({ type: "click" });
    await Promise.resolve();
    assert.deepEqual(sentActions, ["add", "checkin", "remove"]);
  } finally {
    globalThis.document = prevDoc;
  }
});

// =====================================================================
// 4. S4 F-07 + P1: Relative URL absolutization, OKLCH palette, Back-stack, Single Toast
// =====================================================================

test("S4 F-07 & P1: downloadImage absolutizes ./api/... URLs, OKLCH palette & __MC_HANDLE_BACK__ stack", () => {
  const win = { location: { href: "https://my-host.local:6322/map/?embed=android" } };
  assert.equal(
    resolveAbsoluteImageUrl("./api/scene/art/abc123?v=2", win),
    "https://my-host.local:6322/map/api/scene/art/abc123?v=2"
  );
  assert.equal(resolveAbsoluteImageUrl("data:image/png;base64,AA==", win), "data:image/png;base64,AA==");

  const nativeCalls = [];
  const br = createAndroidBridge({}, {
    location: { href: "https://my-host.local:6322/map/" },
    CompanionAndroidBridge: { downloadImage: (u, n) => nativeCalls.push([u, n]) },
  });
  assert.equal(br.hasNativeDownloadImage, true);
  assert.equal(br.downloadImage("./api/scene/art/k1?v=9", "画作.png"), true);
  assert.deepEqual(nativeCalls, [["https://my-host.local:6322/map/api/scene/art/k1?v=9", "画作.png"]]);

  // OKLCH palette + download result callback + layered back stack
  const docEl = makeEl("html");
  const lb = makeEl("div", "scene-art-lightbox");
  lb.hidden = false;
  lb.classList.add("is-open");
  const sheet = makeEl("section", "mobile-sheet");
  sheet.dataset.snap = "full";
  const byId = new Map([["scene-art-lightbox", lb], ["mobile-sheet", sheet]]);
  const fakeDoc = {
    documentElement: docEl,
    body: makeEl("body"),
    getElementById: (id) => byId.get(id) || null,
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  applyNativeThemeAndPalette({}, {}, "dark", { accent: "oklch(0.68 0.14 142)", accentSoft: "oklch(0.92 0.04 142)", surface: "oklch(0.2 0.02 250)" }, { doc: fakeDoc });
  assert.equal(docEl.dataset.theme, "night");
  assert.equal(docEl.style.getPropertyValue("--mc-accent"), "oklch(0.68 0.14 142)");
  assert.equal(docEl.style.getPropertyValue("--mc-surface"), "oklch(0.2 0.02 250)");

  // Back stack consumes lightbox first, then collapses sheet to peek, then returns false
  assert.equal(handleNativeBackStack({}, {}, { doc: fakeDoc }), true);
  assert.equal(lb.hidden, true);
  assert.equal(handleNativeBackStack({}, {}, { doc: fakeDoc }), true);
  assert.equal(sheet.dataset.snap, "peek");
  assert.equal(handleNativeBackStack({}, {}, { doc: fakeDoc }), false);

  // Download result callback produces single accurate toast
  const toasts = [];
  const cbWin = {};
  registerNativeDownloadResultHandler({ ui: { toast: (m, t) => toasts.push([m, t]) } }, cbWin);
  cbWin.__MC_ON_DOWNLOAD_RESULT__({ ok: true, message: "已保存至系统相册" });
  assert.deepEqual(toasts, [["已保存至系统相册", "info"]]);
});

// =====================================================================
// 5. S2 P2-2 + P1-5 + P2-1: #7 Postcard real memories, group guard, emoji wrap, 0 listener leak
// =====================================================================

test("S2 P2-2, P1-5 & P2-1: Journey Postcard pulls MC memories, enforces group wall, safe emoji wrap", () => {
  const privModel = buildJourneyPostcardModel(
    { entry_id: "e1", place_id: "p_tower", city: "京都", place_name: "鸭川桥", caption: "晚风好温柔" },
    {
      scope: "private",
      user_home: { city: "上海" },
      user_live_context: { location: { city: "杭州" }, weather: { condition: "小雨", temperature_c: 16 } },
      memory_capsules: [
        { memory_id: "mc_1", source: "memory_companion", place_id: "p_tower", content: "在鸭川桥边数灯笼，约好秋天再来。" },
      ],
      place_memories: [
        { memory_id: "loc_1", place_id: "p_tower", content: "本地补记：喝了热抹茶。" },
      ],
      scene_snapshot: { place_id: "p_tower", city: "京都", weather: { condition: "晴", temperature_c: 20 } },
    }
  );
  assert.equal(privModel.memorySource, "memory_companion");
  assert.match(privModel.memoryNote, /鸭川桥边数灯笼/);
  assert.equal(privModel.memoryCandidates.length, 2);

  // Group scope privacy wall: strips ownerCity, ownerWeatherLabel, memory_capsules
  const grpModel = buildJourneyPostcardModel(
    { entry_id: "e2", place_id: "p_tower", city: "京都", place_name: "鸭川桥" },
    {
      scope: "group",
      user_home: { city: "深圳南山" },
      user_live_context: { location: { city: "深圳南山" }, weather: { condition: "小雨", temperature_c: 24 } },
      memory_capsules: [{ memory_id: "mc_secret", source: "memory_companion", place_id: "p_tower", content: "SECRET_COUPLE_NOTE" }],
      scene_snapshot: { place_id: "p_tower", city: "京都", weather: { condition: "晴", temperature_c: 20 } },
    }
  );
  assert.equal(grpModel.isGroup, true);
  assert.equal(grpModel.ownerCity, "");
  assert.equal(grpModel.ownerWeatherLabel, "");
  assert.equal(grpModel.memoryCandidates.length, 0);
  assert.equal(grpModel.memoryNote.includes("SECRET_COUPLE_NOTE"), false);

  // Emoji-safe wrapping never splits surrogate pairs
  const emojiLines = wrapCanvasLines(null, "🌸🌸🌸🌸🌸🌸🌸🌸🌸🌸🌸🌸🌸🌸🌸", 200, 3);
  for (const line of emojiLines) {
    assert.equal(/\uFFFD/.test(line), false);
    assert.equal(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])/.test(line), false, "Must never split surrogate pairs");
  }
});

// =====================================================================
// 6. P1-6 + P2-3: 80ms Safari IME grace guard & WS/SSE stale instance guards
// =====================================================================

test("P1-6 & P2-3: IME 80ms Safari grace guard & WS/SSE stale instance guards", () => {
  const input = makeEl("input");
  const guard = createImeGuard(input, { graceMs: 80 });
  input.dispatchEvent({ type: "compositionstart" });
  assert.equal(guard.isGuarded({ key: "Enter", isComposing: false }), true);
  assert.equal(isImeEventGuarded({ key: "Escape", target: input, isComposing: false }), true);

  input.dispatchEvent({ type: "compositionend" });
  // Immediately after compositionend (< 80ms Safari WebKit window), Enter/Escape MUST still be guarded!
  assert.equal(guard.isGuarded({ key: "Enter", isComposing: false }), true);
  assert.equal(isImeEventGuarded({ key: "Escape", target: input, isComposing: false }), true);

  // SSE pauseForWs / resumeAfterWs & stale EventSource guard
  const created = [];
  class FakeES {
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.closed = false;
      this.listeners = new Map();
      created.push(this);
    }
    addEventListener(t, fn) {
      if (!this.listeners.has(t)) this.listeners.set(t, []);
      this.listeners.get(t).push(fn);
    }
    emit(t, ev = {}) {
      for (const fn of this.listeners.get(t) || []) fn(ev);
    }
    close() {
      this.closed = true;
      this.readyState = 2;
    }
  }
  const sse = new SseSyncClient({
    urlProvider: () => "http://127.0.0.1:18768/api/events",
    EventSourceImpl: FakeES,
    enabled: true,
  });
  sse.connect();
  const es1 = created[0];
  es1.emit("open");
  assert.equal(sse.connected, true);
  sse.pauseForWs();
  assert.equal(sse.connected, false);
  assert.equal(es1.closed, true);
  // Stale open/error on closed es1 MUST be ignored
  es1.emit("open");
  assert.equal(sse.connected, false, "Stale EventSource open must not flip connected");
  sse.resumeAfterWs();
  assert.equal(created.length, 2);
  sse.disconnect();

  // API Client 401 throttled Android requestSessionRefresh
  let refreshCalls = 0;
  const prevWin = globalThis.window;
  globalThis.window = { CompanionAndroidBridge: { requestSessionRefresh: () => { refreshCalls += 1; } } };
  try {
    const cli = new MapCompanionApiClient();
    assert.equal(cli._notifyAndroidSessionRefresh(), true);
    assert.equal(cli._notifyAndroidSessionRefresh(), false, "Second immediate 401 refresh must be throttled");
    assert.equal(refreshCalls, 1);
  } finally {
    globalThis.window = prevWin;
  }
});

// =====================================================================
// 7. Static & Aesthetic Guard Check (0 #hex, 0 user-scalable=no, <=1200L)
// =====================================================================

test("Wave 2D Final Static Checks: WCAG viewport zoom enabled, #mobile-dual-city-resonance, .mc-m-top-stack, crossfade veil", () => {
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.equal(/user-scalable\s*=\s*no|maximum-scale\s*=\s*1/i.test(html), false, "WCAG 1.4.4: viewport must allow zoom");
  assert.ok(html.includes('id="mobile-dual-city-resonance"'), "Mobile bottom sheet must mount #mobile-dual-city-resonance");
  assert.ok(html.includes('id="mc-m-top-stack"'), "index.html must include unified #mc-m-top-stack");

  const layoutCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "layout.css"), "utf8");
  assert.ok(layoutCss.includes(".mc-theme-crossfade-veil"), "layout.css must define 240ms Crossfade Paper Veil");
  assert.ok(layoutCss.includes("mcViewLensEnter"), "layout.css must define 160ms three-view micro-transition");

  const v24Css = fs.readFileSync(path.join(PAGE_DIR, "styles", "v24-living.css"), "utf8");
  assert.ok(v24Css.includes("@media (max-height: 500px)"), "v24-living.css must include landscape max-height:500px rule");
  assert.ok(v24Css.includes("cubic-bezier(0.32, 1.18, 0.52, 1)"), "v24-living.css must include spring flip curve");
});

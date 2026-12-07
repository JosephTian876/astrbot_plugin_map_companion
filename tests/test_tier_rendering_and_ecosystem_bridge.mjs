/**
 * Frontend unit tests for:
 * - 3-tier rendering resolution precedence (?tier= > safeStorage > tuning > config > hardware probe)
 * - Pure-text mode skipping mapEngine.init & mounting TextCompanionPanel (with group privacy stripping + 1-click switcher)
 * - Headless FPS (<30 for 5s) and mc:webgl-context-lost auto-step-down (at most once per session)
 * - PerformanceTunerPage 4-tier selector persistence
 * - Ecosystem bridge `/#/plugin-page/` fix, document.referrer dashboard derivation, 3-context Memory Galaxy navigation,
 *   non-wildcard postMessage targetOrigin, ?theme= + snapshot ui_theme boot sync, and :18768 comment hygiene
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  RENDER_TIER_STORAGE_KEY,
  _resetMapLibreVendorLoaderForTest,
  attachRenderTierLifecycle,
  createRenderTierWatchdog,
  ensureMapLibreVendorLoaded,
  normalizeRenderTier,
  resolveClientRenderTier,
  resolveMapLibreVendorSrc,
  setLocalRenderTierOverride,
} from "../pages/陪伴地图/js/render-tier-manager.js";
import { TextCompanionPanel } from "../pages/陪伴地图/js/text-companion-panel.js";
import { PerformanceTunerPage } from "../pages/陪伴地图/js/performance-tuner-page.js";
import {
  COTTAGE_PLUGIN_VIEW_HASH,
  EcosystemBridgeController,
  MEMORY_PLUGIN_VIEW_HASH,
  broadcastThemeChange,
  buildCottageDashboardUrl,
  buildMemoryDashboardUrl,
  navigateToCottage,
  navigateToMemoryGalaxy,
  resolveDashboardOrigin,
  resolveSafeParentOrigin,
} from "../pages/陪伴地图/js/ecosystem-bridge.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

function createMockElement(tagName = "div", id = "") {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const el = {
    tagName: String(tagName).toUpperCase(),
    id,
    className: "",
    hidden: false,
    dataset: {},
    innerHTML: "",
    textContent: "",
    children,
    parentNode: null,
    classList: {
      _set: new Set(),
      add(c) { this._set.add(c); },
      remove(c) { this._set.delete(c); },
      toggle(c, force) {
        if (force === undefined) return this._set.has(c) ? (this._set.delete(c), false) : (this._set.add(c), true);
        if (force) this._set.add(c); else this._set.delete(c);
        return Boolean(force);
      },
      contains(c) { return this._set.has(c); },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    appendChild(child) {
      child.parentNode = el;
      children.push(child);
      return child;
    },
    remove() {
      if (!el.parentNode) return;
      const idx = el.parentNode.children.indexOf(el);
      if (idx >= 0) el.parentNode.children.splice(idx, 1);
      el.parentNode = null;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(ev) {
      for (const fn of listeners.get(ev.type) || []) fn(ev);
    },
    querySelector(sel) {
      if (sel.startsWith("#")) {
        const targetId = sel.slice(1);
        for (const c of children) {
          if (c.id === targetId) return c;
          const nested = c.querySelector?.(sel);
          if (nested) return nested;
        }
      }
      return null;
    },
    querySelectorAll() { return []; },
  };
  return el;
}

function createMockDocument() {
  const head = createMockElement("head");
  const body = createMockElement("body");
  const byId = new Map();
  const doc = {
    hidden: false,
    referrer: "",
    documentElement: createMockElement("html"),
    head,
    body,
    createElement(tag) {
      const el = createMockElement(tag);
      return el;
    },
    getElementById(id) {
      if (byId.has(id)) return byId.get(id);
      return body.querySelector(`#${id}`) || head.querySelector(`#${id}`);
    },
    registerElement(el) {
      if (el.id) byId.set(el.id, el);
      return el;
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
  return doc;
}

test("3-Tier resolution enforces strict precedence: ?tier= > storage > tuning > config > hardware probe", () => {
  assert.equal(normalizeRenderTier("2d"), "flat");
  assert.equal(normalizeRenderTier("chat"), "text");
  assert.equal(normalizeRenderTier("3d"), "full");

  setLocalRenderTierOverride("auto"); // clear

  const strongCaps = { webgl2: true, webgl1: true, gpuTier: "discrete", deviceMemoryGb: 16, hardwareConcurrency: 12, saveData: false };
  const softCaps = { webgl2: true, webgl1: true, gpuTier: "software", deviceMemoryGb: 8, hardwareConcurrency: 8, saveData: false };
  const lowMemCaps = { webgl2: true, webgl1: true, gpuTier: "integrated", deviceMemoryGb: 4, hardwareConcurrency: 4, saveData: false };
  const noGlCaps = { webgl2: false, webgl1: false, gpuTier: "unknown", deviceMemoryGb: 2, hardwareConcurrency: 2, saveData: false };
  const saveDataCaps = { webgl2: true, webgl1: true, gpuTier: "discrete", deviceMemoryGb: 16, hardwareConcurrency: 12, saveData: true };

  // Hardware probes: Real 3D Earth ALWAYS active whenever WebGL is supported; ONLY no-WebGL falls back to text
  assert.equal(resolveClientRenderTier({ search: "", capabilities: strongCaps }).resolvedTier, "full");
  assert.equal(resolveClientRenderTier({ search: "", capabilities: softCaps }).resolvedTier, "full");
  assert.equal(resolveClientRenderTier({ search: "", capabilities: lowMemCaps }).resolvedTier, "full");
  assert.equal(resolveClientRenderTier({ search: "", capabilities: saveDataCaps }).resolvedTier, "full");
  assert.equal(resolveClientRenderTier({ search: "", litePerformanceMode: true, capabilities: strongCaps }).resolvedTier, "full");
  assert.equal(resolveClientRenderTier({ search: "", capabilities: noGlCaps }).resolvedTier, "text");

  // Config < tuning < storage < ?tier=
  assert.equal(resolveClientRenderTier({ search: "", configRenderTier: "flat", capabilities: strongCaps }).resolvedTier, "flat");
  assert.equal(resolveClientRenderTier({ search: "", configRenderTier: "flat", tuningRenderTier: "text", capabilities: strongCaps }).resolvedTier, "text");

  setLocalRenderTierOverride("flat");
  assert.equal(resolveClientRenderTier({ search: "", configRenderTier: "full", tuningRenderTier: "text", capabilities: strongCaps }).resolvedTier, "flat");
  assert.equal(resolveClientRenderTier({ search: "?tier=text", configRenderTier: "full", tuningRenderTier: "full", capabilities: strongCaps }).resolvedTier, "text");
  assert.equal(resolveClientRenderTier({ search: "?embed=text", capabilities: strongCaps }).resolvedTier, "text");
  setLocalRenderTierOverride("auto");
});

test("Text tier skips mapEngine.init completely, mounts TextCompanionPanel, strips group data, and supports 1-click switch", async () => {
  const prevDoc = globalThis.document;
  const doc = createMockDocument();
  const worldLayer = doc.registerElement(createMockElement("div", "map-layer-world"));
  const glSlot = doc.registerElement(createMockElement("div", "slot-tier1-maplibre"));
  doc.body.appendChild(worldLayer);
  doc.body.appendChild(glSlot);
  globalThis.document = doc;

  try {
    setLocalRenderTierOverride("auto");
    let mapInitCalls = 0;
    const switchedTiers = [];
    const storeState = {
      scope: "private",
      config: { render_tier: "text" },
      world: { world_id: "w1", name: "晨光海滨城", role_id: "r1", role_name: "小星" },
      scene_snapshot: {
        role_name: "小星",
        place_id: "p1",
        place_name: "现代暖光公寓",
        room_id: "living_1",
        room_name: "客厅",
        city: "晨光海滨城",
        weather: { condition: "晴朗", temperature_c: 21 },
        activity: "看书",
        status_line: "窗外有微风。",
        co_present: true,
        distance_arc: { label: "相距 12 km" },
      },
      places: [],
      indoor_spaces: [],
    };
    const fakeStore = {
      state: storeState,
      set(patch) { Object.assign(storeState, patch); },
    };
    const fakeApi = {
      getTextSummary: async () => ({
        scope: storeState.scope,
        role_name: "小星",
        place_name: "现代暖光公寓",
        room_name: "客厅",
        room_atmosphere: "暖黄台灯 · 窗边微风",
        past_visit_hint: "上次一起听雨",
        distance_arc: storeState.scope === "group" ? null : { label: "相距 12 km" },
        recent_album: storeState.scope === "group" ? [] : [{ place_name: "海堤", caption: "晚霞合影" }],
        rooms: [{ room_id: "living_1", name: "客厅", is_current: true, furniture_count: 5 }],
      }),
    };
    const fakeApp = {
      mapEngine: {
        initialized: false,
        init: async (_st, opts) => {
          mapInitCalls += 1;
          fakeApp.mapEngine.initialized = true;
          switchedTiers.push(opts?.renderTier);
        },
        updateState: () => {},
        resize: () => {},
      },
      ui: { toast: () => {} },
    };

    attachRenderTierLifecycle(fakeApp, fakeStore, fakeApi);
    const res = await fakeApp.resolveAndInitRenderTier({ config: { render_tier: "text" } });
    assert.equal(res.resolvedTier, "text");
    assert.equal(mapInitCalls, 0, "text tier must NOT call mapEngine.init");
    assert.equal(fakeApp.textCompanionPanel.mounted, true);
    assert.equal(glSlot.hidden, true, "map GL slot must be hidden in text tier");

    await fakeApp.textCompanionPanel.refreshSummary();
    assert.ok(fakeApp.textCompanionPanel.el.innerHTML.includes("暖黄台灯"));
    assert.ok(fakeApp.textCompanionPanel.el.innerHTML.includes("相距 12 km"));
    assert.ok(fakeApp.textCompanionPanel.el.innerHTML.includes("上次一起听雨"));

    // Group scope strips private distance, past_visit_hint, co-presence, and album
    storeState.scope = "group";
    await fakeApp.textCompanionPanel.refreshSummary();
    assert.ok(!fakeApp.textCompanionPanel.el.innerHTML.includes("相距 12 km"));
    assert.ok(!fakeApp.textCompanionPanel.el.innerHTML.includes("上次一起听雨"));
    assert.ok(!fakeApp.textCompanionPanel.el.innerHTML.includes("晚霞合影"));
    assert.ok(!fakeApp.textCompanionPanel.el.innerHTML.includes("正在同行"));

    // 1-click switch from text -> flat initializes mapEngine with { renderTier: "flat" }
    await fakeApp.switchRenderTier("flat");
    assert.equal(mapInitCalls, 1);
    assert.deepEqual(switchedTiers, ["flat"]);
    assert.equal(fakeApp.textCompanionPanel.mounted, false);
    assert.equal(glSlot.hidden, false);
    setLocalRenderTierOverride("auto");
  } finally {
    globalThis.document = prevDoc;
  }
});

test("Headless FPS watchdog NEVER auto-downgrades full -> flat on <30fps or mc:webgl-context-lost", () => {
  const listeners = new Map();
  const fakeWin = {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      listeners.set(type, (listeners.get(type) || []).filter((f) => f !== fn));
    },
    dispatch(type) {
      for (const fn of listeners.get(type) || []) fn({ type });
    },
  };

  // Case A: sustained < 30 FPS for 10s records telemetry but NEVER steps down
  const eventsA = [];
  const wdA = createRenderTierWatchdog({
    win: fakeWin,
    getActiveTier: () => "full",
    onStepDownToFlat: (info) => { eventsA.push(info); },
  });
  wdA.start();
  assert.equal(wdA.recordSample(22, 2000), false);
  assert.equal(wdA.recordSample(18, 5000), false);
  assert.equal(wdA.recordSample(12, 6000), false);
  assert.equal(wdA.hasSteppedDown, false);
  assert.equal(eventsA.length, 0);

  // Case B: mc:webgl-context-lost NEVER auto-downgrades tier (in-place recovery handles it)
  const eventsB = [];
  const wdB = createRenderTierWatchdog({
    win: fakeWin,
    getActiveTier: () => "full",
    onStepDownToFlat: (info) => eventsB.push(info),
  });
  wdB.start();
  fakeWin.dispatch("mc:webgl-context-lost");
  fakeWin.dispatch("mc:webgl-context-lost");
  assert.equal(eventsB.length, 0);
  assert.equal(wdB.hasSteppedDown, false);
});

test("PerformanceTunerPage renders & saves 4-tier render_tier selector", async () => {
  const posted = [];
  const mockData = {
    profile: "auto",
    resolved_profile: "balanced",
    render_tier: "auto",
    resolved_render_tier: "full",
    render_tiers: [
      { id: "auto", label: "自动匹配" },
      { id: "full", label: "完整 3D 地球" },
      { id: "flat", label: "轻量平面地图" },
      { id: "text", label: "纯文字陪伴模式" },
    ],
    overrides: {},
    values: {},
    baselines: { auto: {} },
    profiles: [],
    groups: [],
    fields: [],
    hardware: { cpu_count: 8, effective_memory_gib: 16, client: {} },
  };
  const page = new PerformanceTunerPage(null, {
    client: {
      get: async () => mockData,
      post: async (_route, body) => {
        posted.push(body);
        return { ...mockData, render_tier: body.render_tier, resolved_render_tier: body.render_tier };
      },
    },
  });
  const container = createMockElement("div");
  page.mount(container);
  await page.load();
  assert.ok(container.innerHTML.includes("data-tuning-render-tier=\"text\""));
  page.state.draftRenderTier = "flat";
  assert.equal(page._isDirty(), true);
  await page.save();
  assert.equal(posted.length, 1);
  assert.equal(posted[0].render_tier, "flat");
});

test("Ecosystem navigation uses /#/plugin-page/, derives referrer Dashboard URL, avoids wildcard postMessage, and supports 3-context Memory Galaxy", async () => {
  assert.ok(COTTAGE_PLUGIN_VIEW_HASH.startsWith("/#/plugin-page/astrbot_plugin_private_companion/"));
  assert.ok(MEMORY_PLUGIN_VIEW_HASH.startsWith("/#/plugin-page/astrbot_plugin_memory_companion/"));

  // Referrer derivation beats default :6185
  const refWin = {
    location: { hostname: "127.0.0.1" },
    document: { referrer: "https://astr.example.org:8443/#/dashboard" },
  };
  assert.equal(resolveDashboardOrigin({}, { win: refWin }), "https://astr.example.org:8443");
  assert.equal(resolveSafeParentOrigin({}, { win: refWin }), "https://astr.example.org:8443");
  assert.equal(
    buildCottageDashboardUrl({}, { win: refWin }),
    `https://astr.example.org:8443${COTTAGE_PLUGIN_VIEW_HASH}`
  );
  assert.ok(
    buildMemoryDashboardUrl({ geo_place_id: "p_cafe" }, {}, { win: refWin }).startsWith(
      `https://astr.example.org:8443${MEMORY_PLUGIN_VIEW_HASH}?view=inspect&geo_place_id=p_cafe`
    )
  );

  // Non-wildcard postMessage targetOrigin when referrer is known
  const posted = [];
  const iframeWin = {
    document: { referrer: "https://astr.example.org:8443/#/plugin-page/foo/bar" },
    parent: { postMessage: (msg, origin) => posted.push({ msg, origin }) },
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  broadcastThemeChange("walnut", { win: iframeWin });
  navigateToCottage({}, { win: iframeWin, ackTimeoutMs: 0 });
  const memIframe = navigateToMemoryGalaxy({ geo_place_id: "p1" }, { win: iframeWin, ackTimeoutMs: 0 });
  assert.equal(memIframe.context, "cottage_iframe");
  assert.equal(posted.length, 3);
  assert.deepEqual(
    posted.map((p) => p.origin),
    ["https://astr.example.org:8443", "https://astr.example.org:8443", "https://astr.example.org:8443"]
  );

  // Memory Galaxy Context 1: AstrBotPluginView
  const navCalls = [];
  const pvWin = {
    AstrBotPluginView: {
      navigatePluginView: async (plugin, page) => { navCalls.push([plugin, page]); return { ok: true }; },
    },
  };
  pvWin.parent = pvWin;
  const memPv = navigateToMemoryGalaxy({ geo_place_id: "p1" }, { win: pvWin });
  assert.equal(memPv.context, "astrbot_plugin_view");
  assert.deepEqual(navCalls, [["astrbot_plugin_memory_companion", "记忆面板"]]);

  // Memory Galaxy Context 3: Standalone open
  const opened = [];
  const soloWin = {
    location: { hostname: "192.168.1.9" },
    open: (url) => { opened.push(url); return {}; },
  };
  soloWin.parent = soloWin;
  const memSolo = navigateToMemoryGalaxy({ geo_place_id: "p1" }, { win: soloWin });
  assert.equal(memSolo.context, "standalone");
  assert.ok(opened[0].includes(":6185/#/plugin-page/astrbot_plugin_memory_companion/"));

  // Boot theme honors ?theme= and snapshot ui_theme
  const prevDoc = globalThis.document;
  const doc = createMockDocument();
  globalThis.document = doc;
  try {
    const store = { state: { config: {} }, set(p) { Object.assign(this.state, p); } };
    const bootWin = {
      location: { search: "", hash: "" },
      addEventListener: () => {},
      removeEventListener: () => {},
    };
    const ctrl = new EcosystemBridgeController({}, { store, apiClient: {}, win: bootWin });
    ctrl.mount();
    ctrl.syncState({ config: { ui_theme: "dusk" } });
    assert.equal(doc.documentElement.dataset.theme, "dusk");

    const urlWin = {
      location: { search: "?theme=night", hash: "" },
      addEventListener: () => {},
      removeEventListener: () => {},
    };
    const ctrlUrl = new EcosystemBridgeController({}, { store: { state: { config: {} }, set() {} }, apiClient: {}, win: urlWin });
    ctrlUrl.mount();
    assert.equal(doc.documentElement.dataset.theme, "night");
    ctrlUrl.syncState({ config: { ui_theme: "dawn" } });
    assert.equal(doc.documentElement.dataset.theme, "night", "?theme= URL override must take precedence on boot");
  } finally {
    globalThis.document = prevDoc;
  }

  // Hygiene: sse-sync-client.js has 0 stale :18765 references, ecosystem-bridge.js <= 600L
  const sseSrc = fs.readFileSync(path.join(REPO_ROOT, "pages/陪伴地图/js/sse-sync-client.js"), "utf8");
  assert.equal(/:18765\b/.test(sseSrc), false, "sse-sync-client.js must not retain stale :18765 port comments");
  const ecoLines = fs.readFileSync(path.join(REPO_ROOT, "pages/陪伴地图/js/ecosystem-bridge.js"), "utf8").split(/\r?\n/).length;
  assert.ok(ecoLines <= 600, `ecosystem-bridge.js must stay <= 600L, got ${ecoLines}L`);
  assert.equal(RENDER_TIER_STORAGE_KEY, "mc_render_tier_v1");
});

test("Runtime full -> flat switch calls setRenderTier('flat') without re-running mapEngine.init (no .initialized prop required)", async () => {
  const prevDoc = globalThis.document;
  const doc = createMockDocument();
  doc.body.appendChild(doc.registerElement(createMockElement("div", "map-layer-world")));
  globalThis.document = doc;
  try {
    setLocalRenderTierOverride("auto");
    let initCalls = 0;
    const setRenderTierCalls = [];
    const storeState = { scope: "private", config: { render_tier: "full" }, scene_snapshot: {}, places: [] };
    const fakeStore = { state: storeState, set(p) { Object.assign(storeState, p); } };
    const fakeApp = {
      mapEngine: {
        // Real MapEngineManager does NOT expose `.initialized`
        init: async () => { initCalls += 1; },
        setRenderTier: (t) => { setRenderTierCalls.push(t); },
        updateState: () => {},
        resize: () => {},
      },
      ui: { toast: () => {} },
    };

    attachRenderTierLifecycle(fakeApp, fakeStore, {});
    await fakeApp.resolveAndInitRenderTier({ config: { render_tier: "full" } });
    assert.equal(initCalls, 1);
    assert.equal(fakeApp._mapEngineBooted, true);

    await fakeApp.switchRenderTier("flat", { persistLocal: false });
    assert.equal(initCalls, 1, "full -> flat must NOT re-invoke mapEngine.init()");
    assert.deepEqual(setRenderTierCalls, ["flat"]);
    setLocalRenderTierOverride("auto");
  } finally {
    globalThis.document = prevDoc;
  }
});

test("Every CSS custom property in text-companion-panel.js is declared in tokens.css", () => {
  const panelSrc = fs.readFileSync(path.join(REPO_ROOT, "pages/陪伴地图/js/text-companion-panel.js"), "utf8");
  const tokensSrc = fs.readFileSync(path.join(REPO_ROOT, "pages/陪伴地图/styles/tokens.css"), "utf8");
  const definedVars = new Set(
    Array.from(tokensSrc.matchAll(/(--(?:mc|t|radius)-[a-z0-9-]+)\s*:/gi), (m) => m[1])
  );
  const usedVars = new Set(
    Array.from(panelSrc.matchAll(/var\(\s*(--[a-z0-9-]+)/gi), (m) => m[1])
  );
  assert.ok(usedVars.size >= 8, "text-companion-panel.js must style via canonical tokens");
  const missing = [...usedVars].filter((v) => !definedVars.has(v));
  assert.deepEqual(missing, [], `Undefined CSS variables in text-companion-panel.js: ${missing.join(", ")}`);
});

test("MapLibre vendor script is NOT synchronously loaded in index.html and lazy-loads only outside text tier", async () => {
  const html = fs.readFileSync(path.join(REPO_ROOT, "pages/陪伴地图/index.html"), "utf8");
  assert.ok(
    !/<script[^>]+src=["'][^"']*vendor\/maplibre-gl\.js["']/i.test(html),
    "index.html must NOT contain a synchronous <script> tag for vendor/maplibre-gl.js"
  );
  assert.ok(
    html.includes('name="mc-maplibre-vendor-src"') && html.includes("./vendor/maplibre-gl.js"),
    "index.html must declare local vendor path via mc-maplibre-vendor-src meta tag"
  );

  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  _resetMapLibreVendorLoaderForTest();

  const doc = createMockDocument();
  const injectedScripts = [];
  const origAppend = doc.head.appendChild.bind(doc.head);
  const win = {
    __MC_TEST_SCRIPT_LOADER__: true,
    maplibregl: undefined,
    location: { search: "" },
    navigator: {},
    document: doc,
  };
  doc.head.appendChild = (child) => {
    const res = origAppend(child);
    if (child.tagName === "SCRIPT") {
      injectedScripts.push(child);
      queueMicrotask(() => {
        win.maplibregl = { Map: function MockMap() {} };
        child.dispatchEvent({ type: "load" });
      });
    }
    return res;
  };
  const worldLayer = doc.registerElement(createMockElement("div", "map-layer-world"));
  doc.body.appendChild(worldLayer);
  globalThis.document = doc;
  globalThis.window = win;

  try {
    assert.equal(resolveMapLibreVendorSrc(doc), "./vendor/maplibre-gl.js");
    setLocalRenderTierOverride("auto");
    let initSawMapLibre = null;
    const storeState = { scope: "private", config: { render_tier: "text" }, scene_snapshot: {}, places: [] };
    const fakeStore = { state: storeState, set(p) { Object.assign(storeState, p); } };
    const fakeApp = {
      mapEngine: {
        init: async () => { initSawMapLibre = Boolean(win.maplibregl); },
        setRenderTier: () => {},
        updateState: () => {},
        resize: () => {},
      },
      ui: { toast: () => {} },
    };
    attachRenderTierLifecycle(fakeApp, fakeStore, {});
    await fakeApp.resolveAndInitRenderTier({ config: { render_tier: "text" } });
    assert.equal(injectedScripts.length, 0, "text tier boot must NOT inject maplibre-gl.js");
    assert.equal(win.maplibregl, undefined, "window.maplibregl must stay undefined in text tier");

    await fakeApp.switchRenderTier("flat", { persistLocal: false });
    assert.equal(injectedScripts.length, 1, "switching out of text tier must lazy-load maplibre-gl.js once");
    assert.equal(injectedScripts[0].src, "./vendor/maplibre-gl.js");
    assert.equal(initSawMapLibre, true, "mapEngine.init must see window.maplibregl after lazy load");

    const loadedAgain = await ensureMapLibreVendorLoaded({ win, doc });
    assert.equal(loadedAgain, true);
    assert.equal(injectedScripts.length, 1, "subsequent calls must be idempotent");
  } finally {
    _resetMapLibreVendorLoaderForTest();
    setLocalRenderTierOverride("auto");
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

test("StateStore.applyBootstrap preserves explicit URL ?theme= override and TextCompanionPanel renders summary/slice_text diary fields", async () => {
  const { store: storeSingleton } = await import("../pages/陪伴地图/js/state-store.js");
  const StoreCtor = storeSingleton.constructor;
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  const doc = createMockDocument();
  globalThis.document = doc;
  globalThis.window = { location: { search: "?tier=text&theme=night" } };
  try {
    const st = new StoreCtor();
    st.applyBootstrap({
      config: { ui_theme: "dawn", render_tier: "text" },
      world: { world_id: "w1", name: "晨光海滨城", theme_id: "dawn" },
      places: [],
    });
    assert.equal(st.state.config.ui_theme, "night", "URL ?theme=night must survive initial applyBootstrap");
    assert.equal(doc.documentElement.dataset.theme, "night");

    const worldLayer = doc.registerElement(createMockElement("div", "map-layer-world"));
    doc.body.appendChild(worldLayer);
    const panel = new TextCompanionPanel(null, {
      store: { state: { scope: "private", scene_snapshot: {}, places: [] } },
      apiClient: {
        getTextSummary: async () => ({
          scope: "private",
          recent_diary: [{ place_name: "海滨木栈道", time_label: "11:40", summary: "散步听海风", slice_text: "" }],
        }),
      },
      doc,
    });
    panel.mount(worldLayer);
    await panel.refreshSummary();
    assert.ok(panel.el.innerHTML.includes("海滨木栈道"), "diary place_name must render");
    assert.ok(panel.el.innerHTML.includes("散步听海风"), "diary summary field must render when text is absent");
  } finally {
    globalThis.window = prevWin;
    globalThis.document = prevDoc;
  }
});

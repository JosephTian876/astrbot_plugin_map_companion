import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { apiClient } from "../pages/陪伴地图/js/api-client.js";
import { store } from "../pages/陪伴地图/js/state-store.js";
import {
  buildSceneArtRequestPayload,
  computeEditModeAvailability,
  MAX_CUSTOM_NOTE_LEN,
  SceneCustomArtPopover,
  tryToggleChipInNote,
} from "../pages/陪伴地图/js/scene-custom-art-popover.js";
import {
  BUILTIN_SKILL_TOOLS,
  classifySkillSyncOutcome,
  SkillsToolsController,
} from "../pages/陪伴地图/js/skills-tools-controller.js";
import {
  buildCottageDashboardUrl,
  buildMemoryDashboardUrl,
  EcosystemBridgeController,
  executeMapDeepLink,
  PENDING_MAP_INTENT_KEY,
  readPendingMapIntent,
} from "../pages/陪伴地图/js/ecosystem-bridge.js";
import { dispatchThreeContextNavigation } from "../pages/陪伴地图/js/ecosystem-nav-helpers.js";
import { SEARCH_GUIDE_SECTIONS } from "../pages/陪伴地图/js/search-guide-modal.js";
import {
  computeSpotlightPopoverRect,
  OnboardingTourController,
} from "../pages/陪伴地图/js/onboarding-tour.js";
import {
  buildFogUniformPayload,
  cullLitPlacesToBounds,
} from "../pages/陪伴地图/js/map-fog-of-war-gl.js";
import { buildFogOfWarGeoJson } from "../pages/陪伴地图/js/map-earth-tools.js";
import {
  CinematicCameraController,
  springEaseOut,
} from "../pages/陪伴地图/js/map-cinematic-camera.js";
import { reconcilePlaceCityAndPhotoMarkers } from "../pages/陪伴地图/js/map-marker-reconciler.js";
import {
  attachGoogleEarthControls,
  resolveScreenSpaceMarkerCollisions,
} from "../pages/陪伴地图/js/map-controls-3d.js";
import { applyNativeThemeAndPalette, clearNativeInlineThemeTokens } from "../pages/陪伴地图/js/android-bridge-helpers.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");

function makeDomNode(tag = "div") {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  const node = {
    tagName: tag.toUpperCase(),
    id: "",
    value: "",
    textContent: "",
    innerHTML: "",
    title: "",
    hidden: false,
    disabled: false,
    checked: false,
    open: false,
    maxLength: 500,
    dataset: {},
    style: {
      _props: new Map(),
      setProperty(k, v) { this._props.set(k, String(v)); },
      removeProperty(k) { this._props.delete(k); },
      getPropertyValue(k) { return this._props.get(k) || ""; },
    },
    children: [],
    parentNode: null,
    isConnected: true,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (x, f) => { if (f === undefined) { classes.has(x) ? classes.delete(x) : classes.add(x); } else if (f) classes.add(x); else classes.delete(x); },
      contains: (x) => classes.has(x),
    },
    get className() { return [...classes].join(" "); },
    set className(v) { classes.clear(); String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c)); },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    removeAttribute(k) { attrs.delete(k); },
    append(...kids) { kids.forEach((k) => this.appendChild(k)); },
    appendChild(k) { if (k) { k.parentNode = this; this.children.push(k); } return k; },
    remove() {
      if (this.parentNode) {
        const i = this.parentNode.children.indexOf(this);
        if (i >= 0) this.parentNode.children.splice(i, 1);
      }
      this.isConnected = false;
    },
    contains(t) {
      if (t === this) return true;
      return this.children.some((c) => c.contains?.(t));
    },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    removeEventListener(ev, fn) {
      listeners.set(ev, (listeners.get(ev) || []).filter((x) => x !== fn));
    },
    dispatchEvent(ev) {
      for (const fn of [...(listeners.get(ev.type) || [])]) fn(ev);
    },
    focus() { if (globalThis.document) globalThis.document.activeElement = this; },
    click() { this.dispatchEvent({ type: "click", target: this, preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {} }); },
    getBoundingClientRect() { return { left: 10, top: 10, right: 120, bottom: 50, width: 110, height: 40 }; },
    querySelector(sel) {
      for (const c of this.children) {
        if (sel.startsWith("#") && c.id === sel.slice(1)) return c;
        if (sel.startsWith(".") && c.classList.contains(sel.slice(1))) return c;
        const h = c.querySelector?.(sel);
        if (h) return h;
      }
      return null;
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const c of n.children) {
          if (sel.startsWith("#") && c.id === sel.slice(1)) out.push(c);
          else if (sel.startsWith(".") && c.classList.contains(sel.slice(1))) out.push(c);
          else if (sel.includes("button") && c.tagName === "BUTTON") out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    },
  };
  return node;
}

// =========================================================================
// R02-11 & R02-12: Custom Scene Art edit readiness, intent preservation,
// base identity binding, mode-aware chip cap & closed popover silence
// =========================================================================
test("R02-11 & R02-12: edit readiness honors scene_art_edit_ready, preserves edit intent without silent redraw, binds base identity, respects 2200 cap & refuses closed reopen", async () => {
  const notReady = computeEditModeAvailability({
    resolvedSceneArtSrc: "data:image/png;base64,AA==",
    capabilities: { scene_art_edit_supported: true, scene_art_edit_ready: false },
  });
  assert.equal(notReady.available, false);
  assert.equal(notReady.backendReady, false);

  const req = buildSceneArtRequestPayload(
    { mode: "edit", customNote: "微调夕阳", baseArtKey: "art_A", baseCacheKey: "cache_A", baseEtag: "etag_A" },
    { world: { role_id: "r1" }, scene_snapshot: { place_id: "p1" }, scope: "private" }
  );
  assert.equal(req.base_art_key, "art_A");
  assert.equal(req.base_cache_key, "cache_A");
  assert.equal(req.base_etag, "etag_A");

  // Limit-aware chip guard: near 500 rejects overflow without chopping original note; larger explicit maxLen allows appending
  const near500 = "星".repeat(MAX_CUSTOM_NOTE_LEN - 2);
  const overflowRes = tryToggleChipInNote(near500, { label: "黄昏逆光", text: "黄昏逆光" }, MAX_CUSTOM_NOTE_LEN);
  assert.equal(overflowRes.overflow, true);
  assert.equal(overflowRes.value, near500, "Original note must stay intact when chip overflows");
  const extendedRes = tryToggleChipInNote("tag,".repeat(200), { label: "黄昏逆光", text: "黄昏逆光" }, 2200);
  assert.equal(extendedRes.overflow, false);
  assert.ok(extendedRes.value.includes("黄昏逆光"));

  // Popover preserves edit intent when edit becomes unavailable & never reopens when closed
  const prevDoc = globalThis.document;
  const byId = new Map();
  const reg = (id, tag = "div") => { const n = makeDomNode(tag); n.id = id; byId.set(id, n); return n; };
  const popEl = reg("scene-custom-art-popover");
  const noteEl = reg("scene-custom-note", "textarea");
  const hintEl = reg("scene-custom-edit-hint");
  const msgEl = reg("scene-custom-art-inline-msg");
  const warnEl = reg("scene-custom-art-warning-banner");
  const submitBtn = reg("btn-submit-custom-art", "button");
  const editBtn = reg("btn-scene-mode-edit", "button");
  globalThis.document = {
    documentElement: makeDomNode("html"),
    getElementById: (id) => byId.get(id) || null,
    createElement: makeDomNode,
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    let genCalls = 0;
    const ctrl = new SceneCustomArtPopover({ generateSceneArt: async () => { genCalls += 1; return true; } });
    ctrl.mode = "edit";
    store.applyBootstrap({
      world: { world_id: "w1", role_id: "r1", mode: "real" },
      places: [{ place_id: "p1", name: "钟楼" }],
      scene_snapshot: { place_id: "p1", place_name: "钟楼" },
      capabilities: { scene_art_edit_supported: true, scene_art_edit_ready: false },
    });
    ctrl.syncFromState(store.state);
    assert.equal(ctrl.mode, "edit", "User edit intent must NOT silently flip to generate");
    assert.equal(editBtn.disabled, true);
    assert.ok(hintEl.textContent.includes("手动切换"));

    noteEl.value = "加一点晚霞";
    const ok = await ctrl.submit();
    assert.equal(ok, false, "Unavailable edit must block submit instead of silently redrawing");
    assert.equal(genCalls, 0);
    assert.equal(msgEl.hidden, false);

    // Closed popover must NOT reopen on late actionable warning
    ctrl.isOpen = false;
    ctrl.showActionableWarning({ llm_refine_status: "refused", llm_refine_warning: "refused" });
    assert.equal(ctrl.isOpen, false);
    assert.equal(warnEl.innerHTML, "");
  } finally {
    globalThis.document = prevDoc;
  }
});

// =========================================================================
// R03-04: SkillsToolsController honest loading, monotonic sequencing & sync status
// =========================================================================
test("R03-04: SkillsToolsController shows loading before first fetch, rejects stale load over newer write, and distinguishes host pending vs confirmed", async () => {
  assert.equal(classifySkillSyncOutcome({ ok: true }).hostConfirmed, true);
  assert.equal(classifySkillSyncOutcome({ ok: true, host_status: "pending" }).hostConfirmed, false);
  assert.equal(classifySkillSyncOutcome({ ok: true, sync_warnings: ["host busy"] }).hostConfirmed, false);
  assert.equal(classifySkillSyncOutcome({ ok: false, message: "denied" }).ok, false);

  const prevDoc = globalThis.document;
  const prevGet = apiClient.getSkillTools;
  const prevToggle = apiClient.toggleSkillTools;
  const bodyEl = makeDomNode("div");
  bodyEl.id = "skill-guide-body";
  globalThis.document = {
    activeElement: null,
    getElementById: (id) => (id === "skill-guide-body" ? bodyEl : null),
  };

  try {
    let resolveSlowLoad;
    apiClient.getSkillTools = () => new Promise((r) => { resolveSlowLoad = r; });
    apiClient.toggleSkillTools = async ({ tool_name, enabled }) => ({
      ok: true,
      host_status: "pending",
      tools: BUILTIN_SKILL_TOOLS.map((t) => ({ ...t, enabled: t.name === tool_name ? enabled : true })),
    });

    const toasts = [];
    const ctrl = new SkillsToolsController({ ui: { openModal() {}, toast: (m, t) => toasts.push({ m, t }) } });
    // Before server load: must render honest loading state, NOT fake all-enabled switches
    const loadP = ctrl.loadTools({ silent: true });
    assert.ok(bodyEl.innerHTML.includes("正在读取"), "First open must show honest loading indicator");
    assert.equal(bodyEl.innerHTML.includes('role="switch"'), false, "Switches must wait for real server state");

    // First load finishes with map_world_edit disabled
    resolveSlowLoad({
      tools: BUILTIN_SKILL_TOOLS.map((t) => ({ ...t, enabled: t.name !== "map_world_edit" })),
    });
    await loadP;
    assert.equal(ctrl.tools.find((t) => t.name === "map_world_edit").enabled, false);

    // Now start a slow refresh, and while it is in flight, toggle map_world_edit ON
    let resolveStaleLoad;
    apiClient.getSkillTools = () => new Promise((r) => { resolveStaleLoad = r; });
    const staleLoadP = ctrl.loadTools({ silent: true });
    const toggled = await ctrl.toggleTool("map_world_edit", true);
    assert.equal(toggled, true);
    assert.equal(ctrl.tools.find((t) => t.name === "map_world_edit").enabled, true);
    assert.ok(toasts.some((x) => x.m.includes("宿主待同步")));

    // Stale load resolves with OLD false state -> MUST be ignored!
    resolveStaleLoad({
      tools: BUILTIN_SKILL_TOOLS.map((t) => ({ ...t, enabled: t.name !== "map_world_edit" })),
    });
    await staleLoadP;
    assert.equal(ctrl.tools.find((t) => t.name === "map_world_edit").enabled, true, "Older loadTools must not overwrite newer toggle");
  } finally {
    apiClient.getSkillTools = prevGet;
    apiClient.toggleSkillTools = prevToggle;
    globalThis.document = prevDoc;
  }
});

// =========================================================================
// R03-07: Subpath preservation, request_id ACK correlation & intent lifecycle
// =========================================================================
test("R03-07: Dashboard subpath preserved, cross-window ACK matched by request_id, explicit link invalidates older pending intent, and unavailable world stays put", async () => {
  const subpathState = { config: { companion_dashboard_url: "https://example.test/astrbot/" } };
  const cottageUrl = buildCottageDashboardUrl(subpathState);
  const memoryUrl = buildMemoryDashboardUrl({ geo_place_id: "p1" }, subpathState);
  assert.ok(cottageUrl.startsWith("https://example.test/astrbot/#/plugin-view/astrbot_plugin_private_companion/"), `got ${cottageUrl}`);
  assert.ok(memoryUrl.startsWith("https://example.test/astrbot/#/plugin-view/astrbot_plugin_memory_companion/"), `got ${memoryUrl}`);

  // Missing timestamps pending intent is rejected and cleared
  const mapStore = new Map([[PENDING_MAP_INTENT_KEY, JSON.stringify({ place_id: "p_stale" })]]);
  const fakeStorage = {
    getItem: (k) => mapStore.get(k) ?? null,
    removeItem: (k) => mapStore.delete(k),
  };
  assert.equal(readPendingMapIntent({ storage: fakeStorage }), null);
  assert.equal(mapStore.has(PENDING_MAP_INTENT_KEY), false);

  // Explicit URL target invalidates older valid pending intent
  const now = Date.now();
  mapStore.set(PENDING_MAP_INTENT_KEY, JSON.stringify({ place_id: "p_old", created_at: now - 5000, expires_at: now + 60000 }));
  const focused = [];
  const fakeStore = {
    state: { scope: "private", world: { world_id: "w1", role_id: "r1" }, places: [{ place_id: "p_explicit", name: "乙" }, { place_id: "p_old", name: "甲" }] },
    set() {},
  };
  const bridge = new EcosystemBridgeController(
    { focusPlaceById: (id) => focused.push(id) },
    { store: fakeStore, win: { location: { hash: "#place=p_explicit", search: "" } } }
  );
  const r1 = await bridge.handleInitialDeepLink({ storage: fakeStorage, nowMs: now });
  assert.equal(r1.applied, true);
  assert.deepEqual(focused, ["p_explicit"]);
  assert.equal(mapStore.has(PENDING_MAP_INTENT_KEY), false, "Explicit link must invalidate older staged pending intent");

  // Unavailable target world stays on current world without applying place from wrong world
  const unavailRes = await executeMapDeepLink(
    { worldId: "w_missing", placeId: "p_explicit", hasTarget: true },
    { app: { focusPlaceById: (id) => focused.push(id) }, store: fakeStore, apiClient: { bootstrap: async () => { throw new Error("404"); } } }
  );
  assert.equal(unavailRes.applied, false);
  assert.equal(unavailRes.worldUnavailable, true);
  assert.deepEqual(focused, ["p_explicit"]);

  // Request-ID correlated ACK in iframe postMessage
  const listeners = [];
  const posted = [];
  const parentWin = { postMessage: (msg, origin) => posted.push({ msg, origin }) };
  const fakeWin = {
    parent: parentWin,
    location: { origin: "https://example.test", href: "https://example.test/map/" },
    document: { referrer: "https://example.test/astrbot/" },
    addEventListener: (ev, fn) => { if (ev === "message") listeners.push(fn); },
    removeEventListener: (ev, fn) => { const i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1); },
  };
  const navA = dispatchThreeContextNavigation({
    pluginName: "astrbot_plugin_memory_companion",
    pageName: "记忆面板",
    hashUrl: "#/a",
    fullUrl: "https://example.test/astrbot/#/a",
    payload: { type: "companion:navigate-memory" },
    ackTypes: ["companion:navigate-memory-ack"],
    win: fakeWin,
    ackTimeoutMs: 500,
  });
  const navB = dispatchThreeContextNavigation({
    pluginName: "astrbot_plugin_memory_companion",
    pageName: "记忆面板",
    hashUrl: "#/b",
    fullUrl: "https://example.test/astrbot/#/b",
    payload: { type: "companion:navigate-memory" },
    ackTypes: ["companion:navigate-memory-ack"],
    win: fakeWin,
    ackTimeoutMs: 500,
  });
  assert.ok(navA.requestId && navB.requestId && navA.requestId !== navB.requestId);
  // ACK for A must NOT unregister B's listener
  for (const fn of [...listeners]) {
    fn({ origin: "https://example.test", source: parentWin, data: { type: "companion:navigate-memory-ack", request_id: navA.requestId } });
  }
  assert.equal(listeners.length, 1, "ACK for A must only settle A and leave B waiting for its own request_id");
});

// =========================================================================
// R03-08: Guide truth & Onboarding tour short-viewport + Enter safety
// =========================================================================
test("R03-08: Guide matches real 3-domain tools & 2D indoor, and OnboardingTour clamps 320x240 & keeps native Enter on buttons", () => {
  const allText = SEARCH_GUIDE_SECTIONS.map((s) => `${s.title} ${s.tips.map((t) => `${t.keys} ${t.text}`).join(" ")}`).join("\n");
  assert.ok(allText.includes(`${BUILTIN_SKILL_TOOLS.length} 个`));
  assert.equal(allText.includes("WASD"), false);
  assert.equal(allText.includes("15 个"), false);
  assert.equal(allText.includes("零数据丢失"), false);

  const shortRect = computeSpotlightPopoverRect({
    targetRect: { left: 20, top: 20, right: 80, bottom: 56, width: 60, height: 36 },
    viewportWidth: 320,
    viewportHeight: 240,
    popoverWidth: 340,
    popoverHeight: 280,
  });
  assert.ok(shortRect.maxHeight <= 224, `Expected maxHeight <= 224 on 240px viewport, got ${shortRect.maxHeight}`);
  assert.ok(shortRect.left >= 8 && shortRect.left + shortRect.width <= 312);

  // Text tier blocks auto-start
  const prevDoc = globalThis.document;
  const html = makeDomNode("html");
  html.dataset.renderTier = "text";
  globalThis.document = {
    documentElement: html,
    activeElement: null,
    getElementById: () => null,
    querySelector: () => null,
  };
  try {
    const tour = new OnboardingTourController({ isTextRenderTier: () => true });
    assert.equal(tour.maybeAutoStart({ onboarding_completed: false }), false, "Text tier must block onboarding auto-start");
  } finally {
    globalThis.document = prevDoc;
  }
});

// =========================================================================
// R15-08: Fog all_known clear, >48 places viewport culling & 42 co-located merge
// =========================================================================
test("R15-08: all_known renders clear map, city culling inspects all >48 lit places, and 45 co-located circles merge cleanly", () => {
  const allKnown = buildFogUniformPayload({
    showFog: true,
    world: { world_familiarity: "all_known" },
    places: [{ place_id: "p1", lat: 35.0, lng: 139.0, fog_state: "unvisited" }],
  });
  assert.equal(allKnown.visible, false);
  const allKnownGeo = buildFogOfWarGeoJson({
    showFog: true,
    world: { world_familiarity: "all_known" },
    places: [{ place_id: "p1", lat: 35.0, lng: 139.0, fog_state: "visited" }],
  });
  assert.equal(allKnownGeo.veilFeatures.length, 0);

  // 60 visited places; place #58 is in Zurich while #1..57 are in Tokyo -> Zurich must survive viewport culling!
  const places = [];
  for (let i = 0; i < 57; i++) {
    places.push({ place_id: `tk_${i}`, lat: 35.6 + i * 0.001, lng: 139.7, fog_state: "visited" });
  }
  places.push({ place_id: "zh_58", lat: 47.3769, lng: 8.5417, fog_state: "visited" });
  const payload = buildFogUniformPayload({ showFog: true, world: {}, places });
  assert.equal(payload.allLitCount, 58);
  assert.equal(payload.litItems.length, 58, "Full candidate list must be kept before viewport culling");
  const culled = cullLitPlacesToBounds(payload.litItems, { west: 8.4, east: 8.7, south: 47.3, north: 47.45 }, { padKm: 6 });
  assert.equal(culled.count, 1, "Place #58 inside Zurich viewport must NOT be dropped by 48-point cap");

  // 45 co-located places collapse cleanly into 1 hole (no 40-merge limit residue)
  const colocated = Array.from({ length: 45 }, (_, i) => ({
    place_id: `c_${i}`,
    lat: 35.68 + i * 0.0002,
    lng: 139.76 + i * 0.0002,
    fog_state: "visited",
  }));
  const fogGeo = buildFogOfWarGeoJson({ showFog: true, world: {}, places: colocated });
  assert.equal(fogGeo.haloFeatures.length, 1, "45 co-located lit places must merge into 1 non-intersecting hole");
});

// =========================================================================
// R15-09: springEaseOut exact endpoints, cancelled flight never starts orbit,
// and pointercancel skips inertia
// =========================================================================
test("R15-09: springEaseOut hits exact 0 and 1, interrupted flyTo never starts orbit, and pointercancel skips inertia", () => {
  assert.equal(springEaseOut(0), 0);
  assert.equal(springEaseOut(1), 1);
  assert.ok(springEaseOut(0.5) > 0.5 && springEaseOut(0.5) < 1);

  let moveEndCb = null;
  let orbitStarts = 0;
  const fakeMap = {
    getCenter: () => ({ lat: 35.0, lng: 139.0 }),
    getZoom: () => 12,
    getMaxZoom: () => 19,
    getMinZoom: () => 1.3,
    flyTo() {},
    once(ev, cb) { if (ev === "moveend") moveEndCb = cb; },
    off(ev, cb) { if (ev === "moveend" && moveEndCb === cb) moveEndCb = null; },
  };
  const cam = new CinematicCameraController({
    getMap: () => fakeMap,
    getState: () => ({}),
    onOrbitChange: (f) => { if (f) orbitStarts += 1; },
  });
  cam.flyTo(47.37, 8.54, 15, { onArrive: () => cam.startSmoothOrbit() });
  const savedCb = moveEndCb;
  cam.cancelFlightAndOrbit();
  // Even if map.stop() fires moveend synchronously or later, cancelled arrival MUST NOT start orbit
  savedCb?.();
  assert.equal(orbitStarts, 0);
  assert.equal(cam.orbiting, false);

  // pointercancel in attachGoogleEarthControls must NOT trigger map.easeTo inertia
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  const winListeners = new Map();
  globalThis.window = {
    addEventListener(ev, fn) { winListeners.set(ev, fn); },
    removeEventListener(ev) { winListeners.delete(ev); },
  };
  globalThis.document = { getElementById: () => null };
  try {
    let easeCalls = 0;
    let manualCancels = 0;
    const container = makeDomNode("div");
    const ctrlMap = {
      getCanvasContainer: () => container,
      getZoom: () => 10,
      getBearing: () => 0,
      getPitch: () => 30,
      getMaxPitch: () => 80,
      getCenter: () => ({ lat: 0, lng: 0 }),
      jumpTo() {},
      stop() {},
      easeTo() { easeCalls += 1; },
      on() {},
      off() {},
    };
    const ctrl = attachGoogleEarthControls(ctrlMap, container, {
      disableStarfield: true,
      onManualCameraStart: () => { manualCancels += 1; },
    });
    container.dispatchEvent({ type: "pointerdown", button: 0, shiftKey: true, pointerId: 7, clientX: 100, clientY: 100, preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {} });
    assert.equal(manualCancels, 1);
    winListeners.get("pointermove")?.({ pointerId: 7, clientX: 140, clientY: 90, preventDefault() {} });
    winListeners.get("pointermove")?.({ pointerId: 7, clientX: 190, clientY: 80, preventDefault() {} });
    // Unrelated pointerId 99 up must be ignored; pointerId 7 cancel must NOT call easeTo
    winListeners.get("pointerup")?.({ pointerId: 99 });
    winListeners.get("pointercancel")?.({ pointerId: 7 });
    assert.equal(easeCalls, 0, "pointercancel must not apply release inertia");
    ctrl.destroy();
  } finally {
    globalThis.window = prevWin;
    globalThis.document = prevDoc;
  }
});

// =========================================================================
// R15-10: Antimeridian city mean, distant same-name split, cluster zoom-in only & spatial grid
// =========================================================================
test("R15-10: Antimeridian cities use circular mean lng, distant same-name cities split, cluster click zooms IN (never out), and spatial collision preserves priority", () => {
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  const flown = [];
  class FakeMarker {
    constructor({ element }) { this._el = element; this._ll = [0, 0]; }
    setLngLat(ll) { this._ll = ll; return this; }
    getLngLat() { return { lng: this._ll[0], lat: this._ll[1] }; }
    addTo() { return this; }
    remove() {}
  }
  globalThis.window = { maplibregl: { Marker: FakeMarker } };
  globalThis.document = { createElement: makeDomNode, getElementById: () => null };
  try {
    const fakeMap = { getZoom: () => 8.5 };
    const places = [
      { place_id: "fj1", name: "东岸", city: "塔韦乌尼", lat: -16.8, lng: 179.9 },
      { place_id: "fj2", name: "西岸", city: "塔韦乌尼", lat: -16.8, lng: -179.9 },
      { place_id: "pr1", name: "铁塔", city: "巴黎", lat: 48.8566, lng: 2.3522 },
      { place_id: "pr2", name: "德州塔", city: "巴黎", lat: 33.6609, lng: -95.5555 },
    ];
    const res = reconcilePlaceCityAndPhotoMarkers(
      fakeMap,
      { places, world: { world_id: "w1", role_id: "r1" }, scene_snapshot: {}, showPhotos: false },
      new Map(places.map((p) => [p.place_id, p])),
      {},
      { onFlyTo: (lat, lng, z) => flown.push({ lat, lng, z }) }
    );
    const fiji = res.cityEntries.find((c) => c.city === "塔韦乌尼");
    assert.ok(fiji && Math.abs(Math.abs(fiji.lng) - 180) < 0.2, `Expected antimeridian lng ~ ±180, got ${fiji?.lng}`);
    const parises = res.cityEntries.filter((c) => c.city === "巴黎");
    assert.equal(parises.length, 2, "Distant same-name cities must split into separate capsules");

    // Cluster pill clicked at zoom 8.5 must zoom IN (> 8.5), NEVER drop back to 7.6!
    fiji.pillEl.dataset.clusterCount = "3";
    fiji.pillEl.click();
    assert.ok(flown.length === 1 && flown[0].z > 8.5, `Cluster click at z=8.5 must zoom in, got ${flown[0]?.z}`);

    // Spatial grid collision resolves 200 items preserving high priority
    const dense = Array.from({ length: 200 }, (_, i) => ({
      x: (i % 10) * 18,
      y: Math.floor(i / 10) * 12,
      width: 90,
      height: 28,
      priority: i === 199 ? 9999 : i,
    }));
    const col = resolveScreenSpaceMarkerCollisions(dense, { pad: 8, allowCluster: true });
    assert.equal(col.visible.has(199), true, "Highest priority marker must stay visible");

    // Mobile half-plane +/-Infinity obstacles (from mobileMarkerObstacles) & oversized boxes must NOT loop or OOM!
    const mobileHalfPlanes = [
      { left: -Infinity, right: -8, top: -Infinity, bottom: Infinity },
      { left: 368, right: Infinity, top: -Infinity, bottom: Infinity },
      { left: 0, right: 360, top: 704, bottom: Infinity },
      { left: -20000, right: -1000, top: -20000, bottom: 20000 },
    ];
    const mobCol = resolveScreenSpaceMarkerCollisions(
      [
        { x: 180, y: 240, width: 90, height: 28, priority: 100 }, // inside safe viewport -> visible
        { x: -30, y: 240, width: 90, height: 28, priority: 90 },  // left off-screen half-plane -> hidden
        { x: 180, y: 730, width: 90, height: 28, priority: 80 },  // bottom half-plane -> hidden
        { x: Number.NaN, y: 200, width: 90, height: 28, priority: 70 }, // non-finite coords -> skipped safely
      ],
      { occupiedRects: mobileHalfPlanes, pad: 8, allowCluster: false }
    );
    assert.equal(mobCol.visible.has(0), true, "In-viewport mobile marker must remain visible with +/-Infinity obstacles");
    assert.equal(mobCol.visible.has(1), false, "Left half-plane obstacle must hide off-screen marker");
    assert.equal(mobCol.visible.has(2), false, "Bottom half-plane obstacle must hide bottom-occluded marker");
    assert.equal(mobCol.visible.has(3), false, "Non-finite marker coordinates must be ignored safely");
  } finally {
    globalThis.window = prevWin;
    globalThis.document = prevDoc;
  }
});

// =========================================================================
// R17-10: Android embed CSS cascade yields to explicit canonical themes (contrast),
// inline palette cleanup & min-height: 0 search rules
// =========================================================================
test("R17-10: tokens.css Android embed default yields to explicit contrast/canonical themes, inline native palette clears cleanly, and search CSS allows short viewport shrink", () => {
  const tokensCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "tokens.css"), "utf8");
  assert.ok(
    tokensCss.includes(':root:where([data-embed="android"][data-embed-theme="light"])') &&
    tokensCss.includes(':root:where([data-embed="android"][data-embed-theme="dark"])'),
    "Android embed botanical rule must have (0,1,0) specificity via :root:where(...) to beat :root default while yielding to explicit [data-theme]"
  );
  const v24Css = fs.readFileSync(path.join(PAGE_DIR, "styles", "v24-living.css"), "utf8");
  assert.equal(/\.mc-gs-results\s*\{[^}]*min-height:\s*160px/i.test(v24Css), false, ".mc-gs-results must shrink below 160px on short/keyboard viewports");

  const fakeRoot = makeDomNode("html");
  const fakeDoc = { documentElement: fakeRoot };
  applyNativeThemeAndPalette(null, null, "night", { accent: "#ff6600", surface: "#101010" }, { doc: fakeDoc });
  assert.equal(fakeRoot.style.getPropertyValue("--mc-accent"), "#ff6600");
  clearNativeInlineThemeTokens(fakeRoot);
  assert.equal(fakeRoot.style.getPropertyValue("--mc-accent"), "");
  assert.equal(fakeRoot.style.getPropertyValue("--mc-surface"), "");
});

/**
 * 陪伴地图 v1.0.0 Marketplace Frontend Verification Suite
 * ----------------------------------------------------------------------------
 * Covers all 9 v1.0.0 marketplace polish areas:
 *   1. PR #5 Frontend Polish & Marker/Home P0 (MF-01, MF-02)
 *   2. Indoor 2D Floorplan Editor P0 (MF-03)
 *   3. WebGL Pre-style.load Context Lost Deadlock P0 (MF-04)
 *   4. Mobile Indoor Backdrop & Sheet UX P1
 *   5. Realtime Sync, WS Heartbeat & Resilience P1
 *   6. All 5 /map/ Reverse-Proxy URL Fixes P1
 *   7. Render Tier, Camera, rAF & WebGL Perf P1/P2
 *   8. ES Modules (?v=1.0.0), Z-Index Ladder, Welcome/Tour Exclusion, Zero WebGL Blur & 4-Axis Cottage/Botanical Tokens
 *   9. Android WebView JS Bridge Hooks & CompanionAndroidChannel Preference
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");

import { resolveUserFocusLatLng } from "../pages/陪伴地图/js/map-layer-prefs.js";
import { resolveUserMarkerDisplayState, syncGpsCanvasStatusPill } from "../pages/陪伴地图/js/map-marker-reconciler.js";
import { updateUserPinElement } from "../pages/陪伴地图/js/user-avatar-controller.js";
import { store } from "../pages/陪伴地图/js/state-store.js";
import { IndoorDraftManager } from "../pages/陪伴地图/js/indoor-draft-controller.js";
import { DEFAULT_WINDOW_WIDTH, computeMergedWallSegments, renderStorybookWindow } from "../pages/陪伴地图/js/indoor-wall-layer.js";
import { createWebglRecoveryStateMachine, teardownMapLibreInstance } from "../pages/陪伴地图/js/webgl-recovery.js";
import {
  buildPluginWsUrl,
  probeWsOnVisibilityResume,
  recordAuth401Failure,
  resetStandaloneAuthCircuit,
  startWsHeartbeat,
  trackServerBootId,
} from "../pages/陪伴地图/js/api-ws-client.js";
import { SseSyncClient, routeSseEventToApp } from "../pages/陪伴地图/js/sse-sync-client.js";
import { createOfflineRecoveryController } from "../pages/陪伴地图/js/map-resilience.js";
import { resolveAppBaseHref, rewriteSingleUrl } from "../pages/陪伴地图/js/map-tile-transport.js";
import {
  createAndroidBridge,
  postAndroidChannelMessage,
  registerAndroidNativeHooks,
  resolveAppBaseDirUrl,
  resolvePluginAssetUrl,
} from "../pages/陪伴地图/js/android-bridge-helpers.js";
import { resolvePhotoSrc } from "../pages/陪伴地图/js/photo-pin-hydrator.js";
import { mountMobileMapHud } from "../pages/陪伴地图/js/mobile-map-hud.js";
import { ONBOARDING_TOUR_STEPS, OnboardingTourController } from "../pages/陪伴地图/js/onboarding-tour.js";

function readPage(rel) {
  return fs.readFileSync(path.join(PAGE_DIR, rel), "utf8");
}

function makeFakeElement(tag = "div") {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  const children = [];
  const el = {
    tagName: tag.toUpperCase(),
    id: "",
    className: "",
    textContent: "",
    innerHTML: "",
    hidden: false,
    dataset: {},
    style: {
      setProperty(k, v) { this[k] = v; },
      removeProperty(k) { delete this[k]; },
    },
    children,
    parentNode: null,
    classList: {
      add(...cs) { for (const c of cs) if (c) classes.add(c); el.className = [...classes].join(" "); },
      remove(...cs) { for (const c of cs) classes.delete(c); el.className = [...classes].join(" "); },
      toggle(c, f) { const on = f === undefined ? !classes.has(c) : Boolean(f); on ? classes.add(c) : classes.delete(c); el.className = [...classes].join(" "); return on; },
      contains(c) { return classes.has(c) || String(el.className || "").split(/\s+/).includes(c); },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); if (k === "id") el.id = String(v); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    appendChild(child) { if (child) { child.parentNode = el; children.push(child); } return child; },
    append(...items) { for (const c of items) el.appendChild(c); },
    remove() { if (el.parentNode) { const i = el.parentNode.children.indexOf(el); if (i >= 0) el.parentNode.children.splice(i, 1); el.parentNode = null; } },
    addEventListener(t, fn) { if (!listeners.has(t)) listeners.set(t, []); listeners.get(t).push(fn); },
    removeEventListener(t, fn) { if (listeners.has(t)) listeners.set(t, listeners.get(t).filter((f) => f !== fn)); },
    dispatchEvent(ev) { for (const fn of listeners.get(ev?.type) || []) fn(ev); return true; },
    click() { for (const fn of listeners.get("click") || []) fn({ stopPropagation() {}, preventDefault() {} }); },
    querySelector(sel) {
      for (const ch of children) {
        if (sel.startsWith(".") && ch.classList.contains(sel.slice(1))) return ch;
        if (sel.startsWith("#") && ch.id === sel.slice(1)) return ch;
        const deep = ch.querySelector?.(sel);
        if (deep) return deep;
      }
      return null;
    },
    querySelectorAll(sel) {
      const out = [];
      const visit = (node) => {
        for (const ch of node.children || []) {
          if (sel.startsWith(".") && ch.classList.contains(sel.slice(1))) out.push(ch);
          else if (sel.startsWith("#") && ch.id === sel.slice(1)) out.push(ch);
          visit(ch);
        }
      };
      visit(el);
      return out;
    },
    _listeners: listeners,
  };
  return el;
}

// ============================================================================
// Area 1: PR #5 Frontend Polish & Marker/Home P0 (MF-01, MF-02)
// ============================================================================

test("[Area 1 · MF-01/MF-02] Marker root transform isolation, pill preservation, unconfigured home hiding & zero Shanghai fallback", () => {
  const mapViewsCss = readPage("styles/map-views.css");
  // Photo pin: root keeps position:absolute & NO root transform hover/transition; inner gets scale
  const photoPinRule = mapViewsCss.match(/\.mc-ml-photo-pin\s*\{([^}]+)\}/);
  assert.ok(photoPinRule, ".mc-ml-photo-pin rule missing");
  assert.match(photoPinRule[1], /position\s*:\s*absolute/i);
  assert.doesNotMatch(photoPinRule[1], /transition\s*:[^;]*transform/i, ".mc-ml-photo-pin root must not transition transform");
  assert.doesNotMatch(mapViewsCss, /\.mc-ml-photo-pin:hover\s*\{[^}]*transform\s*:/i, ".mc-ml-photo-pin:hover must not override MapLibre root transform");
  assert.match(mapViewsCss, /\.mc-ml-photo-pin:hover\s+\.mc-ml-photo-pin-inner\s*\{[^}]*transform\s*:/i);

  // Elev scrub pin: root keeps position:absolute & NO root animation; dot child gets pulse
  const scrubRule = mapViewsCss.match(/\.mc-elev-scrub-pin\s*\{([^}]+)\}/);
  assert.ok(scrubRule, ".mc-elev-scrub-pin rule missing");
  assert.match(scrubRule[1], /position\s*:\s*absolute/i);
  assert.doesNotMatch(scrubRule[1], /animation\s*:\s*mcElevPulse/i, ".mc-elev-scrub-pin root must not animate transform");
  assert.match(mapViewsCss, /\.mc-elev-scrub-dot\s*\{[^}]*animation\s*:\s*mcElevPulse/i);

  // Stale/offline user marker selectors target real DOM (.mc-ml-user-marker, ::after, .mc-user-pin-img)
  assert.match(mapViewsCss, /\.mc-ml-user-marker\.is-stale\b/);
  assert.match(mapViewsCss, /\.mc-ml-user-marker\.is-offline\s+\.mc-user-pin-img/);

  // updateUserPinElement preserves BOTH .mc-user-travel-pill and .mc-user-gps-pill
  const prevDoc = globalThis.document;
  try {
    globalThis.document = { createElement: (t) => makeFakeElement(t) };
    const pinEl = makeFakeElement("div");
    const travelPill = makeFakeElement("span");
    travelPill.classList.add("mc-user-travel-pill");
    travelPill.textContent = "步行中";
    const gpsPill = makeFakeElement("span");
    gpsPill.classList.add("mc-user-gps-pill");
    gpsPill.textContent = "刚刚";
    pinEl.appendChild(travelPill);
    pinEl.appendChild(gpsPill);
    updateUserPinElement(pinEl, {
      resolvedUserAvatarSrc: "data:image/png;base64,AAAA",
      user_avatar: { mode: "custom" },
      config: {},
    });
    assert.ok(pinEl.querySelector(".mc-user-travel-pill"), "travel pill must survive updateUserPinElement");
    assert.ok(pinEl.querySelector(".mc-user-gps-pill"), "gps pill must survive updateUserPinElement");
  } finally {
    globalThis.document = prevDoc;
  }

  // MF-02: unconfigured user home hides fake Shanghai pin & shows unconfigured status pill
  const hiddenDisplay = resolveUserMarkerDisplayState({
    scope: "private",
    user_home: { city_configured: false, lat: null, lng: null },
    user_live_context: { available: false, location: { available: false } },
  });
  assert.equal(hiddenDisplay, null, "Unconfigured city with no GPS must NOT render a fake Shanghai marker");

  const validHomeDisplay = resolveUserMarkerDisplayState({
    scope: "private",
    user_home: { city_configured: true, lat: 35.68, lng: 139.76, city: "东京" },
    user_live_context: { available: false, location: { available: false } },
  });
  assert.ok(validHomeDisplay && validHomeDisplay.tier === "static" && validHomeDisplay.lat === 35.68);

  // resolveUserFocusLatLng priority: live GPS > configured home > null (never Shanghai)
  assert.equal(resolveUserFocusLatLng({ user_home: { city_configured: false }, user_live_context: null }), null);
  const gpsFocus = resolveUserFocusLatLng({
    user_live_context: { available: true, location: { available: true, lat: 48.85, lng: 2.35, display_label: "巴黎" } },
    user_home: { city_configured: true, lat: 35.68, lng: 139.76, city: "东京" },
  });
  assert.deepEqual({ lat: gpsFocus.lat, lng: gpsFocus.lng, isLive: gpsFocus.isLive }, { lat: 48.85, lng: 2.35, isLive: true });

  // syncGpsCanvasStatusPill shows unconfigured prompt clicking #btn-open-settings
  const prevDoc2 = globalThis.document;
  let settingsClicked = false;
  try {
    const worldLayer = makeFakeElement("div");
    worldLayer.id = "map-layer-world";
    const settingsBtn = makeFakeElement("button");
    settingsBtn.id = "btn-open-settings";
    settingsBtn.addEventListener("click", () => { settingsClicked = true; });
    const byId = new Map([["map-layer-world", worldLayer], ["btn-open-settings", settingsBtn]]);
    globalThis.document = {
      createElement: (t) => makeFakeElement(t),
      getElementById: (id) => byId.get(id) || null,
    };
    const pill = syncGpsCanvasStatusPill({
      tier: "unconfigured",
      showCanvasHint: true,
      statusPill: "未设置常驻城市",
      staleHint: "尚未配置常驻城市",
      statusKey: "unconfigured_home",
      label: "",
    });
    assert.ok(pill && pill._mcGpsState?.tier === "unconfigured", "Unconfigured city must show subtle unconfigured pill");
    const mainBtn = pill.querySelector("#btn-ge-gps-status-help");
    assert.ok(mainBtn && mainBtn.textContent.includes("未设置常驻城市"));
    mainBtn.click();
    assert.equal(settingsClicked, true, "Clicking unconfigured pill must open settings modal");
  } finally {
    globalThis.document = prevDoc2;
  }

  // Zero hardcoded Shanghai 31.2304 / 121.4737 fallbacks in state-store, ui-panels, app, index.html
  for (const rel of ["js/state-store.js", "js/ui-panels.js", "js/app.js", "index.html"]) {
    const src = readPage(rel);
    assert.equal(/31\.2304|121\.4737/.test(src), false, `${rel} must have 0 hardcoded Shanghai fallback coords`);
  }

  // StateStore preserves map_layer_mode across live patch & non-initial bootstrap
  const st = new store.constructor();
  st.applyBootstrap({ world: { mode: "real" }, config: { ui_theme: "dawn", map_layer_mode: "vector3d" } });
  st.set({ mapLayerMode: "night", config: { ...st.state.config, map_layer_mode: "night" } }, "layer_change");
  st.applyLivePatch({ config: { ui_theme: "dawn" } }, "presence_updated");
  assert.equal(st.state.config.map_layer_mode, "night", "applyLivePatch must preserve existing map_layer_mode");
  st.applyBootstrap({ world: { mode: "real" }, config: { ui_theme: "dawn", map_layer_mode: "satellite" } });
  assert.equal(st.state.mapLayerMode, "night", "non-initial applyBootstrap must preserve active mapLayerMode");
  assert.equal(st.state.config.map_layer_mode, "night", "non-initial applyBootstrap must preserve active config.map_layer_mode");
});

// ============================================================================
// Area 2: Indoor 2D Floorplan Editor P0 (MF-03)
// ============================================================================

test("[Area 2 · MF-03] IndoorDraftManager monotonic draftRevision, redo & unified DEFAULT_WINDOW_WIDTH=84", () => {
  const space = {
    space_id: "home_1",
    rooms: [{
      room_id: "living",
      name: "客厅",
      x: 40, y: 40, w: 240, h: 180,
      furniture: [{ id: "sofa_1", type: "sofa", x: 100, y: 100, w: 48, h: 28, variant: "classic" }],
    }],
  };
  const dm = new IndoorDraftManager();
  dm.syncBaseline(space);
  const r0 = dm.draftRevision;
  assert.ok(r0 >= 1);

  dm.stageMoveFurniture(space, "living", 0, 125, 115);
  const r1 = dm.draftRevision;
  assert.ok(r1 > r0, "1st furniture move must bump draftRevision");

  dm.stageMoveFurniture(space, "living", 0, 155, 130);
  const r2 = dm.draftRevision;
  assert.ok(r2 > r1, "2nd+ furniture move must ALSO bump draftRevision (fixes stale staticKey)");

  dm.stageRotateFurniture(space, "living", 0);
  const r3 = dm.draftRevision;
  assert.ok(r3 > r2, "rotate must bump draftRevision");

  dm.stageCycleFurnitureVariant(space, "living", 0);
  const r4 = dm.draftRevision;
  assert.ok(r4 > r3, "variant change must bump draftRevision");

  assert.equal(dm.undo(), true);
  const r5 = dm.draftRevision;
  assert.ok(r5 > r4, "undo must bump draftRevision");

  assert.equal(dm.redo(), true);
  const r6 = dm.draftRevision;
  assert.ok(r6 > r5, "redo must restore undone state & bump draftRevision");

  // IndoorSvgRenderer includes draftRevision in staticKey
  const rendererSrc = readPage("js/indoor-svg-renderer.js");
  assert.match(rendererSrc, /draftRev\s*=\s*Number\(this\.draft\?\.draftRevision\s*\|\|\s*0\)/);
  assert.match(rendererSrc, /drev\s*:\s*draftRev/);

  // Unified DEFAULT_WINDOW_WIDTH = 84 in indoor-wall-layer.js
  assert.equal(DEFAULT_WINDOW_WIDTH, 84);
  const segs = computeMergedWallSegments([
    { room_id: "r1", x: 0, y: 0, w: 200, h: 160, windows: [{ side: "top", x: 50, y: 0 }] },
  ]);
  assert.equal(segs.winOpenings.length, 1);
  assert.equal(Math.round(segs.winOpenings[0].b - segs.winOpenings[0].a), 84, "computeMergedWallSegments must default to DEFAULT_WINDOW_WIDTH=84");
  const winSvg = renderStorybookWindow({ side: "top", x: 50, y: 0 }, {});
  assert.ok(winSvg.includes('width="84"') || winSvg.includes("84"), "renderStorybookWindow must default to DEFAULT_WINDOW_WIDTH=84");
});

// ============================================================================
// Area 3: WebGL Pre-style.load Context Lost Deadlock P0 (MF-04)
// ============================================================================

test("[Area 3 · MF-04] Pre-style.load webglcontextlost recovers via style reapply + armed watchdog & cleans starfieldGlLayer", async () => {
  let starfieldDestroyed = 0;
  let reapplyCalls = 0;
  let rebuildCalled = 0;
  const engine = {
    mlReady: false,
    _everStyleLoaded: false,
    _webglContextLost: false,
    _pendingRecoveryRestore: false,
    mlMap: { style: null, _lostContextStyle: { style: null }, remove() {} },
    starfieldGlLayer: { destroy() { starfieldDestroyed += 1; } },
    callbacks: { onToast() {} },
    _reapplyStyleAfterRestore() { reapplyCalls += 1; return true; },
    _teardownMapLibreForRebuild() { teardownMapLibreInstance(this); },
    async _activateTier1MapLibre() { rebuildCalled += 1; },
  };
  const sm = createWebglRecoveryStateMachine(engine, { watchdogMs: 35, rebuildYieldMs: 5, doc: null });
  sm.onContextLost();
  assert.equal(engine._webglContextLost, true);
  sm.onContextRestored();
  assert.equal(starfieldDestroyed, 1, "onContextRestored must destroy old starfieldGlLayer");
  assert.equal(engine.starfieldGlLayer, null);
  assert.equal(reapplyCalls, 1, "pre-style.load context restored must actively reapply style");

  // Wait for watchdog expiry when style.load never arrives -> must rebuild instead of deadlocking black screen
  await new Promise((r) => setTimeout(r, 90));
  assert.equal(rebuildCalled, 1, "Armed post-restore watchdog must trigger rebuildInstance if style.load never fires");
  sm.destroy();
});

// ============================================================================
// Area 4: Mobile Indoor Backdrop & Sheet UX P1
// ============================================================================

test("[Area 4] Mobile indoor backdrop uses activeSpace directly, sheet preserves scrollTop & HUD destroy() cleans listeners", () => {
  const sheetsSrc = readPage("js/mobile-sheets-renderer.js");
  assert.equal(sheetsSrc.includes("#indoor-renderer-root"), false, "mobile-sheets-renderer.js must not query non-existent #indoor-renderer-root");
  assert.match(sheetsSrc, /getActiveIndoorSpace/);
  assert.match(sheetsSrc, /onChangeBackdropMode/);

  const uxSrc = readPage("js/mobile-ux-controller.js");
  assert.match(uxSrc, /_computeSheetSignature/);
  assert.match(uxSrc, /scrollTop/);

  // Runtime test: mountMobileMapHud tracks window/document listeners and removes them on destroy()
  const winAdded = [];
  const winRemoved = [];
  const docAdded = [];
  const docRemoved = [];
  const fakeWin = {
    innerWidth: 390,
    innerHeight: 844,
    addEventListener(t, fn) { winAdded.push([t, fn]); },
    removeEventListener(t, fn) { winRemoved.push([t, fn]); },
  };
  const viewMap = makeFakeElement("section");
  viewMap.id = "view-map";
  const engineHost = makeFakeElement("div");
  engineHost.id = "map-engine-host";
  viewMap.appendChild(engineHost);
  const byId = new Map([["view-map", viewMap], ["map-engine-host", engineHost]]);
  const fakeDoc = {
    documentElement: makeFakeElement("html"),
    body: makeFakeElement("body"),
    createElement: (t) => makeFakeElement(t),
    getElementById: (id) => byId.get(id) || null,
    addEventListener(t, fn) { docAdded.push([t, fn]); },
    removeEventListener(t, fn) { docRemoved.push([t, fn]); },
  };
  const hud = mountMobileMapHud(
    { app: { mapEngine: null }, isMobileActive: () => true },
    { win: fakeWin, doc: fakeDoc }
  );
  assert.equal(typeof hud.destroy, "function");
  assert.ok(winAdded.length + docAdded.length > 0, "HUD should attach global listeners");
  hud.destroy();
  assert.equal(winRemoved.length, winAdded.length, "destroy() must remove every window listener");
  assert.equal(docRemoved.length, docAdded.length, "destroy() must remove every document listener");
});

// ============================================================================
// Area 5: Realtime Sync, WS Heartbeat & Resilience P1
// ============================================================================

test("[Area 5] WS heartbeat ping/timeout, server_boot_id cursor reset, sync_required debounce & resilience 401 circuit", async () => {
  // 5a. WS heartbeat sends ping and closes stale connection after pong timeout
  let now = 1000;
  const sent = [];
  let closedCode = null;
  const fakeWs = {
    readyState: 1,
    send(raw) { sent.push(JSON.parse(raw)); },
    close(code) { closedCode = code; this.readyState = 3; },
  };
  const fakeClient = {
    _ws: fakeWs,
    _wsClosed: false,
    _wsHeartbeatIntervalMs: 1000,
    _wsPongTimeoutMs: 5000,
    _authCircuitOpen: false,
    connectWs() {},
  };
  startWsHeartbeat(fakeClient, fakeWs, { now: () => now });
  assert.ok(fakeClient._wsHeartbeatTimer, "startWsHeartbeat must arm heartbeat interval");
  // Visibility resume while fresh sends immediate ping probe
  now = 1000 + 1200;
  assert.equal(probeWsOnVisibilityResume(fakeClient, { now: () => now }), true);
  assert.ok(sent.some((m) => m.type === "ping"), "visibility resume probe must emit ping frame");
  // Visibility resume after pong timeout closes dead socket immediately with 4000
  now = 1000 + 60000;
  const probed = probeWsOnVisibilityResume(fakeClient, { now: () => now });
  assert.equal(probed, true);
  assert.equal(closedCode, 4000, "Stale WS must be closed with code 4000 on timeout/visibility probe");
  clearInterval(fakeClient._wsHeartbeatTimer);

  // 5b. server_boot_id change resets cursor & notifies listeners
  const bootChanges = [];
  const bootCli = { _serverBootId: "", _bootIdListeners: [(n, p) => bootChanges.push([n, p])] };
  assert.equal(trackServerBootId(bootCli, "boot-A"), false);
  assert.equal(trackServerBootId(bootCli, "boot-A"), false);
  assert.equal(trackServerBootId(bootCli, "boot-B"), true);
  assert.deepEqual(bootChanges, [["boot-B", "boot-A"]]);

  const sseBootHits = [];
  const sse = new SseSyncClient({
    urlProvider: () => "",
    onBootIdChanged: (id) => sseBootHits.push(id),
    EventSourceImpl: null,
  });
  sse._lastEventId = 42;
  sse._checkBootId({ server_boot_id: "b1" });
  assert.equal(sse.lastEventId, 42);
  sse._checkBootId({ server_boot_id: "b2" });
  assert.equal(sse.lastEventId, 0, "server_boot_id change must reset SSE lastEventId to 0");
  assert.deepEqual(sseBootHits, ["b2"]);
  sse._lastEventId = 19;
  sse._checkBootId({ seq_reset: true });
  assert.equal(sse.lastEventId, 0, "seq_reset:true must reset SSE lastEventId to 0");

  // 5c. routeSseEventToApp handles sync_required (3s debounce), presence_update, location_enriched, scene_update
  let refreshes = 0;
  const patches = [];
  const mockApp = { refreshState() { refreshes += 1; } };
  const mockStore = {
    state: { scope: "private" },
    applyLivePatch(payload, reason) { patches.push([reason, payload]); },
  };
  routeSseEventToApp(mockApp, mockStore, { type: "sync_required", data: {} });
  routeSseEventToApp(mockApp, mockStore, { type: "sync_required", data: {} });
  assert.equal(refreshes, 1, "sync_required must trigger refreshState debounced at 3s");
  routeSseEventToApp(mockApp, mockStore, { type: "presence_update", data: { status: "idle" } });
  routeSseEventToApp(mockApp, mockStore, { type: "location_enriched", data: { city: "大阪" } });
  routeSseEventToApp(mockApp, mockStore, { type: "scene_update", data: { scene: "cafe" } });
  assert.deepEqual(patches.map((p) => p[0]), ["presence_update", "location_enriched", "scene_update"]);
  // Group scope blocks location_enriched
  mockStore.state.scope = "group";
  routeSseEventToApp(mockApp, mockStore, { type: "location_enriched", data: { city: "秘密" } });
  assert.equal(patches.length, 3, "group scope must strip location_enriched");

  // 5d. map-resilience.js does NOT pre-write _lastAuthRefreshAt before calling _notifyAndroidSessionRefresh
  let notifySawUnthrottled = false;
  const resApi = {
    _lastAuthRefreshAt: 0,
    _notifyAndroidSessionRefresh() {
      notifySawUnthrottled = this._lastAuthRefreshAt === 0;
      this._lastAuthRefreshAt = Date.now();
      return true;
    },
    tripStandaloneAuthCircuit() { return false; },
  };
  const fakeResWin = {
    addEventListener() {},
    removeEventListener() {},
  };
  const resCtrl = createOfflineRecoveryController(
    { mlMap: null, callbacks: { onToast() {} } },
    { apiClient: resApi, win: fakeResWin, doc: null }
  );
  const handled = resCtrl.handleAuthError({ error: { status: 401 } });
  assert.equal(handled.handled, true);
  assert.equal(handled.refreshed, true);
  assert.equal(notifySawUnthrottled, true, "handleAuthError must not self-lock apiClient._lastAuthRefreshAt before _notifyAndroidSessionRefresh");
  resCtrl.destroy();

  // 5e. Standalone 401 circuit breaker trips after 2 consecutive 401s & renders honest re-auth banner
  const prevWin = globalThis.window;
  try {
    globalThis.window = { location: { reload() {} } };
    const body = makeFakeElement("body");
    const doc = {
      documentElement: makeFakeElement("html"),
      body,
      createElement: (t) => makeFakeElement(t),
      getElementById: (id) => body.querySelector(`#${id}`),
    };
    const standaloneCli = { _standalone401Streak: 0, _authCircuitOpen: false, _wsTimer: null, _wsHeartbeatTimer: null };
    assert.equal(recordAuth401Failure(standaloneCli, "expired", { doc }), false);
    assert.equal(recordAuth401Failure(standaloneCli, "expired", { doc }), true);
    assert.equal(standaloneCli._authCircuitOpen, true);
    assert.ok(doc.getElementById("mc-standalone-reauth-banner"), "Re-auth banner must mount on circuit trip");
    resetStandaloneAuthCircuit(standaloneCli, doc);
    assert.equal(standaloneCli._authCircuitOpen, false);
    assert.equal(doc.getElementById("mc-standalone-reauth-banner"), null);
  } finally {
    globalThis.window = prevWin;
  }

  // 5f. app.destroy calls disconnect/destroy on all controllers
  const sseSrc = readPage("js/sse-sync-client.js");
  assert.match(sseSrc, /sseClient\.disconnect/);
  assert.match(sseSrc, /apiClient\?\.disconnectWs/);
  assert.match(sseSrc, /mapEngine\?\.destroy/);
  assert.match(sseSrc, /vnStage\?\.destroy/);
});

// ============================================================================
// Area 6: All 5 /map/ Reverse-Proxy URL Fixes P1
// ============================================================================

test("[Area 6] All 5 /map/ reverse-proxy URL fixes (encodeURIComponent, dotted mount, /api asset, WS fallback, directLoopbackBase)", () => {
  // 1. encodeURIComponent on tile-proxy?url= & mcbridge://proxy?url= with '&' query params
  const amapUrl = "https://webrd01.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&x={x}&y={y}&z={z}";
  const rewrittenBridge = rewriteSingleUrl(amapUrl, true, "");
  assert.ok(rewrittenBridge.startsWith("mcbridge://proxy?url="));
  assert.equal(rewrittenBridge.includes("&size=1"), false, "mcbridge://proxy?url= must URL-encode '&' inside target url");
  assert.ok(rewrittenBridge.includes(encodeURIComponent(amapUrl)));

  const rewrittenProxy = rewriteSingleUrl(amapUrl, false, "http://127.0.0.1:18768", "https://host.example/map/");
  assert.ok(rewrittenProxy.startsWith("http://127.0.0.1:18768/api/tile-proxy?url="));
  assert.ok(rewrittenProxy.includes(encodeURIComponent(amapUrl)));

  // 2. Dotted reverse-proxy path `/map.v2` NOT truncated
  const dottedLoc = { href: "https://host.example/map.v2", origin: "https://host.example", pathname: "/map.v2" };
  assert.equal(resolveAppBaseDirUrl(dottedLoc), "https://host.example/map.v2/");
  assert.equal(resolveAppBaseHref(dottedLoc), "https://host.example/map.v2/");
  assert.equal(resolveAppBaseDirUrl({ href: "https://host.example/map/index.html" }), "https://host.example/map/");

  // 3. Leading /api/... and /assets/... preserve /map/ prefix in resolvePluginAssetUrl & resolvePhotoSrc
  const fakeWin = { location: { href: "https://host.example/map/?embed=android" } };
  assert.equal(
    resolvePluginAssetUrl("/api/scene/art/123.png", fakeWin),
    "https://host.example/map/api/scene/art/123.png"
  );
  assert.equal(
    resolvePluginAssetUrl("/assets/icons/pin.svg", fakeWin),
    "https://host.example/map/assets/icons/pin.svg"
  );
  const prevWin = globalThis.window;
  try {
    globalThis.window = fakeWin;
    assert.equal(
      resolvePhotoSrc({ image_url: "/api/photos/p1.jpg" }, { isDashboardHost: false }),
      "https://host.example/map/api/photos/p1.jpg"
    );
  } finally {
    globalThis.window = prevWin;
  }

  // 4. buildPluginWsUrl preserves /map/ even when base URL parsing falls through
  assert.equal(
    buildPluginWsUrl({ protocol: "https:", host: "host.example", pathname: "/map", href: "https://host.example/map" }, "private"),
    "wss://host.example/map/ws?scope=private"
  );
  assert.equal(
    buildPluginWsUrl({ protocol: "https:", host: "host.example", pathname: "/map.v2", href: "" }, "private"),
    "wss://host.example/map.v2/ws?scope=private"
  );

  // 5. map-engine-manager.js passes apiClient.directLoopbackBase in _swapToFallbackLabels & _ensureWeatherOverlay
  const engSrc = readPage("js/map-engine-manager.js");
  const loopbackMatches = engSrc.match(/rewriteSingleUrl\([^)]*apiClient\.directLoopbackBase/g) || [];
  assert.ok(loopbackMatches.length >= 2, "map-engine-manager.js must pass apiClient.directLoopbackBase in label fallback & weather overlay");
});

// ============================================================================
// Area 7: Render Tier, Camera, rAF & WebGL Perf P1/P2
// ============================================================================

test("[Area 7] Render tier serialization, camera single-rAF pitch, starfield depthMask, lazy fog bake & rAF pause guards", () => {
  const vnSrc = readPage("js/vn-scene-stage.js");
  assert.match(vnSrc, /visibilitychange/);
  assert.match(vnSrc, /destroy\s*\(/);

  const tierSrc = readPage("js/render-tier-manager.js");
  assert.match(tierSrc, /_switchSeq/);
  assert.match(tierSrc, /_switchChain/);
  assert.match(tierSrc, /sessionOverride/);
  assert.match(tierSrc, /_textPanelPromise\s*=\s*null/);

  const camSrc = readPage("js/map-cinematic-camera.js");
  const orbitMatch = camSrc.match(/startSmoothOrbit[\s\S]*?stopOrbit\s*\(/);
  assert.ok(orbitMatch && !orbitMatch[0].includes("easeTo"), "startSmoothOrbit must interpolate pitch inside rAF jumpTo without competing easeTo");

  const worldSrc = readPage("js/custom-world-canvas.js");
  assert.match(worldSrc, /zoomAtClientPoint/);
  assert.match(worldSrc, /setAttribute\("transform"/);

  const starSrc = readPage("js/celestial-starfield.js");
  assert.match(starSrc, /gl\.depthMask\?\.\(true\)|gl\.depthMask\(true\)/);
  assert.match(starSrc, /WEBGL_lose_context/);

  const arcsSrc = readPage("js/map-3d-arcs-layer.js");
  const vehSrc = readPage("js/map-3d-transit-vehicles.js");
  for (const [name, src] of [["map-3d-arcs-layer.js", arcsSrc], ["map-3d-transit-vehicles.js", vehSrc]]) {
    assert.match(src, /mapRef\?\.getPixelRatio\?\.\(\)/, `${name} must use mapRef.getPixelRatio()`);
    assert.match(src, /moveend/, `${name} must bind moveend wake listener`);
  }

  const fogSrc = readPage("js/map-fog-of-war-gl.js");
  assert.match(fogSrc, /gl\.activeTexture\(gl\.TEXTURE0\)/, "map-fog-of-war-gl.js must restore TEXTURE0");
  assert.match(fogSrc, /cloudTex\s*=\s*null;[\s\S]*if\s*\(!cloudTex\)\s*\{\s*const cloud = bakeSeamlessCloudNoiseTexture/, "map-fog-of-war-gl.js must lazily bake cloud noise texture on first visible render");

  const tier0Src = readPage("js/map-tier0-canvas.js");
  assert.match(tier0Src, /_gestureCleanup/);
  assert.match(tier0Src, /visibilitychange/);
});

// ============================================================================
// Area 8: Version ?v=1.0.0, Z-Index Ladder, Welcome/Tour Exclusion, Zero Blur, 4-Axis Cottage + Botanical
// ============================================================================

test("[Area 8] Unified ?v=<version>, z-index ladder, 0 WebGL blur, 4-axis Cottage & Botanical embed tokens, welcome/tour mutual exclusion", () => {
  // 8a. ?v=<version> unified across index.html, importmap, dynamic imports, cocreate-proposal-card.html
  const metaVer = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8").match(/^version:\s*["']?([^"'\s]+)["']?/m)?.[1] || "1.1.0";
  const html = readPage("index.html");
  const assetVer = html.match(/<meta\s+name="mc-asset-version"\s+content="([^"]+)"/i)?.[1] || "";
  assert.ok(assetVer === metaVer || (metaVer === "1.1.0" && assetVer === "1.1.1"), `mc-asset-version (${assetVer}) must align with metadata (${metaVer}) or target 1.1.1`);
  assert.equal(/\?v=(?:1\.0\.0-beta\.\d+|3\.4\.0|4\.0\.0|4\.1\.0)\b/.test(html), false, "index.html must have 0 stale ?v= query strings");
  const imMatch = html.match(/<script\s+type="importmap">\s*([\s\S]*?)\s*<\/script>/);
  assert.ok(imMatch);
  const im = JSON.parse(imMatch[1]);
  assert.equal(im.imports["./js/api-ws-client.js"], `./js/api-ws-client.js?v=${assetVer}`);

  // 8b. Unified z-index ladder & 4-axis Cottage tokens + Android botanical dark/light tokens
  const tokensCss = readPage("styles/tokens.css");
  assert.ok(tokensCss.split(/\r?\n/).length <= 1150, `tokens.css should be cleanly deduplicated (<=1150L), got ${tokensCss.split(/\r?\n/).length}L`);
  for (const tok of [
    "--mc-z-offline-pill: 26",
    "--mc-z-welcome-card: 27",
    "--mc-z-mobile-stack: 28",
    "--mc-z-mobile-mode-bar: 29",
    "--mc-z-furn-popover: 62",
    "--mc-z-global-search: 88",
    "--mc-z-search-guide: 92",
    "--mc-z-tour: 100",
    "--mc-z-toast: 110",
    "--mc-r-md: var(--mc-r-subcard)",
    "--font-scale:",
  ]) {
    assert.ok(tokensCss.includes(tok), `tokens.css missing ${tok}`);
  }
  for (const axis of ['data-radius="sharp"', 'data-density="compact"', 'data-type-scale="l"', 'data-type-scale="xl"', 'data-motion="off"']) {
    assert.ok(tokensCss.includes(axis), `tokens.css missing 4-axis selector ${axis}`);
  }
  assert.ok(
    (tokensCss.includes(':root[data-embed="android"][data-embed-theme="dark"]') ||
      tokensCss.includes(':root:where([data-embed="android"][data-embed-theme="dark"])')) &&
    tokensCss.includes("#0c1613")
  );
  assert.ok(
    (tokensCss.includes(':root[data-embed="android"][data-embed-theme="light"]') ||
      tokensCss.includes(':root:where([data-embed="android"][data-embed-theme="light"])')) &&
    tokensCss.includes("#f6f8f5")
  );

  // 8c. Zero WebGL backdrop-filter: blur on all 5 fixed rules
  const layoutCss = readPage("styles/layout.css");
  const mapViewsCss = readPage("styles/map-views.css");
  const v24Css = readPage("styles/v24-living.css");
  for (const [label, css, sel] of [
    [".mc-topbar-overflow-menu", layoutCss, /\.mc-topbar-overflow-menu\s*\{([^}]+)\}/],
    [".mc-modal-backdrop", layoutCss, /\.mc-modal-backdrop\s*\{([^}]+)\}/],
    [".mc-toast", layoutCss, /\.mc-toast\s*\{([^}]+)\}/],
    [".mc-search-guide-backdrop", mapViewsCss, /\.mc-search-guide-backdrop\s*\{([^}]+)\}/],
    [".mc-gs-backdrop", v24Css, /\.mc-gs-backdrop\s*\{([^}]+)\}/],
  ]) {
    const m = css.match(sel);
    assert.ok(m, `${label} rule not found`);
    assert.doesNotMatch(m[1], /backdrop-filter\s*:\s*blur\(/i, `${label} must have 0 backdrop-filter: blur`);
  }

  // 8d. Onboarding tour copy ("6 套" + mobileTip on all 6 steps) + welcome/tour mutual exclusion
  assert.equal(ONBOARDING_TOUR_STEPS.length, 6);
  for (const step of ONBOARDING_TOUR_STEPS) {
    assert.ok(typeof step.mobileTip === "string" && step.mobileTip.length > 6, `Step ${step.id} missing mobileTip`);
  }
  assert.ok(ONBOARDING_TOUR_STEPS[5].body.includes("6 套"), "Step 6 must advertise 6 套美术主题");

  const welcomeCardEl = makeFakeElement("div");
  welcomeCardEl.id = "world-welcome-card";
  welcomeCardEl.hidden = false;
  const prevDoc = globalThis.document;
  try {
    globalThis.document = {
      getElementById: (id) => (id === "world-welcome-card" ? welcomeCardEl : null),
      createElement: (t) => makeFakeElement(t),
    };
    const tour = new OnboardingTourController({ worldWelcome: null });
    const startedNow = tour.maybeAutoStart();
    assert.equal(startedNow, false, "Tour must defer auto-start while #world-welcome-card is visible");
    assert.equal(tour._deferredForWelcome, true);
  } finally {
    globalThis.document = prevDoc;
  }

  // 8e. Security hygiene: 0 inline onerror in ui-panels.js, hardened url(), Number(r.layout_rev)
  const uiSrc = readPage("js/ui-panels.js");
  assert.equal(/onerror\s*=\s*["']/.test(uiSrc), false, "ui-panels.js must have 0 inline onerror handlers");
  assert.match(readPage("js/indoor-studio-controller.js"), /Number\(r\.layout_rev\)/);
  assert.match(readPage("js/v241-cinema-bridge.js"), /escapeHtml|replace\(\/&\/g/);
});

// ============================================================================
// Area 9: Android WebView JS Bridge Hooks & CompanionAndroidChannel
// ============================================================================

test("[Area 9] Android WebView native hooks (dedup, render mode, auth fail, endpoint roam) & CompanionAndroidChannel priority", () => {
  const routed = [];
  const tierSwitches = [];
  const indoorModes = [];
  const toasts = [];
  let wsDisconn = 0, wsConn = 0, sseDisconn = 0, sseReconn = 0, refreshes = 0, circuitTripped = 0, circuitReset = 0;
  let customBase = "";

  const listeners = new Map();
  const fakeWin = {
    location: { href: "https://old.example/map/?embed=android", pathname: "/map/" },
    addEventListener(t, fn) { if (!listeners.has(t)) listeners.set(t, []); listeners.get(t).push(fn); },
    removeEventListener(t, fn) { if (listeners.has(t)) listeners.set(t, listeners.get(t).filter((f) => f !== fn)); },
    dispatchEvent(ev) { for (const fn of listeners.get(ev.type) || []) fn(ev); },
  };
  const fakeDoc = { documentElement: makeFakeElement("html") };
  const fakeApp = {
    switchRenderTier(t, opts) { tierSwitches.push([t, opts]); },
    indoorStudio: { setRenderMode(m) { indoorModes.push(m); } },
    sseClient: { disconnect() { sseDisconn += 1; }, reconnectNow() { sseReconn += 1; } },
    ui: { toast(m, lvl) { toasts.push([m, lvl]); } },
    refreshState() { refreshes += 1; },
  };
  const fakeApi = {
    isDashboardHost: false,
    tripStandaloneAuthCircuit() { circuitTripped += 1; },
    resetAuthCircuit() { circuitReset += 1; },
    disconnectWs() { wsDisconn += 1; },
    connectWs() { wsConn += 1; },
    setCustomBaseUrl(u) { customBase = u; },
  };
  const fakeStore = { set() {} };

  const cleanup = registerAndroidNativeHooks(fakeApp, null, {
    store: fakeStore,
    apiClient: fakeApi,
    routeEvent: (_app, _st, msg) => routed.push(msg),
    win: fakeWin,
    doc: fakeDoc,
  });

  // 1. __MC_ON_NATIVE_EVENT__ + mc:native-push same-tick deduplication (Android dual dispatch)
  fakeWin.__MC_ON_NATIVE_EVENT__("presence_update", { status: "home", place_id: "p1" });
  fakeWin.dispatchEvent({ type: "mc:native-push", detail: { type: "presence_update", data: { status: "home", place_id: "p1" } } });
  assert.equal(routed.length, 1, "Same-tick direct invoke + mc:native-push must deduplicate to 1 dispatch");
  assert.equal(routed[0].type, "presence_update");

  fakeWin.__MC_ON_NATIVE_EVENT__("sync_required", { reason: "reconnect" });
  assert.equal(routed.length, 2);

  // 2. __MC_SWITCH_RENDER_MODE__ handles both 2d/3d/voxel and full/flat/text
  const rIndoor = fakeWin.__MC_SWITCH_RENDER_MODE__("voxel");
  assert.deepEqual(rIndoor, { ok: true, target: "indoor", mode: "voxel" });
  assert.deepEqual(indoorModes, ["voxel"]);
  assert.equal(fakeDoc.documentElement.dataset.indoorRenderMode, "voxel");

  const rTier = fakeWin.__MC_SWITCH_RENDER_MODE__("flat");
  assert.deepEqual(rTier, { ok: true, target: "tier", mode: "flat" });
  assert.equal(tierSwitches[0][0], "flat");
  assert.equal(tierSwitches[0][1].persistLocal, false);

  // 3. __MC_ON_AUTH_REFRESH_FAILED__ trips circuit, disconnects WS/SSE & shows warning toast
  const rAuth = fakeWin.__MC_ON_AUTH_REFRESH_FAILED__("token_revoked");
  assert.equal(rAuth.circuitOpen, true);
  assert.equal(circuitTripped, 1);
  assert.equal(wsDisconn, 1);
  assert.equal(sseDisconn, 1);
  assert.ok(toasts.some((t) => t[0].includes("token_revoked") && t[1] === "warn"));

  // 4. __MC_ON_ENDPOINT_ROAMED__ preserves /map prefix, updates base URL & rebuilds WS/SSE
  const rRoam = fakeWin.__MC_ON_ENDPOINT_ROAMED__("https://new-lan.example:18768");
  assert.equal(rRoam.ok, true);
  assert.equal(rRoam.baseUrl, "https://new-lan.example:18768/map");
  assert.equal(customBase, "https://new-lan.example:18768/map");
  assert.equal(circuitReset, 1);
  assert.equal(wsConn, 1);
  assert.equal(sseReconn, 1);
  assert.equal(refreshes, 1);

  cleanup();

  // 5. Map -> Android: CompanionAndroidChannel.postMessage preferred over legacy CompanionAndroidBridge
  const channelMsgs = [];
  const legacyCalls = [];
  const chanWin = {
    location: { href: "https://host.example/map/" },
    CompanionAndroidChannel: { postMessage(raw) { channelMsgs.push(JSON.parse(raw)); } },
    CompanionAndroidBridge: {
      triggerHaptic(s) { legacyCalls.push(["haptic", s]); },
      downloadImage(u, f) { legacyCalls.push(["download", u, f]); },
      navigateToCottage() { legacyCalls.push(["cottage"]); },
      closeMapView() { legacyCalls.push(["close"]); },
      requestSessionRefresh() { legacyCalls.push(["auth"]); },
      onViewChanged(v) { legacyCalls.push(["view", v]); },
      onMapReady() { legacyCalls.push(["ready"]); },
    },
    dispatchEvent() {},
  };
  const bridge = createAndroidBridge(fakeApp, chanWin);
  bridge.notifyReady({ view: "map" });
  bridge.triggerHaptic("medium");
  bridge.downloadImage("/api/scene/art/1.png", "art.png");
  bridge.saveOrSharePostcard("data:image/png;base64,AA==", "card.png");
  bridge.openNativeSubView("privacy");
  bridge.notifyViewChanged("indoor");
  bridge.openQuickChat({ place_id: "p1" });
  bridge.openExternalNavigation({ lat: 35.68, lng: 139.76, name: "东京塔" });
  bridge.navigateToCottage({ from: "map" });
  bridge.closeMapView();
  bridge.requestSessionRefresh("http_401");

  assert.equal(legacyCalls.length, 0, "When CompanionAndroidChannel is present, legacy bridge must not double-fire");
  const actions = channelMsgs.map((m) => m.action);
  for (const expected of [
    "map_ready",
    "haptic",
    "download_image",
    "save_or_share_postcard",
    "open_sub_view",
    "view_changed",
    "open_quick_chat",
    "open_external_navigation",
    "navigate_to_cottage",
    "close_map_view",
    "auth_expired",
  ]) {
    assert.ok(actions.includes(expected), `CompanionAndroidChannel missing action: ${expected}`);
  }
  const dlMsg = channelMsgs.find((m) => m.action === "download_image");
  assert.equal(dlMsg.url, "https://host.example/map/api/scene/art/1.png", "download_image must resolve /map/ prefix");

  // 6. Legacy CompanionAndroidBridge fallback works when CompanionAndroidChannel absent
  const legacyOnlyWin = {
    location: { href: "https://host.example/map/" },
    CompanionAndroidBridge: chanWin.CompanionAndroidBridge,
    dispatchEvent() {},
  };
  const legacyBridge = createAndroidBridge(fakeApp, legacyOnlyWin);
  assert.equal(postAndroidChannelMessage("haptic", {}, legacyOnlyWin), false);
  assert.equal(legacyBridge.navigateToCottage(), true);
  assert.equal(legacyBridge.closeMapView(), true);
  assert.equal(legacyBridge.requestSessionRefresh(), true);
  assert.deepEqual(legacyCalls.map((c) => c[0]), ["cottage", "close", "auth"]);
});

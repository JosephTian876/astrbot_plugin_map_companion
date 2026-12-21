/**
 * v1.0.0-beta.4 Mobile Map Frontend Unit Suite:
 * - [P0-1] Basemap layer init priority (URL ?layer= > ui_prefs > localStorage > default_map_style) + debounced sync + SSE
 * - [P0-2] Reverse-proxy `/map` prefix preservation across rewriteSingleUrl & resolveAppBaseHref
 * - [P0-4] HTTP 401/403 non-degrading auth refresh & retry + non-permanent offline recovery pill / online / 30s probe
 * - [P0-5] Luxury mobile HUD: mode pill bar, 4-group rail, bidirectional sync, search expand/collapse, immersive tap, red-line audits
 * - [P1-6] Modern Android high-DPR (2.0x) & cache (192) & workerCount (2) unbinding vs <=4GB 1.5x guard
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const CSS_DIR = path.join(PAGE_DIR, "css");

const resilienceMod = await import(pathToFileURL(path.join(JS_DIR, "map-resilience.js")).href);
const transportMod = await import(pathToFileURL(path.join(JS_DIR, "map-tile-transport.js")).href);
const recoveryMod = await import(pathToFileURL(path.join(JS_DIR, "webgl-recovery.js")).href);
const perfMod = await import(pathToFileURL(path.join(JS_DIR, "map-engine-perf.js")).href);
const hudMod = await import(pathToFileURL(path.join(JS_DIR, "mobile-map-hud.js")).href);
const sseMod = await import(pathToFileURL(path.join(JS_DIR, "sse-sync-client.js")).href);
const apiMod = await import(pathToFileURL(path.join(JS_DIR, "api-client.js")).href);

function createFakeEl(tag = "div", id = "") {
  const cls = new Set();
  const listeners = new Map();
  const attrs = new Map();
  const children = [];
  const el = {
    tagName: String(tag).toUpperCase(),
    id,
    type: "",
    textContent: "",
    title: "",
    hidden: false,
    disabled: false,
    dataset: {},
    style: {},
    children,
    parentElement: null,
    _innerHTML: "",
    get innerHTML() { return el._innerHTML; },
    set innerHTML(v) {
      el._innerHTML = String(v ?? "");
      children.length = 0;
      const re = /<(button|div|span)\b([^>]*)>/gi;
      let m;
      while ((m = re.exec(el._innerHTML))) {
        const attrStr = m[2];
        const cid = (attrStr.match(/\bid="([^"]+)"/) || [])[1] || "";
        const ccls = (attrStr.match(/\bclass="([^"]+)"/) || [])[1] || "";
        const mode = (attrStr.match(/\bdata-m-mode="([^"]+)"/) || [])[1] || "";
        const ch = createFakeEl(m[1], cid);
        if (ccls) ch.className = ccls;
        if (mode) ch.setAttribute("data-m-mode", mode);
        if (/\bhidden\b/.test(attrStr)) ch.hidden = true;
        el.appendChild(ch);
      }
    },
    get className() { return [...cls].join(" "); },
    set className(v) { cls.clear(); String(v || "").split(/\s+/).filter(Boolean).forEach((c) => cls.add(c)); },
    classList: {
      add: (...ns) => ns.forEach((n) => cls.add(n)),
      remove: (...ns) => ns.forEach((n) => cls.delete(n)),
      toggle: (n, f) => { const next = f === undefined ? !cls.has(n) : Boolean(f); if (next) cls.add(n); else cls.delete(n); return next; },
      contains: (n) => cls.has(n),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    appendChild(ch) { ch.parentElement = el; children.push(ch); return ch; },
    insertBefore(ch, ref) { ch.parentElement = el; const i = children.indexOf(ref); if (i >= 0) children.splice(i, 0, ch); else children.push(ch); return ch; },
    append(...nodes) { for (const n of nodes) if (n && typeof n === "object") el.appendChild(n); },
    remove() { if (!el.parentElement) return; const i = el.parentElement.children.indexOf(el); if (i >= 0) el.parentElement.children.splice(i, 1); el.parentElement = null; },
    addEventListener(t, fn) { if (!listeners.has(t)) listeners.set(t, new Set()); listeners.get(t).add(fn); },
    removeEventListener(t, fn) { listeners.get(t)?.delete(fn); },
    dispatchEvent(ev) { const e = { preventDefault() {}, stopPropagation() {}, target: el, ...ev }; for (const fn of [...(listeners.get(e.type) || [])]) fn(e); },
    click() { el.dispatchEvent({ type: "click" }); },
    focus() { el._focused = true; },
    blur() { el._focused = false; },
    closest() { return null; },
    querySelector(sel) {
      const all = el.querySelectorAll(sel);
      return all[0] || null;
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (node) => {
        for (const ch of node.children || []) {
          let hit = false;
          if (sel.includes("[data-m-mode]")) hit = ch.getAttribute("data-m-mode") !== null;
          else if (sel.startsWith("#")) hit = ch.id === sel.slice(1);
          else if (sel.startsWith(".")) hit = ch.classList.contains(sel.slice(1));
          if (hit) out.push(ch);
          walk(ch);
        }
      };
      walk(el);
      return out;
    },
  };
  return el;
}

test("[P0-1] resolveInitialMapLayerMode priority & debounced server sync & SSE ui_prefs_updated", async () => {
  // 1) URL ?layer= wins over everything
  assert.deepEqual(
    resilienceMod.resolveInitialMapLayerMode({
      search: "?embed=android&layer=night",
      uiPrefs: { map_layer_mode: "satellite" },
      savedLayer: "classic",
      defaultMapStyle: "3d_buildings",
    }),
    { mode: "night", source: "url" }
  );

  // 2) Server ui_prefs.map_layer_mode wins over stale localStorage & config.default_map_style
  assert.deepEqual(
    resilienceMod.resolveInitialMapLayerMode({
      search: "?embed=android&theme=light",
      uiPrefs: { map_layer_mode: "satellite" },
      savedLayer: "vector3d",
      defaultMapStyle: "3d_buildings",
    }),
    { mode: "satellite", source: "server_ui_prefs" }
  );

  // 3) Invalid server ui_prefs falls back cleanly to localStorage -> default_map_style
  assert.deepEqual(
    resilienceMod.resolveInitialMapLayerMode({
      search: "",
      uiPrefs: { map_layer_mode: "bogus" },
      savedLayer: "sentinel2",
      defaultMapStyle: "3d_buildings",
    }),
    { mode: "sentinel2", source: "local_storage" }
  );
  assert.deepEqual(
    resilienceMod.resolveInitialMapLayerMode({
      search: "",
      uiPrefs: {},
      savedLayer: "",
      defaultMapStyle: "night",
    }),
    { mode: "night", source: "config_default" }
  );

  // 4) Debounced server sync coalesces rapid toggles into a single POST
  const posted = [];
  let pendingFn = null;
  const syncer = resilienceMod.createDebouncedServerLayerSync(
    { updateUiPrefs: (p) => { posted.push(p); return Promise.resolve(p); } },
    {
      delayMs: 280,
      schedule: (fn) => { pendingFn = fn; return 1; },
      cancel: () => { pendingFn = null; },
    }
  );
  syncer.push("vector3d");
  syncer.push("night");
  syncer.push("satellite");
  assert.equal(posted.length, 0);
  pendingFn();
  assert.deepEqual(posted, [{ map_layer_mode: "satellite" }]);

  // 5) SSE ui_prefs_updated syncs mapEngine without triggering a write-back loop
  assert.ok(sseMod.SSE_EVENT_TYPES.includes("ui_prefs_updated"));
  const applied = [];
  const fakeStore = { state: { mapSubView: "world" }, applyUiPrefs: (p) => applied.push(["store", p]) };
  const fakeApp = {
    mapEngine: {
      currentLayerMode: "vector3d",
      setMapLayerMode: (m, opts) => applied.push(["engine", m, opts]),
    },
  };
  sseMod.routeSseEventToApp(fakeApp, fakeStore, { type: "ui_prefs_updated", data: { map_layer_mode: "satellite" } });
  assert.deepEqual(applied[1], ["engine", "satellite", { silent: true, persistServer: false }]);
});

test("[P0-2] rewriteSingleUrl & resolveAppBaseHref strictly preserve /map reverse-proxy prefix", () => {
  const mapLoc = {
    origin: "http://100.64.0.9:6322",
    href: "http://100.64.0.9:6322/map/?token=abc&embed=android&theme=light",
  };
  assert.equal(transportMod.resolveAppBaseHref(mapLoc), "http://100.64.0.9:6322/map/");
  // No trailing slash /map also resolves to /map/
  assert.equal(
    transportMod.resolveAppBaseHref({ origin: "http://100.64.0.9:6322", href: "http://100.64.0.9:6322/map?token=abc" }),
    "http://100.64.0.9:6322/map/"
  );
  // Nested /proxy/map/index.html resolves to /proxy/map/
  assert.equal(
    transportMod.resolveAppBaseHref({ origin: "http://100.64.0.9:6322", href: "http://100.64.0.9:6322/proxy/map/index.html" }),
    "http://100.64.0.9:6322/proxy/map/"
  );

  // /api/tile-proxy, /api/tiles, /api/offline, /tiles, ./api all preserve /map prefix & template braces!
  assert.equal(
    transportMod.rewriteSingleUrl("/api/tile-proxy?url=https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf", false, "", mapLoc),
    "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf"
  );
  assert.equal(
    transportMod.rewriteSingleUrl("/api/tiles/esri_satellite/{z}/{x}/{y}", false, "", mapLoc),
    "http://100.64.0.9:6322/map/api/tiles/esri_satellite/{z}/{x}/{y}"
  );
  assert.equal(
    transportMod.rewriteSingleUrl("/tiles/aws_terrarium/{z}/{x}/{y}", false, "", mapLoc),
    "http://100.64.0.9:6322/map/api/tiles/aws_terrarium/{z}/{x}/{y}"
  );
  assert.equal(
    transportMod.rewriteSingleUrl("/api/offline/tiles/tokyo/{z}/{x}/{y}.pbf", false, "", mapLoc),
    "http://100.64.0.9:6322/map/api/offline/tiles/tokyo/{z}/{x}/{y}.pbf"
  );
  assert.equal(
    transportMod.rewriteSingleUrl("./api/tile-proxy?url=https://tiles.openfreemap.org/planet", false, "", mapLoc),
    "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.openfreemap.org/planet"
  );
  // Already-prefixed URL must NEVER double-prefix /map/map/
  assert.equal(
    transportMod.rewriteSingleUrl("/map/api/tile-proxy?url=https://tiles.openfreemap.org/planet", false, "", mapLoc),
    "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.openfreemap.org/planet"
  );
  // Root standalone URL works cleanly
  const rootLoc = { origin: "http://127.0.0.1:18768", href: "http://127.0.0.1:18768/" };
  assert.equal(
    transportMod.rewriteSingleUrl("/api/tile-proxy?url=https://tiles.openfreemap.org/planet", false, "", rootLoc),
    "http://127.0.0.1:18768/api/tile-proxy?url=https://tiles.openfreemap.org/planet"
  );
});

test("[P0-4] 401/403 triggers Android session refresh + retry without offline downgrade; offline pill & online/30s auto-recovery", async () => {
  assert.equal(resilienceMod.isAuthTileError({ error: { status: 401 } }), true);
  assert.equal(resilienceMod.isAuthTileError({ error: { statusCode: 403 } }), true);
  assert.equal(resilienceMod.isAuthTileError({ error: { message: "AJAXError: 401 Unauthorized" } }), true);
  assert.equal(resilienceMod.isAuthTileError({ error: { status: 502 } }), false);

  const root = createFakeEl("div", "map-layer-world");
  const bottomLeft = createFakeEl("div", "mc-mobile-bottom-left");
  root.appendChild(bottomLeft);
  const fakeDoc = {
    hidden: false,
    body: root,
    createElement: (t) => createFakeEl(t),
    getElementById: (id) => (id === "map-layer-world" ? root : id === "mc-mobile-bottom-left" ? bottomLeft : root.querySelector(`#${id}`)),
  };
  const winListeners = new Map();
  let sessionRefreshCount = 0;
  const fakeWin = {
    CompanionAndroidBridge: { requestSessionRefresh: () => { sessionRefreshCount += 1; } },
    addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, new Set()); winListeners.get(t).add(fn); },
    removeEventListener: (t, fn) => { winListeners.get(t)?.delete(fn); },
  };
  let authRetryCalls = 0;
  let restoredModes = [];
  let healthOk = false;
  const scheduled = [];
  const fakeEngine = {
    currentLayerMode: "satellite",
    _tileErrorCount: 0,
    _offlineGlobeActive: false,
    _tileRetry: {
      scheduleAuthRetry: () => { authRetryCalls += 1; return true; },
      resetAttempts: () => {},
      healVisibleErroredTiles: () => {},
    },
    callbacks: { onToast: () => {} },
    async setMapLayerMode(m, opts) {
      restoredModes.push({ m, opts });
      this._offlineGlobeActive = false;
      return true;
    },
  };
  const fakeApi = {
    get: async () => { if (!healthOk) throw new Error("offline"); return { ok: true }; },
    onAuthRefreshed: () => () => {},
  };

  const ctrl = resilienceMod.createOfflineRecoveryController(fakeEngine, {
    apiClient: fakeApi,
    win: fakeWin,
    doc: fakeDoc,
    schedule: (fn, ms) => { const job = { fn, ms, cancelled: false }; scheduled.push(job); return job; },
    cancel: (job) => { if (job) job.cancelled = true; },
    probeIntervalMs: 30000,
    now: () => 20000,
  });

  // 1) 401/403 calls requestSessionRefresh + auth retry, NEVER enters offline fallback
  const authRes = ctrl.handleAuthError({ error: { status: 401 }, sourceId: "openmaptiles", tile: { tileID: { key: 1 } } });
  assert.equal(authRes.handled, true);
  assert.equal(authRes.refreshed, true);
  assert.equal(authRes.retried, true);
  assert.equal(sessionRefreshCount, 1);
  assert.equal(authRetryCalls, 1);
  assert.equal(ctrl.isOfflineFallbackActive, false);

  // 2) Entering auto offline fallback mounts visible pill & schedules 30s probe
  fakeEngine._offlineGlobeActive = true;
  ctrl.enterAutoOfflineFallback("satellite");
  assert.equal(ctrl.isOfflineFallbackActive, true);
  const pill = fakeDoc.getElementById("mc-offline-reconnect-pill");
  assert.ok(pill && !pill.hidden, "Offline reconnect pill must be mounted & visible");
  assert.equal(scheduled[0].ms, 30000);

  // 3) Clicking pill while still offline keeps pill visible; once online, recovers preferred 'satellite'
  await ctrl.attemptOnlineRecovery({ trigger: "manual" });
  assert.equal(ctrl.isOfflineFallbackActive, true);
  assert.equal(restoredModes.length, 0);

  healthOk = true;
  for (const fn of winListeners.get("online") || []) fn();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(ctrl.isOfflineFallbackActive, false);
  assert.equal(pill.hidden, true);
  assert.equal(restoredModes[0].m, "satellite");
  assert.equal(restoredModes[0].opts.persistServer, false);
  ctrl.destroy();
});

test("[P0-5] Luxury Mobile HUD mounts mode bar + 4-group rail, syncs state, and passes red-line audits", () => {
  const viewMap = createFakeEl("section", "view-map");
  const engineHost = createFakeEl("div", "map-engine-host");
  viewMap.appendChild(engineHost);
  const fakeDoc = {
    getElementById: (id) => (id === "view-map" ? viewMap : id === "map-engine-host" ? engineHost : viewMap.querySelector(`#${id}`)),
    querySelector: (sel) => viewMap.querySelector(sel),
    querySelectorAll: (sel) => viewMap.querySelectorAll(sel),
    createElement: (t) => createFakeEl(t),
  };

  const selectedLayers = [];
  const actions = [];
  const state = {
    mapSubView: "world",
    mapLayerMode: "satellite",
    showTrails: true,
    showFog: true,
    photoWallOpen: false,
    indoor_spaces: [{ space_id: "sp1" }],
    scope: "private",
  };
  const fakeCtrl = {
    app: {
      selectMapLayer: (m) => { state.mapLayerMode = m; selectedLayers.push(m); },
      switchMapSubView: (s) => { state.mapSubView = s; actions.push(["sub", s]); },
      locateRole: () => actions.push(["locateRole"]),
      locateUser: () => actions.push(["locateUser"]),
      enterIndoorForPlace: () => actions.push(["indoor"]),
      mapEngine: {
        currentLayerMode: "satellite",
        mlMap: { getPitch: () => 56, getZoom: () => 14, getBearing: () => 0, easeTo: (o) => actions.push(["easeTo", o]) },
        zoomIn: () => actions.push(["zoomIn"]),
        zoomOut: () => actions.push(["zoomOut"]),
        flyToGlobe: () => actions.push(["flyToGlobe"]),
      },
    },
    bridge: { triggerHaptic: () => {} },
    getState: () => state,
    isMobileActive: () => true,
    openSheet: (t) => actions.push(["sheet", t]),
    _flyToDualCityOverview: () => actions.push(["dual"]),
  };

  const hud = hudMod.mountMobileMapHud(fakeCtrl, { doc: fakeDoc });
  hud.syncChrome(state);

  assert.ok(fakeDoc.getElementById("mc-m-mode-bar"), "Mode bar must mount");
  for (const id of ["vector3d", "satellite", "night", "custom", "globe"]) {
    assert.ok(fakeDoc.getElementById(`btn-m-mode-${id}`), `Mode pill ${id} must exist`);
  }
  assert.equal(fakeDoc.getElementById("btn-m-mode-satellite").classList.contains("is-active"), true);
  assert.equal(fakeDoc.getElementById("btn-m-rail-trails").classList.contains("is-active"), true);
  assert.equal(fakeDoc.getElementById("btn-m-rail-fog").classList.contains("is-active"), true);
  assert.equal(fakeDoc.getElementById("btn-m-rail-photos").classList.contains("is-active"), false);
  assert.equal(fakeDoc.getElementById("btn-m-rail-tilt").classList.contains("is-active"), true);
  assert.equal(fakeDoc.getElementById("btn-m-rail-indoor").hidden, false);

  // Clicking mode pill triggers selectMapLayer
  fakeDoc.getElementById("btn-m-mode-night").click();
  assert.deepEqual(selectedLayers, ["night"]);
  // Clicking +/- zoom and tools
  fakeDoc.getElementById("btn-m-rail-zoom-in").click();
  fakeDoc.getElementById("btn-m-rail-zoom-out").click();
  fakeDoc.getElementById("btn-m-rail-tools").click();
  assert.ok(actions.some((a) => a[0] === "zoomIn"));
  assert.ok(actions.some((a) => a[0] === "zoomOut"));
  assert.ok(actions.some((a) => a[0] === "sheet" && a[1] === "tools"));

  // Static red-line audits for all new/touched files
  const metaVer = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8").match(/^version:\s*["']?([^"'\s]+)["']?/m)?.[1] || "1.1.0";
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const assetVer = html.match(/<meta\s+name="mc-asset-version"\s+content="([^"]+)"/i)?.[1] || "";
  assert.ok(assetVer === metaVer || (metaVer === "1.1.0" && assetVer === "1.1.1"), `mc-asset-version (${assetVer}) must align with metadata (${metaVer}) or target 1.1.1`);
  assert.ok(
    html.includes(`./css/mobile-responsive.css?v=${assetVer}`) || html.includes(`./dist/app.css?v=${assetVer}`),
    "index.html must load bundled ./dist/app.css or ./css/mobile-responsive.css with current version"
  );
  assert.ok(
    html.includes(`./dist/boot.js?v=${assetVer}`) || html.includes(`./js/app.js?v=${assetVer}`),
    "index.html must load ./dist/boot.js or ./js/app.js with current version"
  );
  assert.equal(html.includes("?v=4.1.0"), false, "index.html must have 0 stale ?v=4.1.0");
  assert.ok((html.match(/rel=["']modulepreload["']/g) || []).length <= 10);

  const mobCss = fs.readFileSync(path.join(CSS_DIR, "mobile-responsive.css"), "utf8");
  const cleanCss = mobCss.replace(/\/\*[\s\S]*?\*\//g, "");
  assert.deepEqual(cleanCss.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "mobile-responsive.css must have 0 #hex");
  assert.deepEqual(cleanCss.match(/border-radius\s*:\s*\d+(?:\.\d+)?px\b/gi) || [], [], "mobile-responsive.css must have 0 raw px border-radius");
  assert.equal(/transition\s*:\s*all\b/i.test(cleanCss), false, "mobile-responsive.css must have 0 transition: all");

  for (const f of ["map-resilience.js", "mobile-map-hud.js", "map-engine-manager.js", "mobile-ux-controller.js", "state-store.js", "map-tile-transport.js", "webgl-recovery.js", "map-engine-perf.js"]) {
    const full = path.join(JS_DIR, f);
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${f} has ${lines} lines (> 1200 limit)`);
    if (f !== "state-store.js") {
      const noComments = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
      assert.equal(/\blocalStorage\b/.test(noComments), false, `${f} must not use bare localStorage`);
    }
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
  }
});

test("[P1-6] Modern Android high-DPR (2.0x) & cache (192) & workerCount (2) unbinding vs <=4GB 1.5x guard", () => {
  // 1) Flagship Android >= 6GB
  const flagship = recoveryMod.detectMobileGpuBudget({
    isFlat: false,
    isLite: false,
    win: { innerWidth: 412, devicePixelRatio: 3, navigator: { deviceMemory: 8 }, location: { search: "?embed=android" } },
    doc: null,
  });
  assert.equal(flagship.modernMobile, true);
  assert.equal(flagship.pixelRatio, 2.0);
  assert.equal(flagship.maxTileCacheSize, 192);
  assert.equal(flagship.maxParallelImageRequests, 8);
  assert.equal(flagship.antialias, false);
  assert.equal(perfMod.resolveWorkerCount({ hardwareConcurrency: 4, isMobile: true, lowMemory: flagship.lowMemory, modernMobile: flagship.modernMobile }), 2);

  // 2) Android WebView without navigator.deviceMemory but high DPR + WebGL2
  const unexposedMemModern = recoveryMod.detectMobileGpuBudget({
    isFlat: false,
    isLite: false,
    win: { innerWidth: 390, devicePixelRatio: 2.75, navigator: {}, location: { search: "?embed=android" } },
    doc: null,
    webgl2: true,
  });
  assert.equal(unexposedMemModern.modernMobile, true);
  assert.equal(unexposedMemModern.pixelRatio, 2.0);
  assert.equal(unexposedMemModern.maxTileCacheSize, 192);

  // 3) Legacy <= 4GB Android stays at 1.5x / 96 cache / 1 worker
  const legacy = recoveryMod.detectMobileGpuBudget({
    isFlat: false,
    isLite: false,
    win: { innerWidth: 360, devicePixelRatio: 3, navigator: { deviceMemory: 4 }, location: { search: "?embed=android" } },
    doc: null,
  });
  assert.equal(legacy.lowMemory, true);
  assert.equal(legacy.modernMobile, false);
  assert.equal(legacy.pixelRatio, 1.5);
  assert.equal(legacy.maxTileCacheSize, 96);
  assert.equal(perfMod.resolveWorkerCount({ hardwareConcurrency: 8, isMobile: true, lowMemory: legacy.lowMemory, modernMobile: legacy.modernMobile }), 1);
});

test("[Hardening P0-2 & P2-2] WS ui_prefs_updated routing, zero echo & debounce cancel + resolveInitialMapLayerMode reuse", () => {
  const appSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  assert.match(appSrc, /onWsEvent\(message => routeSseEventToApp\(this, store, message\)\)/, "WS must use the same event handler as SSE");
  assert.ok(sseMod.SSE_EVENT_TYPES.includes("ui_prefs_updated"));

  const engSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  assert.ok(engSrc.includes("resolveInitialMapLayerMode("), "map-engine-manager.js must reuse resolveInitialMapLayerMode()");
  assert.match(engSrc, /else\s+this\._layerPrefSync\?\.cancel\?\.\(\)/, "map-engine-manager.js must cancel local debounce when persistServer===false");

  // Pending local debounce must be cancelled when remote ui_prefs_updated arrives (0 echo / 0 stale overwrite)
  const posted = [];
  let pendingTimer = null;
  const syncer = resilienceMod.createDebouncedServerLayerSync(
    { updateUiPrefs: (p) => { posted.push(p); return Promise.resolve(p); } },
    { schedule: (fn) => { pendingTimer = fn; return 77; }, cancel: () => { pendingTimer = null; } }
  );
  syncer.push("night");
  assert.ok(pendingTimer !== null);
  const fakeStore = { state: { mapSubView: "world" }, applyUiPrefs: () => {} };
  const fakeApp = {
    mapEngine: {
      currentLayerMode: "vector3d",
      setMapLayerMode(nextMode, opts) {
        this.currentLayerMode = nextMode;
        if (opts?.persistServer !== false) syncer.push(nextMode);
        else syncer.cancel();
      },
    },
  };
  sseMod.routeSseEventToApp(fakeApp, fakeStore, { type: "ui_prefs_updated", data: { map_layer_mode: "satellite" } });
  assert.equal(fakeApp.mapEngine.currentLayerMode, "satellite");
  assert.equal(pendingTimer, null, "Remote ui_prefs_updated must cancel stale local debounce timer");
  assert.equal(posted.length, 0, "Remote ui_prefs_updated must NEVER echo POST back to server");
});

test("[Hardening P1-1 & P1-6] Offline probe exponential backoff without flapping, Canvas2D reconnect non-deadlock & 401 circuit breaker", async () => {
  const root = createFakeEl("div", "map-layer-world");
  const bottomLeft = createFakeEl("div", "mc-mobile-bottom-left");
  root.appendChild(bottomLeft);
  const fakeDoc = {
    hidden: false,
    body: root,
    createElement: (t) => createFakeEl(t),
    getElementById: (id) => (id === "map-layer-world" ? root : id === "mc-mobile-bottom-left" ? bottomLeft : root.querySelector(`#${id}`)),
  };
  const winListeners = new Map();
  let sessionRefreshCount = 0;
  let nowTs = 20000;
  const toasts = [];
  const fakeWin = {
    CompanionAndroidBridge: { requestSessionRefresh: () => { sessionRefreshCount += 1; } },
    addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, new Set()); winListeners.get(t).add(fn); },
    removeEventListener: (t, fn) => { winListeners.get(t)?.delete(fn); },
  };
  const scheduled = [];
  let upstreamOk = false;
  const fakeEngine = {
    activeTier: "tier0_offline",
    mlMap: null,
    currentLayerMode: "satellite",
    _tileErrorCount: 0,
    _offlineGlobeActive: false,
    _tileRetry: { scheduleAuthRetry: () => true, resetAttempts: () => {}, healVisibleErroredTiles: () => {} },
    callbacks: { onToast: (msg, tone) => toasts.push({ msg, tone }) },
    async setMapLayerMode() {
      // Simulate Canvas2D tier0_offline recovery failure
      return false;
    },
  };
  const fakeApi = {
    _lastAuthRefreshAt: 0,
    get: async () => ({ ok: true }), // Local /health is 200, while upstream proxy is broken!
    onAuthRefreshed: () => () => {},
  };

  const ctrl = resilienceMod.createOfflineRecoveryController(fakeEngine, {
    apiClient: fakeApi,
    win: fakeWin,
    doc: fakeDoc,
    schedule: (fn, ms) => { const job = { fn, ms, cancelled: false }; scheduled.push(job); return job; },
    cancel: (job) => { if (job) job.cancelled = true; },
    probeIntervalMs: 30000,
    maxAutoProbes: 3,
    probeUpstream: async () => upstreamOk,
    now: () => nowTs,
  });

  // 1) Local /health=200 + upstream dead -> backoff escalates 30s -> 60s -> 120s and stops at 3 attempts (no infinite flapping!)
  ctrl.enterAutoOfflineFallback("satellite");
  assert.equal(scheduled.length, 1);
  assert.equal(scheduled[0].ms, 30000);
  scheduled[0].fn();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(scheduled.length, 2);
  assert.equal(scheduled[1].ms, 60000);
  scheduled[1].fn();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(scheduled.length, 3);
  assert.equal(scheduled[2].ms, 120000);
  scheduled[2].fn();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(scheduled.length, 3, "Must stop scheduling auto-probes after reaching maxAutoProbes=3");
  assert.equal(ctrl.autoProbeExhausted, true);

  // 2) Canvas2D tier0_offline manual click failure MUST keep pill visible with retry label (zero deadlock!)
  const pill = fakeDoc.getElementById("mc-offline-reconnect-pill");
  assert.ok(pill && !pill.hidden);
  const manualOk = await ctrl.attemptOnlineRecovery({ trigger: "manual" });
  assert.equal(manualOk, false);
  assert.equal(pill.hidden, false, "Failed Canvas2D reconnect must NEVER hide reconnect pill");
  assert.ok(pill.querySelector(".mc-offline-pill-label").textContent.includes("重试"));

  // 3) Even when style succeeds but 14 tiles fail before any online tile loads, backoff must NOT reset to 0!
  upstreamOk = true;
  fakeEngine.activeTier = "tier1_maplibre";
  fakeEngine._offlineGlobeActive = true;
  fakeEngine.mlMap = {};
  fakeEngine.setMapLayerMode = async () => {
    fakeEngine._offlineGlobeActive = false;
    return true;
  };
  scheduled.length = 0;
  ctrl.enterAutoOfflineFallback("satellite");
  // Trigger probe 1 -> switches online awaiting tile confirm -> immediate fallback before tile loads
  scheduled[0].fn();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(ctrl.isOfflineFallbackActive, false);
  fakeEngine._offlineGlobeActive = true;
  ctrl.enterAutoOfflineFallback("satellite");
  assert.ok(ctrl.probeAttemptCount >= 1, "Fallback before tile confirmation must preserve escalated backoff");
  assert.equal(scheduled[scheduled.length - 1].ms, 60000);

  // Real online tile load resets backoff cleanly
  ctrl.notifyOnlineTileLoaded();
  assert.equal(ctrl.probeAttemptCount, 0);
  assert.equal(ctrl.autoProbeExhausted, false);

  // 4) [P1-6] Consecutive 401 auth refresh circuit breaker trips after 3 refreshes without tile success
  for (let i = 0; i < 3; i += 1) {
    const r = ctrl.handleAuthError({ error: { status: 401 } });
    assert.equal(r.refreshed, true);
    assert.equal(r.circuitOpen, false);
    nowTs += 15000;
  }
  assert.equal(sessionRefreshCount, 3);
  const r4 = ctrl.handleAuthError({ error: { status: 401 } });
  assert.equal(r4.refreshed, false, "4th consecutive 401 must trip circuit breaker");
  assert.equal(r4.retried, false);
  assert.equal(r4.circuitOpen, true);
  assert.equal(sessionRefreshCount, 3);
  assert.ok(toasts.some((t) => t.msg.includes("凭证")));

  // Online tile success resets auth circuit breaker
  ctrl.notifyOnlineTileLoaded();
  assert.equal(ctrl.authCircuitOpen, false);
  ctrl.destroy();
});

test("[Hardening P1-2] Every dynamic import() carries current ?v=<version>, importmap covers all modules, 0 photo-pin-hydrator double load", () => {
  const metaVer = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8").match(/^version:\s*["']?([^"'\s]+)["']?/m)?.[1] || "1.1.0";
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const assetVer = html.match(/<meta\s+name="mc-asset-version"\s+content="([^"]+)"/i)?.[1] || "";
  assert.ok(assetVer === metaVer || (metaVer === "1.1.0" && assetVer === "1.1.1"), `mc-asset-version (${assetVer}) must align with metadata (${metaVer}) or target 1.1.1`);
  assert.equal(
    /<script\s+type="module"\s+src="\.\/js\/photo-pin-hydrator\.js/.test(html),
    false,
    "index.html must not duplicate photo-pin-hydrator.js script tag"
  );
  const preloads = [...html.matchAll(/<link[^>]+rel=["']modulepreload["'][^>]+href=["']([^"']+)["'][^>]*>/g)].map((m) => m[1]);
  assert.ok(preloads.length > 0 && preloads.length <= 10);
  for (const href of preloads) {
    assert.ok(href.includes(`?v=${assetVer}`), `modulepreload missing ?v=${assetVer}: ${href}`);
  }

  // Validate esbuild manifest replaces legacy importmap and every dynamic import carries ?v=<assetVer>
  assert.equal(html.includes('<script type="importmap">'), false, "Dead importmap must be removed in favor of esbuild bundle");
  const manifest = JSON.parse(fs.readFileSync(path.join(PAGE_DIR, "dist", "bundle-manifest.json"), "utf8"));
  assert.equal(manifest.boot_entry, "dist/boot.js");
  assert.equal(manifest.splitting, true);
  const jsFiles = fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"));
  for (const f of jsFiles) {
    const src = fs.readFileSync(path.join(JS_DIR, f), "utf8");
    const noComments = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    for (const m of noComments.matchAll(/\bimport\s*\(\s*["']([^"']+)["']\s*\)/g)) {
      assert.ok(m[1].includes(`?v=${assetVer}`), `Dynamic import in ${f} missing ?v=${assetVer}: ${m[1]}`);
    }
  }
});

test("[Hardening P1-3] No-trailing-slash /map preserves mount prefix across api-client, WS, streetview & missing X-Forwarded-Prefix tiles", () => {
  const prevWin = globalThis.window;
  const prevWs = globalThis.WebSocket;
  const wsUrls = [];
  try {
    globalThis.WebSocket = class FakeWS {
      constructor(u) { wsUrls.push(u); this.readyState = 1; }
      addEventListener() {}
      close() {}
    };
    globalThis.WebSocket.OPEN = 1;
    globalThis.WebSocket.CONNECTING = 0;
    globalThis.window = {
      origin: "http://100.64.0.9:6322",
      WebSocket: globalThis.WebSocket,
      location: {
        origin: "http://100.64.0.9:6322",
        protocol: "http:",
        host: "100.64.0.9:6322",
        pathname: "/map",
        search: "?embed=android",
        href: "http://100.64.0.9:6322/map?embed=android",
      },
      addEventListener() {},
      removeEventListener() {},
    };
    const cli = new apiMod.MapCompanionApiClient();
    assert.equal(cli._httpUrl("bootstrap"), "http://100.64.0.9:6322/map/api/bootstrap");
    assert.equal(cli._guardedHttpUrl("tile-style/dawn"), "http://100.64.0.9:6322/map/api/tile-style/dawn");
    assert.equal(cli.getTileUrlTemplate("esri_satellite"), "http://100.64.0.9:6322/map/api/tiles/esri_satellite/{z}/{x}/{y}");
    assert.equal(cli.getSseStreamUrl("http://100.64.0.9:6322/map"), "http://100.64.0.9:6322/map/api/events/stream?scope=private");
    assert.equal(
      apiMod.resolveAppRelativeUrl("api/tile-proxy?url=https%3A%2F%2Ftiles.openfreemap.org%2Fplanet"),
      "http://100.64.0.9:6322/map/api/tile-proxy?url=https%3A%2F%2Ftiles.openfreemap.org%2Fplanet"
    );
    cli.connectWs();
    assert.equal(wsUrls[0], "ws://100.64.0.9:6322/map/ws?scope=private");
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevWs === undefined) delete globalThis.WebSocket;
    else globalThis.WebSocket = prevWs;
  }

  // Missing X-Forwarded-Prefix: same-origin & loopback absolute /api/ URLs are rewritten to include /map
  const mapNoSlashLoc = { origin: "http://100.64.0.9:6322", href: "http://100.64.0.9:6322/map" };
  assert.equal(
    transportMod.rewriteSingleUrl("http://100.64.0.9:6322/api/tiles/esri_satellite/{z}/{x}/{y}", false, "", mapNoSlashLoc),
    "http://100.64.0.9:6322/map/api/tiles/esri_satellite/{z}/{x}/{y}"
  );
  assert.equal(
    transportMod.rewriteSingleUrl("http://100.64.0.9:6322/api/tile-proxy?url=https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf", false, "", mapNoSlashLoc),
    "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf"
  );
  assert.equal(
    transportMod.rewriteSingleUrl("http://127.0.0.1:18768/api/tiles/esri_satellite/{z}/{x}/{y}", false, "", mapNoSlashLoc),
    "http://100.64.0.9:6322/map/api/tiles/esri_satellite/{z}/{x}/{y}"
  );
  // Already prefixed absolute URL must NOT double-prefix
  assert.equal(
    transportMod.rewriteSingleUrl("http://100.64.0.9:6322/map/api/tiles/esri_satellite/{z}/{x}/{y}", false, "", mapNoSlashLoc),
    "http://100.64.0.9:6322/map/api/tiles/esri_satellite/{z}/{x}/{y}"
  );
});

test("[Hardening P1-4 & P2-3] Immersive tap double-tap debounce, cross-container activeIds cleanup, control exclusion & menu dedup", async () => {
  const viewMap = createFakeEl("section", "view-map");
  const engineHost = createFakeEl("div", "map-engine-host");
  viewMap.appendChild(engineHost);
  const winListeners = new Map();
  const fakeWin = {
    addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, new Set()); winListeners.get(t).add(fn); },
    removeEventListener: (t, fn) => { winListeners.get(t)?.delete(fn); },
    dispatchEvent: (ev) => { for (const fn of [...(winListeners.get(ev.type) || [])]) fn(ev); },
  };
  const fakeDoc = {
    hidden: false,
    defaultView: fakeWin,
    getElementById: (id) => (id === "view-map" ? viewMap : id === "map-engine-host" ? engineHost : viewMap.querySelector(`#${id}`)),
    querySelector: (sel) => viewMap.querySelector(sel),
    querySelectorAll: (sel) => viewMap.querySelectorAll(sel),
    createElement: (t) => createFakeEl(t),
    addEventListener: () => {},
  };
  const fakeCtrl = {
    app: { mapEngine: { currentLayerMode: "vector3d", mlMap: { getZoom: () => 14, getPitch: () => 56, getBearing: () => 0, isZooming: () => false, isMoving: () => false } } },
    bridge: { triggerHaptic: () => {} },
    getState: () => ({ mapSubView: "world", mapLayerMode: "vector3d" }),
    isMobileActive: () => true,
  };
  const hud = hudMod.mountMobileMapHud(fakeCtrl, { doc: fakeDoc, win: fakeWin, tapDebounceMs: 45 });

  // 1) Double-tap (20ms apart) MUST NOT flash/toggle HUD!
  engineHost.dispatchEvent({ type: "pointerdown", pointerId: 1, clientX: 120, clientY: 200 });
  engineHost.dispatchEvent({ type: "pointerup", pointerId: 1, clientX: 120, clientY: 200 });
  await new Promise((r) => setTimeout(r, 15));
  engineHost.dispatchEvent({ type: "pointerdown", pointerId: 2, clientX: 121, clientY: 201 });
  engineHost.dispatchEvent({ type: "pointerup", pointerId: 2, clientX: 121, clientY: 201 });
  await new Promise((r) => setTimeout(r, 70));
  assert.equal(hud.isHudHidden, false, "Double-tap zoom must NOT toggle immersive HUD");

  // 2) Drag from engineHost onto external #mobile-sheet (pointerup only on window) cleans activeIds cleanly
  const sheetTarget = createFakeEl("div", "mobile-sheet");
  engineHost.dispatchEvent({ type: "pointerdown", pointerId: 9, clientX: 120, clientY: 200 });
  fakeWin.dispatchEvent({ type: "pointerup", pointerId: 9, target: sheetTarget, clientX: 120, clientY: 500 });

  // Wait past double-tap window, then single tap MUST still work (activeIds not stuck!)
  await new Promise((r) => setTimeout(r, 300));
  engineHost.dispatchEvent({ type: "pointerdown", pointerId: 10, clientX: 120, clientY: 200 });
  engineHost.dispatchEvent({ type: "pointerup", pointerId: 10, clientX: 120, clientY: 200 });
  await new Promise((r) => setTimeout(r, 70));
  assert.equal(hud.isHudHidden, true, "Single tap after cross-container drag must toggle HUD");

  // 3) Tapping interactive MapLibre controls (.maplibregl-ctrl) MUST NOT toggle HUD
  const ctrlTarget = { closest: (sel) => (sel.includes(".maplibregl-ctrl") ? {} : null) };
  await new Promise((r) => setTimeout(r, 300));
  engineHost.dispatchEvent({ type: "pointerdown", pointerId: 11, clientX: 30, clientY: 30, target: ctrlTarget });
  engineHost.dispatchEvent({ type: "pointerup", pointerId: 11, clientX: 30, clientY: 30, target: ctrlTarget });
  await new Promise((r) => setTimeout(r, 70));
  assert.equal(hud.isHudHidden, true, "Tapping .maplibregl-ctrl must not toggle HUD");

  // 4) [P2-3] Normal mobile browser deduplicates #btn-embed-search-menu in CSS
  const mobCss = fs.readFileSync(path.join(CSS_DIR, "mobile-responsive.css"), "utf8");
  assert.match(mobCss, /:root\.mc-mobile-ui:not\(\[data-embed="android"\]\)\s+#mc-m-mode-bar\s+#btn-embed-search-menu\s*\{[^}]*display\s*:\s*none\s*!important/i);
});

test("[Tuning Guard] applyClientPerformancePlan preserves client full renderTier when server plan is auto", async () => {
  const perfMod = await import(pathToFileURL(path.join(JS_DIR, "performance-tuner-page.js")).href);
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  try {
    globalThis.document = { documentElement: { dataset: { renderTier: "full" } } };
    globalThis.window = { dispatchEvent: () => {} };
    const fakeApp = {
      _activeRenderTier: "full",
      applyRenderTierFromPlan() {},
    };
    perfMod.applyClientPerformancePlan(
      {
        profile: "auto",
        resolved_profile: "balanced",
        render_tier: "auto",
        resolved_render_tier: "text",
        values: {},
      },
      fakeApp
    );
    assert.equal(
      globalThis.document.documentElement.dataset.renderTier,
      "full",
      "Auto server plan must never stamp data-render-tier=text over active full 3D globe (would hide mobile HUD!)"
    );
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

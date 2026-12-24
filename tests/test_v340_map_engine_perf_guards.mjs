/**
 * 陪伴地图 v3.4.0 · 3D 地球渲染引擎与缩放性能防回归守卫测试
 * ----------------------------------------------------------------------------
 * 覆盖：多核 WebWorker 池与 prewarm、3D 地形迟滞回差与幂等切换、DEM 别名去重、
 * 3D 建筑单遍实心渲染与平滑起升、作用域交互态与天空共鸣冻结、动态交互 DPR、
 * 无延迟临界阻尼弹簧滚轮、GeoJSON 指纹脏检、HUD 零 innerHTML/scaleX 节流、
 * 通勤载具移动态暂停及 HTTP/1.1 并发收敛。
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const JS_DIR = path.join(ROOT, "pages", "陪伴地图", "js");
const importJs = (name) => import(new URL(`../pages/陪伴地图/js/${name}`, import.meta.url));

test("Worker pool scales across desktop cores (2..6), caps mobile, and prewarms idempotently", async () => {
  const perf = await importJs("map-engine-perf.js");
  assert.equal(perf.resolveWorkerCount({ hardwareConcurrency: 2, isMobile: false }), 2);
  assert.equal(perf.resolveWorkerCount({ hardwareConcurrency: 8, isMobile: false }), 4);
  assert.equal(perf.resolveWorkerCount({ hardwareConcurrency: 16, isMobile: false }), 6);
  assert.equal(perf.resolveWorkerCount({ hardwareConcurrency: 32, isMobile: false }), 6);
  assert.equal(perf.resolveWorkerCount({ hardwareConcurrency: 8, isMobile: true, lowMemory: false }), 2);
  assert.equal(perf.resolveWorkerCount({ hardwareConcurrency: 8, isMobile: true, lowMemory: true }), 1);

  let setCalls = 0, lastCount = 0, prewarmCalls = 0;
  const fakeLib = {
    setWorkerCount(n) { setCalls += 1; lastCount = n; },
    prewarm() { prewarmCalls += 1; },
  };
  const first = perf.configureMapLibreWorkerPool(fakeLib, {
    budget: { isMobile: false, lowMemory: false },
    nav: { hardwareConcurrency: 12 },
  });
  const second = perf.configureMapLibreWorkerPool(fakeLib, {
    budget: { isMobile: false, lowMemory: false },
    nav: { hardwareConcurrency: 12 },
  });
  assert.equal(first, 6);
  assert.equal(second, 6);
  assert.equal(setCalls, 1, "setWorkerCount must execute once per MapLibre module");
  assert.equal(lastCount, 6);
  assert.equal(prewarmCalls, 1, "prewarm() must execute once per MapLibre module");

  const engSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  assert.ok(engSrc.includes("configureMapLibreWorkerPool("), "Engine must configure multi-worker pool");
  assert.ok(engSrc.includes("maxTileCacheZoomLevels:"), "Engine must configure maxTileCacheZoomLevels");
});

test("Terrain hysteresis (6.2/4.6), idempotent setTerrain, DEM alias dedup & single-pass 3D buildings", async () => {
  const perf = await importJs("map-engine-perf.js");
  const transport = await importJs("map-tile-transport.js");

  // Hysteresis prevents rapid thrashing around zoom=5.5
  assert.equal(perf.resolveTerrainMeshWanted(5.5, false), false);
  assert.equal(perf.resolveTerrainMeshWanted(6.19, false), false);
  assert.equal(perf.resolveTerrainMeshWanted(6.2, false), true);
  assert.equal(perf.resolveTerrainMeshWanted(5.5, true), true);
  assert.equal(perf.resolveTerrainMeshWanted(4.61, true), true);
  assert.equal(perf.resolveTerrainMeshWanted(4.6, true), false);

  // Idempotent setTerrain skips redundant GPU FBO recreation
  let currentTerrain = null, setTerrainCalls = 0;
  const mockMap = {
    getTerrain: () => currentTerrain,
    setTerrain: (t) => { setTerrainCalls += 1; currentTerrain = t; },
  };
  const memo = {};
  const spec = { source: "world-terrain-dem", exaggeration: 1.35 };
  assert.equal(perf.applyTerrainIfChanged(mockMap, spec, memo), true);
  assert.equal(perf.applyTerrainIfChanged(mockMap, spec, memo), false);
  assert.equal(setTerrainCalls, 1);
  assert.equal(perf.applyTerrainIfChanged(mockMap, null, memo), true);
  assert.equal(perf.applyTerrainIfChanged(mockMap, null, memo), false);
  assert.equal(setTerrainCalls, 2);

  // Active hillshade keeps dedicated world-hillshade-dem separate from 3D terrain (zero MapLibre same-source warning)
  for (const [tUrl, hUrl] of [
    ["http://127.0.0.1:18765/api/tiles/aws_terrarium/{z}/{x}/{y}", "http://127.0.0.1:18765/api/tiles/terrain/{z}/{x}/{y}"],
    ["mcbridge://tiles/aws_terrarium/{z}/{x}/{y}", "mcbridge://tiles/terrain/{z}/{x}/{y}"],
  ]) {
    const style = {
      sources: {
        "world-terrain-dem": { type: "raster-dem", tiles: [tUrl], minzoom: 0, maxzoom: 12 },
        "world-hillshade-dem": { type: "raster-dem", tiles: [hUrl], minzoom: 4, maxzoom: 12 },
      },
      layers: [{ id: "world-terrain-hillshade", type: "hillshade", source: "world-hillshade-dem", minzoom: 4 }],
    };
    transport.normalizeStyleTileUrls(style, false, "");
    assert.equal(style.sources["world-terrain-dem"].minzoom, 5, "world-terrain-dem minzoom must clamp >= 5");
    transport.deduplicateStyleDemSources(style);
    assert.equal("world-hillshade-dem" in style.sources, true, "Active hillshade must keep separate world-hillshade-dem source");
    assert.equal(style.layers[0].source, "world-hillshade-dem");
    assert.equal(style.layers[0].minzoom, 6);
    assert.equal(style.sources["world-hillshade-dem"].maxzoom, 11);
  }

  // Backend style defaults: single-pass opacity 1.0, minzoom 13.5, DEM minzoom 5
  const gwSrc = fs.readFileSync(path.join(ROOT, "core", "geo_gateway.py"), "utf8");
  const offSrc = fs.readFileSync(path.join(ROOT, "core", "offline_packs.py"), "utf8");
  assert.ok(gwSrc.includes('"fill-extrusion-opacity": 1.0'), "geo_gateway.py must default 3D buildings to single-pass opacity 1.0");
  assert.ok(gwSrc.includes('"minzoom": 13.5'), "geo_gateway.py must lift building-3d minzoom to 13.5");
  assert.ok(gwSrc.includes('"minzoom": 5'), "geo_gateway.py must clamp world-terrain-dem minzoom to 5");
  assert.ok(offSrc.includes('"fill-extrusion-opacity": 1.0'), "offline_packs.py must default 3D buildings to opacity 1.0");
  assert.ok(offSrc.includes('"minzoom": 13.5'), "offline_packs.py must lift offline building-3d minzoom to 13.5");
  assert.ok(offSrc.includes('"minzoom": max(0, min(dem_min_z, dem_max_z, OFFLINE_DEM_MAX_ZOOM))'));
  for (const prefix of ["/api/offline/", "mcbridge://offline-"]) {
    const style = { sources: {
      "world-terrain-dem": { type: "raster-dem", minzoom: 0, maxzoom: 2, tiles: [prefix + "dem/{z}/{x}/{y}?v=abc"] },
      local: { type: "vector", minzoom: 15, maxzoom: 16, tiles: [prefix + "tiles/city/{z}/{x}/{y}?v=abc"] },
    } };
    transport.normalizeStyleTileUrls(style, false, "");
    const dem = style.sources["world-terrain-dem"];
    assert.deepEqual([dem.minzoom, dem.maxzoom], [0, 2]);
    assert.deepEqual([style.sources.local.minzoom, style.sources.local.maxzoom], [15, 16]);
  }
});

test("Interaction controller scopes is-interacting, toggles sky-ribbon freeze, dynamically scales DPR & debounces hash", async () => {
  const perf = await importJs("map-engine-perf.js");
  const listeners = new Map();
  const timers = new Map();
  let nextTid = 1, nowVal = 1000, zoom = 3.0, dpr = 1.5, moving = false;
  let settleCalls = 0, hashCalls = 0, repaintCalls = 0, extraMoveEvents = 0;

  const makeClassList = () => {
    const set = new Set();
    return {
      toggle(name, force) { const on = force === undefined ? !set.has(name) : Boolean(force); if (on) set.add(name); else set.delete(name); return on; },
      contains: (name) => set.has(name),
    };
  };
  const worldEl = { classList: makeClassList() };
  const ribbonBadge = { classList: makeClassList() };

  const fakeMap = {
    _moving: false,
    on(ev, fn) { if (!listeners.has(ev)) listeners.set(ev, new Set()); listeners.get(ev).add(fn); },
    off(ev, fn) { listeners.get(ev)?.delete(fn); },
    emit(ev) { for (const fn of listeners.get(ev) || []) fn(); },
    getZoom: () => zoom,
    isMoving: () => moving,
    getPixelRatio: () => dpr,
    setPixelRatio(r) {
      if (!this._moving) extraMoveEvents += 1;
      dpr = r;
    },
    triggerRepaint() { repaintCalls += 1; },
  };

  const ctrl = perf.createMapInteractionController(fakeMap, {
    getWorldLayer: () => worldEl,
    getSkyRibbonBadges: () => [ribbonBadge],
    onSettle: () => { settleCalls += 1; },
    onViewHashSettle: () => { hashCalls += 1; },
    now: () => nowVal,
    schedule: (fn, ms) => { const id = nextTid++; timers.set(id, { fn, at: nowVal + ms }); return id; },
    cancel: (id) => { timers.delete(id); },
  });

  const advanceTo = (target) => {
    nowVal = target;
    for (const [id, t] of [...timers.entries()]) {
      if (t.at <= nowVal) { timers.delete(id); t.fn(); }
    }
  };

  moving = true;
  fakeMap.emit("movestart");
  fakeMap.emit("zoomstart");
  assert.equal(worldEl.classList.contains("is-interacting"), true);
  assert.equal(ribbonBadge.classList.contains("is-map-interacting"), true);
  assert.equal(dpr, 1.5, "Tiny initial frame must not prematurely drop DPR");

  zoom = 3.25;
  fakeMap.emit("move");
  assert.equal(dpr, 1.0, "Active zoom must lower DPR to 1.0");
  assert.equal(extraMoveEvents, 0, "Silent DPR toggle must guard _moving to avoid synthetic move events");
  assert.ok(repaintCalls >= 1);

  // External DPR update while lowered should take effect on settle
  ctrl.setBasePixelRatio(2.0);
  assert.equal(dpr, 1.0);

  moving = false;
  fakeMap.emit("moveend");
  advanceTo(1100);
  assert.equal(settleCalls, 0);
  assert.equal(hashCalls, 0);

  advanceTo(1160);
  assert.equal(settleCalls, 1);
  assert.equal(dpr, 2.0, "Settle must restore latest base DPR");
  assert.equal(worldEl.classList.contains("is-interacting"), false);
  assert.equal(ribbonBadge.classList.contains("is-map-interacting"), false);
  assert.equal(hashCalls, 0, "Hash write must still be debounced at 160ms");

  advanceTo(1260);
  assert.equal(hashCalls, 1, "Hash write fires cleanly at 250ms");

  ctrl.destroy();
  const engSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  assert.equal(engSrc.includes('document.body?.classList?.add("map-interacting")'), false, "Must NOT mutate document.body class");
});

test("Spring wheel zoom eliminates Windows 40ms delay, adapts notch speed & preserves trackpad/pinch", async () => {
  const perf = await importJs("map-engine-perf.js");

  // Critically-damped easing invariants across initial slopes
  for (const slope of [0, 1.2, 3.0, 4.0]) {
    const ease = perf.createCriticallyDampedEasing(slope);
    assert.equal(ease(0), 0);
    assert.equal(ease(1), 1);
    let prev = 0;
    for (let i = 1; i <= 20; i += 1) {
      const v = ease(i / 20);
      assert.ok(v >= prev - 1e-9 && v <= 1 + 1e-9, `Easing must be monotonic without overshoot (slope=${slope})`);
      prev = v;
    }
  }

  // Notch speed adaptation: isolated 0.34 -> fast burst 0.72 (~22 notches from z1.6 to z16.5)
  assert.equal(perf.resolveWheelNotchZoom(500), perf.WHEEL_NOTCH_ZOOM_SLOW);
  assert.equal(perf.resolveWheelNotchZoom(40), perf.WHEEL_NOTCH_ZOOM_FAST);
  const notchesGlobeToStreet = (16.5 - 1.6) / perf.WHEEL_NOTCH_ZOOM_FAST;
  assert.ok(notchesGlobeToStreet >= 18 && notchesGlobeToStreet <= 25);

  let nowVal = 5000, lastRate = 1 / 350;
  const received = [];
  const fakeMap = {
    scrollZoom: {
      _startZoom: 2,
      _targetZoom: 2.34,
      setWheelZoomRate(r) { lastRate = r; },
      wheel(e) { received.push({ deltaY: e.deltaY, rate: lastRate, ctrlKey: e.ctrlKey }); },
      _smoothOutEasing(d) { return (t) => t; },
    },
  };
  const handle = perf.installSpringWheelZoom(fakeMap, { now: () => nowVal });
  assert.ok(handle);

  // First Windows mouse notch (deltaY = -100): quantized to exact multiple of MAPLIBRE_WHEEL_QUANTUM -> 0ms delay!
  fakeMap.scrollZoom.wheel({ deltaY: -100, deltaX: 0, deltaMode: 0, ctrlKey: false, preventDefault() {} });
  assert.equal(received.length, 1);
  const rem = Math.abs(received[0].deltaY) % perf.MAPLIBRE_WHEEL_QUANTUM;
  assert.ok(rem < 1e-9 || Math.abs(rem - perf.MAPLIBRE_WHEEL_QUANTUM) < 1e-9, "Wheel delta must match MapLibre wheel quantum");
  const actualZoomStep = Math.log2(2 / (1 + Math.exp(-Math.abs(received[0].deltaY) * received[0].rate)));
  assert.ok(Math.abs(actualZoomStep - perf.WHEEL_NOTCH_ZOOM_SLOW) < 0.01);

  // Rapid burst notch (50ms later) accelerates smoothly
  nowVal += 50;
  fakeMap.scrollZoom.wheel({ deltaY: -100, deltaX: 0, deltaMode: 0, ctrlKey: false, preventDefault() {} });
  const fastStep = Math.log2(2 / (1 + Math.exp(-Math.abs(received[1].deltaY) * received[1].rate)));
  assert.ok(Math.abs(fastStep - perf.WHEEL_NOTCH_ZOOM_FAST) < 0.01);

  // Trackpad pinch (ctrlKey) & tiny smooth trackpad deltas pass straight through unchanged
  nowVal += 600;
  fakeMap.scrollZoom.wheel({ deltaY: -3, deltaX: 0, deltaMode: 0, ctrlKey: false });
  assert.equal(received[2].deltaY, -3);
  assert.equal(received[2].rate, 1 / 350);

  nowVal += 600;
  fakeMap.scrollZoom.wheel({ deltaY: -18, deltaX: 0, deltaMode: 0, ctrlKey: true });
  assert.equal(received[3].deltaY, -18);
  assert.equal(received[3].ctrlKey, true);

  handle.uninstall();
});

test("GeoJSON fingerprint dedup, solar dead-GeoJSON bypass, single-pass 3D paint & HUD/vehicle perf guards", async () => {
  const perf = await importJs("map-engine-perf.js");
  const cam = await importJs("map-cinematic-camera.js");
  const transport = await importJs("map-tile-transport.js");
  const vehMod = await importJs("map-3d-transit-vehicles.js");

  // 1. GeoJSON fingerprint dirty check
  let setDataCalls = 0;
  const fakeSrc = { setData() { setDataCalls += 1; } };
  const memo = new Map();
  const fakeGeoMap = { getSource: () => fakeSrc };
  const fc = { type: "FeatureCollection", features: [{ type: "Feature", properties: { id: 1 }, geometry: { type: "Point", coordinates: [8.5, 47.3] } }] };
  assert.equal(perf.setSourceDataIfChanged(fakeGeoMap, "mc-edges", fc, memo), true);
  assert.equal(perf.setSourceDataIfChanged(fakeGeoMap, "mc-edges", fc, memo), false);
  assert.equal(setDataCalls, 1);

  // 2. Solar bypass when WebGL2 terminator is active: 0 mc-solar-terminator.setData calls & dirty-checked GL uniforms
  let termSetData = 0, glSolarCalls = 0;
  const solarMap = {
    getZoom: () => 2.5,
    getCenter: () => ({ lat: 47.37, lng: 8.54 }),
    getStyle: () => ({ version: 8 }),
    getSource: (id) => (id === "mc-solar-terminator" ? { setData() { termSetData += 1; } } : null),
    getLayer: () => null,
    setSky() {},
    setLight() {},
  };
  const solarCtx = {
    mlReady: true, _webglContextLost: false, realDayNight: true, currentLayerMode: "vector3d", currentTheme: "muji_paper",
    _lastSolarSig: "", _lastTerminatorSig: "", _lastHillshadeSig: "", _geoMemo: new Map(),
    terminatorGlLayer: { isReady: () => true, updateSolar() { glSolarCalls += 1; } },
    atmosphereGlLayer: { updateAtmosphere() {} },
    geHud: { updateSolarBadge() {} },
  };
  const d = new Date("2026-06-21T12:00:00Z");
  cam.applySolarLightingToMap(solarMap, solarCtx, d);
  cam.applySolarLightingToMap(solarMap, solarCtx, d);
  assert.equal(termSetData, 0, "Must skip mc-solar-terminator setData when WebGL2 terminator is ready");
  assert.equal(glSolarCalls, 1, "Must skip redundant GL terminator uniform updates when subsolar point unchanged");

  // 3. Default arc_3d bright mode sets fill-extrusion-opacity = 1.0 (single-pass); skipElevate avoids duplicate moveLayer
  let moveLayerCount = 0;
  const paintWritten = new Map();
  const routeMap = {
    getStyle: () => ({ version: 8 }),
    getLayer: (id) => ({ id }),
    getSource: () => ({ setData() {} }),
    setLayoutProperty() {},
    setPaintProperty(id, k, v) { paintWritten.set(`${id}:${k}`, v); },
    moveLayer() { moveLayerCount += 1; },
  };
  cam.syncRouteLineModeAnd3dArcs(routeMap, null, { places: [], edges: [], showTrails: false }, { routeLineMode: "arc_3d", skipElevate: true });
  assert.equal(paintWritten.get("building-3d:fill-extrusion-opacity"), 1.0);
  assert.equal(moveLayerCount, 0, "skipElevate must skip duplicate elevateCompanionOverlayLayers sweep");

  // 4. Solar badge updater performs ZERO innerHTML writes on update
  let badgeInnerHtmlWrites = 0;
  const makeNode = (tag, cls, txt = "") => ({
    tag, className: cls, textContent: txt, hidden: false, title: "", dataset: {}, children: [],
    classList: { toggle() {} },
    append(...kids) { this.children.push(...kids); },
    set innerHTML(_v) { badgeInnerHtmlWrites += 1; },
  });
  const solarBadge = makeNode("div", "mc-ge-solar-badge");
  const solarTextEl = makeNode("span", "mc-ge-solar-text");
  const solarToggleBtn = makeNode("button", "mc-ge-solar-mode-btn", "真实昼夜");
  const updateBadge = perf.createSolarBadgeUpdater({
    solarBadge, solarTextEl, solarToggleBtn,
    mk: (t, c, txt) => makeNode(t, c, txt),
    mkIco: (t, c) => makeNode(t, c),
  });
  updateBadge({ realDayNight: true, phase: "day", phaseLabel: "白昼日光", subsolar: { lat: 23, lng: 10 }, solarAltDeg: 55 });
  updateBadge({ realDayNight: true, phase: "night", phaseLabel: "深邃夜幕", subsolar: { lat: 23, lng: 10 }, solarAltDeg: -20 });
  assert.equal(badgeInnerHtmlWrites, 0, "Solar badge update must never rewrite innerHTML");

  // 5. Tile-stream progress coalescing writes SVG offset only when percentage changes
  let arcWrites = 0;
  const streamCtrl = perf.createStreamProgressController({
    streamWrap: { classList: { toggle() {}, remove() {} } },
    streamArc: { setAttribute() { arcWrites += 1; } },
    streamPct: { textContent: "" },
    stallTimeoutMs: 60000,
  });
  streamCtrl.update(42, { overseas: true });
  streamCtrl.update(42, { overseas: true });
  streamCtrl.update(42.2, { overseas: true });
  assert.equal(arcWrites, 1, "Repeated identical percentage must not rewrite SVG attributes");
  streamCtrl.update(100, { overseas: true });
  assert.equal(arcWrites, 2);
  streamCtrl.cleanup();

  // 6. HTTP/1.1 direct loopback concurrency caps at 6; bridge/HTTPS retains higher budget
  const deskBudget = { maxParallelImageRequests: 24 };
  const loopbackLoc = { protocol: "http:", hostname: "127.0.0.1" };
  assert.equal(transport.resolveTileRequestConcurrency(deskBudget, { isDashboardHost: false }, loopbackLoc), 6);
  assert.equal(
    transport.resolveTileRequestConcurrency(deskBudget, { isDashboardHost: true, directLoopbackBase: "http://127.0.0.1:18765" }, loopbackLoc),
    6
  );
  assert.equal(
    transport.resolveTileRequestConcurrency(deskBudget, { isDashboardHost: true, directLoopbackBase: "" }, loopbackLoc),
    24
  );

  // 7. HUD scaleBar uses pure transform: scaleX() & transit vehicles check mapRef.isMoving()
  const hudSrc = fs.readFileSync(path.join(JS_DIR, "map-google-earth-hud.js"), "utf8");
  const vehSrc = fs.readFileSync(path.join(JS_DIR, "map-3d-transit-vehicles.js"), "utf8");
  assert.ok(hudSrc.includes("scaleX("), "HUD scaleBar must animate via GPU transform: scaleX()");
  assert.ok(vehSrc.includes("mapRef.isMoving?.()"), "Transit vehicles timer must pause while map is moving");
  assert.equal(typeof vehMod.create3dTransitVehiclesLayer, "function");

  // 8. Strict <= 1,200 line cap across all touched JS modules
  const touchedJs = [
    "map-engine-manager.js", "map-engine-perf.js", "map-tile-transport.js",
    "map-cinematic-camera.js", "map-google-earth-hud.js", "map-3d-transit-vehicles.js",
  ];
  for (const f of touchedJs) {
    const lines = fs.readFileSync(path.join(JS_DIR, f), "utf8").split("\n").length;
    assert.ok(lines <= 1200, `${f} must stay <= 1,200 lines (got ${lines})`);
  }
});

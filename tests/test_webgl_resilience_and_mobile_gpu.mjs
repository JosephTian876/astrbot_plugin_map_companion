/**
 * WebGL Resilience, Zero-Leak Probing, Real-Earth Recovery & Mobile GPU Budget Suite
 * ----------------------------------------------------------------------------------
 * Verifies:
 * (a) 50x repeated hasWebGLSupport() / hasWebGLContext() / probeWebGLSupportCached()
 *     create <= 1 canvas, immediately invoke WEBGL_lose_context.loseContext(), zero canvas size,
 *     and explicit render tiers skip WebGL probing completely.
 * (b) webglcontextlost NEVER calls _activateTier0Canvas(), switchRenderTier("flat"),
 *     applyFlatTierToLiveMap(), setSky(), setProjection(), easeTo(), or getContext(),
 *     and properly guards live overlay/lighting/route methods while lost.
 * (c) Re-armable webglcontextrestored + style.load and 5s recovery watchdog cleanly restore
 *     Real 3D Earth & camera pose (capped at 3 rebuilds / 30s -> non-destructive manual reload).
 * (d) auto ALWAYS resolves to full (Real 3D Earth) on WebGL devices (even deviceMemory <= 4
 *     or cores <= 4), falling back to text ONLY when WebGL is completely unavailable.
 * (e) window.__MC_PAUSE_WEBGL__() / __MC_RESUME_WEBGL__() / __MC_TRIM_GPU_CACHE__() work safely.
 * (f) Mobile GPU/VRAM budget, zero backdrop-filter blur over WebGL on mobile, compact <=480px
 *     search bar, mobile place label decluttering, and hardened MapTier0Canvas.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

const probeMod = await import(pathToFileURL(path.join(JS_DIR, "webgl-probe.js")).href);
const recoveryMod = await import(pathToFileURL(path.join(JS_DIR, "webgl-recovery.js")).href);
const navOverlayMod = await import(pathToFileURL(path.join(JS_DIR, "map-nav-overlay.js")).href);
const tierMod = await import(pathToFileURL(path.join(JS_DIR, "render-tier-manager.js")).href);
const transportMod = await import(pathToFileURL(path.join(JS_DIR, "map-tile-transport.js")).href);
const mobileMod = await import(pathToFileURL(path.join(JS_DIR, "mobile-ux-controller.js")).href);
const camMod = await import(pathToFileURL(path.join(JS_DIR, "map-cinematic-camera.js")).href);
const controlsMod = await import(pathToFileURL(path.join(JS_DIR, "map-controls-3d.js")).href);
const hudMod = await import(pathToFileURL(path.join(JS_DIR, "map-google-earth-hud.js")).href);
const tier0Mod = await import(pathToFileURL(path.join(JS_DIR, "map-tier0-canvas.js")).href);
const atmoMod = await import(pathToFileURL(path.join(JS_DIR, "map-globe-atmosphere-gl.js")).href);
const termMod = await import(pathToFileURL(path.join(JS_DIR, "map-globe-terminator-gl.js")).href);

function createFakeEl(tag = "div", id = "") {
  const cls = new Set();
  const listeners = new Map();
  const attrs = new Map();
  const el = {
    tagName: String(tag).toUpperCase(),
    id,
    type: "",
    value: "",
    placeholder: "",
    textContent: "",
    title: "",
    hidden: false,
    dataset: {},
    style: {},
    children: [],
    parentElement: null,
    get className() { return [...cls].join(" "); },
    set className(v) {
      cls.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => cls.add(c));
    },
    classList: {
      add: (...ns) => ns.forEach((n) => cls.add(n)),
      remove: (...ns) => ns.forEach((n) => cls.delete(n)),
      toggle: (n, f) => {
        const next = f === undefined ? !cls.has(n) : Boolean(f);
        if (next) cls.add(n); else cls.delete(n);
        return next;
      },
      contains: (n) => cls.has(n),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => (attrs.has(k) ? attrs.get(k) : null),
    appendChild(ch) { ch.parentElement = el; el.children.push(ch); return ch; },
    append(...nodes) { for (const n of nodes) if (n && typeof n === "object") el.appendChild(n); },
    remove() {
      if (!el.parentElement) return;
      const idx = el.parentElement.children.indexOf(el);
      if (idx >= 0) el.parentElement.children.splice(idx, 1);
      el.parentElement = null;
    },
    addEventListener(t, fn) {
      if (!listeners.has(t)) listeners.set(t, new Set());
      listeners.get(t).add(fn);
    },
    removeEventListener(t, fn) { listeners.get(t)?.delete(fn); },
    dispatchEvent(ev) {
      const e = { preventDefault() {}, stopPropagation() {}, target: el, ...ev };
      for (const fn of [...(listeners.get(e.type) || [])]) fn(e);
    },
    click() { el.dispatchEvent({ type: "click" }); },
    querySelector(sel) {
      for (const ch of el.children) {
        if (sel.startsWith("#") && ch.id === sel.slice(1)) return ch;
        if (sel.startsWith(".") && ch.classList.contains(sel.slice(1))) return ch;
        const hit = ch.querySelector?.(sel);
        if (hit) return hit;
      }
      return null;
    },
  };
  return el;
}

test("(a) 50x repeated WebGL probes create <= 1 canvas, immediately loseContext & zero canvas; explicit tiers skip probing", () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  probeMod.resetWebGLProbeCacheForTests();
  tierMod.setLocalRenderTierOverride("auto");

  let canvasCreates = 0;
  let getContextCalls = 0;
  let loseContextCalls = 0;
  const createdCanvases = [];

  const mockDoc = {
    documentElement: createFakeEl("html"),
    createElement(tag) {
      if (tag === "canvas") {
        canvasCreates += 1;
        const c = {
          width: 300,
          height: 150,
          getContext(type) {
            getContextCalls += 1;
            if (type !== "webgl2") return null;
            return {
              RENDERER: 7937,
              VENDOR: 7936,
              getExtension(name) {
                if (name === "WEBGL_debug_renderer_info") {
                  return { UNMASKED_RENDERER_WEBGL: 37446, UNMASKED_VENDOR_WEBGL: 37445 };
                }
                if (name === "WEBGL_lose_context") {
                  return { loseContext() { loseContextCalls += 1; } };
                }
                return null;
              },
              getParameter(p) {
                if (p === 37446) return "ANGLE (Qualcomm, Adreno 740)";
                if (p === 37445) return "Qualcomm";
                return "";
              },
            };
          },
        };
        createdCanvases.push(c);
        return c;
      }
      return createFakeEl(tag);
    },
  };
  const mockWin = { document: mockDoc, location: { search: "" }, navigator: { deviceMemory: 4, hardwareConcurrency: 4 } };
  globalThis.document = mockDoc;
  globalThis.window = mockWin;

  try {
    // Explicit tiers MUST skip WebGL probe completely (0 canvases created!)
    assert.equal(tierMod.resolveClientRenderTier({ search: "?tier=flat", win: mockWin }).resolvedTier, "flat");
    assert.equal(tierMod.resolveClientRenderTier({ search: "?tier=text", win: mockWin }).resolvedTier, "text");
    assert.equal(tierMod.resolveClientRenderTier({ search: "", configRenderTier: "full", win: mockWin }).resolvedTier, "full");
    assert.equal(canvasCreates, 0, "Explicit render tiers must create 0 WebGL probe canvases");

    // 50x repeated calls across mobileUx, tileTransport, and renderTierManager
    for (let i = 0; i < 50; i += 1) {
      assert.equal(mobileMod.hasWebGLSupport(), true);
      assert.equal(transportMod.hasWebGLContext(), true);
      const r = probeMod.probeWebGLSupportCached();
      assert.equal(r.webgl, true);
      assert.equal(r.webgl2, true);
      assert.equal(r.softwareGpu, false);
      assert.ok(r.renderer.includes("Adreno 740"));
    }

    assert.equal(canvasCreates, 1, "50x repeated WebGL probes must create <= 1 canvas");
    assert.equal(getContextCalls, 1, "50x repeated WebGL probes must call getContext at most once");
    assert.equal(loseContextCalls, 1, "WebGL probe must immediately invoke WEBGL_lose_context.loseContext()");
    assert.equal(createdCanvases[0].width, 0, "Probe canvas width must be zeroed");
    assert.equal(createdCanvases[0].height, 0, "Probe canvas height must be zeroed");

    // __MC_SIMULATE_NO_WEBGL__ returns false immediately with 0 extra canvases
    mockWin.__MC_SIMULATE_NO_WEBGL__ = true;
    assert.equal(mobileMod.hasWebGLSupport(), false);
    assert.equal(canvasCreates, 1);
  } finally {
    probeMod.resetWebGLProbeCacheForTests();
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

test("(b)+(c) webglcontextlost NEVER downgrades or calls setSky/setProjection/easeTo/getContext; re-armable restore & 5s watchdog rebuild Real Earth", async () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;

  const body = createFakeEl("body");
  body.classList.add("map-interacting");
  const worldLayer = createFakeEl("div", "map-layer-world");
  body.appendChild(worldLayer);
  const docListeners = new Map();
  const mockDoc = {
    body,
    documentElement: createFakeEl("html"),
    visibilityState: "visible",
    hidden: false,
    createElement: (t) => createFakeEl(t),
    getElementById: (id) => (id === "map-layer-world" ? worldLayer : body.querySelector(`#${id}`)),
    addEventListener(t, fn) {
      if (!docListeners.has(t)) docListeners.set(t, new Set());
      docListeners.get(t).add(fn);
    },
    removeEventListener(t, fn) { docListeners.get(t)?.delete(fn); },
    dispatchVisibility(vis) {
      mockDoc.visibilityState = vis;
      mockDoc.hidden = vis !== "visible";
      for (const fn of [...(docListeners.get("visibilitychange") || [])]) fn();
    },
  };
  const winEvents = [];
  const mockWin = {
    document: mockDoc,
    dispatchEvent: (ev) => winEvents.push(ev.type),
  };
  globalThis.document = mockDoc;
  globalThis.window = mockWin;

  try {
    const forbiddenCalls = [];
    const toasts = [];
    const jumpedPoses = [];
    let arcsPaused = 0, arcsResumed = 0;
    let vehiclesPaused = 0, vehiclesResumed = 0;
    let fogPaused = 0, fogResumed = 0;
    let orbitStopped = 0, starfieldPaused = 0, resizeCalls = 0;
    let teardownCalls = 0, activateCalls = 0;

    const canvasListeners = new Map();
    const fakeMap = {
      style: { loaded: true },
      getCanvas: () => ({
        addEventListener: (t, fn) => canvasListeners.set(t, fn),
        removeEventListener: (t) => canvasListeners.delete(t),
        getContext: () => { forbiddenCalls.push("getContext"); return null; },
      }),
      getCenter: () => ({ lng: 139.5467, lat: 35.3192 }),
      getZoom: () => 14.2,
      getPitch: () => 58,
      getBearing: () => -24,
      setSky: () => forbiddenCalls.push("setSky"),
      setProjection: () => forbiddenCalls.push("setProjection"),
      easeTo: () => forbiddenCalls.push("easeTo"),
      setTerrain: () => forbiddenCalls.push("setTerrain"),
      setLayoutProperty: () => forbiddenCalls.push("setLayoutProperty"),
      jumpTo: (opts) => jumpedPoses.push(opts),
      resize: () => { resizeCalls += 1; },
      triggerRepaint: () => {},
      remove: () => {},
    };

    const fakeEngine = {
      mlMap: fakeMap,
      mlReady: true,
      _webglContextLost: false,
      _pendingRecoveryRestore: false,
      _pendingRebuildCameraPose: null,
      _recoveryCameraPose: null,
      _rebuildingMapLibre: false,
      _webglPaused: false,
      _solarTimer: setInterval(() => {}, 60000),
      arcs3dLayer: { pause: () => { arcsPaused += 1; }, resume: () => { arcsResumed += 1; }, setArcs: () => forbiddenCalls.push("setArcs") },
      transitVehiclesLayer: { pause: () => { vehiclesPaused += 1; }, resume: () => { vehiclesResumed += 1; }, setVehicles: () => forbiddenCalls.push("setVehicles") },
      fogGlLayer: { pause: () => { fogPaused += 1; }, resume: () => { fogResumed += 1; } },
      cinematicCam: { stopOrbit: () => { orbitStopped += 1; } },
      mlControls: { setStarfieldActive: (v) => { if (!v) starfieldPaused += 1; }, syncCameraUi: () => {} },
      callbacks: { onToast: (msg, kind) => toasts.push({ msg, kind }) },
      _activateTier0Canvas: () => forbiddenCalls.push("_activateTier0Canvas"),
      switchRenderTier: () => forbiddenCalls.push("switchRenderTier"),
      _startSolarRefreshTimer: () => {},
      _teardownMapLibreForRebuild: () => { teardownCalls += 1; fakeEngine.mlMap = null; fakeEngine.mlReady = false; },
      _activateTier1MapLibre: async () => { activateCalls += 1; fakeEngine.mlMap = fakeMap; fakeEngine.mlReady = true; },
    };

    const sm = recoveryMod.createWebglRecoveryStateMachine(fakeEngine, {
      watchdogMs: 40,
      rebuildYieldMs: 10,
      maxRebuildsPerWindow: 3,
      rebuildWindowMs: 30000,
      doc: mockDoc,
    });
    const guardCleanup = navOverlayMod.attachWebglContextLostGuard(fakeMap, {
      getDetail: () => ({ renderTier: "full" }),
      onContextLost: () => sm.onContextLost(),
      onContextRestored: () => sm.onContextRestored(),
    });

    // 1. Simulate MapLibre clearing style = null then firing webglcontextlost
    fakeMap.style = null;
    let prevented = false;
    canvasListeners.get("webglcontextlost")({ preventDefault() { prevented = true; } });
    assert.equal(prevented, true);
    assert.equal(fakeEngine._webglContextLost, true);
    assert.equal(fakeEngine.mlReady, false);
    assert.equal(body.classList.contains("map-interacting"), false, "body.map-interacting must be cleared on context lost");
    assert.equal(arcsPaused, 1);
    assert.equal(vehiclesPaused, 1);
    assert.equal(fogPaused, 1);
    assert.equal(orbitStopped, 1);
    assert.equal(starfieldPaused, 1);
    assert.equal(fakeEngine._solarTimer, null);
    assert.ok(toasts.some((t) => t.msg.includes("正在恢复 3D 地球")));

    // Guards while lost: applyFlatTierToLiveMap, applySolarLightingToMap, syncRouteLineModeAnd3dArcs MUST be total no-ops!
    navOverlayMod.applyFlatTierToLiveMap(fakeEngine);
    camMod.applySolarLightingToMap(fakeMap, fakeEngine);
    camMod.syncRouteLineModeAnd3dArcs(fakeMap, fakeEngine.arcs3dLayer, { places: [], edges: [] }, { webglContextLost: true });
    assert.deepEqual(forbiddenCalls, [], `Forbidden calls during webglcontextlost: ${forbiddenCalls.join(", ")}`);

    // 2. Simulate webglcontextrestored + subsequent style.load before watchdog fires
    fakeMap.style = { loaded: true };
    canvasListeners.get("webglcontextrestored")({});
    assert.equal(fakeEngine._webglContextLost, false);
    assert.equal(fakeEngine._pendingRecoveryRestore, true);
    assert.ok(winEvents.includes("mc:webgl-context-restored"));

    fakeEngine.mlReady = true;
    const restored = sm.onStyleLoadAfterRecovery(fakeMap);
    assert.equal(restored, true);
    assert.equal(jumpedPoses.length, 1);
    assert.deepEqual(jumpedPoses[0].center, [139.5467, 35.3192]);
    assert.equal(jumpedPoses[0].zoom, 14.2);
    assert.equal(jumpedPoses[0].pitch, 58);
    assert.equal(jumpedPoses[0].bearing, -24);
    assert.equal(resizeCalls, 1);
    assert.ok(toasts.some((t) => t.msg.includes("3D 地球已恢复")));

    // 3. Re-armable: a SECOND webglcontextlost without restore triggers watchdog rebuild (ONLY when visible!)
    mockDoc.visibilityState = "hidden";
    mockDoc.hidden = true;
    canvasListeners.get("webglcontextlost")({ preventDefault() {} });
    await new Promise((r) => setTimeout(r, 70));
    assert.equal(activateCalls, 0, "Watchdog must NOT rebuild while tab/WebView is hidden");

    // Becoming visible triggers deferred rebuild
    mockDoc.dispatchVisibility("visible");
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(teardownCalls, 1);
    assert.equal(activateCalls, 1);
    assert.deepEqual(fakeEngine._pendingRebuildCameraPose?.center, [139.5467, 35.3192]);

    // 4. Rate cap: 2 more rebuilds hit 3/30s cap; 4th shows manual reload banner (STILL never beige grid!)
    assert.equal(await sm.rebuildInstance(), true);
    assert.equal(await sm.rebuildInstance(), true);
    assert.equal(await sm.rebuildInstance(), false, "4th rebuild within 30s must be rate-limited");
    const reloadBanner = mockDoc.getElementById("mc-earth-reload-banner");
    assert.ok(reloadBanner, "Manual reload banner must appear after 3 rebuilds in 30s");
    assert.equal(forbiddenCalls.includes("_activateTier0Canvas"), false, "Must NEVER switch to beige grid");

    // Clicking manual reload button triggers clean rebuild
    const reloadBtn = mockDoc.getElementById("btn-mc-earth-reload");
    assert.ok(reloadBtn && reloadBtn.textContent.includes("重新加载 3D 地球"));
    reloadBtn.click();
    await new Promise((r) => setTimeout(r, 40));
    assert.equal(activateCalls, 4, "Manual reload button must rebuild 3D Earth");

    guardCleanup();
    sm.destroy();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

test("(d) auto ALWAYS resolves to full on WebGL devices (even low RAM/cores/software), text ONLY when WebGL absent", () => {
  tierMod.setLocalRenderTierOverride("auto");
  const cases = [
    { webgl2: true, webgl1: true, gpuTier: "integrated", deviceMemoryGb: 2, hardwareConcurrency: 2, saveData: false },
    { webgl2: true, webgl1: true, gpuTier: "software", deviceMemoryGb: 4, hardwareConcurrency: 4, saveData: true },
    { webgl2: false, webgl1: true, gpuTier: "unknown", deviceMemoryGb: 3, hardwareConcurrency: 4, saveData: false },
  ];
  for (const caps of cases) {
    const res = tierMod.resolveClientRenderTier({ search: "", capabilities: caps, litePerformanceMode: true });
    assert.equal(res.resolvedTier, "full", `WebGL device must always resolve auto -> full (${JSON.stringify(caps)})`);
  }
  const noWebgl = tierMod.resolveClientRenderTier({
    search: "",
    capabilities: { webgl2: false, webgl1: false, gpuTier: "unknown", deviceMemoryGb: 16, hardwareConcurrency: 12, saveData: false },
  });
  assert.equal(noWebgl.resolvedTier, "text");
  assert.equal(noWebgl.reason, "no_webgl");
});

test("(e) window.__MC_PAUSE_WEBGL__ / __MC_RESUME_WEBGL__ / __MC_TRIM_GPU_CACHE__ work cleanly without throwing", () => {
  const fakeWin = {};
  let pausedA = 0, resumedA = 0, trimmedCaches = 0, repainted = 0, resized = 0;
  const fakeEngine = {
    activeTier: "tier1_maplibre",
    mlReady: true,
    _webglContextLost: false,
    _solarTimer: setInterval(() => {}, 60000),
    arcs3dLayer: { pause: () => { pausedA += 1; }, resume: () => { resumedA += 1; } },
    transitVehiclesLayer: { pause: () => {}, resume: () => {} },
    fogGlLayer: { pause: () => {}, resume: () => {} },
    cinematicCam: { stopOrbit: () => {} },
    mlControls: { setStarfieldActive: () => {}, syncCameraUi: () => {} },
    _startSolarRefreshTimer: () => {},
    mlMap: {
      style: {
        tileManagers: {
          basemap: { _outOfViewCache: { reset: () => { trimmedCaches += 1; } } },
          dem: { _outOfViewCache: { reset: () => { trimmedCaches += 1; } } },
        },
      },
      resize: () => { resized += 1; },
      triggerRepaint: () => { repainted += 1; },
    },
  };

  const cleanup = recoveryMod.installWindowWebglHooks(fakeEngine, fakeWin);
  assert.equal(fakeWin.__MC_PAUSE_WEBGL__().paused, true);
  assert.equal(pausedA, 1);
  assert.equal(fakeEngine._solarTimer, null);

  assert.equal(fakeWin.__MC_RESUME_WEBGL__().paused, false);
  assert.equal(resumedA, 1);
  assert.equal(resized, 1);
  assert.equal(repainted, 1);

  const trimRes = fakeWin.__MC_TRIM_GPU_CACHE__();
  assert.equal(trimRes.ok, true);
  assert.equal(trimRes.trimmed, 2);
  assert.equal(trimmedCaches, 2);

  // Safe when map is null or context lost
  fakeEngine._webglContextLost = true;
  assert.equal(fakeWin.__MC_TRIM_GPU_CACHE__().trimmed, 0);
  assert.equal(fakeWin.__MC_RESUME_WEBGL__().recovering, true);
  cleanup();
});

test("(f) Mobile GPU budget, custom sphere segment halving, CSS zero-blur on mobile, compact <=480px search & label collision declutter", () => {
  const lowRamMobile = recoveryMod.detectMobileGpuBudget({
    isFlat: false,
    isLite: false,
    win: { innerWidth: 390, devicePixelRatio: 3, navigator: { deviceMemory: 4 }, location: { search: "?embed=android" } },
    doc: null,
  });
  assert.equal(lowRamMobile.isMobile, true);
  assert.equal(lowRamMobile.pixelRatio, 1.5);
  assert.equal(lowRamMobile.antialias, false);
  assert.equal(lowRamMobile.powerPreference, "default");
  assert.equal(lowRamMobile.maxTileCacheSize, 96);
  assert.equal(lowRamMobile.maxParallelImageRequests, 8);
  assert.equal(lowRamMobile.skipHillshadeDem, true);
  assert.deepEqual(lowRamMobile.atmosphereSegments, [48, 96]);
  assert.deepEqual(lowRamMobile.terminatorSegments, [32, 64]);

  const highRamMobile = recoveryMod.detectMobileGpuBudget({
    isFlat: false,
    isLite: false,
    win: { innerWidth: 412, devicePixelRatio: 3, navigator: { deviceMemory: 8 }, location: { search: "" } },
    doc: null,
  });
  assert.equal(highRamMobile.pixelRatio, 2);
  assert.equal(highRamMobile.maxTileCacheSize, 192);

  // Mobile stripDisabledTerrainFromStyle removes duplicate world-hillshade-dem when skipHillshadeDem=true
  const style = {
    sources: { "world-terrain-dem": { type: "raster-dem" }, "world-hillshade-dem": { type: "raster-dem" } },
    layers: [{ id: "bg", type: "background" }, { id: "world-terrain-hillshade", type: "hillshade" }],
  };
  transportMod.stripDisabledTerrainFromStyle(style, true, { skipHillshadeDem: true });
  assert.equal("world-hillshade-dem" in style.sources, false);
  assert.equal("world-terrain-dem" in style.sources, true);
  assert.equal(style.layers.some((l) => l.id === "world-terrain-hillshade"), false);

  // Halved sphere mesh upload counts when mobile options passed
  const uploaded = [];
  const stubGl = {
    VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3, LINK_STATUS: 4,
    ARRAY_BUFFER: 5, ELEMENT_ARRAY_BUFFER: 6, STATIC_DRAW: 7, FLOAT: 5126,
    BLEND: 3042, DEPTH_TEST: 2929, CULL_FACE: 2884, TRIANGLES: 4, UNSIGNED_SHORT: 5123,
    ONE: 1, ONE_MINUS_SRC_ALPHA: 771,
    createShader: () => ({}), shaderSource() {}, compileShader() {}, getShaderParameter: () => true, deleteShader() {},
    createProgram: () => ({}), attachShader() {}, linkProgram() {}, getProgramParameter: () => true, deleteProgram() {},
    createBuffer: () => ({}), bindBuffer() {},
    bufferData(target, data) { if (target === 6) uploaded.push(data.length); },
    getAttribLocation: () => 0, getUniformLocation: () => ({}),
    useProgram() {}, uniformMatrix4fv() {}, uniform4fv() {}, uniform3f() {}, uniform1f() {},
    bindVertexArray() {}, enableVertexAttribArray() {}, disableVertexAttribArray() {}, vertexAttribPointer() {},
    enable() {}, disable() {}, blendFuncSeparate() {}, drawElements() {},
  };
  const mobAtmo = atmoMod.createGlobeAtmosphereLayer("atmo_mob", { latBands: 48, lonBands: 96 });
  const mobTerm = termMod.createSphericalTerminatorLayer("term_mob", { latBands: 32, lonBands: 64 });
  mobAtmo.onAdd({ getZoom: () => 2, triggerRepaint() {} }, stubGl);
  mobTerm.onAdd({ getZoom: () => 2, triggerRepaint() {} }, stubGl);
  assert.equal(uploaded.length, 0, "Fallback sphere meshes must upload lazily, not eagerly in onAdd");
  const singularArgs = { defaultProjectionData: { mainMatrix: new Float32Array(16), clippingPlane: new Float32Array([0, 0, 1, -0.35]), projectionTransition: 1.0 } };
  mobAtmo.render(stubGl, singularArgs);
  mobTerm.render(stubGl, singularArgs);
  assert.equal(uploaded[0], 48 * 96 * 6);
  assert.equal(uploaded[1], 32 * 64 * 6);

  // Mobile CSS disables backdrop-filter over WebGL canvas and compacts <=480px search ? button
  const mobileCss = fs.readFileSync(path.join(PAGE_DIR, "css", "mobile-responsive.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "layout.css"), "utf8");
  assert.ok(mobileCss.includes("backdrop-filter: none !important;"));
  assert.ok(mobileCss.includes("@media (max-width: 480px)"));
  assert.ok(mobileCss.includes(".mc-ge-help-label"));
  assert.ok(!/\.mc-mobile-sheet\s*\{[^}]*backdrop-filter:\s*blur/s.test(layoutCss));

  // Compact <=480px search placeholder
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const wl = createFakeEl("div", "map-layer-world");
  globalThis.document = {
    documentElement: createFakeEl("html"),
    body: wl,
    createElement: (t) => createFakeEl(t),
    getElementById: (id) => (id === "map-layer-world" ? wl : wl.querySelector(`#${id}`)),
    querySelector: (sel) => wl.querySelector(sel),
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
  };
  globalThis.window = { innerWidth: 390, innerHeight: 844, addEventListener() {}, removeEventListener() {}, matchMedia: () => ({ matches: false }) };
  try {
    const hud = hudMod.attachGoogleEarthHud(
      { on() {}, off() {}, getZoom: () => 12, getCenter: () => ({ lat: 35, lng: 139 }), getBearing: () => 0, getPitch: () => 0 },
      wl,
      {}
    );
    const input = wl.querySelector("#ge-search-input");
    assert.equal(input.placeholder, "搜索地点、城市或山脉");
    hud.destroy();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }

  // Mobile place label collision declutters overlapping single residence badge near role marker & adjacent badges
  const roleMarker = { getLngLat: () => ({ lng: 139.5467, lat: 35.3192 }) };
  const makeEntry = (name, x, y, isHome = false) => {
    const el = createFakeEl("div");
    const pinEl = createFakeEl("button");
    pinEl.textContent = isHome ? `居所 · ${name}` : name;
    return {
      el,
      pinEl,
      place: { place_id: name, name, indoor_space_id: isHome ? "sp1" : null },
      marker: { getLngLat: () => ({ lng: x, lat: y }) },
    };
  };
  const overlapWithRole = makeEntry("临海木屋公寓", 100, 140, true);
  const clearFar = makeEntry("汐风手冲咖啡馆", 300, 320, false);
  const closeToFar = makeEntry("旧港旧书店", 315, 325, false);
  const fakeProjMap = {
    getZoom: () => 14,
    project: ([lng, lat]) => (lng === 139.5467 ? { x: 100, y: 180 } : { x: lng, y: lat }),
  };
  controlsMod.applyZoomMarkerVisibility(fakeProjMap, [overlapWithRole, clearFar, closeToFar], [], {
    roleMarker,
    isMobile: true,
  });
  assert.equal(overlapWithRole.el.classList.contains("is-collision-hidden"), true, "Residence badge overlapping role pin must declutter");
  assert.equal(clearFar.el.classList.contains("is-collision-hidden"), false);
  assert.equal(closeToFar.el.classList.contains("is-collision-hidden"), true, "Overlapping adjacent place label on mobile must declutter");

  // Hardened MapTier0Canvas caches _readPalette() per theme
  const prevDoc2 = globalThis.document;
  const prevGcs = globalThis.getComputedStyle;
  let gcsCalls = 0;
  globalThis.document = { documentElement: { dataset: { theme: "dawn" } } };
  globalThis.getComputedStyle = () => {
    gcsCalls += 1;
    return { getPropertyValue: () => "" };
  };
  try {
    const t0 = new tier0Mod.MapTier0Canvas({ getContext: () => ({}), addEventListener() {}, removeEventListener() {} }, {});
    const p1 = t0._readPalette();
    const p2 = t0._readPalette();
    assert.strictEqual(p1, p2, "_readPalette must reuse cached palette for same theme");
    assert.equal(gcsCalls, 1);
    globalThis.document.documentElement.dataset.theme = "night";
    const p3 = t0._readPalette();
    assert.notStrictEqual(p1, p3, "_readPalette must refresh when theme changes");
    assert.equal(gcsCalls, 2);
  } finally {
    globalThis.document = prevDoc2;
    globalThis.getComputedStyle = prevGcs;
  }
});

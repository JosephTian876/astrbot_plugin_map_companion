/**
 * Google Earth-grade lossless WebGL2 / MapLibre 3D rendering & responsiveness regression suite.
 *
 * Covers:
 * 1. P0-1: Viewport 5-point elevation relief hysteresis (plain RTT bypass <35m / mountain >=50m) & DEM fallback
 * 2. P0-2: Single-pass opaque 3D buildings (fill-extrusion-opacity === 1.0) across vector3d / satellite / night
 * 3. P0-3: Inline WebGL2 custom starfield layer (1 WebGL2 context, alpha:false DirectComposition, 0 dead flags)
 * 4. P0-4: Zero ghost or live backdrop-filter blur leaks over WebGL map canvas + marker CSS containment
 * 5. P1-1: Zero desktop mobile-HUD DOM mutations, rAF-coalesced zero-reflow 3D orbit & compass dial drag
 * 6. P2-1/P2-2: Zoom-adaptive C1 velocity-continuous dragPan inertia & vector3d/night prefetch routing
 * 7. Hygiene: syntax check & strict <=1,200L module caps
 */

import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_ROOT, "js");
const importJs = (name) => import(new URL(`../pages/陪伴地图/js/${name}`, import.meta.url));

test("P0-1: Smart plain-city terrain RTT bypass (<35m off, >=50m on, hysteresis band, cached DEM sampling)", async () => {
  const perf = await importJs("map-engine-perf.js");

  // Macroscopic zoom hysteresis remains unchanged
  assert.equal(perf.resolveTerrainMeshWanted(4.5, true), false);
  assert.equal(perf.resolveTerrainMeshWanted(6.2, false), true);
  assert.equal(perf.resolveTerrainMeshWanted(9.5, false, { localReliefM: 4 }), true, "Macroscopic z<13.5 keeps 3D terrain");

  // City zoom (z >= 13.5): plain city bypasses RTT, mountainous terrain retains 3D mesh, [35m, 50m) holds state
  assert.equal(perf.resolveTerrainMeshWanted(15.2, true, { localReliefM: 12 }), false, "Flat plain (<35m) must disable RTT");
  assert.equal(perf.resolveTerrainMeshWanted(15.2, false, { localReliefM: 34.9 }), false);
  assert.equal(perf.resolveTerrainMeshWanted(15.2, false, { localReliefM: 42 }), false, "Deadband [35,50) keeps inactive");
  assert.equal(perf.resolveTerrainMeshWanted(15.2, true, { localReliefM: 42 }), true, "Deadband [35,50) keeps active");
  assert.equal(perf.resolveTerrainMeshWanted(14.0, false, { localReliefM: 50 }), true, "Mountain >=50m enables 3D terrain");
  assert.equal(perf.resolveTerrainMeshWanted(14.0, false, { localReliefM: 420 }), true);
  assert.equal(perf.resolveTerrainMeshWanted(15.2, false, { localReliefM: 8, forceTerrainMesh: true }), true, "Explicit force override");

  // Terrarium RGB decoder matches Mapzen spec: (R*256 + G + B/256) - 32768
  assert.equal(perf.decodeTerrariumRgbMeters(128, 0, 0), 0);
  assert.ok(Math.abs(perf.decodeTerrariumRgbMeters(131, 232, 0) - 1000) < 0.01);

  // 5-point viewport sampler clamps extreme tilted horizon bounds to focal city radius
  const pts = perf.buildViewportReliefSamplePoints({
    getCenter: () => ({ lat: 47.3769, lng: 8.5417 }),
    getBounds: () => ({ getNorth: () => 48.5, getSouth: () => 46.5, getEast: () => 10.0, getWest: () => 7.0 }),
  });
  assert.equal(pts.length, 5);
  assert.ok(Math.abs(pts[1][1] - 47.3769) <= 0.0451, "Tilted horizon must clamp sample span <= 0.045 deg");

  // Works both when terrain is ON (queryTerrainElevation) and when terrain is OFF (cached tile.dem fallback)
  const plainMap = {
    getCenter: () => ({ lat: 31.23, lng: 121.47 }),
    getTerrain: () => ({ source: "world-terrain-dem" }),
    queryTerrainElevation: ([lng]) => (lng > 121.47 ? 14 : 6),
  };
  const plainSample = perf.sampleViewportElevationRelief(plainMap);
  assert.ok(plainSample && plainSample.reliefM === 8);

  // Terrain OFF -> reads MapLibre cached world-terrain-dem tile.dem directly (0 network)
  const z10 = 10;
  const n = Math.pow(2, z10);
  const lat = 46.0207, lng = 7.7491;
  const rad = (lat * Math.PI) / 180;
  const tx = Math.floor(((lng + 180) / 360) * n);
  const ty = Math.floor(((1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2) * n);
  const mountainOffMap = {
    getCenter: () => ({ lat, lng }),
    getTerrain: () => null,
    style: {
      tileManagers: {
        "world-terrain-dem": {
          _inViewTiles: {
            getAllIds: () => ["k1"],
            getTileById: () => ({
              tileID: { canonical: { z: z10, x: tx, y: ty } },
              dem: { dim: 256, get: (px, py) => 1600 + px * 5 + py * 3 },
            }),
          },
        },
      },
    },
  };
  const mtnSample = perf.sampleViewportElevationRelief(mountainOffMap);
  assert.ok(mtnSample && mtnSample.reliefM >= 50, `Expected mountain relief >=50m from cached DEM, got ${JSON.stringify(mtnSample)}`);

  // End-to-end applyTerrainStateForEngine: disables terrain on flat city, enables on mountain
  let setTerrainArg = "unset";
  const engine = { mlReady: true, _webglContextLost: false, terrainEnabled: true, terrainDegraded: false, renderTier: "full", _terrainMeshActive: true, _terrainMemo: { key: "world-terrain-dem|1.35" } };
  const fakeFlatMap = {
    ...plainMap,
    getZoom: () => 15.2,
    getSource: (id) => (id === "world-terrain-dem" ? {} : null),
    getLayer: () => null,
    setTerrain: (t) => { setTerrainArg = t; },
  };
  perf.applyTerrainStateForEngine(engine, fakeFlatMap, { isMapStyleAlive: () => true });
  assert.equal(engine._terrainMeshActive, false);
  assert.equal(setTerrainArg, null);
});

test("P0-2: Single-pass opaque 3D buildings (opacity=1.0) in vector3d, satellite, night & ground_xray exception", async () => {
  const perf = await importJs("map-engine-perf.js");
  const cam = await importJs("map-cinematic-camera.js");

  for (const mode of ["satellite", "night"]) {
    const paint = perf.buildSatellite3dBuildingPaint(mode);
    assert.equal(paint["fill-extrusion-opacity"], 1.0, `${mode} 3D buildings must use single-pass opacity 1.0`);
    assert.equal(paint["fill-extrusion-vertical-gradient"], true);
    assert.ok(Array.isArray(paint["fill-extrusion-color"]), `${mode} palette must be height-interpolated`);
  }

  for (const layerMode of ["vector3d", "satellite", "sentinel2", "night"]) {
    const written = new Map();
    const map = {
      getStyle: () => ({ version: 8 }),
      getLayer: (id) => ({ id }),
      getSource: () => ({ setData() {} }),
      setLayoutProperty() {},
      setPaintProperty(id, prop, val) { written.set(`${id}:${prop}`, val); },
      moveLayer() {},
    };
    cam.syncRouteLineModeAnd3dArcs(map, null, { places: [], edges: [], showTrails: false }, {
      routeLineMode: "arc_3d", currentLayerMode: layerMode, skipElevate: true,
    });
    assert.equal(written.get("building-3d:fill-extrusion-opacity"), 1.0, `${layerMode} must keep building-3d opacity 1.0`);
    assert.equal(written.get("mc-sat-ofm-3d-buildings:fill-extrusion-opacity"), 1.0, `${layerMode} must keep sat buildings opacity 1.0`);

    cam.syncRouteLineModeAnd3dArcs(map, null, { places: [], edges: [], showTrails: false }, {
      routeLineMode: "ground_xray", currentLayerMode: layerMode, skipElevate: true,
    });
    assert.ok(written.get("building-3d:fill-extrusion-opacity") < 1.0, "ground_xray keeps translucent xray mode");
  }

  const mgrSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  const toolsSrc = fs.readFileSync(path.join(JS_DIR, "map-earth-tools.js"), "utf8");
  assert.equal(mgrSrc.includes("0.48"), false, "map-engine-manager.js must not set 0.48 translucent buildings");
  assert.equal(toolsSrc.includes('"fill-extrusion-opacity": isSat'), false, "map-earth-tools.js must default extrusion opacity to 1.0");
});

test("P0-3: Inline WebGL2 custom starfield layer (1 context, alpha:false DirectComposition, 0 dead flag)", async () => {
  const starMod = await importJs("celestial-starfield.js");
  const drawCalls = [];
  const blendSeparate = [];
  const depthFuncs = [];
  const gl = {
    VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3, LINK_STATUS: 4,
    ARRAY_BUFFER: 5, STATIC_DRAW: 6, FLOAT: 7, POINTS: 8, BLEND: 9, DEPTH_TEST: 10,
    LEQUAL: 515, ONE: 1, ONE_MINUS_SRC_ALPHA: 771,
    canvas: { width: 2216, height: 1688 },
    createShader: () => ({}), shaderSource() {}, compileShader() {}, getShaderParameter: () => true, deleteShader() {},
    createProgram: () => ({}), attachShader() {}, linkProgram() {}, getProgramParameter: () => true, deleteProgram() {},
    createBuffer: () => ({}), bindBuffer() {}, bufferData() {}, deleteBuffer() {},
    createVertexArray: () => ({}), bindVertexArray() {}, deleteVertexArray() {},
    getAttribLocation: () => 0, getUniformLocation: (_p, n) => n,
    useProgram() {}, uniform3f() {}, uniform2f() {}, uniform1f() {},
    enableVertexAttribArray() {}, vertexAttribPointer() {},
    enable() {}, depthMask() {}, depthRange() {},
    depthFunc(fn) { depthFuncs.push(fn); },
    blendFuncSeparate(...a) { blendSeparate.push(a); },
    drawArrays(mode, first, count) { drawCalls.push({ mode, first, count }); },
  };
  let curZoom = 2.4;
  const fakeMap = {
    getZoom: () => curZoom,
    getCenter: () => ({ lng: 8.54, lat: 47.37 }),
    getBearing: () => 0,
    getPitch: () => 12,
    getPixelRatio: () => 2,
    triggerRepaint() {},
  };

  const layer = starMod.createCelestialStarfieldCustomLayer("mc-cosmos-starfield-gl");
  layer.onAdd(fakeMap, gl);
  assert.equal(layer.isReady(), true);

  // Globe view draws 1,365 stars with depth occlusion & premultiplied blend
  layer.render(gl, { defaultProjectionData: { projectionTransition: 1.0 } });
  assert.equal(drawCalls.length, 1);
  assert.equal(drawCalls[0].count, 1365);
  assert.equal(depthFuncs[0], gl.LEQUAL);
  assert.deepEqual(blendSeparate[0], [gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA]);

  // City zoom (z > 5.8) and flat Mercator (projectionTransition = 0) emit 0 draw calls
  curZoom = 14.8;
  layer.render(gl, { defaultProjectionData: { projectionTransition: 1.0 } });
  curZoom = 2.4;
  layer.render(gl, { defaultProjectionData: { projectionTransition: 0.0 } });
  assert.equal(drawCalls.length, 1, "City zoom & flat Mercator must skip starfield with 0 draw calls");

  layer.onRemove(fakeMap, gl);
  assert.equal(layer.isReady(), false);

  const mgrSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  assert.match(mgrSrc, /canvasContextAttributes:\s*\{[^}]*alpha:\s*false/, "Main MapLibre canvas must enable alpha:false");
  assert.equal(mgrSrc.includes("__mcWebgl2StarfieldReady"), false, "Dead __mcWebgl2StarfieldReady code must be removed");
  assert.equal(mgrSrc.includes("useInlineStarfieldGl:"), true, "Engine must enable single-context inline starfield");
});

test("P0-4 & P1-1 CSS: Ghost tryon-bar display:none, 0 live WebGL canvas backdrop-filter blur & marker containment", () => {
  const studioCss = fs.readFileSync(path.join(PAGE_ROOT, "styles", "cocreate-studio.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const mapViewsCss = fs.readFileSync(path.join(PAGE_ROOT, "styles", "map-views.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const tunerCss = fs.readFileSync(path.join(PAGE_ROOT, "css", "expansion-tuner.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

  // Ghost tryon bar hidden via display:none + visibility:hidden and zero blur
  assert.match(studioCss, /\.mc-tryon-bar\s*\{[^}]*display:\s*none;/s);
  assert.match(studioCss, /\.mc-tryon-bar\s*\{[^}]*visibility:\s*hidden;/s);
  assert.match(studioCss, /\.mc-tryon-bar\.is-visible\s*\{[^}]*display:\s*flex;/s);
  assert.doesNotMatch(studioCss, /backdrop-filter\s*:\s*blur\(/i, "cocreate-studio.css must not blur over WebGL canvas");
  assert.doesNotMatch(tunerCss, /\.mc-fps-hud\s*\{[^}]*backdrop-filter\s*:\s*blur\(/i, "FPS HUD must not blur over WebGL");

  // All floating map HUD pills over WebGL canvas have zero backdrop-filter: blur()
  for (const sel of [
    "\\.mc-photo-stack-sheet",
    "\\.mc-replay-bar",
    "\\.mc-ge-gps-status-pill",
    "\\.mc-nav-eta-pill",
    "\\.mc-hud-travel-eta",
  ]) {
    const m = mapViewsCss.match(new RegExp(`${sel}\\s*\\{[^}]*\\}`, "s"));
    assert.ok(m, `Expected CSS block for ${sel}`);
    assert.doesNotMatch(m[0], /backdrop-filter\s*:\s*blur\(/i, `${sel} must not run live backdrop-filter blur over WebGL`);
  }

  // Marker containment isolates MapLibre per-frame transform updates from page-wide RecalcStyle/Layout
  for (const sel of ["\\.mc-ml-marker,\\s*\\n?\\s*\\.mc-ml-city-marker", "\\.mc-role-pin-stack", "\\.mc-ml-user-marker", "\\.mc-ml-photo-pin"]) {
    const m = mapViewsCss.match(new RegExp(`${sel}\\s*\\{[^}]*\\}`, "s"));
    assert.ok(m, `Expected CSS block for ${sel}`);
    assert.match(m[0], /contain\s*:\s*layout\s+style\s*;/i, `${sel} must declare contain: layout style`);
  }
});

test("P1-1: Desktop mobile-ux-controller performs 0 DOM writes on 100 move events; 3D orbit/dial rAF-batched with 0 pointermove reflows", async () => {
  const mobMod = await importJs("mobile-ux-controller.js");
  const ctrl3dMod = await importJs("map-controls-3d.js");

  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  const prevRaf = globalThis.requestAnimationFrame;
  const prevCancel = globalThis.cancelAnimationFrame;

  try {
    // 1. MobileUxController desktop guard: 100 map moves -> 0 DOM writes!
    let scaleWrites = 0, compassWrites = 0, rafScheduled = 0;
    const fakeLine = { style: new Proxy({}, { set(t, k, v) { scaleWrites += 1; t[k] = v; return true; } }) };
    const fakeLabel = { set textContent(_v) { scaleWrites += 1; } };
    const fakeCompass = { set hidden(_v) { compassWrites += 1; } };
    const fakeNeedle = { style: new Proxy({}, { set(t, k, v) { compassWrites += 1; t[k] = v; return true; } }) };
    const mapListeners = new Map();
    const fakeMlMap = {
      on(ev, fn) { if (!mapListeners.has(ev)) mapListeners.set(ev, []); mapListeners.get(ev).push(fn); },
      getZoom: () => 15.2,
      getCenter: () => ({ lat: 47.37, lng: 8.54 }),
      getBearing: () => 22,
    };

    const winListeners = new Map();
    globalThis.window = {
      innerWidth: 1440,
      innerHeight: 900,
      location: { search: "" },
      addEventListener(ev, fn) { if (!winListeners.has(ev)) winListeners.set(ev, new Set()); winListeners.get(ev).add(fn); },
      removeEventListener(ev, fn) { winListeners.get(ev)?.delete(fn); },
    };
    globalThis.document = {
      getElementById: (id) => ({
        "mc-m-scale-line": fakeLine,
        "mc-m-scale-label": fakeLabel,
        "mc-mobile-compass": fakeCompass,
        "mc-m-compass-needle": fakeNeedle,
      }[id] || null),
    };
    const rafQueue = [];
    globalThis.requestAnimationFrame = (cb) => { rafScheduled += 1; rafQueue.push(cb); return rafQueue.length; };
    globalThis.cancelAnimationFrame = () => {};

    const ctrl = new mobMod.MobileUxController({ mapEngine: { mlMap: fakeMlMap, activeTier: "tier1_maplibre" } });
    ctrl._bindMapEngineListeners();
    for (let i = 0; i < 100; i += 1) {
      for (const fn of mapListeners.get("move") || []) fn();
      for (const fn of mapListeners.get("zoom") || []) fn();
    }
    assert.equal(rafScheduled, 0, "Desktop viewport must schedule 0 mobile scale/compass rAFs");
    assert.equal(scaleWrites, 0, "Desktop viewport must perform 0 writes to hidden mobile scale DOM");
    assert.equal(compassWrites, 0, "Desktop viewport must perform 0 writes to hidden mobile compass DOM");

    // Switch to mobile viewport (390px): writes transform:scaleX() instead of style.width
    globalThis.window.innerWidth = 390;
    ctrl._syncScaleAndCompass();
    assert.ok(String(fakeLine.style.transform || "").startsWith("scaleX("), "Mobile scale bar must use GPU scaleX()");
    assert.equal(fakeLine.style.width, undefined, "Mobile scale bar must NEVER mutate geometric style.width");

    // 2. 3D Orbit drag: 20 pointermove events in 1 frame -> 0 getBoundingClientRect() during move & 1 jumpTo()!
    let rectCalls = 0, jumpToCalls = 0, curBearing = 0, curPitch = 50;
    const canvasListeners = new Map();
    const fakeContainer = {
      classList: { add() {}, remove() {} },
      getBoundingClientRect() { rectCalls += 1; return { left: 0, top: 0, width: 1108, height: 844 }; },
      addEventListener(ev, fn) { if (!canvasListeners.has(ev)) canvasListeners.set(ev, []); canvasListeners.get(ev).push(fn); },
      removeEventListener() {},
      setPointerCapture() {},
      releasePointerCapture() {},
    };
    const orbitMap = {
      boxZoom: { disable() {} },
      getCanvasContainer: () => fakeContainer,
      getZoom: () => 15.0,
      getCenter: () => ({ lat: 47.37, lng: 8.54 }),
      project: () => ({ x: 554, y: 422 }),
      getBearing: () => curBearing,
      getPitch: () => curPitch,
      getMaxPitch: () => 80,
      jumpTo({ bearing, pitch }) { jumpToCalls += 1; if (bearing !== undefined) curBearing = bearing; if (pitch !== undefined) curPitch = pitch; },
      easeTo() {},
      stop() {},
      on() {},
      off() {},
    };

    rafQueue.length = 0;
    const geCtrl = ctrl3dMod.attachGoogleEarthControls(orbitMap, fakeContainer, { useInlineStarfieldGl: true });
    // Flush initial camera UI rAF
    while (rafQueue.length) rafQueue.shift()();

    const downHandlers = canvasListeners.get("pointerdown") || [];
    for (const h of downHandlers) h({ button: 0, shiftKey: true, ctrlKey: false, pointerId: 1, clientX: 400, clientY: 500, preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {} });
    const rectAfterDown = rectCalls;
    assert.equal(rectAfterDown, 1, "pointerdown reads canvas rect exactly once");

    // Fire 20 high-frequency pointermove events before the next animation frame
    for (let i = 1; i <= 20; i += 1) {
      for (const h of winListeners.get("pointermove") || []) {
        h({ clientX: 400 + i * 3, clientY: 500 - i * 1.5, preventDefault() {} });
      }
    }
    assert.equal(rectCalls, rectAfterDown, "pointermove MUST call getBoundingClientRect() 0 times");
    assert.equal(jumpToCalls, 0, "jumpTo must wait for rAF batch flush");

    // Flush single rAF -> exactly 1 coalesced jumpTo()!
    assert.equal(rafQueue.length, 1);
    rafQueue.shift()();
    assert.equal(jumpToCalls, 1, "20 pointermove events in 1 frame must coalesce into 1 jumpTo()");
    assert.notEqual(curBearing, 0);
    assert.notEqual(curPitch, 50);

    geCtrl.destroy();
  } finally {
    if (prevWin === undefined) delete globalThis.window; else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document; else globalThis.document = prevDoc;
    if (prevRaf === undefined) delete globalThis.requestAnimationFrame; else globalThis.requestAnimationFrame = prevRaf;
    if (prevCancel === undefined) delete globalThis.cancelAnimationFrame; else globalThis.cancelAnimationFrame = prevCancel;
  }
});

test("P2-1 & P2-2: Google Earth C1 dragPan inertia monotonicity, vector3d prefetch routing & <=1200L caps", async () => {
  const gestures = await importJs("map-mobile-gestures.js");
  const standalone = await importJs("standalone-fullscreen.js");

  // MapLibre release velocity ratio v_release / v_drag = linearity / 0.6 in [0.78, 0.95] across all zooms
  const zooms = [2, 5.5, 7, 9, 11, 12.5, 16];
  let prevLin = Infinity;
  let prevDecel = -Infinity;
  for (const z of zooms) {
    const cfg = gestures.resolveDragPanInertia(z);
    const ratio = cfg.linearity / 0.6;
    assert.ok(ratio >= 0.78 && ratio <= 0.95, `z=${z} release velocity ratio ${ratio} out of [0.78, 0.95]`);
    assert.ok(cfg.linearity <= prevLin + 1e-6, `linearity must be monotonically non-increasing with zoom at z=${z}`);
    assert.ok(cfg.deceleration >= prevDecel, `deceleration must be monotonically non-decreasing with zoom at z=${z}`);
    prevLin = cfg.linearity;
    prevDecel = cfg.deceleration;
  }
  assert.ok(gestures.resolveDragPanInertia(2).deceleration < gestures.resolveDragPanInertia(15).deceleration);

  // Prefetch routing enables vector3d & city-zoom night OpenFreeMap .pbf warming while skipping offline
  assert.equal(standalone.mapLayerModeToPrefetchProvider("vector3d", 14), "openfreemap_vector");
  assert.equal(standalone.mapLayerModeToPrefetchProvider("night", 5), "nasa_black_marble");
  assert.equal(standalone.mapLayerModeToPrefetchProvider("night", 14), "openfreemap_vector");
  assert.equal(standalone.mapLayerModeToPrefetchProvider("offline", 14), null);

  // Strict syntax & <= 1,200L module health checks
  const checkedFiles = [
    "map-engine-perf.js",
    "celestial-starfield.js",
    "map-cinematic-camera.js",
    "map-controls-3d.js",
    "map-engine-manager.js",
    "map-google-earth-hud.js",
    "mobile-ux-controller.js",
    "map-mobile-gestures.js",
    "standalone-fullscreen.js",
    "map-earth-tools.js",
    "ui-panels.js",
  ];
  for (const f of checkedFiles) {
    const fp = path.join(JS_DIR, f);
    execFileSync(process.execPath, ["--check", fp], { stdio: "pipe" });
    const lines = fs.readFileSync(fp, "utf8").split(/\r?\n/).length;
    const cap = f === "ui-panels.js" ? 1149 : 1200;
    assert.ok(lines <= cap, `${f} exceeds ${cap}L cap (got ${lines}L)`);
  }
});

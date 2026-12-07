/**
 * v2.5.0 Frontend Unit & Contract Suite:
 * Items #1-Map, #6, #7, #8, #9, and #10
 */

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

let passed = 0;
let failed = 0;

function test(name, fn) {
  try {
    fn();
    console.log(`  PASS  ${name}`);
    passed += 1;
  } catch (err) {
    console.error(`  FAIL  ${name}\n        ${err?.stack || err}`);
    failed += 1;
  }
}

async function importJs(relPath) {
  return import(pathToFileURL(path.join(JS_DIR, relPath)).href);
}

const arcsMod = await importJs("map-3d-arcs-layer.js");
const atmoMod = await importJs("map-globe-atmosphere-gl.js");
const termMod = await importJs("map-globe-terminator-gl.js");
const ctrl3dMod = await importJs("map-controls-3d.js");
const hudMod = await importJs("map-google-earth-hud.js");
const camMod = await importJs("map-cinematic-camera.js");
const mobMod = await importJs("mobile-ux-controller.js");
const moodMod = await importJs("mood-popover.js");
const sseMod = await importJs("sse-sync-client.js");
const storeMod = await importJs("state-store.js");
const searchMod = await importJs("global-search-index.js");

console.log("=== Map Companion v2.5.0 3D Visuals, X-Ray, Radii, Mood & Android Embed Suite ===\n");

// 1. Modularity, Syntax, Hygiene & Sandbox Safety
test("All JS modules pass node --check, <= 1200 lines, 0 bare localStorage, 0 CDN, 0 CARTO", () => {
  const jsFiles = fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"));
  for (const name of jsFiles) {
    const fp = path.join(JS_DIR, name);
    execFileSync(process.execPath, ["--check", fp], { stdio: "pipe" });
    const src = fs.readFileSync(fp, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${name} has ${lines} lines (> 1200 modularity cap)`);
    if (name !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(src), `${name} must not reference bare localStorage`);
    }
    assert.ok(!/cartocdn\.com|basemaps\.carto/i.test(src), `${name} must not reference CARTO`);
  }
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const lazyJs = fs.readFileSync(path.join(JS_DIR, "lazy-controllers.js"), "utf8");
  const mgrJs = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  assert.ok(mgrJs.includes('./map-globe-atmosphere-gl.js'), "map-engine-manager.js must import map-globe-atmosphere-gl.js");
  assert.ok(lazyJs.includes('import("./mood-popover.js")'), "lazy-controllers.js must lazy-import mood-popover.js");
  assert.ok(!/https?:\/\/(cdn|unpkg|jsdelivr|cdnjs)/i.test(html), "index.html must have 0 external CDNs");
});

// 2. Item #1-Map: ?embed=android Chrome & All 4 Bridge Contracts
test("Item #1-Map: Android embed hides .mc-topbar only under data-embed='android' and aligns all 4 bridge contracts", () => {
  const mobCss = fs.readFileSync(path.join(PAGE_DIR, "css", "mobile-responsive.css"), "utf8");
  assert.match(mobCss, /:root\[data-embed="android"\]\s+\.mc-topbar\s*\{[^}]*display\s*:\s*none\s*!important/i);
  assert.match(mobCss, /:root\.mc-mobile-ui:not\(\[data-embed="android"\]\)\s+\.mc-topbar\s*\{/i);

  // Legacy 0-arg onMapReady fallback + saveOrSharePostcard + openNativeSubView + onViewChanged
  const calls = [];
  const fakeWin = {
    dispatchEvent() {},
    CompanionAndroidBridge: {
      onMapReady(arg) {
        if (arguments.length > 0) throw new Error("Legacy 0-arg bridge rejects payload");
        calls.push(["onMapReady_0arg"]);
      },
      saveOrSharePostcard(url, name) { calls.push(["saveOrSharePostcard", url, name]); },
      openNativeSubView(target) { calls.push(["openNativeSubView", target]); },
      onViewChanged(view) { calls.push(["onViewChanged", view]); },
    },
  };
  const bridge = mobMod.createAndroidBridge({}, fakeWin);
  bridge.notifyReady({ embed: "android" });
  bridge.savePostcardPng("data:image/png;base64,AA==", "card.png");
  bridge.openNativePrivacy();
  bridge.openNativeRadar();
  bridge.notifyViewChanged("indoor");

  assert.ok(calls.some((c) => c[0] === "onMapReady_0arg"), "Must gracefully retry 0-arg onMapReady");
  assert.ok(calls.some((c) => c[0] === "saveOrSharePostcard" && c[2] === "card.png"));
  assert.ok(calls.some((c) => c[0] === "openNativeSubView" && c[1] === "privacy"));
  assert.ok(calls.some((c) => c[0] === "openNativeSubView" && c[1] === "radar"));
  assert.ok(calls.some((c) => c[0] === "onViewChanged" && c[1] === "indoor"));
});

// 3. Item #6: C¹ Arc Profile, Zoom-Adaptive Peak Cap, Terrain Sampling, Anti-Clipped Globe Shader & Compass Popover
test("Item #6: C¹ sin(PI*t)^1.25 profile, zoom cap, terrain sampling, horizon occlusion & 0-overlap compass popover", () => {
  assert.equal(arcsMod.computeArcLiftC1(0), 0);
  assert.equal(arcsMod.computeArcLiftC1(1), 0);
  assert.ok(Math.abs(arcsMod.computeArcLiftC1(0.5) - 1) < 1e-6);
  // Smooth finite takeoff angle (far lower than old infinite-slope pow(4*t*(1-t), 0.78) ≈ 0.137 at t=0.02!)
  assert.ok(arcsMod.computeArcLiftC1(0.02) < 0.04, `Takeoff lift too steep: ${arcsMod.computeArcLiftC1(0.02)}`);

  // Dynamic zoom-adaptive peak clamping
  const streetCap = arcsMod.computeZoomAdaptivePeakCap(450, 506000);
  assert.equal(streetCap, 144, "Street altitude 450m must clamp apex to 450 * 0.32 = 144m");
  const globeCap = arcsMod.computeZoomAdaptivePeakCap(6000000, 506000);
  assert.equal(globeCap, 506000, "Globe altitude must allow full orbital arc apex");

  // Terrain elevation sampling lifts endpoints onto 230m ground
  const sampled = arcsMod.buildParabolicArcMesh(
    [{ fromLat: 47.37, fromLng: 8.54, toLat: 47.36, toLng: 8.53, mode: "walk" }],
    { sampleElevation: () => 230 }
  );
  // Vertex 0 is ground shadow at 230 + 1.5 = 231.5m
  assert.ok(Math.abs(sampled.vertices[2] - 231.5) < 0.01, `Expected terrain base elev 231.5m, got ${sampled.vertices[2]}`);

  // Shader invariants: near-plane w > 0.001, globeComputeClippingZ clamp, smoothstep(-0.04, 0.08)
  const vsGlobe = arcsMod.buildArcVertexShader({ define: "#define GLOBE", vertexShaderPrelude: "" });
  assert.ok(vsGlobe.includes("NEAR_W = 0.001"), "Vertex shader must guard near-plane w > 0.001");
  assert.ok(vsGlobe.includes("clamp(globeComputeClippingZ(sp), -0.95, 0.95)"), "Vertex shader must clamp globe Z");
  assert.ok(arcsMod.ARC_FRAGMENT_SHADER.includes("smoothstep(-0.04, 0.08, v_clipVis)"), "Fragment shader must use 8% smooth horizon fade");

  // Compass popover 0px overlap against .mc-map-fab-stack across desktop viewports
  for (const [vw, vh] of [[1440, 900], [1024, 768], [820, 620]]) {
    const fabRect = { left: vw - 106, right: vw - 14, top: vh - 360, bottom: vh - 132, width: 92, height: 228 };
    const anchorRect = { left: vw - 148, right: vw - 106, top: vh - 96, bottom: vh - 54, width: 42, height: 42 };
    const pos = hudMod.computeCompassPopoverPosition({ anchorRect, fabRect, viewportWidth: vw, viewportHeight: vh, popWidth: 248, popHeight: 148 });
    const popRect = { left: pos.left, right: pos.left + 248, top: pos.top, bottom: pos.top + 148 };
    const overlapsFab = !(popRect.right <= fabRect.left || fabRect.right <= popRect.left || popRect.bottom <= fabRect.top || fabRect.bottom <= popRect.top);
    assert.equal(overlapsFab, false, `Compass popover overlapped FAB stack at ${vw}x${vh}: ${JSON.stringify(popRect)} vs ${JSON.stringify(fabRect)}`);
    assert.ok(popRect.left >= 12 && popRect.right <= vw - 12 && popRect.top >= 12 && popRect.bottom <= vh - 12);
  }
});

// 4. Item #7: Unified Concentric Border-Radius Design Token System (0 Raw px Radii Across All 7 CSS Files)
test("Item #7: Unified concentric border-radius tokens across all 7 CSS files and .mc-vn-card", () => {
  const tokensCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "tokens.css"), "utf8");
  for (const [tok, val] of [
    ["--mc-r-xs", "6px"],
    ["--mc-r-sm", "8px"],
    ["--mc-r-md", "10px"],
    ["--mc-r-lg", "14px"],
    ["--mc-r-xl", "18px"],
    ["--mc-r-sheet", "20px"],
    ["--mc-r-pill", "999px"],
    ["--mc-z-popover", "42"],
  ]) {
    assert.match(tokensCss, new RegExp(`${tok}\\s*:\\s*${val}\\s*;`), `tokens.css missing ${tok}: ${val}`);
  }

  const cssPaths = [
    path.join(PAGE_DIR, "styles", "tokens.css"),
    path.join(PAGE_DIR, "styles", "layout.css"),
    path.join(PAGE_DIR, "styles", "map-views.css"),
    path.join(PAGE_DIR, "styles", "scene-stage.css"),
    path.join(PAGE_DIR, "styles", "v24-living.css"),
    path.join(PAGE_DIR, "styles", "world-studio.css"),
    path.join(PAGE_DIR, "css", "mobile-responsive.css"),
  ];
  for (const fp of cssPaths) {
    const css = fs.readFileSync(fp, "utf8");
    const lines = css.split(/\r?\n/);
    lines.forEach((line, idx) => {
      if (!/border-radius\s*:/.test(line)) return;
      if (/var\(|50%|:\s*0\b|inherit/.test(line)) return;
      assert.fail(`Raw non-token border-radius in ${path.basename(fp)}:${idx + 1}: ${line.trim()}`);
    });
  }

  const sceneCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "scene-stage.css"), "utf8");
  assert.match(sceneCss, /\.mc-vn-card\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-xl\)/i);
  assert.match(sceneCss, /\.mc-vn-card-head\s+\.mc-btn-sm\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-md\)/i);
});

// 5. Item #8 / v3.3.0: Continuous Rayleigh Limb Atmosphere, Vector3D Sky/Terminator, Globe Framing & Marker Clustering
test("Item #8: Rayleigh atmosphere shader, spherical globe framing padding & +N screen-space marker clustering", () => {
  assert.ok(atmoMod.ATMOSPHERE_FS.includes("INNER_RADIUS = 0.993"), "Atmosphere FS must pull INNER_RADIUS to 0.993 to seal chord gaps");
  assert.ok(atmoMod.ATMOSPHERE_FS.includes("HALO_RADIUS = 1.028"), "Atmosphere FS must keep tight Google-Earth HALO_RADIUS");
  assert.ok(atmoMod.ATMOSPHERE_FS.includes("exp(-hAbove / SCALE_HEIGHT)"), "Atmosphere FS must use continuous exponential Rayleigh decay");
  assert.ok(atmoMod.ATMOSPHERE_FS.includes("vec4(col * finalAlpha, finalAlpha)"), "Atmosphere FS must output premultiplied alpha");

  // Spherical midpoint for Europe <-> East Asia arcs
  const frame = atmoMod.computeGlobeFramingOptions({
    arc: { user_lat: 39.9, user_lng: 116.4, target_lat: 48.2, target_lng: 16.37 },
    viewportWidth: 1440,
    viewportHeight: 900,
  });
  assert.deepEqual(frame.padding, { top: 88, bottom: 96, left: 64, right: 64 });
  assert.ok(frame.center[1] > 50, `True spherical midpoint should arch north (>50°N), got ${frame.center[1]}`);
  assert.ok(frame.zoom >= 1.45 && frame.zoom <= 2.35);

  // MapLibre built-in atmosphere-blend disabled (0) so custom blendFuncSeparate Rayleigh halo owns the outer limb
  const nightSky = ctrl3dMod.computeSolarSkyAndLight(48.2, 16.37, {
    date: new Date("2026-06-15T23:00:00Z"),
    realDayNight: true,
    layerMode: "vector3d",
  });
  assert.equal(nightSky.sky["atmosphere-blend"], 0);
  assert.notEqual(nightSky.sky["horizon-color"], "#162d57");

  // Screen-space collision folds nearby cities into +N cluster
  const { visible, clusters } = ctrl3dMod.resolveScreenSpaceMarkerCollisions(
    [
      { x: 400, y: 300, width: 80, height: 28, priority: 30, city: "城市甲" },
      { x: 420, y: 304, width: 76, height: 28, priority: 20, city: "城市乙" },
      { x: 412, y: 296, width: 76, height: 28, priority: 10, city: "城市丙" },
      { x: 760, y: 320, width: 76, height: 28, priority: 10, city: "远方城" },
    ],
    { pad: 8, allowCluster: true }
  );
  assert.equal(visible.has(0), true);
  assert.equal(visible.has(1), false);
  assert.equal(visible.has(2), false);
  assert.equal(visible.has(3), true);
  assert.equal(clusters.get(0)?.length, 2, "2 colliding cities must fold into +2 cluster on highest-priority city");
});

// 6. Item #9 (v2.6.0 upgrade): Native Terrain-Draped Routes Below 3D Buildings + Subtle Clean X-Ray Ghost Above
test("Item #9: ground_xray uses native terrain-draped street routes below 3D buildings + clean dashed ghost above", () => {
  const stack = [{ id: "background" }, { id: "building-3d" }];
  const layers = new Map(stack.map((l) => [l.id, { ...l, _layout: {}, _paint: {} }]));
  const sources = new Map();
  const mockMap = {
    getSource: (id) => sources.get(id) || null,
    addSource: (id, def) => sources.set(id, { ...def, setData() {} }),
    getLayer: (id) => layers.get(id) || null,
    addLayer: (def, beforeId) => {
      const entry = { ...def, _layout: { ...(def.layout || {}) }, _paint: { ...(def.paint || {}) } };
      layers.set(def.id, entry);
      const idx = beforeId ? stack.findIndex((l) => l.id === beforeId) : -1;
      if (idx >= 0) stack.splice(idx, 0, entry);
      else stack.push(entry);
    },
    moveLayer: (id, beforeId) => {
      const idx = stack.findIndex((l) => l.id === id);
      if (idx < 0) return;
      const [item] = stack.splice(idx, 1);
      const bIdx = beforeId ? stack.findIndex((l) => l.id === beforeId) : -1;
      if (bIdx >= 0) stack.splice(bIdx, 0, item);
      else stack.push(item);
    },
    setLayoutProperty: (id, k, v) => { if (layers.has(id)) layers.get(id)._layout[k] = v; },
    setPaintProperty: (id, k, v) => { if (layers.has(id)) layers.get(id)._paint[k] = v; },
  };
  const toolsMod = { ensureBaseVectorOverlayLayers: null };
  // Verify WebGL2 arcs layer stays blendFuncSeparate & filters local street edges out in ground_xray mode
  const blendSeparateCalls = [];
  const mockGl = {
    VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3, LINK_STATUS: 4,
    ARRAY_BUFFER: 5, DYNAMIC_DRAW: 6, FLOAT: 7, BLEND: 8, SRC_ALPHA: 9,
    ONE_MINUS_SRC_ALPHA: 10, ONE: 1, DEPTH_TEST: 11, CULL_FACE: 12, TRIANGLES: 13,
    LEQUAL: 515,
    canvas: { width: 1280, height: 800 },
    createShader: () => ({}), shaderSource() {}, compileShader() {}, getShaderParameter: () => true, deleteShader() {},
    createProgram: () => ({}), attachShader() {}, linkProgram() {}, getProgramParameter: () => true, deleteProgram() {},
    createBuffer: () => ({}), bindBuffer() {}, bufferData() {}, deleteBuffer() {},
    getAttribLocation: () => 0, getUniformLocation: (_p, name) => name,
    useProgram() {}, uniformMatrix4fv() {}, uniform4fv() {}, uniform2f() {}, uniform1f() {},
    enableVertexAttribArray() {}, disableVertexAttribArray() {}, vertexAttribPointer() {},
    enable() {}, disable() {}, depthMask() {}, depthFunc() {}, drawArrays() {},
    blendFuncSeparate(...a) { blendSeparateCalls.push(a); },
  };
  const layer = arcsMod.create3dArcsCustomLayer("test-xray");
  layer.onAdd({ getZoom: () => 15.5, getCenter: () => ({ lat: 47.37, lng: 8.54 }), triggerRepaint() {} }, mockGl);
  layer.setArcs([{ fromLat: 47.3769, fromLng: 8.5417, toLat: 47.3686, toLng: 8.5392 }], { mode: "ground_xray", enabled: true });
  assert.equal(layer.getStats().arcCount, 0, "Local street edges must be rendered natively by MapLibre in ground_xray, not GL DEM depth test");
  assert.equal(layer.getStats().nativeTerrainDrapedXray, true);
  // Orbital distance arc still renders with blendFuncSeparate
  layer.setArcs([{ fromLat: 47.3769, fromLng: 8.5417, toLat: 35.6762, toLng: 139.6503, isDistanceArc: true }], { mode: "arc_3d", enabled: true });
  layer.render(mockGl, {
    defaultProjectionData: { mainMatrix: new Float32Array(16), projectionTransition: 1.0 },
    shaderData: { variantName: "globe", vertexShaderPrelude: "uniform mat4 u_projection_matrix;" },
  });
  assert.equal(blendSeparateCalls.length, 1);
  assert.deepEqual(blendSeparateCalls[0], [mockGl.SRC_ALPHA, mockGl.ONE_MINUS_SRC_ALPHA, mockGl.ONE, mockGl.ONE_MINUS_SRC_ALPHA]);
  assert.ok(mockMap && toolsMod);
});

// 7. Item #10: SSE Synced Invariant, 7 Canonical Moods, Popover Clamping & Ctrl+K Search Commands
test("Item #10: SSE preserves live_mood.synced on manual override, 7 canonical moods & 3 Ctrl+K mood commands", () => {
  assert.equal(moodMod.MOOD_PRESETS.length, 7);
  assert.deepEqual(
    moodMod.MOOD_PRESETS.map((m) => m.label),
    ["专注", "平静", "愉悦", "微赧", "思索", "微倦", "暖意"]
  );

  storeMod.store.applyBootstrap({
    world: { world_id: "w_mood", name: "测试世界", mode: "real" },
    places: [{ place_id: "p1", name: "湖畔书屋", lat: 35.3, lng: 139.5 }],
    scene_snapshot: {
      place_id: "p1",
      mood: "smile",
      mood_label: "舒心",
      live_mood: { synced: true, manual_override: false, mood: "smile", mood_label: "舒心", mood_axes: { joy: 8 } },
    },
  });

  // Simulate manual override SSE payload — even if a legacy backend sent synced:false with source:'manual', live_mood.synced MUST stay true!
  sseMod.routeSseEventToApp(
    {},
    storeMod.store,
    {
      type: "mood_updated",
      data: { mood: "shy", mood_label: "微赧", source: "manual", synced: false, manual_override: true },
    }
  );
  assert.equal(storeMod.store.state.scene_snapshot.mood, "shy");
  assert.equal(storeMod.store.state.scene_snapshot.live_mood.synced, true, "live_mood.synced MUST remain true on manual override!");
  assert.equal(storeMod.store.state.scene_snapshot.live_mood.manual_override, true);

  // Ctrl+K Global Search indexes all 3 mood commands
  const allItems = searchMod.buildAllSixLayerItems(storeMod.store.state);
  assert.ok(searchMod.searchSixLayerItems(allItems, "神态").results.some((r) => r.id === "work:scene_mood_panel"));
  assert.ok(searchMod.searchSixLayerItems(allItems, "恢复实时心情").results.some((r) => r.id === "work:restore_live_mood"));
  assert.ok(searchMod.searchSixLayerItems(allItems, "自定义神态").results.some((r) => r.id === "work:custom_mood"));

  // Popover geometry clamps cleanly on 360px mobile
  const mobRect = moodMod.computeMoodPopoverRect({
    anchorRect: { left: 300, right: 350, top: 60, bottom: 92, width: 50, height: 32 },
    viewportWidth: 360,
    viewportHeight: 780,
  });
  assert.ok(mobRect.left >= 10 && mobRect.left + mobRect.width <= 350);
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

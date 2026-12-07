/**
 * v2.6.0 WebGL2 / 3D Cartography / Cinema Flight / Fog / Mobile Gestures / Zero-FOUC Suite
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

const termMod = await importJs("map-globe-terminator-gl.js");
const atmoMod = await importJs("map-globe-atmosphere-gl.js");
const arcsMod = await importJs("map-3d-arcs-layer.js");
const fogMod = await importJs("map-fog-of-war-gl.js");
const gesturesMod = await importJs("map-mobile-gestures.js");
const ctrl3dMod = await importJs("map-controls-3d.js");
const camMod = await importJs("map-cinematic-camera.js");
const toolsMod = await importJs("map-earth-tools.js");
const artMod = await importJs("layer-popover-art.js");
const offlineMod = await import(pathToFileURL(path.join(PAGE_DIR, "offline-packs-ui.js")).href);

function createMockWebGl2() {
  const blendSeparateCalls = [];
  const blendFuncCalls = [];
  let drawElementsCalls = 0;
  let drawArraysCalls = 0;
  return {
    blendSeparateCalls,
    blendFuncCalls,
    get drawElementsCalls() { return drawElementsCalls; },
    get drawArraysCalls() { return drawArraysCalls; },
    gl: {
      VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3, LINK_STATUS: 4,
      ARRAY_BUFFER: 5, ELEMENT_ARRAY_BUFFER: 6, STATIC_DRAW: 7, DYNAMIC_DRAW: 8,
      FLOAT: 9, UNSIGNED_SHORT: 10, BLEND: 11, SRC_ALPHA: 12, ONE_MINUS_SRC_ALPHA: 13,
      ONE: 14, DEPTH_TEST: 15, CULL_FACE: 16, TRIANGLES: 17, LEQUAL: 515,
      canvas: { width: 1280, height: 800 },
      createShader: () => ({}), shaderSource() {}, compileShader() {},
      getShaderParameter: () => true, deleteShader() {},
      createProgram: () => ({}), attachShader() {}, linkProgram() {},
      getProgramParameter: () => true, deleteProgram() {},
      createBuffer: () => ({}), bindBuffer() {}, bufferData() {}, deleteBuffer() {},
      getAttribLocation: () => 0, getUniformLocation: (_p, name) => name,
      useProgram() {}, uniformMatrix4fv() {}, uniform4fv() {}, uniform4f() {},
      uniform3f() {}, uniform3fv() {}, uniform2f() {}, uniform1f() {}, uniform1fv() {}, uniform1i() {},
      bindVertexArray() {}, enableVertexAttribArray() {}, disableVertexAttribArray() {},
      vertexAttribPointer() {}, enable() {}, disable() {}, depthMask() {}, depthFunc() {},
      blendFunc(...a) { blendFuncCalls.push(a); },
      blendFuncSeparate(...a) { blendSeparateCalls.push(a); },
      drawElements() { drawElementsCalls += 1; },
      drawArrays() { drawArraysCalls += 1; },
    },
  };
}

console.log("=== Map Companion v2.6.0 WebGL2 Globe, Terminator, Arcs, Fog, Flights, Touch & Zero-FOUC Suite ===\n");

// 1. Repo Modularity, Syntax & Hygiene Invariants
test("All JS modules pass node --check, <= 1,200 lines, 0 bare localStorage, 0 CDN, 0 CARTO, 0 raw px border-radius", () => {
  const jsFiles = fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"));
  const forbiddenLore = ["\u7ef4\u4e5f\u7eb3", "Vi" + "enna", "\u51ac\u9a6c", "\u548c\u7eb1", "\u897f\u5b89", "Xi'" + "an"];
  for (const name of jsFiles) {
    const fp = path.join(JS_DIR, name);
    execFileSync(process.execPath, ["--check", fp], { stdio: "pipe" });
    const src = fs.readFileSync(fp, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${name} exceeds 1,200-line cap (${lines})`);
    if (name !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(src), `${name} must not touch bare localStorage`);
    }
    assert.ok(!/https?:\/\/(cdn\.|unpkg\.com|jsdelivr|cdnjs)/i.test(src), `${name} has CDN link`);
    assert.ok(!/cartocdn\.com|basemaps\.carto/i.test(src), `${name} has CARTO ref`);
    for (const term of forbiddenLore) {
      assert.ok(!src.includes(term), `${name} contains forbidden personal lore`);
    }
  }
  const cssFiles = [
    path.join(PAGE_DIR, "styles", "tokens.css"),
    path.join(PAGE_DIR, "styles", "layout.css"),
    path.join(PAGE_DIR, "styles", "map-views.css"),
    path.join(PAGE_DIR, "styles", "scene-stage.css"),
    path.join(PAGE_DIR, "styles", "v24-living.css"),
    path.join(PAGE_DIR, "styles", "world-studio.css"),
    path.join(PAGE_DIR, "css", "mobile-responsive.css"),
  ];
  for (const fp of cssFiles) {
    const lines = fs.readFileSync(fp, "utf8").split(/\r?\n/);
    lines.forEach((line, i) => {
      if (!/border-radius\s*:/.test(line)) return;
      if (/var\(|50%|:\s*0\b|inherit/.test(line)) return;
      assert.fail(`Raw px border-radius in ${path.basename(fp)}:${i + 1}: ${line.trim()}`);
    });
  }
});

// 2. Solid Opaque 3D Globe (blendFuncSeparate on all 4 GL layers, premultiplied limb + terminator, 0 citySpark, atmosphere-blend: 0)
test("Solid opaque globe: blendFuncSeparate on all 4 GL layers, 0 citySpark, atmosphere-blend=0 & continuous Rayleigh limb", () => {
  for (const fname of ["map-globe-terminator-gl.js", "map-globe-atmosphere-gl.js"]) {
    const src = fs.readFileSync(path.join(JS_DIR, fname), "utf8");
    assert.ok(
      src.includes("gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA)"),
      `${fname} must use premultiplied gl.blendFuncSeparate(ONE, ONE_MINUS_SRC_ALPHA, ONE, ONE_MINUS_SRC_ALPHA)`
    );
    assert.ok(!/\bgl\.blendFunc\s*\(/.test(src), `${fname} must NOT use alpha-corrupting gl.blendFunc()`);
  }
  for (const fname of ["map-3d-arcs-layer.js", "map-fog-of-war-gl.js"]) {
    const src = fs.readFileSync(path.join(JS_DIR, fname), "utf8");
    assert.ok(
      src.includes("gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA)"),
      `${fname} must call gl.blendFuncSeparate(SRC_ALPHA, ONE_MINUS_SRC_ALPHA, ONE, ONE_MINUS_SRC_ALPHA)`
    );
    assert.ok(!/\bgl\.blendFunc\s*\(/.test(src), `${fname} must NOT use alpha-corrupting gl.blendFunc()`);
  }

  // Zero fake procedural citySpark dots inside terminator shader + grazing horizon feather
  const termSrc = fs.readFileSync(path.join(JS_DIR, "map-globe-terminator-gl.js"), "utf8");
  assert.ok(!termSrc.includes("citySpark") && !termSrc.includes("cityClusterHash"), "Fake procedural citySpark must be removed");
  assert.ok(termSrc.includes("smoothstep(-0.002, 0.006, v_clipVis)"), "limbSoft must be tightened to 0.006");
  assert.ok(termSrc.includes("smoothstep(0.02, 0.16, ndotv)"), "Terminator must feather to 0 at grazing horizon");

  // Continuous Rayleigh limb overlapping chord facets (INNER_RADIUS = 0.993) and tight outer halo (1.028)
  assert.ok(atmoMod.ATMOSPHERE_FS.includes("INNER_RADIUS = 0.993"));
  assert.ok(atmoMod.ATMOSPHERE_FS.includes("HALO_RADIUS = 1.028"));
  assert.ok(atmoMod.ATMOSPHERE_FS.includes("vec4(col * finalAlpha, finalAlpha)"));

  // Runtime WebGL2 verification on terminator & atmosphere layers (premultiplied blend)
  const fakeMap = { getZoom: () => 2.2, triggerRepaint() {} };
  const mTerm = createMockWebGl2();
  const tLayer = termMod.createSphericalTerminatorLayer("t");
  tLayer.onAdd(fakeMap, mTerm.gl);
  tLayer.updateSolar({ subsolarLat: -22, subsolarLng: -94, visible: true });
  tLayer.render(mTerm.gl, { defaultProjectionData: { mainMatrix: new Float32Array(16), clippingPlane: new Float32Array(4), projectionTransition: 1.0 } });
  assert.equal(mTerm.blendFuncCalls.length, 0);
  assert.equal(mTerm.blendSeparateCalls.length, 1);
  assert.deepEqual(mTerm.blendSeparateCalls[0], [mTerm.gl.ONE, mTerm.gl.ONE_MINUS_SRC_ALPHA, mTerm.gl.ONE, mTerm.gl.ONE_MINUS_SRC_ALPHA]);

  const mAtmo = createMockWebGl2();
  const aLayer = atmoMod.createGlobeAtmosphereLayer("a");
  aLayer.onAdd(fakeMap, mAtmo.gl);
  aLayer.updateAtmosphere({ subsolarLat: -22, subsolarLng: -94, visible: true });
  aLayer.render(mAtmo.gl, { defaultProjectionData: { mainMatrix: new Float32Array(16), clippingPlane: new Float32Array(4), projectionTransition: 1.0 } });
  assert.equal(mAtmo.blendFuncCalls.length, 0);
  assert.equal(mAtmo.blendSeparateCalls.length, 1);
  assert.deepEqual(mAtmo.blendSeparateCalls[0], [mAtmo.gl.ONE, mAtmo.gl.ONE_MINUS_SRC_ALPHA, mAtmo.gl.ONE, mAtmo.gl.ONE_MINUS_SRC_ALPHA]);

  // Zero MapLibre built-in atmosphere-blend everywhere
  const tpl = (s) => `/api/tiles/${s}/{z}/{x}/{y}`;
  assert.equal(ctrl3dMod.buildClientNightStyle(tpl).sky["atmosphere-blend"], 0);
  assert.equal(ctrl3dMod.buildClientSentinel2Style(tpl).sky["atmosphere-blend"], 0);
  assert.equal(ctrl3dMod.buildClientClassicStyle(tpl).sky["atmosphere-blend"], 0);
  assert.equal(offlineMod.buildClientOfflineFallbackStyle("muji_paper").sky["atmosphere-blend"], 0);
  const norm = ctrl3dMod.normalizeStyleTileUrls({ version: 8, sky: { "atmosphere-blend": 0.56 }, sources: {} }, false);
  assert.equal(norm.sky["atmosphere-blend"], 0);
});

// 3. Astronomically Locked True UTC Day/Night Terminator (Invariant to Globe Rotation)
test("UTC Terminator & Solar Badge remain 100% invariant when rotating globe across hemispheres", () => {
  const fixedUtc = new Date("2026-12-02T18:05:00Z");
  const centers = [
    { lat: -15, lng: -55 }, // Brazil (day)
    { lat: 18, lng: -15 },  // West Africa (dusk)
    { lat: 72, lng: -40 },  // Greenland (polar night)
    { lat: 35, lng: 139 },  // Tokyo (deep night)
  ];

  // At globe zoom (z=2.1), sky & light MUST stay fixed neutral space constants regardless of view center
  const firstGlobe = ctrl3dMod.computeSolarSkyAndLight(centers[0].lat, centers[0].lng, { date: fixedUtc, realDayNight: true, zoom: 2.1 });
  assert.equal(firstGlobe.sky["atmosphere-blend"], 0);
  assert.equal(firstGlobe.light.anchor, "viewport");
  for (const c of centers) {
    const res = ctrl3dMod.computeSolarSkyAndLight(c.lat, c.lng, { date: fixedUtc, realDayNight: true, zoom: 2.1 });
    assert.deepEqual(res.sky, firstGlobe.sky, "Globe sky must be invariant to camera pan/rotation");
    assert.deepEqual(res.light, firstGlobe.light, "Globe light must be invariant to camera pan/rotation");
    assert.deepEqual(res.subsolar, firstGlobe.subsolar, "UTC subsolar point must be identical everywhere");
  }

  // applySolarLightingToMap: rotating map.getCenter() at globe zoom must NEVER flip badge phase or resend setLight!
  let curCenter = { lat: 47.37, lng: 8.54 };
  let curZoom = 2.2;
  let skySetCount = 0;
  let lightSetCount = 0;
  const badgePhases = [];
  const subsolars = [];
  const fakeMap = {
    getZoom: () => curZoom,
    getCenter: () => curCenter,
    getLayer: () => null,
    getSource: () => ({ setData() {} }),
    setSky: () => { skySetCount += 1; },
    setLight: () => { lightSetCount += 1; },
  };
  const ctx = {
    mlReady: true,
    realDayNight: true,
    currentLayerMode: "satellite",
    currentTheme: "muji_paper",
    _lastSolarSig: "",
    state: { scene_snapshot: { latitude: 47.3769, longitude: 8.5417 } },
    terminatorGlLayer: { isReady: () => true, updateSolar: (p) => subsolars.push([p.subsolarLat, p.subsolarLng]) },
    atmosphereGlLayer: { updateAtmosphere() {} },
    geHud: { updateSolarBadge: (b) => badgePhases.push(b.phase) },
  };

  for (const c of centers) {
    curCenter = c;
    camMod.applySolarLightingToMap(fakeMap, ctx, fixedUtc);
  }
  assert.equal(skySetCount, 1, "Globe sky should be locked once and never churn on globe spin");
  assert.equal(lightSetCount, 1, "Globe light should be locked once and never churn on globe spin");
  assert.equal(new Set(badgePhases).size, 1, `Solar badge flipped across globe spin: ${JSON.stringify(badgePhases)}`);
  assert.equal(new Set(subsolars.map((s) => s.join(","))).size, 1, "Terminator subsolar vector must stay UTC-locked");

  // At city zoom (z=14.5), topocentric light applies to city while badge stays anchored to companion location
  curZoom = 14.5;
  curCenter = { lat: -15, lng: -55 };
  const cityLighting = camMod.applySolarLightingToMap(fakeMap, ctx, fixedUtc);
  assert.equal(cityLighting.light.anchor, "map", "City zoom >= 7 applies local topocentric sun light");
  assert.equal(badgePhases[badgePhases.length - 1], badgePhases[0], "Solar badge remains locked to companion location");
});

// 4. High-Subdivision C1 3D Light Arcs with Centered Tangents & Miter Guard
test("High-subdivision (96/128) C1 3D arcs with analytical lift derivative, shared normals & z>=9.5 distance fade", () => {
  // Analytical derivative matches numerical central difference of sin(PI*t)^1.25
  for (const t of [0.1, 0.25, 0.5, 0.75, 0.9]) {
    const eps = 1e-6;
    const num = (arcsMod.computeArcLiftC1(t + eps) - arcsMod.computeArcLiftC1(t - eps)) / (2 * eps);
    const ana = arcsMod.computeArcLiftDerivC1(t);
    assert.ok(Math.abs(num - ana) < 1e-4, `Lift derivative mismatch at t=${t}: ${ana} vs ${num}`);
  }
  assert.ok(Math.abs(arcsMod.computeArcLiftDerivC1(0.5)) < 1e-10, "Apex derivative must be 0");

  // City hop -> 96 segments (96 * 4 triangles * 3 verts = 1152 verts)
  const cityMesh = arcsMod.buildParabolicArcMesh([
    { fromLat: 47.3769, fromLng: 8.5417, toLat: 47.3686, toLng: 8.5392, mode: "walk" },
  ]);
  assert.equal(cityMesh.vertexCount, 96 * 4 * 3, `Expected 96-segment city arc (1152 verts), got ${cityMesh.vertexCount}`);

  // Intercontinental distance arc -> 128 segments (128 * 4 * 3 = 1536 verts)
  const longMesh = arcsMod.buildParabolicArcMesh([
    { fromLat: 47.3769, fromLng: 8.5417, toLat: 35.6762, toLng: 139.6503, mode: "flight", isDistanceArc: true },
  ]);
  assert.equal(longMesh.vertexCount, 128 * 4 * 3, `Expected 128-segment intercontinental arc (1536 verts), got ${longMesh.vertexCount}`);

  // Verify shared interior vertex between segment 0 trailing edge and segment 1 leading edge has IDENTICAL centered tangent!
  const S = arcsMod.ARC_VERTEX_STRIDE_FLOATS;
  const archStartVert = 96 * 6; // second pass is elevated arch
  const seg0EndVert = archStartVert + 2; // vertex at node 1 (t1, side=+1)
  const seg1StartVert = archStartVert + 6 + 1; // vertex at node 1 (t0, side=+1)
  for (let offset = 0; offset < 9; offset += 1) {
    assert.ok(
      Math.abs(cityMesh.vertices[seg0EndVert * S + offset] - cityMesh.vertices[seg1StartVert * S + offset]) < 1e-6,
      `Shared node attribute [${offset}] mismatch -> causes polygonal kink!`
    );
  }

  // Shader includes foreshortened miter guard, edge AA, and z>=9.5 distance arc fade
  const vs = arcsMod.buildArcVertexShader({ define: "#define GLOBE", vertexShaderPrelude: "" });
  assert.ok(vs.includes("smoothstep(9.5, 7.6, u_zoom)"), "Intercontinental arc must fade out by z >= 9.5");
  assert.ok(vs.includes("miterScale") && vs.includes("alignedFlat"), "Vertex shader must include foreshortened miter guard");
  assert.ok(arcsMod.ARC_FRAGMENT_SHADER.includes("edgeAA = smoothstep(1.0, 0.72, d)"), "Fragment shader must apply smoothstep edge AA");
});

// 5. Zero-Flicker Unique SVG Gradient IDs
test("Layer deck thumbnails emit globally unique SVG gradient IDs (zero hidden-popover collision)", () => {
  for (const mode of ["vector3d", "satellite", "night", "sentinel2"]) {
    const popSvg = artMod.getStyleThumbSvg(mode, `pop_${mode}`);
    const thumbSvg = artMod.getStyleThumbSvg(mode, `thumb_${mode}`);
    const idsA = [...popSvg.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]);
    const idsB = [...thumbSvg.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]);
    assert.ok(idsA.length > 0 && idsB.length > 0, `${mode} SVG must define gradient IDs`);
    for (const id of idsA) {
      assert.ok(!idsB.includes(id), `Duplicate SVG ID "${id}" between popover and thumb for ${mode}`);
    }
    for (const m of thumbSvg.matchAll(/url\(#([^)]+)\)/g)) {
      assert.ok(idsB.includes(m[1]), `Dangling url(#${m[1]}) in thumb SVG for ${mode}`);
    }
  }
  // Auto-unique IDs even without explicit prefix
  const a1 = artMod.getStyleThumbSvg("vector3d");
  const a2 = artMod.getStyleThumbSvg("vector3d");
  assert.notEqual(a1, a2, "Repeated calls without idPrefix must still generate unique IDs");
});

// 6. Native Terrain-Draped Routes Below 3D Buildings + Subtle Clean X-Ray Ghost Above
test("Terrain-draped mc-edges below 3D buildings + clean slender dashed mc-edges-xray-ghost above", () => {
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

  toolsMod.ensureBaseVectorOverlayLayers(mockMap, { currentLayerMode: "vector3d" });
  const ghost = layers.get("mc-edges-xray-ghost");
  assert.ok(ghost, "mc-edges-xray-ghost layer must exist");
  assert.equal(ghost.paint["line-width"], 2.0);
  assert.equal(ghost.paint["line-opacity"], 0.42);
  assert.equal(ghost.paint["line-color"], "#7b9ec4");
  assert.deepEqual(ghost.paint["line-dasharray"], [2.2, 2.2]);
  assert.equal(ghost.paint["line-blur"], undefined, "Ghost X-ray line must have ZERO neon blur");

  let receivedArcs = null;
  // Idle state: ground routes stay hidden by default
  camMod.syncRouteLineModeAnd3dArcs(
    mockMap,
    { setArcs: (a) => { receivedArcs = a; } },
    {
      showTrails: true,
      places: [{ place_id: "a", lat: 47.37, lng: 8.54 }, { place_id: "b", lat: 47.36, lng: 8.53 }],
      edges: [{ from_place_id: "a", to_place_id: "b", mode: "walk" }],
      scene_snapshot: { place_id: "a" },
    },
    { routeLineMode: "ground_xray", currentLayerMode: "vector3d" }
  );
  assert.equal(layers.get("mc-edges-line")._layout.visibility, "none");
  assert.equal(layers.get("mc-edges-xray-ghost")._layout.visibility, "none");

  // Selected destination: ground_xray renders native route strictly below building-3d + ghost strictly above
  camMod.syncRouteLineModeAnd3dArcs(
    mockMap,
    { setArcs: (a) => { receivedArcs = a; } },
    {
      showTrails: true,
      selectedPlaceId: "b",
      places: [{ place_id: "a", lat: 47.37, lng: 8.54 }, { place_id: "b", lat: 47.36, lng: 8.53 }],
      edges: [{ from_place_id: "a", to_place_id: "b", mode: "walk" }],
      scene_snapshot: { place_id: "a" },
    },
    { routeLineMode: "ground_xray", currentLayerMode: "vector3d" }
  );

  const ids = stack.map((l) => l.id);
  const idxCasing = ids.indexOf("mc-edges-casing");
  const idxLine = ids.indexOf("mc-edges-line");
  const idxBldg = ids.indexOf("building-3d");
  const idxGhost = ids.indexOf("mc-edges-xray-ghost");
  assert.ok(idxCasing < idxLine && idxLine < idxBldg, `Expected mc-edges strictly below building-3d: ${ids.join(" -> ")}`);
  assert.ok(idxBldg < idxGhost, `Expected mc-edges-xray-ghost strictly above building-3d: ${ids.join(" -> ")}`);
  assert.equal(layers.get("mc-edges-line")._layout.visibility, "visible");
  assert.equal(layers.get("mc-edges-xray-ghost")._layout.visibility, "visible");
  assert.deepEqual(receivedArcs, [], "Local edges must not use WebGL DEM depth test in ground_xray");
});

// 7. Silky Parabolic Flights (No maxDuration teleport, target orbit, clean locateUser)
test("Parabolic flight options omit maxDuration, use tiered smooth durations & wire target / locateUser cleanly", () => {
  const shortHop = ctrl3dMod.computeParabolicFlightOptions({ lat: 47.37, lng: 8.54 }, { lat: 47.38, lng: 8.55 }, 15.0);
  const regional = ctrl3dMod.computeParabolicFlightOptions({ lat: 47.37, lng: 8.54 }, { lat: 48.85, lng: 2.35 }, 14.0);
  const intercont = ctrl3dMod.computeParabolicFlightOptions({ lat: 47.37, lng: 8.54 }, { lat: 35.67, lng: 139.65 }, 14.0);
  const reduced = ctrl3dMod.computeParabolicFlightOptions({ lat: 47.37, lng: 8.54 }, { lat: 35.67, lng: 139.65 }, 14.0, { liteMode: true });

  for (const opt of [shortHop, regional, intercont, reduced]) {
    assert.equal("maxDuration" in opt, false, "computeParabolicFlightOptions MUST NOT set maxDuration (causes instant teleport)");
    assert.ok(Number.isFinite(opt.duration) && opt.duration > 0);
  }
  assert.equal(shortHop.duration, 1150);
  assert.equal(regional.duration, 1850);
  assert.equal(intercont.duration, 2600);
  assert.equal(reduced.duration, 520);

  const mgrSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  assert.ok(mgrSrc.includes("onLocateUser: () => this.cinematicTargetOrbit()"), "🎯 button must trigger cinematicTargetOrbit()");
  assert.ok(mgrSrc.includes("this.cinematicCam.flyTo(lat, lng, zoom, extra)"), "MapEngineManager.flyTo must delegate to cinematicCam.flyTo");

  const appSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  const locBlock = appSrc.match(/locateUser\s*\([^)]*\)\s*\{[\s\S]*?\n  \}/)?.[0] || "";
  assert.ok(locBlock.includes("cinematicFlyTo"), "locateUser must call cinematicFlyTo()");
  assert.ok(!locBlock.includes("requestAnimationFrame"), "locateUser must NOT schedule post-flight resize()");
});

// 8. WebGL2 Volumetric-Style Feathered Fog of War (js/map-fog-of-war-gl.js)
test("WebGL2 volumetric feathered Fog of War uniform builder, Globe+City GL passes & legacy fallback suppression", () => {
  const sampleState = {
    showFog: true,
    world: { world_familiarity: "mostly_known", discovered_place_ids: ["p1", "p2"] },
    scene_snapshot: { place_id: "p1", latitude: 47.3769, longitude: 8.5417 },
    places: [
      { place_id: "p1", name: "公寓", lat: 47.3769, lng: 8.5417, fog_state: "home", indoor_space_id: "s1" },
      { place_id: "p2", name: "书屋", lat: 47.3712, lng: 8.5425, fog_state: "visited" },
      { place_id: "p3", name: "远方", lat: 35.6762, lng: 139.6503, fog_state: "heard" },
    ],
  };
  const payload = fogMod.buildFogUniformPayload(sampleState);
  assert.equal(payload.visible, true);
  assert.equal(payload.litCount, 2);
  assert.equal(payload.centers.length, fogMod.MAX_FOG_LIT_PLACES * 3);
  assert.equal(payload.radiiKm.length, fogMod.MAX_FOG_LIT_PLACES);
  // Check unit-sphere normalization of unlocked place vector 0
  const norm0 = Math.hypot(payload.centers[0], payload.centers[1], payload.centers[2]);
  assert.ok(Math.abs(norm0 - 1.0) < 1e-5, `Expected unit vector, got norm=${norm0}`);
  assert.ok(payload.radiiKm[0] > payload.radiiKm[1], "Current place clearing radius should lead visited places");

  // Shader includes smooth-min smin, 2-octave FBM mist, and warm gold frontier sheen
  assert.ok(fogMod.FOG_FRAGMENT_SHADER.includes("float smin("));
  assert.ok(fogMod.FOG_FRAGMENT_SHADER.includes("float fbm2("));

  // Mock WebGL2 render tests for both Globe (transition=1) and City (transition=0) passes
  const mock = createMockWebGl2();
  const fogLayer = fogMod.createFogOfWarCustomLayer("mc-fog-of-war-gl");
  const fakeMap = {
    getZoom: () => 2.2,
    getBounds: () => ({ getWest: () => 8.4, getEast: () => 8.6, getSouth: () => 47.3, getNorth: () => 47.4 }),
    triggerRepaint() {},
  };
  fogLayer.onAdd(fakeMap, mock.gl);
  assert.equal(fogLayer.isReady(), true);

  // Off -> 0 draw calls
  fogLayer.updateFog({ ...sampleState, showFog: false });
  fogLayer.render(mock.gl, { defaultProjectionData: { mainMatrix: new Float32Array(16), clippingPlane: new Float32Array(4), projectionTransition: 1.0 } });
  assert.equal(mock.drawElementsCalls, 0);

  // On (Globe) -> 1 drawElements with blendFuncSeparate
  fogLayer.updateFog(sampleState, { isDarkMap: false, liteMode: true });
  fogLayer.render(mock.gl, { defaultProjectionData: { mainMatrix: new Float32Array(16), clippingPlane: new Float32Array(4), projectionTransition: 1.0 } });
  assert.equal(mock.drawElementsCalls, 1);
  assert.equal(mock.blendSeparateCalls.length, 1);
  assert.equal(mock.blendFuncCalls.length, 0);

  // On (City) -> 2nd drawElements using flat viewport quad
  fakeMap.getZoom = () => 14.5;
  fogLayer.render(mock.gl, { defaultProjectionData: { mainMatrix: new Float32Array(16), projectionTransition: 0.0 } });
  assert.equal(mock.drawElementsCalls, 2);

  // syncFogOfWarOverlay hides ALL legacy GeoJSON fog layers (including mc-fog-circle) when WebGL2 fog is ready
  const visMap = new Map();
  const stubMap = {
    getLayer: () => ({}),
    getSource: () => ({ setData() {} }),
    setLayoutProperty: (id, _k, v) => visMap.set(id, v),
  };
  camMod.syncFogOfWarOverlay(stubMap, sampleState, { fogGlLayer: fogLayer });
  for (const legacyId of ["mc-fog-veil-fill", "mc-fog-unlocked-halo", "mc-fog-unlocked-ring", "mc-fog-circle"]) {
    assert.equal(visMap.get(legacyId), "none", `Legacy fog layer ${legacyId} must be hidden when WebGL2 fog is ready`);
  }
});

// 9. Google-Maps-Grade Mobile Touch Gestures
test("Mobile touch gesture deadzone math, MapLibre tuning, multi-touch controller & CSS/HTML guards", () => {
  // Rotation deadzone stays cleanly in ~10-14.5 deg (vs MapLibre's ~71 deg tight-pinch lockout!)
  const tightPhone = gesturesMod.computeTouchRotateDeadzoneDeg(40);
  const wideGrip = gesturesMod.computeTouchRotateDeadzoneDeg(160);
  assert.ok(tightPhone >= 10 && tightPhone <= 14.5, `Tight-pinch rotate deadzone out of range: ${tightPhone}`);
  assert.ok(wideGrip >= 10 && wideGrip <= 12, `Wide-grip rotate deadzone out of range: ${wideGrip}`);
  assert.equal(gesturesMod.computeTouchRotateDeadzoneDeg(40, { active: true }), 0);

  // Natural diagonal 2-finger pitch orientation allowed (~56 deg) while stacked vertical fingers rejected
  assert.equal(gesturesMod.isTwoFingerPitchOrientationAllowed(40, 60), true);
  assert.equal(gesturesMod.isTwoFingerPitchOrientationAllowed(10, 90), false);

  // Coherent 2-finger vertical drag unlocks pitch; opposing vertical pinch rejects pitch
  const pitchOk = gesturesMod.evaluateTwoFingerPitchMove({ x: 1, y: -8 }, { x: -1, y: -9 });
  assert.equal(pitchOk.valid, true);
  assert.ok(pitchOk.pitchDelta > 0);
  const pinchReject = gesturesMod.evaluateTwoFingerPitchMove({ x: 0, y: -8 }, { x: 0, y: 8 });
  assert.equal(pinchReject.valid, false);

  // Multi-touch controller: 2-finger pinch -> smooth 1-finger handoff with ZERO jump & ZERO ghost tap
  const listeners = new Map();
  const fakeEl = {
    addEventListener: (ev, fn) => listeners.set(ev, fn),
    removeEventListener: (ev) => listeners.delete(ev),
    setPointerCapture() {},
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 390, height: 844 }),
  };
  const events = [];
  const cleanup = gesturesMod.createMultiTouchController(fakeEl, {
    onPan: (dx, dy) => events.push(["pan", dx, dy]),
    onPinch: (p) => events.push(["pinch", Number(p.zoomDelta.toFixed(2)), p.panDx, p.panDy]),
    onTap: () => events.push(["tap"]),
  });
  listeners.get("pointerdown")({ pointerId: 1, clientX: 100, clientY: 200 });
  listeners.get("pointerdown")({ pointerId: 2, clientX: 200, clientY: 200 });
  listeners.get("pointermove")({ pointerId: 2, clientX: 300, clientY: 220 }); // dist 100 -> ~201, mid shifts (+50, +10)
  assert.ok(events.some((e) => e[0] === "pinch" && e[1] > 0.9 && e[2] === 50 && e[3] === 10), `Expected pinch+midpoint pan, got ${JSON.stringify(events)}`);
  listeners.get("pointerup")({ pointerId: 2, clientX: 300, clientY: 220, type: "pointerup" }); // lift finger 2 -> smooth handoff
  listeners.get("pointermove")({ pointerId: 1, clientX: 112, clientY: 205 }); // finger 1 moves (+12, +5) cleanly!
  assert.ok(events.some((e) => e[0] === "pan" && e[1] === 12 && e[2] === 5), `Expected seamless 1-finger handoff pan, got ${JSON.stringify(events)}`);
  listeners.get("pointerup")({ pointerId: 1, clientX: 112, clientY: 205, type: "pointerup" });
  assert.equal(events.some((e) => e[0] === "tap"), false, "Must NEVER emit ghost tap after multi-touch");
  cleanup();

  // MapLibre dragPan tuning + viewport meta + CSS touch-action
  assert.deepEqual(gesturesMod.MAPLIBRE_DRAG_PAN_TUNING, { linearity: 0.18, deceleration: 1650, maxSpeed: 2200 });
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.ok(html.includes("width=device-width, initial-scale=1.0, viewport-fit=cover"), "index.html viewport must support viewport-fit=cover and WCAG 1.4.4 zoom (map canvas uses touch-action: none)");
  const css = fs.readFileSync(path.join(PAGE_DIR, "styles", "map-views.css"), "utf8");
  assert.ok(css.includes(".mc-map-engine-host") && css.includes("touch-action: none;") && css.includes("overscroll-behavior: none;"));
  const mgrSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  assert.ok(mgrSrc.includes("_lastMarkerZoomBucket") && mgrSrc.includes("_deferredOverlaySync"), "MapEngineManager must prevent per-frame marker churn and defer poll rebuilds while interacting");
});

// 10. Zero-FOUC Initial Boot
test("Zero-FOUC boot: #ge-nav-cluster hidden by default, botanical boot veil, parallel mapEngine.init", () => {
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.match(html, /<div[^>]*id="ge-nav-cluster"[^>]*\bhidden\b/, "#ge-nav-cluster must have hidden attribute by default");
  assert.ok(html.includes('id="mc-map-boot-veil"'), "index.html must include sleek botanical loading veil #mc-map-boot-veil");
  const mgrSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  const camSrc = fs.readFileSync(path.join(JS_DIR, "map-cinematic-camera.js"), "utf8");
  assert.ok(camSrc.includes("./map-fog-of-war-gl.js") && mgrSrc.includes("./map-mobile-gestures.js"), "Map engine modules must wire v2.6.0 GL fog & mobile gestures");

  const uiSrc = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  assert.ok(uiSrc.includes("is-tier0-fallback") && uiSrc.includes("has-ge-hud"), "ui-panels.js must never unhide #ge-nav-cluster while WebGL/GE HUD is active or booting");

  const appSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  const idxApply = appSrc.indexOf("store.applyBootstrap(data);");
  const idxMapInit = appSrc.indexOf("renderBootPromise = this.resolveAndInitRenderTier(data);");
  const idxHydrateAll = appSrc.indexOf("await Promise.all([");
  assert.ok(idxApply > 0 && idxMapInit > idxApply && idxMapInit < idxHydrateAll, "render tier resolution & mapEngine.init must launch in parallel immediately after applyBootstrap before media hydrations");

  const css = fs.readFileSync(path.join(PAGE_DIR, "styles", "map-views.css"), "utf8");
  assert.ok(css.includes(".mc-map-boot-veil") && css.includes("220ms"), "Botanical boot veil must crossfade cleanly in 220ms");
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

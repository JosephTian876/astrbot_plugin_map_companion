/**
 * v3.3.0 Track 1 Verification Suite:
 * 1. Item #6: Google Earth Single-Cross Dynamic-Spine Graticule (zoom step ladder, solid lines,
 *    viewport clipping <2k verts, single-cross spine <=1 per special line, horizon fade, 0 DOM pills).
 * 2. Item #1: Globe MSAA canvasContextAttributes, continuous Rayleigh limb (R_in<=0.995, (96,192)),
 *    premultiplied blend, terminator R=1.0001 + horizon feather, sky["atmosphere-blend"]===0.
 */

import test, { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const REPO_ROOT = path.resolve(import.meta.dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");

const gratMod = await import(pathToFileURL(path.join(JS_ROOT, "map-graticule-ge.js")).href);
const toolsMod = await import(pathToFileURL(path.join(JS_ROOT, "map-earth-tools.js")).href);
const atmoMod = await import(pathToFileURL(path.join(JS_ROOT, "map-globe-atmosphere-gl.js")).href);
const termMod = await import(pathToFileURL(path.join(JS_ROOT, "map-globe-terminator-gl.js")).href);
const ctrl3dMod = await import(pathToFileURL(path.join(JS_ROOT, "map-controls-3d.js")).href);

function createMockWebGl2() {
  const blendFuncCalls = [];
  const blendSeparateCalls = [];
  const uploadedCounts = [];
  const gl = {
    VERTEX_SHADER: 35633, FRAGMENT_SHADER: 35632, COMPILE_STATUS: 35713, LINK_STATUS: 35714,
    ARRAY_BUFFER: 34962, ELEMENT_ARRAY_BUFFER: 34963, STATIC_DRAW: 35044, FLOAT: 5126,
    BLEND: 3042, DEPTH_TEST: 2929, CULL_FACE: 2884, TRIANGLES: 4, UNSIGNED_SHORT: 5123,
    SRC_ALPHA: 770, ONE_MINUS_SRC_ALPHA: 771, ONE: 1,
    createShader: () => ({}),
    shaderSource() {},
    compileShader() {},
    getShaderParameter: () => true,
    deleteShader() {},
    createProgram: () => ({}),
    attachShader() {},
    linkProgram() {},
    getProgramParameter: () => true,
    deleteProgram() {},
    createBuffer: () => ({}),
    bindBuffer() {},
    bufferData(target, data) { if (target === 34963) uploadedCounts.push(data.length); },
    deleteBuffer() {},
    getAttribLocation: () => 0,
    getUniformLocation: (_p, name) => ({ name }),
    useProgram() {},
    uniformMatrix4fv() {},
    uniform4fv() {},
    uniform3f() {},
    uniform1f() {},
    bindVertexArray() {},
    enableVertexAttribArray() {},
    disableVertexAttribArray() {},
    vertexAttribPointer() {},
    enable() {},
    disable() {},
    blendFunc(...a) { blendFuncCalls.push(a); },
    blendFuncSeparate(...a) { blendSeparateCalls.push(a); },
    drawElements() {},
  };
  return { gl, blendFuncCalls, blendSeparateCalls, uploadedCounts };
}

// ============================================================================
// 1. Item #6 — Google Earth Single-Cross Dynamic-Spine Graticule
// ============================================================================

describe("v3.3.0 Item #6: Google Earth Single-Cross Dynamic-Spine Graticule", () => {
  it("implements exact 6-tier zoom-adaptive step ladder (30°→15°→5°→1°→0.25°→0.05°) and < 2,000 vertices when clipped at z >= 4", () => {
    assert.equal(gratMod.resolveGraticuleStepDeg(1.5), 30);
    assert.equal(gratMod.resolveGraticuleStepDeg(3.0), 15);
    assert.equal(gratMod.resolveGraticuleStepDeg(5.2), 5);
    assert.equal(gratMod.resolveGraticuleStepDeg(7.8), 1);
    assert.equal(gratMod.resolveGraticuleStepDeg(10.5), 0.25);
    assert.equal(gratMod.resolveGraticuleStepDeg(13.2), 0.05);

    assert.equal(gratMod.formatGraticuleDegreeLabel(23.25, true), "23°15′N");
    assert.equal(gratMod.formatGraticuleDegreeLabel(-16.05, false), "16°03′W");

    const clippedMid = gratMod.buildDynamicGraticuleData({
      zoom: 7.5,
      center: { lat: 48.2, lng: 16.37 },
      bounds: { west: 10, east: 22, south: 44, north: 52 },
    });
    assert.equal(clippedMid.stepDeg, 1);
    assert.ok(clippedMid.vertexCount < 2000, `z=7.5 vertexCount=${clippedMid.vertexCount} must stay < 2,000`);

    const clippedStreet = gratMod.buildDynamicGraticuleData({
      zoom: 13.0,
      center: { lat: 35.68, lng: 139.76 },
      bounds: { west: 139.5, east: 140.0, south: 35.45, north: 35.9 },
    });
    assert.equal(clippedStreet.stepDeg, 0.05);
    assert.ok(clippedStreet.vertexCount < 2000, `z=13 vertexCount=${clippedStreet.vertexCount} must stay < 2,000`);

    // Antimeridian Pacific viewport wrap
    const pacific = gratMod.buildDynamicGraticuleData({
      zoom: 5.0,
      center: { lat: 10, lng: 178 },
      bounds: { west: 160, east: -160, south: -10, north: 30 },
    });
    assert.ok(pacific.lines.features.length > 0 && pacific.vertexCount < 2000);
  });

  it("renders single-cross spine (each special parallel <= 1 time), horizon fade, solid continuous lines & ZERO DOM Marker pills", () => {
    const data = gratMod.buildDynamicGraticuleData({ zoom: 2.0, center: { lat: 20, lng: 105 } });

    // Every special parallel appears AT MOST ONCE, anchored cleanly on center.lng (105°)
    for (const ref of gratMod.GOLD_REFERENCE_PARALLELS) {
      const matches = data.labels.features.filter((f) => f.properties.kind === "reference" && f.properties.refId === ref.id);
      assert.ok(matches.length <= 1, `Special parallel ${ref.id} appeared ${matches.length} times (must be <= 1!)`);
      if (matches.length === 1) {
        assert.equal(matches[0].geometry.coordinates[0], 105, "Vertical latitude spine must track center.lng");
      }
    }
    const primeMatches = data.labels.features.filter((f) => f.properties.kind === "prime");
    assert.ok(primeMatches.length <= 1, `Prime meridian appeared ${primeMatches.length} times (must be <= 1!)`);

    // Horizon fade: near center = 1, approaching limb (cosDist < 0.35) fades < 1, past limb = 0 (culled)
    assert.equal(gratMod.computeHorizonFadeOpacity(20, 105, 20, 105, 2.0), 1);
    const midFade = gratMod.computeHorizonFadeOpacity(20, 184, 20, 105, 2.0); // ~74 deg away -> cos ~ 0.27
    assert.ok(midFade > 0 && midFade < 1, `Expected smooth limb fade in (0,1), got ${midFade}`);
    assert.equal(gratMod.computeHorizonFadeOpacity(-20, -75, 20, 105, 2.0), 0, "Antipodal back-hemisphere label must cull to 0");

    // Mount onto mock MapLibre map -> verify solid lines (no line-dasharray!), WebGL symbol layer, ZERO DOM markers
    const sources = new Map();
    const layers = new Map();
    const events = new Map();
    let zoom = 2.0;
    let center = { lat: 20, lng: 105 };
    const fakeMap = {
      getZoom: () => zoom,
      getCenter: () => center,
      getSource: (id) => sources.get(id),
      addSource: (id, cfg) => sources.set(id, { ...cfg, setData(d) { this.data = d; } }),
      getLayer: (id) => layers.get(id),
      addLayer: (cfg) => layers.set(cfg.id, cfg),
      setLayoutProperty: (id, k, v) => { if (layers.has(id)) layers.get(id).layout[k] = v; },
      setPaintProperty: (id, k, v) => { if (layers.has(id)) layers.get(id).paint[k] = v; },
      on: (ev, fn) => { if (!events.has(ev)) events.set(ev, new Set()); events.get(ev).add(fn); },
      off: (ev, fn) => { events.get(ev)?.delete(fn); },
    };

    const markers = toolsMod.syncGraticuleOverlayLayers(fakeMap, true, [], { layerMode: "vector3d" });
    assert.deepEqual(markers, [], "syncGraticuleOverlayLayers must spawn ZERO DOM Markers");

    const gridLyr = layers.get("mc-graticule-grid");
    const specialLyr = layers.get("mc-graticule-gold");
    const symLyr = layers.get("mc-graticule-labels-symbol");
    assert.ok(gridLyr && specialLyr && symLyr, "Must mount grid line, special line, and WebGL symbol layers");
    assert.equal(gridLyr.paint["line-dasharray"], undefined, "Regular graticule lines must be solid continuous (NEVER dashed)");
    assert.equal(specialLyr.paint["line-dasharray"], undefined, "Special reference lines must be solid continuous (NEVER dashed)");
    assert.equal(symLyr.type, "symbol");
    assert.equal(symLyr.paint["text-color"], "#c4ccd4");
    assert.equal(symLyr.paint["text-halo-color"], "#141920");
    assert.equal(symLyr.paint["text-halo-width"], 1.5);

    // Rotating globe updates single-cross spine to new center longitude on moveend
    center = { lat: 15, lng: -45 };
    for (const fn of events.get("moveend") || []) fn();
    const updatedEq = sources.get("mc-graticule-labels").data.features.find((f) => f.properties.refId === "equator");
    assert.ok(updatedEq && updatedEq.geometry.coordinates[0] === -45, "Spine must dynamically track new center.lng on globe rotation");

    // Hiding graticule cleanly detaches all listeners
    toolsMod.syncGraticuleOverlayLayers(fakeMap, false, []);
    assert.equal(events.get("move")?.size || 0, 0);
    assert.equal(events.get("moveend")?.size || 0, 0);
  });
});

// ============================================================================
// 3. Item #1 — Globe MSAA, Continuous Rayleigh Limb & Terminator Feather
// ============================================================================

describe("v3.3.0 Item #1: Globe MSAA, Continuous Rayleigh Limb & Premultiplied Blending", () => {
  it("verifies desktop MSAA / mobile GPU budget, R_in<=0.995, (96,192) mesh, premultiplied blend, terminator feather & atmosphere-blend===0", async () => {
    const engineSrc = fs.readFileSync(path.join(JS_ROOT, "map-engine-manager.js"), "utf8");
    const recMod = await import(pathToFileURL(path.join(JS_ROOT, "webgl-recovery.js")).href);
    const desktopBudget = recMod.detectMobileGpuBudget({ isFlat: false, isLite: false, win: { innerWidth: 1440, devicePixelRatio: 2, location: { search: "" } }, doc: null });
    const mobileBudget = recMod.detectMobileGpuBudget({ isFlat: false, isLite: false, win: { innerWidth: 390, devicePixelRatio: 3, location: { search: "?embed=android" } }, doc: null });
    assert.equal(desktopBudget.antialias, true);
    assert.equal(desktopBudget.powerPreference, "high-performance");
    assert.equal(mobileBudget.antialias, false);
    assert.equal(mobileBudget.powerPreference, "default");
    assert.match(engineSrc, /canvasContextAttributes\s*:\s*\{\s*antialias\s*:\s*budget\.antialias,\s*alpha\s*:\s*false,\s*powerPreference\s*:\s*budget\.powerPreference\s*\}/);

    // Atmosphere shader: R_in <= 0.995, no old RIM_RADIUS = 1.001, premultiplied output, (96, 192) sphere
    const innerMatch = atmoMod.ATMOSPHERE_FS.match(/const\s+float\s+INNER_RADIUS\s*=\s*([0-9.]+)/);
    assert.ok(innerMatch, "ATMOSPHERE_FS must define INNER_RADIUS");
    const rIn = Number(innerMatch[1]);
    assert.ok(rIn <= 0.995 && rIn >= 0.985, `INNER_RADIUS (${rIn}) must be <= 0.995 to seal chord gaps`);
    assert.equal(atmoMod.ATMOSPHERE_FS.includes("RIM_RADIUS = 1.001"), false);
    assert.ok(atmoMod.ATMOSPHERE_FS.includes("vec4(col * finalAlpha, finalAlpha)"));

    const mAtmo = createMockWebGl2();
    const aLayer = atmoMod.createGlobeAtmosphereLayer("atmo_v330");
    aLayer.onAdd({ getZoom: () => 2, triggerRepaint() {} }, mAtmo.gl);
    assert.equal(mAtmo.uploadedCounts.length, 0, "Atmosphere onAdd must not eagerly upload fallback sphere mesh when analytical ray program succeeds");
    aLayer.render(mAtmo.gl, { defaultProjectionData: { mainMatrix: new Float32Array(16), clippingPlane: new Float32Array([0, 0, 1, -0.35]), projectionTransition: 1.0 } });
    assert.equal(mAtmo.uploadedCounts[0], 96 * 192 * 6, "Atmosphere fallback mesh must upload (96, 192) on demand when fallback runs");
    assert.deepEqual(mAtmo.blendSeparateCalls[0], [mAtmo.gl.ONE, mAtmo.gl.ONE_MINUS_SRC_ALPHA, mAtmo.gl.ONE, mAtmo.gl.ONE_MINUS_SRC_ALPHA]);

    // Terminator shader: R = 1.0001, (64, 128) sphere, smoothstep(0.02, 0.16, ndotv), premultiplied blend
    assert.ok(termMod.TERMINATOR_VS.includes("SHELL_RADIUS = 1.0001"));
    assert.ok(termMod.TERMINATOR_FS.includes("smoothstep(0.02, 0.16, ndotv)"));
    assert.ok(termMod.TERMINATOR_FS.includes("vec4(finalCol * clampedAlpha, clampedAlpha)"));

    const mTerm = createMockWebGl2();
    const tLayer = termMod.createSphericalTerminatorLayer("term_v330");
    tLayer.onAdd({ getZoom: () => 2, triggerRepaint() {} }, mTerm.gl);
    assert.equal(mTerm.uploadedCounts.length, 0, "Terminator onAdd must not eagerly upload fallback sphere mesh when analytical ray program succeeds");
    tLayer.render(mTerm.gl, { defaultProjectionData: { mainMatrix: new Float32Array(16), clippingPlane: new Float32Array([0, 0, 1, -0.35]), projectionTransition: 1.0 } });
    assert.equal(mTerm.uploadedCounts[0], 64 * 128 * 6, "Terminator fallback mesh must upload (64, 128) on demand when fallback runs");
    assert.deepEqual(mTerm.blendSeparateCalls[0], [mTerm.gl.ONE, mTerm.gl.ONE_MINUS_SRC_ALPHA, mTerm.gl.ONE, mTerm.gl.ONE_MINUS_SRC_ALPHA]);

    // sky["atmosphere-blend"] === 0 preserved
    const sky = ctrl3dMod.computeSolarSkyAndLight(48.2, 16.37, { realDayNight: true, layerMode: "vector3d" });
    assert.equal(sky.sky["atmosphere-blend"], 0);

    // Line-count cap check for new map-graticule-ge.js <= 450L
    const gratLines = fs.readFileSync(path.join(JS_ROOT, "map-graticule-ge.js"), "utf8").split(/\r?\n/).length;
    assert.ok(gratLines <= 450, `map-graticule-ge.js is ${gratLines}L (> 450L cap)`);
  });
});

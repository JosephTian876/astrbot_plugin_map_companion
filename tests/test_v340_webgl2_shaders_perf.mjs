#!/usr/bin/env node
/**
 * 陪伴地图 v3.4.0 · WebGL2 解析光影、预烘焙 SDF 迷雾与零重绘星空性能门禁
 * ----------------------------------------------------------------------------
 * 覆盖：
 * 1. celestial-starfield.js：纯缩放 0 重绘（WebGL2 Point-Sprite + 2D 回退双路径）、
 *    热路径 0 次 clientWidth/Height 同步回流、4.6..5.8 纯 CSS opacity 淡出、ResizeObserver 响应；
 * 2. map-globe-terminator-gl.js & map-globe-atmosphere-gl.js：
 *    invertMat4 + 光心反解射线-球体求交数值精度 (< 1e-4)、单三角 (3 顶点) 解析主路径、
 *    0.05° 太阳脏检查、奇异矩阵背面剔除兜底与预乘 blendFuncSeparate 铁律；
 * 3. map-fog-of-war-gl.js：
 *    256×128 预烘焙球面 SDF 纹理、256×256 无缝周期云纹纹理、2-三角解析全球 Pass、
 *    缩放期 0 次 SDF 重复烘焙、城市级视口地标裁剪与无 asin() 弦长快算；
 * 4. 宪法红线：4 份着色器模块单文件 <= 1,200 行、node --check 0 错误、0 gl.blendFunc(。
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { pathToFileURL } from "node:url";

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1")), "..");
const JS_DIR = path.join(ROOT, "pages", "陪伴地图", "js");

const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

const starMod = await importJs("celestial-starfield.js");
const termMod = await importJs("map-globe-terminator-gl.js");
const atmoMod = await importJs("map-globe-atmosphere-gl.js");
const fogMod = await importJs("map-fog-of-war-gl.js");

let passed = 0;
let failed = 0;

function runTest(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`  FAIL  ${name}\n        ${err?.stack || err}`);
  }
}

function buildRealisticGlobeViewProjMatrix({
  latDeg = 35,
  lngDeg = 105,
  pitchDeg = 40,
  bearingDeg = 25,
  offsetX = 40,
  offsetY = -25,
  width = 1440,
  height = 900,
  e = 350,
  camDistPx = 1100,
} = {}) {
  const fovy = 36.87 * (Math.PI / 180);
  const f = 1 / Math.tan(fovy / 2);
  const near = 0.5;
  const far = camDistPx + 2 * e;
  const nf = 1 / (near - far);
  const persp = new Float64Array(16);
  persp[0] = f / (width / height);
  persp[5] = f;
  persp[10] = (far + near) * nf;
  persp[11] = -1;
  persp[14] = 2 * far * near * nf;
  persp[8] = (2 * -offsetX) / width;
  persp[9] = (2 * offsetY) / height;

  const mul = (a, b) => {
    const o = new Float64Array(16);
    for (let c = 0; c < 4; c += 1) {
      for (let r = 0; r < 4; r += 1) {
        o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
      }
    }
    return o;
  };
  const trans = (x, y, z) => { const m = new Float64Array(16); m[0] = m[5] = m[10] = m[15] = 1; m[12] = x; m[13] = y; m[14] = z; return m; };
  const scale = (s) => { const m = new Float64Array(16); m[0] = m[5] = m[10] = s; m[15] = 1; return m; };
  const rotX = (a) => { const m = new Float64Array(16); m[0] = m[15] = 1; const c = Math.cos(a), s = Math.sin(a); m[5] = c; m[6] = s; m[9] = -s; m[10] = c; return m; };
  const rotY = (a) => { const m = new Float64Array(16); m[5] = m[15] = 1; const c = Math.cos(a), s = Math.sin(a); m[0] = c; m[2] = -s; m[8] = s; m[10] = c; return m; };
  const rotZ = (a) => { const m = new Float64Array(16); m[10] = m[15] = 1; const c = Math.cos(a), s = Math.sin(a); m[0] = c; m[1] = s; m[4] = -s; m[5] = c; return m; };

  let m = persp;
  m = mul(m, trans(0, 0, -camDistPx));
  m = mul(m, rotX(-pitchDeg * Math.PI / 180));
  m = mul(m, rotZ(bearingDeg * Math.PI / 180));
  m = mul(m, trans(0, 0, -e));
  m = mul(m, rotX(latDeg * Math.PI / 180));
  m = mul(m, rotY(-lngDeg * Math.PI / 180));
  m = mul(m, scale(e));
  return new Float32Array(m);
}

function createFullWebGl2Mock() {
  const state = {
    drawArraysCalls: [],
    drawElementsCalls: [],
    blendSeparateCalls: [],
    blendFuncCalls: [],
    cullFaceCalls: [],
    texUploads: [],
    uniforms: new Map(),
    buffersUploaded: [],
  };
  const gl = {
    VERTEX_SHADER: 0x8b31, FRAGMENT_SHADER: 0x8b30, COMPILE_STATUS: 0x8b81, LINK_STATUS: 0x8b82,
    ARRAY_BUFFER: 0x8892, ELEMENT_ARRAY_BUFFER: 0x8893, STATIC_DRAW: 0x88e4, DYNAMIC_DRAW: 0x88e8,
    FLOAT: 0x1406, UNSIGNED_SHORT: 0x1403, UNSIGNED_BYTE: 0x1401,
    TRIANGLES: 0x0004, POINTS: 0x0000, COLOR_BUFFER_BIT: 0x4000,
    BLEND: 0x0be2, SRC_ALPHA: 0x0302, ONE_MINUS_SRC_ALPHA: 0x0303, ONE: 1,
    DEPTH_TEST: 0x0b71, CULL_FACE: 0x0b44, FRONT: 0x0404, BACK: 0x0405,
    TEXTURE_2D: 0x0de1, TEXTURE0: 0x84c0, TEXTURE1: 0x84c1,
    TEXTURE_MIN_FILTER: 0x2801, TEXTURE_MAG_FILTER: 0x2800,
    TEXTURE_WRAP_S: 0x2802, TEXTURE_WRAP_T: 0x2803,
    LINEAR: 0x2601, REPEAT: 0x2901, CLAMP_TO_EDGE: 0x812f, RGBA: 0x1908,
    canvas: { width: 1440, height: 900 },
    createShader: () => ({}), shaderSource() {}, compileShader() {}, getShaderParameter: () => true, deleteShader() {},
    createProgram: () => ({}), attachShader() {}, linkProgram() {}, getProgramParameter: () => true, deleteProgram() {},
    createBuffer: () => ({}), bindBuffer() {}, deleteBuffer() {},
    bufferData(target, data) { state.buffersUploaded.push({ target, len: data?.length || 0 }); },
    createTexture: () => ({}), bindTexture() {}, deleteTexture() {}, activeTexture() {}, texParameteri() {},
    texImage2D(_t, _l, _if, w, h, _b, _f, _ty, data) { state.texUploads.push({ w, h, bytes: data?.length || 0 }); },
    getAttribLocation: () => 0,
    getUniformLocation: (_p, name) => name,
    useProgram() {},
    viewport() {}, clearColor() {}, clear() {},
    uniformMatrix4fv(loc, _t, val) { state.uniforms.set(loc, val); },
    uniform4fv(loc, val) { state.uniforms.set(loc, val); },
    uniform4f(loc, a, b, c, d) { state.uniforms.set(loc, [a, b, c, d]); },
    uniform3fv(loc, val) { state.uniforms.set(loc, val); },
    uniform3f(loc, a, b, c) { state.uniforms.set(loc, [a, b, c]); },
    uniform2f(loc, a, b) { state.uniforms.set(loc, [a, b]); },
    uniform1fv(loc, val) { state.uniforms.set(loc, val); },
    uniform1f(loc, val) { state.uniforms.set(loc, val); },
    uniform1i(loc, val) { state.uniforms.set(loc, val); },
    bindVertexArray() {}, enableVertexAttribArray() {}, disableVertexAttribArray() {}, vertexAttribPointer() {},
    enable() {}, disable() {}, depthMask() {},
    cullFace(mode) { state.cullFaceCalls.push(mode); },
    blendFunc(...a) { state.blendFuncCalls.push(a); },
    blendFuncSeparate(...a) { state.blendSeparateCalls.push(a); },
    drawArrays(mode, first, count) { state.drawArraysCalls.push({ mode, first, count }); },
    drawElements(mode, count, type, offset) { state.drawElementsCalls.push({ mode, count, type, offset }); },
  };
  return { gl, state };
}

console.log("=== Map Companion v3.4.0 WebGL2 Shaders & Zero-Redraw Starfield Perf Suite ===\n");

// 1. Starfield zero-redraw on pure zoom + zero forced layout read + WebGL2 Point-Sprite + 2D fallback
runTest("1. celestial-starfield: 0 redraws during pure zoom, 0 forced clientWidth reads, GPU opacity fade & WebGL2/2D backends", () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevRO = globalThis.ResizeObserver;

  try {
    let roCallback = null;
    globalThis.ResizeObserver = class MockResizeObserver {
      constructor(cb) { roCallback = cb; }
      observe() {}
      disconnect() {}
    };

    const runBackendCheck = (useWebgl2) => {
      let layoutReads = 0;
      let clear2dCount = 0;
      const webglMock = createFullWebGl2Mock();
      const cls = new Set();
      const fakeCanvas = {
        className: "",
        width: 0,
        height: 0,
        style: { opacity: "" },
        classList: {
          toggle(name, flag) { if (flag) cls.add(name); else cls.delete(name); },
          contains: (name) => cls.has(name),
        },
        setAttribute() {},
        addEventListener() {},
        removeEventListener() {},
        remove() {},
        getContext(type) {
          if (type === "webgl2") return useWebgl2 ? webglMock.gl : null;
          if (type === "2d") {
            return {
              globalAlpha: 1,
              fillStyle: "",
              setTransform() {},
              clearRect() { clear2dCount += 1; },
              fillRect() {},
              beginPath() {},
              arc() {},
              fill() {},
            };
          }
          return null;
        },
      };
      const worldLayer = {
        get clientWidth() { layoutReads += 1; return 1280; },
        get clientHeight() { layoutReads += 1; return 720; },
        querySelector: () => null,
        prepend() {},
        insertBefore() {},
      };

      globalThis.document = { createElement: () => fakeCanvas };
      globalThis.window = { devicePixelRatio: 2 };

      const sf = starMod.attachCelestialStarfield(worldLayer, { liteMode: false });
      assert.equal(sf.getRenderBackend(), useWebgl2 ? "webgl2" : "2d");
      assert.equal(globalThis.window.__mcWebgl2StarfieldReady, undefined, "Overlay starfield canvas must not flip MapLibre alpha=false flag");

      // Initial mount reads clientWidth/Height exactly once (2 reads total); hot path MUST be 0!
      const readsAfterMount = layoutReads;
      sf.setActive(true);

      // Simulate 80 pure-zoom frames across z = 1.5 .. 5.75 (lng/lat/bearing/pitch unchanged)
      let prevOp = 1.0;
      for (let i = 0; i < 80; i += 1) {
        const z = 1.5 + (i * 4.25) / 79;
        sf.updateCamera({ lng: 16.37, lat: 48.2, bearing: 0, pitch: 0, zoom: z });
        if (z >= 4.7 && z <= 5.7) {
          const op = Number(fakeCanvas.style.opacity);
          assert.ok(op <= prevOp + 1e-4 && op >= 0, `Opacity must monotonically fade at z=${z}, got ${op}`);
          prevOp = op;
        }
      }

      assert.equal(layoutReads, readsAfterMount, "Hot updateCamera() zoom loop MUST perform 0 clientWidth/Height forced layout reads");
      const stats = sf.getStats();
      assert.equal(stats.drawCalls, 1, `Pure zoom across 80 ticks must draw ONLY ONCE (backend=${stats.backend}), got ${stats.drawCalls}`);
      assert.ok(stats.skippedZoomRedraws >= 79, `Expected >= 79 skipped zoom redraws, got ${stats.skippedZoomRedraws}`);
      if (useWebgl2) {
        assert.equal(webglMock.state.drawArraysCalls.length, 1);
        assert.equal(webglMock.state.drawArraysCalls[0].mode, webglMock.gl.POINTS);
        assert.equal(webglMock.state.drawArraysCalls[0].count, 1365);
      } else {
        assert.equal(clear2dCount, 1, "2D fallback must clearRect ONLY ONCE across 80 pure zoom frames");
      }

      // Past sleep zoom (z = 6.2): hides cleanly via opacity=0 & 0 redraw
      sf.updateCamera({ lng: 16.37, lat: 48.2, bearing: 0, pitch: 0, zoom: 6.2 });
      assert.equal(cls.has("is-visible"), false);
      assert.equal(fakeCanvas.style.opacity, "0");

      // Rotating globe triggers exactly 1 new draw
      sf.updateCamera({ lng: 25.0, lat: 48.2, bearing: 10, pitch: 0, zoom: 2.4 });
      assert.equal(sf.getStats().drawCalls, 2);

      // ResizeObserver updates dimensions via contentRect without forced layout read
      roCallback([{ contentRect: { width: 1600, height: 900 } }]);
      assert.equal(layoutReads, readsAfterMount, "ResizeObserver contentRect must not touch clientWidth/Height");
      assert.equal(sf.getStats().width, 1600);
      assert.equal(sf.getStats().height, 900);

      sf.destroy();
    };

    runBackendCheck(true);
    runBackendCheck(false);
  } finally {
    if (prevDoc === undefined) delete globalThis.document; else globalThis.document = prevDoc;
    if (prevWin === undefined) delete globalThis.window; else globalThis.window = prevWin;
    if (prevRO === undefined) delete globalThis.ResizeObserver; else globalThis.ResizeObserver = prevRO;
  }
});

// 2. Analytical 1-triangle Ray-Sphere math accuracy + terminator & atmosphere 3-vertex fast path + dirty-check
runTest("2. terminator & atmosphere: exact ray-sphere accuracy (<1e-4), 1-tri (3-vert) analytical path & 0.05° dirty check", () => {
  const mat = buildRealisticGlobeViewProjMatrix();
  const inv = termMod.invertMat4(mat);
  assert.ok(inv instanceof Float32Array && inv.length === 16, "invertMat4 must succeed on valid MapLibre globe matrix");
  assert.equal(termMod.invertMat4(new Float32Array(16)), null, "invertMat4 must return null on singular zero matrix");

  // Numerically verify ray-sphere unprojection hits surface point (lat=38, lng=110) within < 1e-4
  const camPos = termMod.extractCameraPosFromInvMat4(inv, null);
  const tLat = 38 * Math.PI / 180;
  const tLng = 110 * Math.PI / 180;
  const pt = [Math.sin(tLng) * Math.cos(tLat), Math.sin(tLat), Math.cos(tLng) * Math.cos(tLat)];
  const mulV4 = (m, v) => [
    m[0] * v[0] + m[4] * v[1] + m[8] * v[2] + m[12] * v[3],
    m[1] * v[0] + m[5] * v[1] + m[9] * v[2] + m[13] * v[3],
    m[2] * v[0] + m[6] * v[1] + m[10] * v[2] + m[14] * v[3],
    m[3] * v[0] + m[7] * v[1] + m[11] * v[2] + m[15] * v[3],
  ];
  const clip = mulV4(mat, [...pt, 1]);
  const mid = mulV4(inv, [clip[0] / clip[3], clip[1] / clip[3], 0, 1]);
  let dx = mid[0] / mid[3] - camPos[0];
  let dy = mid[1] / mid[3] - camPos[1];
  let dz = mid[2] / mid[3] - camPos[2];
  const dl = Math.hypot(dx, dy, dz);
  dx /= dl; dy /= dl; dz /= dl;
  const tClosest = -(camPos[0] * dx + camPos[1] * dy + camPos[2] * dz);
  const b2 = (camPos[0] + dx * tClosest) ** 2 + (camPos[1] + dy * tClosest) ** 2 + (camPos[2] + dz * tClosest) ** 2;
  const tHit = tClosest - Math.sqrt(Math.max(0, 1 - b2));
  const hitErr = Math.hypot(camPos[0] + dx * tHit - pt[0], camPos[1] + dy * tHit - pt[1], camPos[2] + dz * tHit - pt[2]);
  assert.ok(hitErr < 1e-4, `Analytical ray-sphere hit error too large: ${hitErr}`);

  // Terminator analytical 1-triangle fast path & 0.05° dirty-check
  let termRepaints = 0;
  const tMap = { getZoom: () => 2.2, triggerRepaint() { termRepaints += 1; } };
  const tGl = createFullWebGl2Mock();
  const tLayer = termMod.createSphericalTerminatorLayer("t_perf");
  tLayer.onAdd(tMap, tGl.gl);
  assert.equal(tLayer.isReady(), true);

  assert.equal(tLayer.updateSolar({ subsolarLat: 15.0, subsolarLng: -40.0, visible: true, isVectorMode: true }), true);
  assert.equal(termRepaints, 1);
  for (let i = 0; i < 15; i += 1) {
    assert.equal(tLayer.updateSolar({ subsolarLat: 15.01, subsolarLng: -40.02, visible: true, isVectorMode: true }), false);
  }
  assert.equal(termRepaints, 1, "Sub-0.05° solar drift must not triggerRepaint");
  assert.equal(tLayer.updateSolar({ subsolarLat: 15.0, subsolarLng: -40.2, visible: true, isVectorMode: true }), true);
  assert.equal(termRepaints, 2);

  tLayer.render(tGl.gl, { defaultProjectionData: { mainMatrix: mat, clippingPlane: new Float32Array([0, 0, 1, -0.3]), projectionTransition: 1.0 } });
  assert.equal(tLayer.getStats().lastMode, "analytical_ray");
  assert.equal(tLayer.getStats().analyticalDraws, 1);
  assert.equal(tGl.state.drawArraysCalls.length, 1);
  assert.equal(tGl.state.drawArraysCalls[0].count, 3, "Terminator analytical pass must draw 1 triangle (3 vertices)");
  assert.equal(tGl.state.drawElementsCalls.length, 0);

  // Fallback on singular matrix enables CW front-face culling & restores gl.BACK
  tLayer.render(tGl.gl, { defaultProjectionData: { mainMatrix: new Float32Array(16), clippingPlane: new Float32Array([0, 0, 1, -0.3]), projectionTransition: 1.0 } });
  assert.equal(tLayer.getStats().lastMode, "fallback_mesh");
  assert.deepEqual(tGl.state.cullFaceCalls, [tGl.gl.FRONT, tGl.gl.BACK]);

  // Atmosphere analytical 1-triangle fast path & 0.05° dirty-check
  let atmoRepaints = 0;
  const aMap = { getZoom: () => 2.2, triggerRepaint() { atmoRepaints += 1; } };
  const aGl = createFullWebGl2Mock();
  const aLayer = atmoMod.createGlobeAtmosphereLayer("a_perf");
  aLayer.onAdd(aMap, aGl.gl);
  assert.equal(aLayer.updateAtmosphere({ subsolarLat: 15.0, subsolarLng: -40.0, visible: true, intensity: 1.0 }), true);
  for (let i = 0; i < 10; i += 1) {
    assert.equal(aLayer.updateAtmosphere({ subsolarLat: 15.02, subsolarLng: -40.01, visible: true, intensity: 1.0 }), false);
  }
  assert.equal(atmoRepaints, 1);
  aLayer.render(aGl.gl, { defaultProjectionData: { mainMatrix: mat, clippingPlane: new Float32Array([0, 0, 1, -0.3]), projectionTransition: 1.0 } });
  assert.equal(aLayer.getStats().lastMode, "analytical_ray");
  assert.equal(aGl.state.drawArraysCalls.length, 1);
  assert.equal(aGl.state.drawArraysCalls[0].count, 3, "Atmosphere analytical pass must draw 1 triangle (3 vertices)");
  assert.equal(aGl.state.blendFuncCalls.length, 0);
  assert.deepEqual(aGl.state.blendSeparateCalls[0], [aGl.gl.ONE, aGl.gl.ONE_MINUS_SRC_ALPHA, aGl.gl.ONE, aGl.gl.ONE_MINUS_SRC_ALPHA]);

  tLayer.onRemove(tMap, tGl.gl);
  aLayer.onRemove(aMap, aGl.gl);
});

// 3. Fog of War: 256×128 prebaked SDF + 256×256 seamless cloud noise + 2-triangle globe pass + city viewport culling
runTest("3. map-fog-of-war-gl: 256x128 prebaked SDF, seamless cloud texture, 0 re-bakes during zoom & city culling", () => {
  const samplePlaces = [
    { place_id: "home", lat: 47.3769, lng: 8.5417, fog_state: "home", indoor_space_id: "s1" },
    { place_id: "near", lat: 47.381, lng: 8.55, fog_state: "visited" },
  ];
  for (let i = 0; i < 36; i += 1) {
    samplePlaces.push({ place_id: `far_${i}`, lat: -30 + (i % 12) * 5, lng: -120 + i * 6, fog_state: "visited" });
  }
  const state = {
    showFog: true,
    world: { world_familiarity: "mostly_known", discovered_place_ids: samplePlaces.map((p) => p.place_id) },
    scene_snapshot: { place_id: "home", latitude: 47.3769, longitude: 8.5417 },
    places: samplePlaces,
  };
  const payload = fogMod.buildFogUniformPayload(state);
  assert.equal(payload.litCount, 38);

  // Verify 256×128 spherical SDF texture values at cleared point vs antipode
  const sdf = fogMod.bakeSphericalFogSdfTexture(payload.centers, payload.radiiKm, payload.litCount);
  assert.equal(sdf.width, 256);
  assert.equal(sdf.height, 128);
  assert.equal(sdf.data.length, 256 * 128 * 4);
  const homeX = Math.floor(((8.5417 / 360) + 0.5) * 256);
  const homeY = Math.floor(((47.3769 / 180) + 0.5) * 128);
  const homeOff = (homeY * 256 + homeX) * 4;
  assert.ok(sdf.data[homeOff + 1] < 120, `Home texel close-range SDF should be near clearing, got G=${sdf.data[homeOff + 1]}`);
  const antiX = Math.floor(((-171.4583 / 360) + 0.5) * 256);
  const antiY = Math.floor(((-47.3769 / 180) + 0.5) * 128);
  const antiOff = (antiY * 256 + antiX) * 4;
  assert.ok(sdf.data[antiOff] > 200, `Antipodal unexplored ocean must be deep fog, got R=${sdf.data[antiOff]}`);

  // Verify 256×256 seamless cloud texture wrap continuity & singleton caching
  const c1 = fogMod.bakeSeamlessCloudNoiseTexture(256);
  const c2 = fogMod.bakeSeamlessCloudNoiseTexture(256);
  assert.equal(c1.data, c2.data, "Cloud texture must reuse singleton data buffer");
  let maxSeamDiff = 0;
  for (let y = 0; y < 256; y += 1) {
    const left = c1.data[(y * 256) * 4];
    const right = c1.data[(y * 256 + 255) * 4];
    maxSeamDiff = Math.max(maxSeamDiff, Math.abs(left - right));
  }
  assert.ok(maxSeamDiff < 40, `Seamless periodic cloud texture seam jump too large: ${maxSeamDiff}`);

  // Verify city viewport culling reduces 38 global places -> 2 local places
  const culled = fogMod.cullLitPlacesToBounds(payload.litItems, { west: 8.45, east: 8.65, south: 47.32, north: 47.44 }, { padKm: 6.0 });
  assert.equal(culled.count, 2, `Expected 2 local places after culling 38 global places, got ${culled.count}`);

  // Runtime WebGL2 test: Globe pass uses 2-triangle analytical ray-sphere + 1 SDF bake across 10 zoom frames
  let zoom = 2.2;
  let fogRepaints = 0;
  const fMap = {
    getZoom: () => zoom,
    getBounds: () => ({ getWest: () => 8.45, getEast: () => 8.65, getSouth: () => 47.32, getNorth: () => 47.44 }),
    areTilesLoaded: () => false,
    on() {}, off() {},
    triggerRepaint() { fogRepaints += 1; },
  };
  const fGl = createFullWebGl2Mock();
  const fLayer = fogMod.createFogOfWarCustomLayer("fog_perf");
  fLayer.onAdd(fMap, fGl.gl);
  fLayer.updateFog(state, { isDarkMap: false, liteMode: true });
  // Identical state update must be a no-op (0 extra triggerRepaint)
  const rpAfterFirst = fogRepaints;
  fLayer.updateFog(state, { isDarkMap: false, liteMode: true });
  assert.equal(fogRepaints, rpAfterFirst, "Identical updateFog() must not trigger extra repaint");

  const mat = buildRealisticGlobeViewProjMatrix();
  for (let i = 0; i < 10; i += 1) {
    zoom = 1.8 + i * 0.4;
    fLayer.render(fGl.gl, { defaultProjectionData: { mainMatrix: mat, clippingPlane: new Float32Array([0, 0, 1, -0.3]), projectionTransition: 1.0 } });
  }
  const fStats = fLayer.getStats();
  assert.equal(fStats.hasTexSupport, true);
  assert.equal(fStats.sdfBakeCount, 1, `SDF texture must bake ONLY ONCE across 10 zoom frames, got ${fStats.sdfBakeCount}`);
  assert.equal(fStats.analyticalGlobeDraws, 10);
  assert.equal(fStats.fallbackGlobeDraws, 0);
  assert.equal(fGl.state.drawElementsCalls[0].count, 6, "Globe analytical fog pass must draw 2 triangles (6 indices)");
  assert.equal(fGl.state.uniforms.get("u_useSdfTex"), 1.0);
  assert.equal(fGl.state.uniforms.get("u_useNoiseTex"), 1.0);
  assert.equal(fGl.state.uniforms.get("u_litCount"), 0, "Globe SDF pass must pass u_litCount=0 (zero 48-iteration loop)");

  // City pass (z=14.5): switches to viewport-culled local count (2) + keeps prebaked cloud texture
  zoom = 14.5;
  fLayer.render(fGl.gl, { defaultProjectionData: { mainMatrix: mat, projectionTransition: 0.0 } });
  assert.equal(fGl.state.uniforms.get("u_useSdfTex"), 0.0);
  assert.equal(fGl.state.uniforms.get("u_useNoiseTex"), 1.0);
  assert.equal(fGl.state.uniforms.get("u_litCount"), 2, "City pass must upload only viewport-culled local places (2)");
  assert.equal(fLayer.getStats().sdfBakeCount, 1, "City pass must never trigger SDF re-bake");

  fLayer.onRemove(fMap, fGl.gl);
});

// 4. Constitutional caps & hygiene on all 4 shader & starfield modules
runTest("4. Shader module hygiene: all 4 JS files pass node --check, <= 1,200 lines & 0 gl.blendFunc(", () => {
  const owned = [
    "celestial-starfield.js",
    "map-globe-terminator-gl.js",
    "map-globe-atmosphere-gl.js",
    "map-fog-of-war-gl.js",
  ];
  for (const name of owned) {
    const fp = path.join(JS_DIR, name);
    execFileSync(process.execPath, ["--check", fp], { stdio: "pipe" });
    const src = fs.readFileSync(fp, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${name} exceeds 1,200 lines (${lines})`);
    assert.ok(!/\bgl\.blendFunc\s*\(/.test(src), `${name} must never use alpha-corrupting gl.blendFunc()`);
    assert.ok(!/\blocalStorage\b/.test(src), `${name} must never touch bare localStorage`);
  }
});

console.log(`\nResult: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

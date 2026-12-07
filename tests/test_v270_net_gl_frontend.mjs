/**
 * Comprehensive v2.7.0 Branch 1 Frontend Unit Tests:
 * 1. #14 WebGL2 3D Arcs RTE Float64 Matrix Shift + Analytical Derivative Tangent (ZERO apex 90° sawtooth!)
 *    + Layer Stack Order (mc-3d-parabolic-arcs at VERY END, mc-measure-* hidden when inactive).
 * 2. #5 Silky Coordinated Dice (🎲) & Space Flight (single 2400ms flight via cinematicCam, ZERO double-flight).
 * 3. #7 & #8 Exact Great-Circle/Road Avatar Tracking (ZERO naive linear lerp) + Aerial Framing During Long Flights.
 * 4. #1-#4 mcbridge:// Concurrency Semaphore (max 3), AbortController & Bridge Timeouts, & Offline Polling In-Flight Guard.
 * 5. #11-FE Sandboxed Iframe Photo Pin data_url Hydration (photo-pin-hydrator.js) & Graceful onerror Fallback.
 * 6. #17-MapGL Live Owner-Private User Travel Trail, Slate-Cyan Flight Arc & Mode Pill (Strictly Stripped in Group Scope).
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PAGE_DIR = path.resolve(__dirname, "..", "pages", "陪伴地图");

const arcsMod = await import(new URL("../pages/陪伴地图/js/map-3d-arcs-layer.js", import.meta.url));
const camMod = await import(new URL("../pages/陪伴地图/js/map-cinematic-camera.js", import.meta.url));
const toolsMod = await import(new URL("../pages/陪伴地图/js/map-earth-tools.js", import.meta.url));
const apiMod = await import(new URL("../pages/陪伴地图/js/api-client.js", import.meta.url));
const mgrMod = await import(new URL("../pages/陪伴地图/js/map-engine-manager.js", import.meta.url));
const hydratorMod = await import(new URL("../pages/陪伴地图/js/photo-pin-hydrator.js", import.meta.url));
const offlineUiMod = await import(new URL("../pages/陪伴地图/offline-packs-ui.js", import.meta.url));
const standaloneMod = await import(new URL("../pages/陪伴地图/js/standalone-fullscreen.js", import.meta.url));
const customArtMod = await import(new URL("../pages/陪伴地图/js/scene-custom-art-popover.js", import.meta.url));

let passed = 0;
async function test(name, fn) {
  await fn();
  passed += 1;
  console.log(`  PASS  ${name}`);
}

// 1. #14 RTE Float64 Matrix Shift + Analytical Apex Derivative Smoothness (148m Short City Arc)
await test("#14 RTE Float64 matrix shift & analytical derivative eliminate apex sawtooth at t=0.5", () => {
  // Verify shiftMercatorMatrixRTE equals M * [ox + rx, oy + ry, mz, 1] in Float64
  const ox = 0.523727123456;
  const oy = 0.350154987654;
  // Perspective-like flat Mercator matrix (zoom ~16, ~533m altitude)
  const scale = 65536.0;
  const M = new Float64Array([
    scale, 0, 0, 0,
    0, -scale, 0, 0,
    0, 0, scale * 0.4, 0,
    -scale * ox, scale * oy, 0.25, 1.0,
  ]);
  const shifted = arcsMod.shiftMercatorMatrixRTE(M, ox, oy);
  const rx = 2.5e-6;
  const ry = -1.2e-6;
  const mz = 3.1e-6;
  // Reference Float64 multiplication with absolute coords
  const ax = ox + rx;
  const ay = oy + ry;
  const refX = M[0] * ax + M[4] * ay + M[8] * mz + M[12];
  const refY = M[1] * ax + M[5] * ay + M[9] * mz + M[13];
  // RTE Float32 GPU multiplication
  const gpuX = Math.fround(shifted[0] * Math.fround(rx) + shifted[4] * Math.fround(ry) + shifted[8] * Math.fround(mz) + shifted[12]);
  const gpuY = Math.fround(shifted[1] * Math.fround(rx) + shifted[5] * Math.fround(ry) + shifted[9] * Math.fround(mz) + shifted[13]);
  assert.ok(Math.abs(gpuX - refX) < 1e-5, `RTE X error too large: ${Math.abs(gpuX - refX)}`);
  assert.ok(Math.abs(gpuY - refY) < 1e-5, `RTE Y error too large: ${Math.abs(gpuY - refY)}`);

  // 148m short Zurich city arc + intercontinental distance arc in the SAME mesh
  const mesh = arcsMod.buildParabolicArcMesh([
    { fromLat: 47.3769, fromLng: 8.5417, toLat: 47.3765, toLng: 8.5436, mode: "walk" },
    { fromLat: 30.5728, fromLng: 104.0668, toLat: 47.3765, toLng: 8.5436, mode: "flight", isDistanceArc: true },
  ]);
  assert.equal(mesh.arcCount, 2);
  assert.ok(Array.isArray(mesh.mercOrigin) && mesh.mercOrigin.length === 2);

  // Origin MUST anchor on local Zurich city arc (sub-millimeter Float32 relPos!)
  const [cMidX, cMidY] = arcsMod.lngLatToMercator01(8.54265, 47.3767);
  assert.ok(Math.abs(mesh.mercOrigin[0] - cMidX) < 1e-5, "RTE origin must anchor on local city arc");
  assert.ok(Math.abs(mesh.mercOrigin[1] - cMidY) < 1e-5, "RTE origin Y must anchor on local city arc");

  // Simulate GPU Float32 analytical quotient-rule tangent across apex nodes i=46..50 (t=0.479..0.521)
  const S = arcsMod.ARC_VERTEX_STRIDE_FLOATS;
  const citySegs = 96;
  const longSegs = 128;
  // Pass 0 (shadow) emits citySegs*6 + longSegs*6; Pass 1 (elevated arch) starts right after
  const cityArchBaseVert = (citySegs + longSegs) * 6;
  const cosLat = Math.cos((47.3767 * Math.PI) / 180);
  const m2z = (elev) => Math.fround(elev / (2 * Math.PI * 6371008.8 * cosLat));
  const shiftedCity = arcsMod.shiftMercatorMatrixRTE(
    new Float64Array([
      scale, 0, 0, 0,
      0, -scale * 0.5, scale * 0.866, 0,
      0, -scale * 0.866, -scale * 0.5, 0,
      -scale * mesh.mercOrigin[0], scale * 0.5 * mesh.mercOrigin[1], scale * 0.866 * mesh.mercOrigin[1], 1.0,
    ]),
    mesh.mercOrigin[0],
    mesh.mercOrigin[1]
  );

  const mulMat4 = (mat, vx, vy, vz, vw) => [
    Math.fround(mat[0] * vx + mat[4] * vy + mat[8] * vz + mat[12] * vw),
    Math.fround(mat[1] * vx + mat[5] * vy + mat[9] * vz + mat[13] * vw),
    Math.fround(mat[2] * vx + mat[6] * vy + mat[10] * vz + mat[14] * vw),
    Math.fround(mat[3] * vx + mat[7] * vy + mat[11] * vz + mat[15] * vw),
  ];

  const anglesDeg = [];
  for (let nodeIdx = 46; nodeIdx <= 50; nodeIdx += 1) {
    // Vertex 0 of segment nodeIdx carries node nodeIdx attributes
    const vBase = (cityArchBaseVert + nodeIdx * 6) * S;
    const relX = mesh.vertices[vBase + 0];
    const relY = mesh.vertices[vBase + 1];
    const baseZ = mesh.vertices[vBase + 2];
    const tanX = mesh.vertices[vBase + 3];
    const tanY = mesh.vertices[vBase + 4];
    const tanZ = mesh.vertices[vBase + 5];
    const peakM = mesh.vertices[vBase + 6];
    const lift = mesh.vertices[vBase + 7];
    const liftDeriv = mesh.vertices[vBase + 8];

    assert.ok(Math.abs(relX) < 1e-5 && Math.abs(relY) < 1e-5, `Expected sub-mm relPos, got (${relX}, ${relY})`);
    if (nodeIdx === 48) {
      assert.ok(Math.abs(liftDeriv) < 1e-6, `Apex (i=48, t=0.5) liftDeriv must be 0, got ${liftDeriv}`);
    }

    const elev = Math.fround(baseZ + peakM * lift);
    const dElev = Math.fround(tanZ + peakM * liftDeriv);
    const clip = mulMat4(shiftedCity, relX, relY, m2z(elev), 1.0);
    const dClip = mulMat4(shiftedCity, tanX, tanY, m2z(dElev), 0.0);
    const invW2 = 1.0 / (clip[3] * clip[3]);
    const dNdcX = (dClip[0] * clip[3] - clip[0] * dClip[3]) * invW2;
    const dNdcY = (dClip[1] * clip[3] - clip[1] * dClip[3]) * invW2;
    const len = Math.hypot(dNdcX, dNdcY);
    assert.ok(len > 1e-6, `Analytical screen tangent collapsed at node ${nodeIdx}`);
    anglesDeg.push((Math.atan2(dNdcY, dNdcX) * 180) / Math.PI);
  }

  for (let k = 1; k < anglesDeg.length; k += 1) {
    const delta = Math.abs(anglesDeg[k] - anglesDeg[k - 1]);
    assert.ok(delta < 4.5, `Apex tangent jump between adjacent vertices must be smooth (<4.5°), got ${delta.toFixed(2)}°`);
  }

  // Shader invariants: RTE + analytical quotient rule + ZERO a_nextPos
  const vs = arcsMod.buildArcVertexShader({ define: "#define GLOBE", vertexShaderPrelude: "" });
  assert.ok(vs.includes("in vec3 a_relPos;"), "VS must use RTE a_relPos");
  assert.ok(vs.includes("in vec3 a_tanDir;"), "VS must use analytical a_tanDir");
  assert.ok(!vs.includes("a_nextPos"), "VS must NOT use finite-difference a_nextPos");
  assert.ok(vs.includes("u_shifted_flat_matrix"), "VS must use CPU Float64-shifted flat matrix");
  assert.ok(vs.includes("u_mercOrigin"), "VS must use u_mercOrigin for Globe projection");
  assert.ok(vs.includes("(dClip.xy * clipCurr.w - clipCurr.xy * dClip.w)"), "VS must apply analytical quotient rule");

  // Layer order: mc-3d-parabolic-arcs (and v3.2.0 mc-3d-transit-vehicles atop it) at VERY END after mc-measure-dots
  const topIds = toolsMod.TOP_COMPANION_OVERLAY_LAYER_IDS;
  const arcsIdx = topIds.indexOf("mc-3d-parabolic-arcs");
  assert.ok(arcsIdx >= topIds.length - 2 && arcsIdx >= 0, "mc-3d-parabolic-arcs MUST sit at top of TOP_COMPANION_OVERLAY_LAYER_IDS");
  assert.ok(topIds.indexOf("mc-measure-dots") < arcsIdx);

  const visMap = new Map();
  const mockMap = {
    getSource: () => ({ setData() {} }),
    getLayer: (id) => ({ id }),
    setLayoutProperty: (id, k, v) => visMap.set(`${id}:${k}`, v),
  };
  toolsMod.syncMeasureVectorSources(mockMap, [], false, () => []);
  for (const lid of ["mc-measure-area", "mc-measure-stroke", "mc-measure-cursor-stroke", "mc-measure-dots"]) {
    assert.equal(visMap.get(`${lid}:visibility`), "none", `${lid} must be hidden when measureActive is false`);
  }
});

// 2. #5 Silky Coordinated Dice (🎲) & Space Flight (2400ms, ZERO double-flight)
await test("#5 Dice flyToRandomWonder & flyToSpace use single 2400ms cinematicCam.flyTo (zero double-flight)", () => {
  const flyCalls = [];
  const rawMlMap = {
    getCenter: () => ({ lat: 35.6762, lng: 139.6503 }),
    getZoom: () => 14,
    getMaxZoom: () => 19,
    getMinZoom: () => 1.3,
    flyTo: (opts) => flyCalls.push(opts),
  };
  const mgr = new mgrMod.MapEngineManager({}, { onToast() {} });
  mgr.mlMap = rawMlMap;
  mgr.activeTier = "tier1_maplibre";
  mgr.state = { config: { lite_performance_mode: false }, scene_snapshot: { latitude: 35.67, longitude: 139.65 } };
  mgr._hydrateKnowledgeCardWiki = () => {};

  mgr.flyToRandomWonder();
  assert.equal(flyCalls.length, 1, "flyToRandomWonder MUST fire exactly 1 flight (zero double-flight)");
  assert.equal(flyCalls[0].duration, 2400, "Dice flight duration must be capped at 2400ms");
  assert.equal(flyCalls[0].curve, 1.65);
  assert.equal(flyCalls[0].speed, 0.85);

  mgr.flyToSpace();
  assert.equal(flyCalls.length, 2);
  assert.equal(flyCalls[1].duration, 2400, "flyToSpace duration must be capped at 2400ms");
  assert.equal(flyCalls[1].zoom, 1.55);
});

// 3. #7 & #8 Exact Great-Circle Avatar Tracking & Aerial Framing During Long Flights
await test("#7 & #8 Exact great-circle marker coord parity & aerial framing during long-haul flight", () => {
  const snap = {
    role_name: "旅伴",
    place_name: "银座老咖啡馆",
    latitude: 44.5167,
    longitude: 131.0333,
    transit: {
      mode: "flight",
      from_place_id: "tokyo:cafe",
      to_place_id: "zurich:apartment",
      to_place_name: "苏黎世湖畔公寓",
      distance_km: 9580,
      progress: 0.135,
      current_lat: 44.5167,
      current_lng: 131.0333,
      journey_progress_label: "航班前往 苏黎世湖畔公寓 · 14%",
    },
  };
  const coords = camMod.resolveCompanionCoords(snap);
  assert.deepEqual(coords, { lat: 44.5167, lng: 131.0333, isTransit: true });

  const frame = camMod.resolveCompanionFraming(snap, { defaultZoom: 14.2, isSwoop: true });
  assert.equal(frame.isLongHaul, true);
  assert.equal(frame.zoom, 5.8);
  assert.equal(frame.pitch, 28);
  assert.ok(frame.label.includes("苏黎世"), `Expected destination label, got ${frame.label}`);
  assert.ok(!frame.label.includes("银座"), "Toast label must NOT show stale departure place during flight");

  // Verify swoop executes aerial zoom=5.8, pitch=28 and toasts destination
  const swoopCalls = [];
  const toasts = [];
  const cam = new camMod.CinematicCameraController({
    getMap: () => ({
      getCenter: () => ({ lat: 44.5167, lng: 131.0333 }),
      getZoom: () => 14.5,
      getMaxZoom: () => 19,
      getMinZoom: () => 1.3,
      flyTo: (o) => swoopCalls.push(o),
    }),
    getState: () => ({ config: { lite_performance_mode: false } }),
    onToast: (m) => toasts.push(m),
  });
  cam.cinematicCompanionSwoop({
    lat: coords.lat,
    lng: coords.lng,
    roleName: snap.role_name,
    placeName: frame.label,
    isLongHaulTransit: frame.isLongHaul,
    targetZoom: frame.zoom,
    targetPitch: frame.pitch,
  });
  assert.equal(swoopCalls.length, 1);
  assert.equal(swoopCalls[0].zoom, 5.8);
  assert.equal(swoopCalls[0].pitch, 28);
  assert.ok(toasts[0].includes("苏黎世"), `Expected transit destination in swoop toast: ${toasts[0]}`);

  // Static audit: ZERO naive linear lerp left in map-engine-manager.js or map-tier0-canvas.js
  for (const rel of ["js/map-engine-manager.js", "js/map-tier0-canvas.js"]) {
    const src = fs.readFileSync(path.join(PAGE_DIR, rel), "utf8");
    assert.ok(!src.includes("fromP.lat + (toP.lat - fromP.lat) * t"), `Naive linear lerp still present in ${rel}`);
  }
});

// 4. #1-#4 mcbridge:// Concurrency Semaphore, AbortController & Bridge Timeouts, Offline Poll Guard
await test("#1-#4 mcbridge semaphore raised to 16 (batched bridge), apiClient enforces AbortController & bridge timeouts", async () => {
  assert.equal(mgrMod.MAX_BRIDGE_CONCURRENT, 16);
  const sem = apiMod.createConcurrencySemaphore(3);
  let active = 0;
  let peak = 0;
  const tasks = Array.from({ length: 12 }, (_, idx) =>
    sem.run(async () => {
      active += 1;
      peak = Math.max(peak, active);
      await new Promise((r) => setTimeout(r, 12));
      active -= 1;
      return idx;
    })
  );
  const res = await Promise.all(tasks);
  assert.equal(res.length, 12);
  assert.equal(peak, 3, `Expected max 3 concurrent mcbridge slots, observed ${peak}`);

  // Timeout classification: 10s tiles/styles, 15s default
  assert.equal(apiMod.resolveRequestTimeoutMs("tile-style/muji_paper"), 10000);
  assert.equal(apiMod.resolveRequestTimeoutMs("tiles-b64/osm/1/0/0"), 10000);
  assert.equal(apiMod.resolveRequestTimeoutMs("tile-proxy-b64"), 10000);
  assert.equal(apiMod.resolveRequestTimeoutMs("settings/update"), 15000);

  // AbortController timeout on hung standalone fetch()
  const origFetch = globalThis.fetch;
  const origWin = globalThis.window;
  try {
    delete globalThis.window;
    let sawSignal = false;
    let aborted = false;
    globalThis.fetch = (_url, init) =>
      new Promise((_resolve, reject) => {
        sawSignal = Boolean(init?.signal);
        init?.signal?.addEventListener("abort", () => {
          aborted = true;
          const err = new Error("Aborted");
          err.name = "AbortError";
          reject(err);
        });
      });
    const client = new apiMod.MapCompanionApiClient();
    await assert.rejects(() => client.get("offline/cities", { q: "东京" }, { timeoutMs: 60 }), /超时/);
    assert.equal(sawSignal, true, "fetch must receive AbortController.signal");
    assert.equal(aborted, true, "AbortController must abort hung fetch");

    // Promise.race timeout on hung bridge.apiPost
    globalThis.window = {
      location: { search: "" },
      AstrBotPluginPage: {
        apiGet: () => new Promise(() => {}),
        apiPost: () => new Promise(() => {}),
      },
    };
    const bridgeClient = new apiMod.MapCompanionApiClient();
    await assert.rejects(() => bridgeClient.post("settings/update", {}, { timeoutMs: 60 }), /超时/);
  } finally {
    globalThis.fetch = origFetch;
    if (origWin === undefined) delete globalThis.window;
    else globalThis.window = origWin;
  }

  // OfflinePacksUiController.refresh() in-flight guard prevents overlapping polls
  const origGetOffline = apiMod.apiClient.getOfflinePacks;
  let calls = 0;
  let releaseFetch;
  apiMod.apiClient.getOfflinePacks = () => {
    calls += 1;
    return new Promise((r) => { releaseFetch = () => r(null); });
  };
  try {
    const uiCtrl = new offlineUiMod.OfflinePacksUiController({}, null);
    const p1 = uiCtrl.refresh();
    const p2 = uiCtrl.refresh();
    assert.equal(calls, 1, "Overlapping refresh() during active poll MUST be ignored");
    releaseFetch();
    await Promise.all([p1, p2]);
  } finally {
    apiMod.apiClient.getOfflinePacks = origGetOffline;
  }
});

// 5. #11-FE photo-pin-hydrator.js Sandboxed Iframe data_url Hydration & onerror Fallback
await test("#11-FE photo-pin-hydrator hydrates sandboxed iframe photo_pins & suppresses broken foreign refs", async () => {
  hydratorMod.clearPhotoHydratorCache();
  assert.equal(hydratorMod.isUnservableForeignArtifactRef("/artifacts/imgart_abc123.webp"), true);
  assert.equal(hydratorMod.extractPhotoKey({ thumb_ref: "./api/photos/image/ph_001.webp" }), "ph_001.webp");

  const fakeApi = {
    isDashboardHost: true,
    listUnifiedPhotos: async () => ({
      photos: [{ pin_id: "pin_1", photo_key: "ph_001.webp", data_url: "data:image/webp;base64,AAA" }],
    }),
    getPhotoPinData: async (key) => (key === "ph_002.png" ? { data_url: "data:image/png;base64,BBB" } : null),
  };

  // Before hydration in sandbox: relative & foreign paths return ""
  assert.equal(hydratorMod.resolvePhotoSrc({ pin_id: "pin_1", thumb_ref: "./api/photos/image/ph_001.webp" }, fakeApi), "");
  assert.equal(hydratorMod.resolvePhotoSrc({ pin_id: "pin_bad", thumb_ref: "/artifacts/imgart_dead.webp" }, { isDashboardHost: false }), "");

  let patchedState = null;
  const fakeStore = {
    state: {
      world: { role_id: "r1", world_id: "w1" },
      photo_pins: [
        { pin_id: "pin_1", thumb_ref: "./api/photos/image/ph_001.webp" },
        { pin_id: "pin_2", thumb_ref: "./api/photos/image/ph_002.png" },
      ],
    },
    set(patch, reason) {
      patchedState = { patch, reason };
      Object.assign(this.state, patch);
    },
  };

  const summary = await hydratorMod.hydratePhotoPins(fakeApi, fakeStore);
  assert.equal(summary.hydrated, 2);
  assert.equal(patchedState.reason, "photo_pins_hydrated");
  assert.equal(fakeStore.state.photo_pins[0].data_url, "data:image/webp;base64,AAA");
  assert.equal(fakeStore.state.photo_pins[1].data_url, "data:image/png;base64,BBB");
  assert.equal(hydratorMod.resolvePhotoSrc(fakeStore.state.photo_pins[0], fakeApi), "data:image/webp;base64,AAA");

  // onerror fallback replaces broken image cleanly
  const listeners = {};
  const fakeImg = { style: {}, addEventListener: (ev, fn) => { listeners[ev] = fn; } };
  const classes = new Set();
  const fakeWrap = { classList: { add: (c) => classes.add(c), contains: (c) => classes.has(c) }, appendChild() {} };
  hydratorMod.attachPhotoPinErrorFallback(fakeImg, fakeWrap, { pin_id: "pin_x" });
  await listeners.error();
  assert.equal(classes.has("is-photo-fallback"), true);
  assert.equal(fakeImg.style.display, "none");
});

// 6. #17-MapGL Live Owner-Private User Travel Trail, Slate-Cyan Flight Arc & Mode Pill
await test("#17-MapGL renders owner-private user flight arc, commute trail & pill while stripping in group scope", () => {
  const sources = new Map();
  const vis = new Map();
  const mockMap = {
    getSource: (id) => ({ setData: (d) => sources.set(id, d) }),
    getLayer: (id) => ({ id }),
    setLayoutProperty: (id, k, v) => vis.set(`${id}:${k}`, v),
    setPaintProperty() {},
  };
  let receivedArcs = [];
  const mockArcsLayer = { setArcs: (a) => { receivedArcs = a; } };

  const privateState = {
    scope: "private",
    showTrails: true,
    places: [],
    edges: [],
    scene_snapshot: {},
    user_device_context: {
      scope_kind: "private",
      travel: {
        current_phase: "in_flight",
        mode: "flight",
        trip_plan: { mode: "flight", dest_city: "苏黎世", status: "in_transit" },
        flight_arc: { from_lat: 30.5785, from_lng: 103.9471, to_lat: 47.4647, to_lng: 8.5492, dest_city: "苏黎世" },
        user_trail: [[30.5728, 104.0668], [30.5755, 104.0010], [30.5785, 103.9471]],
      },
    },
  };

  camMod.syncRouteLineModeAnd3dArcs(mockMap, mockArcsLayer, privateState, { routeLineMode: "arc_3d" });
  assert.equal(receivedArcs.length, 1);
  assert.equal(receivedArcs[0].isUserArc, true);
  assert.equal(sources.get("mc-user-trail").features.length, 1);
  assert.equal(sources.get("mc-user-trail").features[0].geometry.coordinates.length, 3);
  assert.equal(vis.get("mc-user-trail-line:visibility"), "visible");
  assert.equal(camMod.formatUserTravelModePill(privateState), "✈️ 飞往苏黎世");

  // User arc color in buildParabolicArcMesh is serene slate-cyan (distinct from companion warm amber!)
  const userMesh = arcsMod.buildParabolicArcMesh(receivedArcs, { isDarkMap: true });
  const S = arcsMod.ARC_VERTEX_STRIDE_FLOATS;
  const colA = [userMesh.vertices[14], userMesh.vertices[15], userMesh.vertices[16]];
  assert.ok(colA[2] > colA[0], `Expected slate-cyan user arc (B > R), got RGB=${colA.map((v) => v.toFixed(2))}`);

  // Group scope MUST strictly strip user flight arc, commute trail, and travel pill!
  const groupState = { ...privateState, scope: "group" };
  camMod.syncRouteLineModeAnd3dArcs(mockMap, mockArcsLayer, groupState, { routeLineMode: "arc_3d" });
  assert.equal(receivedArcs.length, 0, "Group scope MUST strip user flight arc");
  assert.equal(sources.get("mc-user-trail").features.length, 0, "Group scope MUST strip user commute trail");
  assert.equal(vis.get("mc-user-trail-line:visibility"), "none");
  assert.equal(camMod.formatUserTravelModePill(groupState), "");
});

// 7. Persistent In-Place Marker Reconciliation (Zero Avatar Flash / Zero Pulse Ring Reset)
await test("mlRoleMarker, mlUserMarker & landmarks are reused in-place across repeated _syncMapLibreOverlays() calls", () => {
  class MiniEl {
    constructor(tag) {
      this.tagName = String(tag || "DIV").toUpperCase();
      this.className = "";
      this.title = "";
      this.dataset = {};
      this.style = {};
      this.attrs = {};
      this.children = [];
      this.parentElement = null;
      this.listeners = {};
      this._text = "";
      this._src = "";
      this.srcAssignCount = 0;
      this.complete = true;
      this.naturalWidth = 64;
    }
    get textContent() { return this._text; }
    set textContent(v) {
      this._text = String(v ?? "");
      for (const ch of this.children) ch.parentElement = null;
      this.children = [];
    }
    get src() { return this._src; }
    set src(v) { this._src = String(v ?? ""); this.srcAssignCount += 1; }
    getAttribute(k) { return k === "src" ? this._src : this.attrs[k]; }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    appendChild(ch) {
      if (ch.parentElement) ch.remove();
      ch.parentElement = this;
      this.children.push(ch);
      return ch;
    }
    insertBefore(ch, ref) {
      if (ch.parentElement) ch.remove();
      ch.parentElement = this;
      const idx = this.children.indexOf(ref);
      if (idx >= 0) this.children.splice(idx, 0, ch);
      else this.children.push(ch);
      return ch;
    }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
    }
    addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
    get classList() {
      const self = this;
      return {
        add(...cs) { const s = new Set(self.className.split(/\s+/).filter(Boolean)); cs.forEach((c) => s.add(c)); self.className = [...s].join(" "); },
        remove(...cs) { const s = new Set(self.className.split(/\s+/).filter(Boolean)); cs.forEach((c) => s.delete(c)); self.className = [...s].join(" "); },
        contains(c) { return self.className.split(/\s+/).includes(c); },
        toggle(c, force) {
          const has = this.contains(c);
          const want = force === undefined ? !has : Boolean(force);
          if (want) this.add(c); else this.remove(c);
          return want;
        },
      };
    }
    matches(sel) {
      if (sel.startsWith("img.")) return this.tagName === "IMG" && this.classList.contains(sel.slice(4));
      if (sel.startsWith(".")) return this.classList.contains(sel.slice(1));
      return false;
    }
    querySelector(sel) {
      for (const ch of this.children) {
        if (ch.matches(sel)) return ch;
        const deep = ch.querySelector(sel);
        if (deep) return deep;
      }
      return null;
    }
  }

  let createdMarkers = 0;
  let removedMarkers = 0;
  let lngLatCalls = 0;
  class FakeMarker {
    constructor(opts) {
      createdMarkers += 1;
      this._el = opts.element;
      this._ll = { lng: 0, lat: 0 };
    }
    getElement() { return this._el; }
    setLngLat([lng, lat]) { lngLatCalls += 1; this._ll = { lng, lat }; return this; }
    getLngLat() { return this._ll; }
    addTo() { return this; }
    remove() { removedMarkers += 1; }
  }

  const origDoc = globalThis.document;
  const origWin = globalThis.window;
  try {
    globalThis.document = { createElement: (t) => new MiniEl(t) };
    globalThis.window = { maplibregl: { Marker: FakeMarker } };

    const mockMap = {
      getSource: () => ({ setData() {} }),
      getLayer: () => null,
      getZoom: () => 14,
      moveLayer() {},
      setLayoutProperty() {},
      setPaintProperty() {},
    };
    const baseState = {
      scope: "private",
      showTrails: true,
      showFog: false,
      showPhotos: false,
      resolvedAvatarSrc: "data:image/png;base64,ROLE_A",
      resolvedUserAvatarSrc: "data:image/png;base64,USER_A",
      places: [
        { place_id: "zurich:home", name: "湖畔公寓", city: "苏黎世", lat: 47.3769, lng: 8.5417, fog_state: "visited", indoor_space_id: "apt_1" },
        { place_id: "zurich:cafe", name: "老城咖啡馆", city: "苏黎世", lat: 47.3720, lng: 8.5430, fog_state: "visited" },
      ],
      edges: [],
      scene_snapshot: {
        role_name: "旅伴",
        place_id: "zurich:home",
        place_name: "湖畔公寓",
        latitude: 47.3769,
        longitude: 8.5417,
        co_present: false,
      },
      user_live_context: {
        available: true,
        location: { available: true, lat: 47.375, lng: 8.540, city: "苏黎世", display_label: "苏黎世湖畔" },
      },
      user_device_context: {
        scope_kind: "private",
        travel: { current_phase: "commuting", mode: "rail", trip_plan: { mode: "rail", dest_city: "伯尔尼", status: "in_transit" } },
      },
      config: { user_avatar_mode: "auto_qq" },
    };

    const mgr = new mgrMod.MapEngineManager({}, {});
    mgr.mlMap = mockMap;
    mgr.mlReady = true;
    mgr.state = baseState;

    // 1st sync: mounts role, user, and 1 non-current landmark (3 markers total)
    mgr._syncMapLibreOverlays();
    assert.equal(createdMarkers, 3);
    assert.equal(removedMarkers, 0);
    const initialRoleEl = mgr.mlRoleMarker.getElement();
    const initialRoleImg = initialRoleEl.querySelector("img.mc-avatar-img");
    const initialUserEl = mgr.mlUserMarker.getElement();
    const initialUserImg = initialUserEl.querySelector("img.mc-user-pin-img");
    const initialLandmarkEl = mgr.mlLandmarkEntries[0].el;
    assert.equal(initialRoleImg.srcAssignCount, 1);
    assert.equal(initialUserImg.srcAssignCount, 1);
    const lngLatAfterFirst = lngLatCalls;

    // 2nd & 3rd repeated poll syncs with unchanged state: ZERO remove(), ZERO DOM creation, ZERO setLngLat, ZERO img.src reassignment!
    mgr._syncMapLibreOverlays();
    mgr._syncMapLibreOverlays();
    assert.equal(createdMarkers, 3, "Repeated identical polls MUST NOT recreate markers");
    assert.equal(removedMarkers, 0, "Repeated identical polls MUST NOT call marker.remove()");
    assert.equal(lngLatCalls, lngLatAfterFirst, "Unchanged coords MUST NOT call setLngLat()");
    assert.equal(mgr.mlRoleMarker.getElement(), initialRoleEl);
    assert.equal(mgr.mlUserMarker.getElement(), initialUserEl);
    assert.equal(mgr.mlLandmarkEntries[0].el, initialLandmarkEl);
    assert.equal(initialRoleImg.srcAssignCount, 1, "Role avatar img.src MUST NOT be reassigned when unchanged");
    assert.equal(initialUserImg.srcAssignCount, 1, "User avatar img.src MUST NOT be reassigned when unchanged");

    // 4th sync: coords & user avatar change -> STILL reuses DOM nodes in-place (0 remove!), preserves .mc-user-travel-pill!
    mgr.state = {
      ...baseState,
      resolvedUserAvatarSrc: "data:image/png;base64,USER_B",
      scene_snapshot: { ...baseState.scene_snapshot, latitude: 47.3785, longitude: 8.5450, place_name: "湖畔长椅" },
    };
    mgr._syncMapLibreOverlays();
    assert.equal(createdMarkers, 3, "In-place state update MUST NOT recreate markers");
    assert.equal(removedMarkers, 0, "In-place state update MUST NOT remove markers");
    assert.equal(mgr.mlRoleMarker.getElement(), initialRoleEl);
    assert.equal(mgr.mlUserMarker.getElement(), initialUserEl);
    assert.equal(initialRoleEl.querySelector(".mc-role-pin-pill").textContent, "湖畔长椅");
    assert.equal(initialUserEl.querySelector("img.mc-user-pin-img").src, "data:image/png;base64,USER_B");
    assert.equal(initialUserEl.querySelector(".mc-user-travel-pill").textContent, "🚄 前往伯尔尼");
    assert.equal(lngLatCalls, lngLatAfterFirst + 1, "Only moved role marker should call setLngLat()");
  } finally {
    if (origDoc === undefined) delete globalThis.document; else globalThis.document = origDoc;
    if (origWin === undefined) delete globalThis.window; else globalThis.window = origWin;
  }

  // Verify GPU compositing stability on outer pulse rings in CSS
  const mapViewsCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "map-views.css"), "utf8");
  assert.ok(mapViewsCss.includes("will-change: transform, opacity;"), "Pulse ring must promote GPU compositing layer");
  assert.ok(mapViewsCss.includes("translateZ(0)"), "Pulse ring keyframes must include translateZ(0)");
});

// 8. Compact Mobile Peek Sheet, NASA Black Marble Prefetch Maxzoom Guard & Elevated-City Terrain Arc Resync
await test("Mobile peek sheet eliminates double safe-area waste, prefetch skips nasa_black_marble z>8, terrain DEM triggers arc resync", async () => {
  const mobileCss = fs.readFileSync(path.join(PAGE_DIR, "css", "mobile-responsive.css"), "utf8");
  const peekMatch = mobileCss.match(/--mc-m-sheet-peek:\s*(\d+)px/);
  assert.ok(peekMatch, "mobile-responsive.css must define --mc-m-sheet-peek");
  const peekPx = Number(peekMatch[1]);
  assert.ok(peekPx >= 64 && peekPx <= 76, `Expected compact peek height 64-76px, got ${peekPx}px`);
  assert.ok(
    /:root\[data-embed="android"\]\s+\.mc-mobile-sheet\[data-snap="peek"\]\s*\{\s*height:\s*var\(--mc-m-sheet-peek,\s*70px\);/m.test(mobileCss),
    "Android embed peek sheet must NOT add double env(safe-area-inset-bottom)"
  );
  assert.ok(
    /:root\[data-embed="android"\]\s+\.mc-mobile-sheet\s*\{\s*padding-bottom:\s*0;/m.test(mobileCss),
    "Android embed sheet must zero out duplicate padding-bottom"
  );

  // Tile prefetcher skips nasa_black_marble when z > 8, allows z = 6
  const prefetched = [];
  const fakeApi = { prefetchTiles: (p) => { prefetched.push(p); return Promise.resolve(); } };
  const pf = standaloneMod.createTilePrefetcher({
    apiClient: fakeApi,
    getProvider: () => "nasa_black_marble",
    isEnabled: () => true,
    debounceMs: 5,
  });
  pf.trigger(47.3769, 8.5417, 14);
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(prefetched.length, 0, "nasa_black_marble prefetch MUST skip z=14 (> maxzoom 8)");
  pf.trigger(47.3769, 8.5417, 6);
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(prefetched.length, 1, "nasa_black_marble prefetch should still run at z=6");
  assert.equal(prefetched[0].z, 6);

  // Elevated-city terrain DEM load triggers 3D arc resync exactly once
  let arcSyncCalls = 0;
  let demLoaded = false;
  const mockArcs = { setArcs: () => { arcSyncCalls += 1; } };
  const mockMap = {
    isSourceLoaded: (id) => id === "world-terrain-dem" && demLoaded,
    getSource: () => ({ setData() {} }),
    getLayer: () => null,
    setLayoutProperty() {},
    setPaintProperty() {},
    queryTerrainElevation: () => (demLoaded ? 235 : 0),
  };
  const mgr = new mgrMod.MapEngineManager({}, {});
  mgr.mlMap = mockMap;
  mgr.mlReady = true;
  mgr.terrainEnabled = true;
  mgr._terrainMeshActive = true;
  mgr.arcs3dLayer = mockArcs;
  mgr.state = {
    scope: "private",
    showTrails: true,
    places: [
      { place_id: "p1", lat: 47.3769, lng: 8.5417 },
      { place_id: "p2", lat: 47.3720, lng: 8.5450 },
    ],
    edges: [{ from_place_id: "p1", to_place_id: "p2", mode: "walk" }],
    scene_snapshot: { latitude: 47.3769, longitude: 8.5417 },
  };
  assert.equal(mgr._maybeResyncTerrainArcs(mockMap), false, "Must wait until DEM is loaded");
  assert.equal(arcSyncCalls, 0);
  demLoaded = true;
  assert.equal(mgr._maybeResyncTerrainArcs(mockMap), true, "Must resync 3D arcs once DEM loads");
  assert.equal(arcSyncCalls, 1);
  assert.equal(mgr._maybeResyncTerrainArcs(mockMap), false, "Must NOT double-fire after first terrain arc resync");
  assert.equal(arcSyncCalls, 1);
});

// 9. Custom Scene Art Aspect Ratio Consistency & Persistence
await test("resolvePreferredSceneAspectRatio aligns highlighted button with actual art & persisted choice", () => {
  const fourByThreeStage = { clientWidth: 1000, clientHeight: 800 };
  // Actual displayed image is 16:9 and user hasn't picked a custom override -> MUST highlight 16:9, NOT 4:3!
  const ratioFromArt = customArtMod.resolvePreferredSceneAspectRatio(
    { scene_art: { has_art: true, aspect_ratio: "16:9" }, ui_prefs: { scene_art_aspect_ratio: "" } },
    fourByThreeStage,
    ""
  );
  assert.equal(ratioFromArt, "16:9");

  // User explicitly saved 4:3 in ui_prefs -> honored over displayed 16:9 art
  const ratioFromPrefs = customArtMod.resolvePreferredSceneAspectRatio(
    { scene_art: { has_art: true, aspect_ratio: "16:9" }, ui_prefs: { scene_art_aspect_ratio: "4:3" } },
    fourByThreeStage,
    ""
  );
  assert.equal(ratioFromPrefs, "4:3");

  // Payload inherits preferred ratio when caller omits aspectRatio
  const req = customArtMod.buildSceneArtRequestPayload(
    { force: true },
    { world: { role_id: "r1" }, scene_snapshot: { place_id: "p1" }, ui_prefs: { scene_art_aspect_ratio: "3:4" } },
    fourByThreeStage,
    false
  );
  assert.equal(req.aspect_ratio, "3:4");
});

console.log(`\nALL ${passed} v2.7.0 net-gl frontend tests passed!`);

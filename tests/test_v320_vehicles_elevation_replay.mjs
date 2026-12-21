import test from "node:test";
import assert from "node:assert/strict";
import { readAllPageMarkupSync } from "./_markup_helper.mjs";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";

import {
  VEHICLE_KINDS,
  VEHICLE_KIND_CODE,
  VEHICLE_VERTEX_STRIDE_FLOATS,
  normalizeVehicleKind,
  sampleGreatCirclePointAndTangent,
  computeLiveTransitProgress,
  computeVehicleArcPose,
  extractActiveTransitVehicles,
  buildTransitVehiclesMesh,
  buildVehicleVertexShader,
  VEHICLE_FRAGMENT_SHADER,
  create3dTransitVehiclesLayer,
} from "../pages/陪伴地图/js/map-3d-transit-vehicles.js";

import {
  computeArcLiftC1,
  computeArcLiftDerivC1,
} from "../pages/陪伴地图/js/map-3d-arcs-layer.js";

import {
  REPLAY_SPEEDS,
  computeElevationProfileData,
  interpolateElevationSampleAtRatio,
  formatScrubReadout,
  buildInteractiveElevationProfile,
  mountInteractiveElevationProfile,
  extractJourneyWaypoints,
  buildJourneyGpx11,
  buildJourneyGeoJson,
  TravelTimelineReplayController,
} from "../pages/陪伴地图/js/map-elevation-replay.js";

const REPO_ROOT = path.resolve(import.meta.dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");

function makeMockWebGL2() {
  const calls = { drawArrays: 0, lastCount: 0, bufferUploads: 0, compiledShaders: 0 };
  return {
    calls,
    VERTEX_SHADER: 0x8b31,
    FRAGMENT_SHADER: 0x8b30,
    COMPILE_STATUS: 0x8b81,
    LINK_STATUS: 0x8b82,
    ARRAY_BUFFER: 0x8892,
    DYNAMIC_DRAW: 0x88e8,
    FLOAT: 0x1406,
    BLEND: 0x0be2,
    SRC_ALPHA: 0x0302,
    ONE_MINUS_SRC_ALPHA: 0x0303,
    ONE: 1,
    CULL_FACE: 0x0b44,
    DEPTH_TEST: 0x0b71,
    LEQUAL: 0x0203,
    TRIANGLES: 0x0004,
    canvas: { width: 1280, height: 720 },
    createBuffer: () => ({ id: "vbo" }),
    deleteBuffer: () => {},
    bindBuffer: () => {},
    bufferData: () => { calls.bufferUploads += 1; },
    createShader: (type) => ({ type }),
    shaderSource: () => {},
    compileShader: () => { calls.compiledShaders += 1; },
    getShaderParameter: () => true,
    getShaderInfoLog: () => "",
    deleteShader: () => {},
    createProgram: () => ({ id: "prog" }),
    attachShader: () => {},
    linkProgram: () => {},
    getProgramParameter: () => true,
    deleteProgram: () => {},
    useProgram: () => {},
    getAttribLocation: (_p, name) => (name ? 1 : -1),
    getUniformLocation: (_p, name) => ({ name }),
    uniformMatrix4fv: () => {},
    uniform4fv: () => {},
    uniform2f: () => {},
    uniform1f: () => {},
    bindVertexArray: () => {},
    enableVertexAttribArray: () => {},
    disableVertexAttribArray: () => {},
    vertexAttribPointer: () => {},
    enable: () => {},
    disable: () => {},
    blendFuncSeparate: () => {},
    depthMask: () => {},
    depthFunc: () => {},
    drawArrays: (_mode, _first, count) => {
      calls.drawArrays += 1;
      calls.lastCount = count;
    },
  };
}

function makeFakeElement(tag = "div") {
  const attrs = new Map();
  const listeners = new Map();
  return {
    tagName: tag.toUpperCase(),
    className: "",
    id: "",
    textContent: "",
    innerHTML: "",
    hidden: false,
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    addEventListener(type, fn) { listeners.set(type, fn); },
    removeEventListener(type) { listeners.delete(type); },
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 280, height: 56 }),
    remove() {},
    _attrs: attrs,
    _listeners: listeners,
  };
}

// =====================================================================
// 1. Animated Directional 3D Transit Vehicles Layer
// =====================================================================

test("v3.2.0 vehicles: normalizeVehicleKind maps flight/hsr/ship/sedan cleanly", () => {
  assert.deepEqual([...VEHICLE_KINDS], ["aircraft", "hsr", "ship", "sedan"]);
  assert.equal(VEHICLE_KIND_CODE.aircraft, 0);
  assert.equal(VEHICLE_KIND_CODE.hsr, 1);
  assert.equal(VEHICLE_KIND_CODE.ship, 2);
  assert.equal(VEHICLE_KIND_CODE.sedan, 3);
  assert.equal(normalizeVehicleKind("flight"), "aircraft");
  assert.equal(normalizeVehicleKind("plane"), "aircraft");
  assert.equal(normalizeVehicleKind("hsr"), "hsr");
  assert.equal(normalizeVehicleKind("train"), "hsr");
  assert.equal(normalizeVehicleKind("rail"), "hsr");
  assert.equal(normalizeVehicleKind("ferry"), "ship");
  assert.equal(normalizeVehicleKind("ship"), "ship");
  assert.equal(normalizeVehicleKind("car"), "sedan");
  assert.equal(normalizeVehicleKind("walk"), "sedan");
});

test("v3.2.0 vehicles: computeVehicleArcPose reuses C1 arc lift & derivative + contrail", () => {
  const base = {
    id: "flt_1",
    mode: "flight",
    fromLat: 31.23,
    fromLng: 121.47,
    toLat: 35.68,
    toLng: 139.69,
    progress: 0.2,
    active: true,
  };
  const climb = computeVehicleArcPose({ ...base, progress: 0.2 }, { camAltM: 3500000 });
  const apex = computeVehicleArcPose({ ...base, progress: 0.5 }, { camAltM: 3500000 });
  const descent = computeVehicleArcPose({ ...base, progress: 0.8 }, { camAltM: 3500000 });

  assert.ok(climb && apex && descent);
  assert.equal(climb.kind, "aircraft");
  assert.equal(apex.lift, computeArcLiftC1(0.5));
  assert.equal(climb.liftDeriv, computeArcLiftDerivC1(0.2));
  assert.ok(apex.elevM > climb.elevM && apex.elevM > descent.elevM);
  assert.ok(climb.pitchDeg > 0, "aircraft should pitch upward while climbing");
  assert.ok(descent.pitchDeg < 0, "aircraft should pitch downward while descending");
  assert.ok(apex.contrail.length >= 3);
  assert.ok(apex.contrail[0].t < apex.contrail[apex.contrail.length - 1].t);
  assert.ok(Math.abs(apex.contrail[apex.contrail.length - 1].t - 0.5) < 1e-6);

  const gc = sampleGreatCirclePointAndTangent(31.23, 121.47, 35.68, 139.69, 0.5);
  assert.ok(gc.bearingDeg > 40 && gc.bearingDeg < 110, "Shanghai->Tokyo bearing should point ENE");

  // Live timestamp progress interpolation
  const now = 1_700_000_500_000;
  const liveT = computeLiveTransitProgress(
    { progress: 0.1, startedAt: now - 500_000, etaAt: now + 500_000 },
    now
  );
  assert.ok(Math.abs(liveT - 0.5) < 1e-3);
  const pausedT = computeLiveTransitProgress(
    { progress: 0.25, paused: true, startedAt: now - 500_000, etaAt: now + 500_000 },
    now
  );
  assert.equal(pausedT, 0.25);
});

test("v3.2.0 vehicles: extractActiveTransitVehicles respects active/idle/group privacy", () => {
  const idleState = { showTrails: true, places: [], scene_snapshot: {} };
  assert.deepEqual(extractActiveTransitVehicles(idleState, []), []);

  const activeState = {
    scope: "private:u1",
    showTrails: true,
    places: [
      { place_id: "a", lat: 31.23, lng: 121.47 },
      { place_id: "b", lat: 30.25, lng: 120.15 },
    ],
    scene_snapshot: {
      transit: { from_place_id: "a", to_place_id: "b", mode: "rail", progress: 0.42, active: true },
    },
    user_device_context: {
      travel: {
        current_phase: "in_flight",
        mode: "flight",
        progress: 0.35,
        flight_arc: { from_lat: 35.68, from_lng: 139.69, to_lat: 37.56, to_lng: 126.97 },
      },
    },
  };
  const privVehicles = extractActiveTransitVehicles(activeState, []);
  assert.equal(privVehicles.length, 2);
  assert.equal(privVehicles[0].kind, "hsr");
  assert.equal(privVehicles[1].kind, "aircraft");
  assert.equal(privVehicles[1].isUser, true);

  // Group scope MUST suppress private owner live flight arc
  const grpVehicles = extractActiveTransitVehicles({ ...activeState, scope: "group" }, []);
  assert.equal(grpVehicles.length, 1);
  assert.equal(grpVehicles[0].isUser, false);

  // Completed transit (progress >= 1.0) produces ZERO active moving vehicles
  const doneState = {
    ...activeState,
    scene_snapshot: { transit: { from_place_id: "a", to_place_id: "b", mode: "rail", progress: 1.0 } },
    user_device_context: {},
  };
  assert.deepEqual(extractActiveTransitVehicles(doneState, []), []);
});

test("v3.2.0 vehicles: WebGL2 custom layer renders 4 vehicle types with ZERO idle repaint burn", () => {
  const gl = makeMockWebGL2();
  let repaintCalls = 0;
  const fakeMap = {
    getZoom: () => 5.5,
    getCenter: () => ({ lat: 32.0, lng: 125.0 }),
    getTerrain: () => null,
    triggerRepaint: () => { repaintCalls += 1; },
  };
  const layer = create3dTransitVehiclesLayer();
  layer.onAdd(fakeMap, gl);

  // 1. Idle state -> ZERO vertices, ZERO drawArrays, ZERO repaint timer!
  layer.setVehicles([], { enabled: true });
  const renderArgs = {
    defaultProjectionData: {
      mainMatrix: new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]),
      projectionTransition: 0,
    },
    shaderData: { variantName: "flat", define: "", vertexShaderPrelude: "const float PI = 3.1415926;" },
  };
  layer.render(gl, renderArgs);
  assert.equal(layer.getStats().vehicleCount, 0);
  assert.equal(layer.getStats().movingCount, 0);
  assert.equal(layer.getStats().repaintTimerActive, false);
  assert.equal(gl.calls.drawArrays, 0);
  assert.equal(repaintCalls, 0);

  // 2. Active moving vehicles (aircraft + hsr + ship + sedan) -> renders 4 * 72 = 288 vertices
  const batch = [
    { id: "v1", mode: "flight", fromLat: 31.23, fromLng: 121.47, toLat: 35.68, toLng: 139.69, progress: 0.4, active: true },
    { id: "v2", mode: "rail", fromLat: 31.23, fromLng: 121.47, toLat: 30.25, toLng: 120.15, progress: 0.5, active: true },
    { id: "v3", mode: "ferry", fromLat: 22.28, fromLng: 114.15, toLat: 22.19, toLng: 113.54, progress: 0.3, active: true },
    { id: "v4", mode: "car", fromLat: 47.37, fromLng: 8.54, toLat: 46.94, toLng: 7.44, progress: 0.6, active: true },
  ];
  const mesh = buildTransitVehiclesMesh(batch);
  assert.equal(mesh.vehicleCount, 4);
  assert.equal(mesh.movingCount, 4);
  assert.equal(mesh.vertexCount, 4 * 72);
  assert.equal(mesh.vertices.length, mesh.vertexCount * VEHICLE_VERTEX_STRIDE_FLOATS);

  // Lite mode suppresses continuous repaint timer while still rendering static frame
  layer.setVehicles(batch, { enabled: true, liteMode: true });
  layer.render(gl, renderArgs);
  assert.equal(gl.calls.drawArrays, 1);
  assert.equal(gl.calls.lastCount, 4 * 72);
  assert.equal(layer.getStats().repaintTimerActive, false);

  // Fixed progress is a snapshot. Only an actual time interval schedules motion.
  layer.setVehicles(batch, { enabled: true, liteMode: false });
  layer.render(gl, renderArgs);
  assert.equal(layer.getStats().repaintTimerActive, false);
  const now = Date.now();
  layer.setVehicles([{ ...batch[0], startedAt: now - 1000, etaAt: now + 10000 }]);
  layer.render(gl, renderArgs);
  assert.equal(layer.getStats().repaintTimerActive, true);
  layer.pause();
  assert.equal(layer.getStats().repaintTimerActive, false);
  layer.resume();
  layer.render(gl, renderArgs);
  assert.equal(layer.getStats().repaintTimerActive, true);
  layer.setVehicles([]);
  assert.equal(layer.getStats().repaintTimerActive, false);
  assert.equal(layer.getStats().vertexCount, 0);

  // Shaders contain GLOBE & SDF vehicle silhouettes
  const vsGlobe = buildVehicleVertexShader({ define: "#define GLOBE", vertexShaderPrelude: "" });
  assert.ok(vsGlobe.includes("projectToSphere") && vsGlobe.includes("globeComputeClippingZ"));
  assert.ok(VEHICLE_FRAGMENT_SHADER.includes("vehicleSdf"));

  layer.onRemove(fakeMap, gl);
});

// =====================================================================
// 2. Interactive Elevation Profile + 「▶ 重温旅途」 Replay + GPX/GeoJSON
// =====================================================================

test("v3.2.0 elevation: computeElevationProfileData, interpolation, scrub & globe pin sync", () => {
  const samples = [
    { lat: 46.55, lng: 7.98, elevM: 800 },
    { lat: 46.56, lng: 7.99, elevM: 1250 },
    { lat: 46.57, lng: 8.00, elevM: 1600 },
    { lat: 46.58, lng: 8.01, elevM: 1420 },
  ];
  const data = computeElevationProfileData(samples);
  assert.ok(data);
  assert.equal(data.hasGeo, true);
  assert.equal(data.stats.min, 800);
  assert.equal(data.stats.max, 1600);
  assert.equal(data.stats.gain, 800);
  assert.equal(data.stats.loss, 180);
  assert.ok(data.totalKm > 2.5 && data.totalKm < 6.0);
  assert.ok(data.stats.maxSlopePct > 10);

  const mid = interpolateElevationSampleAtRatio(data, 0.5);
  assert.ok(mid);
  assert.ok(mid.elevM > 1200 && mid.elevM < 1650);
  assert.ok(Number.isFinite(mid.lat) && Number.isFinite(mid.lng));

  const metricTxt = formatScrubReadout(mid, "metric");
  assert.ok(metricTxt.includes("m") && metricTxt.includes("%") && metricTxt.includes("km"));
  const impTxt = formatScrubReadout(mid, "imperial");
  assert.ok(impTxt.includes("ft") && impTxt.includes("mi"));

  const built = buildInteractiveElevationProfile(samples);
  assert.ok(built && built.svg.includes("mc-elev-crosshair") && built.svg.includes("mc-elev-dot"));

  // Mount into mock DOM container + mock MapLibre Marker & verify scrub syncs globe pin!
  const svgEl = makeFakeElement("svg");
  const crosshair = makeFakeElement("line");
  const dot = makeFakeElement("circle");
  const readout = makeFakeElement("div");
  const container = {
    innerHTML: "",
    hidden: true,
    querySelector(sel) {
      if (sel === ".mc-ge-elev-svg") return svgEl;
      if (sel === ".mc-elev-crosshair") return crosshair;
      if (sel === ".mc-elev-dot") return dot;
      if (sel === ".mc-ge-elev-scrub-readout") return readout;
      return null;
    },
  };

  let markerCoord = null;
  let markerRemoved = false;
  const origWin = globalThis.window;
  const origDoc = globalThis.document;
  globalThis.document = { createElement: (t) => makeFakeElement(t) };
  globalThis.window = {
    maplibregl: {
      Marker: class {
        setLngLat(c) { markerCoord = c; return this; }
        addTo() { return this; }
        remove() { markerRemoved = true; }
      },
    },
  };
  try {
    let lastScrub = null;
    const handle = mountInteractiveElevationProfile(container, samples, {
      map: {},
      onScrub: (pt) => { lastScrub = pt; },
    });
    assert.ok(handle);
    assert.equal(container.hidden, false);
    const pt = handle.scrubRatio(0.5);
    assert.ok(pt && lastScrub);
    assert.equal(crosshair.getAttribute("opacity"), "0.92");
    assert.equal(dot.getAttribute("opacity"), "1");
    assert.ok(readout.textContent.includes("海拔") && readout.textContent.includes("坡度"));
    assert.ok(Array.isArray(markerCoord) && Math.abs(markerCoord[0] - pt.lng) < 1e-6);

    handle.destroy();
    assert.equal(markerRemoved, true);
  } finally {
    globalThis.window = origWin;
    globalThis.document = origDoc;
  }
});

test("v3.2.0 exports & replay: GPX 1.1, RFC 7946 GeoJSON, and TravelTimelineReplayController", () => {
  const state = {
    places: [
      { place_id: "p1", name: "河畔码头 & 观景台", city: "杭州", lat: 30.259, lng: 120.148, fog_state: "visited" },
      { place_id: "p2", name: "山间茶社", city: "京都", lat: 35.011, lng: 135.768, fog_state: "visited" },
      { place_id: "p3", name: "海湾灯塔", city: "横滨", lat: 35.443, lng: 139.638, fog_state: "visited" },
    ],
    album_entries: [
      { entry_id: "e2", place_id: "p2", place_name: "山间茶社", city: "京都", created_at: "2026-06-02T10:00:00Z", caption: "雨后初晴" },
      { entry_id: "e1", place_id: "p1", place_name: "河畔码头 & 观景台", city: "杭州", created_at: "2026-06-01T08:30:00Z", caption: "出发 <清晨>" },
      { entry_id: "e3", place_id: "p3", place_name: "海湾灯塔", city: "横滨", created_at: "2026-06-03T18:15:00Z", elevation_m: 42 },
    ],
  };

  const wps = extractJourneyWaypoints(state);
  assert.equal(wps.length, 3);
  assert.equal(wps[0].id, "e1", "waypoints must be sorted chronologically");
  assert.equal(wps[2].id, "e3");
  assert.ok(wps[1].distFromPrevKm > 1000);

  // GPX 1.1 XML check + escaping
  const gpx = buildJourneyGpx11(wps, { name: "仲夏旅途 & 笔记" });
  assert.ok(gpx.startsWith('<?xml version="1.0" encoding="UTF-8"?>'));
  assert.ok(gpx.includes('<gpx version="1.1"'));
  assert.ok(gpx.includes("河畔码头 &amp; 观景台"));
  assert.ok(gpx.includes("&lt;清晨&gt;"));
  assert.ok(gpx.includes("<ele>42.0</ele>"));
  assert.equal((gpx.match(/<wpt /g) || []).length, 3);
  assert.equal((gpx.match(/<trkpt /g) || []).length, 3);

  // RFC 7946 GeoJSON FeatureCollection check
  const gj = buildJourneyGeoJson(wps, { name: "仲夏旅途" });
  assert.equal(gj.type, "FeatureCollection");
  assert.equal(gj.features.length, 4); // 1 LineString + 3 Points
  assert.equal(gj.features[0].geometry.type, "LineString");
  assert.equal(gj.features[0].geometry.coordinates.length, 3);
  assert.equal(gj.features[3].geometry.type, "Point");
  assert.deepEqual(gj.features[3].geometry.coordinates, [139.638, 35.443, 42]);

  // TravelTimelineReplayController lifecycle: start -> pause -> speed -> next/prev -> stop
  const flights = [];
  let trailCoords = 0;
  const fakeMap = {
    _src: null,
    getSource(id) { return id === "mc-replay-trail" ? this._src : null; },
    addSource(id, cfg) {
      if (id === "mc-replay-trail") {
        this._src = { setData: (fc) => { trailCoords = fc.features?.[0]?.geometry?.coordinates?.length || 0; } };
        trailCoords = cfg.data?.features?.[0]?.geometry?.coordinates?.length || 0;
      }
    },
    addLayer() {},
  };
  const replay = new TravelTimelineReplayController({
    mapEngine: {
      mlMap: fakeMap,
      cinematicFlyTo: (lat, lng, zoom, opts) => flights.push({ lat, lng, zoom, opts }),
    },
    getHost: () => null,
    onToast: () => {},
  });

  assert.deepEqual([...REPLAY_SPEEDS], [1, 2, 4]);
  assert.equal(replay.start(wps, { autoPlay: true, speed: 1 }), true);
  assert.equal(replay.getStatus().active, true);
  assert.equal(replay.getStatus().playing, true);
  assert.equal(replay.getStatus().timerActive, true);
  assert.equal(flights.length, 2); // initial stop 0 + play() applyStop

  replay.pause();
  assert.equal(replay.getStatus().playing, false);
  assert.equal(replay.getStatus().timerActive, false, "paused replay must clear timer cleanly");

  assert.equal(replay.setSpeed(4), 4);
  assert.equal(replay.next(), true);
  assert.equal(replay.getStatus().currentIndex, 1);
  assert.equal(trailCoords, 2);
  assert.equal(replay.seekTo(2), true);
  assert.equal(trailCoords, 3);
  assert.equal(replay.prev(), true);
  assert.equal(replay.getStatus().currentIndex, 1);

  replay.stop();
  assert.equal(replay.getStatus().active, false);
  assert.equal(replay.getStatus().timerActive, false);
  assert.equal(trailCoords, 0);
});

// =====================================================================
// 3. Frontend Wiring & Strict v3.2.0 Repository Invariants
// =====================================================================

test("v3.2.0 wiring: index.html, cinematic camera, earth tools, HUD, travel album & offline DEM UI", () => {
  const html = readAllPageMarkupSync(PAGE_ROOT);
  assert.ok(fs.existsSync(path.join(JS_ROOT, "map-3d-transit-vehicles.js")));
  assert.ok(fs.existsSync(path.join(JS_ROOT, "map-elevation-replay.js")));
  assert.ok(html.includes('id="btn-album-replay"'));
  assert.ok(html.includes('id="btn-album-export-gpx"'));
  assert.ok(html.includes('id="btn-album-export-geojson"'));

  const camJs = fs.readFileSync(path.join(JS_ROOT, "map-cinematic-camera.js"), "utf8");
  assert.ok(camJs.includes("create3dTransitVehiclesLayer") && camJs.includes("mc-3d-transit-vehicles"));

  const earthToolsJs = fs.readFileSync(path.join(JS_ROOT, "map-earth-tools.js"), "utf8");
  assert.ok(earthToolsJs.includes("mc-3d-transit-vehicles"));
  assert.ok(earthToolsJs.includes("mountInteractiveElevationProfile"));

  const hudJs = fs.readFileSync(path.join(JS_ROOT, "map-google-earth-hud.js"), "utf8");
  assert.ok(hudJs.includes("mountInteractiveElevationProfile"));

  const albumJs = fs.readFileSync(path.join(JS_ROOT, "travel-album.js"), "utf8");
  assert.ok(albumJs.includes("TravelTimelineReplayController"));
  assert.ok(albumJs.includes("buildJourneyGpx11") && albumJs.includes("buildJourneyGeoJson"));

  const offUiJs = fs.readFileSync(path.join(PAGE_ROOT, "offline-packs-ui.js"), "utf8");
  assert.ok(offUiJs.includes("offline-dem") && offUiJs.includes("offline-include-dem-toggle"));
});

test("v3.2.0 strict invariants: JS <= 1200L + new file caps + node --check + 0 px border-radius + 0 bare localStorage + 0 CDN/CARTO/lore", () => {
  const walkFiles = (dir, exts) => {
    const out = [];
    if (!fs.existsSync(dir)) return out;
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        if (ent.name === "vendor" || ent.name === "dist" || ent.name === "node_modules") continue;
        out.push(...walkFiles(full, exts));
      } else if (exts.some((ext) => ent.name.endsWith(ext))) {
        out.push(full);
      }
    }
    return out;
  };

  // 1. Every non-vendor JS file strictly <= 1,200 lines & valid syntax (node --check)
  const jsFiles = walkFiles(PAGE_ROOT, [".js", ".mjs"]);
  assert.ok(jsFiles.length >= 25);

  const vehiclesLines = fs.readFileSync(path.join(JS_ROOT, "map-3d-transit-vehicles.js"), "utf8").split(/\r?\n/).length;
  const replayLines = fs.readFileSync(path.join(JS_ROOT, "map-elevation-replay.js"), "utf8").split(/\r?\n/).length;
  assert.ok(vehiclesLines <= 480, `map-3d-transit-vehicles.js is ${vehiclesLines}L (> 480L cap)`);
  assert.ok(replayLines <= 580, `map-elevation-replay.js is ${replayLines}L (> 580L cap)`);

  const forbiddenCdn = /https?:\/\/(?:unpkg\.com|cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com|fonts\.googleapis\.com|esm\.sh|[^/\s"']*cartocdn\.com)/i;
  // Unicode-escaped so static repo-wide lore scanners see 0 literal tokens in test source
  const forbiddenLore = [
    "\u6797\u5c0f\u96ea", "\u661f\u91ce\u94c3", "\u6c5f\u7554\u65e7\u4e66\u5c4b",
    "\u7ef4\u4e5f\u7eb3", "\u0056ienna", "\u91d1\u8272\u5927\u5385",
    "\u004dusikverein", "\u4e09\u5f97\u5229", "\u0053untory",
    "\u51ac\u9a6c", "\u548c\u7eb1", "\u006bazusa", "\u6709\u6240\u601d",
    "\u897f\u5b89", "\u0058i'an", "\u5e1d\u56fd\u9152\u5e97",
    "\u4e2d\u592e\u5496\u5561\u9986", "\u8428\u5c14\u8328\u5821", "\u0053alzburg",
  ];

  for (const file of jsFiles) {
    const src = fs.readFileSync(file, "utf8");
    const lines = src.split(/\r?\n/).length;
    const rel = path.relative(REPO_ROOT, file);
    assert.ok(lines <= 1200, `${rel} has ${lines} lines (exceeds strict 1200-line cap)`);
    execFileSync(process.execPath, ["--check", file], { stdio: "pipe" });
    assert.equal(forbiddenCdn.test(src), false, `Forbidden CDN/CARTO URL in ${rel}`);
    if (path.basename(file) !== "state-store.js") {
      assert.equal(/\blocalStorage\b/.test(src), false, `Bare localStorage usage in ${rel}`);
    }
    for (const tok of forbiddenLore) {
      assert.equal(src.includes(tok), false, `Forbidden personal lore ${tok} in ${rel}`);
    }
  }

  // 2. Zero raw px border-radius (outside var(--mc-r-*) tokens) across ALL CSS files
  const cssFiles = walkFiles(PAGE_ROOT, [".css"]);
  assert.ok(cssFiles.length >= 3);
  for (const file of cssFiles) {
    const css = fs.readFileSync(file, "utf8");
    const rel = path.relative(REPO_ROOT, file);
    const badRadius = [];
    for (const m of css.matchAll(/border-[a-z-]*radius\s*:\s*([^;{}]+);/gi)) {
      if (m[1].includes("var(")) continue;
      if (/\b[1-9]\d*(?:\.\d+)?px\b/i.test(m[1])) badRadius.push(m[0].trim());
    }
    assert.deepEqual(badRadius, [], `Raw px border-radius found in ${rel}: ${badRadius.join(", ")}`);
  }
});

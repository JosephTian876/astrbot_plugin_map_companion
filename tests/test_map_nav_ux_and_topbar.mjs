/**
 * Map Navigation UX, On-Demand Routes, Flat Render Tier, Topbar & Standalone Fullscreen Suite
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");

const routeMod = await import(pathToFileURL(path.join(JS_DIR, "route-geometry.js")).href);
const camMod = await import(pathToFileURL(path.join(JS_DIR, "map-cinematic-camera.js")).href);
const toolsMod = await import(pathToFileURL(path.join(JS_DIR, "map-earth-tools.js")).href);
const navOverlayMod = await import(pathToFileURL(path.join(JS_DIR, "map-nav-overlay.js")).href);
const topbarMod = await import(pathToFileURL(path.join(JS_DIR, "topbar-controller.js")).href);
const standaloneMod = await import(pathToFileURL(path.join(JS_DIR, "standalone-fullscreen.js")).href);
const tier0Mod = await import(pathToFileURL(path.join(JS_DIR, "map-tier0-canvas.js")).href);

function createFakeEl(tag = "div") {
  const cls = new Set();
  const listeners = new Map();
  const attrs = new Map();
  const el = {
    tagName: String(tag).toUpperCase(),
    id: "",
    className: "",
    textContent: "",
    title: "",
    hidden: false,
    dataset: {},
    style: {},
    children: [],
    parentElement: null,
    classList: {
      add: (...names) => { for (const n of names) cls.add(n); el.className = [...cls].join(" "); },
      remove: (...names) => { for (const n of names) cls.delete(n); el.className = [...cls].join(" "); },
      toggle: (n, force) => {
        const next = force === undefined ? !cls.has(n) : Boolean(force);
        if (next) cls.add(n);
        else cls.delete(n);
        el.className = [...cls].join(" ");
        return next;
      },
      contains: (n) => cls.has(n),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => (attrs.has(k) ? attrs.get(k) : null),
    appendChild(ch) {
      ch.parentElement = el;
      el.children.push(ch);
      return ch;
    },
    remove() {
      if (el.parentElement) {
        const idx = el.parentElement.children.indexOf(el);
        if (idx >= 0) el.parentElement.children.splice(idx, 1);
        el.parentElement = null;
      }
    },
    contains(target) {
      if (target === el) return true;
      return el.children.some((c) => typeof c.contains === "function" && c.contains(target));
    },
    closest(sel) {
      const needle = String(sel || "").replace(/^\./, "");
      let cur = el;
      while (cur) {
        if (cur.classList?.contains?.(needle) || String(cur.className || "").split(/\s+/).includes(needle)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) {
      const wantCls = sel.startsWith(".") ? sel.slice(1) : null;
      const wantId = sel.startsWith("#") ? sel.slice(1) : null;
      for (const ch of el.children) {
        if (wantId && ch.id === wantId) return ch;
        if (wantCls && (ch.classList?.contains?.(wantCls) || String(ch.className || "").split(/\s+/).includes(wantCls))) return ch;
        const nested = ch.querySelector?.(sel);
        if (nested) return nested;
      }
      return null;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatchEvent(ev) {
      const event = { target: el, stopPropagation() {}, preventDefault() {}, ...ev };
      for (const fn of listeners.get(event.type) || []) fn(event);
    },
    click() {
      el.dispatchEvent({ type: "click" });
    },
    focus() {},
  };
  return el;
}

function withFakeDom(fn) {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const body = createFakeEl("body");
  const docListeners = new Map();
  const findById = (node, id) => {
    if (node.id === id) return node;
    for (const ch of node.children || []) {
      const hit = findById(ch, id);
      if (hit) return hit;
    }
    return null;
  };
  const collectAll = (node, out = []) => {
    out.push(node);
    for (const ch of node.children || []) collectAll(ch, out);
    return out;
  };
  const doc = {
    body,
    documentElement: createFakeEl("html"),
    createElement: (tag) => createFakeEl(tag),
    getElementById: (id) => findById(body, id),
    querySelectorAll: (sel) => {
      const all = collectAll(body);
      if (sel === ".mc-triad-btn[data-view]") {
        return all.filter((n) => String(n.className || "").includes("mc-triad-btn") && n.getAttribute("data-view"));
      }
      return [];
    },
    addEventListener: (type, fn) => {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener: (type, fn) => docListeners.get(type)?.delete(fn),
    dispatchEvent: (ev) => {
      for (const fn of docListeners.get(ev.type) || []) fn(ev);
    },
  };
  globalThis.document = doc;
  try {
    return fn({ doc, body });
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
}

test("On-demand navigation routes: preset edges & distance arc hidden at rest, shown on hover/select/transit", () => {
  const wps = [[47.370, 8.530], [47.374, 8.536], [47.378, 8.542]];
  const baseState = {
    scope: "private",
    showTrails: true,
    selectedPlaceId: null,
    places: [
      { place_id: "p1", name: "林荫公寓", lat: 47.370, lng: 8.530 },
      { place_id: "p2", name: "河畔书店", lat: 47.378, lng: 8.542 },
      { place_id: "p3", name: "湖心公园", lat: 47.362, lng: 8.548 },
    ],
    edges: [
      { edge_id: "e1", from_place_id: "p1", to_place_id: "p2", mode: "walk", duration_min: 14, waypoints: wps },
      { edge_id: "e2", from_place_id: "p1", to_place_id: "p3", mode: "flight", duration_min: 35 },
    ],
    scene_snapshot: {
      place_id: "p1",
      status: "staying",
      distance_arc: { user_lat: 31.23, user_lng: 121.47, target_lat: 47.37, target_lng: 8.53, distance_km: 8920 },
    },
  };

  assert.equal(routeMod.isCompanionTravelling(baseState.scene_snapshot), false);
  assert.equal(routeMod.isCompanionTravelling({ status: "commuting" }), true);
  assert.equal(routeMod.isCompanionTravelling({ transit: { active: true } }), true);
  assert.equal(routeMod.isCompanionTravelling({ transit: { active: false }, status: "staying" }), false);

  // 1) At rest: buildStateOverlayGeoJson emits 0 preset edges and 0 distance arcs
  const idleGeo = toolsMod.buildStateOverlayGeoJson(baseState, () => [[8.53, 47.37], [8.548, 47.362]]);
  assert.equal(idleGeo.edgeFeatures.length, 0);
  assert.equal(idleGeo.distFeatures.length, 0);

  // Sync in arc_3d mode at rest: 0 arcs, hidden ground lines, hidden distance arc, hidden ETA pill
  const vis = new Map();
  const srcData = new Map();
  let arcsOut = null;
  const mockMap = {
    getLayer: (id) => ({ id }),
    getSource: (id) => ({ setData: (fc) => srcData.set(id, fc) }),
    setLayoutProperty: (id, k, v) => vis.set(`${id}:${k}`, v),
    setPaintProperty: () => {},
  };
  withFakeDom(({ body }) => {
    const wl = createFakeEl("div"); wl.id = "map-layer-world"; body.appendChild(wl);
    camMod.syncRouteLineModeAnd3dArcs(mockMap, { setArcs: (a) => { arcsOut = a; } }, baseState, { routeLineMode: "arc_3d" });
    assert.equal(arcsOut.length, 0);
    assert.equal(vis.get("mc-edges-line:visibility"), "none");
    assert.equal(vis.get("mc-distance-line:visibility"), "none");
    assert.equal(vis.get("mc-nav-direction-chevrons:visibility"), "none");
    assert.equal(globalThis.document.getElementById("mc-nav-eta-pill"), null);

    // 2) Hovering a preset edge illuminates ONLY that edge + shows preview ETA pill
    const hoverGeo = toolsMod.buildStateOverlayGeoJson(baseState, () => [[8.53, 47.37], [8.542, 47.378]], { hoveredRouteKey: "p2" });
    assert.equal(hoverGeo.edgeFeatures.length, 1);
    assert.equal(hoverGeo.edgeFeatures[0].properties.edge_id, "e1");
    camMod.syncRouteLineModeAnd3dArcs(mockMap, { setArcs: (a) => { arcsOut = a; } }, baseState, { routeLineMode: "arc_3d", hoveredRouteKey: "p2" });
    assert.equal(vis.get("mc-edges-line:visibility"), "visible");
    assert.equal(vis.get("mc-nav-direction-chevrons:visibility"), "visible");
    assert.ok(srcData.get("mc-nav-direction-chevrons").features.length >= 1);
    const previewPill = globalThis.document.getElementById("mc-nav-eta-pill");
    assert.ok(previewPill && !previewPill.hidden && previewPill.dataset.kind === "preview");
    assert.ok(previewPill.title.includes("河畔书店"));

    // 3) Hovering __distance_arc__ shows ONLY the distance arc
    camMod.syncRouteLineModeAnd3dArcs(mockMap, { setArcs: (a) => { arcsOut = a; } }, baseState, { routeLineMode: "arc_3d", hoveredRouteKey: "__distance_arc__" });
    assert.equal(vis.get("mc-distance-line:visibility"), "visible");
    assert.equal(arcsOut.length, 1);
    assert.equal(arcsOut[0].isDistanceArc, true);

    // 4) Active transit shows active edge, traversed/remaining split, direction chevrons, distance arc & transit ETA pill
    const transitState = {
      ...baseState,
      scene_snapshot: {
        ...baseState.scene_snapshot,
        status: "commuting",
        transit: { edge_id: "e1", from_place_id: "p1", to_place_id: "p2", to_place_name: "河畔书店", mode: "walk", progress: 0.45, duration_min: 14, active: true, waypoints: wps },
      },
    };
    const transitGeo = toolsMod.buildStateOverlayGeoJson(transitState, () => [[8.53, 47.37], [8.542, 47.378]]);
    assert.equal(transitGeo.edgeFeatures.length, 1);
    assert.equal(transitGeo.edgeFeatures[0].properties.edge_id, "e1");
    assert.equal(transitGeo.distFeatures.length, 1);
    camMod.syncRouteLineModeAnd3dArcs(mockMap, { setArcs: (a) => { arcsOut = a; } }, transitState, { routeLineMode: "arc_3d" });
    assert.equal(vis.get("mc-transit-traversed-casing:visibility"), "visible");
    assert.equal(vis.get("mc-transit-traversed-line:visibility"), "visible");
    assert.equal(vis.get("mc-transit-remaining-line:visibility"), "visible");
    assert.equal(vis.get("mc-nav-direction-chevrons:visibility"), "visible");
    const trPill = globalThis.document.getElementById("mc-nav-eta-pill");
    assert.ok(trPill && !trPill.hidden && trPill.dataset.kind === "transit");
    assert.ok(trPill.title.includes("前往 河畔书店"));
  });
});

test("buildUserTrailGeoJson filters stationary/idle states and indoor drift (<80m diameter)", () => {
  // Idle/stationary phase -> empty even with long coordinates
  const idleTrail = camMod.buildUserTrailGeoJson({
    scope: "private",
    showTrails: true,
    user_device_context: {
      travel: {
        current_phase: "idle",
        motion_state: "stationary",
        user_trail: [[31.2300, 121.4700], [31.2400, 121.4800]],
      },
    },
  });
  assert.equal(idleTrail.features.length, 0);

  // Commuting phase but jitter cluster < 80m -> empty
  const jitterTrail = camMod.buildUserTrailGeoJson({
    scope: "private",
    showTrails: true,
    user_device_context: {
      travel: {
        current_phase: "commuting",
        motion_state: "walking",
        user_trail: [[31.23000, 121.47000], [31.23015, 121.47010], [31.23008, 121.47015]],
      },
    },
  });
  assert.equal(jitterTrail.features.length, 0);

  // Genuine commuting trail >= 80m -> renders
  const realTrail = camMod.buildUserTrailGeoJson({
    scope: "private",
    showTrails: true,
    user_device_context: {
      travel: {
        current_phase: "commuting",
        motion_state: "transit",
        user_trail: [[31.2300, 121.4700], [31.2335, 121.4740]],
      },
    },
  });
  assert.equal(realTrail.features.length, 1);

  // Group scope always empty
  const groupTrail = camMod.buildUserTrailGeoJson({
    scope: "group",
    showTrails: true,
    user_device_context: {
      travel: {
        current_phase: "commuting",
        user_trail: [[31.2300, 121.4700], [31.2335, 121.4740]],
      },
    },
  });
  assert.equal(groupTrail.features.length, 0);
});

test("Flat render tier sanitization, MapLibre low-power options & mc:webgl-context-lost event", () => {
  assert.equal(navOverlayMod.normalizeRenderTier("flat"), "flat");
  assert.equal(navOverlayMod.normalizeRenderTier("text"), "text");
  assert.equal(navOverlayMod.normalizeRenderTier("auto"), "full");

  const sanitized = navOverlayMod.sanitizeStyleForFlatTier({
    version: 8,
    projection: { type: "globe" },
    sky: { "sky-color": "#000" },
    terrain: { source: "dem" },
    layers: [
      { id: "bg", type: "background" },
      { id: "building-3d", type: "fill-extrusion" },
      { id: "hillshade", type: "hillshade" },
      { id: "roads", type: "line" },
    ],
  });
  assert.deepEqual(sanitized.projection, { type: "mercator" });
  assert.equal("sky" in sanitized, false);
  assert.equal("terrain" in sanitized, false);
  assert.deepEqual(sanitized.layers.map((l) => l.id), ["bg", "roads"]);

  const opts = navOverlayMod.applyFlatTierMapOptions({
    pitch: 56,
    maxPitch: 80,
    bearing: -18,
    pixelRatio: 2,
    canvasContextAttributes: { antialias: true, alpha: true, powerPreference: "high-performance" },
  });
  assert.equal(opts.pitch, 0);
  assert.equal(opts.maxPitch, 0);
  assert.equal(opts.pixelRatio, 1);
  assert.equal(opts.canvasContextAttributes.antialias, false);
  assert.equal(opts.canvasContextAttributes.powerPreference, "low-power");

  // webglcontextlost + webglcontextrestored listener is re-armable and invokes callbacks cleanly
  const prevWin = globalThis.window;
  const canvasListeners = new Map();
  const dispatched = [];
  let lostCalls = 0;
  let restoredCalls = 0;
  let callbackDetail = null;
  globalThis.window = { dispatchEvent: (ev) => dispatched.push(ev) };
  try {
    const fakeMap = {
      getCanvas: () => ({
        addEventListener: (t, fn) => canvasListeners.set(t, fn),
        removeEventListener: (t) => canvasListeners.delete(t),
      }),
    };
    const cleanup = navOverlayMod.attachWebglContextLostGuard(fakeMap, {
      getDetail: () => ({ renderTier: "full" }),
      onContextLost: (d) => { lostCalls += 1; callbackDetail = d; },
      onContextRestored: () => { restoredCalls += 1; },
    });
    assert.ok(canvasListeners.has("webglcontextlost"));
    assert.ok(canvasListeners.has("webglcontextrestored"));
    let prevented = false;
    canvasListeners.get("webglcontextlost")({ preventDefault() { prevented = true; } });
    assert.equal(prevented, true);
    assert.equal(lostCalls, 1);
    assert.equal(dispatched[0].type, "mc:webgl-context-lost");
    assert.equal(callbackDetail?.renderTier, "full");
    canvasListeners.get("webglcontextrestored")({});
    assert.equal(restoredCalls, 1);
    assert.equal(dispatched[1].type, "mc:webgl-context-restored");
    // Re-armed after restore: second lost event fires cleanly
    canvasListeners.get("webglcontextlost")({ preventDefault() {} });
    assert.equal(lostCalls, 2);
    cleanup();
    assert.equal(canvasListeners.has("webglcontextlost"), false);
    assert.equal(canvasListeners.has("webglcontextrestored"), false);
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }

  // Tier0 canvas exposes setRenderTier & setHoveredRouteKey
  const dummyCanvas = { getContext: () => ({}), addEventListener() {}, removeEventListener() {} };
  const t0 = new tier0Mod.MapTier0Canvas(dummyCanvas, {});
  t0.setRenderTier("flat");
  t0.setHoveredRouteKey("p2");
  assert.equal(t0.renderTier, "flat");
  assert.equal(t0.hoveredRouteKey, "p2");

  // Dynamic downgrade to flat clears stale 3D arcs/vehicles and hides all 3D extrusion & custom GL layers
  const hiddenLayers = new Map();
  let projSet = null;
  let maxPitchSet = null;
  let terrainSet = "unset";
  let pixelRatioSet = null;
  let clearedArcs = null;
  let clearedVehicles = null;
  let termVisible = true;
  let atmoVisible = true;
  const mockLiveEngine = {
    arcs3dLayer: { setArcs: (a) => { clearedArcs = a; } },
    transitVehiclesLayer: { setVehicles: (v) => { clearedVehicles = v; } },
    terminatorGlLayer: { updateSolar: (o) => { termVisible = o.visible; } },
    atmosphereGlLayer: { updateAtmosphere: (o) => { atmoVisible = o.visible; } },
    _terrainMeshActive: true,
    mlMap: {
      getLayer: (id) => ({ id }),
      setLayoutProperty: (id, k, v) => hiddenLayers.set(`${id}:${k}`, v),
      setTerrain: (t) => { terrainSet = t; },
      setProjection: (p) => { projSet = p; },
      setMaxPitch: (p) => { maxPitchSet = p; },
      setPixelRatio: (r) => { pixelRatioSet = r; },
      easeTo: () => {},
    },
  };
  navOverlayMod.applyFlatTierToLiveMap(mockLiveEngine);
  assert.deepEqual(clearedArcs, []);
  assert.deepEqual(clearedVehicles, []);
  assert.equal(termVisible, false);
  assert.equal(atmoVisible, false);
  assert.deepEqual(projSet, { type: "mercator" });
  assert.equal(maxPitchSet, 0);
  assert.equal(terrainSet, null);
  assert.equal(pixelRatioSet, 1);
  assert.equal(mockLiveEngine._terrainMeshActive, false);
  for (const lid of [
    "mc-3d-parabolic-arcs",
    "mc-3d-transit-vehicles",
    "mc-solar-terminator-gl",
    "mc-globe-atmosphere-gl",
    "mc-fog-of-war-gl",
    "building-3d",
    "mc-buildings-extrusion",
    "mc-sat-ofm-3d-buildings",
  ]) {
    assert.equal(hiddenLayers.get(`${lid}:visibility`), "none", `Expected ${lid} hidden in flat tier`);
  }

  // syncRouteLineModeAnd3dArcs with isFlatTier=true also clears stale arcs on arcsLayer
  let flatClearedArcs = "unchanged";
  camMod.syncRouteLineModeAnd3dArcs(
    { getLayer: () => null, getSource: () => null, setLayoutProperty: () => {}, setPaintProperty: () => {} },
    { setArcs: (a) => { flatClearedArcs = a; } },
    { showTrails: true, places: [], edges: [], scene_snapshot: {} },
    { routeLineMode: "arc_3d", isFlatTier: true }
  );
  assert.deepEqual(flatClearedArcs, []);
});

test("TopbarController splits live pill into city/weather/time with tooltips & manages desktop overflow menu", () => {
  const parts = topbarMod.buildTopbarLiveParts({
    city: "苏黎世老城区",
    weather: { condition: "微雨转晴", temperature_c: 14 },
    local_time_label: "18:30",
    status: "commuting",
  });
  assert.equal(parts.city, "苏黎世老城区");
  assert.equal(parts.weather, "微雨转晴 14°C");
  assert.equal(parts.time, "18:30");
  assert.equal(parts.isTransit, true);

  withFakeDom(({ doc, body }) => {
    const titleEl = createFakeEl("span"); titleEl.id = "topbar-world-name";
    const subEl = createFakeEl("span"); subEl.id = "topbar-world-sub";
    const livePill = createFakeEl("div"); livePill.id = "topbar-live-pill";
    const liveText = createFakeEl("span"); liveText.id = "topbar-live-text";
    const cityEl = createFakeEl("span"); cityEl.id = "topbar-live-city";
    const sep1 = createFakeEl("span"); sep1.id = "topbar-live-sep-1";
    const weatherEl = createFakeEl("span"); weatherEl.id = "topbar-live-weather";
    const sep2 = createFakeEl("span"); sep2.id = "topbar-live-sep-2";
    const timeEl = createFakeEl("span"); timeEl.id = "topbar-live-time";
    liveText.appendChild(cityEl);
    liveText.appendChild(sep1);
    liveText.appendChild(weatherEl);
    liveText.appendChild(sep2);
    liveText.appendChild(timeEl);
    livePill.appendChild(liveText);

    const wrap = createFakeEl("div"); wrap.id = "topbar-overflow-wrap";
    const ovBtn = createFakeEl("button"); ovBtn.id = "btn-topbar-overflow";
    const ovMenu = createFakeEl("div"); ovMenu.id = "topbar-overflow-menu"; ovMenu.hidden = true;
    const itemAlbum = createFakeEl("button"); itemAlbum.id = "btn-open-album"; itemAlbum.classList.add("mc-overflow-item");
    const itemWs = createFakeEl("button"); itemWs.id = "btn-open-workshop"; itemWs.classList.add("mc-overflow-item");
    ovMenu.appendChild(itemAlbum);
    ovMenu.appendChild(itemWs);
    wrap.appendChild(ovBtn);
    wrap.appendChild(ovMenu);
    body.appendChild(titleEl);
    body.appendChild(subEl);
    body.appendChild(livePill);
    body.appendChild(wrap);

    const ctrl = new topbarMod.TopbarController();
    ctrl.render({
      activeView: "map",
      workshopOpen: true,
      world: { name: "秋叶原与湖畔长廊", mode: "real" },
      scene_snapshot: {
        city: "苏黎世",
        place_name: "湖畔音乐厅",
        weather: { condition: "多云", temperature_c: 16 },
        local_time_label: "09:15",
      },
    });
    assert.equal(titleEl.title, "秋叶原与湖畔长廊");
    assert.equal(cityEl.textContent, "苏黎世");
    assert.equal(weatherEl.textContent, "多云 16°C");
    assert.equal(timeEl.textContent, "09:15");
    assert.ok(livePill.title.includes("苏黎世") && livePill.title.includes("多云 16°C"));
    assert.equal(ovBtn.classList.contains("has-active-item"), true);

    // Click opens menu, Escape closes menu, item click closes menu
    ovBtn.click();
    assert.equal(ovMenu.hidden, false);
    assert.equal(ovBtn.getAttribute("aria-expanded"), "true");
    doc.dispatchEvent({ type: "keydown", key: "Escape" });
    assert.equal(ovMenu.hidden, true);
    ovBtn.click();
    assert.equal(ovMenu.hidden, false);
    ovMenu.dispatchEvent({ type: "click", target: itemAlbum });
    assert.equal(ovMenu.hidden, true);
    ctrl.destroy();
  });
});

test("Standalone fullscreen capability, HTTPS proxy popout URL, 100dvh order & static invariants", () => {
  // Fullscreen capability checks document.fullscreenEnabled instead of cross-origin !frameElement
  assert.equal(
    standaloneMod.canUseNativeFullscreen({
      fullscreenEnabled: true,
      documentElement: { requestFullscreen: async () => {} },
    }),
    true
  );
  assert.equal(
    standaloneMod.canUseNativeFullscreen({
      fullscreenEnabled: false,
      documentElement: { requestFullscreen: async () => {} },
    }),
    false
  );

  // HTTPS reverse proxy Dashboard referrer NEVER synthesizes broken https://host:18768/
  const fromHttpsProxy = standaloneMod.computeReachableStandaloneUrl({
    location: { protocol: "about:", hostname: "", port: "", pathname: "srcdoc" },
    referrer: "https://astrbot.example.com/plugin-page/map",
    standalonePort: 18768,
    isDashboardHost: true,
  });
  assert.equal(fromHttpsProxy, "http://astrbot.example.com:18768/");

  // Configured tunnelUrl still takes HTTPS priority
  const fromTunnel = standaloneMod.computeReachableStandaloneUrl({
    tunnelUrl: "https://cozy-map.trycloudflare.com",
    referrer: "https://astrbot.example.com/plugin-page/map",
    standalonePort: 18768,
    isDashboardHost: true,
  });
  assert.equal(fromTunnel, "https://cozy-map.trycloudflare.com");

  // No stale :18765 in standalone-fullscreen.js
  const sfSrc = fs.readFileSync(path.join(JS_DIR, "standalone-fullscreen.js"), "utf8");
  assert.equal(sfSrc.includes("18765"), false, "Stale 18765 reference must not exist in standalone-fullscreen.js");

  // layout.css: 100dvh MUST follow 100vh so 100dvh wins on modern mobile browsers
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const appBlock = layoutCss.match(/\.mc-app\s*\{([^}]*)\}/);
  assert.ok(appBlock);
  assert.ok(appBlock[1].indexOf("height: 100vh;") < appBlock[1].indexOf("height: 100dvh;"));

  const drawerBlock = layoutCss.match(/\.mc-workshop-drawer\s*\{([^}]*)\}/);
  assert.ok(drawerBlock);
  assert.ok(
    drawerBlock[1].indexOf("height: calc(100vh - var(--mc-topbar-h));") <
      drawerBlock[1].indexOf("height: calc(100dvh - var(--mc-topbar-h));")
  );

  // .mc-brand uses flexible min-width: 6em, no cramped 114px/128px/158px caps
  assert.match(layoutCss, /\.mc-brand\s*\{[^}]*flex:\s*0\s+1\s+auto;[^}]*min-width:\s*6em;/s);
  assert.equal(layoutCss.includes("max-width: 114px"), false);
  assert.equal(layoutCss.includes("max-width: 128px"), false);

  // ui-panels.js stays comfortably under 1,150L and all JS <= 1,200L + syntax clean + 0 naked localStorage
  const uiLines = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8").split(/\r?\n/).length;
  assert.ok(uiLines < 1150, `ui-panels.js should be comfortably < 1150L, got ${uiLines}L`);
  for (const file of fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"))) {
    const full = path.join(JS_DIR, file);
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${file} exceeds 1,200L (${lines}L)`);
    if (file !== "state-store.js") {
      assert.equal(/\blocalStorage\b/.test(src), false, `Naked localStorage forbidden in ${file}`);
    }
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
  }

  // CSS hygiene across layout.css, map-views.css, mobile-responsive.css: 0 #hex & 0 bare px border-radius
  for (const cssPath of [
    path.join(STYLES_DIR, "layout.css"),
    path.join(STYLES_DIR, "map-views.css"),
    path.join(CSS_DIR, "mobile-responsive.css"),
  ]) {
    const css = fs.readFileSync(cssPath, "utf8");
    assert.deepEqual(css.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], `Raw #hex found in ${path.basename(cssPath)}`);
    const rawRadii = [];
    for (const m of css.matchAll(/border-radius\s*:\s*([^;]+);/gi)) {
      const stripped = m[1].replace(/var\([^)]*\)/g, "");
      if (/\d+px/i.test(stripped)) rawRadii.push(m[1].trim());
    }
    assert.deepEqual(rawRadii, [], `Raw px border-radius found in ${path.basename(cssPath)}: ${rawRadii.join(", ")}`);
  }
});

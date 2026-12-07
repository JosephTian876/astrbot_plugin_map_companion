import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { fileURLToPath, pathToFileURL } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");

const toUrl = (rel) => pathToFileURL(path.join(JS_DIR, rel)).href;

let passed = 0;
let failed = 0;

function test(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`  FAIL  ${name}`);
    console.error(`        ${err.stack || err.message}`);
  }
}

async function testAsync(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`  FAIL  ${name}`);
    console.error(`        ${err.stack || err.message}`);
  }
}

console.log("=== Map Companion v2.4.1 Cinema-Grade Frontend Polish Verification Suite ===\n");

const tourMod = await import(toUrl("onboarding-tour.js"));
const arcsMod = await import(toUrl("map-3d-arcs-layer.js"));
const termMod = await import(toUrl("map-globe-terminator-gl.js"));
const starMod = await import(toUrl("celestial-starfield.js"));
const artMod = await import(toUrl("layer-popover-art.js"));
const photoMod = await import(toUrl("photo-wall-drawer.js"));
const camMod = await import(toUrl("map-cinematic-camera.js"));
const toolsMod = await import(toUrl("map-earth-tools.js"));
const avatarMod = await import(toUrl("user-avatar-controller.js"));
const storeMod = await import(toUrl("state-store.js"));
const apiMod = await import(toUrl("api-client.js"));
const searchMod = await import(toUrl("global-search-index.js"));
const livingMod = await import(toUrl("indoor-living-effects.js"));
const controls3dMod = await import(toUrl("map-controls-3d.js"));

const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
const v24Css = fs.readFileSync(path.join(STYLES_DIR, "v24-living.css"), "utf8");

// 1. Modularity, syntax, security & zero-blur / zero-lore hygiene
test("All v2.4.1 JS modules pass syntax check, <= 1,200 lines, 0 bare localStorage, 0 CDN, 0 CARTO, 0 personal lore", () => {
  const newAndTouchedJs = [
    "onboarding-tour.js",
    "map-3d-arcs-layer.js",
    "map-globe-terminator-gl.js",
    "celestial-starfield.js",
    "layer-popover-art.js",
    "photo-wall-drawer.js",
    "map-cinematic-camera.js",
    "v241-cinema-bridge.js",
    "api-client.js",
    "state-store.js",
    "map-controls-3d.js",
    "map-earth-tools.js",
    "map-google-earth-hud.js",
    "map-engine-manager.js",
    "user-avatar-controller.js",
    "vn-scene-stage.js",
    "indoor-svg-renderer.js",
    "indoor-living-effects.js",
    "ui-panels.js",
    "settings-media-controller.js",
    "global-search-index.js",
    "global-search.js",
    "app.js",
  ];
  const forbiddenLore = [
    "\u7ef4\u4e5f\u7eb3",
    "Vi" + "enna",
    "\u51ac\u9a6c",
    "\u548c\u7eb1",
    "\u897f\u5b89",
    "Xi'" + "an",
    "\u91d1\u8272\u5927\u5385",
  ];
  for (const file of newAndTouchedJs) {
    const full = path.join(JS_DIR, file);
    assert.ok(fs.existsSync(full), `Missing module: ${file}`);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${file} exceeds 1,200 lines (${lines})`);
    if (file !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(src), `${file} must NOT reference bare localStorage`);
    }
    assert.ok(!/https?:\/\/(cdn\.|unpkg\.com|jsdelivr|cdnjs)/i.test(src), `${file} contains CDN URL`);
    assert.ok(!/cartocdn|basemaps\.carto/i.test(src), `${file} contains CARTO URL`);
    for (const term of forbiddenLore) {
      assert.ok(!src.includes(term), `${file} contains forbidden personal lore`);
    }
  }
  // Zero backdrop-filter: blur over WebGL canvas in new v2.4.1 map popover / tour / photo wall overlays
  const v241CssSlice = v24Css.slice(v24Css.indexOf("v2.4.1"));
  assert.ok(!/backdrop-filter\s*:\s*blur/i.test(v241CssSlice), "v2.4.1 overlays must NOT apply backdrop-filter: blur over WebGL canvas");
});

// 2. ui_prefs persistence & permanent drag_tilt_hint dismissal in sandboxed iframe
await testAsync("ui_prefs API bridge & permanent drag_tilt_hint dismissal under sandboxed iframe SecurityError", async () => {
  const calls = [];
  const prevWin = globalThis.window;
  try {
    const sandboxWin = {
      AstrBotPluginView: {
        apiGet: async (ep, params) => {
          calls.push(["GET", ep, params]);
          if (ep === "page/ui/prefs") return { status: "ok", data: { dismissed_hints: ["drag_tilt_hint"], onboarding_completed: true, onboarding_version: 1, route_line_mode: "arc_3d" } };
          if (ep === "page/avatar/user/data") return { status: "ok", data: { has_image: true, mode: "auto_qq", data_url: "data:image/png;base64,iVBORw0KGgo=" } };
          return { status: "ok", data: { memories: [], photos: [], total: 0 } };
        },
        apiPost: async (ep, payload) => {
          calls.push(["POST", ep, payload]);
          return { status: "ok", data: payload };
        },
      },
      location: { origin: "null", href: "about:srcdoc", search: "" },
    };
    Object.defineProperty(sandboxWin, "localStorage", {
      get() { throw new DOMException("Sandboxed iframe SecurityError", "SecurityError"); },
      configurable: true,
    });
    globalThis.window = sandboxWin;

    const client = new apiMod.MapCompanionApiClient();
    const prefs = await client.getUiPrefs();
    assert.deepEqual(prefs.dismissed_hints, ["drag_tilt_hint"]);
    await client.updateUiPrefs({ dismissed_hints: ["drag_tilt_hint"], route_line_mode: "hover_only" });
    await client.getSceneMemories({ place_id: "p1", room_id: "r1", furniture: "钢琴" });
    await client.listUnifiedPhotos({ world_id: "w1", data: "1" });
    const uAv = await client.getUserAvatarData();
    assert.ok(uAv.data_url.startsWith("data:image/png"));

    assert.ok(calls.some(([m, ep]) => m === "POST" && ep === "page/ui/prefs"));
    assert.ok(calls.some(([m, ep]) => m === "GET" && ep === "page/scene/memories"));
    assert.ok(calls.some(([m, ep]) => m === "GET" && ep === "page/photos"));
    assert.ok(calls.some(([m, ep]) => m === "GET" && ep === "page/avatar/user/data"));

    // StateStore hydrates ui_prefs from bootstrap & permanently remembers drag_tilt_hint
    storeMod.store.applyBootstrap({
      world: { world_id: "test_w", name: "测试世界", mode: "real", world_familiarity: "mostly_known" },
      places: [{ place_id: "p1", name: "湖畔书屋", lat: 47.37, lng: 8.54 }],
      ui_prefs: { dismissed_hints: ["drag_tilt_hint"], onboarding_completed: true, onboarding_version: 1, route_line_mode: "ground_xray" },
    });
    assert.equal(storeMod.store.isHintDismissed("drag_tilt_hint"), true);
    assert.equal(storeMod.store.state.ui_prefs.onboarding_completed, true);
    assert.equal(storeMod.store.state.ui_prefs.route_line_mode, "ground_xray");

    // Reset hints clears cleanly
    storeMod.store.applyUiPrefs({ reset_hints: true });
    assert.deepEqual(storeMod.store.state.ui_prefs.dismissed_hints, []);
    assert.equal(storeMod.store.isHintDismissed("drag_tilt_hint"), false);
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

// 3. Reusable 6-step Interactive Spotlight Onboarding Tour
test("6-step Spotlight Onboarding Tour geometry clamps cleanly at 1440x900 & 390x844", () => {
  assert.equal(tourMod.ONBOARDING_TOUR_STEPS.length, 6);
  const titles = tourMod.ONBOARDING_TOUR_STEPS.map((s) => s.title);
  assert.deepEqual(titles, [
    "3D 地球与自由视角",
    "图层与 3D 凌空光弧",
    "此刻场景与心情同步",
    "室内平面与户型工坊",
    "Ctrl+K 全局搜索与手账",
    "离线地图包与个性设置",
  ]);

  // Desktop 1440x900 corner targets never overflow viewport
  for (const rect of [
    { left: 10, top: 810, right: 86, bottom: 886, width: 76, height: 76 },
    { left: 1360, top: 10, right: 1428, bottom: 44, width: 68, height: 34 },
    { left: 600, top: 400, right: 760, bottom: 440, width: 160, height: 40 },
  ]) {
    const pos = tourMod.computeSpotlightPopoverRect({
      targetRect: rect,
      viewportWidth: 1440,
      viewportHeight: 900,
      popoverWidth: 350,
      popoverHeight: 240,
    });
    assert.ok(pos.left >= 10 && pos.left + pos.width <= 1430, `Desktop popover X overflow: ${JSON.stringify(pos)}`);
    assert.ok(pos.top >= 10 && pos.top + 240 <= 890, `Desktop popover Y overflow: ${JSON.stringify(pos)}`);
    assert.ok(pos.spotlight, "Visible target must produce spotlight box");
  }

  // Mobile 390x844 clamping (zero horizontal overflow!)
  const mobPos = tourMod.computeSpotlightPopoverRect({
    targetRect: { left: 320, top: 12, right: 382, bottom: 44, width: 62, height: 32 },
    viewportWidth: 390,
    viewportHeight: 844,
    popoverWidth: 350,
    popoverHeight: 240,
  });
  assert.ok(mobPos.left >= 10 && mobPos.left + mobPos.width <= 380, `Mobile popover X overflow: ${JSON.stringify(mobPos)}`);
  assert.ok(mobPos.top >= 10 && mobPos.top + 240 <= 834, `Mobile popover Y overflow: ${JSON.stringify(mobPos)}`);

  const ctrl = new tourMod.OnboardingTourController({});
  assert.equal(ctrl.isCompleted({ onboarding_completed: true }), true);
  assert.equal(ctrl.isCompleted({ onboarding_completed: false, onboarding_version: 0 }), false);
  assert.ok(html.includes('id="btn-replay-onboarding-tour"'), "Settings modal must expose replay tour button");
});

// 4. TRUE 3D Elevated WebGL2 Parabolic Light Arcs (3 modes + Ctrl+K 100% Settings coverage)
test("3D WebGL2 parabolic arcs clear all 3D rooftops, support 3 modes & 100% Ctrl+K coverage", () => {
  assert.deepEqual(arcsMod.ROUTE_LINE_MODES, ["arc_3d", "ground_xray", "hover_only"]);
  assert.equal(arcsMod.normalizeRouteLineMode("bogus"), "arc_3d");
  assert.equal(arcsMod.normalizeRouteLineMode("ground_xray"), "ground_xray");
  assert.equal(arcsMod.normalizeRouteLineMode("hover_only"), "hover_only");

  // Local city hop (1.5 km) soars cleanly above 3D buildings (85m-165m)
  const localPeak = arcsMod.computeArcPeakMeters(1.5);
  assert.ok(localPeak >= 85 && localPeak <= 165, `Local city arc peak out of rooftop-clearing range: ${localPeak}m`);
  // Intercontinental companion arc (7,400 km) arches cleanly in 3D space
  const globePeak = arcsMod.computeArcPeakMeters(7400, { isDistanceArc: true });
  assert.ok(globePeak >= 250000 && globePeak <= 620000, `Globe arc peak out of orbital range: ${globePeak}m`);

  const mesh = arcsMod.buildParabolicArcMesh([
    { fromLat: 47.3769, fromLng: 8.5417, toLat: 47.3686, toLng: 8.5392, mode: "walk" },
  ]);
  assert.equal(mesh.arcCount, 1);
  assert.ok(mesh.vertexCount > 300 && mesh.maxPeakMeters >= 85);

  // Verify 3 modes orchestration via mock MapLibre map + CustomLayer
  const layerVis = new Map();
  const layerPaint = new Map();
  const mockMap = {
    getLayer: (id) => ({ id }),
    setLayoutProperty: (id, k, v) => layerVis.set(`${id}:${k}`, v),
    setPaintProperty: (id, k, v) => layerPaint.set(`${id}:${k}`, v),
  };
  let lastArcsPayload = null;
  const mockArcsLayer = {
    setArcs: (arcs, opts) => { lastArcsPayload = { arcs, opts }; },
  };
  const sampleState = {
    showTrails: true,
    selectedPlaceId: null,
    places: [
      { place_id: "a", lat: 47.3769, lng: 8.5417 },
      { place_id: "b", lat: 47.3686, lng: 8.5392 },
    ],
    edges: [{ from_place_id: "a", to_place_id: "b", mode: "walk" }],
    scene_snapshot: { place_id: "a" },
  };

  // Idle state: preset routes hidden by default across modes (clean map at rest)
  camMod.syncRouteLineModeAnd3dArcs(mockMap, mockArcsLayer, sampleState, { routeLineMode: "arc_3d" });
  assert.equal(layerVis.get("mc-edges-line:visibility"), "none");
  assert.equal(lastArcsPayload.arcs.length, 0);

  const activeState = { ...sampleState, selectedPlaceId: "b" };

  // Mode 1: arc_3d -> hides 2D ground edges, feeds 3D parabolic arch when selected/travelling
  camMod.syncRouteLineModeAnd3dArcs(mockMap, mockArcsLayer, activeState, { routeLineMode: "arc_3d" });
  assert.equal(layerVis.get("mc-edges-line:visibility"), "none");
  assert.equal(lastArcsPayload.arcs.length, 1);
  assert.equal(lastArcsPayload.opts.enabled, true);

  // Mode 2: ground_xray -> native terrain-draped vector lines below 3D buildings + slender dashed ghost above buildings when selected/travelling
  camMod.syncRouteLineModeAnd3dArcs(mockMap, mockArcsLayer, activeState, { routeLineMode: "ground_xray" });
  assert.equal(layerVis.get("mc-edges-line:visibility"), "visible");
  assert.equal(layerVis.get("mc-edges-xray-ghost:visibility"), "visible");
  assert.ok(layerPaint.get("building-3d:fill-extrusion-opacity") >= 0.78);
  assert.equal(lastArcsPayload.arcs.length, 0);
  assert.equal(lastArcsPayload.opts.mode, "ground_xray");

  // Mode 3: hover_only -> 0 arcs at rest, raises specific arch on hover
  camMod.syncRouteLineModeAnd3dArcs(mockMap, mockArcsLayer, sampleState, { routeLineMode: "hover_only", hoveredRouteKey: null });
  assert.equal(lastArcsPayload.arcs.length, 0);
  camMod.syncRouteLineModeAnd3dArcs(mockMap, mockArcsLayer, sampleState, { routeLineMode: "hover_only", hoveredRouteKey: "b" });
  assert.equal(lastArcsPayload.arcs.length, 1);
  assert.equal(lastArcsPayload.arcs[0].highlighted, true);

  // Ctrl+K search coverage for route_line_mode & onboarding tour
  const allItems = searchMod.buildAllSixLayerItems(sampleState);
  assert.ok(searchMod.searchSixLayerItems(allItems, "路线连线样式").results.some((r) => r.targetId === "settings-route-line-mode"));
  assert.ok(searchMod.searchSixLayerItems(allItems, "3D光弧").results.some((r) => r.id === "view:arc_3d" || r.targetId === "settings-route-line-mode"));
  assert.ok(searchMod.searchSixLayerItems(allItems, "新手引导").results.some((r) => r.action?.type === "replay_onboarding_tour"));
});

// 5. No Polar Blue Hole, No Staircase Grey Night Bands, No Starfield Blotch Circles, Live QQ Avatar Pin & Topbar
test("Seamless polar-closed spherical terminator, crisp pinpoint starfield, live QQ avatar pin & topbar layout", () => {
  // Spherical mesh covers exact poles y = -1.0 (-90°) to y = +1.0 (+90°) -> ZERO North Pole hole!
  const mesh = termMod.buildSphereMeshBuffers(36, 72);
  let minY = Infinity, maxY = -Infinity;
  for (let i = 1; i < mesh.positions.length; i += 3) {
    if (mesh.positions[i] < minY) minY = mesh.positions[i];
    if (mesh.positions[i] > maxY) maxY = mesh.positions[i];
  }
  assert.ok(Math.abs(minY + 1.0) < 1e-5, `South pole not closed: minY=${minY}`);
  assert.ok(Math.abs(maxY - 1.0) < 1e-5, `North pole not closed: maxY=${maxY}`);

  const sunNP = termMod.computeSubsolarUnitVec(90, 0);
  assert.ok(Math.abs(sunNP[1] - 1.0) < 1e-5);
  const sunEq = termMod.computeSubsolarUnitVec(0, 0);
  assert.ok(Math.abs(sunEq[2] - 1.0) < 1e-5);

  // When WebGL2 terminator is ready, legacy discrete staircase GeoJSON bands are hidden
  const termVis = new Map();
  const fakeMap = { getLayer: () => ({}), setLayoutProperty: (id, _k, v) => termVis.set(id, v) };
  camMod.syncSphericalTerminatorOverlay(
    fakeMap,
    { isReady: () => true, updateSolar: () => {} },
    { subsolar: { lat: -22, lng: 45 } },
    { realDayNight: true, currentLayerMode: "vector3d" }
  );
  assert.equal(termVis.get("mc-solar-twilight-outer"), "none");
  assert.equal(termVis.get("mc-solar-twilight-fill"), "none");
  assert.equal(termVis.get("mc-solar-night-fill"), "none");

  // Starfield has ZERO large circular bokeh blotches (dr * minDim deleted!)
  const starSrc = fs.readFileSync(path.join(JS_DIR, "celestial-starfield.js"), "utf8");
  assert.ok(!starSrc.includes("dustCount") && !starSrc.includes("createRadialGradient"), "Starfield must have 0 giant bokeh blotch circles");
  const cat = starMod.buildCelestialCatalog();
  assert.ok(cat.totalStars >= 1300, `Expected rich pinpoint starfield >= 1300 stars, got ${cat.totalStars}`);
  for (let i = 0; i < cat.totalStars; i += 1) {
    assert.ok(cat.sr[i] <= 2.0, `Star radius ${cat.sr[i]}px too large (must remain crisp pinpoint)`);
  }

  // Live QQ avatar DOM update on MapLibre user marker
  const prevDoc = globalThis.document;
  try {
    const mk = (tag) => {
      const cls = new Set();
      return {
        tagName: tag.toUpperCase(),
        children: [],
        dataset: {},
        attrs: {},
        textContent: "",
        classList: { add: (c) => cls.add(c), remove: (c) => cls.delete(c), contains: (c) => cls.has(c) },
        setAttribute(k, v) { this.attrs[k] = v; },
        addEventListener(ev, fn) { this[`_on_${ev}`] = fn; },
        appendChild(ch) { this.children.push(ch); },
      };
    };
    globalThis.document = { createElement: mk };
    const pin = avatarMod.buildUserPinElement({ avatarSrc: "", mode: "auto_qq" });
    assert.equal(pin.textContent, "你");
    // Simulate async /api/avatar/user?data=1 arriving -> immediate swap to circular avatar IMG!
    avatarMod.updateUserPinElement(pin, { avatarSrc: "data:image/jpeg;base64,/9j/4AAQ", mode: "auto_qq" });
    assert.equal(pin.children.length, 1);
    assert.equal(pin.children[0].tagName, "IMG");
    assert.ok(pin.classList.contains("has-photo"));
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }

  // Topbar distance pill never clips at 1280px-1440px
  assert.ok(layoutCss.includes("flex-shrink: 0;") && layoutCss.includes("max-width: none;"), "Topbar .mc-distance-pill must resist clipping");
});

// 6. Real visible Fog-of-War, unified Photo Wall Drawer & live Memory Capsules
test("Visible Fog-of-War veil + unlocked halos, unified Photo Wall & real Memory Capsules synergy", () => {
  const sampleState = {
    showFog: true,
    world: { world_familiarity: "mostly_known", discovered_place_ids: ["p1"] },
    scene_snapshot: { place_id: "p1" },
    places: [
      { place_id: "p1", name: "湖畔公寓", city: "苏黎世", lat: 47.3769, lng: 8.5417, fog_state: "home" },
      { place_id: "p2", name: "老城咖啡馆", city: "苏黎世", lat: 47.3712, lng: 8.5425, fog_state: "visited" },
      { place_id: "p3", name: "山顶天文台", city: "苏黎世", lat: 47.3501, lng: 8.4910, fog_state: "heard" },
    ],
  };
  const stats = toolsMod.computeFogExplorationStats(sampleState);
  assert.equal(stats.litCount, 2);
  assert.equal(stats.totalCount, 3);
  assert.equal(stats.fogActive, true);

  const fog = toolsMod.buildFogOfWarGeoJson(sampleState);
  assert.equal(fog.veilFeatures.length, 1, "Fog veil polygon must be generated when showFog=true");
  assert.ok(fog.veilFeatures[0].geometry.coordinates.length >= 2, "Fog veil must punch unlocked hole(s) around lit landmarks");
  assert.ok(fog.haloFeatures.length >= 1, "Luminous unlocked halos must surround lit landmarks");

  const fogOff = toolsMod.buildFogOfWarGeoJson({ ...sampleState, showFog: false });
  assert.equal(fogOff.veilFeatures.length, 0);
  assert.equal(fogOff.haloFeatures.length, 0);

  // Unified photos normalizer combines uploaded photos + Travel Album scenes
  const placeMap = new Map(sampleState.places.map((p) => [p.place_id, p]));
  const unified = photoMod.normalizeUnifiedPhotos(
    [{ photo_id: "up_1", place_id: "p1", caption: "窗外晨光", image_url: "./api/photos/up_1", source: "upload", created_at: "2026-12-02T08:00:00Z" }],
    [],
    [{ entry_id: "alb_1", place_id: "p2", place_name: "老城咖啡馆", city: "苏黎世", cache_key: "ck1", caption: "手冲拿铁", created_at: "2026-12-01T15:00:00Z" }],
    placeMap
  );
  assert.equal(unified.length, 2);
  assert.equal(unified[0].source, "upload");
  assert.equal(unified[1].source, "album");
  assert.equal(unified[1].lat, 47.3712);

  // Indoor furniture popover integrates real bridged memory summary
  const furnMeta = livingMod.getFurnitureInteractionMeta(
    { type: "piano", label: "立式钢琴" },
    { room_id: "r1", name: "琴房" },
    [{ id: "m1", title: "雨夜练琴", summary: "我们在立式钢琴旁听完了一整首夜曲", source: "memory_companion" }]
  );
  assert.ok(furnMeta.memorySnippet.includes("雨夜练琴") && furnMeta.memorySnippet.includes("夜曲"));
});

// 7. Google-Earth Cinematic Silky Animations for 🎯 & ❤
test("Cinematic Google-Earth flyTo duration > 1200ms, parabolic curve & cancellable 360° orbit", () => {
  const flyOpts = camMod.buildCinematicFlyOptions({ center: [8.5417, 47.3769], zoom: 15.0 });
  assert.ok(flyOpts.duration >= 1800, `Expected cinematic duration >= 1800ms, got ${flyOpts.duration}`);
  assert.ok(flyOpts.curve >= 1.5, `Expected parabolic curve >= 1.5, got ${flyOpts.curve}`);
  assert.ok(flyOpts.speed <= 0.75, `Expected silky speed <= 0.75, got ${flyOpts.speed}`);
  assert.equal(flyOpts.essential, true);

  let lastFly = null;
  let moveEndHandler = null;
  const fakeMap = {
    getCenter: () => ({ lat: 35.6762, lng: 139.6503 }),
    getZoom: () => 5.0,
    getBearing: () => 0,
    getPitch: () => 12,
    getMaxZoom: () => 19,
    getMinZoom: () => 1.3,
    flyTo: (o) => { lastFly = o; },
    easeTo: () => {},
    jumpTo: () => {},
    once: (ev, fn) => { if (ev === "moveend") moveEndHandler = fn; },
    off: () => {},
  };
  const cam = new camMod.CinematicCameraController({
    getMap: () => fakeMap,
    getState: () => ({ config: { lite_performance_mode: false } }),
  });

  const targetRes = cam.cinematicTargetOrbit({ lat: 47.3769, lng: 8.5417, zoom: 15.2, label: "我的位置" });
  assert.ok(targetRes.duration > 1200, "🎯 Target flyTo must exceed 1200ms");
  assert.equal(lastFly.essential, true);
  assert.ok(typeof moveEndHandler === "function", "🎯 Target must chain smooth orbital sweep on arrival");
  moveEndHandler();
  assert.equal(cam.orbiting, true);
  cam.stopOrbit();
  assert.equal(cam.orbiting, false);

  const swoopRes = cam.cinematicCompanionSwoop({ lat: 47.3769, lng: 8.5417, roleName: "伙伴", placeName: "湖畔书屋" });
  assert.ok(swoopRes.duration > 1200 && swoopRes.curve >= 1.55, "❤ Companion swoop must use silky parabolic flyTo");
  cam.destroy();
});

// 8. Luxury Apple Maps / Botanical Layer Tile & Dual-Theme Balanced 2×2 Popover
test("Custom miniature SVG thumbnails, balanced 2x2 style grid & dual-theme Layer Popover", () => {
  assert.equal(artMod.LAYER_MODE_CARDS_2X2.length, 4, "Layer popover must use balanced 2x2 card grid (4 cards)");
  for (const mode of ["vector3d", "satellite", "night", "sentinel2", "classic", "offline"]) {
    const svg = artMod.getStyleThumbSvg(mode);
    assert.ok(svg.includes("<svg") && svg.includes("</svg>"), `Missing crisp inline SVG art for mode: ${mode}`);
  }
  assert.ok(!mapViewsCss.includes("grid-column: span 2"), "Legacy awkward full-width middle row span must be removed");
  assert.ok(
    mapViewsCss.includes(".mc-ge-layer-popover") &&
      mapViewsCss.includes("background: var(--mc-surface-raised);") &&
      mapViewsCss.includes(".mc-ge-lp-route-seg"),
    "Layer popover must adapt to Light & Dark themes via semantic tokens and style 3-way route mode selector"
  );
});

// 9. Shift+Left-Click Drag matches MapLibre GL v5 native Right-Click Drag direction & prevents boxZoom conflict
test("Shift+Left drag matches MapLibre native Right-Click drag on bearing & pitch and disables boxZoom", () => {
  // Reference MapLibre GL v5 native Right-Click MouseRotateHandler + MousePitchHandler
  const nativeRightClickDeltas = (lastPt, curPt, centerPt) => {
    let bearingDelta;
    if (Math.abs(centerPt.y - lastPt.y) > 100) {
      const rx = curPt.x - centerPt.x;
      const ry = curPt.y - centerPt.y;
      const ix = lastPt.x - centerPt.x;
      const iy = curPt.y - centerPt.y;
      bearingDelta = (Math.atan2(rx * iy - ry * ix, rx * ix + ry * iy) * 180) / Math.PI;
    } else {
      bearingDelta = (curPt.x - lastPt.x) * 0.8;
      if (curPt.y < centerPt.y) bearingDelta = -bearingDelta;
    }
    const pitchDelta = (curPt.y - lastPt.y) * -0.5;
    return { bearingDelta, pitchDelta };
  };

  const center = { x: 720, y: 450 };
  const dragSamples = [
    // Center drag (+dx, +dy)
    { last: { x: 720, y: 450 }, cur: { x: 800, y: 500 } },
    // Lower half drag (+dx, +dy) -> beyond 100px threshold
    { last: { x: 720, y: 620 }, cur: { x: 800, y: 670 } },
    // Upper half drag (+dx, +dy) -> beyond 100px threshold
    { last: { x: 720, y: 260 }, cur: { x: 800, y: 310 } },
    // Center drag (-dx, -dy)
    { last: { x: 720, y: 460 }, cur: { x: 640, y: 410 } },
  ];

  for (const { last, cur } of dragSamples) {
    const shiftLeft = controls3dMod.computeNativeOrbitDragDeltas(last, cur, center);
    const nativeRight = nativeRightClickDeltas(last, cur, center);
    assert.equal(Math.sign(shiftLeft.bearingDelta), Math.sign(nativeRight.bearingDelta));
    assert.equal(Math.sign(shiftLeft.pitchDelta), Math.sign(nativeRight.pitchDelta));
    assert.ok(Math.abs(shiftLeft.bearingDelta - nativeRight.bearingDelta) < 1e-9);
    assert.ok(Math.abs(shiftLeft.pitchDelta - nativeRight.pitchDelta) < 1e-9);
  }

  // Verify live attachGoogleEarthControls wiring: disables boxZoom, blocks mousedown, updates bearing/pitch identically
  const canvasListeners = new Map();
  const winListeners = new Map();
  const prevWin = globalThis.window;
  globalThis.window = {
    addEventListener: (ev, fn) => {
      if (!winListeners.has(ev)) winListeners.set(ev, []);
      winListeners.get(ev).push(fn);
    },
    removeEventListener: () => {},
  };
  try {
    let boxZoomDisabled = false;
    let bearing = 10;
    let pitch = 45;
    const fakeCanvas = {
      classList: { add: () => {}, remove: () => {} },
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 1440, height: 900 }),
      addEventListener: (ev, fn) => {
        if (!canvasListeners.has(ev)) canvasListeners.set(ev, []);
        canvasListeners.get(ev).push(fn);
      },
      removeEventListener: () => {},
      setPointerCapture: () => {},
      releasePointerCapture: () => {},
    };
    const fakeMap = {
      getCanvasContainer: () => fakeCanvas,
      boxZoom: { disable: () => { boxZoomDisabled = true; } },
      getCenter: () => ({ lng: 139.7, lat: 35.68 }),
      project: () => ({ x: 720, y: 450 }),
      getZoom: () => 14,
      getBearing: () => bearing,
      getPitch: () => pitch,
      getMaxPitch: () => 80,
      stop: () => {},
      jumpTo: (opts) => {
        if (typeof opts.bearing === "number") bearing = opts.bearing;
        if (typeof opts.pitch === "number") pitch = opts.pitch;
      },
      easeTo: () => {},
      on: () => {},
      off: () => {},
    };

    const controls = controls3dMod.attachGoogleEarthControls(fakeMap, fakeCanvas, {
      isHintDismissed: () => true,
    });
    assert.equal(boxZoomDisabled, true, "attachGoogleEarthControls must disable MapLibre boxZoom");

    // mousedown capture must block Shift+Left from reaching MapLibre boxZoom/dragPan
    let mouseDownPrevented = false;
    let mouseDownStopped = false;
    for (const fn of canvasListeners.get("mousedown") || []) {
      fn({
        button: 0,
        shiftKey: true,
        ctrlKey: false,
        preventDefault: () => { mouseDownPrevented = true; },
        stopPropagation: () => { mouseDownStopped = true; },
        stopImmediatePropagation: () => {},
      });
    }
    assert.equal(mouseDownPrevented, true, "Shift+Left mousedown must call preventDefault");
    assert.equal(mouseDownStopped, true, "Shift+Left mousedown must call stopPropagation");

    // Drag (+80, +50) from center (720, 450) with Shift+Left -> must match native right-click (+bearing, -pitch)
    for (const fn of canvasListeners.get("pointerdown") || []) {
      fn({
        button: 0,
        shiftKey: true,
        ctrlKey: false,
        clientX: 720,
        clientY: 450,
        pointerId: 1,
        preventDefault: () => {},
        stopPropagation: () => {},
        stopImmediatePropagation: () => {},
      });
    }
    for (const fn of winListeners.get("pointermove") || []) {
      fn({ clientX: 800, clientY: 500, preventDefault: () => {} });
    }
    for (const fn of winListeners.get("pointerup") || []) {
      fn({});
    }

    const expected = nativeRightClickDeltas({ x: 720, y: 450 }, { x: 800, y: 500 }, { x: 720, y: 450 });
    assert.equal(Math.sign(bearing - 10), Math.sign(expected.bearingDelta), "Shift+Left bearing sign must match Right-Click");
    assert.equal(Math.sign(pitch - 45), Math.sign(expected.pitchDelta), "Shift+Left pitch sign must match Right-Click");
    assert.ok(Math.abs(bearing - (10 + expected.bearingDelta)) < 1e-6);
    assert.ok(Math.abs(pitch - (45 + expected.pitchDelta)) < 1e-6);
    controls.destroy();
  } finally {
    globalThis.window = prevWin;
  }
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

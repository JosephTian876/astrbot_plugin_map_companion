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

const controlsMod = await import(new URL(`file:///${path.join(JS_DIR, "map-controls-3d.js").replace(/\\/g, "/")}`));
const hudMod = await import(new URL(`file:///${path.join(JS_DIR, "map-google-earth-hud.js").replace(/\\/g, "/")}`));
const toolsMod = await import(new URL(`file:///${path.join(JS_DIR, "map-earth-tools.js").replace(/\\/g, "/")}`));
const svMod = await import(new URL(`file:///${path.join(JS_DIR, "map-streetview-modal.js").replace(/\\/g, "/")}`));
const engineMod = await import(new URL(`file:///${path.join(JS_DIR, "map-engine-manager.js").replace(/\\/g, "/")}`));
const archMod = await import(new URL(`file:///${path.join(JS_DIR, "indoor-architect-panel.js").replace(/\\/g, "/")}`));

console.log("=== Google-Earth 3D Globe Frontend Verification Suite ===\n");

test("All touched JS modules pass node --check, <= 1,200 lines, 0 unguarded localStorage, 0 personal lore", () => {
  const ownedJs = [
    "map-controls-3d.js",
    "map-google-earth-hud.js",
    "map-earth-tools.js",
    "map-streetview-modal.js",
    "map-engine-manager.js",
  ];
  const ownedOther = [
    path.join(STYLES_DIR, "map-views.css"),
    path.join(REPO_ROOT, "core", "tile_cache.py"),
    path.join(REPO_ROOT, "core", "geo_gateway.py"),
    path.join(REPO_ROOT, "core", "proxy_config.py"),
    path.join(REPO_ROOT, "THIRD_PARTY_NOTICES.md"),
  ];
  const forbiddenLore = [
    "\u7ef4\u4e5f\u7eb3",
    "Vie" + "nna",
    "vie" + "nna_copper",
    "\u51ac\u9a6c",
    "\u548c\u7eb1",
    "\u897f\u5b89",
  ];

  for (const file of ownedJs) {
    const full = path.join(JS_DIR, file);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${file} exceeds 1,200 line cap (${lines})`);
    assert.ok(!/\blocalStorage\b/.test(src), `${file} must NOT touch localStorage directly`);
    for (const term of forbiddenLore) {
      assert.ok(!src.includes(term), `${file} contains forbidden personal lore: ${term}`);
    }
  }
  for (const full of ownedOther) {
    const src = fs.readFileSync(full, "utf8");
    for (const term of forbiddenLore) {
      assert.ok(!src.includes(term), `${path.basename(full)} contains forbidden personal lore: ${term}`);
    }
  }
});

test("Solar astronomical subsolar math, Rayleigh sky & terminator GeoJSON accuracy", () => {
  const marEq = controlsMod.computeSubsolarPoint(new Date("2026-03-20T14:46:00Z"));
  const junSol = controlsMod.computeSubsolarPoint(new Date("2026-06-21T08:24:00Z"));
  const decSol = controlsMod.computeSubsolarPoint(new Date("2026-12-21T20:50:00Z"));

  assert.ok(Math.abs(marEq.lat) < 0.25, `March equinox declination off: ${marEq.lat}`);
  assert.ok(Math.abs(junSol.lat - 23.44) < 0.25, `June solstice declination off: ${junSol.lat}`);
  assert.ok(Math.abs(decSol.lat + 23.44) < 0.25, `Dec solstice declination off: ${decSol.lat}`);

  // Real day/night vs bright always-lit mode
  const zurichMidnight = controlsMod.computeSolarSkyAndLight(47.3769, 8.5417, {
    date: new Date("2026-06-21T23:30:00Z"),
    realDayNight: true,
    layerMode: "satellite",
  });
  const zurichBright = controlsMod.computeSolarSkyAndLight(47.3769, 8.5417, {
    date: new Date("2026-06-21T23:30:00Z"),
    realDayNight: false,
    layerMode: "satellite",
  });
  assert.equal(zurichMidnight.phase, "night");
  assert.equal(zurichBright.phase, "day");
  assert.equal(zurichBright.phaseLabel, "常亮清晰");
  assert.ok(zurichMidnight.sky["sky-color"]);
  assert.equal(zurichMidnight.sky["atmosphere-blend"], 0);
  assert.equal(zurichMidnight.light.anchor, "map");
  assert.equal(zurichMidnight.light.position.length, 3);

  // Terminator polygons valid & closed at equinox, summer & winter:
  // 3 feathered night bands + 1 subtle sunset rim (ZERO washed-out white daylight polygon!)
  for (const [lat, lng] of [[0, 0], [23.44, 54], [-23.44, -120]]) {
    const fc = controlsMod.buildSolarTerminatorGeoJson(lat, lng, 180);
    assert.equal(fc.type, "FeatureCollection");
    assert.equal(fc.features.length, 4);
    const polys = fc.features.filter((f) => f.geometry.type === "Polygon" || f.geometry.type === "MultiPolygon");
    assert.equal(polys.length, 3);
    for (const feat of polys) {
      assert.ok(
        ["twilight_outer", "twilight", "night"].includes(feat.properties.band),
        `Terminator must only emit night/twilight bands, got ${feat.properties.band}`
      );
      const rings =
        feat.geometry.type === "MultiPolygon"
          ? feat.geometry.coordinates.map((p) => p[0])
          : [feat.geometry.coordinates[0]];
      let totalVerts = 0;
      for (const ring of rings) {
        totalVerts += ring.length;
        assert.deepEqual(ring[0], ring[ring.length - 1], "Terminator strip ring must be closed");
        for (const [lon, lat] of ring) {
          assert.ok(lon >= -180.01 && lon <= 180.01, `Invalid lon ${lon}`);
          assert.ok(lat >= -85.0 && lat <= 85.0, `Terminator lat ${lat} must stay within Web Mercator safe bounds`);
        }
      }
      assert.ok(totalVerts >= 180, `Expected smooth >=180 total terminator vertices, got ${totalVerts}`);
    }
    const rim = fc.features.find((f) => f.geometry.type === "LineString");
    assert.ok(rim && rim.geometry.coordinates.length >= 180);
  }
});

test("Google-Earth telemetry: DMS formatting, camera altitude, cartographic scale bar & geodesic ruler", () => {
  const dms = hudMod.formatDmsCoord(54.842164, 34.787144);
  assert.equal(dms, `54°50'31.79"N 34°47'13.72"E`);
  assert.equal(hudMod.formatDmsCoord(-33.8568, -122.4783), `33°51'24.48"S 122°28'41.88"W`);

  const altGlobe = hudMod.computeCameraAltitudeMeters(1.5, 35, 800);
  const altCity = hudMod.computeCameraAltitudeMeters(15.5, 47.37, 800);
  assert.ok(altGlobe > 15_000_000, `Expected space altitude > 15,000 km, got ${altGlobe}`);
  assert.ok(altCity < 3_000, `Expected city altitude < 3 km, got ${altCity}`);
  assert.match(hudMod.formatCameraAltitudeZh(altGlobe), /^相机: [\d,]+ 公里$/);
  assert.match(hudMod.formatCameraAltitudeZh(340), /^相机: 340 米$/);

  const scaleSpace = hudMod.computeScaleBarSpec(2.0, 35, 108);
  const scaleStreet = hudMod.computeScaleBarSpec(16.0, 47.37, 108);
  assert.ok(scaleSpace.label.endsWith("公里") && scaleSpace.widthPx <= 108);
  assert.ok(scaleStreet.label.endsWith("米") && scaleStreet.widthPx <= 108);

  const parsedDms = hudMod.parseClientCoordinateQuery(`54°50'31.79"N 34°47'13.72"E`);
  assert.ok(parsedDms && Math.abs(parsedDms.lat - 54.842164) < 1e-4);
  const parsedDec = hudMod.parseClientCoordinateQuery("1.3521, 103.8198");
  assert.ok(parsedDec && Math.abs(parsedDec.lng - 103.8198) < 1e-4);

  // Geodesic path Zurich -> Singapore (~10,300 km)
  const km = hudMod.computeGeodesicPathDistanceKm(
    [{ lat: 47.3769, lng: 8.5417 }, { lat: 1.3521, lng: 103.8198 }],
    engineMod.haversineDistanceKm
  );
  assert.ok(km > 10000 && km < 10600, `Unexpected Zurich-Singapore distance: ${km}`);
});

test("Cinematic parabolic flyTo & great-circle arc geometry", () => {
  // Long inter-continental flight: Zurich -> San Francisco
  const longFlight = engineMod.computeParabolicFlightOptions(
    { lat: 47.3769, lng: 8.5417 },
    { lat: 37.7749, lng: -122.4194 },
    14.2
  );
  assert.equal(longFlight.isParabolic, true);
  assert.equal(longFlight.curve, 1.65);
  assert.equal(longFlight.speed, 0.85);
  assert.equal(longFlight.pitch, 62);

  // Short local hop (< 80 km)
  const shortHop = engineMod.computeParabolicFlightOptions(
    { lat: 47.3769, lng: 8.5417 },
    { lat: 47.39, lng: 8.56 },
    15.0
  );
  assert.equal(shortHop.isParabolic, false);
  assert.equal(shortHop.curve, 1.35);

  // Great-circle arc between Zurich & San Francisco arches northward over Greenland/Iceland
  const arc = engineMod.greatCircleGeoCoords(47.3769, 8.5417, 37.7749, -122.4194, 48);
  assert.equal(arc.length, 49);
  assert.ok(Math.abs(arc[0][1] - 47.3769) < 1e-3);
  assert.ok(Math.abs(arc[48][1] - 37.7749) < 1e-3);
  const maxLat = Math.max(...arc.map((p) => p[1]));
  assert.ok(maxLat > 62, `Great-circle Zurich-SF arc should reach high northern latitude, got ${maxLat}`);
});

test("Style normalization clamps raster-dem maxzoom=12 (hillshade z6-z11), raster<=18, vector=14 and rewrites mcbridge:// with ZERO CARTO", () => {
  const style = controlsMod.buildClientNightStyle((s) => `/api/tiles/${s}/{z}/{x}/{y}`);
  style.sources["world-terrain-dem"].maxzoom = 20;
  const norm = engineMod.normalizeStyleTileUrls(style, true);
  assert.equal(norm.sources["world-terrain-dem"].maxzoom, 12);
  assert.equal(norm.sources["world-hillshade-dem"].minzoom, 6);
  assert.equal(norm.sources["world-hillshade-dem"].maxzoom, 11);
  assert.equal(norm.sources["world-terrain-dem"].tiles[0], "mcbridge://tiles/aws_terrarium/{z}/{x}/{y}");
  assert.ok(norm.sources["companion-basemap"].maxzoom <= 18);
  assert.equal(norm.sources["companion-basemap"].tiles[0], "mcbridge://tiles/esri_dark_gray/{z}/{x}/{y}");
  assert.ok(!JSON.stringify(norm).toLowerCase().includes("carto"), "Zero CARTO URLs permitted");

  const classic = controlsMod.buildClientClassicStyle((s) => `/api/tiles/${s}/{z}/{x}/{y}`);
  assert.equal(classic.metadata.mc_style_mode, "classic");
  assert.equal(classic.sources["world-terrain-dem"].encoding, "terrarium");
  assert.ok(!JSON.stringify(classic).toLowerCase().includes("carto"), "Zero CARTO URLs permitted in classic style");
  assert.ok(norm.sources["nasa-black-marble"], "Night style must include NASA VIIRS Black Marble");
  assert.equal(norm.sources["nasa-black-marble"].maxzoom, 8);

  const s2 = controlsMod.buildClientSentinel2Style((s) => `/api/tiles/${s}/{z}/{x}/{y}`);
  assert.equal(s2.metadata.mc_style_mode, "sentinel2");
  assert.equal(s2.sources["companion-basemap"].maxzoom, 14);
  assert.ok(s2.sources["companion-basemap"].tiles[0].includes("eox_sentinel2"));
  const hs = s2.layers.find((l) => l.id === "world-terrain-hillshade");
  assert.equal(hs.paint["hillshade-method"], "combined");

  assert.ok(controlsMod.CHINESE_GLOBAL_LABELS.some((l) => l.name === "北冰洋" && l.kind === "ocean"));
  assert.ok(controlsMod.CHINESE_GLOBAL_LABELS.some((l) => l.name === "瑞士" && l.kind === "country"));
});

test("Phase 2 Earth Tools: Terrarium RGB elevation, spherical polygon area, SVG profile, gold graticule, shortcuts & 6-DOF hash", () => {
  // 1. Terrarium RGB decoding (R*256 + G + B/256) - 32768
  assert.equal(toolsMod.decodeTerrariumRgbMeters(128, 0, 0), 0);
  assert.equal(toolsMod.decodeTerrariumRgbMeters(142, 192, 0), 3776);
  assert.ok(Math.abs(toolsMod.decodeTerrariumRgbMeters(162, 144, 220) - 8848.859375) < 0.01);
  assert.equal(toolsMod.decodeTerrariumRgbMeters(126, 86, 0), -426);

  // 2. Spherical polygon area (1° x 1° equatorial square ≈ 12,364 km²) & closed perimeter
  const eqSquare = [
    { lat: 0, lng: 0 },
    { lat: 0, lng: 1 },
    { lat: 1, lng: 1 },
    { lat: 1, lng: 0 },
  ];
  const areaKm2 = toolsMod.computeSphericalPolygonAreaKm2(eqSquare);
  assert.ok(areaKm2 > 12200 && areaKm2 < 12450, `Unexpected equatorial 1x1 deg area: ${areaKm2}`);
  assert.equal(toolsMod.computeSphericalPolygonAreaKm2([{ lat: 0, lng: 0 }, { lat: 1, lng: 1 }]), 0);
  const perim = toolsMod.computeClosedPerimeterKm(eqSquare, engineMod.haversineDistanceKm);
  assert.ok(perim > 440 && perim < 448, `Unexpected equatorial 1x1 deg perimeter: ${perim}`);

  // 3. Elevation profile SVG with min / median / max stats
  const prof = toolsMod.buildElevationProfileSvg([410, 820, 1450, 980, 620], { unitSystem: "metric" });
  assert.ok(prof && prof.svg.includes("<svg") && prof.svg.includes("<path"));
  assert.equal(prof.stats.min, 410);
  assert.equal(prof.stats.median, 820);
  assert.equal(prof.stats.max, 1450);
  assert.ok(prof.summaryText.includes("最低 410m") && prof.summaryText.includes("中位 820m") && prof.summaryText.includes("最高 1,450m"));

  // 4. Gold Reference Parallels + 10° Graticule GeoJSON
  const grat = toolsMod.buildGraticuleGeoJson(10);
  const refLabels = grat.lines.features.filter((f) => f.properties.kind === "reference").map((f) => f.properties.label);
  for (const expected of ["赤道 (0°)", "北回归线 (23.4°N)", "南回归线 (23.4°S)", "北极圈 (66.6°N)", "南极圈 (66.6°S)"]) {
    assert.ok(refLabels.includes(expected), `Missing gold reference parallel: ${expected}`);
  }
  assert.ok(grat.lines.features.filter((f) => f.properties.kind === "grid").length >= 45);

  // 5. Coordinate & unit toggles, mode-conflict guardrails, 6-DOF hash, neutral wonders & input guard
  assert.equal(toolsMod.formatCoordByMode(47.3769, 8.5417, "decimal"), "47.3769°N, 8.5417°E");
  assert.match(toolsMod.formatDistanceByUnit(10, "imperial"), /英里$/);
  assert.match(toolsMod.formatAreaByUnit(10, "imperial"), /平方英里$/);
  assert.match(toolsMod.formatElevationByUnit(1000, "imperial"), /英尺$/);

  const guard = toolsMod.resolveModeConflictGuardrails({ nextMode: "vector3d", cloudsEnabled: true });
  assert.equal(guard.cloudsEnabled, false);
  assert.ok(guard.notice.length > 0);

  const parsedHash = toolsMod.parseEarthViewHash("#earth=47.3769,8.5417,13.80,-16.0,56.0");
  assert.deepEqual(parsedHash, { lat: 47.3769, lng: 8.5417, zoom: 13.8, bearing: -16, pitch: 56 });

  assert.ok(toolsMod.WORLD_WONDERS_CATALOG.length >= 10);
  const w1 = toolsMod.pickRandomWorldWonder("matterhorn");
  assert.notEqual(w1.id, "matterhorn");
  assert.equal(toolsMod.isTypingTarget({ tagName: "INPUT" }), true);
  assert.equal(toolsMod.isTypingTarget({ tagName: "DIV", isContentEditable: false }), false);

  // 6. Panoramax & KartaView feature normalizers
  const panoItems = svMod.normalizePanoramaxFeatures({
    features: [{ id: "p1", geometry: { coordinates: [8.54, 47.37] }, properties: { "pers:interior_orientation": { field_of_view: 360 }, "view:azimuth": 120 }, assets: { sd: { href: "https://images.panoramax.basi.re/derivates/p1/sd.jpg" } } }],
  }, 47.37, 8.54);
  assert.equal(panoItems.length, 1);
  assert.equal(panoItems[0].is360, true);

  const kvItems = svMod.normalizeKartaViewRows({
    result: { data: [{ id: "k1", lat: 47.37, lng: 8.54, projection: "EQUIRECTANGULAR", fileurlProc: "https://api.kartaview.org/2.0/photo/k1.jpg" }] },
  }, 47.37, 8.54);
  assert.equal(kvItems.length, 1);
  assert.equal(kvItems[0].is360, true);
});

await testAsync("MapEngineManager: 3D terrain toggle, error isolation, luminous arc & CesiumJS Photorealistic 3D mount/fallback", async () => {
  const sources = new Map();
  const layers = new Map();
  let lastTerrain = null;
  let lastSky = null;
  let lastLight = null;
  let lastFlyTo = null;
  const styleCallOrder = [];
  let mockZoom = 4.2;
  const fakeMap = {
    getZoom: () => mockZoom,
    getMaxZoom: () => 19.0,
    getMinZoom: () => 1.3,
    getBearing: () => 0,
    getPitch: () => 56,
    getCenter: () => ({ lat: 47.3769, lng: 8.5417 }),
    getStyle: () => ({ layers: [...layers.values()] }),
    getSource: (id) => sources.get(id) || null,
    addSource: (id, def) => sources.set(id, { ...def, setData(d) { this._data = d; } }),
    getLayer: (id) => layers.get(id) || null,
    addLayer: (def) => layers.set(def.id, { ...def, _layout: { ...(def.layout || {}) }, _paint: { ...(def.paint || {}) } }),
    moveLayer: (id) => {
      if (layers.has(id)) {
        const val = layers.get(id);
        layers.delete(id);
        layers.set(id, val);
      }
    },
    setLayoutProperty: (id, k, v) => { if (layers.has(id)) layers.get(id)._layout[k] = v; },
    setPaintProperty: (id, k, v) => { if (layers.has(id)) layers.get(id)._paint[k] = v; },
    setTerrain: (t) => { lastTerrain = t; styleCallOrder.push(["setTerrain", t]); },
    setStyle: (s, opts) => { styleCallOrder.push(["setStyle", opts]); },
    setSky: (s) => { lastSky = s; },
    setLight: (l) => { lastLight = l; },
    flyTo: (opts) => { lastFlyTo = opts; },
    easeTo: () => {},
    resize: () => {},
    remove: () => {},
  };

  // Simulate sandboxed iframe SecurityError on window.localStorage getter
  const prevWin = globalThis.window;
  const fakeSlot = { id: "slot-tier3-cesium", classList: { toggle() {} } };
  try {
    const sandboxWin = { location: { origin: "null", href: "about:srcdoc", search: "" } };
    Object.defineProperty(sandboxWin, "localStorage", {
      get() { throw new DOMException("Sandboxed iframe SecurityError", "SecurityError"); },
      configurable: true,
    });
    globalThis.window = sandboxWin;

    const mgr = new engineMod.MapEngineManager(
      { slotTier0: { id: "slot-tier0-canvas", classList: { toggle() {} } }, slotTier1: { id: "slot-tier1-maplibre", classList: { toggle() {} } }, slotTier3: fakeSlot },
      {}
    );
    mgr.activeTier = "tier1_maplibre";
    mgr.mlMap = fakeMap;
    mgr.mlReady = true;
    mgr.state = { config: { lite_performance_mode: true }, scene_snapshot: { latitude: 47.3769, longitude: 8.5417 } };

    // 1. Dynamic Terrain gating: z=4.2 (<5.5) detaches DEM mesh for 60fps globe spin; z=8.0 (>=5.5) activates 1.35x terrain!
    mgr._ensureTerrainAndHillshade();
    assert.equal(sources.get("world-terrain-dem").encoding, "terrarium");
    assert.equal(sources.get("world-terrain-dem").maxzoom, 12);
    assert.equal(sources.has("world-hillshade-dem"), false, "Must deduplicate duplicate world-hillshade-dem source onto shared world-terrain-dem");
    assert.equal(lastTerrain, null, "Terrain mesh must sleep at space zoom (<5.5) for 60fps globe drag");

    mockZoom = 8.0;
    mgr._applyTerrainState();
    assert.deepEqual(lastTerrain, { source: "world-terrain-dem", exaggeration: 1.35 });

    mgr.toggleTerrain(false);
    assert.equal(lastTerrain, null);
    mgr.toggleTerrain(true);
    assert.deepEqual(lastTerrain, { source: "world-terrain-dem", exaggeration: 1.35 });

    // 1b. _safeSetStyle MUST detach terrain BEFORE calling setStyle({ diff: false }) & clear mlReady
    styleCallOrder.length = 0;
    mgr._safeSetStyle({ version: 8, sources: {}, layers: [] });
    assert.equal(mgr.mlReady, false);
    assert.deepEqual(styleCallOrder, [["setTerrain", null], ["setStyle", { diff: false }]]);
    mgr.mlReady = true;

    // 2. Vector layers + luminous line-gradient great-circle arc + solar lighting
    mgr._ensureMapLibreVectorLayers();
    assert.equal(sources.get("mc-distance-arc").lineMetrics, true);
    assert.ok(Array.isArray(layers.get("mc-distance-line").paint["line-gradient"]));
    mgr._applySolarLighting(new Date("2026-06-21T11:30:00Z"));
    assert.ok(lastSky && lastLight);

    // 3. Geodesic ruler adds 3 points -> polygon fill + perimeter/area + elevation profile
    mgr.measureToPlace({ name: "新加坡", lat: 1.3521, lng: 103.8198 });
    assert.equal(mgr.measurePoints.length, 2);
    assert.equal(sources.get("mc-measure-line")._data.features.length, 1);
    mgr.addMeasurePoint(35.6762, 139.6503);
    assert.equal(sources.get("mc-measure-fill")._data.features.length, 1);
    mgr.clearMeasure();
    assert.equal(mgr.measurePoints.length, 0);

    // 3b. Weather clouds overlay, gold graticule & 4 detail presets
    mgr.toggleWeatherClouds(true);
    assert.ok(sources.has("nasa-modis-clouds") && sources.has("nasa-imerg-precip"));
    mgr.toggleGraticule(true);
    assert.ok(sources.has("mc-graticule-lines") && layers.has("mc-graticule-gold"));
    mgr.setDetailPreset("clean");
    assert.equal(mgr.labelsEnabled, false);
    mgr.setDetailPreset("everything");
    assert.equal(mgr.labelsEnabled, true);
    assert.equal(mgr.satBuildingsEnabled, true);

    // 4. Terrain errors degrade terrain WITHOUT tripping fatal Tier-0 fallback
    for (let i = 0; i < 5; i++) mgr._handleMapLibreError({ sourceId: "world-terrain-dem", error: { message: "503" } });
    assert.equal(mgr.terrainDegraded, true);
    assert.equal(lastTerrain, null);
    assert.equal(mgr.activeTier, "tier1_maplibre");

    // 5. Esri label errors auto-fallback to zero-CARTO labels WITHOUT tripping fatal Tier-0 fallback
    for (let i = 0; i < 5; i++) mgr._handleMapLibreError({ sourceId: "esri-ref-labels", error: { message: "503" } });
    assert.equal(mgr.labelsFallbackApplied, true);
    assert.ok(sources.has("world-fallback-labels-src"));
    assert.ok(!JSON.stringify([...sources.values()]).toLowerCase().includes("carto"));
    assert.equal(mgr.activeTier, "tier1_maplibre");

    // 6. Parabolic flyTo across continents
    mgr.flyTo(37.7749, -122.4194, 14.2);
    assert.equal(lastFlyTo.curve, 1.65);
    assert.equal(lastFlyTo.pitch, 62);

    // 7. CesiumJS Photorealistic 3D mount with mocked Cesium runtime
    let createdGoogleKey = null;
    let addedPrimitives = 0;
    sandboxWin.Cesium = {
      Ion: { defaultAccessToken: "" },
      SkyAtmosphere: class {},
      Cartesian3: { fromDegrees: (lon, lat, alt) => ({ lon, lat, alt }) },
      Math: { toRadians: (d) => (d * Math.PI) / 180 },
      createGooglePhotorealistic3DTileset: async ({ key }) => { createdGoogleKey = key; return { kind: "google3d" }; },
      Viewer: class {
        constructor() {
          this.scene = { globe: { enableLighting: false }, primitives: { add: () => { addedPrimitives += 1; } } };
          this.camera = { flyTo: () => {} };
          this.entities = { add: () => {} };
        }
        destroy() {}
      },
    };
    const viewer = await controlsMod.mountCesiumPhotorealisticGlobe({
      containerEl: fakeSlot,
      googleApiKey: "AIzaSyFakeGoogleKeyForUnitTest",
      center: { lat: 47.3769, lng: 8.5417 },
      roleName: "你的伙伴",
      realDayNight: true,
    });
    assert.ok(viewer);
    assert.equal(createdGoogleKey, "AIzaSyFakeGoogleKeyForUnitTest");
    assert.equal(addedPrimitives, 1);
    assert.equal(viewer.scene.globe.enableLighting, true);
    mgr.destroy();
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

// ==================== v2.3.0 Overhaul Unit Tests ====================
const celestialMod = await import(pathToFileURL(path.join(JS_DIR, "celestial-starfield.js")).href);
const indoorDraftMod = await import(pathToFileURL(path.join(JS_DIR, "indoor-draft-controller.js")).href);
const vwEditorMod = await import(pathToFileURL(path.join(JS_DIR, "virtual-world-editor.js")).href);
const galleryMod = await import(pathToFileURL(path.join(JS_DIR, "scene-art-gallery.js")).href);

test("v2.3.0: Ocean depth formatting, top-layer route elevation, 3D starfield projection, indoor & virtual world draft managers", () => {
  // 1. Negative elevation -> 海深 X 米, ~0 -> 海平面
  assert.equal(toolsMod.formatElevationByUnit(-412, "metric"), "海深 412 米");
  assert.equal(toolsMod.formatElevationByUnit(-1250, "metric"), "海深 1,250 米");
  assert.equal(toolsMod.formatElevationByUnit(0, "metric"), "海平面");
  assert.equal(toolsMod.formatElevationByUnit(840, "metric"), "海拔 840 米");

  // 2. Top-layer elevation moves companion route/arc layers to very top of layer stack
  const stack = [
    { id: "background" },
    { id: "mc-edges-casing" },
    { id: "mc-edges-line" },
    { id: "mc-distance-casing" },
    { id: "mc-distance-line" },
    { id: "world-ref-labels" },
    { id: "mc-buildings-extrusion" },
  ];
  const mockLayerMap = {
    getLayer: (id) => stack.find((l) => l.id === id) || null,
    moveLayer: (id) => {
      const idx = stack.findIndex((l) => l.id === id);
      if (idx >= 0) {
        const [item] = stack.splice(idx, 1);
        stack.push(item);
      }
    },
  };
  toolsMod.elevateCompanionOverlayLayers(mockLayerMap);
  const tailIds = stack.slice(-4).map((l) => l.id);
  assert.deepEqual(tailIds, ["mc-edges-casing", "mc-edges-line", "mc-distance-casing", "mc-distance-line"]);

  // 3. 3D Celestial Sphere starfield builds real basis and rotates screen projection with globe camera!
  const b1 = celestialMod.computeCelestialBasis({ lng: 0, lat: 0, bearing: 0, pitch: 0 });
  const b2 = celestialMod.computeCelestialBasis({ lng: 35, lat: 15, bearing: 20, pitch: 10 });
  const p1 = celestialMod.projectCelestialPoint(1, 0, 0, b1, 1000, 600, 720);
  const p2 = celestialMod.projectCelestialPoint(1, 0, 0, b2, 1000, 600, 720);
  assert.ok(p1 && p2, "Celestial star in forward hemisphere must project cleanly");
  assert.ok(Math.hypot(p2.px - p1.px, p2.py - p1.py) > 40, "3D starfield must shift dynamically when camera rotates");

  // 4. IndoorDraftManager: furniture drag wall-snap + door-clearance + undo + atomic save_draft payload
  const sampleSpace = {
    space_id: "sp_1",
    floors: [
      {
        floor_id: "F1",
        label: "1层",
        rooms: [
          {
            room_id: "living",
            name: "客厅",
            x: 40, y: 40, w: 260, h: 180,
            flooring: "oak_plank",
            door: { x: 40, y: 80, orientation: "left", radius: 26 },
            furniture: [{ type: "sofa", label: "沙发", x: 130, y: 110, w: 90, h: 36, rotation: 0 }],
          },
        ],
      },
    ],
  };
  const draft = new indoorDraftMod.IndoorDraftManager();
  assert.equal(draft.isDirty(), false);
  const moved = draft.stageMoveFurniture(sampleSpace, "living", 0, 140, 52);
  assert.equal(moved.y, 48, "Furniture within wallSnapPx must snap flush to inner wall");
  assert.equal(draft.isDirty(), true);
  assert.equal(draft.changeCount, 1);
  const rotated = draft.stageRotateFurniture(sampleSpace, "living", 0);
  assert.equal(rotated.rotation, 90);
  assert.equal(draft.changeCount, 2);
  draft.stageFlooring(sampleSpace, "living", "herringbone");
  const savePayload = draft.buildSavePayload();
  assert.equal(savePayload.action, "save_draft");
  assert.equal(savePayload.rooms[0].flooring, "herringbone");
  assert.equal(savePayload.rooms[0].furniture[0].rotation, 90);
  assert.equal(draft.undo(), true);
  assert.equal(draft.buildSavePayload().rooms[0].flooring, "oak_plank");

  // 5. VirtualWorldEditor: add pin, toggle route, undo & save payload
  const vw = new vwEditorMod.VirtualWorldEditor();
  const baseState = {
    world: { world_id: "mobile_ark", name: "陆行舰" },
    places: [{ place_id: "p1", name: "母港", canvas_x: 0.2, canvas_y: 0.5, kind: "home" }],
    edges: [],
    scene_snapshot: { place_id: "p1" },
  };
  vw.enter(baseState);
  const added = vw.stageAddPin(baseState, 0.72, 0.35);
  assert.equal(vw.getWorkingPlaces(baseState).length, 2);
  vw.stageToggleRoute(baseState, "p1", added.place_id);
  assert.equal(vw.getWorkingEdges(baseState).length, 1);
  const vwPayload = vw.buildSavePayload("mobile_ark", "role_1");
  assert.equal(vwPayload.places.length, 2);
  assert.equal(vwPayload.edges.length, 1);
  assert.equal(vw.undo(), true);
  assert.equal(vw.getWorkingEdges(baseState).length, 0);
  const reopened = { ...baseState, world_revision: "saved", places: vwPayload.places, edges: vwPayload.edges };
  vw.exit();
  vw.enter(reopened);
  vw.stageUpdatePin(reopened, "p1", { name: "新母港" });
  const rename = vw.buildSavePayload("mobile_ark", "role_1");
  assert.equal("edges" in rename, false, "A rename must not overwrite the last confirmed routes");
  assert.equal("current_place_id" in rename, false, "A rename must not roll back the current position");
  assert.equal(rename.base_world_revision, "saved");
  vw.stageToggleRoute(reopened, "p1", added.place_id);
  assert.deepEqual(vw.buildSavePayload("mobile_ark", "role_1").edges, [], "An explicit disconnect must survive an empty list");

  // 6. SceneArtGallery helpers: default contain framing, upper-third cover default, aspect ratio matching
  assert.equal(galleryMod.DEFAULT_FRAMING.fit_mode, "contain");
  assert.equal(galleryMod.DEFAULT_FRAMING.focal_x, 50);
  assert.equal(galleryMod.DEFAULT_FRAMING.focal_y, 22);
  const clamped = galleryMod.normalizeFraming({ fit_mode: "cover", focal_x: 130, focal_y: -15, zoom: 2.5 });
  assert.equal(clamped.fit_mode, "cover");
  assert.equal(clamped.focal_x, 100);
  assert.equal(clamped.focal_y, 0);
  assert.equal(clamped.zoom, 1.6);
  assert.equal(galleryMod.detectStageAspectRatio({ clientWidth: 1280, clientHeight: 720 }), "16:9");
  assert.equal(galleryMod.detectStageAspectRatio({ clientWidth: 600, clientHeight: 800 }), "3:4");

  // 7. IndoorArchitect & Unoccupied Space Banner + full DraftManager room/floor/AI-remodel staging
  const bannerHtml = archMod.renderUnoccupiedSpaceBanner({
    space: { space_id: "sp_bj", name: "北京空置画室" },
    snap: { place_name: "海景公寓", city: "青岛", room_name: "阳光客厅" },
    roleName: "星澜",
    companionSpace: { space_id: "sp_qd", name: "青岛海景公寓" },
    isCommuting: false,
  });
  assert.match(bannerHtml, /当前空置/);
  assert.match(bannerHtml, /青岛 · 海景公寓/);
  assert.match(bannerHtml, /前往TA所在空间/);

  const draft2 = new indoorDraftMod.IndoorDraftManager();
  const newRid = draft2.stageAddRoom(sampleSpace, "F1", { name: "星空琴房", kind: "music", flooring: "herringbone" });
  assert.ok(newRid);
  assert.equal(draft2.stageRoomUpdate(sampleSpace, newRid, { name: "海景琴房", w: 245, h: 163, doorOrientation: "right" }), true);
  const updatedRm = draft2.draftSpace.rooms.find((r) => r.room_id === newRid);
  assert.equal(updatedRm.name, "海景琴房");
  assert.equal(updatedRm.w % 8, 0, "Room width must snap to 8px architectural grid");
  assert.equal(updatedRm.door.orientation, "right");
  const addedFid = draft2.stageFloorAdd(sampleSpace, { floorId: "F2", label: "二层露台" });
  assert.equal(addedFid, "F2");
  assert.equal(draft2.stageFloorRename(sampleSpace, "F2", "二层 · 星空露台"), true);
  assert.equal(draft2.stageFloorReorder(sampleSpace, "F2", -1), true);
  assert.equal(draft2.draftSpace.floors[0].floor_id, "F2");
  assert.equal(draft2.stageMobileBase(sampleSpace, { is_mobile_base: true, mobile_base_kind: "landship", mobile_base_label: "陆行舰" }), true);
  const fullPayload = draft2.buildSavePayload();
  assert.equal(fullPayload.action, "save_draft");
  assert.equal(fullPayload.floors.length, 2);
  assert.equal(fullPayload.is_mobile_base, true);
  assert.equal(fullPayload.mobile_base_kind, "landship");
  assert.equal(draft2.stageDeleteRoom(sampleSpace, newRid) !== null, true);
  assert.equal(draft2.stageFloorDelete(sampleSpace, "F2"), "F1");
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

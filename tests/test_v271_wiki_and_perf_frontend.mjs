/**
 * Comprehensive v2.7.1 Frontend Verification Suite (Items #25, #26 & #27):
 * 1. All 12 WORLD_WONDERS_CATALOG entries carry verified wikiTitle & wikiEnTitle.
 * 2. Unified Wiki resolver calls apiClient.getWikiSummary FIRST, falls back cleanly
 *    with bilingual split, 60 km Haversine guard (rejecting 崇圣寺三塔 & 礁溪鄉) and
 *    disaster filter (rejecting 英國海外航空911號班機空難).
 * 3. Direct loopback binary fast-path probe (600ms CORS, mixed-content safe) +
 *    URL rewriting to http://127.0.0.1:${port}/api/...
 * 4. 12ms micro-batcher (`POST tiles-batch-b64`, <= 12/batch, <= 4 inflight) + 404 single fallback.
 * 5. DEM maxzoom=12, hillshade minzoom=6/maxzoom=11, !terrainEnabled omission, elevated-city DEM arc resync intact.
 * 6. Idle WebGL2 repaint suppression in map-3d-arcs-layer.js & map-fog-of-war-gl.js (0 sync idle repaints).
 * 7. MapLibre GL v5.24.1 tuning (`setMaxParallelImageRequests(24)`, `maxTileCacheSize: 256/512`, `refreshExpiredTiles: false`).
 * 8. Strict repo quality gates + v2.7.1 version parity.
 */

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

const importJs = (rel) => import(pathToFileURL(path.join(JS_DIR, rel)).href);

const toolsMod = await importJs("map-earth-tools.js");
const wikiMod = await importJs("map-streetview-modal.js");
const transportMod = await importJs("map-tile-transport.js");
const controlsMod = await importJs("map-controls-3d.js");
const engineMod = await importJs("map-engine-manager.js");
const arcsMod = await importJs("map-3d-arcs-layer.js");
const fogMod = await importJs("map-fog-of-war-gl.js");
const apiMod = await importJs("api-client.js");

let passed = 0;
let failed = 0;

async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`  FAIL  ${name}\n        ${err?.stack || err}`);
  }
}

console.log("=== Map Companion v2.7.1 Wiki & Performance Engine Frontend Suite ===\n");

// 1. All 12 WORLD_WONDERS_CATALOG curated wikiTitle & wikiEnTitle
await test("Item #25: All 12 WORLD_WONDERS_CATALOG entries define exact verified wikiTitle & wikiEnTitle", () => {
  const expected = {
    patagonia: ["百內國家公園", "Torres del Paine National Park"],
    fuji: ["富士山", "Mount Fuji"],
    great_barrier_reef: ["大堡礁", "Great Barrier Reef"],
    matterhorn: ["马特峰", "Matterhorn"],
    grand_canyon: ["大峽谷", "Grand Canyon"],
    santorini: ["圣托里尼", "Santorini"],
    machu_picchu: ["马丘比丘", "Machu Picchu"],
    zhangjiajie: ["武陵源風景名勝區", "Wulingyuan"],
    reykjavik_kirkjufell: ["基尔丘山", "Kirkjufell"],
    moraine_lake: ["梦莲湖", "Moraine Lake"],
    marina_bay: ["濱海灣 (新加坡)", "Marina Bay, Singapore"],
    serengeti: ["塞倫蓋蒂", "Serengeti"],
  };
  assert.equal(toolsMod.WORLD_WONDERS_CATALOG.length, 12);
  for (const [id, [zh, en]] of Object.entries(expected)) {
    const item = toolsMod.WORLD_WONDERS_CATALOG.find((w) => w.id === id);
    assert.ok(item, `Missing wonder ${id}`);
    assert.equal(item.wikiTitle, zh, `Wrong wikiTitle for ${id}`);
    assert.equal(item.wikiEnTitle, en, `Wrong wikiEnTitle for ${id}`);
  }
});

// 2. Unified Wiki resolver: backend-first + client coordinate/disaster guard fallback
await test("Item #25: Wiki resolver calls backend first & client fallback rejects 崇圣寺三塔 / 礁溪鄉 / 911空難", async () => {
  // Bilingual split preserves parenthetical English name
  const sp = wikiMod.splitBilingualWikiQuery("百内国家公园三塔峰 (Torres del Paine)");
  assert.equal(sp.zhQuery, "百内国家公园三塔峰");
  assert.equal(sp.enQuery, "Torres del Paine");

  // Structural MediaWiki category / disambiguation guard (replaces title keyword blacklist)
  assert.equal(
    wikiMod.isExcludedWikiPage(
      {
        title: "英國海外航空911號班機空難",
        categories: [{ title: "Category:Aviation accidents and incidents in Japan" }],
      },
      "富士山 (Mount Fuji)"
    ),
    true
  );
  assert.equal(
    wikiMod.isExcludedWikiPage(
      { title: "富士山", categories: [{ title: "Category:Mountains of Japan" }] },
      "富士山 (Mount Fuji)"
    ),
    false
  );
  assert.equal(
    wikiMod.isExcludedWikiPage(
      { title: "Monument to the Great Fire of London", categories: [{ title: "Category:Monuments and memorials in London" }] },
      "Monument to the Great Fire of London"
    ),
    false,
    "Historic landmarks containing 'Fire' must NOT be killed by title regex"
  );
  assert.equal(
    wikiMod.isExcludedWikiPage({ title: "Foo (disambiguation)", pageprops: { disambiguation: "" } }, "Foo"),
    true
  );

  // Haversine 60km guard rejects 崇圣寺三塔 (17,156 km) & missing-coord 礁溪鄉
  const badPatagonia = wikiMod.selectBestWikiPage(
    {
      "1": { title: "崇圣寺三塔", coordinates: [{ lat: 25.7085, lon: 100.1459 }], extract: "大理" },
    },
    { lat: -50.9423, lng: -73.4068, rawQuery: "百内国家公园三塔峰 (Torres del Paine)", targetQuery: "百内国家公园三塔峰", mode: "search" }
  );
  assert.equal(badPatagonia, null, "Must reject 崇圣寺三塔 17,156 km away");

  const badGbr = wikiMod.selectBestWikiPage(
    {
      "2": { title: "礁溪鄉", extract: "台灣宜蘭" },
    },
    { lat: -19.7782, lng: 149.2474, rawQuery: "大堡礁心形礁 (Great Barrier Reef)", targetQuery: "大堡礁心形礁", mode: "search" }
  );
  assert.equal(badGbr, null, "Must reject missing-coord search hit 礁溪鄉");

  const goodFuji = wikiMod.selectBestWikiPage(
    {
      "1": {
        index: 1,
        title: "英國海外航空911號班機空難",
        categories: [{ title: "Category:Aviation accidents and incidents in Japan" }],
        coordinates: [{ lat: 35.363, lon: 138.73 }],
      },
      "2": {
        index: 2,
        title: "富士山",
        categories: [{ title: "Category:Mountains of Japan" }],
        coordinates: [{ lat: 35.3606, lon: 138.7274 }],
        extract: "日本最高峰",
      },
    },
    { lat: 35.3606, lng: 138.7274, rawQuery: "富士山 (Mount Fuji)", targetQuery: "富士山", mode: "geosearch" }
  );
  assert.equal(goodFuji?.title, "富士山", "Geosearch must reject aviation-accident category and pick 富士山");

  // Backend-first unification
  const backendCalls = [];
  const fakeBackendApi = {
    async getWikiSummary(params) {
      backendCalls.push(params);
      return {
        found: true,
        lang: "zh",
        title: "百内国家公园",
        extract: "智利巴塔哥尼亚国家公园。",
        thumbnail_url: "https://thumb.wikimedia.org/paine.jpg",
        page_url: "https://zh.wikipedia.org/wiki/百內國家公園",
      };
    },
  };
  const card1 = await wikiMod.fetchClientWikiKnowledgeCard({
    lat: -50.9423,
    lng: -73.4068,
    query: "百内国家公园三塔峰 (Torres del Paine)",
    wikiTitle: "百內國家公園",
    wikiEnTitle: "Torres del Paine National Park",
    apiClient: fakeBackendApi,
  });
  assert.equal(backendCalls.length, 1);
  assert.equal(backendCalls[0].wiki_title, "百內國家公園");
  assert.equal(backendCalls[0].wiki_en_title, "Torres del Paine National Park");
  assert.equal(card1.title, "百内国家公园");
  assert.equal(card1.thumbnailUrl, "https://thumb.wikimedia.org/paine.jpg");

  // Client fallback when backend throws: verifies variant=zh-cn, converttitles=1, coordinates & English fallback
  const proxyUrls = [];
  const fallbackApi = {
    isDashboardHost: true,
    async getWikiSummary() {
      throw new Error("backend offline");
    },
    async getTileProxyBase64(url) {
      proxyUrls.push(url);
      if (url.includes("zh.wikipedia.org")) {
        const doc = url.includes("generator=search")
          ? { query: { pages: { "9": { title: "崇圣寺三塔", coordinates: [{ lat: 25.7085, lon: 100.1459 }] } } } }
          : { query: {} };
        return { base64: Buffer.from(JSON.stringify(doc)).toString("base64"), content_type: "application/json" };
      }
      const doc = url.includes("Torres")
        ? {
            query: {
              pages: {
                "5": {
                  title: "Torres del Paine National Park",
                  extract: "National park in Chile.",
                  coordinates: [{ lat: -51.0, lon: -73.0 }],
                  fullurl: "https://en.wikipedia.org/wiki/Torres_del_Paine_National_Park",
                },
              },
            },
          }
        : { query: {} };
      return { base64: Buffer.from(JSON.stringify(doc)).toString("base64"), content_type: "application/json" };
    },
  };
  const card2 = await wikiMod.fetchClientWikiKnowledgeCard({
    lat: -50.941,
    lng: -73.407,
    query: "百内国家公园三塔峰 (Torres del Paine)",
    apiClient: fallbackApi,
  });
  assert.equal(card2.found, true);
  assert.equal(card2.title, "Torres del Paine National Park");
  assert.ok(proxyUrls.some((u) => u.includes("variant=zh-cn") && u.includes("converttitles=1") && u.includes("coordinates")));
});

// 3. Direct binary :18765 loopback fast-path probe & URL rewriting
await test("Items #26/#27: Direct loopback 600ms CORS probe & binary URL rewrite (with remote HTTPS skip)", async () => {
  const seen = [];
  const okFetch = async (url, init) => {
    seen.push({ url, init });
    return { ok: true, json: async () => ({ status: "ok", plugin: "astrbot_plugin_map_companion", port: 18765 }) };
  };
  const base = await transportMod.probeDirectLoopbackBase({
    standalonePort: 18765,
    standaloneEnabled: true,
    fetchImpl: okFetch,
    locationObj: { protocol: "about:", hostname: "" },
    referrer: "http://127.0.0.1:6185/",
  });
  assert.equal(base, "http://127.0.0.1:18765");
  assert.equal(seen[0].init.mode, "cors");
  assert.equal(seen[0].init.credentials, "omit");

  // Remote HTTPS referrer skips loopback probe cleanly (zero mixed-content error)
  const skipped = await transportMod.probeDirectLoopbackBase({
    standalonePort: 18765,
    standaloneEnabled: true,
    fetchImpl: async () => { throw new Error("should not fetch"); },
    locationObj: { protocol: "about:", hostname: "" },
    referrer: "https://remote.example.ts.net/dashboard",
  });
  assert.equal(skipped, "");

  // Disabled standalone skips probe
  const disabled = await transportMod.probeDirectLoopbackBase({
    standalonePort: 18765,
    standaloneEnabled: false,
    fetchImpl: okFetch,
  });
  assert.equal(disabled, "");

  // Opaque sandbox iframe (origin === "null") MUST skip :18768/health probe cleanly (0 CORS console errors)
  assert.equal(transportMod.isOpaqueSandboxOrigin({ windowOrigin: "null" }), true);
  assert.equal(transportMod.isOpaqueSandboxOrigin({ locationObj: { origin: "null", protocol: "http:", hostname: "127.0.0.1" } }), true);
  assert.equal(transportMod.isOpaqueSandboxOrigin({ locationObj: { protocol: "file:", hostname: "" } }), true);
  assert.equal(transportMod.isOpaqueSandboxOrigin({ windowOrigin: "http://127.0.0.1:6185", locationObj: { origin: "http://127.0.0.1:6185", protocol: "http:", hostname: "127.0.0.1" } }), false);

  const skippedOpaqueWin = await transportMod.probeDirectLoopbackBase({
    standalonePort: 18768,
    standaloneEnabled: true,
    fetchImpl: async () => { throw new Error("must not probe :18768 from opaque sandbox window.origin === 'null'"); },
    windowOrigin: "null",
    locationObj: { origin: "null", protocol: "http:", hostname: "127.0.0.1" },
    referrer: "http://127.0.0.1:6185/",
  });
  assert.equal(skippedOpaqueWin, "");

  const skippedOpaqueLoc = await transportMod.probeDirectLoopbackBase({
    standalonePort: 18768,
    standaloneEnabled: true,
    fetchImpl: async () => { throw new Error("must not probe :18768 from opaque sandbox location.origin === 'null'"); },
    locationObj: { origin: "null", protocol: "about:", hostname: "" },
    referrer: "http://127.0.0.1:6185/",
  });
  assert.equal(skippedOpaqueLoc, "");

  // Non-opaque same-origin loopback Dashboard still probes :18768/health cleanly
  const sameOriginOk = await transportMod.probeDirectLoopbackBase({
    standalonePort: 18768,
    standaloneEnabled: true,
    fetchImpl: async (url) => ({
      ok: true,
      json: async () => ({ status: "ok", plugin: "astrbot_plugin_map_companion", url }),
    }),
    windowOrigin: "http://127.0.0.1:6185",
    locationObj: { origin: "http://127.0.0.1:6185", protocol: "http:", hostname: "127.0.0.1" },
    referrer: "http://127.0.0.1:6185/",
  });
  assert.equal(sameOriginOk, "http://127.0.0.1:18768");

  // Rewrite mcbridge:// and /api/... to direct binary loopback while keeping mcbridge://offline-... intact
  assert.equal(
    controlsMod.rewriteSingleUrl("mcbridge://tiles/esri_satellite/{z}/{x}/{y}", true, base),
    "http://127.0.0.1:18765/api/tiles/esri_satellite/{z}/{x}/{y}"
  );
  assert.equal(
    controlsMod.rewriteSingleUrl("mcbridge://proxy?url=https://tiles.openfreemap.org/planet/1/0/0.pbf", true, base),
    "http://127.0.0.1:18765/api/tile-proxy?url=https://tiles.openfreemap.org/planet/1/0/0.pbf"
  );
  assert.equal(
    controlsMod.rewriteSingleUrl("mcbridge://offline-tile/pack1/{z}/{x}/{y}", true, base),
    "mcbridge://offline-tile/pack1/{z}/{x}/{y}"
  );
});

// 4. 12ms micro-batcher & 404 single-tile fallback
await test("Items #26/#27: mcbridge:// 12ms micro-batcher packs <=12 tiles/call & falls back on 404", async () => {
  const batchCalls = [];
  const mockApi = {
    async getTilesBatchBase64(requests) {
      batchCalls.push(requests);
      return {
        items: requests.map((r) => ({
          id: r.id,
          ok: true,
          status: 200,
          content_type: "image/png",
          b64: Buffer.from(`bytes:${r.path}`).toString("base64"),
        })),
      };
    },
  };
  const dispatcher = transportMod.createMcBridgeBatchDispatcher({
    apiClient: mockApi,
    batchWindowMs: 12,
    maxBatchItems: 12,
    maxBatchInflight: 4,
  });
  const results = await Promise.all([
    dispatcher.dispatch({ url: "mcbridge://tiles/esri_satellite/5/10/11" }),
    dispatcher.dispatch({ url: "mcbridge://tiles/esri_satellite/5/10/12" }),
    dispatcher.dispatch({ url: "mcbridge://proxy?url=https://tiles.openfreemap.org/planet/5/10/11.pbf" }),
  ]);
  assert.equal(batchCalls.length, 1, "All 3 concurrent requests within 12ms must pack into 1 batch call");
  assert.equal(batchCalls[0].length, 3);
  assert.equal(results.length, 3);
  assert.ok(Buffer.from(results[0].data).toString("utf8").includes("/api/tiles/esri_satellite/5/10/11"));

  // 404 fallback permanently degrades to single-tile calls cleanly
  let singleHits = 0;
  const oldApi = {
    async getTilesBatchBase64() { throw new Error("请求失败 (404)"); },
    async getTileBase64(src, z, x, y) {
      singleHits += 1;
      return { base64: Buffer.from(`single:${src}/${z}/${x}/${y}`).toString("base64"), content_type: "image/png" };
    },
  };
  const fbDispatcher = transportMod.createMcBridgeBatchDispatcher({ apiClient: oldApi, batchWindowMs: 5 });
  const r1 = await fbDispatcher.dispatch({ url: "mcbridge://tiles/osm/2/1/1" });
  assert.equal(fbDispatcher.isBatchSupported, false);
  assert.equal(singleHits, 1);
  assert.equal(Buffer.from(r1.data).toString("utf8"), "single:osm/2/1/1");
  assert.equal(apiMod.resolveRequestTimeoutMs("tiles-batch-b64"), 10000);
});

// 5. DEM clamping, !terrainEnabled omission & elevated-city DEM arc resync intact
await test("Items #26/#27: DEM z12 / hillshade z6-z11 clamping, !terrainEnabled omission & elevated-city DEM resync intact", () => {
  const style = controlsMod.buildClientNightStyle((s) => `/api/tiles/${s}/{z}/{x}/{y}`);
  assert.equal(style.sources["world-terrain-dem"].maxzoom, 12);
  assert.equal(style.sources["world-hillshade-dem"].minzoom, 6);
  assert.equal(style.sources["world-hillshade-dem"].maxzoom, 11);

  const stripped = transportMod.stripDisabledTerrainFromStyle(structuredClone(style), false);
  assert.equal(stripped.sources["world-hillshade-dem"], undefined, "Must omit world-hillshade-dem when !terrainEnabled");
  assert.equal(stripped.layers.some((l) => l.id === "world-terrain-hillshade"), false);

  const sources = new Map();
  const fakeMap = {
    getSource: (id) => sources.get(id) || null,
    addSource: (id, def) => sources.set(id, def),
    getLayer: () => null,
    getZoom: () => 12,
    setTerrain: () => {},
  };
  const mgr = new engineMod.MapEngineManager({}, {});
  mgr.mlMap = fakeMap;
  mgr.mlReady = true;
  mgr.terrainEnabled = false;
  mgr._ensureTerrainAndHillshade();
  assert.equal(sources.has("world-hillshade-dem"), false, "_ensureTerrainAndHillshade must skip hillshade when !terrainEnabled");
  assert.equal(sources.get("world-terrain-dem").maxzoom, 12);

  // Confirm elevated-city initial boot DEM 3D arc resync helper remains wired
  assert.equal(typeof mgr._maybeResyncTerrainArcs, "function");
});

// 6. Idle WebGL2 repaint suppression (0 synchronous idle triggerRepaint calls!)
await test("Items #26/#27: map-3d-arcs-layer & map-fog-of-war-gl eliminate unconditional 60 FPS idle repaint burn", () => {
  const mkMockGl = () => ({
    ARRAY_BUFFER: 1, ELEMENT_ARRAY_BUFFER: 2, STATIC_DRAW: 3, DYNAMIC_DRAW: 4,
    VERTEX_SHADER: 5, FRAGMENT_SHADER: 6, COMPILE_STATUS: 7, LINK_STATUS: 8,
    FLOAT: 9, UNSIGNED_SHORT: 10, TRIANGLES: 11, BLEND: 12, SRC_ALPHA: 13,
    ONE_MINUS_SRC_ALPHA: 14, ONE: 15, DEPTH_TEST: 16, LEQUAL: 17, CULL_FACE: 18,
    canvas: { width: 800, height: 600 },
    createShader: () => ({}), shaderSource() {}, compileShader() {}, getShaderParameter: () => true,
    createProgram: () => ({}), attachShader() {}, linkProgram() {}, getProgramParameter: () => true,
    deleteShader() {}, deleteProgram() {}, deleteBuffer() {}, createBuffer: () => ({}),
    bindBuffer() {}, bufferData() {}, getAttribLocation: () => 0, getUniformLocation: () => ({}),
    useProgram() {}, uniformMatrix4fv() {}, uniform4fv() {}, uniform4f() {}, uniform3fv() {},
    uniform2f() {}, uniform1fv() {}, uniform1f() {}, uniform1i() {},
    enableVertexAttribArray() {}, disableVertexAttribArray() {}, vertexAttribPointer() {},
    enable() {}, disable() {}, blendFuncSeparate() {}, depthMask() {}, depthFunc() {},
    drawArrays() {}, drawElements() {}, bindVertexArray() {},
  });

  // Arcs layer: idle render MUST NOT call triggerRepaint() synchronously
  let arcRepaints = 0;
  let tilesLoaded = false;
  const arcMap = {
    getZoom: () => 4.0,
    getCenter: () => ({ lat: 47.37, lng: 8.54 }),
    areTilesLoaded: () => tilesLoaded,
    on() {},
    off() {},
    triggerRepaint() { arcRepaints += 1; },
  };
  const arcLayer = arcsMod.create3dArcsCustomLayer("test-arcs-idle");
  arcLayer.onAdd(arcMap, mkMockGl());
  arcLayer.setArcs([{ fromLat: 47.37, fromLng: 8.54, toLat: 35.67, toLng: 139.65, isDistanceArc: true }], { enabled: true });
  arcRepaints = 0;
  arcLayer.render(mkMockGl(), {
    defaultProjectionData: { mainMatrix: new Float32Array(16), projectionTransition: 1.0 },
    shaderData: { variantName: "globe", vertexShaderPrelude: "", define: "GLOBE" },
  });
  assert.equal(arcRepaints, 0, "3D arcs render() MUST NOT synchronously call triggerRepaint() while idle");
  arcLayer.onRemove(arcMap, mkMockGl());

  // Fog layer: idle render MUST NOT call triggerRepaint() synchronously
  let fogRepaints = 0;
  const fogMap = {
    getZoom: () => 2.5,
    getBounds: () => ({ getWest: () => 8, getEast: () => 9, getSouth: () => 47, getNorth: () => 48 }),
    areTilesLoaded: () => tilesLoaded,
    on() {},
    off() {},
    triggerRepaint() { fogRepaints += 1; },
  };
  const fogLayer = fogMod.createFogOfWarCustomLayer("test-fog-idle");
  fogLayer.onAdd(fogMap, mkMockGl());
  fogLayer.updateFog({ showFog: true, world: { familiarity: "unfamiliar" }, places: [{ lat: 47.37, lng: 8.54, fog_state: "visited" }] });
  fogRepaints = 0;
  fogLayer.render(mkMockGl(), {
    defaultProjectionData: { mainMatrix: new Float32Array(16), projectionTransition: 1.0 },
  });
  assert.equal(fogRepaints, 0, "Fog-of-war render() MUST NOT synchronously call triggerRepaint() while idle");
  fogLayer.onRemove(fogMap, mkMockGl());
});

// 7. MapLibre GL v5.24.1 tuning + Strict repo invariants + v2.7.1 parity
await test("Strict quality gates: MapLibre tuning, ALL JS <= 1,200 lines, 0 raw px radius, 0 bare localStorage, 0 CDN, 0 CARTO, v2.7.1", async () => {
  const engSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  const recMod = await import(pathToFileURL(path.join(JS_DIR, "webgl-recovery.js")).href);
  const deskBudget = recMod.detectMobileGpuBudget({ isFlat: false, isLite: false, win: { innerWidth: 1440, devicePixelRatio: 2, location: { search: "" } }, doc: null });
  const deskLiteBudget = recMod.detectMobileGpuBudget({ isFlat: false, isLite: true, win: { innerWidth: 1440, devicePixelRatio: 2, location: { search: "" } }, doc: null });
  const mobBudget = recMod.detectMobileGpuBudget({ isFlat: false, isLite: false, win: { innerWidth: 390, devicePixelRatio: 3, navigator: { deviceMemory: 4 }, location: { search: "?embed=android" } }, doc: null });
  assert.equal(deskBudget.maxParallelImageRequests, 24, "Desktop must keep setMaxParallelImageRequests(24)");
  assert.equal(deskBudget.maxTileCacheSize, 512, "Desktop must keep maxTileCacheSize 512");
  assert.equal(deskLiteBudget.maxTileCacheSize, 256, "Desktop lite must keep maxTileCacheSize 256");
  assert.equal(mobBudget.maxParallelImageRequests, 8, "Mobile must cap setMaxParallelImageRequests to 8");
  assert.equal(mobBudget.maxTileCacheSize, 96, "Mobile low-RAM must cap maxTileCacheSize to 96");
  assert.ok(engSrc.includes("setMaxParallelImageRequests?.(budget.maxParallelImageRequests)"), "Engine must apply budget.maxParallelImageRequests");
  assert.ok(engSrc.includes("maxTileCacheSize: budget.maxTileCacheSize"), "Engine must apply budget.maxTileCacheSize");
  assert.ok(engSrc.includes("refreshExpiredTiles: false"), "Must set refreshExpiredTiles: false");
  assert.ok(engSrc.includes("fadeDuration: 120"), "Must preserve smooth fadeDuration: 120");
  assert.ok(engSrc.includes("cancelPendingTileRequestsWhileZooming: true"), "Must preserve cancelPendingTileRequestsWhileZooming: true");

  // Check ALL non-vendor JS files <= 1,200 lines & node --check & 0 bare localStorage & 0 CDN & 0 CARTO
  const jsFiles = [
    ...fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js")).map((f) => path.join(JS_DIR, f)),
    path.join(PAGE_DIR, "offline-packs-ui.js"),
  ];
  let maxLines = 0;
  for (const fp of jsFiles) {
    const src = fs.readFileSync(fp, "utf8");
    const lineCount = src.split(/\r?\n/).length;
    maxLines = Math.max(maxLines, lineCount);
    assert.ok(lineCount <= 1200, `${path.basename(fp)} has ${lineCount} lines (> 1,200 limit!)`);
    execFileSync(process.execPath, ["--check", fp], { stdio: "pipe" });
    if (path.basename(fp) !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(src), `Bare localStorage found in ${path.basename(fp)}`);
    }
    assert.ok(!/cdn\.jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com/i.test(src), `CDN link in ${path.basename(fp)}`);
    assert.ok(!/basemaps\.cartocdn\.com/i.test(src), `CARTO URL in ${path.basename(fp)}`);
  }
  assert.ok(maxLines <= 1200);

  // Check 0 raw px border-radius across all CSS files (excluding var(--..., Npx) fallbacks)
  const cssDirs = [path.join(PAGE_DIR, "styles"), path.join(PAGE_DIR, "css")];
  for (const dir of cssDirs) {
    if (!fs.existsSync(dir)) continue;
    for (const f of fs.readdirSync(dir).filter((x) => x.endsWith(".css"))) {
      const css = fs.readFileSync(path.join(dir, f), "utf8");
      const rawPxRadius = css.match(/border-radius\s*:\s*\d+(?:\.\d+)?px\b/gi) || [];
      assert.equal(rawPxRadius.length, 0, `Raw px border-radius in ${f}: ${rawPxRadius.join(", ")}`);
    }
  }

  // Version parity across metadata.yaml, pyproject.toml, main.py & RELEASE_NOTES.md
  const mainVerMatch = fs.readFileSync(path.join(ROOT, "main.py"), "utf8").match(/^PLUGIN_VERSION\s*=\s*"(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)"/m);
  assert.ok(mainVerMatch, "main.py must declare PLUGIN_VERSION");
  const ver = mainVerMatch[1];
  const escVer = ver.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  assert.match(fs.readFileSync(path.join(ROOT, "metadata.yaml"), "utf8"), new RegExp(`^version:\\s*"?${escVer}"?\\s*$`, "m"));
  assert.match(fs.readFileSync(path.join(ROOT, "pyproject.toml"), "utf8"), new RegExp(`^version\\s*=\\s*"${escVer}"`, "m"));
  assert.ok(fs.readFileSync(path.join(ROOT, "RELEASE_NOTES.md"), "utf8").includes(`## v${ver}`));
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

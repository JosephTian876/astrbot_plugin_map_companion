import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");
const STYLES_ROOT = path.join(PAGE_ROOT, "styles");

import {
  DEFAULT_PENDING_MAP_INTENT_TTL_MS,
  EcosystemBridgeController,
  PENDING_MAP_INTENT_KEY,
  consumePendingMapIntent,
  parseMapDeepLink,
  readPendingMapIntent,
  readPluginViewContextQuery,
} from "../pages/陪伴地图/js/ecosystem-bridge.js";
import { cancelAvatarWalk } from "../pages/陪伴地图/js/indoor-avatar-motion.js";
import {
  BUILDING_RETRY_SOURCE_IDS,
  DESKTOP_TILE_CACHE_ZOOM_LEVELS,
  createErroredTileRetryController,
  createMapInteractionController,
  shouldUseInteractionDynamicDpr,
} from "../pages/陪伴地图/js/map-engine-perf.js";
import {
  createMcBridgeBatchDispatcher,
  isTransientTileFailure,
} from "../pages/陪伴地图/js/map-tile-transport.js";
import { formatRouteDurationZh } from "../pages/陪伴地图/js/journey-planner.js";
import {
  SETTINGS_SEARCH_REGISTRY,
  buildAllSixLayerItems,
  searchSixLayerItems,
} from "../pages/陪伴地图/js/global-search-index.js";
import { GlobalSearchPalette } from "../pages/陪伴地图/js/global-search.js";
import { syncPhotoAutonomySettingsControls } from "../pages/陪伴地图/js/settings-media-controller.js";

function makeMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    _map: map,
  };
}

function makeFakeWin(overrides = {}) {
  const listeners = new Map();
  return {
    location: { search: "", hash: "", origin: "http://127.0.0.1:6185", href: "http://127.0.0.1:6185/" },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    _emit(type, ev) {
      for (const fn of listeners.get(type) || []) fn(ev);
    },
    _listenerCount(type) {
      return (listeners.get(type) || new Set()).size;
    },
    ...overrides,
  };
}

test("Star Atlas dual-version deep link reception (AstrBotPluginView.context.query + pending_map_intent 120s TTL)", async () => {
  assert.equal(PENDING_MAP_INTENT_KEY, "pending_map_intent");
  assert.equal(DEFAULT_PENDING_MAP_INTENT_TTL_MS, 120000);

  const focused = [];
  const stateUpdates = [];
  const fakeApp = { focusPlaceById: (pid) => focused.push(pid) };
  const fakeStore = {
    state: {
      world: { world_id: "w_zurich" },
      scope: "private",
      places: [
        { place_id: "zurich:cafe", name: "林登霍夫咖啡馆" },
        { place_id: "zurich:lake", name: "苏黎世湖畔步道" },
      ],
      memory_capsules: [{ memory_id: "mem_901", title: "午后手冲" }],
    },
    set: (patch, reason) => stateUpdates.push({ patch, reason }),
  };

  // 1. New AstrBot PluginViewFrame: reads AstrBotPluginView.getContext().query on boot
  let contextChangeCb = null;
  let unsubCalled = false;
  const winV2 = makeFakeWin({
    AstrBotPluginView: {
      getContext: () => ({ query: { place_id: "zurich:cafe", memory_id: "mem_901" } }),
      onContextChange: (cb) => {
        contextChangeCb = cb;
        return () => { unsubCalled = true; };
      },
    },
  });
  assert.deepEqual(readPluginViewContextQuery(winV2), { place_id: "zurich:cafe", memory_id: "mem_901" });

  const ctrlV2 = new EcosystemBridgeController(fakeApp, { store: fakeStore, win: winV2 });
  ctrlV2.mount();
  const resV2 = await ctrlV2.handleInitialDeepLink();
  assert.equal(resV2.applied, true);
  assert.equal(resV2.placeFocused, true);
  assert.deepEqual(focused, ["zurich:cafe"]);

  // Live context query change while map iframe is already open flies immediately
  assert.equal(typeof contextChangeCb, "function");
  contextChangeCb({ query: { place_name: "苏黎世湖畔步道" } });
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(focused, ["zurich:cafe", "zurich:lake"]);

  // PluginViewFrame postMessage({ kind: "context", context: { query } }) also parsed cleanly
  const fromMsg = parseMapDeepLink({
    messageData: { kind: "context", context: { query: { place_id: "zurich:cafe", world_id: "w_zurich" } } },
  });
  assert.equal(fromMsg.hasTarget, true);
  assert.equal(fromMsg.placeId, "zurich:cafe");

  // Unmount releases listeners & context subscription cleanly
  ctrlV2.unmount();
  assert.equal(unsubCalled, true);
  assert.equal(winV2._listenerCount("message"), 0);

  // 2. Legacy v4.30.3 fallback: pending_map_intent (120s TTL) consumed once, expired ignored
  const nowMs = 1_700_000_000_000;
  const validStore = makeMemoryStorage({
    [PENDING_MAP_INTENT_KEY]: JSON.stringify({
      version: 1,
      source: "memory_companion",
      place_id: "zurich:lake",
      place_name: "苏黎世湖畔步道",
      memory_id: "mem_901",
      created_at: nowMs - 15_000,
      expires_at: nowMs + 105_000,
    }),
  });
  const peeked = readPendingMapIntent({ storage: validStore, nowMs });
  assert.equal(peeked?.place_id, "zurich:lake");

  focused.length = 0;
  const winLegacy = makeFakeWin();
  const ctrlLegacy = new EcosystemBridgeController(fakeApp, { store: fakeStore, win: winLegacy });
  const resLegacy = await ctrlLegacy.handleInitialDeepLink({ storage: validStore, nowMs });
  assert.equal(resLegacy.applied, true);
  assert.equal(resLegacy.placeFocused, true);
  assert.deepEqual(focused, ["zurich:lake"]);
  // Consumed once -> storage key removed
  assert.equal(validStore.getItem(PENDING_MAP_INTENT_KEY), null);

  // Expired pending_map_intent (> 120s TTL) is discarded and NOT applied
  const expiredStore = makeMemoryStorage({
    [PENDING_MAP_INTENT_KEY]: JSON.stringify({
      version: 1,
      source: "memory_companion",
      place_id: "zurich:cafe",
      created_at: nowMs - 130_000,
      expires_at: nowMs - 10_000,
    }),
  });
  assert.equal(consumePendingMapIntent({ storage: expiredStore, nowMs }), null);
  assert.equal(expiredStore.getItem(PENDING_MAP_INTENT_KEY), null);
});

test("Zero transition: all in map CSS, port 18768 default, and rAF/timer unload teardown", () => {
  const cssFiles = fs.readdirSync(STYLES_ROOT).filter((f) => f.endsWith(".css"));
  assert.ok(cssFiles.length >= 4);
  for (const file of cssFiles) {
    const src = fs.readFileSync(path.join(STYLES_ROOT, file), "utf8");
    assert.equal(/transition\s*:\s*all\b/i.test(src), false, `${file} must NOT use transition: all`);
  }

  // cancelAvatarWalk cancels active rAF and step timer cleanly
  let cancelledRafId = null;
  const prevCancel = globalThis.cancelAnimationFrame;
  globalThis.cancelAnimationFrame = (id) => { cancelledRafId = id; };
  try {
    const timer = setTimeout(() => {}, 60_000);
    const fakeRenderer = { _walkRaf: 42, _walkStepTimer: timer };
    cancelAvatarWalk(fakeRenderer);
    assert.equal(cancelledRafId, 42);
    assert.equal(fakeRenderer._walkRaf, null);
    assert.equal(fakeRenderer._walkStepTimer, null);
  } finally {
    globalThis.cancelAnimationFrame = prevCancel;
  }

  // CustomWorldCanvas exposes destroy/cancelSmoothLoop & sse-sync-client wires pagehide teardown
  const canvasSrc = fs.readFileSync(path.join(JS_ROOT, "custom-world-canvas.js"), "utf8");
  assert.match(canvasSrc, /cancelSmoothLoop\s*\(\)/);
  assert.match(canvasSrc, /cancelAnimationFrame\s*\(\s*this\._animRaf\s*\)/);
  const sseSrc = fs.readFileSync(path.join(JS_ROOT, "sse-sync-client.js"), "utf8");
  assert.match(sseSrc, /addEventListener\s*\(\s*["']pagehide["']/);
  assert.match(sseSrc, /clearInterval\s*\(\s*app\._pollTimer\s*\)/);
});

test("3D building tile retry/healing prevents rectangular holes & desktop preserves crisp DPR during drag/rotate", async () => {
  // 1. Desktop hardware GPU must NOT lower DPR during drag/rotate by default (0 drag blur)
  assert.equal(
    shouldUseInteractionDynamicDpr({
      budget: { isMobile: false, lowMemory: false },
      isLite: false,
      softwareGpu: false,
      renderTier: "full",
    }),
    false,
    "Desktop hardware GPU must keep native crisp DPR during drag/rotate"
  );
  // Explicit opt-in, lite mode, software GPU, or low-RAM mobile still enable dynamic DPR safely
  assert.equal(
    shouldUseInteractionDynamicDpr({ budget: { isMobile: false, lowMemory: false }, softwareGpu: false, configFlag: true }),
    true
  );
  assert.equal(
    shouldUseInteractionDynamicDpr({ budget: { isMobile: false, lowMemory: false }, softwareGpu: true }),
    true
  );
  assert.equal(
    shouldUseInteractionDynamicDpr({ budget: { isMobile: true, lowMemory: true }, softwareGpu: false }),
    true
  );
  assert.equal(
    shouldUseInteractionDynamicDpr({ budget: { isMobile: true, lowMemory: false }, softwareGpu: false }),
    false
  );

  // Live interaction controller wired with desktop policy keeps 2.0x DPR across drag + zoom
  const listeners = new Map();
  let dpr = 2.0;
  let nowVal = 1000;
  const fakeMap = {
    _moving: false,
    on(ev, fn) { if (!listeners.has(ev)) listeners.set(ev, new Set()); listeners.get(ev).add(fn); },
    off(ev, fn) { listeners.get(ev)?.delete(fn); },
    emit(ev) { for (const fn of listeners.get(ev) || []) fn(); },
    getZoom: () => 14.4,
    isMoving: () => true,
    getPixelRatio: () => dpr,
    setPixelRatio(r) { dpr = r; },
    triggerRepaint() {},
  };
  const ic = createMapInteractionController(fakeMap, {
    isDynamicDprEnabled: () => shouldUseInteractionDynamicDpr({ budget: { isMobile: false, lowMemory: false }, softwareGpu: false }),
    now: () => nowVal,
    schedule: (fn) => setTimeout(fn, 0),
    cancel: (id) => clearTimeout(id),
  });
  fakeMap.emit("movestart");
  fakeMap.emit("dragstart");
  nowVal += 250;
  fakeMap.emit("move");
  assert.equal(dpr, 2.0, "Desktop drag for 250ms must NOT downgrade pixelRatio from 2.0");
  assert.equal(ic.isPixelRatioLowered(), false);
  ic.destroy();

  // 2. Client-side errored z14 3D building tile retry controller heals transient errors & skips 404
  assert.ok(BUILDING_RETRY_SOURCE_IDS.has("openmaptiles"));
  assert.ok(DESKTOP_TILE_CACHE_ZOOM_LEVELS >= 10, "Desktop tile cache zoom levels must be >= 10");
  const reloaded = [];
  const fakeTile = { tileID: { key: "14/8936/5681" }, state: "errored" };
  const pendingTimers = [];
  const tileMap = {
    style: {
      tileManagers: {
        openmaptiles: {
          _inViewTiles: {
            getAllIds: () => ["14/8936/5681"],
            getTileById: (id) => (String(id) === "14/8936/5681" ? fakeTile : null),
          },
          _reloadTile(id, nextState) {
            reloaded.push({ id, nextState });
            fakeTile.state = nextState;
          },
          getSource: () => ({ type: "vector" }),
        },
      },
    },
    triggerRepaint() {},
  };
  const retryCtrl = createErroredTileRetryController(tileMap, {
    maxRetries: 3,
    baseDelayMs: 400,
    schedule: (fn, ms) => { pendingTimers.push({ fn, ms }); return pendingTimers.length; },
    cancel: () => {},
  });

  // 404 is permanent -> must NOT schedule retry
  assert.equal(retryCtrl.onTileError({ sourceId: "openmaptiles", tile: fakeTile, error: { status: 404 } }), false);
  assert.equal(pendingTimers.length, 0);

  // 502 transient error -> schedules exponential backoff retry and reloads tile in place
  assert.equal(retryCtrl.onTileError({ sourceId: "openmaptiles", tile: fakeTile, error: { status: 502 } }), true);
  assert.equal(pendingTimers.length, 1);
  assert.equal(pendingTimers[0].ms, 400);
  pendingTimers.shift().fn();
  assert.equal(reloaded.length, 1);
  assert.equal(reloaded[0].id, "14/8936/5681");

  // Settle scan heals any remaining in-view errored building tile
  fakeTile.state = "errored";
  assert.equal(retryCtrl.healVisibleErroredTiles(), 1);
  assert.equal(reloaded.length, 2);

  // Loaded tile resets retry budget
  fakeTile.state = "loaded";
  retryCtrl.onTileLoaded({ sourceId: "openmaptiles", tile: fakeTile });
  assert.equal(retryCtrl.getAttemptCount("openmaptiles", "14/8936/5681"), 0);
  retryCtrl.destroy();

  // 3. Bridge batch dispatcher retries transient 502 item via single fallback (while never retrying 403/404)
  assert.equal(isTransientTileFailure(502, "Bad Gateway"), true);
  assert.equal(isTransientTileFailure(429, "Rate limited"), true);
  assert.equal(isTransientTileFailure(404, "Not found"), false);
  assert.equal(isTransientTileFailure(403, "Forbidden"), false);

  let singleRetryCalls = 0;
  const fakeBridgeApi = {
    async getTilesBatchBase64(reqs) {
      return {
        items: reqs.map((r) => ({ id: r.id, ok: false, status: 502, error: "Upstream 502" })),
      };
    },
    async getTileProxyBase64() {
      singleRetryCalls += 1;
      return { base64: Buffer.from("PBF_OK").toString("base64"), content_type: "application/x-protobuf" };
    },
  };
  const disp = createMcBridgeBatchDispatcher({
    apiClient: fakeBridgeApi,
    batchWindowMs: 1,
    maxTileRetries: 2,
    retryBaseMs: 1,
  });
  const healedTile = await disp.dispatch({ url: "mcbridge://proxy?url=https://tiles.openfreemap.org/planet/v1/14/8936/5681.pbf" });
  assert.equal(singleRetryCalls, 1, "Transient 502 batch item must transparently recover on single retry");
  assert.equal(Buffer.from(healedTile.data).toString("utf8"), "PBF_OK");

  // Engine source line count stays <= 1200L and wires both tile retry & desktop DPR policy
  const engSrc = fs.readFileSync(path.join(JS_ROOT, "map-engine-manager.js"), "utf8");
  assert.ok(engSrc.split(/\r?\n/).length <= 1200, "map-engine-manager.js must stay <= 1200 lines");
  assert.ok(engSrc.includes("createErroredTileRetryController("));
  assert.ok(engSrc.includes("shouldUseInteractionDynamicDpr("));
  assert.ok(engSrc.includes("DESKTOP_TILE_CACHE_ZOOM_LEVELS"));
});

test("HUD ETA pill clears telemetry bar, route durations avoid orphan wraps, and search box fits full placeholder", () => {
  const mapViewsCss = fs.readFileSync(path.join(STYLES_ROOT, "map-views.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_ROOT, "layout.css"), "utf8");
  const hudSrc = fs.readFileSync(path.join(JS_ROOT, "map-google-earth-hud.js"), "utf8");

  // ETA pill sits cleanly above #ge-right-hud (bottom >= 120px > 113px HUD top) & orbit toast stays above pill
  const etaBlock = mapViewsCss.slice(mapViewsCss.indexOf(".mc-nav-eta-pill {"), mapViewsCss.indexOf(".mc-nav-eta-pill:hover"));
  const bottomMatch = etaBlock.match(/bottom:\s*(\d+)px/);
  assert.ok(bottomMatch && Number(bottomMatch[1]) >= 120, `ETA pill bottom must be >= 120px to clear #ge-right-hud (113px), got ${bottomMatch?.[1]}`);

  // formatRouteDurationZh converts >= 90 min to hours & layout CSS locks .mc-dest-duration nowrap
  assert.equal(formatRouteDurationZh(150.7), "约 2.5 小时");
  assert.equal(formatRouteDurationZh(120), "约 2 小时");
  assert.equal(formatRouteDurationZh(28.8), "约 29 分钟");
  assert.equal(formatRouteDurationZh(3.1), "约 3.1 分钟");
  assert.ok(layoutCss.includes(".mc-dest-duration") && layoutCss.includes("flex-shrink: 0;"), "layout.css must lock .mc-dest-duration nowrap");

  // Search shell widened >= 380px and placeholder concise <= 15 chars
  const shellWidth = mapViewsCss.match(/\.mc-ge-search-shell\s*\{[\s\S]*?width:\s*min\((\d+)px/);
  assert.ok(shellWidth && Number(shellWidth[1]) >= 380, `Search shell desktop width must be >= 380px, got ${shellWidth?.[1]}`);
  const phMatch = hudSrc.match(/searchInput\.placeholder\s*=\s*compact\s*\?\s*"([^"]+)"\s*:\s*"([^"]+)"/);
  assert.ok(phMatch, "map-google-earth-hud.js must set responsive searchInput.placeholder");
  assert.ok(phMatch[2].length <= 15, `Desktop search placeholder should be <= 15 chars to prevent right-edge clipping, got "${phMatch[2]}"`);
});

test("Discoverability: Ctrl+K indexes Perf Tuner, Expansion Hub, Photo Autonomy (4 controls), 6 themes & auto_follow_cottage with 0 dynamic DOM blind spots", async () => {
  const html = fs.readFileSync(path.join(PAGE_ROOT, "index.html"), "utf8");
  const bridgeSrc = fs.readFileSync(path.join(JS_ROOT, "v241-cinema-bridge.js"), "utf8");
  const mediaSrc = fs.readFileSync(path.join(JS_ROOT, "settings-media-controller.js"), "utf8");
  const idxSrc = fs.readFileSync(path.join(JS_ROOT, "global-search-index.js"), "utf8");
  const transportSrc = fs.readFileSync(path.join(JS_ROOT, "map-tile-transport.js"), "utf8");

  // 1. Dynamic settings controls in v241-cinema-bridge.js & settings-media-controller.js are 100% registered
  const regTargets = new Set(SETTINGS_SEARCH_REGISTRY.map((s) => s.targetId));
  const launcherIds = [...bridgeSrc.matchAll(/id="(btn-open-[a-z0-9-]+)"/gi)].map((m) => m[1]);
  assert.ok(launcherIds.includes("btn-open-perf-tuner") && launcherIds.includes("btn-open-expansion-hub"));
  for (const id of launcherIds) {
    assert.ok(regTargets.has(id), `Dynamic launcher button #${id} must be indexed in SETTINGS_SEARCH_REGISTRY`);
  }

  const photoControlIds = [...mediaSrc.matchAll(/<(?:input|select|textarea)\b[^>]*\bid="(settings-[a-z0-9-]+)"/gi)].map((m) => m[1]);
  assert.equal(photoControlIds.length, 4, `Expected 4 photo autonomy controls, got ${photoControlIds.join(", ")}`);
  for (const id of photoControlIds) {
    assert.ok(regTargets.has(id), `Dynamic photo autonomy control #${id} must be indexed in SETTINGS_SEARCH_REGISTRY`);
  }

  // 2. Static #modal-settings includes auto_follow_cottage and 0 stale '5 套' copy in search index
  assert.ok(html.includes('id="settings-auto-follow-cottage"'), "index.html must expose #settings-auto-follow-cottage");
  assert.ok(regTargets.has("settings-auto-follow-cottage"), "SETTINGS_SEARCH_REGISTRY must include settings-auto-follow-cottage");
  assert.ok(!idxSrc.includes("5 套"), "global-search-index.js must not contain stale '5 套' theme copy");
  assert.ok(!transportSrc.includes("18765"), "map-tile-transport.js must not contain stale 18765 port example");

  // 3. Rich Chinese / vernacular search queries resolve directly to expected items
  const items = buildAllSixLayerItems({ world: { world_id: "w1", name: "测试世界" }, places: [] });
  for (const q of [
    "性能", "性能调优", "画质", "清晰度", "分辨率", "HiDPI", "DPR", "最大渲染像素比",
    "3D建筑", "FPS", "FPS浮窗", "帧率", "平衡推荐", "balanced", "渲染档位", "纯文字模式", "xnty",
  ]) {
    const res = searchSixLayerItems(items, q);
    assert.ok(
      res.results.some((x) => x.id === "setting:perf_tuner" || x.id === "work:perf_tuner"),
      `Ctrl+K query '${q}' must match Performance Tuner`
    );
  }
  for (const q of ["拓展包", "拓展包中心", "扩展包", "expansion", "tzb"]) {
    const res = searchSixLayerItems(items, q);
    assert.ok(
      res.results.some((x) => x.id === "setting:expansion_hub" || x.id === "work:expansion_hub"),
      `Ctrl+K query '${q}' must match Expansion Hub`
    );
  }
  for (const [q, expectedId] of [
    ["留影", "setting:auto_photo_on_arrival"],
    ["到达留影", "setting:auto_photo_on_arrival"],
    ["自动留影", "setting:auto_photo_on_arrival"],
    ["auto_photo", "setting:auto_photo_on_arrival"],
    ["自主留影", "setting:autonomous_photo_share_mode"],
    ["留影上限", "setting:autonomous_photo_daily_limit"],
    ["留影冷却", "setting:autonomous_photo_cooldown"],
    ["晨雾", "setting:theme"],
    ["夜读", "setting:theme"],
    ["深林", "setting:theme"],
    ["高对比", "setting:theme"],
    ["跟随陪伴小屋", "setting:auto_follow_cottage"],
    ["auto_follow_cottage", "setting:auto_follow_cottage"],
  ]) {
    const res = searchSixLayerItems(items, q);
    assert.ok(
      res.results.some((x) => x.id === expectedId),
      `Ctrl+K query '${q}' must match ${expectedId}`
    );
  }

  // 4. Executing open_perf_tuner & open_expansion_hub opens the corresponding modal directly
  let perfOpened = 0;
  let hubOpened = 0;
  const palette = new GlobalSearchPalette({
    ensureCinemaControllers: async () => {},
    openPerformanceTuner: () => { perfOpened += 1; },
    openExpansionHub: () => { hubOpened += 1; },
  });
  const perfItem = items.find((x) => x.id === "setting:perf_tuner");
  const hubItem = items.find((x) => x.id === "setting:expansion_hub");
  palette.executeItem(perfItem);
  palette.executeItem(hubItem);
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(perfOpened, 1, "Executing setting:perf_tuner must open Performance Tuner directly");
  assert.equal(hubOpened, 1, "Executing setting:expansion_hub must open Expansion Hub directly");

  // 5. EcosystemBridgeController & settings sync preserve auto_follow_cottage across both direct and backend _public_config shapes
  const themeWrites = [];
  const fakeStore = {
    state: { config: { ui_theme: "auto_follow_cottage" }, companion_snapshot: { ui_theme: "night" } },
    set: (patch) => themeWrites.push(patch),
  };
  const bridge = new EcosystemBridgeController({}, { store: fakeStore, win: makeFakeWin() });
  const applied = bridge.applySyncedTheme("night", { persist: false, broadcast: false });
  assert.equal(applied, "night");
  assert.equal(fakeStore.state.config.ui_theme, "auto_follow_cottage");
  assert.equal(themeWrites.length, 0, "applySyncedTheme(persist=false) must preserve auto_follow_cottage setting");

  const backendStore = {
    state: {
      config: { ui_theme: "dawn", ui_theme_configured: "auto_follow_cottage", cottage_ui_theme: "night" },
    },
    set: (patch) => themeWrites.push(patch),
  };
  const prevDoc = globalThis.document;
  const followEl = { checked: false };
  const fakeDoc = {
    documentElement: { dataset: { theme: "dawn" } },
    querySelector: () => null,
    getElementById: (id) => {
      if (id === "settings-photo-autonomy-section") return { id };
      if (id === "settings-auto-follow-cottage") return followEl;
      return null;
    },
  };
  globalThis.document = fakeDoc;
  try {
    syncPhotoAutonomySettingsControls(backendStore.state);
    assert.equal(followEl.checked, true, "Checkbox must remain checked when backend returns ui_theme_configured=auto_follow_cottage");
    const backendBridge = new EcosystemBridgeController({}, { store: backendStore, win: makeFakeWin() });
    backendBridge.syncState(backendStore.state);
    assert.equal(fakeDoc.documentElement.dataset.theme, "night", "syncState must follow cottage_ui_theme when ui_theme_configured=auto_follow_cottage");
    assert.equal(backendStore.state.config.ui_theme_configured, "auto_follow_cottage");
    assert.equal(themeWrites.length, 0, "syncState under ui_theme_configured=auto_follow_cottage must not overwrite store config");
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

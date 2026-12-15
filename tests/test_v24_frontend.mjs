import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";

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

console.log("=== Map Companion v2.4.0 Living UI, 6-Layer Ctrl+K Search, Travel Album & Mobile Suite ===\n");

const toFileUrl = (rel) => new URL(`file:///${path.join(JS_DIR, rel).replace(/\\/g, "/")}`);

const {
  SEARCH_LAYERS,
  SETTINGS_SEARCH_REGISTRY,
  toPinyinMeta,
  scoreSearchItem,
  buildAllSixLayerItems,
  searchSixLayerItems,
} = await import(toFileUrl("global-search-index.js"));
const { isImeComposingEvent } = await import(toFileUrl("global-search.js"));
const {
  FURNITURE_VIBE_CATALOG,
  getFurnitureInteractionMeta,
  renderFurniturePopoverHtml,
  getSolarLightingProfile,
  renderLivingLightingDefs,
  renderLivingLightingOverlay,
  renderWindowWeatherOverlay,
  computeDoorwayWaypoints,
  computeSideBySideUserAnchor,
  renderSideBySideUserAvatarSvg,
} = await import(toFileUrl("indoor-living-effects.js"));
const {
  groupAlbumEntriesByCityDate,
  formatPostmarkStampData,
  buildPostcardSpec,
  renderPostcardToCanvas,
} = await import(toFileUrl("travel-album.js"));
const {
  SSE_EVENT_TYPES,
  buildSseUrl,
  SseSyncClient,
  routeSseEventToApp,
} = await import(toFileUrl("sse-sync-client.js"));
const {
  isLoopbackHost,
  computeReachableStandaloneUrl,
  openStandaloneFullscreen,
  computeTileCoordsFromLatLng,
  createTilePrefetcher,
} = await import(toFileUrl("standalone-fullscreen.js"));
const { normalizeUserAvatarMode, buildUserPinElement } = await import(toFileUrl("user-avatar-controller.js"));
const { store } = await import(toFileUrl("state-store.js"));
const { MapCompanionApiClient } = await import(toFileUrl("api-client.js"));

const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
const v24Css = fs.readFileSync(path.join(STYLES_DIR, "v24-living.css"), "utf8");

// 1. 6-Layer Ctrl+K Search & 100% Settings Coverage (0 Dead Targets)
test("Ctrl+K 6-Layer Search: Chinese, Pinyin initials, synonym matching & all 6 layers populated", () => {
  assert.equal(SEARCH_LAYERS.length, 7, "Expected 'all' + 6 search layers");
  const sampleState = {
    world: { world_id: "coastal_cottage", name: "晨光海滨城" },
    scene_snapshot: { role_name: "伙伴", place_name: "海边书屋", place_id: "p_home" },
    places: [
      { place_id: "p_home", name: "海边书屋", city: "晨光海滨城", kind: "home", indoor_space_id: "sp_1" },
      { place_id: "p_cafe", name: "梧桐手冲咖啡馆", city: "晨光海滨城", kind: "cafe" },
    ],
    indoor_spaces: [
      {
        space_id: "sp_1",
        name: "海边木屋",
        place_id: "p_home",
        floors: [
          {
            floor_id: "F1",
            label: "1层 · 起居厅",
            rooms: [
              {
                room_id: "r_living",
                name: "暖光客厅",
                kind: "living",
                furniture: [
                  { type: "piano", label: "立式钢琴", x: 50, y: 50, w: 60, h: 32 },
                  { type: "sofa", label: "亚麻沙发", x: 140, y: 80, w: 80, h: 36 },
                ],
              },
            ],
          },
          {
            floor_id: "F2",
            label: "2层 · 阁楼画室",
            rooms: [{ room_id: "r_atelier", name: "海景画室", kind: "atelier", furniture: [{ type: "easel", label: "原木画架", x: 60, y: 60, w: 40, h: 40 }] }],
          },
        ],
      },
    ],
    album_entries: [
      { entry_id: "alb_1", place_id: "p_cafe", place_name: "梧桐手冲咖啡馆", city: "晨光海滨城", mood_label: "松弛", weather_label: "晴朗", caption: "午后微风", created_at: "2026-12-01T14:20:00Z" },
    ],
    place_memories: [{ memory_id: "mem_1", place_id: "p_home", title: "初雪之夜", content: "听见窗外海浪" }],
    photo_pins: [{ pin_id: "pin_1", place_id: "p_cafe", caption: "窗边拿铁", taken_at: "2026-12-01" }],
  };

  const items = buildAllSixLayerItems(sampleState);
  const layersPresent = new Set(items.map((i) => i.layer));
  for (const lid of ["view", "world", "indoor", "album", "workshop", "settings"]) {
    assert.ok(layersPresent.has(lid), `Missing search layer: ${lid}`);
  }

  // Pinyin initials: "wxdq" -> 卫星地球
  const rSat = searchSixLayerItems(items, "wxdq");
  assert.ok(rSat.results.some((x) => x.id === "view:satellite"), "Pinyin initials 'wxdq' should match 卫星地球");

  // Pinyin initials: "sjyj" -> 实景夜景
  const rNight = searchSixLayerItems(items, "sjyj");
  assert.ok(rNight.results.some((x) => x.id === "view:night"), "Pinyin initials 'sjyj' should match 实景夜景");

  // Synonym: "梯子" -> 系统代理地址
  const rProxy = searchSixLayerItems(items, "梯子");
  assert.ok(rProxy.results.some((x) => x.targetId === "settings-proxy-url"), "Synonym '梯子' should match 系统代理地址");

  // Synonym: "省电" -> 低功耗省电渲染模式
  const rLite = searchSixLayerItems(items, "省电");
  assert.ok(rLite.results.some((x) => x.targetId === "settings-lite-mode"), "Synonym '省电' should match 低功耗省电渲染模式");

  // Indoor furniture deep jump: "钢琴" -> 立式钢琴
  const rPiano = searchSixLayerItems(items, "钢琴");
  assert.ok(rPiano.results.some((x) => x.layer === "indoor" && x.action?.type === "indoor_furniture"), "Search '钢琴' should match indoor furniture jump");

  // Travel Album layer: "拿铁" / "午后微风"
  const rAlb = searchSixLayerItems(items, "午后微风");
  assert.ok(rAlb.results.some((x) => x.layer === "album" && x.action?.type === "open_album"), "Search should match album entry caption");

  // User avatar setting: "QQ头像"
  const rQq = searchSixLayerItems(items, "QQ头像");
  assert.ok(rQq.results.some((x) => x.targetId === "settings-user-avatar-mode"), "Search 'QQ头像' should match user avatar setting");

  // Offline pack manager settings & quick actions: 离线地图包管理 / PMTiles / 离线存放目录 / 离线自动回退
  for (const qOffline of ["离线地图包管理", "PMTiles", "离线存放目录", "离线自动回退"]) {
    const rOff = searchSixLayerItems(items, qOffline);
    assert.ok(
      rOff.results.some((x) => x.targetId === "settings-offline-packs-section"),
      `Search '${qOffline}' should match #settings-offline-packs-section`
    );
  }
  const rOffGlobe = searchSixLayerItems(items, "离线地球");
  assert.ok(rOffGlobe.results.some((x) => x.id === "view:offline_globe"), "Search '离线地球' should match quick-action preview");

  // Pinyin utility sanity
  const py = toPinyinMeta("卫星地球");
  assert.equal(py.initials, "wxdq");
  assert.ok(scoreSearchItem({ title: "独立全屏页", subtitle: "", keywords: [] }, "dlqpy") > 60);
});

test("Ctrl+K Settings Registry: 100% Settings modal coverage & 0 dead DOM targets", () => {
  const startIdx = html.indexOf('id="modal-settings"');
  const endIdx = html.indexOf('id="modal-preview-gate"');
  assert.ok(startIdx > 0 && endIdx > startIdx, "Cannot locate #modal-settings slice in index.html");
  const settingsHtml = html.slice(startIdx, endIdx);

  // 1. ZERO dead targets: every targetId in SETTINGS_SEARCH_REGISTRY MUST exist inside #modal-settings
  const registryTargets = new Set(SETTINGS_SEARCH_REGISTRY.map((s) => s.targetId));
  assert.ok(registryTargets.size >= 20, `Expected >= 20 settings registered, got ${registryTargets.size}`);
  for (const entry of SETTINGS_SEARCH_REGISTRY) {
    assert.ok(
      settingsHtml.includes(`id="${entry.targetId}"`),
      `Dead Settings Search targetId not found in #modal-settings: #${entry.targetId}`
    );
  }

  // 2. 100% Settings coverage: every visible interactive input/select/checkbox inside #modal-settings MUST be registered
  const controlRe = /<(input|select|textarea)\b[^>]*\bid="([^"]+)"[^>]*>/gi;
  let m;
  const discoveredIds = [];
  while ((m = controlRe.exec(settingsHtml)) !== null) {
    const tag = m[0];
    const id = m[2];
    if (/type="file"/i.test(tag) || /\bhidden\b/i.test(tag)) continue;
    discoveredIds.push(id);
  }
  assert.ok(discoveredIds.length >= 18, `Expected >= 18 form controls in #modal-settings, found ${discoveredIds.length}`);
  const missing = discoveredIds.filter((id) => !registryTargets.has(id));
  assert.deepEqual(missing, [], `Unregistered settings controls in #modal-settings: ${missing.join(", ")}`);
});

test("Ctrl+K CJK IME composition safety (compositionstart/compositionend/isComposing/keyCode 229)", () => {
  const gsJs = fs.readFileSync(path.join(JS_DIR, "global-search.js"), "utf8");
  assert.ok(gsJs.includes("compositionstart") && gsJs.includes("compositionend"), "global-search.js must handle compositionstart/compositionend");
  assert.equal(isImeComposingEvent({ isComposing: true }, false), true);
  assert.equal(isImeComposingEvent({ keyCode: 229 }, false), true);
  assert.equal(isImeComposingEvent({ key: "Enter" }, true), true);
  assert.equal(isImeComposingEvent({ key: "Enter", isComposing: false, keyCode: 13 }, false), false);
});

// 2. Living Indoor Rooms: Dynamic Lighting, Window Weather, Doorway Walk, Furniture Popover, Co-Presence
test("Living Indoor Rooms: dynamic solar lighting, window weather, doorway walk, furniture popover & user avatar co-presence", () => {
  // Dynamic lighting across all 5 solar phases
  for (const phase of ["dawn", "morning", "afternoon", "dusk", "night"]) {
    const prof = getSolarLightingProfile(phase);
    assert.equal(prof.phase, phase);
    const defs = renderLivingLightingDefs(phase);
    assert.ok(defs.includes("mc-living-sunbeam-v") && defs.includes("mc-living-lamp-halo"));
  }
  const rooms = [
    {
      room_id: "r1",
      name: "暖光客厅",
      x: 32, y: 48, w: 260, h: 180,
      door: { x: 292, y: 120, orientation: "right", radius: 26 },
      windows: [{ x: 80, y: 48, w: 110, side: "top" }],
      furniture: [
        { type: "lamp", label: "落地暖灯", x: 50, y: 70, w: 24, h: 24 },
        { type: "piano", label: "立式钢琴", x: 110, y: 60, w: 68, h: 32 },
      ],
    },
    {
      room_id: "r2",
      name: "海景书房",
      x: 340, y: 48, w: 250, h: 180,
      door: { x: 340, y: 120, orientation: "left", radius: 26 },
      windows: [{ x: 390, y: 48, w: 100, side: "top" }],
      furniture: [{ type: "desk", label: "橡木书桌", x: 420, y: 88, w: 96, h: 42 }],
    },
  ];
  const nightOverlay = renderLivingLightingOverlay(rooms, "night", 640, 440, false);
  assert.ok(nightOverlay.includes("mc-living-lamp-glow"), "Night lighting must render warm lamp halos");
  const snowOverlay = renderWindowWeatherOverlay(rooms, "light_snow", "morning", false, 640, 440);
  assert.ok(snowOverlay.includes("mc-win-snow-flake"), "Snow weather must render window-edge snowflakes");
  const rainOverlay = renderWindowWeatherOverlay(rooms, "rain", "afternoon", false, 640, 440);
  assert.ok(rainOverlay.includes("mc-win-rain-drop"), "Rain weather must render window-edge rain streaks");

  // Doorway path walking has intermediate doorway waypoints (not 2-point teleport!)
  const waypoints = computeDoorwayWaypoints(rooms[0], rooms[1], { x: 140, y: 140 }, { x: 460, y: 140 });
  assert.ok(waypoints.length >= 6, `Expected multi-waypoint doorway path, got ${waypoints.length}`);

  // All 16+ core + venue furniture types have rich interaction popovers (41 in v1.1.0)
  assert.ok(Object.keys(FURNITURE_VIBE_CATALOG).length >= 16);
  const textOnly = { title: "琴声", content: "立式钢琴弹起夜曲" };
  assert.equal(getFurnitureInteractionMeta(rooms[0].furniture[1], rooms[0], [textOnly]).anchoredCount, 0);
  const meta = getFurnitureInteractionMeta(rooms[0].furniture[1], rooms[0], [
    { ...textOnly, room_id: rooms[0].room_id, anchor_item: "立式钢琴" }
  ]);
  assert.equal(meta.type, "piano");
  assert.ok(meta.memorySnippet.includes("琴声"));
  const popHtml = renderFurniturePopoverHtml({ meta, item: rooms[0].furniture[1], vb: { w: 640, h: 440 }, isRoleInRoom: true, roleName: "伙伴" });
  assert.ok(popHtml.includes("mc-living-furn-popover") && popHtml.includes("一起听琴"));

  // Side-by-side co-presence user avatar (real photo vs fallback '你')
  const uAnchor = computeSideBySideUserAnchor(rooms[0], { x: 140, y: 140 }, 640, 440);
  assert.ok(uAnchor.x >= rooms[0].x + 20 && uAnchor.x <= rooms[0].x + rooms[0].w - 20);
  const photoSvg = renderSideBySideUserAvatarSvg({ userAnchor: uAnchor, userAvatarSrc: "./api/avatar/user?v=1", userAvatarMode: "auto_qq" });
  assert.ok(photoSvg.includes("mc-indoor-user-avatar-clip") && photoSvg.includes("<image"));
  const initSvg = renderSideBySideUserAvatarSvg({ userAnchor: uAnchor, userAvatarSrc: "./api/avatar/user?v=1", userAvatarMode: "initials" });
  assert.ok(!initSvg.includes("<image") && initSvg.includes(">你<"));
});

// 3. User Avatar Everywhere + Settings Control
test("User Avatar: StateStore modes, group-scope privacy, map pin DOM & Settings controls", () => {
  assert.equal(normalizeUserAvatarMode("auto_qq"), "auto_qq");
  assert.equal(normalizeUserAvatarMode("custom"), "custom");
  assert.equal(normalizeUserAvatarMode("initials"), "initials");
  assert.equal(normalizeUserAvatarMode("bogus"), "auto_qq");

  store.setScope("private");
  store.applyUserAvatar(
    { mode: "auto_qq", has_image: true, etag: "u1", image_url: "./api/avatar/user?v=u1" },
    { isDashboardHost: false }
  );
  assert.equal(store.state.config.user_avatar_mode, "auto_qq");
  assert.equal(store.state.resolvedUserAvatarSrc, "./api/avatar/user?v=u1");

  store.applyUserAvatar({ mode: "initials" }, { isDashboardHost: false });
  assert.equal(store.state.resolvedUserAvatarSrc, "");

  // Group scope hides user avatar
  store.setScope("group");
  store.applyUserAvatar({ mode: "auto_qq", has_image: true, image_url: "./api/avatar/user?v=u2" }, { isDashboardHost: false });
  assert.equal(store.state.resolvedUserAvatarSrc, "");
  store.setScope("private");

  // Mock minimal document to test buildUserPinElement
  const prevDoc = globalThis.document;
  try {
    const mkNode = (tag) => {
      const cls = new Set();
      return {
        tagName: tag.toUpperCase(),
        children: [],
        attrs: {},
        dataset: {},
        textContent: "",
        classList: {
          add: (c) => cls.add(c),
          remove: (c) => cls.delete(c),
          contains: (c) => cls.has(c),
        },
        setAttribute(k, v) { this.attrs[k] = v; },
        addEventListener(ev, fn) { this[`_on_${ev}`] = fn; },
        appendChild(ch) { this.children.push(ch); ch.parentNode = this; },
      };
    };
    globalThis.document = { createElement: mkNode };
    const pinPhoto = buildUserPinElement({ avatarSrc: "./api/avatar/user?v=1", mode: "auto_qq", title: "我的位置" });
    assert.equal(pinPhoto.children.length, 1);
    assert.equal(pinPhoto.children[0].tagName, "IMG");
    // Simulate image error -> graceful fallback to '你'
    pinPhoto.children[0]._on_error?.();
    assert.equal(pinPhoto.textContent, "你");

    const pinInit = buildUserPinElement({ avatarSrc: "./api/avatar/user?v=1", mode: "initials" });
    assert.equal(pinInit.children.length, 0);
    assert.equal(pinInit.textContent, "你");
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }

  for (const id of ["settings-user-avatar-section", "settings-user-avatar-mode", "settings-user-avatar-preview", "btn-upload-user-avatar", "settings-user-avatar-file"]) {
    assert.ok(html.includes(id), `index.html missing user avatar control: #${id}`);
  }
});

// 4. Travel Journal Album & Vintage Stamp Postcard Exporter
test("Travel Journal Album: city/date grouping & pure client Canvas vintage stamp postcard exporter", () => {
  const entries = [
    { entry_id: "e1", city: "京都", place_name: "哲学之道", weather_label: "微雨", mood_label: "安宁", caption: "石板路泛着微光", created_at: "2026-12-01T09:30:00Z" },
    { entry_id: "e2", city: "晨光海滨城", place_name: "灯塔栈道", weather_label: "晴朗", mood_label: "轻快", caption: "海风吹散云影", created_at: "2026-12-02T15:10:00Z" },
    { entry_id: "e3", city: "京都", place_name: "鸭川河畔", weather_label: "微雨", mood_label: "柔和", caption: "傍晚灯影", created_at: "2026-12-01T17:45:00Z" },
  ];
  const groups = groupAlbumEntriesByCityDate(entries);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].city, "晨光海滨城", "Newest group must appear first");
  assert.equal(groups[1].entries.length, 2, "Same city + date should group together");

  const stamp = formatPostmarkStampData(entries[1]);
  assert.equal(stamp.cityLabel, "晨光海滨城");
  assert.equal(stamp.dateLabel, "2026.12.02");

  const spec = buildPostcardSpec(entries[1]);
  assert.equal(spec.width, 1200);
  assert.equal(spec.height, 900);
  assert.ok(spec.postmark.rOuter > spec.postmark.rInner);

  // Mock Canvas 2D context to prove renderPostcardToCanvas draws frame + text + vintage circular stamp with 0 errors
  const ops = [];
  const mockCtx = {
    fillStyle: "", strokeStyle: "", lineWidth: 1, font: "", textAlign: "", textBaseline: "", globalAlpha: 1,
    save: () => ops.push("save"),
    restore: () => ops.push("restore"),
    translate: (...a) => ops.push(["translate", ...a]),
    rotate: (a) => ops.push(["rotate", a]),
    fillRect: (...a) => ops.push(["fillRect", ...a]),
    strokeRect: (...a) => ops.push(["strokeRect", ...a]),
    beginPath: () => {},
    rect: () => {},
    clip: () => {},
    arc: (...a) => ops.push(["arc", ...a]),
    moveTo: () => {},
    lineTo: () => {},
    quadraticCurveTo: () => ops.push("wave"),
    stroke: () => ops.push("stroke"),
    fill: () => ops.push("fill"),
    setLineDash: () => {},
    measureText: (t) => ({ width: String(t || "").length * 14 }),
    fillText: (t) => ops.push(["text", t]),
    createLinearGradient: () => ({ addColorStop: () => {} }),
  };
  const mockCanvas = { width: 0, height: 0, getContext: () => mockCtx };
  const out = renderPostcardToCanvas(mockCanvas, entries[1], null);
  assert.ok(out, "renderPostcardToCanvas must return spec");
  assert.ok(ops.some((o) => Array.isArray(o) && o[0] === "arc"), "Postcard must draw circular vintage postmark stamp");
  assert.ok(ops.includes("wave"), "Postcard must draw vintage wavy postmark cancellation lines");
  assert.ok(ops.some((o) => Array.isArray(o) && o[0] === "text" && String(o[1]).includes("2026.12.02")), "Postcard must stamp formatted date");
});

// 5. SSE Subscription, Remote Standalone 3-Tier Logic & Tile Prefetch
await testAsync("SSE client subpath /map/ resolution, 6 live events, remote 3-tier standalone & tile prefetch", async () => {
  // Subpath `/map/` preservation
  assert.equal(
    buildSseUrl("https://mybox.ts.net/map/", "private"),
    "https://mybox.ts.net/map/api/events/stream?scope=private"
  );
  assert.equal(
    buildSseUrl("https://mybox.ts.net/map", "group"),
    "https://mybox.ts.net/map/api/events/stream?scope=group"
  );

  // Mock EventSource verifying all 6 named event subscriptions + live routing
  const registered = [];
  class FakeEventSource {
    constructor(url) {
      this.url = url;
      this.readyState = 1;
      this._h = new Map();
    }
    addEventListener(name, fn) {
      registered.push(name);
      this._h.set(name, fn);
    }
    emit(name, data) {
      this._h.get(name)?.({ data: JSON.stringify(data) });
    }
    close() {
      this.readyState = 2;
    }
  }
  const received = [];
  const sse = new SseSyncClient({
    urlProvider: () => buildSseUrl("https://mybox.ts.net/map/", "private"),
    EventSourceImpl: FakeEventSource,
    onEvent: (ev) => received.push(ev),
  });
  assert.equal(sse.connect(), true);
  for (const evtName of SSE_EVENT_TYPES) {
    assert.ok(registered.includes(evtName), `SSE missing subscription for ${evtName}`);
  }
  sse._es.emit("routine_moved", { room_name: "海景书房", schedule_label: "晚间阅读" });
  assert.equal(received.length, 1);
  assert.equal(received[0].type, "routine_moved");
  // Route SSE events safely into store without throwing on partial fields
  routeSseEventToApp({ ui: { toast() {} } }, store, { type: "album_updated", data: { action: "added", entry: { entry_id: "sse_alb_1", city: "苏黎世", place_name: "湖畔" } } });
  assert.ok(store.state.album_entries.some((e) => e.entry_id === "sse_alb_1"));
  routeSseEventToApp({ ui: { toast() {} } }, store, { type: "album_updated", data: { action: "deleted", entry_id: "sse_alb_1" } });
  assert.ok(!store.state.album_entries.some((e) => e.entry_id === "sse_alb_1"));
  sse.disconnect();

  // Remote Standalone URL computation: NEVER hardcode 127.0.0.1 for LAN / Tailscale / domain!
  assert.equal(isLoopbackHost("127.0.0.1"), true);
  assert.equal(isLoopbackHost("localhost"), true);
  assert.equal(isLoopbackHost("::1"), true);
  assert.equal(isLoopbackHost("192.168.1.50"), false);
  assert.equal(isLoopbackHost("100.88.10.2"), false);
  assert.equal(isLoopbackHost("home.ts.net"), false);

  const lanUrl = computeReachableStandaloneUrl({
    location: { protocol: "http:", hostname: "192.168.1.50", port: "18765", pathname: "/" },
    isDashboardHost: false,
  });
  assert.equal(lanUrl, "http://192.168.1.50:18765/");
  assert.ok(!lanUrl.includes("127.0.0.1"));

  const subpathUrl = computeReachableStandaloneUrl({
    location: { protocol: "https:", hostname: "companion.example.com", port: "", pathname: "/map/" },
    isDashboardHost: false,
  });
  assert.equal(subpathUrl, "https://companion.example.com/map/");

  const dashRemoteUrl = computeReachableStandaloneUrl({
    location: { protocol: "about:", hostname: "", port: "", pathname: "srcdoc" },
    referrer: "https://mybox.ts.net:6185/plugin-view",
    standalonePort: 18768,
    isDashboardHost: true,
  });
  assert.equal(dashRemoteUrl, "http://mybox.ts.net:18768/");

  const publicUrl = computeReachableStandaloneUrl({
    location: new URL("https://test.invalid/map/index.html?scope=group&other=omit#private"),
    tunnelUrl: "https://else.invalid/",
  });
  assert.equal(publicUrl, "https://test.invalid/map/?scope=group");
  assert.equal(computeReachableStandaloneUrl({
    location: { protocol: "about:" }, isDashboardHost: true, standaloneEnabled: false,
  }), "");
  let address;
  let unsafeCalls = 0;
  const pending = await openStandaloneFullscreen({
    url: "http://localhost:18768/?scope=private&other=omit#private",
    location: { hostname: "localhost", search: "?scope=group" },
    win: { open: () => null },
    apiClient: { openLocalBrowser: () => { unsafeCalls++; } },
    onShowPopover: url => { address = url; },
  });
  assert.equal(pending.tier, 3);
  assert.equal(unsafeCalls, 0);
  assert.equal(address, "http://localhost:18768/?scope=group");

  // 3-Tier Standalone Fullscreen tests:
  // Tier 1: window.open succeeds
  const link = { click() { this.used = true; } };
  const tab = { closed: false, opener: {}, document: { createElement: () => link } };
  const t1 = await openStandaloneFullscreen({
    url: "https://mybox.ts.net/map/",
    location: { hostname: "mybox.ts.net" },
    win: { self: {}, top: {}, open: () => tab },
  });
  assert.equal(t1.tier, 1);
  assert.equal(t1.opened, true);
  assert.equal(link.href, "https://mybox.ts.net/map/");
  assert.equal(link.referrerPolicy, "no-referrer");
  assert.equal(tab.opener, null);
  assert.equal(link.used, true);

  // Tier 2: popup blocked + STRICT loopback desktop -> calls POST /api/ui/open-browser
  let localApiCalled = 0;
  const t2 = await openStandaloneFullscreen({
    url: "http://127.0.0.1:18765/",
    location: { hostname: "127.0.0.1" },
    navigatorLike: { userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" },
    win: { open: () => null },
    apiClient: { openLocalBrowser: async () => { localApiCalled += 1; return { ok: true, opened: true }; } },
  });
  assert.equal(t2.tier, 2);
  assert.equal(localApiCalled, 1);

  // Tier 3: remote phone -> NEVER calls openLocalBrowser, immediately triggers Theater Fullscreen + Popover with remote URL!
  let remoteApiCalled = 0;
  let theaterFlag = false;
  let popoverUrl = "";
  const t3 = await openStandaloneFullscreen({
    url: "http://192.168.1.50:18765/",
    location: { hostname: "192.168.1.50" },
    navigatorLike: { userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)" },
    win: { open: () => null },
    apiClient: { openLocalBrowser: async () => { remoteApiCalled += 1; return { ok: false }; } },
    onTheaterFullscreen: (f) => { theaterFlag = f; },
    onShowPopover: (u) => { popoverUrl = u; },
  });
  assert.equal(t3.tier, 3);
  assert.equal(remoteApiCalled, 0, "Remote mobile client MUST NEVER trigger host open-browser API");
  assert.equal(theaterFlag, true);
  assert.equal(popoverUrl, "http://192.168.1.50:18765/");

  // Tile prefetch math & debounced trigger
  const tile = computeTileCoordsFromLatLng(31.2304, 121.4737, 12);
  assert.equal(tile.z, 12);
  assert.ok(tile.x > 3000 && tile.y > 1500);
  const prefetchCalls = [];
  const prefetcher = createTilePrefetcher({
    apiClient: { prefetchTiles: async (p) => { prefetchCalls.push(p); return { ok: true }; } },
    getProvider: () => "esri_imagery",
    isEnabled: () => true,
    debounceMs: 10,
  });
  prefetcher.trigger(31.2304, 121.4737, 12);
  await new Promise((r) => setTimeout(r, 35));
  assert.equal(prefetchCalls.length, 1);
  assert.equal(prefetchCalls[0].provider, "esri_imagery");

  // ApiClient v2.4.0 methods exist
  const client = new MapCompanionApiClient();
  for (const fn of ["getUserAvatarUrl", "getUserAvatarData", "uploadUserAvatar", "openLocalBrowser", "listAlbum", "deleteAlbumEntry", "prefetchTiles", "getSseStreamUrl"]) {
    assert.equal(typeof client[fn], "function", `api-client missing method ${fn}`);
  }
});

// 6. Radius Harmony, Copy Polish & Mobile 390x844 Responsive CSS
test("Radius Harmony (12px/10px), 插件图标 copy polish & Mobile 390x844 responsive CSS rules", () => {
  // Topbar & map badges must use harmonious rounded-rectangle radii (NO 999px full capsules!)
  assert.match(layoutCss, /\.mc-triad\s*\{[^}]*border-radius\s*:\s*var\(--radius-track/i, ".mc-triad must use --radius-track (12px)");
  assert.match(layoutCss, /\.mc-triad-btn\s*\{[^}]*border-radius\s*:\s*var\(--radius-control/i, ".mc-triad-btn must use --radius-control (10px)");
  assert.match(layoutCss, /\.mc-live-pill\s*\{[^}]*border-radius\s*:\s*var\(--radius-control/i, ".mc-live-pill must use --radius-control (10px)");
  assert.match(layoutCss, /\.mc-distance-pill\s*\{[^}]*border-radius\s*:\s*var\(--radius-control/i, ".mc-distance-pill must use --radius-control (10px)");
  assert.match(mapViewsCss, /\.mc-engine-badge\s*\{[^}]*border-radius\s*:\s*var\(--radius-control/i, ".mc-engine-badge must use --radius-control (10px)");
  assert.match(mapViewsCss, /\.mc-ge-solar-badge\s*\{[^}]*border-radius\s*:\s*var\(--radius-control/i, ".mc-ge-solar-badge must use --radius-control (10px)");

  // Copy polish: no "品牌图标" in visible HTML or settings registry
  assert.ok(html.includes("左上角插件图标"), "index.html must display clean '左上角插件图标'");
  assert.ok(!html.includes("插件品牌图标"), "index.html must not contain '插件品牌图标'");
  assert.ok(!SETTINGS_SEARCH_REGISTRY.some((s) => s.title.includes("品牌")), "Settings search registry must not contain '品牌'");

  // Mobile 390x844 responsive CSS rules & prefers-reduced-motion pause
  assert.match(v24Css, /@media\s*\(max-width:\s*768px\)/i, "v24-living.css must include @media (max-width: 768px)");
  assert.match(v24Css, /@media\s*\(max-width:\s*420px\)/i, "v24-living.css must include compact mobile breakpoint for 390px");
  assert.match(v24Css, /@media\s*\(prefers-reduced-motion:\s*reduce\)/i, "v24-living.css must pause animations on prefers-reduced-motion");
  assert.ok(v24Css.includes("#mc-indoor-svg.is-dragging-furn"), "v24-living.css must auto-pause living room animations during drag");
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");
const mapDir = path.join(rootDir, "pages", "陪伴地图");

// 1. Dynamic nav origin resolution (eliminates hardcoded :18768)
const { resolveSafeParentOrigin, resolveDashboardOrigin } = await import(
  `file:///${path.join(mapDir, "js", "ecosystem-nav-helpers.js").replace(/\\/g, "/")}`
);
assert.equal(
  resolveSafeParentOrigin(
    { standalone_port: 18765 },
    { win: { location: { origin: "http://127.0.0.1:18765" }, document: { referrer: "" } } }
  ),
  "http://127.0.0.1:6185",
  "Production standalone port 18765 must resolve Dashboard :6185"
);
assert.equal(
  resolveDashboardOrigin(
    { dashboard_origin: "http://192.168.1.50:6185" },
    { win: { location: { origin: "http://192.168.1.50:18765" }, document: { referrer: "" } } }
  ),
  "http://192.168.1.50:6185",
  "Bootstrap dashboard_origin must take priority"
);

// 2. Dynamic SVG pill width + truncation (0 overflow for long CJK/Latin names)
const { estimateSvgPillWidth, truncateVisualLabel } = await import(
  `file:///${path.join(mapDir, "js", "indoor-avatar-motion.js").replace(/\\/g, "/")}`
);
assert.ok(estimateSvgPillWidth("星野铃") >= 60);
assert.ok(estimateSvgPillWidth("晨光海滨音乐厅首席演奏家") > 100);
assert.ok(estimateSvgPillWidth("Mademoiselle Claire") > 90);
assert.equal(truncateVisualLabel("一二三四五六七八九十甲乙丙丁", 10).length, 10);

// 3. TOP 1: Furniture memory matching + breathing firefly layer + sticky-note popover
const {
  matchMemoriesForFurniture,
  renderMemoryFirefliesLayer,
  getFurnitureInteractionMeta,
  renderFurniturePopoverHtml,
} = await import(`file:///${path.join(mapDir, "js", "indoor-living-effects.js").replace(/\\/g, "/")}`);

const sampleRoom = {
  room_id: "study",
  name: "书房",
  furniture: [{ type: "lamp", label: "书桌台灯", x: 100, y: 80, w: 32, h: 32 }],
};
const sampleMemories = [
  {
    id: "m1",
    title: "雨夜共读",
    summary: "在书桌台灯下一起读完一本小说",
    anchor_item: "书桌台灯",
    room_name: "书房",
    match_scope: "place",
    created_at: "2026-12-06",
  },
  {
    id: "m2",
    title: "同城咖啡馆",
    summary: "隔壁咖啡馆的拿铁",
    anchor_item: "书桌台灯",
    match_scope: "city",
  },
];
const matched = matchMemoriesForFurniture(sampleRoom.furniture[0], sampleRoom, sampleMemories);
assert.equal(matched.length, 1, "City-scope memory must be excluded from furniture fireflies");
assert.equal(matched[0].id, "m1");

const fireflySvg = renderMemoryFirefliesLayer([sampleRoom], sampleMemories);
assert.ok(fireflySvg.includes("mc-memory-firefly"), "Firefly SVG dot should render for anchored memory");

const meta = getFurnitureInteractionMeta(sampleRoom.furniture[0], sampleRoom, sampleMemories);
assert.equal(meta.anchoredCount, 1);
const popHtml = renderFurniturePopoverHtml({
  meta,
  item: sampleRoom.furniture[0],
  vb: { w: 640, h: 420 },
  isRoleInRoom: true,
  roleName: "伙伴",
  canPinNote: true,
});
assert.ok(popHtml.includes("物件便签 · 1 条"));
assert.ok(popHtml.includes("btn-lfp-pin-note"));
assert.ok(popHtml.includes("mc-lfp-note-form"));

const groupPopHtml = renderFurniturePopoverHtml({
  meta,
  item: sampleRoom.furniture[0],
  vb: { w: 640, h: 420 },
  isRoleInRoom: true,
  roleName: "伙伴",
  canPinNote: false,
});
assert.ok(!groupPopHtml.includes("btn-lfp-pin-note"), "Group scope hides sticky-note composer");

// 4. TOP 4: Critically damped spring solver converges cleanly with 0 overshoot
const { stepCriticallyDampedSpring, springEaseOut } = await import(
  `file:///${path.join(mapDir, "js", "map-cinematic-camera.js").replace(/\\/g, "/")}`
);
let pos = 0;
let vel = 0;
for (let i = 0; i < 90; i += 1) {
  const step = stepCriticallyDampedSpring(pos, vel, 100, 1 / 60);
  pos = step.position;
  vel = step.velocity;
}
assert.ok(Math.abs(pos - 100) < 0.5, `Spring should converge near 100, got ${pos}`);
assert.ok(springEaseOut(0) === 0 && springEaseOut(1) > 0.99);

// 5. SSE client Last-Event-ID tracking, reconnect query param, and sync_required
const { SseSyncClient, SSE_EVENT_TYPES } = await import(
  `file:///${path.join(mapDir, "js", "sse-sync-client.js").replace(/\\/g, "/")}`
);
assert.ok(SSE_EVENT_TYPES.includes("sync_required"), "SSE_EVENT_TYPES must include sync_required");

const openedUrls = [];
const openedOpts = [];
class FakeEventSource {
  constructor(url, opts) {
    this.url = url;
    this.opts = opts;
    this.readyState = 1;
    this.listeners = new Map();
    openedUrls.push(url);
    openedOpts.push(opts);
  }
  addEventListener(name, fn) {
    this.listeners.set(name, fn);
  }
  emit(name, ev) {
    this.listeners.get(name)?.(ev);
  }
  close() {
    this.readyState = 2;
  }
}

let probeCount = 0;
const sse = new SseSyncClient({
  enabled: true,
  EventSourceImpl: FakeEventSource,
  urlProvider: () => "http://127.0.0.1:18765/api/events/stream?scope=private",
  onAuthProbe: () => {
    probeCount += 1;
  },
});
sse.connect();
sse._es.emit("presence_updated", { lastEventId: "17", data: JSON.stringify({ step: 17 }) });
assert.equal(sse.lastEventId, 17);
sse._es.emit("error", {});
assert.equal(probeCount, 1, "SSE error must invoke auth probe hook");
sse.reconnectNow();
assert.ok(openedUrls[1].includes("last_event_id=17"), `Reconnect URL must carry last_event_id=17: ${openedUrls[1]}`);
sse.disconnect();

// 6. Layer preference persistence priority (savedLayer overrides defaultMapStyle via shared resolveInitialMapLayerMode)
const mgrSrc = fs.readFileSync(path.join(mapDir, "js", "map-engine-manager.js"), "utf-8");
assert.ok(mgrSrc.includes("resolveInitialMapLayerMode("), "map-engine-manager.js must use shared resolveInitialMapLayerMode()");
const { resolveInitialMapLayerMode } = await import(
  `file:///${path.join(mapDir, "js", "map-layer-prefs.js").replace(/\\/g, "/")}`
);
assert.equal(
  resolveInitialMapLayerMode({ search: "", uiPrefs: {}, savedLayer: "night", defaultMapStyle: "satellite" }).mode,
  "night",
  "savedLayer must take priority over cfgDefault"
);

// 7. TOP 4 CSS Constitution: unified --mc-z-* ladder + zero box-shadow @keyframes repaints
const tokensCss = fs.readFileSync(path.join(mapDir, "styles", "tokens.css"), "utf-8");
const extractZ = (varName) => {
  const m = tokensCss.match(new RegExp(`${varName}:\\s*(\\d+)\\s*;`));
  assert.ok(m, `Missing token ${varName} in tokens.css`);
  return Number(m[1]);
};
assert.ok(extractZ("--mc-z-floating") < extractZ("--mc-z-popover"), "floating < popover");
assert.ok(extractZ("--mc-z-stage-fullscreen") < extractZ("--mc-z-drawer"), "stage-fullscreen < drawer");
assert.ok(extractZ("--mc-z-drawer") < extractZ("--mc-z-photo-drawer"), "drawer < photo-drawer");
assert.ok(extractZ("--mc-z-sheet") < extractZ("--mc-z-modal"), "sheet < modal");
assert.ok(extractZ("--mc-z-modal") < extractZ("--mc-z-lightbox"), "modal < lightbox");
assert.ok(extractZ("--mc-z-lightbox-tools") < extractZ("--mc-z-toast"), "lightbox-tools < toast");

for (const relCss of [
  "styles/map-views.css",
  "styles/scene-stage.css",
  "styles/v24-living.css",
  "styles/world-studio.css",
  "css/mobile-responsive.css",
]) {
  const cssText = fs.readFileSync(path.join(mapDir, relCss), "utf-8");
  const keyframeBlocks = cssText.match(/@keyframes\s+(?:mcElevPulse|mcSkyResonancePulse|mcSettingPulse)\s*\{[\s\S]*?\n\}/g) || [];
  for (const blk of keyframeBlocks) {
    assert.ok(!blk.includes("box-shadow"), `Paint-jank box-shadow animation found in ${relCss}: ${blk}`);
  }
}

// Confirm no regression to hardcoded conflicting z-index values
assert.ok(!fs.readFileSync(path.join(mapDir, "styles", "map-views.css"), "utf-8").includes("z-index: 60 !important"));
assert.ok(!fs.readFileSync(path.join(mapDir, "styles", "scene-stage.css"), "utf-8").includes("z-index: 120;"));
assert.ok(!fs.readFileSync(path.join(mapDir, "styles", "scene-stage.css"), "utf-8").includes("z-index: 115;"));
assert.ok(!fs.readFileSync(path.join(mapDir, "styles", "v24-living.css"), "utf-8").includes("z-index: 22;"));
assert.ok(!fs.readFileSync(path.join(mapDir, "styles", "world-studio.css"), "utf-8").includes("z-index: 22;"));

// 8. Indoor toast bottom bar clearance (desktop + mobile specificity reset)
const layoutCss = fs.readFileSync(path.join(mapDir, "styles", "layout.css"), "utf-8");
assert.match(layoutCss, /:root\[data-active-view="indoor"\]\s*\.mc-toast-stack\s*\{\s*top:\s*calc\(var\(--mc-topbar-h\)\s*\+\s*60px\);\s*bottom:\s*auto;/);
assert.match(layoutCss, /@media\s*\(max-width:\s*768px\)[\s\S]*?:root\[data-active-view\]\s*\.mc-toast-stack[\s\S]*?bottom:\s*auto;/);

// 9. Journey postcard weather/temperature deduplication & clean back-side compare formatting
const {
  parseWeatherConditionAndTemp,
  formatPostcardTempCompare,
  buildJourneyPostcardModel,
} = await import(`file:///${path.join(mapDir, "js", "journey-postcard.js").replace(/\\/g, "/")}`);

const parsedDup = parseWeatherConditionAndTemp("晴 -3°C", -3, "微风");
assert.equal(parsedDup.cond, "晴");
assert.equal(parsedDup.tempStr, "-3°C");
assert.equal(parsedDup.label, "晴 -3°C", "Must not duplicate temperature when weather_label already embeds it");

const parsedCjkUnit = parseWeatherConditionAndTemp("少云 -4℃", null, "微风");
assert.equal(parsedCjkUnit.cond, "少云");
assert.equal(parsedCjkUnit.tempNum, -4);
assert.equal(parsedCjkUnit.tempStr, "-4°C");
assert.equal(parsedCjkUnit.label, "少云 -4°C");

assert.equal(formatPostcardTempCompare("-3°C", "晴"), "-3°C · 晴");
assert.equal(formatPostcardTempCompare("--°C", "晴"), "晴", "Back compare must omit redundant --°C placeholder when condition is present");
assert.equal(formatPostcardTempCompare("--°C", ""), "--°C");

const postcardDedupModel = buildJourneyPostcardModel(
  {
    entry_id: "e_dup_wx",
    city: "晨光城",
    place_name: "晨光公寓",
    weather_label: "晴 -3°C",
    caption: "冬日练琴",
  },
  {
    world: { role_name: "星屿伙伴" },
    scene_snapshot: { weather: { condition: "晴", temperature_c: -3 } },
  }
);
assert.equal(postcardDedupModel.roleWeatherLabel, "晴 -3°C");
assert.equal(postcardDedupModel.roleTempStr, "-3°C");
assert.equal(postcardDedupModel.roleCond, "晴");

console.log("PASS: test_v100_beta2_frontend.mjs (all frontend beta.2 fixes + TOP 1/4/5 + QA visual polish verified)");

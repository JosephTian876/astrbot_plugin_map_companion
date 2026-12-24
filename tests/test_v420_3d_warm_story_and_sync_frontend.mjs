/**
 * Frontend regression suite for:
 * - Item #3: Warm sunlit 3D building lighting presets (4 warm light-vector presets, 0 cold #8fb3e8 crush)
 * - OCD Border-Radius #175: All 8 concentric & sibling border-radius fixes + smooth 4px round preset
 * - Item #4: Frontend SSE spatial_activity: null clear (zero scene_snapshot shadowing)
 * - Item #5: 100% live schedule mirror (reject zombie departed) & crisp 2-line non-truncating story arc card
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_ROOT, "js");
const STYLES_DIR = path.join(PAGE_ROOT, "styles");
const importJs = (name) => import(new URL(`../pages/陪伴地图/js/${name}`, import.meta.url));

test("Item #3: Warm 4-preset city atmosphere decouples light vector3d from cold #8fb3e8 night crush", async () => {
  const { computeSolarSkyAndLight } = await importJs("map-controls-3d.js");
  const { buildSatellite3dBuildingPaint } = await importJs("map-engine-perf.js");

  // 1. Late-night rain at 03:19 local on light vector3d -> Warm-Lit Parchment Night (#f4e6d0), NEVER #8fb3e8!
  const nightRain = computeSolarSkyAndLight(47.3769, 8.5417, {
    date: new Date("2026-12-23T02:19:00Z"),
    realDayNight: true,
    layerMode: "vector3d",
    theme: "dawn",
    zoom: 15.5,
    weatherCode: "rain",
    skipTerminatorGeoJson: true,
  });
  assert.equal(nightRain.atmospherePreset, "warm_parchment_night");
  assert.equal(nightRain.light.color, "#f4e6d0");
  assert.notEqual(nightRain.light.color, "#8fb3e8");
  assert.equal(nightRain.sky["atmosphere-blend"], 0);
  assert.ok(nightRain.sky["fog-ground-blend"] >= 0.36 && nightRain.sky["fog-ground-blend"] <= 0.46);

  // 2. Warm Daylight (#fff8eb)
  const daylight = computeSolarSkyAndLight(47.3769, 8.5417, {
    date: new Date("2026-06-21T11:30:00Z"),
    realDayNight: true,
    layerMode: "vector3d",
    theme: "dawn",
    zoom: 15.5,
    weatherCode: "clear",
    skipTerminatorGeoJson: true,
  });
  assert.equal(daylight.atmospherePreset, "warm_daylight");
  assert.equal(daylight.light.color, "#fff8eb");
  assert.equal(daylight.sky["horizon-color"], "#f2ece0");
  assert.equal(daylight.sky["fog-ground-blend"], 0.32);

  // 3. Golden Hour (#ffe3b8 @ polar 64 deg)
  const golden = computeSolarSkyAndLight(47.3769, 8.5417, {
    date: new Date("2026-06-21T18:45:00Z"),
    realDayNight: true,
    layerMode: "vector3d",
    theme: "dawn",
    zoom: 15.5,
    weatherCode: "clear",
    skipTerminatorGeoJson: true,
  });
  assert.equal(golden.atmospherePreset, "golden_hour");
  assert.equal(golden.light.color, "#ffe3b8");
  assert.equal(golden.light.position[2], 64);

  // 4. Cozy Rain during daytime (#f5f1ea, fog-ground-blend 0.46)
  const cozyRain = computeSolarSkyAndLight(47.3769, 8.5417, {
    date: new Date("2026-06-21T11:30:00Z"),
    realDayNight: true,
    layerMode: "vector3d",
    theme: "dawn",
    zoom: 15.5,
    weatherCode: "rain",
    skipTerminatorGeoJson: true,
  });
  assert.equal(cozyRain.atmospherePreset, "cozy_rain");
  assert.equal(cozyRain.light.color, "#f5f1ea");
  assert.equal(cozyRain.sky["fog-ground-blend"], 0.46);

  // 5. Cool #d4e2f7 strictly reserved for dark night map themes / night layer
  const darkNight = computeSolarSkyAndLight(47.3769, 8.5417, {
    date: new Date("2026-12-23T02:19:00Z"),
    realDayNight: true,
    layerMode: "night",
    theme: "starlight_blueprint",
    zoom: 15.5,
    skipTerminatorGeoJson: true,
  });
  assert.equal(darkNight.atmospherePreset, "midnight_blueprint");
  assert.equal(darkNight.light.color, "#d4e2f7");

  // Single-pass opaque satellite 3D buildings use warm sunlit limestone ramp
  const satPaint = buildSatellite3dBuildingPaint("satellite");
  assert.equal(satPaint["fill-extrusion-opacity"], 1.0);
  assert.ok(satPaint["fill-extrusion-color"].includes("#e0d6c6"));
  assert.ok(satPaint["fill-extrusion-color"].includes("#f6efe2"));
});

test("OCD Border-Radius #175: all 8 concentric & sibling border-radius fixes verified in CSS", () => {
  const tokensCss = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const livingCss = fs.readFileSync(path.join(STYLES_DIR, "living-revamp.css"), "utf8");
  const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");

  // Smooth round preset even 4px steps: 4/6/10/14/18/22px
  assert.match(
    tokensCss,
    /:root\[data-radius="round"\]\s*\{[^}]*--mc-r-2xs:\s*4px;[^}]*--mc-r-micro:\s*6px;[^}]*--mc-r-control:\s*10px;[^}]*--mc-r-subcard:\s*14px;[^}]*--mc-r-panel:\s*18px;[^}]*--mc-r-stage:\s*22px;/
  );

  // Concentric sidebar sub-blocks inside .mc-card (outer --mc-r-stage 20px - padding 12px = inner --mc-r-control 8px exact)
  assert.match(layoutCss, /\.mc-card\s*\{[^}]*border-radius:\s*var\(--mc-r-stage\);[^}]*padding:\s*12px;/s);
  assert.match(layoutCss, /\.mc-role-quote\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(layoutCss, /\.mc-asb-btn\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(livingCss, /\.mc-story-arc-card\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(livingCss, /\.mc-window-strip\s*\{[^}]*padding:\s*8px\s+10px;[^}]*border-radius:\s*var\(--mc-r-control\);/s);

  // Concentric inner controls inside .mc-window-strip and .mc-story-arc-card
  assert.match(livingCss, /\.mc-win-pill\s*\{[^}]*border-radius:\s*var\(--mc-r-micro\);/s);
  assert.match(livingCss, /\.mc-win-open-btn\s*\{[^}]*border-radius:\s*var\(--mc-r-micro\);/s);
  assert.match(livingCss, /\.mc-arc-ch\s*\{[^}]*border-radius:\s*var\(--mc-r-micro\);/s);
  assert.match(livingCss, /\.mc-arc-foot\s+\.mc-btn-xs\s*\{[^}]*border-radius:\s*var\(--mc-r-micro\);/s);

  // Floating map HUD alignment (38px compass matching 38px circle-btn & zoom-pill; 3px thumb frame)
  assert.match(mapViewsCss, /\.mc-ge-dial-btn\s*\{[^}]*width:\s*38px;[^}]*height:\s*38px;[^}]*border-radius:\s*50%;/s);
  assert.match(mapViewsCss, /\.mc-ge-thumb-card\s*\{[^}]*padding:\s*3px;[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);
  assert.match(mapViewsCss, /\.mc-ge-thumb-preview\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
});

test("Item #4: SSE spatial_activity: null synchronously clears scene_snapshot and hides pill without shadowing", async () => {
  const { store } = await importJs("state-store.js");
  const { resolveSpatialActivityPill } = await importJs("ecosystem-bridge.js");

  const st = new store.constructor();
  const activeGame = {
    active: true,
    source: "game",
    phase: "start",
    activity: "neon_snake",
    activity_label: "光轮贪吃蛇",
    game_name: "光轮贪吃蛇",
    label: "对弈中 · 光轮贪吃蛇",
    furniture_label: "餐桌",
    co_present: true,
  };
  st.set({
    scope: "private",
    presence: { state: "co_present", co_present: true },
    spatial_activity: activeGame,
    scene_snapshot: { status: "co_present", spatial_activity: activeGame },
  });
  const pillBefore = resolveSpatialActivityPill(st.state);
  assert.ok(pillBefore);
  assert.equal(pillBefore.text, "对弈中 · 光轮贪吃蛇 · 餐桌");

  // SSE spatial_activity: null patch MUST clear BOTH state.spatial_activity AND scene_snapshot.spatial_activity!
  st.applyLivePatch({ presence: { state: "observing", co_present: false }, spatial_activity: null }, "spatial_activity");
  assert.equal(st.state.spatial_activity, null);
  assert.equal(st.state.scene_snapshot.spatial_activity, null);
  assert.equal(resolveSpatialActivityPill(st.state), null);

  // Even if an unpatched snapshot still carries stale spatial_activity, explicit state.spatial_activity=null wins!
  assert.equal(
    resolveSpatialActivityPill({ scope: "private", spatial_activity: null, scene_snapshot: { spatial_activity: activeGame } }),
    null
  );
});

test("Item #5: Schedule banner rejects zombie departed legs & mirrors live host idle-gap + exact 1/7 count", async () => {
  const { resolveActiveScheduleBanner } = await importJs("linkage-diagnostics.js");

  // 1. Zombie autonomous departed leg while role is staying/idle MUST NOT render as 前往中!
  const zombieOnly = resolveActiveScheduleBanner(
    {
      scope: "private",
      presence: { state: "staying", transit: null },
      scene_snapshot: { timezone: "Europe/Zurich", status: "staying", place_name: "河畔公寓" },
    },
    [{ id: "z1", source: "autonomous_daily", status: "departed", title: "去街角咖啡屋逛逛", departure_local: "08:47", dwell_minutes: 45 }]
  );
  assert.equal(zombieOnly, null, "Zombie departed leg when presence.state !== commuting must be suppressed");

  // 2. Live companion today_calendar_items idle gap mirrors "当前空闲 · 下一项 10:31" and exact "1/7" count
  const todayCal = [
    { id: "c1", title: "夜间睡眠", start_local: "00:30", end_local: "03:06", status: "completed" },
    { id: "c2", title: "晨间指关节活动与肖邦练习", start_local: "10:31", end_local: "11:30", status: "planned", room_name: "琴房" },
    { id: "c3", title: "午间小憩", start_local: "13:00", end_local: "13:45", status: "planned" },
    { id: "c4", title: "乐谱整理", start_local: "14:30", end_local: "15:30", status: "planned" },
    { id: "c5", title: "傍晚散步", start_local: "17:00", end_local: "17:45", status: "planned" },
    { id: "c6", title: "晚餐", start_local: "19:00", end_local: "19:45", status: "planned" },
    { id: "c7", title: "晚间静读", start_local: "21:30", end_local: "22:30", status: "planned" },
  ];
  const mirror = resolveActiveScheduleBanner(
    {
      scope: "private",
      presence: { state: "staying", transit: null },
      scene_snapshot: {
        timezone: "Europe/Zurich",
        status: "staying",
        place_name: "河畔公寓",
        active_calendar_item: null,
        today_calendar_items: todayCal,
      },
    },
    [{ id: "z1", source: "autonomous_daily", status: "departed", title: "假行程", departure_local: "08:47", dwell_minutes: 45 }]
  );
  assert.ok(mirror);
  assert.equal(mirror.stateLabel, "当前空闲 · 下一项");
  assert.equal(mirror.windowStr, "10:31");
  assert.equal(mirror.title, "晨间指关节活动与肖邦练习");
  assert.equal(mirror.progressLabel, "1/7");
  assert.equal(mirror.isLive, false);

  // 3. Real active commute with matching itinerary_leg_id renders 前往中
  const realCommute = resolveActiveScheduleBanner(
    {
      scope: "private",
      presence: { state: "commuting", transit: { itinerary_leg_id: "leg_live" } },
      scene_snapshot: { timezone: "Europe/Zurich", status: "commuting" },
    },
    [{ id: "leg_live", source: "companion_schedule", status: "departed", title: "前往音乐厅排练", departure_local: "14:00", dwell_minutes: 45 }]
  );
  assert.ok(realCommute);
  assert.equal(realCommute.stateLabel, "前往中");
  assert.equal(realCommute.isLive, true);
});

test("Item #5: Story arc card renders unified card, 2-line non-truncating rows, strips parenthetical suffix & shows night whisper", async () => {
  const { LivingWindowController } = await importJs("living-window-panel.js");
  let capturedHtml = "";
  const fakeStrip = {
    hidden: false,
    dataset: {},
    set innerHTML(v) { capturedHtml = v; },
    get innerHTML() { return capturedHtml; },
    querySelector: () => null,
  };
  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => (id === "sidebar-story-arc-strip" ? fakeStrip : null),
    addEventListener() {},
  };
  try {
    const ctrl = new LivingWindowController({});
    ctrl._arcPopoverOpen = true;
    ctrl._renderStoryArcStrip(
      {
        scope: "private",
        story_arc: {
          active: true,
          arc_id: "arc_demo_1",
          title: "夜曲排练与雨季手记",
          theme_tag: "练琴间隙",
          current_chapter_index: 0,
          chapter_count: 3,
          display_beat: "凌晨雨还没停，谱架铅笔批注留到天亮再顺。",
          is_night_whisper: true,
          current_chapter: {
            day_index: 1,
            title: "琴房雨声与慢板重校",
            beat_summary: "趁阵雨落窗，把夜曲中段拆开慢练两遍。",
            place_name: "老城咖啡屋 (Old Town Cafe)",
          },
          chapters: [
            { day_index: 1, title: "琴房雨声与慢板重校", place_name: "老城咖啡屋 (Old Town Cafe)", completed: false },
            { day_index: 2, title: "旧馆寻谱与热可可", place_name: "河畔公寓", completed: false },
            { day_index: 3, title: "穹顶声场试音彩排", place_name: "国家音乐厅 (Grand Hall)", completed: false },
          ],
        },
      },
      false
    );
    assert.ok(capturedHtml.includes('class="mc-story-arc-card is-open"'), "Must use unified .mc-story-arc-card container");
    assert.ok(capturedHtml.includes("🌙 夜语"), "Night whisper badge must show at late night");
    assert.ok(capturedHtml.includes("凌晨雨还没停"), "Must render display_beat night_whisper");
    assert.ok(capturedHtml.includes("📍 老城咖啡屋</div>"), "Must strip redundant parenthetical suffix in narrow row");
    assert.ok(capturedHtml.includes('title="老城咖啡屋 (Old Town Cafe)"'), "Full place name preserved in tooltip");
    assert.ok(capturedHtml.includes("btn-refresh-story-arc") && capturedHtml.includes("btn-advance-story-arc"));
  } finally {
    globalThis.document = prevDoc;
  }

  // Also verify SSE_EVENT_TYPES subscribes to story_arc_updated for live background LLM arc upgrades
  const { SSE_EVENT_TYPES } = await importJs("sse-sync-client.js");
  assert.ok(SSE_EVENT_TYPES.includes("story_arc_updated"), "SSE_EVENT_TYPES must register story_arc_updated");
});

test("QA polish regressions (#233 & #236): travelAlbum.open wiring, URL ?theme=night persistence across SSE refresh & stale itinerary suppression", async () => {
  // 1. LivingWindowController #btn-open-postcards-wall & .mc-mini-postcard call app.travelAlbum.open()
  const { LivingWindowController } = await importJs("living-window-panel.js");
  let albumOpenedCount = 0;
  const listeners = new Map();
  const makeBtn = (id) => ({
    id,
    addEventListener(ev, fn) {
      if (!listeners.has(id)) listeners.set(id, []);
      listeners.get(id).push(fn);
    },
    click() {
      for (const fn of listeners.get(id) || []) fn({});
    },
  });
  const wallBtn = makeBtn("btn-open-postcards-wall");
  const postcardBtns = [];
  const fakeStrip = {
    hidden: true,
    dataset: {},
    innerHTML: "",
    querySelectorAll: () => postcardBtns,
  };
  const miniCardBtn = {
    _click: null,
    getAttribute: (k) => (k === "data-postcard-idx" ? "0" : null),
    addEventListener(ev, fn) { if (ev === "click") this._click = fn; },
    click() { this._click?.({}); },
  };
  postcardBtns.push(miniCardBtn);

  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => (id === "btn-open-postcards-wall" ? wallBtn : id === "sidebar-postcard-strip" ? fakeStrip : null),
    addEventListener() {},
  };
  try {
    const ctrl = new LivingWindowController({
      travelAlbum: { open: () => { albumOpenedCount += 1; } },
    });
    ctrl.mount();
    wallBtn.click();
    assert.equal(albumOpenedCount, 1, "#btn-open-postcards-wall must open travelAlbum");

    ctrl._paintPostcardMiniStrip(
      fakeStrip,
      [{ postcard_id: "pc_1", place_name: "老城咖啡馆", caption: "雨后拿铁", image_url: "https://example.com/a.jpg" }],
      []
    );
    miniCardBtn.click();
    assert.equal(albumOpenedCount, 2, ".mc-mini-postcard click must open travelAlbum");
  } finally {
    globalThis.document = prevDoc;
  }

  // 2. StateStore retains non-generic URL ?theme=night across subsequent applyBootstrap refreshes until user saves
  const { store } = await importJs("state-store.js");
  const prevWin = globalThis.window;
  const prevDoc2 = globalThis.document;
  const fakeDocEl = { dataset: {} };
  globalThis.window = { location: { search: "?theme=night&radius=round" } };
  globalThis.document = { documentElement: fakeDocEl };
  try {
    const st = new store.constructor();
    st.applyBootstrap({
      world: { world_id: "w1", role_id: "r1", mode: "real", theme_id: "dawn" },
      config: { ui_theme: "dawn", ui_theme_configured: "dawn" },
      places: [],
    });
    assert.equal(st.state.initialTheme, "night");
    assert.equal(st.getTheme(), "night");
    assert.equal(fakeDocEl.dataset.theme, "night");

    // Subsequent SSE refreshState() -> applyBootstrap() must NOT revert to dawn!
    st.applyBootstrap({
      world: { world_id: "w1", role_id: "r1", mode: "real", theme_id: "dawn" },
      config: { ui_theme: "dawn", ui_theme_configured: "dawn" },
      places: [],
    });
    assert.equal(st.state.initialTheme, "night", "URL ?theme=night must survive non-initial applyBootstrap refreshes");
    assert.equal(st.getTheme(), "night");
    assert.equal(fakeDocEl.dataset.theme, "night");

    // Explicit user settings save clears initialTheme
    st.applyLivePatch({ config: { ui_theme: "courtyard", ui_theme_configured: "courtyard" } }, "settings_update");
    assert.equal(st.state.initialTheme, null);
    assert.equal(st.getTheme(), "courtyard");
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc2 === undefined) delete globalThis.document;
    else globalThis.document = prevDoc2;
  }

  // 3. CSS & HTML checks for key #233 & #236 polish items
  const tokensCss = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const livingCss = fs.readFileSync(path.join(STYLES_DIR, "living-revamp.css"), "utf8");
  const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  const sceneCss = fs.readFileSync(path.join(STYLES_DIR, "scene-stage.css"), "utf8");
  const mobileCss = fs.readFileSync(path.join(PAGE_ROOT, "css", "mobile-responsive.css"), "utf8");

  assert.ok(tokensCss.includes("#view-map:has(#map-layer-world.is-dark-basemap)"), "Dark HUD tokens must cover #view-map siblings");
  assert.ok(mapViewsCss.includes("#ge-right-hud:has(.mc-ge-tools-popover:not([hidden]))"), "Tools popover must lift #ge-right-hud z-index");
  assert.match(mapViewsCss, /\.mc-ge-lp-route-btn\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(livingCss, /\.mc-arc-ch\.is-current\s+\.mc-arc-ch-place\s*\{[^}]*color:\s*var\(--mc-text-soft\);/s);
  assert.match(livingCss, /\.mc-arc-drawer\s*\{[^}]*grid-template-rows:\s*0fr;/s);
  assert.match(livingCss, /\.mc-mini-postcard\s*\{[^}]*padding:\s*6px;[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(layoutCss, /\.mc-polaroid-mini\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(layoutCss, /@media\s*\(max-width:\s*1360px\)/);
  assert.match(sceneCss, /#view-scene:has\(#scene-drawer:not\(\.is-collapsed\)\)\s+\.mc-scene-topbar/);
  assert.match(mobileCss, /\.mc-m-rail-group\s*\{[^}]*width:\s*46px;/s);
  assert.match(mobileCss, /#btn-ge-search-help[^}]*border-radius:\s*var\(--mc-r-pill\);/s);
});

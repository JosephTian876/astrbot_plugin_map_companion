/**
 * v9 Map 3D / Postcard / Indoor / Mobile Apple Maps UI Polish Verification Suite
 * Covers P0-1, P0-2, P1-1, P1-2, P1-3, P1-4, P2-1 and all sibling sweeps.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");

const readText = (p) => fs.readFileSync(p, "utf8");
const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

test("v9 P0-1: styleimagemissing handler registers transparent 1x1 fallback and avoids duplicate addImage", async () => {
  const { registerMissingStyleImageHandler } = await importJs("map-cinematic-camera.js");
  const mgrJs = readText(path.join(JS_DIR, "map-engine-manager.js"));
  assert.ok(mgrJs.includes("registerMissingStyleImageHandler(map)"), "map-engine-manager must attach styleimagemissing right after Map instantiation");

  const listeners = new Map();
  const images = new Map();
  const fakeMap = {
    on(evt, fn) { listeners.set(evt, fn); },
    hasImage(id) { return images.has(id); },
    addImage(id, img) { images.set(id, img); },
  };
  registerMissingStyleImageHandler(fakeMap);
  assert.ok(listeners.has("styleimagemissing"));
  const handler = listeners.get("styleimagemissing");
  handler({ id: "wood-pattern" });
  handler({ id: "office" });
  handler({ id: "wood-pattern" });
  handler({ id: "" });
  assert.equal(images.size, 2);
  assert.equal(images.get("wood-pattern").width, 1);
  assert.equal(images.get("wood-pattern").height, 1);
  assert.equal(images.get("wood-pattern").data.length, 4);
});

test("v9 P0-2: pre-seeds performance tuning before style.load, suppresses 3D flash in eco/compat, and updates engine badge honestly", async () => {
  const {
    seedMapEnginePerformanceTuning,
    prepareStyleWithPerfTuning,
    applyMapEnginePerformanceTuning,
  } = await importJs("map-cinematic-camera.js");
  const { MapEngineManager } = await importJs("map-engine-manager.js");

  // 1) Seeding from bootstrapData.performance_tuning.values
  const eng = { renderTier: "full", terrainEnabled: true, satBuildingsEnabled: true, _atmosphereGlEnabled: true };
  seedMapEnginePerformanceTuning(eng, {
    profile: "eco",
    resolved_profile: "eco",
    values: { enable_3d_buildings: false, enable_terrain_3d: false, enable_atmosphere_gl: false },
  });
  assert.equal(eng._perfEnable3dBuildings, false);
  assert.equal(eng.satBuildingsEnabled, false);
  assert.equal(eng.terrainEnabled, false);
  assert.equal(eng._atmosphereGlEnabled, false);

  // 2) Pre-style preparation hides building-3d BEFORE first paint
  const rawStyle = {
    version: 8,
    layers: [
      { id: "background", type: "background" },
      { id: "building-3d", type: "fill-extrusion", layout: { visibility: "visible" } },
      { id: "mc-sat-ofm-3d-buildings", type: "fill-extrusion" },
    ],
  };
  const prepped = prepareStyleWithPerfTuning(rawStyle, eng, (s) => s);
  assert.equal(prepped.layers[1].layout.visibility, "none");
  assert.equal(prepped.layers[2].layout.visibility, "none");
  assert.equal(rawStyle.layers[1].layout.visibility, "visible", "Must not mutate original style object");

  // 3) Software GPU capability pre-seed when bootstrapData lacks performance_tuning
  const swEng = { renderTier: "full", terrainEnabled: true, satBuildingsEnabled: true };
  seedMapEnginePerformanceTuning(swEng, null, { capabilities: { webgl2: true, gpuTier: "software" } });
  assert.equal(swEng._perfEnable3dBuildings, false);
  assert.equal(swEng._perfTuningSnapshot.resolved_profile, "eco");

  // 4) Hardware GPU capability does NOT suppress 3D buildings
  const hwEng = { renderTier: "full", terrainEnabled: true, satBuildingsEnabled: true };
  seedMapEnginePerformanceTuning(hwEng, null, { capabilities: { webgl2: true, gpuTier: "integrated" } });
  assert.equal(hwEng._perfEnable3dBuildings, undefined);

  // 5) Honest engine badge when 3D buildings disabled vs enabled
  const mgr = new MapEngineManager({}, {});
  mgr.terrainEnabled = false;
  mgr.activeTier = "tier1_maplibre";
  mgr.resolvedStyleMode = "vector3d";
  assert.equal(mgr._badgeForStyleMode("vector3d"), "3D 矢量建筑");
  applyMapEnginePerformanceTuning(mgr, { enable_3d_buildings: false }, { resolved_profile: "eco" });
  assert.equal(mgr._badgeForStyleMode("vector3d"), "2D 矢量街区（省电模式）");
  assert.equal(mgr.activeLabel, "2D 矢量街区（省电模式）");
  applyMapEnginePerformanceTuning(mgr, { enable_3d_buildings: true }, { resolved_profile: "balanced" });
  assert.equal(mgr._badgeForStyleMode("vector3d"), "3D 矢量建筑");
  assert.equal(mgr.activeLabel, "3D 矢量建筑");
  mgr.destroy();
});

test("v9 P1-1: Mobile & Android toast offsets clear #mc-m-mode-bar; Desktop suppresses orbit hint on ETA/toast", () => {
  const mobileCss = readText(path.join(CSS_DIR, "mobile-responsive.css"));
  const mapViewsCss = readText(path.join(STYLES_DIR, "map-views.css"));

  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-toast-stack[^}]*top:\s*calc\(var\(--mc-m-topbar-h,\s*52px\)\s*\+\s*66px/s);
  assert.match(mobileCss, /:root\[data-embed="android"\]\s+\.mc-toast-stack\s*\{\s*top:\s*calc\(66px\s*\+\s*env\(safe-area-inset-top,\s*0px\)\);/s);
  assert.match(mapViewsCss, /#map-layer-world:has\(\.mc-nav-eta-pill:not\(\[hidden\]\)\)\s+\.mc-ge-orbit-toast/);
  assert.match(mapViewsCss, /body:has\(#toast-stack:not\(:empty\)\)\s+\.mc-ge-orbit-toast/);
  assert.match(mapViewsCss, /body:has\(#toast-stack:not\(:empty\)\)\s+\.mc-nav-eta-pill\s*\{\s*bottom:\s*152px;/s);
});

test("v9 P1-2: 3D Postcard layering prevents flip overlap + animated .is-closing exit on postcard & streetview modals", () => {
  const v24Css = readText(path.join(STYLES_DIR, "v24-living.css"));
  const mapViewsCss = readText(path.join(STYLES_DIR, "map-views.css"));
  const jpJs = readText(path.join(JS_DIR, "journey-postcard.js"));
  const svJs = readText(path.join(JS_DIR, "map-streetview-modal.js"));

  assert.match(v24Css, /\.mc-jp-topbar\s*\{[^}]*position:\s*relative;[^}]*z-index:\s*2;/s);
  assert.match(v24Css, /\.mc-jp-actions\s*\{[^}]*position:\s*relative;[^}]*z-index:\s*2;/s);
  assert.match(v24Css, /\.mc-jp-stage\s*\{[^}]*z-index:\s*1;[^}]*perspective:\s*1600px;[^}]*margin-block:\s*(6|8)px;/s);
  assert.match(v24Css, /\.mc-jp-card\.is-flipping\s*\{[^}]*scale\(0\.9[05]?\)/s);
  assert.match(v24Css, /\.mc-jp-backdrop\.is-closing\s*\{[^}]*opacity:\s*0;/s);
  assert.ok(jpJs.includes('classList?.add?.("is-closing")'));
  assert.match(mapViewsCss, /\.mc-ge-modal-backdrop\.is-closing\s*\{[^}]*opacity:\s*0;/s);
  assert.ok(svJs.includes('classList?.add?.("is-closing")'));
});

test("v9 P1-3: Indoor room ribbon avoids windows/bar, popover reserves top banner, Dawn Light stays bright, select themed", async () => {
  const { computeSmartRoomLabelPosition, getWindowObstacleRects, getFurnitureObstacleRects, rectsOverlap } =
    await importJs("indoor-studio-editor.js");
  const { computeFurniturePopoverPixelRect, getSolarLightingProfile } =
    await importJs("indoor-living-effects.js");

  // 1) Room ribbon avoids top window & top-left bar counter
  const cafeRoom = {
    room_id: "cafe_window",
    name: "临窗卡座区",
    x: 40,
    y: 40,
    w: 260,
    h: 170,
    windows: [{ x: 48, y: 40, w: 120, side: "top" }],
    furniture: [
      { type: "rug", x: 60, y: 80, w: 140, h: 90 },
      { type: "bar_counter", x: 46, y: 66, w: 110, h: 34 },
      { type: "cafe_table", x: 185, y: 48, w: 48, h: 36 },
    ],
  };
  const lbl = computeSmartRoomLabelPosition(cafeRoom);
  const lblBox = { x: lbl.x, y: lbl.y, w: lbl.w, h: lbl.h };
  for (const wRect of getWindowObstacleRects(cafeRoom, 4)) {
    assert.equal(rectsOverlap(lblBox, wRect), false, `Ribbon ${JSON.stringify(lblBox)} must not overlap window ${JSON.stringify(wRect)}`);
  }
  for (const fRect of getFurnitureObstacleRects(cafeRoom, 3)) {
    assert.equal(rectsOverlap(lblBox, fRect), false, `Ribbon ${JSON.stringify(lblBox)} must not overlap furniture ${JSON.stringify(fRect)}`);
  }

  // 2) Furniture popover reserves SVG top exterior banner (~34 * scale)
  const svgRect = { left: 10, top: 10, width: 800, height: 550 };
  const boxRect = { left: 0, top: 0, width: 820, height: 570 };
  const scale = Math.min(800 / 640, 550 / 440); // 1.25
  const expectedSafeTop = Math.round(10 + 34 * scale); // 53
  const nearTopPop = computeFurniturePopoverPixelRect({
    item: { x: 160, y: 44, w: 84, h: 16 },
    vb: { w: 640, h: 440 },
    svgRect,
    boxRect,
    cardWidth: 260,
    cardHeight: 150,
  });
  assert.ok(nearTopPop.top >= expectedSafeTop, `Popover top ${nearTopPop.top} must stay below exterior banner >= ${expectedSafeTop}`);
  assert.equal(nearTopPop.placement, "below");

  // 3) Dawn Light sunny floorplan is NOT dimmed by night vignette even with 03:32 CST follow_user clock
  const dawnLightProf = getSolarLightingProfile({
    hour: 3.5,
    solarPhase: "night",
    weatherSolarPhase: "afternoon",
    weatherCode: "clear",
    lightTheme: true,
    isSleeping: false,
  });
  assert.equal(dawnLightProf.phase, "afternoon");
  assert.ok(dawnLightProf.vignetteOpacity <= 0.05);

  const dawnNightFallbackProf = getSolarLightingProfile({
    hour: 3.5,
    solarPhase: "night",
    weatherCode: "clear",
    lightTheme: true,
    isSleeping: false,
    lighting: { brightness: 0.45, lamps_on: true },
  });
  assert.ok(dawnNightFallbackProf.vignetteOpacity <= 0.06, "Dawn light theme must cap night vignette");
  assert.ok(dawnNightFallbackProf.brightness >= 0.94, "Dawn light theme must preserve bright paper floor");
  // Re-passing lightingProf into getSolarLightingProfile (as renderLivingLightingOverlay does) MUST preserve lightTheme!
  const reEvaluatedDawn = getSolarLightingProfile(dawnNightFallbackProf, { weatherCode: "clear" });
  assert.ok(reEvaluatedDawn.vignetteOpacity <= 0.06, "Re-evaluated Dawn light profile must retain low vignette");
  assert.ok(reEvaluatedDawn.brightness >= 0.94, "Re-evaluated Dawn light profile must retain bright floor");

  // Night Dark theme still retains cozy night vignette
  const darkNightProf = getSolarLightingProfile({
    hour: 22.0,
    solarPhase: "night",
    weatherCode: "clear",
    lightTheme: false,
    isSleeping: false,
  });
  assert.ok(darkNightProf.vignetteOpacity > 0.25, "Dark theme must retain cozy night vignette");

  // 4) Select warm-paper styling & mobile anti-zoom rule
  const layoutCss = readText(path.join(STYLES_DIR, "layout.css"));
  const wsCss = readText(path.join(STYLES_DIR, "world-studio.css"));
  const mobileCss = readText(path.join(CSS_DIR, "mobile-responsive.css"));
  assert.match(layoutCss, /\.mc-select\s*\{[^}]*appearance:\s*none;/s);
  assert.match(wsCss, /\.mc-indoor-space-select\s*\{[^}]*appearance:\s*none;/s);
  assert.match(mobileCss, /\.mc-indoor-space-select\s*\{[^}]*font-size:\s*max\(16px,\s*1em\);/s);
});

test("v9 P1-4: Mobile sheet wraps chips, dismisses popovers on expand, deduplicates weather detail, preserves Android safe-area", () => {
  const mobileCss = readText(path.join(CSS_DIR, "mobile-responsive.css"));
  const layoutCss = readText(path.join(STYLES_DIR, "layout.css"));
  const mobileUxJs = readText(path.join(JS_DIR, "mobile-ux-controller.js"));
  const uiPanelsJs = readText(path.join(JS_DIR, "ui-panels.js"));
  const sheetJs = readText(path.join(JS_DIR, "ui-mobile-sheet.js"));

  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-sheet-chips[^}]*flex-wrap:\s*wrap;/s);
  assert.match(layoutCss, /\.mc-sheet-chips\s*\{[^}]*flex-wrap:\s*wrap;/s);
  assert.match(mobileCss, /:root\[data-embed="android"\]\s+\.mc-sheet-scroll\s*\{[^}]*env\(safe-area-inset-bottom,\s*0px\)/s);
  assert.match(mobileCss, /#mobile-sheet:not\(\.is-large-type\)\s+#sheet-weather-detail/);
  assert.ok(mobileUxJs.includes("this.app?.ui?.closePlacePopover?.()"));
  assert.ok(mobileUxJs.includes("this.mapHud?.closeLayers?.()"));
  assert.ok(uiPanelsJs.includes("closePlacePopover()"));
  assert.ok(sheetJs.includes("weatherDetailEl.hidden"));
});

test("v9 P2-1: Stylized SVG fallback for imageless postcards/album, illustrated-first strip sort, GPU hints on drawers", () => {
  const livingJs = readText(path.join(JS_DIR, "living-window-panel.js"));
  const albumJs = readText(path.join(JS_DIR, "travel-album.js"));
  const livingCss = readText(path.join(STYLES_DIR, "living-revamp.css"));
  const layoutCss = readText(path.join(STYLES_DIR, "layout.css"));

  assert.ok(livingJs.includes("mc-mini-postcard-stamp-svg"), "Postcard mini strip must render stylized SVG fallback");
  assert.ok(livingJs.includes("sortedItems"), "Postcard mini strip must sort illustrated cards first");
  assert.ok(!livingJs.includes("mc-mini-postcard-empty"), "Bare 📮 placeholder must be replaced by stylized SVG");
  assert.ok(albumJs.includes("mc-album-thumb-fallback-svg"), "Travel album must render stylized SVG fallback");
  assert.match(livingCss, /\.mc-tools-drawer\s*\{[^}]*will-change:\s*transform;[^}]*contain:\s*layout paint;/s);
  assert.match(layoutCss, /\.mc-workshop-drawer\s*\{[^}]*will-change:\s*transform;[^}]*contain:\s*layout paint;/s);
});

test("v9 #648: Unified Concentric Squircle HUD (16px/12px Mobile+Desktop), distinct Android menu icon & Live Location Sync pill", async () => {
  const mobileCss = readText(path.join(CSS_DIR, "mobile-responsive.css"));
  const mapViewsCss = readText(path.join(STYLES_DIR, "map-views.css"));
  const mobileHudJs = readText(path.join(JS_DIR, "mobile-map-hud.js"));
  const { buildDualCityResonanceModel } = await importJs("map-synergy-hud.js");

  // 1) Item 4 — Mobile Unified Concentric Squircle HUD (16px outer / 12px inner; compass dial keeps 50%)
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-mode-pills[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-mode-pill[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-mode-ico-btn[^}]*width:\s*46px;[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-rail-group[^}]*width:\s*46px;[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-rail-btn[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-rail-btn\s*\+\s*\.mc-m-rail-btn:not\(\[hidden\]\)::before[^}]*left:\s*8px;[^}]*right:\s*8px;/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-layers-popover[^}]*padding:\s*4px;[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-layer-pop-btn[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-scale-pill[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+#sheet-mood-badge[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+#view-map\s+\.mc-ge-search-bar[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-search-close[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-m-compass-btn[^}]*border-radius:\s*50%;/s);

  // Desktop concentric alignment
  assert.match(mapViewsCss, /\.mc-fab-btn\s*\{[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);
  assert.match(mapViewsCss, /\.mc-fab-layers-popover\s*\{[^}]*padding:\s*4px;[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mapViewsCss, /\.mc-fab-layers-popover\s+\.mc-fab-btn\s*\{[^}]*border-radius:\s*var\(--mc-r-subcard\);/s);

  // 2) Bonus #1 — Android embed menu icon differentiated from native "..."
  assert.ok(mobileHudJs.includes('id="btn-embed-search-menu"') && mobileHudJs.includes('${mcIcon("menu")}'));
  assert.equal(mobileHudJs.includes('id="btn-embed-search-menu"') && mobileHudJs.includes('${mcIcon("ellipsis")}'), false);

  // 3) Bonus #4 — Subtle Live Location Sync Indicator (both "fresh" real backend schema and "live")
  const liveModel = buildDualCityResonanceModel({
    scope: "private",
    scene_snapshot: { city: "苏黎世", role_name: "林澄", weather: { condition: "晴朗", temperature_c: 16 } },
    user_live_context: {
      available: true,
      location: { available: true, city: "北京", freshness: "fresh", stale: false, age_minutes: 0 },
    },
  });
  assert.equal(liveModel.liveLocationSyncLabel, "实时定位 · 刚刚同步");
  const staleModel = buildDualCityResonanceModel({
    scope: "private",
    scene_snapshot: { city: "苏黎世", role_name: "林澄", weather: { condition: "晴朗", temperature_c: 16 } },
    user_live_context: {
      available: true,
      location: { available: true, city: "北京", freshness: "stale", stale: true, age_minutes: 15 },
    },
  });
  assert.equal(staleModel.liveLocationSyncLabel, "");
  assert.match(mobileCss, /:root\[data-embed="android"\]:has\(#view-map\.is-travel-eta-visible\)\s+\.mc-toast-stack/);
});

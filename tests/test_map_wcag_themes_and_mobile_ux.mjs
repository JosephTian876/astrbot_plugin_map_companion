/**
 * Frontend WCAG Contrast, Embedded Theme & Responsive UX Regression Suite
 * Covers 6-theme WCAG AA contrast, Android 9-token sync, view-leave pause, embedded theme parity, tablet/mobile touch targets & 16px inputs.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

import { readAllPageMarkupSync } from "./_markup_helper.mjs";
const ROOT = path.resolve(import.meta.dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");

const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

// ---- Helper: parse hex / rgba and compute WCAG 2.1 contrast ratio ----
function parseColor(str) {
  const s = String(str || "").trim();
  if (s.startsWith("#")) {
    const h = s.slice(1);
    const full = h.length === 3 ? h.split("").map((c) => c + c).join("") : h;
    return [
      parseInt(full.slice(0, 2), 16),
      parseInt(full.slice(2, 4), 16),
      parseInt(full.slice(4, 6), 16),
      full.length === 8 ? parseInt(full.slice(6, 8), 16) / 255 : 1,
    ];
  }
  const m = s.match(/rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)/);
  if (!m) return null;
  return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
}

function compositeOver(fg, bg) {
  const a = fg[3];
  return [
    fg[0] * a + bg[0] * (1 - a),
    fg[1] * a + bg[1] * (1 - a),
    fg[2] * a + bg[2] * (1 - a),
    1,
  ];
}

function relLum([r, g, b]) {
  const ch = [r, g, b].map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
}

function contrastRatio(fg, bg) {
  const l1 = relLum(fg);
  const l2 = relLum(bg);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

function extractThemeBlock(css, themeName) {
  const re = new RegExp(`\\[data-theme="${themeName}"\\][^{]*\\{([\\s\\S]*?)\\n\\}`, "m");
  const m = css.match(re);
  assert.ok(m, `Missing [data-theme="${themeName}"] block in tokens.css`);
  const vars = {};
  for (const [, k, v] of m[1].matchAll(/(--mc-[a-z0-9-]+)\s*:\s*([^;]+);/g)) {
    vars[k] = v.trim();
  }
  return vars;
}

// 1. Contrast & light themes: High-contrast theme HUD tokens achieve WCAG AA+ (>= 7:1) & zero invisible text
test("Themes WCAG AA: contrast theme HUD tokens and overlay surfaces pass WCAG AA contrast", () => {
  const tokensCss = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  const contrastVars = extractThemeBlock(tokensCss, "contrast");

  const bg = parseColor(contrastVars["--mc-hud-glass-bg"]);
  const textStrong = parseColor(contrastVars["--mc-hud-text-strong"]);
  const text = parseColor(contrastVars["--mc-hud-text"]);
  const textSoft = parseColor(contrastVars["--mc-hud-text-soft"]);
  const textMuted = parseColor(contrastVars["--mc-hud-text-muted"]);
  assert.ok(bg && textStrong && text && textSoft && textMuted, "contrast theme must define full HUD surface and text tokens");

  const white = [255, 255, 255, 1];
  const resolvedBg = compositeOver(bg, white);
  assert.ok(contrastRatio(textStrong, resolvedBg) >= 12.0, "contrast --mc-hud-text-strong must be >= 12:1");
  assert.ok(contrastRatio(text, resolvedBg) >= 10.0, "contrast --mc-hud-text must be >= 10:1");
  assert.ok(contrastRatio(textSoft, resolvedBg) >= 7.0, "contrast --mc-hud-text-soft must be >= 7:1");
  assert.ok(contrastRatio(textMuted, resolvedBg) >= 4.5, "contrast --mc-hud-text-muted must be >= 4.5:1");
  assert.ok(tokensCss.includes("--mc-on-scrim:"), "tokens.css must define --mc-on-scrim for dark scrim overlays");

  const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  assert.equal(mapViewsCss.includes("var(--mc-bg)"), false, "Undefined var(--mc-bg) must be replaced");
  const v24Css = fs.readFileSync(path.join(STYLES_DIR, "v24-living.css"), "utf8");
  assert.equal(v24Css.includes("var(--mc-line-soft)"), false, "Undefined var(--mc-line-soft) must be replaced");
  assert.ok(tokensCss.includes('botanical_dark') && tokensCss.includes('data-embed="android"'), "prefers-reduced-transparency must cover botanical_dark and android dark");
});

// 2. Android bridge theme sync: 9 inline CSS tokens cleared + 6 canonical theme query params recognized
test("Android bridge theme sync: clears all 9 inline tokens and parses all 6 canonical themes", async () => {
  const abh = await importJs("android-bridge-helpers.js");
  const expected9 = [
    "--mc-accent", "--mc-accent-solid", "--mc-accent-soft", "--mc-accent-quiet", "--mc-surface",
    "--mc-canvas", "--mc-text", "--mc-text-soft", "--mc-text-faint",
  ];
  assert.deepEqual([...abh.NATIVE_INLINE_THEME_TOKENS], expected9);

  const removed = [];
  abh.clearNativeInlineThemeTokens({ style: { removeProperty: (k) => removed.push(k) } });
  assert.deepEqual(removed, expected9);

  const ecoSrc = fs.readFileSync(path.join(JS_DIR, "ecosystem-bridge.js"), "utf8");
  for (const tok of expected9) {
    assert.ok(ecoSrc.includes(`"${tok}"`), `ecosystem-bridge.js must clear ${tok}`);
  }

  const mob = await importJs("mobile-ux-controller.js");
  assert.equal(mob.parseEmbedParams("?embed=android&theme=dark").themeParam, "dark");
  assert.equal(mob.parseEmbedParams("?embed=android&theme=light").themeParam, "light");
  for (const id of ["dawn", "courtyard", "dusk", "night", "walnut", "contrast"]) {
    assert.equal(mob.parseEmbedParams(`?embed=android&theme=${id}`).themeParam, id);
  }
  assert.equal(mob.parseEmbedParams("?embed=android&theme=high_contrast").themeParam, "contrast");
  assert.equal(mob.parseEmbedParams("?embed=android&theme=bogus").themeParam, "");
});

// 3. Lifecycle pause: Background 60fps rAF & hidden 3D map GL loops stop when leaving views
test("View-leave pause: MapEngineManager.setMapVisible pauses GL layers/timers and app.js stops vnStage loop", async () => {
  const { MapEngineManager } = await importJs("map-engine-manager.js");
  const eng = new MapEngineManager({}, {});
  let paused = { arcs: 0, vehicles: 0, fog: 0, tier0: 0 };
  let resumed = { arcs: 0, vehicles: 0, fog: 0 };
  eng.arcs3dLayer = { pause: () => paused.arcs++, resume: () => resumed.arcs++ };
  eng.transitVehiclesLayer = { pause: () => paused.vehicles++, resume: () => resumed.vehicles++ };
  eng.fogGlLayer = { pause: () => paused.fog++, resume: () => resumed.fog++ };
  eng.tier0 = { stop: () => paused.tier0++, start: () => {} };
  eng.mlMap = { resize: () => {}, triggerRepaint: () => {}, isStyleLoaded: () => true, getStyle: () => ({ layers: [] }) };
  eng.mlReady = true;
  eng.activeTier = "tier1_maplibre";
  eng._startSolarRefreshTimer();
  assert.ok(eng._solarTimer !== null);

  eng.setMapVisible(false);
  assert.equal(eng._viewHidden, true);
  assert.equal(eng._solarTimer, null);
  assert.deepEqual(paused, { arcs: 1, vehicles: 1, fog: 1, tier0: 1 });

  eng.setMapVisible(true);
  assert.equal(eng._viewHidden, false);
  assert.deepEqual(resumed, { arcs: 1, vehicles: 1, fog: 1 });
  eng.destroy();

  const appSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  assert.ok(appSrc.includes("this.vnStage?.stopWeatherLoop?.()"), "app.js must stop vnStage weather loop when leaving scene");
});

// 4. Fast offline threshold, nav_on_demand & polling jitter
test("Resilience: fast offline threshold, nav_on_demand parity & backoff jitter", async () => {
  const { beginBasemap, recordBasemapFailure } = await importJs("map-basemap-events.js");
  const eng = { _offlineGlobeActive: false, activeTier: "tier1_maplibre", mlMap: {} };
  beginBasemap(eng, {
    metadata: { mc_fast_offline_recommended: true },
    sources: { base: { type: "raster" } },
    layers: [{ id: "b", type: "raster", source: "base" }],
  });
  const ev = { sourceId: "base", tile: {}, error: { status: 503 } };
  assert.equal(recordBasemapFailure(eng, ev, 1000), false);
  assert.equal(recordBasemapFailure(eng, ev, 2000), false);
  assert.equal(recordBasemapFailure(eng, ev, 3000), false);
  assert.equal(recordBasemapFailure(eng, ev, 4000), true, "fastOffline basemap must trigger fallback on 4th failure");

  const { mergeUiPrefs } = await importJs("state-store.js");
  assert.equal(mergeUiPrefs({}, { route_line_mode: "nav_on_demand" }).route_line_mode, "nav_on_demand");
  const { ROUTE_LINE_MODES, normalizeRouteLineMode } = await importJs("map-3d-arcs-layer.js");
  assert.ok(ROUTE_LINE_MODES.includes("nav_on_demand"));
  assert.equal(normalizeRouteLineMode("nav_on_demand"), "nav_on_demand");
  const html = readAllPageMarkupSync(PAGE_DIR);
  assert.ok(html.includes('value="nav_on_demand"'), "Settings markup must expose nav_on_demand option");
  assert.ok(html.includes('placeholder="36.067"') && html.includes('placeholder="120.383"'), "Neutral preset coord placeholders");

  const { DashboardEventPoller } = await importJs("sse-sync-client.js");
  const poller = new DashboardEventPoller({ pollFn: async () => ({ events: [] }) });
  poller._failCount = 2;
  const samples = new Set();
  for (let i = 0; i < 12; i++) samples.add(poller._computeNextDelay());
  assert.ok(samples.size > 1, "DashboardEventPoller failure backoff must apply random jitter");
});

// 5. Responsive UX, breakpoints, diagnostics & reduced-motion: Mobile linkage, 16px search, 768px breakpoints, diagnostics & reduced-motion
test("Responsive UX & diagnostics: UX, responsive breakpoints, diagnostics & motion guards", async () => {
  const mobCss = fs.readFileSync(path.join(CSS_DIR, "mobile-responsive.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  const sceneCss = fs.readFileSync(path.join(STYLES_DIR, "scene-stage.css"), "utf8");
  const v24Css = fs.readFileSync(path.join(STYLES_DIR, "v24-living.css"), "utf8");

  // Mobile overflow linkage card: Mobile overflow linkage card + brand dot
  const sheetsSrc = fs.readFileSync(path.join(JS_DIR, "mobile-sheets-renderer.js"), "utf8");
  assert.ok(sheetsSrc.includes("mc-m-linkage-card") && sheetsSrc.includes("linkage-diag"));
  assert.ok(mobCss.includes(".mc-m-linkage-card"));

  // Mobile search 16px font: Search input 16px (no iOS zoom) & no 14px override
  assert.equal(/\.mc-ge-search-input[\s\S]{0,120}font-size:\s*14px/.test(mobCss), false);
  assert.ok(/\.mc-ge-search-input[\s\S]{0,120}font-size:\s*16px/.test(mobCss));

  // Breakpoints aligned to 768px: Breakpoints aligned to 767.98px / 768px (zero 820px/821px split)
  assert.equal(layoutCss.includes("max-width: 820px"), false);
  assert.equal(mapViewsCss.includes("max-width: 820px"), false);
  assert.equal(mapViewsCss.includes("min-width: 821px"), false);
  assert.equal(sceneCss.includes("max-width: 820px"), false);

  // Auto-fit dual sidebar tabs: Auto-fit dual sidebar tabs
  assert.ok(layoutCss.includes("repeat(auto-fit, minmax(0, 1fr))"));

  // Cottage path & pinned theme summary: Correct Cottage path & consistent full summary when theme pinned
  const diagSrc = fs.readFileSync(path.join(JS_DIR, "linkage-diagnostics.js"), "utf8");
  assert.equal(diagSrc.includes("管理 → 外部同频授权"), false);
  assert.ok(diagSrc.includes("行动 → 外部插件授权"));
  const { resolveLinkageDiagnostics } = await importJs("linkage-diagnostics.js");
  const pinnedFull = resolveLinkageDiagnostics({
    companion_connected: true,
    linkage_status: "full",
    config: { ui_theme_configured: "dusk" },
    scene_snapshot: { weather: { condition: "晴", temperature_c: 20, source: "host_snapshot" } },
  });
  assert.ok(pinnedFull.summary.includes("手动选择固定"), `Expected manual-theme summary, got: ${pinnedFull.summary}`);

  // Empty card hiding & reduced-motion: Empty card hiding, static reduced-motion highlight & data-motion="off"
  assert.ok(layoutCss.includes("#ws-apply-impact-summary:empty"));
  assert.ok(v24Css.includes(':root[data-motion="off"] .mc-setting-pulse'));
  const navHelpers = await importJs("ecosystem-nav-helpers.js");
  assert.equal(
    navHelpers.playThemeCrossfadeVeil("dawn", "night", {
      doc: { body: {}, documentElement: { dataset: { motion: "off" } } },
    }),
    false
  );

  // Itinerary scroll cap: Itinerary list max-height scroll cap
  assert.ok(/\.mc-itin-list\s*\{[\s\S]*?max-height:\s*360px/.test(v24Css));
});

// 6. Embedded generic theme polarity: Embedded Dashboard ?theme=light / generic postMessage NEVER clobbers auto_follow_cottage concrete theme
test("Embedded theme polarity: generic ?theme=light and postMessage polarity preserve auto_follow_cottage courtyard theme", async () => {
  const eco = await importJs("ecosystem-bridge.js");
  const { store } = await importJs("state-store.js");

  // Pure URL resolution matrix
  assert.equal(
    eco.resolveBootstrapUrlTheme("?theme=light", { ui_theme_configured: "auto_follow_cottage" }, "courtyard"),
    null,
    "?theme=light must yield null when auto_follow_cottage has cottage_ui_theme=courtyard"
  );
  assert.equal(
    eco.resolveBootstrapUrlTheme("?theme=light", { ui_theme_configured: "auto_follow_cottage" }, "walnut"),
    null,
    "?theme=light must yield null when auto_follow_cottage has cottage_ui_theme=walnut"
  );
  assert.equal(
    eco.resolveBootstrapUrlTheme("?theme=light", { ui_theme_configured: "auto_follow_cottage" }, ""),
    "dawn",
    "?theme=light falls back to dawn only when no concrete cottage theme is present"
  );
  assert.equal(
    eco.resolveBootstrapUrlTheme("?theme=dark", { ui_theme_configured: "auto_follow_cottage" }, "walnut"),
    null,
    "?theme=dark preserves concrete dark cottage theme walnut"
  );
  assert.equal(
    eco.resolveBootstrapUrlTheme("?theme=dark", { ui_theme_configured: "auto_follow_cottage" }, "courtyard"),
    "night",
    "?theme=dark gracefully adapts light cottage theme when host switches to dark polarity"
  );
  assert.equal(
    eco.resolveBootstrapUrlTheme("?theme=contrast", { ui_theme_configured: "auto_follow_cottage" }, "courtyard"),
    "contrast",
    "Explicit 6-theme query ?theme=contrast must always override"
  );

  // End-to-end bootstrap + EcosystemBridgeController under ?theme=light
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  try {
    const listeners = new Map();
    const fakeDocEl = { dataset: { theme: "dawn" }, style: { removeProperty: () => {} } };
    const fakeWin = {
      location: { search: "?theme=light", hash: "", origin: "http://127.0.0.1:6185" },
      addEventListener: (ev, fn) => {
        if (!listeners.has(ev)) listeners.set(ev, []);
        listeners.get(ev).push(fn);
      },
      removeEventListener: () => {},
    };
    const fakeDoc = {
      documentElement: fakeDocEl,
      getElementById: () => null,
      querySelector: () => null,
    };
    globalThis.window = fakeWin;
    globalThis.document = fakeDoc;

    // Reset loading flag to simulate fresh initial bootstrap
    store._state = { ...store._defaults, isLoading: true };
    const bridge = new eco.EcosystemBridgeController({}, { store, apiClient: {}, win: fakeWin });
    bridge.mount();
    assert.equal(bridge._urlThemeLocked, false, "Generic ?theme=light must NOT lock out bootstrap sync");

    store.applyBootstrap({
      world: { world_id: "w_r2", role_id: "r_r2", name: "海滨港城", mode: "real", theme_id: "auto_follow_cottage" },
      places: [{ place_id: "p1", name: "公寓", lat: 36.0671, lng: 120.3826 }],
      edges: [],
      indoor_spaces: [],
      presence: { current_place_id: "p1", status: "idle" },
      scene_snapshot: { place_id: "p1", place_name: "公寓", city: "海滨港城", ui_theme: "courtyard" },
      config: { ui_theme: "courtyard", ui_theme_configured: "auto_follow_cottage", cottage_ui_theme: "courtyard" },
    });
    assert.equal(store.state.config.ui_theme, "courtyard");
    assert.equal(store.state.initialTheme, null);
    assert.equal(store.getTheme(), "courtyard");

    bridge.syncState(store.state);
    assert.equal(fakeDocEl.dataset.theme, "courtyard", "Embedded ?theme=light must render courtyard after bootstrap");

    // Generic postMessage { theme: "light" } must NOT clobber courtyard back to dawn
    for (const fn of listeners.get("message") || []) {
      fn({ origin: "http://127.0.0.1:6185", data: { type: "companion:theme-changed", theme: "light" } });
    }
    bridge.syncState(store.state);
    assert.equal(fakeDocEl.dataset.theme, "courtyard", "Generic postMessage light must keep courtyard");

    // Explicit 6-theme postMessage { theme: "dusk" } MUST apply immediately
    for (const fn of listeners.get("message") || []) {
      fn({ origin: "http://127.0.0.1:6185", data: { type: "companion:theme-changed", theme: "dusk" } });
    }
    bridge.syncState(store.state);
    assert.equal(fakeDocEl.dataset.theme, "dusk", "Explicit postMessage dusk must update theme");
    bridge.unmount();
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

// 7. Tablet linkage, touch targets, 16px inputs & text clarity: Tablet linkage visibility, >=44px touch targets / 16px inputs, and zero over-ellipsis
test("Tablet & mobile UX: tablet linkage access, >=44px touch targets, 16px inputs & tablet text space", () => {
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const mobCss = fs.readFileSync(path.join(CSS_DIR, "mobile-responsive.css"), "utf8");
  const topbarSrc = fs.readFileSync(path.join(JS_DIR, "topbar-controller.js"), "utf8");

  // Tablet linkage visibility: Tablet 820px keeps #topbar-world-sub visible (not display:none at <=1160px) + overflow menu linkage item
  const mq1160 = layoutCss.match(/@media\s*\(max-width:\s*1160px\)\s*\{[\s\S]*?\n\}/);
  assert.ok(mq1160, "layout.css must contain @media (max-width: 1160px)");
  assert.equal(/\.mc-brand-sub\s*\{[^}]*display:\s*none/.test(mq1160[0]), false, "Tablet <=1160px must NOT hide .mc-brand-sub");
  assert.ok(html.includes('id="btn-overflow-linkage-diag"'), "Overflow menu must expose linkage diagnostics entry");
  assert.ok(topbarSrc.includes("btn-overflow-linkage-diag"), "TopbarController must bind #btn-overflow-linkage-diag");

  // Touch targets >=44px & 16px inputs: All inputs >=16px on mobile/tablet & visible mobile touch targets >=44px
  assert.ok(
    /@media\s*\(max-width:\s*900px\),\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\.mc-gs-input[\s\S]*?\.mc-ge-search-input[\s\S]*?font-size:\s*16px/.test(layoutCss),
    "layout.css must set 16px font-size on all inputs including .mc-gs-input & .mc-ge-search-input for tablet/touch"
  );
  assert.ok(/\.mc-m-rail-btn\s*\{[\s\S]*?width:\s*44px;[\s\S]*?height:\s*44px;/.test(mobCss), ".mc-m-rail-btn must be 44x44px");
  assert.ok(/\.mc-m-compass-btn\s*\{[\s\S]*?width:\s*44px;[\s\S]*?height:\s*44px;/.test(mobCss), ".mc-m-compass-btn must be 44x44px");
  assert.ok(/\.mc-m-pill-btn\s*\{[\s\S]*?min-height:\s*44px;/.test(mobCss), ".mc-m-pill-btn must be >=44px tall");
  assert.ok(/#btn-sheet-peek-cta\s*\{[\s\S]*?min-height:\s*44px;/.test(mobCss), "#btn-sheet-peek-cta must be >=44px tall");
  assert.ok(/#btn-return-cottage[\s\S]*?#btn-open-global-search[\s\S]*?#btn-mobile-overflow[\s\S]*?width:\s*44px;[\s\S]*?height:\s*44px;/.test(mobCss), "Mobile topbar right buttons must be 44x44px");

  // Hygiene re-verification on mobile-responsive.css (0 #hex, 0 raw px border-radius)
  const cleanMob = mobCss.replace(/\/\*[\s\S]*?\*\//g, "");
  assert.deepEqual(cleanMob.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "mobile-responsive.css must have 0 #hex");
  assert.deepEqual(cleanMob.match(/border-radius\s*:\s*\d+(?:\.\d+)?px\b/gi) || [], [], "mobile-responsive.css must have 0 raw px border-radius");

  // Tablet topbar & sidebar text clarity: Tablet topbar city min-width + compact triad & sidebar tab icon hiding for zero over-ellipsis
  assert.ok(html.includes('class="mc-seg-tab-ico"'), "index.html must wrap sidebar tab icons in .mc-seg-tab-ico");
  assert.ok(layoutCss.includes(".mc-seg-tab-ico") && layoutCss.includes(".mc-live-city"));
  assert.ok(
    /@media\s*\(min-width:\s*768px\)\s*and\s*\(max-width:\s*1024px\)\s*\{[\s\S]*?\.mc-brand\s*\{[^}]*max-width:\s*180px;/.test(layoutCss),
    "Tablet 768-1024px .mc-brand must allow 180px so #topbar-world-sub shows full 5 chars without clipping"
  );

  // Cascade override: mobile-responsive.css (@layer overrides) must enforce 16px inputs at tablet 820px (beating @layer base & hud)
  assert.ok(
    /@media\s*\(max-width:\s*1160px\)\s*and\s*\(pointer:\s*coarse\),\s*\(max-width:\s*900px\)\s*\{[\s\S]*?#ge-search-input[\s\S]*?#global-search-input[\s\S]*?#poi-search-input[\s\S]*?#settings-home-city[\s\S]*?font-size:\s*16px;/.test(mobCss),
    "mobile-responsive.css (@layer overrides) must enforce 16px font-size on all 4 tablet inputs at <=900px and <=1160px coarse"
  );
});

// 8. MobileUxController non-Android generic theme guard: MobileUxController must NOT lock or overwrite courtyard on non-Android ?theme=light
test("MobileUxController generic theme guard: MobileUxController non-Android ?theme=light preserves courtyard while Android & explicit themes still lock", async () => {
  const mob = await import(pathToFileURL(path.join(JS_DIR, "mobile-ux-controller.js")).href);

  // 1) parseEmbedParams contract
  const pLight = mob.parseEmbedParams("?theme=light");
  assert.equal(pLight.isAndroidEmbed, false);
  assert.equal(pLight.themeParam, "light");
  assert.equal(pLight.isGenericThemeParam, true);
  assert.equal(pLight.locksEmbedTheme, false);

  const pDark = mob.parseEmbedParams("?theme=dark");
  assert.equal(pDark.isGenericThemeParam, true);
  assert.equal(pDark.locksEmbedTheme, false);

  const pExplicit = mob.parseEmbedParams("?theme=night");
  assert.equal(pExplicit.isGenericThemeParam, false);
  assert.equal(pExplicit.locksEmbedTheme, true);

  const pAndroidLight = mob.parseEmbedParams("?embed=android&theme=light");
  assert.equal(pAndroidLight.isAndroidEmbed, true);
  assert.equal(pAndroidLight.locksEmbedTheme, true);

  // 2) Live MobileUxController under Dashboard iframe ?theme=light must NOT poison __MC_ANDROID_LOCKED_THEME__ or stomp courtyard
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  try {
    const fakeDocEl = {
      dataset: { theme: "courtyard" },
      classList: { add: () => {}, remove: () => {}, toggle: () => {} },
      style: { setProperty: () => {}, removeProperty: () => {} },
    };
    const fakeWin = {
      innerWidth: 1440,
      innerHeight: 900,
      location: { search: "?theme=light", hash: "", origin: "http://127.0.0.1:6185" },
      addEventListener: () => {},
      removeEventListener: () => {},
    };
    const fakeDoc = {
      documentElement: fakeDocEl,
      body: { appendChild: () => {}, classList: { add: () => {}, remove: () => {}, toggle: () => {} } },
      getElementById: () => null,
      querySelector: () => null,
      querySelectorAll: () => [],
      createElement: () => ({
        style: {},
        dataset: {},
        classList: { add: () => {}, remove: () => {}, toggle: () => {} },
        setAttribute: () => {},
        appendChild: () => {},
        addEventListener: () => {},
        querySelector: () => null,
        querySelectorAll: () => [],
      }),
    };
    globalThis.window = fakeWin;
    globalThis.document = fakeDoc;

    const ctrl = new mob.MobileUxController({ ecosystemBridge: null });
    assert.equal(ctrl._embedThemeLocked, false, "Constructor must NOT lock embed theme for non-Android ?theme=light");
    ctrl._mounted = true;
    ctrl.sync({ activeView: "map", config: { ui_theme: "courtyard", ui_theme_configured: "auto_follow_cottage" } });
    assert.equal(fakeDocEl.dataset.theme, "courtyard", "MobileUxController.sync must NOT overwrite courtyard to dawn");
    assert.equal(fakeWin.__MC_ANDROID_LOCKED_THEME__, undefined, "Non-Android ?theme=light must NOT set __MC_ANDROID_LOCKED_THEME__");

    // 3) Android ?embed=android&theme=light MUST still lock and set __MC_ANDROID_LOCKED_THEME__
    fakeWin.location.search = "?embed=android&theme=light";
    const androidCtrl = new mob.MobileUxController({ ecosystemBridge: null });
    assert.equal(androidCtrl._embedThemeLocked, true, "Android embed ?theme=light must lock embed theme");
    androidCtrl.applyEmbedTheme(androidCtrl.params.themeParam);
    assert.equal(fakeDocEl.dataset.theme, "dawn");
    assert.equal(fakeWin.__MC_ANDROID_LOCKED_THEME__, "dawn");
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});



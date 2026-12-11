/**
 * Map Companion v2.6.1 Round-2 Systemic Polish Verification Suite
 * ----------------------------------------------------------------------------
 * Covers:
 * 1. Multi-line toast non-pill geometry + dark-safe glass tokens + mobile top docking + pill audit
 * 2. Slow-tile toast latestPct stale-closure fix + basemap-only stall tracking + auto-clear
 * 3. Unified 1.6px monochrome SVG icon system (mc-icons.js) replacing mobile/HUD raw emojis
 * 4. Visual QA nits: layer-popover-art.js preserveAspectRatio="xMidYMid slice" + openfreemap prefetch skip
 * 5. Strict repo invariants (<= 1,200L JS, node --check, 0 raw px border-radius, 0 bare localStorage, 0 CDN/CARTO)
 */

import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { LAYER_STYLE_ART_SVG, getStyleThumbSvg } from "../pages/陪伴地图/js/layer-popover-art.js";
import {
  createTilePrefetcher,
  isBasemapSourceLoaded,
  isOverseasBasemapActive,
  isOverseasBasemapSourceEvent,
  mapLayerModeToPrefetchProvider,
} from "../pages/陪伴地图/js/standalone-fullscreen.js";
import { MC_ICON_PATHS, mcIcon, mcIconLabel } from "../pages/陪伴地图/js/mc-icons.js";
import { attachGoogleEarthHud } from "../pages/陪伴地图/js/map-google-earth-hud.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");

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
    console.error("       ", err.stack || err.message);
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
    console.error("       ", err.stack || err.message);
  }
}

function makeFakeElement(tag) {
  const attrs = new Map();
  const classes = new Set();
  const children = [];
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    id: "",
    type: "",
    hidden: false,
    value: "",
    textContent: "",
    innerHTML: "",
    title: "",
    clientHeight: 720,
    dataset: {},
    style: {},
    children,
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) { classes.delete(c); return false; }
          classes.add(c); return true;
        }
        if (force) classes.add(c); else classes.delete(c);
        return Boolean(force);
      },
      contains: (c) => classes.has(c),
    },
    set className(val) {
      classes.clear();
      String(val || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    get className() { return [...classes].join(" "); },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) ?? null,
    appendChild(child) { children.push(child); return child; },
    append(...items) { items.forEach((it) => children.push(it)); },
    remove() {},
    contains: () => false,
    addEventListener() {},
    removeEventListener() {},
    querySelector(sel) {
      if (sel === "#ge-stream-arc" || sel === "#ge-stream-pct" || sel === "#ge-hud-compass-needle") {
        return makeFakeElement("span");
      }
      return null;
    },
    querySelectorAll: () => [],
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 40 }),
  };
  return el;
}

console.log("=== Map Companion v2.6.1 Round-2 Systemic Polish Verification Suite ===\n");

test("Deliverable 1: .mc-toast & .mc-toast-stack eliminate multi-line circle explosion, dark glare & globe overlap", () => {
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const mobileCss = fs.readFileSync(path.join(CSS_DIR, "mobile-responsive.css"), "utf8");
  const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  const sceneStageCss = fs.readFileSync(path.join(STYLES_DIR, "scene-stage.css"), "utf8");
  const v24Css = fs.readFileSync(path.join(STYLES_DIR, "v24-living.css"), "utf8");

  const stackMatch = layoutCss.match(/\.mc-toast-stack\s*\{([^}]*)\}/);
  assert.ok(stackMatch, ".mc-toast-stack rule must exist in layout.css");
  const stackBody = stackMatch[1];
  assert.match(stackBody, /left\s*:\s*12px/i);
  assert.match(stackBody, /right\s*:\s*12px/i);
  assert.match(stackBody, /transform\s*:\s*none/i);
  assert.doesNotMatch(stackBody, /left\s*:\s*50%/i, ".mc-toast-stack must NOT use left: 50% shrink-wrap");

  const toastMatch = layoutCss.match(/\.mc-toast\s*\{([^}]*)\}/);
  assert.ok(toastMatch, ".mc-toast rule must exist in layout.css");
  const toastBody = toastMatch[1];
  assert.match(toastBody, /width\s*:\s*fit-content/i);
  assert.match(toastBody, /max-width\s*:\s*min\(360px,\s*calc\(100vw\s*-\s*24px\)\)/i);
  assert.match(toastBody, /border-radius\s*:\s*var\(--mc-r-subcard\)/i);
  assert.doesNotMatch(toastBody, /--mc-r-pill/i, ".mc-toast must NEVER use --mc-r-pill");
  assert.match(toastBody, /background\s*:\s*var\(--mc-veil-strong\)/i, ".mc-toast must use dark/light safe --mc-veil-strong");
  assert.match(toastBody, /color\s*:\s*var\(--mc-text-strong\)/i, ".mc-toast must use --mc-text-strong text");
  assert.doesNotMatch(toastBody, /background\s*:\s*var\(--mc-text-strong\)/i, ".mc-toast must NOT invert to blinding white in dark mode");
  assert.match(toastBody, /border\s*:\s*1px\s+solid\s+var\(--mc-line-firm\)/i);
  assert.match(toastBody, /backdrop-filter\s*:\s*none/i, ".mc-toast must avoid WebGL-stalling backdrop-filter blur");

  assert.match(layoutCss, /@media\s*\(max-width:\s*768px\)\s*\{[^}]*\.mc-toast-stack\s*\{[^}]*top\s*:\s*calc\(env\(safe-area-inset-top,\s*0px\)\s*\+\s*114px\)[^}]*bottom\s*:\s*auto/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-toast-stack[^}]*top\s*:\s*calc\(env\(safe-area-inset-top,\s*0px\)\s*\+\s*114px\)[^}]*bottom\s*:\s*auto/s);

  // 举一反三: multi-line-capable pill selectors downgraded to --mc-r-subcard / --mc-r-md (never --mc-r-pill)
  assert.match(mapViewsCss, /\.mc-custom-edit-banner\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-subcard\)/s);
  assert.match(sceneStageCss, /\.mc-crop-drag-hint\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-md\)/s);
  assert.match(sceneStageCss, /\.mc-crop-drag-hint\s*\{[^}]*white-space\s*:\s*normal/s);
  assert.match(v24Css, /\.mc-tour-counter\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-md\)/s);
});

await testAsync("Deliverable 2: Slow-tile toast fixes stale closure (latestPct), tracks basemap-only & auto-clears on load", async () => {
  // 2a. Basemap-only source filter tests
  const overseasCtx = { activeTier: "tier1_maplibre", offlineGlobeActive: false, resolvedStyleMode: "vector3d", engineTierConfig: "auto" };
  assert.equal(isOverseasBasemapActive(overseasCtx), true);
  assert.equal(isOverseasBasemapActive({ ...overseasCtx, offlineGlobeActive: true }), false);
  assert.equal(isOverseasBasemapActive({ ...overseasCtx, engineTierConfig: "tier2_china_direct" }), false);
  assert.equal(isOverseasBasemapActive({ ...overseasCtx, activeTier: "tier0_offline" }), false);

  assert.equal(isOverseasBasemapSourceEvent({ sourceId: "companion-basemap", source: { type: "raster", tiles: ["/api/tiles/esri_satellite/{z}/{x}/{y}"] } }, overseasCtx), true);
  assert.equal(isOverseasBasemapSourceEvent({ sourceId: "openmaptiles", source: { type: "vector", tiles: ["https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf"] } }, overseasCtx), true);
  assert.equal(isOverseasBasemapSourceEvent({ sourceId: "mc-routes", source: { type: "geojson" } }, overseasCtx), false, "Must ignore GeoJSON overlays");
  assert.equal(isOverseasBasemapSourceEvent({ sourceId: "companion-basemap", source: { type: "geojson" } }, overseasCtx), false, "Must ignore any geojson source type");
  assert.equal(isOverseasBasemapSourceEvent({ sourceId: "companion-basemap", source: { type: "raster", tiles: ["/api/tiles/tianditu/{z}/{x}/{y}"] } }, overseasCtx), false, "Must ignore domestic tianditu tiles");
  assert.equal(isOverseasBasemapSourceEvent({ sourceId: "world-terrain-dem", source: { type: "raster-dem" } }, overseasCtx), false, "Must ignore terrain DEM");

  assert.equal(isBasemapSourceLoaded({ getSource: (id) => id === "companion-basemap", isSourceLoaded: (id) => id === "companion-basemap" }), true);
  assert.equal(isBasemapSourceLoaded({ getSource: () => true, isSourceLoaded: () => false }), false);

  // 2b. Stale closure fix + genuine stall + auto-clear behavior in attachGoogleEarthHud
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  try {
    globalThis.window = { innerWidth: 390, innerHeight: 844, addEventListener() {}, removeEventListener() {} };
    globalThis.document = {
      body: makeFakeElement("body"),
      createElement: (tag) => makeFakeElement(tag),
      getElementById: () => null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {},
      removeEventListener() {},
    };
    const fakeMap = {
      on() {}, off() {},
      getCenter: () => ({ lat: 47.37, lng: 8.54 }),
      getZoom: () => 12, getBearing: () => 0, getPitch: () => 45,
    };

    // Case A: Starts at 0%, reaches 96% before timeout -> MUST NOT fire false slow-tile toast!
    const toastsA = [];
    const hudA = attachGoogleEarthHud(fakeMap, makeFakeElement("div"), {
      stallTimeoutMs: 25,
      isOverseasBasemap: () => true,
      isBasemapLoaded: () => false,
      onToast: (m) => toastsA.push(m),
    });
    hudA.updateStreamProgress(0, { overseas: true });
    hudA.updateStreamProgress(96, { overseas: true });
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(toastsA.length, 0, "Stale closure p=0 must NOT fire toast once latestPct >= 95");
    hudA.destroy();

    // Case B: Genuine stall (< 95% for full timeout) fires short emoji-free toast ONCE, then auto-clears on 100%
    const toastsB = [];
    const dismissedB = [];
    const hudB = attachGoogleEarthHud(fakeMap, makeFakeElement("div"), {
      stallTimeoutMs: 25,
      isOverseasBasemap: () => true,
      isBasemapLoaded: () => false,
      onToast: (m) => toastsB.push(m),
      onDismissToast: (m) => dismissedB.push(m),
    });
    hudB.updateStreamProgress(10, { overseas: true });
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(toastsB.length, 1, "Genuine basemap stall must trigger 1 toast");
    assert.equal(toastsB[0], "海外底图加载较慢，可在「设置 → 真实地球地图模式」切国内直连或离线地球");
    assert.doesNotMatch(toastsB[0], /⚙️/, "Slow-tile toast copy must have 0 emojis");

    hudB.updateStreamProgress(100, { overseas: true });
    assert.equal(dismissedB.length, 1, "Slow-tile toast must auto-clear once basemap tiles load");
    assert.equal(dismissedB[0], toastsB[0]);
    hudB.destroy();

    // Case C: Domestic/offline mode must NEVER trigger overseas slow-tile toast
    const toastsC = [];
    const hudC = attachGoogleEarthHud(fakeMap, makeFakeElement("div"), {
      stallTimeoutMs: 25,
      isOverseasBasemap: () => false,
      isBasemapLoaded: () => false,
      onToast: (m) => toastsC.push(m),
    });
    hudC.updateStreamProgress(20, { overseas: false });
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(toastsC.length, 0, "Domestic/offline basemap must NEVER trigger overseas slow-tile toast");
    hudC.destroy();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

test("Deliverable 3: Unified 1.6px monochrome SVG icon system replaces raw emojis on mobile rail, HUD, search & sheets", () => {
  const requiredIcons = [
    "search", "layers", "locate", "home", "toolbox", "image", "settings", "menu",
    "compass", "ruler", "globe", "mail", "wrench", "cloud", "sun", "moon",
    "footprints", "fog", "camera", "pin",
  ];
  for (const name of requiredIcons) {
    assert.ok(MC_ICON_PATHS[name], `mc-icons.js missing icon: ${name}`);
    const svg = mcIcon(name);
    assert.match(svg, /class="mc-ico"/);
    assert.match(svg, /stroke="currentColor"/);
    assert.match(svg, /stroke-width="1\.6"/);
  }
  const labeled = mcIconLabel("search", "全局 <搜索>");
  assert.ok(labeled.includes("&lt;搜索&gt;"), "mcIconLabel must escape HTML text");

  const indexHtml = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const mobileCtrlSrc = fs.readFileSync(path.join(JS_DIR, "mobile-ux-controller.js"), "utf8");
  const mobileSheetsSrc = fs.readFileSync(path.join(JS_DIR, "mobile-sheets-renderer.js"), "utf8");
  const geHudSrc = fs.readFileSync(path.join(JS_DIR, "map-google-earth-hud.js"), "utf8");

  assert.ok(indexHtml.includes('./js/mc-icons.js'), "index.html must modulepreload mc-icons.js");
  // Mobile rail & HUD controls must contain 0 raw colorful emojis
  const FORBIDDEN_HUD_EMOJIS = /🗺️|📍|🏠|🧰|🔍|🖼️|⚙️|📮|🛠️/;
  assert.doesNotMatch(mobileCtrlSrc, FORBIDDEN_HUD_EMOJIS, "mobile-ux-controller.js must use monochrome SVGs instead of raw emojis");
  assert.doesNotMatch(mobileSheetsSrc, FORBIDDEN_HUD_EMOJIS, "mobile-sheets-renderer.js must use monochrome SVGs instead of raw emojis");
  assert.doesNotMatch(mobileSheetsSrc, /✨/, "mobile-sheets-renderer.js must have 0 AI sparkle emojis");
  assert.doesNotMatch(geHudSrc, /🗺️|📍|🏠|🧰|🔍|🖼️|⚙️|📮|🛠️|✨/, "map-google-earth-hud.js must use monochrome SVGs instead of raw emojis");
  // Topbar in index.html must use inline SVG icons instead of raw emojis
  const topbarSlice = indexHtml.slice(indexHtml.indexOf('<header class="mc-topbar"'), indexHtml.indexOf("</header>"));
  assert.doesNotMatch(topbarSlice, FORBIDDEN_HUD_EMOJIS, "index.html topbar must use monochrome SVGs instead of raw emojis");
  assert.doesNotMatch(topbarSlice, /✦/, "index.html topbar distance pill must use monochrome SVG instead of ✦");
});

await testAsync("Deliverable 4: layer-popover-art.js uses preserveAspectRatio slice & vector3d/openfreemap skips prefetch 400", async () => {
  // 4a. All 6 layer popover SVGs must include preserveAspectRatio="xMidYMid slice"
  const modes = Object.keys(LAYER_STYLE_ART_SVG);
  assert.ok(modes.length >= 6, "Expected all 6 layer art SVG styles");
  for (const mode of modes) {
    const raw = LAYER_STYLE_ART_SVG[mode];
    assert.match(raw, /viewBox="0 0 96 72"/, `${mode} SVG must keep viewBox="0 0 96 72"`);
    assert.match(raw, /preserveAspectRatio="xMidYMid slice"/, `${mode} SVG must include preserveAspectRatio="xMidYMid slice" (zero white strip!)`);
    const pref = getStyleThumbSvg(mode, `qa_${mode}`);
    assert.match(pref, /preserveAspectRatio="xMidYMid slice"/);
  }

  // 4b. OpenFreeMap vector3d prefetches via openfreemap_vector (HTTP 200); legacy openfreemap / offline skip cleanly
  assert.equal(mapLayerModeToPrefetchProvider("vector3d"), "openfreemap_vector");
  assert.equal(mapLayerModeToPrefetchProvider("openfreemap"), null);
  assert.equal(mapLayerModeToPrefetchProvider("offline"), null);
  assert.equal(mapLayerModeToPrefetchProvider("satellite"), "esri_imagery");
  assert.equal(mapLayerModeToPrefetchProvider("night"), "nasa_black_marble");
  assert.equal(mapLayerModeToPrefetchProvider("night", 12), "openfreemap_vector");
  assert.equal(mapLayerModeToPrefetchProvider("sentinel2"), "eox_sentinel2");
  assert.equal(mapLayerModeToPrefetchProvider("classic"), "osm");

  const calls = [];
  const skipPrefetcher = createTilePrefetcher({
    apiClient: { prefetchTiles: async (p) => { calls.push(p); return { ok: true }; } },
    getProvider: () => "openfreemap",
    isEnabled: () => true,
    debounceMs: 10,
  });
  skipPrefetcher.trigger(47.3769, 8.5417, 13);
  const offlinePrefetcher = createTilePrefetcher({
    apiClient: { prefetchTiles: async (p) => { calls.push(p); return { ok: true }; } },
    getProvider: () => mapLayerModeToPrefetchProvider("offline"),
    isEnabled: () => true,
    debounceMs: 10,
  });
  offlinePrefetcher.trigger(47.3769, 8.5417, 13);
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(calls.length, 0, "legacy openfreemap/offline MUST skip /api/tiles/prefetch (0 HTTP 400 noise)");

  // Vector3D prefetches cleanly via openfreemap_vector
  const vecPrefetcher = createTilePrefetcher({
    apiClient: { prefetchTiles: async (p) => { calls.push(p); return { ok: true }; } },
    getProvider: (z) => mapLayerModeToPrefetchProvider("vector3d", z),
    isEnabled: () => true,
    debounceMs: 10,
  });
  vecPrefetcher.trigger(47.3769, 8.5417, 13);
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].provider, "openfreemap_vector");

  // Raster satellite still prefetches cleanly
  const satPrefetcher = createTilePrefetcher({
    apiClient: { prefetchTiles: async (p) => { calls.push(p); return { ok: true }; } },
    getProvider: () => mapLayerModeToPrefetchProvider("satellite"),
    isEnabled: () => true,
    debounceMs: 10,
  });
  satPrefetcher.trigger(47.3769, 8.5417, 13);
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(calls.length, 2);
  assert.equal(calls[1].provider, "esri_imagery");
});

test("Deliverable 5: Strict repo invariants + v2.6.1 version bump consistency", () => {
  const jsFiles = [
    ...fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js")).map((f) => path.join(JS_DIR, f)),
    path.join(PAGE_DIR, "offline-packs-ui.js"),
  ];
  let maxLines = 0;
  for (const full of jsFiles) {
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
    const text = fs.readFileSync(full, "utf8");
    const lines = text.split(/\r?\n/).length;
    if (lines > maxLines) maxLines = lines;
    assert.ok(lines <= 1200, `${path.basename(full)} exceeds 1,200 lines (${lines})`);
    if (path.basename(full) !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(text), `${path.basename(full)} must not use bare localStorage`);
    }
    assert.ok(!/https?:\/\/(cdn\.|unpkg\.com|jsdelivr|cdnjs)/i.test(text), `${path.basename(full)} must not contain CDN URLs`);
    assert.ok(!/cartocdn|basemaps\.carto/i.test(text), `${path.basename(full)} must not contain CARTO URLs`);
  }
  assert.ok(maxLines <= 1200, `Max JS line count ${maxLines} must be <= 1,200`);

  const cssFiles = [
    ...fs.readdirSync(STYLES_DIR).filter((f) => f.endsWith(".css")).map((f) => path.join(STYLES_DIR, f)),
    ...fs.readdirSync(CSS_DIR).filter((f) => f.endsWith(".css")).map((f) => path.join(CSS_DIR, f)),
  ];
  for (const fp of cssFiles) {
    const text = fs.readFileSync(fp, "utf8");
    text.split(/\r?\n/).forEach((line, idx) => {
      if (!/border-radius\s*:/.test(line)) return;
      if (/border-radius\s*:\s*(?:0(?:\s+!important)?\s*;|inherit(?:\s+!important)?\s*;|50%(?:\s+!important)?\s*;|(?:calc\()?\s*var\(--)/.test(line)) return;
      assert.fail(`Raw non-token border-radius in ${path.basename(fp)}:${idx + 1}: ${line.trim()}`);
    });
  }

  const parseVer = (raw) => String(raw || "").split("-")[0].split(".").slice(0, 3).map((n) => Number(n) || 0);
  const gte100 = (v) => v[0] >= 1;
  const metaM = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8").match(/^version:\s*"?([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)"?\s*$/m);
  const pyprojM = fs.readFileSync(path.join(REPO_ROOT, "pyproject.toml"), "utf8").match(/^version\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)"/m);
  const mainM = fs.readFileSync(path.join(REPO_ROOT, "main.py"), "utf8").match(/^PLUGIN_VERSION\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)"/m);
  assert.ok(metaM && gte100(parseVer(metaM[1])), `metadata.yaml version must be >= 1.0.0, got ${metaM?.[1]}`);
  assert.ok(pyprojM && gte100(parseVer(pyprojM[1])), `pyproject.toml version must be >= 1.0.0, got ${pyprojM?.[1]}`);
  assert.ok(mainM && gte100(parseVer(mainM[1])), `main.py PLUGIN_VERSION must be >= 1.0.0, got ${mainM?.[1]}`);
  assert.equal(metaM[1], pyprojM[1], "metadata.yaml & pyproject.toml versions must match");
  assert.equal(metaM[1], mainM[1], "metadata.yaml & main.py PLUGIN_VERSION must match");
});

console.log(`\nResult: ${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);

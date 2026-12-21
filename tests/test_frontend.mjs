import fs from "node:fs";
import { buildPluginWsUrl } from "../pages/陪伴地图/js/api-ws-client.js";
import path from "node:path";
import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { readAllPageMarkupSync } from "./_markup_helper.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const VENDOR_DIR = path.join(PAGE_DIR, "vendor");

// Assembled via escape sequences so this test file itself carries 0 personal lore literals
const FORBIDDEN_LORE_RE = new RegExp(
  [
    "\u7ef4\u4e5f\u7eb3",
    "Vi" + "enna",
    "\u91d1\u8272\u5927\u5385",
    "Musik" + "verein",
    "\u4e09\u5f97\u5229",
    "Sun" + "tory",
    "\u51ac\u9a6c",
    "\u548c\u7eb1",
    "ka" + "zusa",
    "\u6709\u6240\u601d",
    "\u897f\u5b89",
    "Xi'" + "an",
    "\u5e1d\u56fd\u9152\u5e97",
    "\u4e2d\u592e\u5496\u5561\u9986",
    "\u8428\u5c14\u8328\u5821",
  ].join("|"),
  "i"
);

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

function hexToRgb(hex) {
  const clean = hex.trim().replace(/^#/, "");
  if (clean.length === 3) {
    return [
      parseInt(clean[0] + clean[0], 16),
      parseInt(clean[1] + clean[1], 16),
      parseInt(clean[2] + clean[2], 16),
    ];
  }
  if (clean.length === 6) {
    return [
      parseInt(clean.slice(0, 2), 16),
      parseInt(clean.slice(2, 4), 16),
      parseInt(clean.slice(4, 6), 16),
    ];
  }
  return null;
}

function relativeLuminance([r, g, b]) {
  const srgb = [r, g, b].map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * srgb[0] + 0.7152 * srgb[1] + 0.0722 * srgb[2];
}

function contrastRatio(hexA, hexB) {
  const rgbA = hexToRgb(hexA);
  const rgbB = hexToRgb(hexB);
  assert.ok(rgbA && rgbB, `Invalid hex color pair: ${hexA} vs ${hexB}`);
  const l1 = relativeLuminance(rgbA);
  const l2 = relativeLuminance(rgbB);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function parseThemeBlocks(cssText) {
  const themes = {};
  const regex = /([^{}]+)\{([^{}]+)\}/g;
  let match;
  while ((match = regex.exec(cssText)) !== null) {
    const selectorList = match[1];
    const body = match[2];
    const names = [...selectorList.matchAll(/\[data-theme="([a-z0-9_-]+)"\]/g)].map((m) => m[1]);
    if (!names.length) continue;
    const varRe = /(--mc-[a-z0-9-]+)\s*:\s*([^;]+);/g;
    const blockVars = {};
    let vm;
    while ((vm = varRe.exec(body)) !== null) {
      blockVars[vm[1].trim()] = vm[2].trim();
    }
    for (const theme of names) {
      themes[theme] = { ...(themes[theme] || {}), ...blockVars };
    }
  }
  return themes;
}

function stripHtmlVisibleText(html) {
  return html
    .replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

console.log("=== Map Companion Universal World Engine v2 Frontend & Asset Verification Suite ===\n");

test("All required frontend files, World Studio, Google-Earth HUD & local vendor assets exist", () => {
  const requiredFiles = [
    path.join(REPO_ROOT, "THIRD_PARTY_NOTICES.md"),
    path.join(PAGE_DIR, "index.html"),
    path.join(VENDOR_DIR, "maplibre-gl.js"),
    path.join(VENDOR_DIR, "maplibre-gl.css"),
    path.join(VENDOR_DIR, "pannellum.js"),
    path.join(VENDOR_DIR, "pannellum.css"),
    path.join(STYLES_DIR, "tokens.css"),
    path.join(STYLES_DIR, "layout.css"),
    path.join(STYLES_DIR, "map-views.css"),
    path.join(STYLES_DIR, "scene-stage.css"),
    path.join(STYLES_DIR, "world-studio.css"),
    path.join(JS_DIR, "api-client.js"),
    path.join(JS_DIR, "state-store.js"),
    path.join(JS_DIR, "map-controls-3d.js"),
    path.join(JS_DIR, "map-earth-tools.js"),
    path.join(JS_DIR, "map-streetview-modal.js"),
    path.join(JS_DIR, "map-google-earth-hud.js"),
    path.join(JS_DIR, "map-tier0-canvas.js"),
    path.join(JS_DIR, "map-engine-manager.js"),
    path.join(JS_DIR, "indoor-svg-renderer.js"),
    path.join(JS_DIR, "custom-world-canvas.js"),
    path.join(JS_DIR, "vn-scene-stage.js"),
    path.join(JS_DIR, "ui-panels.js"),
    path.join(JS_DIR, "settings-media-controller.js"),
    path.join(JS_DIR, "map-art-studio.js"),
    path.join(JS_DIR, "world-studio-controller.js"),
    path.join(JS_DIR, "app.js"),
  ];
  for (const file of requiredFiles) {
    assert.ok(fs.existsSync(file), `Missing required file: ${file}`);
    assert.ok(fs.statSync(file).size > 200, `File unexpectedly small: ${file}`);
  }
});

test("Every JS module passes node --check syntax validation", () => {
  const jsFiles = fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"));
  assert.ok(jsFiles.length >= 16, `Expected >= 16 JS modules, found ${jsFiles.length}`);
  for (const file of jsFiles) {
    const fullPath = path.join(JS_DIR, file);
    execFileSync(process.execPath, ["--check", fullPath], { stdio: "pipe" });
  }
});

test("index.html uses ZERO external CDN links and loads local vendor + world-studio + Google-Earth modulepreload assets", () => {
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.ok(html.includes("./vendor/maplibre-gl.js"), "Must load local maplibre-gl.js");
  assert.ok(html.includes("./vendor/maplibre-gl.css"), "Must load local maplibre-gl.css");
  assert.ok(
    html.includes("./styles/world-studio.css") || html.includes("./dist/app.css?v="),
    "Must load ./dist/app.css bundle (or ./styles/world-studio.css)"
  );
  assert.ok(fs.existsSync(path.join(JS_DIR, "lazy-controllers.js")), "Must keep ./js/lazy-controllers.js");
  assert.ok(!html.includes('<script type="importmap">'), "Dead importmap must be removed in favor of esbuild bundle");
  assert.ok((html.match(/rel="modulepreload"/g) || []).length <= 10, "index.html must keep <= 10 critical modulepreload tags");
  assert.ok(fs.existsSync(path.join(JS_DIR, "map-google-earth-hud.js")) && fs.existsSync(path.join(JS_DIR, "map-streetview-modal.js")));
  assert.ok(html.includes("./dist/boot.js") || html.includes("./js/app.js"), "Must load ./dist/boot.js (or ./js/app.js) ES module");
  assert.ok(
    !/https?:\/\/(unpkg\.com|cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com|fonts\.googleapis\.com)/i.test(html),
    "index.html must NOT depend on external CDN URLs"
  );
  assert.ok(html.includes('lang="zh-CN"'), "HTML should specify zh-CN");
  assert.ok(
    fs.readFileSync(path.join(JS_DIR, "vn-scene-stage.js"), "utf8").includes("data-live2d-slot"),
    "Must include pluggable Live2D mount slot"
  );
});

test("All 5 CSS themes define complete symmetric --mc-* token sets & WCAG AA contrast (>=4.5:1)", () => {
  const css = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  const themes = parseThemeBlocks(css);
  const expectedThemes = [
    "muji_paper",
    "courtyard_sage",
    "dusk_amber",
    "classical_copper",
    "starlight_blueprint",
  ];
  for (const t of expectedThemes) {
    assert.ok(themes[t], `Missing theme block: ${t}`);
  }
  const baseKeys = Object.keys(themes.muji_paper).sort();
  assert.ok(baseKeys.length >= 16, `Expected >= 16 tokens in muji_paper, got ${baseKeys.length}`);
  for (const t of expectedThemes) {
    const keys = Object.keys(themes[t]).sort();
    const missing = baseKeys.filter((k) => !keys.includes(k));
    assert.equal(missing.length, 0, `Theme ${t} missing tokens: ${missing.join(", ")}`);

    const canvas = themes[t]["--mc-canvas"];
    const surface = themes[t]["--mc-surface"];
    const text = themes[t]["--mc-text"];
    const textStrong = themes[t]["--mc-text-strong"] || text;
    if (canvas?.startsWith("#") && text?.startsWith("#")) {
      const ratioCanvas = contrastRatio(text, canvas);
      assert.ok(ratioCanvas >= 4.5, `Theme ${t} text/canvas contrast ${ratioCanvas.toFixed(2)} < 4.5`);
    }
    if (surface?.startsWith("#") && textStrong?.startsWith("#")) {
      const ratioSurface = contrastRatio(textStrong, surface);
      assert.ok(ratioSurface >= 4.5, `Theme ${t} text-strong/surface contrast ${ratioSurface.toFixed(2)} < 4.5`);
    }
    const focus = themes[t]["--mc-focus"];
    assert.ok(focus && focus.startsWith("#"), `Theme ${t} --mc-focus must be solid opaque hex color`);
  }
});

test("Responsive 360px mobile, scrollable modal flex layout, and prefers-reduced-motion CSS rules exist", () => {
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const allCss = fs.readdirSync(STYLES_DIR)
    .filter((f) => f.endsWith(".css"))
    .map((f) => fs.readFileSync(path.join(STYLES_DIR, f), "utf8"))
    .join("\n");
  assert.ok(/@media[^{]*max-width\s*:\s*(768|820|860|900|960|1024)px/i.test(layoutCss),
    "Missing tablet/mobile breakpoint media query");
  assert.ok(/@media[^{]*max-width\s*:\s*(390|420|480|520|600)px/i.test(allCss),
    "Missing 360px compact mobile breakpoint media query");
  assert.ok(/prefers-reduced-motion/i.test(allCss),
    "Missing prefers-reduced-motion accessibility/performance guard");
  assert.match(layoutCss, /\.mc-modal\s*>\s*form[\s\S]*?\{[^}]*display\s*:\s*flex[^}]*flex-direction\s*:\s*column/i,
    "layout.css must make .mc-modal > form a flex column so modal body scrolls and footer stays pinned");
  assert.match(layoutCss, /\.mc-modal-body\s*\{[^}]*overflow-y\s*:\s*auto/i,
    "layout.css must make .mc-modal-body scrollable");
  assert.match(layoutCss, /\.mc-modal-foot[\s\S]*?flex-shrink\s*:\s*0/i,
    "layout.css must pin .mc-modal-foot with flex-shrink: 0");
});

test("All 6 universal WorldPack v2 templates, offline geojson, and _conf_schema.json are valid & 0 personal lore", () => {
  const schemaText = fs.readFileSync(path.join(REPO_ROOT, "_conf_schema.json"), "utf8");
  assert.ok(!FORBIDDEN_LORE_RE.test(schemaText), "_conf_schema.json must contain 0 personal lore");
  const rawSchema = JSON.parse(schemaText);
  const schema = {};
  const allSchemaEntries = [];
  for (const [k, v] of Object.entries(rawSchema)) {
    allSchemaEntries.push(v);
    if (v && v.type === "object" && v.items && typeof v.items === "object") {
      for (const [subK, subV] of Object.entries(v.items)) {
        schema[subK] = subV;
        allSchemaEntries.push(subV);
      }
    } else {
      schema[k] = v;
    }
  }
  assert.equal(schema.default_preset?.default, "modern_apartment", "default_preset must be modern_apartment");
  assert.equal(schema.user_home_city?.default, "", "user_home_city must default to empty string");
  assert.ok(schema.google_3d_monthly_cap?.default === 800, "google_3d_monthly_cap default must be 800");
  assert.ok(schema.commute_realism_level?.default === 1, "commute_realism_level default must be 1");
  assert.equal(schema.proxy_url?.default, "", "proxy_url default must be empty string");
  assert.ok(Array.isArray(schema.proxy_bypass_domains?.default), "proxy_bypass_domains default must be a list");
  assert.ok(
    schema.proxy_bypass_domains.default.includes(".amap.com") &&
      schema.proxy_bypass_domains.default.includes("restapi.amap.com") &&
      schema.proxy_bypass_domains.default.includes("localhost"),
    "proxy_bypass_domains must include localhost, .amap.com, and restapi.amap.com"
  );
  assert.equal(schema.character_avatar_mode?.default, "auto_sync", "character_avatar_mode default must be auto_sync");
  assert.equal(schema.character_avatar_url?.default, "", "character_avatar_url default must be empty string");
  assert.equal(schema.scene_auto_generate?.default, false, "scene_auto_generate must default to false (opt-in)");
  assert.equal(schema.tile_cache_max_mb?.default, 512, "tile_cache_max_mb default must be 512");

  // Schema labels/hints must be plain Chinese without developer jargon
  const visibleSchemaText = allSchemaEntries
    .flatMap((v) => [v?.description || "", v?.hint || "", ...(v?.labels || [])])
    .join(" ");
  assert.doesNotMatch(
    visibleSchemaText,
    /Tier\s*[0-3]|MapLibre|CesiumJS|GCJ-02|WGS-84|\bPOI\b|\bV2\b|\bToken\b|\bJSON\b|\bSchema\b/i,
    "_conf_schema.json user-facing labels/hints must not contain English developer jargon"
  );

  const offlineGeoText = fs.readFileSync(path.join(REPO_ROOT, "assets", "offline_world_geo.json"), "utf8");
  assert.ok(!FORBIDDEN_LORE_RE.test(offlineGeoText), "offline_world_geo.json must contain 0 personal lore");
  const offlineGeo = JSON.parse(offlineGeoText);
  assert.equal(offlineGeo.type, "FeatureCollection");
  assert.ok(offlineGeo.features.length >= 6);
  assert.ok(offlineGeo.cities.some((c) => c.id === "zurich") && offlineGeo.cities.some((c) => c.id === "singapore"));

  const expectedTemplates = [
    "modern_apartment",
    "urban_loft",
    "jiangnan_courtyard",
    "campus_town",
    "coastal_cottage",
    "fantasy_tower",
    "mobile_ark",
  ];
  const presetDir = path.join(REPO_ROOT, "assets", "presets");
  const presetFiles = fs.readdirSync(presetDir).filter((f) => f.endsWith(".json")).sort();
  assert.deepEqual(
    presetFiles,
    expectedTemplates.map((t) => `${t}.json`).sort(),
    "assets/presets must ship exactly the 7 universal templates"
  );

  for (const tid of expectedTemplates) {
    const rawText = fs.readFileSync(path.join(presetDir, `${tid}.json`), "utf8");
    assert.ok(!FORBIDDEN_LORE_RE.test(rawText), `Preset ${tid}.json contains personal lore!`);
    const data = JSON.parse(rawText);
    assert.equal(data.schema_version, 2, `${tid} must be schema_version 2`);
    assert.ok(data.places.length >= 5, `${tid} must have >= 5 places`);
    assert.ok(data.indoor_spaces.length >= 1, `${tid} must have >= 1 indoor space`);
    assert.ok(data.indoor_spaces[0].rooms.length >= 4, `${tid} must have >= 4 rooms`);
    assert.ok(data.places.some((p) => p.fog_state === "heard"), `${tid} must have >= 1 fog place`);
    assert.deepEqual(data.sample_photos || [], [], `${tid} must NOT ship fake gradient-only seed photos`);
  }
});

test("Universal World Engine UI: 3-tab nav, World Studio, 3 Backdrop Modes, Pro Art Studio, ZERO jargon & lore", () => {
  const html = readAllPageMarkupSync(PAGE_DIR);
  const vnJs = fs.readFileSync(path.join(JS_DIR, "vn-scene-stage.js"), "utf8");
  const uiJs = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  const indoorJs = fs.readFileSync(path.join(JS_DIR, "indoor-svg-renderer.js"), "utf8");
  const customJs = fs.readFileSync(path.join(JS_DIR, "custom-world-canvas.js"), "utf8");

  // 0 personal lore in HTML & ALL CSS/JS modules (zero exclusions!)
  assert.ok(!FORBIDDEN_LORE_RE.test(html), "index.html must have 0 personal lore");
  for (const cssFile of fs.readdirSync(STYLES_DIR).filter((f) => f.endsWith(".css"))) {
    const cssText = fs.readFileSync(path.join(STYLES_DIR, cssFile), "utf8");
    assert.ok(!FORBIDDEN_LORE_RE.test(cssText), `styles/${cssFile} must have 0 personal lore`);
  }
  for (const jsFile of fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"))) {
    const jsText = fs.readFileSync(path.join(JS_DIR, jsFile), "utf8");
    assert.ok(!FORBIDDEN_LORE_RE.test(jsText), `js/${jsFile} must have 0 personal lore`);
  }

  // 3 core tabs: map / scene / indoor (NO chat tab!)
  assert.ok(html.includes('data-view="map"'), "Missing 3D 地图 tab");
  assert.ok(html.includes('data-view="scene"'), "Missing 此刻场景 tab");
  assert.ok(html.includes('data-view="indoor"'), "Missing 室内平面 tab");
  assert.ok(!html.includes('data-view="chat"'), "Useless 聊天 tab must be removed");
  assert.ok(!html.includes('id="view-chat"'), "#view-chat must be removed");
  assert.ok(!html.includes('id="chat-form"'), "Inline web chat input #chat-form must be removed");
  assert.ok(!html.includes('id="vn-chat-form"'), "Inline web chat input #vn-chat-form must be removed");

  // Eerie SVG doll completely deleted!
  assert.ok(!vnJs.includes("renderPortraitSvg"), "Eerie procedural SVG doll renderPortraitSvg must be deleted!");
  assert.ok(!uiJs.includes("renderPortraitSvg"), "ui-panels.js must not import or call renderPortraitSvg!");

  // Universal World Engine, Pro Art Studio, Calibration, Private Chat Sync controls present
  for (const id of [
    "btn-scene-generate-art",
    "btn-scene-sync-qq",
    "vn-chat-bind-badge",
    "workshop-template-grid",
    "persona-world-form",
    "btn-generate-from-persona",
    "btn-export-world-json",
    "input-import-world-json",
    "vector-backdrop-bar",
    "btn-vector-open-art-studio",
    "btn-vector-calibrate",
    "input-vector-backdrop-file",
    "modal-art-studio",
    "art-studio-style-input",
    "art-studio-use-structure",
    "btn-art-studio-add-ref",
    "art-studio-strength",
    "btn-art-studio-generate",
    "btn-mask-tool-brush",
    "btn-mask-tool-eraser",
    "art-studio-brush-size",
    "btn-mask-undo",
    "btn-mask-clear",
    "art-studio-base-canvas",
    "art-studio-mask-canvas",
    "art-studio-mask-prompt",
    "btn-art-studio-mask-submit",
    "art-studio-history-strip",
    "btn-photo-generate-ai",
    "btn-photo-upload-local",
    "btn-photo-sync-companion",
    "btn-settings-save",
    "btn-settings-reset-defaults",
    "settings-auto-scene-art",
    "settings-custom-image-url",
  ]) {
    assert.ok(html.includes(id), `index.html missing required control id: ${id}`);
  }
  assert.ok(html.includes("保存并应用"), "Settings footer must have explicit 保存并应用 button");
  assert.ok(html.includes("同步到私聊"), "Scene stage must use platform-agnostic 同步到私聊 label");
  assert.ok(html.includes("已自动绑定私聊会话"), "Scene stage must include 已自动绑定私聊会话 badge");

  // Google-Earth 3D navigation cluster & layer controls
  for (const id of [
    "btn-layer-vector3d",
    "btn-layer-satellite",
    "btn-sub-custom",
    "btn-globe-overview",
    "ge-nav-cluster",
    "btn-ge-compass",
    "btn-ge-zoom-in",
    "btn-ge-zoom-out",
    "btn-toggle-3d-tilt",
    "btn-ge-rot-l",
    "btn-ge-rot-r",
    "btn-ge-tilt-up",
    "btn-ge-tilt-dn",
    "btn-custom-zoom-in",
    "btn-custom-zoom-out",
    "btn-custom-zoom-reset",
  ]) {
    assert.ok(html.includes(id), `index.html missing 3D / vector control id: ${id}`);
  }

  // Unified real circular SVG avatar + non-teleporting indoor room inspection + smooth walk + anchor calibration
  assert.ok(indoorJs.includes("<clipPath") && indoorJs.includes("<image"), "Indoor floorplan must render circular SVG <image> avatar");
  assert.ok(indoorJs.includes("onInspectRoom") && indoorJs.includes("onInviteToRoom"), "Indoor floorplan must separate room inspect from explicit invite");
  assert.ok(indoorJs.includes("_animateWalk"), "Indoor floorplan must animate walking along doorways");
  assert.ok(indoorJs.includes("微调房间位置"), "Indoor floorplan must include 📍 微调房间位置 drag calibration");
  assert.ok(customJs.includes("<clipPath") && customJs.includes("<image"), "Vector studio must render circular SVG <image> avatar");
  assert.ok(customJs.includes("zoomAtClientPoint"), "Vector studio must support cursor-anchored smooth wheel zoom");

  // Plain beginner-friendly Chinese: zero developer jargon in visible HTML text!
  const visibleHtmlText = stripHtmlVisibleText(html);
  assert.doesNotMatch(
    visibleHtmlText,
    /Tier\s*[0-3]|MapLibre|CesiumJS|GCJ-02|WGS-84|\bPOI\b|\bV2\b|\bToken\b|\bJSON\b|\bSchema\b/i,
    `Visible index.html text contains technical jargon: ${visibleHtmlText.match(/Tier\s*[0-3]|MapLibre|CesiumJS|GCJ-02|WGS-84|\bPOI\b|\bV2\b|\bToken\b|\bJSON\b|\bSchema\b/i)}`
  );
});

test("Frontend JS modules cover all core & Universal World Engine features", () => {
  const combinedJs = fs.readdirSync(JS_DIR)
    .filter((f) => f.endsWith(".js"))
    .map((f) => fs.readFileSync(path.join(JS_DIR, f), "utf8"))
    .join("\n");

  const expectedMarkers = [
    ["bootstrap", "bootstrap API call"],
    ["travel/start", "commute start endpoint"],
    ["presence/action", "spatial presence interaction endpoint"],
    ["engine/google3d/session", "Google 3D 800-session fuse endpoint"],
    ["world/templates", "6 universal templates list endpoint"],
    ["world/apply-template", "1-click template apply endpoint"],
    ["world/generate-from-persona", "1-click persona world generator endpoint"],
    ["world/export", "WorldPack v2 JSON export endpoint"],
    ["world/import", "WorldPack v2 JSON import endpoint"],
    ["world/backdrop/generate", "Hybrid AI floorplan/map generate endpoint"],
    ["world/backdrop/edit", "Pro mask inpainting edit endpoint"],
    ["world/backdrop/upload", "DIY custom backdrop upload endpoint"],
    ["world/backdrop/mode", "3-mode backdrop switcher endpoint"],
    ["world/backdrop/history", "8-version backdrop history endpoint"],
    ["world/backdrop/revert", "1-click backdrop revert endpoint"],
    ["world/anchors/update", "Draggable anchor calibration endpoint"],
    ["worldpack/export", "Worldpack zip export endpoint"],
    ["worldpack/import", "Worldpack zip import endpoint"],
    ["worlds/build-from-prompt", "Conversational World Builder endpoint"],
    ["brand-icon/upload", "Custom brand icon upload endpoint"],
    ["brand-icon/reset", "Custom brand icon reset endpoint"],
    ["scene/generate-art", "Real AI Scene Art generation endpoint"],
    ["scene/sync-chat", "Platform-agnostic private chat scene sync endpoint"],
    ["photos/upload", "Local photo pin upload endpoint"],
    ["photos/sync-companion", "Companion life-photo sync endpoint"],
    ["mcbridge://proxy", "Dashboard iframe style/tile proxy protocol"],
    ["AstrBotPluginPage", "AstrBot Dashboard iframe bridge"],
    ["maplibregl", "MapLibre GL integration"],
    ["fill-extrusion", "3D extruded buildings layer"],
    ["dragRotate: true", "360-degree Google-Earth dragRotate"],
    ["pitchWithRotate: true", "3D pitch with rotate enabled"],
    ["fadeDuration: 120", "Smooth progressive tile fadeDuration: 120"],
    ["cancelPendingTileRequestsWhileZooming: true", "Zoom tile request cancellation for 60fps"],
    ["elevateCompanionOverlayLayers", "Top-layer route/arc elevation invariant"],
    ["attachCelestialStarfield", "True 3D rotating celestial starfield"],
    ["world/editor/save", "Virtual world editor draft save endpoint"],
    ["world/vision-analyze-map", "AI vision world map auto-enrichment endpoint"],
    ["buildUnifiedCharacterPinElement", "Non-overlapping stacked character pin"],
    ["gcj", "WGS-84 to GCJ-02 China support"],
    ["place_logs", "place_id-scoped scene logs consumption"],
  ];

  for (const [needle, label] of expectedMarkers) {
    assert.ok(
      combinedJs.toLowerCase().includes(needle.toLowerCase()),
      `Frontend JS missing required feature marker (${label}): "${needle}"`
    );
  }
});

test("No JS file exceeds 1,200-line modularity limit (zero god-files)", () => {
  for (const file of fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"))) {
    const lines = fs.readFileSync(path.join(JS_DIR, file), "utf8").split(/\r?\n/).length;
    assert.ok(lines <= 1200, `JS file ${file} is too large (${lines} lines); keep < 1,200 lines!`);
  }
});

// Live ES Module runtime unit checks
const {
  store,
  persistAvatarCache,
  persistBrandIconCache,
  safeStorageGet,
  safeStorageSet,
  safeStorageRemove,
} = await import(new URL(`file:///${path.join(JS_DIR, "state-store.js").replace(/\\/g, "/")}`));
const { wgs84ToGcj02 } = await import(new URL(`file:///${path.join(JS_DIR, "map-engine-manager.js").replace(/\\/g, "/")}`));
const {
  MapCompanionApiClient,
  normalizeBridgeEndpoint,
  splitRouteAndParams,
} = await import(new URL(`file:///${path.join(JS_DIR, "api-client.js").replace(/\\/g, "/")}`));
const {
  FURNITURE_LIBRARY_TYPES,
  renderFurnitureItem,
} = await import(new URL(`file:///${path.join(JS_DIR, "indoor-svg-renderer.js").replace(/\\/g, "/")}`));
const {
  TERRAIN_STYLES,
  buildTerrainSvg,
} = await import(new URL(`file:///${path.join(JS_DIR, "custom-world-canvas.js").replace(/\\/g, "/")}`));
const {
  FLOORING_MATERIALS,
  buildFlooringPatternDefs,
  renderFlooringSwatchSvg,
  getFlooringPatternFill,
  renderInlineSvgIcon,
  renderSvgGlyphGroup,
  getDoorClearanceRects,
  rectsOverlap,
  isOutsideDoorClearance,
  computeSmartRoomLabelPosition,
  getRecommendedFurnitureForRoom,
  addRecommendedFurnitureToRoom,
  rotateFurniturePiece,
  smartWallSnapFurniture,
} = await import(new URL(`file:///${path.join(JS_DIR, "indoor-studio-editor.js").replace(/\\/g, "/")}`));
const {
  FAMILIARITY_MODES,
  isPlaceUndiscovered,
  countDiscoveredPlaces,
  formatJourneyProgress,
} = await import(new URL(`file:///${path.join(JS_DIR, "journey-planner.js").replace(/\\/g, "/")}`));

test("Runtime JS: All 16 modular SVG furniture pieces and 6 vector terrain styles render cleanly", () => {
  assert.equal(FURNITURE_LIBRARY_TYPES.length, 16, "Must expose all 16 reusable SVG furniture types");
  for (const fType of FURNITURE_LIBRARY_TYPES) {
    const svg = renderFurnitureItem({ type: fType, label: fType, x: 40, y: 40, w: 60, h: 40 }, true);
    assert.ok(typeof svg === "string" && svg.includes("<g") && svg.includes("</g>"), `Furniture ${fType} failed to render SVG`);
  }

  assert.equal(TERRAIN_STYLES.length, 6, "Must expose all 6 vector terrain styles");
  const rendered = new Set();
  for (const style of TERRAIN_STYLES) {
    const svg = buildTerrainSvg(style);
    assert.ok(typeof svg === "string" && svg.includes("<path") && svg.includes("500 m"), `Terrain ${style} failed to render SVG`);
    rendered.add(svg);
  }
  assert.equal(rendered.size, 6, "All 6 terrain styles must produce distinct vector maps");
});

test("Runtime JS: store enforces strict place_id isolation for logs, photos, and memories", () => {
  store.applyBootstrap({
    world: { world_id: "jiangnan_courtyard", mode: "custom" },
    places: [
      { place_id: "yard:garden", name: "竹影庭院" },
      { place_id: "yard:hall", name: "听雨正堂" },
    ],
    scene_snapshot: {
      place_id: "yard:garden",
      place_logs: [
        { log_id: "l1", place_id: "yard:garden", summary: "庭院里下着细雨" },
        { log_id: "l2", place_id: "yard:hall", summary: "书斋茶案记下故事（不应串味）" },
      ],
    },
    photo_pins: [
      { pin_id: "p1", place_id: "yard:garden", caption: "庭院细雨", thumb_ref: "./api/photos/image/p1" },
      { pin_id: "p2", place_id: "yard:hall", caption: "正堂", thumb_ref: "./api/photos/image/p2" },
    ],
    place_memories: [
      { memory_id: "m1", place_id: "yard:garden", title: "竹径漫步" },
      { memory_id: "m2", place_id: "yard:hall", title: "正堂品茶" },
    ],
    timeline: [
      { log_id: "l3", place_id: "yard:hall", summary: "正堂茶香" },
    ],
  });
  const gardenLogs = store.getPlaceLogsStrict("yard:garden");
  assert.equal(gardenLogs.length, 1);
  assert.equal(gardenLogs[0].log_id, "l1");
  assert.equal(gardenLogs.every((l) => l.place_id === "yard:garden"), true);

  const gardenPhotos = store.getPlacePhotosStrict("yard:garden");
  assert.equal(gardenPhotos.length, 1);
  assert.equal(gardenPhotos[0].pin_id, "p1");

  const gardenMemories = store.getPlaceMemoriesStrict("yard:garden");
  assert.equal(gardenMemories.length, 1);
  assert.equal(gardenMemories[0].memory_id, "m1");
});

test("Runtime JS: wgs84ToGcj02 shifts China accurately and preserves overseas unchanged", () => {
  const bj = wgs84ToGcj02(39.9042, 116.4074);
  assert.ok(Math.abs(bj.lat - 39.9042) > 0.0005 && Math.abs(bj.lng - 116.4074) > 0.004);
  const sh = wgs84ToGcj02(31.2242, 121.4452);
  assert.ok(Math.abs(sh.lng - 121.4452) > 0.003);
  const overseas = [
    [47.3769, 8.5417],
    [35.1815, 136.9066],
    [34.9949, 135.7850],
    [34.6937, 135.5023],
    [37.5665, 126.9780],
    [25.0330, 121.5654],
    [22.2819, 114.1589],
    [22.1987, 113.5439],
    [13.7563, 100.5018],
    [1.3521, 103.8198],
  ];
  for (const [lat, lng] of overseas) {
    const out = wgs84ToGcj02(lat, lng);
    assert.equal(out.lat, lat, `Overseas lat shifted for (${lat},${lng})`);
    assert.equal(out.lng, lng, `Overseas lng shifted for (${lat},${lng})`);
  }
});

test("Regression guards: 3-view CSS cascade, [hidden] rule, commuting status, resolved_tier, mobile scene drawer", () => {
  const tokensCss = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const sceneCss = fs.readFileSync(path.join(STYLES_DIR, "scene-stage.css"), "utf8");
  const mapCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");

  assert.match(tokensCss, /\[hidden\]\s*\{\s*display\s*:\s*none\s*!important/i, "Missing global [hidden] rule");
  assert.match(layoutCss, /\.mc-view:not\(\.is-active\)\s*\{\s*display\s*:\s*none\s*!important/i, "Missing .mc-view inactive guard");
  assert.doesNotMatch(sceneCss, /\.mc-scene-view\s*\{[^}]*display\s*:\s*flex/i, ".mc-scene-view must not force display:flex");
  assert.doesNotMatch(mapCss, /\.mc-map-view\s*\{[^}]*position\s*:\s*relative/i, ".mc-map-view must not override position:absolute");
  assert.ok(mapCss.includes(".mc-role-pin-stack") && mapCss.includes("margin-bottom: 10px"), "map-views.css must enforce 10px vertical gap on stacked character pin");
  assert.ok(mapCss.includes(".mc-globe-cosmos-backdrop"), "map-views.css must include starry cosmos backdrop");

  const appJs = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8") + "\n" + fs.readFileSync(path.join(JS_DIR, "app-actions.js"), "utf8");
  const uiJs = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  const engJs = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  const storeJs = fs.readFileSync(path.join(JS_DIR, "state-store.js"), "utf8");

  assert.ok(appJs.includes('"commuting"'), "app.js/app-actions.js must check status === 'commuting'");
  assert.ok(uiJs.includes('"commuting"'), "ui-panels.js must check status === 'commuting'");
  assert.ok(engJs.includes("resolved_tier"), "map-engine-manager.js must read resolved_tier");
  assert.ok(
    storeJs.includes("sceneDrawerOpen: false") || storeJs.includes("window.innerWidth > 980"),
    "state-store.js must default sceneDrawerOpen closed on <=980px (or overlay-closed)"
  );
});

test("Phone-map bridge: HTML, CSS, JS markers and runtime StateStore live phone sync + revocation", () => {
  const html = readAllPageMarkupSync(PAGE_DIR);
  const mapCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  const appJs = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  const uiJs = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8") + "\n" + fs.readFileSync(path.join(JS_DIR, "ui-mobile-sheet.js"), "utf8");
  const engJs = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  const tier0Js = fs.readFileSync(path.join(JS_DIR, "map-tier0-canvas.js"), "utf8");

  assert.ok(html.includes("sidebar-user-live-card"));
  assert.ok(html.includes("mobile-user-live-strip"));
  assert.ok(html.includes("fab-locate-user"));
  assert.ok(html.includes("settings-amap-proxy-note"));
  assert.ok(mapCss.includes(".mc-ml-user-marker"));
  assert.ok(mapCss.includes(".mc-mobile-user-strip"));
  assert.match(appJs, /onWsEvent\(message => routeSseEventToApp\(this, store, message\)\)/);
  const router = fs.readFileSync(path.join(JS_DIR, "sse-sync-client.js"), "utf8");
  assert.ok(router.includes('type === "user_device_update"'));
  assert.ok(!appJs.includes('scope: "private"'));
  const target = { role_id: "r/one", world_id: "w:1" };
  for (const scope of ["group", "private"]) {
    const url = new URL(buildPluginWsUrl(new URL("https://test.invalid/map/"), scope, "", target));
    assert.equal(url.pathname, "/map/ws");
    assert.deepEqual(Object.fromEntries(url.searchParams), { scope, ...target });
  }
  assert.ok(uiJs.includes("sidebar-weather-compare"));
  assert.ok(uiJs.includes("mobile-user-live-strip"));
  assert.ok(engJs.includes("amap_proxy_available"));
  const reconcilerJs = fs.readFileSync(path.join(JS_DIR, "map-marker-reconciler.js"), "utf8");
  assert.ok(reconcilerJs.includes("mc-ml-user-marker"));
  assert.ok(tier0Js.includes("_drawUserPin"));

  store.setScope("private");
  store.applyLivePatch(
    {
      user_live_context: {
        available: true,
        location: { available: true, lat: 31.2261, lng: 121.4408, display_label: "静安寺商圈" },
        hud_badges: [{ kind: "steps", icon: "👟", label: "6,420 步" }],
      },
      user_home: { city: "上海", display_label: "静安寺商圈", lat: 31.2261, lng: 121.4408, source: "reality_phone" },
    },
    "user_device_update"
  );
  assert.equal(store.state.user_live_context?.location?.display_label, "静安寺商圈");
  assert.equal(store.state.user_home?.source, "reality_phone");

  store.setScope("group");
  assert.equal(store.state.user_live_context, null);
  assert.equal(store.state.user_home, null);
  store.applyLivePatch(
    {
      user_live_context: { available: true, location: { available: true, display_label: "秘密地址" } },
      user_home: { city: "上海", source: "reality_phone" },
    },
    "user_device_update"
  );
  assert.equal(store.state.user_live_context, null);
  assert.equal(store.state.user_home, null);

  store.setScope("private");
  store.applyLivePatch(
    {
      user_live_context: null,
      user_home: { city: "你的城市", display_label: "你的城市", lat: 31.2304, lng: 121.4737, source: "static" },
    },
    "user_device_update"
  );
  assert.equal(store.state.user_live_context, null);
  assert.equal(store.state.user_home?.city, "你的城市");
});

await testAsync("AstrBot Plugin-View Bridge: api-client passes clean v2 & Universal World Engine endpoints", async () => {
  const astrbotValidate = (endpoint) => {
    assert.equal(typeof endpoint, "string", "endpoint must be string");
    const trimmed = endpoint.trim().replace(/^\/+/, "");
    assert.ok(trimmed.length > 0, "endpoint cannot be empty");
    assert.ok(
      !trimmed.includes("\\") && !trimmed.includes("://") && !trimmed.includes("?") && !trimmed.includes("#"),
      `Plugin bridge endpoint is invalid: ${endpoint}`
    );
    const segs = trimmed.split("/");
    assert.ok(
      !segs.some((s) => !s || s === "." || s === ".."),
      `Plugin bridge endpoint has invalid segment: ${endpoint}`
    );
  };

  assert.equal(normalizeBridgeEndpoint("bootstrap?scope=private"), "page/bootstrap");
  assert.deepEqual(splitRouteAndParams("state?role_id=companion", { scope: "group" }), {
    cleanPath: "state",
    cleanParams: { role_id: "companion", scope: "group" },
  });
  assert.throws(() => normalizeBridgeEndpoint("../secret"), /invalid/i);
  assert.throws(() => normalizeBridgeEndpoint("tiles\\osm"), /invalid/i);
  assert.throws(() => normalizeBridgeEndpoint("https://evil.example.com"), /invalid/i);

  const calls = [];
  const prevWin = globalThis.window;
  try {
    globalThis.window = {
      location: { search: "?scope=private", protocol: "http:", origin: "null", href: "http://127.0.0.1:6185/" },
      AstrBotPluginPage: {
        apiGet: async (endpoint, params) => {
          astrbotValidate(endpoint);
          calls.push({ method: "GET", endpoint, params });
          return { status: "ok", data: { ok: true, endpoint, params } };
        },
        apiPost: async (endpoint, body) => {
          astrbotValidate(endpoint);
          calls.push({ method: "POST", endpoint, body });
          return { status: "ok", data: { ok: true, endpoint } };
        },
      },
    };
    const client = new MapCompanionApiClient();
    assert.equal(client.isDashboardHost, true);
    await client.bootstrap({ role_id: "companion" });
    await client.getState({ role_id: "companion", world_id: "w1" });
    await client.getTileStyle("muji_paper", "vector3d");
    await client.getTileBase64("osm", 2, 1, 1);
    await client.getTileProxyBase64("https://tiles.openfreemap.org/styles/liberty");
    await client.getAvatarData({ role_id: "companion" });
    await client.getBrandIconInfo({ data: true });
    await client.uploadBrandIcon({ base64: "AAAA", filename: "icon.png" });
    await client.resetBrandIcon();
    await client.generateSceneArt({ role_id: "companion", place_id: "apt:home" });
    await client.syncSceneToChat({ role_id: "companion" });
    await client.uploadPhotoPin({ base64: "AAAA", filename: "p.png", place_id: "apt:home" });
    await client.syncCompanionPhotos({ role_id: "companion" });
    await client.listWorldTemplates();
    await client.applyWorldTemplate({ template_id: "coastal_cottage" });
    await client.generateWorldFromPersona({ persona_text: "海边画师" });
    await client.exportWorldJson();
    await client.importWorldJson({ worldpack: { name: "测试" } });
    await client.generateWorldBackdrop({ target: "indoor" });
    await client.editWorldBackdrop({ target: "indoor", edit_prompt: "改书架" });
    await client.uploadWorldBackdrop({ target: "indoor", base64: "AAAA" });
    await client.setWorldBackdropMode({ target: "indoor", backdrop_mode: "vector" });
    await client.getWorldBackdropHistory({ target: "indoor" });
    await client.revertWorldBackdrop({ target: "indoor", version_id: "ver_1" });
    await client.getWorldArtData("fp_test");
    await client.updateWorldAnchors({ target: "indoor", anchors: { living_room: [0.3, 0.4] } });
    await client.getWikiSummary({ lat: 47.37, lng: 8.54 });
    await client.getStreetViewNearby({ lat: 47.37, lng: 8.54 });
    await client.geoSearch({ q: "Zurich" });
    await client.getSolarInfo({ lat: 47.37, lng: 8.54 });
    await client.queueNextStop({ place_id: "p_hill" });
    await client.respondArrivalPrompt({ action: "continue" });
    await client.updateWorldFamiliarity({ world_familiarity: "fog_explore" });
    await client.updateIndoorSpace({ space_id: "sp1", action: "set_room_flooring", room_id: "r1", flooring: "tatami" });

    assert.deepEqual(calls[0], { method: "GET", endpoint: "page/bootstrap", params: { scope: "private", role_id: "companion" } });
    assert.deepEqual(calls[2], { method: "GET", endpoint: "page/tile-style/muji_paper", params: { bridge: "1", mode: "vector3d" } });
    assert.deepEqual(calls[3], { method: "GET", endpoint: "page/tiles-b64/osm/2/1/1", params: {} });
    assert.deepEqual(calls[4], { method: "GET", endpoint: "page/tile-proxy-b64", params: { url: "https://tiles.openfreemap.org/styles/liberty" } });
    assert.equal(calls[6].endpoint, "page/brand-icon/info");
    assert.equal(calls[7].endpoint, "page/brand-icon/upload");
    assert.equal(calls[8].endpoint, "page/brand-icon/reset");
    assert.equal(calls[9].endpoint, "page/scene/generate-art");
    assert.equal(calls[10].endpoint, "page/scene/sync-chat");
    assert.equal(calls[11].endpoint, "page/photos/upload");
    assert.equal(calls[12].endpoint, "page/photos/sync-companion");
    assert.equal(calls[13].endpoint, "page/world/templates");
    assert.equal(calls[14].endpoint, "page/world/apply-template");
    assert.equal(calls[15].endpoint, "page/world/generate-from-persona");
    assert.equal(calls[16].endpoint, "page/world/export");
    assert.equal(calls[17].endpoint, "page/world/import");
    assert.equal(calls[18].endpoint, "page/world/backdrop/generate");
    assert.equal(calls[19].endpoint, "page/world/backdrop/edit");
    assert.equal(calls[20].endpoint, "page/world/backdrop/upload");
    assert.equal(calls[21].endpoint, "page/world/backdrop/mode");
    assert.equal(calls[22].endpoint, "page/world/backdrop/history");
    assert.equal(calls[23].endpoint, "page/world/backdrop/revert");
    assert.equal(calls[24].endpoint, "page/world/art-data/fp_test");
    assert.equal(calls[25].endpoint, "page/world/anchors/update");
    assert.equal(calls[26].endpoint, "page/geo/wiki-summary");
    assert.equal(calls[27].endpoint, "page/geo/streetview");
    assert.equal(calls[28].endpoint, "page/geo/search");
    assert.equal(calls[29].endpoint, "page/geo/solar");
    assert.equal(calls[30].endpoint, "page/travel/queue-next");
    assert.equal(calls[31].endpoint, "page/travel/continue-next");
    assert.equal(calls[32].endpoint, "page/world/familiarity");
    assert.equal(calls[33].endpoint, "page/indoor/update");

    client.connectWs();
    assert.equal(client.isWsConnected, false);
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

test("Proxy settings, Character Avatar & Custom Brand Icon Zero-FOUC StateStore bindings", () => {
  const html = readAllPageMarkupSync(PAGE_DIR);
  const appJs = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  const engJs = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  const tier0Js = fs.readFileSync(path.join(JS_DIR, "map-tier0-canvas.js"), "utf8");
  const vnJs = fs.readFileSync(path.join(JS_DIR, "vn-scene-stage.js"), "utf8");

  for (const id of [
    "settings-proxy-url",
    "settings-proxy-bypass",
    "btn-test-proxy",
    "settings-avatar-mode",
    "settings-avatar-file",
    "settings-avatar-url",
    "btn-sync-avatar",
    "btn-upload-avatar",
    "vn-speaker-avatar",
    "btn-brand-icon",
    "topbar-brand-icon",
    "btn-upload-brand-icon",
    "btn-reset-brand-icon",
    "settings-brand-icon-file",
  ]) {
    assert.ok(html.includes(id), `index.html missing required element id: ${id}`);
  }
  assert.ok(engJs.includes('addProtocol("mcbridge"'));
  assert.ok(tier0Js.includes("_syncAvatarImage"));
  assert.ok(vnJs.includes("_renderMiniAvatar"));
  assert.ok(appJs.includes("onHostContext"));

  // Zero-FOUC caches for BOTH avatar and brand icon (scoped after server identity confirmation)
  assert.ok(html.includes('data-avatar-state="loading"'));
  assert.doesNotMatch(html, /getItem\(["']mc_(?:char_avatar|brand_icon)_v1/);
  const scopedStore = fs.readFileSync(path.join(JS_DIR, "state-store.js"), "utf8");
  assert.ok(scopedStore.includes("mc_char_avatar_v1") && scopedStore.includes("mc_brand_icon_v1"));
  assert.ok(scopedStore.includes("client_scope"), "A server-confirmed identity must precede private avatar caching");
  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  const uiJs = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  assert.ok(layoutCss.includes('[data-avatar-state="loading"]'));
  assert.ok(layoutCss.includes("opacity 160ms ease"));
  assert.ok(uiJs.includes("preloader.decode"));

  // Runtime StateStore avatar & brand icon transitions
  store.applyAvatar(
    { mode: "auto_sync", source: "companion_sync", source_detail: "role_profile", has_image: true, etag: "abc123", image_url: "./api/avatar/character?v=abc123", data_url: "data:image/png;base64,AAAA" },
    { isDashboardHost: true }
  );
  assert.equal(store.state.resolvedAvatarSrc, "data:image/png;base64,AAAA");
  assert.equal(store.state.avatarState, "custom");

  store.applyBrandIcon(
    { custom: true, etag: "brand123", image_url: "./api/brand-icon/image?v=brand123", data_url: "data:image/png;base64,BBBB" },
    { isDashboardHost: true }
  );
  assert.equal(store.state.resolvedBrandIconSrc, "data:image/png;base64,BBBB");
  assert.equal(store.state.brandIconState, "custom");

  store.applyBrandIcon({ custom: false, etag: "" }, { isDashboardHost: true });
  assert.equal(store.state.resolvedBrandIconSrc, "./assets/plugin-icon.png");
  assert.equal(store.state.brandIconState, "default");
});

test("Default plugin icon matches logo.png and is wired to favicon and editable top-left brand badge", () => {
  const rootLogo = path.join(REPO_ROOT, "logo.png");
  const pageIcon = path.join(PAGE_DIR, "assets", "plugin-icon.png");
  assert.ok(fs.existsSync(rootLogo), "Missing plugin root logo.png");
  assert.ok(fs.existsSync(pageIcon), "Missing pages/陪伴地图/assets/plugin-icon.png");
  const rootBytes = fs.readFileSync(rootLogo);
  const pageBytes = fs.readFileSync(pageIcon);
  assert.equal(rootBytes.subarray(0, 8).toString("hex"), "89504e470d0a1a0a", "logo.png must be a valid PNG");
  assert.equal(Buffer.compare(rootBytes, pageBytes), 0, "page plugin-icon.png must match plugin root logo.png byte-for-byte");

  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.match(html, /<link[^>]*rel="icon"[^>]*href="\.\/assets\/plugin-icon\.png"/i, "index.html must link favicon to ./assets/plugin-icon.png");
  assert.match(html, /class="mc-brand-icon"[\s\S]*?src="\.\/assets\/plugin-icon\.png"/i, "index.html brand badge must render ./assets/plugin-icon.png");

  const layoutCss = fs.readFileSync(path.join(STYLES_DIR, "layout.css"), "utf8");
  assert.match(layoutCss, /\.mc-brand-mark\s*\{[^}]*overflow\s*:\s*hidden/i, ".mc-brand-mark must clip rounded icon cleanly");
  assert.match(layoutCss, /\.mc-brand-icon\s*\{[^}]*object-fit\s*:\s*cover/i, ".mc-brand-icon must use object-fit: cover");
});

test("Sandboxed iframe (sandbox='allow-scripts' without allow-same-origin) SecurityError safety", () => {
  // 1. Static audit: ZERO unguarded localStorage/sessionStorage/indexedDB/document.cookie outside safeStorage* or index.html try/catch
  for (const file of fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"))) {
    const src = fs.readFileSync(path.join(JS_DIR, file), "utf8");
    assert.ok(!/\bsessionStorage\b|\bindexedDB\b|\bdocument\.cookie\b/.test(src),
      `${file} should not touch sessionStorage/indexedDB/document.cookie`);
    if (file !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(src),
        `${file} must route localStorage through state-store.js safeStorage* helpers!`);
    }
  }
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.doesNotMatch(html, /\blocalStorage\b/, "Pre-paint code must not read storage before the active window is known");

  // 2. Runtime simulation: window.localStorage getter itself throws SecurityError (exact Chromium sandbox behavior!)
  const prevWin = globalThis.window;
  try {
    const sandboxWin = {
      location: { search: "", protocol: "http:", origin: "null", href: "about:srcdoc" },
    };
    const throwSecErr = (prop) => {
      throw new DOMException(
        `Failed to read the '${prop}' property from 'Window': The document is sandboxed and lacks the 'allow-same-origin' flag.`,
        "SecurityError"
      );
    };
    Object.defineProperty(sandboxWin, "localStorage", { get() { throwSecErr("localStorage"); }, configurable: true });
    Object.defineProperty(sandboxWin, "sessionStorage", { get() { throwSecErr("sessionStorage"); }, configurable: true });
    Object.defineProperty(sandboxWin, "indexedDB", { get() { throwSecErr("indexedDB"); }, configurable: true });
    globalThis.window = sandboxWin;

    // Must NOT throw AND in-memory fallback must persist within the session!
    safeStorageSet("mc_sandbox_probe", "ok_val");
    assert.equal(safeStorageGet("mc_sandbox_probe"), "ok_val");
    safeStorageRemove("mc_sandbox_probe");
    assert.equal(safeStorageGet("mc_sandbox_probe"), null);

    persistAvatarCache({ state: "custom", src: "data:image/png;base64,AAAA", etag: "sb1" });
    persistBrandIconCache({ state: "custom", src: "data:image/png;base64,BBBB", etag: "sb2" });
    store.applyAvatar(
      { mode: "auto_sync", source: "companion_sync", has_image: true, etag: "sb1", data_url: "data:image/png;base64,AAAA" },
      { isDashboardHost: true }
    );
    store.applyBrandIcon(
      { custom: true, etag: "sb2", data_url: "data:image/png;base64,BBBB" },
      { isDashboardHost: true }
    );
    assert.equal(store.state.resolvedAvatarSrc, "data:image/png;base64,AAAA");
    assert.equal(store.state.resolvedBrandIconSrc, "data:image/png;base64,BBBB");
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

test("v2.2 Indoor Studio: 6 flooring SVG patterns, crisp inline icons (0 tofu), anti-collision room labels & smart furniture snap", () => {
  // 1. All 6 architectural SVG <pattern> floorings + visual swatch previews
  assert.equal(FLOORING_MATERIALS.length, 6, "Must provide 6 architectural flooring materials");
  const defs = buildFlooringPatternDefs();
  for (const mat of FLOORING_MATERIALS) {
    assert.ok(defs.includes(`id="mc-floor-${mat.id}"`), `Missing SVG <pattern> for ${mat.id}`);
    assert.equal(getFlooringPatternFill(mat.id), `url(#mc-floor-${mat.id})`);
    const sw = renderFlooringSwatchSvg(mat.id);
    assert.ok(sw.includes("<svg") && sw.includes("<pattern") && sw.includes(mat.id), `Swatch failed for ${mat.id}`);
  }

  // 2. Crisp inline SVG icons (0 emoji tofu inside indoor/vector SVG <text> or canvas labels!)
  for (const kind of ["living", "study", "bedroom", "kitchen", "atelier", "alchemy", "observatory", "floor", "mobile", "rotate", "snap"]) {
    const ico = renderInlineSvgIcon(kind, 14);
    assert.ok(ico.includes("<svg") && ico.includes("</svg>"), `Inline icon missing for ${kind}`);
    const grp = renderSvgGlyphGroup(kind, 4, 4);
    assert.ok(grp.includes("<g ") && grp.includes("</g>"), `SVG glyph group missing for ${kind}`);
  }
  const indoorSrc = fs.readFileSync(path.join(JS_DIR, "indoor-svg-renderer.js"), "utf8");
  const customSrc = fs.readFileSync(path.join(JS_DIR, "custom-world-canvas.js"), "utf8");
  const tier0Src = fs.readFileSync(path.join(JS_DIR, "map-tier0-canvas.js"), "utf8");
  assert.doesNotMatch(indoorSrc, /🏠|🗺️|📐|🎨|🖼️|🖌️|📍|✨|👀|🚶/, "indoor-svg-renderer.js must use inline SVG icons instead of Windows tofu-prone emojis");
  assert.doesNotMatch(customSrc, /🏠 \$\{shortName\}/, "custom-world-canvas.js must not inject emoji prefix inside SVG <text>");
  assert.doesNotMatch(tier0Src, /🏠 \$\{shortName\}|🌫️ \$\{shortName\}|📱 \$\{shortLbl\}|🌐 3D/, "map-tier0-canvas.js canvas labels must not inject emoji prefixes");

  // 3. Smart anti-collision room labels across ALL rooms of ALL 6 universal templates
  const presetsDir = path.join(REPO_ROOT, "assets", "presets");
  for (const tid of ["modern_apartment", "urban_loft", "jiangnan_courtyard", "campus_town", "coastal_cottage", "fantasy_tower"]) {
    const raw = JSON.parse(fs.readFileSync(path.join(presetsDir, `${tid}.json`), "utf8"));
    const sp = raw.indoor_spaces[0];
    if (tid === "urban_loft") assert.equal(sp.floors.length, 2, "urban_loft must have 2 floors");
    if (tid === "fantasy_tower") assert.equal(sp.floors.length, 3, "fantasy_tower must have 3 floors");
    const rooms = Array.isArray(sp.floors) ? sp.floors.flatMap((fl) => fl.rooms) : sp.rooms;
    for (const room of rooms) {
      const lbl = computeSmartRoomLabelPosition(room);
      assert.ok(lbl.w >= 64, `${tid}:${room.room_id} label pill width squished (${lbl.w})`);
      assert.ok(lbl.x >= room.x + 4 && lbl.x + lbl.w <= room.x + room.w - 4, `${tid}:${room.room_id} label overflows X bounds`);
      assert.ok(lbl.y >= room.y + 4 && lbl.y + lbl.h <= room.y + room.h - 4, `${tid}:${room.room_id} label overflows Y bounds`);
      const doors = getDoorClearanceRects(room, 4);
      const box = { x: lbl.x, y: lbl.y, w: lbl.w, h: lbl.h };
      assert.ok(doors.every((d) => !rectsOverlap(box, d)), `${tid}:${room.room_id} label collides with doorway arc!`);
    }
  }

  // 4. Smart room-type furniture recommender + 90 deg rotation + smartWallSnapFurniture strictly outside door clearance
  const studyRecs = getRecommendedFurnitureForRoom({ kind: "study" }).map((r) => r.type);
  assert.ok(studyRecs.includes("desk") && studyRecs.includes("bookshelf") && studyRecs.includes("lamp"));
  const bedroomRecs = getRecommendedFurnitureForRoom({ kind: "bedroom" }).map((r) => r.type);
  assert.ok(bedroomRecs.includes("bed") && bedroomRecs.includes("lamp") && bedroomRecs.includes("plant"));

  const testRoom = {
    room_id: "r_test",
    name: "书房",
    kind: "study",
    x: 40,
    y: 50,
    w: 280,
    h: 200,
    door: { x: 40, y: 120, orientation: "left", radius: 28 },
    furniture: [
      { type: "desk", label: "写字台", x: 42, y: 122, w: 108, h: 48, rotation: 0 }, // intentionally blocking door!
      { type: "bookshelf", label: "书架", x: 50, y: 128, w: 26, h: 88, rotation: 0 },
      { type: "lamp", label: "台灯", x: 45, y: 130, w: 22, h: 22, rotation: 0 },
    ],
  };
  const snapped = smartWallSnapFurniture(testRoom);
  assert.equal(snapped.length, 3);
  for (const piece of snapped) {
    assert.ok(isOutsideDoorClearance(piece, testRoom, 6), `Snapped ${piece.label} still overlaps doorway clearance!`);
    assert.ok(
      piece.x >= testRoom.x + 8 && piece.y >= testRoom.y + 8 &&
      piece.x + piece.w <= testRoom.x + testRoom.w - 8 && piece.y + piece.h <= testRoom.y + testRoom.h - 8,
      `Snapped ${piece.label} out of room bounds`
    );
  }
  const rotated = rotateFurniturePiece(snapped[0], testRoom);
  assert.equal(rotated.rotation, 90);
  assert.ok(isOutsideDoorClearance(rotated, testRoom, 6), "Rotated piece must stay outside doorway clearance!");
  const afterAdd = addRecommendedFurnitureToRoom({ ...testRoom, furniture: snapped }, { type: "armchair", label: "阅读椅", w: 38, h: 38 });
  assert.equal(afterAdd.length, 4);
  assert.ok(isOutsideDoorClearance(afterAdd[3], testRoom, 6), "Newly added furniture must avoid doorway clearance!");
  const rotSvg = renderFurnitureItem(rotated, false);
  assert.ok(rotSvg.includes('data-rotation="90"') && rotSvg.includes("rotate(90"), "renderFurnitureItem must apply SVG rotation transform");
});

test("v2.2 World Familiarity Fog & Multi-Day Journey Progress", () => {
  assert.equal(FAMILIARITY_MODES.length, 3);
  const places = [
    { place_id: "p_home", fog_state: "home" },
    { place_id: "p_cafe", fog_state: "visited" },
    { place_id: "p_hill", fog_state: "heard" },
  ];
  // all_known -> nothing fogged
  const wAll = { world_familiarity: "all_known", discovered_place_ids: ["p_home"] };
  assert.equal(places.some((p) => isPlaceUndiscovered(p, wAll, true)), false);
  // mostly_known -> only heard/hidden fogged unless discovered
  const wMost = { world_familiarity: "mostly_known", discovered_place_ids: ["p_home"] };
  assert.equal(isPlaceUndiscovered(places[0], wMost, true), false);
  assert.equal(isPlaceUndiscovered(places[1], wMost, true), false);
  assert.equal(isPlaceUndiscovered(places[2], wMost, true), true);
  // fog_explore -> everything except home & discovered_place_ids is fogged until visited!
  const wFog = { world_familiarity: "fog_explore", discovered_place_ids: ["p_home"] };
  assert.equal(isPlaceUndiscovered(places[0], wFog, true), false);
  assert.equal(isPlaceUndiscovered(places[1], wFog, true), true);
  assert.equal(isPlaceUndiscovered(places[2], wFog, true), true);
  assert.equal(countDiscoveredPlaces(places, wFog).discovered, 1);

  // Multi-day journey progress vs short ETA distinction
  const multi = formatJourneyProgress({ is_multi_day: true, total_days: 5, current_day: 2, progress: 0.35, duration_min: 7200 });
  assert.equal(multi.isMultiDay, true);
  assert.equal(multi.pillText, "行进中 · 第 2/5 天");
  assert.ok(multi.estimateText.includes("5 天"));
  const shortTrip = formatJourneyProgress({ is_multi_day: false, total_days: 1, progress: 0.4, duration_min: 30 });
  assert.equal(shortTrip.isMultiDay, false);
  assert.equal(shortTrip.pillText, "预计 18 分钟抵达");
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

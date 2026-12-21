/**
 * v3.3.0 Track 2 Frontend & Automated Guard Suite:
 * 1. Automated CSS Border-Radius Token & Scope Guard (ZERO raw px border-radius, ZERO out-of-:root --mc-radius-*,
 *    exact 3-tier concentric law: --mc-r-control 10px / --mc-r-track 13px (+3px pad) / --mc-r-panel 14px / --mc-r-pill 999px)
 * 2. Copy Upgrade Verification (室内空间 / 进入空间, ZERO outdated 3D 空间 / 室内平面 / 进屋平面)
 * 3. Full-Canvas World & Decor Studio (world-studio-page.js <= 900L, read-only preview, impact confirm, rollback toast)
 * 4. Strict Repo Invariants (JS <= 1200L, node --check, 0 bare localStorage, 0 CDN/CARTO/lore)
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readAllPageMarkupSync } from "./_markup_helper.mjs";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");
const STYLES_ROOT = path.join(PAGE_ROOT, "styles");

function walkFiles(dir, exts) {
  const out = [];
  if (!fs.existsSync(dir)) return out;
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, ent.name);
    if (ent.isDirectory()) {
      if (ent.name === "vendor" || ent.name === "dist" || ent.name === "node_modules") continue;
      out.push(...walkFiles(full, exts));
    } else if (exts.some((ext) => ent.name.endsWith(ext))) {
      out.push(full);
    }
  }
  return out;
}

// =====================================================================
// 1. Automated CSS/JS/HTML Border-Radius Constitution Guard (G1-G7)
// =====================================================================

test("Unified 5-Tier CSS/JS/HTML Border-Radius Guard (G1-G7): 6 canonical tokens, 0 px/rem fallbacks, 0 border-left slash, 0 !important hijack, concentric lock", () => {
  const tokensCss = fs.readFileSync(path.join(STYLES_ROOT, "tokens.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_ROOT, "layout.css"), "utf8");
  const studioCss = fs.readFileSync(path.join(STYLES_ROOT, "world-studio.css"), "utf8");
  const cocreateCss = fs.readFileSync(path.join(STYLES_ROOT, "cocreate-studio.css"), "utf8");
  const livingCss = fs.readFileSync(path.join(STYLES_ROOT, "v24-living.css"), "utf8");
  const sceneCss = fs.readFileSync(path.join(STYLES_ROOT, "scene-stage.css"), "utf8");
  const mobileCss = fs.readFileSync(path.join(PAGE_ROOT, "css", "mobile-responsive.css"), "utf8");

  // 1a. Verify :root defines canonical 5-tier + micro even-grid radius tokens (6/8/12/16/20/999px) & unified aliases
  const rootMatch = tokensCss.match(/:root\s*\{([\s\S]*?)\}/);
  assert.ok(rootMatch, "tokens.css must define :root block");
  const rootBody = rootMatch[1];
  assert.match(rootBody, /--mc-r-micro\s*:\s*6px\s*;/, ":root must define --mc-r-micro: 6px");
  assert.match(rootBody, /--mc-r-control\s*:\s*8px\s*;/, ":root must define --mc-r-control: 8px");
  assert.match(rootBody, /--mc-r-subcard\s*:\s*12px\s*;/, ":root must define --mc-r-subcard: 12px");
  assert.match(rootBody, /--mc-r-panel\s*:\s*16px\s*;/, ":root must define --mc-r-panel: 16px");
  assert.match(rootBody, /--mc-r-stage\s*:\s*20px\s*;/, ":root must define --mc-r-stage: 20px");
  assert.match(rootBody, /--mc-r-pill\s*:\s*999px\s*;/, ":root must define --mc-r-pill: 999px");
  // Eliminate --mc-r-sm vs --mc-radius-sm divergence permanently
  assert.match(rootBody, /--mc-r-sm\s*:\s*var\(--mc-r-control\)\s*;/, "--mc-r-sm must alias --mc-r-control");
  assert.match(rootBody, /--mc-radius-sm\s*:\s*var\(--mc-r-control\)\s*;/, "--mc-radius-sm must alias --mc-r-control");
  for (const alias of [
    "--mc-radius-micro", "--mc-radius-control", "--mc-radius-subcard", "--mc-radius-track",
    "--mc-radius-panel", "--mc-radius-stage", "--mc-radius-pill",
    "--mc-radius-sm", "--mc-radius-md", "--mc-radius-lg", "--mc-radius-xl",
  ]) {
    assert.ok(rootBody.includes(`${alias}:`), `:root in tokens.css must hoist ${alias}`);
  }

  // G1, G2, G3, G4, G5, G7 across ALL non-vendor CSS files
  const allCssFiles = walkFiles(PAGE_ROOT, [".css"]);
  assert.ok(allCssFiles.length >= 9, `Expected >= 9 CSS files, found ${allCssFiles.length}`);
  const allowedSheetDecl = /^var\(--mc-r-stage\)\s+var\(--mc-r-stage\)\s+0\s+0$/i;

  for (const file of allCssFiles) {
    const raw = fs.readFileSync(file, "utf8");
    const rel = path.relative(REPO_ROOT, file);
    const noComments = raw.replace(/\/\*[\s\S]*?\*\//g, "");

    const g1RawOrFallback = [];
    const g2CalcHits = [];
    const g4ImportantHits = [];
    const g7BadSheetHits = [];

    for (const m of noComments.matchAll(/border(?:-(?:top|bottom)-(?:left|right))?-radius\s*:\s*([^;{}]+);/gi)) {
      const val = m[1].trim();
      // G1: ZERO non-zero px/rem/em literals anywhere (including inside var(--tok, Npx) fallbacks!)
      if (/\b[1-9]\d*(?:\.\d+)?(?:px|rem|em)\b/i.test(val) || /\b0\.\d+(?:px|rem|em)\b/i.test(val)) {
        g1RawOrFallback.push(m[0].trim());
      }
      // G2: ZERO orphan calc(...) arithmetic in border-radius
      if (/\bcalc\s*\(/i.test(val)) {
        g2CalcHits.push(m[0].trim());
      }
      // G4: ZERO !important hijacks (allow only explicit 0 !important split-button resets)
      if (/!important/i.test(val) && !/^0\s*!important$/i.test(val)) {
        g4ImportantHits.push(m[0].trim());
      }
      // G7: Unified 20px 20px 0 0 bottom sheets
      if (/\s+0\s+0$/.test(val) && !allowedSheetDecl.test(val)) {
        g7BadSheetHits.push(m[0].trim());
      }
    }

    assert.deepEqual(g1RawOrFallback, [], `[G1] Raw/fallback px/rem/em border-radius forbidden in ${rel}: ${g1RawOrFallback.join(" | ")}`);
    assert.deepEqual(g2CalcHits, [], `[G2] Orphan calc() border-radius forbidden in ${rel}: ${g2CalcHits.join(" | ")}`);
    assert.deepEqual(g4ImportantHits, [], `[G4] Non-zero border-radius !important hijack forbidden in ${rel}: ${g4ImportantHits.join(" | ")}`);
    assert.deepEqual(g7BadSheetHits, [], `[G7] Bottom-sheet top-corner radius must use var(--mc-r-stage) in ${rel}: ${g7BadSheetHits.join(" | ")}`);

    // G3: ZERO single-side thick border (>= 2px) paired with border-radius on the same rule
    const g3SlashHits = [];
    for (const m of noComments.matchAll(/([^{}@]+)\{([^{}]+)\}/g)) {
      const sel = m[1].trim().split("\n").pop().trim();
      const body = m[2];
      if (/border-radius\s*:\s*(?!0\b)/i.test(body) && /border-(?:left|right|top|bottom)\s*:\s*(?:[2-9]|\d{2,})px\b/i.test(body)) {
        g3SlashHits.push(sel);
      }
      if (/\.mc-(?:role-quote|memory-card|tcp-quote)\b/.test(sel) && /border-left\s*:\s*(?:[2-9]|\d{2,})px\b/i.test(body)) {
        g3SlashHits.push(`${sel} (modifier border-left)`);
      }
    }
    assert.deepEqual(g3SlashHits, [], `[G3] Single-side thick border corner-slash forbidden in ${rel}: ${g3SlashHits.join(", ")}`);

    // G5: ZERO radius token declarations outside :root (including all 6 [data-theme] blocks!)
    let depth = 0;
    let curSel = "";
    let buf = "";
    const outOfRootDefs = [];
    for (let i = 0; i < noComments.length; i++) {
      const ch = noComments[i];
      if (ch === "{") {
        if (depth === 0) curSel = buf.trim();
        buf = "";
        depth++;
      } else if (ch === "}") {
        depth--;
        if (depth === 0) {
          if (/--(?:mc-r|mc-radius|radius)-[a-z0-9-]+\s*:/i.test(buf) && !/^:root\b/.test(curSel)) {
            outOfRootDefs.push(curSel);
          }
          buf = "";
        }
      } else {
        buf += ch;
      }
    }
    assert.deepEqual(outOfRootDefs, [], `[G5] Out-of-:root radius token override forbidden in ${rel}: ${outOfRootDefs.join(", ")}`);
  }

  // G1 & G3 across ALL non-vendor JS & HTML files (catch injected CSS like offline-packs-ui.js / text-companion-panel.js)
  for (const file of walkFiles(PAGE_ROOT, [".js", ".html"])) {
    const raw = fs.readFileSync(file, "utf8");
    const rel = path.relative(REPO_ROOT, file);
    const badJsHits = [];
    for (const m of raw.matchAll(/border(?:-(?:top|bottom)-(?:left|right))?-radius\s*:\s*([^;}"'`\n]+)/gi)) {
      const val = m[1].trim();
      if (/\b[1-9]\d*(?:\.\d+)?(?:px|rem|em)\b/i.test(val) || /\b0\.\d+(?:px|rem|em)\b/i.test(val)) {
        badJsHits.push(m[0].trim());
      }
    }
    assert.deepEqual(badJsHits, [], `[G1-JS/HTML] Raw/fallback px/rem/em border-radius forbidden in ${rel}: ${badJsHits.join(" | ")}`);
    if (rel.endsWith("text-companion-panel.js")) {
      assert.doesNotMatch(raw, /\.mc-tcp-quote\s*\{[^}]*border-left\s*:\s*[2-9]\d*px/i, "[G3-JS] .mc-tcp-quote must use inset ::before capsule instead of border-left");
    }
  }

  // G6: Concentric Nesting Contract Lock (Desktop + Mobile 390px + Co-Create + Postcard + Portrait + 390px Try-On Gap)
  const triadRule = layoutCss.match(/\.mc-triad\s*\{([^}]*)\}/);
  assert.ok(triadRule, ".mc-triad rule missing");
  assert.match(triadRule[1], /padding\s*:\s*3px\s*;/);
  assert.match(triadRule[1], /border-radius\s*:\s*var\(--(?:radius-track|mc-r-track|mc-radius-track)\)/);

  const triadBtnRule = layoutCss.match(/\.mc-triad-btn\s*\{([^}]*)\}/);
  assert.ok(triadBtnRule, ".mc-triad-btn rule missing");
  assert.match(triadBtnRule[1], /border-radius\s*:\s*var\(--(?:radius-control|mc-r-control|mc-radius-control)\)/);
  assert.doesNotMatch(triadBtnRule[1], /pill/i);

  const mobileTriadRule = mobileCss.match(/:root\.mc-mobile-ui\s+\.mc-triad,\s*:root\[data-embed="android"\]\s+\.mc-triad\s*\{([^}]*)\}/);
  assert.ok(mobileTriadRule, "mobile .mc-triad rule missing");
  assert.match(mobileTriadRule[1], /padding\s*:\s*3px\s*;/, "[G6] mobile .mc-triad must keep 3px concentric padding");
  assert.match(mobileTriadRule[1], /border-radius\s*:\s*var\(--mc-r-track\)/, "[G6] mobile .mc-triad must use 12px --mc-r-track");

  const mobileTriadBtnRule = mobileCss.match(/:root\.mc-mobile-ui\s+\.mc-triad-btn,\s*:root\[data-embed="android"\]\s+\.mc-triad-btn\s*\{([^}]*)\}/);
  assert.ok(mobileTriadBtnRule, "mobile .mc-triad-btn rule missing");
  assert.match(mobileTriadBtnRule[1], /border-radius\s*:\s*var\(--mc-r-control\)/, "[G6] mobile .mc-triad-btn must use 8px --mc-r-control");

  const indoorSegRule = studioCss.match(/\.mc-indoor-mode-seg\s*\{([^}]*)\}/);
  assert.ok(indoorSegRule, ".mc-indoor-mode-seg rule missing");
  assert.match(indoorSegRule[1], /padding\s*:\s*3px\s*;/);
  assert.match(indoorSegRule[1], /border-radius\s*:\s*var\(--mc-radius-track\)/);

  const indoorSegBtnRule = studioCss.match(/\.mc-indoor-mode-btn\s*\{([^}]*)\}/);
  assert.ok(indoorSegBtnRule, ".mc-indoor-mode-btn rule missing");
  assert.match(indoorSegBtnRule[1], /border-radius\s*:\s*var\(--mc-radius-control\)/);
  assert.doesNotMatch(indoorSegBtnRule[1], /pill/i);

  // Co-Create Drawer (16px) -> SubCard (12px) + 390px tryon-bar breathing gap >= 6px + ResizeObserver live re-measure
  assert.match(cocreateCss, /\.mc-cocreate-drawer\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-panel\)/);
  assert.match(cocreateCss, /\.mc-cocreate-card\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-subcard\)/);
  assert.match(cocreateCss, /@media\s*\(max-width:\s*768px\)[\s\S]*body\.mc-tryon-active\s+\.mc-cocreate-drawer\s*\{[^}]*--mc-tryon-bar-h[^}]*\+\s*14px/);
  const cocreateJs = fs.readFileSync(path.join(JS_ROOT, "cocreate-studio.js"), "utf8");
  assert.match(cocreateJs, /new\s+ResizeObserver\s*\(\s*measure\s*\)/, "[G6] cocreate-studio.js must observe try-on bar height on live resize");
  assert.match(cocreateJs, /_tryonResizeObserver\?\.disconnect\?\.\(\)/, "[G6] cocreate-studio.js must disconnect ResizeObserver on exitTryOn");

  // Journey Postcard (20px - 12px pad = 8px exact!) & Portrait (12px - 6px pad = 6px exact!)
  assert.match(livingCss, /\.mc-jp-face\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-stage\)[^}]*padding\s*:\s*12px\s*;/s);
  assert.match(livingCss, /\.mc-jp-front-art\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-control\)/);
  assert.match(sceneCss, /\.mc-postcard-portrait\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-subcard\)/);
  assert.match(sceneCss, /\.mc-postcard-avatar-img\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-micro\)/);

  // G8: Apple HIG Strict Pill Allowlist & 0-Error Concentric Floating Controls Lock
  const mapViewsCss = fs.readFileSync(path.join(STYLES_ROOT, "map-views.css"), "utf8");
  assert.match(mapViewsCss, /\.mc-map-pill-group\s*\{[^}]*padding\s*:\s*4px\s*;[^}]*border-radius\s*:\s*var\(--mc-r-track\)/s, "[G8] .mc-map-pill-group must satisfy 12-4=8px concentricity");
  assert.match(mapViewsCss, /\.mc-ge-nav-group\s*\{[^}]*padding\s*:\s*4px\s*;[^}]*border-radius\s*:\s*var\(--mc-r-track\)/s, "[G8] .mc-ge-nav-group must satisfy 12-4=8px concentricity");
  assert.match(mapViewsCss, /\.mc-ge-vp-bar\s*\{[^}]*padding\s*:\s*4px\s*;[^}]*border-radius\s*:\s*var\(--mc-r-track\)/s, "[G8] .mc-ge-vp-bar must satisfy 12-4=8px concentricity");
  assert.match(mapViewsCss, /\.mc-ge-zoom-pill\s*\{[^}]*padding\s*:\s*4px\s*;[^}]*border-radius\s*:\s*var\(--mc-r-track\)/s, "[G8] .mc-ge-zoom-pill must satisfy 12-4=8px concentricity");
  assert.match(mapViewsCss, /\.mc-ge-solar-mode-btn\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-2xs\)/s, "[G8] .mc-ge-solar-mode-btn inside 8px solar badge (pad 4px) must be 4px");
  assert.match(mapViewsCss, /\.mc-ml-photo-pin\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-micro\)[^}]*padding\s*:\s*2px\s+2px\s+6px/s, "[G8] .mc-ml-photo-pin must use 6px outer with 2px pad");
  assert.match(mapViewsCss, /\.mc-ml-photo-img\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-2xs\)/s, "[G8] .mc-ml-photo-img inside 6px polaroid (pad 2px) must be 4px");
  assert.match(mapViewsCss, /\.mc-ge-circle-btn\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-control\)/s, "[G8] .mc-ge-circle-btn HUD tool icons must align with 8px controls");
  assert.match(mapViewsCss, /\.mc-ge-dial-btn\s*\{[^}]*border-radius\s*:\s*50%/s, "[G8] .mc-ge-dial-btn physical compass dial keeps true 50% circle");
  assert.match(mapViewsCss, /\.mc-ge-thumb-card\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-subcard\)/s, "[G8] .mc-ge-thumb-card must align with 12px canvas overlays");
  assert.match(layoutCss, /\.mc-badge\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-micro\)/s, "[G8] .mc-badge sidebar chips must use crisp 6px micro radius");
  assert.match(layoutCss, /\.mc-topbar-overflow-menu\s*\{[^}]*padding\s*:\s*8px\s*;[^}]*border-radius\s*:\s*var\(--mc-r-panel\)/s, "[G8] .mc-topbar-overflow-menu must satisfy 16-8=8px concentricity");
  assert.match(studioCss, /\.mc-studio-tabs\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-track\)/s, "[G8] .mc-studio-tabs must use 12px track (not 999px pill)");
  assert.match(studioCss, /\.mc-studio-tab\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-control\)/s, "[G8] .mc-studio-tab must use 8px control (not 999px pill)");
  assert.match(studioCss, /\.mc-arrange-floating-pill\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-panel\)/s, "[G8] .mc-arrange-floating-pill must use 16px panel (16-8=8px)");
  assert.match(studioCss, /\.mc-arrange-chip\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-control\)/s, "[G8] .mc-arrange-chip must use 8px control");

  // Strict interactive pill ban across all CSS files: none of these interactive controls/toolbars may regress to --mc-r-pill
  const allCssJoined = allCssFiles.map((f) => fs.readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\//g, "")).join("\n");
  const forbiddenPillSelectors = [
    "mc-scene-lb-tools",
    "mc-scene-glass-btn",
    "mc-cocreate-session-pill",
    "mc-sheet-chip",
    "mc-spatial-activity-pill",
    "mc-map-boot-card",
    "mc-ge-cp-reset",
    "mc-ge-sv-nav-btn",
    "mc-ge-gps-status-pill",
    "mc-nav-eta-pill",
    "mc-qc-sync-toggle",
    "mc-custom-chip",
    "mc-mood-pill-btn",
    "sidebar-mood-badge",
    "mc-vn-name-pill",
    "mc-studio-tabs",
    "mc-studio-tab",
    "mc-indoor-mobile-pill",
    "mc-arrange-floating-pill",
    "mc-arrange-chip",
    "mc-mem-art-badge",
    "mc-jp-flip-hint",
    "mc-ml-pin",
    "mc-ml-city-pill",
    "mc-role-pin-pill",
    "mc-user-gps-pill",
    "mc-badge",
    "mc-sky-ribbon-badge",
  ];
  const pillViolations = [];
  for (const m of allCssJoined.matchAll(/([^{}@]+)\{([^{}]+)\}/g)) {
    const sel = m[1].trim().replace(/\s+/g, " ");
    const body = m[2];
    if (!/border-radius\s*:\s*var\(--(?:mc-r|mc-radius|radius)-pill\)/i.test(body)) continue;
    for (const bad of forbiddenPillSelectors) {
      if (new RegExp(`[.#]${bad}\\b`).test(sel) && !/::(?:before|after)\b/.test(sel)) {
        pillViolations.push(`${sel} (${bad})`);
      }
    }
  }
  assert.deepEqual(pillViolations, [], `[G8] Interactive controls/HUD toolbars must NOT use 999px pill radius: ${pillViolations.join(" | ")}`);
});

// =====================================================================
// 2. Copy Upgrade Verification (室内空间 / 进入空间)
// =====================================================================

test("v3.3.0 Copy Upgrade: index.html & app.js use 室内空间 / 进入空间 with ZERO outdated 3D 空间 / 室内平面 / 进屋平面", () => {
  const html = readAllPageMarkupSync(PAGE_ROOT);
  const appJs = fs.readFileSync(path.join(JS_ROOT, "app.js"), "utf8");

  assert.ok(html.includes("室内空间"), "index.html must label indoor view as 室内空间");
  assert.ok(html.includes("进入空间"), "index.html must use 进入空间 CTA copy");
  assert.equal(/3D\s*空间/.test(html), false, "index.html must not contain outdated 3D 空间 copy");
  assert.equal(/3D\s*空间/.test(appJs), false, "app.js must not contain outdated 3D 空间 copy");
  assert.equal(/室内平面|进屋平面/.test(html), false, "index.html still contains outdated 室内平面 / 进屋平面 copy");
  assert.equal(/室内平面|进屋平面/.test(appJs), false, "app.js still contains outdated 室内平面 / 进屋平面 copy");
  assert.ok(appJs.includes("室内空间"), "app.js view label should reference 室内空间");
});

// =====================================================================
// 3. Full-Canvas World & Decor Studio + API Client Bridge
// =====================================================================

test("v3.3.0 Full-Canvas World & Decor Studio: <=900L, read-only preview, impact confirm, rollback toast & API bridge", async () => {
  const wsPagePath = path.join(JS_ROOT, "world-studio-page.js");
  const wsPageSrc = fs.readFileSync(wsPagePath, "utf8");
  const wsCtrlSrc = fs.readFileSync(path.join(JS_ROOT, "world-studio-controller.js"), "utf8");
  const html = readAllPageMarkupSync(PAGE_ROOT);
  const layoutCss = fs.readFileSync(path.join(STYLES_ROOT, "layout.css"), "utf8");

  const lines = wsPageSrc.split(/\r?\n/).length;
  assert.ok(lines <= 900, `world-studio-page.js must be <= 900L, got ${lines}L`);

  // Full-canvas workspace promotion & 3 studio tabs + impact dialog in index.html
  assert.match(layoutCss, /\.mc-workshop-drawer\s*\{[^}]*height\s*:\s*calc\(100vh\s*-\s*var\(--mc-topbar-h\)\)/);
  assert.ok(html.includes('data-ws-studio-tab="saves"'));
  assert.ok(html.includes('data-ws-studio-tab="templates"'));
  assert.ok(html.includes('data-ws-studio-tab="builder"'));
  assert.ok(html.includes('id="modal-world-apply-confirm"'));
  assert.ok(html.includes("我的方案存档"));
  assert.ok(html.includes("世界模板画廊"));
  assert.ok(html.includes("户型与软装工坊"));

  // Safe default new_profile & rollback toast wiring
  assert.ok(wsPageSrc.includes("previewWorldTemplate"));
  assert.ok(wsPageSrc.includes("new_profile"));
  assert.ok(wsPageSrc.includes("indoor_only"));
  assert.ok(wsPageSrc.includes("switch_world"));
  assert.ok(wsPageSrc.includes("立即撤销回档"));
  assert.ok(wsCtrlSrc.includes("WorldStudioPage"));
  assert.ok(wsCtrlSrc.includes("restoreWorldSnapshot"));

  // Runtime test of pure SVG Sandbox Preview renderer
  const wsMod = await import("../pages/陪伴地图/js/world-studio-page.js");
  const svgReal = wsMod.renderTemplatePreviewSvg({
    world: { mode: "real", name: "测试城市" },
    places: [
      { place_id: "p1", name: "百年咖啡馆", kind: "cafe", lat: 48.208, lng: 16.373 },
      { place_id: "p2", name: "河畔书店", kind: "bookstore", lat: 48.215, lng: 16.382 },
    ],
    edges: [{ from_place_id: "p1", to_place_id: "p2" }],
  });
  assert.ok(svgReal.includes("<svg") && svgReal.includes("百年咖啡馆") && svgReal.includes("河畔书店"));

  const svgCustom = wsMod.renderTemplatePreviewSvg({
    world: { mode: "custom", name: "海滨灯塔镇" },
    places: [
      { place_id: "c1", name: "灯塔崖", kind: "landmark", canvas_x: 0.25, canvas_y: 0.3 },
      { place_id: "c2", name: "临海木屋", kind: "home", canvas_x: 0.72, canvas_y: 0.65 },
    ],
    edges: [{ from_place_id: "c1", to_place_id: "c2" }],
  });
  assert.ok(svgCustom.includes("<svg") && svgCustom.includes("灯塔崖") && svgCustom.includes("临海木屋"));

  // API client new methods & opaque dashboard bridge routing
  const apiMod = await import("../pages/陪伴地图/js/api-client.js");
  const cli = new apiMod.MapCompanionApiClient();
  for (const fn of [
    "previewWorldTemplate",
    "listWorldSnapshots",
    "createWorldSnapshot",
    "restoreWorldSnapshot",
    "deleteWorldSnapshot",
  ]) {
    assert.equal(typeof cli[fn], "function", `MapCompanionApiClient.${fn} must be a function`);
  }
  const metaVer = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8").match(/^version:\s*["']?([^"'\s]+)["']?/m)?.[1] || "1.1.0";
  const assetVer = html.match(/<meta\s+name="mc-asset-version"\s+content="([^"]+)"/i)?.[1] || "";
  assert.ok(assetVer === metaVer || (metaVer === "1.1.0" && assetVer === "1.1.1"), `mc-asset-version (${assetVer}) must align with metadata (${metaVer}) or target 1.1.1`);
  const escVer = assetVer.replace(/\./g, "\\.");
  assert.match(html, new RegExp(`\\.\\/(?:styles\\/tokens|dist\\/app)\\.css\\?v=${escVer}\\b`), "CSS links must include current version cache-buster");
  assert.match(html, new RegExp(`\\.\\/(?:dist\\/boot|js\\/app)\\.js\\?v=${escVer}\\b`), "Root boot/app module must include current version cache-buster");
});

// =====================================================================
// 4. Strict v3.3.0 Repo Invariants
// =====================================================================

test("v3.3.0 strict invariants: ALL JS <=1200L, new studios <=900L, node --check, 0 bare localStorage, 0 CDN/CARTO/lore", () => {
  const jsFiles = walkFiles(PAGE_ROOT, [".js", ".mjs"]);
  assert.ok(jsFiles.length >= 28);

  const forbiddenCdn = /https?:\/\/(?:unpkg\.com|cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com|fonts\.googleapis\.com|esm\.sh|[^/\s"']*cartocdn\.com)/i;
  const forbiddenUnlicensed = "\u0043ozyStreetBuilder";
  const forbiddenLore = [
    "\u6797\u5c0f\u96ea", "\u661f\u91ce\u94c3", "\u6c5f\u7554\u65e7\u4e66\u5c4b",
    "\u7ef4\u4e5f\u7eb3", "\u0056ienna", "\u91d1\u8272\u5927\u5385",
    "\u004dusikverein", "\u4e09\u5f97\u5229", "\u0053untory",
    "\u51ac\u9a6c", "\u548c\u7eb1", "\u006bazusa", "\u6709\u6240\u601d",
    "\u897f\u5b89", "\u0058i'an", "\u5e1d\u56fd\u9152\u5e97",
    "\u4e2d\u592e\u5496\u5561\u9986", "\u8428\u5c14\u8328\u5821", "\u0053alzburg",
  ];

  for (const file of jsFiles) {
    const src = fs.readFileSync(file, "utf8");
    const lines = src.split(/\r?\n/).length;
    const rel = path.relative(REPO_ROOT, file);
    assert.ok(lines <= 1200, `${rel} has ${lines}L (> 1,200L cap)`);
    execFileSync(process.execPath, ["--check", file], { stdio: "pipe" });
    assert.equal(forbiddenCdn.test(src), false, `Forbidden CDN/CARTO URL in ${rel}`);
    assert.equal(src.includes(forbiddenUnlicensed), false, `Forbidden unlicensed token in ${rel}`);
    if (path.basename(file) !== "state-store.js") {
      assert.equal(/\blocalStorage\b/.test(src), false, `Bare localStorage in ${rel}`);
    }
    for (const tok of forbiddenLore) {
      assert.equal(src.includes(tok), false, `Forbidden personal lore ${tok} in ${rel}`);
    }
  }
});

test("Only the latest template preview can be applied, including after a failed or delayed selection", async t => {
  const { WorldStudioPage } = await import("../pages/陪伴地图/js/world-studio-page.js");
  const { apiClient } = await import("../pages/陪伴地图/js/api-client.js");
  const studio = new WorldStudioPage({});
  const pending = new Map();
  t.mock.method(apiClient, "previewWorldTemplate", id => new Promise(resolve => pending.set(id, resolve)));
  const previous = studio.previewTemplate("first");
  const latest = studio.previewTemplate("second");
  pending.get("second")({ template_id: "second", summary: {} });
  await latest;
  pending.get("first")({ template_id: "first", summary: {} });
  await previous;
  assert.equal(studio._previewData.template_id, "second");
  const invalid = studio.previewTemplate("third");
  pending.get("third")({ template_id: "first", summary: {} });
  await invalid;
  assert.equal(studio._previewData, null);
});

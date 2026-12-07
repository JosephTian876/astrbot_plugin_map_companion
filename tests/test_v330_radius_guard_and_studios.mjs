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
      if (ent.name === "vendor" || ent.name === "node_modules") continue;
      out.push(...walkFiles(full, exts));
    } else if (exts.some((ext) => ent.name.endsWith(ext))) {
      out.push(full);
    }
  }
  return out;
}

// =====================================================================
// 1. Automated CSS Border-Radius Token & Scope Guard (NEVER Regress!)
// =====================================================================

test("v3.3.0 CSS Border-Radius Token & Scope Guard: 0 raw px, 0 out-of-:root --mc-radius-*, exact 3-tier concentric geometry", () => {
  const tokensCss = fs.readFileSync(path.join(STYLES_ROOT, "tokens.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_ROOT, "layout.css"), "utf8");
  const studioCss = fs.readFileSync(path.join(STYLES_ROOT, "world-studio.css"), "utf8");

  // 1a. Verify :root defines canonical 3-tier concentric radius tokens & hoists all --mc-radius-* aliases
  const rootMatch = tokensCss.match(/:root\s*\{([\s\S]*?)\}/);
  assert.ok(rootMatch, "tokens.css must define :root block");
  const rootBody = rootMatch[1];
  assert.match(rootBody, /--mc-r-control\s*:\s*10px\s*;/, ":root must define --mc-r-control: 10px");
  assert.match(rootBody, /--mc-r-track\s*:\s*13px\s*;/, ":root must define --mc-r-track: 13px");
  assert.match(rootBody, /--mc-r-panel\s*:\s*14px\s*;/, ":root must define --mc-r-panel: 14px");
  assert.match(rootBody, /--mc-r-pill\s*:\s*999px\s*;/, ":root must define --mc-r-pill: 999px");
  for (const alias of ["--mc-radius-control", "--mc-radius-track", "--mc-radius-panel", "--mc-radius-pill", "--mc-radius-sm", "--mc-radius-md", "--mc-radius-lg"]) {
    assert.ok(rootBody.includes(`${alias}:`), `:root in tokens.css must hoist ${alias}`);
  }

  // 1b. Scan ALL CSS files in styles/ & css/: ZERO standalone raw px border-radius, ZERO px even in fallbacks
  //     inside owned core CSS (tokens.css / layout.css / expansion-tuner.css), & ZERO --mc-radius-* outside :root
  const strictCoreCss = new Set(["tokens.css", "layout.css", "expansion-tuner.css"]);
  const allCssFiles = walkFiles(PAGE_ROOT, [".css"]);
  assert.ok(allCssFiles.length >= 4);
  for (const file of allCssFiles) {
    const raw = fs.readFileSync(file, "utf8");
    const rel = path.relative(REPO_ROOT, file);
    const base = path.basename(file);
    const noComments = raw.replace(/\/\*[\s\S]*?\*\//g, "");

    const rawPxHits = [];
    for (const m of noComments.matchAll(/border(?:-(?:top|bottom)-(?:left|right))?-radius\s*:\s*([^;{}]+);/gi)) {
      const val = m[1];
      if (strictCoreCss.has(base)) {
        if (/\b\d+(?:\.\d+)?px\b/i.test(val)) rawPxHits.push(m[0].trim());
      } else if (!val.includes("var(") && /\b[1-9]\d*(?:\.\d+)?px\b/i.test(val)) {
        rawPxHits.push(m[0].trim());
      }
    }
    assert.deepEqual(rawPxHits, [], `Raw px border-radius forbidden in ${rel}: ${rawPxHits.join(" | ")}`);

    // Check --mc-radius-* scope leak (MUST ONLY be defined in :root!)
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
          if (/--mc-radius-[a-z0-9-]+\s*:/i.test(buf) && !/^:root\b/.test(curSel)) {
            outOfRootDefs.push(curSel);
          }
          buf = "";
        }
      } else {
        buf += ch;
      }
    }
    assert.deepEqual(outOfRootDefs, [], `Out-of-:root --mc-radius-* scope leak in ${rel}: ${outOfRootDefs.join(", ")}`);
  }

  // 1c. Global header & indoor header concentric consistency (13px track + 3px pad -> 10px controls; NO pill 999px on controls!)
  const triadRule = layoutCss.match(/\.mc-triad\s*\{([^}]*)\}/);
  assert.ok(triadRule, ".mc-triad rule missing");
  assert.match(triadRule[1], /padding\s*:\s*3px\s*;/);
  assert.match(triadRule[1], /border-radius\s*:\s*var\(--(?:radius-track|mc-r-track|mc-radius-track)\)/);

  const triadBtnRule = layoutCss.match(/\.mc-triad-btn\s*\{([^}]*)\}/);
  assert.ok(triadBtnRule, ".mc-triad-btn rule missing");
  assert.match(triadBtnRule[1], /border-radius\s*:\s*var\(--(?:radius-control|mc-r-control|mc-radius-control)\)/);
  assert.doesNotMatch(triadBtnRule[1], /pill/i);

  const indoorSegRule = studioCss.match(/\.mc-indoor-mode-seg\s*\{([^}]*)\}/);
  assert.ok(indoorSegRule, ".mc-indoor-mode-seg rule missing");
  assert.match(indoorSegRule[1], /padding\s*:\s*3px\s*;/);
  assert.match(indoorSegRule[1], /border-radius\s*:\s*var\(--mc-radius-track\)/);

  const indoorSegBtnRule = studioCss.match(/\.mc-indoor-mode-btn\s*\{([^}]*)\}/);
  assert.ok(indoorSegBtnRule, ".mc-indoor-mode-btn rule missing");
  assert.match(indoorSegBtnRule[1], /border-radius\s*:\s*var\(--mc-radius-control\)/);
  assert.doesNotMatch(indoorSegBtnRule[1], /pill/i);
});

// =====================================================================
// 2. Copy Upgrade Verification (室内空间 / 进入空间)
// =====================================================================

test("v3.3.0 Copy Upgrade: index.html & app.js use 室内空间 / 进入空间 with ZERO outdated 3D 空间 / 室内平面 / 进屋平面", () => {
  const html = fs.readFileSync(path.join(PAGE_ROOT, "index.html"), "utf8");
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
  const html = fs.readFileSync(path.join(PAGE_ROOT, "index.html"), "utf8");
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
  assert.match(html, /\.\/styles\/tokens\.css\?v=1\.0\.0-beta\.1\b/, "CSS links must include current version cache-buster");
  assert.match(html, /\.\/js\/app\.js\?v=1\.0\.0-beta\.1\b/, "Root app.js module must include current version cache-buster");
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

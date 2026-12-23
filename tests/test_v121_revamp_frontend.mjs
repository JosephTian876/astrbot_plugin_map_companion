import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { parseMapDeepLink } from "../pages/陪伴地图/js/ecosystem-nav-helpers.js";
import { resolveSettingByConfigPath, LOCAL_REGISTRY_SCHEMA_KEYS } from "../pages/陪伴地图/js/settings-schema-catalog.js";
import { SETTINGS_SEARCH_REGISTRY } from "../pages/陪伴地图/js/global-search-index.js";
import { readAllPageMarkupSync } from "./_markup_helper.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const DIST_DIR = path.join(PAGE_DIR, "dist");

test("#6 Subtractive Aesthetics: desktop sidebar has 2 core warm cards + slide-out tools drawer preserving all legacy DOM IDs", () => {
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const sidebarMatch = html.match(/<aside class="mc-sidebar" id="desktop-sidebar"[\s\S]*?<\/aside>/);
  assert.ok(sidebarMatch, "Missing #desktop-sidebar");
  const sidebarHtml = sidebarMatch[0];
  const cardSections = sidebarHtml.match(/<section class="mc-card\b/g) || [];
  assert.equal(cardSections.length, 2, `Desktop sidebar should have exactly 2 core warm cards (found ${cardSections.length})`);
  assert.ok(sidebarHtml.includes('id="sidebar-role-card"'), "Card 1 #sidebar-role-card required");
  assert.ok(sidebarHtml.includes('id="sidebar-footprints-card"'), "Card 2 #sidebar-footprints-card required");
  assert.ok(sidebarHtml.includes('id="sidebar-window-strip"'), "#1 Atmospheric window micro-interaction strip required");
  assert.ok(sidebarHtml.includes('id="sidebar-story-arc-strip"'), "#5 Story arc strip required");
  assert.ok(sidebarHtml.includes('id="sidebar-resonance-chip"'), "#3 Dual-city resonance chip required");
  assert.ok(sidebarHtml.includes('id="sidebar-step-fog-strip"'), "#2 Step fog progress strip required");
  assert.ok(sidebarHtml.includes('id="sidebar-legacy-claim-banner"'), "M3 Legacy footprint claim banner required");
  assert.ok(sidebarHtml.includes('id="sidebar-postcard-strip"'), "#4 Postcard mini-strip required");

  // Slide-out tools drawer cleanly tucks advanced GIS cards while keeping every legacy DOM ID intact
  const drawerMatch = html.match(/<aside class="mc-tools-drawer" id="sidebar-tools-drawer"[\s\S]*?<\/aside>/);
  assert.ok(drawerMatch, "Missing #sidebar-tools-drawer");
  const drawerHtml = drawerMatch[0];
  assert.ok(drawerHtml.includes("inert") && drawerHtml.includes('aria-hidden="true"'), "Tools drawer must start collapsed/inert");
  for (const legacyId of [
    "sidebar-user-live-card",
    "sidebar-schedule-route-card",
    "sidebar-realism-desc",
    "sidebar-photo-strip",
    "sidebar-memory-list",
  ]) {
    assert.ok(drawerHtml.includes(`id="${legacyId}"`), `Legacy DOM ID #${legacyId} must remain intact inside tools drawer`);
  }
});

test("?config_path=autonomy.scene_auto_decision_gate resolves locally & ?view=window maps to light-first scene", () => {
  assert.equal(LOCAL_REGISTRY_SCHEMA_KEYS["setting:scene_auto_decision_gate"], "autonomy.scene_auto_decision_gate");
  const resolved = resolveSettingByConfigPath("autonomy.scene_auto_decision_gate", SETTINGS_SEARCH_REGISTRY, []);
  assert.ok(resolved, "autonomy.scene_auto_decision_gate must resolve");
  assert.equal(resolved.kind, "local");
  assert.equal(resolved.targetId, "settings-scene-auto-decision-gate");

  const allMarkup = readAllPageMarkupSync(PAGE_DIR);
  assert.ok(allMarkup.includes('id="settings-scene-auto-decision-gate"'), "Settings modal must render #settings-scene-auto-decision-gate");
  assert.ok(allMarkup.includes('id="settings-scene-auto-status"'), "Settings modal must render M5 #settings-scene-auto-status");
  assert.ok(allMarkup.includes('id="scene-window-micro-bar"'), "Scene view must render #1 #scene-window-micro-bar");
  assert.ok(allMarkup.includes('id="scene-auto-art-status-pill"'), "Scene view must render M5 #scene-auto-art-status-pill");
  assert.ok(allMarkup.includes('id="scene-story-arc-pill"'), "Scene view must render #5 #scene-story-arc-pill");

  const dl = parseMapDeepLink({ search: "?view=window" });
  assert.equal(dl.hasTarget, true);
  assert.equal(dl.view, "scene");

  const dlCfg = parseMapDeepLink({ search: "?config_path=autonomy.scene_auto_decision_gate" });
  assert.equal(dlCfg.hasTarget, true);
  assert.equal(dlCfg.configPath, "autonomy.scene_auto_decision_gate");
});

test("New revamp assets pass strict red-line hygiene: 0 #hex, 0 raw px border-radius, 0 !important, 0 bare localStorage, dist budgets", () => {
  const livingJs = fs.readFileSync(path.join(JS_DIR, "living-window-panel.js"), "utf8");
  const lines = livingJs.split(/\r?\n/).length;
  assert.ok(lines <= 1200, `living-window-panel.js must be <=1200L (got ${lines})`);
  const jsNoComments = livingJs.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
  assert.equal(/\blocalStorage\b/.test(jsNoComments), false, "living-window-panel.js must have 0 bare localStorage");
  assert.deepEqual(jsNoComments.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "living-window-panel.js must have 0 #hex");
  execFileSync(process.execPath, ["--check", path.join(JS_DIR, "living-window-panel.js")], { stdio: "pipe" });

  const livingCss = fs.readFileSync(path.join(STYLES_DIR, "living-revamp.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  assert.deepEqual(livingCss.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "living-revamp.css must have 0 #hex");
  assert.deepEqual(livingCss.match(/border-radius\s*:\s*\d+px/gi) || [], [], "living-revamp.css must have 0 raw px border-radius");
  assert.equal(livingCss.includes("!important"), false, "living-revamp.css must use 0 !important");
  assert.ok(livingCss.includes("@layer hud"), "living-revamp.css must reside in @layer hud");

  const manifest = JSON.parse(fs.readFileSync(path.join(DIST_DIR, "bundle-manifest.json"), "utf8"));
  assert.equal(manifest.format, "esm");
  assert.equal(manifest.splitting, true);
  assert.ok(manifest.cold_start_request_count <= 10, `cold_start_request_count=${manifest.cold_start_request_count}`);
  assert.ok(manifest.boot_shell_gzip_bytes <= 61440, `boot_shell_gzip_bytes=${manifest.boot_shell_gzip_bytes}`);

  const appCss = fs.readFileSync(path.join(DIST_DIR, "app.css"), "utf8");
  assert.ok(appCss.includes("@layer reset,tokens,base,hud,themes,overrides"), "dist/app.css must preserve W3C @layer order");
  const impCount = (appCss.match(/!important/g) || []).length;
  assert.ok(impCount <= 48, `dist/app.css !important count ${impCount} exceeds 48`);
});

test("Every apiClient.* call across pages/陪伴地图/js/*.js resolves to a defined method/getter & postcard strip renders without error", async () => {
  const apiSrc = fs.readFileSync(path.join(JS_DIR, "api-client.js"), "utf8");
  const defined = new Set();
  for (const m of apiSrc.matchAll(/^\s*(?:async\s+)?(?:get\s+|set\s+)?([A-Za-z0-9_]+)\s*\(/gm)) defined.add(m[1]);
  for (const m of apiSrc.matchAll(/this\.([A-Za-z0-9_]+)\s*=/g)) defined.add(m[1]);

  const missing = [];
  for (const file of fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"))) {
    const src = fs.readFileSync(path.join(JS_DIR, file), "utf8");
    const lines = src.split(/\r?\n/);
    lines.forEach((line, idx) => {
      for (const m of line.matchAll(/\bapiClient\.([A-Za-z0-9_]+)/g)) {
        if (!defined.has(m[1])) missing.push(`${file}:${idx + 1} apiClient.${m[1]}`);
      }
    });
  }
  assert.deepEqual(missing, [], `Undefined apiClient members referenced: ${missing.join(", ")}`);

  const { LivingWindowController } = await import("../pages/陪伴地图/js/living-window-panel.js");
  const ctrl = new LivingWindowController({});
  const hostEl = {
    hidden: true,
    innerHTML: "",
    querySelectorAll() {
      return [];
    },
  };
  ctrl._paintPostcardMiniStrip(
    hostEl,
    [
      {
        postcard_id: "album:alb_1",
        place_name: "维也纳公寓",
        caption: "维也纳公寓 · 雾 2°C",
        image_url: "./api/scene/art/art_1?v=abc",
        postmark_date: "2026-12-16",
      },
      {
        postcard_id: "pin:pin_2",
        place_name: "金色大厅",
        caption: "排练后",
        image_url: "/api/photos/image/ph_2?v=def",
        postmark_date: "2026-12-15",
      },
      {
        postcard_id: "ext:3",
        place_name: "外部图",
        caption: "外链",
        image_url: "https://example.invalid/postcard.jpg",
        postmark_date: "2026-12-14",
      },
    ],
    []
  );
  assert.equal(hostEl.hidden, false);
  assert.ok(hostEl.innerHTML.includes("./api/scene/art/art_1?v=abc"), "Relative ./api postcard URL must render");
  assert.ok(hostEl.innerHTML.includes("./api/photos/image/ph_2?v=def"), "Root-relative /api postcard URL must render");
  assert.ok(hostEl.innerHTML.includes("https://example.invalid/postcard.jpg"), "Absolute https postcard URL must pass through unchanged");
});

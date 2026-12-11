import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { fileURLToPath, pathToFileURL } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

const toUrl = (rel) => pathToFileURL(path.join(JS_DIR, rel)).href;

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

console.log("=== Map Companion v2.4.2 Opt-In Auto Scene Art & Ctrl+K Coverage Suite ===\n");

const {
  SETTINGS_SEARCH_REGISTRY,
  buildAllSixLayerItems,
  searchSixLayerItems,
} = await import(toUrl("global-search-index.js"));
const { store } = await import(toUrl("state-store.js"));

const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
const rawSchema = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, "_conf_schema.json"), "utf8"));
const schema = Object.fromEntries(
  Object.entries(rawSchema).flatMap(([k, v]) =>
    v && v.type === "object" && v.items && typeof v.items === "object"
      ? Object.entries(v.items)
      : [[k, v]]
  )
);
const metadata = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8");

test("v2.4.2 schema & metadata expose opt-in scene_auto_generate settings with safe defaults", () => {
  const vm = metadata.match(/^version:\s*"?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?"?\s*$/m);
  assert.ok(vm, "metadata.yaml must declare semantic version");
  const verNum = Number(vm[1]) * 10000 + Number(vm[2]) * 100 + Number(vm[3]);
  assert.ok(verNum >= 10000, `metadata.yaml must be version >= 1.0.0, got ${vm[0]}`);
  assert.equal(schema.scene_auto_generate?.default, false, "scene_auto_generate must default to false");
  assert.equal(schema.scene_auto_generate?.type, "bool");
  assert.ok(schema.scene_auto_generate?.description?.includes("自动绘制此刻场景"));

  assert.equal(schema.scene_auto_generate_cooldown_minutes?.default, 30);
  assert.equal(schema.scene_auto_generate_cooldown_minutes?.type, "int");
  assert.ok(schema.scene_auto_generate_cooldown_minutes?.description?.includes("自动绘景最短间隔"));

  assert.equal(schema.scene_auto_generate_daily_limit?.default, 8);
  assert.equal(schema.scene_auto_generate_daily_limit?.type, "int");
  assert.ok(schema.scene_auto_generate_daily_limit?.description?.includes("每日自动绘景上限"));
});

test("Settings modal wires all 3 opt-in auto scene art controls with bounds & 100% Ctrl+K coverage", () => {
  const startIdx = html.indexOf('id="modal-settings"');
  const endIdx = html.indexOf('id="modal-preview-gate"');
  assert.ok(startIdx > 0 && endIdx > startIdx);
  const settingsHtml = html.slice(startIdx, endIdx);

  assert.ok(settingsHtml.includes('id="settings-auto-scene-art"'));
  assert.ok(settingsHtml.includes('id="settings-scene-auto-cooldown"'));
  assert.ok(settingsHtml.includes('min="5"') && settingsHtml.includes('max="720"'));
  assert.ok(settingsHtml.includes('id="settings-scene-auto-daily-limit"'));
  assert.ok(settingsHtml.includes('min="1"') && settingsHtml.includes('max="50"'));

  const targetIds = new Set(SETTINGS_SEARCH_REGISTRY.map((s) => s.targetId));
  assert.ok(targetIds.has("settings-auto-scene-art"));
  assert.ok(targetIds.has("settings-scene-auto-cooldown"));
  assert.ok(targetIds.has("settings-scene-auto-daily-limit"));

  // Verify 100% Settings modal control coverage & 0 dead targets
  for (const entry of SETTINGS_SEARCH_REGISTRY) {
    assert.ok(
      settingsHtml.includes(`id="${entry.targetId}"`),
      `Dead Settings Search targetId: #${entry.targetId}`
    );
  }
  const controlRe = /<(input|select|textarea)\b[^>]*\bid="([^"]+)"[^>]*>/gi;
  let m;
  const discovered = [];
  while ((m = controlRe.exec(settingsHtml)) !== null) {
    if (/type="file"/i.test(m[0]) || /\bhidden\b/i.test(m[0])) continue;
    discovered.push(m[2]);
  }
  const missing = discovered.filter((id) => !targetIds.has(id));
  assert.deepEqual(missing, [], `Unregistered settings controls: ${missing.join(", ")}`);

  // Search queries resolve directly to all 3 controls
  const items = buildAllSixLayerItems({ world: { world_id: "w1", name: "测试" }, places: [] });
  for (const [q, expectedTarget] of [
    ["自动绘制此刻场景", "settings-auto-scene-art"],
    ["zdhzckcj", "settings-auto-scene-art"],
    ["自动绘景最短间隔", "settings-scene-auto-cooldown"],
    ["每日自动绘景上限", "settings-scene-auto-daily-limit"],
  ]) {
    const res = searchSixLayerItems(items, q);
    assert.ok(
      res.results.some((x) => x.targetId === expectedTarget),
      `Ctrl+K query '${q}' must match #${expectedTarget}`
    );
  }
});

test("Frontend JS modules pass syntax check, <= 1,200 lines, safe defaults & private-scope auto-art", () => {
  assert.equal(store.state.config.scene_auto_generate, false);
  assert.equal(store.state.config.scene_auto_generate_cooldown_minutes, 30);
  assert.equal(store.state.config.scene_auto_generate_daily_limit, 8);

  const touched = [
    "global-search-index.js",
    "state-store.js",
    "ui-panels.js",
    "settings-media-controller.js",
    "app.js",
  ];
  for (const file of touched) {
    const full = path.join(JS_DIR, file);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${file} exceeds 1,200 lines (${lines})`);
    if (file !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(src), `${file} must not use bare localStorage`);
    }
  }
  const appSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  assert.ok(appSrc.includes("auto_scene_art"), "app.js must track backend auto_scene_art jobs");
  assert.ok(appSrc.includes('scope !== "group"'), "app.js must guard auto-art to private scope");
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

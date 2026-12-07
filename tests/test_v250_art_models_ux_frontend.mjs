/**
 * Map Companion v2.5.0 Frontend Verification Suite
 * (Items #11, #12, #13, #14-Map, #15, #16, #18-Map, #19)
 */

import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import {
  QUICK_CITY_PRESETS,
  buildProviderOptionList,
  inferTimezoneFromCoords,
} from "../pages/陪伴地图/js/model-settings-panel.js";
import { normalizeCapsuleViewModel } from "../pages/陪伴地图/js/memory-capsule-modal.js";
import { BUILTIN_SKILL_SUMMARY } from "../pages/陪伴地图/js/world-welcome-card.js";
import {
  SCENE_PROMPT_MODES,
  buildSceneArtRequestPayload,
} from "../pages/陪伴地图/js/scene-custom-art-popover.js";
import {
  SETTINGS_SEARCH_REGISTRY,
  buildAllSixLayerItems,
  searchSixLayerItems,
} from "../pages/陪伴地图/js/global-search-index.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");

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
    console.error("       ", err.stack || err.message);
  }
}

console.log("=== Map Companion v2.5.0 Art, Models, Skills, GPS & Capsules Frontend Suite ===\n");

test("All JS modules pass node --check, <= 1,200 lines, 0 bare localStorage, 0 CDN, 0 CARTO, 0 personal lore", () => {
  const jsFiles = fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"));
  for (const name of jsFiles) {
    const full = path.join(JS_DIR, name);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
    const text = fs.readFileSync(full, "utf8");
    const lines = text.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${name} exceeds 1200 lines (${lines})`);
    assert.ok(!FORBIDDEN_LORE_RE.test(text), `${name} must have 0 personal lore`);
    assert.ok(!/cartocdn\.com|basemaps\.carto/i.test(text), `${name} must have 0 CARTO URLs`);
    assert.ok(!/cdn\.jsdelivr|unpkg\.com|cdnjs\.cloudflare/i.test(text), `${name} must have 0 CDN URLs`);
    if (name !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(text), `${name} must not use bare localStorage`);
    }
  }
});

test("Item #11 & #18: 3 Prompt Modes, UC, NAI Model Override, Inline LLM Selector & Actionable Warning Banner", () => {
  assert.deepEqual([...SCENE_PROMPT_MODES], ["blend_scene", "custom_priority", "raw_nai_tags"]);

  const payloadRaw = buildSceneArtRequestPayload({
    roleId: "companion",
    placeId: "p1",
    customNote: "1girl, solo, rating:explicit, nsfw, 1.2::sunset glow::",
    promptMode: "raw_nai_tags",
    negativePrompt: "lowres, bad hands",
    naiModelOverride: "nai-diffusion-5-full",
    llmProviderId: "provider_prompt_1",
    refineWithLlm: true,
  });
  assert.equal(payloadRaw.prompt_mode, "raw_nai_tags");
  assert.equal(payloadRaw.negative_prompt, "lowres, bad hands");
  assert.equal(payloadRaw.nai_model_override, "nai-diffusion-5-full");
  assert.equal(payloadRaw.llm_provider_id, "provider_prompt_1");
  assert.equal(payloadRaw.refine_prompt_with_llm, false, "raw_nai_tags must bypass LLM refinement");

  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  for (const id of [
    "scene-custom-art-warning-banner",
    "scene-custom-prompt-mode-seg",
    "btn-prompt-mode-blend",
    "btn-prompt-mode-priority",
    "btn-prompt-mode-raw-nai",
    "scene-custom-llm-provider",
    "btn-scene-llm-set-default",
    "btn-scene-llm-route-link",
    "scene-custom-negative-prompt",
    "scene-custom-nai-model",
  ]) {
    assert.ok(html.includes(`id="${id}"`), `Missing #${id} in index.html`);
  }
});

test("Item #12 & #19: Model Settings Panel, Provider Options & Live City Autocomplete Helpers", () => {
  const opts = buildProviderOptionList(
    [{ id: "p1", model: "gpt-4o-mini", label: "p1 (gpt-4o-mini)", is_default: true }],
    "跟随默认",
    "p_custom_saved"
  );
  assert.equal(opts[0].value, "");
  assert.equal(opts[1].value, "p1");
  assert.equal(opts[2].value, "p_custom_saved", "Saved provider absent from live list must still be preserved");

  assert.equal(inferTimezoneFromCoords(35.6762, 139.6503, "东京"), "Asia/Tokyo");
  assert.equal(inferTimezoneFromCoords(31.2304, 121.4737, "上海"), "Asia/Shanghai");
  assert.equal(inferTimezoneFromCoords(51.5074, -0.1278, "伦敦"), "Europe/London");
  assert.ok(QUICK_CITY_PRESETS.length >= 15);

  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  for (const id of [
    "settings-model-config-section",
    "settings-llm-scene-prompt",
    "settings-llm-world-gen",
    "settings-vision-map-analyze",
    "settings-image-backend-pref",
    "settings-nai-model-override",
    "settings-home-city-suggestions",
  ]) {
    assert.ok(html.includes(`id="${id}"`), `Missing #${id} in index.html`);
  }
});

test("Item #13 & #19: Chinese Built-In Skill, Ctrl+K 'skill' Search, Welcome Card & '7 套模板' Copy", () => {
  assert.equal(BUILTIN_SKILL_SUMMARY.name, "world-architect");
  assert.equal(BUILTIN_SKILL_SUMMARY.tools.length, 15);

  const skillMd = fs.readFileSync(path.join(REPO_ROOT, "skills", "world-architect", "SKILL.md"), "utf8");
  assert.ok(skillMd.includes("世界架构师"), "SKILL.md must be rewritten in Chinese");
  assert.ok(skillMd.includes("7 套"), "SKILL.md must reference 7 templates");
  assert.ok(!FORBIDDEN_LORE_RE.test(skillMd), "SKILL.md must have 0 personal lore");

  // Ctrl+K search for skill / 技能 / world-architect + model settings
  const index = buildAllSixLayerItems({ places: [], indoor_spaces: [], album_entries: [], memories: [] });
  for (const query of ["skill", "skills", "技能", "内置技能", "agent skill", "world-architect"]) {
    const hits = searchSixLayerItems(index, query).results || [];
    assert.ok(
      hits.some((h) => h.id === "work:builtin_skill"),
      `Ctrl+K query '${query}' must surface work:builtin_skill`
    );
  }
  for (const query of ["模型配置", "提示词模型", "NAI 模型"]) {
    const hits = searchSixLayerItems(index, query).results || [];
    assert.ok(
      hits.some((h) => h.targetId === "settings-model-config-section" || h.targetId === "settings-llm-scene-prompt" || h.targetId === "settings-nai-model-override"),
      `Ctrl+K query '${query}' must find model settings`
    );
  }
  const regIds = new Set(SETTINGS_SEARCH_REGISTRY.map((s) => s.targetId));
  for (const sid of [
    "settings-llm-scene-prompt",
    "settings-llm-world-gen",
    "settings-vision-map-analyze",
    "settings-image-backend-pref",
    "settings-nai-model-override",
  ]) {
    assert.ok(regIds.has(sid), `SETTINGS_SEARCH_REGISTRY missing ${sid}`);
  }

  // Zero stale "6 套模板" copy drift across active UI/controller files
  const wsJs = fs.readFileSync(path.join(JS_DIR, "world-studio-controller.js"), "utf8");
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.ok(!wsJs.includes("6 套"), "world-studio-controller.js must not say '6 套'");
  assert.ok(html.includes("id=\"world-welcome-card\""), "index.html missing #world-welcome-card");
  assert.ok(html.includes("id=\"modal-skill-guide\""), "index.html missing #modal-skill-guide");
});

test("Item #14-Map & #15: Clean locateUser flyTo (no 360 orbit), 6s Tile Stall Hint & Co-Present Button Active Toggle", () => {
  const appJs = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  const mgrJs = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  const hudJs = fs.readFileSync(path.join(JS_DIR, "map-google-earth-hud.js"), "utf8");
  const uiJs = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");

  // locateUser & HUD onLocateUser use clean flyTo with pitch: 48, NOT cinematicTargetOrbit
  const locMatch = appJs.match(/locateUser\s*\([^)]*\)\s*\{[\s\S]*?\n  \}/);
  assert.ok(locMatch, "locateUser() must exist in app.js");
  assert.ok(locMatch[0].includes("pitch: 48"), "locateUser() must fly cleanly at pitch: 48");
  assert.ok(!locMatch[0].includes("cinematicTargetOrbit"), "locateUser() must NOT launch continuous 360 orbit");
  assert.ok(!mgrJs.includes("onLocateUser: () => {\n        const live = store.state.user_live_context;\n        if (!live || live.lat == null || live.lng == null) return;\n        this.cinematicTargetOrbit"), "HUD onLocateUser must not orbit");

  // 12s basemap-only tile stall hint & progress ring settle timeout (upgraded in v2.6.1 from 6s)
  assert.ok(hudJs.includes("12000") && hudJs.includes("国内直连") && hudJs.includes("离线"), "HUD must include >= 12s basemap stall hint suggesting Domestic Direct or Offline Globe");

  // Dynamic primary/active toggle between #btn-sidebar-join and #btn-sidebar-observe
  assert.ok(uiJs.includes("btn-sidebar-join") && uiJs.includes("btn-sidebar-observe"));
  assert.ok(uiJs.includes("mc-btn-primary") && uiJs.includes("is-active"));
});

test("Item #16: Clickable Memory Capsules & Detail Modal ViewModel", () => {
  const vm = normalizeCapsuleViewModel(
    {
      memory_id: "mem_123",
      title: "雨夜书房长谈",
      content: "这是一段完整的未截断记忆正文内容，记录了窗外细雨和桌上的热茶。",
      source: "memory_companion",
      visibility: "private_pair",
      created_at: "2026-12-01T21:30:00Z",
      metadata: {
        geo_city: "杭州",
        geo_place_id: "p_study",
        geo_place_name: "暖光书房",
        room_name: "书房",
        emotion: "温暖",
        art_key: "art_112233445566",
      },
    },
    { places: [{ place_id: "p_study", name: "暖光书房", city: "杭州" }], album_entries: [] }
  );
  assert.equal(vm.sourceLabel, "🧠 记忆陪伴联动");
  assert.equal(vm.privacyLabel, "🔒 私密双人");
  assert.equal(vm.imageUrl, "./api/scene/art/art_112233445566");
  assert.equal(vm.canDelete, false);
  assert.equal(vm.roomName, "书房");

  const vmLocal = normalizeCapsuleViewModel({
    memory_id: "local_1",
    title: "本地封存",
    content: "本地胶囊可删除",
    source: "local",
  });
  assert.equal(vmLocal.sourceLabel, "📍 本地封存");
  assert.equal(vmLocal.canDelete, true);

  const uiJs = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  const vnJs = fs.readFileSync(path.join(JS_DIR, "vn-scene-stage.js"), "utf8");
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.ok(uiJs.includes("mc-memory-card-btn"), "ui-panels.js must render clickable button memory cards");
  assert.ok(vnJs.includes("mc-memory-card-btn"), "vn-scene-stage.js must render clickable button memory cards");
  assert.ok(html.includes('id="modal-memory-detail"'), "index.html must include #modal-memory-detail");
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

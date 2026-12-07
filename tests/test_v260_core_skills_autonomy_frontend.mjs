/**
 * Map Companion v2.6.0 Frontend Verification Suite
 * (Items #6, #7, #8, #9, #10/#12 + strict repo invariants)
 */

import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { store } from "../pages/陪伴地图/js/state-store.js";
import {
  DEFAULT_NAI_MODEL_OPTIONS,
  QUICK_CITY_PRESETS,
  resolveImageModelControlState,
} from "../pages/陪伴地图/js/model-settings-panel.js";
import {
  BUILTIN_SKILL_TOOLS,
  computeSkillToolStats,
} from "../pages/陪伴地图/js/skills-tools-controller.js";
import {
  ITINERARY_SOURCE_META,
  ITINERARY_STATUS_META,
  formatItineraryTime,
} from "../pages/陪伴地图/js/itinerary-panel.js";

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

console.log("=== Map Companion v2.6.0 Core, Settings, Skills & Autonomy Frontend Suite ===\n");

test("Strict repo invariants: ALL JS <= 1,200 lines, node --check, 0 bare localStorage, 0 raw px border-radius, 0 lore", () => {
  const jsFiles = fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"));
  for (const name of jsFiles) {
    const full = path.join(JS_DIR, name);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
    const text = fs.readFileSync(full, "utf8");
    const lines = text.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${name} exceeds 1200 lines (${lines})`);
    assert.ok(!FORBIDDEN_LORE_RE.test(text), `${name} must have 0 personal lore`);
    if (name !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(text), `${name} must not use bare localStorage`);
    }
  }

  const cssFiles = fs.readdirSync(STYLES_DIR).filter((f) => f.endsWith(".css"));
  for (const name of cssFiles) {
    const text = fs.readFileSync(path.join(STYLES_DIR, name), "utf8");
    assert.ok(!FORBIDDEN_LORE_RE.test(text), `${name} must have 0 personal lore`);
    text.split(/\r?\n/).forEach((line, idx) => {
      if (!/border-radius\s*:/.test(line)) return;
      if (/border-radius\s*:\s*(?:0(?:\s+!important)?\s*;|inherit(?:\s+!important)?\s*;|50%(?:\s+!important)?\s*;|(?:calc\()?\s*var\(--)/.test(line)) return;
      assert.fail(`Raw non-token border-radius in ${name}:${idx + 1}: ${line.trim()}`);
    });
  }
});

test("Item #6: applyLivePatch preserves hydrated QQ data_url across 6.5s polls & sandboxed iframe", () => {
  const prevWin = globalThis.window;
  try {
    globalThis.window = { AstrBotPluginPage: { callApi: () => {} } };
    const st = store;
    st.set({ scope: "private", user_avatar: {}, resolvedUserAvatarSrc: "" }, "test_reset");
    st.applyUserAvatar(
      {
        mode: "auto_qq",
        etag: "etag_qq_01",
        has_image: true,
        image_url: "./api/avatar/user?v=etag_qq_01",
        data_url: "data:image/jpeg;base64,REALQQAVATAR",
      },
      { isDashboardHost: true }
    );
    assert.equal(st.state.resolvedUserAvatarSrc, "data:image/jpeg;base64,REALQQAVATAR");

    // Simulate 6.5s /api/state poll returning image_url WITHOUT data_url
    st.applyLivePatch(
      {
        config: { user_avatar_mode: "auto_qq" },
        user_avatar_mode: "auto_qq",
        user_avatar_url: "./api/avatar/user?v=etag_qq_01",
        user_avatar: {
          mode: "auto_qq",
          etag: "etag_qq_01",
          has_image: true,
          image_url: "./api/avatar/user?v=etag_qq_01",
        },
      },
      "poll"
    );
    assert.equal(
      st.state.resolvedUserAvatarSrc,
      "data:image/jpeg;base64,REALQQAVATAR",
      "Poll MUST NOT overwrite hydrated QQ data_url with relative ./api/avatar/user"
    );
    assert.equal(st.state.user_avatar.data_url, "data:image/jpeg;base64,REALQQAVATAR");

    // Switching explicitly to initials clears avatar cleanly
    st.applyLivePatch({ config: { user_avatar_mode: "initials" }, user_avatar_mode: "initials" }, "settings_update");
    assert.equal(st.state.resolvedUserAvatarSrc, "");
  } finally {
    globalThis.window = prevWin;
  }

  // Verify app.js tracks prevUserAvEtag during poll
  const appJs = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  assert.ok(appJs.includes("prevUserAvEtag") && appJs.includes("userAvatar.refresh(true)"));
});

test("Item #7: All 6 NAI curated+full models & backend-reactive right-side model controls", () => {
  const modelIds = DEFAULT_NAI_MODEL_OPTIONS.map((m) => m.id).filter(Boolean);
  assert.deepEqual(modelIds, [
    "nai-diffusion-5-curated",
    "nai-diffusion-5-full",
    "nai-diffusion-4-5-curated",
    "nai-diffusion-4-5-full",
    "nai-diffusion-4-curated",
    "nai-diffusion-4-full",
  ]);

  const catWithCompanionNai = {
    image_backends: [{ id: "private_companion" }, { id: "nai_image" }, { id: "openai_compatible" }],
    nai_default_model: "nai-diffusion-5-curated",
    companion_image_backend: "nai",
    companion_image_model: "nai-diffusion-5-curated",
    custom_image_model: "gpt-image-1",
    active_resolved_backend: "private_companion",
  };

  const ctrlNai = resolveImageModelControlState("nai_image", catWithCompanionNai, {});
  assert.equal(ctrlNai.showNaiSelect, true);
  assert.equal(ctrlNai.showCustomInput, false);
  assert.ok(ctrlNai.followDefaultLabel.includes("nai-diffusion-5-curated"));

  const ctrlCompNai = resolveImageModelControlState("private_companion", catWithCompanionNai, {});
  assert.equal(ctrlCompNai.showNaiSelect, true);
  assert.ok(ctrlCompNai.statusText.includes("NAI 通道"));

  const ctrlCompOther = resolveImageModelControlState(
    "private_companion",
    { ...catWithCompanionNai, companion_image_backend: "gemini", companion_image_model: "imagen-3" },
    {}
  );
  assert.equal(ctrlCompOther.showNaiSelect, false);
  assert.equal(ctrlCompOther.controlType, "readonly_status");
  assert.ok(ctrlCompOther.statusText.includes("gemini"));

  const ctrlOpenai = resolveImageModelControlState("openai_compatible", catWithCompanionNai, {
    custom_image_model: "gpt-image-1",
  });
  assert.equal(ctrlOpenai.showNaiSelect, false);
  assert.equal(ctrlOpenai.showCustomInput, true);
  assert.equal(ctrlOpenai.label, "独立生图接口模型");

  const ctrlAuto = resolveImageModelControlState("auto", catWithCompanionNai, {});
  assert.ok(ctrlAuto.statusText.includes("当前自动路由"));

  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  for (const id of modelIds) {
    assert.ok(html.includes(`value="${id}"`), `index.html missing option ${id}`);
  }
  assert.ok(html.includes('id="settings-image-model-label"'));
  assert.ok(html.includes('id="settings-image-model-custom-inline"'));
});

test("Item #8: Settings modal poll-freeze, mode=city autocomplete & GPS fallback hint", () => {
  const uiJs = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  const mspJs = fs.readFileSync(path.join(JS_DIR, "model-settings-panel.js"), "utf8");
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");

  assert.ok(uiJs.includes("isSettingsModalOpen()") && uiJs.includes("freezeForm"), "ui-panels.js must freeze settings form while modal is open");
  assert.ok(mspJs.includes('mode: "city"'), "model-settings-panel.js must request city-only geocoding");
  assert.ok(QUICK_CITY_PRESETS.length >= 35, "Expanded neutral city presets");
  assert.ok(html.includes("手机端实时定位开启时优先生效，常驻城市作离线兜底"));
});

test("Item #9 & #10/#12: 15 toggleable skill tools, exhaustive SKILL.md & autonomous itinerary panel", () => {
  assert.equal(BUILTIN_SKILL_TOOLS.length, 15);
  const stats = computeSkillToolStats(
    BUILTIN_SKILL_TOOLS.map((t, i) => ({ ...t, enabled: i < 7 }))
  );
  assert.equal(stats.total, 15);
  assert.equal(stats.enabledCount, 7);

  const skillMd = fs.readFileSync(path.join(REPO_ROOT, "skills", "world-architect", "SKILL.md"), "utf8");
  assert.ok(!FORBIDDEN_LORE_RE.test(skillMd), "SKILL.md must have 0 personal lore");
  for (const t of BUILTIN_SKILL_TOOLS) {
    assert.ok(skillMd.includes(t.name), `SKILL.md missing tool docs for ${t.name}`);
  }
  for (const action of [
    "add_room",
    "update_room",
    "delete_room",
    "add_floor",
    "rename_floor",
    "delete_floor",
    "reorder_floors",
    "move_room_floor",
    "set_room_flooring",
    "update_room_furniture",
    "set_mobile_base",
  ]) {
    assert.ok(skillMd.includes(action), `SKILL.md missing indoor action ${action}`);
  }

  assert.equal(ITINERARY_STATUS_META.departed.label, "通勤中");
  assert.equal(ITINERARY_SOURCE_META.autonomous_daily, "自主行程");
  assert.match(formatItineraryTime("2026-12-03T09:30:00Z"), /^\d{2}:\d{2}$/);

  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const sseJs = fs.readFileSync(path.join(JS_DIR, "sse-sync-client.js"), "utf8");
  assert.ok(html.includes('id="sidebar-itinerary-panel"'));
  assert.ok(sseJs.includes('"itinerary_updated"'));
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

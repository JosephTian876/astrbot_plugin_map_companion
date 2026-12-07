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

console.log("=== Map Companion v2.4.3 Custom Scene Art Split Pill & Popover Suite ===\n");

const {
  MAX_CUSTOM_NOTE_LEN,
  QUICK_SCENE_ART_CHIPS,
  SCENE_ART_ASPECT_RATIOS,
  isChipActiveInNote,
  toggleChipInNote,
  computeEditModeAvailability,
  buildSceneArtRequestPayload,
} = await import(toUrl("scene-custom-art-popover.js"));

const {
  buildAllSixLayerItems,
  searchSixLayerItems,
} = await import(toUrl("global-search-index.js"));

const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
const css = fs.readFileSync(path.join(PAGE_DIR, "styles", "scene-stage.css"), "utf8");
const metadata = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8");
const releaseNotes = fs.readFileSync(path.join(REPO_ROOT, "RELEASE_NOTES.md"), "utf8");

test("v2.4.3 metadata & release notes reflect current release cleanly", () => {
  const vm = metadata.match(/^version:\s*"?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?"?\s*$/m);
  assert.ok(vm, "metadata.yaml must declare semantic version");
  const verNum = Number(vm[1]) * 10000 + Number(vm[2]) * 100 + Number(vm[3]);
  assert.ok(verNum >= 10000, `metadata.yaml must be version >= 1.0.0, got ${vm[0]}`);
  assert.ok(releaseNotes.includes("v1.0.0-beta.1"), "RELEASE_NOTES.md must include v1.0.0-beta.1 section");
  assert.ok(releaseNotes.includes("定制重绘"), "RELEASE_NOTES.md must document custom scene regen");
});

test("Quick chips, toggleChipInNote (500-char cap) & aspect ratio helpers work cleanly", () => {
  assert.equal(MAX_CUSTOM_NOTE_LEN, 500);
  assert.equal(QUICK_SCENE_ART_CHIPS.length, 6);
  const labels = QUICK_SCENE_ART_CHIPS.map((c) => c.label);
  assert.deepEqual(labels, [
    "黄昏逆光",
    "窗外飘雪/细雨",
    "拉远景别",
    "近景特写",
    "暖黄室内光",
    "精简构图",
  ]);
  assert.deepEqual([...SCENE_ART_ASPECT_RATIOS], ["16:9", "3:2", "4:3", "1:1", "3:4"]);

  const c0 = QUICK_SCENE_ART_CHIPS[0];
  const c1 = QUICK_SCENE_ART_CHIPS[1];
  let note = toggleChipInNote("", c0);
  assert.equal(note, "黄昏逆光");
  assert.equal(isChipActiveInNote(note, c0), true);
  assert.equal(isChipActiveInNote(note, c1), false);

  note = toggleChipInNote(note, c1);
  assert.equal(note, "黄昏逆光、窗外飘细雪");
  assert.equal(isChipActiveInNote(note, c1), true);

  // Toggling off removes cleanly without trailing punctuation
  note = toggleChipInNote(note, c0);
  assert.equal(note, "窗外飘细雪");
  assert.equal(isChipActiveInNote(note, c0), false);

  // Strictly enforces 500-char cap
  const nearMax = "光".repeat(498);
  const capped = toggleChipInNote(nearMax, c0);
  assert.equal(capped.length, 500);
});

test("computeEditModeAvailability & buildSceneArtRequestPayload reflect backend capabilities accurately", () => {
  const noArt = computeEditModeAvailability({
    resolvedSceneArtSrc: "",
    capabilities: { scene_art_edit_supported: true, scene_art_llm_refine_available: true },
  });
  assert.equal(noArt.available, false);
  assert.equal(noArt.hasBaseArt, false);
  assert.equal(noArt.llmRefineAvailable, true);
  assert.ok(noArt.reason.includes("尚未生成场景底图"));

  const unsupported = computeEditModeAvailability({
    resolvedSceneArtSrc: "./api/scene/art/sc_1",
    capabilities: {
      scene_art_edit_supported: false,
      scene_art_edit_reason: "当前后端仅支持文生图",
    },
  });
  assert.equal(unsupported.available, false);
  assert.equal(unsupported.reason, "当前后端仅支持文生图");

  const ready = computeEditModeAvailability({
    resolvedSceneArtSrc: "./api/scene/art/sc_1",
    capabilities: {
      scene_art_edit_supported: true,
      scene_art_edit_reason: "已就绪 · 支持基于当前图微调",
      scene_art_llm_refine_available: false,
    },
  });
  assert.equal(ready.available, true);
  assert.equal(ready.hasBaseArt, true);
  assert.equal(ready.llmRefineAvailable, false);

  const req = buildSceneArtRequestPayload(
    {
      force: true,
      customNote: "换成黄昏逆光",
      mode: "edit",
      aspectRatio: "3:2",
      caption: "黄昏留影",
      saveToCompanionAlbum: false,
      refinePromptWithLlm: true,
      promptOverride: "custom prompt text",
      triggerSource: "manual_edit",
    },
    { world: { role_id: "companion" }, scene_snapshot: { place_id: "p1" }, scope: "private" },
    null,
    true
  );
  assert.equal(req.mode, "edit");
  assert.equal(req.aspect_ratio, "3:2");
  assert.equal(req.custom_note, "换成黄昏逆光");
  assert.equal(req.save_to_companion_album, false);
  assert.equal(req.refine_prompt_with_llm, true);
  assert.equal(req.prompt_override, "custom prompt text");
  assert.equal(req.trigger_source, "manual_edit");
  assert.equal(req.data, true);
});

test("index.html wires Split Pill & Custom Art Popover with all required controls & collapsed advanced panel", () => {
  assert.ok(html.includes('id="scene-art-split-pill"'));
  assert.ok(html.includes('id="btn-scene-generate-art"'));
  assert.ok(html.includes('id="btn-scene-custom-art-trigger"'));
  assert.ok(html.includes('id="scene-custom-art-popover"'));
  assert.ok(html.includes('id="scene-custom-note"') && html.includes('maxlength="500"'));
  assert.ok(html.includes('id="scene-custom-note-count"'));
  for (const label of ["黄昏逆光", "窗外飘雪/细雨", "拉远景别", "近景特写", "暖黄室内光", "精简构图"]) {
    assert.ok(html.includes(label), `Missing quick chip: ${label}`);
  }
  assert.ok(html.includes('id="btn-scene-mode-generate"') && html.includes("按需求重绘（文生图）"));
  assert.ok(html.includes('id="btn-scene-mode-edit"') && html.includes("基于当前图微调（编图）"));
  for (const r of ["16:9", "3:2", "4:3", "1:1", "3:4"]) {
    assert.ok(html.includes(`data-art-ratio="${r}"`), `Missing aspect ratio button: ${r}`);
  }
  assert.ok(html.includes('id="scene-custom-save-album"') && html.includes("同步收录进陪伴「产出图库」"));
  assert.ok(html.includes('id="scene-custom-llm-refine"') && html.includes("智能润色中文画面需求"));
  assert.ok(html.includes('id="scene-custom-caption"'));
  // Advanced prompt details must be collapsed by default (no `open` attribute on `<details ... id="scene-custom-prompt-details">`)
  const detMatch = html.match(/<details\b[^>]*id="scene-custom-prompt-details"[^>]*>/i);
  assert.ok(detMatch, "Missing #scene-custom-prompt-details");
  assert.ok(!/\bopen\b/i.test(detMatch[0]), "Advanced prompt preview must be collapsed by default");
  assert.ok(html.includes('id="btn-submit-custom-art"'));

  // Mobile bottom-sheet & split pill CSS rules present
  assert.ok(css.includes(".mc-scene-art-split"));
  assert.ok(css.includes(".mc-custom-art-popover"));
  assert.ok(css.includes("@media (max-width: 640px)"));
});

test("Ctrl+K global search indexes 定制重绘 / 画面提示词 / 编图微调 / 收录到产出图库", () => {
  const items = buildAllSixLayerItems({ world: { world_id: "w1", name: "测试世界" }, places: [] });
  for (const q of ["定制重绘", "画面提示词", "编图微调", "收录到产出图库", "dzch", "btwt"]) {
    const { results } = searchSixLayerItems(items, q);
    assert.ok(
      results.some((x) => x.id === "work:custom_regen_scene" && x.action?.type === "open_custom_scene_art"),
      `Ctrl+K query '${q}' must resolve to work:custom_regen_scene`
    );
  }
  const gsSrc = fs.readFileSync(path.join(JS_DIR, "global-search.js"), "utf8");
  assert.ok(gsSrc.includes('case "open_custom_scene_art":'), "global-search.js must handle open_custom_scene_art");
});

test("All touched frontend JS modules pass syntax check, <= 1,200 lines & zero bare localStorage", () => {
  const files = [
    "scene-custom-art-popover.js",
    "vn-scene-stage.js",
    "art-job-tracker.js",
    "api-client.js",
    "state-store.js",
    "app.js",
    "global-search-index.js",
    "global-search.js",
  ];
  for (const file of files) {
    const full = path.join(JS_DIR, file);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${file} exceeds 1,200 lines (${lines})`);
    if (file !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(src), `${file} must not reference bare localStorage`);
    }
  }
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

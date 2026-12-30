import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");

const {
  hasUnsavedSettingsChanges,
  confirmDiscardUnsavedSettings,
} = await import(new URL(`file:///${path.join(PAGE_DIR, "js", "settings-persistence.js").replace(/\\/g, "/")}`));

const {
  OfflinePacksUiController,
} = await import(new URL(`file:///${path.join(PAGE_DIR, "offline-packs-ui.js").replace(/\\/g, "/")}`));

function readText(...parts) {
  return fs.readFileSync(path.join(...parts), "utf8");
}

test("cocreate-studio.css and world-studio.css keep a single inner scroll container when soft keyboard shrinks viewport", () => {
  const cocreateCss = readText(STYLES_DIR, "cocreate-studio.css");
  const worldStudioCss = readText(STYLES_DIR, "world-studio.css");

  assert.doesNotMatch(
    cocreateCss,
    /@media\s*\(max-height:\s*620px\)[\s\S]*?\.mc-cocreate-drawer\s*\{[^}]*overflow-y:\s*auto/,
    "cocreate drawer must not switch outer container to overflow-y: auto under short height"
  );
  assert.doesNotMatch(
    cocreateCss,
    /@media\s*\(max-height:\s*620px\)[\s\S]*?\.mc-cocreate-body\s*\{[^}]*overflow:\s*visible/,
    "cocreate body must not switch to overflow: visible under short height"
  );
  assert.match(
    cocreateCss,
    /\.mc-cocreate-body\s*\{[^}]*min-height:\s*0;[^}]*overflow-y:\s*auto;[^}]*overscroll-behavior:\s*contain;/s
  );

  assert.doesNotMatch(
    worldStudioCss,
    /@media\s*\(max-height:\s*420px\)\s*\{[^}]*\.mc-review\[open\]\s*\{[^}]*display:\s*block/,
    "mc-review dialog must not switch display: flex to display: block under short height"
  );
  assert.match(
    worldStudioCss,
    /@media\s*\(max-height:\s*420px\)\s*\{[\s\S]*?\.mc-review\[open\]\s*\{[^}]*display:\s*flex;\s*flex-direction:\s*column;/
  );
  assert.match(
    worldStudioCss,
    /\.mc-review-content\s*\{[^}]*flex:\s*1 1 auto;[^}]*min-height:\s*0;[^}]*overflow-y:\s*auto;[^}]*overscroll-behavior:\s*contain;/
  );
});

test("all modal backdrops enforce touch-action: none and overscroll-behavior: none", () => {
  const layoutCss = readText(STYLES_DIR, "layout.css");
  const mapViewsCss = readText(STYLES_DIR, "map-views.css");
  const worldStudioCss = readText(STYLES_DIR, "world-studio.css");
  const v24Css = readText(STYLES_DIR, "v24-living.css");
  const sceneCss = readText(STYLES_DIR, "scene-stage.css");
  const mobileCss = readText(CSS_DIR, "mobile-responsive.css");

  assert.match(layoutCss, /\.mc-modal-backdrop\s*\{[^}]*touch-action:\s*none;[^}]*overscroll-behavior:\s*none;/s);
  assert.match(mapViewsCss, /\.mc-search-guide-backdrop\s*\{[^}]*touch-action:\s*none;[^}]*overscroll-behavior:\s*none;/s);
  assert.match(worldStudioCss, /\.mc-review::backdrop\s*\{[^}]*touch-action:\s*none;[^}]*overscroll-behavior:\s*none;/s);
  assert.match(v24Css, /\.mc-gs-backdrop\s*\{[^}]*touch-action:\s*none;[^}]*overscroll-behavior:\s*none;/s);
  assert.match(sceneCss, /\.mc-custom-art-backdrop\s*\{[^}]*touch-action:\s*none;[^}]*overscroll-behavior:\s*none;/s);
  assert.match(mobileCss, /#scene-custom-art-backdrop\s*\{[^}]*touch-action:\s*none;[^}]*overscroll-behavior:\s*none;/s);
});

test("touch and <=860px media rules lift modal pixel height caps to 92dvh and enlarge close buttons to 44x44px", () => {
  const layoutCss = readText(STYLES_DIR, "layout.css");
  const mapViewsCss = readText(STYLES_DIR, "map-views.css");
  const worldStudioCss = readText(STYLES_DIR, "world-studio.css");
  const v24Css = readText(STYLES_DIR, "v24-living.css");
  const sceneCss = readText(STYLES_DIR, "scene-stage.css");
  const mobileCss = readText(CSS_DIR, "mobile-responsive.css");
  const distCss = readText(PAGE_DIR, "dist", "app.css");

  assert.match(layoutCss, /@media\s*\(max-width:\s*860px\),\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\.mc-modal,\s*\.mc-modal-card\s*\{[^}]*max-height:\s*92dvh;/);
  assert.match(v24Css, /@media\s*\(max-width:\s*860px\),\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\.mc-gs-modal\s*\{[^}]*max-height:\s*min\(92dvh,/);
  assert.match(mapViewsCss, /@media\s*\(max-width:\s*860px\),\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\.mc-search-guide-modal\s*\{[^}]*max-height:\s*92dvh;/);
  assert.match(sceneCss, /@media\s*\(max-width:\s*860px\),\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\.mc-custom-art-popover\s*\{[^}]*max-height:\s*92dvh;/);
  assert.match(worldStudioCss, /@media\s*\(max-width:\s*860px\),\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\.mc-review\s*\{[^}]*max-height:\s*min\(92dvh,/);
  assert.match(mobileCss, /#scene-custom-art-popover\s*\{[^}]*max-height:\s*92dvh;/s);

  assert.match(mapViewsCss, /\.mc-sg-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/s);
  assert.match(sceneCss, /@media\s*\(max-width:\s*860px\),\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\.mc-custom-art-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/);
  assert.match(mobileCss, /#btn-scene-lb-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/s);
  assert.match(mapViewsCss, /\.mc-photo3d-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/s);
  assert.match(mapViewsCss, /\.mc-photo-stack-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/s);
  assert.match(v24Css, /\.mc-lfp-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/s);

  assert.ok(distCss.includes("touch-action:none") && distCss.includes("overscroll-behavior:none"), "dist/app.css must include rebuilt backdrop containment rules");
  assert.ok(distCss.includes("92dvh"), "dist/app.css must include rebuilt 92dvh modal sizing rules");
});

test("settings modal in-modal navigation confirms before discarding unsaved edits or secrets", async () => {
  const settingsMediaSrc = readText(PAGE_DIR, "js", "settings-media-controller.js");
  const offlinePacksSrc = readText(PAGE_DIR, "offline-packs-ui.js");

  assert.match(
    settingsMediaSrc,
    /btn-replay-onboarding-tour[\s\S]*?confirmDiscardUnsavedSettings\(app,\s*"重播新手导览"\)/,
    "replay onboarding tour must guard unsaved settings changes"
  );
  assert.match(
    offlinePacksSrc,
    /async previewOfflineGlobe\(\)\s*\{[\s\S]*?confirmDiscardUnsavedSettings\(this\.app,\s*"预览离线地球"\)/,
    "previewOfflineGlobe must guard unsaved settings changes"
  );
  assert.match(
    offlinePacksSrc,
    /\[data-fly-pack-lat\][\s\S]*?confirmDiscardUnsavedSettings\(this\.app,\s*"查看离线地图包"\)/,
    "fly-to offline pack action must guard unsaved settings changes"
  );

  // Clean session without changes -> no confirmation prompt needed
  const cleanApp = { settingsSession: { readOnly: false, changed: new Set() } };
  assert.equal(hasUnsavedSettingsChanges(cleanApp), false);
  assert.equal(await confirmDiscardUnsavedSettings(cleanApp, "预览离线地球"), true);

  // Dirty session with changed fields -> prompts and respects cancel vs confirm
  const prompts = [];
  const dirtyApp = {
    settingsSession: { readOnly: false, changed: new Set(["home-city"]) },
    confirmDiscardSettings(payload) {
      prompts.push(payload);
      return false;
    },
  };
  assert.equal(hasUnsavedSettingsChanges(dirtyApp), true);
  assert.equal(await confirmDiscardUnsavedSettings(dirtyApp, "预览离线地球"), false);
  assert.equal(prompts.length, 1);
  assert.ok(prompts[0].message.includes("预览离线地球"));

  // Cancelling previewOfflineGlobe must not switch view or close modal-settings
  let switched = false;
  let closed = false;
  const ctrl = new OfflinePacksUiController({
    ...dirtyApp,
    switchView() { switched = true; },
    isTextRenderTier: () => false,
    ui: { closeModal() { closed = true; }, toast() {} },
    mapEngine: { _activateTier0Canvas() {} },
  }, { innerHTML: "", querySelector: () => null, querySelectorAll: () => [] });
  const previewResult = await ctrl.previewOfflineGlobe();
  assert.equal(previewResult, false);
  assert.equal(switched, false);
  assert.equal(closed, false);

  // Unsaved secret input detected even when changed set is empty
  const prevDoc = globalThis.document;
  try {
    globalThis.document = {
      getElementById(id) {
        if (id === "settings-custom-image-key") return { value: "demo-unsaved-secret-input" };
        return null;
      },
    };
    const secretOnlyApp = { settingsSession: { readOnly: false, changed: new Set() } };
    assert.equal(hasUnsavedSettingsChanges(secretOnlyApp), true);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

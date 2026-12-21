/**
 * Map Companion v2.7.0 Branch 2 Frontend Verification Suite
 * Covers:
 * - #6 Real Haversine geodesic destination ETA/mode estimate (replacing hardcoded 15min walk)
 * - #11-FE/BE Photo lightbox graceful fallback & photo-pin-hydrator preload hook
 * - #12 Live in-transit scene header badge/title/progress/presenceStatus in vn-scene-stage.js
 * - #13 Multi-place indoor switcher (pin current first, >4 select), unoccupied/commuting banner CTA,
 *       btnSceneIndoor ensure-on-click, and 5 new venue SVG furniture primitives
 * - Settings toggles (#settings-enable-art-vision-review, #settings-enable-online-routing) + Ctrl+K registry
 * - Strict repo invariants (EVERY JS <= 1,200 lines, node --check, 0 raw px border-radius, 0 bare localStorage)
 */

import assert from "node:assert/strict";
import { readAllPageMarkupSync } from "./_markup_helper.mjs";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

let passed = 0;
let failed = 0;

async function test(name, fn) {
  try {
    await fn();
    console.log(`  PASS  ${name}`);
    passed++;
  } catch (err) {
    console.error(`  FAIL  ${name}`);
    console.error(`        ${err.stack || err.message}`);
    failed++;
  }
}

console.log("=== Map Companion v2.7.0 Nav, Vision & Multi-Place Indoor Frontend Suite ===\n");

await test("Strict invariants: EVERY JS <= 1,200 lines, node --check, 0 bare localStorage, 0 raw px border-radius", () => {
  const jsFiles = [
    ...fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js")).map((f) => path.join(JS_DIR, f)),
    ...fs.readdirSync(PAGE_DIR).filter((f) => f.endsWith(".js")).map((f) => path.join(PAGE_DIR, f)),
  ];
  let maxLines = 0;
  for (const fp of jsFiles) {
    const src = fs.readFileSync(fp, "utf8");
    const lines = src.split(/\r?\n/).length;
    if (lines > maxLines) maxLines = lines;
    assert.ok(lines <= 1200, `${path.basename(fp)} has ${lines} lines (> 1,200 limit)`);
    execFileSync(process.execPath, ["--check", fp], { stdio: "pipe" });
    // No bare localStorage outside safeStorage wrapper
    if (path.basename(fp) !== "safe-storage.js") {
      const stripped = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
      assert.equal(
        /\blocalStorage\.(getItem|setItem|removeItem|clear)\b/.test(stripped),
        false,
        `Bare localStorage found in ${path.basename(fp)}`
      );
    }
  }
  const cssDir = path.join(PAGE_DIR, "css");
  for (const f of fs.readdirSync(cssDir).filter((x) => x.endsWith(".css"))) {
    const css = fs.readFileSync(path.join(cssDir, f), "utf8");
    const rawRadius = css.match(/border-radius\s*:\s*\d+px/g) || [];
    assert.deepEqual(rawRadius, [], `Raw px border-radius in ${f}: ${rawRadius.join(", ")}`);
  }
  assert.ok(maxLines <= 1200);
});

await test("#6 Real Haversine geodesic destination estimate replaces hardcoded 15-min walk", async () => {
  const { estimateGeodesicDestination } = await import(
    new URL(`file:///${path.join(JS_DIR, "model-settings-panel.js").replace(/\\/g, "/")}`)
  );

  // Short city walk (~0.6 km in Zurich)
  const shortEst = estimateGeodesicDestination(
    { lat: 47.3769, lng: 8.5417 },
    { lat: 47.3718, lng: 8.5432 },
    "real"
  );
  assert.equal(shortEst.mode, "walk");
  assert.ok(shortEst.duration_min >= 5 && shortEst.duration_min <= 20);

  // Mid-city tram/transit (~6 km)
  const midEst = estimateGeodesicDestination(
    { lat: 47.3769, lng: 8.5417 },
    { lat: 47.4300, lng: 8.5417 },
    "real"
  );
  assert.ok(["tram", "transit", "subway"].includes(midEst.mode), `Expected urban transit, got ${midEst.mode}`);

  // Regional rail (~220 km Zurich -> Geneva)
  const railEst = estimateGeodesicDestination(
    { lat: 47.3769, lng: 8.5417 },
    { lat: 46.2044, lng: 6.1432 },
    "real"
  );
  assert.equal(railEst.mode, "rail");
  assert.ok(railEst.duration_min >= 60);

  // Intercontinental flight (Zurich -> Osaka ~9,300 km) — MUST NOT be 15 min walk!
  const flyEst = estimateGeodesicDestination(
    { lat: 47.3769, lng: 8.5417 },
    { lat: 34.6937, lng: 135.5023 },
    "real"
  );
  assert.equal(flyEst.mode, "flight");
  assert.ok(flyEst.duration_min >= 400, `Expected multi-hour flight ETA, got ${flyEst.duration_min}`);

  const uiPanelsSrc = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  assert.ok(uiPanelsSrc.includes("estimateGeodesicDestination"), "ui-panels.js must use estimateGeodesicDestination");
  assert.equal(
    uiPanelsSrc.includes('{ mode: "walk", label: "前往", duration_min: 15 }'),
    false,
    "Hardcoded 15-min walk fallback must be removed from ui-panels.js"
  );
  assert.ok(
    uiPanelsSrc.includes("MapCompanionPhotoHydrator"),
    "ui-panels.js lightbox must integrate photo-pin-hydrator hook"
  );
});

await test("#12 In-Transit Scene Stage badge/title/progress & #13 btnSceneIndoor ensure-on-click", async () => {
  const { VnSceneStage, formatSceneTransitBadge, shouldShowSceneIndoorButton } = await import(
    new URL(`file:///${path.join(JS_DIR, "vn-scene-stage.js").replace(/\\/g, "/")}`)
  );

  const commutingSnap = {
    place_id: "zrh:cafe",
    place_name: "利马特河畔咖啡馆",
    city: "飞往大阪途中",
    status: "commuting",
    solar_phase: "afternoon",
    indoor_or_outdoor: "indoor",
    local_time_label: "15:10",
    weather: { condition: "晴朗", temperature_c: 16 },
    co_present: true,
    transit: {
      mode: "flight",
      mode_label: "航班",
      from_place_name: "利马特河畔咖啡馆 (Limmat Cafe)",
      to_place_id: "osa:cafe",
      to_place_name: "中之岛河畔咖啡馆 (Nakanoshima Cafe)",
      phase_label: "巡航中",
      progress_pct: 52,
      eta_minutes: 310,
    },
  };

  const badge = formatSceneTransitBadge(commutingSnap);
  assert.ok(badge);
  assert.equal(badge.title, "航班前往 中之岛河畔咖啡馆 · 巡航中");
  assert.equal(shouldShowSceneIndoorButton(commutingSnap), false);

  // Minimal DOM mock to verify VnSceneStage._renderSceneStage + btnSceneIndoor click interception
  const listeners = new Map();
  const makeEl = () => ({
    dataset: {},
    textContent: "",
    innerHTML: "",
    hidden: false,
    disabled: false,
    title: "",
    classList: { toggle() {}, add() {}, remove() {} },
    setAttribute() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    addEventListener(ev, fn) {
      listeners.set(ev, fn);
    },
  });

  const dom = {
    stage: makeEl(),
    backdrop: makeEl(),
    placeName: makeEl(),
    placeMeta: makeEl(),
    btnSceneIndoor: makeEl(),
    btnSceneSync: makeEl(),
    btnGenerateArt: makeEl(),
    btnCustomArtTrigger: makeEl(),
    charLayer: makeEl(),
    presenceStatus: makeEl(),
    presenceCta: makeEl(),
    speechText: makeEl(),
    drawer: makeEl(),
    drawerBody: makeEl(),
    drawerTitle: makeEl(),
  };

  const posted = [];
  const fakeApi = {
    async post(route, body) {
      posted.push({ route, body });
      return {
        ok: true,
        indoor_space: { space_id: "sp_cafe_1", place_id: body.place_id, name: "街角咖啡馆" },
        indoor_spaces: [{ space_id: "sp_cafe_1", place_id: body.place_id, name: "街角咖啡馆" }],
      };
    },
  };
  const storePatches = [];
  const fakeStore = {
    state: { world: { world_id: "w1", role_id: "r1" }, scope: "private" },
    applyLivePatch(patch) { storePatches.push(patch); },
    set(patch) { storePatches.push(patch); },
  };

  const stage = new VnSceneStage(dom, { apiClient: fakeApi, store: fakeStore });
  stage.render({ scene_snapshot: commutingSnap, world: { role_name: "星野" } });

  assert.ok(dom.placeName.textContent.includes("航班前往 中之岛河畔咖啡馆 · 巡航中"));
  assert.ok(dom.placeMeta.innerHTML.includes("进度 52%"));
  assert.ok(dom.presenceStatus.textContent.includes("同行旅途中"));
  assert.equal(dom.btnSceneIndoor.hidden, true);
  assert.equal(dom.btnSceneSync.hidden, true);
  stage.render({ ...fakeStore.state, scene_snapshot: commutingSnap });
  assert.equal(dom.btnSceneSync.hidden, false);
  stage.render({ ...fakeStore.state, scope: "group", scene_snapshot: commutingSnap });
  assert.equal(dom.btnSceneSync.hidden, true);
  assert.ok(dom.drawerTitle.textContent.includes("中之岛河畔咖啡馆"));

  // Now staying at an indoor cafe WITHOUT floorplan yet -> btnSceneIndoor stays VISIBLE and calls /indoor/ensure!
  const stayingCafeSnap = {
    place_id: "zrh:cafe",
    place_name: "街角咖啡馆",
    place_kind: "cafe",
    city: "苏黎世",
    status: "staying",
    solar_phase: "afternoon",
    indoor_or_outdoor: "indoor",
    has_indoor_floorplan: false,
    indoor_space_id: null,
    weather: { condition: "晴朗", temperature_c: 18 },
    local_time_label: "16:00",
  };
  assert.equal(shouldShowSceneIndoorButton(stayingCafeSnap), true);
  stage.render({ scene_snapshot: stayingCafeSnap, world: { role_name: "星野" } });
  assert.equal(dom.btnSceneIndoor.hidden, false);

  const clickFn = listeners.get("click");
  assert.equal(typeof clickFn, "function");
  let stopped = false;
  await clickFn({
    stopImmediatePropagation() { stopped = true; },
    preventDefault() {},
  });
  assert.equal(stopped, true);
  assert.equal(posted.length, 1);
  assert.equal(posted[0].route, "/indoor/ensure");
  assert.equal(posted[0].body.place_id, "zrh:cafe");
  assert.ok(storePatches.some((p) => p.activeView === "indoor" && p.activeIndoorSpaceId === "sp_cafe_1"));
});

await test("#13 Multi-place indoor switcher, unoccupied/commuting banner CTA & 5 venue SVG furniture primitives", async () => {
  const {
    renderIndoorSpaceSwitcher,
    renderUnoccupiedSpaceBanner,
    renderVenueFurnitureSvg,
  } = await import(new URL(`file:///${path.join(JS_DIR, "indoor-architect-panel.js").replace(/\\/g, "/")}`));
  const {
    FURNITURE_LIBRARY_TYPES,
    VENUE_FURNITURE_TYPES,
    ALL_FURNITURE_TYPES,
    renderFurnitureItem,
  } = await import(new URL(`file:///${path.join(JS_DIR, "indoor-svg-renderer.js").replace(/\\/g, "/")}`));
  const { FURNITURE_CATALOG } = await import(
    new URL(`file:///${path.join(JS_DIR, "indoor-studio-editor.js").replace(/\\/g, "/")}`)
  );

  // 1) 5 classic venue furniture primitives + 20 extended venue primitives render clean SVG & exist in catalog
  assert.equal(FURNITURE_LIBRARY_TYPES.length, 16);
  assert.deepEqual([...VENUE_FURNITURE_TYPES], ["coffee_bar", "round_table", "stage", "display_shelf", "bench"]);
  assert.ok(ALL_FURNITURE_TYPES.length >= 41);
  const palette = { stroke: "#333", fill: "#ddd", wood: "#b89", fabric: "#aac", accent: "#c86" };
  const catalogTypes = new Set(FURNITURE_CATALOG.map((c) => c.type));
  for (const vt of VENUE_FURNITURE_TYPES) {
    assert.ok(catalogTypes.has(vt), `FURNITURE_CATALOG missing ${vt}`);
    const inner = renderVenueFurnitureSvg(vt, 20, 20, 64, 36, palette);
    assert.ok(inner.includes("<rect") || inner.includes("<circle") || inner.includes("<path"), `Empty SVG for ${vt}`);
    const full = renderFurnitureItem({ type: vt, label: vt, x: 20, y: 20, w: 64, h: 36 }, false);
    assert.ok(full.includes(`data-type="${vt}"`));
  }

  // 2) Switcher pins companion's current space first & adds ensure chip when missing
  const spaces = [
    { space_id: "sp_home", place_id: "p_home", name: "老城公寓", companion_present: false },
    { space_id: "sp_cafe", place_id: "p_cafe", name: "河畔咖啡馆", companion_present: true },
  ];
  const htmlTabs = renderIndoorSpaceSwitcher({
    spaces,
    activeSpace: spaces[0],
    snap: { place_id: "p_cafe", place_name: "河畔咖啡馆" },
  });
  assert.ok(
    htmlTabs.indexOf("河畔咖啡馆") < htmlTabs.indexOf("老城公寓"),
    "Companion's current place must be pinned first in switcher!"
  );

  // Missing current place floorplan -> shows ensure chip
  const htmlWithEnsure = renderIndoorSpaceSwitcher({
    spaces: [spaces[0]],
    activeSpace: spaces[0],
    snap: { place_id: "p_hall", place_name: "交响音乐厅 (Tonhalle)" },
  });
  assert.ok(htmlWithEnsure.includes('data-ensure-place-indoor="p_hall"'));
  assert.ok(htmlWithEnsure.includes("展开「交响音乐厅」"));

  // >4 spaces -> compact <select>
  const manySpaces = [1, 2, 3, 4, 5].map((i) => ({
    space_id: `sp_${i}`,
    place_id: `p_${i}`,
    name: `空间${i}`,
    companion_present: i === 4,
  }));
  const htmlSelect = renderIndoorSpaceSwitcher({
    spaces: manySpaces,
    activeSpace: manySpaces[0],
    snap: { place_id: "p_4", place_name: "空间4" },
  });
  assert.ok(htmlSelect.includes('<select') && htmlSelect.includes('data-role="indoor-space-select"'));
  assert.ok(htmlSelect.indexOf("空间4") < htmlSelect.indexOf("空间1"));

  // 3) Unoccupied banner: staying shows 展开「place」室内平面 CTA; commuting shows transit.to_place_name
  const stayBanner = renderUnoccupiedSpaceBanner({
    space: { space_id: "sp_home", name: "老城公寓" },
    snap: { place_id: "p_cafe", place_name: "街角咖啡馆", city: "苏黎世" },
    roleName: "星野",
    companionSpace: null,
    isCommuting: false,
  });
  assert.ok(stayBanner.includes('data-ensure-place-indoor="p_cafe"'));
  assert.ok(stayBanner.includes("展开「街角咖啡馆」室内平面"));

  const commuteBanner = renderUnoccupiedSpaceBanner({
    space: { space_id: "sp_home", name: "老城公寓" },
    snap: {
      place_id: "p_home",
      place_name: "老城公寓",
      transit: { mode_label: "航班", to_place_name: "中之岛咖啡馆", phase_label: "巡航中", eta_minutes: 180 },
    },
    roleName: "星野",
    companionSpace: null,
    isCommuting: true,
  });
  assert.ok(commuteBanner.includes("乘航班前往") && commuteBanner.includes("中之岛咖啡馆"));
});

await test("Coordination hooks & settings toggles (index.html + model-settings-panel.js + Ctrl+K registry)", async () => {
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const allHtml = readAllPageMarkupSync(PAGE_DIR);
  assert.match(
    html,
    /href="\.\/(?:js\/photo-pin-hydrator|dist\/boot)\.js(?:\?[^"]*)?"/,
    "index.html must preload ./dist/boot.js (bundling photo-pin-hydrator) or ./js/photo-pin-hydrator.js"
  );
  const appScriptIdx = html.search(/<script type="module" src="\.\/(?:dist\/boot|js\/app)\.js(?:\?[^"]*)?"><\/script>/);
  const appJsSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  assert.ok(appScriptIdx > 0, "index.html must load boot/app module");
  assert.ok(appJsSrc.includes("./photo-pin-hydrator.js"), "app.js must statically import photo-pin-hydrator.js (single instance)");
  assert.equal(
    /<script type="module" src="\.\/js\/photo-pin-hydrator\.js/.test(html),
    false,
    "index.html must not double-load photo-pin-hydrator.js via duplicate script tag"
  );
  assert.ok(allHtml.includes('id="settings-enable-art-vision-review"'));
  assert.ok(allHtml.includes('id="settings-enable-online-routing"'));

  const hydratorMod = await import(new URL(`file:///${path.join(JS_DIR, "photo-pin-hydrator.js").replace(/\\/g, "/")}`));
  assert.equal(typeof hydratorMod.hydratePin, "function", "photo-pin-hydrator.js must export hydratePin");
  assert.equal(typeof hydratorMod.MapCompanionPhotoHydrator?.hydratePin, "function");
  const uiPanelsSrc = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  const lightboxActionsSrc = fs.readFileSync(path.join(JS_DIR, "photo-lightbox-actions.js"), "utf8");
  assert.ok(
    uiPanelsSrc.includes("resolvePhotoSrc") &&
      (uiPanelsSrc.includes("hydratePin") || (uiPanelsSrc.includes("photo-lightbox-actions.js") && lightboxActionsSrc.includes("hydratePin"))),
    "ui-panels.js (and lazy photo-lightbox-actions.js) must wire resolvePhotoSrc & hydratePin"
  );

  // Version bump parity across metadata.yaml, pyproject.toml, main.py & RELEASE_NOTES.md
  const metaVer = fs.readFileSync(path.join(ROOT, "metadata.yaml"), "utf8").match(/^version:\s*"?([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)"?\s*$/m)?.[1];
  const pyVer = fs.readFileSync(path.join(ROOT, "pyproject.toml"), "utf8").match(/^version\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)"/m)?.[1];
  const mainVer = fs.readFileSync(path.join(ROOT, "main.py"), "utf8").match(/^PLUGIN_VERSION\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)"/m)?.[1];
  assert.ok(metaVer && pyVer && mainVer, "All version files must declare semantic version");
  assert.equal(metaVer, pyVer);
  assert.equal(metaVer, mainVer);
  const parts = metaVer.split("-")[0].split(".").map(Number);
  assert.ok(parts[0] >= 1, `Expected version >= 1.0.0, got ${metaVer}`);
  assert.ok(fs.readFileSync(path.join(ROOT, "RELEASE_NOTES.md"), "utf8").includes(`## v${metaVer}`));

  const { ModelSettingsPanel } = await import(
    new URL(`file:///${path.join(JS_DIR, "model-settings-panel.js").replace(/\\/g, "/")}`)
  );
  const { SETTINGS_SEARCH_REGISTRY } = await import(
    new URL(`file:///${path.join(JS_DIR, "global-search-index.js").replace(/\\/g, "/")}`)
  );

  const ids = new Set(SETTINGS_SEARCH_REGISTRY.map((x) => x.targetId));
  assert.ok(ids.has("settings-enable-art-vision-review"));
  assert.ok(ids.has("settings-enable-online-routing"));

  const els = new Map([
    ["settings-enable-art-vision-review", { checked: true }],
    ["settings-enable-online-routing", { checked: true }],
  ]);
  const prevDoc = globalThis.document;
  globalThis.document = { getElementById: (id) => els.get(id) || null };
  try {
    const panel = new ModelSettingsPanel();
    panel.syncFromState({ config: { enable_art_vision_review: false, enable_online_routing: false } });
    assert.equal(els.get("settings-enable-art-vision-review").checked, false);
    assert.equal(els.get("settings-enable-online-routing").checked, false);

    els.get("settings-enable-art-vision-review").checked = true;
    els.get("settings-enable-online-routing").checked = true;
    const patch = panel.collectSettingsPatch();
    assert.equal(patch.enable_art_vision_review, true);
    assert.equal(patch.enable_online_routing, true);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

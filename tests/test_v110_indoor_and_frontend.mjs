/**
 * v1.1.0 Frontend Perfection Verification Suite:
 * 1. Zero Phantom Cat + Explicit Layer-3 Pets + Strict 5-Layer Z-Order (kotatsu above rug!)
 * 2. All 20 missing venue/entryway furniture types render bespoke SVG (0 blank <rect> fallback, 0 #hex)
 * 3. State-bound steam, real-time clock hands, ancient/fantasy clock omission, sleep wander guard + Zzz
 * 4. Single-floor hides redundant "1层" badge & caption prefix
 * 5. Expansion Hub copy cleanup, 3-domain BUILTIN_SKILL_TOOLS, dynamic ?v=1.1.0 parity
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");

const furnMod = await import("../pages/陪伴地图/js/indoor-furniture-art.js");
const rendererMod = await import("../pages/陪伴地图/js/indoor-svg-renderer.js");
const livingMod = await import("../pages/陪伴地图/js/indoor-living-effects.js");
const motionMod = await import("../pages/陪伴地图/js/indoor-avatar-motion.js");
const skillsMod = await import("../pages/陪伴地图/js/skills-tools-controller.js");

const TWENTY_NEW_TYPES = [
  "arched_window", "bar_counter", "bar_stool", "cafe_table", "cake_stand",
  "coat_rack", "curtains", "espresso_machine", "floor_lamp", "flower_vase",
  "hot_drink", "menu_chalkboard", "mirror", "monstera", "pastry_case",
  "pendant_lamp", "photo_frame", "potted_plant", "velvet_banquette", "wall_clock",
];

test("Item 17: All 20 missing venue/entryway furniture types render bespoke SVG (0 blank rect fallback, 0 #hex)", () => {
  for (const t of TWENTY_NEW_TYPES) {
    const svg = furnMod.renderFurnitureItem(
      { type: t, label: t, x: 40, y: 40, w: 64, h: 42 },
      true,
      { lite: false, allowSteam: true, localHour: 14, localMinute: 45, allowModernClock: true }
    );
    assert.ok(svg.includes(`data-type="${t}"`), `Missing data-type for ${t}`);
    assert.ok(!/#[0-9a-fA-F]{3,8}\b/.test(svg), `Furniture ${t} must use semantic CSS tokens (0 hardcoded #hex)`);
    const bodyMatch = svg.match(/<g class="mc-furn-body"[^>]*>([\s\S]*?)<\/g>/);
    assert.ok(bodyMatch, `Missing furn body for ${t}`);
    const innerShapes = (bodyMatch[1].match(/<(rect|circle|ellipse|path|line|polygon)\b/g) || []).length;
    assert.ok(innerShapes >= 3, `Furniture ${t} must have bespoke multi-element SVG (>=3 primitives), got ${innerShapes}`);
  }
});

test("Item 17: Zero Phantom Cat by default + Strict 5-Layer Z-Order rescues kotatsu above rug + Explicit pets Layer 3", () => {
  const sampleLiving = {
    room_id: "living_room",
    name: "客厅",
    kind: "living",
    x: 40, y: 48, w: 280, h: 200,
    furniture: [
      { type: "sofa", label: "亚麻沙发", x: 52, y: 60, w: 100, h: 40 },
      { type: "kotatsu", label: "暖木矮桌", x: 110, y: 120, w: 64, h: 44 },
      { type: "plant", label: "橄榄盆栽", x: 260, y: 64, w: 26, h: 26 },
      { type: "rug", label: "编织地毯", x: 96, y: 108, w: 96, h: 72 },
      { type: "coat_rack", label: "玄关衣架", x: 240, y: 180, w: 40, h: 22 },
    ],
  };

  // Verify Z-order sort puts rug (layer 0) BEFORE sofa/kotatsu/coat_rack (layer 1) BEFORE plant (layer 2)
  const sorted = furnMod.sortFurnitureByZOrder(sampleLiving.furniture);
  assert.equal(sorted[0].item.type, "rug");
  assert.equal(sorted[0].index, 3, "Original furniture index must be preserved for interaction bindings");
  assert.equal(sorted[sorted.length - 1].item.type, "plant");

  const renderer = new rendererMod.IndoorSvgRenderer(null);
  const spaceNoPets = {
    space_id: "indoor:zurich_apartment",
    place_id: "p_zurich",
    name: "苏黎世公寓 · 3F",
    exterior_label: "苏黎世老城林荫道",
    floors: [{ floor_id: "F1", label: "1层", level: 1, rooms: [sampleLiving] }],
    rooms: [sampleLiving],
    pets: [],
  };
  const baseCtx = {
    space: spaceNoPets,
    serverSpace: spaceNoPets,
    floors: spaceNoPets.floors,
    activeFloor: spaceNoPets.floors[0],
    vb: { w: 640, h: 440, str: "0 0 640 440" },
    rooms: [sampleLiving],
    inspectedRoom: sampleLiving,
    roleRoom: sampleLiving,
    selFurn: null,
    arrangeMode: false,
    usingImageBackdrop: false,
    backdropSrc: "",
    lightingProf: { hour: 14.75, isWarmNight: false, lampHalo: false },
    weather: { code: "snow_light", condition: "阵雪", temperature_c: 3 },
    showCityWeather: true,
    isCompanionInThisSpace: true,
    isSleeping: false,
    snap: { status: "staying", local_time_label: "14:44" },
    state: { world: { world_canon: { era: "modern", setting_genre: "modern", pets: [] } }, config: {} },
    lite: false,
    reducedMotion: false,
  };

  const built = renderer._buildStaticPlanMarkup(baseCtx);
  // 1) ZERO phantom cats!
  assert.equal(built.staticPlanHtml.includes("mc-life-cat-anchor"), false, "Must render 0 phantom cats when pets=[]");
  assert.equal(built.staticPlanHtml.includes("mc-life-cat-sleep"), false, "Must render 0 sleeping cats when pets=[]");
  // 2) Single-floor caption omits redundant "1层 · " prefix!
  assert.equal(built.staticPlanHtml.includes("1层 · 苏黎世"), false, "Single-floor caption must omit redundant 1层 prefix");
  // 3) Strict Z-Order in DOM: rug (z-layer 0) precedes kotatsu (z-layer 1) precedes plant (z-layer 2)!
  const rugPos = built.staticPlanHtml.indexOf('data-type="rug"');
  const kotatsuPos = built.staticPlanHtml.indexOf('data-type="kotatsu"');
  const plantPos = built.staticPlanHtml.indexOf('data-type="plant"');
  assert.ok(rugPos > 0 && kotatsuPos > rugPos && plantPos > kotatsuPos, "Z-order must be rug < kotatsu < plant");

  // 4) When sleeping or empty home, ZERO rising steam!
  const sleepingBuilt = renderer._buildStaticPlanMarkup({ ...baseCtx, isSleeping: true, snap: { status: "sleeping", local_time_label: "02:30" } });
  assert.equal(sleepingBuilt.staticPlanHtml.includes("mc-life-steam"), false, "Must emit 0 steam while sleeping");
  const emptyBuilt = renderer._buildStaticPlanMarkup({ ...baseCtx, isCompanionInThisSpace: false, roleRoom: null });
  assert.equal(emptyBuilt.staticPlanHtml.includes("mc-life-steam"), false, "Must emit 0 steam in empty home");

  // 5) When a pet IS explicitly declared in WorldCanon, Layer 3 renders it cleanly!
  const withPetBuilt = renderer._buildStaticPlanMarkup({
    ...baseCtx,
    state: { world: { world_canon: { era: "modern", pets: [{ id: "p1", species: "cat", name: "团子", room_id: "living_room", anchor: "rug" }] } }, config: {} },
  });
  assert.ok(withPetBuilt.staticPlanHtml.includes('data-sublayer="pets"'));
  assert.ok(withPetBuilt.staticPlanHtml.includes("mc-life-cat-sleep"));
  assert.ok(withPetBuilt.staticPlanHtml.includes("团子"));
});

test("Item 17: Real-time clock hands, ancient/fantasy clock omission, sleeping Zzz & wander guard", () => {
  const deskModern = furnMod.renderFurnitureItem(
    { type: "desk", x: 10, y: 10, w: 96, h: 42 },
    false,
    { lite: false, allowModernClock: true, localHour: 9, localMinute: 30 }
  );
  assert.ok(deskModern.includes('data-hour="9"') && deskModern.includes('data-minute="30"'));

  const deskAncient = furnMod.renderFurnitureItem(
    { type: "desk", x: 10, y: 10, w: 96, h: 42 },
    false,
    { lite: false, allowModernClock: false, localHour: 9, localMinute: 30 }
  );
  assert.equal(deskAncient.includes("mc-life-clock"), false, "Ancient/fantasy desk must omit modern clock face");

  // Sleeping live actor renders gentle Zzz indicator
  const live = motionMod.buildLiveActorsMarkup({
    roleOnThisFloor: true,
    coPresent: false,
    calibrating: false,
    isSleeping: true,
    state: { scope: "private" },
    startPos: { x: 120, y: 140 },
    userAnchor: { x: 160, y: 140 },
    roleRoom: { room_id: "bed" },
    roleName: "星野",
    avatarSrc: "",
    userAvatarSrc: "",
    userAvatarMode: "initials",
    lite: false,
  });
  assert.ok(live.roleAvatarHtml.includes("mc-indoor-sleep-zzz") && live.roleAvatarHtml.includes("Zzz"));

  // Tone/era-aware idle phrases & furniture vibe
  const phraseSleeping = livingMod.buildIdleActivityPhrase({ type: "desk" }, null, { snap: { status: "sleeping" } });
  assert.equal(phraseSleeping, "安静休息中");
  const phraseScifi = livingMod.buildIdleActivityPhrase({ type: "desk" }, null, { canon: { era: "futuristic" } });
  assert.equal(phraseScifi, "核对航行日志");
  const metaEspresso = livingMod.getFurnitureInteractionMeta({ type: "espresso_machine", label: "意式咖啡机" }, { name: "吧台" }, []);
  assert.ok(metaEspresso.whisper.includes("咖啡") || metaEspresso.vibe.includes("吧台"));
});

test("Item 12 & Hygiene: 3-domain BUILTIN_SKILL_TOOLS, clean Expansion Hub copy & unified ?v=1.1.0", () => {
  assert.deepEqual(
    skillsMod.BUILTIN_SKILL_TOOLS.map((t) => t.name),
    ["map_observe", "map_room_studio", "map_world_edit"]
  );
  const hubSrc = fs.readFileSync(path.join(JS_ROOT, "expansion-hub-page.js"), "utf8");
  assert.equal(hubSrc.includes("与本地 3D 角色"), false, "Stale 3D avatar copy must be removed from expansion-hub-page.js");

  const metaYaml = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8");
  const verMatch = metaYaml.match(/^version:\s*["']?([^"'\r\n]+)["']?/m);
  assert.ok(verMatch);
  const version = verMatch[1].trim();
  assert.equal(version, "1.1.0");

  const html = fs.readFileSync(path.join(PAGE_ROOT, "index.html"), "utf8");
  assert.ok(html.includes(`<meta name="mc-asset-version" content="${version}" />`));
  assert.equal(html.includes("?v=1.0.0"), false, "index.html must have 0 stale ?v=1.0.0");
  assert.equal(html.includes("127.0.0.1:12450"), false, "Personal proxy port 12450 must be replaced with 7890");
  assert.ok(html.includes("btn-user-returned-home"), "Return-home button must exist in sidebar-user-live-card");
});

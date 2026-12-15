/**
 * Storybook Cozy 2D Architectural Floorplan & 4-to-1 Toolbar Collapse Test Suite
 * Run with: node --test tests/test_storybook_2d_floorplan.mjs
 */

import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");

const importJs = (rel) => import(pathToFileURL(path.join(JS_DIR, rel)).href);
const wallMod = await importJs("indoor-wall-layer.js");
const furnMod = await importJs("indoor-furniture-art.js");
const livingMod = await importJs("indoor-living-effects.js");
const draftMod = await importJs("indoor-draft-controller.js");
const rendererMod = await importJs("indoor-svg-renderer.js");
const studioMod = await importJs("indoor-studio-controller.js");
const editorMod = await importJs("indoor-studio-editor.js");

function createMiniDom(rootTag = "div") {
  const makeEl = (tag) => {
    const attrs = new Map();
    const classes = new Set();
    const listeners = new Map();
    let _innerHTML = "";
    const el = {
      tagName: tag.toUpperCase(),
      id: "",
      hidden: false,
      disabled: false,
      value: "",
      children: [],
      parentNode: null,
      style: {},
      classList: {
        add: (...cs) => cs.forEach((c) => classes.add(c)),
        remove: (...cs) => cs.forEach((c) => classes.delete(c)),
        toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : f ? classes.add(c) : classes.delete(c)),
        contains: (c) => classes.has(c),
      },
      set className(v) {
        classes.clear();
        String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
      },
      get className() {
        return [...classes].join(" ");
      },
      setAttribute(k, v) {
        attrs.set(k, String(v));
        if (k === "id") this.id = String(v);
        if (k === "class") this.className = String(v);
      },
      getAttribute(k) {
        if (k === "id") return this.id || null;
        return attrs.has(k) ? attrs.get(k) : null;
      },
      removeAttribute(k) {
        attrs.delete(k);
      },
      appendChild(child) {
        child.parentNode = this;
        this.children.push(child);
        return child;
      },
      contains(node) {
        if (node === this) return true;
        return this.children.some((c) => c.contains?.(node));
      },
      addEventListener(ev, fn) {
        if (!listeners.has(ev)) listeners.set(ev, []);
        listeners.get(ev).push(fn);
      },
      dispatch(ev, payload = {}) {
        (listeners.get(ev) || []).forEach((fn) => fn({ stopPropagation() {}, preventDefault() {}, target: this, currentTarget: this, ...payload }));
      },
      set innerHTML(html) {
        _innerHTML = String(html ?? "");
        this.children = [];
        const voidTags = new Set(["input", "img", "br", "hr", "line", "circle", "rect", "polygon", "path", "ellipse", "stop", "image", "animate", "feDropShadow", "feTurbulence", "feDisplacementMap"]);
        const stack = [this];
        const tagRe = /<(\/)?([a-zA-Z0-9-]+)([^>]*?)(\/)?>/g;
        let m;
        while ((m = tagRe.exec(_innerHTML)) !== null) {
          const isClose = Boolean(m[1]);
          const tName = m[2];
          const attrStr = m[3] || "";
          const isSelfClose = Boolean(m[4]) || voidTags.has(tName) || voidTags.has(tName.toLowerCase());
          if (isClose) {
            for (let i = stack.length - 1; i > 0; i -= 1) {
              if (stack[i].tagName === tName.toUpperCase()) {
                stack.length = i;
                break;
              }
            }
            continue;
          }
          const node = makeEl(tName);
          for (const am of attrStr.matchAll(/([a-zA-Z0-9:-]+)="([^"]*)"/g)) {
            node.setAttribute(am[1], am[2]);
          }
          if (/\bhidden\b/.test(attrStr)) node.hidden = true;
          stack[stack.length - 1].appendChild(node);
          if (!isSelfClose) stack.push(node);
        }
      },
      get innerHTML() {
        return _innerHTML;
      },
      querySelector(sel) {
        return this.querySelectorAll(sel)[0] || null;
      },
      querySelectorAll(sel) {
        const out = [];
        const matches = (node) => {
          if (sel.startsWith("#")) return node.id === sel.slice(1);
          if (sel.startsWith(".")) return node.classList.contains(sel.slice(1));
          const dm = sel.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);
          if (dm) {
            const val = node.getAttribute(dm[1]);
            return dm[2] === undefined ? val !== null : val === dm[2];
          }
          return node.tagName.toLowerCase() === sel.toLowerCase();
        };
        const walk = (parent) => {
          for (const ch of parent.children) {
            if (matches(ch)) out.push(ch);
            walk(ch);
          }
        };
        walk(this);
        return out;
      },
    };
    return el;
  };
  return { root: makeEl(rootTag), makeEl };
}

describe("1. Warm Storybook Tokens & Zero-Hex / Zero-Raw-Px CSS Hygiene", () => {
  it("declares all 20 --mc-fp-* warm storybook tokens across all 6 canonical Cottage themes and legacy blocks", () => {
    const tokensCss = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
    const requiredFpTokens = [
      "--mc-fp-paper", "--mc-fp-paper-grain", "--mc-fp-ink", "--mc-fp-ink-soft",
      "--mc-fp-wall-core", "--mc-fp-shadow", "--mc-fp-sun", "--mc-fp-sun-cool",
      "--mc-fp-lamp", "--mc-fp-lamp-soft", "--mc-fp-glass", "--mc-fp-sill",
      "--mc-fp-curtain", "--mc-fp-piano", "--mc-fp-piano-keys", "--mc-fp-ribbon-bg",
      "--mc-fp-ribbon-edge", "--mc-fp-snap-guide", "--mc-fp-vignette", "--mc-fp-cat",
    ];
    const noComments = tokensCss.replace(/\/\*[\s\S]*?\*\//g, "");
    const themeVars = {};
    for (const m of noComments.matchAll(/([^{}]+)\{([^{}]+)\}/g)) {
      const names = [...m[1].matchAll(/\[data-theme="([a-z0-9_-]+)"\]/g)].map((x) => x[1]);
      if (!names.length) continue;
      for (const vm of m[2].matchAll(/(--mc-[a-z0-9-]+)\s*:\s*([^;]+);/g)) {
        for (const n of names) {
          themeVars[n] = themeVars[n] || {};
          themeVars[n][vm[1].trim()] = vm[2].trim();
        }
      }
    }
    const allThemes = [
      "dawn", "courtyard", "dusk", "night", "walnut", "contrast",
      "muji_paper", "courtyard_sage", "dusk_amber", "classical_copper", "starlight_blueprint",
    ];
    for (const tid of allThemes) {
      assert.ok(themeVars[tid], `Missing theme block for ${tid}`);
      for (const tok of requiredFpTokens) {
        assert.ok(tok in themeVars[tid], `Theme ${tid} missing storybook token ${tok}`);
      }
    }

    // Zero hardcoded #hex in world-studio.css & v24-living.css + zero bare [data-lite] without ="true"
    for (const f of ["world-studio.css", "v24-living.css"]) {
      const css = fs.readFileSync(path.join(STYLES_DIR, f), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
      const hexHits = css.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
      assert.deepEqual(hexHits, [], `Hardcoded hex in ${f}: ${hexHits.join(", ")}`);
      const rawPx = css.match(/border(?:-(?:top|bottom)-(?:left|right))?-radius\s*:\s*\d+(?:\.\d+)?px\b/gi) || [];
      assert.deepEqual(rawPx, [], `Bare px border-radius in ${f}: ${rawPx.join(", ")}`);
      const bareLite = css.match(/\[data-lite\]/g) || [];
      assert.deepEqual(bareLite, [], `Bare [data-lite] without ="true" freezes normal mode in ${f}`);
    }
    const v24Css = fs.readFileSync(path.join(STYLES_DIR, "v24-living.css"), "utf8");
    assert.match(v24Css, /:root\[data-lite="true"\]\s+\.mc-fp-wall-ink\s*\{[^}]*filter:\s*none\s*!important/s);
    assert.match(v24Css, /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*\.mc-fp-wall-ink\s*\{[^}]*filter:\s*none\s*!important/s);
  });
});

describe("2. Single Merged Wall Layer, Real Door Cuts & Storybook Aesthetics", () => {
  const twoAdjacentRooms = [
    {
      room_id: "living",
      name: "暖光客厅",
      kind: "living",
      x: 40, y: 48, w: 260, h: 180,
      door: { x: 300, y: 112, orientation: "right", radius: 28 },
      windows: [{ x: 100, y: 48, w: 96, side: "top" }],
      furniture: [
        { type: "piano", label: "立式钢琴", x: 56, y: 72, w: 72, h: 36 },
        { type: "lamp", label: "落地暖灯", x: 240, y: 66, w: 24, h: 24 },
        { type: "rug", label: "亚麻地毯", x: 96, y: 120, w: 120, h: 72 },
        { type: "tea_table", label: "原木茶案", x: 120, y: 132, w: 68, h: 38 },
        { type: "plant", label: "绿植", x: 54, y: 184, w: 26, h: 26 },
      ],
    },
    {
      room_id: "study",
      name: "静谧书房",
      kind: "study",
      x: 300, y: 48, w: 260, h: 180,
      door: { x: 300, y: 112, orientation: "left", radius: 28 },
      windows: [{ x: 380, y: 48, w: 92, side: "top" }],
      furniture: [
        { type: "desk", label: "橡木书桌", x: 370, y: 80, w: 108, h: 46 },
      ],
    },
  ];

  it("merges shared walls with zero duplicate lines and cuts real door openings", () => {
    const merged = wallMod.computeMergedWallSegments(twoAdjacentRooms);
    // Shared vertical wall at x=300 has a door cut [112, 140], so it must produce exactly 2 non-overlapping segments [48, 112] and [140, 228]
    const sharedSegs = merged.vertical.filter((s) => Math.abs(s.axis - 300) <= 1);
    assert.equal(sharedSegs.length, 2, `Expected shared wall split into 2 segments by door gap, got ${sharedSegs.length}`);
    assert.equal(sharedSegs[0].a, 48);
    assert.equal(sharedSegs[0].b, 112);
    assert.equal(sharedSegs[0].cutEnd, true);
    assert.equal(sharedSegs[1].a, 140);
    assert.equal(sharedSegs[1].b, 228);
    assert.equal(sharedSegs[1].cutStart, true);

    // Top wall at y=48 merges [40,300] and [300,560] and cuts both windows [100,196] and [380,472] -> 3 segments!
    const topSegs = merged.horizontal.filter((s) => Math.abs(s.axis - 48) <= 1);
    assert.equal(topSegs.length, 3, `Expected top wall cut cleanly around 2 windows into 3 spans, got ${topSegs.length}`);

    const wallSvg = wallMod.renderWallLayer(twoAdjacentRooms, { lite: false });
    assert.ok(wallSvg.includes('data-sublayer="merged-walls"'));
    assert.ok(wallSvg.includes("var(--mc-fp-ink)"));
    assert.ok(wallSvg.includes("var(--mc-fp-wall-core)"));
    assert.ok(wallSvg.includes('filter="url(#mc-fp-sketch)"'));

    const liteWallSvg = wallMod.renderWallLayer(twoAdjacentRooms, { lite: true });
    assert.ok(!liteWallSvg.includes('filter="url(#mc-fp-sketch)"'), "Lite mode must disable sketch displacement filter");

    // Doors use crisp 90-deg arcs without fake floor-colored paint-over strokes
    const doorsSvg = wallMod.renderArchitecturalDoors(twoAdjacentRooms);
    assert.ok(doorsSvg.includes("mc-fp-door-arc"));
    assert.ok(!doorsSvg.includes('stroke="var(--mc-indoor-floor)"'), "Doors must NOT fake gaps with floor-colored mask strokes");

    // Windows include timber sills & soft curtains
    const winSvg = wallMod.renderStorybookWindows(twoAdjacentRooms, { isWarmNight: false, lampHalo: false });
    assert.ok(winSvg.includes("mc-fp-win-sill") && winSvg.includes("mc-fp-win-curtain"));

    // Ribbon room label preserves anti-collision label bounds
    const lbl = editorMod.computeSmartRoomLabelPosition(twoAdjacentRooms[0]);
    const ribbonSvg = wallMod.renderStorybookRoomLabel(twoAdjacentRooms[0], lbl, { isInspected: true });
    assert.ok(ribbonSvg.includes("mc-fp-ribbon-label") && ribbonSvg.includes("var(--mc-fp-ribbon-bg)"));
  });

  it("removes hardcoded piano hex, duplicate lamp glow, and adds drop shadow + cozy life details gated by lite mode", () => {
    const pianoSvg = furnMod.renderFurnitureItem(twoAdjacentRooms[0].furniture[0], true, { lite: false });
    assert.ok(!pianoSvg.includes("#352f2a"), "Piano must NOT hardcode #352f2a");
    assert.ok(!pianoSvg.includes("#faf7f0"), "Piano keys must NOT hardcode #faf7f0");
    assert.ok(pianoSvg.includes("var(--mc-fp-piano)") && pianoSvg.includes("var(--mc-fp-piano-keys)"));
    assert.ok(pianoSvg.includes('filter="url(#mc-fp-furn-shadow)"'), "Non-rug furniture must have soft drop shadow");

    const pianoLite = furnMod.renderFurnitureItem(twoAdjacentRooms[0].furniture[0], true, { lite: true });
    assert.ok(!pianoLite.includes('filter="url(#mc-fp-furn-shadow)"'), "Lite mode must omit furniture drop shadow filter");

    // Lamp must NOT emit duplicate r*2.4 outer glow circle (lighting overlay owns it)
    const lampSvg = furnMod.renderFurnitureItem(twoAdjacentRooms[0].furniture[1], true, { lite: false });
    assert.ok(!lampSvg.includes('opacity="0.34"'), "Lamp item must not duplicate outer glow halo");

    // Cozy life details: sleeping cat on rug, steam on tea_table, sway on plant, clock on wide desk
    const rugWithCat = furnMod.renderFurnitureItem(twoAdjacentRooms[0].furniture[2], false, { withCat: true, lite: false });
    assert.ok(rugWithCat.includes("mc-life-cat-sleep") && rugWithCat.includes("var(--mc-fp-cat)"));
    const teaSvg = furnMod.renderFurnitureItem(twoAdjacentRooms[0].furniture[3], false, { lite: false });
    assert.ok(teaSvg.includes("mc-life-steam"));
    const plantSvg = furnMod.renderFurnitureItem(twoAdjacentRooms[0].furniture[4], false, { lite: false });
    assert.ok(plantSvg.includes("mc-life-plant-sway"));
    const deskSvg = furnMod.renderFurnitureItem(twoAdjacentRooms[1].furniture[0], false, { lite: false });
    assert.ok(deskSvg.includes("mc-life-clock-hand"));

    // Variant changes palette cleanly
    const vClassic = furnMod.renderFurnitureItem({ type: "sofa", x: 10, y: 10, w: 80, h: 36, variant: "classic" });
    const vBotanical = furnMod.renderFurnitureItem({ type: "sofa", x: 10, y: 10, w: 80, h: 36, variant: "botanical" });
    assert.notEqual(vClassic, vBotanical);
  });
});

describe("3. Continuous Hour Solar Lighting & Glass-Clipped Window Weather", () => {
  const sampleRooms = [
    {
      room_id: "r1",
      name: "客厅",
      x: 40, y: 48, w: 260, h: 180,
      windows: [{ x: 96, y: 48, w: 100, side: "top" }],
      furniture: [{ type: "lamp", label: "暖灯", x: 70, y: 90, w: 24, h: 24 }],
    },
  ];

  it("interpolates solar beam skew, depth, and warmth continuously by hour (not 5 abrupt steps)", () => {
    const p8 = livingMod.getSolarLightingProfile(8.0);
    const p10 = livingMod.getSolarLightingProfile(10.0);
    const p12 = livingMod.getSolarLightingProfile(12.25);
    const p16 = livingMod.getSolarLightingProfile(16.0);
    const p18 = livingMod.getSolarLightingProfile(18.0);
    const p22 = livingMod.getSolarLightingProfile(22.0);

    // Continuous smooth progression of beamSkew across daytime hours
    assert.ok(p8.beamSkew > p10.beamSkew && p10.beamSkew > p12.beamSkew, "Morning beamSkew should sweep smoothly toward noon");
    assert.ok(p12.beamSkew > p16.beamSkew && p16.beamSkew > p18.beamSkew, "Afternoon beamSkew should sweep smoothly toward dusk");
    assert.ok(p8.beamSkew > 15 && p18.beamSkew < -15, "Sunrise and sunset beams should slant in opposite directions");
    assert.ok(p18.beamDepth > p12.beamDepth, "Low sunset sun casts deeper beams than high noon");
    assert.ok(p22.vignetteOpacity > 0.25 && p12.vignetteOpacity === 0, "Night renders cozy vignette while noon stays crisp");
  });

  it("auto-enables warm lamps during daytime rain/overcast and renders glass-clipped outdoor weather", () => {
    const sunnyNoon = livingMod.getSolarLightingProfile({ hour: 13.0, weatherCode: "clear" });
    const rainyNoon = livingMod.getSolarLightingProfile({ hour: 13.0, weatherCode: "light_rain" });
    const overcastNoon = livingMod.getSolarLightingProfile({ hour: 13.0, weatherCode: "overcast" });

    assert.equal(sunnyNoon.lampHalo, false);
    assert.equal(rainyNoon.lampHalo, true, "Rainy daytime must auto-turn on cozy lamps");
    assert.equal(overcastNoon.lampHalo, true, "Overcast daytime must auto-turn on cozy lamps");

    const rainyOverlay = livingMod.renderLivingLightingOverlay(sampleRooms, { hour: 13.0, weatherCode: "rain" }, 640, 440, false);
    assert.ok(rainyOverlay.includes("mc-living-lamp-glow"), "Rainy lighting overlay must emit lamp glow");

    const nightOverlay = livingMod.renderLivingLightingOverlay(sampleRooms, { hour: 22.0, weatherCode: "clear" }, 640, 440, false);
    assert.ok(nightOverlay.includes("mc-living-vignette"), "Night overlay must include cozy vignette");

    // Glass-clipped window weather across clouds, fog, night stars/moon, rain/storm, snow
    const cloudyW = livingMod.renderWindowWeatherOverlay(sampleRooms, "cloudy", 14.0, false, 640, 440);
    assert.ok(cloudyW.includes("mc-win-pane-clip-0") && cloudyW.includes("mc-win-cloud"));
    const fogW = livingMod.renderWindowWeatherOverlay(sampleRooms, "fog", 10.0, false, 640, 440);
    assert.ok(fogW.includes("mc-win-pane-clip-0") && fogW.includes("mc-win-fog"));
    const nightW = livingMod.renderWindowWeatherOverlay(sampleRooms, "clear", 22.0, false, 640, 440);
    assert.ok(nightW.includes("mc-win-star") && nightW.includes("mc-win-moon"));
    const stormW = livingMod.renderWindowWeatherOverlay(sampleRooms, "thunderstorm", 15.0, false, 640, 440);
    assert.ok(stormW.includes("mc-win-rain-drop") && stormW.includes("mc-win-storm-flash"));
  });
});

describe("4. Persistent Live Layer Survival, 4-to-1 Toolbar Collapse & No '1:50' Literal", () => {
  const sampleSpace = {
    space_id: "sp_cottage",
    name: "海风木屋",
    place_id: "pl_home",
    companion_present: true,
    backdrop_mode: "vector",
    viewbox: "0 0 640 440",
    floors: [
      {
        floor_id: "F1",
        label: "1层 · 起居",
        level: 1,
        rooms: [
          {
            room_id: "living",
            name: "暖光客厅",
            kind: "living",
            x: 40, y: 48, w: 260, h: 180,
            door: { x: 300, y: 112, orientation: "right", radius: 26 },
            windows: [{ x: 100, y: 48, w: 96, side: "top" }],
            furniture: [
              { type: "sofa", label: "布艺沙发", x: 70, y: 90, w: 110, h: 38, rotation: 0 },
              { type: "tea_table", label: "茶案", x: 90, y: 140, w: 68, h: 36, rotation: 0 },
            ],
          },
          {
            room_id: "study",
            name: "书房",
            kind: "study",
            x: 300, y: 48, w: 260, h: 180,
            door: { x: 300, y: 112, orientation: "left", radius: 26 },
            windows: [{ x: 380, y: 48, w: 90, side: "top" }],
            furniture: [{ type: "desk", label: "书桌", x: 360, y: 80, w: 104, h: 46, rotation: 0 }],
          },
        ],
      },
      { floor_id: "F2", label: "2层 · 阁楼", level: 2, rooms: [] },
    ],
  };

  it("separates static-plan from live-actors, removes 1:50 & duplicate bars, and preserves live layer across store updates", () => {
    const { root } = createMiniDom("div");
    const renderer = new rendererMod.IndoorSvgRenderer(root, {});
    const baseState = {
      activeView: "indoor",
      activeIndoorSpaceId: "sp_cottage",
      indoorStudioOpen: false,
      indoorCalibrateMode: false,
      indoor_spaces: [sampleSpace],
      scene_snapshot: {
        indoor_space_id: "sp_cottage",
        place_id: "pl_home",
        room_id: "living",
        role_name: "旅伴",
        solar_phase: "afternoon",
        local_time_label: "14:25",
        weather: { code: "clear", condition: "晴", temperature_c: 22 },
      },
      config: { lite_performance_mode: false },
    };

    renderer.render(baseState);
    const html1 = root.innerHTML;
    assert.ok(!html1.includes("1:50"), "Literal '1:50' bug must be completely removed!");
    assert.ok(!html1.includes("mc-indoor-header"), "Duplicate bar ② (.mc-indoor-header) must be deleted from renderer");
    assert.ok(!html1.includes("mc-floor-tabs"), "Duplicate bar ③ (.mc-floor-tabs) must be deleted from renderer");
    assert.ok(!html1.includes("mc-backdrop-toolbar"), "Duplicate bar ④ (.mc-backdrop-toolbar) must be deleted from renderer");
    assert.ok(html1.includes('data-layer="static-plan"'), "Must render dedicated static-plan layer");
    assert.ok(html1.includes('data-layer="live-actors"'), "Must render dedicated persistent live-actors layer");
    assert.ok(!html1.includes("mc-arrange-floating-pill"), "Living View must have zero arrange clutter by default");

    // Capture exact SVG & live role avatar node references, simulate active walk RAF, then trigger re-render
    const svgBefore = root.querySelector("#mc-indoor-svg");
    const roleHostBefore = root.querySelector("#mc-indoor-role-actor-host");
    const avatarBefore = root.querySelector("#mc-indoor-role-avatar");
    assert.ok(svgBefore && roleHostBefore && avatarBefore);

    renderer._walkRaf = 9999; // Simulate active walk animation in progress
    renderer._activeWalkDestRoomId = "living";

    // Trigger store update (e.g. weather temperature tick) -> MUST NOT wipe SVG or live actor!
    renderer.render({
      ...baseState,
      scene_snapshot: {
        ...baseState.scene_snapshot,
        weather: { code: "clear", condition: "微风晴", temperature_c: 23 },
      },
    });

    assert.equal(root.querySelector("#mc-indoor-svg"), svgBefore, "SVG root must survive incremental store update without innerHTML rebuild");
    assert.equal(root.querySelector("#mc-indoor-role-actor-host"), roleHostBefore, "Live actors host must survive untouched");
    assert.equal(root.querySelector("#mc-indoor-role-avatar"), avatarBefore, "Walking avatar node must survive untouched");
    assert.equal(renderer._walkRaf, 9999, "Active walk RAF must NOT be cancelled by unrelated store update");
    renderer._walkRaf = null;

    // Toggle Arrange Mode -> floating bottom pill + contextual 3-action popover when furniture selected
    renderer.draft.selectFurniture("living", 0);
    renderer.render({ ...baseState, indoorStudioOpen: true });
    const pillHtml = root.querySelector("#mc-arrange-pill-slot")?.innerHTML || "";
    const overlayHtml = root.querySelector("#mc-indoor-overlays-slot")?.innerHTML || "";
    assert.ok(pillHtml.includes("mc-arrange-floating-pill"), "Arrange Mode must display floating bottom pill");
    assert.ok(overlayHtml.includes("btn-furn-toolbar-rotate"), "Contextual popover must have Rotate 90°");
    assert.ok(overlayHtml.includes("btn-furn-toolbar-variant"), "Contextual popover must have Variant switch");
    assert.ok(overlayHtml.includes("btn-furn-toolbar-remove"), "Contextual popover must have Remove");
    renderer.dispose();
  });

  it("disables #mc-fp-sketch filter and SMIL <animate> under prefers-reduced-motion and DOM data-lite='true'", () => {
    const prevWin = globalThis.window;
    const prevDoc = globalThis.document;
    const baseState = {
      activeView: "indoor",
      activeIndoorSpaceId: "sp_cottage",
      indoorStudioOpen: false,
      indoorCalibrateMode: false,
      indoor_spaces: [sampleSpace],
      scene_snapshot: {
        indoor_space_id: "sp_cottage",
        place_id: "pl_home",
        room_id: "living",
        role_name: "旅伴",
        solar_phase: "afternoon",
        local_time_label: "14:25",
        weather: { code: "clear", condition: "晴", temperature_c: 22 },
      },
      config: { lite_performance_mode: false },
    };
    try {
      // 1. Normal mode: sketch filter and role-halo SMIL animate active
      globalThis.window = { matchMedia: () => ({ matches: false }) };
      globalThis.document = { documentElement: { dataset: { lite: "false" } } };
      const { root: rNorm } = createMiniDom("div");
      const renNorm = new rendererMod.IndoorSvgRenderer(rNorm, {});
      renNorm.render(baseState);
      assert.ok(rNorm.innerHTML.includes('filter="url(#mc-fp-sketch)"'), "Normal mode should apply sketch filter");
      assert.ok(rNorm.innerHTML.includes("<animate "), "Normal mode should include role halo breathing animate");
      renNorm.dispose();

      // 2. prefers-reduced-motion: reduce -> omits sketch filter AND SMIL <animate>
      globalThis.window = { matchMedia: (q) => ({ matches: String(q).includes("prefers-reduced-motion") }) };
      globalThis.document = { documentElement: { dataset: { lite: "false" } } };
      const { root: rRm } = createMiniDom("div");
      const renRm = new rendererMod.IndoorSvgRenderer(rRm, {});
      renRm.render(baseState);
      assert.ok(!rRm.innerHTML.includes('filter="url(#mc-fp-sketch)"'), "Reduced motion must omit sketch filter attr");
      assert.ok(!rRm.innerHTML.includes('id="mc-fp-sketch"'), "Reduced motion must omit #mc-fp-sketch filter def");
      assert.ok(!rRm.innerHTML.includes("<animate"), "Reduced motion must omit SMIL <animate> on role halo");
      renRm.dispose();

      // 3. DOM documentElement.dataset.lite === 'true' -> omits sketch filter AND SMIL <animate>
      globalThis.window = { matchMedia: () => ({ matches: false }) };
      globalThis.document = { documentElement: { dataset: { lite: "true" } } };
      const { root: rLite } = createMiniDom("div");
      const renLite = new rendererMod.IndoorSvgRenderer(rLite, {});
      renLite.render(baseState);
      assert.ok(!rLite.innerHTML.includes('filter="url(#mc-fp-sketch)"'), "DOM data-lite='true' must omit sketch filter");
      assert.ok(!rLite.innerHTML.includes("<animate"), "DOM data-lite='true' must omit SMIL <animate>");
      renLite.dispose();
    } finally {
      globalThis.window = prevWin;
      globalThis.document = prevDoc;
    }
  });

  it("collapses indoor header into single sleek #indoor-mode-header with ⋯ 更多 popover", () => {
    const prevDoc = globalThis.document;
    const { root: shell, makeEl } = createMiniDom("div");
    shell.id = "indoor-studio-shell";
    const header = makeEl("div");
    header.id = "indoor-mode-header";
    const stageBody = makeEl("div");
    stageBody.id = "indoor-stage-body";
    const root2d = makeEl("div");
    root2d.id = "indoor-renderer-root";
    shell.appendChild(header);
    shell.appendChild(stageBody);
    stageBody.appendChild(root2d);

    const byId = (id) => (shell.id === id ? shell : shell.querySelector(`#${id}`));
    globalThis.document = {
      getElementById: byId,
      createElement: (tag) => makeEl(tag),
      addEventListener() {},
      removeEventListener() {},
      body: shell,
    };

    try {
      const fakeStore = {
        state: {
          activeView: "indoor",
          activeIndoorSpaceId: "sp_cottage",
          activeIndoorFloorId: "F1",
          indoorStudioOpen: false,
          indoorCalibrateMode: false,
          indoor_spaces: [sampleSpace, { space_id: "sp_cafe", name: "街角咖啡馆", floors: [{ floor_id: "F1", label: "1层", rooms: [] }] }],
          scene_snapshot: { indoor_space_id: "sp_cottage", room_id: "living" },
        },
        set(patch) { Object.assign(this.state, patch); },
      };
      const ctrl = new studioMod.IndoorStudioController({ indoorRenderer: { render() {}, callbacks: {} } }, { store: fakeStore });
      ctrl.syncState(fakeStore.state, "init", { renderFloorplan: false });

      assert.ok(header.innerHTML.includes("indoor-header-space-select"), "Header must contain space switcher");
      assert.ok(header.innerHTML.includes('data-i3d-floor="F1"') && header.innerHTML.includes('data-i3d-floor="F2"'), "Header must contain floor capsules");
      assert.ok(header.innerHTML.includes("布置小家"), "Header must contain 布置小家 toggle");
      assert.ok(header.innerHTML.includes("⋯ 更多"), "Header must contain ⋯ 更多 popover trigger");
      assert.ok(header.innerHTML.includes("走出屋外"), "Header must contain 走出屋外 exit button");
      // Secondary tools must NOT clutter the primary header bar
      assert.ok(!header.innerHTML.includes("btn-indoor-history-btn"), "History must live inside ⋯ 更多 popover");
      assert.ok(!header.innerHTML.includes("btn-indoor-blueprint-btn"), "Blueprint must live inside ⋯ 更多 popover");

      ctrl.toggleMorePopover(sampleSpace, fakeStore.state);
      const morePop = byId("indoor-more-popover");
      assert.ok(morePop && !morePop.hidden, "⋯ 更多 popover must open cleanly");
      assert.ok(morePop.innerHTML.includes('data-indoor-backdrop-mode="vector"'));
      assert.ok(morePop.innerHTML.includes('data-indoor-backdrop-mode="ai_art"'));
      assert.ok(morePop.innerHTML.includes('data-indoor-backdrop-mode="custom_image"'));
      assert.ok(morePop.innerHTML.includes("btn-indoor-open-art-studio"));
      assert.ok(morePop.innerHTML.includes("btn-indoor-calibrate"));
      assert.ok(morePop.innerHTML.includes("btn-indoor-history-btn"));
      assert.ok(morePop.innerHTML.includes("btn-indoor-blueprint-btn"));
      ctrl.dispose();
    } finally {
      globalThis.document = prevDoc;
    }
  });
});

describe("5. Magnetic Alignment Guides, Dynamic ViewBox & Variant Cycling", () => {
  it("snaps dragged furniture to room center and neighbor edges and emits crisp guide lines", () => {
    const room = {
      room_id: "living",
      x: 40, y: 40, w: 300, h: 200,
      door: { x: 40, y: 200, orientation: "left", radius: 24 },
      furniture: [
        { type: "sofa", x: 120, y: 60, w: 100, h: 40 },
        { type: "tea_table", x: 140, y: 124, w: 60, h: 34 },
      ],
    };
    // Drag tea_table near x=123 (within 6px of sofa's left edge x=120) and near y=123 (center of room is y=140, item h=34 -> top=123 aligns centerY=140!)
    const res = draftMod.computeMagneticSnapGuides(room.furniture[1], room, 123, 124, [room.furniture[0]], { threshold: 6 });
    assert.equal(res.x, 120, "Should magnetically snap X to neighboring sofa left edge");
    assert.equal(res.y, 123, "Should magnetically snap Y center to room vertical center");
    assert.ok(res.guides.some((g) => g.orientation === "v" && g.pos === 120));
    assert.ok(res.guides.some((g) => g.orientation === "h" && g.pos === 140 && g.kind === "center"));
  });

  it("supports large custom viewboxes without hardcoded 640x440 clamping and cycles furniture variants with undo", () => {
    const largeSpace = {
      space_id: "sp_villa",
      viewbox: "0 0 1200 800",
      floors: [
        {
          floor_id: "F1",
          label: "1层",
          rooms: [
            {
              room_id: "hall",
              name: "大厅",
              kind: "living",
              x: 48, y: 56, w: 500, h: 320,
              furniture: [{ type: "sofa", label: "沙发", x: 100, y: 100, w: 120, h: 40 }],
            },
          ],
        },
      ],
    };
    const draft = new draftMod.IndoorDraftManager();
    const ok = draft.stageRoomUpdate(largeSpace, "hall", { x: 640, y: 400, w: 480, h: 320 });
    assert.equal(ok, true);
    const updated = draft.getWorkingSpace(largeSpace).floors[0].rooms[0];
    assert.equal(updated.x, 640, "Must allow X > 520 when viewbox is 1200x800");
    assert.equal(updated.y, 400, "Must allow Y > 328 when viewbox is 1200x800");
    assert.equal(updated.w, 480);
    assert.equal(updated.h, 320);

    const v1 = draft.stageCycleFurnitureVariant(largeSpace, "hall", 0);
    assert.equal(v1.variant, "linen");
    const v2 = draft.stageCycleFurnitureVariant(largeSpace, "hall", 0);
    assert.equal(v2.variant, "walnut");
    assert.equal(draft.undo(), true);
    assert.equal(draft.getWorkingSpace(largeSpace).floors[0].rooms[0].furniture[0].variant, "linen");
  });
});

describe("6. Engineering Quality Gates", () => {
  it("keeps all floorplan JS modules <= 1,200 lines, valid syntax, 0 bare localStorage, 0 CDN", () => {
    for (const file of fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"))) {
      const full = path.join(JS_DIR, file);
      const src = fs.readFileSync(full, "utf8");
      const lines = src.split(/\r?\n/).length;
      assert.ok(lines <= 1200, `${file} has ${lines} lines (limit 1,200)`);
      execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
      if (file !== "state-store.js") {
        assert.ok(!/\blocalStorage\./.test(src), `Naked localStorage in ${file}`);
      }
      assert.ok(!/cdn\.jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com/i.test(src), `CDN URL in ${file}`);
    }
  });
});

it("Keeps server revisions, redo, and edits made while a room save is in flight separate", () => {
  const space = { space_id: "A", world_id: "city", place_id: "home", layout_rev: 1,
    floors: [{ floor_id: "F1", rooms: [{ room_id: "desk", name: "书房", flooring: "oak_plank", furniture: [] }] }] };
  const draft = new draftMod.IndoorDraftManager();
  assert.equal(draft.stageFlooring(space, "desk", "oak_plank"), false);
  assert.equal(draft.draftSpace, null);
  const current = structuredClone(space);
  current.layout_rev = 2;
  current.floors[0].rooms[0].name = "新书房";
  draft.stageFlooring(current, "desk", "tatami");
  const submitted = draft.buildSavePayload();
  assert.equal(submitted.base_rev, 2);
  assert.equal(submitted.rooms[0].name, "新书房");
  const ticket = draft.beginSave();
  assert.equal(draft.beginSave(), null);
  draft.stageFlooring(current, "desk", "herringbone");
  const saved = { ...current, ...submitted, layout_rev: 3 };
  assert.equal(draft.finishSave(ticket, saved), true);
  assert.equal(draft.buildSavePayload().base_rev, 3);
  assert.equal(draft.buildSavePayload().rooms[0].flooring, "herringbone");
  assert.equal(draft.undo(), true);
  assert.equal(draft.isDirty(), false);
  assert.equal(draft.redo(), true);
  assert.equal(draft.isDirty(), true);
  draft.syncBaseline({ ...saved, layout_rev: 4 });
  assert.equal(draft.conflict, true);
  assert.equal(draft.beginSave(), null);
  draft.cancel();
  const newer = { ...saved, layout_rev: 4 };
  for (let i = 0; i < 40; i++) draft.stageFlooring(newer, "desk", i % 2 ? "tatami" : "oak_plank");
  assert.equal(draft.undoStack.length, 30);
});

it("Allocates real floor levels and places new rooms without overlap or silent replacement", async () => {
  const { overlapsRoom, nextFloor } = await importJs("indoor-geometry.js");
  const space = { space_id: "small", viewbox: "0 0 640 440", floors: [
    { floor_id: "B1", label: "地下室", level: -1, rooms: [] },
    { floor_id: "F1", level: 1, rooms: [] }, { floor_id: "F3", level: 3, rooms: [] },
  ] };
  assert.equal(nextFloor(space.floors).floorId, "F2");
  const draft = new draftMod.IndoorDraftManager();
  assert.equal(draft.stageFloorAdd(space, { label: "B2" }), "B2");
  assert.equal(draft.draftSpace.floors.at(-1).level, -2);
  assert.equal(draft.stageFloorAdd(space, { floorId: "B1", label: "更名" }), false);
  assert.equal(draft.draftSpace.floors[0].label, "地下室");
  for (let i = 1; i < 5; ++i) assert.ok(draft.stageAddRoom(space, "B2", { name: "书房" + i }));
  const rooms = draft.draftSpace.floors.at(-1).rooms;
  assert.equal(rooms.length, 5);
  for (const room of rooms) assert.equal(overlapsRoom(room, rooms), false);
  const cramped = { x: 0, y: 0, w: 100, h: 100, furniture: [{ w: 80, h: 80 }, { w: 80, h: 80 }] };
  assert.equal(editorMod.smartWallSnapFurniture(cramped), null);
});

it("Keeps identity through furniture packing and updates the primary opening with the room", () => {
  const main = { x: 92, y: 240, orientation: "bottom", radius: 20 };
  const side = { x: 304, y: 140, orientation: "right", radius: 18 };
  const room = { room_id: "R", floor_id: "F1", x: 32, y: 48, w: 272, h: 192,
    door: main, doorways: [side, main], anchor: [.2, .3], furniture: [
      { item_id: "l1", type: "lamp", x: 120, y: 64, w: 18, h: 18 },
      { item_id: "s1", type: "sofa", x: 88, y: 90, w: 100, h: 40 },
    ] };
  const space = { space_id: "house", floors: [{ floor_id: "F1", rooms: [room] }] };
  const draft = new draftMod.IndoorDraftManager();
  draft.syncBaseline(space);
  draft.selectFurniture("R", 0);
  draft.stageUpdateRoomFurniture(space, "R", editorMod.smartWallSnapFurniture(room));
  assert.equal(draft.draftSpace.rooms[0].furniture[draft.selectedFurniture.index].item_id, "l1");
  draft.stageRoomUpdate(space, "R", { doorOrientation: "left" });
  const moved = draft.draftSpace.rooms[0];
  assert.deepEqual(moved.doorways[1], moved.door);
  assert.deepEqual(moved.doorways[0], side);
  draft.stageRoomUpdate(space, "R", { x: 160, y: 104 });
  const updated = draft.draftSpace.rooms[0];
  assert.equal(updated.door.x, 160);
  assert.equal(updated.doorways[1].x, 160);
  assert.equal(updated.anchor[0], .4);
  assert.equal(updated.role_anchor.x, 256);
});

it("Projects touch positions after centering a floorplan and rejects a zero-size viewport", async () => {
  const { screenPoint } = await importJs("svg-coordinates.js");
  const vb = { x: 20, y: 30, w: 640, h: 440 };
  const frame = { left: 0, top: 0, width: 320, height: 440 };
  const svg = { getBoundingClientRect: () => frame };
  assert.deepEqual(screenPoint(svg, vb, 160, 165), { x: 340, y: 140 });
  frame.height = 220;
  assert.deepEqual(screenPoint(svg, vb, 160, 55), { x: 340, y: 140 });
  frame.height = 0;
  assert.equal(screenPoint(svg, vb, 160, 55), null);
});

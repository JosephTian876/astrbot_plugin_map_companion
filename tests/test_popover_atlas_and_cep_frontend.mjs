/**
 * Frontend Regression Suite: Indoor Furniture Popover, 3D Atlas Jump & Deep Links.
 * 1. Indoor furniture popover P0+P1 zero-flicker, persistent DOM reuse, note draft preservation,
 *    decoupled memory-fireflies layer, and exact SVG->box pixel projection & 4-quadrant clamping.
 * 2. Memory Galaxy jump popover viewport-safe positioning, view=atlas&tab=vector&dim=3d query,
 *    /api/memory/atlas-jump relay staging, old AstrBot sandbox compatibility (no dead target=_blank),
 *    and inbound ?view=indoor deep-link handling.
 * 3. Strict JS file line limits (every JS <= 1,200L, app.js <= 1,200L, ecosystem-bridge.js <= 600L).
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
const CSS_DIR = path.join(PAGE_DIR, "css");

const importJs = (rel) => import(pathToFileURL(path.join(JS_DIR, rel)).href);
const livingMod = await importJs("indoor-living-effects.js");
const rendererMod = await importJs("indoor-svg-renderer.js");
const navMod = await importJs("ecosystem-nav-helpers.js");
const bridgeMod = await importJs("ecosystem-bridge.js");

function createMiniDom(rootTag = "div") {
  const makeEl = (tag) => {
    const attrs = new Map();
    const classes = new Set();
    const listeners = new Map();
    let _innerHTML = "";
    const styleProps = {};
    const style = new Proxy(styleProps, {
      get(target, prop) {
        if (prop === "setProperty") return (k, v) => { target[k] = String(v); };
        return target[prop];
      },
      set(target, prop, val) {
        target[prop] = val;
        return true;
      },
    });
    const el = {
      tagName: tag.toUpperCase(),
      id: "",
      hidden: false,
      disabled: false,
      value: "",
      textContent: "",
      offsetWidth: 280,
      offsetHeight: 156,
      children: [],
      parentNode: null,
      style,
      innerHtmlWrites: 0,
      classList: {
        add: (...cs) => cs.forEach((c) => c && classes.add(c)),
        remove: (...cs) => cs.forEach((c) => c && classes.delete(c)),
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
        return attrs.get(k) ?? null;
      },
      removeAttribute(k) {
        attrs.delete(k);
      },
      appendChild(child) {
        child.parentNode = this;
        this.children.push(child);
        return child;
      },
      remove() {
        if (this.parentNode) {
          this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
          this.parentNode = null;
        }
      },
      contains(node) {
        if (node === this) return true;
        return this.children.some((c) => c.contains?.(node));
      },
      addEventListener(ev, fn) {
        if (!listeners.has(ev)) listeners.set(ev, []);
        listeners.get(ev).push(fn);
      },
      removeEventListener(ev, fn) {
        const list = listeners.get(ev);
        if (list) listeners.set(ev, list.filter((f) => f !== fn));
      },
      dispatch(ev, payload = {}) {
        (listeners.get(ev) || []).forEach((fn) => fn(payload));
      },
      getBoundingClientRect() {
        return el._rect || { left: 0, top: 0, width: 1200, height: 660 };
      },
      set innerHTML(html) {
        el.innerHtmlWrites += 1;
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
        const parts = sel.split(",").map((s) => s.trim()).filter(Boolean);
        const out = [];
        const walk = (node) => {
          for (const ch of node.children) {
            const matched = parts.some((p) => {
              if (p.startsWith("#")) return ch.id === p.slice(1);
              if (p.startsWith(".")) return ch.classList.contains(p.slice(1));
              const lm = p.match(/^\[data-layer="([^"]+)"\]$/);
              if (lm) return ch.getAttribute("data-layer") === lm[1];
              return ch.tagName === p.toUpperCase();
            });
            if (matched) out.push(ch);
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

const sampleSpace = {
  space_id: "sp_home",
  place_id: "pl_home",
  name: "晨光公寓",
  viewbox: "0 0 640 440",
  layout_rev: 1,
  rooms: [
    {
      room_id: "living_room",
      name: "客厅",
      kind: "living",
      x: 40,
      y: 40,
      w: 280,
      h: 180,
      furniture: [
        { type: "rug", label: "编织地毯", x: 180, y: 80, w: 72, h: 48 },
        { type: "sofa", label: "奶油沙发", x: 60, y: 120, w: 80, h: 36 },
      ],
    },
    {
      room_id: "bedroom",
      name: "卧室",
      kind: "bedroom",
      x: 340,
      y: 230,
      w: 260,
      h: 170,
      furniture: [{ type: "bed", label: "双人床", x: 420, y: 290, w: 96, h: 72 }],
    },
  ],
};

describe("Indoor Furniture Popover P0+P1 Zero-Flicker & Exact Pixel Projection", () => {
  it("CSS orthogonalizes outer positioning from inner GPU reveal (no mcGsPopIn override)", () => {
    const css = fs.readFileSync(path.join(STYLES_DIR, "v24-living.css"), "utf8");
    const mobileCss = fs.readFileSync(path.join(CSS_DIR, "mobile-responsive.css"), "utf8");
    const popBlock = css.slice(css.indexOf(".mc-living-furn-popover {"), css.indexOf(".mc-living-furn-popover.is-pixel-positioned"));
    assert.ok(!popBlock.includes("mcGsPopIn"), "Outer .mc-living-furn-popover MUST NOT use mcGsPopIn animation");
    assert.ok(css.includes("@keyframes mcFurnPopoverReveal"), "Dedicated GPU reveal keyframes must exist");
    assert.ok(css.includes(".mc-living-furn-popover.is-entering > .mc-lfp-surface"), "Reveal animation must target inner surface only");
    assert.ok(css.includes(".mc-living-furn-popover.is-pixel-positioned"), "Pixel-positioned class must reset transform");
    assert.ok(css.includes(".mc-lfp-caret"), "Directional storybook caret must be styled");
    assert.ok(mobileCss.includes(".mc-living-furn-popover .mc-lfp-caret"), "Mobile bottom sheet must hide desktop caret");
  });

  it("computeFurniturePopoverPixelRect compensates xMidYMid meet letterboxing and clamps 4 quadrants", () => {
    // Wide 1200x500 container holding 640x440 SVG -> scale = 500/440 = 1.13636, drawnW = 727.27, offsetX = 236.36
    const svgRect = { left: 8, top: 8, width: 1184, height: 484 };
    const boxRect = { left: 0, top: 0, width: 1200, height: 500 };

    // Top-half furniture (y=40) should flip below and stay inside [10, 1200-280-10]
    const topPos = livingMod.computeFurniturePopoverPixelRect({
      item: { x: 540, y: 28, w: 80, h: 44 },
      vb: { w: 640, h: 440 },
      svgRect,
      boxRect,
      cardWidth: 280,
      cardHeight: 160,
    });
    assert.equal(topPos.placement, "below", "Top-edge furniture must flip below");
    assert.ok(topPos.left >= 10 && topPos.left + 280 <= 1190, `Left out of bounds: ${topPos.left}`);
    assert.ok(topPos.top >= 10 && topPos.top + 160 <= 490, `Top out of bounds: ${topPos.top}`);
    assert.ok(topPos.arrowX >= 18 && topPos.arrowX <= 262, `Caret arrowX out of bounds: ${topPos.arrowX}`);

    // Bottom-half furniture (y=320) should place above and never clip bottom
    const botPos = livingMod.computeFurniturePopoverPixelRect({
      item: { x: 260, y: 310, w: 96, h: 72 },
      vb: { w: 640, h: 440 },
      svgRect,
      boxRect,
      cardWidth: 280,
      cardHeight: 160,
    });
    assert.equal(botPos.placement, "above", "Bottom-half furniture must render above");
    assert.ok(botPos.top >= 10 && botPos.top + 160 <= 490);
    // Letterboxed center x = 8 + (1184 - 640*(484/440))/2 + (260+48)*(484/440) = 8 + 240 + 338.8 = 586.8
    assert.ok(Math.abs(botPos.left + botPos.arrowX - 587) <= 3, "Caret must point directly at letterboxed furniture center");
  });

  it("IndoorSvgRenderer persists popover DOM, preserves note draft across polls, and detaches fireflies from staticKey", () => {
    const { root } = createMiniDom("div");
    const renderer = new rendererMod.IndoorSvgRenderer(root, {});
    const baseState = {
      scope: "private",
      activeView: "indoor",
      activeIndoorSpaceId: "sp_home",
      indoorStudioOpen: false,
      indoorCalibrateMode: false,
      indoor_spaces: [sampleSpace],
      memory_capsules: [],
      place_memories: [],
      scene_snapshot: {
        indoor_space_id: "sp_home",
        place_id: "pl_home",
        room_id: "living_room",
        role_name: "伙伴",
        solar_phase: "afternoon",
        local_time_label: "14:25",
        weather: { code: "clear", condition: "晴", temperature_c: 22 },
      },
      config: { lite_performance_mode: false },
    };

    renderer.render(baseState);
    const initialStaticBuilds = renderer._staticPlanBuildCount;
    assert.equal(initialStaticBuilds, 1);

    // Open popover on rug (living_room, idx 0)
    renderer.focusFurniture("living_room", 0);
    const overlaysSlot = root.querySelector("#mc-indoor-overlays-slot");
    const footerSlot = root.querySelector("#mc-indoor-footer-slot");
    const bannersSlot = root.querySelector("#mc-indoor-banners-slot");
    const popBefore = overlaysSlot.querySelector("#mc-living-furn-popover");
    assert.ok(popBefore, "Popover must mount on focusFurniture");
    const overlayWritesAfterOpen = overlaysSlot.innerHtmlWrites;
    const footerWritesAfterOpen = footerSlot.innerHtmlWrites;
    const bannerWritesAfterOpen = bannersSlot.innerHtmlWrites;

    // Simulate user expanding note composer and typing draft text
    const noteForm = popBefore.querySelector("#mc-lfp-note-form");
    const noteInput = popBefore.querySelector("#input-lfp-note");
    noteForm.hidden = false;
    noteInput.value = "用户未提交的便签草稿";

    // Simulate 3 background 6.5s /api/state polls + 1 async scene/memories return with new memory!
    renderer.render({ ...baseState });
    renderer.render({ ...baseState, scene_snapshot: { ...baseState.scene_snapshot, local_time_label: "14:26" } });
    renderer.render({
      ...baseState,
      memory_capsules: [
        {
          id: "m_rug_1",
          place_id: "pl_home",
          room_id: "living_room",
          room_name: "客厅",
          anchor_item: "编织地毯",
          furniture: "编织地毯",
          title: "午后暖茶",
          content: "在编织地毯上听唱片",
        },
      ],
    });

    assert.equal(root.querySelector("#mc-indoor-overlays-slot"), overlaysSlot, "Incremental patch MUST preserve overlaysSlot");
    assert.equal(overlaysSlot.innerHtmlWrites, overlayWritesAfterOpen, "Same-furniture re-renders MUST perform ZERO overlaysSlot.innerHTML rebuilds");
    assert.equal(overlaysSlot.querySelector("#mc-living-furn-popover"), popBefore, "Popover DOM node reference MUST survive untouched");
    assert.equal(noteForm.hidden, false, "Note form open state MUST survive polls & memory arrival");
    assert.equal(noteInput.value, "用户未提交的便签草稿", "Typed note draft MUST NOT be wiped");
    assert.ok(popBefore.querySelector(".mc-lfp-notes-slot").innerHTML.includes("午后暖茶"), "Notes slot MUST be patched in place");
    assert.equal(renderer._staticPlanBuildCount, initialStaticBuilds, "Memory capsule arrival MUST NOT rebuild static SVG plan");
    assert.equal(footerSlot.innerHtmlWrites, footerWritesAfterOpen, "Unchanged footerSlot MUST skip innerHTML writes");
    assert.equal(bannersSlot.innerHtmlWrites, bannerWritesAfterOpen, "Unchanged bannersSlot MUST skip innerHTML writes");
    renderer.dispose();
  });
});

describe("Memory Galaxy Jump, Viewport-Safe Popover & Old AstrBot Compatibility", () => {
  it("map-views.css anchors .mc-cottage-jump-popover and .mc-gps-help-popover inside viewport above lightbox", () => {
    const css = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
    const block = css.slice(css.indexOf(".mc-gps-help-popover,\n.mc-cottage-jump-popover") !== -1 ? css.indexOf(".mc-gps-help-popover,\n.mc-cottage-jump-popover") : css.indexOf(".mc-gps-help-popover,\r\n.mc-cottage-jump-popover"));
    assert.ok(block.includes("right: 20px;") && block.includes("bottom: 20px;"), "Fixed popovers must set explicit viewport right/bottom coordinates");
    assert.ok(block.includes("--mc-z-lightbox"), "Jump popover must sit above photo lightbox z-index");
  });

  it("buildMemoryGalaxyQuery targets view=atlas&tab=vector&dim=3d and preserves place_name", () => {
    const q = navMod.buildMemoryGalaxyQuery({ geo_place_id: "harbor:apt", place_name: "晨光公寓", world_id: "w1" });
    assert.ok(q.startsWith("?view=atlas&tab=vector&dim=3d&"));
    assert.ok(q.includes("geo_place_id=harbor%3Aapt"));
    assert.ok(q.includes("place_name=%E6%99%A8%E5%85%89%E5%85%AC%E5%AF%93"));
  });

  it("Old AstrBot sandbox (no navigatePluginView) stages intent, hides dead target=_blank, and shows matched count", async () => {
    const { root: body, makeEl } = createMiniDom("body");
    const prevDoc = globalThis.document;
    globalThis.document = {
      body,
      documentElement: { classList: { contains: () => false }, dataset: {} },
      createElement: (t) => makeEl(t),
      getElementById: (id) => body.querySelector(`#${id}`),
      addEventListener: () => {},
      removeEventListener: () => {},
    };
    try {
      const stagedCalls = [];
      const fakeApi = {
        stageMemoryAtlasJump: async (p) => {
          stagedCalls.push(p);
          return { ok: true, installed: true, intent_staged: true, matched_count: 5 };
        },
      };
      const oldAstrBotWin = { AstrBotPluginPage: { apiGet: () => {} }, location: { hostname: "127.0.0.1" } };
      oldAstrBotWin.parent = oldAstrBotWin;

      const res = await bridgeMod.navigateToMemoryGalaxy(
        { geo_place_id: "harbor:apt", place_name: "晨光公寓", world_id: "w1" },
        { apiClient: fakeApi, win: oldAstrBotWin }
      );
      assert.equal(stagedCalls.length, 1);
      assert.equal(stagedCalls[0].view, "atlas");
      assert.equal(stagedCalls[0].dim, "3d");
      assert.equal(res.context, "astrbot_plugin_view_fallback");

      const pop = body.querySelector("#mc-memory-jump-popover");
      assert.ok(pop, "Fallback guide card must mount in viewport");
      assert.ok(pop.innerHTML.includes("5 条记忆"), "Guide card must display real matched memory count");
      assert.ok(pop.innerHTML.includes("记忆面板"), "Guide card must instruct clicking sidebar Memory Panel");
      assert.ok(!pop.innerHTML.includes('target="_blank"'), "Old AstrBot iframe sandbox MUST hide blocked target=_blank link");

      // Uninstalled memory_companion graceful prompt
      const resUninstalled = await bridgeMod.navigateToMemoryGalaxy(
        { geo_place_id: "harbor:apt", place_name: "晨光公寓" },
        { apiClient: { stageMemoryAtlasJump: async () => ({ ok: true, installed: false, matched_count: 0 }) }, win: oldAstrBotWin }
      );
      assert.equal(resUninstalled.context, "memory_not_installed");
      assert.ok(body.querySelector("#mc-memory-jump-popover").innerHTML.includes("未安装记忆插件"));
    } finally {
      globalThis.document = prevDoc;
    }
  });

  it("New AstrBot (with navigatePluginView) passes structured atlas query object directly", async () => {
    const navCalls = [];
    const newWin = {
      AstrBotPluginView: {
        navigatePluginView: async (plugin, page, query) => {
          navCalls.push({ plugin, page, query });
          return { ok: true, navigated: true };
        },
      },
    };
    newWin.parent = newWin;
    const res = await bridgeMod.navigateToMemoryGalaxy(
      { geo_place_id: "harbor:apt", place_name: "晨光公寓" },
      { apiClient: { stageMemoryAtlasJump: async () => ({ ok: true, installed: true, intent_staged: true, matched_count: 3 }) }, win: newWin }
    );
    assert.equal(res.context, "astrbot_plugin_view");
    assert.equal(navCalls.length, 1);
    assert.equal(navCalls[0].plugin, "astrbot_plugin_memory_companion");
    assert.equal(navCalls[0].page, "记忆面板");
    assert.equal(navCalls[0].query.view, "atlas");
    assert.equal(navCalls[0].query.tab, "vector");
    assert.equal(navCalls[0].query.dim, "3d");
    assert.equal(navCalls[0].query.place_name, "晨光公寓");
  });

  it("Inbound ?view=indoor deep-link switches map directly to indoor view", async () => {
    const parsed = bridgeMod.parseMapDeepLink({ search: "?view=indoor" });
    assert.equal(parsed.view, "indoor");
    assert.equal(parsed.hasTarget, true);
    let switched = "";
    const r = await bridgeMod.executeMapDeepLink(parsed, {
      app: { switchView: (v) => { switched = v; } },
      store: { state: { places: [], indoor_spaces: [] }, set() {} },
    });
    assert.equal(r.applied, true);
    assert.equal(switched, "indoor");
  });

  it("Strict JS invariants: every JS <= 1,200L, ecosystem-bridge.js <= 600L, node --check passes", () => {
    const files = fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"));
    for (const f of files) {
      const fp = path.join(JS_DIR, f);
      const lines = fs.readFileSync(fp, "utf8").split(/\r?\n/).length;
      assert.ok(lines <= 1200, `${f} exceeded 1,200 lines (${lines})`);
      if (f === "ecosystem-bridge.js") assert.ok(lines <= 600, `ecosystem-bridge.js exceeded 600 lines (${lines})`);
      execFileSync(process.execPath, ["--check", fp], { stdio: "pipe" });
    }
  });
});

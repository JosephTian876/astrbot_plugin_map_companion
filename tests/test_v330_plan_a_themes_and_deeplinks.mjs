/**
 * Plan A Stage II Frontend Verification Suite:
 * 1. Full 6-Theme Parity with «陪伴小屋» (dawn / courtyard / dusk / night / walnut / contrast)
 *    + exact official color palettes, symmetric tokens, WCAG AA contrast, legacy alias resolution,
 *    6 Chinese theme swatches & parent postMessage / URL ?theme= sync.
 * 2. Hardcoded Hex-Color Hygiene: ZERO scattered #hex colors across all non-token CSS stylesheets.
 * 3. 3-Tier Concentric Radius Guard: 0 raw px border-radius, 0 out-of-:root --mc-radius-*.
 * 4. Bidirectional Map ↔ Memory Galaxy & Map ↔ Cottage Deep Links (hash / query / postMessage).
 * 5. Morning Bedroom «昨夜梦境» Card & Structured Native Extension Co-Presence Pill (0 keyword matching).
 * 6. Strict Invariants: ALL non-vendor JS <= 1,200L, ecosystem-bridge.js <= 600L, node --check,
 *    0 bare localStorage, 0 CDN, 0 CARTO, 0 unlicensed street-builder mentions, 0 personal lore.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

import {
  CANONICAL_THEMES,
  CANONICAL_THEME_IDS,
  THEME_LEGACY_ALIASES,
  resolveCanonicalTheme,
  resolveTileStyleTheme,
  isDarkTheme,
  getThemeLabel,
  readThemeFromSearch,
  extractThemeFromMessage,
  broadcastThemeChange,
  isCottageReturnVisible,
  buildNavigateCottagePayload,
  navigateToCottage,
  extractLastDream,
  shouldShowLastDreamCard,
  renderLastDreamCard,
  resolveSpatialActivityPill,
  renderSpatialActivityPill,
  buildMemoryGalaxyQuery,
  navigateToMemoryGalaxy,
  parseMapDeepLink,
  executeMapDeepLink,
  EcosystemBridgeController,
} from "../pages/陪伴地图/js/ecosystem-bridge.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");
const STYLES_ROOT = path.join(PAGE_ROOT, "styles");
const CSS_ROOT = path.join(PAGE_ROOT, "css");

function walkFiles(dir, exts) {
  const out = [];
  if (!fs.existsSync(dir)) return out;
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, ent.name);
    if (ent.isDirectory()) {
      if (ent.name === "vendor" || ent.name === "node_modules") continue;
      out.push(...walkFiles(full, exts));
    } else if (exts.some((ext) => ent.name.endsWith(ext))) {
      out.push(full);
    }
  }
  return out;
}

function hexToRgb(hex) {
  const m = String(hex || "").trim().match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
  if (!m) return null;
  let raw = m[1];
  if (raw.length === 3) raw = raw.split("").map((c) => c + c).join("");
  const num = parseInt(raw, 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function contrastRatio(hexA, hexB) {
  const lum = ([r, g, b]) => {
    const [rs, gs, bs] = [r, g, b].map((c) => {
      const s = c / 255;
      return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * rs + 0.7152 * gs + 0.0722 * bs;
  };
  const a = hexToRgb(hexA);
  const b = hexToRgb(hexB);
  assert.ok(a && b, `Invalid hex pair: ${hexA} vs ${hexB}`);
  const l1 = lum(a), l2 = lum(b);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

function parseAllThemeSelectors(cssText) {
  const noComments = cssText.replace(/\/\*[\s\S]*?\*\//g, "");
  const themes = {};
  const blockRe = /([^{}]+)\{([^{}]+)\}/g;
  let m;
  while ((m = blockRe.exec(noComments)) !== null) {
    const sel = m[1];
    const body = m[2];
    const names = [...sel.matchAll(/\[data-theme="([a-z0-9_-]+)"\]/g)].map((x) => x[1]);
    if (!names.length) continue;
    const vars = {};
    for (const vm of body.matchAll(/(--mc-[a-z0-9-]+)\s*:\s*([^;]+);/g)) {
      vars[vm[1].trim()] = vm[2].trim();
    }
    if (!Object.keys(vars).length) continue;
    for (const n of names) {
      themes[n] = { ...(themes[n] || {}), ...vars };
    }
  }
  return themes;
}

function createFakeEl(tag = "div") {
  const listeners = new Map();
  const children = [];
  const attrs = new Map();
  const classes = new Set();
  const el = {
    tagName: tag.toUpperCase(),
    id: "",
    className: "",
    hidden: false,
    textContent: "",
    innerHTML: "",
    title: "",
    dataset: {},
    children,
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : f ? classes.add(c) : classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) ?? null,
    removeAttribute: (k) => attrs.delete(k),
    appendChild: (child) => { children.push(child); return child; },
    addEventListener: (ev, fn) => {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    dispatchClick: () => (listeners.get("click") || []).forEach((fn) => fn({ target: el })),
    querySelector: (sel) => {
      if (sel.startsWith("#")) {
        const targetId = sel.slice(1);
        for (const c of children) if (c.id === targetId) return c;
        if (el.innerHTML.includes(`id="${targetId}"`)) {
          if (!el._virtualNodes) el._virtualNodes = new Map();
          if (!el._virtualNodes.has(targetId)) {
            const v = createFakeEl("button");
            v.id = targetId;
            el._virtualNodes.set(targetId, v);
          }
          return el._virtualNodes.get(targetId);
        }
      }
      return null;
    },
  };
  return el;
}

// =====================================================================
// 1. Full 6-Theme Parity with «陪伴小屋» & Legacy Alias Resolution
// =====================================================================

test("Plan A 6-Theme Parity: all 6 canonical themes declared in tokens.css with exact Cottage palettes & WCAG AA contrast", () => {
  const css = fs.readFileSync(path.join(STYLES_ROOT, "tokens.css"), "utf8");
  const themes = parseAllThemeSelectors(css);

  const expectedExact = {
    dawn: { canvas: "#f4f1ea", surface: "#fffdf8", text: "#3b3730", strong: "#282520", accent: "#9a6f45", focus: "#896540", scheme: "light" },
    courtyard: { canvas: "#eef3ec", surface: "#fdfefb", text: "#333a33", strong: "#212822", accent: "#4a7c50", focus: "#46754c", scheme: "light" },
    dusk: { canvas: "#faf1e8", surface: "#fffaf4", text: "#453831", strong: "#312721", accent: "#b85f42", focus: "#a7553b", scheme: "light" },
    night: { canvas: "#15171f", surface: "#22252f", text: "#e5e6ec", strong: "#f5f5f9", accent: "#93a8d8", focus: "#93a8d8", scheme: "dark" },
    walnut: { canvas: "#1d1a16", surface: "#2a2620", text: "#e8e2d6", strong: "#f5f0e6", accent: "#b5926a", focus: "#b5926a", scheme: "dark" },
    contrast: { canvas: "#ffffff", surface: "#ffffff", text: "#000000", strong: "#000000", accent: "#0033cc", focus: "#0033cc", scheme: "light" },
  };

  assert.deepEqual([...CANONICAL_THEME_IDS], ["dawn", "courtyard", "dusk", "night", "walnut", "contrast"]);
  const baseKeys = Object.keys(themes.dawn).filter((k) => !k.startsWith("--mc-hud-")).sort();
  assert.ok(baseKeys.length >= 40, `Expected >=40 core tokens in dawn, got ${baseKeys.length}`);

  for (const [id, spec] of Object.entries(expectedExact)) {
    assert.ok(themes[id], `Missing canonical theme block [data-theme="${id}"]`);
    assert.ok(css.includes(`:root[data-theme="${id}"]`), `Missing :root[data-theme="${id}"]`);
    assert.ok(css.includes(`[data-theme="${id}"]`), `Missing [data-theme="${id}"] preview selector`);
    assert.equal(themes[id]["--mc-canvas"], spec.canvas, `${id} canvas mismatch`);
    assert.equal(themes[id]["--mc-surface"], spec.surface, `${id} surface mismatch`);
    assert.equal(themes[id]["--mc-text"], spec.text, `${id} text mismatch`);
    assert.equal(themes[id]["--mc-text-strong"], spec.strong, `${id} text-strong mismatch`);
    assert.equal(themes[id]["--mc-accent"], spec.accent, `${id} accent mismatch`);
    assert.equal(themes[id]["--mc-focus"], spec.focus, `${id} focus mismatch`);
    assert.equal(themes[id]["--mc-scheme"], spec.scheme, `${id} scheme mismatch`);

    const missing = baseKeys.filter((k) => !(k in themes[id]));
    assert.deepEqual(missing, [], `Canonical theme ${id} missing tokens: ${missing.join(", ")}`);

    const ratioCanvas = contrastRatio(spec.text, spec.canvas);
    const ratioSurface = contrastRatio(spec.strong, spec.surface);
    assert.ok(ratioCanvas >= 4.5, `${id} text/canvas contrast ${ratioCanvas.toFixed(2)} < 4.5`);
    assert.ok(ratioSurface >= 4.5, `${id} text-strong/surface contrast ${ratioSurface.toFixed(2)} < 4.5`);
  }
  assert.ok(contrastRatio("#000000", "#ffffff") >= 20, "contrast theme must hit 21:1");

  // Backward-compatible legacy alias selectors present in CSS
  for (const alias of [
    "muji_paper", "warm_cream", "courtyard_sage", "moss_courtyard",
    "dusk_amber", "amber_dusk", "classical_copper", "starlight_blueprint",
    "midnight_ink", "walnut_study", "high_contrast",
  ]) {
    assert.ok(themes[alias], `Legacy CSS theme alias missing: ${alias}`);
  }
});

test("Plan A Theme Resolver, Switcher UI & Parent Sync: legacy aliases, Chinese labels, ?theme= & postMessage", () => {
  // Legacy alias resolution
  assert.equal(resolveCanonicalTheme("muji_paper"), "dawn");
  assert.equal(resolveCanonicalTheme("warm_cream"), "dawn");
  assert.equal(resolveCanonicalTheme("light"), "dawn");
  assert.equal(resolveCanonicalTheme("courtyard_sage"), "courtyard");
  assert.equal(resolveCanonicalTheme("moss_courtyard"), "courtyard");
  assert.equal(resolveCanonicalTheme("dusk_amber"), "dusk");
  assert.equal(resolveCanonicalTheme("amber_dusk"), "dusk");
  assert.equal(resolveCanonicalTheme("starlight_blueprint"), "night");
  assert.equal(resolveCanonicalTheme("midnight_ink"), "night");
  assert.equal(resolveCanonicalTheme("dark"), "night");
  assert.equal(resolveCanonicalTheme("walnut_study"), "walnut");
  assert.equal(resolveCanonicalTheme("high_contrast"), "contrast");
  assert.equal(resolveCanonicalTheme("unknown_xyz", "courtyard"), "courtyard");

  assert.equal(isDarkTheme("night"), true);
  assert.equal(isDarkTheme("walnut"), true);
  assert.equal(isDarkTheme("walnut_study"), true);
  assert.equal(isDarkTheme("dawn"), false);
  assert.equal(isDarkTheme("contrast"), false);

  assert.equal(resolveTileStyleTheme("dawn"), "muji_paper");
  assert.equal(resolveTileStyleTheme("courtyard"), "courtyard_sage");
  assert.equal(resolveTileStyleTheme("dusk"), "dusk_amber");
  assert.equal(resolveTileStyleTheme("night"), "starlight_blueprint");
  assert.equal(resolveTileStyleTheme("walnut"), "starlight_blueprint");
  assert.equal(resolveTileStyleTheme("contrast"), "muji_paper");

  // Official Chinese labels in registry & index.html
  const expectedLabels = { dawn: "晨雾", courtyard: "庭院", dusk: "暮色", night: "夜读", walnut: "深林", contrast: "高对比" };
  const html = fs.readFileSync(path.join(PAGE_ROOT, "index.html"), "utf8");
  for (const [id, label] of Object.entries(expectedLabels)) {
    assert.equal(getThemeLabel(id), label);
    assert.ok(html.includes(`data-pick-theme="${id}"`), `index.html missing theme swatch for ${id}`);
    assert.ok(html.includes(`<strong>${label}</strong>`), `index.html missing Chinese label ${label}`);
  }
  assert.equal(CANONICAL_THEMES.length, 6);
  assert.ok(Object.keys(THEME_LEGACY_ALIASES).length >= 12);

  // URL ?theme= parsing
  assert.equal(readThemeFromSearch("?theme=walnut"), "walnut");
  assert.equal(readThemeFromSearch("?theme=midnight_ink"), "night");
  assert.equal(readThemeFromSearch("?theme=contrast"), "contrast");
  assert.equal(readThemeFromSearch("?theme=invalid_theme"), null);

  // Parent postMessage ingestion (companion:theme-change, cottage:theme-change, companion-workspace)
  assert.equal(extractThemeFromMessage({ type: "companion:theme-change", theme: "walnut" }), "walnut");
  assert.equal(extractThemeFromMessage({ type: "cottage:theme-change", theme: "moss_courtyard" }), "courtyard");
  assert.equal(extractThemeFromMessage({ channel: "companion-workspace", kind: "theme", theme: "dusk" }), "dusk");
  assert.equal(extractThemeFromMessage({ channel: "companion-workspace", kind: "appearance", appearance: { theme: "contrast" } }), "contrast");
  assert.equal(extractThemeFromMessage({ type: "unrelated" }), null);

  // Outbound postMessage broadcast
  const posted = [];
  const fakeWin = { parent: { postMessage: (msg, origin) => posted.push({ msg, origin }) } };
  const res = broadcastThemeChange("walnut_study", { win: fakeWin });
  assert.equal(res.dispatched, true);
  assert.deepEqual(posted[0], {
    msg: {
      type: "companion:theme-changed",
      channel: "companion-extension",
      source: "map_companion",
      theme: "walnut",
      scheme: "dark",
    },
    origin: "*",
  });
});

// =====================================================================
// 2. Hardcoded Hex-Color Hygiene & 3-Tier Concentric Radius Guard
// =====================================================================

test("Plan A CSS Hygiene: 0 hardcoded #hex in all non-token CSS & 0 raw px border-radius / out-of-:root --mc-radius-*", () => {
  const allCss = walkFiles(PAGE_ROOT, [".css"]);
  assert.ok(allCss.length >= 6, "Expected >=6 CSS files");
  const strictCore = new Set(["tokens.css", "layout.css", "expansion-tuner.css"]);

  for (const file of allCss) {
    const base = path.basename(file);
    const rel = path.relative(REPO_ROOT, file);
    const raw = fs.readFileSync(file, "utf8");
    const noComments = raw.replace(/\/\*[\s\S]*?\*\//g, "");

    // Hex hygiene on all non-token stylesheets
    if (base !== "tokens.css") {
      const hexHits = noComments.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
      assert.deepEqual(hexHits, [], `Hardcoded hex color(s) found in ${rel}: ${hexHits.join(", ")}`);
    }

    // 3-tier concentric radius guard
    const rawPxHits = [];
    for (const m of noComments.matchAll(/border(?:-(?:top|bottom)-(?:left|right))?-radius\s*:\s*([^;{}]+);/gi)) {
      const val = m[1];
      if (strictCore.has(base)) {
        if (/\b\d+(?:\.\d+)?px\b/i.test(val)) rawPxHits.push(m[0].trim());
      } else if (!val.includes("var(") && /\b[1-9]\d*(?:\.\d+)?px\b/i.test(val)) {
        rawPxHits.push(m[0].trim());
      }
    }
    assert.deepEqual(rawPxHits, [], `Raw px border-radius forbidden in ${rel}: ${rawPxHits.join(" | ")}`);

    // Out-of-:root --mc-radius-* scope guard
    let depth = 0, curSel = "", buf = "";
    const outOfRoot = [];
    for (let i = 0; i < noComments.length; i++) {
      const ch = noComments[i];
      if (ch === "{") {
        if (depth === 0) curSel = buf.trim();
        buf = ""; depth++;
      } else if (ch === "}") {
        depth--;
        if (depth === 0) {
          if (/--mc-radius-[a-z0-9-]+\s*:/i.test(buf) && !/^:root\b/.test(curSel)) outOfRoot.push(curSel);
          buf = "";
        }
      } else {
        buf += ch;
      }
    }
    assert.deepEqual(outOfRoot, [], `Out-of-:root --mc-radius-* in ${rel}: ${outOfRoot.join(", ")}`);
  }

  // Verify new Plan A widgets use canonical 3-tier tokens
  const studioCss = fs.readFileSync(path.join(STYLES_ROOT, "world-studio.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(STYLES_ROOT, "layout.css"), "utf8");
  assert.match(studioCss, /\.mc-dream-card\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-panel\)/);
  assert.match(studioCss, /\.mc-dream-toggle\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-control\)/);
  assert.match(layoutCss, /\.mc-cottage-return-btn\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-control\)/);
  assert.match(layoutCss, /\.mc-spatial-activity-pill\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-pill\)/);
});

// =====================================================================
// 3. Bidirectional Map ↔ Cottage & Map ↔ Memory Galaxy Deep Links
// =====================================================================

test("Plan A Deep Links: Cottage return, Memory Galaxy outbound & inbound round-trips", async () => {
  // 3a. Cottage return visibility & postMessage + standalone fallback
  const standaloneWin = {};
  standaloneWin.parent = standaloneWin;
  const embeddedPosted = [];
  const embeddedWin = { parent: { postMessage: (m, o) => embeddedPosted.push({ m, o }) } };

  assert.equal(isCottageReturnVisible({ companion_connected: false }, { win: standaloneWin }), false);
  assert.equal(isCottageReturnVisible({ companion_connected: true }, { win: standaloneWin }), true);
  assert.equal(isCottageReturnVisible({ companion_connected: false }, { win: embeddedWin }), true);

  const sampleState = {
    activeIndoorSpaceId: "space_apt_01",
    selectedPlaceId: "place_home",
    scene_snapshot: { place_id: "place_home", indoor_space_id: "space_apt_01" },
  };
  assert.deepEqual(buildNavigateCottagePayload(sampleState), {
    type: "companion:navigate-cottage",
    source: "map_companion",
    space_id: "space_apt_01",
    place_id: "place_home",
  });

  const embNav = navigateToCottage(sampleState, { win: embeddedWin });
  assert.equal(embNav.dispatched, true);
  assert.equal(embNav.standalone, false);
  assert.equal(embeddedPosted[0].m.type, "companion:navigate-cottage");

  let standaloneToast = "";
  const soloNav = navigateToCottage(sampleState, { win: standaloneWin, onToast: (msg) => { standaloneToast = msg; } });
  assert.equal(soloNav.dispatched, false);
  assert.equal(soloNav.standalone, true);
  assert.ok(standaloneToast.includes("独立地图"), "Standalone fallback must display gentle guidance toast");

  // 3b. Outbound Map -> Memory Galaxy
  const q = buildMemoryGalaxyQuery({ geo_place_id: "pl_cafe", place_name: "角楼咖啡馆", memory_id: "mem_42", world_id: "w_main" });
  assert.ok(q.startsWith("?view=inspect&geo_place_id=pl_cafe"), `Unexpected query: ${q}`);
  assert.ok(q.includes("memory_id=mem_42"));
  assert.ok(q.includes("world_id=w_main"));

  const memPosted = [];
  const memWin = { parent: { postMessage: (m, o) => memPosted.push({ m, o }) } };
  const memRes = navigateToMemoryGalaxy(
    { geo_place_id: "pl_cafe", place_name: "角楼咖啡馆", memory_id: "mem_42", world_id: "w_main" },
    { win: memWin }
  );
  assert.equal(memRes.dispatched, true);
  assert.equal(memPosted[0].m.type, "companion:navigate-memory");
  assert.equal(memPosted[0].m.geo_place_id, "pl_cafe");
  assert.equal(memPosted[0].m.memory_id, "mem_42");
  assert.equal(memPosted[0].m.world_id, "w_main");

  // Verify outbound 「在星图中查看」 wired across place popover, photo lightbox & memory capsule modal
  const bridgeSrc = fs.readFileSync(path.join(JS_ROOT, "ecosystem-bridge.js"), "utf8");
  const photoSrc = fs.readFileSync(path.join(JS_ROOT, "photo-pin-hydrator.js"), "utf8");
  const memModalSrc = fs.readFileSync(path.join(JS_ROOT, "memory-capsule-modal.js"), "utf8");
  assert.ok(bridgeSrc.includes("pop-btn-memory-galaxy") && bridgeSrc.includes("在星图中查看"));
  assert.ok(photoSrc.includes("btn-photo-memory-galaxy") && photoSrc.includes("在星图中查看"));
  assert.ok(memModalSrc.includes("btn-mem-galaxy") && memModalSrc.includes("在星图中查看"));

  // 3c. Inbound Memory Galaxy -> Map (hash, query, hash-precedence, postMessage)
  const fromHash = parseMapDeepLink({ hash: "#world=w2&place=pl_harbor&room=bedroom_main&memory=mem_9" });
  assert.deepEqual(fromHash, { worldId: "w2", placeId: "pl_harbor", roomId: "bedroom_main", memoryId: "mem_9", hasTarget: true });

  const fromQuery = parseMapDeepLink({ search: "?place=pl_park&room=study" });
  assert.deepEqual(fromQuery, { worldId: "", placeId: "pl_park", roomId: "study", memoryId: "", hasTarget: true });

  const hashWins = parseMapDeepLink({ search: "?place=old_p&room=old_r", hash: "#place=new_p" });
  assert.equal(hashWins.placeId, "new_p");
  assert.equal(hashWins.roomId, "old_r");

  const fromMsg = parseMapDeepLink({
    messageData: { type: "companion:navigate-map", world_id: "w3", geo_place_id: "pl_lake", room_id: "balcony", memory_id: "m_77" },
  });
  assert.deepEqual(fromMsg, { worldId: "w3", placeId: "pl_lake", roomId: "balcony", memoryId: "m_77", hasTarget: true });

  // Execute inbound deep link end-to-end
  const events = [];
  const fakeStore = {
    state: {
      scope: "private",
      world: { world_id: "w1" },
      places: [{ place_id: "pl_home", name: "公寓", indoor_space_id: "sp_1" }],
      indoor_spaces: [{ space_id: "sp_1", place_id: "pl_home", rooms: [{ room_id: "bedroom_1", room_type: "bedroom" }] }],
      memory_capsules: [{ memory_id: "mem_9", title: "窗边夜雨" }],
      place_memories: [],
    },
    applyBootstrap: (fresh) => { fakeStore.state.world = fresh.world; events.push("bootstrap:" + fresh.world.world_id); },
    set: (partial, reason) => { Object.assign(fakeStore.state, partial); events.push("set:" + reason); },
    getIndoorSpaceForPlace: () => fakeStore.state.indoor_spaces[0],
  };
  const fakeApp = {
    focusPlaceById: (pid) => events.push("focusPlace:" + pid),
    indoorStudio: {
      syncState: () => events.push("indoorSync"),
      stage: { focusRoom: (rid) => events.push("focusRoom:" + rid) },
    },
    memoryModal: { open: (m) => events.push("openMemory:" + m.memory_id) },
  };
  const fakeApi = { bootstrap: async ({ world_id }) => ({ world: { world_id } }) };

  const execRes = await executeMapDeepLink(
    { worldId: "w2", placeId: "pl_home", roomId: "bedroom_1", memoryId: "mem_9", hasTarget: true },
    { app: fakeApp, store: fakeStore, apiClient: fakeApi }
  );
  assert.deepEqual(execRes, { applied: true, worldSwitched: true, placeFocused: true, roomFocused: true, memoryOpened: true });
  assert.ok(events.includes("bootstrap:w2"));
  assert.ok(events.includes("focusPlace:pl_home"));
  assert.ok(events.includes("focusRoom:bedroom_1"));
  assert.ok(events.includes("openMemory:mem_9"));
  assert.equal(fakeStore.state.activeView, "indoor");
  assert.equal(fakeStore.state.inspectedRoomId, "bedroom_1");
  assert.equal(fakeStore.state.highlightedMemoryId, "mem_9");
});

// =====================================================================
// 4. Morning Bedroom «昨夜梦境» Card & Structured Spatial Activity Pill
// =====================================================================

test("Plan A last_dream Card & Structured Spatial Activity Pill: zero keyword matching & clean hide guards", () => {
  // 4a. last_dream extraction & visibility guards
  assert.equal(extractLastDream({}), null);
  assert.equal(extractLastDream({ last_dream: {} }), null);
  assert.equal(
    extractLastDream({ scope: "group", last_dream: { title: "海边灯塔", summary: "私密梦境" } }),
    null,
    "Group scope must never leak private last_dream"
  );

  const dreamState = {
    scope: "private",
    activeView: "indoor",
    inspectedRoomId: "bedroom_1",
    scene_snapshot: {
      last_dream: { title: "雨夜书店", summary: "在暖黄台灯下一起翻开旧地图集。", mood: "温柔", date: "2026-12-04T07:20:00Z" },
    },
  };
  const space = {
    space_id: "sp_1",
    rooms: [
      { room_id: "bedroom_1", room_type: "bedroom", name: "卧室" },
      { room_id: "kitchen_1", room_type: "kitchen", name: "厨房" },
    ],
  };

  assert.equal(shouldShowLastDreamCard(dreamState, { activeSpace: space }), true);
  assert.equal(shouldShowLastDreamCard({ ...dreamState, inspectedRoomId: null }, { activeSpace: space }), true);
  assert.equal(shouldShowLastDreamCard({ ...dreamState, inspectedRoomId: "kitchen_1" }, { activeSpace: space }), false);
  assert.equal(shouldShowLastDreamCard({ ...dreamState, activeView: "map" }, { activeSpace: space }), false);

  // Render & collapse guard with minimal DOM shim
  const prevDoc = globalThis.document;
  const host = createFakeEl("div");
  globalThis.document = {
    createElement: (tag) => createFakeEl(tag),
    getElementById: (id) => host.children.find((c) => c.id === id) || null,
  };
  try {
    const card = renderLastDreamCard(host, dreamState, { activeSpace: space, collapsed: false });
    assert.ok(card && !card.hidden);
    assert.ok(card.innerHTML.includes("昨夜梦境"));
    assert.ok(card.innerHTML.includes("雨夜书店"));
    assert.ok(card.innerHTML.includes("温柔"));
    assert.ok(card.innerHTML.includes("2026-12-04"));

    const collapsedCard = renderLastDreamCard(host, dreamState, { activeSpace: space, collapsed: true });
    assert.equal(collapsedCard.classList.contains("is-collapsed"), true);
    assert.ok(collapsedCard.innerHTML.includes('aria-expanded="false"'));

    // Hidden cleanly when no last_dream exists
    const hiddenCard = renderLastDreamCard(host, { activeView: "indoor", scene_snapshot: {} }, { activeSpace: space });
    assert.equal(hiddenCard.hidden, true);
  } finally {
    globalThis.document = prevDoc;
  }

  // 4b. Structured spatial_activity pill (ZERO keyword matching!)
  // Free-text prose without structured spatial_activity must return null
  assert.equal(
    resolveSpatialActivityPill({
      scope: "private",
      scene_snapshot: { status_line: "正在客厅沙发一起看电影和下五子棋，同城共处中" },
    }),
    null,
    "Must NEVER match unstructured prose keywords"
  );

  // Structured together watch-party
  const tog = resolveSpatialActivityPill({
    scope: "private",
    scene_snapshot: {
      co_present: true,
      spatial_activity: { source: "together", kind: "watch_party", room_name: "客厅", furniture_label: "客厅沙发" },
    },
  });
  assert.equal(tog?.text, "正在一起看 · 客厅沙发");
  assert.equal(tog?.source, "together");

  // Structured game match
  const gm = resolveSpatialActivityPill({
    scope: "private",
    scene_snapshot: {
      spatial_activity: { source: "game", furniture_label: "茶几棋桌", room_id: "living_1" },
    },
  });
  assert.equal(gm?.text, "对弈中 · 茶几棋桌");
  assert.equal(gm?.tone, "warn");
  assert.equal(gm?.roomId, "living_1");

  // Structured reality same-city + weather delta
  const real = resolveSpatialActivityPill({
    scope: "private",
    scene_snapshot: { same_city: true, reality_care: { same_city: true, delta_label: "同沐微雨" } },
  });
  assert.equal(real?.text, "同城共处中 · 同沐微雨");
  assert.equal(real?.tone, "ok");

  // Group privacy guard
  assert.equal(
    resolveSpatialActivityPill({
      scope: "group",
      scene_snapshot: { same_city: true, spatial_activity: { source: "together", kind: "watch_party" } },
    }),
    null
  );

  // Render pill DOM guard
  const pillEl = createFakeEl("button");
  const txtEl = createFakeEl("span");
  txtEl.id = "topbar-spatial-activity-text";
  pillEl.appendChild(txtEl);
  const activeInfo = renderSpatialActivityPill(pillEl, {
    scope: "private",
    scene_snapshot: { spatial_activity: { source: "together", kind: "watch_party" } },
  });
  assert.ok(activeInfo && pillEl.hidden === false);
  assert.equal(txtEl.textContent, "正在一起看 · 客厅沙发");

  renderSpatialActivityPill(pillEl, { scope: "private", scene_snapshot: {} });
  assert.equal(pillEl.hidden, true);

  // EcosystemBridgeController class sanity
  assert.equal(typeof EcosystemBridgeController, "function");
});

// =====================================================================
// 4b. Cross-Stack Backend <-> Frontend Contract (Stage II + Port 18768 + SSE)
// =====================================================================

test("Plan A Cross-Stack Contract: backend spatial_activity/reality_care/SSE shape & default port 18768 parity", async () => {
  // Exact backend build_spatial_activity + compute_weather_delta_care payload shapes
  const backendRealityFallback = resolveSpatialActivityPill({
    scope: "private",
    reality_care: {
      same_city: true,
      delta_temperature_c: 6.5,
      delta_label: "温差 +6.5°C",
      care_tip: "同城共处中 · 温差 +6.5°C",
    },
    scene_snapshot: { place_id: "pl_home", room_id: "living_1" },
  });
  assert.equal(backendRealityFallback?.source, "reality");
  assert.equal(backendRealityFallback?.text, "同城共处中 · 温差 +6.5°C");
  assert.equal(backendRealityFallback?.tooltip, "同城共处中 · 温差 +6.5°C");

  // Numeric-only reality_care fallback without pre-formatted delta_label
  const numericOnly = resolveSpatialActivityPill({
    scope: "private",
    reality_care: { same_city: true, delta_temperature_c: -4.0 },
    scene_snapshot: {},
  });
  assert.equal(numericOnly?.text, "同城共处中 · 温差 -4.0°C");

  // SSE subscription & routing for spatial_activity & room_sync_updated
  const sseMod = await import(pathToFileURL(path.join(JS_ROOT, "sse-sync-client.js")).href);
  assert.ok(sseMod.SSE_EVENT_TYPES.includes("spatial_activity"));
  assert.ok(sseMod.SSE_EVENT_TYPES.includes("room_sync_updated"));
  const patched = [];
  const fakeStore = {
    state: { scope: "private" },
    applyLivePatch: (data, reason) => patched.push({ data, reason }),
  };
  sseMod.routeSseEventToApp(null, fakeStore, {
    type: "spatial_activity",
    data: { spatial_activity: { source: "together", active: true }, reality_care: { same_city: true } },
  });
  sseMod.routeSseEventToApp(null, fakeStore, {
    type: "room_sync_updated",
    data: { room_sync: { schema: "companion.room-sync.v1", decor_style: "cabin" } },
  });
  assert.equal(patched.length, 2);
  assert.equal(patched[0].reason, "spatial_activity");
  assert.equal(patched[1].data.cottage_room_sync.decor_style, "cabin");

  // Default standalone port 18768 parity across backend schema/defaults & frontend transport
  const schema = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, "_conf_schema.json"), "utf8"));
  assert.equal(schema.standalone_port.default, 18768);
  const cfgPy = fs.readFileSync(path.join(REPO_ROOT, "core", "config_defaults.py"), "utf8");
  assert.match(cfgPy, /DEFAULT_STANDALONE_PORT\s*:\s*int\s*=\s*18768/);
  for (const relJs of ["app.js", "map-engine-manager.js", "map-tile-transport.js", "sse-sync-client.js", "standalone-fullscreen.js"]) {
    const jsSrc = fs.readFileSync(path.join(JS_ROOT, relJs), "utf8");
    assert.ok(jsSrc.includes("18768"), `${relJs} must default standalone port to 18768`);
  }
});

// =====================================================================
// 5. Strict Frontend Invariants (JS <= 1200L, bridge <= 600L, syntax, hygiene)
// =====================================================================

test("Plan A Strict Frontend Invariants: JS <=1200L, ecosystem-bridge.js <=600L, node --check, 0 bare localStorage / CDN / CARTO / lore", () => {
  const jsFiles = walkFiles(PAGE_ROOT, [".js"]);
  assert.ok(jsFiles.length >= 25, "Expected >=25 non-vendor JS files");

  const bridgePath = path.join(JS_ROOT, "ecosystem-bridge.js");
  const bridgeLines = fs.readFileSync(bridgePath, "utf8").split(/\r?\n/).length;
  assert.ok(bridgeLines <= 600, `ecosystem-bridge.js must be <= 600L, got ${bridgeLines}L`);

  const FORBIDDEN_LORE_RE = /清野|星野|铃木|佐藤|铃鹿|浅仓|秋叶原|涩谷|新宿|神保町/;
  const CDN_RE = /https?:\/\/(?:unpkg\.com|cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com|fonts\.googleapis\.com)/i;
  const UNLICENSED_BUILDER_RE = new RegExp(["Cozy", "Street", "Builder"].join(""));

  for (const file of jsFiles) {
    const rel = path.relative(REPO_ROOT, file);
    const src = fs.readFileSync(file, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${rel} exceeds 1200L hard cap (${lines}L)`);

    execFileSync(process.execPath, ["--check", file], { stdio: "pipe" });

    assert.equal(CDN_RE.test(src), false, `Forbidden CDN URL in ${rel}`);
    assert.equal(/basemaps\.cartocdn\.com/i.test(src), false, `Forbidden CARTO URL in ${rel}`);
    assert.equal(UNLICENSED_BUILDER_RE.test(src), false, `Forbidden unlicensed street builder mention in ${rel}`);
    assert.equal(FORBIDDEN_LORE_RE.test(src), false, `Forbidden personal lore in ${rel}`);

    if (path.basename(file) !== "state-store.js") {
      const noComments = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
      assert.equal(/\blocalStorage\b/.test(noComments), false, `Bare localStorage forbidden in ${rel}`);
    }
  }
});

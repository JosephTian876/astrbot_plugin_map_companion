/**
 * Phase 2 · Map Frontend Commit 2 Tests (PR-M4):
 * 1. 6-theme frosted paper-glass --mc-hud-* tokens (no hardcoded #091122 / #2e84f2 default)
 * 2. Smooth dark-glass switching ONLY on dark themes or dark basemaps (.is-dark-basemap / .is-globe-space)
 * 3. @media (prefers-reduced-transparency: reduce) 0.95+ high-opacity accessibility fallback
 * 4. Canvas floating overlays decluttered from 10 groups to <= 5 groups + expandable ⋯ & 视图与天光 popovers
 * 5. Honest raster_fallback badge & non-active 3D Buildings highlight
 * 6. Plain-Chinese user-facing UI copy (zero PMTiles / MCBP2 / A2UI / CEP v2 / JEV / DPR jargon)
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");

const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

function createFakeEl(tag = "div") {
  const cls = new Set();
  const listeners = new Map();
  const attrs = new Map();
  const el = {
    tagName: String(tag).toUpperCase(),
    id: "",
    className: "",
    textContent: "",
    innerHTML: "",
    title: "",
    hidden: false,
    dataset: {},
    style: {},
    children: [],
    parentElement: null,
    classList: {
      add: (...names) => {
        for (const n of names) if (n) cls.add(n);
        el.className = [...cls].join(" ");
      },
      remove: (...names) => {
        for (const n of names) cls.delete(n);
        el.className = [...cls].join(" ");
      },
      toggle: (n, force) => {
        const next = force === undefined ? !cls.has(n) : Boolean(force);
        if (next) cls.add(n);
        else cls.delete(n);
        el.className = [...cls].join(" ");
        return next;
      },
      contains: (n) => cls.has(n),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => (attrs.has(k) ? attrs.get(k) : null),
    appendChild(ch) {
      ch.parentElement = el;
      el.children.push(ch);
      return ch;
    },
    append(...nodes) {
      for (const n of nodes) if (n && typeof n === "object") el.appendChild(n);
    },
    contains(target) {
      if (target === el) return true;
      return el.children.some((c) => typeof c.contains === "function" && c.contains(target));
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatchEvent(ev) {
      const event = { target: el, stopPropagation() {}, preventDefault() {}, ...ev };
      for (const fn of listeners.get(event.type) || []) fn(event);
    },
    click() {
      el.dispatchEvent({ type: "click" });
    },
  };
  return el;
}

test("tokens.css rewrites --mc-hud-* to 6-theme paper-glass with dark-basemap switch & prefers-reduced-transparency 0.95+", () => {
  const tokens = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  const lines = tokens.split(/\r?\n/).length;
  assert.ok(lines <= 1150, `tokens.css must stay <= 1150L, got ${lines}L`);

  // No hardcoded #091122 black bar or #2e84f2 electric blue anywhere in tokens.css
  assert.equal(tokens.includes("#091122"), false, "Hardcoded #091122 dark HUD bar must be removed");
  assert.equal(tokens.includes("#2e84f2"), false, "Hardcoded #2e84f2 electric blue must be removed");
  assert.equal(tokens.includes("#64e3ff"), false, "Hardcoded #64e3ff neon cyan must be removed");

  // Default :root paper-glass tokens derive from active theme --mc-* variables
  assert.match(tokens, /--mc-hud-surface:\s*var\(--mc-surface-raised\);/);
  assert.match(tokens, /--mc-hud-glass-bg:\s*color-mix\(in srgb,\s*var\(--mc-surface-raised\)\s*86%,\s*transparent\);/);
  assert.match(tokens, /--mc-hud-accent-solid:\s*var\(--mc-accent-solid\);/);
  assert.match(tokens, /--mc-hud-on-accent:\s*var\(--mc-on-solid\);/);

  // Dark theme & dark basemap override block present
  assert.ok(tokens.includes("#map-layer-world.is-dark-basemap"));
  assert.ok(tokens.includes("#map-layer-world.is-globe-space"));
  assert.ok(tokens.includes(':root[data-theme="night"]'));
  assert.ok(tokens.includes(':root[data-theme="walnut"]'));

  // prefers-reduced-transparency: reduce high-opacity accessibility fallback (0.95+)
  assert.match(tokens, /@media\s*\(prefers-reduced-transparency:\s*reduce\)/);
  assert.match(tokens, /@media\s*\(prefers-reduced-transparency:\s*reduce\)[\s\S]*0\.95/);
});

test("map-hud-declutter keeps <= 5 overlay groups, folds ⋯ tools & 视图与天光 popovers, and syncs dark basemap", async () => {
  const {
    DESKTOP_CANVAS_OVERLAY_GROUPS,
    syncMapDarkBasemapClass,
    mountViewportSolarPopover,
    mountCompactToolsMoreCluster,
  } = await importJs("map-hud-declutter.js");

  assert.ok(DESKTOP_CANVAS_OVERLAY_GROUPS.length <= 5, `Overlay groups must be <= 5, got ${DESKTOP_CANVAS_OVERLAY_GROUPS.length}`);

  // Dark basemap toggle: light on vector3d/classic/offline, dark on satellite/sentinel2/night
  const wl = createFakeEl("div");
  assert.equal(syncMapDarkBasemapClass(wl, { layerMode: "vector3d" }), false);
  assert.equal(wl.classList.contains("is-dark-basemap"), false);
  assert.equal(syncMapDarkBasemapClass(wl, { layerMode: "satellite" }), true);
  assert.equal(wl.classList.contains("is-dark-basemap"), true);
  assert.equal(syncMapDarkBasemapClass(wl, { layerMode: "night" }), true);
  assert.equal(syncMapDarkBasemapClass(wl, { layerMode: "satellite", offlineActive: true }), false);
  assert.equal(wl.classList.contains("is-dark-basemap"), false);

  const prevDoc = globalThis.document;
  const docListeners = new Map();
  globalThis.document = {
    createElement: (t) => createFakeEl(t),
    addEventListener: (type, fn) => {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener: (type, fn) => docListeners.get(type)?.delete(fn),
    dispatchEvent: (ev) => {
      for (const fn of docListeners.get(ev.type) || []) fn(ev);
    },
  };
  try {
    const on = (el, ev, fn) => el.addEventListener(ev, fn);

    // Viewport + Solar popover starts collapsed, toggles cleanly & closes on Escape
    const topRight = createFakeEl("div");
    const vpRow = createFakeEl("div");
    const solarBadge = createFakeEl("div");
    const vpMenu = mountViewportSolarPopover(topRight, { vpRow, solarBadge, on });
    assert.equal(vpMenu.popover.hidden, true);
    vpMenu.trigger.click();
    assert.equal(vpMenu.popover.hidden, false);
    assert.equal(vpMenu.trigger.getAttribute("aria-expanded"), "true");
    globalThis.document.dispatchEvent({ type: "keydown", key: "Escape" });
    assert.equal(vpMenu.popover.hidden, true);

    // Bottom-right cluster keeps 4 primary controls (3 core + ⋯) and folds 7 advanced tools into popover
    const cluster = createFakeEl("div");
    const rightHud = createFakeEl("div");
    const telemetry = createFakeEl("div");
    const primary = [createFakeEl("button"), createFakeEl("button"), createFakeEl("div")];
    const overflow = [
      { el: createFakeEl("button"), label: "360° 街景" },
      { el: createFakeEl("button"), label: "环绕巡航" },
      { el: createFakeEl("button"), label: "手气不错" },
      { el: createFakeEl("button"), label: "测距面积" },
      { el: createFakeEl("button"), label: "飞往我的位置" },
      { el: createFakeEl("button"), label: "飞往伙伴" },
      { el: createFakeEl("button"), label: "快捷键引导" },
    ];
    const more = mountCompactToolsMoreCluster(cluster, rightHud, {
      primaryControls: primary,
      overflowItems: overflow,
      telemetry,
      on,
    });
    assert.equal(cluster.children.length, 4, "Bottom-right primary cluster must have exactly 4 controls (2D/3D, compass, zoom, ⋯)");
    assert.equal(more.popover.hidden, true);
    assert.equal(telemetry.classList.contains("is-compact"), true);
    more.btnMore.click();
    assert.equal(more.popover.hidden, false);
    globalThis.document.dispatchEvent({ type: "keydown", key: "Escape" });
    assert.equal(more.popover.hidden, true);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test("Honest raster_fallback labeling & non-active 3D Buildings highlight + plain-Chinese visible UI copy", async () => {
  const { MapEngineManager } = await importJs("map-engine-manager.js");
  const mgr = Object.create(MapEngineManager.prototype);
  mgr.terrainEnabled = false;
  mgr.terrainDegraded = false;
  const fbBadge = mgr._badgeForStyleMode("raster_fallback");
  assert.equal(fbBadge, "标准平面底图（点击切换卫星/手绘或配置代理开 3D）");
  assert.equal(fbBadge.includes("免费 3D 地球"), false);

  const hudSrc = fs.readFileSync(path.join(JS_DIR, "map-google-earth-hud.js"), "utf8");
  assert.ok(hudSrc.includes('resolvedStyleMode === "raster_fallback"'));
  assert.ok(hudSrc.includes('isRasterFallback ? "平面底图"'));

  // Zero developer jargon (PMTiles / MCBP2 / A2UI / CEP v2 / JEV / DPR) in visible index.html & launcher UI
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const visibleHtml = html.replace(/<!--[\s\S]*?-->/g, "").replace(/<script[\s\S]*?<\/script>/gi, "");
  assert.equal(/\b(PMTiles|MCBP2|A2UI|CEP\s*v2|JEV|DPR)\b/i.test(visibleHtml), false, "index.html visible text must contain 0 developer jargon");

  const bridgeSrc = fs.readFileSync(path.join(JS_DIR, "v241-cinema-bridge.js"), "utf8");
  assert.equal(/\bDPR\b/.test(bridgeSrc), false, "v241-cinema-bridge.js launcher must not expose DPR jargon");

  // Map Views CSS must not contain hardcoded dark navy HUD bars or electric blue active button
  const mvCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  assert.equal(mvCss.includes("rgba(14, 21, 36, 0.93)"), false);
  assert.equal(mvCss.includes("rgba(24, 98, 184, 0.94)"), false);
  assert.match(mvCss, /#view-map:has\(#map-layer-world\.is-active\.has-ge-hud\)\s*\.mc-map-pill-group\s*\{\s*display:\s*none;/);
  assert.match(mvCss, /@media\s*\(prefers-reduced-transparency:\s*reduce\)/);
});

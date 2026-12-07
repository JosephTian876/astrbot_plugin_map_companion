/**
 * Wave 3 Frontend Sync & UI Polish Regression Suite:
 * 1. Full 3D 空间 -> 室内空间 alignment across UI
 * 2. Itinerary boot refresh un-gated from onboarding_completed + dict timeline unpacking
 * 3. Top-level standalone_port persistence & Dashboard iframe port precedence
 * 4. Sleeping cat SVG outer translate <g> / inner breathing .mc-life-cat-sleep separation
 * 5. Sky resonance ribbon sidebar compact mode (0 duplicate connector, thousands separator)
 * 6. Indoor view state-aware #btn-sidebar-indoor hiding
 * 7. Unambiguous GPS status pill copy (手机定位未开启)
 * 8. Scene toast clearance, single-row scene toolbar & default map camera safe padding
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
const STYLES_ROOT = path.join(PAGE_ROOT, "styles");

function makeFakeEl(tag = "div") {
  const classes = new Set();
  const listeners = new Map();
  const attrs = new Map();
  const el = {
    tagName: tag.toUpperCase(),
    id: "",
    textContent: "",
    _innerHTML: "",
    hidden: false,
    title: "",
    clientWidth: 0,
    dataset: {},
    style: { setProperty() {}, removeProperty() {} },
    children: [],
    isConnected: true,
    classList: {
      add(...xs) { xs.forEach((x) => classes.add(x)); },
      remove(...xs) { xs.forEach((x) => classes.delete(x)); },
      toggle(x, f) {
        if (f === undefined) {
          if (classes.has(x)) { classes.delete(x); return false; }
          classes.add(x); return true;
        }
        if (f) classes.add(x); else classes.delete(x);
        return Boolean(f);
      },
      contains(x) { return classes.has(x); },
    },
    get className() { return [...classes].join(" "); },
    set className(v) { classes.clear(); String(v || "").split(/\s+/).filter(Boolean).forEach((x) => classes.add(x)); },
    get innerHTML() { return this._innerHTML; },
    set innerHTML(v) { this._innerHTML = String(v ?? ""); this.children = []; },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    append(...nodes) { this.children.push(...nodes); },
    appendChild(n) { this.children.push(n); return n; },
    addEventListener(ev, fn) { listeners.set(ev, fn); },
    querySelector(sel) {
      const m = (node) => {
        if (sel.startsWith("#")) return node.id === sel.slice(1);
        if (sel.startsWith(".")) return node.classList.contains(sel.slice(1));
        return false;
      };
      const stack = [...this.children];
      while (stack.length) {
        const n = stack.shift();
        if (m(n)) return n;
        if (n.children) stack.push(...n.children);
      }
      return null;
    },
    querySelectorAll() { return []; },
  };
  return el;
}

test("Wave 3 #1: 0 occurrences of 3D 空间 in pages/陪伴地图 and 室内空间 used consistently", () => {
  const walk = (dir) => {
    const out = [];
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        if (ent.name === "vendor") continue;
        out.push(...walk(full));
      } else if (/\.(html|js|mjs|css)$/.test(ent.name)) {
        out.push(full);
      }
    }
    return out;
  };
  const hits = [];
  for (const file of walk(PAGE_ROOT)) {
    const txt = fs.readFileSync(file, "utf8");
    if (/3D\s*空间/.test(txt)) hits.push(path.relative(REPO_ROOT, file));
  }
  assert.deepEqual(hits, [], `Outdated 3D 空间 found in: ${hits.join(", ")}`);
  const html = fs.readFileSync(path.join(PAGE_ROOT, "index.html"), "utf8");
  assert.ok(html.includes("<span>室内空间</span>"), "Top triad tab must display 室内空间");
});

test("Wave 3 #2 & #3: Dict timeline unpacking, standalone_port top-level persistence, and un-gated itinerary boot", async () => {
  const { normalizeTimelinePayload, store } = await import("../pages/陪伴地图/js/state-store.js");
  const unpacked = normalizeTimelinePayload({
    yesterday: [{ log_id: "y1", place_id: "p1", day_offset: -1, time_label: "18:00", summary: "黄昏散步" }],
    today: [{ log_id: "t1", place_id: "p1", day_offset: 0, time_label: "14:00", summary: "练琴" }],
    tomorrow: [{ log_id: "m1", place_id: "p2", day_offset: 1, time_label: "10:30", summary: "计划外出" }],
    items: [{ log_id: "t1", place_id: "p1", day_offset: 0, time_label: "14:00", summary: "练琴" }],
  });
  assert.equal(unpacked.length, 3, "Must merge yesterday/today/tomorrow and deduplicate items");
  assert.deepEqual(unpacked.map((x) => x.log_id), ["y1", "t1", "m1"]);
  assert.deepEqual(normalizeTimelinePayload([{ log_id: "a1", day_offset: 0 }]).length, 1);

  store.applyBootstrap({
    world: { world_id: "w_test", name: "测试世界", mode: "real", role_id: "r1", role_name: "星屿" },
    places: [{ place_id: "p1", name: "公寓", city: "海湾城", lat: 35.0, lng: 135.0 }],
    edges: [],
    indoor_spaces: [],
    presence: { current_place_id: "p1", state: "staying" },
    scene_snapshot: { place_id: "p1", place_name: "公寓", city: "海湾城", status: "staying" },
    standalone_port: 18765,
    standalone_enabled: true,
    timeline: {
      yesterday: [],
      today: [{ log_id: "t_live", place_id: "p1", day_offset: 0, time_label: "15:00", summary: "午后练习" }],
      tomorrow: [{ log_id: "m_live", place_id: "p1", day_offset: 1, time_label: "10:30", summary: "明日计划" }],
      items: [],
    },
  });
  assert.equal(store.state.standalone_port, 18765, "Top-level standalone_port must be persisted in store");
  assert.equal(store.state.standalone_enabled, true);
  assert.equal(store.state.timeline.length, 2, "Dict timeline must populate store.state.timeline");

  const appSrc = fs.readFileSync(path.join(JS_ROOT, "app.js"), "utf8");
  assert.equal(/if\s*\([^)]*onboarding_completed[^)]*\)\s*\{\s*this\.ensureCinemaControllers/.test(appSrc), false, "hydrateV241OnBoot must not be gated by onboarding_completed");
  const sseSrc = fs.readFileSync(path.join(JS_ROOT, "sse-sync-client.js"), "utf8");
  const engSrc = fs.readFileSync(path.join(JS_ROOT, "map-engine-manager.js"), "utf8");
  assert.ok(sseSrc.includes("store.state.standalone_port ?? store.state.config?.standalone_port"));
  assert.ok(appSrc.includes("store.state.standalone_port ?? store.state.config?.standalone_port"));
  assert.ok(engSrc.includes("this.state?.standalone_port ?? this.state?.config?.standalone_port"));
});

test("Wave 3 #4: Sleeping cat separates outer translate <g> from inner .mc-life-cat-sleep", async () => {
  const { renderFurnitureItem } = await import("../pages/陪伴地图/js/indoor-furniture-art.js");
  const svg = renderFurnitureItem({ type: "rug", x: 120, y: 180, w: 96, h: 64, label: "地毯" }, false, { withCat: true });
  assert.ok(svg.includes('class="mc-life-cat-anchor" transform="translate('), "Outer anchor <g> must hold SVG translate");
  assert.ok(svg.includes('<g class="mc-life-cat-sleep">'), "Inner <g> must hold breathing class without SVG transform");
  assert.equal(/class="[^"]*mc-life-cat-sleep[^"]*"[^>]*transform="translate/.test(svg), false, "Animated cat <g> must never carry SVG transform attribute");
});

test("Wave 3 #5: Sky resonance ribbon formats thousands & omits duplicate connector in compact sidebar", async () => {
  const { buildDualCityResonanceModel } = await import("../pages/陪伴地图/js/map-synergy-hud.js");
  const { renderSkyResonanceRibbon } = await import("../pages/陪伴地图/js/sky-resonance-ribbon.js");
  const sampleState = {
    scope: "private",
    user_home: { city: "杭州", timezone: "Asia/Shanghai", lat: 30.27, lng: 120.15 },
    user_live_context: { weather: { condition: "晴", temperature_c: 12 } },
    scene_snapshot: {
      role_name: "星屿伙伴",
      city: "海湾城",
      timezone: "Asia/Shanghai",
      local_time_label: "15:00 CST",
      weather: { condition: "晴间多云", temperature_c: -3 },
      distance_arc: { user_city: "杭州", user_timezone: "Asia/Shanghai", distance_km: 7421, timezone_diff_hours: 0, timezone_mode: "follow_user" },
    },
  };
  const dc = buildDualCityResonanceModel(sampleState);
  assert.ok(dc.connector.includes("7,421 km"), `Expected thousands separator in ${dc.connector}`);

  const prevDoc = globalThis.document;
  globalThis.document = { createElement: (t) => makeFakeEl(t) };
  try {
    const host = makeFakeEl("div");
    host.clientWidth = 252;
    const btn = makeFakeEl("button");
    btn.className = "mc-sky-ribbon";
    const qcSlot = makeFakeEl("div");
    qcSlot.className = "mc-sky-ribbon-qc-slot";
    const wrap = makeFakeEl("div");
    wrap.className = "mc-sky-ribbon-wrap";
    wrap.append(btn, qcSlot);
    host.append(wrap);

    renderSkyResonanceRibbon(host, sampleState, { compact: true, hideConnector: true });
    assert.ok(btn.classList.contains("is-compact"), "Compact class must be applied");
    assert.ok(btn.classList.contains("is-split-clean"), "Split-clean class must be applied");
    assert.equal(btn.innerHTML.includes("mc-sky-ribbon-connector"), false, "Compact sidebar ribbon must omit duplicate center connector");
    assert.ok(btn.innerHTML.includes("is-bridge"), "Compact ribbon must use non-overlapping center bridge arc");
  } finally {
    globalThis.document = prevDoc;
  }
});

test("Wave 3 #6, #7, #8: Indoor button visibility, clear GPS pill copy, scene CSS & camera safe padding", async () => {
  const uiSrc = fs.readFileSync(path.join(JS_ROOT, "ui-panels.js"), "utf8");
  assert.ok(uiSrc.includes('indoorBtn.hidden = !hasIndoor || state.activeView === "indoor"'), "Must hide #btn-sidebar-indoor when activeView === indoor");

  const { resolveUserMarkerDisplayState } = await import("../pages/陪伴地图/js/map-marker-reconciler.js");
  const disp = resolveUserMarkerDisplayState({
    scope: "private",
    user_home: { city: "杭州市", lat: 30.27, lng: 120.15 },
  }, null);
  assert.equal(disp.statusPill, "手机定位未开启 · 常驻城市");
  assert.ok(disp.staleHint.includes("手机定位未开启"));
  assert.equal(disp.statusPill.startsWith("离线"), false, "Must not lead with ambiguous 离线");

  const layoutCss = fs.readFileSync(path.join(STYLES_ROOT, "layout.css"), "utf8");
  assert.match(layoutCss, /:root\[data-active-view="scene"\]\s+\.mc-toast-stack\s*\{[^}]*bottom\s*:\s*164px/);

  const sceneCss = fs.readFileSync(path.join(STYLES_ROOT, "scene-stage.css"), "utf8");
  assert.match(sceneCss, /\.mc-scene-top-tools\s*\{[^}]*flex-wrap\s*:\s*nowrap/);

  const { resolveDefaultMapCameraPadding, buildCinematicFlyOptions } = await import("../pages/陪伴地图/js/map-cinematic-camera.js");
  const streetPad = resolveDefaultMapCameraPadding(14.5);
  assert.ok(streetPad.right >= 120 && streetPad.bottom >= 80, "Desktop street camera padding must reserve space for FAB and bottom controls");
  const globePad = resolveDefaultMapCameraPadding(3.0);
  assert.equal(globePad.right, 24, "Globe zoom must keep symmetrical padding");
  const flyOpts = buildCinematicFlyOptions({ center: [16.36, 48.21], zoom: 14.5 });
  assert.ok(flyOpts.padding && flyOpts.padding.right >= 120);
});

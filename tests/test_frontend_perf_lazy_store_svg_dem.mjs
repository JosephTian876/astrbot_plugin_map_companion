/**
 * Frontend Critical-Path Performance, Lazy Loading, Batched Hydration,
 * Memoized Indoor SVG & Deduplicated DEM Source Verification Suite.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

function traceStaticBootGraph(entryFile) {
  const seen = new Map();
  const queue = [path.resolve(entryFile)];
  const importRe = /^\s*import\s+(?:[^;\n]*?\s+from\s+)?["']([^"']+)["']/gm;
  while (queue.length) {
    const cur = queue.shift();
    if (seen.has(cur) || !fs.existsSync(cur)) continue;
    const text = fs.readFileSync(cur, "utf8");
    seen.set(cur, Buffer.byteLength(text, "utf8"));
    for (const m of text.matchAll(importRe)) {
      const rel = m[1];
      if (!rel.startsWith(".")) continue;
      const nxt = path.resolve(path.dirname(cur), rel);
      if (!seen.has(nxt)) queue.push(nxt);
    }
  }
  return seen;
}

test("Boot critical path: <=10 modulepreload, <=450KB static JS graph, 8 non-boot panels lazy-imported", async () => {
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const preloads = html.match(/<link[^>]+rel=["']modulepreload["'][^>]*>/g) || [];
  assert.ok(preloads.length <= 10, `Expected <= 10 modulepreload tags, got ${preloads.length}`);

  const graph = traceStaticBootGraph(path.join(JS_DIR, "app.js"));
  const totalBytes = [...graph.values()].reduce((a, b) => a + b, 0);
  assert.ok(
    totalBytes <= 450 * 1024,
    `Static boot JS graph must be <= 450 KB, got ${(totalBytes / 1024).toFixed(1)} KB`
  );

  const lazyModules = [
    "map-art-studio.js",
    "indoor-studio-controller.js",
    "model-settings-panel.js",
    "travel-album.js",
    "global-search.js",
    "offline-packs-ui.js",
    "scene-art-gallery.js",
    "memory-capsule-modal.js",
  ];
  const staticNames = new Set([...graph.keys()].map((p) => path.basename(p)));
  const lazySrc = fs.readFileSync(path.join(JS_DIR, "lazy-controllers.js"), "utf8");
  for (const mod of lazyModules) {
    assert.equal(staticNames.has(mod), false, `${mod} must NOT be statically imported at boot`);
    const escaped = mod.replace(/\./g, "\\.");
    assert.ok(
      new RegExp(`import\\(["']\\.\\.?\\/${escaped}(?:\\?v=[^"']+)?["']\\)`).test(lazySrc),
      `lazy-controllers.js must dynamically import ${mod}`
    );
  }

  // Runtime lazy proxy verification
  const { attachLazyControllers } = await import(`file:///${path.join(JS_DIR, "lazy-controllers.js").replace(/\\/g, "/")}`);
  const fakeApp = { ui: { toast() {} }, selectPlace() {}, enterIndoorForPlace() {}, switchView() {} };
  const loaded = attachLazyControllers(fakeApp);
  assert.equal(loaded.memoryModal, undefined, "MemoryCapsuleModal must not load before first open");
  assert.equal(typeof fakeApp.memoryModal.open, "function");
  await fakeApp.ensureMemoryModal();
  assert.ok(loaded.memoryModal, "ensureMemoryModal must dynamically load and cache instance");
});

test("StateStore: batched applyBootHydration (<=2 boot renders), changedKeys, presence_tick fast path & WS/SSE polling stop", async () => {
  const { store } = await import(`file:///${path.join(JS_DIR, "state-store.js").replace(/\\/g, "/")}`);
  const s = new store.constructor();
  const events = [];
  s.subscribe((_state, reason, _prev, changedKeys) => {
    events.push({ reason, keys: changedKeys ? [...changedKeys] : [] });
  });

  // Render #1: bootstrap
  s.applyBootstrap({
    world: { world_id: "w1", role_id: "r1", name: "测试世界", mode: "real" },
    places: [{ place_id: "p1", name: "公寓" }],
    scene_snapshot: {
      place_id: "p1",
      place_name: "公寓",
      status: "staying",
      activity: "看书",
      status_line: "安静阅读",
    },
  });
  // Render #2: single batched boot hydration covering all 6 hydration channels
  s.applyBootHydration(
    {
      isDashboardHost: true,
      avatar: { has_image: true, data_url: "data:image/png;base64,AA==" },
      brand_icon: { custom: true, data_url: "data:image/png;base64,BB==" },
      scene_art: { has_art: true, data_url: "data:image/png;base64,CC==" },
      user_avatar: { mode: "custom", has_image: true, data_url: "data:image/png;base64,DD==" },
      resolvedIndoorBackdropSrc: "data:image/png;base64,EE==",
      photo_pins: [{ pin_id: "pin1", data_url: "data:image/png;base64,FF==" }],
    },
    "boot_hydration"
  );
  assert.equal(events.length, 2, `Boot must produce <= 2 renders, got ${events.length}`);
  assert.equal(events[1].reason, "boot_hydration");
  assert.ok(events[1].keys.includes("resolvedAvatarSrc"));
  assert.ok(events[1].keys.includes("photo_pins"));

  // Compact presence_tick delta merges into scene_snapshot without full snapshot payload
  s.applyLivePatch(
    {
      presence: {
        place_id: "p1",
        state: "commuting",
        activity: "电车通勤中",
      },
      transit_progress: { progress: 0.45, eta_minutes: 6, mode: "tram", to_place_name: "咖啡馆" },
    },
    "presence_tick"
  );
  assert.equal(events.at(-1).reason, "presence_tick");
  assert.equal(s.state.scene_snapshot.status, "commuting");
  assert.equal(s.state.scene_snapshot.transit.progress, 0.45);

  // UiPanels.updatePresenceTick mutates <=5 nodes with ZERO .innerHTML writes
  const { UiPanels } = await import(`file:///${path.join(JS_DIR, "ui-panels.js").replace(/\\/g, "/")}`);
  const innerHtmlWrites = [];
  const makeNode = (id) => ({
    id,
    _text: "",
    hidden: false,
    style: {},
    get textContent() { return this._text; },
    set textContent(v) { this._text = v; },
    set innerHTML(v) { innerHtmlWrites.push({ id, v }); },
  });
  const nodes = new Map([
    ["sidebar-place-line", makeNode("sidebar-place-line")],
    ["sidebar-status-quote", makeNode("sidebar-status-quote")],
    ["sidebar-transit-box", makeNode("sidebar-transit-box")],
    ["sidebar-transit-label", makeNode("sidebar-transit-label")],
    ["sidebar-transit-eta", makeNode("sidebar-transit-eta")],
    ["sidebar-transit-progress", makeNode("sidebar-transit-progress")],
  ]);
  const prevDoc = globalThis.document;
  globalThis.document = { getElementById: (id) => nodes.get(id) || null };
  try {
    const fakeUi = Object.create(UiPanels.prototype);
    fakeUi.updatePresenceTick(s.state);
  } finally {
    globalThis.document = prevDoc;
  }
  assert.equal(innerHtmlWrites.length, 0, "presence_tick must perform ZERO .innerHTML writes");
  assert.equal(nodes.get("sidebar-transit-progress").style.width, "45%");

  // app.js stops 6.5s full /state polling whenever WS or SSE is connected (no && !inTransit leak)
  const appSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  assert.ok(
    appSrc.includes("if (apiClient.isWsConnected || this.sseClient?.connected) return;"),
    "app.js must stop 6.5s /state polling whenever WS or SSE is live"
  );
  assert.equal(appSrc.includes("&& !inTransit"), false, "app.js must NOT keep 6.5s /state polling alive during inTransit");
});

test("IndoorSvgRenderer memoizes staticPlanHtml/defsHtml and updates avatar transform in-place without wiping innerHTML", async () => {
  const { IndoorSvgRenderer } = await import(`file:///${path.join(JS_DIR, "indoor-svg-renderer.js").replace(/\\/g, "/")}`);

  // Minimal DOM mock tracking innerHTML sets and transform attribute updates
  let containerInnerHtmlSets = 0;
  let staticLayerInnerHtmlSets = 0;
  let roleHostInnerHtmlSets = 0;
  let lastRoleTransform = "";
  const makeEl = (id = "") => {
    const attrs = new Map();
    const classes = new Set();
    return {
      id,
      attrs,
      dataset: {},
      style: {},
      classList: {
        add: (...c) => c.forEach((x) => classes.add(x)),
        remove: (...c) => c.forEach((x) => classes.delete(x)),
        toggle: (c, f) => (f ? classes.add(c) : classes.delete(c)),
        contains: (c) => classes.has(c),
      },
      setAttribute(k, v) {
        attrs.set(k, String(v));
        if (id === "mc-indoor-role-avatar" && k === "transform") lastRoleTransform = String(v);
      },
      getAttribute(k) { return attrs.get(k) || null; },
      removeAttribute(k) { attrs.delete(k); },
      addEventListener() {},
      querySelector() { return null; },
      querySelectorAll() { return []; },
    };
  };

  const roleAvatarNode = makeEl("mc-indoor-role-avatar");
  const defsEl = { ...makeEl("defs"), _html: "", set innerHTML(v) { this._html = v; } };
  const staticEl = { ...makeEl("mc-indoor-static-plan"), _html: "", set innerHTML(v) { staticLayerInnerHtmlSets += 1; this._html = v; } };
  const liveActorsEl = makeEl("mc-indoor-live-actors");
  const roleHost = {
    ...makeEl("mc-indoor-role-actor-host"),
    _html: "",
    get innerHTML() { return this._html; },
    set innerHTML(v) { roleHostInnerHtmlSets += 1; this._html = v; },
    querySelector: (sel) => (sel === "#mc-indoor-role-avatar" ? roleAvatarNode : null),
  };
  const userHost = { ...makeEl("mc-indoor-user-actor-host"), _html: "", get innerHTML() { return this._html; }, set innerHTML(v) { this._html = v; } };
  const coLayer = { ...makeEl("mc-indoor-copresent-layer"), _html: "", get innerHTML() { return this._html; }, set innerHTML(v) { this._html = v; } };
  const bannersSlot = makeEl("mc-indoor-banners-slot");
  const footerSlot = makeEl("mc-indoor-footer-slot");
  const svgEl = {
    ...makeEl("mc-indoor-svg"),
    querySelector(sel) {
      if (sel === '[data-layer="defs"]') return defsEl;
      if (sel === '[data-layer="static-plan"]') return staticEl;
      if (sel === '[data-layer="live-actors"]') return liveActorsEl;
      if (sel === "#mc-indoor-role-actor-host") return roleHost;
      if (sel === "#mc-indoor-user-actor-host") return userHost;
      if (sel === "#mc-indoor-copresent-layer") return coLayer;
      if (sel === "#mc-indoor-role-avatar") return roleAvatarNode;
      return null;
    },
    querySelectorAll() { return []; },
  };
  const root = {
    _html: "",
    get innerHTML() { return this._html; },
    set innerHTML(v) { containerInnerHtmlSets += 1; this._html = v; },
    querySelector(sel) {
      if (!this._html) return null;
      if (sel === "#mc-indoor-svg" || sel === "svg") return svgEl;
      if (sel === "#mc-indoor-banners-slot") return bannersSlot;
      if (sel === "#mc-indoor-footer-slot") return footerSlot;
      return null;
    },
    querySelectorAll: () => [],
  };

  const space = {
    space_id: "sp1",
    place_id: "p1",
    name: "暖光公寓",
    layout_rev: 1,
    rooms: [
      { room_id: "r1", floor_id: "f1", name: "客厅", x: 30, y: 40, w: 280, h: 260, furniture: [] },
      { room_id: "r2", floor_id: "f1", name: "书房", x: 340, y: 40, w: 280, h: 260, furniture: [] },
    ],
  };
  const makeState = (roomId, rev = 1) => ({
    activeView: "indoor",
    activeIndoorSpaceId: "sp1",
    activeIndoorFloorId: "f1",
    config: { lite_performance_mode: true },
    world: { world_id: "w1", role_id: "r1", role_name: "星野" },
    places: [{ place_id: "p1", name: "暖光公寓", indoor_space_id: "sp1" }],
    indoor_spaces: [{ ...space, layout_rev: rev }],
    scene_snapshot: {
      place_id: "p1",
      place_name: "暖光公寓",
      room_id: roomId,
      room_name: roomId === "r1" ? "客厅" : "书房",
      role_name: "星野",
      mood_label: "平静",
      local_time_label: "14:00",
    },
  });

  const renderer = new IndoorSvgRenderer(root, {});
  renderer.render(makeState("r1", 1));
  assert.equal(renderer._staticPlanBuildCount, 1);
  assert.equal(containerInnerHtmlSets, 1);
  assert.equal(roleHostInnerHtmlSets, 0);

  // Move avatar r1 -> r2 -> r1 with same layout_rev: static plan memo hit, avatar updates transform in-place!
  renderer.render(makeState("r2", 1));
  const t2 = lastRoleTransform;
  renderer.render(makeState("r1", 1));
  const t1 = lastRoleTransform;
  assert.equal(renderer._staticPlanBuildCount, 1, "Static floorplan SVG must be memoized across avatar moves");
  assert.equal(containerInnerHtmlSets, 1, "SVG container innerHTML must NOT be wiped on avatar moves");
  assert.equal(staticLayerInnerHtmlSets, 0, "Static plan layer innerHTML must NOT be rewritten on avatar moves");
  assert.equal(roleHostInnerHtmlSets, 0, "Avatar move must update transform in-place without wiping roleHost.innerHTML");
  assert.ok(t2.startsWith("translate(") && t1.startsWith("translate(") && t2 !== t1);

  // Layout revision bump invalidates memo cleanly
  renderer.render(makeState("r1", 2));
  assert.equal(renderer._staticPlanBuildCount, 2, "layout_rev change must rebuild static floorplan");
  assert.equal(staticLayerInnerHtmlSets, 1);
});

test("MapEngineManager preserves dedicated world-hillshade-dem for active hillshade (zero MapLibre warning) and strips unused", async () => {
  const { deduplicateStyleDemSources } = await import(`file:///${path.join(JS_DIR, "map-engine-manager.js").replace(/\\/g, "/")}`);
  const style = {
    version: 8,
    sources: {
      "world-terrain-dem": { type: "raster-dem", tiles: ["/api/tiles/aws_terrarium/{z}/{x}/{y}"], encoding: "terrarium", maxzoom: 12 },
      "world-hillshade-dem": { type: "raster-dem", tiles: ["/api/tiles/terrain/{z}/{x}/{y}"], encoding: "terrarium", minzoom: 4, maxzoom: 12 },
    },
    layers: [
      { id: "world-terrain-hillshade", type: "hillshade", source: "world-hillshade-dem", minzoom: 4, maxzoom: 16 },
    ],
  };
  const checked = deduplicateStyleDemSources(style);
  assert.ok(checked.sources["world-terrain-dem"], "Primary world-terrain-dem source must be kept");
  assert.ok(checked.sources["world-hillshade-dem"], "Separate world-hillshade-dem source must be preserved to prevent MapLibre same-source warning");
  assert.equal(checked.sources["world-hillshade-dem"].minzoom, 6);
  assert.equal(checked.sources["world-hillshade-dem"].maxzoom, 11);
  const hs = checked.layers.find((l) => l.id === "world-terrain-hillshade");
  assert.equal(hs.source, "world-hillshade-dem", "Hillshade layer must stay on dedicated world-hillshade-dem");
  assert.ok(hs.minzoom >= 6, "Hillshade layer minzoom must stay >= 6");

  // Unused hillshade DEM source is removed cleanly when no hillshade layer exists
  const noHsStyle = {
    version: 8,
    sources: {
      "world-terrain-dem": { type: "raster-dem", tiles: ["/api/tiles/aws_terrarium/{z}/{x}/{y}"], encoding: "terrarium", maxzoom: 12 },
      "world-hillshade-dem": { type: "raster-dem", tiles: ["/api/tiles/terrain/{z}/{x}/{y}"], encoding: "terrarium", minzoom: 6, maxzoom: 11 },
    },
    layers: [],
  };
  deduplicateStyleDemSources(noHsStyle);
  assert.equal("world-hillshade-dem" in noHsStyle.sources, false, "Unused world-hillshade-dem source must be stripped");
});

test("Changing world or private window clears old records, media and preferences before subscribers run", async () => {
  const module = await import("../pages/陪伴地图/js/state-store.js");
  const state = new module.store.constructor();
  const one = { world_id: "one", role_id: "r" };
  const place = { place_id: "same" };
  state.applyBootstrap({
    world: one, client_scope: "window_a", places: [place],
    scene_snapshot: { ...one, ...place, recent_messages: [{ text: "private" }] },
    ui_prefs: { dismissed_hints: ["drag_tilt_hint"], scene_art_aspect_ratio: "4:3" },
    memory_capsules: [{ memory_id: "M" }], album_entries: [{ entry_id: "A" }],
  });
  const original = state.target;
  state.set({ selectedPlaceId: "same", resolvedSceneArtSrc: "previous", inspectedRoomId: "old" });
  state.applyLivePatch({ ui_prefs: { map_layer_mode: "satellite" } });
  assert.equal(state.state.ui_prefs.scene_art_aspect_ratio, "4:3");
  state.applyUiPrefs({ dismissed_hints: [] }, "ui_prefs_sse");
  assert.equal(state.isHintDismissed("drag_tilt_hint"), false);
  assert.equal(state.applyLivePatch({ role_id: "another", memory_capsules: [] }), false);
  assert.equal(state.state.memory_capsules.length, 1);
  state.applyBootstrap({ world: { ...one, world_id: "two" }, client_scope: "window_a", places: [place] });
  assert.notEqual(state.target, original);
  assert.equal(state.state.selectedPlaceId, null);
  assert.equal(state.state.inspectedRoomId, null);
  assert.equal(state.state.resolvedSceneArtSrc, "");
  assert.deepEqual(state.state.chatMessages, []);
  assert.deepEqual(state.state.memory_capsules, []);
  assert.deepEqual(state.state.album_entries, []);
  state.applyBootstrap({ world: one, client_scope: "window_a" });
  assert.notEqual(state.target, original);
  module.safeStorageSet("mc_quick_chat_sync_to_qq_v1", "1");
  const sameWorld = state.target;
  state.applyBootstrap({ world: one, client_scope: "window_b" });
  assert.notEqual(state.target, sameWorld);
  assert.equal(module.safeStorageGet("mc_quick_chat_sync_to_qq_v1"), null);
});

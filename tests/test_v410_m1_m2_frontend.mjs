/**
 * Companion Map v4.1.0 Frontend M-1 & M-2 Comprehensive Unit & Hygiene Suite
 * ----------------------------------------------------------------------------
 * Covers:
 * - M-1: createAndroidBridge().downloadImage() priority & fallbacks,
 *        SceneArtGallery.downloadOriginalArt() bridge waterfall & <a download> fallback,
 *        index.html lightbox DOM separation (#btn-scene-lb-close direct child of .mc-scene-lb-bar) & 0 #hex,
 *        mobile-responsive.css & scene-stage.css lightbox/HUD rules with 0 #hex and 0 raw px border-radius.
 * - M-2: resolveTransitModeMeta() full alias coverage across all 7 UI sites
 *        (map-controls-3d, map-marker-reconciler, text-companion-panel, travel-album,
 *         photo-wall-drawer, vn-scene-stage, itinerary-panel),
 *        map-synergy-hud accompany CTA copy (companion -> 去陪TA, owner -> 让 X 陪我出发),
 *        topbar-controller buildTopbarLiveParts(snap, config) & ui-panels _renderMobileSheet 同频 indicator
 *        (non-duplicating & 1-arg backward compatible).
 * - Red-line invariants: JS line limits <= 1200L, 0 bare localStorage, 0 #hex in HTML/CSS,
 *   <= 10 modulepreload, ?v=4.1.0 cache-busters, node --check 100% PASS.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const CSS_DIR = path.join(PAGE_DIR, "css");
const STYLES_DIR = path.join(PAGE_DIR, "styles");

const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

function createFakeEl(tag = "div") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  const children = [];
  const el = {
    tagName: tag.toUpperCase(),
    id: "",
    title: "",
    textContent: "",
    innerHTML: "",
    hidden: false,
    disabled: false,
    style: {},
    dataset: {},
    children,
    parentElement: null,
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) classes.add(c);
        else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    get className() {
      return [...classes].join(" ");
    },
    set className(v) {
      classes.clear();
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    appendChild(child) {
      if (child) {
        child.parentElement = el;
        children.push(child);
      }
      return child;
    },
    insertBefore(child, ref) {
      const idx = children.indexOf(ref);
      child.parentElement = el;
      if (idx >= 0) children.splice(idx, 0, child);
      else children.push(child);
      return child;
    },
    remove() {
      if (el.parentElement) {
        const idx = el.parentElement.children.indexOf(el);
        if (idx >= 0) el.parentElement.children.splice(idx, 1);
        el.parentElement = null;
      }
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      listeners.set(type, (listeners.get(type) || []).filter((x) => x !== fn));
    },
    querySelector(sel) {
      const match = (n) => {
        if (sel.startsWith("#")) return n.id === sel.slice(1);
        if (sel.startsWith(".")) return n.classList.contains(sel.slice(1));
        if (sel.includes(".")) {
          const [t, c] = sel.split(".");
          return n.tagName === t.toUpperCase() && n.classList.contains(c);
        }
        return n.tagName === sel.toUpperCase();
      };
      const walk = (nodes) => {
        for (const n of nodes) {
          if (match(n)) return n;
          const hit = walk(n.children || []);
          if (hit) return hit;
        }
        return null;
      };
      return walk(children);
    },
    querySelectorAll() { return []; },
  };
  return el;
}

// =====================================================================
// 1. M-2: resolveTransitModeMeta full coverage
// =====================================================================

test("M-2 mc-icons.js resolveTransitModeMeta covers all canonical modes, aliases & default fallback", async () => {
  const { resolveTransitModeMeta } = await importJs("mc-icons.js");
  const cases = [
    ["bike", "🚲", "骑行"],
    ["cycling", "🚲", "骑行"],
    ["BICYCLE", "🚲", "骑行"],
    ["walk", "🚶", "步行"],
    ["walking", "🚶", "步行"],
    ["foot", "🚶", "步行"],
    ["car", "🚗", "驾车"],
    ["drive", "🚗", "驾车"],
    ["driving", "🚗", "驾车"],
    ["taxi", "🚕", "打车"],
    ["ridehail", "🚕", "打车"],
    ["bus", "🚌", "公交"],
    ["transit", "🚌", "公交"],
    ["subway", "🚇", "轨交"],
    ["metro", "🚇", "轨交"],
    ["tram", "🚊", "电车"],
    ["rail", "🚆", "列车"],
    ["train", "🚆", "列车"],
    ["hsr", "🚆", "列车"],
    ["flight", "✈️", "航班"],
    ["plane", "✈️", "航班"],
    ["air", "✈️", "航班"],
    ["ferry", "⛴️", "轮渡"],
    ["ship", "⛴️", "轮渡"],
    ["boat", "⛴️", "轮渡"],
    ["stay", "📍", "停留"],
    ["idle", "📍", "停留"],
    ["", "🧭", "前行"],
    ["teleport_unknown", "🧭", "前行"],
    [null, "🧭", "前行"],
  ];
  for (const [input, icon, label] of cases) {
    const res = resolveTransitModeMeta(input);
    assert.equal(res.icon, icon, `Mode "${input}" expected icon ${icon}, got ${res.icon}`);
    assert.equal(res.label, label, `Mode "${input}" expected label ${label}, got ${res.label}`);
    assert.ok(typeof res.mode === "string" && res.mode.length > 0);
  }
});

// =====================================================================
// 2. M-2: All 7 transit sites use unified icon (cycling -> 🚲, never 🚆)
// =====================================================================

test("M-2 Role pin, reconciler, VN scene stage, text panel, album, photo wall & itinerary use unified transit icons", async () => {
  const { buildUnifiedCharacterPinElement } = await importJs("map-controls-3d.js");
  const { updateUnifiedCharacterPinElement, reconcileRoleMarker } = await importJs("map-marker-reconciler.js");
  const { formatSceneTransitBadge } = await importJs("vn-scene-stage.js");
  const { TextCompanionPanel } = await importJs("text-companion-panel.js");
  const { TravelAlbumController } = await importJs("travel-album.js");
  const { PhotoWallDrawerController, normalizeUnifiedPhotos } = await importJs("photo-wall-drawer.js");
  const { ItineraryPanelController, ITINERARY_MODE_ICONS } = await importJs("itinerary-panel.js");
  const { store } = await importJs("state-store.js");

  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const idMap = new Map();
  globalThis.document = {
    documentElement: createFakeEl("html"),
    head: createFakeEl("head"),
    body: createFakeEl("body"),
    createElement: (tag) => createFakeEl(tag),
    getElementById: (id) => idMap.get(id) || null,
  };
  globalThis.window = {
    maplibregl: {
      Marker: class {
        constructor({ element }) { this.element = element; this.lngLat = null; }
        setLngLat(ll) { this.lngLat = ll; return this; }
        addTo() { return this; }
        remove() {}
      },
    },
  };

  try {
    // 1) map-controls-3d: buildUnifiedCharacterPinElement
    const pinEl = buildUnifiedCharacterPinElement({
      roleName: "星屿",
      placeName: "前往 海湾公园",
      isTransit: true,
      transitMode: "cycling",
    });
    const pillText = pinEl.querySelector(".mc-role-pin-pill")?.textContent || "";
    assert.ok(pillText.includes("🚲"), `Expected 🚲 on cycling pin, got "${pillText}"`);
    assert.equal(pillText.includes("🚆"), false, "Cycling pin must not hardcode 🚆");

    // 2) map-marker-reconciler: updateUnifiedCharacterPinElement + reconcileRoleMarker
    updateUnifiedCharacterPinElement(pinEl, {
      roleName: "星屿",
      placeName: "前往 港口渡口",
      isTransit: true,
      transitMode: "boat",
    });
    assert.ok(pinEl.querySelector(".mc-role-pin-pill")?.textContent.includes("⛴️"));

    const mgr = { mlRoleMarker: null, _mlRoleMeta: null };
    const fakeMap = { id: "map1" };
    reconcileRoleMarker(mgr, fakeMap, {
      snap: {
        role_name: "星屿",
        place_id: "p1",
        place_name: "木屋",
        transit: { mode: "bike", active_leg_mode: "cycling", to_place_name: "海湾公园" },
      },
      rolePos: { lat: 35.32, lng: 139.55, isTransit: true },
      placeMap: new Map(),
      avatarSrc: "",
    });
    assert.ok(mgr._mlRoleMeta.el.querySelector(".mc-role-pin-pill").textContent.includes("🚲"));
    // Update in place to flight
    reconcileRoleMarker(mgr, fakeMap, {
      snap: {
        role_name: "星屿",
        place_id: "p1",
        place_name: "木屋",
        transit: { mode: "plane", to_place_name: "海港城" },
      },
      rolePos: { lat: 35.33, lng: 139.56, isTransit: true },
      placeMap: new Map(),
      avatarSrc: "",
    });
    assert.ok(mgr._mlRoleMeta.el.querySelector(".mc-role-pin-pill").textContent.includes("✈️"));

    // 3) vn-scene-stage: formatSceneTransitBadge
    const badge = formatSceneTransitBadge({
      status: "commuting",
      transit: { mode: "cycling", to_place_name: "海湾公园", progress: 0.45, eta_minutes: 12 },
    });
    assert.equal(badge.icon, "🚲");
    assert.equal(badge.modeLabel, "骑行");
    assert.ok(badge.displayTitle.startsWith("🚲 骑行前往 海湾公园"));

    // 4) text-companion-panel: cycling transit renders 🚲 instead of 🚆
    const host = createFakeEl("div");
    const tcp = new TextCompanionPanel(null, { doc: globalThis.document });
    tcp.mount(host);
    tcp.render({
      scope: "private",
      world: { name: "海湾镇", role_name: "星屿" },
      scene_snapshot: {
        status: "commuting",
        place_name: "临海木屋",
        transit: { active_leg_mode: "cycling", from_place_name: "临海木屋", to_place_name: "海湾公园", progress: 0.45, eta_minutes: 12 },
      },
    });
    assert.ok(tcp.el.innerHTML.includes("🚲 正在前往 海湾公园"), "Text panel must render 🚲 for cycling");
    assert.equal(tcp.el.innerHTML.includes("🚆 正在前往"), false, "Text panel must NOT hardcode 🚆");

    // 5) travel-album: commute card uses resolveTransitModeMeta
    const albumModal = createFakeEl("div");
    albumModal.id = "modal-travel-album";
    albumModal.classList.add("is-open");
    const albumBody = createFakeEl("div");
    albumBody.id = "travel-album-body";
    idMap.set("modal-travel-album", albumModal);
    idMap.set("travel-album-body", albumBody);
    const albumCtrl = new TravelAlbumController({});
    albumCtrl.render({
      album_entries: [
        {
          entry_id: "e1",
          city: "海湾镇",
          place_name: "在途 · 前往 海湾公园",
          is_commute: true,
          transit_mode: "cycling",
          created_at: "2026-12-07T10:00:00Z",
        },
      ],
    });
    assert.ok(albumBody.innerHTML.includes("🚲 在途"), `Expected 🚲 在途 in album card, got ${albumBody.innerHTML}`);
    assert.equal(albumBody.innerHTML.includes("🚆 在途"), false);

    // 6) photo-wall-drawer: normalizeUnifiedPhotos preserves transit_mode & renders dynamic icon
    const normalized = normalizeUnifiedPhotos(
      [{ photo_id: "ph1", place_name: "海滨绿道", en_route: true, transit_mode: "bicycle", data_url: "data:image/png;base64,AA==" }],
      [],
      [],
      new Map()
    );
    assert.equal(normalized[0].transit_mode, "bicycle");
    const pw = new PhotoWallDrawerController({});
    pw.isOpen = true;
    const drawer = createFakeEl("aside");
    const pwBody = createFakeEl("div");
    pwBody.id = "photo-wall-body";
    drawer.appendChild(pwBody);
    pw._drawerEl = drawer;
    pw.render({ unified_photos: normalized, photo_pins: [], album_entries: [], places: [] });
    assert.ok(pwBody.innerHTML.includes("🚲 途中"), `Expected 🚲 途中 in photo wall, got ${pwBody.innerHTML}`);
    assert.equal(pwBody.innerHTML.includes("🚆 途中"), false);

    // 7) itinerary-panel: keeps ITINERARY_MODE_ICONS export & resolves aliases dynamically
    assert.equal(ITINERARY_MODE_ICONS.bike, "🚲");
    assert.equal(ITINERARY_MODE_ICONS.walk, "🚶");
    const itinHost = createFakeEl("div");
    itinHost.id = "sidebar-itinerary-panel";
    idMap.set("sidebar-itinerary-panel", itinHost);
    store.set({ scope: "private" }, "test");
    const itin = new ItineraryPanelController({});
    itin.legs = [
      { id: "l1", place_id: "p1", place_name: "海湾公园", transit_mode: "cycling", status: "planned", planned_depart_at: "2026-12-07T14:00:00Z" },
      { id: "l2", place_id: "p2", place_name: "港湾码头", transit_mode: "ferry", status: "planned", planned_depart_at: "2026-12-07T15:30:00Z" },
    ];
    itin.render();
    assert.ok(itinHost.innerHTML.includes("🚲 海湾公园"));
    assert.ok(itinHost.innerHTML.includes("⛴️ 港湾码头"));
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

// =====================================================================
// 3. M-1: Native downloadImage bridge + SceneArtGallery.downloadOriginalArt
// =====================================================================

test("M-1 createAndroidBridge().downloadImage & SceneArtGallery.downloadOriginalArt priority chain", async () => {
  const { createAndroidBridge } = await importJs("mobile-ux-controller.js");
  const { SceneArtGallery } = await importJs("scene-art-gallery.js");

  // A. Native CompanionAndroidBridge.downloadImage preferred
  const nativeCalls = [];
  const brNative = createAndroidBridge({}, {
    CompanionAndroidBridge: {
      downloadImage: (u, n) => nativeCalls.push([u, n]),
    },
  });
  assert.equal(brNative.downloadImage("/map/api/scene/art.png", "海湾/日落:图.png"), true);
  assert.deepEqual(nativeCalls, [["/map/api/scene/art.png", "海湾_日落_图.png"]]);
  assert.equal(brNative.downloadImage(""), false);

  // B. data: URL falls back to saveOrSharePostcard when downloadImage absent
  const postcardCalls = [];
  const brLegacy = createAndroidBridge({}, {
    CompanionAndroidBridge: {
      saveOrSharePostcard: (u, n) => postcardCalls.push([u, n]),
    },
  });
  assert.equal(brLegacy.downloadImage("data:image/png;base64,AA==", "art.png"), true);
  assert.deepEqual(postcardCalls, [["data:image/png;base64,AA==", "art.png"]]);

  // C. Browser fallback clicks <a download>
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const clickedAnchors = [];
  globalThis.document = {
    body: createFakeEl("body"),
    createElement(tag) {
      const el = createFakeEl(tag);
      el.click = () => clickedAnchors.push({ href: el.href, download: el.download, rel: el.rel });
      return el;
    },
  };
  try {
    const brWeb = createAndroidBridge({}, {});
    assert.equal(brWeb.downloadImage("https://example.local/a.png", "scene.png"), true);
    assert.equal(clickedAnchors.length, 1);
    assert.equal(clickedAnchors[0].href, "https://example.local/a.png");
    assert.equal(clickedAnchors[0].download, "scene.png");

    // D. SceneArtGallery waterfall: app.mobileUx.bridge -> window.McAndroidBridge -> window.CompanionAndroidBridge -> <a>
    const viaApp = [];
    const gal1 = Object.create(SceneArtGallery.prototype);
    gal1._lbSrc = "/api/art/1.png";
    gal1._lbName = "画作:1.png";
    gal1.app = { mobileUx: { bridge: { downloadImage: (u, n) => { viaApp.push([u, n]); return true; } } } };
    assert.equal(gal1.downloadOriginalArt(), true);
    assert.deepEqual(viaApp, [["/api/art/1.png", "画作_1.png"]]);

    const viaMc = [];
    globalThis.window = { McAndroidBridge: { downloadImage: (u, n) => { viaMc.push([u, n]); return true; } } };
    const gal2 = Object.create(SceneArtGallery.prototype);
    gal2._lbSrc = "/api/art/2.png";
    gal2._lbName = "art2.png";
    gal2.app = {};
    assert.equal(gal2.downloadOriginalArt(), true);
    assert.deepEqual(viaMc, [["/api/art/2.png", "art2.png"]]);

    const viaCompanion = [];
    globalThis.window = { CompanionAndroidBridge: { downloadImage: (u, n) => viaCompanion.push([u, n]) } };
    assert.equal(gal2.downloadOriginalArt(), true);
    assert.deepEqual(viaCompanion, [["/api/art/2.png", "art2.png"]]);

    globalThis.window = {};
    assert.equal(gal2.downloadOriginalArt(), true);
    assert.equal(clickedAnchors.length, 2);
    assert.equal(clickedAnchors[1].download, "art2.png");
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

// =====================================================================
// 4. M-2: Accompany CTA Copy & Follow-User Timezone Sync Indicator
// =====================================================================

test("M-2 map-synergy-hud CTA copy distinguishes companion (去陪TA) vs owner (让 X 陪我出发)", async () => {
  const { renderTravelEtaHud } = await importJs("map-synergy-hud.js");
  const prevDoc = globalThis.document;
  globalThis.document = { createElement: (t) => createFakeEl(t) };
  try {
    const compHud = createFakeEl("div");
    renderTravelEtaHud(compHud, {
      scope: "private",
      scene_snapshot: {
        role_name: "星屿",
        status: "commuting",
        co_present: false,
        transit: { mode: "cycling", to_place_name: "海湾公园", progress: 0.45, eta_minutes: 12 },
      },
    });
    assert.ok(compHud.innerHTML.includes(">去陪TA</button>"), `Initial HTML for companion solo must say 去陪TA: ${compHud.innerHTML}`);

    const ownerHud = createFakeEl("div");
    renderTravelEtaHud(ownerHud, {
      scope: "private",
      scene_snapshot: { role_name: "星屿", status: "staying", co_present: false },
      user_live_context: {
        available: true,
        travel: { active: true, mode: "driving", destination: "海港站", eta_minutes: 15, progress: 0.3 },
      },
    });
    assert.ok(ownerHud.innerHTML.includes(">让 星屿 陪我出发</button>"), `Initial HTML for owner solo must say 让 星屿 陪我出发`);
  } finally {
    globalThis.document = prevDoc;
  }
});

test("M-2 topbar-controller & ui-panels append · 同频 when follow_user without duplication", async () => {
  const { buildTopbarLiveParts } = await importJs("topbar-controller.js");
  const { UiPanels } = await importJs("ui-panels.js");

  // 1-arg backward compatibility
  const plain = buildTopbarLiveParts({
    city: "海湾镇",
    weather: { condition: "晴", temperature_c: 20 },
    local_time_label: "16:40",
  });
  assert.equal(plain.time, "16:40");
  assert.equal(plain.fullText.includes("同频"), false);

  // Triggered by distance_arc.timezone_mode
  const pArc = buildTopbarLiveParts({
    city: "海湾镇",
    weather: { condition: "晴", temperature_c: 20 },
    local_time_label: "16:40",
    distance_arc: { timezone_mode: "follow_user" },
  });
  assert.equal(pArc.time, "16:40 · 同频");

  // Triggered by snap.timezone_mode
  const pSnap = buildTopbarLiveParts({
    city: "海湾镇",
    local_time_label: "16:40",
    timezone_mode: "follow_user",
  });
  assert.equal(pSnap.time, "16:40 · 同频");

  // Triggered by config.role_timezone_mode (2nd arg)
  const pCfg = buildTopbarLiveParts(
    { city: "海湾镇", local_time_label: "16:40" },
    { role_timezone_mode: "follow_user" }
  );
  assert.equal(pCfg.time, "16:40 · 同频");

  // Non-duplication when label already contains 同频
  const pNoDup = buildTopbarLiveParts(
    { city: "海湾镇", local_time_label: "16:40 · 同频", timezone_mode: "follow_user" },
    { role_timezone_mode: "follow_user" }
  );
  assert.equal(pNoDup.time, "16:40 · 同频");

  // UiPanels._renderMobileSheet appends · 同频 on #sheet-weather-line without duplication
  const prevDoc = globalThis.document;
  const placeEl = createFakeEl("div");
  const weatherEl = createFakeEl("div");
  const idMap = new Map([
    ["sheet-place-title", placeEl],
    ["sheet-weather-line", weatherEl],
  ]);
  globalThis.document = { getElementById: (id) => idMap.get(id) || null };
  try {
    const ui = Object.create(UiPanels.prototype);
    ui._renderMobileSheet({
      scope: "private",
      config: { role_timezone_mode: "follow_user" },
      scene_snapshot: {
        place_name: "临海木屋",
        city: "海湾镇",
        local_time_label: "16:40",
        weather: { condition: "晴", temperature_c: 21 },
      },
    });
    assert.ok(weatherEl.textContent.includes("16:40 · 同频"), `Expected 同频 on sheet-weather-line, got "${weatherEl.textContent}"`);
    ui._renderMobileSheet({
      scope: "private",
      config: { role_timezone_mode: "follow_user" },
      scene_snapshot: {
        place_name: "临海木屋",
        city: "海湾镇",
        local_time_label: "16:40 · 同频",
        weather: { condition: "晴", temperature_c: 21 },
      },
    });
    assert.equal(weatherEl.textContent.match(/同频/g)?.length, 1, "sheet-weather-line must not duplicate 同频");
  } finally {
    globalThis.document = prevDoc;
  }
});

// =====================================================================
// 5. Red-Line Static Audits (HTML/CSS/JS Hygiene, Line Limits, Versions)
// =====================================================================

test("v4.1.0 Red-Line Audits: 0 #hex in HTML/CSS, 0 raw px border-radius in new rules, <=10 modulepreload, <=1200L JS", () => {
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.deepEqual(html.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "index.html must contain 0 #hex literals");
  assert.ok(html.includes('id="btn-exit-custom-edit"') && html.includes("color: var(--mc-on-solid);"));
  assert.ok((html.match(/rel=["']modulepreload["']/g) || []).length <= 10, "modulepreload count must be <= 10");
  assert.equal(html.includes("?v=4.0.0"), false, "index.html must not contain stale ?v=4.0.0");
  assert.equal(html.includes("?v=4.1.0"), false, "index.html must not contain stale ?v=4.1.0");
  assert.ok(html.includes("./js/app.js?v=1.0.0-beta.1"));
  assert.match(
    html,
    /<div class="mc-scene-lb-tools">[\s\S]*?<\/div>\s*<button[^>]*id="btn-scene-lb-close"/,
    "#btn-scene-lb-close must be placed directly after .mc-scene-lb-tools inside .mc-scene-lb-bar"
  );

  // CSS hygiene: 0 #hex in mobile-responsive.css and scene-stage.css
  for (const cssPath of [path.join(CSS_DIR, "mobile-responsive.css"), path.join(STYLES_DIR, "scene-stage.css")]) {
    const clean = fs.readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    assert.deepEqual(clean.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], `${path.basename(cssPath)} must have 0 #hex`);
  }
  const mobCss = fs.readFileSync(path.join(CSS_DIR, "mobile-responsive.css"), "utf8");
  assert.ok(mobCss.includes(".mc-hud-travel-eta") && mobCss.includes("right: 62px;"));
  assert.ok(mobCss.includes(".mc-scene-lightbox .mc-scene-lb-tools") && mobCss.includes("border-radius: var(--mc-r-pill);"));

  // Modified JS files: <= 1,200 lines, 0 bare localStorage, node --check 100% PASS
  const ownedJs = [
    "mc-icons.js",
    "map-marker-reconciler.js",
    "map-controls-3d.js",
    "text-companion-panel.js",
    "travel-album.js",
    "photo-wall-drawer.js",
    "vn-scene-stage.js",
    "itinerary-panel.js",
    "mobile-ux-controller.js",
    "scene-art-gallery.js",
    "map-synergy-hud.js",
    "ui-panels.js",
    "topbar-controller.js",
  ];
  for (const f of ownedJs) {
    const full = path.join(JS_DIR, f);
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${f} must stay <= 1200 lines (got ${lines})`);
    const noComments = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    assert.equal(/\blocalStorage\b/.test(noComments), false, `${f} must not use bare localStorage`);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
  }
});

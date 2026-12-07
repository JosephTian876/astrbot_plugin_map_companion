/**
 * v3.4.0 Photo Stack Clustering, Marker Eviction & 3D Camera/CSS Perf Verification Suite:
 * 1. Apple Photos Photo Stack Clustering (42 same-location photos -> strictly 1 DOM Marker,
 *    latest cover, paper-edge .is-stack + count badge, role offset [44, -4], stack gallery + dismiss)
 * 2. Zoom-Tiered Photo Visibility & True MapLibre Marker Detach/Re-Attach Eviction
 *    (z < 6.5 detached, 6.5..15.0 compact dot, z >= 15.0 polaroid stack; hidden landmarks/cities evicted)
 * 3. Solar Terminator 60s / 0.25deg Dirty Cache + WebGL2 Skip + Single-Pass syncCameraUi rAF
 * 4. CSS Perf & Apple HIG Concentric Guards (boot compass stop, #map-layer-world.is-interacting
 *    backdrop-filter freeze without :has(), slim role avatar shadow, final 4 radii alignment)
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  clusterPhotoPinsByLocation,
  openPhotoStackGallery,
  reconcilePlaceCityAndPhotoMarkers,
} from "../pages/陪伴地图/js/map-marker-reconciler.js";
import {
  applyZoomMarkerVisibility,
  buildSolarTerminatorGeoJson,
  clearSolarTerminatorCache,
  computeSolarSkyAndLight,
  getRegisteredMapPhotoEntries,
} from "../pages/陪伴地图/js/map-controls-3d.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");

function createFakeEl(tag = "div") {
  const classes = new Set();
  const children = [];
  const attrs = new Map();
  const listeners = new Map();
  const el = {
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    title: "",
    src: "",
    alt: "",
    style: {},
    dataset: {},
    children,
    parentNode: null,
    classList: {
      add(...xs) { xs.forEach((c) => c && classes.add(c)); el.className = [...classes].join(" "); },
      remove(...xs) { xs.forEach((c) => classes.delete(c)); el.className = [...classes].join(" "); },
      toggle(c, force) {
        const on = force === undefined ? !classes.has(c) : Boolean(force);
        if (on) classes.add(c);
        else classes.delete(c);
        el.className = [...classes].join(" ");
        return on;
      },
      contains(c) { return classes.has(c); },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    contains(node) {
      if (node === el) return true;
      return children.some((ch) => ch === node || ch.contains?.(node));
    },
    appendChild(child) {
      child.parentNode = el;
      children.push(child);
      return child;
    },
    append(...nodes) { nodes.forEach((n) => el.appendChild(n)); },
    remove() {
      if (el.parentNode) {
        const idx = el.parentNode.children.indexOf(el);
        if (idx >= 0) el.parentNode.children.splice(idx, 1);
        el.parentNode = null;
      }
    },
    querySelector(sel) {
      const cls = sel.startsWith(".") ? sel.slice(1) : "";
      for (const ch of children) {
        if (cls && ch.classList?.contains(cls)) return ch;
        const deep = ch.querySelector?.(sel);
        if (deep) return deep;
      }
      return null;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatchClick() {
      const ev = { stopPropagation() {} };
      for (const fn of listeners.get("click") || []) fn(ev);
    },
  };
  Object.defineProperty(el, "className", {
    get() { return [...classes].join(" "); },
    set(val) {
      classes.clear();
      String(val || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
  });
  return el;
}

class FakeMarker {
  constructor(opts = {}) {
    this._element = opts.element || null;
    this._offset = opts.offset || [0, 0];
    this._lngLat = { lng: 0, lat: 0 };
    this.addCount = 0;
    this.removeCount = 0;
    this.attached = false;
  }
  setLngLat([lng, lat]) { this._lngLat = { lng, lat }; return this; }
  getLngLat() { return this._lngLat; }
  setOffset(off) { this._offset = off; return this; }
  addTo(map) {
    this._map = map;
    this.attached = true;
    this.addCount += 1;
    map._activeMarkers?.add?.(this);
    return this;
  }
  remove() {
    this.attached = false;
    this.removeCount += 1;
    this._map?._activeMarkers?.delete?.(this);
    return this;
  }
}

test("Photo stack clustering collapses 42 same-place photos + 8 neighbor photos into strictly 3 stacks with role offset", () => {
  const placeMap = new Map([
    ["harbor:home", { place_id: "harbor:home", name: "海港公寓", lat: 35.6500, lng: 139.7500 }],
    ["harbor:cafe", { place_id: "harbor:cafe", name: "星海咖啡馆", lat: 35.6496, lng: 139.7520 }],
    ["harbor:park", { place_id: "harbor:park", name: "北岸公园", lat: 35.6440, lng: 139.7660 }],
  ]);

  const photoPins = [];
  for (let i = 1; i <= 22; i++) {
    photoPins.push({
      pin_id: `home_${i}`,
      place_id: "harbor:home",
      lat: 35.6500,
      lng: 139.7500,
      data_url: `data:image/png;base64,HOME_${i}`,
      caption: `公寓留影 #${i}`,
      taken_at: `2026-12-0${Math.min(7, (i % 7) + 1)}T10:${String(i).padStart(2, "0")}:00Z`,
    });
  }
  const unifiedPhotos = [];
  for (let i = 23; i <= 42; i++) {
    unifiedPhotos.push({
      photo_id: `home_${i}`,
      place_id: "harbor:home",
      lat: 35.6500,
      lng: 139.7500,
      data_url: `data:image/png;base64,HOME_${i}`,
      caption: `公寓留影 #${i}`,
      created_at: `2026-12-08T12:${String(i).padStart(2, "0")}:00Z`,
    });
  }
  for (let i = 1; i <= 8; i++) {
    unifiedPhotos.push({
      photo_id: `cafe_${i}`,
      place_id: "harbor:cafe",
      lat: 35.6496,
      lng: 139.7520,
      data_url: `data:image/png;base64,CAFE_${i}`,
      caption: `咖啡馆 #${i}`,
      created_at: `2026-12-07T09:0${i}:00Z`,
    });
  }
  photoPins.push({
    pin_id: "nearby_no_place",
    lat: 35.64965,
    lng: 139.75205,
    data_url: "data:image/png;base64,NEARBY",
    caption: "附近街角",
    taken_at: "2026-12-06T08:00:00Z",
  });
  photoPins.push({
    pin_id: "park_1",
    place_id: "harbor:park",
    lat: 35.6440,
    lng: 139.7660,
    data_url: "data:image/png;base64,PARK_1",
    caption: "公园独照",
    taken_at: "2026-12-05T08:00:00Z",
  });

  const clusters = clusterPhotoPinsByLocation(photoPins, unifiedPhotos, placeMap, {
    rolePos: { placeId: "harbor:home", lat: 35.6500, lng: 139.7500 },
  });

  assert.equal(clusters.length, 3, "52 photos across 3 places must collapse to strictly 3 photo stacks");
  const homeStack = clusters.find((c) => c.placeId === "harbor:home");
  const cafeStack = clusters.find((c) => c.placeId === "harbor:cafe");
  const parkStack = clusters.find((c) => c.placeId === "harbor:park");

  assert.equal(homeStack.count, 42);
  assert.equal(homeStack.cover.photo_id, "home_42", "Cover must be the newest photo in stack");
  assert.equal(homeStack.overlapsRole, true);
  assert.deepEqual(homeStack.offset, [44, -4], "Role-overlapping stack must push offset out to [44, -4]");

  assert.equal(cafeStack.count, 9, "8 cafe photos + 1 <25m unnamed neighbor must cluster together");
  assert.equal(cafeStack.overlapsRole, false);
  assert.deepEqual(cafeStack.offset, [34, 14]);

  assert.equal(parkStack.count, 1);
});

test("Photo stack reconciliation, zoom tiering, true Marker detach/reattach, and Esc/movestart gallery dismiss", () => {
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  const body = createFakeEl("body");
  const worldHost = createFakeEl("div");
  worldHost.id = "map-layer-world";
  body.appendChild(worldHost);
  const byId = new Map([["map-layer-world", worldHost]]);
  const winListeners = new Map();
  const docListeners = new Map();

  globalThis.document = {
    body,
    documentElement: { classList: { contains: () => false }, dataset: {} },
    createElement: (tag) => createFakeEl(tag),
    getElementById: (id) => {
      if (id === "mc-photo-stack-sheet") return worldHost.children.find((c) => c.id === id) || null;
      return byId.get(id) || null;
    },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { docListeners.get(type)?.delete(fn); },
  };
  globalThis.window = {
    innerWidth: 1440,
    maplibregl: { Marker: FakeMarker },
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, new Set());
      winListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { winListeners.get(type)?.delete(fn); },
  };

  try {
    let curZoom = 16.0;
    const mapListeners = new Map();
    const fakeMap = {
      _activeMarkers: new Set(),
      getZoom: () => curZoom,
      project: ([lng, lat]) => ({ x: lng * 100, y: lat * 100 }),
      on(ev, fn) {
        if (!mapListeners.has(ev)) mapListeners.set(ev, new Set());
        mapListeners.get(ev).add(fn);
      },
      off(ev, fn) { mapListeners.get(ev)?.delete(fn); },
      emit(ev) { for (const fn of [...(mapListeners.get(ev) || [])]) fn(); },
    };
    const placeMap = new Map([
      ["p_home", { place_id: "p_home", name: "海港公寓", lat: 35.65, lng: 139.75, city: "港城" }],
      ["p_shop", { place_id: "p_shop", name: "北岸书店", lat: 35.68, lng: 139.80, city: "港城" }],
      ["p_far", { place_id: "p_far", name: "南湾灯塔", lat: 36.10, lng: 140.20, city: "南湾" }],
    ]);
    const opened = [];
    const state = {
      places: [...placeMap.values()],
      scene_snapshot: { place_id: "p_home", latitude: 35.65, longitude: 139.75 },
      showPhotos: true,
      photo_pins: Array.from({ length: 12 }, (_, idx) => ({
        pin_id: `h_${idx}`,
        place_id: "p_home",
        lat: 35.65,
        lng: 139.75,
        data_url: `data:image/png;base64,H${idx}`,
        caption: `留影 ${idx}`,
        taken_at: `2026-12-08T10:${String(idx).padStart(2, "0")}:00Z`,
      })),
      unified_photos: [{
        photo_id: "shop_single",
        place_id: "p_shop",
        lat: 35.68,
        lng: 139.80,
        data_url: "data:image/png;base64,SHOP",
        caption: "书店独照",
      }],
    };

    const res = reconcilePlaceCityAndPhotoMarkers(fakeMap, state, placeMap, {}, {
      onOpenPhoto: (pin) => opened.push(pin),
    });

    assert.equal(res.photoEntries.length, 2, "12 + 1 photos across 2 places must mount strictly 2 DOM Markers");
    assert.equal(getRegisteredMapPhotoEntries(fakeMap).length, 2);
    const homeEntry = res.photoEntries.find((e) => e.placeId === "p_home");
    const shopEntry = res.photoEntries.find((e) => e.placeId === "p_shop");

    assert.equal(homeEntry.wrapEl.classList.contains("is-stack"), true);
    assert.equal(homeEntry.badgeEl.textContent, "12");
    assert.deepEqual(homeEntry.marker._offset, [44, -4]);
    assert.equal(shopEntry.wrapEl.classList.contains("is-stack"), false);
    assert.equal(shopEntry.badgeEl, null);

    // Click stack -> opens gallery -> Escape dismisses and cleans up listeners
    homeEntry.wrapEl.dispatchClick();
    assert.ok(worldHost.children.find((c) => c.id === "mc-photo-stack-sheet"));
    for (const fn of [...(winListeners.get("keydown") || [])]) fn({ key: "Escape" });
    assert.equal(worldHost.children.find((c) => c.id === "mc-photo-stack-sheet"), undefined);
    assert.equal(winListeners.get("keydown")?.size || 0, 0, "Escape dismiss must remove keydown listener");

    // Re-open -> map movestart dismisses and cleans up listeners
    homeEntry.wrapEl.dispatchClick();
    assert.ok(worldHost.children.find((c) => c.id === "mc-photo-stack-sheet"));
    fakeMap.emit("movestart");
    assert.equal(worldHost.children.find((c) => c.id === "mc-photo-stack-sheet"), undefined);
    assert.equal(mapListeners.get("movestart")?.size || 0, 0, "movestart dismiss must clean up listener");

    // Re-open -> click tile -> closes gallery & calls onOpenPhoto
    homeEntry.wrapEl.dispatchClick();
    const sheet = worldHost.children.find((c) => c.id === "mc-photo-stack-sheet");
    const grid = sheet.querySelector(".mc-photo-stack-grid");
    assert.equal(grid.children.length, 12);
    grid.children[3].dispatchClick();
    assert.equal(opened.length, 1);
    assert.equal(worldHost.children.find((c) => c.id === "mc-photo-stack-sheet"), undefined);

    // Click single photo -> opens lightbox directly
    shopEntry.wrapEl.dispatchClick();
    assert.equal(opened.length, 2);
    assert.equal(opened[1].photo_id, "shop_single");

    // Zoom tier 1: z = 16.0 -> street polaroid stack, cities truly detached via remove()
    applyZoomMarkerVisibility(fakeMap, res.landmarkEntries, res.cityEntries);
    assert.equal(homeEntry.marker.attached, true);
    assert.equal(homeEntry.wrapEl.classList.contains("is-compact-dot"), false);
    assert.equal(res.cityEntries.every((c) => c.marker.attached === false), true, "Hidden city markers must detach");

    // Zoom tier 2: z = 12.0 -> compact dot mode
    curZoom = 12.0;
    applyZoomMarkerVisibility(fakeMap, res.landmarkEntries, res.cityEntries);
    assert.equal(homeEntry.marker.attached, true);
    assert.equal(homeEntry.wrapEl.classList.contains("is-compact-dot"), true);
    assert.equal(homeEntry.wrapEl.classList.contains("is-zoom-hidden"), false);

    // Zoom tier 3: z = 4.5 (globe) -> photos & landmarks detach, cities re-attach
    curZoom = 4.5;
    applyZoomMarkerVisibility(fakeMap, res.landmarkEntries, res.cityEntries);
    assert.equal(homeEntry.marker.attached, false, "Photo markers at z < 6.5 must detach from MapLibre");
    assert.equal(shopEntry.marker.attached, false);
    assert.equal(res.landmarkEntries.every((l) => l.marker.attached === false), true, "Hidden landmarks must detach");
    assert.equal(res.cityEntries.some((c) => c.marker.attached === true), true, "Cities must re-attach at globe zoom");

    // Zoom back in: z = 15.5 -> photos re-attach and exit compact dot mode
    curZoom = 15.5;
    applyZoomMarkerVisibility(fakeMap, res.landmarkEntries, res.cityEntries);
    assert.equal(homeEntry.marker.attached, true, "Photos must re-attach cleanly on zoom in");
    assert.equal(homeEntry.wrapEl.classList.contains("is-compact-dot"), false);

    // Single-item gallery fallback
    openPhotoStackGallery({ items: [{ pin_id: "only1" }], cover: { pin_id: "only1" } }, {
      onOpenPhoto: (p) => opened.push(p),
      hostEl: worldHost,
    });
    assert.equal(opened.at(-1).pin_id, "only1");
  } finally {
    globalThis.window = prevWin;
    globalThis.document = prevDoc;
  }
});

test("Marker perf & solar cache: 60s/0.25deg terminator cache, WebGL2 skip flags, single-rAF syncCameraUi & <=1200L cap", () => {
  clearSolarTerminatorCache();
  const fc1 = buildSolarTerminatorGeoJson(12.0, 45.0, 180);
  const fc2 = buildSolarTerminatorGeoJson(12.1, 45.1, 180);
  assert.strictEqual(fc1, fc2, "Within 0.25deg & 60s, buildSolarTerminatorGeoJson must return cached FeatureCollection");

  const fc3 = buildSolarTerminatorGeoJson(12.6, 45.0, 180);
  assert.notStrictEqual(fc1, fc3, "Shift >= 0.25deg must recompute terminator GeoJSON");

  const skipped = computeSolarSkyAndLight(35, 139, { skipTerminatorGeoJson: true });
  assert.equal(skipped.terminatorGeoJson, null, "skipTerminatorGeoJson must skip dead GeoJSON construction");
  const excluded = computeSolarSkyAndLight(35, 139, { includeTerminatorGeoJson: false });
  assert.equal(excluded.terminatorGeoJson, null, "includeTerminatorGeoJson: false must skip dead GeoJSON construction");

  const ctrlSrc = fs.readFileSync(path.join(PAGE_ROOT, "js", "map-controls-3d.js"), "utf8");
  const recSrc = fs.readFileSync(path.join(PAGE_ROOT, "js", "map-marker-reconciler.js"), "utf8");
  const visSrc = fs.readFileSync(path.join(PAGE_ROOT, "js", "map-marker-visibility.js"), "utf8");
  assert.ok(ctrlSrc.split(/\r?\n/).length <= 1200, "map-controls-3d.js must remain <= 1200 lines");
  assert.ok(recSrc.split(/\r?\n/).length <= 1200, "map-marker-reconciler.js must remain <= 1200 lines");
  assert.ok(visSrc.split(/\r?\n/).length <= 120, "map-marker-visibility.js must stay a lean leaf module");

  const syncMatch = ctrlSrc.match(/const syncCameraUi = \(\) => \{([\s\S]*?)\n  \};/);
  assert.ok(syncMatch, "syncCameraUi must exist");
  const syncBody = syncMatch[1].replace(/\/\/[^\n]*/g, "").replace(/\/\*[\s\S]*?\*\//g, "");
  assert.equal(/starfield\.updateCamera\s*\(/.test(syncBody), false, "syncCameraUi must not duplicate starfield.updateCamera outside rAF");
});

test("CSS perf & visual polish guards: boot compass stop, scoped interacting backdrop freeze, slim avatar & final 4 radii alignment", () => {
  const mapViewsCss = fs.readFileSync(path.join(PAGE_ROOT, "styles", "map-views.css"), "utf8");
  const layoutCss = fs.readFileSync(path.join(PAGE_ROOT, "styles", "layout.css"), "utf8");

  assert.match(mapViewsCss, /\.mc-map-boot-veil\.is-ready\s+\.mc-map-boot-compass\s*\{[^}]*animation\s*:\s*none\s*;/s);
  assert.match(mapViewsCss, /#map-layer-world\.is-interacting[\s\S]*backdrop-filter\s*:\s*none\s*!important/);
  assert.doesNotMatch(mapViewsCss, /\.mc-app:has\(#map-layer-world\.is-interacting\)/, "Avoid wide :has() subtree invalidation on .mc-app");
  assert.match(mapViewsCss, /\.mc-ml-photo-pin\.is-stack::before\s*\{[^}]*rotate\(5deg\)/s);
  assert.match(mapViewsCss, /\.mc-ml-photo-pin\.is-compact-dot\s*\{[^}]*border-radius\s*:\s*50%/s);
  assert.doesNotMatch(mapViewsCss, /\.mc-role-pin-avatar\s*\{[^}]*0\s+0\s+0\s+6px\s+var\(--mc-window-glow-soft\)/s, "Heavy 6px avatar halo must be removed");
  assert.match(mapViewsCss, /\.mc-user-gps-pill\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-micro\)/s);
  assert.match(mapViewsCss, /\.mc-ge-circle-btn\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-control\)/s);
  assert.match(mapViewsCss, /\.mc-ge-thumb-card\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-subcard\)/s);
  assert.match(layoutCss, /\.mc-badge\s*\{[^}]*border-radius\s*:\s*var\(--mc-r-micro\)/s);
});

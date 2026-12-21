import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { readAllPageMarkupSync } from "./_markup_helper.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

function createFakeEl(tag = "div") {
  const classes = new Set();
  const listeners = new Map();
  const children = [];
  const el = {
    tagName: tag.toUpperCase(),
    style: {},
    dataset: {},
    children,
    _textContent: "",
    get textContent() { return el._textContent; },
    set textContent(v) { el._textContent = String(v ?? ""); },
    get className() { return [...classes].join(" "); },
    set className(v) {
      classes.clear();
      for (const tok of String(v || "").split(/\s+/).filter(Boolean)) classes.add(tok);
    },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      toggle: (x, force) => {
        if (force === undefined) {
          if (classes.has(x)) { classes.delete(x); return false; }
          classes.add(x); return true;
        }
        if (force) classes.add(x); else classes.delete(x);
        return Boolean(force);
      },
      contains: (x) => classes.has(x),
    },
    appendChild: (c) => { children.push(c); return c; },
    append: (...cs) => cs.forEach((c) => children.push(c)),
    querySelector: () => null,
    setAttribute: () => {},
    addEventListener: (type, fn) => {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    remove: () => {},
  };
  return el;
}

function setupFakeEnv() {
  class FakeMarker {
    constructor(opts = {}) {
      this._el = opts.element || createFakeEl("div");
      this._lngLat = { lng: 0, lat: 0 };
      this._draggable = Boolean(opts.draggable);
      this._handlers = new Map();
    }
    setLngLat([lng, lat]) { this._lngLat = { lng, lat }; return this; }
    getLngLat() { return { ...this._lngLat }; }
    addTo() { return this; }
    remove() { return this; }
    setDraggable(flag) { this._draggable = Boolean(flag); return this; }
    isDraggable() { return this._draggable; }
    setOffset() { return this; }
    on(ev, fn) {
      if (!this._handlers.has(ev)) this._handlers.set(ev, []);
      this._handlers.get(ev).push(fn);
      return this;
    }
    trigger(ev) { for (const fn of this._handlers.get(ev) || []) fn({ target: this }); }
  }
  globalThis.document = {
    createElement: (tag) => createFakeEl(tag),
    getElementById: () => null,
    documentElement: { dataset: {}, classList: { contains: () => false } },
  };
  globalThis.window = { innerWidth: 1280, maplibregl: { Marker: FakeMarker } };
}

test("reconcilePlaceCityAndPhotoMarkers renders draggable home & landmarks in workshopEditMode", async () => {
  setupFakeEnv();
  const { reconcilePlaceCityAndPhotoMarkers } = await import(pathToFileURL(path.join(JS_DIR, "map-marker-reconciler.js")).href);
  const fakeMap = { getZoom: () => 14, project: ([lng, lat]) => ({ x: lng * 10, y: lat * 10 }) };
  const homePlace = { place_id: "p_home", name: "暖木公寓", city: "上海", kind: "home", indoor_space_id: "indoor_home", lat: 31.23, lng: 121.47, fog_state: "home" };
  const cafePlace = { place_id: "p_cafe", name: "街角咖啡", city: "上海", kind: "cafe", lat: 31.24, lng: 121.48, fog_state: "visited" };
  const baseState = {
    places: [homePlace, cafePlace],
    scene_snapshot: { place_id: "p_home", transit: null },
    world: { world_familiarity: "mostly_known", discovered_place_ids: ["p_home", "p_cafe"] },
    showFog: false, showPhotos: false, workshopEditMode: false,
  };

  const resView = reconcilePlaceCityAndPhotoMarkers(fakeMap, baseState, new Map(), {});
  assert.equal(resView.landmarkEntries.length, 1);

  const movedCalls = [];
  const resEdit = reconcilePlaceCityAndPhotoMarkers(
    fakeMap,
    { ...baseState, workshopEditMode: true },
    new Map(),
    resView,
    { onMovePlace: (place, coords) => movedCalls.push({ place, coords }) }
  );
  assert.equal(resEdit.landmarkEntries.length, 2);
  const homeEntry = resEdit.landmarkEntries.find((e) => e.place.place_id === "p_home");
  assert.ok(homeEntry);
  assert.equal(homeEntry.marker.isDraggable(), true);

  homeEntry.marker.trigger("dragstart");
  homeEntry.marker.setLngLat([121.45, 31.22]);
  homeEntry.marker.trigger("dragend");
  assert.equal(movedCalls.length, 1);
  assert.equal(movedCalls[0].place.place_id, "p_home");
  assert.equal(movedCalls[0].coords.lat, 31.22);
  assert.equal(movedCalls[0].coords.lng, 121.45);
});

test("MapLibre marker CSS classes keep position: absolute and index.html exposes #fab-drag-edit", async () => {
  const css = fs.readFileSync(path.join(PAGE_DIR, "styles", "map-views.css"), "utf-8");
  for (const cls of [".mc-ml-user-marker", ".mc-ml-photo-pin", ".mc-ge-search-pin", ".mc-elev-scrub-pin"]) {
    const idx = css.indexOf(`${cls} {`);
    assert.ok(idx >= 0, `Missing ${cls}`);
    const block = css.slice(idx, css.indexOf("}", idx));
    assert.match(block, /position:\s*absolute\s*;/);
  }
  const html = readAllPageMarkupSync(PAGE_DIR);
  assert.match(html, /id="fab-drag-edit"/);
  assert.match(html, /id="world-edit-banner"/);
  assert.match(html, /id="btn-calibrate-world-places"/);
});

test("MapTier0Canvas _unprojectCity inverts _projectCity accurately", async () => {
  setupFakeEnv();
  const { MapTier0Canvas } = await import(pathToFileURL(path.join(JS_DIR, "map-tier0-canvas.js")).href);
  const fakeCanvas = {
    getContext: () => ({}),
    addEventListener: () => {},
    removeEventListener: () => {},
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 600 }),
  };
  const t0 = new MapTier0Canvas(fakeCanvas, {});
  t0.width = 800; t0.height = 600; t0.centerLat = 31.23; t0.centerLng = 121.47; t0.zoom = 13.6;
  const pt = t0._projectCity(31.24, 121.48);
  const back = t0._unprojectCity(pt.x, pt.y);
  assert.ok(Math.abs(back.lat - 31.24) < 1e-5);
  assert.ok(Math.abs(back.lng - 121.48) < 1e-5);
});

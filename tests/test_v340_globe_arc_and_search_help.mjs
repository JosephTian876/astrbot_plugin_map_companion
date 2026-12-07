/**
 * 陪伴地图 v3.4.0 · Track B Frontend Verification Suite
 * ----------------------------------------------------------------------------
 * Covers:
 * - Item #1: Commute postcard headline & postmark rendering (travel-album.js)
 * - Item #5: Persistent user avatar on stale/offline GPS + status pill + Tailscale reconnect popover (map-marker-reconciler.js)
 * - Item #7: 3-context working 「回到小屋」 (AstrBotPluginView / Cottage iframe / Standalone + fallback popover)
 * - Item #8: Street-zoom (z >= 9.0) continuous user↔role tether ray + floating compass badge
 * - Item #10: Real street/rail polyline rendering, [0..progress]/[progress..1] split & ground-following vehicle animation
 * - Item #11: 15-tool SkillsToolsController, IME guard on #ge-search-input, ? 使用说明 across Ctrl+K / Earth search / Result card
 * - Hard Invariants: <= 1,200L non-vendor JS, <= 600L ecosystem-bridge.js, 0 #hex in non-token CSS, 0 raw px border-radius,
 *                    0 out-of-:root --mc-radius-*, 0 bare localStorage, 0 personal lore.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");

import { formatPostmarkStampData, resolveAlbumEntryHeadline } from "../pages/陪伴地图/js/travel-album.js";
import {
  closeUserGpsReconnectPopover,
  formatStaleAgeShort,
  reconcileUserMarker,
  resolveUserMarkerDisplayState,
  resetDismissedGpsHint,
} from "../pages/陪伴地图/js/map-marker-reconciler.js";
import {
  buildCottageDashboardUrl,
  COTTAGE_PAGE_NAME,
  COTTAGE_PLUGIN_NAME,
  isCottageReturnVisible,
  navigateToCottage,
} from "../pages/陪伴地图/js/ecosystem-bridge.js";
import {
  bearingToCompassArrow,
  buildTetherGreatCircleCoords,
  computeInitialBearingDeg,
  computeStreetTetherBadge,
  isGroundTransitMode,
  normalizeWaypointsLngLat,
  samplePolylineAlong,
  splitPolylineByProgress,
} from "../pages/陪伴地图/js/route-geometry.js";
import {
  buildStateOverlayGeoJson,
  ensureBaseVectorOverlayLayers,
} from "../pages/陪伴地图/js/map-earth-tools.js";
import {
  STREET_TETHER_CROSSFADE_ZOOM,
  syncRouteLineModeAnd3dArcs,
  syncStreetZoomTetherOverlay,
} from "../pages/陪伴地图/js/map-cinematic-camera.js";
import {
  computeVehicleArcPose,
  extractActiveTransitVehicles,
} from "../pages/陪伴地图/js/map-3d-transit-vehicles.js";
import {
  BUILTIN_SKILL_TOOLS,
  computeSkillToolStats,
  SkillsToolsController,
} from "../pages/陪伴地图/js/skills-tools-controller.js";
import { attachGoogleEarthHud } from "../pages/陪伴地图/js/map-google-earth-hud.js";
import { GlobalSearchPalette } from "../pages/陪伴地图/js/global-search.js";
import {
  closeSearchGuideModal,
  openSearchGuideModal,
  SEARCH_GUIDE_SECTIONS,
} from "../pages/陪伴地图/js/search-guide-modal.js";

function createFakeElement(tag = "div") {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  const el = {
    tagName: tag.toUpperCase(),
    id: "",
    type: "",
    value: "",
    hidden: false,
    disabled: false,
    checked: false,
    title: "",
    textContent: "",
    _innerHTML: "",
    dataset: {},
    style: {},
    children: [],
    parentElement: null,
    get className() { return [...classes].join(" "); },
    set className(val) {
      classes.clear();
      String(val || "").split(/\s+/).filter(Boolean).forEach((c) => classes.add(c));
    },
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      toggle: (c, force) => {
        const has = classes.has(c);
        const next = force === undefined ? !has : Boolean(force);
        if (next) classes.add(c); else classes.delete(c);
        return next;
      },
      contains: (c) => classes.has(c),
    },
    get innerHTML() { return this._innerHTML; },
    set innerHTML(val) {
      this._innerHTML = String(val ?? "");
      if (val === "") this.children = [];
    },
    appendChild(child) {
      if (!child) return child;
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    append(...nodes) {
      for (const n of nodes) if (n && typeof n === "object") this.appendChild(n);
    },
    insertBefore(child, ref) {
      if (!child) return child;
      child.parentElement = this;
      const idx = this.children.indexOf(ref);
      if (idx >= 0) this.children.splice(idx, 0, child);
      else this.children.push(child);
      return child;
    },
    remove() {
      if (this.parentElement) {
        const i = this.parentElement.children.indexOf(this);
        if (i >= 0) this.parentElement.children.splice(i, 1);
        this.parentElement = null;
      }
    },
    setAttribute(k, v) { attrs.set(k, String(v)); if (k === "id") this.id = String(v); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    removeAttribute(k) { attrs.delete(k); if (k === "hidden") this.hidden = false; },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    removeEventListener(ev, fn) {
      const list = listeners.get(ev);
      if (!list) return;
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
    dispatchEvent(ev) {
      const e = { preventDefault() {}, stopPropagation() {}, target: this, ...ev };
      for (const fn of [...(listeners.get(ev.type) || [])]) fn(e);
    },
    click() { this.dispatchEvent({ type: "click" }); },
    focus() {},
    blur() {},
    select() {},
    contains(other) {
      if (other === this) return true;
      return this.children.some((c) => c === other || c.contains?.(other));
    },
    getBoundingClientRect() { return { left: 100, top: 100, right: 140, bottom: 140, width: 40, height: 40 }; },
    querySelector(sel) {
      const match = (node) => {
        if (sel.startsWith("#")) return node.id === sel.slice(1);
        if (sel.startsWith(".")) return node.classList?.contains(sel.slice(1));
        return node.tagName === sel.toUpperCase();
      };
      const walk = (node) => {
        for (const c of node.children || []) {
          if (match(c)) return c;
          const found = walk(c);
          if (found) return found;
        }
        return null;
      };
      return walk(this);
    },
    querySelectorAll(sel) {
      const out = [];
      const match = (node) => {
        if (sel.startsWith("#")) return node.id === sel.slice(1);
        if (sel.startsWith(".")) return node.classList?.contains(sel.slice(1));
        return node.tagName === sel.toUpperCase();
      };
      const walk = (node) => {
        for (const c of node.children || []) {
          if (match(c)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    },
  };
  return el;
}

function withFakeDom(fn) {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const body = createFakeElement("body");
  const docEl = createFakeElement("html");
  docEl.appendChild(body);
  const winListeners = new Map();
  const doc = {
    body,
    documentElement: docEl,
    hidden: false,
    createElement: (t) => createFakeElement(t),
    getElementById: (id) => docEl.querySelector(`#${id}`),
    querySelector: (sel) => docEl.querySelector(sel),
    addEventListener: (ev, cb) => body.addEventListener(ev, cb),
    removeEventListener: (ev, cb) => body.removeEventListener(ev, cb),
  };
  const win = {
    document: doc,
    innerWidth: 1280,
    innerHeight: 800,
    location: { protocol: "http:", hostname: "127.0.0.1", port: "18768", href: "http://127.0.0.1:18768/", hash: "" },
    addEventListener: (ev, cb) => {
      if (!winListeners.has(ev)) winListeners.set(ev, []);
      winListeners.get(ev).push(cb);
    },
    removeEventListener: (ev, cb) => {
      const list = winListeners.get(ev);
      if (!list) return;
      const idx = list.indexOf(cb);
      if (idx >= 0) list.splice(idx, 1);
    },
    dispatchEvent: (ev) => {
      for (const cb of [...(winListeners.get(ev.type) || [])]) cb({ preventDefault() {}, ...ev });
    },
    requestAnimationFrame: (cb) => { cb(); return 1; },
    cancelAnimationFrame: () => {},
    matchMedia: () => ({ matches: false }),
  };
  win.parent = win;
  win.top = win;
  win.self = win;
  globalThis.document = doc;
  globalThis.window = win;
  try {
    const out = fn({ doc, win, body });
    if (out && typeof out.then === "function") {
      return out.finally(() => {
        globalThis.document = prevDoc;
        globalThis.window = prevWin;
      });
    }
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    return out;
  } catch (err) {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    throw err;
  }
}

// ==================== Item #1: Commute Postcard Headlines & Postmark ====================

test("Item #1: travel-album renders commute headlines & postmark stamp accurately", () => {
  const commuteEntry = {
    place_name: "在途 · 前往 湖畔书店",
    city: "苏黎世",
    room_name: "客厅", // should be suppressed on commute entries
    caption: "公寓 → 湖畔书店 · 步行中",
    created_at: "2026-12-04T08:15:00Z",
    weather_summary: "晴朗 14°C",
  };
  const h = resolveAlbumEntryHeadline(commuteEntry);
  assert.equal(h.isCommute, true);
  assert.equal(h.headline, "在途 · 前往 湖畔书店");
  assert.equal(h.commuteDestination, "湖畔书店");

  const stamp = formatPostmarkStampData(commuteEntry);
  assert.equal(stamp.isCommute, true);
  assert.equal(stamp.headline, "在途 · 前往 湖畔书店");
  assert.equal(stamp.postmarkKind, "POSTMARK · 在途");

  const stayEntry = { place_name: "街角咖啡馆", city: "苏黎世", room_name: "窗边座位", created_at: "2026-12-04T10:00:00Z" };
  const sh = resolveAlbumEntryHeadline(stayEntry);
  assert.equal(sh.isCommute, false);
  assert.equal(sh.headline, "街角咖啡馆 · 窗边座位");
});

// ==================== Item #5: Persistent User Avatar + Offline/Stale Hint ====================

test("Item #5: reconcileUserMarker never deletes user avatar when GPS is stale or offline", () => {
  withFakeDom(({ body, win }) => {
    resetDismissedGpsHint();
    const worldLayer = createFakeElement("div");
    worldLayer.id = "map-layer-world";
    body.appendChild(worldLayer);

    let removedCount = 0;
    const markers = [];
    win.maplibregl = {
      Marker: class {
        constructor({ element }) { this._el = element; this._lngLat = [0, 0]; }
        setLngLat(ll) { this._lngLat = ll; return this; }
        addTo() { markers.push(this); return this; }
        remove() { removedCount += 1; }
      },
    };
    const fakeMap = {};

    // 1) Stale recent GPS -> retains avatar with dimmed .is-stale class + 上次定位 pill + dismissible canvas pill
    const staleState = {
      scope: "private",
      user_device_context: {
        location_source: "stale_recent",
        location: { lat: 30.2741, lng: 120.1551, city: "杭州", age_seconds: 3 * 3600, fresh: false, is_stale: true },
      },
    };
    const staleDisp = resolveUserMarkerDisplayState(staleState, null);
    assert.equal(staleDisp.tier, "stale_recent");
    assert.equal(staleDisp.statusPill, "上次定位 · 3小时前");
    assert.equal(formatStaleAgeShort(30), "30分钟前");

    const mgr = { mlUserMarker: null, _mlUserMeta: null };
    const m1 = reconcileUserMarker(mgr, fakeMap, { state: staleState, snap: null });
    assert.ok(m1 && mgr.mlUserMarker, "User marker must remain rendered when GPS is stale");
    assert.equal(removedCount, 0);
    assert.ok(mgr._mlUserMeta.el.classList.contains("is-stale"));
    assert.equal(mgr._mlUserMeta.el.querySelector(".mc-user-gps-pill")?.textContent, "上次定位 · 3小时前");
    const statusPill = globalThis.document.getElementById("ge-gps-status-pill");
    assert.ok(statusPill && !statusPill.hidden, "Dismissible canvas GPS status pill should be visible");

    // Clicking marker opens Tailscale + 立即上报定位 reconnect popover
    mgr._mlUserMeta.el.click();
    const pop = globalThis.document.getElementById("mc-user-gps-popover");
    assert.ok(pop, "Clicking stale user marker must open reconnect popover");
    const collectText = (n) => [n?.textContent || "", n?.innerHTML || "", ...(n?.children || []).map(collectText)].join(" ");
    const popText = collectText(pop);
    assert.ok(popText.includes("Tailscale") && popText.includes("立即上报定位"), `Popover missing guidance: ${popText}`);
    closeUserGpsReconnectPopover();

    // 2) Transition to offline user_home fallback -> updates in place, NEVER deletes marker!
    const offlineState = {
      scope: "private",
      config: { user_home_city: "上海", user_home_lat: 31.2304, user_home_lng: 121.4737 },
      user_device_context: { location_source: "static_home", location: { available: false } },
    };
    const m2 = reconcileUserMarker(mgr, fakeMap, { state: offlineState, snap: null });
    assert.strictEqual(m2, m1, "Must reuse user marker in place");
    assert.equal(removedCount, 0);
    assert.ok(mgr._mlUserMeta.el.classList.contains("is-offline"));
    assert.equal(mgr._mlUserMeta.el.querySelector(".mc-user-gps-pill")?.textContent, "手机定位未开启 · 常驻城市");

    // 3) Group scope strictly strips user marker (privacy guardrail)
    const grp = reconcileUserMarker(mgr, fakeMap, { state: { ...offlineState, scope: "group" }, snap: null });
    assert.equal(grp, null);
    assert.equal(removedCount, 1);
  });
});

// ==================== Item #7: 3-Context Working 「回到小屋」 ====================

test("Item #7: navigateToCottage works across AstrBotPluginView, Cottage iframe, and Standalone :18768", async () => {
  // Context 1: AstrBot :6185 Plugin-Page Tab (AB-PR-11 bridge)
  let navCall = null;
  const hostWin = {
    location: { protocol: "http:", hostname: "127.0.0.1", port: "6185" },
    AstrBotPluginView: {
      navigatePluginView: async (plugin, page) => {
        navCall = { plugin, page };
        return { ok: true, navigated: true };
      },
    },
  };
  hostWin.parent = hostWin;
  assert.equal(isCottageReturnVisible({}, { win: hostWin }), true);
  const r1 = navigateToCottage({}, { win: hostWin });
  assert.equal(r1.dispatched, true);
  assert.equal(r1.context, "astrbot_plugin_view");
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(navCall, { plugin: COTTAGE_PLUGIN_NAME, page: COTTAGE_PAGE_NAME });

  // Context 1b: AstrBotPluginView returns unsupported -> opens quick-jump popover (ZERO silent dead click!)
  await withFakeDom(async ({ body }) => {
    const unsupWin = {
      document: globalThis.document,
      location: { protocol: "http:", hostname: "127.0.0.1", port: "6185" },
      AstrBotPluginView: {
        navigatePluginView: async () => ({ ok: false, error: "unsupported" }),
      },
    };
    unsupWin.parent = unsupWin;
    navigateToCottage({}, { win: unsupWin });
    await new Promise((r) => setTimeout(r, 15));
    const pop = body.querySelector("#mc-cottage-jump-popover");
    assert.ok(pop, "Unsupported AstrBotPluginView must surface quick-jump popover");
    assert.ok(pop.innerHTML.includes("/#/plugin-page/astrbot_plugin_private_companion/"));
  });

  // Context 2: Embedded directly inside Cottage iframe -> dispatches postMessage with ACK detection
  const posted = [];
  const iframeListeners = new Map();
  const iframeWin = {
    parent: { postMessage: (msg, origin) => posted.push({ msg, origin }) },
    addEventListener: (ev, cb) => iframeListeners.set(ev, cb),
    removeEventListener: (ev) => iframeListeners.delete(ev),
  };
  const r2 = navigateToCottage({}, { win: iframeWin });
  assert.equal(r2.dispatched, true);
  assert.equal(r2.context, "cottage_iframe");
  assert.equal(posted.length, 1);
  assert.equal(posted[0].msg.type, "companion:navigate-cottage");

  // Context 3: Standalone :18768 -> builds reachable :6185 Dashboard URL or uses configured companion_dashboard_url
  const opened = [];
  const standaloneWin = {
    location: { protocol: "http:", hostname: "192.168.1.50", port: "18768" },
    open: (url) => { opened.push(url); return {}; },
  };
  standaloneWin.parent = standaloneWin;
  assert.equal(
    buildCottageDashboardUrl({}, { win: standaloneWin }),
    "http://192.168.1.50:6185/#/plugin-page/astrbot_plugin_private_companion/%E9%99%AA%E4%BC%B4%E5%B0%8F%E5%B1%8B"
  );
  const r3 = navigateToCottage({}, { win: standaloneWin });
  assert.equal(r3.dispatched, true);
  assert.equal(r3.context, "standalone");
  assert.equal(opened.length, 1);
  assert.ok(opened[0].includes(":6185/#/plugin-page/astrbot_plugin_private_companion/"));

  // Custom companion_dashboard_url override
  const customUrl = buildCottageDashboardUrl(
    { config: { companion_dashboard_url: "https://home.example.net/cottage" } },
    { win: standaloneWin }
  );
  assert.equal(customUrl, "https://home.example.net/cottage");
});

// ==================== Item #8: Street-Zoom Continuous User↔Role Tether ====================

test("Item #8: Street-zoom (>=9.0) cross-fades to dashed luminous ground tether + directional compass badge", () => {
  const bearing = computeInitialBearingDeg(31.2304, 121.4737, 47.3769, 8.5417);
  assert.ok(bearing > 290 && bearing < 340, `Expected NW initial bearing, got ${bearing}`);
  assert.equal(bearingToCompassArrow(bearing, 0), "↖");
  assert.equal(STREET_TETHER_CROSSFADE_ZOOM, 9.0);

  // Local dense sampling near endpoints for accurate 200m street-zoom ray alignment
  const coords = buildTetherGreatCircleCoords(31.2304, 121.4737, 47.3769, 8.5417);
  assert.ok(coords.length >= 10, "Tether line must include dense endpoint stops");

  // Badge hidden below zoom 9.0 and in group scope, visible at z >= 9.0 with arrow + city + km
  const dArc = { user_lat: 31.2304, user_lng: 121.4737, user_city: "上海", target_lat: 47.3769, target_lng: 8.5417, target_city: "苏黎世", distance_km: 8920 };
  assert.equal(computeStreetTetherBadge({ distanceArc: dArc, zoom: 7.5 }), null);
  assert.equal(computeStreetTetherBadge({ distanceArc: dArc, zoom: 14.5, isGroup: true }), null);

  const badge = computeStreetTetherBadge({
    distanceArc: dArc,
    mapCenter: { lat: 31.2304, lng: 121.4737 },
    zoom: 15.2,
    mapBearing: 0,
  });
  assert.ok(badge && badge.visible);
  assert.equal(badge.arrow, "↖");
  assert.ok(badge.label.includes("↖ 苏黎世") && badge.label.includes("8,920 km"));

  // Overlay layers include zoom cross-fade opacity + dashed luminous layer mc-distance-dash
  const layers = new Map();
  const sources = new Map();
  const fakeMap = {
    getSource: (id) => sources.get(id) || null,
    addSource: (id, cfg) => sources.set(id, cfg),
    getLayer: (id) => layers.get(id) || null,
    addLayer: (cfg) => layers.set(cfg.id, cfg),
    moveLayer: () => {},
  };
  ensureBaseVectorOverlayLayers(fakeMap, { currentLayerMode: "vector3d" });
  assert.ok(layers.has("mc-distance-dash"), "Dashed luminous tether layer must exist");
  assert.ok(Array.isArray(layers.get("mc-distance-dash").paint["line-dasharray"]));
  assert.ok(Array.isArray(layers.get("mc-distance-line").paint["line-opacity"]), "mc-distance-line opacity must be zoom-interpolated");

  // syncStreetZoomTetherOverlay returns computed badge data cleanly without injecting redundant #mc-street-tether-badge DOM
  withFakeDom(({ body }) => {
    const worldLayer = createFakeElement("div");
    worldLayer.id = "map-layer-world";
    body.appendChild(worldLayer);
    const mapAtStreet = {
      getZoom: () => 15.0,
      getCenter: () => ({ lat: 31.2304, lng: 121.4737 }),
      getBearing: () => 0,
      on: () => {},
    };
    const b1 = syncStreetZoomTetherOverlay(mapAtStreet, { scope: "private", showTrails: true, scene_snapshot: { distance_arc: dArc } });
    assert.ok(b1 && b1.label.includes("苏黎世"));
    assert.equal(globalThis.document.getElementById("mc-street-tether-badge"), null, "Redundant floating #mc-street-tether-badge DOM must NOT be mounted");

    const mapAtGlobe = { ...mapAtStreet, getZoom: () => 3.0 };
    const b2 = syncStreetZoomTetherOverlay(mapAtGlobe, { scope: "private", showTrails: true, scene_snapshot: { distance_arc: dArc } });
    assert.equal(b2, null);
    assert.equal(globalThis.document.getElementById("mc-street-tether-badge"), null);
  });
});

// ==================== Item #10: Real Street/Rail Polyline + Live Progress Split ====================

test("Item #10: Real street/rail waypoints preserved, split [0..p]/[p..1], and ground vehicle follows tangent", () => {
  assert.equal(isGroundTransitMode("walk"), true);
  assert.equal(isGroundTransitMode("rail"), true);
  assert.equal(isGroundTransitMode("flight"), false);

  // L-shaped street polyline: East then North
  const rawWps = [[47.370, 8.530], [47.370, 8.540], [47.378, 8.540]];
  const lngLat = normalizeWaypointsLngLat(rawWps);
  assert.equal(lngLat.length, 3);
  assert.deepEqual(lngLat[0], [8.53, 47.37]);

  // At progress=0.25 (on East leg) bearing ~ 90°; at progress=0.75 (on North leg) bearing ~ 0°
  const sEast = samplePolylineAlong(lngLat, 0.25);
  const sNorth = samplePolylineAlong(lngLat, 0.75);
  assert.ok(Math.abs(sEast.bearingDeg - 90) < 3, `Expected ~90° East bearing, got ${sEast.bearingDeg}`);
  assert.ok(sNorth.bearingDeg < 3 || sNorth.bearingDeg > 357, `Expected ~0° North bearing, got ${sNorth.bearingDeg}`);

  const split = splitPolylineByProgress(lngLat, 0.6);
  assert.ok(split.traversed.length >= 3, "Traversed polyline must include corner + split point");
  assert.ok(split.remaining.length >= 2, "Remaining polyline must start at split point to destination");
  assert.deepEqual(split.traversed[split.traversed.length - 1], split.remaining[0]);

  // buildStateOverlayGeoJson preserves edge.waypoints instead of replacing with straight great circle
  const state = {
    showTrails: true,
    places: [
      { place_id: "p1", lat: 47.370, lng: 8.530, name: "车站" },
      { place_id: "p2", lat: 47.378, lng: 8.540, name: "公园" },
    ],
    edges: [{ edge_id: "e1", from_place_id: "p1", to_place_id: "p2", mode: "walk", waypoints: rawWps }],
    scene_snapshot: {
      place_id: "p1",
      transit: { edge_id: "e1", from_place_id: "p1", to_place_id: "p2", mode: "walk", progress: 0.6, active: true, waypoints: rawWps },
    },
  };
  const geo = buildStateOverlayGeoJson(state, () => [[8.53, 47.37], [8.54, 47.378]]);
  assert.equal(geo.edgeFeatures[0].geometry.coordinates.length, 3);
  assert.equal(geo.edgeFeatures[0].properties.has_real_waypoints, true);
  assert.equal(geo.transitTraversedFeatures.length, 1);
  assert.equal(geo.transitRemainingFeatures.length, 1);

  // Ground transit vehicle follows polyline at ground level (peakM === 0, pitchDeg === 0), NOT parabolic sky arc!
  const vehicles = extractActiveTransitVehicles(state, []);
  assert.equal(vehicles.length, 1);
  assert.equal(vehicles[0].groundFollowing, true);
  const pose = computeVehicleArcPose(vehicles[0]);
  assert.equal(pose.groundFollowing, true);
  assert.equal(pose.peakM, 0);
  assert.equal(pose.pitchDeg, 0);

  // syncRouteLineModeAnd3dArcs keeps routed ground edge on mc-edges-line (0 WebGL parabolic arcs) & shows split layers
  const vis = new Map();
  const srcData = new Map();
  let arcsOut = null;
  const mockMap = {
    getLayer: (id) => ({ id }),
    getSource: (id) => ({ setData: (fc) => srcData.set(id, fc) }),
    setLayoutProperty: (id, k, v) => vis.set(`${id}:${k}`, v),
    setPaintProperty: () => {},
  };
  syncRouteLineModeAnd3dArcs(mockMap, { setArcs: (a) => { arcsOut = a; } }, state, { routeLineMode: "arc_3d" });
  assert.equal(vis.get("mc-edges-line:visibility"), "visible");
  assert.equal(vis.get("mc-transit-traversed-line:visibility"), "visible");
  assert.equal(vis.get("mc-transit-remaining-line:visibility"), "visible");
  assert.equal(arcsOut.length, 0, "Routed ground edge must NOT duplicate as WebGL 3D parabolic arc");
  assert.equal(srcData.get("mc-transit-traversed").features.length, 1);
  assert.equal(srcData.get("mc-transit-remaining").features.length, 1);
});

// ==================== Item #11: 14-Tool Skills, IME Guard & ? 使用说明 Modal ====================

test("Item #11: SkillsToolsController exposes all 15 tools with dynamic preset counts", async () => {
  assert.equal(BUILTIN_SKILL_TOOLS.length, 15);
  const stats = computeSkillToolStats(BUILTIN_SKILL_TOOLS);
  assert.equal(stats.total, 15);
  assert.equal(stats.enabledCount, 15);
  assert.equal(BUILTIN_SKILL_TOOLS.filter((t) => t.tier === "basic").length, 8);
  assert.equal(BUILTIN_SKILL_TOOLS.filter((t) => t.tier === "advanced").length, 7);

  const toasts = [];
  const ctrl = new SkillsToolsController({ ui: { toast: (m) => toasts.push(m) } });
  assert.equal(ctrl.tools.length, 15);
});

test("Item #11: IME Enter guard on #ge-search-input & ? 使用说明 modal wired in Ctrl+K, Earth search & Result card", async () => {
  await withFakeDom(async ({ doc, body }) => {
    // 1) Mount Earth HUD & test IME composition guard (including 80ms Safari grace window) + ? 使用说明 buttons
    const worldLayer = createFakeElement("div");
    worldLayer.id = "map-layer-world";
    body.appendChild(worldLayer);
    const mockMap = {
      getZoom: () => 12,
      getPitch: () => 0,
      getBearing: () => 0,
      getCenter: () => ({ lat: 47.3769, lng: 8.5417 }),
      on: () => {},
      off: () => {},
    };
    let searchCalls = 0;
    const hud = attachGoogleEarthHud(mockMap, worldLayer, {
      onSearchQuery: async () => { searchCalls += 1; return []; },
      onLocalSearch: () => [],
    });

    const geInput = doc.getElementById("ge-search-input");
    assert.ok(geInput, "#ge-search-input must mount");
    // Enter while IME composing MUST NOT trigger search!
    geInput.value = "suli";
    geInput.dispatchEvent({ type: "compositionstart" });
    geInput.dispatchEvent({ type: "keydown", key: "Enter", isComposing: true });
    assert.equal(searchCalls, 0, "IME Enter during compositionstart must NOT submit search");
    geInput.dispatchEvent({ type: "compositionend" });
    geInput.value = "苏黎世";
    // Within 80ms Safari WebKit compositionend grace window -> MUST still guard Enter!
    geInput.dispatchEvent({ type: "keydown", key: "Enter", isComposing: false });
    assert.equal(searchCalls, 0, "Immediate Enter within 80ms Safari grace window must NOT prematurely submit");
    await new Promise((r) => setTimeout(r, 95));
    geInput.dispatchEvent({ type: "keydown", key: "Enter", isComposing: false });
    assert.equal(searchCalls, 1, "Enter after 80ms compositionend grace window must trigger search");

    // ? 使用说明 inside Earth search bar
    const geHelpBtn = doc.getElementById("btn-ge-search-help");
    assert.ok(geHelpBtn, "#btn-ge-search-help must exist in Earth search bar");
    geHelpBtn.click();
    const modal1 = doc.getElementById("mc-search-guide-modal");
    assert.ok(modal1, "Clicking ? 使用说明 must open search guide modal");
    assert.equal(modal1.dataset.guideContext, "earth_search");
    const cardHtml = modal1.children[0]?.innerHTML || modal1.innerHTML;
    assert.ok(cardHtml.includes("WASD") && cardHtml.includes("Alt") && cardHtml.includes("回档"));
    closeSearchGuideModal();
    assert.equal(doc.getElementById("mc-search-guide-modal"), null);

    // ? 使用说明 inside Search Result detail card (#ge-knowledge-card)
    hud.showKnowledgeCard({ name: "苏黎世湖", city: "苏黎世", region: "瑞士", kind: "landmark", lat: 47.3663, lng: 8.5450 });
    const kcHelpBtn = doc.getElementById("btn-ge-kc-help");
    assert.ok(kcHelpBtn, "#btn-ge-kc-help must exist inside search result detail card");
    kcHelpBtn.click();
    assert.equal(doc.getElementById("mc-search-guide-modal")?.dataset.guideContext, "search_result_card");
    closeSearchGuideModal();
    hud.destroy();

    // 2) Ctrl+K GlobalSearchPalette injects ? 使用说明 button dynamically (0 index.html edits)
    const modalGs = createFakeElement("div");
    modalGs.id = "modal-global-search";
    const inputRow = createFakeElement("div");
    inputRow.className = "mc-gs-input-row";
    const gsInput = createFakeElement("input"); gsInput.id = "global-search-input";
    const gsClose = createFakeElement("button"); gsClose.id = "btn-global-search-close";
    inputRow.append(gsInput, gsClose);
    modalGs.appendChild(inputRow);
    body.appendChild(modalGs);

    const palette = new GlobalSearchPalette({});
    palette.bindEvents();
    const gsHelpBtn = doc.getElementById("btn-global-search-help");
    assert.ok(gsHelpBtn, "#btn-global-search-help must be injected into Ctrl+K palette");
    gsHelpBtn.click();
    assert.equal(doc.getElementById("mc-search-guide-modal")?.dataset.guideContext, "ctrl_k_search");
    assert.equal(SEARCH_GUIDE_SECTIONS.length, 4);
    closeSearchGuideModal();
  });
});

// ==================== Global Architecture & Design-Token Invariants ====================

test("v3.4.0 Track B Invariants: JS line limits, node --check, 0 #hex CSS, 0 raw px border-radius, 0 bare localStorage", () => {
  const jsFiles = fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js"));
  for (const file of jsFiles) {
    const full = path.join(JS_DIR, file);
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${file} exceeds 1,200L cap (${lines}L)`);
    if (file === "ecosystem-bridge.js") {
      assert.ok(lines <= 600, `ecosystem-bridge.js exceeds 600L cap (${lines}L)`);
    }
    if (file !== "state-store.js") {
      assert.ok(!/\blocalStorage\b/.test(src), `Bare localStorage forbidden in ${file}`);
    }
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
  }

  const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  const hexMatches = mapViewsCss.match(/#[0-9a-fA-F]{3,8}\b/g) || [];
  assert.deepEqual(hexMatches, [], `Found raw #hex in map-views.css: ${hexMatches.join(", ")}`);
  const rawPxRadius = [];
  for (const m of mapViewsCss.matchAll(/border-radius\s*:\s*([^;]+);/gi)) {
    const val = m[1].trim();
    const stripped = val.replace(/var\([^)]*\)/g, "");
    if (/\d+px/i.test(stripped)) rawPxRadius.push(`border-radius: ${val}`);
  }
  assert.deepEqual(rawPxRadius, [], `Found raw px border-radius in map-views.css: ${rawPxRadius.join("; ")}`);
  assert.ok(!/--mc-radius-[a-z-]+\s*:/i.test(mapViewsCss), "Out-of-:root --mc-radius-* definition forbidden in map-views.css");
});

test("v3.4.0 Hot-Deploy #14 QA R2 Fixes: P0 #2 z-index 1200, P1 #3 pill/tether separation, P1 #5 Skills trigger, P2 #7 light-theme help contrast", () => {
  const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  const mobileCss = fs.readFileSync(path.join(PAGE_DIR, "css", "mobile-responsive.css"), "utf8");
  const indexHtml = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");

  // P0 #2: #mc-search-guide-modal z-index === 1200 (strictly above #modal-global-search)
  assert.match(mapViewsCss, /\.mc-search-guide-backdrop\s*\{[^}]*z-index:\s*1200;/s);
  withFakeDom(({ doc }) => {
    const modal = openSearchGuideModal({ context: "ctrl_k_search" });
    assert.ok(modal, "Search guide modal must mount");
    assert.equal(modal.style.zIndex, "1200", "Inline z-index must be 1200 above Ctrl+K modal");
    closeSearchGuideModal();
  });

  // P1 #3: Desktop offline pill below search bar (top: 108px, left: 16px) & Mobile pill top: 102px; redundant tether badge removed
  assert.match(mapViewsCss, /\.mc-ge-gps-status-pill\s*\{[^}]*top:\s*108px;[^}]*left:\s*16px;/s);
  assert.match(mapViewsCss, /@media\s*\(max-width:\s*720px\)[\s\S]*\.mc-ge-gps-status-pill\s*\{[^}]*top:\s*102px;[^}]*left:\s*10px;/s);
  assert.equal(mapViewsCss.includes(".mc-street-tether-badge"), false, "Redundant .mc-street-tether-badge CSS must be removed");

  // P1 #5: Visible 🧩 内置技能 triggers in Topbar & Workshop Drawer (+ mobile topbar hides desktop trigger to prevent overflow)
  assert.ok(indexHtml.includes('id="btn-open-skills"'), "Topbar must include #btn-open-skills trigger");
  assert.ok(indexHtml.includes('id="btn-workshop-open-skills"'), "Workshop drawer must include #btn-workshop-open-skills trigger");
  assert.ok(indexHtml.includes("内置技能"), "Visible Skills button must display 内置技能 label");
  assert.ok(mobileCss.includes("#btn-open-skills"), "mobile-responsive.css must hide desktop #btn-open-skills on 390px mobile topbar");

  // P2 #7a: Light themes (dawn/courtyard/dusk/contrast) + mobile ? 使用说明 high-contrast semantic tokens
  for (const th of ["dawn", "courtyard", "dusk", "contrast"]) {
    assert.ok(mapViewsCss.includes(`:root[data-theme="${th}"] #btn-ge-search-help`), `Missing light-theme contrast rule for ${th}`);
  }
  assert.match(mapViewsCss, /#btn-ge-search-help[\s\S]*background:\s*var\(--mc-accent-quiet\);[\s\S]*color:\s*var\(--mc-text-strong\);/);
});

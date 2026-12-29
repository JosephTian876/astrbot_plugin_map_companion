/**
 * Phase 2 · Map Frontend Commit 1 Tests:
 * 1. Four-state linkage diagnostic capsule & frosted popover (standalone / pending / partial / full)
 * 2. Honest avatar copy when role_identity.read permission is missing
 * 3. Above-the-fold active schedule banner & dual-tab switching (今日行程 ↔ 前往下一站)
 * 4. follow_user zero-skew clock across topbar, sky resonance ribbon & dual-city model
 * 5. Unified temperature formatting & honest weather source badges (与小屋同源 / 实时天气 / 离线估算)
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

const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

function createFakeEl(tag = "div") {
  const cls = new Set();
  const listeners = new Map();
  const attrs = new Map();
  let _innerHTML = "";
  const el = {
    tagName: String(tag).toUpperCase(),
    id: "",
    className: "",
    textContent: "",
    title: "",
    hidden: false,
    disabled: false,
    dataset: {},
    style: {},
    children: [],
    parentElement: null,
    isConnected: true,
    get innerHTML() {
      return _innerHTML;
    },
    set innerHTML(val) {
      _innerHTML = String(val ?? "");
      el.children = [];
    },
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
    getBoundingClientRect: () => ({ left: 20, top: 20, bottom: 52, width: 160, height: 32 }),
    scrollIntoView() {},
    appendChild(ch) {
      ch.parentElement = el;
      el.children.push(ch);
      return ch;
    },
    remove() {
      el.isConnected = false;
      if (el.parentElement) {
        const idx = el.parentElement.children.indexOf(el);
        if (idx >= 0) el.parentElement.children.splice(idx, 1);
        el.parentElement = null;
      }
    },
    contains(target) {
      if (target === el) return true;
      return el.children.some((c) => typeof c.contains === "function" && c.contains(target));
    },
    querySelector(sel) {
      const wantId = sel.startsWith("#") ? sel.slice(1) : null;
      const wantCls = sel.startsWith(".") ? sel.slice(1) : null;
      for (const ch of el.children) {
        if (wantId && ch.id === wantId) return ch;
        if (wantCls && (ch.classList?.contains?.(wantCls) || String(ch.className || "").split(/\s+/).includes(wantCls))) return ch;
        const nested = ch.querySelector?.(sel);
        if (nested) return nested;
      }
      return null;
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
    focus() {},
  };
  return el;
}

function withFakeDom(fn) {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const body = createFakeEl("body");
  const docListeners = new Map();
  const findById = (node, id) => {
    if (node.id === id) return node;
    for (const ch of node.children || []) {
      const hit = findById(ch, id);
      if (hit) return hit;
    }
    return null;
  };
  const collectAll = (node, out = []) => {
    out.push(node);
    for (const ch of node.children || []) collectAll(ch, out);
    return out;
  };
  const doc = {
    body,
    documentElement: createFakeEl("html"),
    createElement: (tag) => createFakeEl(tag),
    getElementById: (id) => findById(body, id),
    querySelectorAll: (sel) => {
      const all = collectAll(body);
      if (sel === "[data-sidebar-tab]") return all.filter((n) => n.getAttribute("data-sidebar-tab"));
      if (sel === ".mc-triad-btn[data-view]") return all.filter((n) => String(n.className || "").includes("mc-triad-btn") && n.getAttribute("data-view"));
      return [];
    },
    addEventListener: (type, fn) => {
      if (!docListeners.has(type)) docListeners.set(type, new Set());
      docListeners.get(type).add(fn);
    },
    removeEventListener: (type, fn) => docListeners.get(type)?.delete(fn),
    dispatchEvent: (ev) => {
      for (const fn of docListeners.get(ev.type) || []) fn(ev);
    },
  };
  globalThis.document = doc;
  globalThis.window = { innerWidth: 1440 };
  try {
    return fn({ doc, body });
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
}

test("Four-state linkage diagnostics: standalone / pending_authorization / partial / full & 6 checklist items", async () => {
  const { resolveLinkageDiagnostics } = await importJs("linkage-diagnostics.js");

  // 1. standalone
  const s1 = resolveLinkageDiagnostics({ companion_connected: false });
  assert.equal(s1.status, "standalone");
  assert.equal(s1.cls, "is-standalone");
  assert.equal(s1.items.length, 6);
  assert.equal(s1.items.every((i) => i.ok === false), true);

  // 2. pending_authorization (connected but 0 granted / unauthorized)
  const s2 = resolveLinkageDiagnostics({
    companion_connected: true,
    companion_permissions: { bound: false, authorized: false, granted: [] },
    scene_snapshot: { weather: { condition: "晴", temperature_c: 12, source: "fallback" } },
  });
  assert.equal(s2.status, "pending_authorization");
  assert.equal(s2.cls, "is-pending");
  assert.equal(s2.avatarPermissionGranted, false);
  assert.equal(s2.items.find((i) => i.id === "avatar").ok, false);
  assert.equal(s2.items.find((i) => i.id === "weather").detail, "离线估算");

  // 3. partial (some granted, some missing)
  const s3 = resolveLinkageDiagnostics({
    companion_connected: true,
    linkage_status: "partial",
    linkage_diagnostics: {
      status: "partial",
      connected: true,
      authorized: true,
      default_capabilities: [
        "role_identity.read",
        "role_context.read",
        "external_state.write",
        "room_state.sync",
        "device_context.read",
      ],
      capabilities: [
        { key: "role_identity.read", granted: true },
        { key: "role_context.read", granted: true },
        { key: "room_state.sync", granted: false },
        { key: "device_context.read", granted: false },
      ],
    },
    config: { ui_theme_configured: "auto_follow_cottage" },
    scene_snapshot: { weather: { condition: "晴", temperature_c: 18, source: "host:qweather" } },
  });
  assert.equal(s3.status, "partial");
  assert.equal(s3.cls, "is-partial");
  assert.equal(s3.items.find((i) => i.id === "avatar").ok, true);
  assert.equal(s3.items.find((i) => i.id === "schedule").ok, true);
  assert.equal(s3.items.find((i) => i.id === "weather").ok, true);
  assert.equal(s3.items.find((i) => i.id === "weather").detail, "与小屋同源");
  assert.equal(s3.items.find((i) => i.id === "theme").ok, true);
  assert.equal(s3.items.find((i) => i.id === "room_sync").ok, false);
  assert.equal(s3.items.find((i) => i.id === "device_location").ok, false);

  // 4. full
  const s4 = resolveLinkageDiagnostics({
    companion_connected: true,
    linkage_status: "full",
    linkage_diagnostics: {
      status: "full",
      connected: true,
      authorized: true,
      capabilities: [
        { key: "role_identity.read", granted: true },
        { key: "role_context.read", granted: true },
        { key: "external_state.write", granted: true },
        { key: "room_state.sync", granted: true },
        { key: "device_context.read", granted: true },
      ],
      room_sync: { granted: true, confirmed: true, confirmed_revision: 1, revision: 1 },
    },
    config: { ui_theme_configured: "auto_follow_cottage" },
    scene_snapshot: { weather: { condition: "晴", temperature_c: 19, source: "host_snapshot" } },
  });
  assert.equal(s4.status, "full");
  assert.equal(s4.cls, "is-full");
  assert.equal(s4.grantedItemsCount, 6);
});

test("TopbarController renders 4-state diagnostic capsule and opens frosted diagnostic popover", async () => {
  const { TopbarController } = await importJs("topbar-controller.js");
  const { openLinkageDiagnosticPopover } = await importJs("linkage-diagnostics.js");
  withFakeDom(({ doc, body }) => {
    const titleEl = createFakeEl("span"); titleEl.id = "topbar-world-name";
    const subEl = createFakeEl("button"); subEl.id = "topbar-world-sub";
    body.appendChild(titleEl);
    body.appendChild(subEl);

    let openedCottage = 0;
    let synced = 0;
    const ctrl = new TopbarController({
      openPopover: openLinkageDiagnosticPopover,
      onOpenCottageAuth: () => { openedCottage++; },
      onSyncLinkage: async () => { synced++; return { companion_connected: true, linkage_status: "full" }; },
    });

    ctrl.render({
      activeView: "map",
      companion_connected: true,
      companion_permissions: { bound: false, authorized: false, granted: [] },
      world: { name: "海湾港城", mode: "real" },
    });
    assert.equal(subEl.classList.contains("is-pending"), true);
    assert.ok(subEl.textContent.includes("待开启同步"));

    subEl.click();
    const pop = doc.getElementById("mc-linkage-popover");
    assert.ok(pop, "Clicking #topbar-world-sub must open #mc-linkage-popover");
    assert.equal(subEl.getAttribute("aria-expanded"), "true");
    assert.ok(pop.innerHTML.includes("前往陪伴小屋调整授权"));
    assert.ok(pop.innerHTML.includes("立即同步"));
    assert.ok(pop.innerHTML.includes("角色头像"));
    assert.ok(pop.innerHTML.includes("今日日程与活动"));
    assert.ok(pop.innerHTML.includes("实况天气"));
    assert.ok(pop.innerHTML.includes("小屋主题"));
    assert.ok(pop.innerHTML.includes("房间同步"));
    assert.ok(pop.innerHTML.includes("手机定位"));

    doc.dispatchEvent({ type: "keydown", key: "Escape" });
    assert.equal(doc.getElementById("mc-linkage-popover"), null);
    assert.equal(subEl.getAttribute("aria-expanded"), "false");
    ctrl.destroy();
    assert.equal(openedCottage, 0);
    assert.equal(synced, 0);
  });
});

test("Honest avatar sync copy distinguishes missing role_identity.read permission vs missing image", async () => {
  const { resolveAvatarSyncStatusCopy, renderAvatarSyncStatus } = await importJs("linkage-diagnostics.js");

  const missingPerm = resolveAvatarSyncStatusCopy({
    companion_connected: true,
    avatar: { mode: "auto_sync", source: "monogram", avatar_permission_granted: false },
    companion_permissions: { bound: true, granted: ["role_context.read"] },
  });
  assert.equal(missingPerm.needsAuthAction, true);
  assert.ok(missingPerm.text.includes("尚未开启"), `Expected missing-permission message, got: ${missingPerm.text}`);
  assert.equal(missingPerm.text.includes("暂未在角色档案中检测到头像"), false);

  const grantedNoImg = resolveAvatarSyncStatusCopy({
    companion_connected: true,
    avatar: { mode: "auto_sync", source: "monogram", avatar_permission_granted: true },
    companion_permissions: { bound: true, granted: ["role_identity.read"] },
  });
  assert.equal(grantedNoImg.needsAuthAction, false);
  assert.ok(grantedNoImg.text.includes("暂未在角色档案中检测到头像"));

  withFakeDom(({ body }) => {
    const statusEl = createFakeEl("div");
    body.appendChild(statusEl);
    let clicked = 0;
    renderAvatarSyncStatus(
      statusEl,
      {
        companion_connected: true,
        avatar: { mode: "auto_sync", source: "monogram", avatar_permission_granted: false },
      },
      { onOpenCottageAuth: () => { clicked++; } }
    );
    const btn = statusEl.querySelector("#btn-avatar-open-cottage-auth");
    assert.ok(btn, "Must render inline button to open Cottage authorization");
    btn.click();
    assert.equal(clicked, 1);
  });
});

test("Above-the-fold active schedule banner & dual-tab switcher default to 今日行程 when synced", async () => {
  const { resolveActiveScheduleBanner, createSidebarScheduleDualTabHelper } = await importJs("linkage-diagnostics.js");

  const banner = resolveActiveScheduleBanner(
    {
      scope: "private",
      scene_snapshot: {
        timezone: "Asia/Shanghai",
        active_calendar_item: {
          title: "被炉听黑胶与闲聊放松",
          start_local: "21:10",
          end_local: "22:35",
          room_name: "海景起居室",
          status: "active",
        },
      },
    },
    [
      { id: "l1", status: "completed" },
      { id: "l2", status: "arrived", source: "companion_schedule" },
      { id: "l3", status: "planned", source: "companion_schedule" },
    ]
  );
  assert.ok(banner);
  assert.equal(banner.stateLabel, "进行中");
  assert.equal(banner.windowStr, "21:10–22:35");
  assert.equal(banner.title, "被炉听黑胶与闲聊放松");
  assert.equal(banner.progressLabel, "1/3");

  withFakeDom(({ body }) => {
    const bannerEl = createFakeEl("div"); bannerEl.id = "sidebar-active-schedule-banner";
    const tabItin = createFakeEl("button"); tabItin.id = "tab-sidebar-itinerary"; tabItin.setAttribute("data-sidebar-tab", "itinerary");
    const tabRoutes = createFakeEl("button"); tabRoutes.id = "tab-sidebar-routes"; tabRoutes.setAttribute("data-sidebar-tab", "routes");
    const panelItin = createFakeEl("div"); panelItin.id = "sidebar-itinerary-panel";
    const panelRoutes = createFakeEl("div"); panelRoutes.id = "sidebar-dest-list";
    body.appendChild(bannerEl);
    body.appendChild(tabItin);
    body.appendChild(tabRoutes);
    body.appendChild(panelItin);
    body.appendChild(panelRoutes);

    const fakeUi = { state: { scope: "private", scene_snapshot: {} } };
    const helper = createSidebarScheduleDualTabHelper(fakeUi);

    // No schedule yet -> defaults to routes
    helper.sync(fakeUi.state, []);
    assert.equal(helper.getTab(), "routes");
    assert.equal(panelRoutes.hidden, false);
    assert.equal(panelItin.hidden, true);

    // Synced companion schedule arrives -> auto-switches above-the-fold tab to itinerary
    helper.sync(fakeUi.state, [
      { id: "c1", source: "companion_schedule", status: "arrived", title: "傍晚海滨漫步", place_name: "港湾步道", departure_local: "18:00", dwell_minutes: 45 },
    ]);
    assert.equal(helper.getTab(), "itinerary");
    assert.equal(panelItin.hidden, false);
    assert.equal(panelRoutes.hidden, true);
    assert.equal(bannerEl.hidden, false);
    assert.ok(bannerEl.innerHTML.includes("傍晚海滨漫步"));

    // User clicks routes tab -> stays on routes even after subsequent sync
    tabRoutes.click();
    assert.equal(helper.getTab(), "routes");
    assert.equal(panelRoutes.hidden, false);
    helper.sync(fakeUi.state, [
      { id: "c1", source: "companion_schedule", status: "arrived", title: "傍晚海滨漫步", place_name: "港湾步道", departure_local: "18:00", dwell_minutes: 45 },
    ]);
    assert.equal(helper.getTab(), "routes");

    // Group scope always hides itinerary tab
    fakeUi.state = { scope: "group", scene_snapshot: {} };
    helper.sync(fakeUi.state, []);
    assert.equal(tabItin.hidden, true);
    assert.equal(panelItin.hidden, true);
  });
});

test("follow_user zero-skew clock, unified temperature precision, and honest weather source badges", async () => {
  const { buildSkyResonanceRibbonModel } = await importJs("sky-resonance-ribbon.js");
  const { buildTopbarLiveParts } = await importJs("topbar-controller.js");
  const { buildDualCityResonanceModel } = await importJs("map-synergy-hud.js");
  const { formatUnifiedTemp, resolveWeatherSourceMeta } = await importJs("linkage-diagnostics.js");

  // Fixed wall clock: 2026-12-16T13:15:00Z => 21:15 Asia/Shanghai
  const now2115 = new Date("2026-12-16T13:15:00Z");
  const state = {
    scope: "private",
    world: { role_name: "星屿" },
    config: { role_timezone_mode: "follow_user", user_home_timezone: "Asia/Shanghai" },
    user_home: { city: "杭州", timezone: "Asia/Shanghai", lat: 30.27, lng: 120.15 },
    user_live_context: {
      location: { city: "杭州", lat: 30.27, lng: 120.15 },
      weather: { condition: "多云", temperature_c: 11.4, source: "host:qweather" },
    },
    scene_snapshot: {
      role_name: "星屿",
      city: "海湾镇",
      latitude: 47.37,
      longitude: 8.54,
      timezone: "Europe/Zurich",
      timezone_mode: "follow_user",
      // Intentionally stale backend label (21:14 vs live 21:15) + fractional temp (-1.7)
      local_time_label: "21:14",
      weather: { condition: "微雪", temperature_c: -1.7, source: "host:qweather" },
      distance_arc: { distance_km: 8820, user_timezone: "Asia/Shanghai", timezone_mode: "follow_user" },
    },
  };

  const ribbon = buildSkyResonanceRibbonModel(state, now2115);
  assert.equal(ribbon.ownerTime, "21:15");
  assert.equal(ribbon.roleTime, "21:15", "follow_user partner clock MUST share live frontend clock (zero 21:15 vs 21:14 skew)");
  assert.equal(ribbon.roleWeatherSourceLabel, "与小屋同源");
  assert.ok(ribbon.roleMeta.includes("-2°C"), `Unified temp expected -2°C, got ${ribbon.roleMeta}`);

  const dual = buildDualCityResonanceModel(state, now2115);
  assert.equal(dual.ownerTime, "21:15");
  assert.equal(dual.roleTime, "21:15");

  const topbarParts = buildTopbarLiveParts(state.scene_snapshot, state.config, {
    nowDate: now2115,
    userTimezone: "Asia/Shanghai",
  });
  assert.equal(topbarParts.time, "21:15 · 同频");
  assert.equal(topbarParts.weather, "微雪 -2°C", "Topbar and sky ribbon MUST format -1.7°C identically as -2°C");
  assert.equal(topbarParts.weatherSourceLabel, "与小屋同源");

  // Weather source badges
  assert.equal(resolveWeatherSourceMeta({ source: "host:qweather" }).label, "与小屋同源");
  assert.equal(resolveWeatherSourceMeta({ source: "open-meteo" }).label, "实时天气");
  assert.equal(resolveWeatherSourceMeta({ source: "fallback" }).label, "离线估算");
  assert.equal(resolveWeatherSourceMeta({ source: "fallback" }).isFallback, true);

  // Unified temperature edge cases
  assert.equal(formatUnifiedTemp(-0.2), "0°C");
  assert.equal(formatUnifiedTemp(-1.7), "-2°C");
  assert.equal(formatUnifiedTemp(20.4), "20°C");
  assert.equal(formatUnifiedTemp(null), "");

  // index.html structure sanity
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  assert.ok(html.includes('id="sidebar-active-schedule-banner"'));
  assert.ok(html.includes('id="sidebar-schedule-route-card"'));
  assert.ok(html.includes('data-sidebar-tab="itinerary"'));
  assert.ok(html.includes('data-sidebar-tab="routes"'));
});

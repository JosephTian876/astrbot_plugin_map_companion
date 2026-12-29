/**
 * Weather Sync, Linkage Diagnostics & Panel Rendering Frontend Regression Suite:
 * 1. ui-panels.js dataset.sig skips .innerHTML rewrites on identical SSE ticks (zero flicker / focus loss)
 *    + container-level delegated events across all 4 sidebar lists.
 * 2. linkage-diagnostics.js honest room_sync (green ONLY when revision > 0) + honest weather status
 *    + quick jump button to Weather Sync settings.
 * 3. Weather Sync settings card rendering, Ctrl+K discoverability, CSS token-only hygiene & >= 44px mobile rules.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { readSettingsModalMarkupSync } from "./_markup_helper.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

function toUrl(p) {
  return pathToFileURL(p).href;
}

function makeFakeEl(id = "", tag = "DIV") {
  const attrs = new Map();
  const classes = new Set();
  const listeners = new Map();
  let htmlWrites = 0;
  let _html = "";
  const el = {
    id,
    tagName: tag.toUpperCase(),
    hidden: false,
    disabled: false,
    value: "",
    textContent: "",
    title: "",
    className: "",
    dataset: {},
    style: {},
    isConnected: true,
    get innerHTML() {
      return _html;
    },
    set innerHTML(v) {
      htmlWrites += 1;
      _html = String(v ?? "");
    },
    get htmlWrites() {
      return htmlWrites;
    },
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
      contains(c) { return classes.has(c); },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener() {},
    contains(child) {
      return child === el || Boolean(child && child._parent === el);
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    dispatch(type, ev) {
      for (const fn of listeners.get(type) || []) fn(ev);
    },
  };
  return el;
}

test("UiPanels uses dataset.sig to skip unchanged SSE .innerHTML rewrites & delegates clicks", async () => {
  const nodes = new Map();
  for (const id of [
    "sidebar-dest-list",
    "sidebar-timeline-list",
    "sidebar-photo-strip",
    "sidebar-memory-list",
    "sidebar-edge-count",
    "sidebar-role-name",
    "sidebar-mood-badge",
    "sidebar-presence-badge",
    "sidebar-place-line",
    "sidebar-familiarity-line",
    "sidebar-status-quote",
  ]) {
    nodes.set(id, makeFakeEl(id));
  }

  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => nodes.get(id) || null,
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
  };

  try {
    const { UiPanels } = await import(toUrl(path.join(JS_DIR, "ui-panels.js")));
    const calls = { travel: [], queue: [], hover: [], focus: [], postcard: [], memory: [] };
    const ui = new UiPanels({
      onStartTravel: (pid, mode) => calls.travel.push([pid, mode]),
      onQueueNextStop: (pid, opts) => calls.queue.push([pid, opts.clear]),
      onHoverRoute: (pid) => calls.hover.push(pid),
      onFocusPlaceId: (pid) => calls.focus.push(pid),
      onOpenTimelinePostcard: (entry) => calls.postcard.push(entry),
      onOpenMemoryDetail: (mem) => calls.memory.push(mem),
    });

    const baseState = {
      scope: "private",
      world: { world_id: "w1", role_id: "r1", mode: "real", world_familiarity: "all_known" },
      places: [
        { place_id: "p1", name: "海边书店", city: "杭州" },
        { place_id: "p2", name: "西湖长堤", city: "杭州" },
      ],
      edges: [{ from_place_id: "p1", to_place_id: "p2", mode: "walk", label: "散步", duration_min: 12 }],
      presence: { current_place_id: "p1" },
      scene_snapshot: { place_id: "p1", place_name: "海边书店", role_name: "小猫", status_line: "翻书" },
      timelineDayOffset: 0,
      timeline: [{ day_offset: 0, place_id: "p2", time_label: "09:30", summary: "晨跑" }],
      photo_pins: [{ pin_id: "pin_1", data_url: "data:image/png;base64,AA==", caption: "湖光", taken_at: "2026-12-29" }],
      place_memories: [{ memory_id: "m1", title: "初见", summary: "微风", place_id: "p1", created_at: "2026-12-29" }],
      memory_capsules: [],
      config: { commute_realism_level: 1 },
    };

    // First render writes all 4 sidebar lists once
    ui._renderSidebar(baseState);
    const destEl = nodes.get("sidebar-dest-list");
    const tlEl = nodes.get("sidebar-timeline-list");
    const photoEl = nodes.get("sidebar-photo-strip");
    const memEl = nodes.get("sidebar-memory-list");
    assert.equal(destEl.htmlWrites, 1);
    assert.equal(tlEl.htmlWrites, 1);
    assert.equal(photoEl.htmlWrites, 1);
    assert.equal(memEl.htmlWrites, 1);

    // Repeated SSE renders with identical list data perform ZERO .innerHTML rewrites!
    ui._renderSidebar({ ...baseState, scene_snapshot: { ...baseState.scene_snapshot, status_line: "喝了口茶" } });
    ui._renderSidebar({ ...baseState, scene_snapshot: { ...baseState.scene_snapshot, status_line: "看窗外" } });
    assert.equal(destEl.htmlWrites, 1, "sidebar-dest-list must not redraw when unchanged");
    assert.equal(tlEl.htmlWrites, 1, "sidebar-timeline-list must not redraw when unchanged");
    assert.equal(photoEl.htmlWrites, 1, "sidebar-photo-strip must not redraw when unchanged");
    assert.equal(memEl.htmlWrites, 1, "sidebar-memory-list must not redraw when unchanged");

    // Delegated clicks & hover fire callbacks cleanly without per-item listeners
    const fakeTravelBtn = {
      _parent: destEl,
      closest: (sel) => (sel === "[data-travel-to]" ? fakeTravelBtn : null),
      getAttribute: (k) => (k === "data-travel-to" ? "p2" : k === "data-travel-mode" ? "walk" : null),
    };
    destEl.dispatch("click", { target: fakeTravelBtn });
    assert.deepEqual(calls.travel, [["p2", "walk"]]);

    const fakeHoverRow = {
      _parent: destEl,
      closest: (sel) => (sel === "[data-hover-route]" ? fakeHoverRow : null),
      getAttribute: () => "p2",
    };
    destEl.dispatch("mouseover", { target: fakeHoverRow });
    destEl.dispatch("mouseover", { target: fakeHoverRow }); // deduped!
    assert.deepEqual(calls.hover, ["p2"]);
    destEl.dispatch("mouseleave", {});
    assert.deepEqual(calls.hover, ["p2", null]);

    const fakeFocusBtn = {
      _parent: tlEl,
      closest: (sel) => (sel === "[data-focus-place]" ? fakeFocusBtn : null),
      getAttribute: () => "p2",
    };
    tlEl.dispatch("click", { target: fakeFocusBtn });
    assert.deepEqual(calls.focus, ["p2"]);

    const fakeMemBtn = {
      _parent: memEl,
      closest: (sel) => (sel === "[data-mem-idx]" ? fakeMemBtn : null),
      getAttribute: () => "0",
    };
    memEl.dispatch("click", { target: fakeMemBtn });
    assert.equal(calls.memory.length, 1);
    assert.equal(calls.memory[0].memory_id, "m1");

    // Changing timeline data bumps htmlWrites to 2
    ui._renderSidebar({
      ...baseState,
      timeline: [...baseState.timeline, { day_offset: 0, place_id: "p1", time_label: "14:00", summary: "看书" }],
    });
    assert.equal(tlEl.htmlWrites, 2);
    assert.equal(destEl.htmlWrites, 1);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test("linkage-diagnostics enforces revision>0 room_sync and renders Weather Sync quick button", async () => {
  const { resolveLinkageDiagnostics, openLinkageDiagnosticPopover } = await import(
    toUrl(path.join(JS_DIR, "linkage-diagnostics.js"))
  );

  const noReceipt = resolveLinkageDiagnostics({
    companion_connected: true,
    companion_permissions: { bound: true, granted: ["role_context.read", "room_state.sync"] },
    linkage_diagnostics: { room_sync: { granted: true, confirmed: false, confirmed_revision: 0 } },
    weather_diagnostics: {
      match_status: "city_mismatch",
      active_source_code: "live",
      status_badge: "异地独立实况",
    },
  });
  assert.equal(noReceipt.items.find((i) => i.id === "room_sync")?.ok, false);
  assert.equal(noReceipt.items.find((i) => i.id === "weather")?.detail, "异地独立实况");

  const withReceipt = resolveLinkageDiagnostics({
    companion_connected: true,
    companion_permissions: { bound: true, granted: ["role_context.read", "room_state.sync"] },
    linkage_diagnostics: { room_sync: { granted: true, confirmed: true, confirmed_revision: 3 } },
    weather_diagnostics: {
      match_status: "synced_from_companion",
      active_source_code: "host",
      status_badge: "已同步陪伴小屋天气",
    },
  });
  const roomItem = withReceipt.items.find((i) => i.id === "room_sync");
  assert.equal(roomItem?.ok, true);
  assert.match(roomItem?.detail || "", /rev 3/);
  assert.equal(withReceipt.items.find((i) => i.id === "weather")?.ok, true);

  // Popover contains quick jump button to Weather Sync settings
  const prevDoc = globalThis.document;
  const created = [];
  globalThis.document = {
    body: { appendChild(el) { created.push(el); } },
    getElementById: () => null,
    createElement: (tag) => ({
      tagName: tag.toUpperCase(),
      id: "",
      className: "",
      innerHTML: "",
      style: {},
      setAttribute() {},
      querySelector: () => null,
      focus() {},
      remove() {},
    }),
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    const pop = openLinkageDiagnosticPopover(null, { companion_connected: true });
    assert.ok(pop.innerHTML.includes("btn-linkage-weather-settings"));
    assert.ok(pop.innerHTML.includes("天气同步设置"));
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test("Weather Sync settings card, Ctrl+K search, CSS token hygiene & >=44px mobile touch targets", async () => {
  const settingsHtml = readSettingsModalMarkupSync(PAGE_DIR);
  for (const id of [
    "settings-weather-sync-section",
    "settings-weather-sync-badge",
    "settings-weather-sync-summary",
    "settings-weather-sync-diagnosis",
    "settings-weather-sync-mode",
    "btn-sync-weather-now",
    "btn-weather-follow-companion",
    "btn-weather-open-cottage",
    "settings-weather-sync-guide",
  ]) {
    assert.ok(settingsHtml.includes(`id="${id}"`), `Missing weather sync control #${id} in settings modal`);
  }

  // Test renderWeatherSyncCard DOM updates
  const nodes = new Map([
    ["settings-weather-sync-section", makeFakeEl("settings-weather-sync-section")],
    ["settings-weather-sync-badge", makeFakeEl("settings-weather-sync-badge")],
    ["settings-weather-sync-summary", makeFakeEl("settings-weather-sync-summary")],
    ["settings-weather-sync-diagnosis", makeFakeEl("settings-weather-sync-diagnosis")],
    ["settings-weather-sync-mode", makeFakeEl("settings-weather-sync-mode", "SELECT")],
    ["btn-weather-follow-companion", makeFakeEl("btn-weather-follow-companion", "BUTTON")],
    ["btn-weather-open-cottage", makeFakeEl("btn-weather-open-cottage", "BUTTON")],
  ]);
  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => nodes.get(id) || null,
    activeElement: null,
  };
  try {
    const { renderWeatherSyncCard } = await import(toUrl(path.join(JS_DIR, "settings-form-renderer.js")));
    renderWeatherSyncCard({
      scope: "private",
      config: { weather_sync_mode: "auto_match" },
      weather_diagnostics: {
        mode: "auto_match",
        match_status: "city_mismatch",
        active_source_code: "live",
        status_badge: "异地独立实况",
        map_city: "东京",
        active_weather: { condition: "晴", temperature_c: 13 },
        companion_weather: { city: "杭州", condition: "小雨", temperature_c: 9 },
        reason_zh: "地图位于「东京」，陪伴小屋位于「杭州」，可一键跟随陪伴天气。",
        can_switch_follow_companion: true,
      },
    });
    assert.equal(nodes.get("settings-weather-sync-mode").value, "auto_match");
    assert.equal(nodes.get("settings-weather-sync-badge").textContent, "异地独立实况");
    assert.match(nodes.get("settings-weather-sync-summary").textContent, /东京.*杭州/);
    assert.equal(nodes.get("btn-weather-follow-companion").hidden, false);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }

  // Ctrl+K search finds weather sync via intuitive Chinese queries
  const { buildAllSixLayerItems, searchSixLayerItems } = await import(
    toUrl(path.join(JS_DIR, "global-search-index.js"))
  );
  const items = buildAllSixLayerItems({});
  for (const q of ["天气同步", "陪伴天气", "天气不更新", "调天气", "open_meteo"]) {
    const res = searchSixLayerItems(items, q, { layer: "settings", limit: 10 });
    assert.ok(
      res.results.some((r) => r.id === "setting:weather_sync_mode"),
      `Ctrl+K search "${q}" must surface setting:weather_sync_mode`
    );
  }

  // CSS hygiene: new weather card rules have zero hardcoded #hex and zero raw px border-radius, and mobile >=44px rule exists
  const layoutCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "layout.css"), "utf8");
  const wxBlockStart = layoutCss.indexOf(".mc-weather-sync-summary");
  const wxBlock = layoutCss.slice(wxBlockStart, wxBlockStart + 1400);
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(wxBlock), false, "Weather sync CSS must use tokens, zero hardcoded #hex");
  assert.equal(/border-radius\s*:\s*\d+px/.test(wxBlock), false, "Weather sync CSS must use radius tokens, zero raw px");
  const mobileCss = fs.readFileSync(path.join(PAGE_DIR, "css", "mobile-responsive.css"), "utf8");
  assert.ok(mobileCss.includes("#settings-weather-sync-section .mc-btn"), "Mobile CSS must enforce >=44px touch targets on weather sync buttons");
});

test("honest room_sync revocation, compact photoSig, group cottage_room_sync strip, fresh popover & cllimit=max", async () => {
  // Explicit linkage_diagnostics.room_sync.confirmed === false MUST NOT be overridden by stale revision > 0
  const { resolveLinkageDiagnostics } = await import(toUrl(path.join(JS_DIR, "linkage-diagnostics.js")));
  const revoked = resolveLinkageDiagnostics({
    companion_connected: true,
    companion_permissions: { bound: true, granted: ["role_context.read"] },
    cottage_room_sync: { confirmed: true, revision: 5 },
    linkage_diagnostics: {
      room_sync: { confirmed: false, capability_granted: false, revision: 5, confirmed_revision: 5 },
    },
  });
  const roomItem = revoked.items.find((i) => i.id === "room_sync");
  assert.equal(roomItem?.ok, false, "Explicit room_sync.confirmed=false MUST stay non-green despite stale revision");

  // sidebar-photo-strip dataset.sig MUST NOT embed megabyte base64 data URLs
  const { UiPanels } = await import(toUrl(path.join(JS_DIR, "ui-panels.js")));
  const photoEl = makeFakeEl("sidebar-photo-strip");
  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => (id === "sidebar-photo-strip" ? photoEl : null),
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    const ui = new UiPanels();
    const bigDataUrl = "data:image/png;base64," + "A".repeat(120000);
    ui._renderSidebar({
      scope: "private",
      world: { realism_level: 1 },
      scene_snapshot: { place_id: "p1", status: "staying" },
      places: [],
      timeline: [],
      photo_pins: [{ pin_id: "pin_big", data_url: bigDataUrl, taken_at: "2026-12-29", caption: "大图" }],
      memory_capsules: [],
    });
    assert.ok(photoEl.dataset.sig && photoEl.dataset.sig.length < 256, `photoSig bloated to ${photoEl.dataset.sig?.length} chars`);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }

  // state-store.js strips cottage_room_sync in group scope across both applyBootstrap & applyLivePatch
  const { store } = await import(toUrl(path.join(JS_DIR, "state-store.js")));
  const s = new store.constructor();
  s.setScope("group");
  const bootOk = s.applyBootstrap({
    scope: "group",
    role_id: "companion",
    world: { world_id: "w1", role_id: "companion", name: "测试" },
    presence: { role_id: "companion", world_id: "w1", place_id: "p1" },
    scene_snapshot: { role_id: "companion", world_id: "w1", place_id: "p1", cottage_room_sync: { confirmed: true, revision: 9 } },
    cottage_room_sync: { confirmed: true, revision: 9 },
  });
  assert.equal(bootOk, true);
  assert.equal(s.state.cottage_room_sync, null, "applyBootstrap must strip cottage_room_sync in group scope");
  const patchOk = s.applyLivePatch({
    role_id: "companion",
    world_id: "w1",
    cottage_room_sync: { confirmed: true, revision: 10 },
  });
  assert.equal(patchOk, true);
  assert.equal(s.state.cottage_room_sync, null, "applyLivePatch must strip cottage_room_sync in group scope");

  // ui-place-popover.js resolves fresh place by place_id & drops stale reqTarget
  const { renderPlacePopoverDom } = await import(toUrl(path.join(JS_DIR, "ui-place-popover.js")));
  const popEl = makeFakeEl("map-place-popover");
  const nameEl = makeFakeEl("pop-place-name");
  const subEl = makeFakeEl("pop-place-sub");
  const descEl = makeFakeEl("pop-place-desc");
  const actionsEl = makeFakeEl("pop-place-actions");
  const prevDoc2 = globalThis.document;
  globalThis.document = {
    getElementById: (id) => ({
      "map-place-popover": popEl,
      "pop-place-name": nameEl,
      "pop-place-sub": subEl,
      "pop-place-desc": descEl,
      "pop-place-actions": actionsEl,
    })[id] || null,
  };
  try {
    const fakeUi = { _popQcPlaceId: null, callbacks: {}, toast() {} };
    const latestState = {
      activeView: "map",
      selectedPlaceId: "p1",
      scope: "private",
      world: { mode: "real" },
      places: [{ place_id: "p1", name: "最新咖啡馆", city: "杭州", visit_count: 3, summary: "刚更新" }],
      scene_snapshot: { place_id: "p1" },
    };
    // Stale reqTarget is dropped before touching DOM
    renderPlacePopoverDom(fakeUi, latestState, "p1", { stale: true });
    assert.equal(nameEl.textContent, "", "Stale reqTarget must skip DOM mutation");
    // Matching store.target resolves latest place object by place_id
    renderPlacePopoverDom(fakeUi, latestState, "p1", store.target);
    assert.equal(nameEl.textContent, "最新咖啡馆");
  } finally {
    if (prevDoc2 === undefined) delete globalThis.document;
    else globalThis.document = prevDoc2;
  }

  // map-streetview-modal.js uses cllimit: "max"
  const svSrc = fs.readFileSync(path.join(JS_DIR, "map-streetview-modal.js"), "utf8");
  assert.ok(svSrc.includes('cllimit: "max"'), "map-streetview-modal.js must request cllimit: 'max'");
});

test("TopbarController disables clickable weather hint & button role on #topbar-live-pill in group scope", async () => {
  const { TopbarController } = await import(toUrl(path.join(JS_DIR, "topbar-controller.js")));
  const livePill = makeFakeEl("topbar-live-pill");
  const liveText = makeFakeEl("topbar-live-text");
  const attrs = new Map();
  livePill.setAttribute = (k, v) => attrs.set(k, String(v));
  livePill.getAttribute = (k) => attrs.get(k) ?? null;
  livePill.removeAttribute = (k) => attrs.delete(k);

  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => ({ "topbar-live-pill": livePill, "topbar-live-text": liveText })[id] || null,
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    const ctrl = new TopbarController({});
    const base = {
      world: { name: "测试世界", mode: "real" },
      scene_snapshot: {
        city: "上海",
        place_name: "咖啡馆",
        local_time_label: "15:00 CST",
        weather: { condition: "晴", temperature_c: 20, source: "open-meteo" },
      },
      places: [],
    };
    ctrl.render({ ...base, scope: "private" });
    assert.equal(livePill.classList.contains("is-clickable"), true);
    assert.equal(livePill.getAttribute("role"), "button");
    assert.equal(livePill.getAttribute("tabindex"), "0");
    assert.match(livePill.title, /点击查看或调整天气同步/);

    ctrl.render({ ...base, scope: "group" });
    assert.equal(livePill.classList.contains("is-clickable"), false);
    assert.equal(livePill.getAttribute("role"), null);
    assert.equal(livePill.getAttribute("tabindex"), null);
    assert.doesNotMatch(livePill.title, /点击查看或调整天气同步/);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test("lazy-controllers blocks group #topbar-live-pill without app.store, clearSession clears weather_diagnostics & station_mismatch renders warn badge", async () => {
  // StateStore.clearSession() clears weather_diagnostics on private -> group scope switch
  const { store } = await import(toUrl(path.join(JS_DIR, "state-store.js")));
  const s = new store.constructor();
  assert.equal(s.state.weather_diagnostics, null);
  s.setScope("private");
  s.set({ weather_diagnostics: { host_location: "私聊秘密城市", companion_connected: true } }, "live");
  assert.equal(s.state.weather_diagnostics.host_location, "私聊秘密城市");
  s.setScope("group");
  assert.equal(s.state.weather_diagnostics, null, "setScope('group') MUST clear weather_diagnostics");

  // attachLazyControllers with real MapCompanionApp (NO .store property!) blocks click & Enter in group scope
  const { attachLazyControllers } = await import(toUrl(path.join(JS_DIR, "lazy-controllers.js")));
  const pill = makeFakeEl("topbar-live-pill");
  const prevDoc = globalThis.document;
  globalThis.document = {
    documentElement: { dataset: {} },
    getElementById: (id) => (id === "topbar-live-pill" ? pill : null),
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
  };
  let openedSettings = 0;
  try {
    store.setScope("group");
    const fakeApp = {
      ui: { openAddPhotoModal() {}, openAddMemoryModal() {} },
      ensureSettingsMedia: async () => ({ openSettingsModal: () => { openedSettings += 1; } }),
    };
    attachLazyControllers(fakeApp);
    // Simulate click & Enter keydown on #topbar-live-pill while in group scope
    pill.dispatch("click", {});
    let prevented = false;
    pill.dispatch("keydown", { key: "Enter", preventDefault: () => { prevented = true; } });
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(openedSettings, 0, "Group click/Enter on #topbar-live-pill must NOT open settings");
    assert.equal(prevented, false, "Group keydown on #topbar-live-pill must NOT preventDefault");
  } finally {
    store.setScope("private");
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }

  // renderWeatherSyncCard renders warn badge (NOT ok green) for station_mismatch
  const sectionEl = makeFakeEl("settings-weather-sync-section");
  const badge = makeFakeEl("settings-weather-sync-badge");
  const diagEl = makeFakeEl("settings-weather-sync-diagnosis");
  const prevDoc2 = globalThis.document;
  globalThis.document = {
    getElementById: (id) => ({
      "settings-weather-sync-section": sectionEl,
      "settings-weather-sync-badge": badge,
      "settings-weather-sync-diagnosis": diagEl,
    })[id] || null,
    activeElement: null,
  };
  try {
    const { renderWeatherSyncCard } = await import(toUrl(path.join(JS_DIR, "settings-form-renderer.js")));
    renderWeatherSyncCard({
      scope: "private",
      config: { weather_sync_mode: "auto_match" },
      weather_diagnostics: {
        mode: "auto_match",
        match_status: "station_mismatch",
        active_source_code: "live",
        status_badge: "绑定站点不同（可一键跟随）",
        can_switch_follow_companion: true,
        diagnosis_zh: "站点不同，可一键跟随。",
      },
    });
    assert.ok(badge.className.includes("mc-badge-warn"), `Expected mc-badge-warn for station_mismatch, got: ${badge.className}`);
    assert.equal(badge.className.includes("mc-badge-ok"), false);
  } finally {
    if (prevDoc2 === undefined) delete globalThis.document;
    else globalThis.document = prevDoc2;
  }
});

test("memSig refreshes when places hydrate place_name & settings-media-controller keydown skips preventDefault in group scope", async () => {
  const { UiPanels } = await import(toUrl(path.join(JS_DIR, "ui-panels.js")));
  const memEl = makeFakeEl("sidebar-memory-list");
  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => (id === "sidebar-memory-list" ? memEl : null),
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    const ui = new UiPanels();
    const mem = { memory_id: "m_hydrated", place_id: "p_hydrated", title: "雨夜听歌", summary: "很安静", created_at: "2026-12-29" };
    // Render 1: places not yet loaded -> fallback "共同记忆"
    ui._renderSidebar({
      scope: "private",
      world: { realism_level: 1 },
      scene_snapshot: { place_id: "p_hydrated", status: "staying" },
      places: [],
      timeline: [],
      photo_pins: [],
      memory_capsules: [mem],
    });
    assert.equal(memEl.htmlWrites, 1);
    assert.ok(memEl.innerHTML.includes("共同记忆"));

    // Render 2: places loaded with real name -> memSig changes and DOM updates!
    ui._renderSidebar({
      scope: "private",
      world: { realism_level: 1 },
      scene_snapshot: { place_id: "p_hydrated", status: "staying" },
      places: [{ place_id: "p_hydrated", name: "河畔唱片店" }],
      timeline: [],
      photo_pins: [],
      memory_capsules: [mem],
    });
    assert.equal(memEl.htmlWrites, 2, "memSig must refresh once places hydrate resolved place name");
    assert.ok(memEl.innerHTML.includes("河畔唱片店"));
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }

  // settings-media-controller.js checks group scope before preventDefault on #topbar-live-pill keydown
  const smSrc = fs.readFileSync(path.join(JS_DIR, "settings-media-controller.js"), "utf8");
  const kdIdx = smSrc.indexOf('topLivePill?.addEventListener("keydown"');
  assert.ok(kdIdx >= 0);
  const kdBlock = smSrc.slice(kdIdx, kdIdx + 220);
  const grpIdx = kdBlock.indexOf('store.state.scope === "group"');
  const prevIdx = kdBlock.indexOf("ev.preventDefault()");
  assert.ok(grpIdx >= 0 && prevIdx > grpIdx, "Group scope guard must precede ev.preventDefault() in keydown handler");
});

test("renderWeatherSyncCard hides #btn-weather-open-cottage in group scope and shows it in private scope", async () => {
  const { renderWeatherSyncCard } = await import(pathToFileURL(path.join(JS_DIR, "settings-form-renderer.js")).href);
  const makeNode = () => ({ textContent: "", hidden: false, dataset: {}, value: "", classList: { toggle() {} } });
  const cottageBtn = makeNode();
  const followBtn = makeNode();
  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => {
      if (id === "settings-weather-sync-section") return makeNode();
      if (id === "btn-weather-open-cottage") return cottageBtn;
      if (id === "btn-weather-follow-companion") return followBtn;
      return null;
    },
  };
  try {
    renderWeatherSyncCard({ scope: "group", config: { weather_sync_mode: "auto_match" }, weather_diagnostics: {} });
    assert.equal(cottageBtn.hidden, true, "#btn-weather-open-cottage must be hidden in group scope");
    assert.equal(followBtn.hidden, true, "#btn-weather-follow-companion must be hidden in group scope");

    renderWeatherSyncCard({
      scope: "private",
      config: { weather_sync_mode: "auto_match" },
      weather_diagnostics: { can_switch_follow_companion: true },
    });
    assert.equal(cottageBtn.hidden, false, "#btn-weather-open-cottage must be visible in private scope");
    assert.equal(followBtn.hidden, false);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

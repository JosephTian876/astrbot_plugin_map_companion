/**
 * Frontend unit tests for Full-Map Quick Chat (3 surfaces, Mode A default sync_to_qq=false),
 * Android WebView Bridge hooks, Shared Wishlist Pin UI, Travel ETA HUD + Accompany Departure,
 * Dual-City Routine/Weather Resonance, and strict CSS/boot-budget invariants.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import {
  QUICK_CHAT_SYNC_QQ_STORAGE_KEY,
  buildQuickChatPayload,
  mountInlineQuickChat,
  normalizeQuickChatResponse,
  readQuickChatSyncToQqPref,
  writeQuickChatSyncToQqPref,
} from "../pages/陪伴地图/js/quick-chat-composer.js";
import {
  buildDualCityResonanceModel,
  formatWishlistActionMeta,
  renderDualCityResonance,
  renderTravelEtaHud,
  resolveActiveTravelEtaState,
  resolvePlaceWishlistStatus,
} from "../pages/陪伴地图/js/map-synergy-hud.js";
import { createAndroidBridge } from "../pages/陪伴地图/js/mobile-ux-controller.js";
import { safeStorageRemove } from "../pages/陪伴地图/js/state-store.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

function makeFakeEl(tag = "div") {
  const attrs = new Map();
  const listeners = new Map();
  const classes = new Set();
  const children = [];
  const el = {
    tagName: tag.toUpperCase(),
    id: "",
    className: "",
    type: "",
    value: "",
    hidden: false,
    disabled: false,
    textContent: "",
    _innerHTML: "",
    dataset: {},
    style: {},
    children,
    scrollTop: 0,
    scrollHeight: 100,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : f ? classes.add(c) : classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => (attrs.has(k) ? attrs.get(k) : null),
    appendChild(child) {
      children.push(child);
      return child;
    },
    append(...nodes) {
      for (const n of nodes) children.push(n);
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async dispatchEvent(ev) {
      for (const fn of listeners.get(ev.type) || []) await fn(ev);
    },
    focus() {},
    get innerHTML() { return this._innerHTML; },
    set innerHTML(v) {
      this._innerHTML = String(v ?? "");
      if (v === "") children.length = 0;
    },
    querySelector(sel) {
      if (sel.startsWith("#")) {
        const target = sel.slice(1);
        for (const c of children) {
          if (c.id === target) return c;
          const nested = c.querySelector?.(sel);
          if (nested) return nested;
        }
      }
      if (sel.startsWith(".")) {
        const cls = sel.slice(1);
        for (const c of children) {
          if (String(c.className || "").split(/\s+/).includes(cls)) return c;
          const nested = c.querySelector?.(sel);
          if (nested) return nested;
        }
      }
      return null;
    },
  };
  return el;
}

test("Quick Chat Composer: Mode A default sync_to_qq=false, safeStorage persistence, honest unavailable UI", async () => {
  safeStorageRemove(QUICK_CHAT_SYNC_QQ_STORAGE_KEY);
  assert.equal(readQuickChatSyncToQqPref(), false, "Default sync_to_qq MUST be false (Mode A)");
  assert.equal(writeQuickChatSyncToQqPref(true), true);
  assert.equal(readQuickChatSyncToQqPref(), true);
  assert.equal(writeQuickChatSyncToQqPref(false), false);

  // Structured payload preserves context across all 3 surfaces & enforces group sync_to_qq=false
  const svPayload = buildQuickChatPayload({
    text: "这里视野真开阔",
    context: { surface: "streetview", heading: 210, pitch: -4, lat: 35.68, lng: 139.76 },
    syncToQq: false,
    state: { scope: "private", world: { role_id: "r1" }, scene_snapshot: { place_id: "p1" } },
  });
  assert.equal(svPayload.sync_to_qq, false);
  assert.equal(svPayload.mode, "quick_chat");
  assert.equal(svPayload.context.surface, "streetview");
  assert.equal(svPayload.context.heading, 210);

  const grpPayload = buildQuickChatPayload({
    text: "群聊测试",
    context: { surface: "landmark", landmark_id: "p2" },
    syncToQq: true,
    state: { scope: "group", world: { role_id: "r1" } },
  });
  assert.equal(grpPayload.sync_to_qq, false, "Group scope MUST force sync_to_qq=false");

  // Response normalizer distinguishes honest unavailable vs real reply
  const unavail = normalizeQuickChatResponse({ ok: false, status: "unavailable", message: "当前未连接角色对话通道" });
  assert.equal(unavail.unavailable, true);
  assert.match(unavail.message, /未连接角色对话通道/);

  const good = normalizeQuickChatResponse({
    ok: true,
    sync_to_qq: false,
    synced_to_qq: false,
    memory_synced: true,
    reply_message: { name: "小星", text: "风吹过来很舒服呢" },
  });
  assert.equal(good.ok, true);
  assert.equal(good.memorySynced, true);
  assert.equal(good.syncedToQq, false);

  // Mount composer in fake DOM: verify toggle defaults OFF, submits with sync_to_qq=false, handles unavailable
  const prevDoc = globalThis.document;
  globalThis.document = { createElement: (tag) => makeFakeEl(tag) };
  try {
    const sent = [];
    const host = makeFakeEl("div");
    const ctrl = mountInlineQuickChat(host, {
      context: { surface: "memory_capsule", capsule_id: "m1", title: "海边黄昏" },
      apiClient: {
        sendSceneChat: async (p) => {
          sent.push(p);
          return sent.length === 1
            ? { ok: false, request_id: p.request_id, status: "unavailable", message: "当前未连接角色对话通道" }
            : { ok: true, request_id: p.request_id, sync_to_qq: p.sync_to_qq, synced_to_qq: p.sync_to_qq, delivered: true, delivery_status: "delivered", reply_message: { name: "小星", text: "我也记得那天的海风" } };
        },
      },
      store: { state: { scope: "private", world: { role_id: "r1", world_id: "w1" }, scene_snapshot: { place_id: "p1" },
        client_scope: "one", private_chat_binding: { bound: true } } },
    });
    assert.equal(ctrl.getSyncToQq(), false);
    const input = host.querySelector(".mc-qc-input");
    const form = host.querySelector(".mc-qc-form");
    const syncBtn = host.querySelector(".mc-qc-sync-toggle");
    assert.equal(syncBtn.getAttribute("aria-pressed"), "false");

    input.value = "你还记得吗";
    await form.dispatchEvent({ type: "submit", preventDefault() {} });
    assert.equal(sent[0].sync_to_qq, false);
    assert.ok(sent[0].request_id);
    assert.equal(sent[0].world_id, "w1");
    assert.equal(input.value, "你还记得吗");
    const feed = host.querySelector(".mc-qc-feed");
    assert.ok(feed.children.some((c) => c.className.includes("is-unavailable")));

    // Toggle ON -> sends sync_to_qq: true
    await syncBtn.dispatchEvent({ type: "click" });
    assert.equal(ctrl.getSyncToQq(), true);
    assert.equal(syncBtn.getAttribute("aria-pressed"), "true");
    input.value = "同步到聊天吧";
    await form.dispatchEvent({ type: "submit", preventDefault() {} });
    assert.equal(sent[1].sync_to_qq, true);
    assert.ok(feed.children.some((c) => c.className.includes("is-role")));
    assert.equal(input.value, "");
    assert.notEqual(sent[1].request_id, sent[0].request_id);
    ctrl.destroy();
  } finally {
    globalThis.document = prevDoc;
    safeStorageRemove(QUICK_CHAT_SYNC_QQ_STORAGE_KEY);
  }
});

test("Quick chat retires stale handlers, scopes drafts and retries only the original operation", async () => {
  const previousDocument = globalThis.document;
  globalThis.document = { createElement: makeFakeEl };
  const host = makeFakeEl();
  const target = { scope: "private", world_id: "w", role_id: "r" };
  const store = { state: { scope: "private", world: target, scene_snapshot: { place_id: "a" } }, target };
  const requests = [];
  let replies = 0, applied = 0;
  store.applyLivePatch = () => applied++;
  const mount = id => mountInlineQuickChat(host, {
    store, context: { landmark_id: id }, onReply: () => replies++,
    apiClient: { sendSceneChat: payload => new Promise(resolve => requests.push({ payload, resolve })) },
  });
  const submit = () => host.querySelector(".mc-qc-form").dispatchEvent({ type: "submit", preventDefault() {} });
  const text = () => host.querySelector(".mc-qc-input");
  let controller;
  try {
    controller = mount("a");
    text().value = "甲地草稿";
    const old = submit();
    await submit();
    assert.equal(requests.length, 1);
    controller = mount("b");
    assert.equal(text().value, "");
    text().value = "乙地草稿";
    await text().dispatchEvent({ type: "input" });
    const receipt = { ok: true, request_id: requests[0].payload.request_id, active_scene: true,
      reply_message: { text: "旧消息", place_id: "a" }, scene_snapshot: { place_id: "a" } };
    requests[0].resolve(receipt);
    await old;
    assert.equal(text().value, "乙地草稿");
    assert.equal(applied + replies, 0);
    controller.setContext({ landmark_id: "a" });
    assert.equal(text().value, "甲地草稿");
    assert.equal(requests.length, 1);
    const retry = submit();
    assert.deepEqual(requests[1].payload, requests[0].payload);
    requests[1].resolve({ ...receipt, deduplicated: true });
    await retry;
    assert.equal(applied, 0);
    assert.equal(replies, 1);
    assert.equal(text().value, "");
    controller.setContext({ landmark_id: "b" });
    assert.equal(text().value, "乙地草稿");
    store.state = { ...store.state, scope: "group" };
    await submit();
    assert.equal(requests.length, 2);
  } finally {
    controller?.destroy();
    globalThis.document = previousDocument;
  }
});

test("Android WebView Bridge hooks: openQuickChat & openExternalNavigation with graceful desktop fallback", () => {
  const nativeCalls = [];
  const fakeWinNative = {
    CompanionAndroidBridge: {
      openQuickChat: (jsonStr) => nativeCalls.push(["openQuickChat", JSON.parse(jsonStr)]),
      openExternalNavigation: (lat, lng, label) => nativeCalls.push(["openExternalNavigation", lat, lng, label]),
    },
  };
  const nativeBridge = createAndroidBridge({}, fakeWinNative);
  assert.equal(nativeBridge.openQuickChat({ surface: "streetview", heading: 92 }), true);
  assert.equal(nativeBridge.openQuickChat({}), true);
  assert.equal(nativeBridge.openExternalNavigation({ lat: 31.2304, lng: 121.4737, name: "外滩" }), true);
  assert.equal(nativeCalls.length, 3);
  assert.equal(nativeCalls[0][1].surface, "streetview");
  assert.equal(nativeCalls[0][1].kind, "streetview");
  assert.equal(nativeCalls[1][1].kind, "landmark");
  assert.equal(nativeCalls[2][3], "外滩");

  // Desktop fallback when bridge is absent
  const openedUrls = [];
  const desktopBridge = createAndroidBridge(
    { ui: { toast() {} } },
    { open: (u) => { openedUrls.push(u); return {}; } }
  );
  assert.equal(desktopBridge.openQuickChat({ surface: "streetview" }), false);
  assert.equal(desktopBridge.openExternalNavigation({ lat: 35.6762, lng: 139.6503, name: "东京" }), false);
  assert.equal(openedUrls.length, 1);
  assert.match(openedUrls[0], /openstreetmap\.org/);
});

test("Wishlist Pin state cycle, Travel ETA HUD + Accompany CTA, and Dual-City Resonance strip", () => {
  assert.equal(resolvePlaceWishlistStatus({ place_id: "p1" }, [{ place_id: "p1", status: "want" }]), "want");
  assert.equal(resolvePlaceWishlistStatus({ place_id: "p2", tags: ["wishlist:visited"] }, []), "visited");
  assert.equal(resolvePlaceWishlistStatus({ place_id: "p3", kind: "wishlist" }, []), "want");
  assert.equal(formatWishlistActionMeta("").nextAction, "add");
  assert.equal(formatWishlistActionMeta("want").nextAction, "checkin");
  assert.equal(formatWishlistActionMeta("visited").nextAction, "remove");

  // Companion commuting ETA HUD
  const etaComp = resolveActiveTravelEtaState({
    scope: "private",
    scene_snapshot: {
      role_name: "小星",
      status: "commuting",
      co_present: false,
      transit: { mode: "tram", to_place_name: "海边书店", progress: 0.42, eta_minutes: 8 },
    },
  });
  assert.equal(etaComp.active, true);
  assert.equal(etaComp.pct, 42);
  assert.equal(etaComp.showAccompanyCta, true);

  // Owner phone active travel signal triggers ETA HUD too
  const etaOwner = resolveActiveTravelEtaState({
    scope: "private",
    scene_snapshot: { role_name: "小星", status: "staying", co_present: false },
    user_live_context: {
      available: true,
      travel: { active: true, destination: "虹桥站", mode: "driving", eta_minutes: 18, progress: 0.35 },
    },
  });
  assert.equal(etaOwner.active, true);
  assert.equal(etaOwner.actor, "owner");
  assert.equal(etaOwner.showAccompanyCta, true);

  // Dual-City Resonance: private renders owner vs companion, group returns null
  const dcPriv = buildDualCityResonanceModel({
    scope: "private",
    user_home: { city: "上海", timezone: "Asia/Shanghai" },
    user_live_context: { weather: { condition: "多云", temperature_c: 20 } },
    scene_snapshot: {
      role_name: "小星",
      city: "东京",
      timezone: "Asia/Tokyo",
      local_time_label: "16:30",
      weather: { condition: "晴朗", temperature_c: 17 },
      activity: "街角看书",
      distance_arc: { user_city: "上海", user_timezone: "Asia/Shanghai", distance_km: 1765, timezone_diff_hours: 1 },
    },
  });
  assert.ok(dcPriv);
  assert.equal(dcPriv.ownerCity, "上海");
  assert.equal(dcPriv.roleCity, "东京");
  assert.match(dcPriv.connector, /1,765 km/);

  assert.equal(buildDualCityResonanceModel({ scope: "group", scene_snapshot: { city: "东京" } }), null);

  // DOM render sanity for ETA HUD + Dual-City strip
  const prevDoc = globalThis.document;
  globalThis.document = { createElement: (tag) => makeFakeEl(tag) };
  try {
    const hudEl = makeFakeEl("div");
    const info = renderTravelEtaHud(hudEl, {
      scope: "private",
      scene_snapshot: {
        role_name: "小星",
        status: "commuting",
        co_present: false,
        transit: { mode: "tram", to_place_name: "旧书店", progress: 0.6, eta_minutes: 5 },
      },
    });
    assert.equal(info.active, true);
    assert.equal(hudEl.hidden, false);
    assert.match(hudEl.innerHTML, /btn-hud-accompany-departure/);

    const dcEl = makeFakeEl("section");
    renderDualCityResonance(dcEl, {
      scope: "private",
      user_home: { city: "上海", timezone: "Asia/Shanghai" },
      scene_snapshot: { role_name: "小星", city: "京都", timezone: "Asia/Tokyo", weather: { condition: "微雨", temperature_c: 15 } },
    });
    assert.equal(dcEl.hidden, false);
    assert.match(dcEl.innerHTML, /京都/);
  } finally {
    globalThis.document = prevDoc;
  }
});

test("All 3 interactive surfaces wire lazy quick-chat and new modules pass syntax/hygiene checks", () => {
  for (const modName of ["quick-chat-composer.js", "map-synergy-hud.js"]) {
    const p = path.join(JS_DIR, modName);
    execFileSync(process.execPath, ["--check", p], { stdio: "pipe" });
    const src = fs.readFileSync(p, "utf8");
    const noComments = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    assert.equal(/\blocalStorage\b/.test(noComments), false, `No bare localStorage in ${modName}`);
  }
  for (const surfaceFile of ["ui-place-popover.js", "map-streetview-modal.js", "memory-capsule-modal.js"]) {
    const src = fs.readFileSync(path.join(JS_DIR, surfaceFile), "utf8");
    assert.match(src, /import\("\.\/quick-chat-composer\.js(?:\?v=[^"]+)?"\)/, `${surfaceFile} must lazy-import quick-chat-composer.js`);
  }
  for (const bridgeCaller of ["app.js", "lazy-controllers.js", "memory-capsule-modal.js"]) {
    const src = fs.readFileSync(path.join(JS_DIR, bridgeCaller), "utf8");
    assert.ok(src.includes("mobileUx?.bridge?.openQuickChat"), `${bridgeCaller} must invoke mobileUx.bridge.openQuickChat`);
  }
});

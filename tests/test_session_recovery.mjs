import assert from "node:assert/strict";
import { test } from "node:test";
import { SseSyncClient, DashboardEventPoller, routeSseEventToApp } from "../pages/陪伴地图/js/sse-sync-client.js";
import { applyMemoryChange, mergeMemories } from "../pages/陪伴地图/js/memory-records.js";
import { store } from "../pages/陪伴地图/js/state-store.js";
import { MapCompanionApiClient, detectPageScope } from "../pages/陪伴地图/js/api-client.js";

test("Incomplete receipts never trigger retries and only a valid session success clears consecutive failures", async t => {
  const originalWindow = globalThis.window;
  t.after(() => {
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
  });
  const client = new MapCompanionApiClient();
  let body;
  const fetch = t.mock.method(globalThis, "fetch", async () => body());
  for (const bad of [() => new Response("<html>"), () => new Response(""),
    () => new Response("{", { headers: { "content-type": "application/json" } }),
    () => Response.json({ status: "ok", data: null }), () => Response.json({ status: "ok", data: {} }),
    () => ({ ok: true, headers: new Headers({ "Content-Type": "application/json" }), json: () => new Promise(() => {}) })]) {
    body = bad;
    const before = fetch.mock.callCount();
    await assert.rejects(client.post("settings/update", {}, { timeoutMs: 55 }), { unconfirmed: true });
    assert.equal(fetch.mock.callCount(), before + 1);
  }
  body = () => new Response("", { status: 401 });
  await assert.rejects(client.bootstrap(), { status: 401 });
  body = () => Response.json({ status: "ok", data: { worlds: [] } });
  assert.deepEqual(await client.listWorlds(), { worlds: [] });
  body = () => new Response("", { status: 401 });
  await assert.rejects(client.bootstrap());
  assert.equal(client.isAuthCircuitOpen, false);
  await assert.rejects(client.bootstrap());
  const stopped = fetch.mock.callCount();
  await assert.rejects(client.getState(), /认证/);
  assert.equal(fetch.mock.callCount(), stopped);
  body = () => new Response("<html>login</html>");
  assert.equal((await client.probeAuthPing()).ok, false);
  assert.equal(client.isAuthCircuitOpen, true);
  client.resetAuthCircuit();
  body = () => new Response("bytes", { headers: { "Content-Type": "application/zip" } });
  assert.equal(await (await client.exportWorldpack({ format: "zip" })).text(), "bytes");
  body = () => Response.json({ type: "FeatureCollection", features: [] });
  assert.equal((await client.getOfflineGeo()).type, "FeatureCollection");
  const media = { data: "bytes", etag: "v2" };
  globalThis.window = { AstrBotPluginView: { apiGet: () => media, apiPost: () => null } };
  assert.equal(await client.getAvatarData(), media);
  await assert.rejects(client.updateSettings({}), { unconfirmed: true });
});

function fakeWindow(t) {
  const originals = new Map(["window", "navigator", "WebSocket"].map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  const win = new EventTarget();
  win.location = new URL("https://test.invalid/prefix/map?embed=android");
  Object.defineProperty(globalThis, "navigator", { value: { onLine: false }, configurable: true });
  globalThis.window = win;
  t.after(() => {
    for (const [name, descriptor] of originals) {
      if (descriptor) Object.defineProperty(globalThis, name, descriptor);
      else delete globalThis[name];
    }
  });
  return online => {
    navigator.onLine = online;
    win.dispatchEvent(new Event(online ? "online" : "offline"));
  };
}

class Channel extends EventTarget {
  constructor(url) { super(); this.url = url; this.sent = []; this.readyState = 0; }
  open() { this.readyState = 1; this.dispatchEvent(new Event("open")); }
  emit(type, data, id = "") {
    this.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data), lastEventId: id }));
  }
  close() { this.readyState = 3; }
  send(msg) { this.sent.push(JSON.parse(msg)); }
}

test("A network change probes an open socket and stale close callbacks cannot reset a new heartbeat", async t => {
  const online = fakeWindow(t);
  window.WebSocket = globalThis.WebSocket = Channel;
  const client = new MapCompanionApiClient();
  t.after(() => client.disconnectWs());
  client.connectWs({ role_id: "r:1", world_id: "w" });
  assert.equal(client._ws, null);
  online(true);
  const first = client._ws;
  assert.equal(first.url, "wss://test.invalid/prefix/map/ws?scope=private&role_id=r%3A1&world_id=w");
  first.open();
  first.emit("message", { type: "connected", data: { scope: "private" } });
  for (let i = 0; i < 3; i++) {
    online(false);
    assert.equal(client.isWsConnected, false);
    assert.equal(client._wsHeartbeatTimer, null);
    online(true);
    assert.equal(first.sent.length, i + 1);
    first.emit("message", {});
    assert.equal(client.isWsConnected, false);
    first.emit("message", { type: "pong" });
    assert.ok(client._wsHeartbeatTimer);
    assert.equal(client._wsProbeTimer, null);
    assert.equal(client.isWsConnected, true);
  }
  client._wsProbeMs = 10;
  online(false);
  online(true);
  await new Promise(resolve => setTimeout(resolve, 35));
  assert.equal(first.readyState, 3);
  assert.ok(client._wsTimer);
  online(true);
  client._ws.open();
  client._ws.emit("message", { type: "pong" });
  const timer = client._wsHeartbeatTimer;
  first.dispatchEvent(new Event("close"));
  assert.ok(timer);
  assert.equal(client._wsHeartbeatTimer, timer);
  assert.equal(client.isWsConnected, true);
});

test("Offline first or error first closes one stream, resumes at the delivered replay and ignores the previous source", t => {
  const online = fakeWindow(t), states = [], seen = [];
  const sse = new SseSyncClient({
    urlProvider: () => "https://test.invalid/map/api/events/stream",
    EventSourceImpl: Channel, onEvent: event => seen.push(event.seq),
    onStatusChange: connected => states.push(connected),
  });
  t.after(() => sse.disconnect());
  assert.equal(sse.connect(), false);
  online(true);
  const first = sse._es;
  first.open();
  first.emit("connected", { latest_seq: 8, server_boot_id: "A" }, "8");
  online(false);
  first.dispatchEvent(new Event("error"));
  assert.equal(sse.connected, false);
  online(true);
  const second = sse._es;
  second.open();
  second.emit("connected", { latest_seq: 14, server_boot_id: "A", replayed: 6 });
  first.emit("presence_updated", {}, "12");
  second.emit("presence_updated", {}, "9");
  second.emit("presence_updated", {}, "9");
  second.dispatchEvent(new Event("error"));
  online(false);
  online(true);
  assert.match(sse._es.url, /last_event_id=9&server_boot_id=A/);
  assert.deepEqual(seen, [9]);
  assert.deepEqual(states, [true, false, true, false]);
});

test("Event poll uses the last delivered page, permits scoped gaps and ignores an obsolete read", async () => {
  const seen = [], calls = [];
  const poller = new DashboardEventPoller({
    pollFn: async params => {
      calls.push([params.since_seq, params.server_boot_id]);
      return params.since_seq === 4
        ? { head_seq: 12, latest_seq: 12, next_seq: 7, has_more: true, events: [{ seq: 5, type: "presence_updated" }] }
        : { next_seq: 12, has_more: false, events: [{ seq: 7, type: "memory_added" }, { seq: 12, type: "world_updated" }] };
    },
    onEvent: event => seen.push(event.seq),
    onSyncRequired: boot => seen.push(boot),
  });
  poller.resetCursorForBoot("A", 4);
  await Promise.all([poller.pollOnce({ catchUp: true }), poller.pollOnce({ catchUp: true })]);
  assert.deepEqual(calls, [[4, "A"], [7, "A"]]);
  assert.deepEqual(seen, [5, 12]);
  assert.equal(poller.lastSeq, 12);
  poller._pollFn = async () => ({ server_boot_id: "B", events: [{ seq: 13, type: "world_updated" }] });
  await poller.pollOnce({ catchUp: true });
  assert.deepEqual(seen, [5, 12, "B"]);
  const stale = poller.pollOnce({ catchUp: true });
  poller.stop();
  assert.equal((await stale).skipped, true);
  assert.deepEqual(seen, [5, 12, "B"]);
});

test("A late form receipt cannot resurrect a removed local memory or hide a library record with the same ID", () => {
  const state = new store.constructor();
  const world = { role_id: "r", world_id: "w" };
  const local = { ...world, memory_id: "7", place_id: "p", content: "one" };
  const library = { ...local, source: "memory_companion", content: "two" };
  state.applyBootstrap({ world, memory_capsules: [local, library, local, { title: "missing ID" }] });
  routeSseEventToApp(null, state, { type: "memory_added", data: { memory: local } });
  assert.equal(applyMemoryChange(state, local), true);
  assert.equal(mergeMemories(state.state.memory_capsules, state.state.place_memories).length, 2);
  routeSseEventToApp(null, state, { type: "memory_added", data: { ...local, content: "updated" } });
  assert.deepEqual(state.state.memory_capsules.map(row => row.content), ["updated", "two"]);
  routeSseEventToApp(null, state, { type: "memory_deleted", data: local });
  assert.equal(applyMemoryChange(state, local), false);
  state.applyBootstrap({ world, memory_capsules: [local, library], place_memories: [local] });
  assert.deepEqual(state.state.place_memories, []);
  assert.deepEqual(state.state.memory_capsules, [library]);
  state.applyBootstrap({ world, client_scope: "other", place_memories: [local] });
  assert.deepEqual(state.state.place_memories, [local]);
});

test("Dashboard and location can both narrow a view, including repeated query parameters", () => {
  const win = { location: { search: "?scope=private" }, AstrBotPluginView: { getContext: () => ({ query: { scope: "group" } }) } };
  assert.equal(detectPageScope(win), "group");
  assert.equal(detectPageScope(win, { scope: "private" }), "private");
  win.location.search = "?scope=private&scope=group";
  assert.equal(detectPageScope(win, {}), "group");
});

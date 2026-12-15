import test from "node:test";
import assert from "node:assert/strict";
import { ExpansionHubPage } from "../pages/陪伴地图/js/expansion-hub-page.js";
import { PerformanceTunerPage } from "../pages/陪伴地图/js/performance-tuner-page.js";

function box() {
  return { addEventListener() {}, removeEventListener() {}, innerHTML: "" };
}
const pack = state => ({ packs: [{ pack_id:"sample", job:{state} }] });

test("hub coalesces reads and discards a response from a closed panel", async () => {
  let calls = 0;
  const old = Promise.withResolvers();
  const hub = new ExpansionHubPage(null, { client: { get() {
    return ++calls === 1 ? old.promise : pack("paused");
  } } });
  hub.mount(box());
  const first = hub.refresh();
  assert.equal(first, hub.refresh());
  await Promise.resolve();
  hub.unmount();
  hub.mount(box());
  await hub.refresh();
  old.resolve(pack("downloading"));
  await first;
  assert.equal(calls, 2);
  assert.equal(hub.state.catalog.packs[0].job.state, "paused");
  assert.equal(hub._pollTimer, null);
  hub.unmount();
});

test("cancel accepted stays pending through verification, idle once complete", async () => {
  const states = ["downloading", "cancelling", "verifying", "installed"];
  const hub = new ExpansionHubPage(null, { client: {
    get: () => pack(states.shift()),
    post: () => ({ pending: true }),
  } });
  hub.mount(box());
  await hub.refresh();
  await hub.cancelDownload("sample");
  assert.match(hub.root.innerHTML, /正在取消/);
  assert.doesNotMatch(hub.root.innerHTML, /下载已取消/);
  assert.ok(hub._pollTimer);
  await hub.refresh();
  assert.match(hub.root.innerHTML, /校验中/);
  assert.ok(hub._pollTimer);
  await hub.refresh();
  assert.equal(hub._pollTimer, null);
  hub.unmount();
});

const plan = (profile = "balanced") => ({
  profile, render_tier:"auto", values:{max_dpr:1.5}, profiles:[{ id:"balanced", label:"均衡" }, {id:"fast", label:"流畅"}],
  fields:[], show_fps_overlay:false,
});

test("tuning ignores late reads after save or close and separates unsaved presets", async () => {
  const applied = [];
  const old = Promise.withResolvers();
  const late = Promise.withResolvers();
  const reads = [plan(), plan(), old.promise, late.promise];
  const tuner = new PerformanceTunerPage({ fpsHud: { setVisible(value) { applied.push(value); } } }, {
    client:{ get:() => reads.shift(), post:() => plan("fast") },
  });
  tuner._clientHw = {};
  tuner.mount(box());
  const first = tuner.load();
  assert.equal(first,tuner.load());
  await first;
  tuner.state.draftProfile = "fast";
  await tuner.load();
  assert.equal(tuner.state.draftProfile,"fast");
  assert.match(tuner.root.innerHTML,/当前生效 · 均衡 ｜ 待保存 · 流畅/);
  const stale = tuner.load();
  await Promise.resolve();
  await tuner.save();
  old.resolve(plan());
  await stale;
  assert.equal(tuner.state.data.profile,"fast");
  const closed = tuner.load();
  await Promise.resolve();
  tuner.unmount();
  const before = applied.length;
  late.resolve(plan());
  await closed;
  assert.equal(tuner.state.data.profile,"fast");
  assert.equal(applied.length,before);
});

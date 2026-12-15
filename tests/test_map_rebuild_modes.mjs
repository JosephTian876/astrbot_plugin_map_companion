import test from "node:test";
import assert from "node:assert/strict";
import { setTimeout as delay } from "node:timers/promises";
import { createWebglRecoveryStateMachine } from "../pages/陪伴地图/js/webgl-recovery.js";

function setup(t, options) {
  const offline = { name: "local" };
  const calls = [];
  const jumps = [];
  const map = () => ({
    getCenter: () => ({ lng: 18, lat: 31 }),
    jumpTo: (params) => jumps.push(params),
  });
  const engine = {
    renderTier: "full", activeTier: "tier0_offline",
    _offlineGlobeActive: true, _offlineStyle: offline, _lastStyleObj: offline,
    mlMap: map(), state: { world: { role_id: "a", world_id: "one" } },
    _teardownMapLibreForRebuild() { this.mlMap = null; this.mlReady = false; },
    _activateTier1MapLibre({ presetStyleObj }) {
      calls.push(presetStyleObj);
      this.mlMap = map();
    },
    _activateTier0Canvas() { calls.push("canvas"); },
  };
  const controller = createWebglRecoveryStateMachine(engine, { rebuildYieldMs: 0, ...options });
  t.after(() => controller.destroy());
  return { engine, controller, offline, calls, jumps };
}

test("offline rebuild accepts only its own style, instance and world", async (t) => {
  const { engine, controller, calls, jumps, offline } = setup(t);
  const stale = engine.mlMap;
  assert.equal(await controller.rebuildInstance(), true);
  assert.deepEqual(calls, [offline]);
  assert.equal(controller.onStyleLoadAfterRecovery(stale), false);
  engine.state.world.world_id = "two";
  assert.equal(controller.onStyleLoadAfterRecovery(engine.mlMap), true);
  assert.deepEqual(jumps, []);
  engine._lastStyleObj = { name: "online" };
  assert.equal(await controller.rebuildInstance(), false);
  assert.deepEqual(calls, [offline, "canvas"]);
});

test("hide while rebuilding, resume once and cancel permanently on switching to text", async (t) => {
  const { engine, controller, calls, jumps, offline } = setup(t, { rebuildYieldMs: 5 });
  const first = controller.rebuildInstance();
  engine._viewHidden = true;
  assert.equal(await first, false);
  assert.deepEqual(calls, []);
  engine._viewHidden = false;
  controller.onVisibilityResume();
  controller.onVisibilityResume();
  await delay(30);
  assert.deepEqual(calls, [offline]);
  assert.equal(controller.onStyleLoadAfterRecovery(engine.mlMap), true);
  assert.deepEqual(jumps[0].center, [18, 31]);
  const next = controller.rebuildInstance();
  controller.suspend();
  engine.renderTier = "text";
  assert.equal(await next, false);
  controller.onVisibilityResume();
  assert.deepEqual(calls, [offline]);
});

test("hung offline styles trigger bounded rebuilds with no online fetch", async (t) => {
  const { controller, calls, offline } = setup(t, { watchdogMs: 5, maxRebuildsPerWindow: 2 });
  await controller.rebuildInstance();
  await delay(60);
  assert.deepEqual(calls, [offline, offline]);
  assert.equal(controller.rebuildCountInWindow, 2);
});

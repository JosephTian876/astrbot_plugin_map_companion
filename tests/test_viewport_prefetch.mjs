import test from "node:test";
import assert from "node:assert/strict";
import { createTilePrefetcher, mapLayerModeToPrefetchProvider } from "../pages/陪伴地图/js/standalone-fullscreen.js";

test("classic is viewport-only and cancels pending neighbour requests", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const calls = [];
  let provider = "esri_imagery", enabled = true;
  const queue = createTilePrefetcher({
    apiClient: { async prefetchTiles(payload) { calls.push(payload); } },
    getProvider: () => provider, isEnabled: () => enabled,
  });
  const trigger = () => queue.trigger(10, 15, 7);
  const flush = () => t.mock.timers.tick(550);
  assert.equal(mapLayerModeToPrefetchProvider("classic"), null);
  trigger();
  provider = "osm";
  flush();
  trigger();
  flush();
  provider = "esri_imagery";
  trigger();
  provider = null;
  trigger();
  provider = "esri_imagery";
  flush();
  trigger();
  enabled = false;
  flush();
  enabled = true;
  trigger();
  queue.cancel();
  flush();
  assert.deepEqual(calls, []);
  trigger();
  flush();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].provider, "esri_imagery");
});

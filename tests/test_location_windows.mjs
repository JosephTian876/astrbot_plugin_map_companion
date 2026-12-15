import assert from "node:assert/strict";
import test from "node:test";
import { resolveUserFocusLatLng } from "../pages/陪伴地图/js/map-layer-prefs.js";
import { detectSkyResonanceMoment, computeSolarElevationDeg } from "../pages/陪伴地图/js/sky-resonance-ribbon.js";
import { getSolarLightingProfile } from "../pages/陪伴地图/js/indoor-living-effects.js";
import { store } from "../pages/陪伴地图/js/state-store.js";
import { routeSseEventToApp } from "../pages/陪伴地图/js/sse-sync-client.js";

test("Position windows agree for zero coordinates, expiry, retained travel, and revocation", () => {
  const location = { available: true, lat: 0, lng: 0, captured_at: 10, expires_at: 20, retained_until: 200 };
  const state = { scope: "private", user_live_context: { location }, scene_snapshot: { distance_arc: { user_lat: 5, user_lng: 4 } } };
  const at = t => resolveUserFocusLatLng(state, state.scene_snapshot, t);
  assert.equal(at(10).tier, "fresh");
  assert.equal(at(20).isLive, false);
  assert.equal(at(190).statusPill, "上次定位 · 3分钟前");
  assert.equal(at(200), null);
  location.freshness = "stale_travel";
  assert.equal(at(10).freshness, "stale_travel");
  assert.equal(at(10).zoom, at(20).zoom);
  for (const lat of [null, -91, " ", true, "NaN"]) {
    location.lat = lat;
    assert.equal(at(10), null);
  }
  location.lat = 0;
  state.scope = "group";
  assert.equal(at(10), null);
  state.scope = "private";
  state.user_home = { lat: 8, lng: 9, city_configured: true, freshness: "revoked" };
  assert.equal(at(10), null);
  state.user_home = { lat: 8, lng: 9, city_configured: false };
  assert.equal(at(210), null);
  assert.equal(computeSolarElevationDeg(null, 0), null);
  const user = detectSkyResonanceMoment({ ownerCity: "甲", roleCity: "乙" },
    { user_live_context: { travel: { current_phase: "arrived" } } });
  assert.match(user.promptHint, /我刚平安抵达甲/);
});

test("Device invalidation drops old coordinates synchronously and coalesces reads", async () => {
  const location = { lat: 12, lng: 13, available: true };
  store.set({ scope: "private", user_home: location, user_live_context: { location },
    scene_snapshot: { user_live_context: { location }, distance_arc: { user_lat: 12, user_lng: 13 } } });
  let reads = 0;
  const app = { refreshState() { reads++; } };
  for (let n = 0; n < 3; n++) routeSseEventToApp(app, store, { type: "user_device_update", data: { sync_required: true } });
  assert.equal(store.state.scene_snapshot.distance_arc, null);
  assert.equal(store.state.scene_snapshot.user_live_context, null);
  assert.equal(resolveUserFocusLatLng(store.state), null);
  await new Promise(resolve => setTimeout(resolve, 75));
  assert.equal(reads, 1);
});

test("Temporary room lighting survives the rendering pass and leaves the saved profile untouched", () => {
  const saved = Object.freeze({ brightness: 1, lamps_on: true });
  const lighting = Object.freeze({ ...saved, brightness: 0.32, lamps_on: false });
  const profile = getSolarLightingProfile({ hour: 21, lighting });
  assert.equal(getSolarLightingProfile(profile).brightness, 0.32);
  assert.equal(profile.lampHalo, false);
  assert.equal(saved.lamps_on, true);
});

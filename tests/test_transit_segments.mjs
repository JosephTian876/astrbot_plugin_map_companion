import test from "node:test";
import assert from "node:assert/strict";
import { activeRoute, extractOwnerUserTravel, visibleRoutes } from "../pages/陪伴地图/js/route-geometry.js";
import { formatUserTravelModePill } from "../pages/陪伴地图/js/map-cinematic-camera.js";
import { extractActiveTransitVehicles } from "../pages/陪伴地图/js/map-3d-transit-vehicles.js";
import { buildStateOverlayGeoJson } from "../pages/陪伴地图/js/map-earth-tools.js";
import { MapEngineManager } from "../pages/陪伴地图/js/map-engine-manager.js";

const legs = [{ mode: "rail", waypoints: [[0, 0], [0, 1], [0, 2]] },
  { mode: "flight", waypoints: [[0, 2], [20, 30]] }];
const transit = { journey_id: "j", edge_id: "temp", from_place_id: "a", to_place_id: "b",
  progress: 0.2, mode: "flight", legs, active_leg_index: 0, active_leg_mode: "rail", active_leg_progress: 0.5 };
const state = { scope: "private", scene_snapshot: { transit }, places: [],
  edges: ["rail", "flight"].map(mode => ({ mode, from_place_id: "a", to_place_id: "b", edge_id: mode })) };
test("temporary routes switch geometry and vehicle on leg boundaries, unrelated presets stay untouched", () => {
  const route = activeRoute(state);
  assert.equal(route.mode, "rail");
  assert.equal(route.progress, 0.5);
  assert.deepEqual(route.from, { lat: 0, lng: 0 });
  assert.deepEqual(route.to, { lat: 0, lng: 2 });
  assert.equal(visibleRoutes(state, { snap: state.scene_snapshot }).length, 1);
  const geo = buildStateOverlayGeoJson(state, () => []);
  assert.equal(geo.edgeFeatures.length, 1);
  assert.equal(geo.edgeFeatures[0].properties.mode, "rail");
  assert.equal(geo.edgeFeatures[0].properties.edge_id, "temp");
  assert.equal(extractActiveTransitVehicles(state)[0].kind, "hsr");
  const onward = { ...state, scene_snapshot: { transit: { ...transit, active_leg_mode: "flight", active_leg_progress: 0,
    active_leg_index: 1 } } };
  const [plane] = extractActiveTransitVehicles(onward);
  assert.equal(plane.kind, "aircraft");
  assert.equal(plane.fromLng, 2);
  assert.equal(plane.progress, 0);
  for (const patch of [{ active: false }, { progress: 1 }, { active_leg_index: 7 }, { legs: [{}, {}] }]) {
    const changed = { ...state, scene_snapshot: { transit: { ...transit, ...patch } } };
    assert.deepEqual(extractActiveTransitVehicles(changed), []);
    assert.equal(buildStateOverlayGeoJson(changed, () => []).edgeFeatures.length, 0);
  }
  assert.equal(state.edges.length, 2);
});

test("owner flight, label and trail retire together on revoked, cancelled, expired or unrelated plans", () => {
  const flight_arc = { plan_id: "a", from_lat: 0, from_lng: 0, to_lat: 1, to_lng: 1 };
  const travel = { active: true, current_phase: "in_flight", mode: "flight", flight_arc, progress: 0.5 };
  const owner = { scope: "private", user_live_context: { travel } };
  assert.equal(extractActiveTransitVehicles(owner).length, 1);
  assert.ok(formatUserTravelModePill(owner));
  for (const changed of [{ ...owner, scope: "group" }, { ...owner, deviceSyncPending: true },
    ...[{ active: false }, { trip_plan: { status: "cancelled" } }, { plan_id: "b" },
      { current_phase: "arrived" }].map(delta => ({ user_live_context: { travel: { ...travel, ...delta } } })),
    { user_live_context: { travel, location: { retained_until: 1 } } },
    { user_live_context: { travel, location: { freshness: "revoked" } } }]) {
    assert.equal(extractOwnerUserTravel(changed), null);
    assert.equal(formatUserTravelModePill(changed), "");
    assert.deepEqual(extractActiveTransitVehicles(changed), []);
  }
  assert.deepEqual(extractActiveTransitVehicles({ user_live_context: { travel: { ...travel, progress: null } } }), []);
});

test("route style uses one preference change or one direct apply, repeated choices do nothing", () => {
  let writes = 0, syncs = 0;
  const manager = Object.create(MapEngineManager.prototype);
  manager.routeLineMode = "arc_3d";
  manager._syncHud = () => {};
  manager._syncRouteOverlays = () => { syncs++; };
  manager.callbacks = { onRouteLineModeChange(mode) { writes++; manager.setRouteLineMode(mode, { persist: false }); } };
  manager.setRouteLineMode("hover_only");
  manager.setRouteLineMode("hover_only");
  assert.equal(writes, 1);
  assert.equal(syncs, 1);
});

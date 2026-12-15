import assert from "node:assert/strict";
import test from "node:test";
import { store } from "../pages/陪伴地图/js/state-store.js";
import { routeSseEventToApp } from "../pages/陪伴地图/js/sse-sync-client.js";
import { resolveCompanionCoords } from "../pages/陪伴地图/js/map-cinematic-camera.js";
import { buildActiveRouteNavPillData } from "../pages/陪伴地图/js/route-geometry.js";

const journey = { journey_id: "j", progress: 0.1, current_lat: 10, current_lng: 11,
  to_place_id: "b", from_place_id: "a", mode: "flight" };
const world = { role_id: "r", world_id: "w" };

test("old and partial progress cannot rewind or mix coordinates and reroutes refresh only once", async () => {
  store.set({ world, presence: { transit: journey }, scene_snapshot: {
    latitude: 10, longitude: 11, transit: journey, status: "commuting" }, scope: "private",
    places: [{ place_id: "b", lat: 0, lng: 0 }] });
  const reasons = [];
  const stop = store.subscribe((_, reason) => reasons.push(reason));
  let refreshes = 0;
  const app = { async refreshState() { refreshes++; } };
  const send = partial => routeSseEventToApp(app, store, { type: "presence_updated", data: {
    ...world, transit_progress: { journey_id: "j", ...partial },
  } });
  send({ progress: 0.3, lat: 12, lng: 0 });
  send({ progress: 0.5, lat: 0, lng: 13, phase_label: "巡航" });
  send({ progress: 0.3, lat: 12, lng: 0 });
  assert.deepEqual(reasons, ["presence_tick", "presence_tick"]);
  const position = { lat: 0, lng: 13, isTransit: true };
  assert.deepEqual(resolveCompanionCoords(store.state.scene_snapshot), position);
  assert.equal(store.state.presence.current_lat, 0);
  assert.equal(store.state.presence.transit.current_lng, 13);
  assert.equal(store.state.presence.transit.phase_label, "巡航");
  const pill = buildActiveRouteNavPillData(store.state);
  assert.equal(pill.arrow, "←");
  assert.equal(pill.targetLat, 0);
  assert.equal(pill.targetLng, 0);
  send({ progress: 0.6, lat: 5, lng: null });
  assert.deepEqual(resolveCompanionCoords(store.state.scene_snapshot), position);
  send({ progress: 0.7, lat: 0, lng: 9, active_leg_position: { x: 8, y: 0 }, active_leg_mode: "rail" });
  assert.equal(buildActiveRouteNavPillData(store.state).mode, "rail");
  assert.equal(store.state.scene_snapshot.longitude, 8);
  send({ progress: 0.8, journey_id: "other" });
  send({ progress: 0.9, to_place_id: "c" });
  assert.equal(refreshes, 1);
  assert.equal(store.state.scene_snapshot.transit.progress, 0.7);
  await Promise.resolve();
  send({ progress: 1 });
  assert.equal(refreshes, 2);
  routeSseEventToApp(app, store, { type: "presence_tick", data: { ...world,
    presence: { transit: null }, scene_snapshot: { latitude: 0, longitude: 0, status: "staying", transit: null } } });
  assert.deepEqual(resolveCompanionCoords(store.state.scene_snapshot), { lat: 0, lng: 0, isTransit: false });
  assert.equal(reasons.at(-1), "presence_updated");
  stop();
});

test("both destination and camera choose a complete pair or no target", () => {
  assert.equal(resolveCompanionCoords({ transit: { current_lat: 0 }, longitude: 0 }), null);
  assert.deepEqual(resolveCompanionCoords({ latitude: 0, longitude: 0, transit: {
    current_lat: 1, current_lng: "", progress: 0.2 } }), { lat: 0, lng: 0, isTransit: true });
  const pill = buildActiveRouteNavPillData({ scene_snapshot: { transit: { ...journey, to_lat: 5 } },
    places: [{ place_id: "b", lat: null, lng: 1 }] });
  assert.equal(pill.targetLat, null);
  assert.equal(pill.targetLng, null);
});

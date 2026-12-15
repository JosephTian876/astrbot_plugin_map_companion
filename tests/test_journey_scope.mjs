import test from "node:test";
import assert from "node:assert/strict";
import { store } from "../pages/陪伴地图/js/state-store.js";
import { apiClient } from "../pages/陪伴地图/js/api-client.js";
import { TravelAlbumController } from "../pages/陪伴地图/js/travel-album.js";
import { buildJourneyGpx11, buildJourneyGeoJson, extractJourneyWaypoints,
  buildInteractiveElevationProfile, interpolateElevationSampleAtRatio } from "../pages/陪伴地图/js/map-elevation-replay.js";
import { sampleTerrainElevationPath } from "../pages/陪伴地图/js/map-earth-tools.js";
import { normalizeWaypointsLngLat, samplePolylineAlong, computeCumulativeDistancesKm,
  splitPolylineByProgress, syncGroundTransitSplitSources } from "../pages/陪伴地图/js/route-geometry.js";

const world = { role_id: "r1", world_id: "w1" };
const places = [
  { place_id: "p1", name: "桥", lat: 38, lng: 12, city: "南" },
  { place_id: "p2", name: "桥", lat: 32, lng: 45, city: "北" },
];
const entry = { ...world, entry_id: "a", place_id: "p1", place_name: "桥", city: "南", created_at: "2026-01-01" };

test("journey exports keep the filtered stops, including zero, omitting missing elevation", () => {
  const state = { world, places, album_entries: [entry] };
  assert.deepEqual(extractJourneyWaypoints(state, []), []);
  assert.deepEqual(extractJourneyWaypoints({ ...state, scope: "group" }), []);
  const stops = extractJourneyWaypoints(state, [
    { ...entry, world_id: "w2" }, { ...entry, role_id: "r2" }, { ...entry, place_id: null },
    { ...entry, place_id: "p2" }, { ...entry, place_id: "", lat: 0, lng: "" },
    { ...entry, capture: { en_route: true, lat: null, lng: null } },
    { ...entry, capture: { lat: 0, lng: 0, en_route: true } },
  ]);
  assert.equal(stops.length, 1);
  assert.deepEqual(buildJourneyGeoJson(stops).features.map(f => f.geometry), [{ type: "Point", coordinates: [0, 0] }]);
  assert.doesNotMatch(buildJourneyGpx11(stops), /<trk>|<ele>/);
  stops.push(...extractJourneyWaypoints(state, [{ ...entry, entry_id: "b", elevation_m: 0 }]));
  const [line, a, b] = buildJourneyGeoJson(stops).features;
  assert.deepEqual(line.geometry.coordinates, [[0, 0], [12, 38, 0]]);
  assert.equal(a.properties.elevation_m, null);
  assert.equal(b.properties.elevation_m, 0);
  assert.equal((buildJourneyGpx11(stops).match(/<ele>0.0<\/ele>/g) || []).length, 2);
});

test("a changed world and a confirmed deletion both retire older reads", async t => {
  store.set({ world, scope: "private", media_version: 1 });
  const requests = [];
  t.mock.method(apiClient, "listAlbum", params => new Promise(resolve => requests.push({ params, resolve })));
  const controller = new TravelAlbumController({});
  const a = controller.loadEntries();
  store.set({ world: { ...world, world_id: "w2" } });
  const b = controller.loadEntries();
  const reply = (index, entries) => requests[index].resolve({ world_id: requests[index].params.world_id, entries });
  const row = { ...entry, world_id: "w2", entry_id: "b" };
  reply(1, [row, row, entry]);
  await b;
  reply(0, [entry]);
  await a;
  assert.deepEqual(store.state.album_entries, [row]);
  assert.equal(requests[1].params.role_id, "r1");
  const stale = controller.loadEntries();
  store.removeAlbumEntry("b");
  reply(2, [row]);
  await new Promise(resolve => setImmediate(resolve));
  reply(3, [row]);
  await stale;
  assert.deepEqual(store.state.album_entries, []);
  store.set({ world, album_entries: [entry] });
  assert.deepEqual(store.state.album_entries, [entry]);
  store.set({ scope: "group" });
  await controller.loadEntries();
  assert.deepEqual(store.state.album_entries, []);
  assert.equal(requests.length, 4);
});

test("dateline crossings use the shortest arc for vehicles, splits and profile", () => {
  for (const sign of [1, -1]) {
    const raw = [[80, 179 * sign], [80, 179 * sign], [80, -179 * sign]];
    const line = normalizeWaypointsLngLat(raw);
    assert.equal(line.length, 2);
    assert.equal(samplePolylineAlong(line, 0).lng, 179 * sign);
    assert.equal(samplePolylineAlong(line, 1).lng, -179 * sign);
    const pt = samplePolylineAlong(line, 0.5);
    assert.equal(Math.sign(pt.tanMercX), sign);
    assert.equal(Math.abs(pt.lng), 180);
    const split = splitPolylineByProgress(line, 0.5);
    assert.deepEqual(split.traversed.at(-1), split.remaining[0]);
    const profile = buildInteractiveElevationProfile(line.map(([lng, lat]) => ({ lng, lat, elevM: 0 })));
    assert.equal(interpolateElevationSampleAtRatio(profile.data, 0.5).lng, pt.lng);
  }
  assert.equal(samplePolylineAlong([[0, 1]], 0), null);
  assert.deepEqual(normalizeWaypointsLngLat([{ lat: null, lng: 0 }, { lat: " ", lng: 1 }, [0, 0]]), []);
});

test("13 points sample the end once, retain gaps and do not gain height through a missing section", () => {
  const calls = [];
  const map = { queryTerrainElevation([lng]) { calls.push(lng); return lng === 6 ? null : lng > 6 ? 100 : 0; } };
  const coords = Array.from({ length: 13 }, (_, i) => [i, 0]);
  const values = sampleTerrainElevationPath(map, [{ lat: 0, lng: 0 }, { lat: 0, lng: 12 }], () => coords);
  assert.deepEqual(calls, coords.map(([x]) => x));
  assert.equal(values[6].elevM, null);
  const profile = buildInteractiveElevationProfile(values);
  assert.equal(profile.stats.count, 12);
  assert.equal(profile.stats.gain, 0);
  assert.doesNotMatch(profile.svg, /NaN|Infinity/);
  assert.equal(interpolateElevationSampleAtRatio(profile.data, 0.5), null);
  assert.equal(interpolateElevationSampleAtRatio(profile.data, 0).elevM, 0);
});

test("normalized route tables survive repeated samples, stop resending, and invalidate on edit or source replacement", () => {
  const raw = Array.from({ length: 4001 }, (_, i) => [0, i / 100]);
  const route = normalizeWaypointsLngLat(raw);
  const table = computeCumulativeDistancesKm(route);
  assert.ok(Object.isFrozen(table));
  assert.equal(normalizeWaypointsLngLat(raw), route);
  assert.equal(computeCumulativeDistancesKm(route), table);
  for (let i = 0; i <= 100; i++) assert.ok(Math.abs(samplePolylineAlong(route, i / 100).lng - i * 0.4) < 1e-6);
  let sends = 0;
  let source = { setData() { sends++; } };
  const map = { getSource: () => source };
  const update = () => syncGroundTransitSplitSources(map, [{ groundFollowing: true,
    waypointsLngLat: normalizeWaypointsLngLat(raw), mode: "rail" }], [{ progress: 0.5 }]);
  update(); update();
  assert.equal(sends, 2);
  raw[2000][0] = 2;
  update();
  assert.equal(sends, 4);
  assert.notEqual(computeCumulativeDistancesKm(normalizeWaypointsLngLat(raw)), table);
  source = { ...source };
  update();
  assert.equal(sends, 6);
});

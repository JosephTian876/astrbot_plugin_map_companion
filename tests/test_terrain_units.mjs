import assert from "node:assert/strict";
import test from "node:test";
import { sampleElevationMeters, sampleViewportElevationRelief, applyTerrainStateForEngine } from "../pages/陪伴地图/js/map-engine-perf.js";
import { sampleTerrainElevationPath } from "../pages/陪伴地图/js/map-earth-tools.js";

test("MapLibre mesh exaggeration is removed once from readings and never applied to decoded DEM", () => {
  for (const exaggeration of [1, 1.35]) {
    const map = { getTerrain: () => ({ source: "s", exaggeration }), getCenter: () => ({ lat: 0, lng: 0 }),
      queryTerrainElevation: ([lng]) => Math.sign(lng) * 100 * exaggeration };
    assert.equal(sampleElevationMeters(map, -1, 0), -100);
    assert.equal(sampleElevationMeters(map, 0, 0), 0);
    assert.equal(sampleElevationMeters(map, 1, 0), 100);
    assert.equal(sampleViewportElevationRelief(map).reliefM, 200);
    const points = [-1, 0, 1].map(lng => ({ lat: 0, lng }));
    assert.deepEqual(sampleTerrainElevationPath(map, points).map(pt => pt.elevM), [-100, 0, 100]);
    map.queryTerrainElevation = () => null;
    assert.equal(sampleViewportElevationRelief(map), null);
    const tiles = { _inViewTiles: { getAllIds: () => ["a"], getTileById: () => ({
      tileID: { canonical: { z: 0, x: 0, y: 0 } }, dem: { dim: 256, get: () => 135 },
    }) } };
    map.style = { tileManagers: { s: tiles, "world-terrain-dem": tiles } };
    assert.equal(sampleElevationMeters(map, 0, 0), 135);
    map.getTerrain = () => null;
    map.queryTerrainElevation = () => 999;
    assert.equal(sampleElevationMeters(map, 0, 0), 135);
  }
});

test("same tile and different pixels resample without another fetch, stale style cannot commit", async t => {
  const saved = ["fetch", "createImageBitmap", "OffscreenCanvas"].map(name => [name, globalThis[name]]);
  t.after(() => { for (const [name, value] of saved) {
    if (value === undefined) delete globalThis[name]; else globalThis[name] = value;
  } });
  const calls = [];
  const pixels = new Uint8ClampedArray(256 * 256 * 4);
  for (let i = 0; i < 256 * 256; i++) pixels.set([128, i % 256 > 128 ? i % 256 : 0, 0, 255], i * 4);
  globalThis.fetch = url => new Promise(resolve => calls.push({ url, resolve: () => resolve({ ok: true, blob: () => ({}) }) }));
  globalThis.createImageBitmap = async () => ({ width: 256, height: 256, close() {} });
  globalThis.OffscreenCanvas = class { getContext() { return { drawImage() {}, getImageData: () => ({ data: pixels }) }; } };
  let lng = 0.08;
  let source = { encoding: "terrarium", tiles: ["https://map.invalid/old/{z}/{x}/{y}"] };
  const map = { style: {}, getSource: () => source, getCenter: () => ({ lng, lat: 0.05 }), getZoom: () => 14,
    getTerrain: () => null, getLayer: () => null, setTerrain() {} };
  let applied = 0;
  const engine = { mlMap: map, mlReady: true, renderTier: "full", terrainEnabled: true, _applyTerrainState() { applied++; } };
  const refresh = () => applyTerrainStateForEngine(engine, map, { isMapStyleAlive: () => true });
  const flush = () => new Promise(resolve => setImmediate(resolve));
  refresh();
  source = { ...source, tiles: ["https://map.invalid/new/{z}/{x}/{y}"] };
  map.style = {};
  refresh();
  assert.equal(calls.length, 2);
  calls[0].resolve(); await flush();
  assert.equal(applied, 0);
  calls[1].resolve(); await flush();
  assert.equal(applied, 1);
  assert.equal(engine._reliefProbe.value, 0);
  lng = 0.26;
  refresh(); await flush();
  assert.equal(calls.length, 2);
  assert.equal(applied, 2);
  assert.ok(engine._reliefProbe.value > 10);
});

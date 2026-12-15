import test from "node:test";
import assert from "node:assert/strict";
import {
  beginBasemap, bindBasemapEvents, recordBasemapFailure, waitForBasemap,
} from "../pages/陪伴地图/js/map-basemap-events.js";

function setup() {
  const listeners = {};
  const tile = { tileID: { key: 10 }, state: "loaded" };
  const map = {
    on: (key, fn) => listeners[key] = fn,
    style: { tileManagers: { streets: { _inViewTiles: { getTileById: () => tile } } } },
  };
  const style = {
    sources: { streets: { type: "raster" }, terrain: { type: "raster-dem" } },
    layers: [{source:"terrain",type:"hillshade"},{source:"streets",type:"raster"}],
  };
  const engine = { mlMap:map, activeTier:"tier1_maplibre", _basemapCtx: () => ({}) };
  beginBasemap(engine, style);
  bindBasemapEvents(engine, map);
  const event = { sourceId: "streets", tile };
  return { engine, style, event, notify:listeners.sourcedata };
}

test("only the current base tile can confirm a recovery", async () => {
  const { engine, style, event, notify } = setup();
  const pending = waitForBasemap(engine);
  notify({...event,sourceId:"terrain"});
  notify({...event,tile:{...event.tile}});
  assert.equal(engine._basemap.ready, false);
  notify(event);
  assert.equal(await pending, true);
  beginBasemap(engine, style);
  const old = waitForBasemap(engine);
  beginBasemap(engine, style);
  assert.equal(await old, false);
  assert.equal(await waitForBasemap(engine, 5), false);
});

test("only recent failures from one base source count, and success resets them", () => {
  const { engine, event, notify } = setup();
  const failed = { ...event, error:{status:502} };
  for (let i=0; i<20; i++) {
    assert.equal(recordBasemapFailure(engine, failed, 15000*i), false);
    assert.equal(recordBasemapFailure(engine, {...failed,sourceId:"weather"}, 15000*i), false);
    assert.equal(recordBasemapFailure(engine, {...event,error:{status:404}}, 15000*i), false);
  }
  notify(event);
  for (let i=0; i<13; i++) assert.equal(recordBasemapFailure(engine, failed, 500000+i), false);
  assert.equal(recordBasemapFailure(engine, failed, 500013), true);
});

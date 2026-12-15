import test from "node:test";
import assert from "node:assert/strict";
import { buildJourneyPostcardModel } from "../pages/陪伴地图/js/journey-postcard.js";
import { albumDate, graphemes, wrapCanvasLines } from "../pages/陪伴地图/js/postcard-text.js";

test("an old trip cannot inherit the current city, temperature or address", () => {
  const model = buildJourneyPostcardModel({ place_id: "one", place_name: "A", city: "Alpha", created_at: "2025-02-29" }, {
    scene_snapshot: { city: "Beta", latitude: 5, longitude: 15, weather: { condition: "晴", temperature_c: 20 } },
    user_home: { city: "Home" }, places: [{ place_id: "two", city: "Alpha", lat: 0, lng: 0 }],
  });
  assert.equal(model.stampDate, "日期未记录");
  assert.equal(model.city, "Alpha");
  assert.equal(model.ownerCity, "");
  assert.equal(model.weatherIcon, "");
  assert.equal(model.coordsText, "");
  assert.equal(albumDate("2024-02-29T01:03:00+08:00").timeShort, "01:03");
});

test("ellipsis width counts, including compound emoji and combining accents", () => {
  const ctx = { measureText: text => ({width: graphemes(text).reduce((n, c) => n + (c === "…" ? 3 : 1), 0)}) };
  const lines = wrapCanvasLines(ctx, "👩‍🚀é中ABCD12345", 5, 2);
  assert.deepEqual(lines, ["👩‍🚀é中AB", "CD…"]);
  assert.ok(lines.every(line => ctx.measureText(line).width <= 5));
});

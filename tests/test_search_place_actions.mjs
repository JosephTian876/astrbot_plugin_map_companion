import assert from "node:assert/strict";
import test from "node:test";
import { createSearchPlaceActions } from "../pages/陪伴地图/js/search-place-actions.js";
import { distinctSearchResults, searchLocalGlobalPlaces } from "../pages/陪伴地图/js/map-local-search-index.js";
import { resolvePlaceWishlistStatus } from "../pages/陪伴地图/js/map-synergy-hud.js";

test("Search retains neighbouring and same-building places and scopes visits by ID", () => {
  const first = { world_id: "A", name: "书店", lat: 0, lng: 0, place_id: "S1" };
  const second = { ...first, place_id: "S2" };
  const places = [first, second, { ...first, place_id: "S3", lng: 0.0001 }];
  assert.deepEqual(searchLocalGlobalPlaces("书店", { places }).map(p => p.place_id), ["S1", "S2", "S3"]);
  const row = { source: "poi", id: "12", name: "书店", lat: 0, lng: 0 };
  assert.deepEqual(distinctSearchResults([row, { ...row, name: "Bookstore" }, { ...row, lat: null }]), [row]);
  const wanted = [{ ...first, status: "visited" }];
  assert.equal(resolvePlaceWishlistStatus(second, wanted), "");
  assert.equal(resolvePlaceWishlistStatus({ ...first, wishlist_status: "want" }, wanted), "visited");
});

test("Saving and inviting use one receipt, the captured revision, and automatic travel", async () => {
  const target = { role_id: "R", world_id: "A", scope: "private" };
  const store = { target, state: { places: [], world_revision: "1", world_edit_version: 1 },
    applyLivePatch(result) { Object.assign(this.state, result); return true; } };
  const item = { name: "书店", lat: 0, lng: 0 };
  let saves = 0, trips = 0;
  const apiClient = {
    async upsertPlace(payload) {
      assert.equal(payload.base_world_revision, "1");
      assert.equal(payload.action, "create");
      saves++;
      const place = { ...item, place_id: "new" };
      return { place, places: [place], world_revision: "2" };
    },
    async startTravel(payload) {
      assert.deepEqual(payload, { ...target, to_place_id: "new", base_world_revision: "2" });
      trips++;
      return { edge: payload };
    },
  };
  const open = () => createSearchPlaceActions(item, { apiClient, store }, () => true);
  const first = open();
  await Promise.all([first.run("save"), first.run("save")]);
  await open().run("invite");
  store.target = { ...target };
  await first.run("invite");
  assert.deepEqual([saves, trips], [1, 1]);
  store.target = { ...target, scope: "group" };
  assert.equal(open().enabled, false);
});

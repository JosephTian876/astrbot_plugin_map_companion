import test from "node:test";
import assert from "node:assert/strict";
import { sheetTarget, sheetSignature } from "../pages/陪伴地图/js/mobile-sheet-state.js";

const state = {
  world: { role_id: "r", world_id: "w" },
  scope: "private", activeView: "indoor", activeIndoorSpaceId: "s", activeIndoorFloorId: "floor",
  indoor_spaces: [{ space_id: "s", name: "公寓", floors: [{ floor_id: "floor", label: "家" }] }],
};

test("menu identity tracks the current account, role, permissions, world and space", () => {
  for (const change of [
    { scope: "group" }, { authEpoch: 1 }, { world: { ...state.world, role_id: "r2" } },
    { world: { ...state.world, world_id: "w2" } }, { activeIndoorSpaceId: "room" },
    { companion_permissions: { edit: false } }, { activeView: "scene" },
  ]) assert.notEqual(sheetTarget({ ...state, ...change }), sheetTarget(state));
});

test("rename and replacement invalidate only the affected lists, even at a constant length", () => {
  const changed = structuredClone(state);
  const space = changed.indoor_spaces[0];
  space.name = "图书馆";
  assert.notEqual(sheetSignature("indoor-space", changed), sheetSignature("indoor-space", state));
  assert.equal(sheetSignature("indoor-floor", changed), sheetSignature("indoor-floor", state));
  space.floors[0].floor_id = "new";
  assert.notEqual(sheetSignature("indoor-floor", changed), sheetSignature("indoor-floor", state));
  assert.equal(sheetSignature("tools", changed), sheetSignature("tools", state));
  assert.notEqual(sheetSignature("layers", state, { terrainEnabled: true }), sheetSignature("layers", state));
});

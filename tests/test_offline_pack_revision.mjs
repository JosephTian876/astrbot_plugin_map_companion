import test from "node:test";
import assert from "node:assert/strict";
import { handleOfflineBridgeProtocol } from "../pages/陪伴地图/offline-packs-ui.js";
test("forward each archive's version only to its own bridge request", async () => {
  const calls = [];
  const offline = (...args) => { calls.push(args); return { empty: true }; };
  const api = { getOfflineTileBase64: offline, getOfflineDemBase64: offline };
  for (const url of ["offline-dem/0/0/0?v=a1", "offline-tiles/local/1/0/1?v=b2", "offline-dem/2/1/1"]) {
    const { data } = await handleOfflineBridgeProtocol("mcbridge://" + url, api);
    assert.equal(data.byteLength, 0);
  }
  assert.deepEqual(calls, [["0", "0", "0", "a1"], ["local", "1", "0", "1", "b2"], ["2", "1", "1"]]);
});

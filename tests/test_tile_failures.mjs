import test from "node:test";
import assert from "node:assert/strict";
import { createMcBridgeBatchDispatcher } from "../pages/陪伴地图/js/map-tile-transport.js";
import { createErroredTileRetryController } from "../pages/陪伴地图/js/map-engine-perf.js";

const url = "mcbridge://tiles/local/5/10/11";
const b64 = Buffer.from("ok").toString("base64");
const success = jobs => ({ items: jobs.map(({ id }) => ({ id, ok: true, b64 })) });
const dispatcher = (apiClient, options) => createMcBridgeBatchDispatcher({
  apiClient, batchWindowMs: 1, retryBaseMs: 1, ...options,
});

test("only an unsupported batch endpoint falls back to single requests", async () => {
  for (const status of [401, 403, 404, 405, 502]) {
    let batches = 0, singles = 0;
    const d = dispatcher({
      getTilesBatchBase64(jobs) {
        batches++;
        if (batches > 1) return success(jobs);
        throw Object.assign(new Error("request failed"), { status });
      },
      getTileBase64() { singles++; return { base64: b64 }; },
    });
    const read = d.dispatch({ url });
    if (status === 401 || status === 403) await assert.rejects(read, { status });
    else assert.equal(Buffer.from((await read).data).toString(), "ok");
    assert.equal(singles, Number([404, 405].includes(status)));
    assert.equal(batches, status === 502 ? 2 : 1);
    assert.equal(d.isBatchSupported, ![404, 405].includes(status));
  }
});

test("individual refusals retain status, a transient failure consumes its retry budget", async () => {
  let singles = 0;
  const d = dispatcher({
    getTilesBatchBase64(jobs) {
      return { items: jobs.map(({ id }, i) => ({ id, ok: false, status: [403, 404, 502][i], error: "tile" })) };
    },
    getTileBase64() { singles++; return { base64: b64 }; },
  });
  const [a, b, c] = await Promise.allSettled([0, 1, 2].map(i => d.dispatch({ url: url.slice(0,-1)+i })));
  assert.equal(a.reason.status, 403);
  assert.equal(a.reason.origin, "provider");
  assert.equal(b.reason.status, 404);
  assert.equal(c.status, "fulfilled");
  assert.equal(singles, 1);
  assert.equal(d.isBatchSupported, true);
});

test("aborting one queued or active job leaves other consumers in the same batch", async () => {
  const [a, b, c] = Array.from({ length: 3 }, () => new AbortController());
  let paths, shared;
  const d = dispatcher({
    getTilesBatchBase64(jobs, options) {
      paths = jobs.map(job => job.path);
      shared = options?.signal;
      b.abort();
      return success(jobs);
    },
  });
  const reads = [a, b, c].map((control, i) => d.dispatch({ url: url.slice(0,-1)+i, signal: control.signal }));
  a.abort();
  const results = await Promise.allSettled(reads);
  assert.deepEqual(paths, ["/api/tiles/local/5/10/11", "/api/tiles/local/5/10/12"]);
  assert.equal(results[0].reason.name, "AbortError");
  assert.equal(results[1].reason.name, "AbortError");
  assert.equal(results[2].status, "fulfilled");
  assert.equal(shared.aborted, false);
});

test("aborting the last consumer stops the request and any retries", async () => {
  const c = new AbortController();
  let shared;
  let singles = 0;
  const d = dispatcher({
    getTilesBatchBase64(jobs, options) {
      shared = options?.signal;
      c.abort();
      throw Object.assign(new Error("aborted"), {name:"AbortError"});
    },
    getTileBase64() { singles++; return { base64: b64 }; },
  });
  await assert.rejects(d.dispatch({ url, signal:c.signal }), { name:"AbortError" });
  assert.equal(shared.aborted, true);
  assert.equal(singles, 0);
});

function fixture() {
  const scheduled = [];
  const calls = [];
  const tile = { tileID: { key: 1 }, state: "errored" };
  const source = () => ({
    getSource: () => ({type:"vector"}),
    _inViewTiles: { getAllIds: () => [1], getTileById: () => tile },
    _reloadTile: id => calls.push(id),
  });
  const managers = { streets: source() };
  const ctrl = createErroredTileRetryController({ style:{tileManagers:managers} }, {
    schedule: fn => scheduled.push(fn), cancel() {},
  });
  const fail = (status, options) => ctrl.onTileError({ sourceId:"streets", tile, error:{status, ...options} });
  return { scheduled, calls, tile, source, managers, ctrl, fail };
}

test("settling ignores unknown, permanent, canceled and stale errors", () => {
  const { ctrl, calls, fail, scheduled, source, managers } = fixture();
  assert.equal(ctrl.healVisibleErroredTiles(), 0);
  for (const status of [403, 404, 0]) {
    assert.equal(fail(status), false);
    assert.equal(ctrl.healVisibleErroredTiles(), 0);
  }
  assert.equal(fail(502), true);
  managers.streets = source();
  scheduled.shift()();
  assert.deepEqual(calls, []);
  assert.equal(ctrl.healVisibleErroredTiles(), 0);
  assert.equal(fail(502), true);
  ctrl.resetAttempts();
  scheduled.shift()();
  assert.deepEqual(calls, []);
  assert.equal(fail(502), true);
  assert.equal(fail(404), false);
  scheduled.shift()();
  assert.deepEqual(calls, []);
  assert.equal(fail(0, {name:"AbortError", message:"aborted"}), false);
});

test("visible transient tile recovers and success clears retry state", () => {
  const { ctrl, calls, fail, scheduled, tile } = fixture();
  assert.equal(fail(502), true);
  assert.equal(ctrl.healVisibleErroredTiles(), 0);
  scheduled.shift()();
  assert.equal(calls.length, 1);
  assert.equal(ctrl.healVisibleErroredTiles(), 1);
  tile.state = "loaded";
  ctrl.onTileLoaded({sourceId:"streets",tile});
  assert.equal(ctrl.getAttemptCount("streets", 1), 0);
});

import test from "node:test";
import assert from "node:assert/strict";
import { SceneArtGallery, DEFAULT_FRAMING } from "../pages/陪伴地图/js/scene-art-gallery.js";
import { store } from "../pages/陪伴地图/js/state-store.js";
import { apiClient } from "../pages/陪伴地图/js/api-client.js";

function frame(key, framing) {
  store.set({ world: { world_id: "w", role_id: "r" }, scope: "private", scene_snapshot: { place_id: "p" },
    scene_art: { has_art: true, art_key: key, cache_key: "shared", etag: key, framing }, resolvedSceneArtSrc: key });
}

function start(t) {
  const calls = [];
  const gallery = new SceneArtGallery({ ui: { toast() {} } });
  frame("A", { fit_mode: "cover", focal_x: 31 });
  gallery.syncFromState(store.state);
  t.mock.method(apiClient, "saveSceneArtFraming", request => new Promise((resolve, reject) => {
    calls.push({ request, reject, finish: () => resolve({ ...request, ok: true, framing: request }) });
  }));
  return { gallery, calls };
}

test("a replaced frame cannot receive the current crop, even before the next render", async t => {
  const { gallery, calls } = start(t);
  gallery.enterCropAdjust();
  frame("B");
  const saved = gallery.saveCropAdjust();
  assert.equal(calls.length, 0);
  await saved;
  assert.deepEqual(gallery.framing, DEFAULT_FRAMING);
  assert.equal(gallery.cropAdjusting, false);
});

test("a late crop response leaves the next picture and its open edit untouched", async t => {
  const { gallery, calls } = start(t);
  gallery.enterCropAdjust();
  const saved = gallery.saveCropAdjust();
  assert.equal(calls[0].request.art_key, "A");
  assert.equal(calls[0].request.role_id, "r");
  frame("B");
  gallery.syncFromState(store.state);
  gallery.enterCropAdjust();
  calls[0].finish();
  await saved;
  assert.equal(gallery.cropAdjusting, true);
  assert.equal(store.state.scene_art.framing, undefined);
});

test("consecutive fit changes commit in order, and an interrupted crop remains editable", async t => {
  const { gallery, calls } = start(t);
  const first = gallery.setFitMode("contain");
  const next = gallery.setFitMode("cover");
  assert.equal(calls.length, 1);
  calls[0].finish();
  await first;
  assert.equal(gallery.framing.fit_mode, "cover");
  calls[1].finish();
  await next;
  gallery.enterCropAdjust();
  const failed = gallery.saveCropAdjust();
  const duplicate = gallery.saveCropAdjust();
  assert.equal(calls.length, 3);
  calls[2].reject(new Error("offline"));
  await Promise.all([failed, duplicate]);
  assert.equal(gallery.cropAdjusting, true);
});

test("a matching etag never transfers the old scene source to a different artwork", () => {
  frame("A");
  store.applySceneArt({ has_art: true, art_key: "B", cache_key: "shared", etag: "A" }, { isDashboardHost: true });
  assert.equal(store.state.resolvedSceneArtSrc, "");
});

test("R13-09: place switch or has_art=false synchronously clears stale scene art source", () => {
  store.applyBootstrap({
    world: { world_id: "w1", role_id: "r1", mode: "real" },
    places: [{ place_id: "p1", name: "甲" }, { place_id: "p2", name: "乙" }],
    scene_snapshot: { place_id: "p1", place_name: "甲" },
    scene_art: { has_art: true, art_key: "A1", cache_key: "c1", etag: "e1", data_url: "data:image/png;base64,AA==" },
  });
  assert.equal(store.state.resolvedSceneArtSrc, "data:image/png;base64,AA==");

  // Polling returns has_art=false -> old source cleared synchronously
  store.applyLivePatch({ scene_art: { has_art: false } }, "poll");
  assert.equal(store.state.resolvedSceneArtSrc, "");

  // Restore A1, then move to p2 without scene_art -> synchronously cleared
  store.applySceneArt({ has_art: true, art_key: "A1", cache_key: "c1", etag: "e1", data_url: "data:image/png;base64,AA==" }, { isDashboardHost: true });
  assert.equal(store.state.resolvedSceneArtSrc, "data:image/png;base64,AA==");
  store.applyLivePatch({ scene_snapshot: { place_id: "p2", place_name: "乙" } }, "poll");
  assert.equal(store.state.resolvedSceneArtSrc, "");
  assert.equal(store.state.scene_art, null);
});

test("R13-09: VnSceneStage._renderMiniAvatar invalidates slow decode when switching to monogram and guards stale errors", async () => {
  const { VnSceneStage } = await import("../pages/陪伴地图/js/vn-scene-stage.js");
  let resolveDecode;
  const origImage = globalThis.Image;
  const origDoc = globalThis.document;
  const origRaf = globalThis.requestAnimationFrame;
  const createdImgs = [];
  globalThis.Image = class FakeImage {
    constructor() { this.src = ""; this.complete = false; this.naturalWidth = 0; }
    decode() { return new Promise((r) => { resolveDecode = r; }); }
  };
  globalThis.requestAnimationFrame = (fn) => fn();
  globalThis.document = {
    createElement(tag) {
      const node = {
        tagName: tag.toUpperCase(),
        className: "",
        alt: "",
        src: "",
        parentNode: null,
        classList: { add() {} },
        _listeners: {},
        addEventListener(ev, fn) { this._listeners[ev] = fn; },
      };
      createdImgs.push(node);
      return node;
    },
  };
  try {
    const el = {
      dataset: {},
      textContent: "",
      _child: null,
      querySelector() { return this._child; },
      appendChild(node) { node.parentNode = this; this._child = node; },
    };
    const stage = Object.create(VnSceneStage.prototype);
    stage._renderMiniAvatar(el, "data:image/png;base64,OLD", "冬马");
    // Switch back to monogram while OLD is still decoding
    stage._renderMiniAvatar(el, "", "冬马");
    assert.equal(el.textContent, "冬");
    // Slow OLD decode resolves -> must NOT overwrite monogram
    resolveDecode();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(el.textContent, "冬");
    assert.equal(el._child, null);

    // Load NEW image, then fire stale error on detached old node -> must NOT clear NEW
    stage._renderMiniAvatar(el, "data:image/png;base64,NEW", "冬马");
    resolveDecode();
    await new Promise((r) => setTimeout(r, 10));
    assert.ok(el._child);
    const firstImg = el._child;
    stage._renderMiniAvatar(el, "data:image/png;base64,NEW2", "冬马");
    resolveDecode();
    await new Promise((r) => setTimeout(r, 10));
    firstImg.parentNode = null;
    firstImg._listeners.error?.();
    assert.equal(el.dataset.avatarSrc, "data:image/png;base64,NEW2");
  } finally {
    globalThis.Image = origImage;
    globalThis.document = origDoc;
    globalThis.requestAnimationFrame = origRaf;
  }
});

test("R13-09 & R14-14: artJobTracker proxy keeps busy state before lazy load, survives load failure without resubmit, and cleans up on destroy", async () => {
  const { attachLazyControllers } = await import("../pages/陪伴地图/js/lazy-controllers.js");
  store.applyBootstrap({
    world: { world_id: "w1", role_id: "r1", mode: "real" },
    places: [{ place_id: "p1", name: "甲" }],
    scene_snapshot: { place_id: "p1", place_name: "甲" },
  });
  const app = { ui: { toast() {} } };
  attachLazyControllers(app);

  // Force ensureArtJobTracker to fail once -> accepted job stays tracked & busy, no auto-resubmit
  const origEnsure = app.ensureArtJobTracker;
  app.ensureArtJobTracker = () => Promise.reject(new Error("chunk offline"));
  const sub = app.artJobTracker.beginSubmission("scene_art", store.target);
  assert.equal(app.artJobTracker.hasActiveSceneJob(), true);
  assert.equal(store.state.sceneArtGenerating, true);
  const ok = await app.artJobTracker.trackJob({ job_id: "j_fail_load", kind: "scene_art", status: "running", role_id: "r1", world_id: "w1", scope: "private" });
  assert.equal(ok, false);
  app.artJobTracker.endSubmission(sub);
  assert.equal(app.artJobTracker.hasActiveSceneJob(), true);
  assert.equal(store.state.activeArtJobs.length, 1);

  // Recover module load -> hands off pending job ONCE and destroy stops everything
  app.ensureArtJobTracker = origEnsure;
  const tracker = await app.ensureArtJobTracker();
  assert.equal(tracker.hasActiveSceneJob(), true);
  assert.equal(tracker.activeJobs.length, 1);
  tracker.destroy();
  assert.equal(tracker.activeJobs.length, 0);
});

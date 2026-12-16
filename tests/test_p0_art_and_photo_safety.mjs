import test from "node:test";
import assert from "node:assert/strict";
import { buildCleanStructureSvgMarkup, sanitizeStructureSvgClone, MapArtStudio } from "../pages/陪伴地图/js/map-art-studio.js";
import { hydratePhotoPins, clearPhotoHydratorCache, resolvePhotoSrc, parseCoordPair } from "../pages/陪伴地图/js/photo-pin-hydrator.js";
import { attachPhotoLightboxActions } from "../pages/陪伴地图/js/photo-lightbox-actions.js";
import { normalizeUnifiedPhotos, PhotoWallDrawerController } from "../pages/陪伴地图/js/photo-wall-drawer.js";
import { clusterPhotoPinsByLocation, openPhotoStackGallery, closePhotoStackGallery } from "../pages/陪伴地图/js/map-marker-reconciler.js";
import { store } from "../pages/陪伴地图/js/state-store.js";

test("R14-12: clean structure SVG excludes photos, labels, room names, avatars and pan/zoom transforms", () => {
  const indoorSvg = buildCleanStructureSvgMarkup("indoor", {
    space: {
      space_id: "s1",
      name: "秘密画室",
      canvas_width: 480,
      canvas_height: 320,
      rooms: [{ room_id: "r1", name: "机密琴房", x: 20, y: 20, w: 120, h: 100, doors: [{ x: 80, y: 120 }] }],
    },
  });
  assert.ok(indoorSvg.includes("<rect"), "Indoor structure must retain wall geometry");
  assert.equal(indoorSvg.includes("机密琴房"), false, "Room names must not leak into structure reference");
  assert.equal(indoorSvg.includes("<image"), false, "Photos/backdrops must not leak into structure reference");
  assert.equal(indoorSvg.includes("<text"), false, "Text elements must not leak into structure reference");

  const vectorSvg = buildCleanStructureSvgMarkup("vector", {
    state: {
      places: [
        { place_id: "p1", name: "私人地标甲", canvas_x: 0.2, canvas_y: 0.3 },
        { place_id: "p2", name: "私人地标乙", canvas_x: 0.7, canvas_y: 0.6 },
      ],
      edges: [{ from_place_id: "p1", to_place_id: "p2" }],
    },
  });
  assert.ok(vectorSvg.includes("<line"), "Vector structure must retain road edges");
  assert.equal(vectorSvg.includes("私人地标"), false, "Place names must not leak into structure reference");
  assert.equal(vectorSvg.includes("<image"), false, "Embedded images must not leak into structure reference");

  // Clone sanitizer strips non-structure elements and resets pan/zoom viewport
  let removed = 0;
  let transformRemoved = false;
  const fakeClone = {
    querySelectorAll(sel) {
      if (sel.includes("mc-custom-viewport")) {
        return [{ removeAttribute(a) { if (a === "transform") transformRemoved = true; }, style: { transform: "scale(2)" } }];
      }
      return [{ remove() { removed += 1; } }, { remove() { removed += 1; } }];
    },
    setAttribute() {},
  };
  sanitizeStructureSvgClone({ cloneNode: () => fakeClone }, 960, 640);
  assert.equal(removed, 2);
  assert.equal(transformRemoved, true);
});

test("R14-12 & R14-13 & R02-13: MapArtStudio isolates refs per space, preserves mask on other/same-space job completion, cancels autoGenerate on close, and blocks erased-empty mask", async () => {
  store.applyBootstrap({
    world: { world_id: "w1", role_id: "r1", name: "世界一", mode: "real" },
    places: [{ place_id: "p1", name: "甲" }],
    indoor_spaces: [
      { space_id: "s1", name: "甲屋", rooms: [{ room_id: "rm1", x: 0, y: 0, w: 100, h: 100 }] },
      { space_id: "s2", name: "乙屋", rooms: [{ room_id: "rm2", x: 0, y: 0, w: 100, h: 100 }] },
    ],
    scene_snapshot: { place_id: "p1", place_name: "甲" },
  });

  const studio = new MapArtStudio({ ui: { openModal() {}, toast() {} } });
  await studio.open("indoor", store.state.indoor_spaces[0], { tab: "mask" });
  studio.refImages.push({ data_url: "data:image/png;base64,SPACE1_REF" });
  assert.equal(studio._collectDedupedRefs().length, 1);
  assert.equal(studio._collectDedupedRefs()[0].filename, "reference_1.png");

  // Switching to space 2 isolates refImages (space 1 refs do NOT leak to space 2)
  await studio.open("indoor", store.state.indoor_spaces[1], { tab: "mask" });
  assert.equal(studio.refImages.length, 0);

  // Paint a mask stroke in space 2, then receive job completion from space 1 AND from space 2
  studio._strokeVersion = 3;
  studio._hasStroke = true;
  studio._undoStack = ["snap1"];
  await studio.onBackdropJobReady({ job_id: "job_s1", target: "indoor", space_id: "s1", world_id: "w1", role_id: "r1" }, {});
  assert.equal(studio._undoStack.length, 1, "Other space job must not touch active mask");
  assert.equal(studio._pendingNewVersion, null, "Other space job must not show banner for current space");

  await studio.onBackdropJobReady({ job_id: "job_s2", target: "indoor", space_id: "s2", world_id: "w1", role_id: "r1" }, {});
  assert.equal(studio._undoStack.length, 1, "Same-space completion must keep active strokes and undo stack");
  assert.equal(studio._hasStroke, true);
  assert.ok(studio._pendingNewVersion, "Same-space completion while editing must surface non-destructive banner");

  // Erased-empty mask check (R02-13)
  studio._maskCtx = { getImageData: () => ({ data: new Uint8ClampedArray(16) }) };
  assert.equal(studio._hasEffectiveMaskPixels(), false);
  const submitted = await studio._submitMaskEdit();
  assert.equal(submitted, false, "Empty erased mask must not submit");

  // Closing studio cancels pending autoGenerate before submission
  let generated = 0;
  studio._submitGenerate = async () => { generated += 1; };
  studio._prepareStructurePreview = async () => { studio.close(); return ""; };
  await studio.open("indoor", store.state.indoor_spaces[1], { autoGenerate: true });
  assert.equal(generated, 0, "Closing while loading must cancel unsubmitted autoGenerate");
});

test("R14-16: slow hydration never resurrects deleted pins, preserves renamed caption, respects art_key, and aborts on world switch", async () => {
  clearPhotoHydratorCache();
  let releaseBatch;
  const fakeApi = {
    isDashboardHost: true,
    listUnifiedPhotos: () => new Promise((r) => { releaseBatch = r; }),
    getSceneArtData: async (key) => (key === "art_A" ? { data_url: "data:image/png;base64,ART_A" } : null),
  };
  const targetA = { role_id: "r1", world_id: "w1", scope: "private" };
  const fakeStore = {
    target: targetA,
    state: {
      scope: "private",
      world: { role_id: "r1", world_id: "w1" },
      photo_pins: [
        { pin_id: "p1", photo_key: "k1", caption: "旧说明", world_id: "w1", role_id: "r1" },
        { pin_id: "p2", photo_key: "k2", caption: "将被删除", world_id: "w1", role_id: "r1" },
        { pin_id: "p3", art_key: "art_A", cache_key: "shared_ptr", caption: "原作A", world_id: "w1", role_id: "r1" },
        { pin_id: "p4", art_key: "art_MISSING", cache_key: "shared_ptr", caption: "原作缺失", world_id: "w1", role_id: "r1" },
      ],
    },
    set(patch) { Object.assign(this.state, patch); },
  };

  const pending = hydratePhotoPins(fakeApi, fakeStore);
  // While batch hydration is in flight: rename p1 and delete p2
  fakeStore.state.photo_pins = [
    { pin_id: "p1", photo_key: "k1", caption: "最新说明", world_id: "w1", role_id: "r1" },
    { pin_id: "p3", art_key: "art_A", cache_key: "shared_ptr", caption: "原作A", world_id: "w1", role_id: "r1" },
    { pin_id: "p4", art_key: "art_MISSING", cache_key: "shared_ptr", caption: "原作缺失", world_id: "w1", role_id: "r1" },
  ];
  releaseBatch({
    photos: [
      { pin_id: "p1", photo_key: "k1", caption: "旧说明", data_url: "data:image/png;base64,K1", world_id: "w1", role_id: "r1" },
      { pin_id: "p2", photo_key: "k2", caption: "将被删除", data_url: "data:image/png;base64,K2", world_id: "w1", role_id: "r1" },
    ],
  });
  await pending;
  assert.equal(fakeStore.state.photo_pins.length, 3, "Deleted pin p2 must not be resurrected");
  assert.equal(fakeStore.state.photo_pins[0].caption, "最新说明", "Renamed caption on p1 must be preserved");
  assert.equal(fakeStore.state.photo_pins[0].data_url, "data:image/png;base64,K1");
  assert.equal(fakeStore.state.photo_pins[1].data_url, "data:image/png;base64,ART_A", "p3 hydrates by immutable art_key");
  assert.equal(fakeStore.state.photo_pins[2].data_url, undefined, "Missing art_key must NEVER borrow shared cache_key");
  assert.equal(resolvePhotoSrc({ pin_id: "p4", art_key: "art_MISSING", cache_key: "shared_ptr", world_id: "w1", role_id: "r1" }, fakeApi), "");

  // World switch while hydrating discards stale response
  let releaseWorldA;
  const slowApi = { isDashboardHost: true, listUnifiedPhotos: () => new Promise((r) => { releaseWorldA = r; }) };
  const storeSwitch = {
    target: { role_id: "r1", world_id: "wA", scope: "private" },
    state: { scope: "private", world: { role_id: "r1", world_id: "wA" }, photo_pins: [{ pin_id: "a1", photo_key: "ka" }] },
    writes: 0,
    set(patch) { this.writes += 1; Object.assign(this.state, patch); },
  };
  const pSwitch = hydratePhotoPins(slowApi, storeSwitch);
  storeSwitch.target = { role_id: "r1", world_id: "wB", scope: "private" };
  storeSwitch.state.world = { role_id: "r1", world_id: "wB" };
  storeSwitch.state.photo_pins = [{ pin_id: "b1", photo_key: "kb" }];
  releaseWorldA({ photos: [{ pin_id: "a1", photo_key: "ka", data_url: "data:image/png;base64,STALE" }] });
  await pSwitch;
  assert.equal(storeSwitch.writes, 0, "Stale world hydration must never write into new world");
});

test("R14-18: late edit and delete responses for photo A never mutate or close lightbox showing photo B", async () => {
  const prevDoc = globalThis.document;
  const makeNode = (tag) => {
    const el = {
      tagName: tag.toUpperCase(),
      className: "",
      textContent: "",
      value: "",
      style: {},
      dataset: {},
      children: [],
      isConnected: true,
      _listeners: {},
      get childElementCount() { return this.children.length; },
      appendChild(c) { this.children.push(c); return c; },
      remove() { this.isConnected = false; },
      focus() {},
      addEventListener(ev, fn) { this._listeners[ev] = fn; },
      click() { this._listeners.click?.(); },
      querySelector(sel) {
        if (sel === "[data-lightbox-caption]" || sel === "p") return captionP;
        return null;
      },
    };
    return el;
  };
  const captionP = makeNode("p");
  captionP.textContent = "“照片A原说明”";
  const bodyEl = makeNode("div");
  bodyEl.dataset = { lightboxSeq: "1", lightboxPinId: "pinA" };
  globalThis.document = { createElement: makeNode };
  try {
    let resolveEditA, resolveDeleteA;
    const fakeApi = {
      post(route) {
        if (route === "photos/update") return new Promise((r) => { resolveEditA = r; });
        if (route === "photos/delete") return new Promise((r) => { resolveDeleteA = r; });
        return Promise.resolve({});
      },
    };
    const fakeStore = {
      target: { role_id: "r1", world_id: "w1", scope: "private" },
      state: {
        world: { role_id: "r1", world_id: "w1" },
        places: [],
        photo_pins: [
          { pin_id: "pinA", caption: "照片A原说明", world_id: "w1", role_id: "r1" },
          { pin_id: "pinB", caption: "照片B说明", world_id: "w1", role_id: "r1" },
        ],
        unified_photos: [],
      },
      set(patch) { Object.assign(this.state, patch); },
    };
    let closedCount = 0;
    attachPhotoLightboxActions(bodyEl, fakeStore.state.photo_pins[0], {
      apiClient: fakeApi,
      store: fakeStore,
      onClose: () => { closedCount += 1; },
      openSeq: "1",
    });
    const bar = bodyEl.children[0];
    const editBtn = bar.children[0];
    const delBtn = bar.children[1];

    // Trigger edit & delete on A
    editBtn.click();
    const editRow = bar.children[2];
    editRow.children[0].value = "照片A新说明";
    editRow.children[1].click();
    delBtn.click(); // arm
    delBtn.click(); // confirm delete

    // Before A replies, user closes A and opens B in the shared lightbox container!
    bodyEl.dataset.lightboxSeq = "2";
    bodyEl.dataset.lightboxPinId = "pinB";
    captionP.textContent = "“照片B说明”";

    // Now A's edit and delete responses arrive late in reverse order
    resolveDeleteA({ ok: true });
    resolveEditA({ pin: { pin_id: "pinA", caption: "照片A新说明" } });
    await new Promise((r) => setTimeout(r, 10));

    assert.equal(captionP.textContent, "“照片B说明”", "Late edit for A must not overwrite B's lightbox caption");
    assert.equal(closedCount, 0, "Late delete for A must not close B's lightbox");
  } finally {
    globalThis.document = prevDoc;
  }
});

test("R14-18: PhotoWallDrawer incremental render preserves inline edit input node across background polls", () => {
  const prevDoc = globalThis.document;
  const makeDom = (tag) => {
    let _html = "";
    const el = {
      tagName: tag.toUpperCase(),
      id: "",
      className: "",
      textContent: "",
      get innerHTML() { return _html; },
      set innerHTML(v) { _html = String(v ?? ""); },
      dataset: {},
      style: {},
      children: [],
      isConnected: true,
      _listeners: {},
      setAttribute() {},
      appendChild(n) { n.parentNode = this; this.children.push(n); return n; },
      insertBefore(n, ref) {
        const prevIdx = this.children.indexOf(n);
        if (prevIdx >= 0) this.children.splice(prevIdx, 1);
        const idx = ref ? this.children.indexOf(ref) : -1;
        n.parentNode = this;
        if (idx >= 0) this.children.splice(idx, 0, n);
        else this.children.push(n);
        return n;
      },
      remove() {
        if (this.parentNode) {
          const i = this.parentNode.children.indexOf(this);
          if (i >= 0) this.parentNode.children.splice(i, 1);
        }
        this.isConnected = false;
      },
      addEventListener(ev, fn) { this._listeners[ev] = fn; },
      querySelector(sel) {
        for (const c of this.children) {
          if (sel.startsWith("#") && c.id === sel.slice(1)) return c;
          if (sel.startsWith(".") && String(c.className || "").split(/\s+/).includes(sel.slice(1))) return c;
          const nested = c.querySelector?.(sel);
          if (nested) return nested;
        }
        return null;
      },
      querySelectorAll() { return []; },
    };
    return el;
  };
  globalThis.document = { createElement: makeDom, documentElement: { dataset: {} } };
  try {
    store.applyBootstrap({
      world: { world_id: "w1", role_id: "r1", mode: "real" },
      places: [{ place_id: "p1", name: "海港" }],
      scene_snapshot: { place_id: "p1" },
    });
    const pw = new PhotoWallDrawerController({});
    pw.isOpen = true;
    const drawer = makeDom("aside");
    const body = makeDom("div");
    body.id = "photo-wall-body";
    drawer.appendChild(body);
    pw._drawerEl = drawer;

    const itemA = { photo_id: "ph1", pin_id: "ph1", place_id: "p1", place_name: "海港", caption: "原说明", data_url: "data:image/png;base64,A", world_id: "w1", role_id: "r1" };
    pw.render({ places: store.state.places, unified_photos: [itemA], photo_pins: [itemA], album_entries: [] });
    const grid = body.querySelector(".mc-pw-grid");
    const cardA = grid.children[0];
    // Simulate open inline edit input attached inside cardA
    const editRow = makeDom("div");
    editRow.className = "mc-pw-inline-edit";
    const inputNode = makeDom("input");
    inputNode.value = "正在中文输入法选词中";
    editRow.appendChild(inputNode);
    cardA.appendChild(editRow);

    // Background poll adds a second photo B -> cardA and its inline edit input MUST stay the exact same node!
    const itemB = { photo_id: "ph2", pin_id: "ph2", place_id: "p1", place_name: "海港", caption: "新照片", data_url: "data:image/png;base64,B", world_id: "w1", role_id: "r1" };
    pw.render({ places: store.state.places, unified_photos: [itemA, itemB], photo_pins: [itemA, itemB], album_entries: [] });
    assert.equal(grid.children.length, 2);
    assert.equal(grid.children[0], cardA, "Existing card DOM node must be preserved in-place");
    assert.equal(cardA.querySelector(".mc-pw-inline-edit").children[0], inputNode, "Active inline edit input must not be destroyed");
    assert.equal(inputNode.value, "正在中文输入法选词中");
  } finally {
    globalThis.document = prevDoc;
  }
});

test("R16-08: world switch resets unified_photos, null coords stay off-map while true (0,0) works, far en-route photos split stacks, and 61+ gallery paginates", () => {
  // 1. Null vs true zero coordinates
  assert.equal(parseCoordPair(null, null), null);
  assert.equal(parseCoordPair("", ""), null);
  assert.deepEqual(parseCoordPair(0, 0), { lat: 0, lng: 0 });

  // 2. World switch clears unified_photos synchronously
  store.applyBootstrap({
    world: { world_id: "wA", role_id: "r1", mode: "real" },
    places: [{ place_id: "p1", name: "甲", lat: 35.6, lng: 139.7 }],
    scene_snapshot: { place_id: "p1" },
  });
  store.set({ unified_photos: [{ photo_id: "oldA", world_id: "wA", data_url: "data:image/png;base64,OLD" }] }, "test");
  assert.equal(store.state.unified_photos.length, 1);
  store.applyBootstrap({
    world: { world_id: "wB", role_id: "r1", mode: "real" },
    places: [{ place_id: "p1", name: "乙", lat: 48.8, lng: 2.3 }],
    scene_snapshot: { place_id: "p1" },
  });
  assert.equal(store.state.unified_photos.length, 0, "World switch must clear previous world's unified_photos");

  // 3. Cross-world filtering + null coords excluded + true (0,0) included + cross-city same place_id split
  const placeMap = new Map([["p1", { place_id: "p1", name: "起点", lat: 35.65, lng: 139.75 }]]);
  const clusters = clusterPhotoPinsByLocation(
    [
      { pin_id: "null_loc", lat: null, lng: null, data_url: "data:image/png;base64,N", world_id: "wB", role_id: "r1" },
      { pin_id: "zero_loc", lat: 0, lng: 0, data_url: "data:image/png;base64,Z", world_id: "wB", role_id: "r1" },
      { pin_id: "wrong_world", lat: 35.65, lng: 139.75, data_url: "data:image/png;base64,W", world_id: "wA", role_id: "r1" },
      { pin_id: "at_place", place_id: "p1", lat: 35.65, lng: 139.75, data_url: "data:image/png;base64,P1", world_id: "wB", role_id: "r1" },
      { pin_id: "far_enroute", place_id: "p1", en_route: true, lat: 34.69, lng: 135.5, data_url: "data:image/png;base64,ER", world_id: "wB", role_id: "r1" },
    ],
    [],
    placeMap,
    { target: { world_id: "wB", role_id: "r1", scope: "private" } }
  );
  assert.equal(clusters.length, 3, "Should keep true (0,0), at_place, and separate far_enroute; drop null_loc and wrong_world");
  assert.ok(clusters.some((c) => c.lat === 0 && c.lng === 0), "True (0,0) must be plotted");

  // 4. Deduplicate album item returned in both apiPhotos and albumEntries
  const deduped = normalizeUnifiedPhotos(
    [{ photo_id: "e1", entry_id: "e1", source: "album", data_url: "data:image/png;base64,A1", world_id: "wB", role_id: "r1" }],
    [],
    [{ entry_id: "e1", data_url: "data:image/png;base64,A1", world_id: "wB", role_id: "r1" }],
    placeMap,
    { target: { world_id: "wB", role_id: "r1", scope: "private" } }
  );
  assert.equal(deduped.length, 1, "Same album entry must not duplicate as album:e1");

  // 5. Photo stack gallery with 61 items renders 60 initially + 'load more' appends 61st and restores focus on close
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  let focusRestored = false;
  const openerEl = { isConnected: true, focus() { focusRestored = true; } };
  const byId = new Map();
  const makeFakeEl = (tag) => {
    const el = {
      tagName: tag.toUpperCase(),
      id: "",
      className: "",
      textContent: "",
      dataset: {},
      children: [],
      _listeners: {},
      setAttribute() {},
      append(...nodes) { for (const n of nodes) this.appendChild(n); },
      appendChild(n) {
        this.children.push(n);
        if (n.id) byId.set(n.id, n);
        return n;
      },
      remove() { if (this.id) byId.delete(this.id); },
      addEventListener(ev, fn) { this._listeners[ev] = fn; },
      click() { this._listeners.click?.({ stopPropagation() {} }); },
    };
    return el;
  };
  const host = makeFakeEl("div");
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  globalThis.document = {
    activeElement: openerEl,
    body: host,
    createElement: makeFakeEl,
    getElementById: (id) => byId.get(id) || null,
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    const items61 = Array.from({ length: 61 }, (_, i) => ({
      pin_id: `p_${i + 1}`,
      caption: `照片 ${i + 1}`,
      data_url: `data:image/png;base64,I${i + 1}`,
    }));
    const sheet = openPhotoStackGallery({ key: "place:p1", placeName: "海港", items: items61, cover: items61[0] }, { hostEl: host, worldId: "wB" });
    const grid = sheet.children[1];
    const moreBtn = sheet.children[2];
    assert.equal(grid.children.length, 60, "Initial batch renders 60 items");
    assert.ok(moreBtn && moreBtn.textContent.includes("1"), "Load more button indicates remaining 1 photo");
    moreBtn.click();
    assert.equal(grid.children.length, 61, "Clicking load more appends the 61st photo");
    closePhotoStackGallery({ restoreFocus: true });
    assert.equal(focusRestored, true, "Closing photo stack gallery restores opener focus");
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

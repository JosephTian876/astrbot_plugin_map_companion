/**
 * Wave 10 Map Companion WebUI Fixes Verification Suite:
 * 1. Content-hashed entrypoint query (?v=<ver>-<hash8>) in bundle-manifest.json & index.html
 * 2. Courtyard theme clean warm paper (--mc-paper-pattern: none; 0 63px shade split & 0 stripes)
 * 3. Lazy chunk resilience (handleLazyChunkError): 1 guarded _cb reload per 60s + crisp retry card + view activation
 * 4. No orphan #indoor-last-dream-card when #indoor-renderer-root has no rendered floorplan
 * 5. Zero-overlap Scene stage & museum-grade mobile Indoor header/SVG/sheet invariants
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");
const DIST_DIR = path.join(PAGE_DIR, "dist");

const readText = (p) => fs.readFileSync(p, "utf8");
const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

function createFakeEl(id = "") {
  const cls = new Set();
  const attrs = new Map();
  const listeners = new Map();
  const el = {
    id,
    hidden: false,
    inert: false,
    dataset: {},
    children: [],
    innerHTML: "",
    className: "",
    classList: {
      add: (...c) => c.forEach((x) => cls.add(x)),
      remove: (...c) => c.forEach((x) => cls.delete(x)),
      toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), Boolean(f))),
      contains: (c) => cls.has(c),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) ?? null,
    hasAttribute: (k) => attrs.has(k),
    removeAttribute: (k) => attrs.delete(k),
    addEventListener: (ev, fn) => {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    appendChild: (c) => { el.children.push(c); return c; },
    replaceChildren: (...cs) => { el.children = [...cs]; },
    querySelector: (sel) => {
      if (sel === "[data-chunk-retry]") return el.children.find((c) => c?.dataset?.chunkRetry) || null;
      if (sel === "#indoor-renderer-root") return el.children.find((c) => c?.id === "indoor-renderer-root") || null;
      if (sel === "#indoor-last-dream-card") return el.children.find((c) => c?.id === "indoor-last-dream-card") || null;
      if (sel === ".mc-indoor-stage-card, svg") return el.children.find((c) => c?.classList?.contains?.("mc-indoor-stage-card") || c?.tagName === "svg") || null;
      return null;
    },
    remove: () => {},
  };
  return el;
}

test("W10 [1]: Build stamps ?v=<ver>-<bootHash8> onto dist/boot.js & dist/app.css in index.html & manifest", () => {
  const manifest = JSON.parse(readText(path.join(DIST_DIR, "bundle-manifest.json")));
  assert.match(manifest.build_hash, /^[0-9a-f]{8}$/);
  assert.equal(manifest.entry_version_tag, `${manifest.asset_version}-${manifest.build_hash}`);
  assert.ok(manifest.boot_shell_gzip_bytes <= 61440, `boot_shell_gzip_bytes=${manifest.boot_shell_gzip_bytes}`);
  assert.ok(manifest.cold_start_request_count <= 8, `cold_start_request_count=${manifest.cold_start_request_count}`);

  const html = readText(path.join(PAGE_DIR, "index.html"));
  assert.ok(html.includes(`./dist/app.css?v=${manifest.entry_version_tag}`), "index.html app.css must carry build hash");
  assert.ok(html.includes(`./dist/boot.js?v=${manifest.entry_version_tag}`), "index.html boot.js must carry build hash");
});

test("W10 [2]: courtyard theme uses clean --mc-paper-pattern: none (0 vertical stripes & 0 63px shade split)", () => {
  const tokensCss = readText(path.join(STYLES_DIR, "tokens.css"));
  const m = tokensCss.match(/:root\[data-map-theme="courtyard"\][\s\S]*?\n\}/);
  assert.ok(m, "courtyard theme block missing");
  assert.match(m[0], /--mc-paper-pattern:\s*none;/);
  assert.equal(m[0].includes("63px"), false, "courtyard must NOT contain broken 63px linear-gradient");
});

test("W10 [3]: handleLazyChunkError guards cache-busting reload (1 per 60s) & activates target view with retry card", async () => {
  const mod = await importJs("lazy-chunk-recovery.js");
  assert.equal(mod.isDynamicChunkLoadError(new TypeError("Failed to fetch dynamically imported module: http://host/dist/chunks/x.js")), true);
  assert.equal(mod.isDynamicChunkLoadError(Object.assign(new Error("HTTP 404"), { name: "ChunkLoadError" })), true);
  assert.equal(mod.isDynamicChunkLoadError(new Error("regular validation error")), false);

  const storageMap = new Map();
  const fakeStorage = {
    getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => storageMap.set(k, String(v)),
  };
  const replaced = [];
  const fakeWin = {
    location: {
      href: "http://127.0.0.1:18768/?embed=android&theme=courtyard",
      search: "?embed=android&theme=courtyard",
      replace: (u) => replaced.push(u),
    },
  };

  // First chunk error triggers ONE guarded reload with _cb= nonce
  const r1 = mod.handleLazyChunkError(new TypeError("Failed to fetch dynamically imported module"), "scene", {
    win: fakeWin,
    storage: fakeStorage,
    nowMs: 1_700_000_000_000,
  });
  assert.equal(r1.reloaded, true);
  assert.equal(replaced.length, 1);
  assert.ok(replaced[0].includes("_cb=1700000000000"));
  assert.ok(replaced[0].includes("embed=android"));

  // Second failure within 60s does NOT loop; activates #view-scene & mounts warm retry card while preserving data-lazy-view
  const viewMap = createFakeEl("view-map");
  viewMap.classList.add("is-active");
  const viewScene = createFakeEl("view-scene");
  viewScene.setAttribute("data-lazy-view", "scene");
  const viewIndoor = createFakeEl("view-indoor");
  const mobileSheet = createFakeEl("mobile-sheet");
  const nodes = { "view-map": viewMap, "view-scene": viewScene, "view-indoor": viewIndoor, "mobile-sheet": mobileSheet };
  const fakeDoc = {
    getElementById: (id) => nodes[id] || null,
    createElement: (tag) => {
      const n = createFakeEl();
      n.tagName = tag;
      return n;
    },
  };
  const r2 = mod.handleLazyChunkError(new TypeError("Failed to fetch dynamically imported module"), "scene", {
    win: fakeWin,
    storage: fakeStorage,
    doc: fakeDoc,
    nowMs: 1_700_000_010_000,
  });
  assert.equal(r2.reloaded, false);
  assert.equal(r2.shownFallback, "card");
  assert.equal(replaced.length, 1, "Must NOT loop reloads within 60s");
  assert.equal(viewScene.classList.contains("is-active"), true, "#view-scene must be activated even with data-lazy-view");
  assert.equal(viewMap.classList.contains("is-active"), false);
  assert.equal(mobileSheet.classList.contains("is-hidden"), true);
  assert.equal(viewScene.hasAttribute("data-lazy-view"), true, "data-lazy-view must stay intact for later hydration");
  assert.ok(viewScene.children[0]?.innerHTML?.includes("页面资源已更新，点此刷新加载"));
});

test("W10 [4]: #indoor-last-dream-card NEVER mounts orphaned when #indoor-renderer-root lacks a rendered floorplan", async () => {
  const { renderLastDreamCard } = await importJs("ecosystem-bridge.js");
  const prevDoc = globalThis.document;
  const stageBody = createFakeEl("indoor-stage-body");
  const indoorRoot = createFakeEl("indoor-renderer-root");
  stageBody.appendChild(indoorRoot);
  globalThis.document = {
    createElement: (tag) => {
      const n = createFakeEl();
      n.tagName = tag;
      return n;
    },
    getElementById: (id) => (id === "indoor-last-dream-card" ? stageBody.children.find((c) => c.id === id) || null : null),
  };
  const dreamState = {
    scope: "private",
    activeView: "indoor",
    inspectedRoomId: "bedroom",
    scene_snapshot: {
      last_dream: { title: "冬夜琴声", summary: "在壁炉旁听完最后一段奏鸣曲。", mood: "温柔", date: "2026-12-24" },
    },
  };
  const space = { space_id: "sp_apt", rooms: [{ room_id: "bedroom", room_type: "bedroom", name: "卧室" }] };
  try {
    // Empty #indoor-renderer-root (simulating failed indoor chunk) -> dream card MUST NOT mount
    const blocked = renderLastDreamCard(stageBody, dreamState, { activeSpace: space });
    assert.equal(blocked, null, "Must not mount orphan dream card on empty indoor container");
    assert.equal(stageBody.children.some((c) => c.id === "indoor-last-dream-card"), false);

    // Once floorplan mounts inside #indoor-renderer-root -> dream card renders cleanly
    const floorCard = createFakeEl();
    floorCard.classList.add("mc-indoor-stage-card");
    indoorRoot.appendChild(floorCard);
    const mounted = renderLastDreamCard(stageBody, dreamState, { activeSpace: space });
    assert.ok(mounted && !mounted.hidden, "Dream card must mount once floorplan is rendered");
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test("W10 [5]: Scene zero-overlap & mobile Indoor museum-grade CSS/JS invariants (0 #hex, 0 raw px radius)", () => {
  const markup = readText(path.join(JS_DIR, "lazy-views-markup.js"));
  const topbarSlice = markup.slice(markup.indexOf("mc-scene-topbar"), markup.indexOf("mc-scene-arc-ribbon-bar"));
  assert.equal(topbarSlice.includes("scene-auto-art-status-pill"), false, "#scene-auto-art-status-pill must be moved OUT of .mc-scene-topbar");
  assert.equal(topbarSlice.includes("scene-story-arc-pill"), false, "#scene-story-arc-pill must be moved OUT of .mc-scene-place-pill");
  assert.ok(markup.includes('id=\\"scene-auto-art-status-pill\\"'), "#scene-auto-art-status-pill must live inside Custom Art sheet");

  const sceneCss = readText(path.join(STYLES_DIR, "scene-stage.css"));
  assert.match(sceneCss, /\.mc-scene-character-layer\s*\{[^}]*justify-content:\s*safe center;/s);
  assert.match(sceneCss, /\.mc-scene-place-pill\s*\{[^}]*overflow:\s*hidden;/s);

  const mobileCss = readText(path.join(CSS_DIR, "mobile-responsive.css"));
  const cleanMob = mobileCss.replace(/\/\*[\s\S]*?\*\//g, "");
  assert.deepEqual(cleanMob.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "mobile-responsive.css must have 0 #hex");
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+#view-scene\s+\.mc-scene-character-layer[^}]*justify-content:\s*safe center;/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+#indoor-mode-header[^}]*height:\s*48px;/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+#btn-indoor-return-cottage/);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-indoor-svg-box[^}]*background:\s*var\(--mc-fp-paper\);/s);
  assert.match(mobileCss, /grid-template-columns:\s*minmax\(0,\s*1\.45fr\)\s*minmax\(0,\s*1fr\);/);

  const indoorJs = readText(path.join(JS_DIR, "indoor-svg-renderer.js"));
  assert.equal(indoorJs.includes("mc-fp-botanical"), false, "Clipped botanicalCorner glyph must be removed");
  assert.ok(indoorJs.includes('class="mc-fp-caption-left" x="24"'), "mc-fp-caption-left must align cleanly to x=24");
  assert.ok(indoorJs.includes("mc-indoor-status-pill") && indoorJs.includes("mc-indoor-status-dot"));

  const mobUxJs = readText(path.join(JS_DIR, "mobile-ux-controller.js"));
  assert.ok(mobUxJs.includes("fitBtn.hidden = isIdentity"), "[↺ 居中] must hide at 1x identity transform");
  assert.ok(mobUxJs.includes('"↺ 居中"'));
});

test("W10 [6]: ArtJobTracker NEVER emits fake success toast on stripped art_job_updated SSE & always fetches /api/art/jobs/{id}", async (t) => {
  const { ArtJobTracker } = await importJs("art-job-tracker.js");
  const { store } = await importJs("state-store.js");
  const { apiClient } = await importJs("api-client.js");

  store.applyBootstrap({
    world: { world_id: "w_sse", role_id: "r_sse", mode: "real" },
    places: [{ place_id: "p_sse", name: "维也纳客厅" }],
    scene_snapshot: { place_id: "p_sse", place_name: "维也纳客厅" },
    scene_art: { has_art: false },
  });

  const toasts = [];
  const app = {
    ui: { toast: (msg, level = "info") => toasts.push({ msg, level }) },
    _refreshSceneSnapshot: async () => {},
    _mergePhotoPins: () => {},
    travelAlbum: { loadEntries: () => {} },
  };
  const tracker = new ArtJobTracker(app);
  const fetchedIds = [];
  const jobResponses = new Map([
    [
      "job_failed_1",
      {
        job: {
          job_id: "job_failed_1",
          kind: "scene_art",
          status: "failed",
          role_id: "r_sse",
          world_id: "w_sse",
          place_id: "p_sse",
          error: "当前未检测到已启用的生图后端",
          result: {},
        },
      },
    ],
    [
      "job_no_art_2",
      {
        job: {
          job_id: "job_no_art_2",
          kind: "scene_art",
          status: "completed",
          role_id: "r_sse",
          world_id: "w_sse",
          place_id: "p_sse",
          result: { scene_art: { has_art: false } },
        },
      },
    ],
    [
      "job_ok_3",
      {
        job: {
          job_id: "job_ok_3",
          kind: "scene_art",
          status: "completed",
          role_id: "r_sse",
          world_id: "w_sse",
          place_id: "p_sse",
          result: {
            scene_art: {
              has_art: true,
              art_key: "art_live_ok",
              cache_key: "sc_live_ok",
              image_url: "./api/scene/art/art_live_ok?v=abc",
            },
          },
        },
      },
    ],
  ]);

  t.mock.method(apiClient, "getArtJob", async (id) => {
    fetchedIds.push(id);
    return jobResponses.get(id) || { job: null };
  });

  try {
    // 1) Stripped SSE with action="running" (missing status & kind) -> stays in-flight, NEVER finalizes or toasts!
    tracker.handleWsJobEvent({ job_id: "job_run_0", action: "running", role_id: "r_sse", world_id: "w_sse" });
    assert.equal(tracker._activeJobs.has("job_run_0"), true);
    assert.equal(toasts.length, 0, "Running stripped SSE must NEVER emit any toast");

    // 2) Direct _finalizeJob with missing/running status or unknown kind -> strictly ignored!
    await tracker._finalizeJob({ job_id: "job_undef", action: "running", role_id: "r_sse", world_id: "w_sse" });
    await tracker._finalizeJob({ job_id: "job_unknown_kind", status: "completed", role_id: "r_sse", world_id: "w_sse" });
    assert.equal(toasts.length, 0, "Undefined status or unknown kind must NEVER fall through into backdrop success toast");

    // 3) Stripped SSE with action="failed" (missing status/kind/error) -> queries authoritative /api/art/jobs/{id} & shows honest warn toast!
    tracker.handleWsJobEvent({ job_id: "job_failed_1", action: "failed", role_id: "r_sse", world_id: "w_sse" });
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(fetchedIds.includes("job_failed_1"), "Must call queryJob() for stripped failed SSE");
    assert.equal(toasts.length, 1);
    assert.equal(toasts[0].level, "warn");
    assert.ok(toasts[0].msg.includes("生图后端"), `Expected honest error toast, got: ${toasts[0].msg}`);
    assert.equal(toasts[0].msg.includes("绘制完成"), false);
    assert.equal(toasts[0].msg.includes("精绘底图"), false);

    // 4) Completed scene_art without actual rendered art -> honest retry warning toast (NEVER fake success!)
    tracker.handleWsJobEvent({ job_id: "job_no_art_2", kind: "scene_art", status: "completed", action: "completed", role_id: "r_sse", world_id: "w_sse" });
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(fetchedIds.includes("job_no_art_2"));
    assert.equal(toasts.length, 2);
    assert.equal(toasts[1].level, "warn");
    assert.equal(toasts[1].msg.includes("已绘制完成"), false);

    // 5) Completed scene_art WITH real image -> applies scene_art and emits honest success toast!
    tracker.handleWsJobEvent({ job_id: "job_ok_3", kind: "scene_art", status: "completed", action: "completed", role_id: "r_sse", world_id: "w_sse" });
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(fetchedIds.includes("job_ok_3"));
    assert.equal(toasts.length, 3);
    assert.ok(toasts[2].msg.includes("此刻实景画作已绘制完成"), `Expected scene art completion toast, got: ${toasts[2].msg}`);
    assert.equal(store.state.scene_art?.has_art, true);
  } finally {
    tracker.destroy();
  }
});

test("W10 [7]: Stripped photo_pinned / photo_pin_updated SSE triggers silent refreshState & scene toast clears #scene-arc-ribbon-bar", async () => {
  const { routeSseEventToApp } = await importJs("sse-sync-client.js");
  const { store } = await importJs("state-store.js");

  store.applyBootstrap({
    world: { world_id: "w_pin", role_id: "r_pin", mode: "real" },
    places: [{ place_id: "p_pin", name: "花园" }],
    scene_snapshot: { place_id: "p_pin", place_name: "花园" },
  });

  let refreshCount = 0;
  let mergedCount = 0;
  const app = {
    refreshState: async () => { refreshCount += 1; },
    _mergePhotoPins: () => { mergedCount += 1; },
    photoWall: { isOpen: false, render: () => {} },
  };

  // Stripped photo_pinned notice (lacking thumb_ref & data_url) -> refreshes state live!
  routeSseEventToApp(app, store, {
    type: "photo_pinned",
    data: { pin_id: "pin_1", role_id: "r_pin", world_id: "w_pin", action: "photo_pinned" },
  });
  assert.equal(refreshCount, 1);
  assert.equal(mergedCount, 0);

  // Stripped photo_pin_updated notice (lacking thumb_ref, data_url & caption) -> refreshes state live!
  routeSseEventToApp(app, store, {
    type: "photo_pin_updated",
    data: { pin_id: "pin_1", role_id: "r_pin", world_id: "w_pin", action: "photo_pin_updated" },
  });
  assert.equal(refreshCount, 2);

  // Full photo_pinned payload merges directly without redundant refresh
  routeSseEventToApp(app, store, {
    type: "photo_pinned",
    data: { pin: { pin_id: "pin_2", thumb_ref: "./api/photos/image/ph_2", role_id: "r_pin", world_id: "w_pin" } },
  });
  assert.equal(refreshCount, 2);
  assert.equal(mergedCount, 1);

  // Toast clearance CSS rule above #scene-arc-ribbon-bar verified (0 #hex)
  const mobileCss = readText(path.join(CSS_DIR, "mobile-responsive.css"));
  assert.match(
    mobileCss,
    /:root\.mc-mobile-ui\[data-active-view="scene"\]:has\(#scene-arc-ribbon-bar:not\(\[hidden\]\)\)\s+\.mc-toast-stack\s*\{[^}]*top:\s*calc\(var\(--mc-m-topbar-h,\s*52px\)\s*\+\s*88px\s*\+\s*env\(safe-area-inset-top,\s*0px\)\);/s
  );
  assert.match(
    mobileCss,
    /:root\[data-embed="android"\]\[data-active-view="scene"\]:has\(#scene-arc-ribbon-bar:not\(\[hidden\]\)\)\s+\.mc-toast-stack\s*\{[^}]*top:\s*calc\(88px\s*\+\s*env\(safe-area-inset-top,\s*0px\)\);/s
  );
});

test("W10 [8]: Queued art-job toast is dismissed immediately inside _finalizeJob so contradictory white+amber toasts NEVER stack", async (t) => {
  const { UiPanels } = await importJs("ui-panels.js");
  const { ArtJobTracker, ART_JOB_QUEUED_TOAST_KEY } = await importJs("art-job-tracker.js");
  const { generateSceneArt } = await importJs("app-actions.js");
  const { store } = await importJs("state-store.js");
  const { apiClient } = await importJs("api-client.js");

  assert.equal(ART_JOB_QUEUED_TOAST_KEY, "art-job-queued");

  // Lightweight live #toast-stack DOM stub tracking real parent-child membership
  const stack = {
    id: "toast-stack",
    children: [],
    get firstElementChild() { return this.children[0] || null; },
    appendChild(node) {
      node._parent = this;
      node.isConnected = true;
      this.children.push(node);
      return node;
    },
    removeChild(node) {
      const idx = this.children.indexOf(node);
      if (idx >= 0) this.children.splice(idx, 1);
      node.isConnected = false;
      node._parent = null;
    },
  };
  const prevDoc = globalThis.document;
  globalThis.document = {
    documentElement: { dataset: {}, style: { setProperty() {} } },
    body: { dataset: {}, classList: { toggle() {}, add() {}, remove() {} } },
    getElementById: (id) => (id === "toast-stack" ? stack : null),
    createElement: (tag) => {
      const node = {
        tagName: tag,
        className: "",
        dataset: {},
        textContent: "",
        style: {},
        isConnected: false,
        _parent: null,
        classList: { remove() {}, add() {} },
        remove() { this._parent?.removeChild(this); },
      };
      return node;
    },
  };

  store.applyBootstrap({
    world: { world_id: "w_toast", role_id: "r_toast", mode: "real" },
    places: [{ place_id: "p_toast", name: "维也纳公寓" }],
    scene_snapshot: { place_id: "p_toast", place_name: "维也纳公寓" },
    scene_art: { has_art: false },
  });

  const ui = {
    _toastRecords: new Map(),
    toast: UiPanels.prototype.toast,
    dismissToast: UiPanels.prototype.dismissToast,
    _dismissToast: UiPanels.prototype._dismissToast,
  };
  const app = {
    ui,
    ensureCustomSceneArt: async () => {},
    _refreshSceneSnapshot: async () => {},
    _mergePhotoPins: () => {},
    travelAlbum: { loadEntries: () => {} },
  };
  const tracker = new ArtJobTracker(app);
  app.artJobTracker = tracker;

  t.mock.method(apiClient, "generateSceneArt", async () => ({
    ok: true,
    async: true,
    job: { job_id: "job_stack_fail_1", kind: "scene_art", status: "running", role_id: "r_toast", world_id: "w_toast", place_id: "p_toast" },
    message: "已转入后台绘制，切换插件或刷新页面也不会丢失结果。",
  }));

  try {
    // 1) Submitting scene_art displays the tagged in-flight white toast
    const ok = await generateSceneArt(app, { force: true });
    assert.equal(ok, true);
    assert.equal(stack.children.length, 1);
    assert.equal(stack.children[0].dataset.toastKey, "art-job-queued");
    assert.ok(stack.children[0].textContent.includes("已转入后台绘制"));

    // 2) Job fails shortly after -> _finalizeJob MUST dismiss queued toast immediately BEFORE showing amber warn toast!
    await tracker._finalizeJob({
      job_id: "job_stack_fail_1",
      kind: "scene_art",
      status: "failed",
      role_id: "r_toast",
      world_id: "w_toast",
      place_id: "p_toast",
      error: "场景画作绘制未能完成：生图服务暂时未返回确认结果，请稍后重试或检查陪伴插件中的生图线路状态。",
      result: { code: "image_generation_failed", reason: "backend_result_unconfirmed" },
    });
    assert.equal(stack.children.length, 1, "Queued white toast MUST be dismissed so white+amber toasts NEVER stack");
    assert.ok(stack.children[0].className.includes("is-warn"));
    assert.ok(stack.children[0].textContent.includes("未能完成"));
    assert.equal(stack.children.some((n) => n.dataset.toastKey === "art-job-queued"), false);

    // Clear stack before testing completed scene_art & backdrop_indoor
    for (const c of [...stack.children]) c.remove();
    ui._toastRecords.clear();

    // 3) Completed scene_art ALSO dismisses queued toast immediately
    ui.toast("已转入后台绘制，切换插件或刷新页面也不会丢失结果。", "info", 3400, { key: "art-job-queued" });
    assert.equal(stack.children.length, 1);
    await tracker._finalizeJob({
      job_id: "job_stack_ok_2",
      kind: "scene_art",
      status: "completed",
      role_id: "r_toast",
      world_id: "w_toast",
      place_id: "p_toast",
      result: {
        scene_art: { has_art: true, art_key: "art_done_2", cache_key: "sc_done_2", image_url: "./api/scene/art/art_done_2?v=1" },
      },
    });
    assert.equal(stack.children.length, 1, "Completed scene_art must replace queued toast, not stack two");
    assert.equal(stack.children.some((n) => n.dataset.toastKey === "art-job-queued"), false);
    assert.ok(stack.children[0].textContent.includes("此刻实景画作已绘制完成"));

    // 4) Sibling backdrop queued toasts (map-art-studio.js) carry the exact same dismiss key & backdrop finalize dismisses it
    const studioSrc = readText(path.join(JS_DIR, "map-art-studio.js"));
    const keyHits = studioSrc.match(/key:\s*"art-job-queued"/g) || [];
    assert.equal(keyHits.length, 2, "Both backdrop generate & mask-edit queued toasts in map-art-studio.js must tag key: 'art-job-queued'");

    for (const c of [...stack.children]) c.remove();
    for (const rec of ui._toastRecords.values()) clearTimeout(rec.timer);
    ui._toastRecords.clear();
    t.mock.method(apiClient, "bootstrap", async () => null);
    ui.toast("✨ 已转入后台精绘底图，切换插件也不会中断！", "info", 3400, { key: "art-job-queued" });
    assert.equal(stack.children.length, 1);
    await tracker._finalizeJob({
      job_id: "job_backdrop_done_3",
      kind: "backdrop_indoor",
      status: "completed",
      role_id: "r_toast",
      world_id: "w_toast",
      result: { message: "✨ AI 精绘底图已生成并缓存在本地！" },
    });
    assert.equal(stack.children.length, 1);
    assert.equal(stack.children.some((n) => n.dataset.toastKey === "art-job-queued"), false);
    assert.ok(stack.children[0].textContent.includes("AI 精绘底图已生成"));
  } finally {
    for (const rec of ui._toastRecords.values()) clearTimeout(rec.timer);
    ui._toastRecords.clear();
    tracker.destroy();
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

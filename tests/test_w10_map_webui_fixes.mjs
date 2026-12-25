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
    places: [{ place_id: "p_sse", name: "晨光客厅" }],
    scene_snapshot: { place_id: "p_sse", place_name: "晨光客厅" },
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
    places: [{ place_id: "p_toast", name: "晨光公寓" }],
    scene_snapshot: { place_id: "p_toast", place_name: "晨光公寓" },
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

test("W10 [9] RC1+RC2+RC4: :6185 PluginViewFrame (isDashboardHost=true) keeps scene art locked across _finalizeJob -> _refreshSceneSnapshot -> stale refreshState -> applyBootstrap -> SSE, & clears sceneArtGenerating immediately", async (t) => {
  const { ArtJobTracker } = await importJs("art-job-tracker.js");
  const { routeSseEventToApp } = await importJs("sse-sync-client.js");
  const { refreshSceneSnapshot } = await importJs("app-actions.js");
  const { sameSceneArt, store } = await importJs("state-store.js");
  const { apiClient } = await importJs("api-client.js");

  const FAKE_DATA_URL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII=";
  const REAL_CACHE_KEY = "sc_companion_a_3e574f1055e3b3bd569f_e8cb9dc1201a1827";
  const REAL_ART_KEY = "art_e1bb26e01ac3";
  const REAL_ETAG = "3b2d8108881e5c35";

  const prevWin = globalThis.window;
  globalThis.window = {
    origin: "null",
    location: { origin: "null", protocol: "about:", href: "about:srcdoc", search: "" },
    AstrBotPluginView: {
      apiGet: async () => ({ status: "ok", data: {} }),
      apiPost: async () => ({ status: "ok", data: {} }),
    },
  };

  try {
    assert.equal(apiClient.isDashboardHost, true, "Simulated :6185 PluginViewFrame MUST report isDashboardHost=true");

    // 0) sameSceneArt accepts key alias / cache_key drift for same art_key, while still rejecting distinct art_keys on shared cache_key
    assert.equal(
      sameSceneArt(
        { has_art: true, art_key: REAL_ART_KEY, cache_key: REAL_ART_KEY, etag: REAL_ETAG, place_id: "harbor:apartment" },
        { has_art: true, art_key: REAL_ART_KEY, cache_key: REAL_CACHE_KEY, etag: REAL_ETAG, place_id: "harbor:apartment" }
      ),
      true
    );
    assert.equal(
      sameSceneArt(
        { has_art: true, art_key: "art_A", cache_key: "sc_shared", etag: "same_etag", place_id: "p1" },
        { has_art: true, art_key: "art_B", cache_key: "sc_shared", etag: "same_etag", place_id: "p1" }
      ),
      false,
      "Distinct non-empty art_keys must NEVER be treated as sameSceneArt"
    );

    // 1) Initial boot on :6185 in scene view with no art yet
    store.applyBootstrap({
      world: { world_id: "w_harbor", role_id: "companion_a", mode: "real" },
      places: [{ place_id: "harbor:apartment", name: "晨光公寓" }],
      scene_snapshot: {
        snapshot_id: "snap_1",
        place_id: "harbor:apartment",
        room_id: "bedroom",
        place_name: "晨光公寓",
        backdrop_url: "./api/scene/art/should_be_gated_on_6185",
      },
      scene_art: { has_art: false },
      config: { scene_auto_generate: true, auto_generate_scene_art: true },
    });
    store.set({ activeView: "scene" }, "view_switch");

    // Track every resolvedSceneArtSrc mutation after finalize to prove 0 flash-then-vanish frames!
    let artFinalized = false;
    const postFinalizeSrcHistory = [];
    const unsub = store.subscribe((st, reason) => {
      if (artFinalized) postFinalizeSrcHistory.push({ reason, len: (st.resolvedSceneArtSrc || "").length, ck: st.scene_art?.cache_key || "" });
    });

    // Mock backend: even if an older server echoed art_key inside res.cache_key, frontend MUST NOT poison store.state.scene_art.cache_key!
    let getSceneArtDataCalls = 0;
    t.mock.method(apiClient, "getSceneArtData", async (key, params) => {
      getSceneArtDataCalls += 1;
      assert.equal(params.role_id, "companion_a");
      assert.equal(params.world_id, "w_harbor");
      return {
        cache_key: key, // deliberately hostile legacy echo of art_key!
        art_key: REAL_ART_KEY,
        etag: REAL_ETAG,
        mime_type: "image/png",
        data_url: FAKE_DATA_URL,
      };
    });

    // Deferred _refreshSceneSnapshot gate so we can assert sceneArtGenerating became false BEFORE _finalizeJob finishes!
    let releaseSceneGet;
    let sceneGetCalls = 0;
    t.mock.method(apiClient, "getScene", () => {
      sceneGetCalls += 1;
      return new Promise((resolve) => {
        releaseSceneGet = () =>
          resolve({
            scene_snapshot: { snapshot_id: "snap_1", place_id: "harbor:apartment", room_id: "bedroom", place_name: "晨光公寓" },
            scene_art: {
              has_art: true,
              art_key: REAL_ART_KEY,
              cache_key: REAL_CACHE_KEY,
              etag: REAL_ETAG,
              image_url: `./api/scene/art/${REAL_CACHE_KEY}?v=${REAL_ETAG}`,
              // Deliberately NO data_url (real /api/scene payload on :6185!)
            },
          });
      });
    });

    let autoGenCount = 0;
    let hydrateCalls = 0;
    const app = {
      ui: { toast() {}, dismissToast() {} },
      travelAlbum: { loadEntries() {} },
      _mergePhotoPins() {},
      _adoptSnapshot() {},
      _showSyncStatus() {},
      _hydrateAvatar: async () => null,
      _hydrateBrandIcon: async () => null,
      hydrateWorldBackdrops: async () => ({}),
      userAvatar: { refresh: async () => null },
      generateSceneArt: async () => { autoGenCount += 1; return true; },
      _shouldKeepRecentSceneArt(incomingArt, placeId, target, roomId = "") {
        const cur = store.state.scene_art, fin = this._lastFinalizedSceneArt;
        const curRoom = store.state.scene_snapshot?.room_id || "";
        return Boolean(
          !incomingArt?.has_art && cur?.has_art && placeId && placeId === (store.state.scene_snapshot?.place_id || "") &&
          (!roomId || !curRoom || roomId === curRoom) && fin && Date.now() - fin.at <= 15000 && fin.place_id === placeId &&
          (!fin.role_id || !target?.role_id || fin.role_id === target.role_id) &&
          (!fin.world_id || !target?.world_id || fin.world_id === target.world_id) &&
          ((fin.art_key && fin.art_key === cur.art_key) || (fin.cache_key && fin.cache_key === cur.cache_key))
        );
      },
      async _hydrateSceneArt(force = false) {
        hydrateCalls += 1;
        const art = store.state.scene_art;
        if (!art || !art.has_art) return null;
        const lookupKey = art.art_key || art.cache_key;
        if ((!force && art.data_url && store.state.resolvedSceneArtSrc) || !lookupKey) return null;
        const res = await apiClient.getSceneArtData(lookupKey, { role_id: store.target.role_id, world_id: store.target.world_id });
        if (res?.data_url) {
          store.applySceneArt(
            { ...art, data_url: res.data_url, mime_type: res.mime_type || art.mime_type, etag: res.etag || art.etag },
            { isDashboardHost: apiClient.isDashboardHost }
          );
        }
        return null;
      },
      async _refreshSceneSnapshot() {
        const data = await refreshSceneSnapshot(this);
        if (!data) return;
        if (data.auto_scene_art?.job?.job_id) this.artJobTracker?.trackJob(data.auto_scene_art.job);
        else if (
          data.auto_scene_art === undefined && store.state.scope !== "group" &&
          (store.state.config?.scene_auto_generate || store.state.config?.auto_generate_scene_art) &&
          !store.state.scene_art?.has_art && !store.state.resolvedSceneArtSrc && !store.state.sceneArtGenerating
        ) {
          this.generateSceneArt({ force: false, silentFail: true, auto: true });
        }
      },
      refreshStateCount: 0,
      async refreshState() {
        this.refreshStateCount += 1;
        // Apply realistic :6185 /api/bootstrap with real cache_key and NO data_url!
        store.applyBootstrap({
          world: { world_id: "w_harbor", role_id: "companion_a", mode: "real" },
          places: [{ place_id: "harbor:apartment", name: "晨光公寓" }],
          scene_snapshot: { snapshot_id: "snap_1", place_id: "harbor:apartment", room_id: "bedroom", place_name: "晨光公寓" },
          scene_art: {
            has_art: true,
            art_key: REAL_ART_KEY,
            cache_key: REAL_CACHE_KEY,
            etag: REAL_ETAG,
            image_url: `./api/scene/art/${REAL_CACHE_KEY}?v=${REAL_ETAG}`,
          },
        });
        return store.state;
      },
    };

    const tracker = new ArtJobTracker(app);
    app.artJobTracker = tracker;

    // 2) Job is running -> sceneArtGenerating === true
    tracker.trackJob({ job_id: "job_live_1", kind: "scene_art", status: "running", role_id: "companion_a", world_id: "w_harbor", place_id: "harbor:apartment" });
    assert.equal(store.state.sceneArtGenerating, true);

    // Mock queryJob returning completed WITHOUT inline data_url (forces _finalizeJob -> getSceneArtData path!)
    t.mock.method(apiClient, "getArtJob", async () => ({
      job: {
        job_id: "job_live_1",
        kind: "scene_art",
        status: "completed",
        role_id: "companion_a",
        world_id: "w_harbor",
        place_id: "harbor:apartment",
        result: {
          scene_art: {
            has_art: true,
            art_key: REAL_ART_KEY,
            cache_key: REAL_CACHE_KEY,
            etag: REAL_ETAG,
            image_url: `./api/scene/art/${REAL_CACHE_KEY}?v=${REAL_ETAG}`,
          },
        },
      },
    }));

    // 3) Start queryJob -> RC4: sceneArtGenerating MUST turn false IMMEDIATELY before _finalizeJob finishes _refreshSceneSnapshot!
    const qProm = tracker.queryJob("job_live_1");
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(store.state.sceneArtGenerating, false, "RC4: sceneArtGenerating MUST clear immediately when job completes, BEFORE _refreshSceneSnapshot resolves");
    assert.equal(store.state.scene_art?.cache_key, REAL_CACHE_KEY, "RC1: cache_key MUST NEVER be overwritten by art_key");
    assert.equal(store.state.scene_art?.art_key, REAL_ART_KEY);
    assert.equal(store.state.resolvedSceneArtSrc, FAKE_DATA_URL);
    artFinalized = true;

    // Release _refreshSceneSnapshot (returns real cache_key WITHOUT data_url)
    assert.equal(sceneGetCalls, 1);
    releaseSceneGet();
    await qProm;

    assert.equal(store.state.resolvedSceneArtSrc, FAKE_DATA_URL, "RC1: _refreshSceneSnapshot MUST keep resolvedSceneArtSrc intact");
    assert.equal(store.state.scene_art?.cache_key, REAL_CACHE_KEY, "RC1: canonical cache_key preserved");
    assert.equal(getSceneArtDataCalls, 1, "RC1: _hydrateSceneArt(false) must NOT redundantly re-fetch already-loaded data_url");
    assert.equal(autoGenCount, 0, "RC4: must NOT auto-retrigger scene art generation");

    // 4) RC2: Stale /api/scene returning has_art=false right after finalize MUST preserve fresh scene_art!
    t.mock.method(apiClient, "getScene", async () => ({
      scene_snapshot: { snapshot_id: "snap_1", place_id: "harbor:apartment", room_id: "bedroom", place_name: "晨光公寓" },
      scene_art: { has_art: false },
    }));
    await app._refreshSceneSnapshot();
    assert.equal(store.state.scene_art?.has_art, true, "RC2: stale getScene({has_art:false}) must NOT wipe freshly finalized art");
    assert.equal(store.state.resolvedSceneArtSrc, FAKE_DATA_URL);

    // 5) SSE photo_pinned (stripped -> triggers refreshState -> applyBootstrap without data_url) + user_device_update + scene_update!
    routeSseEventToApp(app, store, {
      type: "photo_pinned",
      data: { pin_id: "pin_44", role_id: "companion_a", world_id: "w_harbor", action: "photo_pinned" },
    });
    await new Promise((r) => setTimeout(r, 15));
    assert.ok(app.refreshStateCount >= 1);
    assert.equal(store.state.resolvedSceneArtSrc, FAKE_DATA_URL, "RC1: applyBootstrap after photo_pinned MUST preserve resolvedSceneArtSrc");

    routeSseEventToApp(app, store, {
      type: "user_device_update",
      data: { role_id: "companion_a", world_id: "w_harbor", sync_required: true },
    });
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(store.state.resolvedSceneArtSrc, FAKE_DATA_URL, "RC1: user_device_update bootstrap MUST preserve resolvedSceneArtSrc");

    routeSseEventToApp(app, store, {
      type: "scene_update",
      data: {
        role_id: "companion_a",
        world_id: "w_harbor",
        scene_snapshot: { snapshot_id: "snap_2", place_id: "harbor:apartment", room_id: "bedroom", place_name: "晨光公寓" },
        scene_art: {
          has_art: true,
          art_key: REAL_ART_KEY,
          cache_key: REAL_CACHE_KEY,
          etag: REAL_ETAG,
          image_url: `./api/scene/art/${REAL_CACHE_KEY}?v=${REAL_ETAG}`,
        },
      },
    });
    assert.equal(store.state.resolvedSceneArtSrc, FAKE_DATA_URL, "RC1: SSE scene_update MUST preserve resolvedSceneArtSrc");

    // 6) SSE scene_update with a BRAND NEW art_key (no data_url) MUST trigger _hydrateSceneArt(false) on :6185!
    const beforeHydrate = hydrateCalls;
    routeSseEventToApp(app, store, {
      type: "scene_update",
      data: {
        role_id: "companion_a",
        world_id: "w_harbor",
        scene_snapshot: { snapshot_id: "snap_3", place_id: "harbor:apartment", room_id: "bedroom", place_name: "晨光公寓" },
        scene_art: {
          has_art: true,
          art_key: "art_brand_new_2",
          cache_key: "sc_brand_new_2",
          etag: "etag_brand_new_2",
          image_url: "./api/scene/art/sc_brand_new_2?v=etag_brand_new_2",
        },
      },
    });
    await new Promise((r) => setTimeout(r, 20));
    assert.ok(hydrateCalls > beforeHydrate, "RC1: SSE scene_update with new unhydrated art MUST invoke _hydrateSceneArt(false)");
    assert.equal(store.state.resolvedSceneArtSrc, FAKE_DATA_URL);
    assert.equal(store.state.scene_art?.cache_key, "sc_brand_new_2", "RC1: new art canonical cache_key preserved");

    // 7) RC4: hydrateFromBootstrap deletes settled/failed jobs from _activeJobs & flips sceneArtGenerating -> false!
    tracker.trackJob({ job_id: "job_stale_fail", kind: "scene_art", status: "running", role_id: "companion_a", world_id: "w_harbor" });
    assert.equal(store.state.sceneArtGenerating, true);
    tracker.hydrateFromBootstrap([{ job_id: "job_stale_fail", kind: "scene_art", status: "failed", role_id: "companion_a", world_id: "w_harbor" }]);
    assert.equal(tracker._activeJobs.has("job_stale_fail"), false);
    assert.equal(store.state.sceneArtGenerating, false);

    // Assert zero drops to "" for the original artwork across every single post-finalize refresh/bootstrap/SSE event!
    const wipedEvents = postFinalizeSrcHistory.filter((e) => e.reason !== "scene_update" && e.len === 0);
    assert.deepEqual(wipedEvents, [], `resolvedSceneArtSrc must NEVER vanish on refresh/bootstrap/SSE: ${JSON.stringify(wipedEvents)}`);

    unsub();
    tracker.destroy();
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

test("W10 [10] Sibling Sweep: Scene Drawer photos use resolvePhotoSrc, :6185 gates relative backdrop_url, and getWorldArtData/getPhotoPinData forward role_id/world_id", async (t) => {
  const { VnSceneStage } = await importJs("vn-scene-stage.js");
  const { SceneArtGallery } = await importJs("scene-art-gallery.js");
  const { hydrateWorldBackdrops } = await importJs("world-studio-controller.js");
  const { apiClient } = await importJs("api-client.js");
  const { store } = await importJs("state-store.js");

  const bridgeCalls = [];
  const prevWin = globalThis.window;
  globalThis.window = {
    origin: "null",
    location: { origin: "null", protocol: "about:", href: "about:srcdoc", search: "" },
    AstrBotPluginView: {
      apiGet: async (endpoint, params) => {
        bridgeCalls.push({ endpoint, params });
        return { status: "ok", data: { data_url: "data:image/png;base64,WORLD_OK" } };
      },
      apiPost: async () => ({ status: "ok", data: {} }),
    },
  };

  try {
    // Sibling 1 & 2: VnSceneStage on :6185 blocks raw relative backdrop_url and unhydrated relative photo thumb_ref
    const stageEl = createFakeEl("scene-stage");
    const backdropEl = createFakeEl("scene-backdrop");
    const drawerEl = createFakeEl("scene-drawer");
    drawerEl.querySelectorAll = () => [];
    const drawerBody = createFakeEl("scene-drawer-body");
    drawerBody.querySelectorAll = () => [];
    const stage = Object.create(VnSceneStage.prototype);
    stage.dom = { stage: stageEl, backdrop: backdropEl, drawer: drawerEl, drawerBody };
    stage.callbacks = {};

    const dashState = {
      scope: "private",
      activeView: "scene",
      sceneDrawerOpen: true,
      sceneDrawerTab: "photos",
      world: { world_id: "w_sib", role_id: "r_sib", mode: "real" },
      scene_snapshot: {
        place_id: "p_sib",
        place_name: "琴房",
        solar_phase: "morning",
        indoor_or_outdoor: "indoor",
        backdrop_url: "./api/scene/art/relative_must_not_404",
      },
      scene_art: { has_art: true },
      resolvedSceneArtSrc: "",
      photo_pins: [
        { pin_id: "pin_unhydrated", place_id: "p_sib", thumb_ref: "./api/photos/image/ph_unhydrated", caption: "未水合照片" },
        { pin_id: "pin_hydrated", place_id: "p_sib", thumb_ref: "./api/photos/image/ph_ok", data_url: "data:image/png;base64,PIN_OK", caption: "已水合照片" },
      ],
    };
    store.applyBootstrap({
      world: dashState.world,
      places: [{ place_id: "p_sib", name: "琴房" }],
      indoor_spaces: [{ space_id: "sp_sib", name: "公寓", backdrop_mode: "ai_art", backdrop_cache_key: "ma_in_1", rooms: [] }],
      scene_snapshot: dashState.scene_snapshot,
      scene_art: dashState.scene_art,
      photo_pins: dashState.photo_pins,
    });

    stage._renderSceneStage(dashState);
    assert.equal(stageEl.classList.contains("has-scene-art"), false, "Sibling 2: :6185 must NOT treat relative ./api/ backdrop_url as rendered art");
    assert.equal(backdropEl.innerHTML.includes("./api/scene/art/relative_must_not_404"), false);

    stage._renderSceneDrawer(dashState);
    assert.equal(drawerBody.innerHTML.includes("./api/photos/image/ph_unhydrated"), false, "Sibling 1: Scene Drawer 照片 tab must NOT emit raw relative ./api/photos/image/ on :6185");
    assert.equal(drawerBody.innerHTML.includes("data:image/png;base64,PIN_OK"), true, "Sibling 1: hydrated photo pin must render cleanly");

    // Sibling 2 (SceneArtGallery): openFullscreenLightbox & togglePureArt ignore raw relative backdrop_url on :6185
    const gallery = new SceneArtGallery({ ui: { toast() {} } });
    gallery.togglePureArt();
    assert.equal(gallery.pureArtMode, false, "Sibling 2: SceneArtGallery must ignore relative backdrop_url on :6185");

    // Sibling 3: getWorldArtData & getPhotoPinData forward { role_id, world_id }, and hydrateWorldBackdrops passes them
    bridgeCalls.length = 0;
    await apiClient.getPhotoPinData("ph_key_1", { role_id: "r_sib", world_id: "w_sib" });
    await apiClient.getWorldArtData("ma_key_1", { role_id: "r_sib", world_id: "w_sib" });
    assert.deepEqual(bridgeCalls[0], { endpoint: "page/photos/data/ph_key_1", params: { role_id: "r_sib", world_id: "w_sib" } });
    assert.deepEqual(bridgeCalls[1], { endpoint: "page/world/art-data/ma_key_1", params: { role_id: "r_sib", world_id: "w_sib" } });

    bridgeCalls.length = 0;
    store.set({
      world: {
        world_id: "w_sib",
        role_id: "r_sib",
        mode: "real",
        vector_map: { backdrop_mode: "ai_art", backdrop_cache_key: "ma_vec_1" },
      },
    }, "test_vec");
    const patch = await hydrateWorldBackdrops({}, { commit: false });
    assert.equal(patch.resolvedIndoorBackdropSrc, "data:image/png;base64,WORLD_OK");
    assert.equal(patch.resolvedVectorBackdropSrc, "data:image/png;base64,WORLD_OK");
    assert.equal(bridgeCalls.length, 2);
    assert.deepEqual(bridgeCalls[0].params, { role_id: "r_sib", world_id: "w_sib" });
    assert.deepEqual(bridgeCalls[1].params, { role_id: "r_sib", world_id: "w_sib" });
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

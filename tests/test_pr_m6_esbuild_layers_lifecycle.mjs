/**
 * Phase 2 · Map Wave 2 Verification Suite (PR-M6 + User Screenshot Fixes #172):
 * 1. MIT esbuild deterministic ESM code-split bundles & cold-start request budget (<= 10)
 * 2. W3C CSS @layer cascade architecture & >70% !important reduction (<= 48)
 * 3. Pixel-perfect HUD optical grid alignment (--mc-hud-inset / --mc-hud-gap) & attribution bar removal
 * 4. map-fog-of-war-gl.js symmetric WebGL create/delete & idempotent dispose()
 * 5. 50x consecutive world-switch listener & GL handle zero-leak stress test
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";
import { readAllPageMarkupSync } from "./_markup_helper.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");
const DIST_DIR = path.join(PAGE_DIR, "dist");

const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

test("PR-M6 [1]: MIT esbuild deterministic ESM bundles keep cold-start HTTP requests <= 10 & pass node --check", () => {
  assert.equal(fs.existsSync(path.join(REPO_ROOT, "node_modules")), false, "node_modules must NEVER live in repo");
  const manifestPath = path.join(DIST_DIR, "bundle-manifest.json");
  assert.ok(fs.existsSync(manifestPath), "dist/bundle-manifest.json must exist");
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));

  assert.equal(manifest.format, "esm");
  assert.equal(manifest.splitting, true);
  assert.equal(manifest.license, "MIT");
  assert.ok(
    manifest.cold_start_request_count <= 10,
    `Cold-start requests must be <= 10, got ${manifest.cold_start_request_count}`
  );
  assert.ok(manifest.lazy_chunks.length >= 1, "Non-boot panels must remain deferred in lazy chunk(s)");
  assert.ok(fs.existsSync(path.join(PAGE_DIR, manifest.boot_entry)), "dist/boot.js must exist");
  assert.ok(fs.existsSync(path.join(PAGE_DIR, manifest.css_bundle)), "dist/app.css must exist");

  // Verify index.html uses bundled dist/app.css + dist/boot.js + matching preloads (<= 10)
  const metaVer = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8").match(/^version:\s*"?([0-9]+\.[0-9]+\.[0-9]+)"?/m)?.[1];
  const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
  const ver = html.match(/name="mc-asset-version"\s+content="([^"]+)"/)?.[1];
  assert.equal(ver, metaVer);
  const entryVer = manifest.entry_version_tag || ver;
  assert.match(manifest.build_hash || "", /^[0-9a-f]{8}$/, "bundle-manifest.json must record 8-hex build_hash");
  assert.equal(entryVer, `${ver}-${manifest.build_hash}`, "entry_version_tag must be <ver>-<build_hash>");
  assert.ok(html.includes(`./dist/app.css?v=${entryVer}`), `index.html must load dist/app.css?v=${entryVer}`);
  assert.ok(
    html.includes(`<script type="module" src="./dist/boot.js?v=${entryVer}"></script>`),
    `index.html must boot via dist/boot.js?v=${entryVer}`
  );
  const stylesheetLinks = html.match(/<link[^>]+rel="stylesheet"[^>]*>/g) || [];
  assert.ok(stylesheetLinks.length <= 2, `Cold-start stylesheet links must be <= 2, got ${stylesheetLinks.length}`);
  const preloads = [...html.matchAll(/<link[^>]+rel="modulepreload"[^>]+href="([^"]+)"[^>]*>/g)].map((m) => m[1]);
  assert.ok(preloads.length >= 1 && preloads.length <= 4, `Unexpected preload count: ${preloads.length}`);
  for (const href of preloads) {
    const cleanRel = href.replace(/^\.\//, "").replace(/\?.*$/, "");
    assert.ok(fs.existsSync(path.join(PAGE_DIR, cleanRel)), `Preloaded dist file missing: ${href}`);
  }

  // Syntax-check every generated ESM bundle in dist/
  for (const out of manifest.all_js_outputs) {
    const full = path.join(PAGE_DIR, out.file);
    assert.ok(fs.existsSync(full), `Missing output chunk: ${out.file}`);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
  }
});

test("PR-M6 [2]: W3C CSS @layer cascade reduces !important > 70% (<= 48) across source & dist/app.css", () => {
  const tokensCss = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  const entryCss = fs.readFileSync(path.join(STYLES_DIR, "bundle-entry.css"), "utf8");
  const distCss = fs.readFileSync(path.join(DIST_DIR, "app.css"), "utf8");

  const expectedDecl = "@layer reset, tokens, base, hud, themes, overrides;";
  assert.ok(tokensCss.includes(expectedDecl), "tokens.css must declare W3C @layer order");
  assert.ok(entryCss.includes(expectedDecl), "bundle-entry.css must declare W3C @layer order");
  assert.ok(
    distCss.startsWith("@layer reset,tokens,base,hud,themes,overrides;"),
    "dist/app.css must begin with W3C @layer order"
  );

  let sourceImportantCount = 0;
  for (const dir of [STYLES_DIR, CSS_DIR]) {
    for (const file of fs.readdirSync(dir)) {
      if (!file.endsWith(".css")) continue;
      const txt = fs.readFileSync(path.join(dir, file), "utf8");
      const matches = txt.match(/!important\b/g) || [];
      sourceImportantCount += matches.length;
    }
  }
  const distImportantCount = (distCss.match(/!important\b/g) || []).length;
  assert.ok(
    sourceImportantCount <= 48,
    `Source CSS !important must be <= 48 (>70% drop from 165), got ${sourceImportantCount}`
  );
  assert.ok(
    distImportantCount <= 48,
    `dist/app.css !important must be <= 48 (>70% drop from 165), got ${distImportantCount}`
  );
});

test("UX Fixes (#172): Optical HUD grid alignment (--mc-hud-inset / --mc-hud-gap) & floating attribution bar removed", async () => {
  const tokensCss = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  assert.match(tokensCss, /--mc-hud-inset:\s*16px;/);
  assert.match(tokensCss, /--mc-hud-gap:\s*10px;/);
  assert.match(tokensCss, /--mc-hud-stack-gap:\s*8px;/);

  const mvCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  assert.match(mvCss, /\.mc-ge-right-hud\s*\{[\s\S]*?right:\s*var\(--mc-hud-inset\);[\s\S]*?bottom:\s*var\(--mc-hud-inset\);[\s\S]*?gap:\s*var\(--mc-hud-gap\);/);
  assert.match(mvCss, /\.mc-ge-layer-deck\s*\{[\s\S]*?left:\s*var\(--mc-hud-inset\);[\s\S]*?bottom:\s*var\(--mc-hud-inset\);/);
  assert.match(mvCss, /\.mc-ge-topright-stack\s*\{[\s\S]*?right:\s*var\(--mc-hud-inset\);/);
  assert.match(mvCss, /#view-map:has\(#map-layer-world\.has-ge-hud\)\s*\.mc-map-fab-stack\s*\{[\s\S]*?right:\s*var\(--mc-hud-inset\);/);

  // Floating canvas attribution bar disabled in MapLibre init + stripped by helper + hidden in CSS
  const engineSrc = fs.readFileSync(path.join(JS_DIR, "map-engine-manager.js"), "utf8");
  assert.ok(engineSrc.includes("attributionControl: false"), "MapLibre Map must set attributionControl: false");
  assert.equal(engineSrc.includes("attributionControl: { compact: true }"), false);

  const { attachMapAttribution } = await importJs("map-attribution.js");
  let removedCount = 0;
  const props = new Map();
  const fakeMap = {
    getContainer: () => ({
      querySelectorAll: () => [{ remove: () => { removedCount += 1; } }, { remove: () => { removedCount += 1; } }],
      closest: () => ({ style: { setProperty: (k, v) => props.set(k, v) } }),
    }),
  };
  attachMapAttribution(fakeMap);
  assert.equal(removedCount, 2, "attachMapAttribution must strip stray attribution DOM nodes");
  assert.equal(props.get("--mc-credit-height"), "0px");

  // Attributions retained cleanly in Settings -> About & THIRD_PARTY_NOTICES.md
  const html = readAllPageMarkupSync(PAGE_DIR);
  assert.ok(html.includes('id="settings-about-attributions"'), "Settings About must retain attribution disclosures");
  assert.ok(html.includes("OpenStreetMap") && html.includes("OpenFreeMap"));
});

test("PR-M6 [4]: map-fog-of-war-gl.js symmetric WebGL resource lifecycle & idempotent dispose()", async () => {
  const { createFogOfWarCustomLayer } = await importJs("map-fog-of-war-gl.js");

  let nextId = 1;
  const live = { shaders: new Set(), programs: new Set(), buffers: new Set(), textures: new Set() };
  const gl = {
    VERTEX_SHADER: 0x8b31,
    FRAGMENT_SHADER: 0x8b30,
    COMPILE_STATUS: 0x8b81,
    LINK_STATUS: 0x8b82,
    ARRAY_BUFFER: 0x8892,
    ELEMENT_ARRAY_BUFFER: 0x8893,
    STATIC_DRAW: 0x88e4,
    TEXTURE_2D: 0x0de1,
    TEXTURE0: 0x84c0,
    TEXTURE1: 0x84c1,
    TEXTURE_MIN_FILTER: 0x2801,
    TEXTURE_MAG_FILTER: 0x2800,
    TEXTURE_WRAP_S: 0x2802,
    TEXTURE_WRAP_T: 0x2803,
    LINEAR: 0x2601,
    REPEAT: 0x2901,
    CLAMP_TO_EDGE: 0x812f,
    RGBA: 0x1908,
    UNSIGNED_BYTE: 0x1401,
    UNPACK_FLIP_Y_WEBGL: 0x9240,
    BLEND: 0x0be2,
    SRC_ALPHA: 0x0302,
    ONE_MINUS_SRC_ALPHA: 0x0303,
    ONE: 1,
    DEPTH_TEST: 0x0b71,
    CULL_FACE: 0x0b44,
    FLOAT: 0x1406,
    TRIANGLES: 4,
    UNSIGNED_SHORT: 0x1403,
    createShader: () => { const id = nextId++; live.shaders.add(id); return id; },
    shaderSource() {},
    compileShader() {},
    getShaderParameter: () => true,
    deleteShader: (id) => { live.shaders.delete(id); },
    createProgram: () => { const id = nextId++; live.programs.add(id); return id; },
    attachShader() {},
    linkProgram() {},
    getProgramParameter: () => true,
    deleteProgram: (id) => { live.programs.delete(id); },
    createBuffer: () => { const id = nextId++; live.buffers.add(id); return id; },
    bindBuffer() {},
    bufferData() {},
    deleteBuffer: (id) => { live.buffers.delete(id); },
    createTexture: () => { const id = nextId++; live.textures.add(id); return id; },
    activeTexture() {},
    bindTexture() {},
    texParameteri() {},
    pixelStorei() {},
    texImage2D() {},
    deleteTexture: (id) => { live.textures.delete(id); },
    getAttribLocation: () => 0,
    getUniformLocation: () => ({}),
    bindVertexArray() {},
    enable() {},
    disable() {},
    blendFuncSeparate() {},
    useProgram() {},
    uniform1f() {},
    uniform1i() {},
    uniform3f() {},
    uniform3fv() {},
    uniform1fv() {},
    uniform4f() {},
    uniform4fv() {},
    uniformMatrix4fv() {},
    enableVertexAttribArray() {},
    disableVertexAttribArray() {},
    vertexAttribPointer() {},
    drawElements() {},
  };

  let mapListeners = 0;
  let canvasListeners = 0;
  const fakeCanvas = {
    addEventListener(type, fn, opts) {
      canvasListeners += 1;
      opts?.signal?.addEventListener?.("abort", () => { canvasListeners -= 1; }, { once: true });
    },
  };
  const fakeMap = {
    on() { mapListeners += 1; },
    off() { mapListeners -= 1; },
    getCanvas: () => fakeCanvas,
    getZoom: () => 13,
    getBounds: () => null,
    triggerRepaint() {},
    areTilesLoaded: () => true,
  };

  const layer = createFogOfWarCustomLayer("mc-fog-test");
  for (let i = 0; i < 10; i += 1) {
    layer.onAdd(fakeMap, gl);
    assert.equal(layer.isReady(), true);
    layer.updateFog({
      showFog: true,
      world: { world_familiarity: "unfamiliar" },
      places: [{ place_id: `p_${i}`, lat: 47.3769, lng: 8.5417, visit_count: 1 }],
      scene_snapshot: { place_id: `p_${i}`, latitude: 47.3769, longitude: 8.5417 },
    });
    layer.render(gl, {
      defaultProjectionData: {
        mainMatrix: new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]),
        projectionTransition: 0,
      },
    });
    assert.ok(layer.getStats().liveGlHandles >= 10, "Active GL handles expected during render");
    layer.dispose();
    layer.dispose(); // idempotent second dispose must not throw
    assert.equal(layer.getStats().liveGlHandles, 0);
    assert.equal(layer.getStats().disposed, true);
    assert.equal(live.shaders.size, 0, "Zero leaked shaders");
    assert.equal(live.programs.size, 0, "Zero leaked programs");
    assert.equal(live.buffers.size, 0, "Zero leaked buffers");
    assert.equal(live.textures.size, 0, "Zero leaked textures");
    assert.equal(mapListeners, 0, "Zero leaked map listeners");
    assert.equal(canvasListeners, 0, "Zero leaked canvas listeners");
  }
});

test("PR-M6 [5]: 50 consecutive world-switch mount/destroy cycles leak 0 DOM/window/document listeners", async () => {
  const { TopbarController } = await importJs("topbar-controller.js");
  const { bindFabLayersPopover, mountViewportSolarPopover, mountCompactToolsMoreCluster } = await importJs("map-hud-declutter.js");
  const { openLinkageDiagnosticPopover } = await importJs("linkage-diagnostics.js");

  let activeListeners = 0;
  function makeTrackedTarget(tag = "div", id = "") {
    const cls = new Set();
    const attrs = new Map();
    const map = new Map();
    const el = {
      tagName: tag.toUpperCase(),
      id,
      className: "",
      textContent: "",
      innerHTML: "",
      title: "",
      hidden: false,
      dataset: {},
      style: {},
      children: [],
      parentElement: null,
      classList: {
        add: (...a) => { for (const x of a) if (x) cls.add(x); el.className = [...cls].join(" "); },
        remove: (...a) => { for (const x of a) cls.delete(x); el.className = [...cls].join(" "); },
        toggle: (x, f) => { const n = f === undefined ? !cls.has(x) : Boolean(f); n ? cls.add(x) : cls.delete(x); return n; },
        contains: (x) => cls.has(x),
      },
      setAttribute: (k, v) => attrs.set(k, String(v)),
      getAttribute: (k) => attrs.get(k) ?? null,
      appendChild(c) { c.parentElement = el; el.children.push(c); return c; },
      append(...nodes) { for (const n of nodes) if (n && typeof n === "object") el.appendChild(n); },
      remove() {
        if (el.parentElement) {
          el.parentElement.children = el.parentElement.children.filter((c) => c !== el);
          el.parentElement = null;
        }
      },
      contains(t) { return t === el || el.children.some((c) => c.contains?.(t)); },
      querySelector: () => null,
      querySelectorAll: () => [],
      getBoundingClientRect: () => ({ left: 16, bottom: 50, width: 120, height: 30 }),
      addEventListener(type, fn, opts) {
        if (opts?.signal?.aborted) return;
        if (!map.has(type)) map.set(type, new Set());
        if (!map.get(type).has(fn)) {
          map.get(type).add(fn);
          activeListeners += 1;
          opts?.signal?.addEventListener?.("abort", () => {
            if (map.get(type)?.delete(fn)) activeListeners -= 1;
          }, { once: true });
        }
      },
      removeEventListener(type, fn) {
        if (map.get(type)?.delete(fn)) activeListeners -= 1;
      },
    };
    return el;
  }

  const prevDoc = globalThis.document;
  const byId = new Map();
  const body = makeTrackedTarget("body");
  const docTarget = makeTrackedTarget("document");
  const register = (id, tag = "div") => {
    const el = makeTrackedTarget(tag, id);
    byId.set(id, el);
    return el;
  };

  register("topbar-world-sub", "button");
  register("topbar-overflow-wrap", "div");
  register("btn-topbar-overflow", "button");
  register("topbar-overflow-menu", "div");
  register("fab-layers-wrap", "div");
  register("fab-layers-toggle", "button");
  register("fab-layers-popover", "div");

  globalThis.document = {
    body,
    createElement: (t) => makeTrackedTarget(t),
    getElementById: (id) => byId.get(id) || body.children.find((c) => c.id === id) || null,
    querySelectorAll: () => [],
    addEventListener: (...a) => docTarget.addEventListener(...a),
    removeEventListener: (...a) => docTarget.removeEventListener(...a),
  };

  try {
    const baseline = activeListeners;
    for (let w = 0; w < 50; w += 1) {
      const worldAc = new AbortController();
      const on = (el, ev, fn) => el.addEventListener(ev, fn, { signal: worldAc.signal });

      // 1. Topbar controller bound + rendered + destroyed per world lifecycle
      const topbar = new TopbarController();
      topbar.render({
        world: { world_id: `w_${w}`, name: `World ${w}`, mode: "real" },
        scene_snapshot: { city: "Zurich", local_time_label: "21:15", weather: { condition: "晴", temperature_c: 12 } },
        activeView: "map",
      });

      // 2. HUD declutter popovers bound with world AbortController signal
      const topRight = makeTrackedTarget("div");
      mountViewportSolarPopover(topRight, { vpRow: makeTrackedTarget("div"), solarBadge: makeTrackedTarget("div"), on });
      const cluster = makeTrackedTarget("div");
      const rightHud = makeTrackedTarget("div");
      mountCompactToolsMoreCluster(cluster, rightHud, {
        primaryControls: [makeTrackedTarget("button"), makeTrackedTarget("button"), makeTrackedTarget("div")],
        overflowItems: [{ el: makeTrackedTarget("button"), label: "测距" }],
        telemetry: makeTrackedTarget("div"),
        on,
      });

      // 3. Standalone FAB layers popover bound & destroyed
      const fabPop = bindFabLayersPopover();

      // 4. Linkage diagnostic popover opened & closed
      const diagPop = openLinkageDiagnosticPopover(byId.get("topbar-world-sub"), {
        linkage_status: "partial",
        companion_connected: true,
      });

      assert.ok(activeListeners > baseline, `Iteration ${w} should have active listeners`);

      // Simulate world switch cleanup
      diagPop?.dispose?.();
      fabPop.destroy();
      topbar.dispose();
      worldAc.abort();

      assert.equal(activeListeners, baseline, `Listener leak detected on world switch #${w + 1}`);
    }
    assert.equal(activeListeners, 0, "Active listener count after 50 world switches must be strictly 0");
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

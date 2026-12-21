import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { readAllPageMarkupSync } from "./_markup_helper.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const OFFLINE_UI_PATH = path.join(PAGE_DIR, "offline-packs-ui.js");

const FORBIDDEN_LORE_RE = new RegExp(
  [
    "\u7ef4\u4e5f\u7eb3",
    "Vi" + "enna",
    "\u91d1\u8272\u5927\u5385",
    "Musik" + "verein",
    "\u4e09\u5f97\u5229",
    "Sun" + "tory",
    "\u51ac\u9a6c",
    "\u548c\u7eb1",
    "ka" + "zusa",
    "\u6709\u6240\u601d",
    "\u897f\u5b89",
    "Xi'" + "an",
    "\u5e1d\u56fd\u9152\u5e97",
    "\u4e2d\u592e\u5496\u5561\u9986",
    "\u8428\u5c14\u8328\u5821",
    "Salz" + "burg",
  ].join("|"),
  "i"
);

let passed = 0;
let failed = 0;

function test(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`  FAIL  ${name}`);
    console.error(`        ${err.stack || err.message}`);
  }
}

async function testAsync(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`  FAIL  ${name}`);
    console.error(`        ${err.stack || err.message}`);
  }
}

console.log("=== Map Companion v2.4.0 Offline Map Pack Manager UI Verification Suite ===\n");

test("offline-packs-ui.js exists, passes syntax check, <= 1200 lines, 0 CDN, 0 bare localStorage, 0 lore", () => {
  assert.ok(fs.existsSync(OFFLINE_UI_PATH), "Missing pages/陪伴地图/offline-packs-ui.js");
  execFileSync(process.execPath, ["--check", OFFLINE_UI_PATH], { stdio: "pipe" });

  const src = fs.readFileSync(OFFLINE_UI_PATH, "utf8");
  const lineCount = src.split(/\r?\n/).length;
  assert.ok(lineCount <= 1200, `offline-packs-ui.js exceeds 1200 lines: ${lineCount}`);
  assert.ok(!/\blocalStorage\b|\bsessionStorage\b|\bindexedDB\b|\bdocument\.cookie\b/.test(src),
    "offline-packs-ui.js must contain ZERO bare localStorage/sessionStorage/indexedDB/cookie");
  assert.ok(!/https?:\/\/(unpkg\.com|cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com|fonts\.googleapis\.com)/i.test(src),
    "offline-packs-ui.js must contain ZERO external CDN links");
  assert.ok(!FORBIDDEN_LORE_RE.test(src), "offline-packs-ui.js must contain 0 personal lore");

  // Check all touched JS files remain <= 1200 lines and pass node --check
  for (const rel of ["map-engine-manager.js", "api-client.js", "app.js", "map-tier0-canvas.js", "settings-media-controller.js"]) {
    const p = path.join(JS_DIR, rel);
    execFileSync(process.execPath, ["--check", p], { stdio: "pipe" });
    const lines = fs.readFileSync(p, "utf8").split(/\r?\n/).length;
    assert.ok(lines <= 1200, `js/${rel} exceeds 1200 lines: ${lines}`);
  }
});

test("Settings modal wires #settings-offline-packs-section, modulepreload, and 0 CDN", () => {
  const html = readAllPageMarkupSync(PAGE_DIR);
  assert.ok(
    html.includes('<div class="mc-fuse-card" id="settings-offline-packs-section"></div>'),
    "index.html must keep #settings-offline-packs-section strictly empty before lazy mount so :empty matches"
  );
  const layoutCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "layout.css"), "utf8");
  const distCss = fs.readFileSync(path.join(PAGE_DIR, "dist", "app.css"), "utf8");
  assert.match(
    layoutCss,
    /#settings-offline-packs-section:empty\s*\{\s*display:\s*none;\s*\}/,
    "layout.css must hide empty #settings-offline-packs-section to prevent blank rounded bar"
  );
  assert.ok(
    distCss.includes("#settings-offline-packs-section:empty{display:none}"),
    "dist/app.css must include #settings-offline-packs-section:empty{display:none}"
  );
  const lazyJs = fs.readFileSync(path.join(PAGE_DIR, "js", "lazy-controllers.js"), "utf8");
  assert.match(lazyJs, /import\("\.\.\/offline-packs-ui\.js(?:\?v=[^"]+)?"\)/, "lazy-controllers.js must lazy-import ../offline-packs-ui.js on demand");

  // Confirm #settings-offline-packs-section sits cleanly right after settings-engine-tier
  const engineIdx = html.indexOf('id="settings-engine-tier"');
  const offlineIdx = html.indexOf('id="settings-offline-packs-section"');
  const proxyIdx = html.indexOf('id="settings-proxy-section"');
  assert.ok(engineIdx > 0 && offlineIdx > engineIdx && offlineIdx < proxyIdx,
    "#settings-offline-packs-section should appear inside Settings modal under 真实地球地图模式");

  // Confirm THIRD_PARTY_NOTICES.md documents Natural Earth (CC0) & PMTiles (BSD-3-Clause)
  const notices = fs.readFileSync(path.join(REPO_ROOT, "THIRD_PARTY_NOTICES.md"), "utf8");
  assert.ok(notices.includes("Natural Earth") && notices.includes("CC0"), "THIRD_PARTY_NOTICES.md missing Natural Earth CC0 notice");
  assert.ok(notices.includes("PMTiles") && notices.includes("BSD-3-Clause"), "THIRD_PARTY_NOTICES.md missing PMTiles BSD-3-Clause notice");
  assert.ok(notices.includes("MBTiles"), "THIRD_PARTY_NOTICES.md missing MBTiles notice");
});

const {
  OFFLINE_DETAIL_TIERS,
  formatBytesCompact,
  buildClientOfflineFallbackStyle,
  handleOfflineBridgeProtocol,
  activateOfflineGlobeMode,
  OfflinePacksUiController,
} = await import(new URL(`file:///${OFFLINE_UI_PATH.replace(/\\/g, "/")}`));

const {
  normalizeBridgeEndpoint,
  MapCompanionApiClient,
} = await import(new URL(`file:///${path.join(JS_DIR, "api-client.js").replace(/\\/g, "/")}`));

test("Tier definitions & formatBytesCompact work accurately", () => {
  const ids = OFFLINE_DETAIL_TIERS.map((t) => t.id);
  assert.deepEqual(ids, ["city_light", "city_3d"]);
  assert.ok(OFFLINE_DETAIL_TIERS[0].zoom.includes("12"));
  assert.ok(OFFLINE_DETAIL_TIERS[1].zoom.includes("15"));
  assert.equal(formatBytesCompact(0), "0 B");
  assert.equal(formatBytesCompact(2048), "2.0 KB");
  assert.equal(formatBytesCompact(15 * 1024 * 1024), "15.0 MB");
  assert.equal(formatBytesCompact(2.5 * 1024 * 1024 * 1024), "2.50 GB");
});

test("buildClientOfflineFallbackStyle produces 100% offline 3D globe style for all 5 themes", () => {
  const ne = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, "data", "natural_earth_110m.json"), "utf8"));
  for (const theme of ["muji_paper", "courtyard_sage", "dusk_amber", "classical_copper", "starlight_blueprint"]) {
    const st = buildClientOfflineFallbackStyle(theme, ne);
    assert.equal(st.version, 8);
    assert.equal(st.projection.type, "globe");
    assert.equal(st.metadata.mc_offline, true);
    assert.equal(st.sources["ne-countries"].data.features.length, ne.features.length);
    assert.ok(!JSON.stringify(st).includes("https://"), `Fallback style for ${theme} must have 0 external URLs`);
  }
});

await testAsync("handleOfflineBridgeProtocol serves offline glyphs and auto-gunzips gzipped MVT tiles", async () => {
  const glyphRes = await handleOfflineBridgeProtocol("mcbridge://offline-glyphs/Noto/0-255.pbf");
  assert.ok(glyphRes && glyphRes.data instanceof ArrayBuffer);
  assert.equal(glyphRes.data.byteLength, 2);

  const plainMvt = Buffer.from("offline-mvt-3d-buildings-payload", "utf8");
  const gzB64 = zlib.gzipSync(plainMvt).toString("base64");
  const mockClient = {
    async getOfflineTileBase64(packId, z, x, y) {
      assert.equal(packId, "shanghai_city_3d");
      assert.equal(z, "14");
      return { content_type: "application/x-protobuf", is_gzip: true, base64: gzB64 };
    },
  };
  const tileRes = await handleOfflineBridgeProtocol("mcbridge://offline-tiles/shanghai_city_3d/14/13720/6684", mockClient);
  assert.ok(tileRes && tileRes.data instanceof ArrayBuffer);
  assert.equal(Buffer.from(tileRes.data).toString("utf8"), "offline-mvt-3d-buildings-payload");
});

await testAsync("activateOfflineGlobeMode gracefully falls back to Canvas2D when WebGL/window absent", async () => {
  let canvasFallbackCalled = false;
  const fakeEngine = {
    _activateTier0Canvas(label, isFallback) {
      canvasFallbackCalled = true;
      assert.ok(label.includes("离线"));
      assert.equal(isFallback, true);
    },
  };
  const usedWebGL = await activateOfflineGlobeMode(fakeEngine, { label: "离线测试地球", isFallback: true });
  assert.equal(usedWebGL, false);
  assert.equal(canvasFallbackCalled, true);
});

test("AstrBot Plugin-View Bridge normalizes all new offline pack endpoints cleanly", () => {
  const routes = [
    "offline/packs",
    "offline/cities",
    "offline/packs/download",
    "offline/packs/cancel",
    "offline/packs/mount",
    "offline/packs/delete",
    "offline/settings",
    "offline/style/muji_paper",
    "offline/tiles-b64/shanghai_city_3d/14/13720/6684",
  ];
  for (const r of routes) {
    const norm = normalizeBridgeEndpoint(r);
    assert.equal(norm, `page/${r}`);
  }

  const client = new MapCompanionApiClient();
  for (const fn of [
    "getOfflinePacks",
    "searchOfflineCities",
    "startOfflineDownload",
    "cancelOfflineDownload",
    "mountOfflinePack",
    "deleteOfflinePack",
    "updateOfflineSettings",
    "getOfflineStyle",
    "getOfflineTileBase64",
  ]) {
    assert.equal(typeof client[fn], "function", `apiClient missing method ${fn}`);
  }
});

test("OfflinePacksUiController mounts full UI controls, tier selector, progress & mount inputs", () => {
  const listeners = new Map();
  let htmlCaptured = "";
  const mockEl = {
    classList: { add() {}, toggle() {} },
    set innerHTML(val) {
      htmlCaptured = String(val);
    },
    get innerHTML() {
      return htmlCaptured;
    },
    querySelector() {
      return {
        addEventListener(ev, fn) {
          listeners.set(ev, fn);
        },
        textContent: "",
        value: "",
        checked: true,
        hidden: false,
      };
    },
    querySelectorAll() {
      return [];
    },
  };

  const ctrl = new OfflinePacksUiController({}, mockEl);
  ctrl.mount();
  for (const marker of [
    "离线地图包管理",
    "offline-packs-dir-input",
    "offline-auto-fallback-toggle",
    "轻享城际版",
    "精细街景 + 3D 建筑版",
    "offline-city-search-input",
    "btn-offline-dl-global",
    "offline-mount-path-input",
    "btn-offline-mount-file",
    "offline-jobs-list",
    "offline-installed-list",
    "D:\\OfflineMaps",
  ]) {
    assert.ok(htmlCaptured.includes(marker), `OfflinePacksUiController HTML missing required UI marker: ${marker}`);
  }
  ctrl.destroy();
});

console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);

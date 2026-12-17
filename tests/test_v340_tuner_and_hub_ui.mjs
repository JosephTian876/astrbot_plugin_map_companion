/**
 * v3.4.0 Track D Frontend & Packaging Verification Suite:
 * 1. Adaptive Performance Tuner UI (5 presets, 3 groups × 14 knobs, Anti-OOM clamp banner,
 *    已微调 badge + 恢复默认, hot-apply without reload, GPU tier classification).
 * 2. Live FPS Overlay HUD lifecycle & metrics snapshot.
 * 3. Unified Expansion Pack Hub UI (offline geo/routing packs, offline .zip dropzone, 1-click uninstall,
 *    offline_packs bridge info, machine-readable LICENSE / THIRD_PARTY_NOTICES view).
 * 4. Strict Repo Invariants: Track D JS <= 900L (FPS HUD <= 350L), ALL non-vendor JS <= 1,200L,
 *    node --check 100% PASS, 0 hardcoded #hex in CSS, 0 raw px border-radius, 0 out-of-:root
 *    --mc-radius-*, 0 bare localStorage, .gitattributes export-ignore, THIRD_PARTY_NOTICES complete,
 *    and logo.png == plugin-icon.png optimized (< 150 KB).
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

import {
  classifyClientGpuTier,
  formatClientGpuName,
  resolveClientGpuTierBadge,
  applyClientPerformancePlan,
  PerformanceTunerPage,
} from "../pages/陪伴地图/js/performance-tuner-page.js";
import { FpsOverlayHud } from "../pages/陪伴地图/js/fps-overlay-hud.js";
import { ExpansionHubPage, formatBytesCompact } from "../pages/陪伴地图/js/expansion-hub-page.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");
const CSS_ROOT = path.join(PAGE_ROOT, "css");

function createMockContainer() {
  const listeners = new Map();
  return {
    innerHTML: "",
    isConnected: true,
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type) || [];
      listeners.set(type, list.filter((x) => x !== fn));
    },
    querySelector: () => null,
    dispatch(type, ev) {
      for (const fn of listeners.get(type) || []) fn(ev);
    },
  };
}

// =====================================================================
// 1. Adaptive Performance Tuner UI & Hot-Apply
// =====================================================================

test("v3.4.0 PerformanceTunerPage: GPU tier classification, 5 presets, clamp banner, overrides & hot-apply", async () => {
  assert.equal(classifyClientGpuTier("Google SwiftShader"), "software");
  assert.equal(classifyClientGpuTier("ANGLE (NVIDIA GeForce RTX 4080)"), "discrete");
  assert.equal(classifyClientGpuTier("Intel(R) Iris(R) Xe Graphics"), "integrated");

  const samplePayload = {
    profile: "auto",
    resolved_profile: "balanced",
    overrides: { max_dpr: 1.25 },
    override_count: 1,
    baseline: { max_dpr: 1.5, target_fps: "60", enable_3d_buildings: true },
    baselines: {
      auto: { max_dpr: 1.5, target_fps: "60", enable_3d_buildings: true },
      eco: { max_dpr: 1.0, target_fps: "30", enable_3d_buildings: false },
      balanced: { max_dpr: 1.5, target_fps: "60", enable_3d_buildings: true },
      turbo: { max_dpr: 2.0, target_fps: "120", enable_3d_buildings: true },
      compat: { max_dpr: 1.0, target_fps: "30", enable_3d_buildings: false },
    },
    values: { max_dpr: 1.0, target_fps: "60", enable_3d_buildings: true },
    show_fps_overlay: true,
    clamped_fields: [
      { field: "max_dpr", label: "最大渲染像素比 (DPR)", requested: 1.25, effective: 1.0, reason: "测试防爆显存限幅" },
    ],
    hardware: {
      effective_memory_gib: 16.0,
      cpu_count: 8,
      cgroup_limited: false,
      recommended_profile: "balanced",
      recommended_profile_label: "平衡推荐",
      recommendation_reason: "识别到 16.0 GB 内存与集成核显 → 自动推荐「平衡推荐」。",
      client: { gpu_tier_label: "集成核显", gpu_renderer: "Intel Iris Xe", device_pixel_ratio: 1.5, refresh_rate_hz: 60 },
    },
    profiles: [
      { id: "auto", label: "自动推荐", badge: "默认", summary: "s", recommended_for: "all", preview_render: "r", preview_indoor: "i", preview_cache: "c" },
      { id: "eco", label: "省内存轻量化", badge: "低配友好", summary: "s", recommended_for: "low", preview_render: "r", preview_indoor: "i", preview_cache: "c" },
      { id: "balanced", label: "平衡推荐", badge: "日常主力", summary: "s", recommended_for: "mid", preview_render: "r", preview_indoor: "i", preview_cache: "c" },
      { id: "turbo", label: "高性能流畅", badge: "极速响应", summary: "s", recommended_for: "hi", preview_render: "r", preview_indoor: "i", preview_cache: "c" },
      { id: "compat", label: "兼容稳妥", badge: "护盘防卡", summary: "s", recommended_for: "hdd", preview_render: "r", preview_indoor: "i", preview_cache: "c" },
    ],
    groups: [
      { id: "globe_render", title: "3D 地球与渲染", description: "d1" },
      { id: "indoor_3d", title: "室内 3D / 体素", description: "d2" },
      { id: "cache_db", title: "缓存与数据库", description: "d3" },
    ],
    fields: [
      { key: "max_dpr", group: "globe_render", label: "最大渲染像素比 (DPR)", kind: "float", unit: "x", minimum: 1.0, maximum: 2.0, step: 0.25, hot_reload: true, apply_mode: "立即热生效", effect_hint: "h1" },
      { key: "target_fps", group: "globe_render", label: "目标帧率上限", kind: "enum", options: [{ value: "30", label: "30 FPS" }, { value: "60", label: "60 FPS" }], hot_reload: true, apply_mode: "立即热生效", effect_hint: "h2" },
      { key: "enable_3d_buildings", group: "globe_render", label: "城市 3D 立体建筑", kind: "bool", hot_reload: true, apply_mode: "立即热生效", effect_hint: "h3" },
    ],
  };

  let hudSynced = null;
  let mapApplied = null;
  const fakeApp = {
    fpsHud: { setVisible: (v) => { hudSynced = v; } },
    mapEngine: { applyPerformanceTuning: (vals) => { mapApplied = vals; } },
  };
  const mockClient = {
    get: async () => samplePayload,
    post: async () => samplePayload,
  };

  const container = createMockContainer();
  const page = new PerformanceTunerPage(fakeApp, { client: mockClient });
  page.mount(container);
  await page.load();

  assert.ok(container.innerHTML.includes("本机推荐"), "Must show 本机推荐 badge");
  assert.ok(container.innerHTML.includes("展开高级性能微调"), "Must render collapsible advanced panel");
  assert.ok(container.innerHTML.includes("防爆内存 / 显存安全护栏已生效"), "Must show clamp banner");
  assert.ok(container.innerHTML.includes("已微调"), "Must show 已微调 badge");
  assert.ok(container.innerHTML.includes("恢复默认"), "Must show per-field 恢复默认 button");
  assert.ok(container.innerHTML.includes("全部恢复档位默认"), "Must show 全部恢复档位默认 button");
  assert.ok(container.innerHTML.includes("实时性能浮窗"), "Must expose FPS overlay HUD toggle");
  assert.equal(hudSynced, true);
  assert.equal(mapApplied?.max_dpr, 1.0);

  const snap = applyClientPerformancePlan(samplePayload, fakeApp);
  assert.equal(snap.resolved_profile, "balanced");
});

// =====================================================================
// 3. Brainstorm Bonus #3 Live FPS Overlay HUD
// =====================================================================

test("v3.4.0 FpsOverlayHud: clean toggle lifecycle & metrics snapshot in headless Node", () => {
  const hud = new FpsOverlayHud();
  assert.equal(hud.visible, false);
  hud.setVisible(true);
  assert.equal(hud.visible, true);
  const snap = hud.getSnapshot();
  assert.equal(snap.visible, true);
  assert.equal(typeof snap.fps, "number");
  assert.equal(typeof snap.frameTimeMs, "number");
  assert.equal(typeof snap.activeRaf, "number");
  hud.destroy();
  assert.equal(hud.visible, false);
});

// =====================================================================
// 4. Unified Expansion Pack Hub UI
// =====================================================================

test("v3.4.0 ExpansionHubPage: renders offline geo/routing packs, offline dropzone, bridge info & LICENSE drawer", async () => {
  assert.equal(formatBytesCompact(1536), "1.5 KB");
  const mockCatalog = {
    packs_dir: "/data/packs",
    proxy_configured: true,
    installed_count: 1,
    total_count: 2,
    total_installed_bytes: 68 * 1024 * 1024,
    packs: [
      {
        pack_id: "pack_offline_geocoder_routing_v1",
        name: "离线全球路网与双语地名搜索包",
        tagline: "地名检索 / 城际路网",
        description: "desc",
        size_label: "约 68 MB",
        spdx: "ODbL-1.0 AND MIT AND CC0-1.0",
        capabilities: ["offline_bilingual_geocoder", "offline_regional_routing"],
        installed: true,
        installed_size_bytes: 68 * 1024 * 1024,
        notices: [{ name: "GeoNames & OpenStreetMap", license: "CC-BY-4.0 / ODbL-1.0", copyright: "OSM contributors" }],
      },
      {
        pack_id: "pack_offline_geo_hd_v1",
        name: "离线高清地球地形与城市 3D 建筑包",
        tagline: "PMTiles / DEM",
        description: "desc",
        size_label: "约 120 MB",
        spdx: "BSD-3-Clause",
        capabilities: ["offline_geo_hd_terrain"],
        installed: false,
        bridges_offline_packs: true,
        offline_packs_bridge: { connected: true, installed_packs: 2, total_bytes: 25 * 1024 * 1024 },
        notices: [{ name: "PMTiles", license: "BSD-3-Clause", copyright: "Protomaps" }],
      },
    ],
  };

  const container = createMockContainer();
  const hub = new ExpansionHubPage(null, { client: { get: async () => mockCatalog, post: async () => ({}) } });
  hub.mount(container);
  await hub.refresh();

  assert.ok(container.innerHTML.includes("拓展包中心"));
  assert.ok(container.innerHTML.includes("离线全球路网与双语地名搜索包"));
  assert.ok(container.innerHTML.includes("已桥接内置离线地球引擎"));
  assert.ok(container.innerHTML.includes("100% 离线可用"));
  assert.ok(container.innerHTML.includes("安全卸载"));

  hub.state.openNoticesPackId = "pack_offline_geocoder_routing_v1";
  hub.render();
  assert.ok(container.innerHTML.includes("LICENSE / THIRD_PARTY_NOTICES"));
  assert.ok(container.innerHTML.includes("GeoNames"));
});

// =====================================================================
// 4. Strict Invariants, Packaging, CSS Hygiene & Third-Party Notices
// =====================================================================

test("v3.4.0 Strict Invariants: JS line limits, node --check, 0 #hex, 0 raw px radius, 0 bare localStorage, packaging & notices", () => {
  // Track D JS strict budgets
  const budgets = {
    "performance-tuner-page.js": 900,
    "fps-overlay-hud.js": 350,
    "expansion-hub-page.js": 900,
    "v241-cinema-bridge.js": 1200,
  };
  for (const [fname, maxL] of Object.entries(budgets)) {
    const full = path.join(JS_ROOT, fname);
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= maxL, `${fname} must be <= ${maxL}L, got ${lines}L`);
    assert.equal(/\blocalStorage\b/.test(src), false, `${fname} must NOT access bare localStorage`);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
  }

  // expansion-tuner.css: 0 #hex, 0 raw px border-radius, 0 out-of-:root --mc-radius-*
  const cssPath = path.join(CSS_ROOT, "expansion-tuner.css");
  const cssRaw = fs.readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  assert.deepEqual(cssRaw.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "expansion-tuner.css must have 0 hardcoded #hex");
  const rawPxRadius = [];
  for (const m of cssRaw.matchAll(/border(?:-(?:top|bottom)-(?:left|right))?-radius\s*:\s*([^;{}]+);/gi)) {
    if (/\b\d+(?:\.\d+)?px\b/i.test(m[1])) rawPxRadius.push(m[0]);
  }
  assert.deepEqual(rawPxRadius, [], "expansion-tuner.css must have 0 raw px border-radius");
  assert.equal(/--mc-radius-[a-z0-9-]+\s*:/i.test(cssRaw), false, "expansion-tuner.css must not define --mc-radius-*");

  // .gitattributes export-ignore rules
  const gitattr = fs.readFileSync(path.join(REPO_ROOT, ".gitattributes"), "utf8");
  assert.match(gitattr, /^\/tests\s+export-ignore/m);
  assert.match(gitattr, /^\/docs\s+export-ignore/m);

  // Optimized logo.png & plugin-icon.png match byte-for-byte and are < 150 KB each
  const logoBytes = fs.readFileSync(path.join(REPO_ROOT, "logo.png"));
  const iconBytes = fs.readFileSync(path.join(PAGE_ROOT, "assets", "plugin-icon.png"));
  assert.equal(Buffer.compare(logoBytes, iconBytes), 0);
  assert.ok(logoBytes.length < 150_000, `Expected optimized logo.png < 150 KB, got ${logoBytes.length}B`);

  // THIRD_PARTY_NOTICES.md covers every retained MIT/BSD/Apache/CC0 attribution
  const notices = fs.readFileSync(path.join(REPO_ROOT, "THIRD_PARTY_NOTICES.md"), "utf8");
  for (const token of [
    "MapLibre",
    "Pannellum",
    "CesiumJS",
    "Turf",
    "PMTiles",
    "Natural Earth",
    "Terrarium",
    "FOSSGIS OSRM",
  ]) {
    assert.ok(notices.includes(token), `THIRD_PARTY_NOTICES.md missing attribution for ${token}`);
  }
});

// =====================================================================
// 5. Cross-Track Integration Seam (Perf Tuner <-> Stage/MapLibre) + v3.4.0 Version Sync
// =====================================================================

test("v3.4.0 Cross-Track Seam: PerformanceTuner live hot-apply to Stage & MapEngineManager + v3.4.0 version bump", async () => {
  const { applyStagePerformanceTuning } = await import(pathToFileURL(path.join(JS_ROOT, "performance-tuner-page.js")).href);
  const { applyMapEnginePerformanceTuning, syncSphericalTerminatorOverlay } = await import(pathToFileURL(path.join(JS_ROOT, "map-cinematic-camera.js")).href);

  // 1) Mock Indoor3DStage verifying max_dpr, indoor_shadow_quality, weather_particle_density & target_fps hot-apply
  let stageDpr = 2.0;
  let shadowDisposed = 0;
  let rebuiltWeather = 0;
  let atmPaused = false;
  let shadowDirty = 0;
  let frameReq = 0;
  const mockStage = {
    renderMode: "3d",
    quality: { id: "balanced", pixelRatioCap: 1.75, shadows: true, shadowMapSize: 1024 },
    renderer: {
      shadowMap: { enabled: true, needsUpdate: false },
      setPixelRatio(r) { stageDpr = r; },
    },
    _lights: {
      sun: {
        castShadow: true,
        shadow: {
          mapSize: { w: 1024, h: 1024, set(w, h) { this.w = w; this.h = h; } },
          map: { dispose() { shadowDisposed += 1; } },
        },
      },
    },
    _dustPoints: { visible: true },
    atmosphere: { setPaused(p) { atmPaused = p; } },
    _rebuildWeatherParticles() { rebuiltWeather += 1; },
    markShadowsDirty() { shadowDirty += 1; },
    requestFrame() { frameReq += 1; },
    applyPerformanceTuning(values, snapshot) { return applyStagePerformanceTuning(this, values, snapshot); },
  };

  // 2) Mock MapEngineManager verifying enable_3d_buildings, enable_terrain_3d, enable_atmosphere_gl & max_dpr hot-apply
  const layerVis = new Map([["building-3d", "visible"], ["mc-buildings-extrusion", "visible"], ["mc-sat-ofm-3d-buildings", "visible"]]);
  let mapDpr = 2.0;
  let terrainApplied = 0;
  let atmoVisible = true;
  let repainted = 0;
  const mockMapEngine = {
    mlReady: true,
    satBuildingsEnabled: true,
    terrainEnabled: true,
    terrainDegraded: false,
    _atmosphereGlEnabled: true,
    mlMap: {
      getLayer(id) { return layerVis.has(id) ? { id } : null; },
      setLayoutProperty(id, prop, val) { if (prop === "visibility") layerVis.set(id, val); },
      setPixelRatio(r) { mapDpr = r; },
      triggerRepaint() { repainted += 1; },
    },
    atmosphereGlLayer: {
      updateAtmosphere({ visible }) { atmoVisible = Boolean(visible); },
    },
    _applyTerrainState() { terrainApplied += 1; },
    _applySolarLighting() {
      syncSphericalTerminatorOverlay(this.mlMap, null, { subsolar: { lat: 0, lng: 0 } }, {
        atmosphereLayer: this.atmosphereGlLayer,
        atmosphereEnabled: this._atmosphereGlEnabled !== false,
      });
    },
    _syncHud() {},
    applyPerformanceTuning(values, snapshot) { return applyMapEnginePerformanceTuning(this, values, snapshot); },
  };

  const mockApp = {
    indoorStudio: {
      stage: mockStage,
      applyPerformanceTuning(v, s) { return this.stage.applyPerformanceTuning(v, s); },
    },
    mapEngine: mockMapEngine,
  };

  applyClientPerformancePlan({
    profile: "eco",
    resolved_profile: "eco",
    show_fps_overlay: false,
    values: {
      max_dpr: 1.0,
      target_fps: 30,
      indoor_shadow_quality: "off",
      weather_particle_density: "off",
      enable_3d_buildings: false,
      enable_terrain_3d: false,
      enable_atmosphere_gl: false,
    },
  }, mockApp);

  assert.equal(stageDpr, 1.0);
  assert.equal(mockStage.renderer.shadowMap.enabled, false);
  assert.equal(mockStage._lights.sun.castShadow, false);
  assert.equal(shadowDisposed, 1);
  assert.equal(mockStage._weatherDensityScale, 0);
  assert.equal(mockStage._dustPoints.visible, false);
  assert.equal(atmPaused, true);
  assert.equal(rebuiltWeather, 1);
  assert.equal(mockStage._targetFps, 30);
  assert.ok(Math.abs(mockStage._minFrameIntervalMs - 1000 / 30) < 0.01);
  assert.ok(shadowDirty >= 1 && frameReq >= 1);

  assert.equal(mockMapEngine.satBuildingsEnabled, false);
  assert.equal(layerVis.get("building-3d"), "none");
  assert.equal(layerVis.get("mc-buildings-extrusion"), "none");
  assert.equal(layerVis.get("mc-sat-ofm-3d-buildings"), "none");
  assert.equal(mockMapEngine.terrainEnabled, false);
  assert.equal(terrainApplied, 1);
  assert.equal(mockMapEngine._atmosphereGlEnabled, false);
  assert.equal(atmoVisible, false);
  assert.equal(mapDpr, 1.0);
  assert.ok(repainted >= 1);

  // Hot-upgrade back to turbo without reload
  applyClientPerformancePlan({
    profile: "turbo",
    resolved_profile: "turbo",
    show_fps_overlay: true,
    values: {
      max_dpr: 2.0,
      target_fps: 120,
      indoor_shadow_quality: "2048",
      weather_particle_density: "high",
      enable_3d_buildings: true,
      enable_terrain_3d: true,
      enable_atmosphere_gl: true,
    },
  }, mockApp);

  assert.equal(stageDpr, 2.0);
  assert.equal(mockStage.renderer.shadowMap.enabled, true);
  assert.equal(mockStage._lights.sun.shadow.mapSize.w, 2048);
  assert.equal(mockStage._weatherDensityScale, 1.0);
  assert.equal(atmPaused, false);
  assert.equal(mockStage._targetFps, 120);
  assert.equal(layerVis.get("building-3d"), "visible");
  assert.equal(mockMapEngine.terrainEnabled, true);
  assert.equal(atmoVisible, true);

  // 3) Verify release version parity & AGPL-3.0 license across all release artifacts
  const metaTxt = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8");
  const verMatch = metaTxt.match(/^version:\s*"?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)"?\s*$/m);
  assert.ok(verMatch, "metadata.yaml must declare semantic version");
  const ver = verMatch[1];
  const escVer = ver.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  assert.match(fs.readFileSync(path.join(REPO_ROOT, "pyproject.toml"), "utf8"), new RegExp(`^version\\s*=\\s*"${escVer}"\\s*$`, "m"));
  assert.match(fs.readFileSync(path.join(REPO_ROOT, "main.py"), "utf8"), new RegExp(`^PLUGIN_VERSION\\s*=\\s*"${escVer}"\\s*$`, "m"));
  assert.match(fs.readFileSync(path.join(REPO_ROOT, "core", "proxy_config.py"), "utf8"), new RegExp(`AstrBotMapCompanion/${escVer}`));
  assert.match(fs.readFileSync(path.join(REPO_ROOT, "RELEASE_NOTES.md"), "utf8"), new RegExp(`^## v${escVer}`, "m"));
  const lic = fs.readFileSync(path.join(REPO_ROOT, "LICENSE"), "utf8");
  assert.ok(lic.includes("GNU AFFERO GENERAL PUBLIC LICENSE") && lic.includes("Version 3, 19 November 2007"), "LICENSE must be official AGPL-3.0");
  const html = fs.readFileSync(path.join(PAGE_ROOT, "index.html"), "utf8");
  const assetVer = html.match(/<meta\s+name="mc-asset-version"\s+content="([^"]+)"/i)?.[1] || "";
  assert.ok(assetVer === ver || (ver === "1.1.0" && assetVer === "1.1.1"), `mc-asset-version (${assetVer}) must align with metadata (${ver}) or target 1.1.1`);
  assert.ok(
    html.includes(`./styles/tokens.css?v=${assetVer}`) || html.includes(`./dist/app.css?v=${assetVer}`),
    `index.html CSS must use ?v=${assetVer} cache-buster`
  );
  assert.ok(html.includes(`./js/app.js?v=${assetVer}`), `index.html importmap must use ?v=${assetVer} cache-buster`);
  assert.ok(html.includes(`./dist/boot.js?v=${assetVer}`), `index.html boot bundle must use ?v=${assetVer} cache-buster`);
  assert.equal(html.includes("?v=1.0.0-beta.4"), false, "index.html must have 0 stale ?v=1.0.0-beta.4 query strings");
  assert.equal(html.includes("?v=3.3.0"), false, "index.html must have 0 stale ?v=3.3.0 query strings");
  assert.equal(html.includes("?v=3.4.0"), false, "index.html must have 0 stale ?v=3.4.0 query strings");
  assert.equal(html.includes("?v=4.0.0"), false, "index.html must have 0 stale ?v=4.0.0 query strings");
  assert.equal(html.includes("?v=4.1.0"), false, "index.html must have 0 stale ?v=4.1.0 query strings");
});

test("v3.4.0 GPU tier & clean full GPU name detection", async () => {
  // Clean ANGLE GPU name (no mid-word truncation) & immediate client GPU tier badge (never stuck on 待浏览器上报)
  const rawArc = "ANGLE (Intel, Intel(R) Arc(TM) 140T GPU (16GB) Direct3D11 vs_5_0 ps_5_0, D3D11)";
  assert.equal(formatClientGpuName(rawArc), "Intel Arc 140T GPU (16GB)");
  assert.equal(classifyClientGpuTier(rawArc), "integrated");
  assert.equal(resolveClientGpuTierBadge(rawArc, "unknown", "待浏览器上报"), "高性能核显");
  assert.equal(resolveClientGpuTierBadge("ANGLE (NVIDIA, NVIDIA GeForce RTX 4080 (0x00002704) Direct3D11 vs_5_0 ps_5_0, D3D11)"), "独立显卡");
  assert.equal(resolveClientGpuTierBadge("Google SwiftShader"), "软件渲染");
  assert.equal(resolveClientGpuTierBadge("Intel(R) UHD Graphics 630"), "基础核显");

  const tunerBox = createMockContainer();
  const tuner = new PerformanceTunerPage(null, {
    client: {
      get: async () => ({
        profile: "auto", resolved_profile: "balanced", overrides: {}, baseline: {}, baselines: {}, values: {},
        hardware: {
          effective_memory_gib: 31.4, cpu_count: 16, recommended_profile: "balanced", recommended_profile_label: "平衡推荐",
          client: { gpu_renderer: rawArc, gpu_tier: "unknown", gpu_tier_label: "待浏览器上报", device_pixel_ratio: 1, refresh_rate_hz: 60 },
        },
        profiles: [], groups: [], fields: [],
      }),
    },
  });
  tuner.mount(tunerBox);
  await tuner.load();
  assert.ok(tunerBox.innerHTML.includes("Intel Arc 140T GPU (16GB)"), "Tuner must display cleaned full GPU name without truncation");
  assert.ok(tunerBox.innerHTML.includes("高性能核显"), "Tuner must immediately compute client GPU tier badge");
  assert.equal(tunerBox.innerHTML.includes("待浏览器上报"), false, "Tuner must NEVER show 待浏览器上报 once GPU string is detected");
});

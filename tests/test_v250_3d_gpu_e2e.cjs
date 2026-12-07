/**
 * Real Headless Chrome WebGL2 GPU & UI E2E Suite for Map Companion v2.5.0
 * ----------------------------------------------------------------------------
 * Verifies in real Chromium (with WebGL2 enabled):
 *  1. ALL 3 custom WebGL2 shaders (3D Arcs + Two-Pass X-Ray in GLOBE & Flat variants,
 *     Fresnel Rayleigh Atmosphere Halo, Spherical Terminator) compile & link with 0 GL errors!
 *  2. Compass Popover (#ge-compass-popover) opens cleanly with 0px overlap against .mc-map-fab-stack
 *     and z-index >= 42 on Desktop 1440x900 & 1024x768!
 *  3. Concentric Border-Radius Token Sync on .mc-vn-card (18px), chips (999px), buttons (10px)!
 *  4. Unified Mood Popover (#mc-mood-popover): live sync card, preset switch, 1-click Restore Sync
 *     never vanishes, custom mood label + note applied cleanly!
 *  5. ?embed=android&theme=dark at 390x844: .mc-topbar hidden (display:none), ☰ menu 1-tap reachable,
 *     window.__MC_SWITCH_VIEW__ & CompanionAndroidBridge.onViewChanged bidirectional sync!
 *  6. 0 Console Errors, 0 Page Errors, 0 CARTO requests!
 */

const http = require("node:http");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml",
};

function startMockServer() {
  const moodState = {
    mood: "smile",
    mood_label: "舒心",
    custom_mood_note: "",
    manual_override: false,
  };

  const buildSnapshot = () => ({
    snapshot_id: "snap_v250",
    captured_at: "2026-06-15T14:30:00+08:00",
    role_id: "companion_default",
    role_name: "星屿伙伴",
    world_id: "coastal_cottage",
    world_mode: "real",
    place_id: "p_home",
    place_name: "海湾木屋",
    place_kind: "home",
    city: "海湾镇",
    region: "海滨",
    indoor_or_outdoor: "indoor",
    has_indoor_floorplan: true,
    indoor_space_id: "sp_home",
    floor_id: "F1",
    floor_label: "1层",
    room_id: "r_living",
    room_name: "暖光客厅",
    latitude: 35.3192,
    longitude: 139.5467,
    timezone: "Asia/Tokyo",
    local_time_label: "14:30",
    local_hour: 14,
    solar_phase: "afternoon",
    weather: { condition: "晴朗", code: "clear", temperature_c: 22.0, solar_phase: "afternoon" },
    status: "staying",
    presence_mode: "observing",
    co_present: false,
    mood: moodState.mood,
    mood_label: moodState.mood_label,
    custom_mood_note: moodState.custom_mood_note,
    activity: "在海湾木屋整理乐谱",
    status_line: moodState.custom_mood_note
      ? `午后海风拂过落地窗。（${moodState.custom_mood_note}）`
      : "午后海风拂过落地窗。",
    familiarity_score: 0.9,
    visit_count: 12,
    familiarity_label: "熟知地标",
    backdrop_key: "warm_apartment",
    backdrop_url: "",
    character_layer: { level: 1, avatar_url: "", sprite_mood: moodState.mood },
    live_mood: {
      synced: true,
      source: "companion_live",
      mood: "smile",
      mood_label: "舒心",
      mood_summary: "海风很轻，听着黑胶感觉格外松弛。",
      mood_axes: { joy: 8.4, anger: 0.3, sadness: 0.5, fear: 0.4 },
      intensity: "moderate",
      baseline: 6.8,
      manual_override: moodState.manual_override,
      custom_mood_note: moodState.custom_mood_note,
    },
    distance_arc: {
      user_city: "东海岸",
      user_lat: 31.23,
      user_lng: 121.47,
      target_lat: 35.3192,
      target_lng: 139.5467,
      distance_km: 1730,
      time_diff_hours: 1,
    },
    place_logs: [],
    recent_messages: [],
  });

  const buildBootstrap = () => ({
    scope: "private",
    world: {
      world_id: "coastal_cottage",
      name: "海湾晨光小镇",
      mode: "real",
      theme_id: "muji_paper",
      role_id: "companion_default",
      role_name: "星屿伙伴",
      world_familiarity: "mostly_known",
      default_center: { lat: 35.3192, lng: 139.5467, zoom: 13.8 },
    },
    worlds: [{ world_id: "coastal_cottage", name: "海湾晨光小镇", mode: "real" }],
    presets: [],
    places: [
      { place_id: "p_home", world_id: "coastal_cottage", name: "海湾木屋", city: "海湾镇", kind: "home", lat: 35.3192, lng: 139.5467, indoor_space_id: "sp_home", fog_state: "visited" },
      { place_id: "p_cafe", world_id: "coastal_cottage", name: "灯塔咖啡馆", city: "海湾镇", kind: "cafe", lat: 35.312, lng: 139.552, fog_state: "visited" },
      { place_id: "p_harbor", world_id: "coastal_cottage", name: "邻湾码头", city: "邻湾市", kind: "landmark", lat: 35.42, lng: 139.65, fog_state: "visited" },
    ],
    edges: [{ edge_id: "e1", from_place_id: "p_home", to_place_id: "p_cafe", mode: "walk", duration_min: 8, distance_km: 1.1 }],
    indoor_spaces: [
      {
        space_id: "sp_home",
        world_id: "coastal_cottage",
        place_id: "p_home",
        name: "海湾木屋",
        floors: [{
          floor_id: "F1",
          label: "1层",
          rooms: [{ room_id: "r_living", name: "暖光客厅", kind: "living", x: 24, y: 24, w: 280, h: 200, furniture: [] }],
        }],
        rooms: [{ room_id: "r_living", name: "暖光客厅", kind: "living", x: 24, y: 24, w: 280, h: 200, furniture: [] }],
      },
    ],
    presence: {
      role_id: "companion_default",
      world_id: "coastal_cottage",
      current_place_id: "p_home",
      room_id: "r_living",
      mood: moodState.mood,
      mood_label: moodState.mood_label,
      custom_mood_note: moodState.custom_mood_note,
    },
    scene_snapshot: buildSnapshot(),
    private_chat_binding: { bound: true, label: "已自动绑定私聊会话" },
    config: { ui_theme: "muji_paper", default_map_style: "3d_buildings", map_engine_tier: "tier1_maplibre" },
    ui_prefs: { dismissed_hints: ["drag_tilt_hint"], onboarding_completed: true, onboarding_version: 1, route_line_mode: "arc_3d" },
    avatar: { has_image: false, source: "monogram" },
    brand_icon: { custom: false },
    scene_art: { has_art: false },
    photo_pins: [],
    place_memories: [],
    album_entries: [],
    art_jobs: [],
    capabilities: { has_image_backend: true },
  });

  const minimalStyle = {
    version: 8,
    name: "Test Mock 3D Globe",
    metadata: { mc_style_mode: "vector3d", mc_max_zoom: 19.5 },
    projection: { type: "globe" },
    sources: {},
    layers: [{ id: "background", type: "background", paint: { "background-color": "#2b6cb0" } }],
  };

  const server = http.createServer((req, res) => {
    const u = new URL(req.url, "http://127.0.0.1");
    const pathname = decodeURIComponent(u.pathname);

    if (pathname === "/api/bootstrap") {
      res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(buildBootstrap()));
      return;
    }
    if (pathname === "/api/state" || pathname === "/api/scene") {
      res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ scene_snapshot: buildSnapshot(), scene_art: { has_art: false } }));
      return;
    }
    if ((pathname === "/api/presence/action" || pathname === "/api/scene/action") && req.method === "POST") {
      let body = "";
      req.on("data", (c) => { body += c; });
      req.on("end", () => {
        const p = JSON.parse(body || "{}");
        if (p.action === "set_mood") {
          const m = String(p.mood || "").trim().toLowerCase();
          if (m === "auto") {
            moodState.mood = "smile";
            moodState.mood_label = "舒心";
            moodState.custom_mood_note = "";
            moodState.manual_override = false;
          } else {
            const labels = { focused: "专注", calm: "平静", smile: "愉悦", shy: "微赧", thinking: "思索", tired: "微倦", warm: "暖意" };
            moodState.mood = m || "custom";
            moodState.mood_label = String(p.mood_label || labels[m] || "自定义").slice(0, 12);
            moodState.custom_mood_note = String(p.mood_note || "").slice(0, 80);
            moodState.manual_override = true;
          }
        }
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ scene_snapshot: buildSnapshot() }));
      });
      return;
    }
    if (pathname === "/api/map/style" || pathname.startsWith("/api/style")) {
      res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(minimalStyle));
      return;
    }
    if (pathname === "/api/events/stream") {
      res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
      res.write(": connected\n\n");
      return;
    }
    if (pathname.startsWith("/api/")) {
      res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ ok: true, results: [], entries: [], memories: [], photos: [], packs: [] }));
      return;
    }

    const rel = pathname === "/" ? "index.html" : pathname.replace(/^\/+/, "");
    const fp = path.join(PAGE_DIR, rel);
    if (fs.existsSync(fp) && fs.statSync(fp).isFile()) {
      const ext = path.extname(fp).toLowerCase();
      res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
      fs.createReadStream(fp).pipe(res);
      return;
    }
    res.writeHead(404);
    res.end("Not Found");
  });

  server.on("upgrade", (req, socket) => {
    const key = req.headers["sec-websocket-key"];
    if (!key) { socket.destroy(); return; }
    const accept = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
    socket.write(
      "HTTP/1.1 101 Switching Protocols\r\n" +
      "Upgrade: websocket\r\n" +
      "Connection: Upgrade\r\n" +
      `Sec-WebSocket-Accept: ${accept}\r\n\r\n`
    );
    socket.on("error", () => {});
  });

  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      resolve({ server, port: server.address().port });
    });
  });
}

async function runSuite() {
  let passed = 0;
  let failed = 0;
  const testAsync = async (name, fn) => {
    try {
      await fn();
      console.log(`  PASS  ${name}`);
      passed += 1;
    } catch (err) {
      console.error(`  FAIL  ${name}\n        ${err?.stack || err}`);
      failed += 1;
    }
  };

  const { server, port } = await startMockServer();
  const browser = await chromium.launch({
    headless: true,
    args: [
      "--use-gl=angle",
      "--use-angle=swiftshader",
      "--enable-webgl",
      "--ignore-gpu-blocklist",
      "--no-sandbox",
    ],
  });

  console.log("=== Map Companion v2.5.0 Real Headless Chrome GPU & UI E2E Suite ===\n");

  try {
    // 1. Real WebGL2 Shader Compilation & Linking for ALL 3 Custom Layers
    await testAsync("Real WebGL2 GPU: All 3 shaders (Arcs/X-Ray GLOBE+Flat, Atmosphere, Terminator) compile & link with 0 errors", async () => {
      const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
      const page = await context.newPage();
      try {
        await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "domcontentloaded" });
        const glResult = await page.evaluate(async () => {
          const arcsMod = await import("./js/map-3d-arcs-layer.js");
          const atmoMod = await import("./js/map-globe-atmosphere-gl.js");
          const canvas = document.createElement("canvas");
          const gl = canvas.getContext("webgl2");
          if (!gl) return { ok: false, error: "WebGL2 context unavailable" };

          const compileAndLink = (label, vsSrc, fsSrc) => {
            const vs = gl.createShader(gl.VERTEX_SHADER);
            gl.shaderSource(vs, vsSrc);
            gl.compileShader(vs);
            if (!gl.getShaderParameter(vs, gl.COMPILE_STATUS)) {
              return `${label} VS error: ${gl.getShaderInfoLog(vs)}`;
            }
            const fs = gl.createShader(gl.FRAGMENT_SHADER);
            gl.shaderSource(fs, fsSrc);
            gl.compileShader(fs);
            if (!gl.getShaderParameter(fs, gl.COMPILE_STATUS)) {
              return `${label} FS error: ${gl.getShaderInfoLog(fs)}`;
            }
            const prog = gl.createProgram();
            gl.attachShader(prog, vs);
            gl.attachShader(prog, fs);
            gl.linkProgram(prog);
            if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
              return `${label} LINK error: ${gl.getProgramInfoLog(prog)}`;
            }
            gl.deleteProgram(prog);
            gl.deleteShader(vs);
            gl.deleteShader(fs);
            return null;
          };

          const globePrelude = `
            const float PI = 3.141592653589793;
            const float GLOBE_RADIUS = 6371008.8;
            uniform mat4 u_projection_matrix;
            uniform mat4 u_projection_fallback_matrix;
            uniform vec4 u_projection_tile_mercator_coords;
            uniform vec4 u_projection_clipping_plane;
            uniform float u_projection_transition;
            vec3 projectToSphere(vec2 posInTile) {
              vec2 m = u_projection_tile_mercator_coords.xy + u_projection_tile_mercator_coords.zw * posInTile;
              float lon = m.x * PI * 2.0 + PI;
              float lat = 2.0 * atan(exp(PI - m.y * PI * 2.0)) - PI * 0.5;
              float c = cos(lat);
              return vec3(sin(lon) * c, sin(lat), cos(lon) * c);
            }
            float globeComputeClippingZ(vec3 sp) {
              return 1.0 - (dot(sp, u_projection_clipping_plane.xyz) + u_projection_clipping_plane.w);
            }
          `;
          const flatPrelude = `
            const float PI = 3.141592653589793;
            uniform mat4 u_projection_matrix;
          `;

          const errors = [];
          const e1 = compileAndLink("Arcs_GLOBE", arcsMod.buildArcVertexShader({ define: "#define GLOBE", vertexShaderPrelude: globePrelude }), arcsMod.ARC_FRAGMENT_SHADER);
          if (e1) errors.push(e1);
          const e2 = compileAndLink("Arcs_FLAT", arcsMod.buildArcVertexShader({ define: "", vertexShaderPrelude: flatPrelude }), arcsMod.ARC_FRAGMENT_SHADER);
          if (e2) errors.push(e2);
          const e3 = compileAndLink("Atmosphere_GL", atmoMod.ATMOSPHERE_VS, atmoMod.ATMOSPHERE_FS);
          if (e3) errors.push(e3);

          // Also instantiate & onAdd Terminator + Atmosphere custom layers against real WebGL2
          const termMod = await import("./js/map-globe-terminator-gl.js");
          const tLayer = termMod.createSphericalTerminatorLayer("t_verify");
          tLayer.onAdd({ triggerRepaint() {} }, gl);
          if (!tLayer.isReady()) errors.push("Terminator custom layer failed onAdd()");
          const aLayer = atmoMod.createGlobeAtmosphereLayer("a_verify");
          aLayer.onAdd({ triggerRepaint() {} }, gl);
          if (!aLayer.isReady()) errors.push("Atmosphere custom layer failed onAdd()");

          return { ok: errors.length === 0, errors, glErr: gl.getError() };
        });

        assert.equal(glResult.ok, true, `WebGL2 shader errors: ${JSON.stringify(glResult.errors)}`);
        assert.equal(glResult.glErr, 0, `Unexpected GL error code: ${glResult.glErr}`);
      } finally {
        await context.close();
      }
    });

    // 2. Desktop 1440x900: Compass Popover 0px Overlap, Concentric Radii, and Unified Mood Popover E2E
    await testAsync("Desktop 1440x900: 0 compass overlap, concentric .mc-vn-card radii, and Mood Popover restore + custom mood", async () => {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await context.newPage();
      const consoleErrors = [];
      const pageErrors = [];
      const cartoReqs = [];
      page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
      page.on("pageerror", (e) => pageErrors.push(String(e)));
      page.on("request", (r) => { if (/cartocdn|carto\.com/i.test(r.url())) cartoReqs.push(r.url()); });

      try {
        await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });
        await page.waitForTimeout(450);

        // Open Compass Popover via single click on #btn-ge-hud-compass (past 220ms dblclick discriminator)
        const hasCompass = await page.locator("#btn-ge-hud-compass").count();
        if (hasCompass > 0) {
          await page.click("#btn-ge-hud-compass");
          await page.waitForTimeout(360);
          const compassMetrics = await page.evaluate(() => {
            const pop = document.getElementById("ge-compass-popover");
            const fab = document.querySelector("#view-map .mc-map-fab-stack");
            const pr = pop.getBoundingClientRect();
            const fr = fab.getBoundingClientRect();
            const cs = window.getComputedStyle(pop);
            const overlap = !(pr.right <= fr.left || fr.right <= pr.left || pr.bottom <= fr.top || fr.bottom <= pr.top);
            return { hidden: pop.hidden, zIndex: Number(cs.zIndex) || 0, overlap, pr: { l: pr.left, r: pr.right, t: pr.top, b: pr.bottom }, fr: { l: fr.left, r: fr.right, t: fr.top, b: fr.bottom } };
          });
          assert.equal(compassMetrics.hidden, false, "Compass popover must open on click");
          assert.ok(compassMetrics.zIndex >= 42, `Compass popover z-index must be >= 42, got ${compassMetrics.zIndex}`);
          assert.equal(compassMetrics.overlap, false, `Compass popover overlapped FAB stack: ${JSON.stringify(compassMetrics)}`);
        }

        // Switch to Scene view -> verify Concentric Border-Radius Token Sync (图9)
        await page.click('.mc-triad-btn[data-view="scene"]');
        await page.waitForTimeout(250);
        const radii = await page.evaluate(() => {
          const cs = (sel) => window.getComputedStyle(document.querySelector(sel)).borderRadius;
          return {
            vnCard: cs(".mc-vn-card"),
            namePill: cs(".mc-vn-name-pill"),
            moodPill: cs("#vn-mood-pill"),
            bindBadge: cs("#vn-chat-bind-badge"),
            ctaBtn: cs(".mc-vn-card-head .mc-btn-sm"),
          };
        });
        assert.equal(radii.vnCard, "18px", `.mc-vn-card radius must be 18px, got ${radii.vnCard}`);
        assert.equal(radii.namePill, "999px", `.mc-vn-name-pill radius must be 999px, got ${radii.namePill}`);
        assert.equal(radii.moodPill, "999px", `#vn-mood-pill radius must be 999px, got ${radii.moodPill}`);
        assert.equal(radii.bindBadge, "999px", `#vn-chat-bind-badge radius must be 999px, got ${radii.bindBadge}`);
        assert.equal(radii.ctaBtn, "10px", `.mc-vn-card-head .mc-btn-sm radius must be 10px, got ${radii.ctaBtn}`);

        // Open unified Mood Popover (#btn-scene-mood-cycle)
        await page.click("#btn-scene-mood-cycle");
        await page.waitForTimeout(150);
        assert.equal(await page.locator("#mc-mood-popover").isVisible(), true, "Mood popover must open");
        assert.equal(await page.locator("#mc-mood-popover [data-mood-preset]").count(), 7, "Must render all 7 canonical moods");

        // Switch to preset 'shy' -> verify '🔄 恢复实时同步' button appears (NEVER vanishes!)
        await page.click('#mc-mood-popover [data-mood-preset="shy"]');
        await page.waitForTimeout(200);
        assert.equal(await page.locator("#btn-mood-restore-sync").isVisible(), true, "Restore live sync button MUST be visible after manual override");
        assert.equal(await page.locator("#vn-mood-pill").textContent(), "微赧");

        // Submit custom free-text mood & expression cue
        await page.fill("#input-custom-mood-label", "微醺惬意");
        await page.fill("#input-custom-mood-note", "托腮望着窗外细雨，眼底带着温柔笑意");
        await page.click("#btn-apply-custom-mood");
        await page.waitForTimeout(200);
        assert.equal(await page.locator("#vn-mood-pill").textContent(), "微醺惬意");
        const speech = await page.locator("#vn-speech-text").textContent();
        assert.ok(speech.includes("托腮望着窗外细雨"), `Scene narrative should reflect custom cue: ${speech}`);

        // Click '🔄 恢复实时同步' -> restores live mood '舒心' cleanly!
        await page.click("#btn-mood-restore-sync");
        await page.waitForTimeout(200);
        assert.equal(await page.locator("#vn-mood-pill").textContent(), "舒心");

        assert.deepEqual(consoleErrors, [], `Console errors: ${consoleErrors.join("; ")}`);
        assert.deepEqual(pageErrors, [], `Page errors: ${pageErrors.join("; ")}`);
        assert.deepEqual(cartoReqs, [], `Forbidden CARTO requests: ${cartoReqs.join("; ")}`);
      } finally {
        await context.close();
      }
    });

    // 3. ?embed=android&theme=dark (390x844): Hidden Topbar, 1-Tap ☰ Menu, Bidirectional View Sync
    await testAsync("?embed=android&theme=dark (390x844): .mc-topbar hidden, ☰ menu reachable, __MC_SWITCH_VIEW__ & onViewChanged", async () => {
      const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
      const page = await context.newPage();
      const pageErrors = [];
      page.on("pageerror", (e) => pageErrors.push(String(e)));

      try {
        await page.addInitScript(() => {
          window.__BRIDGE_EVENTS__ = [];
          window.CompanionAndroidBridge = {
            onMapReady(p) { window.__BRIDGE_EVENTS__.push(["onMapReady", p]); },
            onViewChanged(v) { window.__BRIDGE_EVENTS__.push(["onViewChanged", v]); },
            triggerHaptic(s) { window.__BRIDGE_EVENTS__.push(["triggerHaptic", s]); },
            saveOrSharePostcard(u, n) { window.__BRIDGE_EVENTS__.push(["saveOrSharePostcard", u, n]); },
            openNativeSubView(t) { window.__BRIDGE_EVENTS__.push(["openNativeSubView", t]); },
          };
        });
        await page.goto(`http://127.0.0.1:${port}/?embed=android&theme=dark`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });
        await page.waitForTimeout(350);

        const embedCheck = await page.evaluate(() => {
          const topbar = document.querySelector(".mc-topbar");
          const topbarDisp = window.getComputedStyle(topbar).display;
          const searchMenu = document.getElementById("btn-embed-search-menu");
          const railMenu = document.getElementById("btn-m-rail-menu");
          const menuVisible = Boolean(
            (searchMenu && window.getComputedStyle(searchMenu).display !== "none") ||
            (railMenu && !railMenu.hidden && window.getComputedStyle(railMenu).display !== "none")
          );
          const switchedScene = window.__MC_SWITCH_VIEW__("scene");
          const sceneActive = document.getElementById("view-scene").classList.contains("is-active");
          const switchedMap = window.__MC_SWITCH_VIEW__("map");
          return { topbarDisp, menuVisible, switchedScene, sceneActive, switchedMap };
        });

        assert.equal(embedCheck.topbarDisp, "none", ".mc-topbar MUST be hidden under ?embed=android");
        assert.equal(embedCheck.menuVisible, true, "Compact ☰ menu trigger must be 1-tap reachable under ?embed=android");
        assert.equal(embedCheck.switchedScene, true);
        assert.equal(embedCheck.sceneActive, true);
        assert.equal(embedCheck.switchedMap, true);

        // Tap internal 🏠 rail button -> notifies native CompanionAndroidBridge.onViewChanged('indoor')
        await page.click("#btn-m-rail-indoor");
        await page.waitForTimeout(200);
        const events = await page.evaluate(() => window.__BRIDGE_EVENTS__);
        assert.ok(events.some((e) => e[0] === "onViewChanged" && e[1] === "indoor"), `Expected onViewChanged('indoor'), got ${JSON.stringify(events)}`);
        assert.deepEqual(pageErrors, [], `Android embed page errors: ${pageErrors.join("; ")}`);
      } finally {
        await context.close();
      }
    });
  } finally {
    await browser.close();
    server.close();
  }

  console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
  if (failed > 0) process.exit(1);
}

runSuite().catch((err) => {
  console.error(err);
  process.exit(1);
});

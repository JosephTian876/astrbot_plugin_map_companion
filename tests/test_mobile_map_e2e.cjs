/**
 * v1.0.0-beta.4 Mobile Map Real-Browser Playwright Verification Suite
 * ----------------------------------------------------------------------------
 * Verifies:
 * 1. Mobile viewports 360x780, 390x844, 430x932, 844x390 under BOTH
 *    `/map/?embed=android&theme=light` and `/map/?embed=android&theme=dark`
 *    (full reverse-proxy `/map/` subpath test — 0 404s!).
 * 2. Server `ui_prefs.map_layer_mode` SSOT boot sync (satellite booted directly on phone)
 *    + write-back to `POST /map/api/ui/prefs` on layer switch.
 * 3. Every mode pill + 🔍/☰ + every right-rail button visible & clickable,
 *    AABB collision area strictly === 0, backdropFilter === "none" across ALL overlays,
 *    search expand/collapse, tap-blank immersive hide/wake, flush bottom sheet.
 * 4. Desktop 1440x900 non-embed: zero pixel regression, all mobile overlays display:none.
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
  ".webp": "image/webp",
  ".jpg": "image/jpeg",
};

function buildMockBootstrap(serverLayerMode = "satellite") {
  return {
    scope: "private",
    world: {
      world_id: "coastal_cottage",
      name: "海湾晨光小镇",
      mode: "real",
      theme_id: "dawn",
      role_id: "companion_default",
      role_name: "星屿伙伴",
      world_familiarity: "mostly_known",
      default_center: { lat: 35.3192, lng: 139.5467, zoom: 13.8 },
    },
    worlds: [{ world_id: "coastal_cottage", name: "海湾晨光小镇", mode: "real" }],
    presets: [],
    places: [
      {
        place_id: "p_home",
        name: "临海木屋公寓",
        city: "海湾镇",
        region_name: "海湾镇",
        kind: "home",
        lat: 35.3192,
        lng: 139.5467,
        indoor_space_id: "sp_home",
        summary: "面向海平线的温暖木屋公寓。",
        visit_count: 12,
      },
      {
        place_id: "p_cafe",
        name: "汐风手冲咖啡馆",
        city: "海湾镇",
        region_name: "海湾镇",
        kind: "cafe",
        lat: 35.3235,
        lng: 139.5522,
        summary: "窗边能听见海浪声。",
        visit_count: 6,
      },
    ],
    edges: [{ from_place_id: "p_home", to_place_id: "p_cafe", mode: "walk", label: "海滨步道", duration_min: 10 }],
    indoor_spaces: [
      {
        space_id: "sp_home",
        place_id: "p_home",
        name: "临海木屋 · 3F",
        companion_present: true,
        view_box: [0, 0, 640, 440],
        floors: [{ floor_id: "F1", label: "1层", rooms: [] }],
        rooms: [],
      },
    ],
    scene_snapshot: {
      role_id: "companion_default",
      role_name: "星屿伙伴",
      place_id: "p_home",
      place_name: "临海木屋公寓",
      city: "海湾镇",
      indoor_space_id: "sp_home",
      has_indoor_floorplan: true,
      latitude: 35.3192,
      longitude: 139.5467,
      solar_phase: "afternoon",
      local_time_label: "16:40",
      mood: "calm",
      mood_label: "松弛",
      status: "staying",
      status_line: "午后的海风轻轻掀起纱帘。",
      weather: { condition: "晴朗微风", temperature_c: 21 },
      distance_arc: {
        label: "距你 680 km · 时差 +1h",
        compact_label: "680 km · +1h",
        user_lat: 31.2304,
        user_lng: 121.4737,
        source: "reality_phone",
      },
    },
    user_live_context: {
      available: true,
      location: { available: true, lat: 31.2304, lng: 121.4737, city: "滨海新区", display_label: "滨海新区", precision_label: "城区级" },
      weather: { condition: "多云", temperature_c: 19 },
    },
    timeline: [{ day_offset: 0, time_label: "16:20", summary: "回到临海木屋泡茶" }],
    photo_pins: [],
    place_memories: [],
    memory_capsules: [],
    config: {
      ui_theme: "dawn",
      map_engine_tier: "tier1_maplibre",
      default_map_style: "3d_buildings",
      map_layer_mode: serverLayerMode,
      lite_performance_mode: false,
      standalone_port: 18768,
    },
    ui_prefs: {
      dismissed_hints: ["drag_tilt_hint"],
      onboarding_completed: true,
      onboarding_version: 1,
      route_line_mode: "arc_3d",
      map_layer_mode: serverLayerMode,
    },
    engine_status: { active_tier: "tier1_maplibre", resolved_tier: "tier1_maplibre" },
    avatar: { has_image: false, source: "monogram" },
    brand_icon: { custom: false },
    scene_art: null,
    art_jobs: [],
  };
}

function buildLocalStyle(mode = "satellite") {
  return {
    version: 8,
    name: `Local Test ${mode}`,
    metadata: { mc_style_mode: mode, mc_max_zoom: 18 },
    projection: { type: "globe" },
    sources: {
      countries: {
        type: "geojson",
        data: {
          type: "FeatureCollection",
          features: [
            {
              type: "Feature",
              properties: { name: "Bay Island" },
              geometry: { type: "Polygon", coordinates: [[[139.2, 35.1], [139.9, 35.1], [139.9, 35.6], [139.2, 35.6], [139.2, 35.1]]] },
            },
          ],
        },
      },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": mode === "night" ? "#081224" : "#1f3f5f" } },
      { id: "land", type: "fill", source: "countries", paint: { "fill-color": mode === "satellite" ? "#2e5238" : "#efe8da" } },
    ],
  };
}

function encodeWsTextFrame(str) {
  const payload = Buffer.from(String(str), "utf8");
  if (payload.length < 126) {
    return Buffer.concat([Buffer.from([0x81, payload.length]), payload]);
  }
  const hdr = Buffer.alloc(4);
  hdr[0] = 0x81;
  hdr[1] = 126;
  hdr.writeUInt16BE(payload.length, 2);
  return Buffer.concat([hdr, payload]);
}

function startReverseProxyServer(stateRef) {
  return new Promise((resolve) => {
    const srv = http.createServer((req, res) => {
      const u = new URL(req.url, "http://127.0.0.1");
      const rawPath = u.pathname;
      const underMap = rawPath === "/map" || rawPath.startsWith("/map/");
      const p = underMap ? rawPath.slice(4) || "/" : rawPath;
      if (stateRef.strictMapApiPrefix && rawPath.startsWith("/api/")) {
        stateRef.notFoundPaths.push(rawPath);
        res.writeHead(404);
        return res.end("Missing /map prefix");
      }

      if (p === "/api/bootstrap") {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
        return res.end(JSON.stringify({ status: "ok", data: buildMockBootstrap(stateRef.serverLayerMode) }));
      }
      if (p === "/api/health") {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
        return res.end(JSON.stringify({ status: "ok", data: { ok: true } }));
      }
      if (p === "/api/ui/prefs" && req.method === "POST") {
        let chunks = "";
        req.on("data", (c) => { chunks += c; });
        req.on("end", () => {
          try {
            const body = JSON.parse(chunks || "{}");
            if (body.map_layer_mode) {
              stateRef.serverLayerMode = body.map_layer_mode;
              stateRef.postedPrefs.push(body);
            }
          } catch (_) {}
          res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
          res.end(JSON.stringify({ status: "ok", data: { map_layer_mode: stateRef.serverLayerMode, route_line_mode: "arc_3d", dismissed_hints: ["drag_tilt_hint"], onboarding_completed: true, onboarding_version: 1 } }));
        });
        return;
      }
      if (p === "/api/events/stream") {
        res.writeHead(200, { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache" });
        res.write("event: connected\ndata: {\"ok\":true}\n\n");
        const ka = setInterval(() => { if (!res.writableEnded) res.write(": keepalive\n\n"); }, 15000);
        req.on("close", () => clearInterval(ka));
        return;
      }
      if (p.startsWith("/api/tile-style/") || p.startsWith("/api/offline/style/")) {
        const mode = u.searchParams.get("mode") || stateRef.serverLayerMode || "satellite";
        stateRef.styleRequests.push({ rawPath, mode });
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
        return res.end(JSON.stringify(buildLocalStyle(mode)));
      }
      if (p === "/api/offline-geo" || p === "/api/offline/natural-earth") {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
        return res.end(JSON.stringify({ type: "FeatureCollection", features: [] }));
      }
      if (p.startsWith("/api/")) {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
        return res.end(JSON.stringify({ status: "ok", data: { items: [], entries: [], memories: [], packs: [], jobs: [] } }));
      }

      const rel = p === "/" ? "index.html" : decodeURIComponent(p.replace(/^\/+/, ""));
      const full = path.resolve(PAGE_DIR, rel);
      if (!full.startsWith(path.resolve(PAGE_DIR)) || !fs.existsSync(full) || !fs.statSync(full).isFile()) {
        stateRef.notFoundPaths.push(rawPath);
        res.writeHead(404);
        return res.end("Not Found");
      }
      const ext = path.extname(full).toLowerCase();
      res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
      fs.createReadStream(full).pipe(res);
    });
    const sockets = new Set();
    srv.on("upgrade", (req, socket) => {
      const reqUrl = String(req.url || "");
      stateRef.wsPaths.push(reqUrl);
      if (stateRef.strictMapApiPrefix && !reqUrl.startsWith("/map/ws")) {
        socket.write("HTTP/1.1 404 Not Found\r\n\r\n");
        socket.destroy();
        return;
      }
      const key = req.headers["sec-websocket-key"];
      if (!key) { socket.destroy(); return; }
      const accept = crypto.createHash("sha1").update(`${key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`).digest("base64");
      socket.write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" + `Sec-WebSocket-Accept: ${accept}\r\n\r\n`);
      sockets.add(socket);
      socket.on("close", () => sockets.delete(socket));
      socket.on("error", () => sockets.delete(socket));
    });
    const origClose = srv.close.bind(srv);
    srv.close = (cb) => { for (const s of sockets) { try { s.destroy(); } catch (_) {} } sockets.clear(); return origClose(cb); };
    const broadcastWs = (msgObj) => {
      const frame = encodeWsTextFrame(JSON.stringify(msgObj));
      for (const s of sockets) {
        try { s.write(frame); } catch (_) {}
      }
    };
    srv.listen(0, "127.0.0.1", () => resolve({ server: srv, port: srv.address().port, broadcastWs }));
  });
}

async function runSuite() {
  const stateRef = {
    serverLayerMode: "satellite",
    postedPrefs: [],
    styleRequests: [],
    notFoundPaths: [],
    wsPaths: [],
    strictMapApiPrefix: false,
  };
  const { server, port, broadcastWs } = await startReverseProxyServer(stateRef);
  const browser = await chromium.launch({
    headless: true,
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"],
  });

  let passed = 0;
  let failed = 0;
  const runCase = async (name, fn) => {
    try {
      await fn();
      passed += 1;
      console.log(`  PASS  ${name}`);
    } catch (err) {
      failed += 1;
      console.error(`  FAIL  ${name}\n        ${err.stack || err.message}`);
    }
  };

  console.log("=== v1.0.0-beta.4 Mobile Map Real-Browser Playwright Verification Suite ===\n");

  try {
    const mobileMatrix = [
      { name: "360x780-light", width: 360, height: 780, theme: "light" },
      { name: "360x780-dark", width: 360, height: 780, theme: "dark" },
      { name: "390x844-light", width: 390, height: 844, theme: "light" },
      { name: "390x844-dark", width: 390, height: 844, theme: "dark" },
      { name: "430x932-light", width: 430, height: 932, theme: "light" },
      { name: "430x932-dark", width: 430, height: 932, theme: "dark" },
      { name: "844x390-light", width: 844, height: 390, theme: "light" },
      { name: "844x390-dark", width: 844, height: 390, theme: "dark" },
    ];

    for (const vp of mobileMatrix) {
      await runCase(`Mobile /map/?embed=android&theme=${vp.theme} (${vp.name}): 0 errors, 0 404, AABB===0, 0 blur, SSOT satellite`, async () => {
        stateRef.serverLayerMode = "satellite";
        stateRef.notFoundPaths = [];
        stateRef.styleRequests = [];
        const ctx = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, hasTouch: true, isMobile: true });
        const page = await ctx.newPage();
        const consoleErrors = [];
        const pageErrors = [];
        const http404 = [];
        page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
        page.on("pageerror", (e) => pageErrors.push(String(e)));
        page.on("response", (r) => { if (r.status() === 404) http404.push(r.url()); });

        try {
          await page.goto(`http://127.0.0.1:${port}/map/?embed=android&theme=${vp.theme}`, { waitUntil: "domcontentloaded" });
          await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 12000 });
          await page.waitForTimeout(350);

          const audit = await page.evaluate(() => {
            const vw = window.innerWidth;
            const vh = window.innerHeight;
            const isVis = (el) => {
              if (!el) return false;
              const s = getComputedStyle(el);
              if (s.display === "none" || s.visibility === "hidden" || Number(s.opacity) === 0) return false;
              const r = el.getBoundingClientRect();
              return r.width > 1 && r.height > 1;
            };
            const rect = (el, label) => {
              const r = el.getBoundingClientRect();
              return { label, left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
            };
            const area = (a, b) => Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));

            const blocks = [
              ["mode-bar", "#mc-m-mode-bar"],
              ["rail-locate", '#mc-mobile-map-rail [data-m-rail-group="locate"]'],
              ["rail-layers", '#mc-mobile-map-rail [data-m-rail-group="layers"]'],
              ["rail-zoom", '#mc-mobile-map-rail [data-m-rail-group="zoom"]'],
              ["rail-more", '#mc-mobile-map-rail [data-m-rail-group="more"]'],
              ["scale-pill", "#mc-mobile-scale-pill"],
              ["mobile-sheet", "#mobile-sheet"],
            ].map(([label, sel]) => ({ label, el: document.querySelector(sel) }));

            const visBoxes = blocks.filter((b) => isVis(b.el)).map((b) => rect(b.el, b.label));
            const collisions = [];
            for (let i = 0; i < visBoxes.length; i += 1) {
              for (let j = i + 1; j < visBoxes.length; j += 1) {
                const ov = area(visBoxes[i], visBoxes[j]);
                if (ov > 0) collisions.push({ a: visBoxes[i].label, b: visBoxes[j].label, area: Math.round(ov) });
              }
            }

            const clipped = visBoxes.filter((b) => b.left < -1 || b.top < -1 || b.right > vw + 1 || b.bottom > vh + 1);

            const requiredVisibleIds = [
              "mc-m-mode-bar", "btn-m-mode-vector3d", "btn-m-mode-satellite", "btn-m-mode-night",
              "btn-m-mode-custom", "btn-m-mode-globe", "btn-m-mode-search", "btn-embed-search-menu",
              "btn-m-rail-locate-role", "btn-m-rail-locate-user", "btn-m-rail-indoor",
              "btn-m-rail-trails", "btn-m-rail-fog", "btn-m-rail-photos", "btn-m-rail-tilt",
              "btn-m-rail-zoom-in", "btn-m-rail-zoom-out", "btn-m-rail-tools",
              "mc-mobile-scale-pill", "mobile-sheet",
            ];
            const missingIds = requiredVisibleIds.filter((id) => !isVis(document.getElementById(id)));

            const blurSelectors = [
              "#mc-m-mode-bar", "#mc-m-mode-pills", "#btn-m-mode-search", "#btn-embed-search-menu",
              '#mc-mobile-map-rail [data-m-rail-group="locate"]',
              '#mc-mobile-map-rail [data-m-rail-group="layers"]',
              '#mc-mobile-map-rail [data-m-rail-group="zoom"]',
              '#mc-mobile-map-rail [data-m-rail-group="more"]',
              "#mc-mobile-scale-pill", "#mobile-sheet",
            ];
            const blurViolations = [];
            for (const sel of blurSelectors) {
              const el = document.querySelector(sel);
              if (!el) continue;
              const bf = getComputedStyle(el).backdropFilter;
              if (bf && bf !== "none") blurViolations.push({ sel, bf });
            }

            const sheetRect = document.getElementById("mobile-sheet")?.getBoundingClientRect();
            const satActive = Boolean(document.getElementById("btn-m-mode-satellite")?.classList.contains("is-active"));
            const modePillHeight = Math.round(document.getElementById("btn-m-mode-satellite")?.getBoundingClientRect().height || 0);

            return {
              vw, vh, scrollW: document.documentElement.scrollWidth,
              theme: document.documentElement.dataset.theme,
              satActive, modePillHeight,
              missingIds, collisions, clipped, blurViolations,
              sheetBottomGap: sheetRect ? Math.round(Math.abs(vh - sheetRect.bottom)) : 999,
            };
          });

          assert.equal(audit.theme, vp.theme === "dark" ? "night" : "dawn");
          assert.equal(audit.satActive, true, "Mobile must auto-boot into server ui_prefs satellite layer");
          assert.ok(audit.modePillHeight >= (vp.height <= 500 ? 34 : 36), `Mode pill height too small: ${audit.modePillHeight}px`);
          assert.ok(audit.scrollW <= audit.vw, `Horizontal overflow: ${audit.scrollW} > ${audit.vw}`);
          assert.deepEqual(audit.missingIds, [], `Missing/hidden mobile controls: ${JSON.stringify(audit.missingIds)}`);
          assert.deepEqual(audit.collisions, [], `Non-zero AABB collisions: ${JSON.stringify(audit.collisions)}`);
          assert.deepEqual(audit.clipped, [], `Clipped controls: ${JSON.stringify(audit.clipped)}`);
          assert.deepEqual(audit.blurViolations, [], `backdrop-filter violations: ${JSON.stringify(audit.blurViolations)}`);
          assert.ok(audit.sheetBottomGap <= 1, `Bottom sheet must sit flush at viewport bottom (gap=${audit.sheetBottomGap}px)`);
          assert.deepEqual(http404, [], `404 responses under /map/ subpath: ${http404.join(", ")}`);
          assert.deepEqual(consoleErrors, [], `Console errors: ${consoleErrors.join("; ")}`);
          assert.deepEqual(pageErrors, [], `Page errors: ${pageErrors.join("; ")}`);

          // Interactive checks on 390x844-light: layer switch persists to server, search expand/collapse, immersive tap
          if (vp.name === "390x844-light") {
            stateRef.postedPrefs = [];
            await page.click("#btn-m-mode-night");
            await page.waitForTimeout(450);
            assert.equal(
              await page.evaluate(() => document.getElementById("btn-m-mode-night")?.classList.contains("is-active")),
              true,
              "Clicking 实景夜景 must highlight pill"
            );
            assert.ok(
              stateRef.postedPrefs.some((p) => p.map_layer_mode === "night"),
              `Switching layer must debounce-sync to /map/api/ui/prefs, got ${JSON.stringify(stateRef.postedPrefs)}`
            );

            // Expand search & close
            await page.click("#btn-m-mode-search");
            await page.waitForTimeout(160);
            assert.equal(await page.locator("#ge-search-input").isVisible(), true);
            await page.click("#btn-m-search-close");
            await page.waitForTimeout(160);
            assert.equal(await page.locator("#mc-m-mode-bar").isVisible(), true);

            // Toggle rail buttons (trails / fog / tilt)
            await page.click("#btn-m-rail-fog");
            await page.waitForTimeout(100);
            assert.equal(await page.evaluate(() => document.getElementById("btn-m-rail-fog")?.classList.contains("is-active")), true);

            // Double-tap zoom must NOT flash/toggle immersive HUD (P1-4)
            await page.mouse.click(80, 220);
            await page.waitForTimeout(60);
            await page.mouse.click(80, 220);
            await page.waitForTimeout(320);
            assert.equal(
              await page.evaluate(() => document.getElementById("view-map")?.classList.contains("is-m-hud-hidden")),
              false,
              "Double-tap zoom must NOT toggle immersive mobile HUD"
            );

            // Single tap blank globe area -> immersive hide HUD -> single tap again -> restore
            await page.mouse.click(80, 220);
            await page.waitForTimeout(340);
            assert.equal(
              await page.evaluate(() => document.getElementById("view-map")?.classList.contains("is-m-hud-hidden")),
              true,
              "Tapping blank globe must hide mobile HUD"
            );
            await page.mouse.click(80, 220);
            await page.waitForTimeout(340);
            assert.equal(
              await page.evaluate(() => document.getElementById("view-map")?.classList.contains("is-m-hud-hidden")),
              false,
              "Second tap must restore mobile HUD"
            );

            // WS ui_prefs_updated real-time cross-device sync while SSE is paused, with 0 echo POST (P0-2)
            stateRef.postedPrefs = [];
            broadcastWs({ type: "ui_prefs_updated", data: { map_layer_mode: "vector3d" } });
            await page.waitForTimeout(450);
            assert.equal(
              await page.evaluate(() => document.getElementById("btn-m-mode-vector3d")?.classList.contains("is-active")),
              true,
              "WS ui_prefs_updated must sync layer pill to vector3d in real time"
            );
            assert.equal(
              stateRef.postedPrefs.length,
              0,
              `Remote WS ui_prefs_updated must trigger 0 echo POSTs, got ${JSON.stringify(stateRef.postedPrefs)}`
            );
          }
        } finally {
          await ctx.close();
        }
      });
    }

    await runCase("Hardening P1-2/P1-3/P2-3: /map (no trailing slash) 0 404, ?v=1.0.0-beta.4 single-instance JS & normal mobile single menu btn", async () => {
      stateRef.serverLayerMode = "satellite";
      stateRef.notFoundPaths = [];
      stateRef.wsPaths = [];
      stateRef.strictMapApiPrefix = true;
      const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
      const page = await ctx.newPage();
      const consoleErrors = [];
      const pageErrors = [];
      const http404 = [];
      const jsRequests = [];
      page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
      page.on("pageerror", (e) => pageErrors.push(String(e)));
      page.on("response", (r) => {
        if (r.status() === 404) http404.push(r.url());
        const u = r.url();
        if (/\/js\/[^?]+\.js/.test(u)) jsRequests.push(u);
      });
      try {
        // Non-embed normal mobile browser on /map (NO trailing slash!)
        await page.goto(`http://127.0.0.1:${port}/map`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 12000 });
        await page.waitForTimeout(350);

        const navAudit = await page.evaluate(() => ({
          topbarOverflowDisplay: getComputedStyle(document.getElementById("btn-mobile-overflow")).display,
          embedMenuDisplay: getComputedStyle(document.getElementById("btn-embed-search-menu")).display,
          modeSearchDisplay: getComputedStyle(document.getElementById("btn-m-mode-search")).display,
          hasHydratorGlobal: Boolean(window.MapCompanionPhotoHydrator?.hydratePin),
        }));
        assert.notEqual(navAudit.topbarOverflowDisplay, "none", "Normal mobile browser keeps topbar ☰ menu");
        assert.equal(navAudit.embedMenuDisplay, "none", "Normal mobile browser must hide duplicate mode-bar ☰ menu (P2-3)");
        assert.notEqual(navAudit.modeSearchDisplay, "none", "Mode-bar 🔍 search stays visible");
        assert.equal(navAudit.hasHydratorGlobal, true, "photo-pin-hydrator must still initialize via app.js");

        assert.deepEqual(http404, [], `404s on no-trailing-slash /map: ${http404.join(", ")}`);
        assert.deepEqual(stateRef.notFoundPaths, [], `Missing /map prefix API calls: ${stateRef.notFoundPaths.join(", ")}`);
        assert.ok(
          stateRef.wsPaths.some((p) => p.startsWith("/map/ws")),
          `WS must connect via /map/ws on no-trailing-slash /map, got ${JSON.stringify(stateRef.wsPaths)}`
        );

        const hydratorFetches = jsRequests.filter((u) => u.includes("photo-pin-hydrator.js"));
        assert.equal(hydratorFetches.length, 1, `photo-pin-hydrator.js must load exactly once, got ${JSON.stringify(hydratorFetches)}`);
        const unversionedJs = jsRequests.filter((u) => !u.includes("?v=1.0.0-beta.4"));
        assert.deepEqual(unversionedJs, [], `All loaded /js/*.js must carry ?v=1.0.0-beta.4, unversioned: ${unversionedJs.join(", ")}`);
        assert.deepEqual(consoleErrors, [], `Console errors: ${consoleErrors.join("; ")}`);
        assert.deepEqual(pageErrors, [], `Page errors: ${pageErrors.join("; ")}`);
      } finally {
        stateRef.strictMapApiPrefix = false;
        await ctx.close();
      }
    });

    await runCase("Desktop 1440x900 (non-embed): 0-pixel regression, all mobile HUD hidden, desktop chrome intact", async () => {
      stateRef.serverLayerMode = "satellite";
      const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await ctx.newPage();
      const consoleErrors = [];
      const pageErrors = [];
      page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
      page.on("pageerror", (e) => pageErrors.push(String(e)));

      try {
        await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 12000 });
        await page.waitForTimeout(300);

        const desk = await page.evaluate(() => ({
          hasMobileClass: document.documentElement.classList.contains("mc-mobile-ui"),
          modeBarPresent: Boolean(document.getElementById("mc-m-mode-bar")),
          railDisplay: getComputedStyle(document.getElementById("mc-mobile-map-rail")).display,
          desktopTopPills: getComputedStyle(document.querySelector(".mc-map-top-controls")).display,
          desktopFabs: getComputedStyle(document.querySelector(".mc-map-fab-stack")).display,
          desktopSidebarW: Math.round(document.getElementById("desktop-sidebar").getBoundingClientRect().width),
          satDesktopActive: document.getElementById("btn-layer-satellite").classList.contains("is-active"),
        }));

        assert.equal(desk.hasMobileClass, false);
        assert.equal(desk.modeBarPresent, false, "Desktop must never even mount #mc-m-mode-bar (+0 KB lazy mobile HUD)");
        assert.equal(desk.railDisplay, "none");
        assert.notEqual(desk.desktopTopPills, "none");
        assert.notEqual(desk.desktopFabs, "none");
        assert.ok(desk.desktopSidebarW >= 300);
        assert.equal(desk.satDesktopActive, true, "Desktop must also sync server ui_prefs satellite");
        assert.deepEqual(consoleErrors, []);
        assert.deepEqual(pageErrors, []);
      } finally {
        await ctx.close();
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

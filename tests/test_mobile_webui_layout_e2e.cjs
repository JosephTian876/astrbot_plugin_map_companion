/**
 * Real Headless Chrome Mobile WebUI Layout & Zero-Collision AABB E2E Suite
 * ----------------------------------------------------------------------------
 * Verifies portrait (360x780, 390x844, 430x932), landscape (844x390),
 * Light & Dark themes, AstrBot sandboxed iframe, ?embed=android, WebGL fallback,
 * and Desktop (>=768px) non-regression.
 */

const http = require("node:http");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const SCREENSHOT_DIR = process.env.MC_VERIFY_SCREENSHOT_DIR || "";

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

function buildMockBootstrap(themeId = "muji_paper") {
  const roomsF1 = [
    {
      room_id: "r_living",
      name: "暖光客厅",
      kind: "living",
      x: 24, y: 24, w: 280, h: 200,
      flooring: "oak_parquet",
      ambient_text: "午后的阳光透过落地窗洒在原木地板上，茶几上放着刚沏好的红茶。",
      door: { x: 160, y: 224, orientation: "bottom", radius: 24 },
      furniture: [
        { type: "sofa", label: "亚麻沙发", x: 56, y: 64, w: 96, h: 42 },
        { type: "tea_table", label: "原木茶几", x: 76, y: 124, w: 60, h: 34 },
        { type: "piano", label: "立式钢琴", x: 210, y: 44, w: 68, h: 36 },
        { type: "plant", label: "琴叶榕", x: 244, y: 164, w: 30, h: 30 },
      ],
    },
    {
      room_id: "r_study",
      name: "临海书房",
      kind: "study",
      x: 320, y: 24, w: 280, h: 200,
      flooring: "tatami",
      ambient_text: "书架旁摆着黑胶唱片机，微风从半开的百叶窗吹进来。",
      door: { x: 320, y: 120, orientation: "left", radius: 24 },
      furniture: [
        { type: "desk", label: "核桃木书桌", x: 360, y: 54, w: 88, h: 40 },
        { type: "bookshelf", label: "满墙书架", x: 520, y: 44, w: 56, h: 96 },
      ],
    },
    {
      room_id: "r_bedroom",
      name: "安静卧室",
      kind: "bedroom",
      x: 24, y: 240, w: 280, h: 176,
      flooring: "warm_linen",
      ambient_text: "软绵绵的鹅绒被与床头暖光小台灯，适合听雨小憩。",
      door: { x: 160, y: 240, orientation: "top", radius: 24 },
      furniture: [
        { type: "bed", label: "双人木床", x: 52, y: 274, w: 112, h: 78 },
        { type: "lamp", label: "暖光台灯", x: 184, y: 284, w: 24, h: 24 },
      ],
    },
    {
      room_id: "r_balcony",
      name: "观海露台",
      kind: "balcony",
      x: 320, y: 240, w: 280, h: 176,
      flooring: "stone_tile",
      ambient_text: "推门便是微咸海风与远处灯塔的轮廓。",
      door: { x: 420, y: 240, orientation: "top", radius: 24 },
      furniture: [
        { type: "armchair", label: "藤编躺椅", x: 380, y: 292, w: 54, h: 48 },
        { type: "telescope", label: "观星望远镜", x: 512, y: 286, w: 36, h: 36 },
      ],
    },
  ];
  const roomsF2 = [
    {
      room_id: "r_atelier",
      name: "天窗画室",
      kind: "atelier",
      x: 40, y: 40, w: 540, h: 340,
      flooring: "oak_parquet",
      ambient_text: "斜顶天窗洒满自然柔光，画架上铺着未干的水彩纸。",
      door: { x: 300, y: 380, orientation: "bottom", radius: 24 },
      furniture: [
        { type: "easel", label: "松木画架", x: 120, y: 120, w: 58, h: 52 },
        { type: "desk", label: "颜料长桌", x: 320, y: 110, w: 110, h: 46 },
      ],
    },
  ];

  return {
    scope: "private",
    world: {
      world_id: "coastal_cottage",
      name: "海湾晨光小镇",
      mode: "real",
      theme_id: themeId,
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
        canvas_x: 0.35,
        canvas_y: 0.42,
        indoor_space_id: "sp_home",
        summary: "面向海平线的温暖木屋公寓，带天窗画室与露台。",
        visit_count: 18,
      },
      {
        place_id: "p_cafe",
        name: "汐风手冲咖啡馆",
        city: "海湾镇",
        region_name: "海湾镇",
        kind: "cafe",
        lat: 35.3235,
        lng: 139.5522,
        canvas_x: 0.62,
        canvas_y: 0.54,
        summary: "窗边能听见海浪声的手冲咖啡馆。",
        visit_count: 6,
      },
      {
        place_id: "p_book",
        name: "旧港旧书店",
        city: "海湾镇",
        region_name: "海湾镇",
        kind: "bookstore",
        lat: 35.3155,
        lng: 139.5411,
        canvas_x: 0.48,
        canvas_y: 0.7,
        summary: "收藏绝版画册与明信片的街角老书店。",
        visit_count: 4,
      },
    ],
    edges: [
      { from_place_id: "p_home", to_place_id: "p_cafe", mode: "walk", label: "海滨步道", duration_min: 12 },
      { from_place_id: "p_home", to_place_id: "p_book", mode: "tram", label: "海岸电车", duration_min: 15 },
    ],
    indoor_spaces: [
      {
        space_id: "sp_home",
        place_id: "p_home",
        name: "临海木屋 · 3F",
        subtitle: "双层海景居所",
        companion_present: true,
        view_box: [0, 0, 640, 440],
        backdrop_mode: "vector",
        floors: [
          { floor_id: "F1", label: "1层 · 起居与书房", rooms: roomsF1 },
          { floor_id: "F2", label: "2层 · 阁楼画室", rooms: roomsF2 },
        ],
        rooms: roomsF1,
      },
      {
        space_id: "sp_studio",
        place_id: "p_cafe",
        name: "汐风咖啡馆二楼",
        subtitle: "安静阅读角",
        companion_present: false,
        view_box: [0, 0, 640, 440],
        backdrop_mode: "vector",
        floors: [{ floor_id: "F1", label: "1层 · 阅读区", rooms: roomsF2 }],
        rooms: roomsF2,
      },
    ],
    scene_snapshot: {
      role_id: "companion_default",
      role_name: "星屿伙伴",
      place_id: "p_home",
      place_name: "临海木屋公寓",
      city: "海湾镇",
      room_id: "r_living",
      room_name: "暖光客厅",
      indoor_space_id: "sp_home",
      has_indoor_floorplan: true,
      indoor_or_outdoor: "indoor",
      latitude: 35.3192,
      longitude: 139.5467,
      solar_phase: "afternoon",
      local_time_label: "16:40",
      mood: "calm",
      mood_label: "松弛",
      status: "staying",
      co_present: false,
      presence_mode: "observing",
      status_line: "午后的海风轻轻掀起纱帘，钢琴旁放着刚泡好的温热伯爵茶。",
      activity: "在客厅整理乐谱并泡茶",
      familiarity_label: "熟悉的家",
      backdrop_key: "warm_apartment",
      weather: { condition: "晴朗微风", temperature_c: 21 },
      distance_arc: {
        label: "距你 680 km · 时差 +1h",
        compact_label: "680 km · +1h",
        user_lat: 31.2304,
        user_lng: 121.4737,
        source: "reality_phone",
      },
      place_logs: [
        {
          place_id: "p_home",
          time_label: "16:20",
          weather_summary: "晴 21°C",
          summary: "回到临海木屋泡了一壶红茶",
          slice_text: "傍晚的光线斜斜照在地板上，很安静。",
        },
      ],
    },
    user_live_context: {
      available: true,
      location: {
        available: true,
        lat: 31.2304,
        lng: 121.4737,
        city: "滨海新区",
        display_label: "滨海新区",
        precision_label: "城区级",
        accuracy_m: 120,
      },
      weather: { condition: "多云", temperature_c: 19 },
      hud_badges: [{ icon: "🔋", label: "86%" }, { icon: "📶", label: "Wi-Fi" }],
    },
    timeline: [
      { day_offset: 0, time_label: "09:30", summary: "沿着海滨步道买回新鲜面包" },
      { day_offset: 0, time_label: "14:00", summary: "在旧港旧书店翻阅建筑画册" },
      { day_offset: 0, time_label: "16:20", summary: "回到临海木屋休息泡茶" },
    ],
    photo_pins: [],
    place_memories: [],
    memory_capsules: [],
    config: {
      ui_theme: themeId,
      map_engine_tier: "tier1_maplibre",
      default_map_style: "3d_buildings",
      lite_performance_mode: false,
      standalone_port: 18765,
    },
    ui_prefs: {
      dismissed_hints: ["drag_tilt_hint"],
      onboarding_completed: true,
      onboarding_version: 1,
      route_line_mode: "arc_3d",
    },
    engine_status: {
      active_tier: "tier1_maplibre",
      resolved_tier: "tier1_maplibre",
    },
    capabilities: {
      scene_art_edit_supported: true,
      scene_art_edit_reason: "已就绪 · 支持基于当前图微调",
      scene_art_llm_refine_available: true,
    },
    avatar: { has_image: false, source: "monogram" },
    brand_icon: { custom: false },
    scene_art: null,
    art_jobs: [],
  };
}

function buildOfflineStyle(themeId = "muji_paper") {
  const dark = themeId === "starlight_blueprint";
  return {
    version: 8,
    name: "Local Test Vector3D",
    metadata: { mc_style_mode: "vector3d", mc_max_zoom: 18 },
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
              geometry: {
                type: "Polygon",
                coordinates: [[[139.2, 35.1], [139.9, 35.1], [139.9, 35.6], [139.2, 35.6], [139.2, 35.1]]],
              },
            },
          ],
        },
      },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": dark ? "#0c182e" : "#c8dce6" } },
      { id: "land", type: "fill", source: "countries", paint: { "fill-color": dark ? "#182c4d" : "#efe8da" } },
    ],
  };
}

function startLocalServer(stateRef) {
  return new Promise((resolve) => {
    const srv = http.createServer((req, res) => {
      const u = new URL(req.url, "http://127.0.0.1");
      const p = u.pathname;
      const theme = stateRef.theme || "muji_paper";

      if (p === "/__sandbox_host__") {
        res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
        return res.end(`<!DOCTYPE html><html><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/></head>
          <body style="margin:0;height:100vh;overflow:hidden;">
            <iframe id="sandbox-frame" sandbox="allow-scripts" src="http://127.0.0.1:${srv.address().port}/" style="border:0;width:100%;height:100%;display:block;"></iframe>
          </body></html>`);
      }
      if (p === "/api/bootstrap") {
        const payload = buildMockBootstrap(theme);
        if (typeof stateRef.mutateBootstrap === "function") stateRef.mutateBootstrap(payload);
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" });
        return res.end(JSON.stringify({ status: "ok", data: payload }));
      }
      if (p === "/api/state" || p === "/api/scene") {
        const b = buildMockBootstrap(theme);
        if (typeof stateRef.mutateBootstrap === "function") stateRef.mutateBootstrap(b);
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" });
        return res.end(JSON.stringify({ status: "ok", data: { scene_snapshot: b.scene_snapshot, scene_art: b.scene_art || null } }));
      }
      if (p === "/api/events/stream" || p === "/events/stream") {
        res.writeHead(200, {
          "Content-Type": "text/event-stream; charset=utf-8",
          "Cache-Control": "no-cache",
          "Connection": "keep-alive",
          "Access-Control-Allow-Origin": "*",
        });
        res.write("event: connected\ndata: {\"ok\":true}\n\n");
        const keepalive = setInterval(() => {
          if (!res.writableEnded) res.write(": keepalive\n\n");
        }, 15000);
        req.on("close", () => clearInterval(keepalive));
        return;
      }
      if (p.startsWith("/api/tile-style/") || p.startsWith("/api/offline/style/")) {
        const requestedTheme = p.split("/").pop() || theme;
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" });
        return res.end(JSON.stringify(buildOfflineStyle(requestedTheme)));
      }
      if (p === "/api/offline-geo" || p === "/api/offline/natural-earth") {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" });
        return res.end(JSON.stringify({ type: "FeatureCollection", features: [] }));
      }
      if (p === "/api/scene/preview-prompt") {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" });
        return res.end(JSON.stringify({ status: "ok", data: { prompt: "coastal wooden cottage interior, dusk golden backlight, warm illustration" } }));
      }
      if (p.startsWith("/api/")) {
        res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Access-Control-Allow-Origin": "*" });
        return res.end(JSON.stringify({ status: "ok", data: { items: [], entries: [], memories: [], packs: [], jobs: [] } }));
      }

      const rel = p === "/" ? "index.html" : decodeURIComponent(p.replace(/^\/+/, ""));
      const full = path.resolve(PAGE_DIR, rel);
      if (!full.startsWith(path.resolve(PAGE_DIR)) || !fs.existsSync(full) || !fs.statSync(full).isFile()) {
        res.writeHead(404);
        return res.end("Not Found");
      }
      const ext = path.extname(full).toLowerCase();
      res.writeHead(200, {
        "Content-Type": MIME[ext] || "application/octet-stream",
        "Access-Control-Allow-Origin": "*",
      });
      fs.createReadStream(full).pipe(res);
    });
    const sockets = new Set();
    srv.on("upgrade", (req, socket) => {
      const key = req.headers["sec-websocket-key"];
      if (!key) { socket.destroy(); return; }
      const accept = crypto
        .createHash("sha1")
        .update(`${key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`)
        .digest("base64");
      socket.write(
        "HTTP/1.1 101 Switching Protocols\r\n" +
        "Upgrade: websocket\r\n" +
        "Connection: Upgrade\r\n" +
        `Sec-WebSocket-Accept: ${accept}\r\n\r\n`
      );
      sockets.add(socket);
      socket.on("close", () => sockets.delete(socket));
      socket.on("error", () => sockets.delete(socket));
    });
    const origClose = srv.close.bind(srv);
    srv.close = (cb) => {
      for (const s of sockets) { try { s.destroy(); } catch (_) {} }
      sockets.clear();
      return origClose(cb);
    };
    srv.listen(0, "127.0.0.1", () => resolve({ server: srv, port: srv.address().port }));
  });
}

async function auditLayoutInFrame(frame, { tab, viewportName, minIndoorHeightPx = 340 }) {
  return frame.evaluate(
    ({ tab, viewportName, minIndoorHeightPx }) => {
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const scrollW = document.documentElement.scrollWidth;

      const isVisible = (el) => {
        if (!el) return false;
        const st = window.getComputedStyle(el);
        if (st.display === "none" || st.visibility === "hidden" || Number(st.opacity) === 0) return false;
        const r = el.getBoundingClientRect();
        return r.width > 1 && r.height > 1;
      };

      const rectOf = (el, label) => {
        const r = el.getBoundingClientRect();
        return { label, left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
      };

      const intersectArea = (a, b) => {
        const x = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
        const y = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
        return x * y;
      };

      // Collect top-level floating/toolbar UI blocks for AABB collision & edge-clipping checks
      const selectorsByTab = {
        map: [
          ["topbar", ".mc-topbar"],
          ["mode-bar", "#mc-m-mode-bar"],
          ["search-bar", "#ge-search-shell .mc-ge-search-bar"],
          ["search-fallback", "#mc-mobile-search-fallback"],
          ["webgl-banner", "#mc-mobile-webgl-banner"],
          ["hud-travel-eta", "#hud-travel-eta"],
          ["rail-group-locate", '#mc-mobile-map-rail [data-m-rail-group="locate"]'],
          ["rail-group-layers", '#mc-mobile-map-rail [data-m-rail-group="layers"]'],
          ["rail-group-zoom", '#mc-mobile-map-rail [data-m-rail-group="zoom"]'],
          ["rail-group-more", '#mc-mobile-map-rail [data-m-rail-group="more"]'],
          ["scale-pill", "#mc-mobile-scale-pill"],
          ["offline-pill", "#mc-offline-reconnect-pill"],
          ["compass", "#mc-mobile-compass"],
          ["mobile-sheet", "#mobile-sheet"],
          ["legacy-top-pills", "#view-map .mc-map-top-controls"],
          ["legacy-vp-bar", "#view-map .mc-ge-topright-stack"],
          ["legacy-fab", "#view-map .mc-map-fab-stack"],
          ["legacy-dock", "#view-map .mc-ge-right-hud"],
          ["legacy-thumb", "#view-map .mc-ge-layer-deck"],
        ],
        scene: [
          ["topbar", ".mc-topbar"],
          ["scene-place-pill", "#view-scene .mc-scene-place-pill"],
          ["scene-split-pill", "#scene-art-split-pill"],
          ["scene-gen-btn", "#btn-scene-generate-art"],
          ["scene-caret-btn", "#btn-scene-custom-art-trigger"],
          ["scene-more-btn", "#btn-mobile-scene-more"],
          ["postcard-cta", "#btn-postcard-generate-art"],
          ["postcard-custom-cta", "#btn-postcard-custom-art"],
          ["vn-dock", "#view-scene .mc-vn-dialogue-dock"],
        ],
        indoor: [
          ["topbar", ".mc-topbar"],
          ["indoor-bar", "#indoor-mode-header"],
          ["indoor-space-btn", "#indoor-header-space-select"],
          ["indoor-floor-btn", "#indoor-mode-header [data-i3d-floor]"],
          ["indoor-ws-btn", "#btn-indoor-toggle-studio"],
          ["indoor-more-btn", "#btn-indoor-more-btn"],
          ["indoor-exit-btn", "#btn-indoor-exit"],
          ["indoor-menu-btn", "#btn-embed-indoor-menu"],
          ["indoor-details-btn", ".mc-m-indoor-peek-handle"],
          ["indoor-svg-box", ".mc-indoor-svg-box"],
          ["indoor-footer", ".mc-indoor-footer"],
        ],
      };

      const boxes = [];
      for (const [label, sel] of selectorsByTab[tab] || []) {
        const el = document.querySelector(sel);
        if (isVisible(el)) boxes.push(rectOf(el, label));
      }

      // Check topbar child elements for clipping & collisions
      const topbarChildren = [];
      for (const [label, sel] of [
        ["brand", "#btn-brand-icon"],
        ["triad", ".mc-triad"],
        ["search-btn", "#btn-open-global-search"],
        ["overflow-btn", "#btn-mobile-overflow"],
      ]) {
        const el = document.querySelector(sel);
        if (isVisible(el)) topbarChildren.push(rectOf(el, label));
      }

      const clipped = [];
      for (const b of [...boxes, ...topbarChildren]) {
        if (b.left < -1.5 || b.top < -1.5 || b.right > vw + 1.5 || b.bottom > vh + 1.5) {
          clipped.push({ label: b.label, rect: b, vw, vh });
        }
      }

      // AABB collision check (excluding deliberate parent/child nesting pairs)
      const nestedAllowed = new Set([
        "scene-split-pill|scene-gen-btn",
        "scene-split-pill|scene-caret-btn",
        "indoor-bar|indoor-space-btn",
        "indoor-bar|indoor-floor-btn",
        "indoor-bar|indoor-ws-btn",
        "indoor-bar|indoor-more-btn",
        "indoor-bar|indoor-exit-btn",
        "indoor-bar|indoor-menu-btn",
        "indoor-footer|indoor-details-btn",
      ]);
      const collisions = [];
      for (let i = 0; i < boxes.length; i++) {
        for (let j = i + 1; j < boxes.length; j++) {
          const a = boxes[i];
          const b = boxes[j];
          const key1 = `${a.label}|${b.label}`;
          const key2 = `${b.label}|${a.label}`;
          if (nestedAllowed.has(key1) || nestedAllowed.has(key2)) continue;
          // Allow <= 1px border touching
          const overlapW = Math.min(a.right, b.right) - Math.max(a.left, b.left);
          const overlapH = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
          if (overlapW > 1.5 && overlapH > 1.5) {
            collisions.push({ a: a.label, b: b.label, overlapW: Math.round(overlapW), overlapH: Math.round(overlapH) });
          }
        }
      }
      for (let i = 0; i < topbarChildren.length; i++) {
        for (let j = i + 1; j < topbarChildren.length; j++) {
          const a = topbarChildren[i];
          const b = topbarChildren[j];
          const overlapW = Math.min(a.right, b.right) - Math.max(a.left, b.left);
          const overlapH = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
          if (overlapW > 1.5 && overlapH > 1.5) {
            collisions.push({ a: a.label, b: b.label, overlapW: Math.round(overlapW), overlapH: Math.round(overlapH) });
          }
        }
      }

      const metrics = { vw, vh, scrollW, clipped, collisions, viewportName, tab };

      if (tab === "map") {
        const viewMap = document.getElementById("view-map");
        const mapRect = viewMap.getBoundingClientRect();
        const totalArea = Math.max(1, mapRect.width * mapRect.height);
        let coveredArea = 0;
        for (const b of boxes) {
          if (b.label === "topbar") continue;
          coveredArea += intersectArea(mapRect, b);
        }
        metrics.mapOpenRatio = Number(((totalArea - coveredArea) / totalArea).toFixed(3));
        metrics.legacyVisible = boxes.filter((b) => b.label.startsWith("legacy-")).map((b) => b.label);
      }

      if (tab === "scene") {
        const cta = document.getElementById("btn-postcard-generate-art");
        const dock = document.querySelector("#view-scene .mc-vn-dialogue-dock");
        if (cta && isVisible(cta)) {
          const cr = cta.getBoundingClientRect();
          const cx = Math.round(cr.left + cr.width * 0.5);
          const cy = Math.round(cr.top + cr.height * 0.5);
          const hit = document.elementFromPoint(cx, cy);
          metrics.postcardCtaVisible = true;
          metrics.postcardCtaClickable = Boolean(hit && (hit === cta || cta.contains(hit)));
          metrics.postcardCtaOverlapDock = dock ? intersectArea(cr, dock.getBoundingClientRect()) : 0;
        } else {
          metrics.postcardCtaVisible = false;
          metrics.postcardCtaClickable = false;
        }
      }

      if (tab === "indoor") {
        const svgBox = document.querySelector(".mc-indoor-svg-box");
        const svg = document.querySelector("#mc-indoor-svg");
        const boxRect = svgBox?.getBoundingClientRect();
        const svgRect = svg?.getBoundingClientRect();
        metrics.indoorBoxHeight = boxRect ? Math.round(boxRect.height) : 0;
        metrics.indoorHeightRatio = boxRect ? Number((boxRect.height / vh).toFixed(3)) : 0;
        metrics.indoorSvgRendered = Boolean(svg && svgRect && svgRect.width > 180 && svgRect.height > 140 && svg.querySelectorAll("[data-room-id]").length > 0);
        metrics.minIndoorHeightPx = minIndoorHeightPx;
      }

      return metrics;
    },
    { tab, viewportName, minIndoorHeightPx }
  );
}

async function runSuite() {
  let passed = 0;
  let failed = 0;
  const metricsReport = [];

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

  console.log("=== Map Companion Real Headless Chrome Mobile AABB & Zero-Collision E2E Suite ===\n");

  // 0. Pure JS helper tests (direct dynamic ESM import)
  await testAsync("Mobile UX controller pure helpers: embed params, viewport detection, spring detent & Android bridge fallback", async () => {
    const modUrl = new URL(`file:///${path.join(PAGE_DIR, "js", "mobile-ux-controller.js").replace(/\\/g, "/")}`);
    const { parseEmbedParams, detectMobileViewport, computeSnapDetent, createAndroidBridge } = await import(modUrl);

    assert.deepEqual(parseEmbedParams("?embed=android&theme=dark"), {
      embed: "android",
      isAndroidEmbed: true,
      themeParam: "dark",
      isGenericThemeParam: true,
      locksEmbedTheme: true,
    });
    assert.deepEqual(parseEmbedParams("?embed=android&theme=light"), {
      embed: "android",
      isAndroidEmbed: true,
      themeParam: "light",
      isGenericThemeParam: true,
      locksEmbedTheme: true,
    });
    assert.equal(detectMobileViewport({ width: 390, height: 844 }), true);
    assert.equal(detectMobileViewport({ width: 844, height: 390 }), true);
    assert.equal(detectMobileViewport({ width: 1440, height: 900 }), false);
    assert.equal(detectMobileViewport({ width: 1024, height: 768, embed: "android" }), true);

    assert.equal(computeSnapDetent({ currentSnap: "peek", startHeight: 86, endHeight: 88, velocityY: 0, viewportHeight: 844 }), "half");
    assert.equal(computeSnapDetent({ currentSnap: "peek", startHeight: 86, endHeight: 380, velocityY: -0.1, viewportHeight: 844 }), "half");
    assert.equal(computeSnapDetent({ currentSnap: "half", startHeight: 388, endHeight: 670, velocityY: -0.6, viewportHeight: 844 }), "full");
    assert.equal(computeSnapDetent({ currentSnap: "full", startHeight: 690, endHeight: 620, velocityY: 0.7, viewportHeight: 844 }), "half");

    // Safe no-op bridge in regular browser (no CompanionAndroidBridge)
    let modalOpened = "";
    const br = createAndroidBridge({ ui: { openModal: (id) => { modalOpened = id; } } }, {});
    assert.equal(br.triggerHaptic("light"), false);
    assert.equal(br.openNativePrivacy(), false);
    assert.equal(modalOpened, "modal-settings");
  });

  if (SCREENSHOT_DIR) fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  const stateRef = { theme: "muji_paper" };
  const { server, port } = await startLocalServer(stateRef);
  const browser = await chromium.launch({
    headless: true,
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"],
  });

  const attachMonitors = (page) => {
    const consoleErrors = [];
    const pageErrors = [];
    const cartoRequests = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => pageErrors.push(String(err)));
    page.on("request", (req) => {
      if (/cartocdn|basemaps\.carto/i.test(req.url())) cartoRequests.push(req.url());
    });
    return { consoleErrors, pageErrors, cartoRequests };
  };

  try {
    // 1. Matrix of Mobile Viewports & Light/Dark Themes
    const matrix = [
      { name: "360x780-light", width: 360, height: 780, theme: "muji_paper", portrait: true },
      { name: "390x844-light", width: 390, height: 844, theme: "muji_paper", portrait: true, saveShots: true },
      { name: "390x844-dark", width: 390, height: 844, theme: "starlight_blueprint", portrait: true, saveShots: true },
      { name: "430x932-light", width: 430, height: 932, theme: "muji_paper", portrait: true },
      { name: "844x390-landscape", width: 844, height: 390, theme: "muji_paper", portrait: false, saveShots: true },
    ];

    for (const cfg of matrix) {
      await testAsync(`Mobile viewport ${cfg.name}: 0 overflow, 0 AABB collisions, 0 clipping across all 3 tabs`, async () => {
        stateRef.theme = cfg.theme;
        const context = await browser.newContext({
          viewport: { width: cfg.width, height: cfg.height },
          hasTouch: true,
          isMobile: true,
        });
        const page = await context.newPage();
        const mon = attachMonitors(page);
        try {
          await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "domcontentloaded" });
          await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });
          await page.waitForTimeout(350);

          // Tab 1: 3D Map
          const mMap = await auditLayoutInFrame(page.mainFrame(), { tab: "map", viewportName: cfg.name });
          assert.ok(mMap.scrollW <= mMap.vw, `${cfg.name} map horizontal overflow: ${mMap.scrollW} > ${mMap.vw}`);
          assert.deepEqual(mMap.clipped, [], `${cfg.name} map clipped elements: ${JSON.stringify(mMap.clipped)}`);
          assert.deepEqual(mMap.collisions, [], `${cfg.name} map collisions: ${JSON.stringify(mMap.collisions)}`);
          assert.deepEqual(mMap.legacyVisible, [], `${cfg.name} legacy PC overlays leaked: ${JSON.stringify(mMap.legacyVisible)}`);
          assert.ok(mMap.mapOpenRatio >= 0.65, `${cfg.name} map open ratio too low: ${mMap.mapOpenRatio}`);
          if (SCREENSHOT_DIR && cfg.saveShots) {
            await page.screenshot({ path: path.join(SCREENSHOT_DIR, `after_map_${cfg.name}.png`) });
          }

          // Interactive checks on 390x844-light: Mode bar pills, in-place search expand/collapse, Tools sheet -> Layers sheet
          if (cfg.name === "390x844-light") {
            assert.equal(await page.locator("#mc-m-mode-bar").isVisible(), true, "Top mode capsule bar must be visible");
            assert.equal(await page.locator("#mc-m-mode-pills [data-m-mode]").count(), 5, "Mode bar must show 5 mode pills");
            await page.click("#btn-m-mode-satellite");
            await page.waitForTimeout(160);
            assert.equal(
              await page.evaluate(() => document.getElementById("btn-m-mode-satellite")?.classList.contains("is-active")),
              true,
              "Clicking 卫星地球 pill must activate it"
            );
            // Expand in-place search & collapse cleanly
            await page.click("#btn-m-mode-search");
            await page.waitForTimeout(140);
            assert.equal(await page.locator("#ge-search-input").isVisible(), true, "Clicking 🔍 must expand search bar in-place");
            await page.click("#btn-m-search-close");
            await page.waitForTimeout(140);
            assert.equal(await page.locator("#mc-m-mode-bar").isVisible(), true, "Closing search must restore mode capsule bar");

            await page.click("#btn-m-rail-tools");
            await page.waitForTimeout(180);
            assert.ok((await page.locator(".mc-m-tool-tile").count()) >= 10, "Tools bottom sheet must show >=10 tools");
            await page.click('[data-m-tool="layers"]');
            await page.waitForTimeout(180);
            const cardCount = await page.locator(".mc-m-layer-card").count();
            assert.equal(cardCount, 4, "Layer bottom sheet must show 2x2 (4) style cards");
            if (SCREENSHOT_DIR) {
              await page.screenshot({ path: path.join(SCREENSHOT_DIR, "after_layers_sheet_390x844.png") });
            }
            await page.click("#btn-m-bs-close");
          }

          // Tab 2: Scene Stage
          await page.click('.mc-triad-btn[data-view="scene"]');
          await page.waitForTimeout(350);
          const mScene = await auditLayoutInFrame(page.mainFrame(), { tab: "scene", viewportName: cfg.name });
          assert.ok(mScene.scrollW <= mScene.vw, `${cfg.name} scene horizontal overflow: ${mScene.scrollW} > ${mScene.vw}`);
          assert.deepEqual(mScene.clipped, [], `${cfg.name} scene clipped: ${JSON.stringify(mScene.clipped)}`);
          assert.deepEqual(mScene.collisions, [], `${cfg.name} scene collisions: ${JSON.stringify(mScene.collisions)}`);
          assert.equal(mScene.postcardCtaVisible, true, `${cfg.name} postcard CTA must be visible`);
          assert.equal(mScene.postcardCtaClickable, true, `${cfg.name} postcard CTA must be unobstructed & clickable`);
          assert.equal(mScene.postcardCtaOverlapDock, 0, `${cfg.name} postcard CTA must have 0 overlap with narrative dock`);
          if (SCREENSHOT_DIR && cfg.saveShots) {
            await page.screenshot({ path: path.join(SCREENSHOT_DIR, `after_scene_${cfg.name}.png`) });
          }

          // v2.4.3 Split Pill (▾) + ···「定制重绘」-> Custom Regen bottom-sheet checks on 390x844 Light & Dark
          if (cfg.name === "390x844-light" || cfg.name === "390x844-dark") {
            const assertCustomArtSheetClean = async (triggerLabel) => {
              const sheetInfo = await page.evaluate(() => {
                const pop = document.getElementById("scene-custom-art-popover");
                const bd = document.getElementById("scene-custom-art-backdrop");
                const submit = document.getElementById("btn-submit-custom-art");
                if (!pop || pop.hidden || !bd || bd.hidden) return { open: false };
                const pr = pop.getBoundingClientRect();
                const ps = window.getComputedStyle(pop);
                const sr = submit?.getBoundingClientRect();
                const topbarHit = document.elementFromPoint(Math.round(window.innerWidth * 0.5), 18);
                const submitHit = sr ? document.elementFromPoint(Math.round(sr.left + sr.width * 0.5), Math.round(sr.top + sr.height * 0.5)) : null;
                return {
                  open: true,
                  vw: window.innerWidth,
                  vh: window.innerHeight,
                  scrollW: document.documentElement.scrollWidth,
                  position: ps.position,
                  zIndex: Number(ps.zIndex) || 0,
                  left: pr.left,
                  right: pr.right,
                  top: pr.top,
                  bottom: pr.bottom,
                  width: pr.width,
                  height: pr.height,
                  backdropAboveTopbar: Boolean(topbarHit && (topbarHit === bd || bd.contains(topbarHit))),
                  submitClickable: Boolean(submit && submitHit && (submitHit === submit || submit.contains(submitHit))),
                };
              });
              assert.equal(sheetInfo.open, true, `${cfg.name} (${triggerLabel}) custom-art sheet must open`);
              assert.equal(sheetInfo.position, "fixed", `${cfg.name} (${triggerLabel}) custom-art sheet must be fixed bottom sheet`);
              assert.ok(sheetInfo.zIndex >= 80, `${cfg.name} (${triggerLabel}) custom-art z-index ${sheetInfo.zIndex} < 80`);
              assert.ok(sheetInfo.scrollW <= sheetInfo.vw, `${cfg.name} (${triggerLabel}) custom-art horizontal overflow`);
              assert.ok(sheetInfo.left >= -1.5 && sheetInfo.right <= sheetInfo.vw + 1.5, `${cfg.name} (${triggerLabel}) custom-art clipped horizontally`);
              assert.ok(sheetInfo.top >= 0 && sheetInfo.bottom <= sheetInfo.vh + 1.5, `${cfg.name} (${triggerLabel}) custom-art clipped vertically`);
              assert.equal(sheetInfo.backdropAboveTopbar, true, `${cfg.name} (${triggerLabel}) backdrop must cover topbar (no stacking context trap)`);
              assert.equal(sheetInfo.submitClickable, true, `${cfg.name} (${triggerLabel}) submit button must be unobstructed`);
            };

            // 1) Open via Split Pill caret (▾) and close via Escape
            await page.click("#btn-scene-custom-art-trigger");
            await page.waitForFunction(() => {
              const p = document.getElementById("scene-custom-art-popover");
              return Boolean(p && !p.hidden);
            }, null, { timeout: 4000 });
            await page.waitForTimeout(320);
            await assertCustomArtSheetClean("split-caret");
            await page.keyboard.press("Escape");
            await page.waitForTimeout(160);
            assert.equal(await page.locator("#scene-custom-art-popover").isVisible(), false, `${cfg.name} Escape must close custom-art sheet`);

            // 2) Open via ··· mobile scene sheet ->「定制重绘」and close via backdrop click
            await page.click("#btn-mobile-scene-more");
            await page.waitForTimeout(180);
            const customItem = page.locator('[data-m-scene="custom-art"]');
            assert.equal(await customItem.isVisible(), true, `${cfg.name} ··· scene sheet must contain 定制重绘`);
            await customItem.click();
            await page.waitForTimeout(240);
            assert.equal(await page.locator("#mc-mobile-bottom-sheet").isVisible(), false, `${cfg.name} ··· sheet must close when opening custom-art sheet`);
            await assertCustomArtSheetClean("scene-more-sheet");
            await page.mouse.click(20, 20);
            await page.waitForTimeout(180);
            assert.equal(await page.locator("#scene-custom-art-popover").isVisible(), false, `${cfg.name} backdrop click must close custom-art sheet`);
          }

          // Tab 3: Indoor Floorplan
          await page.click('.mc-triad-btn[data-view="indoor"]');
          await page.waitForFunction(
            () => Boolean(document.querySelector("#mc-indoor-svg [data-room-id]")),
            null,
            { timeout: 4000 }
          );
          await page.waitForTimeout(200);
          assert.equal(await page.locator("#mc-mobile-indoor-bar").count(), 0);
          for (const id of ["indoor-mode-header", "btn-indoor-toggle-studio", "btn-indoor-more-btn", "btn-indoor-exit"]) {
            assert.equal(await page.locator("#" + id).isVisible(), true, cfg.name + " missing " + id);
          }
          const details = page.locator(".mc-m-indoor-peek-handle");
          await details.tap();
          assert.equal(await details.getAttribute("aria-expanded"), "true");
          await details.press("Enter");
          assert.equal(await details.getAttribute("aria-expanded"), "false");
          const mIndoor = await auditLayoutInFrame(page.mainFrame(), { tab: "indoor", viewportName: cfg.name });
          assert.ok(mIndoor.scrollW <= mIndoor.vw, `${cfg.name} indoor horizontal overflow: ${mIndoor.scrollW} > ${mIndoor.vw}`);
          assert.deepEqual(mIndoor.clipped, [], `${cfg.name} indoor clipped: ${JSON.stringify(mIndoor.clipped)}`);
          assert.deepEqual(mIndoor.collisions, [], `${cfg.name} indoor collisions: ${JSON.stringify(mIndoor.collisions)}`);
          assert.equal(mIndoor.indoorSvgRendered, true, `${cfg.name} indoor <svg> must be rendered & non-empty`);
          if (cfg.portrait) {
            assert.ok(mIndoor.indoorBoxHeight >= 340, `${cfg.name} indoor box height ${mIndoor.indoorBoxHeight}px < 340px`);
          }
          assert.ok(mIndoor.indoorHeightRatio >= 0.5, `${cfg.name} indoor height ratio ${mIndoor.indoorHeightRatio} < 0.50`);
          if (SCREENSHOT_DIR && cfg.saveShots) {
            await page.screenshot({ path: path.join(SCREENSHOT_DIR, `after_indoor_${cfg.name}.png`) });
          }

          assert.deepEqual(mon.consoleErrors, [], `${cfg.name} console errors: ${mon.consoleErrors.join("; ")}`);
          assert.deepEqual(mon.pageErrors, [], `${cfg.name} page errors: ${mon.pageErrors.join("; ")}`);
          assert.deepEqual(mon.cartoRequests, [], `${cfg.name} CARTO requests forbidden: ${mon.cartoRequests.join("; ")}`);

          metricsReport.push({
            viewport: cfg.name,
            mapOpenRatio: mMap.mapOpenRatio,
            indoorBoxHeight: mIndoor.indoorBoxHeight,
            indoorHeightRatio: mIndoor.indoorHeightRatio,
          });
        } finally {
          await context.close();
        }
      });
    }

    // 2. AstrBot Sandboxed Iframe (sandbox="allow-scripts" without allow-same-origin)
    await testAsync("AstrBot sandboxed mobile iframe (390x740): 0 SecurityError, 0 console errors, 0 collisions", async () => {
      stateRef.theme = "muji_paper";
      const context = await browser.newContext({ viewport: { width: 390, height: 740 }, hasTouch: true, isMobile: true });
      const page = await context.newPage();
      const mon = attachMonitors(page);
      try {
        await page.goto(`http://127.0.0.1:${port}/__sandbox_host__`, { waitUntil: "domcontentloaded" });
        const frame = await page.waitForFunction(() => {
          const ifr = document.getElementById("sandbox-frame");
          return ifr ? true : false;
        });
        assert.ok(frame);
        await page.waitForTimeout(1400);
        const childFrame = page.frames().find((f) => f !== page.mainFrame());
        assert.ok(childFrame, "Sandboxed child iframe must mount");
        await childFrame.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });

        const mMap = await auditLayoutInFrame(childFrame, { tab: "map", viewportName: "sandbox-390x740" });
        assert.deepEqual(mMap.collisions, [], `Sandbox map collisions: ${JSON.stringify(mMap.collisions)}`);
        assert.ok(mMap.mapOpenRatio >= 0.65, `Sandbox map open ratio: ${mMap.mapOpenRatio}`);

        await childFrame.click('.mc-triad-btn[data-view="indoor"]');
        await page.waitForTimeout(350);
        const mIndoor = await auditLayoutInFrame(childFrame, { tab: "indoor", viewportName: "sandbox-390x740" });
        assert.ok(mIndoor.indoorBoxHeight >= 340, `Sandbox indoor height ${mIndoor.indoorBoxHeight}px < 340px`);
        assert.equal(mIndoor.indoorSvgRendered, true);

        assert.deepEqual(mon.consoleErrors, [], `Sandbox console errors: ${mon.consoleErrors.join("; ")}`);
        assert.deepEqual(mon.pageErrors, [], `Sandbox page errors: ${mon.pageErrors.join("; ")}`);
        assert.deepEqual(mon.cartoRequests, [], `Sandbox CARTO requests: ${mon.cartoRequests.join("; ")}`);
      } finally {
        await context.close();
      }
    });

    // 3. ?embed=android&theme=dark + CompanionAndroidBridge Hooks
    await testAsync("?embed=android&theme=dark: 0-FOUC dark theme sync, __MC_READY__, and Android bridge callbacks", async () => {
      stateRef.theme = "muji_paper"; // Server defaults to light; URL ?theme=dark MUST override immediately!
      const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
      const page = await context.newPage();
      const mon = attachMonitors(page);
      try {
        await page.addInitScript(() => {
          window.__ANDROID_CALLS__ = [];
          window.CompanionAndroidBridge = {
            onMapReady(payload) { window.__ANDROID_CALLS__.push(["onMapReady", payload]); },
            triggerHaptic(style) { window.__ANDROID_CALLS__.push(["triggerHaptic", style]); },
            savePostcardPng(url, name) { window.__ANDROID_CALLS__.push(["savePostcardPng", url, name]); },
            openNativePrivacy() { window.__ANDROID_CALLS__.push(["openNativePrivacy"]); },
            openNativeRadar() { window.__ANDROID_CALLS__.push(["openNativeRadar"]); },
          };
        });
        await page.goto(`http://127.0.0.1:${port}/?embed=android&theme=dark`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });
        await page.waitForTimeout(250);

        const embedState = await page.evaluate(() => {
          window.McAndroidBridge.triggerHaptic("medium");
          window.McAndroidBridge.savePostcardPng("data:image/png;base64,AA==", "card.png");
          window.McAndroidBridge.openNativePrivacy();
          window.McAndroidBridge.openNativeRadar();
          window.__MC_SET_THEME__("light");
          const lightThemeAfterSwitch = document.documentElement.dataset.theme;
          window.__MC_SET_THEME__("dark");
          const pauseRes = window.__MC_PAUSE_WEBGL__?.();
          const trimRes = window.__MC_TRIM_GPU_CACHE__?.();
          const resumeRes = window.__MC_RESUME_WEBGL__?.();
          const searchInput = document.getElementById("ge-search-input");
          const helpBtn = document.getElementById("btn-ge-search-help");
          const sheetEl = document.getElementById("mobile-sheet");
          return {
            embed: document.documentElement.dataset.embed,
            theme: document.documentElement.dataset.theme,
            lightThemeAfterSwitch,
            ready: window.__MC_READY__,
            calls: window.__ANDROID_CALLS__,
            pauseOk: Boolean(pauseRes?.ok && pauseRes?.paused),
            trimOk: Boolean(trimRes?.ok),
            resumeOk: Boolean(resumeRes?.ok && !resumeRes?.paused),
            placeholder: searchInput ? searchInput.placeholder : "",
            helpWidth: helpBtn ? Math.round(helpBtn.getBoundingClientRect().width) : 0,
            sheetBackdrop: sheetEl ? window.getComputedStyle(sheetEl).backdropFilter : "none",
          };
        });
        assert.equal(embedState.embed, "android");
        assert.equal(embedState.theme, "night");
        assert.equal(embedState.lightThemeAfterSwitch, "dawn");
        assert.equal(embedState.ready, true);
        assert.equal(embedState.pauseOk, true, "window.__MC_PAUSE_WEBGL__ must succeed");
        assert.equal(embedState.trimOk, true, "window.__MC_TRIM_GPU_CACHE__ must succeed");
        assert.equal(embedState.resumeOk, true, "window.__MC_RESUME_WEBGL__ must succeed");
        if (embedState.placeholder) {
          assert.equal(embedState.placeholder, "搜索地点、城市或山脉", "Compact <=480px mobile search placeholder must not clip");
        }
        if (embedState.helpWidth > 0) {
          assert.ok(embedState.helpWidth <= 34, `Compact mobile ? button must be <=34px, got ${embedState.helpWidth}px`);
        }
        assert.equal(embedState.sheetBackdrop, "none", "Mobile bottom sheet must disable backdrop-filter over WebGL");
        assert.ok(embedState.calls.some((c) => c[0] === "onMapReady"), "CompanionAndroidBridge.onMapReady must fire");
        assert.ok(embedState.calls.some((c) => c[0] === "triggerHaptic" && c[1] === "medium"));
        assert.ok(embedState.calls.some((c) => c[0] === "savePostcardPng" && c[2] === "card.png"));
        assert.ok(embedState.calls.some((c) => c[0] === "openNativePrivacy"));
        assert.ok(embedState.calls.some((c) => c[0] === "openNativeRadar"));

        if (SCREENSHOT_DIR) {
          await page.screenshot({ path: path.join(SCREENSHOT_DIR, "after_embed_android_dark_390x844.png") });
        }
        assert.deepEqual(mon.consoleErrors, [], `Android embed console errors: ${mon.consoleErrors.join("; ")}`);
        assert.deepEqual(mon.pageErrors, [], `Android embed page errors: ${mon.pageErrors.join("; ")}`);
      } finally {
        await context.close();
      }
    });

    // 4. WebGL2 Unavailable Graceful Degradation Notice
    await testAsync("Low-end phone without WebGL2: graceful 2D fallback notice with 0 collisions", async () => {
      stateRef.theme = "muji_paper";
      const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
      const page = await context.newPage();
      const mon = attachMonitors(page);
      try {
        await page.addInitScript(() => {
          window.__MC_SIMULATE_NO_WEBGL__ = true;
          const origGetContext = HTMLCanvasElement.prototype.getContext;
          HTMLCanvasElement.prototype.getContext = function (type, ...args) {
            if (String(type || "").toLowerCase().includes("webgl")) return null;
            return origGetContext.call(this, type, ...args);
          };
        });
        await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });
        await page.waitForTimeout(300);

        assert.equal(await page.locator("#mc-mobile-webgl-banner").isVisible(), true, "WebGL fallback banner must be visible");
        const mMap = await auditLayoutInFrame(page.mainFrame(), { tab: "map", viewportName: "no-webgl-390x844" });
        assert.deepEqual(mMap.collisions, [], `No-WebGL map collisions: ${JSON.stringify(mMap.collisions)}`);
        assert.deepEqual(mon.pageErrors, [], `No-WebGL page errors: ${mon.pageErrors.join("; ")}`);
      } finally {
        await context.close();
      }
    });

    // 5. Desktop (>=768px) Non-Regression Check
    await testAsync("Desktop 1440x900 remains 100% unchanged and unaffected by mobile CSS/JS", async () => {
      stateRef.theme = "muji_paper";
      stateRef.mutateBootstrap = null;
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await context.newPage();
      const mon = attachMonitors(page);
      try {
        await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => Boolean(window.__MC_MAP_DEBUG__?.getMap?.() && document.getElementById("sidebar-role-name")?.textContent !== "你的伙伴"), null, { timeout: 10000 });
        await page.waitForTimeout(300);

        const desk = await page.evaluate(() => ({
          hasMobileClass: document.documentElement.classList.contains("mc-mobile-ui"),
          sidebarW: document.getElementById("desktop-sidebar")?.getBoundingClientRect().width || 0,
          railDisplay: document.getElementById("mc-mobile-map-rail") ? window.getComputedStyle(document.getElementById("mc-mobile-map-rail")).display : "none",
          overflowDisplay: document.getElementById("btn-mobile-overflow") ? window.getComputedStyle(document.getElementById("btn-mobile-overflow")).display : "none",
          desktopPillsDisplay: window.getComputedStyle(document.querySelector(".mc-map-top-controls")).display,
        }));
        assert.equal(desk.hasMobileClass, false, "Desktop 1440x900 must NOT have mc-mobile-ui class");
        assert.ok(desk.sidebarW >= 300, `Desktop sidebar must remain visible (${desk.sidebarW}px)`);
        assert.equal(desk.railDisplay, "none", "Mobile icon rail must be hidden on desktop");
        assert.equal(desk.overflowDisplay, "none", "Mobile overflow menu button must be hidden on desktop");
        assert.notEqual(desk.desktopPillsDisplay, "none", "Desktop top controls must remain visible");
        assert.deepEqual(mon.consoleErrors, []);
        assert.deepEqual(mon.pageErrors, []);
      } finally {
        await context.close();
      }
    });

    // 6. v4.1.0 M-2 Commuting HUD Zero-Collision, Unified Cycling Pin Icon, Accompany Copy & Timezone Sync (360x780 & 390x844)
    for (const vp of [
      { name: "360x780", width: 360, height: 780 },
      { name: "390x844", width: 390, height: 844 },
    ]) {
      await testAsync(`v4.1.0 M-2 Commuting (${vp.name}): ETA HUD zero AABB overlap with right rail, cycling pin 🚲, 去陪TA & 同频`, async () => {
        stateRef.theme = "dawn";
        stateRef.mutateBootstrap = (b) => {
          b.config.role_timezone_mode = "follow_user";
          b.scene_snapshot.status = "commuting";
          b.scene_snapshot.co_present = false;
          b.scene_snapshot.transit = {
            mode: "cycling",
            active_leg_mode: "cycling",
            to_place_id: "p_cafe",
            to_place_name: "海湾公园",
            from_place_id: "p_home",
            from_place_name: "临海木屋公寓",
            progress: 0.45,
            eta_minutes: 12,
            current_lat: 35.3212,
            current_lng: 139.5494,
          };
          b.scene_snapshot.distance_arc = {
            ...b.scene_snapshot.distance_arc,
            timezone_mode: "follow_user",
          };
        };
        const context = await browser.newContext({
          viewport: { width: vp.width, height: vp.height },
          hasTouch: true,
          isMobile: true,
        });
        const page = await context.newPage();
        const mon = attachMonitors(page);
        try {
          await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "domcontentloaded" });
          await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });
          await page.waitForFunction(() => {
            const hud = document.getElementById("hud-travel-eta");
            const btn = document.getElementById("btn-hud-accompany-departure");
            const pin = document.querySelector(".mc-role-pin-pill");
            return Boolean(hud && !hud.hidden && btn && pin);
          }, null, { timeout: 10000 });
          await page.waitForTimeout(250);

          const m2 = await page.evaluate(() => {
            const hud = document.getElementById("hud-travel-eta");
            const rail = document.getElementById("mc-mobile-map-rail");
            const ctaBtn = document.getElementById("btn-hud-accompany-departure");
            const pinPill = document.querySelector(".mc-role-pin-pill");
            const weatherLine = document.getElementById("sheet-weather-line");
            const etaRect = hud ? hud.getBoundingClientRect() : null;
            const railRect = rail ? rail.getBoundingClientRect() : null;
            return {
              etaRect: etaRect ? { left: etaRect.left, top: etaRect.top, right: etaRect.right, bottom: etaRect.bottom, width: etaRect.width, height: etaRect.height } : null,
              railRect: railRect ? { left: railRect.left, top: railRect.top, right: railRect.right, bottom: railRect.bottom, width: railRect.width, height: railRect.height } : null,
              ctaText: ctaBtn ? ctaBtn.textContent.trim() : "",
              pinText: pinPill ? pinPill.textContent.trim() : "",
              weatherText: weatherLine ? weatherLine.textContent.trim() : "",
              vw: window.innerWidth,
            };
          });

          assert.ok(m2.etaRect && m2.etaRect.width > 120, `${vp.name} #hud-travel-eta must be rendered`);
          assert.ok(m2.railRect && m2.railRect.width >= 36, `${vp.name} #mc-mobile-map-rail must be rendered`);
          assert.ok(
            m2.etaRect.right <= m2.railRect.left,
            `${vp.name} #hud-travel-eta right (${m2.etaRect.right}) must be <= #mc-mobile-map-rail left (${m2.railRect.left})`
          );
          assert.ok(m2.pinText.includes("🚲"), `${vp.name} cycling role pin must include 🚲, got "${m2.pinText}"`);
          assert.equal(m2.pinText.includes("🚆"), false, `${vp.name} cycling role pin must NOT include 🚆, got "${m2.pinText}"`);
          assert.ok(m2.ctaText.includes("去陪TA"), `${vp.name} companion solo travel button must contain 去陪TA, got "${m2.ctaText}"`);
          assert.ok(m2.weatherText.includes("同频"), `${vp.name} mobile sheet weather line must include 同频, got "${m2.weatherText}"`);

          const mMap = await auditLayoutInFrame(page.mainFrame(), { tab: "map", viewportName: `v410-m2-${vp.name}` });
          assert.deepEqual(mMap.collisions, [], `${vp.name} M-2 commuting map collisions: ${JSON.stringify(mMap.collisions)}`);
          assert.deepEqual(mon.consoleErrors, [], `${vp.name} M-2 console errors: ${mon.consoleErrors.join("; ")}`);
          assert.deepEqual(mon.pageErrors, [], `${vp.name} M-2 page errors: ${mon.pageErrors.join("; ")}`);
        } finally {
          stateRef.mutateBootstrap = null;
          await context.close();
        }
      });
    }

    // 7. v4.1.0 M-1 Mobile Scene Lightbox Aesthetics + CompanionAndroidBridge.downloadImage
    await testAsync("v4.1.0 M-1 Mobile Lightbox (360x780 & 390x844): single-line title, standalone close btn, bottom floating capsule & native download", async () => {
      const tinyPng = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";
      for (const vp of [
        { name: "360x780", width: 360, height: 780 },
        { name: "390x844", width: 390, height: 844 },
      ]) {
        stateRef.theme = "dawn";
        stateRef.mutateBootstrap = (b) => {
          b.scene_snapshot.place_name = "临海观景长廊与星屿手冲咖啡馆二层全景露台";
          b.scene_snapshot.city = "海湾晨光小镇";
          b.scene_snapshot.backdrop_url = tinyPng;
          b.scene_art = {
            has_art: true,
            cache_key: "v410_lb_art",
            data_url: tinyPng,
          };
        };
        const context = await browser.newContext({
          viewport: { width: vp.width, height: vp.height },
          hasTouch: true,
          isMobile: true,
        });
        const page = await context.newPage();
        const mon = attachMonitors(page);
        try {
          await page.addInitScript(() => {
            window.__DOWNLOAD_CALLS__ = [];
            window.CompanionAndroidBridge = {
              downloadImage(url, filename) {
                window.__DOWNLOAD_CALLS__.push({ url, filename });
              },
              triggerHaptic() {},
              onMapReady() {},
            };
          });
          await page.goto(`http://127.0.0.1:${port}/?embed=android&theme=light`, { waitUntil: "domcontentloaded" });
          await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });
          await page.waitForTimeout(250);

          // Open scene view & expand fullscreen lightbox
          await page.evaluate(() => {
            document.querySelector('.mc-triad-btn[data-view="scene"]')?.click();
          });
          await page.waitForFunction(() => {
            const view = document.getElementById("view-scene");
            const img = document.querySelector("#scene-backdrop .mc-scene-art-img");
            return Boolean(view?.classList.contains("is-active") && img);
          }, null, { timeout: 10000 });
          await page.waitForTimeout(250);

          await page.click("#scene-backdrop", { force: true });
          await page.waitForFunction(() => {
            const lb = document.getElementById("scene-art-lightbox");
            return Boolean(lb && !lb.hidden);
          }, null, { timeout: 10000 });
          await page.waitForTimeout(180);

          const lb = await page.evaluate(() => {
            const bar = document.querySelector("#scene-art-lightbox .mc-scene-lb-bar");
            const title = document.getElementById("scene-art-lb-title");
            const closeBtn = document.getElementById("btn-scene-lb-close");
            const tools = document.querySelector("#scene-art-lightbox .mc-scene-lb-tools");
            const dlBtn = document.getElementById("btn-scene-lb-download");
            const tr = title.getBoundingClientRect();
            const cr = closeBtn.getBoundingClientRect();
            const toolsR = tools.getBoundingClientRect();
            const dlR = dlBtn.getBoundingClientRect();
            return {
              vw: window.innerWidth,
              vh: window.innerHeight,
              titleRect: { left: tr.left, top: tr.top, right: tr.right, bottom: tr.bottom, width: tr.width, height: tr.height },
              closeParentIsBar: closeBtn.parentElement === bar,
              closeInsideTools: tools.contains(closeBtn),
              closeRect: { left: cr.left, top: cr.top, right: cr.right, bottom: cr.bottom, width: cr.width, height: cr.height },
              toolsRect: { left: toolsR.left, top: toolsR.top, right: toolsR.right, bottom: toolsR.bottom, width: toolsR.width, height: toolsR.height },
              toolsPosition: window.getComputedStyle(tools).position,
              dlRect: { left: dlR.left, top: dlR.top, right: dlR.right, bottom: dlR.bottom, width: dlR.width, height: dlR.height },
            };
          });

          assert.ok(lb.titleRect.height <= 30, `${vp.name} lightbox title must stay single-line (<=30px), got ${lb.titleRect.height}px`);
          assert.equal(lb.closeParentIsBar, true, `${vp.name} #btn-scene-lb-close must be direct child of .mc-scene-lb-bar`);
          assert.equal(lb.closeInsideTools, false, `${vp.name} #btn-scene-lb-close must NOT be inside .mc-scene-lb-tools`);
          assert.ok(lb.closeRect.left >= lb.titleRect.right - 1, `${vp.name} close button must sit right of title`);
          assert.ok(lb.closeRect.right <= lb.vw + 1.5, `${vp.name} close button clipped horizontally`);
          assert.ok(Math.round(lb.closeRect.width) === 40 && Math.round(lb.closeRect.height) === 40, `${vp.name} close button must be 40x40px`);
          assert.equal(lb.toolsPosition, "fixed", `${vp.name} .mc-scene-lb-tools must be fixed floating bottom pill`);
          assert.ok(lb.toolsRect.top > lb.vh * 0.55, `${vp.name} .mc-scene-lb-tools must float near bottom of viewport`);
          assert.ok(
            lb.toolsRect.left >= -1 && lb.toolsRect.right <= lb.vw + 1.5 && lb.toolsRect.bottom <= lb.vh + 1.5,
            `${vp.name} .mc-scene-lb-tools must stay fully inside viewport: ${JSON.stringify(lb.toolsRect)}`
          );

          await page.click("#btn-scene-lb-download");
          await page.waitForTimeout(120);
          const dlCalls = await page.evaluate(() => window.__DOWNLOAD_CALLS__);
          assert.equal(dlCalls.length, 1, `${vp.name} clicking ⬇️ 下载原图 must invoke CompanionAndroidBridge.downloadImage once`);
          assert.equal(dlCalls[0].url, tinyPng, `${vp.name} downloadImage must pass exact scene artwork URL/dataUrl`);
          assert.match(dlCalls[0].filename, /\.png$/i, `${vp.name} downloadImage must pass safe .png filename`);

          assert.deepEqual(mon.consoleErrors, [], `${vp.name} lightbox console errors: ${mon.consoleErrors.join("; ")}`);
          assert.deepEqual(mon.pageErrors, [], `${vp.name} lightbox page errors: ${mon.pageErrors.join("; ")}`);
        } finally {
          stateRef.mutateBootstrap = null;
          await context.close();
        }
      }
    });

    // 7. v4.1.0 Wave 2B Idea #7: 3D-Flip Paper Journey Postcard + M-1 Native Download
    await testAsync("v4.1.0 Wave 2B #7 Journey Postcard (390x844): 3D flip front/back, dual-tone postmark & downloadImage", async () => {
      stateRef.theme = "dawn";
      const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
      const page = await context.newPage();
      const mon = attachMonitors(page);
      try {
        await page.addInitScript(() => {
          window.__JP_DOWNLOADS__ = [];
          window.CompanionAndroidBridge = {
            onMapReady() {},
            downloadImage(url, filename) {
              window.__JP_DOWNLOADS__.push({ url, filename });
            },
          };
        });
        await page.goto(`http://127.0.0.1:${port}/?embed=android&theme=light`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => window.__MC_READY__ === true, null, { timeout: 10000 });
        await page.waitForTimeout(220);

        const jpCheck = await page.evaluate(async () => {
          const mod = await import("./js/journey-postcard.js");
          const handle = mod.openJourneyPostcardModal(
            {
              entry_id: "e_e2e_1",
              city: "海湾镇",
              place_name: "海湾灯塔",
              transit_mode: "cycling",
              caption: "傍晚骑行抵达海湾灯塔，风里有淡淡松香。",
              created_at: "2026-12-07T17:45:00Z",
            },
            {
              state: {
                world: { role_name: "星屿伙伴" },
                user_live_context: { location: { city: "杭州" }, weather: { condition: "多云", temperature_c: 19 } },
                scene_snapshot: {
                  role_name: "星屿伙伴",
                  city: "海湾镇",
                  place_name: "海湾灯塔",
                  latitude: 35.3192,
                  longitude: 139.5467,
                  weather: { condition: "晴", temperature_c: 21 },
                  distance_arc: { distance_km: 680 },
                },
              },
            }
          );
          const modal = document.getElementById("mc-journey-postcard-modal");
          const dialog = modal.querySelector(".mc-jp-dialog");
          const card = document.getElementById("mc-jp-flip-card");
          const postmark = modal.querySelector(".mc-jp-postmark");
          const routeSvg = modal.querySelector(".mc-jp-route-svg");
          const dr = dialog.getBoundingClientRect();
          const frontFlipped = card.classList.contains("is-flipped");
          document.getElementById("btn-jp-flip").click();
          const backFlipped = card.classList.contains("is-flipped");
          const backAria = card.getAttribute("aria-pressed");
          const hasTempCompare = Boolean(modal.querySelector(".mc-jp-temp-compare"));
          const hasStampBox = Boolean(modal.querySelector(".mc-jp-stamp-box"));
          document.getElementById("btn-jp-save").click();
          await new Promise((r) => setTimeout(r, 120));
          handle.close();
          return {
            vw: window.innerWidth,
            dialogRight: dr.right,
            dialogLeft: dr.left,
            hasPostmark: Boolean(postmark),
            hasRouteSvg: Boolean(routeSvg),
            frontFlipped,
            backFlipped,
            backAria,
            hasTempCompare,
            hasStampBox,
            downloads: window.__JP_DOWNLOADS__,
          };
        });

        assert.equal(jpCheck.hasPostmark, true, "Front postcard must render dual-tone postmark SVG");
        assert.equal(jpCheck.hasRouteSvg, true, "Front postcard without photo must render miniature route arc SVG");
        assert.equal(jpCheck.frontFlipped, false, "Postcard must start on front face");
        assert.equal(jpCheck.backFlipped, true, "Clicking flip button must flip card to back face (.is-flipped)");
        assert.equal(jpCheck.backAria, "true", "Flipped card must update aria-pressed=true");
        assert.equal(jpCheck.hasTempCompare, true, "Back face must render two-city temperature comparison");
        assert.equal(jpCheck.hasStampBox, true, "Back face must render co-branded avatar stamp");
        assert.ok(jpCheck.dialogLeft >= -1 && jpCheck.dialogRight <= jpCheck.vw + 1.5, "Postcard modal must fit 390px viewport with 0 horizontal overflow");
        assert.equal(jpCheck.downloads.length, 1, "Clicking save postcard must invoke CompanionAndroidBridge.downloadImage");
        assert.ok(jpCheck.downloads[0].url.startsWith("data:image/png;base64,"), "Saved postcard must be PNG data URL");
        assert.match(jpCheck.downloads[0].filename, /\.png$/i);
        assert.deepEqual(mon.consoleErrors, [], `Postcard E2E console errors: ${mon.consoleErrors.join("; ")}`);
        assert.deepEqual(mon.pageErrors, [], `Postcard E2E page errors: ${mon.pageErrors.join("; ")}`);
      } finally {
        await context.close();
      }
    });

    // 8. v4.1.0 Wave 2B Idea #8: Dual-City Sky & Weather Resonance Ribbon in Pure-Text Mode
    await testAsync("v4.1.0 Wave 2B #8 Dual-City Sky Ribbon (390x844 ?tier=text): 52px ribbon, resonance badge & quick-chat", async () => {
      stateRef.theme = "dawn";
      stateRef.mutateBootstrap = (boot) => {
        boot.config = { ...(boot.config || {}), render_tier: "text", role_timezone_mode: "follow_user" };
        boot.scene_snapshot.weather = { condition: "细雨", temperature_c: 17 };
        boot.scene_snapshot.distance_arc = {
          ...(boot.scene_snapshot.distance_arc || {}),
          distance_km: 1240,
          timezone_mode: "follow_user",
        };
        boot.user_live_context.weather = { condition: "小雨", temperature_c: 18 };
      };
      const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
      const page = await context.newPage();
      const mon = attachMonitors(page);
      try {
        await page.addInitScript(() => {
          window.__QUICK_CHATS__ = [];
          window.CompanionAndroidBridge = {
            onMapReady() {},
            openQuickChat(jsonStr) {
              try { window.__QUICK_CHATS__.push(JSON.parse(jsonStr)); } catch (_) { window.__QUICK_CHATS__.push(jsonStr); }
            },
          };
        });
        await page.goto(`http://127.0.0.1:${port}/?tier=text&embed=android&theme=light`, { waitUntil: "domcontentloaded" });
        await page.waitForFunction(() => Boolean(document.querySelector("#mc-tcp-sky-ribbon-slot .mc-sky-ribbon")), null, { timeout: 10000 });
        await page.waitForTimeout(180);

        const ribbon = await page.evaluate(() => {
          const btn = document.querySelector("#mc-tcp-sky-ribbon-slot .mc-sky-ribbon");
          const badge = btn.querySelector(".mc-sky-ribbon-badge");
          const arc = btn.querySelector(".mc-sky-ribbon-arc-svg");
          const rect = btn.getBoundingClientRect();
          btn.click();
          return {
            vw: window.innerWidth,
            height: rect.height,
            left: rect.left,
            right: rect.right,
            hasArc: Boolean(arc),
            badgeKind: badge?.getAttribute("data-resonance-kind") || "",
            badgeText: badge?.textContent?.trim() || "",
            text: btn.textContent || "",
            quickChats: window.__QUICK_CHATS__,
          };
        });

        assert.ok(ribbon.height >= 52, `Sky ribbon must be >=52px tall, got ${ribbon.height}px`);
        assert.ok(ribbon.left >= -1 && ribbon.right <= ribbon.vw + 1.5, "Sky ribbon must stay inside 390px viewport");
        assert.equal(ribbon.hasArc, true, "Sky ribbon must render dashed arc SVG");
        assert.equal(ribbon.badgeKind, "shared_rain", `Expected shared_rain resonance badge, got ${ribbon.badgeKind}`);
        assert.ok(ribbon.badgeText.includes("两城同雨"), `Expected 两城同雨 badge, got ${ribbon.badgeText}`);
        assert.ok(ribbon.text.includes("同频"), `Expected 同频 connector on ribbon, got ${ribbon.text}`);
        assert.equal(ribbon.quickChats.length, 1, "Tapping sky ribbon must invoke quick-chat whisper with sky context");
        assert.equal(ribbon.quickChats[0].kind, "sky_resonance");
        assert.equal(ribbon.quickChats[0].resonance_kind, "shared_rain");
        assert.deepEqual(mon.consoleErrors, [], `Sky ribbon E2E console errors: ${mon.consoleErrors.join("; ")}`);
        assert.deepEqual(mon.pageErrors, [], `Sky ribbon E2E page errors: ${mon.pageErrors.join("; ")}`);
      } finally {
        stateRef.mutateBootstrap = null;
        await context.close();
      }
    });

    // 9. Apple Maps Redesign Matrix: 390x560 (AstrBot mobile iframe), 720x900 (squeezed narrow desktop), 390x844
    for (const vp of [
      { name: "390x560-astrbot-iframe", width: 390, height: 560, testPinch: true },
      { name: "720x900-narrow-desktop", width: 720, height: 900, testPinch: false },
      { name: "390x844-standard-mobile", width: 390, height: 844, testPinch: true },
    ]) {
      await testAsync(`Apple Maps Redesign (${vp.name}): 0 ETA/rail/pin collisions, <=1 search btn, single-col 4-btn rail, opaque untruncated peek, layer popover, fine zoom & pinch-zoom`, async () => {
        stateRef.theme = "dawn";
        stateRef.mutateBootstrap = (b) => {
          b.config.role_timezone_mode = "follow_user";
          b.scene_snapshot.city = "维也纳";
          b.scene_snapshot.place_name = "斯蒂芬大教堂";
          b.scene_snapshot.local_time_label = "17:17 CST";
          b.scene_snapshot.weather = { condition: "阵雨", temperature_c: 5 };
          b.scene_snapshot.status = "commuting";
          b.scene_snapshot.co_present = false;
          b.scene_snapshot.transit = {
            mode: "walk",
            active_leg_mode: "walk",
            to_place_id: "p_cafe",
            to_place_name: "维也纳金色大厅",
            from_place_id: "p_home",
            from_place_name: "斯蒂芬大教堂",
            progress: 0.48,
            eta_minutes: 14,
            current_lat: 35.3212,
            current_lng: 139.5494,
          };
          b.scene_snapshot.distance_arc = {
            ...b.scene_snapshot.distance_arc,
            timezone_mode: "follow_user",
          };
        };
        const context = await browser.newContext({
          viewport: { width: vp.width, height: vp.height },
          hasTouch: true,
          isMobile: true,
        });
        const page = await context.newPage();
        const mon = attachMonitors(page);
        try {
          await page.goto(`http://127.0.0.1:${port}/`, { waitUntil: "domcontentloaded" });
          await page.waitForFunction(() => Boolean(window.__MC_READY__ && window.__MC_MAP_DEBUG__?.getMap?.()), null, { timeout: 12000 });
          await page.waitForFunction(() => {
            const hud = document.getElementById("hud-travel-eta");
            const pin = document.querySelector(".mc-role-pin-pill");
            return Boolean(hud && !hud.hidden && pin);
          }, null, { timeout: 10000 });
          await page.waitForTimeout(300);

          const audit = await page.evaluate(() => {
            const isVis = (el) => {
              if (!el) return false;
              const st = getComputedStyle(el);
              if (st.display === "none" || st.visibility === "hidden" || Number(st.opacity) === 0) return false;
              const r = el.getBoundingClientRect();
              return r.width > 1 && r.height > 1;
            };
            const area = (a, b) => {
              if (!a || !b) return 0;
              const x = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
              const y = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
              return Math.round(x * y);
            };
            const rect = (el) => {
              if (!el || !isVis(el)) return null;
              const r = el.getBoundingClientRect();
              return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
            };
            const hud = document.getElementById("hud-travel-eta");
            const rail = document.getElementById("mc-mobile-map-rail");
            const pin = document.querySelector(".mc-role-pin-pill");
            const modeBar = document.getElementById("mc-m-mode-bar");
            const modePills = document.getElementById("mc-m-mode-pills");
            const triad = document.querySelector(".mc-triad");
            const sheet = document.getElementById("mobile-sheet");
            const weatherLine = document.getElementById("sheet-weather-line");
            const sheetTitle = document.getElementById("sheet-place-title");
            const searchButtons = [
              document.getElementById("btn-open-global-search"),
              document.getElementById("btn-m-mode-search"),
            ].filter(isVis);
            const railButtons = [...(rail?.querySelectorAll("button") || [])].filter(isVis);
            const etaRect = rect(hud);
            const railRect = rect(rail);
            const pinRect = rect(pin);
            const modeBarRect = rect(modeBar);
            const modePillsRect = rect(modePills);
            const sheetBg = sheet ? getComputedStyle(sheet).backgroundColor : "";
            const map = window.__MC_MAP_DEBUG__?.getMap?.();
            const canvas = document.querySelector("#slot-tier1-maplibre .maplibregl-canvas");
            return {
              vw: window.innerWidth,
              scrollW: document.documentElement.scrollWidth,
              visibleSearchCount: searchButtons.length,
              railButtonIds: railButtons.map((b) => b.id),
              railRect,
              etaRect,
              pinRect,
              modeBarRect,
              modePillsRect,
              triadH: triad ? Math.round(triad.getBoundingClientRect().height) : 0,
              etaHeadline: document.getElementById("hud-travel-eta-label")?.textContent?.trim() || "",
              etaSub: document.getElementById("hud-travel-eta-text")?.textContent?.trim() || "",
              hasRedundantLinearBar: Boolean(hud?.querySelector(".mc-hud-eta-track")),
              pinText: pin?.textContent?.trim() || "",
              hasPeekCta: Boolean(document.getElementById("btn-sheet-peek-cta")),
              hasPeekChevron: Boolean(document.getElementById("btn-sheet-peek-chevron")),
              sheetBg,
              sheetTitleText: sheetTitle?.textContent?.trim() || "",
              weatherText: weatherLine?.textContent?.trim() || "",
              weatherTruncated: weatherLine ? weatherLine.scrollWidth > weatherLine.clientWidth + 1 : true,
              overlaps: {
                etaRail: area(etaRect, railRect),
                etaPin: area(etaRect, pinRect),
                etaModeBar: area(etaRect, modeBarRect),
                railPin: area(railRect, pinRect),
                modeBarPin: area(modeBarRect, pinRect),
              },
              touchActionCanvas: canvas ? getComputedStyle(canvas).touchAction : "",
              touchZoomEnabled: Boolean(map?.touchZoomRotate?.isEnabled?.()),
              doubleClickZoomEnabled: Boolean(map?.doubleClickZoom?.isEnabled?.()),
              dragPanEnabled: Boolean(map?.dragPan?.isEnabled?.()),
              pointerEventsTopStack: getComputedStyle(document.getElementById("mc-m-top-stack")).pointerEvents,
              pointerEventsModeBar: getComputedStyle(modeBar).pointerEvents,
              pointerEventsRail: getComputedStyle(rail).pointerEvents,
            };
          });

          assert.ok(audit.scrollW <= audit.vw, `${vp.name} horizontal overflow: ${audit.scrollW} > ${audit.vw}`);
          assert.ok(audit.visibleSearchCount <= 1, `${vp.name} must show <= 1 search button, got ${audit.visibleSearchCount}`);
          assert.ok(audit.railRect && audit.railRect.width <= 52, `${vp.name} rail must be single-column <=52px wide, got ${audit.railRect?.width}px`);
          assert.deepEqual(
            audit.railButtonIds,
            ["btn-m-rail-locate-role", "btn-m-rail-locate-user", "btn-m-rail-layers-toggle", "btn-m-rail-tools"],
            `${vp.name} rail must contain strictly 4 Apple Maps buttons`
          );
          assert.ok(audit.triadH >= 32 && audit.triadH <= 38, `${vp.name} .mc-triad height must be ~36px, got ${audit.triadH}px`);
          if (vp.width >= 700) {
            assert.ok(audit.modePillsRect && audit.modePillsRect.width <= 460, `${vp.name} mode pills must stay compact (<=460px), got ${audit.modePillsRect?.width}px`);
          }
          assert.equal(audit.etaHeadline, "前往 维也纳金色大厅", `${vp.name} ETA line 1 must show full destination`);
          assert.match(audit.etaSub, /步行\s*·\s*预计\s*14\s*分钟/, `${vp.name} ETA line 2 must show mode + ETA`);
          assert.equal(audit.hasRedundantLinearBar, false, `${vp.name} ETA HUD must remove redundant linear bar`);
          assert.ok(audit.pinText.includes("行进中") && !audit.pinText.includes("维也纳金色大厅"), `${vp.name} pin pill must not duplicate ETA destination, got "${audit.pinText}"`);
          assert.equal(audit.hasPeekCta, false, `${vp.name} peek sheet must NOT render duplicate brown [场景] CTA`);
          assert.equal(audit.hasPeekChevron, true, `${vp.name} peek sheet must render expand chevron`);
          assert.match(audit.sheetBg, /^rgb\(/, `${vp.name} #mobile-sheet must be 100% opaque rgb(), got ${audit.sheetBg}`);
          assert.equal(audit.sheetTitleText, "前往 维也纳金色大厅", `${vp.name} peek sheet title must sync with traveling destination`);
          assert.equal(audit.weatherTruncated, false, `${vp.name} peek weather line "${audit.weatherText}" must NOT truncate`);
          assert.deepEqual(audit.overlaps, { etaRail: 0, etaPin: 0, etaModeBar: 0, railPin: 0, modeBarPin: 0 }, `${vp.name} zero overlap required: ${JSON.stringify(audit.overlaps)}`);
          assert.equal(audit.touchActionCanvas, "none", `${vp.name} map canvas must enforce touch-action: none`);
          assert.equal(audit.touchZoomEnabled, true, `${vp.name} touchZoomRotate must be enabled`);
          assert.equal(audit.doubleClickZoomEnabled, true, `${vp.name} doubleClickZoom must be enabled`);
          assert.equal(audit.dragPanEnabled, true, `${vp.name} dragPan must be enabled`);
          assert.equal(audit.pointerEventsTopStack, "none", `${vp.name} #mc-m-top-stack must pass through empty touches`);
          assert.equal(audit.pointerEventsModeBar, "none", `${vp.name} #mc-m-mode-bar must pass through empty touches`);
          assert.equal(audit.pointerEventsRail, "none", `${vp.name} #mc-mobile-map-rail must pass through gap touches`);

          // Layer popover check
          await page.click("#btn-m-rail-layers-toggle");
          await page.waitForTimeout(140);
          assert.equal(await page.locator("#mc-m-layers-popover").isVisible(), true, `${vp.name} layer popover must open`);
          await page.click("#btn-m-rail-fog");
          await page.waitForTimeout(100);
          assert.equal(
            await page.evaluate(() => document.getElementById("btn-m-rail-fog")?.classList.contains("is-active")),
            true,
            `${vp.name} toggling 迷雾 inside layer popover must activate it`
          );
          await page.click("#btn-m-rail-layers-toggle");
          await page.waitForTimeout(120);
          assert.equal(await page.locator("#mc-m-layers-popover").isVisible(), false, `${vp.name} layer popover must close cleanly`);

          // Fine zoom inside ⋯ tools sheet check
          const zBeforeTools = await page.evaluate(() => window.__MC_MAP_DEBUG__.getZoom());
          await page.click("#btn-m-rail-tools");
          await page.waitForTimeout(180);
          assert.equal(await page.locator("#btn-m-tool-zoom-in").isVisible(), true, `${vp.name} fine zoom + must exist in ⋯ sheet`);
          await page.click("#btn-m-tool-zoom-in");
          await page.waitForTimeout(450);
          const zAfterToolsIn = await page.evaluate(() => window.__MC_MAP_DEBUG__.getZoom());
          assert.ok(zAfterToolsIn > zBeforeTools + 0.2, `${vp.name} fine zoom + must increase zoom (${zBeforeTools} -> ${zAfterToolsIn})`);
          await page.click("#btn-m-bs-close");
          await page.waitForTimeout(150);

          // Peek chevron expand -> collapse cleanly back to peek!
          await page.click("#btn-sheet-peek-chevron");
          await page.waitForTimeout(320);
          assert.equal(await page.evaluate(() => document.getElementById("mobile-sheet")?.dataset.snap), "half", `${vp.name} chevron click 1 must expand sheet to half`);
          await page.click("#btn-sheet-peek-chevron");
          await page.waitForTimeout(320);
          assert.equal(await page.evaluate(() => document.getElementById("mobile-sheet")?.dataset.snap), "peek", `${vp.name} chevron click 2 must collapse sheet back to peek`);

          // Globe space backdrop softening check (not harsh pure #000 / #030816)
          const spaceColors = await page.evaluate(() => {
            const st = getComputedStyle(document.documentElement);
            return {
              bg: st.getPropertyValue("--mc-space-bg").trim().toLowerCase(),
              radial: st.getPropertyValue("--mc-space-radial").trim().toLowerCase(),
            };
          });
          assert.equal(spaceColors.bg.includes("#000") || spaceColors.bg === "#03060f", false, `${vp.name} --mc-space-bg must be softened deep twilight slate, got ${spaceColors.bg}`);
          assert.equal(spaceColors.radial.includes("#02050c"), false, `${vp.name} --mc-space-radial must be softened, got ${spaceColors.radial}`);

          // Real Mobile Touch Pinch-to-Zoom (pinch-out & pinch-in), Double-Tap Zoom & Single-Finger Drag Pan!
          if (vp.testPinch) {
            const gestureRes = await page.evaluate(async () => {
              const map = window.__MC_MAP_DEBUG__.getMap();
              const canvas = map.getCanvas();
              const rect = canvas.getBoundingClientRect();
              const cx = rect.left + rect.width * 0.44;
              const cy = rect.top + rect.height * 0.56;
              const makeTouch = (id, x, y) => new Touch({ identifier: id, target: canvas, clientX: x, clientY: y, pageX: x, pageY: y, screenX: x, screenY: y });
              const fireTouch = (type, touches, changed) => {
                const ev = new TouchEvent(type, { cancelable: true, bubbles: true, touches, targetTouches: touches, changedTouches: changed });
                canvas.dispatchEvent(ev);
              };
              const wait = (ms) => new Promise((r) => setTimeout(r, ms));

              // Stabilize at z=12 before touch gestures
              map.jumpTo({ center: [139.5467, 35.3192], zoom: 12, pitch: 0, bearing: 0 });
              await wait(120);

              // 1) Two-finger PINCH-OUT (spread fingers apart -> zoom IN)
              const zStartOut = map.getZoom();
              let t1 = makeTouch(1, cx - 28, cy);
              let t2 = makeTouch(2, cx + 28, cy);
              fireTouch("touchstart", [t1, t2], [t1, t2]);
              for (let i = 1; i <= 10; i++) {
                await wait(18);
                const dx = 28 + i * 9;
                t1 = makeTouch(1, cx - dx, cy);
                t2 = makeTouch(2, cx + dx, cy);
                fireTouch("touchmove", [t1, t2], [t1, t2]);
              }
              fireTouch("touchend", [], [t1, t2]);
              await wait(220);
              const zAfterPinchOut = map.getZoom();

              // 2) Two-finger PINCH-IN (bring fingers together -> zoom OUT)
              const zStartIn = map.getZoom();
              t1 = makeTouch(3, cx - 115, cy);
              t2 = makeTouch(4, cx + 115, cy);
              fireTouch("touchstart", [t1, t2], [t1, t2]);
              for (let i = 1; i <= 10; i++) {
                await wait(18);
                const dx = 115 - i * 8.5;
                t1 = makeTouch(3, cx - dx, cy);
                t2 = makeTouch(4, cx + dx, cy);
                fireTouch("touchmove", [t1, t2], [t1, t2]);
              }
              fireTouch("touchend", [], [t1, t2]);
              await wait(220);
              const zAfterPinchIn = map.getZoom();

              // 3) Single-finger DRAG PAN
              const cBeforePan = map.getCenter();
              let p1 = makeTouch(5, cx, cy);
              fireTouch("touchstart", [p1], [p1]);
              for (let i = 1; i <= 8; i++) {
                await wait(16);
                p1 = makeTouch(5, cx + i * 10, cy + i * 6);
                fireTouch("touchmove", [p1], [p1]);
              }
              fireTouch("touchend", [], [p1]);
              await wait(260);
              const cAfterPan = map.getCenter();
              const panDelta = Math.hypot(cAfterPan.lng - cBeforePan.lng, cAfterPan.lat - cBeforePan.lat);

              // 4) Double-tap zoom (two quick touch tap pairs)
              const zBeforeDbl = map.getZoom();
              let d1 = makeTouch(6, cx, cy);
              fireTouch("touchstart", [d1], [d1]);
              await wait(20);
              fireTouch("touchend", [], [d1]);
              await wait(70);
              let d2 = makeTouch(7, cx, cy);
              fireTouch("touchstart", [d2], [d2]);
              await wait(20);
              fireTouch("touchend", [], [d2]);
              await wait(480);
              const zAfterDbl = map.getZoom();

              return { zStartOut, zAfterPinchOut, zStartIn, zAfterPinchIn, panDelta, zBeforeDbl, zAfterDbl };
            });

            assert.ok(
              gestureRes.zAfterPinchOut > gestureRes.zStartOut + 0.35,
              `${vp.name} two-finger pinch-out must zoom in (${gestureRes.zStartOut.toFixed(2)} -> ${gestureRes.zAfterPinchOut.toFixed(2)})`
            );
            assert.ok(
              gestureRes.zAfterPinchIn < gestureRes.zStartIn - 0.35,
              `${vp.name} two-finger pinch-in must zoom out (${gestureRes.zStartIn.toFixed(2)} -> ${gestureRes.zAfterPinchIn.toFixed(2)})`
            );
            assert.ok(
              gestureRes.panDelta > 0.002,
              `${vp.name} single-finger drag pan must move map center (delta=${gestureRes.panDelta})`
            );
            assert.ok(
              gestureRes.zAfterDbl > gestureRes.zBeforeDbl + 0.35,
              `${vp.name} double-tap must zoom in (${gestureRes.zBeforeDbl.toFixed(2)} -> ${gestureRes.zAfterDbl.toFixed(2)})`
            );
          }

          assert.deepEqual(mon.consoleErrors, [], `${vp.name} console errors: ${mon.consoleErrors.join("; ")}`);
          assert.deepEqual(mon.pageErrors, [], `${vp.name} page errors: ${mon.pageErrors.join("; ")}`);
        } finally {
          stateRef.mutateBootstrap = null;
          await context.close();
        }
      });
    }
  } finally {
    await browser.close();
    server.close();
  }

  console.log("\nMeasured Mobile Metrics:", JSON.stringify(metricsReport));
  console.log(`\nSummary: ${passed} passed, ${failed} failed.`);
  if (failed > 0) process.exit(1);
}

runSuite().catch((err) => {
  console.error(err);
  process.exit(1);
});

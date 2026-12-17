/**
 * Comprehensive v2.8.0 UI Fusion, Real-Time Co-Build Sync & Release Parity Test Suite
 * Run with: node --test tests/test_v280_ui_integration.mjs
 */

import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const CSS_DIRS = [path.join(PAGE_DIR, "styles"), path.join(PAGE_DIR, "css")];

const importJs = (rel) => import(pathToFileURL(path.join(JS_DIR, rel)).href);
const apiMod = await importJs("api-client.js");
const sseMod = await importJs("sse-sync-client.js");
const storeMod = await importJs("state-store.js");
const studioMod = await importJs("indoor-studio-controller.js");
const earthToolsMod = await importJs("map-earth-tools.js");

describe("v2.8.0 index.html Asset & Script Order", () => {
  it("loads local world-studio.css, indoor-catalog.js, indoor-studio-controller.js & 2D indoor shell with 0 CDN", () => {
    const html = fs.readFileSync(path.join(PAGE_DIR, "index.html"), "utf8");
    assert.ok(
      html.includes("./styles/world-studio.css") || html.includes("./dist/app.css?v="),
      "Missing world-studio.css or bundled dist/app.css stylesheet link"
    );
    const lazyJs = fs.readFileSync(path.join(JS_DIR, "lazy-controllers.js"), "utf8");
    const indoorCtrlJs = fs.readFileSync(path.join(JS_DIR, "indoor-studio-controller.js"), "utf8");
    assert.match(lazyJs, /import\("\.\/indoor-studio-controller\.js(?:\?v=[^"]+)?"\)/, "lazy-controllers.js must lazy-import indoor-studio-controller.js");
    assert.ok(indoorCtrlJs.includes("./indoor-catalog.js"), "indoor-studio-controller.js must import indoor-catalog.js");
    const appIdx = html.search(/<script type="module" src="\.\/(?:dist\/boot|js\/app)\.js(?:\?[^"]*)?"><\/script>/);
    assert.ok(appIdx > 0, "dist/boot.js or js/app.js module script must be present");

    for (const id of [
      "indoor-studio-shell",
      "indoor-mode-header",
      "indoor-renderer-root",
    ]) {
      assert.ok(html.includes(`id="${id}"`), `Missing #${id} in index.html`);
    }
    assert.ok(!/https?:\/\/(unpkg\.com|cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com)/i.test(html), "Zero CDN allowed in index.html");
  });
});

describe("v2.8.0 API Client Dual-Channel Routing (/api/* <-> /page/*)", () => {
  it("routes all v2.8.0 indoor/vision/events helpers cleanly through Dashboard bridge with clean endpoints", async () => {
    const calls = [];
    const fakeBridge = {
      apiGet(endpoint, params) {
        calls.push({ method: "GET", endpoint, params });
        return { status: "ok", data: { ok: true, endpoint, params } };
      },
      apiPost(endpoint, payload) {
        calls.push({ method: "POST", endpoint, payload });
        return { status: "ok", data: { ok: true, endpoint, payload } };
      },
    };
    const prevWin = globalThis.window;
    globalThis.window = { AstrBotPluginView: fakeBridge, location: { search: "" } };
    try {
      const cli = new apiMod.MapCompanionApiClient();
      assert.equal(cli.isDashboardHost, true);

      await cli.postVisionSnapshot({ target: "room", data_url: "data:image/jpeg;base64,AA==" });
      await cli.cobuildRoom({ space_id: "sp_1", operations: [{ op: "set_lighting", lamps_on: true }] });
      await cli.getIndoorProposals({ space_id: "sp_1", status: "pending" });
      await cli.decideIndoorProposal("prop_42", "approve");
      await cli.getIndoorHistory({ space_id: "sp_1", limit: 20 });
      await cli.restoreIndoorHistory(3, { space_id: "sp_1" });
      await cli.exportIndoorBlueprint({ space_id: "sp_1" });
      await cli.importIndoorBlueprint({ compact_code: "MCBP1:abc", space_id: "sp_1" });
      await cli.pollEvents({ since_seq: 7 });

      const endpoints = calls.map((c) => `${c.method} ${c.endpoint}`);
      assert.deepEqual(endpoints, [
        "POST page/vision/snapshot",
        "POST page/indoor/cobuild",
        "GET page/indoor/proposals",
        "POST page/indoor/proposals/decide",
        "GET page/indoor/history",
        "POST page/indoor/history/restore",
        "GET page/indoor/blueprint/export",
        "POST page/indoor/blueprint/import",
        "GET page/events/poll",
      ]);
      for (const c of calls) {
        assert.ok(!/[?#\\]/.test(c.endpoint), `Dirty bridge endpoint: ${c.endpoint}`);
      }

      cli.setDirectLoopbackBase("http://127.0.0.1:18765");
      assert.equal(cli.getSseStreamUrl(), "http://127.0.0.1:18765/api/events/stream?scope=private");
    } finally {
      globalThis.window = prevWin;
    }
  });
});

describe("v2.8.0 Canonical SSE Events & Dashboard Adaptive 1.5s Poller", () => {
  it("subscribes to all 16 canonical events, builds loopback SSE URLs, and routes v2.8 events safely", async () => {
    const requiredEvents = [
      "presence_updated",
      "mood_updated",
      "art_job_updated",
      "avatar_updated",
      "album_updated",
      "routine_moved",
      "room_cobuild_delta",
      "room_proposal_created",
      "room_proposal_decided",
      "indoor_layout_updated",
      "world_updated",
      "photo_pinned",
      "memory_added",
      "memory_deleted",
      "itinerary_updated",
      "user_device_update",
    ];
    for (const ev of requiredEvents) {
      assert.ok(sseMod.SSE_EVENT_TYPES.includes(ev), `SSE_EVENT_TYPES missing ${ev}`);
    }

    assert.equal(
      sseMod.buildSseUrl("about:srcdoc", "private", "http://127.0.0.1:18765"),
      "http://127.0.0.1:18765/api/events/stream?scope=private"
    );

    const dispatched = [];
    const fakeApp = {
      indoorStudio: {
        handleCoBuildDelta: (d) => dispatched.push(["delta", d]),
        handleProposalCreated: (p) => dispatched.push(["prop_new", p]),
        handleProposalDecided: (p) => dispatched.push(["prop_dec", p]),
        handleLayoutUpdated: (l) => dispatched.push(["layout", l]),
      },
      _mergePhotoPins: (pins) => dispatched.push(["pins", pins]),
    };
    const st = storeMod.store;
    st.set({ scope: "private", indoor_spaces: [{ space_id: "sp_1", name: "小屋", layout_rev: 1 }], place_memories: [] }, "test_init");

    sseMod.routeSseEventToApp(fakeApp, st, {
      type: "room_cobuild_delta",
      data: { actor: "bot", layout_rev: 2, indoor_space: { space_id: "sp_1", name: "小屋", layout_rev: 2 } },
    });
    assert.equal(st.state.indoor_spaces[0].layout_rev, 2);
    assert.equal(dispatched[0][0], "delta");

    sseMod.routeSseEventToApp(fakeApp, st, { type: "room_proposal_created", data: { proposal: { proposal_id: "p1" } } });
    sseMod.routeSseEventToApp(fakeApp, st, { type: "room_proposal_decided", data: { proposal_id: "p1", decision: "approved" } });
    sseMod.routeSseEventToApp(fakeApp, st, { type: "memory_added", data: { memory_id: "m1", text: "暖光下午茶" } });
    assert.equal(st.state.place_memories.length, 1);
    sseMod.routeSseEventToApp(fakeApp, st, { type: "memory_deleted", data: { memory_id: "m1" } });
    assert.equal(st.state.place_memories.length, 0);

    // DashboardEventPoller monotonic sequence tracking + fast/idle delay + pause suppression
    const pollSeqs = [];
    const received = [];
    let fastMode = true;
    let paused = false;
    const poller = new sseMod.DashboardEventPoller({
      pollFn: async ({ since_seq }) => {
        pollSeqs.push(since_seq);
        if (since_seq === 0) return { latest_seq: 10, events: [] };
        return {
          latest_seq: 12,
          events: [
            { seq: 11, type: "room_cobuild_delta", data: { actor: "bot", layout_rev: 3 } },
            { seq: 12, type: "room_proposal_created", data: { proposal: { proposal_id: "p2" } } },
          ],
        };
      },
      onEvent: (ev) => received.push(ev),
      isFastMode: () => fastMode,
      isPaused: () => paused,
    });
    poller._running = true;
    await poller.pollOnce();
    assert.equal(poller.lastSeq, 10);
    assert.equal(received.length, 0, "Initial handshake should sync cursor without replaying old toasts");
    await poller.pollOnce();
    assert.equal(poller.lastSeq, 12);
    assert.equal(received.length, 2);
    assert.equal(poller._computeNextDelay(), sseMod.FAST_POLL_INTERVAL_MS);
    fastMode = false;
    assert.equal(poller._computeNextDelay(), sseMod.IDLE_POLL_INTERVAL_MS);
    paused = true;
    const skipRes = await poller.pollOnce();
    assert.equal(skipRes.skipped, true);
    poller.stop();
  });
});

describe("v2.8.0 IndoorStudioController Runtime Behaviors", () => {
  it("resolves 2D mode, environment, memory photos, Bot Co-Build delta, proposal approval & history restore", async () => {
    assert.equal(studioMod.resolveInitialIndoorMode({ render_mode: "2d" }, null), "2d");
    assert.equal(studioMod.resolveInitialIndoorMode({ render_mode: "3d" }, "3d"), "2d");
    assert.equal(studioMod.resolveInitialIndoorMode({}, null), "2d");

    const envNat = studioMod.buildStageEnvironmentFromState({
      scene_snapshot: { local_time_label: "18:30", weather: { condition: "细雨", temperature_c: 19 }, city: "京都" },
    }, "natural");
    assert.equal(envNat.hour, 18.5);
    assert.equal(envNat.weather, "细雨");
    assert.equal(envNat.tempC, 19);
    assert.equal(envNat.locationName, "京都");

    const envNight = studioMod.buildStageEnvironmentFromState({}, "warm_night");
    assert.equal(envNight.hour, 21.5);

    const photos = studioMod.resolveMemoryPhotoUrlsForSpace(
      {
        photo_pins: [
          { pin_id: "p0", place_id: "other", data_url: "data:image/png;base64,BBB" },
          { pin_id: "p1", place_id: "home", thumb_ref: "PCNIMG1:offloaded" },
          { pin_id: "p2", place_id: "home", data_url: "data:image/jpeg;base64,AAA" },
        ],
      },
      { place_id: "home" }
    );
    assert.equal(photos.length, 2);
    assert.equal(photos[0].pin.pin_id, "p2", "Must prioritize current place and skip PCNIMG1 tokens");

    const norm = studioMod.normalizeCoBuildDeltaForStage({
      ops: [{ op: "move_item", room_id: "living", item: { item_id: "sofa_1", x: 120, y: 90, rotation: 90 } }],
    });
    assert.equal(norm.ops[0].item_id, "sofa_1");
    assert.equal(norm.ops[0].x, 120);
    assert.equal(norm.ops[0].rotation, 90);

    // Controller integration with mock stage & mock API
    const apiLog = [];
    const scope = { role_id: "test", world_id: "garden", space_id: "sp_1", place_id: "home" };
    const proposal = { ...scope, proposal_id: "prop_9", status: "pending", base_rev: 4, room_id: "living" };
    const mockApi = {
      getIndoorProposals: async params => ({ space_id: params.space_id, proposals: [proposal] }),
      postVisionSnapshot: async (p) => { apiLog.push(["snapshot", p]); return { ok: true }; },
      decideIndoorProposal: async (id, dec, extra) => {
        apiLog.push(["decide", id, dec, extra]);
        return { ok: true, proposal, decision: "approved", result: { indoor_space: { ...scope, name: "小屋", layout_rev: 5 } } };
      },
      restoreIndoorHistory: async (rev, params) => {
        apiLog.push(["restore", rev, params]);
        return { ok: true, restored_from_rev: rev, indoor_space: { ...scope, name: "小屋", layout_rev: 6 } };
      },
    };
    const rendered = [];
    const toasts = [];
    storeMod.store.set({
      activeView: "indoor", activeIndoorSpaceId: scope.space_id, scope: "private", edit_version: 1,
      world: { role_id: scope.role_id, world_id: scope.world_id }, indoor_spaces: [{ ...scope, layout_rev: 4 }]
    }, "test_view");
    const ctrl = new studioMod.IndoorStudioController(
      {
        ui: { toast: (m) => toasts.push(m) },
        indoorRenderer: { render: (st) => rendered.push(st) },
      },
      { apiClient: mockApi, store: storeMod.store }
    );

    ctrl.handleCoBuildDelta({
      actor: "bot",
      space_id: "sp_1",
      layout_rev: 4,
      narration: "给你在窗边摆了一盏暖黄落地灯",
      ops: [{ op: "place_item", room_id: "living", item: { item_id: "lamp_new", type: "floor_lamp" } }],
    });
    assert.equal(rendered.length, 1);
    assert.ok(toasts.some((t) => t.includes("暖黄落地灯")));

    await ctrl.loadPendingProposals();
    await Promise.all([ctrl.decideProposal("prop_9", "approve"), ctrl.decideProposal("prop_9", "approve")]);
    assert.equal(apiLog.length, 1);
    assert.equal(apiLog[0][3].base_rev, 4);
    assert.equal(apiLog[0][3].world_id, scope.world_id);
    assert.ok(apiLog.some((e) => e[0] === "decide" && e[1] === "prop_9" && e[2] === "approve"));

    await ctrl.loadPendingProposals();
    await ctrl.restoreHistoryRevision(3, "sp_1");
    assert.equal(apiLog.length, 1, "Do not guess when a historical version has no record id");
    await ctrl.restoreHistoryRevision(3, "sp_1", 42);
    assert.equal(apiLog[1][2].revision_id, 42);
    assert.equal(apiLog[1][2].base_rev, 5);
    assert.ok(apiLog.some((e) => e[0] === "restore" && e[1] === 3));

    ctrl.dispose();
  });

  it("Round 2 Polish: fixes 星夜 phase guard, destination solar hour, VOYAGER_WONDERS search & Dashboard relative avatar guard", () => {
    // 1. Night phase guard (01:21 must NEVER be labeled 晨曦!)
    assert.equal(studioMod.resolveSolarPhaseLabel(1.35), "星夜");
    assert.equal(studioMod.resolveSolarPhaseLabel(4.9), "星夜");
    assert.equal(studioMod.resolveSolarPhaseLabel(21.5), "星夜");
    assert.equal(studioMod.resolveSolarPhaseLabel(6.2), "晨曦");
    assert.equal(studioMod.resolveSolarPhaseLabel(18.0), "落日");

    // 2. Destination solar hour preferred over follow_user Beijing 01:21 CST clock
    const destHour = studioMod.parseSolarHour(
      {
        local_time_label: "01:21 CST",
        local_hour: 1,
        timezone: "Asia/Shanghai",
        solar_phase: "dusk",
        distance_arc: { timezone_mode: "follow_user" },
      },
      { config: { role_timezone_mode: "follow_user" } }
    );
    assert.ok(destHour >= 17 && destHour <= 19, `Expected destination dusk hour (17..19), got ${destHour}`);
    assert.equal(studioMod.resolveSolarPhaseLabel(destHour), "落日");

    // 3. Curated VOYAGER_WONDERS fuzzy search matches Chinese wonder names
    const patagonia = earthToolsMod.searchWorldWonders("百内国家公园三塔峰");
    assert.ok(patagonia.length >= 1 && patagonia[0].id === "patagonia" && patagonia[0].wikiTitle === "百內國家公園");
    const gbr = earthToolsMod.searchWorldWonders("大堡礁心形礁");
    assert.ok(gbr.length >= 1 && gbr[0].id === "great_barrier_reef" && gbr[0].wikiTitle === "大堡礁");
    const fuji = earthToolsMod.searchWorldWonders("富士山");
    assert.ok(fuji.length >= 1 && fuji[0].id === "fuji");

    // 4. Dashboard :6185 iframe relative ./api/avatar guard prevents HTTP 404 before data_url hydration
    const snapRel = { character_layer: { avatar_url: "./api/avatar/character?v=etag1" } };
    assert.equal(
      apiMod.resolveSafeAvatarSrc({ resolvedAvatarSrc: "" }, snapRel, { isDashboardHost: true, directLoopbackBase: "" }),
      "",
      "Must suppress relative ./api/ avatar URL on Dashboard host before data_url or loopback arrives"
    );
    assert.equal(
      apiMod.resolveSafeAvatarSrc({ resolvedAvatarSrc: "" }, snapRel, { isDashboardHost: true, directLoopbackBase: "http://127.0.0.1:18765" }),
      "http://127.0.0.1:18765/api/avatar/character?v=etag1",
      "Must rewrite to direct :18765 loopback when available"
    );
    assert.equal(
      apiMod.resolveSafeAvatarSrc({ resolvedAvatarSrc: "data:image/png;base64,AAA" }, snapRel, { isDashboardHost: true }),
      "data:image/png;base64,AAA"
    );
    assert.equal(
      apiMod.resolveSafeAvatarSrc({ resolvedAvatarSrc: "" }, snapRel, { isDashboardHost: false }),
      "./api/avatar/character?v=etag1",
      "Standalone host must retain relative ./api/ avatar URL"
    );

    // 5. CSS layout polish assertions (wiki hero cover, duplicate 2D header hidden)
    const mapCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "map-views.css"), "utf8");
    assert.match(mapCss, /\.mc-ge-ambient-img\s*\{[^}]*width:\s*100%[^}]*height:\s*156px[^}]*object-fit:\s*cover/s);
    const studioCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "world-studio.css"), "utf8");
    assert.ok(studioCss.includes(".mc-indoor-studio-shell #indoor-renderer-root .mc-indoor-header"), "Must hide duplicate 2D header");
  });
});

describe("v2.8.0 Strict Repo Quality Gates & Release Parity", () => {
  it("enforces ALL non-vendor JS <= 1,200 lines (studio controller <= 1,050), 0 raw px radius, 0 bare localStorage, 0 CDN/CARTO & v2.8.0 parity", () => {
    const jsFiles = [
      ...fs.readdirSync(JS_DIR).filter((f) => f.endsWith(".js")).map((f) => path.join(JS_DIR, f)),
      path.join(PAGE_DIR, "offline-packs-ui.js"),
    ];
    for (const fp of jsFiles) {
      const base = path.basename(fp);
      const src = fs.readFileSync(fp, "utf8");
      const lines = src.split(/\r?\n/).length;
      assert.ok(lines <= 1200, `${base} exceeds 1,200 lines (${lines})`);
      if (base === "indoor-studio-controller.js") {
        assert.ok(lines <= 1050, `indoor-studio-controller.js exceeds 1,050 lines (${lines})`);
      }
      execFileSync(process.execPath, ["--check", fp], { stdio: "pipe" });
      if (base !== "state-store.js") {
        assert.ok(!/\blocalStorage\b/.test(src), `Bare localStorage found in ${base}`);
      }
      assert.ok(!/cdn\.jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com/i.test(src), `CDN URL found in ${base}`);
      assert.ok(!/basemaps\.cartocdn\.com/i.test(src), `CARTO URL found in ${base}`);
    }

    for (const dir of CSS_DIRS) {
      if (!fs.existsSync(dir)) continue;
      for (const f of fs.readdirSync(dir).filter((x) => x.endsWith(".css"))) {
        const css = fs.readFileSync(path.join(dir, f), "utf8");
        const rawPx = css.match(/border-radius\s*:\s*\d+(?:\.\d+)?px\b/gi) || [];
        assert.equal(rawPx.length, 0, `Raw px border-radius in ${f}: ${rawPx.join(", ")}`);
      }
    }

    const mainVerMatch = fs.readFileSync(path.join(ROOT, "main.py"), "utf8").match(/^PLUGIN_VERSION\s*=\s*"(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)"/m);
    assert.ok(mainVerMatch, "main.py must declare semantic PLUGIN_VERSION");
    const ver = mainVerMatch[1];
    const [maj] = ver.split("-")[0].split(".").map(Number);
    assert.ok(maj >= 1, `PLUGIN_VERSION must be >= 1.0.0, got ${ver}`);
    const escVer = ver.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    assert.match(fs.readFileSync(path.join(ROOT, "metadata.yaml"), "utf8"), new RegExp(`^version:\\s*"?${escVer}"?\\s*$`, "m"));
    assert.match(fs.readFileSync(path.join(ROOT, "pyproject.toml"), "utf8"), new RegExp(`^version\\s*=\\s*"${escVer}"`, "m"));
    assert.ok(fs.readFileSync(path.join(ROOT, "RELEASE_NOTES.md"), "utf8").includes(`## v${ver}`));
  });
});

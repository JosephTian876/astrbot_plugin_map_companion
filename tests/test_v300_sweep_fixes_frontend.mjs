/**
 * v3.0.0 Class 5 Frontend Regression Tests:
 * 1. memory-capsule-modal.js: zero relative ./api/scene/art/... <img> 404s on Dashboard without loopback;
 *    clean hydration via getSceneArtData() -> data_url.
 * 2. api-client.js + sse-sync-client.js:
 *    - getBrandIconImageUrl(), getTileStyleUrl(), getTileUrlTemplate(), getSseStreamUrl(), buildSseUrl()
 *      return "" (or directLoopbackBase when set) on Dashboard / opaque hosts without emitting relative ./api/ URLs.
 */

import { describe, it } from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

const importJs = (rel) => import(pathToFileURL(path.join(JS_DIR, rel)).href);
const apiMod = await importJs("api-client.js");
const sseMod = await importJs("sse-sync-client.js");
const capMod = await importJs("memory-capsule-modal.js");

function withMockWindow(mockWin, fn) {
  const prevWin = globalThis.window;
  globalThis.window = mockWin;
  try {
    return fn();
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
}

async function withMockWindowAsync(mockWin, fn) {
  const prevWin = globalThis.window;
  globalThis.window = mockWin;
  try {
    return await fn();
  } finally {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
}

describe("Class 5 Fix 4 — MemoryCapsuleModal Dashboard Opaque Iframe 404 Guard", () => {
  it("suppresses relative ./api/scene/art/... on Dashboard without loopback, uses direct loopback when present, and hydrates data_url", async () => {
    const rawMem = {
      memory_id: "mem_dash_1",
      title: "雨夜听雨",
      content: "窗外下着绵绵细雨。",
      source: "memory_companion",
      metadata: { geo_place_id: "p_1", geo_place_name: "暖光书房", art_key: "art_deadbeef1234" },
    };

    // 1. Dashboard without directLoopbackBase -> imageUrl MUST be "" (zero ./api/ 404!)
    const vmDashNoDirect = capMod.normalizeCapsuleViewModel(
      rawMem,
      { places: [], album_entries: [] },
      { apiClient: { isDashboardHost: true, directLoopbackBase: "" } }
    );
    assert.equal(vmDashNoDirect.imageUrl, "");
    assert.equal(vmDashNoDirect.artKey, "art_deadbeef1234");

    // 2. Dashboard WITH directLoopbackBase -> rewrites to http://127.0.0.1:18765/api/scene/art/...
    const vmDashDirect = capMod.normalizeCapsuleViewModel(
      rawMem,
      { places: [], album_entries: [] },
      { apiClient: { isDashboardHost: true, directLoopbackBase: "http://127.0.0.1:18765" } }
    );
    assert.equal(vmDashDirect.imageUrl, "http://127.0.0.1:18765/api/scene/art/art_deadbeef1234");

    // 3. Explicit data_url stays intact even without loopback
    const vmDataUrl = capMod.normalizeCapsuleViewModel(
      { ...rawMem, data_url: "data:image/png;base64,iVBORw0KGgo=" },
      { places: [], album_entries: [] },
      { apiClient: { isDashboardHost: true, directLoopbackBase: "" } }
    );
    assert.equal(vmDataUrl.imageUrl, "data:image/png;base64,iVBORw0KGgo=");

    // 4. Full open() render sequence on Dashboard without loopback:
    //    First render MUST contain zero <img src="./api/...">; then bridge getSceneArtData resolves data_url.
    const bridgeCalls = [];
    const htmlRenders = [];
    const art = { set innerHTML(value) { htmlRenders.push(String(value)); }, querySelector: () => null };
    const fakeBody = {
      _html: "",
      set innerHTML(v) {
        this._html = String(v);
        htmlRenders.push(this._html);
      },
      get innerHTML() {
        return this._html;
      },
      querySelector: selector => selector === ".mc-mem-art-slot" ? art : null,
    };
    const fakeTitle = { textContent: "" };
    const prevDoc = globalThis.document;
    globalThis.document = {
      getElementById: (id) => {
        if (id === "modal-memory-detail") return {};
        if (id === "memory-detail-body") return fakeBody;
        if (id === "memory-detail-title") return fakeTitle;
        return null;
      },
    };
    try {
      await withMockWindowAsync(
        {
          origin: "null",
          location: { origin: "null", protocol: "about:", href: "about:srcdoc" },
          AstrBotPluginView: {
            apiGet: async (endpoint, params) => {
              bridgeCalls.push({ endpoint, params });
              return { status: "ok", data: { data_url: "data:image/png;base64,AAA=" } };
            },
            apiPost: async () => ({ status: "ok", data: {} }),
          },
        },
        async () => {
          apiMod.apiClient.setDirectLoopbackBase("");
          const modal = new capMod.MemoryCapsuleModal({ ui: { openModal: () => {} } });
          await modal.open(rawMem);
        }
      );
    } finally {
      if (prevDoc === undefined) delete globalThis.document;
      else globalThis.document = prevDoc;
    }

    assert.equal(htmlRenders.length, 2, "Render the body once, then update only the art slot");
    assert.ok(!htmlRenders[1].includes("mem-quick-chat-slot"), "Refreshing an image must preserve the chat composer");
    assert.ok(!htmlRenders[0].includes("<img"), "Initial Dashboard render must NOT emit any <img> tag before hydration");
    assert.ok(!htmlRenders[0].includes("./api/"), "Initial Dashboard render must NEVER emit ./api/ URLs");
    assert.ok(htmlRenders[1].includes('src="data:image/png;base64,AAA="'), "Hydrated render must show resolved data_url");
    assert.equal(bridgeCalls.length, 1);
    assert.equal(bridgeCalls[0].endpoint, "page/scene/art-data/art_deadbeef1234");
  });
});

describe("Class 5 Fix 6 — Zero Relative ./api/ URL Emission on Dashboard Without Loopback", () => {
  it("guards getBrandIconImageUrl, getTileStyleUrl, getTileUrlTemplate, getSseStreamUrl & buildSseUrl", () => {
    // 1. Dashboard host WITHOUT directLoopbackBase -> all 5 return ""
    withMockWindow(
      {
        origin: "null",
        location: { origin: "null", protocol: "about:", href: "about:srcdoc" },
        AstrBotPluginView: { apiGet: async () => ({}), apiPost: async () => ({}) },
      },
      () => {
        const cli = new apiMod.MapCompanionApiClient();
        cli.setDirectLoopbackBase("");
        assert.equal(cli.getBrandIconImageUrl("abc123"), "");
        assert.equal(cli.getTileStyleUrl("muji_paper"), "");
        assert.equal(cli.getTileUrlTemplate("osm"), "");
        assert.equal(cli.getSseStreamUrl(), "");
        assert.equal(sseMod.buildSseUrl("https://mybox:6185/", "private", ""), "");
        assert.equal(sseMod.buildSseUrl("about:srcdoc", "private", ""), "");

        // 2. Dashboard host WITH directLoopbackBase -> all 5 use direct loopback base
        cli.setDirectLoopbackBase("http://127.0.0.1:18765");
        assert.equal(cli.getBrandIconImageUrl("abc123"), "http://127.0.0.1:18765/api/brand-icon/image?v=abc123");
        assert.equal(cli.getTileStyleUrl("muji_paper"), "http://127.0.0.1:18765/api/tile-style/muji_paper");
        assert.equal(cli.getTileUrlTemplate("osm"), "http://127.0.0.1:18765/api/tiles/osm/{z}/{x}/{y}");
        assert.equal(cli.getSseStreamUrl(), "http://127.0.0.1:18765/api/events/stream?scope=private");
        assert.equal(
          sseMod.buildSseUrl("about:srcdoc", "group", "http://127.0.0.1:18765"),
          "http://127.0.0.1:18765/api/events/stream?scope=group"
        );
      }
    );

    // 3. Pure buildSseUrl guards even without window global
    assert.equal(sseMod.buildSseUrl("about:srcdoc", "private", ""), "");
    assert.equal(sseMod.buildSseUrl("https://host:6185/dashboard", "private", "", { isDashboardHost: true }), "");

    // 4. Standalone host still emits normal relative/resolved URLs
    const standaloneCli = new apiMod.MapCompanionApiClient();
    assert.equal(standaloneCli.getBrandIconImageUrl("v2"), "./api/brand-icon/image?v=v2");
    assert.equal(standaloneCli.getTileStyleUrl("muji_paper"), "./api/tile-style/muji_paper");
    assert.equal(standaloneCli.getTileUrlTemplate("osm"), "./api/tiles/osm/{z}/{x}/{y}");
    assert.equal(
      standaloneCli.getSseStreamUrl("https://mybox.example/map/"),
      "https://mybox.example/map/api/events/stream?scope=private"
    );
  });
});

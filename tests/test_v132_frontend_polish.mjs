import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const toUrl = (p) => pathToFileURL(p).href;

import { readAllPageMarkupSync } from "./_markup_helper.mjs";
import {
  buildCompanionImageRouteOptions,
  describeActiveCompanionRoute,
} from "../pages/陪伴地图/js/model-settings-panel.js";
import { buildSceneArtRequestPayload } from "../pages/陪伴地图/js/scene-custom-art-popover.js";
import { SSE_EVENT_TYPES, routeSseEventToApp } from "../pages/陪伴地图/js/sse-sync-client.js";
import {
  CANONICAL_THEMES,
  EMBED_THEMES,
  getThemeLabel,
  isDarkTheme,
  resolveCanonicalTheme,
  resolveKnownThemeOrNull,
  resolveTileStyleTheme,
} from "../pages/陪伴地图/js/theme-core.js";
import { parseEmbedParams } from "../pages/陪伴地图/js/mobile-ux-controller.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");

test("v1.3.2 companion_image_route: options, active-route pill, standalone explanation & payload forwarding", () => {
  const routes = [
    { route_id: "online:ep1", kind: "online", label: "主在线绘景", operations: ["generate", "edit"], supports_edit: true, prompt_mode: "natural" },
    { route_id: "nai", kind: "nai", label: "NovelAI", operations: ["generate"], supports_edit: false, prompt_mode: "tags" },
  ];
  const opts = buildCompanionImageRouteOptions(routes, "online:ep1", "online:old-saved");
  assert.equal(opts[0].value, "");
  assert.ok(opts[0].label.includes("主在线绘景"));
  assert.equal(opts[1].value, "online:ep1");
  assert.equal(opts[2].value, "nai");
  assert.equal(opts[3].value, "online:old-saved");

  // Active route pill: online with references vs NAI tags vs standalone vs openai_compatible hidden
  const catLinked = {
    image_backends: [{ id: "private_companion" }],
    companion_image_routes_supported: true,
    companion_image_default_route: "online:ep1",
    companion_image_routes: routes,
  };
  const dGlobal = describeActiveCompanionRoute("", catLinked, "auto");
  assert.equal(dGlobal.visible, true);
  assert.equal(dGlobal.selectEnabled, true);
  assert.ok(dGlobal.pillText.includes("参考图"));

  const dNai = describeActiveCompanionRoute("nai", catLinked, "auto");
  assert.ok(dNai.pillText.includes("NovelAI") && dNai.pillText.includes("Danbooru"));

  const dStandalone = describeActiveCompanionRoute("", { image_backends: [] }, "auto");
  assert.equal(dStandalone.visible, true);
  assert.equal(dStandalone.selectEnabled, false);
  assert.ok(dStandalone.pillText.includes("独立模式"));

  const dCustom = describeActiveCompanionRoute("", catLinked, "openai_compatible");
  assert.equal(dCustom.visible, false);

  // Request payload forwards companion_image_route only when non-empty
  const pDefault = buildSceneArtRequestPayload({ placeId: "p1", companionImageRoute: "" });
  assert.equal("companion_image_route" in pDefault, false);
  const pNai = buildSceneArtRequestPayload({ placeId: "p1", companionImageRoute: "nai" });
  assert.equal(pNai.companion_image_route, "nai");

  // Markup presence
  const markup = readAllPageMarkupSync(PAGE_DIR);
  for (const id of [
    "settings-companion-route-wrap",
    "settings-companion-image-route",
    "settings-companion-route-pill",
    "scene-custom-companion-route-wrap",
    "scene-custom-companion-route",
    "scene-custom-route-pill",
    "btn-scene-route-set-default",
  ]) {
    assert.ok(markup.includes(`id="${id}"`), `Missing #${id} in page markup`);
  }
});

test("v1.3.2 SSE subscriptions: step_fog_unlocked & legacy_claimed registered and dispatched in private scope only", () => {
  assert.ok(SSE_EVENT_TYPES.includes("step_fog_unlocked"));
  assert.ok(SSE_EVENT_TYPES.includes("legacy_claimed"));

  const toasts = [];
  let refreshed = 0;
  const setCalls = [];
  const app = {
    _acceptMapEvent: () => true,
    ui: { toast: (msg, tone) => toasts.push({ msg, tone }) },
    refreshState: () => { refreshed += 1; },
  };
  const privStore = {
    state: { scope: "private" },
    set: (patch, tag) => setCalls.push({ patch, tag }),
  };

  routeSseEventToApp(app, privStore, {
    type: "step_fog_unlocked",
    data: { newly_unlocked: [{ place_name: "灯塔书店" }] },
  });
  assert.equal(refreshed, 1);
  assert.ok(toasts.some((t) => t.msg.includes("灯塔书店")));

  routeSseEventToApp(app, privStore, {
    type: "legacy_claimed",
    data: { claimed_total: 3 },
  });
  assert.equal(refreshed, 2);
  assert.ok(toasts.some((t) => t.msg.includes("3")));
  assert.ok(setCalls.some((c) => c.tag === "legacy_claimed"));

  // Group scope strictly ignored
  const grpStore = { state: { scope: "group" }, set: () => { throw new Error("must not mutate group"); } };
  const prevToasts = toasts.length;
  routeSseEventToApp(app, grpStore, { type: "step_fog_unlocked", data: { newly_unlocked: [{ place_name: "私密地点" }] } });
  routeSseEventToApp(app, grpStore, { type: "legacy_claimed", data: { claimed_total: 2 } });
  assert.equal(toasts.length, prevToasts);
});

function hexToRgb(hex) {
  const h = String(hex || "").trim().slice(1);
  const full = h.length === 3 ? h.split("").map((c) => c + c).join("") : h;
  return [parseInt(full.slice(0, 2), 16), parseInt(full.slice(2, 4), 16), parseInt(full.slice(4, 6), 16)];
}
function relLum([r, g, b]) {
  const ch = [r, g, b].map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
}
function contrast(a, b) {
  const l1 = relLum(hexToRgb(a));
  const l2 = relLum(hexToRgb(b));
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

test("v1.3.2 WCAG AA contrast (>=4.5:1 across all 8 themes) & walnut zero vertical lines", () => {
  const tokensCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "tokens.css"), "utf8");
  const allThemes = ["dawn", "courtyard", "dusk", "night", "walnut", "contrast", "botanical", "botanical_dark"];
  for (const name of allThemes) {
    const m = tokensCss.match(new RegExp(`\\[data-theme="${name}"\\][^{]*\\{([\\s\\S]*?)\\n\\}`, "m"));
    assert.ok(m, `Missing [data-theme="${name}"] block`);
    const v = {};
    for (const [, k, val] of m[1].matchAll(/(--mc-[a-z0-9-]+)\s*:\s*([^;]+);/g)) v[k] = val.trim();
    for (const bgKey of ["--mc-surface", "--mc-surface-soft", "--mc-canvas"]) {
      for (const fgKey of [
        "--mc-text", "--mc-text-strong", "--mc-text-soft", "--mc-text-faint",
        "--mc-accent", "--mc-accent-ink", "--mc-ok", "--mc-ok-ink",
        "--mc-warn", "--mc-warn-ink", "--mc-risk", "--mc-risk-ink",
      ]) {
        const r = contrast(v[fgKey], v[bgKey]);
        assert.ok(r >= 4.5, `${name}: ${fgKey}(${v[fgKey]}) on ${bgKey}(${v[bgKey]}) = ${r.toFixed(2)} < 4.5`);
      }
    }
    const rSolidOn = contrast(v["--mc-on-solid"], v["--mc-accent-solid"]);
    const rSolidSurf = contrast(v["--mc-accent-solid"], v["--mc-surface"]);
    assert.ok(rSolidOn >= 4.5, `${name}: --mc-on-solid on --mc-accent-solid = ${rSolidOn.toFixed(2)} < 4.5`);
    assert.ok(rSolidSurf >= 4.5, `${name}: --mc-accent-solid on --mc-surface = ${rSolidSurf.toFixed(2)} < 4.5`);
    if (name === "walnut" || name === "courtyard") {
      assert.equal(v["--mc-paper-pattern"], "none", `${name} must have --mc-paper-pattern: none (zero vertical lines)`);
    }
  }
});

test("v1.3.2 theme-core botanical & botanical_dark registration + Android embed sync", () => {
  assert.equal(CANONICAL_THEMES.length, 6);
  assert.deepEqual(EMBED_THEMES.map((t) => t.id), ["botanical", "botanical_dark"]);
  assert.equal(resolveCanonicalTheme("botanical"), "botanical");
  assert.equal(resolveCanonicalTheme("botanical_dark"), "botanical_dark");
  assert.equal(resolveKnownThemeOrNull("botanical"), "botanical");
  assert.equal(resolveKnownThemeOrNull("botanical_dark"), "botanical_dark");
  assert.equal(isDarkTheme("botanical"), false);
  assert.equal(isDarkTheme("botanical_dark"), true);
  assert.equal(resolveTileStyleTheme("botanical"), "courtyard_sage");
  assert.equal(resolveTileStyleTheme("botanical_dark"), "starlight_blueprint");
  assert.ok(getThemeLabel("botanical") && getThemeLabel("botanical_dark"));

  const pBot = parseEmbedParams("?embed=android&theme=botanical");
  assert.equal(pBot.themeParam, "botanical");
  assert.equal(pBot.locksEmbedTheme, true);
  const pBotDark = parseEmbedParams("?embed=android&theme=botanical_dark");
  assert.equal(pBotDark.themeParam, "botanical_dark");
  assert.equal(pBotDark.locksEmbedTheme, true);
});

test("v1.3.2 mobile-responsive.css: all 8 audited interactive controls enforce >=44px touch targets", () => {
  const mobCss = fs.readFileSync(path.join(PAGE_DIR, "css", "mobile-responsive.css"), "utf8");
  const checks = [
    [":root[data-embed=\"android\"] .mc-embed-menu-btn", /:root\[data-embed="android"\]\s+\.mc-embed-menu-btn\s*\{[^}]*min-width:\s*44px;[^}]*min-height:\s*44px;/],
    [".mc-triad-btn", /:root\.mc-mobile-ui\s+\.mc-triad-btn[\s\S]*?height:\s*44px;\s*min-height:\s*44px;/],
    [".mc-m-webgl-banner-close", /\.mc-m-webgl-banner-close\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/],
    ["short rail .mc-m-rail-btn", /#view-map\[data-rail-layout="short"\]\s+#mc-mobile-map-rail\s+\.mc-m-rail-btn\s*\{[^}]*height:\s*44px;\s*min-height:\s*44px;/],
    ["#btn-vn-expand", /#view-scene\s+#btn-vn-expand\s*\{[^}]*min-width:\s*44px;\s*min-height:\s*44px;/],
    ["#scene-art-split-pill", /#scene-art-split-pill\s*\{[^}]*height:\s*44px;\s*min-height:\s*44px;/],
    ["#btn-scene-generate-art", /#btn-scene-generate-art\s*\{[^}]*height:\s*44px;\s*min-height:\s*44px;/],
    ["#btn-scene-custom-art-trigger", /#btn-scene-custom-art-trigger\s*\{[^}]*height:\s*44px;[^}]*width:\s*44px;/],
    ["#btn-mobile-scene-more", /#btn-mobile-scene-more\s*\{[^}]*width:\s*44px;\s*height:\s*44px;/],
    ["#btn-embed-scene-menu", /#btn-embed-scene-menu\s*\{[^}]*width:\s*44px;\s*height:\s*44px;/],
  ];
  for (const [label, re] of checks) {
    assert.match(mobCss, re, `Mobile touch target < 44px for ${label}`);
  }
});

test("v1.3.2 mobile-responsive.css <=430px: triad hides icons and prevents truncation of 地图/场景/室内", () => {
  const mobCss = fs.readFileSync(path.join(PAGE_DIR, "css", "mobile-responsive.css"), "utf8");
  const idx = mobCss.indexOf("@media (max-width: 430px)");
  assert.ok(idx >= 0, "Missing @media (max-width: 430px) compact mobile topbar rule");
  const slice = mobCss.slice(idx, idx + 1200);
  assert.match(slice, /\.mc-triad-btn\s+\.mc-ico[\s\S]*?display:\s*none;/, "Must hide triad icons <=430px");
  assert.match(slice, /\.mc-triad-short[\s\S]*?text-overflow:\s*clip;/, "Must prevent ellipsis truncation on 2-char triad labels <=430px");
  assert.match(slice, /\.mc-triad\s*\{[^}]*max-width:\s*none;/, "Must let triad use full available topbar width <=430px");
});

test("v1.3.2 final QA polish: secondary Scene/Indoor/Custom-Art mobile targets >=44px & all 5 surface tokens AA >=4.5:1", () => {
  const mobCss = fs.readFileSync(path.join(PAGE_DIR, "css", "mobile-responsive.css"), "utf8");
  for (const [label, re] of [
    ["#btn-vn-presence-cta", /#btn-vn-presence-cta\s*\{[^}]*min-height:\s*44px;/],
    ["#scene-window-micro-bar .mc-win-pill", /#scene-window-micro-bar\s+\.mc-win-pill\s*\{[^}]*min-height:\s*44px;/],
    ["#vn-mood-pill", /#vn-mood-pill\s*\{[^}]*min-height:\s*44px;/],
    ["#btn-close-custom-art", /#btn-close-custom-art\s*\{[^}]*min-width:\s*44px;\s*min-height:\s*44px;/],
    [".mc-custom-chip", /#scene-custom-art-popover\s+\.mc-custom-chip\s*\{[^}]*min-height:\s*44px;/],
    [".mc-custom-ratio-btn", /#scene-custom-art-popover\s+\.mc-custom-ratio-btn\s*\{[^}]*min-height:\s*44px;/],
    ["#btn-submit-custom-art", /#btn-submit-custom-art\s*\{[^}]*min-height:\s*44px;/],
    ["#indoor-header-space-select", /#indoor-header-space-select[\s\S]*?\.mc-indoor-space-select\s*\{[^}]*height:\s*44px;\s*min-height:\s*44px;/],
    ["#btn-indoor-more-btn", /#btn-indoor-more-btn\s*\{[^}]*min-width:\s*44px;\s*min-height:\s*44px;/],
    ["#btn-indoor-join/#btn-indoor-goto-scene", /#btn-indoor-goto-scene\s*\{[^}]*min-height:\s*44px;/],
    ["#btn-dream-card-toggle", /#btn-dream-card-toggle\s*\{[^}]*min-width:\s*44px;\s*min-height:\s*44px;/],
  ]) {
    assert.match(mobCss, re, `Secondary mobile touch target < 44px for ${label}`);
  }
});

test("v1.3.2 MAP-1/MAP-2/MAP-3: mobile Settings & Global Search >=44px targets and 1220px distance pill no-clip", () => {
  const layoutCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "layout.css"), "utf8");
  const livingCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "v24-living.css"), "utf8");
  const settingsMarkup = fs.readFileSync(path.join(PAGE_DIR, "js", "lazy-settings-markup.js"), "utf8");

  assert.doesNotMatch(settingsMarkup, /id=\\"btn-replay-onboarding-tour\\"[^>]*style=\\"height:\s*38px/, "Tour replay button must not hardcode inline height: 38px");
  assert.match(layoutCss, /@media\s*\(max-width:\s*768px\),\s*\(pointer:\s*coarse\)[\s\S]*?#settings-companion-image-route\s*\{[^}]*min-height:\s*44px;/, "MAP-1: .mc-select & #settings-companion-image-route must enforce >=44px");
  assert.match(layoutCss, /#modal-settings\s+\.mc-btn-sm[\s\S]*?#btn-replay-onboarding-tour\s*\{[^}]*min-height:\s*44px;/, "MAP-1: Settings modal buttons must enforce >=44px");
  assert.match(livingCss, /@media\s*\(max-width:\s*768px\),\s*\(pointer:\s*coarse\)[\s\S]*?#global-search-input\s*\{[^}]*min-height:\s*44px;[\s\S]*?\.mc-gs-chip\s*\{[^}]*min-height:\s*44px;[\s\S]*?#btn-global-search-close[\s\S]*?min-height:\s*44px;/, "MAP-2: Global Search input, chips, and close buttons must enforce >=44px");
  assert.match(layoutCss, /@media\s*\(max-width:\s*1320px\)[\s\S]*?\.mc-distance-pill\s*\{[^}]*max-width:\s*240px;/, "MAP-3: 1220px topbar distance pill max-width must prevent km clipping");
});

test("v1.3.2 P0 auth fix: openCottageAuthAction imports navigateToCottage from ecosystem-bridge.js and passes deep-link hints", async () => {
  const diagSrc = fs.readFileSync(path.join(PAGE_DIR, "js", "linkage-diagnostics.js"), "utf8");
  assert.doesNotMatch(diagSrc, /import\(["']\.\/ecosystem-nav-helpers\.js/, "Must NOT import navigateToCottage from ecosystem-nav-helpers.js");
  assert.match(diagSrc, /import\(["']\.\/ecosystem-bridge\.js\?v=1\.3\.2["']\)/, "Must import navigateToCottage from ecosystem-bridge.js");

  const { openCottageAuthAction, resolveLinkageDiagnostics, openLinkageDiagnosticPopover } = await import(
    toUrl(path.join(PAGE_DIR, "js", "linkage-diagnostics.js"))
  );
  const { buildCottageDashboardUrl, buildNavigateCottagePayload } = await import(
    toUrl(path.join(PAGE_DIR, "js", "ecosystem-bridge.js"))
  );

  // 1. Deep-link URL & payload stay backward compatible when omitted, and include hints when passed
  const plainUrl = buildCottageDashboardUrl({ dashboard_origin: "http://127.0.0.1:6185" });
  assert.equal(plainUrl.includes("section=action"), false);
  const deepUrl = buildCottageDashboardUrl(
    { dashboard_origin: "http://127.0.0.1:6185" },
    { section: "action", focus: "cep-auth", ext: "astrbot_plugin_map_companion" }
  );
  assert.ok(deepUrl.includes("section=action"));
  assert.ok(deepUrl.includes("focus=cep-auth"));
  assert.ok(deepUrl.includes("ext=astrbot_plugin_map_companion"));

  const deepPayload = buildNavigateCottagePayload({}, { section: "action", focus: "cep-auth", ext: "astrbot_plugin_map_companion" });
  assert.equal(deepPayload.section, "action");
  assert.equal(deepPayload.focus, "cep-auth");
  assert.equal(deepPayload.ext, "astrbot_plugin_map_companion");

  // 2. Real openCottageAuthAction invokes ecosystem-bridge.js navigateToCottage without swallowing TypeError!
  const navCalls = [];
  const toasts = [];
  const fakeWin = {
    location: { origin: "http://127.0.0.1:6185", href: "http://127.0.0.1:6185/" },
    AstrBotPluginView: {
      navigatePluginView(pluginName, pageName, queryParams) {
        navCalls.push({ pluginName, pageName, queryParams });
        return Promise.resolve({ ok: true, navigated: true });
      },
    },
  };
  const res = await openCottageAuthAction(
    { ui: { toast: (m, t, d) => toasts.push({ m, t, d }) } },
    { state: { companion_connected: true } },
    { win: fakeWin, doc: null }
  );
  assert.ok(res && res.dispatched === true, "openCottageAuthAction must genuinely dispatch navigation");
  assert.equal(navCalls.length, 1);
  assert.equal(navCalls[0].pluginName, "astrbot_plugin_private_companion");
  assert.deepEqual(navCalls[0].queryParams, {
    section: "action",
    focus: "cep-auth",
    ext: "astrbot_plugin_map_companion",
  });
  assert.ok(toasts.some((x) => x.m.includes("7.6.x")), "Toast should include official 7.6.x helpful tip");

  // 3. Pure-QQ 4-core alignment: 4 core caps + confirmed room_sync receipt (revision > 0) => green full!
  const qqDiag = resolveLinkageDiagnostics({
    companion_connected: true,
    companion_permissions: {
      bound: true,
      granted: ["role_identity.read", "role_context.read", "external_state.write", "room_state.sync"],
    },
    cottage_room_sync: { confirmed: true, confirmed_revision: 1, revision: 1, synced: true },
    scene_snapshot: { weather: { condition: "晴", temperature_c: 20, source: "host:qweather" } },
    config: { ui_theme_configured: "auto_follow_cottage" },
  });
  assert.equal(qqDiag.status, "full");
  assert.equal(qqDiag.cls, "is-full");
  assert.equal(qqDiag.coreGrantedCount, 5);
  assert.equal(qqDiag.coreTotalCount, 5);
  assert.equal(qqDiag.items.find((i) => i.id === "device_location")?.optional, true);

  // 3b. Honest room_sync: granted capability with revision=0 / no receipt MUST NOT fake green!
  const unconfirmedRoomDiag = resolveLinkageDiagnostics({
    companion_connected: true,
    companion_permissions: {
      bound: true,
      granted: ["role_identity.read", "role_context.read", "external_state.write", "room_state.sync"],
    },
    cottage_room_sync: { confirmed: false, confirmed_revision: 0, revision: 0, synced: false },
    scene_snapshot: { weather: { condition: "晴", temperature_c: 20, source: "host:qweather" } },
    config: { ui_theme_configured: "auto_follow_cottage" },
  });
  assert.equal(unconfirmedRoomDiag.items.find((i) => i.id === "room_sync")?.ok, false);
  assert.match(unconfirmedRoomDiag.items.find((i) => i.id === "room_sync")?.detail || "", /等待小屋回执/);

  // 4. Pending authorization popover renders collapsible 30s guide with official 7.6.x workaround
  const prevDoc = globalThis.document;
  const fakeBody = {
    children: [],
    appendChild(el) { this.children.push(el); },
  };
  globalThis.document = {
    body: fakeBody,
    getElementById: () => null,
    createElement(tag) {
      const attrs = {};
      return {
        tagName: tag.toUpperCase(),
        id: "",
        className: "",
        innerHTML: "",
        style: {},
        setAttribute(k, v) { attrs[k] = v; },
        querySelector: () => null,
        focus() {},
        remove() {},
      };
    },
    addEventListener() {},
    removeEventListener() {},
  };
  try {
    const pop = openLinkageDiagnosticPopover(null, {
      companion_connected: true,
      linkage_status: "pending_authorization",
      companion_permissions: { bound: false, authorized: false, granted: [] },
    });
    assert.ok(pop && pop.innerHTML.includes("30 秒开启陪伴授权"));
    assert.ok(pop.innerHTML.includes("7.6.x"));
    assert.ok(pop.innerHTML.includes("勾选推荐同频"));
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test("v1.3.2 P1 secret UX: 4-state pill, no keystroke wipe on URL edit, draft eye toggle & /v1 hint", async () => {
  const persistSrc = fs.readFileSync(path.join(PAGE_DIR, "js", "settings-persistence.js"), "utf8");
  assert.doesNotMatch(
    persistSrc,
    /id\s*===\s*["']custom-image-url["'][\s\S]{0,80}field\(["']custom-image-key["']\)\.value\s*=\s*["']["']/,
    "Must NOT wipe custom-image-key on every custom-image-url keystroke!"
  );

  const { isBareOpenAiBaseUrl, normalizeSecretInput, syncCustomImageSecretUi } = await import(
    toUrl(path.join(PAGE_DIR, "js", "settings-form-renderer.js"))
  );

  assert.equal(isBareOpenAiBaseUrl("https://api.example.com"), true);
  assert.equal(isBareOpenAiBaseUrl("https://api.example.com/"), true);
  assert.equal(isBareOpenAiBaseUrl("https://api.example.com/v1"), false);
  assert.equal(normalizeSecretInput("  Bearer sk-abc12345  "), "sk-abc12345");

  const makeEl = (id, init = {}) => {
    const attrs = {};
    return {
      id,
      value: "",
      type: "text",
      checked: false,
      hidden: false,
      disabled: false,
      placeholder: "",
      textContent: "",
      className: "",
      dataset: {},
      setAttribute(k, v) { attrs[k] = String(v); },
      getAttribute(k) { return attrs[k] ?? null; },
      ...init,
    };
  };

  const els = new Map([
    ["settings-custom-image-key", makeEl("settings-custom-image-key", { type: "password" })],
    ["settings-custom-image-url", makeEl("settings-custom-image-url")],
    ["settings-custom-image-key-pill", makeEl("settings-custom-image-key-pill")],
    ["btn-toggle-custom-image-key-vis", makeEl("btn-toggle-custom-image-key-vis", { hidden: true })],
    ["settings-clear-custom-image-key-wrap", makeEl("settings-clear-custom-image-key-wrap", { hidden: true })],
    ["settings-clear-custom-image-key", makeEl("settings-clear-custom-image-key")],
    ["settings-custom-image-url-v1-hint", makeEl("settings-custom-image-url-v1-hint", { hidden: true })],
    ["settings-custom-image-url-change-hint", makeEl("settings-custom-image-url-change-hint", { hidden: true })],
  ]);

  const prevDoc = globalThis.document;
  globalThis.document = { getElementById: (id) => els.get(id) || null };
  try {
    // State 1: Unset
    let r = syncCustomImageSecretUi({ custom_image_api_key_set: false, custom_image_api_key_hint: "" });
    assert.equal(r.stateKey, "empty");
    assert.equal(els.get("settings-custom-image-key-pill").textContent, "未配置");
    assert.equal(els.get("btn-toggle-custom-image-key-vis").hidden, true);
    assert.equal(els.get("settings-clear-custom-image-key-wrap").hidden, true);

    // State 2: Saved on server (shows non-reversible hint, hides eye toggle, shows clear checkbox)
    els.get("settings-custom-image-url").value = "https://img.example.com/v1";
    r = syncCustomImageSecretUi({
      custom_image_api_url: "https://img.example.com/v1",
      custom_image_api_key_set: true,
      custom_image_api_key_hint: "sk-••••9876",
    });
    assert.equal(r.stateKey, "saved");
    assert.equal(els.get("settings-custom-image-key-pill").textContent, "✓ 已保存 · sk-••••9876");
    assert.equal(els.get("btn-toggle-custom-image-key-vis").hidden, true);
    assert.equal(els.get("settings-clear-custom-image-key-wrap").hidden, false);
    assert.equal(els.get("settings-custom-image-url-v1-hint").hidden, true);
    assert.equal(els.get("settings-custom-image-url-change-hint").hidden, true);

    // Bare domain URL shows gentle /v1 hint AND non-destructive URL-change hint without wiping key!
    els.get("settings-custom-image-url").value = "https://new-host.example.com";
    r = syncCustomImageSecretUi({
      custom_image_api_url: "https://img.example.com/v1",
      custom_image_api_key_set: true,
      custom_image_api_key_hint: "sk-••••9876",
    });
    assert.equal(els.get("settings-custom-image-url-v1-hint").hidden, false);
    assert.equal(els.get("settings-custom-image-url-change-hint").hidden, false);

    // State 3: Typing new draft key -> draft pill + eye toggle becomes visible + URL-change warning hides
    els.get("settings-custom-image-key").value = "sk-draft-11223344";
    r = syncCustomImageSecretUi({
      custom_image_api_url: "https://img.example.com/v1",
      custom_image_api_key_set: true,
      custom_image_api_key_hint: "sk-••••9876",
    });
    assert.equal(r.stateKey, "draft");
    assert.equal(els.get("settings-custom-image-key-pill").textContent, "● 待保存新密钥 · 点击保存生效");
    assert.equal(els.get("btn-toggle-custom-image-key-vis").hidden, false);
    assert.equal(els.get("settings-custom-image-url-change-hint").hidden, true);

    // State 4: Explicit clear checked -> warn pill, input disabled, eye hidden & reset to password
    els.get("settings-custom-image-key").type = "text";
    els.get("settings-clear-custom-image-key").checked = true;
    r = syncCustomImageSecretUi({
      custom_image_api_url: "https://img.example.com/v1",
      custom_image_api_key_set: true,
      custom_image_api_key_hint: "sk-••••9876",
    });
    assert.equal(r.stateKey, "clearing");
    assert.equal(els.get("settings-custom-image-key-pill").textContent, "⚠ 保存后清除");
    assert.equal(els.get("settings-custom-image-key").disabled, true);
    assert.equal(els.get("settings-custom-image-key").type, "password");
    assert.equal(els.get("btn-toggle-custom-image-key-vis").hidden, true);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

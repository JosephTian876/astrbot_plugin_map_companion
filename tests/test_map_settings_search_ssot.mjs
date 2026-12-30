import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
import { readAllPageMarkupSync } from "./_markup_helper.mjs";
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");

const {
  SETTINGS_SEARCH_REGISTRY,
  HOST_SCHEMA_SETTINGS_CATALOG,
  LOCAL_REGISTRY_SCHEMA_KEYS,
  buildAllSixLayerItems,
  searchSixLayerItems,
  resolveSettingByConfigPath,
} = await import("../pages/陪伴地图/js/global-search-index.js");

const {
  MAP_PLUGIN_NAME,
  mergeRemoteSettingsCatalog,
  expandAncestorDetails,
  openHostPluginConfig,
} = await import("../pages/陪伴地图/js/settings-schema-catalog.js");

const { GlobalSearchPalette } = await import("../pages/陪伴地图/js/global-search.js");
const { parseMapDeepLink } = await import("../pages/陪伴地图/js/ecosystem-nav-helpers.js");
const { executeMapDeepLink, EcosystemBridgeController } = await import("../pages/陪伴地图/js/ecosystem-bridge.js");

function collectSchemaLeafKeys() {
  const schema = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, "_conf_schema.json"), "utf8"));
  const keys = [];
  for (const [section, def] of Object.entries(schema)) {
    if (!def || typeof def !== "object" || !def.items || typeof def.items !== "object") continue;
    for (const [leaf, itemDef] of Object.entries(def.items)) {
      keys.push({
        schemaKey: `${section}.${leaf}`,
        section,
        leaf,
        description: String(itemDef?.description || ""),
      });
    }
  }
  return keys;
}

function makeFakeElement(tag = "div", id = "") {
  const classes = new Set();
  const attrs = new Map();
  const children = [];
  const listeners = new Map();
  const el = {
    tagName: String(tag).toUpperCase(),
    id,
    open: false,
    hidden: false,
    disabled: false,
    value: "",
    textContent: "",
    innerHTML: "",
    dataset: {},
    style: {
      setProperty() {},
      removeProperty() {},
    },
    parentElement: null,
    children,
    scrollCalls: [],
    focused: false,
    classList: {
      add(...cs) { cs.forEach((c) => classes.add(c)); },
      remove(...cs) { cs.forEach((c) => classes.delete(c)); },
      toggle(c, force) {
        const next = force === undefined ? !classes.has(c) : Boolean(force);
        if (next) classes.add(c);
        else classes.delete(c);
        return next;
      },
      contains(c) { return classes.has(c); },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); if (k === "id") el.id = String(v); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener() {},
    appendChild(child) {
      child.parentElement = el;
      children.push(child);
      return child;
    },
    remove() {
      if (!el.parentElement) return;
      const idx = el.parentElement.children.indexOf(el);
      if (idx >= 0) el.parentElement.children.splice(idx, 1);
      el.parentElement = null;
    },
    closest(sel) {
      let cur = el;
      while (cur) {
        if (sel.includes(".mc-field") && cur.classList.contains("mc-field")) return cur;
        if (sel.includes(".mc-fuse-card") && cur.classList.contains("mc-fuse-card")) return cur;
        if (sel.includes("label") && cur.tagName === "LABEL") return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) {
      if (sel.startsWith("#")) {
        const want = sel.slice(1);
        for (const c of children) {
          if (c.id === want) return c;
          const nested = c.querySelector(sel);
          if (nested) return nested;
        }
      }
      return null;
    },
    querySelectorAll(sel) {
      const out = [];
      const visit = (node) => {
        for (const c of node.children) {
          if (sel === ".mc-setting-pulse" && c.classList.contains("mc-setting-pulse")) out.push(c);
          visit(c);
        }
      };
      visit(el);
      return out;
    },
    scrollIntoView(opts) { el.scrollCalls.push(opts || {}); },
    focus() { el.focused = true; },
    select() {},
    click() {
      for (const fn of listeners.get("click") || []) fn({ target: el, currentTarget: el, preventDefault() {} });
    },
  };
  return el;
}

test("Settings search SSOT: 100% of _conf_schema.json leaf keys (69/69) are indexed and searchable in Layer 6", () => {
  const schemaEntries = collectSchemaLeafKeys();
  assert.equal(schemaEntries.length, 69, `Expected 69 _conf_schema.json leaf keys, got ${schemaEntries.length}`);

  const items = buildAllSixLayerItems({});
  const settingsLayer = items.filter((item) => item.layer === "settings");
  const indexedSchemaKeys = new Set(settingsLayer.map((item) => item.schemaKey).filter(Boolean));

  const missing = schemaEntries.filter((e) => !indexedSchemaKeys.has(e.schemaKey)).map((e) => e.schemaKey);
  assert.deepEqual(missing, [], `Missing _conf_schema.json keys in global search index: ${missing.join(", ")}`);
  assert.equal(indexedSchemaKeys.size, schemaEntries.length, "Every single _conf_schema.json leaf key must be indexed (100%)");

  // Every schema key must be discoverable by full schemaKey, leaf key, and resolved by ?config_path=
  for (const entry of schemaEntries) {
    const byFull = searchSixLayerItems(items, entry.schemaKey, { layer: "settings", limit: 10 });
    assert.ok(
      byFull.results.some((r) => r.schemaKey === entry.schemaKey),
      `Search by full schemaKey "${entry.schemaKey}" must return the matching setting`
    );

    const byLeaf = searchSixLayerItems(items, entry.leaf, { layer: "settings", limit: 10 });
    assert.ok(
      byLeaf.results.some((r) => r.schemaKey === entry.schemaKey),
      `Search by leaf key "${entry.leaf}" must return "${entry.schemaKey}"`
    );

    const resolved = resolveSettingByConfigPath(entry.schemaKey, SETTINGS_SEARCH_REGISTRY);
    assert.ok(resolved, `resolveSettingByConfigPath("${entry.schemaKey}") must resolve cleanly`);
    assert.equal(resolved.schemaKey, entry.schemaKey);
  }

  // Natural Chinese queries for previously-missing host keys (the 44 previously unsearchable keys)
  for (const [query, expectedKey] of [
    ["总开关", "basic.enabled"],
    ["高德密钥", "geo_network.amap_js_key"],
    ["天气同步", "geo_network.weather_sync_mode"],
    ["陪伴天气", "geo_network.weather_sync_mode"],
    ["天地图密钥", "geo_network.tianditu_token"],
    ["瓦片缓存", "geo_network.tile_cache_max_mb"],
    ["自主行程", "autonomy.autonomous_itinerary_enabled"],
    ["小惊喜", "autonomy.allow_bot_micro_surprises"],
    ["改造审批", "autonomy.require_approval_for_major_room_edits"],
    ["公网隧道", "advanced_server.enable_quick_tunnel"],
    ["独立网页端口", "advanced_server.standalone_port"],
    ["MCP服务", "advanced_server.enable_mcp_server"],
  ]) {
    const res = searchSixLayerItems(items, query, { layer: "settings", limit: 10 });
    assert.ok(
      res.results.some((r) => r.schemaKey === expectedKey),
      `Chinese query "${query}" must find "${expectedKey}"`
    );
  }

  // Dynamic remote catalog merging absorbs brand-new keys without duplicating existing ones
  const existing = new Set(indexedSchemaKeys);
  const merged = mergeRemoteSettingsCatalog(
    [
      { schema_key: "visual.ui_theme", description: "duplicate ignored" },
      { schema_key: "experimental.future_flag", section: "experimental", key: "future_flag", description: "未来新实验开关", search_aliases: ["实验开关"] },
    ],
    existing
  );
  assert.equal(merged.length, 1);
  assert.equal(merged[0].schemaKey, "experimental.future_flag");
  assert.equal(merged[0].action.type, "open_host_config");
});

test("Settings search SSOT: LOCAL_REGISTRY_SCHEMA_KEYS + HOST_SCHEMA_SETTINGS_CATALOG have zero dead IDs and clean partitioning", () => {
  const html = readAllPageMarkupSync(PAGE_ROOT);
  const offlineSrc = fs.readFileSync(path.join(PAGE_ROOT, "offline-packs-ui.js"), "utf8");
  const mediaSettingsSrc = fs.readFileSync(path.join(JS_ROOT, "settings-media-controller.js"), "utf8");
  const cinemaBridgeSrc = fs.readFileSync(path.join(JS_ROOT, "v241-cinema-bridge.js"), "utf8");
  const hasControlId = (id) =>
    html.includes(`id="${id}"`) ||
    offlineSrc.includes(`id="${id}"`) ||
    mediaSettingsSrc.includes(`id="${id}"`) ||
    cinemaBridgeSrc.includes(`id="${id}"`);
  for (const entry of SETTINGS_SEARCH_REGISTRY) {
    assert.ok(
      hasControlId(entry.targetId),
      `SETTINGS_SEARCH_REGISTRY targetId "${entry.targetId}" must exist in index.html or dynamic settings controllers`
    );
    if (entry.focusId) {
      assert.ok(
        hasControlId(entry.focusId),
        `SETTINGS_SEARCH_REGISTRY focusId "${entry.focusId}" must exist in index.html or dynamic settings controllers`
      );
    }
  }
  const localSchemaSet = new Set(Object.values(LOCAL_REGISTRY_SCHEMA_KEYS));
  const hostSchemaSet = new Set(HOST_SCHEMA_SETTINGS_CATALOG.map((h) => h.schemaKey));
  for (const k of hostSchemaSet) {
    assert.equal(localSchemaSet.has(k), false, `Schema key "${k}" should not overlap between local and host catalogs`);
  }
});

test("Settings deep link: ?config_path= parses from search/hash/query and opens/expands/scrolls/pulses local setting", async () => {
  const d1 = parseMapDeepLink({ search: "?config_path=geo_network.proxy_url" });
  assert.equal(d1.hasTarget, true);
  assert.equal(d1.configPath, "geo_network.proxy_url");

  const d2 = parseMapDeepLink({ hash: "#/map?config_path=visual.ui_theme" });
  assert.equal(d2.hasTarget, true);
  assert.equal(d2.configPath, "visual.ui_theme");

  const d3 = parseMapDeepLink({ query: { config_path: "advanced_server.enable_mcp_server" } });
  assert.equal(d3.hasTarget, true);
  assert.equal(d3.configPath, "advanced_server.enable_mcp_server");

  // Mock minimal DOM with a collapsed <details> wrapping .mc-field > input#settings-proxy-url
  const prevDoc = globalThis.document;
  const prevRaf = globalThis.requestAnimationFrame;
  const prevMatchMedia = globalThis.matchMedia;
  const prevWin = globalThis.window;

  const body = makeFakeElement("body");
  const modal = makeFakeElement("div", "modal-settings");
  const details = makeFakeElement("details");
  details.open = false;
  const field = makeFakeElement("div");
  field.classList.add("mc-field");
  const input = makeFakeElement("input", "settings-proxy-url");
  field.appendChild(input);
  details.appendChild(field);
  modal.appendChild(details);
  body.appendChild(modal);

  const byId = new Map([
    ["modal-settings", modal],
    ["settings-proxy-url", input],
  ]);

  globalThis.document = {
    body,
    getElementById(id) { return byId.get(id) || body.querySelector(`#${id}`); },
    querySelectorAll(sel) { return body.querySelectorAll(sel); },
    createElement(tag) { return makeFakeElement(tag); },
  };
  globalThis.requestAnimationFrame = (cb) => { cb(); return 1; };
  globalThis.matchMedia = () => ({ matches: false });

  try {
    assert.equal(expandAncestorDetails(input), 1, "expandAncestorDetails must open closed ancestor <details>");
    details.open = false; // reset to verify full deep-link flow opens it

    const openedModals = [];
    const toasts = [];
    const app = {
      ui: {
        openModal(id) {
          openedModals.push(id);
          if (id === "modal-settings") modal.classList.add("is-open");
        },
        toast(msg, tone) { toasts.push({ msg, tone }); },
      },
      ensureCinemaControllers() {},
      modelSettings: { refreshProviders() {} },
    };
    const palette = new GlobalSearchPalette(app);
    app.globalSearch = palette;
    app.ensureGlobalSearch = async () => palette;

    const fakeStore = { state: { places: [], indoor_spaces: [], world: { world_id: "w1" } } };
    const execRes = await executeMapDeepLink(d1, { app, store: fakeStore });

    assert.equal(execRes.applied, true);
    assert.equal(execRes.configPath, "geo_network.proxy_url");
    assert.equal(execRes.configPathFocused, true);
    assert.deepEqual(openedModals, ["modal-settings"]);
    assert.equal(details.open, true, "Collapsed ancestor <details> must auto-expand on ?config_path=");
    assert.equal(input.focused, true, "Target input control must receive focus");
    assert.equal(field.scrollCalls.length, 1);
    assert.equal(field.scrollCalls[0].block, "center");
    assert.equal(field.classList.contains("mc-setting-pulse"), true, "Target field must pulse with .mc-setting-pulse");

    // Clean up pulse timer so test process exits promptly
    if (palette._pulseTimer) {
      clearTimeout(palette._pulseTimer);
      palette._pulseTimer = null;
    }

    // Host-only config path with AstrBotPluginPage bridge
    const navCalls = [];
    globalThis.window = {
      AstrBotPluginPage: {
        navigatePluginConfig(pluginName, key) {
          navCalls.push([pluginName, key]);
          return { ok: true };
        },
      },
    };
    const hostNavRes = await palette.jumpToConfigPath("advanced_server.enable_mcp_server");
    assert.equal(hostNavRes.matched, true);
    assert.equal(hostNavRes.kind, "host");
    assert.equal(hostNavRes.navigated, true);
    assert.deepEqual(navCalls, [[MAP_PLUGIN_NAME, "advanced_server.enable_mcp_server"]]);

    // Host-only config path without host bridge -> standalone warm-paper copyable fallback popover
    globalThis.window = {};
    const fallbackRes = openHostPluginConfig(
      "geo_network.amap_js_key",
      { title: "高德地图网页密钥", groupLabel: "城市坐标、代理与地图服务密钥" },
      { win: globalThis.window, onToast: (msg, tone) => toasts.push({ msg, tone }) }
    );
    assert.equal(fallbackRes.navigated, false);
    assert.equal(fallbackRes.fallback, true);
    assert.ok(body.querySelector("#mc-host-config-popover"), "Standalone fallback must render #mc-host-config-popover");

    // EcosystemBridgeController dedup distinguishes different config_path values
    const eco = new EcosystemBridgeController(app, { store: fakeStore, win: globalThis.window });
    const first = await eco._dispatchDeepLinkDedup(d1);
    const sameDup = await eco._dispatchDeepLinkDedup(d1);
    const diffPath = await eco._dispatchDeepLinkDedup(d3);
    assert.equal(first.applied, true);
    assert.equal(sameDup.deduplicated, true);
    assert.equal(diffPath.deduplicated, undefined);
    if (palette._pulseTimer) {
      clearTimeout(palette._pulseTimer);
      palette._pulseTimer = null;
    }
  } finally {
    globalThis.document = prevDoc;
    globalThis.requestAnimationFrame = prevRaf;
    globalThis.matchMedia = prevMatchMedia;
    globalThis.window = prevWin;
  }
});

test("Asset Version Alignment: pages/陪伴地图/* unified with metadata.yaml version & strict file caps", () => {
  const metaRaw = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8");
  const expectedVer = metaRaw.match(/^version:\s*"?([0-9]+\.[0-9]+\.[0-9]+)"?/m)?.[1];
  assert.ok(expectedVer, "metadata.yaml must declare semver version");
  const html = fs.readFileSync(path.join(PAGE_ROOT, "index.html"), "utf8");
  assert.ok(html.includes(`<meta name="mc-asset-version" content="${expectedVer}" />`), `mc-asset-version must be ${expectedVer}`);
  assert.ok(html.includes(`./dist/boot.js?v=${expectedVer}`), `index.html must load ./dist/boot.js?v=${expectedVer}`);
  assert.equal(html.includes('<script type="importmap">'), false, "Dead importmap must stay removed in v1.2+");

  const staleFiles = [];
  const allAssetVersions = new Set();
  function walk(dir) {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        if (ent.name === "vendor") continue;
        walk(full);
      } else if (/\.(html|js|css)$/i.test(ent.name)) {
        const src = fs.readFileSync(full, "utf8");
        for (const m of src.matchAll(/\?v=(\d+\.\d+\.\d+)/g)) {
          allAssetVersions.add(m[1]);
          if (m[1] !== expectedVer) staleFiles.push(`${path.relative(PAGE_ROOT, full)}:?v=${m[1]}`);
        }
      }
    }
  }
  walk(PAGE_ROOT);
  assert.deepEqual(staleFiles, [], `Found stale asset version references (expected ${expectedVer}): ${staleFiles.join(", ")}`);
  assert.deepEqual([...allAssetVersions], [expectedVer], `All ?v= asset queries inside pages/陪伴地图/ must be ${expectedVer}`);

  const ecoLines = fs.readFileSync(path.join(JS_ROOT, "ecosystem-bridge.js"), "utf8").split(/\r?\n/).length;
  assert.ok(ecoLines <= 600, `ecosystem-bridge.js must stay <= 600 lines (got ${ecoLines})`);
  for (const file of ["settings-schema-catalog.js", "global-search-index.js", "global-search.js", "ecosystem-nav-helpers.js"]) {
    const src = fs.readFileSync(path.join(JS_ROOT, file), "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${file} must stay <= 1200 lines (got ${lines})`);
    const noComments = src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    assert.equal(/\blocalStorage\b/.test(noComments), false, `${file} must not reference bare localStorage`);
  }
});

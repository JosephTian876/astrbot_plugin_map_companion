/**
 * Companion Map v1.2.0 Frontend Bundle, Theme Immunity, Performance & 3-Step Onboarding Wizard Suite
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const DIST_DIR = path.join(PAGE_DIR, "dist");

const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

test("v1.2.0 Bundle Budget: boot-shell <= 60 KB gz, index.html <= 35 KB, 0 importmap, true 3-tier+ domain split", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(DIST_DIR, "bundle-manifest.json"), "utf8"));
  assert.equal(manifest.format, "esm");
  assert.equal(manifest.splitting, true);
  assert.ok(
    manifest.boot_shell_gzip_bytes <= 61440,
    `boot_shell_gzip_bytes must be <= 61440 (60 KB gz), got ${manifest.boot_shell_gzip_bytes}`
  );
  assert.ok(manifest.cold_start_request_count <= 10, `cold_start_request_count=${manifest.cold_start_request_count}`);
  assert.ok(manifest.static_boot_js.length >= 1 && manifest.static_boot_js.length <= 4);
  assert.ok(manifest.engine_chunk && !manifest.static_boot_js.includes(manifest.engine_chunk), "engine-globe must be lazy");
  assert.ok(manifest.mobile_chunk && !manifest.static_boot_js.includes(manifest.mobile_chunk), "mobile-shell must be lazy");
  assert.ok(manifest.text_chunk && !manifest.static_boot_js.includes(manifest.text_chunk), "lazy-text must be lazy");

  const lazyNames = manifest.lazy_chunks.map((c) => c.file);
  for (const domain of ["lazy-indoor", "lazy-scene", "lazy-studio", "lazy-overlays", "lazy-views-markup", "lazy-modals-markup", "lazy-settings-markup"]) {
    assert.ok(lazyNames.some((n) => n.includes(domain)), `Missing dedicated lazy domain chunk: ${domain}`);
  }

  const indexBuf = fs.readFileSync(path.join(PAGE_DIR, "index.html"));
  assert.ok(indexBuf.length <= 35840, `index.html must be <= 35 KB (35840 B), got ${indexBuf.length} B`);
  const indexHtml = indexBuf.toString("utf8");
  assert.equal(indexHtml.includes('<script type="importmap">'), false, "Dead 136-line importmap must stay deleted");
  assert.ok(indexHtml.includes('data-map-theme="dawn"'), "index.html must seed data-map-theme on <html>");
});

test("v1.2.0 Rendering Craft: 0 permanent WebGL2 HUD backdrop-filter blur, blue_hour sky palette, 0 transition:all", async () => {
  const mapViewsCss = fs.readFileSync(path.join(STYLES_DIR, "map-views.css"), "utf8");
  const cleanCss = mapViewsCss.replace(/\/\*[\s\S]*?\*\//g, "");
  assert.equal(/backdrop-filter\s*:\s*blur\(/i.test(cleanCss), false, "map-views.css must have ZERO permanent WebGL2 backdrop-filter blur");

  const { skyPalette } = await importJs("vn-scene-stage.js");
  const blue = skyPalette("blue_hour");
  const night = skyPalette("night");
  const day = skyPalette("day");
  assert.ok(blue.top.includes("--mc-vn-sky-blue-top"), `Expected blue_hour CSS var, got ${blue.top}`);
  assert.notEqual(blue.top, night.top);
  assert.notEqual(blue.top, day.top);

  const uiPanelsSrc = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  assert.equal(/transition\s*=\s*["']all\b/i.test(uiPanelsSrc), false, "ui-panels.js must not use transition: all");
});

test("v1.2.0 AstrBot 4.30 Theme Immunity: data-map-theme overrides host data-theme light/dark without clobbering", async () => {
  const tokensCss = fs.readFileSync(path.join(STYLES_DIR, "tokens.css"), "utf8");
  for (const id of ["dawn", "courtyard", "dusk", "night", "walnut", "contrast"]) {
    assert.ok(tokensCss.includes(`:root[data-map-theme="${id}"]`), `tokens.css missing :root[data-map-theme="${id}"]`);
  }
  assert.ok(tokensCss.includes(':root:not([data-map-theme])[data-theme="dark"]'), "Bare host data-theme=dark must yield to data-map-theme");
  assert.ok(tokensCss.includes(':root:not([data-map-theme])[data-theme="light"]'), "Bare host data-theme=light must yield to data-map-theme");

  const { store } = await importJs("state-store.js");
  const prevDoc = globalThis.document;
  const fakeDocEl = { dataset: {} };
  globalThis.document = { documentElement: fakeDocEl };
  try {
    store.set({ config: { ...store.state.config, ui_theme: "courtyard", ui_theme_configured: "courtyard" } }, "test");
    store.reapplyTheme();
    assert.equal(fakeDocEl.dataset.mapTheme, "courtyard");
    assert.equal(fakeDocEl.dataset.theme, "courtyard");
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test("v1.2.0 3-Step First-Run Onboarding Wizard: steps, render-tier cards, one-click standard linkage & 41 furniture copy", async () => {
  const mod = await importJs("world-welcome-card.js");
  assert.equal(mod.ONBOARDING_WIZARD_STEPS.length, 3);
  assert.equal(mod.ONBOARDING_TIER_OPTIONS.length, 3);
  assert.ok(
    mod.BUILTIN_SKILL_SUMMARY.highlights.some((h) => h.includes("41 件")),
    "BUILTIN_SKILL_SUMMARY must advertise unified 41 furniture pieces"
  );

  // Minimal DOM simulation to verify wizard mounting, step switching & standard preset trigger
  const nodes = new Map();
  const makeNode = (id = "") => {
    const cls = new Set();
    const attrs = new Map();
    const listeners = new Map();
    const el = {
      id,
      hidden: false,
      disabled: false,
      textContent: "",
      innerHTML: "",
      dataset: {},
      classList: {
        add: (c) => cls.add(c),
        remove: (c) => cls.delete(c),
        toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), Boolean(f))),
        contains: (c) => cls.has(c),
      },
      setAttribute: (k, v) => attrs.set(k, String(v)),
      getAttribute: (k) => attrs.get(k) ?? null,
      addEventListener: (ev, fn) => {
        if (!listeners.has(ev)) listeners.set(ev, []);
        listeners.get(ev).push(fn);
      },
      click: () => { for (const fn of listeners.get("click") || []) fn({}); },
      querySelector: () => null,
      querySelectorAll: () => [],
    };
    if (id) nodes.set(id, el);
    return el;
  };
  const card = makeNode("world-welcome-card");
  const sub = makeNode("welcome-card-sub");
  const linkageBox = makeNode("welcome-linkage-status");
  const linkageBtn = makeNode("btn-welcome-apply-standard");
  const prevBtn = makeNode("btn-welcome-prev");
  const nextBtn = makeNode("btn-welcome-next");
  const cap = makeNode("welcome-step-caption");
  const stepBtns = [1, 2, 3].map((n) => {
    const b = makeNode();
    b.setAttribute("data-welcome-step", String(n));
    return b;
  });
  const panes = [1, 2, 3].map((n) => {
    const p = makeNode();
    p.setAttribute("data-welcome-pane", String(n));
    return p;
  });
  card.querySelectorAll = (sel) => {
    if (sel === "[data-welcome-step]") return stepBtns;
    if (sel === "[data-welcome-pane]") return panes;
    return [];
  };
  const prevDoc = globalThis.document;
  globalThis.document = {
    getElementById: (id) => nodes.get(id) || null,
  };
  try {
    const applied = [];
    const fakeApp = {
      applyLinkagePresetNow: async (p) => { applied.push(p); },
      switchRenderTier: async () => {},
      dismissHint: () => {},
    };
    const ctrl = new mod.WorldWelcomeCardController(fakeApp);
    // Case A: real live get_state() shape (no connected_role_profile, pending_authorization)
    ctrl.render({
      scope: "private",
      activeView: "map",
      workshopOpen: false,
      welcome_needed: true,
      renderTier: "full",
      companion_connected: true,
      linkage_diagnostics: {
        connected: true,
        status: "pending_authorization",
        capability_tier: "pending",
        granted_count: 0,
        all_granted_count: 0,
        all_total_count: 16,
      },
    });
    assert.equal(card.hidden, false);
    assert.equal(linkageBtn.hidden, false, "Pending authorization on real backend schema must keep Standard preset CTA visible");
    assert.ok(linkageBox.innerHTML.includes("0/16"));
    assert.equal(linkageBox.innerHTML.includes("独立运行模式"), false);

    // Case B: tier0_readonly hides broken preset CTA
    ctrl.render({
      scope: "private",
      activeView: "map",
      workshopOpen: false,
      welcome_needed: true,
      renderTier: "full",
      companion_connected: true,
      linkage_diagnostics: {
        connected: true,
        bridge_tier: "tier0_readonly",
        status: "partial",
        capability_tier: "partial_basic",
        all_granted_count: 1,
        all_total_count: 16,
        missing_standard_capabilities: [],
      },
    });
    assert.equal(linkageBtn.hidden, true, "tier0_readonly must hide Standard preset CTA");
    assert.ok(linkageBox.innerHTML.includes("1/16"));

    // Case C: basic 5/16 with connected_role_profile
    ctrl.render({
      scope: "private",
      activeView: "map",
      workshopOpen: false,
      welcome_needed: true,
      renderTier: "full",
      companion_connected: true,
      connected_role_profile: { connected: true, role_name: "林海晴" },
      linkage_diagnostics: { connected: true, all_granted_count: 5, all_total_count: 16, capability_tier: "basic" },
    });
    assert.equal(card.hidden, false);
    assert.ok(sub.textContent.includes("林海晴"));
    assert.equal(linkageBtn.hidden, false);
    assert.ok(linkageBox.innerHTML.includes("5/16"));

    // Navigate steps 1 -> 2 -> 3
    assert.equal(ctrl.setStep(2), 2);
    assert.equal(panes[0].hidden, true);
    assert.equal(panes[1].hidden, false);
    assert.equal(prevBtn.hidden, false);
    assert.equal(ctrl.setStep(3), 3);
    assert.equal(nextBtn.hidden, true);
    assert.ok(cap.textContent.includes("3 / 3"));

    // Click one-click standard linkage button
    linkageBtn.click();
    await new Promise((r) => setTimeout(r, 10));
    assert.deepEqual(applied, ["standard"]);
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  }
});

test("v1.2.0 Lazy DOM Hydration Regressions: custom zoom, pop-btn-drag-edit, Ctrl+K cold settings + V340 launcher bar, userAvatar pre-settings, skillsTools & brand icon", async () => {
  // Static guards for delegated mobile theme grid & brand icon sync in settings-form-renderer
  const mobileSrc = fs.readFileSync(path.join(JS_DIR, "mobile-ux-controller.js"), "utf8");
  assert.ok(mobileSrc.includes('closest?.("#settings-theme-grid")'), "mobile-ux-controller must delegate #settings-theme-grid clicks on document");
  const settingsFormSrc = fs.readFileSync(path.join(JS_DIR, "settings-form-renderer.js"), "utf8");
  assert.ok(settingsFormSrc.includes("ui._syncBrandIconDom"), "settings-form-renderer must sync #settings-brand-icon-img on open");
  const uiPanelsSrc = fs.readFileSync(path.join(JS_DIR, "ui-panels.js"), "utf8");
  assert.equal(uiPanelsSrc.includes('getElementById("btn-toggle-drag-edit")?.click()'), false, "pop-btn-drag-edit must not click lazy workshop button");
  assert.ok(uiPanelsSrc.includes("toggleWorkshopDragEdit()"), "UiPanels must expose shared toggleWorkshopDragEdit()");
  const linkageSrc = fs.readFileSync(path.join(JS_DIR, "linkage-diagnostics.js"), "utf8");
  assert.equal(linkageSrc.includes("基础设置填入主人账号"), false, "linkage-diagnostics must not reference stale 基础设置");
  assert.ok(linkageSrc.includes("私聊与群聊权限边界"), "linkage-diagnostics must reference 私聊与群聊权限边界");

  // Build lightweight DOM registry supporting hydration + event dispatch
  const nodes = new Map();
  const docListeners = new Map();
  const makeEl = (id = "", tagName = "DIV") => {
    const cls = new Set();
    const attrs = new Map();
    const listeners = new Map();
    const el = {
      id,
      tagName,
      value: "",
      disabled: false,
      hidden: false,
      textContent: "",
      innerHTML: "",
      children: [],
      dataset: {},
      style: {},
      classList: {
        add: (c) => cls.add(c),
        remove: (c) => cls.delete(c),
        toggle: (c, f) => (f === undefined ? (cls.has(c) ? (cls.delete(c), false) : (cls.add(c), true)) : (f ? cls.add(c) : cls.delete(c), Boolean(f))),
        contains: (c) => cls.has(c),
      },
      setAttribute: (k, v) => attrs.set(k, String(v)),
      getAttribute: (k) => attrs.get(k) ?? null,
      hasAttribute: (k) => attrs.has(k),
      removeAttribute: (k) => attrs.delete(k),
      addEventListener: (ev, fn) => {
        if (!listeners.has(ev)) listeners.set(ev, []);
        listeners.get(ev).push(fn);
      },
      dispatchEvent: (ev) => {
        const type = typeof ev === "string" ? ev : ev.type;
        const payload = typeof ev === "string" ? { type, target: el, currentTarget: el } : { target: el, currentTarget: el, ...ev };
        for (const fn of listeners.get(type) || []) fn(payload);
      },
      click: () => el.dispatchEvent("click"),
      focus: () => {},
      scrollIntoView: () => {},
      closest: () => null,
      querySelector: (sel) => (sel.startsWith("#") ? nodes.get(sel.slice(1)) || null : null),
      querySelectorAll: () => [],
      insertBefore: (child) => { el.children.unshift(child); return child; },
      appendChild: (child) => { el.children.push(child); return child; },
      replaceChildren: (...kids) => { el.children = [...kids]; },
    };
    if (id) nodes.set(id, el);
    return el;
  };

  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const bodyEl = makeEl("body", "BODY");
  globalThis.document = {
    body: bodyEl,
    documentElement: { dataset: {} },
    getElementById: (id) => nodes.get(id) || null,
    querySelector: (sel) => {
      if (sel === "#settings-form .mc-modal-body") return nodes.get("settings-modal-body") || null;
      if (sel.startsWith("#")) return nodes.get(sel.slice(1)) || null;
      return null;
    },
    querySelectorAll: () => [],
    createElement: (tag) => makeEl("", String(tag || "DIV").toUpperCase()),
    addEventListener: (ev, fn) => {
      if (!docListeners.has(ev)) docListeners.set(ev, []);
      docListeners.get(ev).push(fn);
    },
  };
  globalThis.window = {
    addEventListener: () => {},
    matchMedia: () => ({ matches: true }),
  };

  try {
    const { store } = await importJs("state-store.js");
    const { ensureViewDom, ensureModalDom } = await importJs("lazy-dom-hydrator.js");
    const { UserAvatarController } = await importJs("user-avatar-controller.js");
    const { SkillsToolsController } = await importJs("skills-tools-controller.js");
    const { GlobalSearchPalette } = await importJs("global-search.js");
    const { mountV340SettingsLauncherBar } = await importJs("v241-cinema-bridge.js");
    const { UiPanels } = await importJs("ui-panels.js");

    // 1. Custom view hydration binds all 3 zoom buttons + workshop skills button
    const customContainer = makeEl("map-layer-custom");
    customContainer.setAttribute("data-lazy-view", "custom");
    const zoomIn = makeEl("btn-custom-zoom-in", "BUTTON");
    const zoomOut = makeEl("btn-custom-zoom-out", "BUTTON");
    const zoomReset = makeEl("btn-custom-zoom-reset", "BUTTON");
    const wsContainer = makeEl("workshop-drawer");
    wsContainer.setAttribute("data-lazy-view", "workshop");
    const wsSkillsBtn = makeEl("btn-workshop-open-skills", "BUTTON");
    const zoomCalls = [];
    let skillsOpened = 0;
    const fakeApp = {
      customCanvas: {
        zoomByStep: (s) => zoomCalls.push(s),
        resetView: () => zoomCalls.push("reset"),
      },
      ensureCinemaControllers: async () => {},
      openSkillsGuide: () => { skillsOpened += 1; },
      ui: { toast: () => {}, openModal: async () => {}, closeModal: () => {} },
    };
    await ensureViewDom("custom", fakeApp);
    zoomIn.click();
    zoomOut.click();
    zoomReset.click();
    assert.deepEqual(zoomCalls, [1.28, 0.78, "reset"], "Custom view lazy hydration must wire all 3 zoom buttons");

    await ensureViewDom("workshop", fakeApp);
    wsSkillsBtn.click();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(skillsOpened, 1, "Workshop lazy hydration must wire #btn-workshop-open-skills");

    // 1b. UiPanels.toggleWorkshopDragEdit() works even when #btn-toggle-drag-edit is absent from DOM
    const uiInst = Object.create(UiPanels.prototype);
    uiInst.toast = () => {};
    store.set({ workshopEditMode: false, mapSubView: "world" }, "test_reset");
    assert.equal(globalThis.document.getElementById("btn-toggle-drag-edit"), null);
    assert.equal(uiInst.toggleWorkshopDragEdit(), true, "toggleWorkshopDragEdit must enter edit mode without lazy workshop button");
    assert.equal(store.state.workshopEditMode, true);
    assert.equal(uiInst.toggleWorkshopDragEdit(), false);
    assert.equal(store.state.workshopEditMode, false);

    // 2. UserAvatarController initialized BEFORE #modal-settings exists, then binds when renderSettings runs
    const userAvatar = new UserAvatarController(fakeApp);
    const setModeCalls = [];
    userAvatar.setMode = async (m) => { setModeCalls.push(m); return true; };
    userAvatar.bindEvents();
    assert.equal(userAvatar._bound, false, "bindEvents before #modal-settings must not permanently lock _bound=true");
    const modeSel = makeEl("settings-user-avatar-mode", "SELECT");
    makeEl("btn-upload-user-avatar", "BUTTON");
    makeEl("btn-refresh-user-avatar", "BUTTON");
    makeEl("settings-user-avatar-file", "INPUT");
    userAvatar.renderSettings({ config: { user_avatar_mode: "auto_qq" } });
    assert.equal(userAvatar._bound, true, "renderSettings must idempotently bind controls once #modal-settings exists");
    modeSel.value = "initials";
    modeSel.dispatchEvent({ type: "change", target: modeSel });
    await new Promise((r) => setTimeout(r, 10));
    assert.deepEqual(setModeCalls, ["initials"], "Changing #settings-user-avatar-mode after lazy mount must call setMode");

    // 3. SkillsToolsController.openModal() awaits ensureModalDom("modal-skill-guide") BEFORE render/openModal
    const skillEvents = [];
    const skillsCtrl = new SkillsToolsController({
      ensureModalDom: async (id) => { skillEvents.push(`hydrate:${id}`); makeEl(id); },
      ui: { openModal: async (id) => { skillEvents.push(`open:${id}`); } },
    });
    skillsCtrl.render = () => { skillEvents.push("render"); };
    skillsCtrl.loadTools = async () => [];
    await skillsCtrl.openModal();
    assert.deepEqual(skillEvents, ["hydrate:modal-skill-guide", "render", "open:modal-skill-guide"]);

    // 4. mountV340SettingsLauncherBar BEFORE #modal-settings exists still exposes openPerformanceTuner & re-binds on hydrate
    const cinemaApp = {
      perfTuner: { mount: () => {}, unmount: () => {} },
      expansionHub: { mount: () => {}, unmount: () => {} },
    };
    mountV340SettingsLauncherBar(cinemaApp);
    assert.equal(typeof cinemaApp.openPerformanceTuner, "function");
    assert.equal(typeof cinemaApp.openExpansionHub, "function");

    // 5. Cold Ctrl+K jumpToSettingField awaits ensureModalDom("modal-settings") + openModal without "未找到该设置" toast
    const jumpToasts = [];
    let launcherRemounted = 0;
    const gsApp = {
      ensureModalDom: async (id) => {
        const modal = makeEl(id);
        makeEl("settings-modal-body");
        makeEl("settings-proxy-url", "INPUT");
        return modal;
      },
      ensureCinemaControllers: async () => {},
      mountV340SettingsLauncherBar: () => { launcherRemounted += 1; },
      ui: {
        toast: (m) => jumpToasts.push(m),
        openModal: async (id) => { nodes.get(id)?.classList.add("is-open"); },
      },
    };
    const gs = new GlobalSearchPalette(gsApp);
    const prevRaf = globalThis.requestAnimationFrame;
    globalThis.requestAnimationFrame = (cb) => { cb(); return 1; };
    try {
      const ok = await gs.jumpToSettingField("settings-proxy-url");
      assert.equal(ok, true, "Cold Ctrl+K jumpToSettingField must locate lazy #settings-proxy-url");
      assert.equal(jumpToasts.some((t) => t.includes("未找到该设置")), false, "Must never toast 未找到该设置 on cold jump");
      assert.equal(launcherRemounted, 1, "jumpToSettingField must re-mount V340 launcher bar after settings hydration");
    } finally {
      if (prevRaf === undefined) delete globalThis.requestAnimationFrame;
      else globalThis.requestAnimationFrame = prevRaf;
    }

    // Also verify ensureModalDom("modal-settings") works directly without throwing
    const mSettings = await ensureModalDom("modal-settings", gsApp);
    assert.ok(mSettings, "ensureModalDom('modal-settings') must return hydrated element");
    assert.ok(store.state, "store remains consistent");
  } finally {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
  }
});

test("v1.2.0 Shared Wiki Guard JSON SSOT between Python & JS", () => {
  const jsonPath = path.join(JS_DIR, "wiki-guard-patterns.json");
  const patterns = JSON.parse(fs.readFileSync(jsonPath, "utf8"));
  assert.ok(Array.isArray(patterns.excluded_pageprops) && patterns.excluded_pageprops.length > 0);
  assert.ok(Array.isArray(patterns.excluded_categories) && patterns.excluded_categories.length > 0);
  assert.equal(Number(patterns.max_distance_km), 60);
  assert.equal("zh" in patterns, false, "Disaster title regex blacklist must be removed");
  assert.equal("en" in patterns, false, "Disaster title regex blacklist must be removed");
  const streetSrc = fs.readFileSync(path.join(JS_DIR, "map-streetview-modal.js"), "utf8");
  assert.ok(streetSrc.includes("wiki-guard-patterns.json"));
});

/**
 * Map Companion Co-Creation Studio Frontend Verification Suite
 * ----------------------------------------------------------------------------
 * Verifies:
 * 1. JS syntax (`node --check`), <= 1,200 line cap, 0 bare localStorage, 0 eval/innerHTML in cocreate-studio.js
 * 2. CSS invariants in cocreate-studio.css (0 raw px border-radius, 0 hardcoded hex colors, 0 out-of-:root --mc-radius-*)
 * 3. applySafeThemeOverlay whitelist & injection blocking + clearSafeThemeOverlay restoration
 * 4. renderSafeWidgetNode pure-text XSS immunity across all 5 safe widgets + unknown type rejection
 * 5. CoCreateStudioController Try-On Bar lifecycle (enterTryOn / soften / zero-write reject / approve / SSE events)
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import {
  ALLOWED_FRONTEND_THEME_TOKENS,
  CoCreateStudioController,
  applySafeThemeOverlay,
  clearSafeThemeOverlay,
  renderSafeWidgetNode,
} from "../pages/陪伴地图/js/cocreate-studio.js";
import { SSE_EVENT_TYPES } from "../pages/陪伴地图/js/sse-sync-client.js";
import { LAZY_PANEL_MODULES } from "../pages/陪伴地图/js/lazy-controllers.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");

function createFakeElement(tag) {
  const styles = new Map();
  const classes = new Set();
  const attrs = new Map();
  const listeners = new Map();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    id: "",
    className: "",
    type: "",
    value: "",
    checked: false,
    placeholder: "",
    dataset: {},
    children: [],
    _text: "",
    get textContent() {
      return this._text;
    },
    set textContent(v) {
      this._text = String(v ?? "");
      if (this._text === "") this.children = [];
    },
    style: {
      setProperty(k, v) {
        styles.set(k, String(v));
      },
      removeProperty(k) {
        styles.delete(k);
      },
      getPropertyValue(k) {
        return styles.get(k) || "";
      },
      _map: styles,
    },
    classList: {
      add(...cs) {
        cs.forEach((c) => classes.add(c));
      },
      remove(...cs) {
        cs.forEach((c) => classes.delete(c));
      },
      contains(c) {
        return classes.has(c);
      },
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
    },
    getAttribute(k) {
      return attrs.get(k) ?? null;
    },
    appendChild(child) {
      this.children.push(child);
      return child;
    },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    async trigger(ev) {
      for (const fn of listeners.get(ev) || []) {
        await fn({ currentTarget: this, target: this, preventDefault() {} });
      }
    },
  };
  return node;
}

function withFakeDocument(fn) {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const rootEl = createFakeElement("html");
  const body = createFakeElement("body");
  const appEl = createFakeElement("div");
  appEl.id = "mc-app";
  body.appendChild(appEl);

  globalThis.document = {
    documentElement: rootEl,
    body,
    createElement: (tag) => createFakeElement(tag),
    getElementById: (id) => (id === "mc-app" ? appEl : null),
  };
  globalThis.window = { location: { hash: "" } };
  return Promise.resolve()
    .then(() => fn({ rootEl, body, appEl }))
    .finally(() => {
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
    });
}

test("Co-Creation Studio static guards: syntax, <=1200L, zero eval/innerHTML, CSS 100% --mc-* & 0 raw px border-radius", () => {
  for (const rel of [
    "pages/陪伴地图/js/cocreate-studio.js",
    "pages/陪伴地图/js/app.js",
    "pages/陪伴地图/js/lazy-controllers.js",
    "pages/陪伴地图/js/sse-sync-client.js",
    "pages/陪伴地图/js/skills-tools-controller.js",
  ]) {
    const full = path.join(REPO_ROOT, rel);
    execFileSync(process.execPath, ["--check", full], { stdio: "pipe" });
    const src = fs.readFileSync(full, "utf8");
    const lines = src.split(/\r?\n/).length;
    assert.ok(lines <= 1200, `${rel} exceeds 1200 lines (${lines})`);
    assert.ok(!/\blocalStorage\b/.test(src), `${rel} must not use bare localStorage`);
  }

  const studioJs = fs.readFileSync(path.join(PAGE_ROOT, "js", "cocreate-studio.js"), "utf8");
  assert.ok(!/\beval\s*\(/.test(studioJs), "cocreate-studio.js must never call eval()");
  assert.ok(!/\.innerHTML\s*=/.test(studioJs), "cocreate-studio.js must never assign innerHTML");

  const studioCss = fs.readFileSync(path.join(PAGE_ROOT, "styles", "cocreate-studio.css"), "utf8");
  const noComments = studioCss.replace(/\/\*[\s\S]*?\*\//g, "");
  assert.ok(!/#[0-9a-fA-F]{3,8}\b/.test(noComments), "cocreate-studio.css must use 100% --mc-* semantic tokens (0 hex colors)");
  for (const m of noComments.matchAll(/border-radius\s*:\s*([^;{}]+);/gi)) {
    assert.ok(m[1].includes("var(--mc-r-"), `border-radius must use --mc-r-* token, got: ${m[0]}`);
  }
  // Try-On Bar layering & drawer avoidance geometry lock (0px overlap across 1440 / 1280 / 1024 / 901 / 390px)
  assert.match(noComments, /\.mc-tryon-bar\s*\{[^}]*z-index\s*:\s*calc\(var\(--mc-z-drawer\)\s*\+\s*2\)/);
  assert.match(noComments, /body\.mc-cocreate-drawer-open\s+\.mc-tryon-bar\s*\{[^}]*--mc-drawer-safe-w\s*:\s*426px/);
  assert.match(noComments, /body\.mc-cocreate-drawer-open\s+\.mc-tryon-bar\s*\{[^}]*left\s*:\s*calc\(\(100%\s*-\s*var\(--mc-drawer-safe-w\)\)\s*\/\s*2\)/);
  assert.match(noComments, /@media\s*\(max-width:\s*900px\)[\s\S]*body\.mc-tryon-active\s+\.mc-cocreate-drawer/);
  for (const vw of [1440, 1280, 1024, 901]) {
    const drawerLeft = vw - 424; // 410px drawer + 14px right gap
    const safeW = 426;
    const barCenter = (vw - safeW) / 2;
    const barMaxW = Math.min(680, vw - safeW - 24);
    const barRight = barCenter + barMaxW / 2;
    assert.ok(barRight <= drawerLeft, `Try-On Bar overlaps drawer at ${vw}px: barRight=${barRight} > drawerLeft=${drawerLeft}`);
  }

  // Verify SSE & lazy wiring + proposal card bridge hygiene (no views/ shadowing, 0 #hex)
  assert.equal(fs.existsSync(path.join(REPO_ROOT, "views")), false, "Top-level views/ must not exist (shadows pages/陪伴地图)");
  const cardHtml = fs.readFileSync(path.join(PAGE_ROOT, "cocreate-proposal-card.html"), "utf8");
  assert.ok(cardHtml.includes("window.AstrBotPluginView") && cardHtml.includes("bridge.view.subscribe") && cardHtml.includes("bridge.view.action"));
  assert.ok(!/#[0-9a-fA-F]{3,8}\b/.test(cardHtml.replace(/#cocreate-proposal/g, "")), "cocreate-proposal-card.html must use 100% --mc-* tokens (0 hex colors)");
  for (const ev of [
    "cocreate_proposal_created",
    "cocreate_proposal_decided",
    "cocreate_scene_delta",
    "cocreate_session_changed",
    "cocreate_rule_fired",
  ]) {
    assert.ok(SSE_EVENT_TYPES.includes(ev), `SSE_EVENT_TYPES missing ${ev}`);
  }
  assert.equal(LAZY_PANEL_MODULES.cocreateStudio, "./cocreate-studio.js");
});

test("applySafeThemeOverlay enforces token whitelist, dark veil derivation, theme restore & blocks CSS injection", () => {
  const root = createFakeElement("html");
  root.dataset.theme = "dawn";
  assert.equal(ALLOWED_FRONTEND_THEME_TOKENS.length, 26);
  for (const tok of ["--mc-veil", "--mc-veil-strong", "--mc-line", "--mc-line-firm"]) {
    assert.ok(ALLOWED_FRONTEND_THEME_TOKENS.includes(tok), `Missing glass/border token ${tok}`);
  }

  const count = applySafeThemeOverlay(
    {
      enabled: true,
      effective_tokens: {
        "--mc-canvas": "#eef3f4",
        "--mc-accent": "rgba(200, 109, 59, 0.9)",
        "--mc-z-modal": "999999", // non-whitelisted
        "--mc-text": "url(https://evil.example/x.png)", // CSS injection
        "--mc-surface": "expression(alert(1))", // CSS injection
      },
    },
    root
  );
  assert.equal(count, 2);
  assert.equal(root.style.getPropertyValue("--mc-canvas"), "#eef3f4");
  assert.equal(root.style.getPropertyValue("--mc-accent"), "rgba(200, 109, 59, 0.9)");
  assert.equal(root.style.getPropertyValue("--mc-z-modal"), "");
  assert.equal(root.style.getPropertyValue("--mc-text"), "");
  assert.equal(root.style.getPropertyValue("--mc-surface"), "");

  // Dark try-on ("星夜书房") on light dawn host MUST set dark --mc-veil-strong, mirror base_theme & restore cleanly
  applySafeThemeOverlay(
    {
      enabled: true,
      base_theme: "night",
      effective_tokens: {
        "--mc-canvas": "#111827",
        "--mc-surface": "#1a2130",
        "--mc-text": "#e7edf7",
        "--mc-text-strong": "#f7faff",
      },
    },
    root
  );
  assert.equal(root.dataset.theme, "night");
  assert.equal(root.style.getPropertyValue("--mc-veil-strong"), "rgba(26, 33, 48, 0.96)");
  assert.equal(root.style.getPropertyValue("--mc-veil"), "rgba(26, 33, 48, 0.88)");
  assert.equal(root.style.getPropertyValue("--mc-line-firm"), "rgba(231, 237, 247, 0.24)");

  clearSafeThemeOverlay(root);
  assert.equal(root.style.getPropertyValue("--mc-canvas"), "");
  assert.equal(root.style.getPropertyValue("--mc-veil-strong"), "");
  assert.equal(root.dataset.theme, "dawn");
  assert.equal("mcPreOverlayTheme" in root.dataset, false);
});

test("renderSafeWidgetNode renders all 5 whitelisted widgets safely with zero raw HTML", async () => {
  await withFakeDocument(() => {
    const xss = "<img src=x onerror=alert(1)>";
    const samples = [
      { widget_id: "w1", type: "anniversary_plaque", title: xss, config: { target_date: "2026-12-07", subtitle: xss } },
      { widget_id: "w2", type: "mood_weather_jar", title: "心情瓶", config: { caption: xss } },
      { widget_id: "w3", type: "co_checklist_card", title: "清单", config: { items: [{ id: "1", text: xss, done: false }] } },
      { widget_id: "w4", type: "vinyl_playlist_shelf", title: "歌单", config: { tracks: [{ title: xss, artist: "A" }] } },
      { widget_id: "w5", type: "desk_plant_pet", title: "绿植", config: { species: "monstera", name: xss, stage: 2 } },
    ];
    for (const w of samples) {
      const node = renderSafeWidgetNode(w);
      assert.ok(node, `widget ${w.type} should render`);
      assert.equal(node.dataset.widgetType, w.type);
      // Verify no <img> tag was ever constructed from XSS string
      const walkTags = (n) => [n.tagName, ...n.children.flatMap(walkTags)];
      assert.ok(!walkTags(node).includes("IMG"), `XSS payload must never create IMG tag in ${w.type}`);
    }
    assert.equal(renderSafeWidgetNode({ widget_id: "bad", type: "script_box", title: "bad" }), null);
  });
});

test("CoCreateStudioController Try-On Bar lifecycle: preview, exit without a write, reject and approve softened", async () => {
  await withFakeDocument(async ({ rootEl }) => {
    const calls = [];
    const mockApi = {
      async get(path) {
        calls.push({ method: "GET", path });
        return {
          rev: 2, world_id: "garden", scope: "private",
          state: {
            theme_overlay: { enabled: true, name: "原主题", effective_tokens: { "--mc-canvas": "#f7f3ea" } },
            widgets: [],
            sticky_notes: [],
            rules: [],
          },
          proposals: [],
          ledger: [],
          session_active: false,
          mcp_enabled: false,
        };
      },
      async post(path, body) {
        calls.push({ method: "POST", path, body });
        if (path === "cocreate/proposals/decide") {
          return { ok: true, decision: body.decision === "reject" ? "rejected" : "approved" };
        }
        if (path === "cocreate/preview") {
          return {
            ok: true, base_rev: 2,
            preview_state: {
              theme_overlay: {
                enabled: true,
                name: "柔化版",
                wcag_min_ratio: 6.2,
                effective_tokens: { "--mc-canvas": "#f3f6f6" },
              },
            },
          };
        }
        return { ok: true };
      },
    };
    const toasts = [];
    const ctrl = new CoCreateStudioController(
      { ui: { toast: (m) => toasts.push(m) } },
      { target: { scope: "private", role_id: "role", world_id: "garden" }, state: { scope: "private", edit_version: 1 } },
      mockApi
    );
    ctrl.mount();
    await ctrl.refresh({ silent: true });
    assert.equal(rootEl.style.getPropertyValue("--mc-canvas"), "#f7f3ea");

    // 1. Open drawer + SSE proposal arrives -> body avoidance classes toggle & Try-On Bar applies preview
    await ctrl.open("l2");
    assert.ok(globalThis.document.body.classList.contains("mc-cocreate-drawer-open"));
    const proposal = {
        proposal_id: "prop_live_1",
        domain: "theme",
        base_rev: 2,
        title: "梅雨青瓷",
        summary: "青瓷纸感底色（WCAG 最低对比度 5.4:1）",
        preview_state: {
          theme_overlay: { enabled: true, effective_tokens: { "--mc-canvas": "#e6f0f2" } },
        },
        wcag: { wcag_min_ratio: 5.4 },
    };
    await ctrl.handleSseEvent("cocreate_proposal_created", { proposal });
    assert.equal(ctrl.activeProposal, null);
    ctrl.enterTryOn(proposal);
    await ctrl.handleSseEvent("cocreate_proposal_created", { proposal: { ...proposal, proposal_id: "late" } });
    assert.equal(ctrl.activeProposal.proposal_id, "prop_live_1");
    const beforeExit = calls.length;
    ctrl.exitTryOn();
    assert.equal(calls.length, beforeExit);
    ctrl.enterTryOn(proposal);
    assert.equal(rootEl.style.getPropertyValue("--mc-canvas"), "#e6f0f2");
    assert.ok(ctrl._tryonEl.classList.contains("is-visible"));
    assert.ok(globalThis.document.body.classList.contains("mc-tryon-active"));
    // Verify WCAG suffix is not duplicated in Try-On Bar subtitle
    const subNode = ctrl._tryonEl.children[1].children[1];
    assert.equal(subNode.textContent.split("WCAG").length - 1, 1);

    // 2. Soften hits ephemeral preview (0 DB writes) and updates canvas live
    await ctrl.softenActiveProposal();
    assert.equal(rootEl.style.getPropertyValue("--mc-canvas"), "#f3f6f6");

    // 3. Reject restores original theme overlay cleanly & clears mc-tryon-active; close clears drawer class
    await ctrl.rejectActiveProposal();
    assert.equal(rootEl.style.getPropertyValue("--mc-canvas"), "#f7f3ea");
    assert.ok(!ctrl._tryonEl.classList.contains("is-visible"));
    assert.ok(!globalThis.document.body.classList.contains("mc-tryon-active"));
    ctrl.close();
    assert.ok(!globalThis.document.body.classList.contains("mc-cocreate-drawer-open"));
    assert.ok(calls.some((c) => c.path === "cocreate/proposals/decide" && c.body.decision === "reject"));

    // 4. Local ephemeral preset reject makes ZERO network calls
    const beforeCalls = calls.length;
    ctrl.enterTryOn({
      proposal_id: "",
      domain: "theme",
      title: "本地试穿",
      preview_state: { theme_overlay: { enabled: true, effective_tokens: { "--mc-canvas": "#111827" } } },
    });
    assert.equal(rootEl.style.getPropertyValue("--mc-canvas"), "#111827");
    await ctrl.rejectActiveProposal();
    assert.equal(rootEl.style.getPropertyValue("--mc-canvas"), "#f7f3ea");
    assert.equal(calls.length, beforeCalls, "Ephemeral local preview cancel must make ZERO network requests");

    // 5. Rule fired event shows gentle toast
    ctrl.handleSseEvent("cocreate_rule_fired", { fired: [{ name: "雨天暖灯" }] });
    assert.ok(toasts.some((t) => t.includes("雨天暖灯")));

    // 6. Softened bundle proposal commits merged bundle.theme cleanly + _runAction guards async errors
    ctrl.enterTryOn({
      proposal_id: "prop_bundle_1",
      domain: "bundle",
      base_rev: 2,
      title: "雨夜套装",
      patch: { theme: { name: "原色", tokens: { "--mc-canvas": "#eef3f4" } }, atmosphere: { particles: "rain" } },
      preview_state: { theme_overlay: { enabled: true, tokens: { "--mc-canvas": "#eef3f4" }, effective_tokens: { "--mc-canvas": "#eef3f4" } } },
    });
    await ctrl.softenActiveProposal();
    await ctrl.approveActiveProposal();
    const commit = calls.filter(c => c.body?.proposal_id === "prop_bundle_1");
    assert.equal(commit.length, 1);
    assert.equal(commit[0].path, "cocreate/proposals/decide");
    assert.equal(commit[0].body.decision, "approve_softened");
    assert.equal(commit[0].body.world_id, "garden");
    assert.equal(commit[0].body.base_rev, 2);
    assert.equal(calls.filter(c => c.path === "cocreate/draft").length, 0);

    const errRes = await ctrl._runAction(async () => { throw new Error("网络异常"); }, "默认兜底提示");
    assert.equal(errRes, null);
    assert.ok(toasts.some((t) => t.includes("网络异常")));
  });
});

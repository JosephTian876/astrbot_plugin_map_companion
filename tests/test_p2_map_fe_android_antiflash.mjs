/**
 * Phase 2 · Map Frontend Commit 3 Tests (PR-MA1 Android Anti-Flash):
 * Verifies that CoCreate Studio's idle 500ms refresh NEVER strips Android WebView
 * host-injected inline theme tokens (--mc-canvas, --mc-accent, --mc-text-soft, --mc-text-faint),
 * uses an isolated <style id="mc-cocreate-overlay-style"> overlay in browser DOM,
 * and restores courtyard/night + host tokens cleanly after try-on apply -> cancel.
 */

import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const JS_DIR = path.join(ROOT, "pages", "陪伴地图", "js");

const {
  COCREATE_OVERLAY_STYLE_ID,
  CoCreateStudioController,
  applySafeThemeOverlay,
  clearSafeThemeOverlay,
} = await import(pathToFileURL(path.join(JS_DIR, "cocreate-studio.js")).href);

function createFakeNode(tag) {
  const styles = new Map();
  const classes = new Set();
  const attrs = new Map();
  const listeners = new Map();
  const node = {
    tagName: String(tag || "div").toUpperCase(),
    id: "",
    className: "",
    dataset: {},
    children: [],
    parentNode: null,
    _text: "",
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v ?? ""); },
    style: {
      setProperty(k, v) { styles.set(k, String(v)); },
      removeProperty(k) { styles.delete(k); },
      getPropertyValue(k) { return styles.get(k) || ""; },
      _map: styles,
    },
    classList: {
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    appendChild(child) {
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) this.children.splice(idx, 1);
      child.parentNode = null;
    },
    remove() {
      if (this.parentNode) this.parentNode.removeChild(this);
    },
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
  };
  return node;
}

function withAndroidWebViewDom(fn) {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const rootEl = createFakeNode("html");
  const head = createFakeNode("head");
  const body = createFakeNode("body");
  const appEl = createFakeNode("div");
  appEl.id = "mc-app";
  body.appendChild(appEl);

  const findById = (n, id) => {
    if (n.id === id) return n;
    for (const c of n.children || []) {
      const hit = findById(c, id);
      if (hit) return hit;
    }
    return null;
  };
  globalThis.document = {
    documentElement: rootEl,
    head,
    body,
    createElement: (tag) => createFakeNode(tag),
    getElementById: (id) => findById(head, id) || findById(body, id),
  };
  globalThis.window = { location: { hash: "" }, __MC_ANDROID_LOCKED_THEME__: "courtyard" };

  return Promise.resolve()
    .then(() => fn({ rootEl, head, body, appEl }))
    .finally(() => {
      if (prevDoc === undefined) delete globalThis.document;
      else globalThis.document = prevDoc;
      if (prevWin === undefined) delete globalThis.window;
      else globalThis.window = prevWin;
    });
}

test("PR-MA1: Idle 500ms CoCreate refresh with theme_overlay:null preserves 100% of Android host inline tokens & courtyard theme", async () => {
  await withAndroidWebViewDom(async ({ rootEl, head }) => {
    // Simulate Android WebView host injecting canonical courtyard theme + inline tokens
    rootEl.dataset.embed = "android";
    rootEl.dataset.theme = "courtyard";
    rootEl.dataset.embedTheme = "light";
    const hostTokens = {
      "--mc-canvas": "#f4f7f2",
      "--mc-surface": "#fbfcf9",
      "--mc-accent": "#4e7c63",
      "--mc-text-soft": "#516359",
      "--mc-text-faint": "#6d7f74",
    };
    for (const [k, v] of Object.entries(hostTokens)) rootEl.style.setProperty(k, v);

    let removedCount = 0;
    const origRemove = rootEl.style.removeProperty.bind(rootEl.style);
    rootEl.style.removeProperty = (k) => {
      removedCount += 1;
      return origRemove(k);
    };

    const mockApi = {
      async get() {
        return {
          rev: 1,
          world_id: "harbor",
          scope: "private",
          state: { theme_overlay: null, widgets: [], sticky_notes: [], rules: [] },
          proposals: [],
          ledger: [],
        };
      },
      async post() { return { ok: true }; },
    };

    const ctrl = new CoCreateStudioController(
      { ui: { toast() {} } },
      { target: { scope: "private", role_id: "role_a", world_id: "harbor" }, state: { scope: "private" } },
      mockApi
    );
    ctrl.mount();
    await ctrl.refresh({ silent: true });

    // ZERO inline tokens removed, theme stays courtyard, no flash back to warm brown!
    assert.equal(removedCount, 0, "Idle refresh without active overlay MUST NEVER call rootEl.style.removeProperty");
    assert.equal(rootEl.dataset.theme, "courtyard");
    assert.equal(rootEl.dataset.embedTheme, "light");
    assert.equal(rootEl.dataset.mcOverlayActive, undefined);
    for (const [k, v] of Object.entries(hostTokens)) {
      assert.equal(rootEl.style.getPropertyValue(k), v, `Host token ${k} must remain untouched`);
    }

    // Calling clearSafeThemeOverlay directly when mcOverlayActive !== "true" is also a strict no-op
    clearSafeThemeOverlay(rootEl);
    assert.equal(removedCount, 0);
    assert.equal(rootEl.style.getPropertyValue("--mc-canvas"), "#f4f7f2");

    // Apply a try-on overlay -> uses isolated <style id="mc-cocreate-overlay-style"> in document.head
    const applied = applySafeThemeOverlay(
      {
        enabled: true,
        base_theme: "night",
        effective_tokens: { "--mc-canvas": "#111827", "--mc-accent": "#7ca6e8" },
      },
      rootEl
    );
    assert.equal(applied, 2);
    assert.equal(rootEl.dataset.mcOverlayActive, "true");
    assert.equal(rootEl.dataset.theme, "night");
    assert.equal(rootEl.dataset.embedTheme, "dark");
    const styleNode = globalThis.document.getElementById(COCREATE_OVERLAY_STYLE_ID);
    assert.ok(styleNode && head.children.includes(styleNode), "Browser overlay MUST mount isolated <style> in document.head");
    assert.ok(styleNode.textContent.includes("--mc-canvas: #111827 !important;"));
    // Host inline tokens on rootEl.style were NEVER touched even during overlay!
    assert.equal(rootEl.style.getPropertyValue("--mc-canvas"), "#f4f7f2");
    assert.equal(removedCount, 0);

    // Cancel / clear overlay -> removes <style>, restores courtyard + light + leaves host inline tokens 100% intact
    clearSafeThemeOverlay(rootEl);
    assert.equal(globalThis.document.getElementById(COCREATE_OVERLAY_STYLE_ID), null);
    assert.equal(rootEl.dataset.theme, "courtyard");
    assert.equal(rootEl.dataset.embedTheme, "light");
    assert.equal("mcOverlayActive" in rootEl.dataset, false);
    assert.equal("mcPreOverlayTheme" in rootEl.dataset, false);
    assert.equal(removedCount, 0);
    for (const [k, v] of Object.entries(hostTokens)) {
      assert.equal(rootEl.style.getPropertyValue(k), v, `Host token ${k} must survive try-on -> cancel`);
    }
  });
});

test("PR-MA1: Headless mock fallback preserves pre-existing host inline tokens on apply -> clear", () => {
  const root = createFakeNode("html");
  root.dataset.theme = "courtyard";
  root.style.setProperty("--mc-canvas", "#f4f7f2");
  root.style.setProperty("--mc-text-soft", "#516359");

  // Clear without overlay active -> preserves host tokens
  clearSafeThemeOverlay(root);
  assert.equal(root.style.getPropertyValue("--mc-canvas"), "#f4f7f2");

  // Apply overlay -> overrides in mock DOM, then clear restores host tokens exactly
  applySafeThemeOverlay({ enabled: true, effective_tokens: { "--mc-canvas": "#101828" } }, root);
  assert.equal(root.style.getPropertyValue("--mc-canvas"), "#101828");
  assert.equal(root.style.getPropertyValue("--mc-text-soft"), "#516359");

  clearSafeThemeOverlay(root);
  assert.equal(root.style.getPropertyValue("--mc-canvas"), "#f4f7f2");
  assert.equal(root.style.getPropertyValue("--mc-text-soft"), "#516359");
});

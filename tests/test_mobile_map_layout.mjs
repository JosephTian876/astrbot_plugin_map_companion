import test from "node:test";
import assert from "node:assert/strict";
import { selectModeLabels } from "../pages/陪伴地图/js/mobile-map-layout.js";
import { createOfflineRecoveryController } from "../pages/陪伴地图/js/map-resilience.js";

test("map modes respond to measured glyph widths independently of the root font size", () => {
  const layout = { count: 5, width: 300, actions: 86, full: 46, short: 23 };
  assert.equal(selectModeLabels(layout), "short");
  const zoomed = { ...layout, full: 92, short: 46 };
  assert.equal(selectModeLabels(zoomed), "stack");
  assert.equal(selectModeLabels({ ...zoomed, short: 55 }), "icons");
  assert.equal(selectModeLabels({ ...zoomed, width: 800 }), "full");
});

test("resizing a busy offline map moves its only retry button without resetting the request", async () => {
  const nodes = new Map();
  const host = () => ({
    appendChild(el) {
      el.parentElement = this;
      nodes.set(el.id, el);
    },
  });
  const mobile = host();
  const desktop = host();
  nodes.set("mc-mobile-bottom-left", mobile);
  nodes.set("map-layer-world", desktop);
  let compact = true;
  const doc = {
    documentElement: { classList: { contains: name => name === "mc-mobile-ui" && compact } },
    getElementById: id => nodes.get(id),
    createElement: () => ({
      setAttribute() {},
      addEventListener() {},
      append(_dot, label) { this.label = label; },
      querySelector() { return this.label; },
      remove() { nodes.delete(this.id); },
    }),
  };
  let fail;
  const get = () => new Promise((_, reject) => { fail = reject; });
  const recovery = createOfflineRecoveryController({}, { doc, apiClient: { get }, maxAutoProbes: 0 });
  try {
    recovery.enterAutoOfflineFallback("classic");
    const button = nodes.get("mc-offline-reconnect-pill");
    assert.equal(button.parentElement, mobile);
    const retry = recovery.attemptOnlineRecovery();
    const label = button.label.textContent;
    compact = false;
    recovery.syncPillHost();
    assert.equal(nodes.get(button.id), button);
    assert.equal(button.parentElement, desktop);
    assert.equal(button.label.textContent, label);
    assert.ok(button.disabled);
    fail(new Error("offline"));
    assert.equal(await retry, false);
    assert.equal(button.disabled, false);
    assert.match(button.label.textContent, /重试/);
    compact = true;
    recovery.syncPillHost();
    assert.equal(button.parentElement, mobile);
    assert.match(button.label.textContent, /重试/);
  } finally {
    recovery.destroy();
  }
});

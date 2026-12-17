import assert from "node:assert/strict";
import test from "node:test";
import { createAndroidBridge, registerNativeDownloadResultHandler } from "../pages/陪伴地图/js/android-bridge-helpers.js";
import { SceneArtGallery } from "../pages/陪伴地图/js/scene-art-gallery.js";
import { triggerPostcardSave } from "../pages/陪伴地图/js/journey-postcard.js";

const png = "data:image/png;base64,YQ==";
function gallery(app) {
  return Object.assign(Object.create(SceneArtGallery.prototype), { app, _lbSrc: "/api/art", _lbName: "甲/城.png" });
}

test("each native download result shows one message and leaves vibration to the host", () => {
  const messages = [];
  let buzz = 0;
  const callback = registerNativeDownloadResultHandler({
    ui: { toast: (message, kind) => messages.push([message, kind]) },
    mobileUx: { bridge: { triggerHaptic: () => buzz++ } },
  }, {});
  for (const [args, success, content] of [
    [[true, "", "saved"], true, /相册/],
    [[true, "", "local"], true, /应用.*尚未确认/],
    [[false, "写入中断", "failed"], false, /^写入中断$/],
    [[false, "", "rejected"], false, /拒绝/],
    [[true, "已保存", "failed"], false, /失败/],
    [[true, "", "processing"], false, /未确认/],
    [[false, "", "saved"], false, /未确认/],
    [[true, "已保存图片"], true, /^已保存图片$/],
    [[{ success: true, status: "local" }], true, /应用/],
    [[{ ok: true, message: "收到" }], true, /^收到$/],
    [[{ error: "无法加载" }], false, /无法加载/],
    [[{}], false, /未确认/],
    [["false"], false, /失败/],
    [["ok"], true, /保存/],
  ]) {
    const previous = messages.length;
    assert.equal(callback(...args), success, JSON.stringify(args));
    assert.equal(messages.length, previous + 1);
    assert.equal(messages.at(-1)[1], success ? "info" : "risk");
    assert.match(messages.at(-1)[0], content);
  }
  assert.equal(buzz, 0);
});

test("a refusal or exception ends the request even when the same bridge is exposed twice", t => {
  t.after(() => { delete globalThis.window; delete globalThis.document; });
  for (const modern of [true, false]) for (const throws of [true, false]) {
    let calls = 0;
    const reject = () => { calls++; if (throws) throw new Error("refused"); return false; };
    globalThis.document = { createElement: reject };
    const win = globalThis.window = {
      CompanionAndroidChannel: modern ? { postMessage: reject } : null,
      CompanionAndroidBridge: { downloadImage: reject, saveOrSharePostcard: reject }
    };
    const notices = [];
    const app = { ui: { toast: (_, kind) => notices.push(kind) }, mobileUx: { bridge: win.McAndroidBridge = createAndroidBridge({}, win) } };
    assert.equal(gallery(app).downloadOriginalArt(), false);
    assert.equal(calls, 1);
    assert.deepEqual(notices, ["risk"]);
    assert.deepEqual(triggerPostcardSave(png, "甲城.png", app), { ok: false, native: true });
    assert.equal(calls, 2);
    assert.equal(app.mobileUx.bridge.saveOrSharePostcard(png), false);
    assert.equal(calls, 3);
  }
});

test("channel acceptance waits for a receipt, browser click confirms dispatch only", t => {
  t.after(() => { delete globalThis.window; delete globalThis.document; });
  const requests = [], notices = [];
  const win = globalThis.window = {
    location: { href: "https://fixture.invalid/map/?embed=android" },
    CompanionAndroidChannel: { postMessage: text => { requests.push(JSON.parse(text)); } },
  };
  const app = { ui: { toast: text => notices.push(text) } };
  app.mobileUx = { bridge: createAndroidBridge(app, win) };
  assert.equal(gallery(app).downloadOriginalArt(), true);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, "https://fixture.invalid/map/api/art");
  assert.equal(requests[0].filename, "甲_城.png");
  assert.deepEqual(notices, []);
  delete win.CompanionAndroidChannel;
  let clicked = 0, removed = 0;
  globalThis.document = { body: { appendChild() {} }, createElement: () => ({
    click() { clicked++; }, remove() { removed++; }
  }) };
  assert.equal(gallery(app).downloadOriginalArt(), true);
  assert.equal(clicked, 1);
  assert.equal(removed, 1);
  assert.deepEqual(notices, ["已发起下载 甲_城.png"]);
});

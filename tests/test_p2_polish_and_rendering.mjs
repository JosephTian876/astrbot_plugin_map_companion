import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const REPO_ROOT = path.resolve(import.meta.dirname, "..");
const PAGE_ROOT = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_ROOT = path.join(PAGE_ROOT, "js");

const importJs = (rel) => import(pathToFileURL(path.join(JS_ROOT, rel)).href);
const importPageJs = (rel) => import(pathToFileURL(path.join(PAGE_ROOT, rel)).href);

function createFakeEl(id = "", tag = "DIV") {
  const classes = new Set();
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const el = {
    id,
    tagName: tag.toUpperCase(),
    hidden: false,
    disabled: false,
    inert: false,
    isConnected: true,
    value: "",
    textContent: "",
    innerHTML: "",
    dataset: {},
    style: {
      _map: new Map(),
      setProperty(k, v) { this._map.set(k, String(v)); this[k] = String(v); },
      removeProperty(k) { this._map.delete(k); delete this[k]; },
      getPropertyValue(k) { return this._map.get(k) || ""; },
    },
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(ev, fn) { if (!listeners.has(ev)) listeners.set(ev, []); listeners.get(ev).push(fn); },
    removeEventListener(ev, fn) { const arr = listeners.get(ev); if (arr) listeners.set(ev, arr.filter((f) => f !== fn)); },
    dispatch(ev, payload = {}) {
      const e = { type: ev, target: el, currentTarget: el, preventDefault() {}, stopPropagation() {}, ...payload };
      for (const fn of [...(listeners.get(ev) || [])]) fn(e);
    },
    focus() { el._focused = (el._focused || 0) + 1; if (globalThis.document) globalThis.document.activeElement = el; },
    select() {},
    getBoundingClientRect: () => ({ left: 20, top: 20, right: 120, bottom: 56, width: 100, height: 36 }),
    contains: (other) => other === el || children.some((c) => c === other || c.contains?.(other)),
    appendChild(child) { child.parentNode = el; children.push(child); return child; },
    prepend(child) { child.parentNode = el; children.unshift(child); },
    insertBefore(child) { child.parentNode = el; children.unshift(child); },
    replaceChild(next, prev) { const idx = children.indexOf(prev); if (idx >= 0) children[idx] = next; next.parentNode = el; },
    remove() { el.isConnected = false; },
    querySelector(sel) {
      if (sel.startsWith("#")) {
        const want = sel.slice(1);
        return children.find((c) => c.id === want) || null;
      }
      if (sel.startsWith(".")) {
        const cls = sel.slice(1).split("[")[0];
        return children.find((c) => c.classList.contains(cls)) || null;
      }
      return null;
    },
    querySelectorAll(sel) {
      if (sel.startsWith(".")) {
        const cls = sel.slice(1).split("[")[0];
        return children.filter((c) => c.classList.contains(cls));
      }
      return [];
    },
    _listeners: listeners,
    _children: children,
  };
  return el;
}

// ============================================================================
// 1. R02-15: Pure Art & Crop Adjust inert + focus return + CSS child pointer block
// ============================================================================
test("R02-15: Pure Art and Crop Adjust set inert/aria-hidden on hidden chrome and restore focus cleanly", async () => {
  const { SceneArtGallery } = await importJs("scene-art-gallery.js");
  const { store } = await importJs("state-store.js");
  const css = fs.readFileSync(path.join(PAGE_ROOT, "styles", "scene-stage.css"), "utf8");
  assert.match(css, /\.mc-scene-stage\.is-pure-art\s+\.mc-scene-topbar\s+\*[\s\S]*?pointer-events:\s*none\s*!important/);

  const stage = createFakeEl("scene-stage");
  const topbar = createFakeEl("topbar"); topbar.classList.add("mc-scene-topbar");
  const dock = createFakeEl("dock"); dock.classList.add("mc-vn-dialogue-dock");
  stage.appendChild(topbar); stage.appendChild(dock);
  const btnPure = createFakeEl("btn-scene-pure-art", "BUTTON");
  const btnExit = createFakeEl("btn-scene-pure-exit", "BUTTON");
  const btnCrop = createFakeEl("btn-scene-crop-adjust", "BUTTON");
  const btnSave = createFakeEl("btn-scene-crop-save", "BUTTON");
  const exitPill = createFakeEl("scene-pure-exit-pill");
  const map = new Map([stage, btnPure, btnExit, btnCrop, btnSave, exitPill].map((e) => [e.id, e]));

  const prevDoc = globalThis.document;
  globalThis.document = {
    documentElement: { dataset: {} },
    activeElement: btnPure,
    getElementById: (id) => map.get(id) || null,
    addEventListener() {},
  };
  const prevState = { ...store.state };
  try {
    store.set({
      scope: "private",
      world: { role_id: "r1", world_id: "w1" },
      resolvedSceneArtSrc: "data:image/png;base64,AA==",
      scene_art: { has_art: true, art_key: "art1", framing: { fit_mode: "cover", focal_x: 50, focal_y: 45, zoom: 1.0 } },
      scene_snapshot: { place_id: "p1", backdrop_url: "data:image/png;base64,AA==" },
    }, "test_r02_15");

    const ctrl = new SceneArtGallery({ ui: { toast() {} } });
    ctrl.syncFromState(store.state);
    assert.equal(topbar.inert, false);
    assert.equal(dock.inert, false);

    // Enter Pure Art -> topbar & dock inert + aria-hidden, focus moves to Exit button
    btnPure.focus();
    ctrl.togglePureArt(true);
    assert.equal(topbar.inert, true);
    assert.equal(topbar.getAttribute("aria-hidden"), "true");
    assert.equal(dock.inert, true);
    assert.equal(dock.getAttribute("aria-hidden"), "true");
    assert.equal(globalThis.document.activeElement, btnExit);

    // Exit Pure Art -> inert cleared, focus returns to entry button
    ctrl.togglePureArt(false);
    assert.equal(topbar.inert, false);
    assert.equal(topbar.getAttribute("aria-hidden"), null);
    assert.equal(dock.inert, false);
    assert.equal(globalThis.document.activeElement, btnPure);

    // Enter Crop Adjust -> dock inert, focus moves to save button; cancel restores focus
    btnCrop.focus();
    ctrl.enterCropAdjust();
    assert.equal(dock.inert, true);
    assert.equal(topbar.inert, false);
    assert.equal(globalThis.document.activeElement, btnSave);
    ctrl.cancelCropAdjust();
    assert.equal(dock.inert, false);
    assert.equal(globalThis.document.activeElement, btnCrop);
  } finally {
    store.set(prevState, "restore");
    globalThis.document = prevDoc;
  }
});

// ============================================================================
// 2. R02-16: Single mood binding, proxy open/close, failure preserves custom draft & stale reply ignored
// ============================================================================
test("R02-16: MoodPopoverController binds once, preserves draft on failure, and ignores stale out-of-order replies", async () => {
  const gallerySrc = fs.readFileSync(path.join(JS_ROOT, "scene-art-gallery.js"), "utf8");
  assert.equal(gallerySrc.includes('for (const id of ["sidebar-mood-badge"'), false, "scene-art-gallery.js must not duplicate mood badge listeners");
  const lazySrc = fs.readFileSync(path.join(JS_ROOT, "lazy-controllers.js"), "utf8");
  assert.match(lazySrc, /app\.moodPopover\s*=\s*\{[\s\S]*?open:/, "app.moodPopover proxy must expose open()");
  assert.match(lazySrc, /app\.moodPopover\s*=\s*\{[\s\S]*?close:/, "app.moodPopover proxy must expose close()");

  const { MoodPopoverController } = await importJs("mood-popover.js");
  const pop = createFakeEl("mc-mood-popover");
  pop.hidden = true;
  const labelInp = createFakeEl("input-custom-mood-label", "INPUT");
  const noteInp = createFakeEl("input-custom-mood-note", "INPUT");
  const submitBtn = createFakeEl("btn-apply-custom-mood", "BUTTON");
  const restoreBtn = createFakeEl("btn-mood-restore-sync", "BUTTON");
  const fb = createFakeEl("mc-mood-feedback"); fb.hidden = true;
  const anchor = createFakeEl("sidebar-mood-badge", "BUTTON");
  for (const c of [labelInp, noteInp, submitBtn, restoreBtn, fb]) pop.appendChild(c);

  const prevDoc = globalThis.document;
  globalThis.document = {
    activeElement: labelInp,
    getElementById: (id) => (id === "mc-mood-popover" ? pop : id === "sidebar-mood-badge" ? anchor : null),
    addEventListener() {},
  };

  let resolvers = [];
  const calls = [];
  const fakeApp = {
    ui: { toast() {} },
    performPresenceAction: (_act, _a, _b, mood, extra) => new Promise((resolve) => {
      calls.push({ mood, extra });
      resolvers.push(resolve);
    }),
  };

  try {
    const ctrl = new MoodPopoverController(fakeApp);
    // Stub render() to preserve our mock inputs while counting re-renders
    let renderCount = 0;
    ctrl.render = () => { renderCount += 1; };

    ctrl.toggle(anchor);
    assert.equal(ctrl.isOpen, true, "First click must open popover");
    ctrl.toggle(anchor);
    assert.equal(ctrl.isOpen, false, "Second click must close popover");
    ctrl.open(anchor);
    assert.equal(ctrl.isOpen, true);

    // Failed custom mood submit preserves input & shows inline feedback without re-rendering over inputs
    labelInp.value = "微醺惬意";
    noteInp.value = "窗外细雨";
    const beforeFailRenders = renderCount;
    const failP = ctrl.applyMood({ mood: "custom", moodLabel: "微醺惬意", moodNote: "窗外细雨", isCustomForm: true });
    resolvers.shift()({ ok: false });
    const failOk = await failP;
    assert.equal(failOk, false);
    assert.equal(renderCount, beforeFailRenders, "Failed submit must NOT re-render/wipe custom inputs");
    assert.equal(labelInp.value, "微醺惬意");
    assert.equal(noteInp.value, "窗外细雨");
    assert.equal(fb.hidden, false);

    // Slow request A superseded by faster request B: stale A resolution is ignored
    const pA = ctrl.applyMood({ mood: "shy", moodLabel: "微赧" });
    const pB = ctrl.applyMood({ mood: "warm", moodLabel: "暖意" });
    const resA = resolvers.shift();
    const resB = resolvers.shift();
    resB({ ok: true });
    assert.equal(await pB, true);
    const rendersAfterB = renderCount;
    resA({ ok: true });
    assert.equal(await pA, false, "Stale mood response must be ignored");
    assert.equal(renderCount, rendersAfterB);

    // Failed restoreLiveMood stays open and re-enables button
    const rFailP = ctrl.restoreLiveMood();
    assert.equal(restoreBtn.disabled, true);
    resolvers.shift()({ ok: false });
    assert.equal(await rFailP, false);
    assert.equal(ctrl.isOpen, true);
    assert.equal(restoreBtn.disabled, false);

    // Successful restoreLiveMood closes popover and restores focus to anchor
    const rOkP = ctrl.restoreLiveMood();
    resolvers.shift()({ ok: true });
    assert.equal(await rOkP, true);
    assert.equal(ctrl.isOpen, false);
    assert.equal(globalThis.document.activeElement, anchor);
  } finally {
    globalThis.document = prevDoc;
  }
});

// ============================================================================
// 3. R02-17: AI World Builder real-city confirmation, bootstrap short-circuit & retry-only-read
// ============================================================================
test("R02-17: submitAiWorldBuilder guards unmatched city, deduplicates in-flight, and retries only bootstrap on post-create failure", async () => {
  const { submitAiWorldBuilder } = await importJs("world-transfer.js");
  const toasts = [];
  let closed = 0;
  let applied = [];
  const fakeApp = {
    ui: {
      toast: (msg, tone) => toasts.push({ msg, tone }),
      closeModal: () => { closed += 1; },
    },
  };
  const fakeStore = {
    state: { scope: "private", world: { role_id: "r1", world_id: "w_old" } },
    applyBootstrap: (b) => applied.push(b),
  };
  const btn = createFakeEl("btn-submit-ai-builder", "BUTTON");

  // Case 1: Unmatched real city does NOT silently create hand-drawn world
  let createCalls = 0, bootCalls = 0;
  const rUnmatched = await submitAiWorldBuilder(fakeApp, {
    store: fakeStore,
    buttonEl: btn,
    prompt: "在不存在的星云岛建家",
    mode: "real",
    theme_id: "dawn",
    apiClient: {
      buildWorldFromPrompt: async () => {
        createCalls += 1;
        return { city_matched: false, needs_confirmation: true, suggestions: ["京都", "青岛"] };
      },
      bootstrap: async () => { bootCalls += 1; return {}; },
    },
  });
  assert.equal(rUnmatched.reason, "city_unmatched");
  assert.equal(closed, 0);
  assert.equal(bootCalls, 0);

  // Case 2: World created -> bootstrap fails -> retry calls ONLY bootstrap (0 duplicate creations!)
  createCalls = 0; bootCalls = 0;
  let failBootOnce = true;
  const apiRetry = {
    buildWorldFromPrompt: async () => {
      createCalls += 1;
      return { world: { world_id: "w_new_1", name: "京都鸭川" }, summary: "已建京都" };
    },
    bootstrap: async (q) => {
      bootCalls += 1;
      if (failBootOnce) { failBootOnce = false; throw new Error("timeout"); }
      return { world: { world_id: q.world_id, name: "京都鸭川" } };
    },
  };
  const firstTry = await submitAiWorldBuilder(fakeApp, {
    store: fakeStore, buttonEl: btn, prompt: "京都鸭川边", mode: "real", theme_id: "dawn", apiClient: apiRetry,
  });
  assert.equal(firstTry.reason, "bootstrap_failed");
  assert.equal(createCalls, 1);
  assert.equal(bootCalls, 1);
  assert.equal(btn.textContent, "重新载入新世界");

  const secondTry = await submitAiWorldBuilder(fakeApp, {
    store: fakeStore, buttonEl: btn, prompt: "京都鸭川边", mode: "real", theme_id: "dawn", apiClient: apiRetry,
  });
  assert.equal(secondTry.ok, true);
  assert.equal(createCalls, 1, "Retry after post-create bootstrap failure must NOT create a duplicate world");
  assert.equal(bootCalls, 2);
  assert.equal(applied.at(-1).world.world_id, "w_new_1");

  // Case 3: Inline res.bootstrap short-circuits redundant bootstrap request
  createCalls = 0; bootCalls = 0;
  const directRes = await submitAiWorldBuilder(fakeApp, {
    store: fakeStore, buttonEl: btn, prompt: "苏黎世旧城", mode: "real", theme_id: "dawn",
    apiClient: {
      buildWorldFromPrompt: async () => {
        createCalls += 1;
        return { world: { world_id: "w_direct", name: "苏黎世" }, bootstrap: { world: { world_id: "w_direct", name: "苏黎世" } } };
      },
      bootstrap: async () => { bootCalls += 1; return {}; },
    },
  });
  assert.equal(directRes.ok, true);
  assert.equal(bootCalls, 0, "Inline res.bootstrap must avoid redundant bootstrap fetch");
});

// ============================================================================
// 4. R02-19: Single SVG transform, unmirrored monogram, truncated room label & ribbon sync
// ============================================================================
test("R02-19: Monogram stays outside facing flip, long room name truncates with fullLabel, ribbon updates in-place, and reduced-motion jumps", async () => {
  const { buildLiveActorsMarkup, runCompanionWalkAnimation } = await importJs("indoor-avatar-motion.js");
  const { computeSmartRoomLabelPosition } = await importJs("indoor-studio-editor.js");
  const { renderStorybookRoomLabel, syncStorybookRoomRibbonStates } = await importJs("indoor-wall-layer.js");
  const rendererSrc = fs.readFileSync(path.join(JS_ROOT, "indoor-svg-renderer.js"), "utf8");
  assert.equal(rendererSrc.includes("existingRoleEl.style.transform = `translate"), false, "Must never set conflicting CSS style.transform on SVG avatar");

  // Monogram text is rendered OUTSIDE #mc-indoor-role-facing so scale(-1,1) never mirrors it
  const { roleAvatarHtml } = buildLiveActorsMarkup({
    roleOnThisFloor: true, coPresent: false, calibrating: false, isSleeping: false,
    state: { scope: "private" }, startPos: { x: 100, y: 80 }, userAnchor: { x: 130, y: 80 },
    roleRoom: { room_id: "r1" }, roleName: "林夏", avatarSrc: "", userAvatarSrc: "", userAvatarMode: "auto_qq",
    lite: false, reducedMotion: false,
  });
  const facingEnd = roleAvatarHtml.indexOf("</g>", roleAvatarHtml.indexOf('id="mc-indoor-role-facing"'));
  const monoPos = roleAvatarHtml.indexOf("mc-indoor-role-monogram");
  assert.ok(facingEnd > 0 && monoPos > facingEnd, "Monogram text must be outside #mc-indoor-role-facing group");

  // Long room name inside narrow room truncates to fit width while preserving fullLabel & <title>
  const narrowRoom = { room_id: "r_long", name: "超长名称阳光露台书房阅览休息区", kind: "study", x: 10, y: 10, w: 96, h: 90, doors: [] };
  const lbl = computeSmartRoomLabelPosition(narrowRoom);
  assert.equal(lbl.fullLabel, "超长名称阳光露台书房阅览休息区");
  assert.ok(lbl.label.endsWith("…") && lbl.label.length < lbl.fullLabel.length, `Expected truncated label, got ${lbl.label}`);
  const ribbonSvg = renderStorybookRoomLabel(narrowRoom, lbl, { isInspected: false, isRoleHere: false });
  assert.ok(ribbonSvg.includes('data-room-id="r_long"'));
  assert.ok(ribbonSvg.includes(`<title>${lbl.fullLabel}</title>`));

  // Ribbon in-place highlight sync
  const fakeSvg = createFakeEl("svg");
  const p1 = createFakeEl("p1"); p1.classList.add("mc-room-label-pill"); p1.setAttribute("data-room-id", "r1");
  const bg1 = createFakeEl("bg1"); bg1.classList.add("mc-fp-ribbon-bg"); p1.appendChild(bg1);
  const p2 = createFakeEl("p2"); p2.classList.add("mc-room-label-pill"); p2.setAttribute("data-room-id", "r2");
  const bg2 = createFakeEl("bg2"); bg2.classList.add("mc-fp-ribbon-bg"); p2.appendChild(bg2);
  fakeSvg.appendChild(p1); fakeSvg.appendChild(p2);
  syncStorybookRoomRibbonStates(fakeSvg, "r2", "r1");
  assert.equal(p1.classList.contains("is-selected"), true);
  assert.equal(bg1.getAttribute("stroke"), "var(--mc-accent)");
  assert.equal(p2.classList.contains("is-role-here"), true);
  assert.equal(bg2.getAttribute("stroke"), "var(--mc-ok)");

  // Reduced motion walk jumps immediately to destination without rAF
  const walkSvg = createFakeEl("walkSvg");
  const avatar = createFakeEl("mc-indoor-role-avatar");
  const coLine = createFakeEl("mc-indoor-copresent-line");
  walkSvg.appendChild(avatar); walkSvg.appendChild(coLine);
  let arrived = false;
  const fakeRenderer = { getSvgElement: () => walkSvg, _lastRolePos: null };
  runCompanionWalkAnimation(fakeRenderer, [{ x: 10, y: 20 }, { x: 240, y: 180 }], {
    reducedMotion: true,
    onArrive: () => { arrived = true; },
  });
  assert.equal(arrived, true);
  assert.equal(avatar.getAttribute("transform"), "translate(240.0, 180.0)");
  assert.equal(coLine.getAttribute("x1"), "240.0");
});

// ============================================================================
// 5. R03-16: celestial-starfield WebGL2 -> 2D fallback on context restore does not throw TypeError
// ============================================================================
test("R03-16: celestial-starfield downgrades cleanly to fresh 2D canvas without throwing on const assignment", async () => {
  const { attachCelestialStarfield } = await importJs("celestial-starfield.js");
  let webglShouldFail = false;
  const makeMock2d = () => ({ setTransform() {}, clearRect() {}, fillRect() {}, beginPath() {}, arc() {}, fill() {}, globalAlpha: 1, fillStyle: "" });
  const makeMockGl2 = () => ({
    VERTEX_SHADER: 35633, FRAGMENT_SHADER: 35632, COMPILE_STATUS: 35713, LINK_STATUS: 35714,
    ARRAY_BUFFER: 34962, STATIC_DRAW: 35044, FLOAT: 5126, POINTS: 0, COLOR_BUFFER_BIT: 16384,
    BLEND: 3042, ONE: 1, ONE_MINUS_SRC_ALPHA: 771,
    createShader: () => ({}), shaderSource() {}, compileShader() {}, getShaderParameter: () => true, deleteShader() {},
    createProgram: () => ({}), attachShader() {}, linkProgram() {}, getProgramParameter: () => true, deleteProgram() {},
    createBuffer: () => ({}), bindBuffer() {}, bufferData() {}, deleteBuffer() {},
    createVertexArray: () => ({}), bindVertexArray() {}, deleteVertexArray() {},
    getAttribLocation: () => 0, getUniformLocation: () => ({}), enableVertexAttribArray() {}, vertexAttribPointer() {},
    viewport() {}, clearColor() {}, clear() {}, enable() {}, blendFuncSeparate() {}, useProgram() {},
    uniform3f() {}, uniform1f() {}, uniform2f() {}, drawArrays() {}, getExtension: () => null,
  });

  const makeCanvas = () => {
    const c = createFakeEl("", "CANVAS");
    c.width = 0; c.height = 0;
    let lockedWebGl = false;
    c.getContext = (type) => {
      if (type === "webgl2") {
        if (webglShouldFail) return null;
        lockedWebGl = true;
        return makeMockGl2();
      }
      if (type === "2d") return lockedWebGl ? null : makeMock2d();
      return null;
    };
    return c;
  };

  const layer = createFakeEl("map-layer-world");
  layer.clientWidth = 800; layer.clientHeight = 600;
  const prevDoc = globalThis.document;
  globalThis.document = {
    createElement: (tag) => (tag === "canvas" ? makeCanvas() : createFakeEl("", tag)),
  };
  try {
    const sf = attachCelestialStarfield(layer);
    assert.equal(sf.getRenderBackend(), "webgl2");
    sf.setActive(true);
    const firstCanvas = layer._children[0];
    webglShouldFail = true;
    // Simulate context lost & failed WebGL2 restore -> must swap to fresh 2D canvas without throwing!
    firstCanvas.dispatch("webglcontextlost");
    firstCanvas.dispatch("webglcontextrestored");
    assert.equal(sf.getRenderBackend(), "2d", "Must cleanly fall back to fresh 2D canvas when WebGL2 cannot restore");
    assert.equal(layer._children.length, 1, "Must replace canvas in-place without leaking extra canvas nodes");
    sf.destroy();
  } finally {
    globalThis.document = prevDoc;
  }
});

// ============================================================================
// 6. R03-17: Atmosphere & Terminator lazy fallback mesh, primary-failure resilience, and solar state preservation
// ============================================================================
test("R03-17: Atmosphere & Terminator isolate primary vs fallback paths and preserve subsolar coords when omitted", async () => {
  const atmoMod = await importJs("map-globe-atmosphere-gl.js");
  const termMod = await importJs("map-globe-terminator-gl.js");

  const makeGl = ({ failProgramCalls = new Set() } = {}) => {
    let progIdx = 0;
    let deletedBufs = 0, deletedProgs = 0, indexUploads = 0;
    return {
      get deletedBufs() { return deletedBufs; },
      get deletedProgs() { return deletedProgs; },
      get indexUploads() { return indexUploads; },
      gl: {
        VERTEX_SHADER: 35633, FRAGMENT_SHADER: 35632, COMPILE_STATUS: 35713, LINK_STATUS: 35714,
        ARRAY_BUFFER: 34962, ELEMENT_ARRAY_BUFFER: 34963, STATIC_DRAW: 35044, FLOAT: 5126,
        BLEND: 3042, DEPTH_TEST: 2929, CULL_FACE: 2884, TRIANGLES: 4, UNSIGNED_SHORT: 5123,
        ONE: 1, ONE_MINUS_SRC_ALPHA: 771,
        createShader: () => ({}), shaderSource() {}, compileShader() {},
        getShaderParameter: () => true, getShaderInfoLog: () => "err", deleteShader() {},
        createProgram: () => ({ id: ++progIdx }), attachShader() {}, linkProgram() {},
        getProgramParameter: (p) => !failProgramCalls.has(p.id), getProgramInfoLog: () => "link fail",
        deleteProgram() { deletedProgs += 1; },
        createBuffer: () => ({}), bindBuffer() {},
        bufferData(target) { if (target === 34963) indexUploads += 1; },
        deleteBuffer() { deletedBufs += 1; },
        getAttribLocation: () => 0, getUniformLocation: () => ({}),
        useProgram() {}, uniformMatrix4fv() {}, uniform4fv() {}, uniform3f() {}, uniform1f() {},
        bindVertexArray() {}, enableVertexAttribArray() {}, disableVertexAttribArray() {},
        vertexAttribPointer() {}, enable() {}, disable() {}, blendFuncSeparate() {},
        drawArrays() {}, drawElements() {},
      },
    };
  };

  // Primary rayProg fails -> falls back to mesh cleanly and stays ready!
  const g1 = makeGl({ failProgramCalls: new Set([1]) });
  const a1 = atmoMod.createGlobeAtmosphereLayer("atmo_fb");
  a1.onAdd({ getZoom: () => 2, triggerRepaint() {} }, g1.gl);
  assert.equal(a1.isReady(), true, "Atmosphere must fall back cleanly when ray program fails");
  assert.equal(g1.indexUploads, 1);

  // Fallback fails while primary succeeds -> primary stays ready and never allocates mesh
  const g2 = makeGl({ failProgramCalls: new Set([2]) });
  const t2 = termMod.createSphericalTerminatorLayer("term_ok");
  t2.onAdd({ getZoom: () => 2, triggerRepaint() {} }, g2.gl);
  assert.equal(t2.isReady(), true);
  assert.equal(g2.indexUploads, 0);

  // Omitting subsolarLat/Lng preserves prior solar position
  assert.equal(t2.updateSolar({ subsolarLat: 23.4, subsolarLng: -45.0, visible: true }), true);
  assert.equal(t2.updateSolar({ visible: false }), true);
  assert.equal(t2.updateSolar({ visible: false }), false, "Preserved subsolar coords must not jump to (0,0) and re-dirty");
});

// ============================================================================
// 7. R03-18: Graticule missing bounds guard, <2000 vertex cap, sprite cleanup & pole direction cue
// ============================================================================
test("R03-18: Graticule pauses on missing high-zoom bounds, stays <2000 vertices, cleans up sprites, and marks pole direction", async () => {
  const gratMod = await importJs("map-graticule-ge.js");

  // Pole direction labels at +/-85° indicate direction rather than claiming 90° at 85°
  const globalData = gratMod.buildDynamicGraticuleData({ zoom: 1.8, center: { lat: 75, lng: 10 } });
  const northPoleLbl = globalData.labels.features.find((f) => f.properties.deg === 90);
  assert.ok(northPoleLbl && northPoleLbl.properties.label.includes("↑"), `Expected directional pole label, got ${northPoleLbl?.properties?.label}`);

  // Split antimeridian high-zoom stays strictly < 2000 vertices
  const denseSplit = gratMod.buildDynamicGraticuleData({
    zoom: 13.5, center: { lat: 23.4, lng: 179.9 }, bounds: { west: 178.5, east: -178.5, south: 22.0, north: 24.8 },
  });
  assert.ok(denseSplit.vertexCount < 2000, `Dense split span vertexCount=${denseSplit.vertexCount} must stay < 2000`);

  // Missing bounds at z=13 never falls back to global 0.05° grid; sprite images released on detach
  const sources = new Map(), layers = new Map(), images = new Set(), removed = [];
  let boundsVal = null;
  const fakeMap = {
    getZoom: () => 13.0,
    getCenter: () => ({ lat: 35.68, lng: 139.76 }),
    getBounds: () => boundsVal,
    getStyle: () => ({ glyphs: "mcbridge://offline-glyphs/{fontstack}/{range}.pbf" }),
    getSource: (id) => sources.get(id),
    addSource: (id, cfg) => sources.set(id, { ...cfg, setData(d) { this.data = d; } }),
    getLayer: (id) => layers.get(id),
    addLayer: (cfg) => layers.set(cfg.id, cfg),
    setLayoutProperty() {}, setPaintProperty() {}, on() {}, off() {},
    hasImage: (id) => images.has(id),
    addImage: (id) => images.add(id),
    removeImage: (id) => { images.delete(id); removed.push(id); },
  };
  const prevDoc = globalThis.document;
  globalThis.document = {
    createElement: () => ({
      width: 0, height: 0,
      getContext: () => ({ font: "", measureText: () => ({ width: 40 }), strokeText() {}, fillText() {}, getImageData: () => ({ data: new Uint8ClampedArray(16) }) }),
    }),
  };
  try {
    gratMod.syncGraticuleOverlayLayers(fakeMap, true);
    assert.equal(sources.get("mc-graticule-lines").data.features.length, 0, "Missing bounds at z=13 must pause instead of emitting global 0.05° grid");

    // Once valid bounds appear, sprites mount; detach removes owned sprites
    boundsVal = { getWest: () => 139.6, getEast: () => 139.9, getSouth: () => 35.5, getNorth: () => 35.8 };
    gratMod.syncGraticuleOverlayLayers(fakeMap, true);
    assert.ok(images.size > 0, "Offline sprite labels should hydrate once bounds are valid");
    gratMod.detachGraticuleOverlay(fakeMap);
    assert.equal(images.size, 0, "detachGraticuleOverlay must remove owned sprite images");
    assert.ok(removed.length > 0);
  } finally {
    globalThis.document = prevDoc;
  }
});

// ============================================================================
// 8. R14-19: Postcard updates weather/status in-place & CoCreate try-on survives live polls
// ============================================================================
test("R14-19: CoCreate theme overlay stays protected during store live ticks and restores latest confirmed theme on clear", async () => {
  const { applySafeThemeOverlay, clearSafeThemeOverlay } = await importJs("cocreate-studio.js");
  const { store } = await importJs("state-store.js");
  const vnSrc = fs.readFileSync(path.join(JS_ROOT, "vn-scene-stage.js"), "utf8");
  assert.ok(vnSrc.includes("stampEl.textContent !== stampText"), "vn-scene-stage must patch postcard stamp/place/quote in-place");

  const rootEl = createFakeEl("html", "HTML");
  rootEl.dataset.theme = "dawn";
  const prevDoc = globalThis.document;
  globalThis.document = { documentElement: rootEl };
  const prevState = { ...store.state };
  try {
    store.set({ config: { ...store.state.config, ui_theme_configured: "dawn", ui_theme: "dawn" } }, "init_r14_19");
    assert.equal(rootEl.dataset.theme, "dawn");

    const applied = applySafeThemeOverlay({ base_theme: "night", tokens: { "--mc-accent": "#c084fc" } }, rootEl);
    assert.ok(applied >= 1);
    assert.equal(rootEl.dataset.theme, "night");
    assert.equal(rootEl.dataset.mcOverlayActive, "true");

    // Ordinary live poll / presence tick must NOT stomp active try-on base_theme
    store.set({ presence: { activity: "散步中" } }, "presence_tick");
    assert.equal(rootEl.dataset.theme, "night", "Live tick must not clobber CoCreate try-on base theme");

    // Background formal theme update records latest baseline without stomping try-on
    store.set({ config: { ...store.state.config, ui_theme_configured: "dusk", ui_theme: "dusk" } }, "formal_theme_change");
    assert.equal(rootEl.dataset.theme, "night");
    assert.equal(rootEl.dataset.mcPreOverlayTheme, "dusk");

    // Canceling try-on restores latest confirmed formal theme ("dusk")
    clearSafeThemeOverlay(rootEl);
    assert.equal(rootEl.dataset.theme, "dusk");
    assert.equal(rootEl.dataset.mcOverlayActive, undefined);
  } finally {
    clearSafeThemeOverlay(rootEl);
    store.set(prevState, "restore");
    globalThis.document = prevDoc;
  }
});

// ============================================================================
// 9. R16-17: Tier-0 HD pack lazy load, versioned invalidation, line-only coastline preserves land polygons
// ============================================================================
test("R16-17: MapTier0Canvas avoids online boot prefetch, preserves base land polygons on coastline-only pack, and invalidates on version change", async () => {
  const { MapTier0Canvas } = await importJs("map-tier0-canvas.js");
  const { OfflinePacksUiController } = await importPageJs("offline-packs-ui.js");

  const canvas = createFakeEl("tier0-canvas", "CANVAS");
  const drawOps = [];
  canvas.getContext = () => ({
    save() {}, restore() {}, clearRect() {}, beginPath() {}, arc() {}, clip() {}, moveTo() {}, lineTo() {}, closePath() {},
    fill() { drawOps.push("fill"); }, stroke() { drawOps.push("stroke"); },
    createRadialGradient: () => ({ addColorStop() {} }), createLinearGradient: () => ({ addColorStop() {} }),
    setTransform() {}, fillText() {}, measureText: () => ({ width: 20 }), fillRect() {},
  });

  const fetchedUrls = [];
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    fetchedUrls.push(String(url));
    if (String(url).includes("coastline")) {
      return { ok: true, json: async () => ({ type: "FeatureCollection", features: [{ type: "Feature", geometry: { type: "LineString", coordinates: [[0, 0], [10, 10]] } }] }) };
    }
    return { ok: true, json: async () => ({ type: "FeatureCollection", features: [] }) };
  };

  try {
    const t0 = new MapTier0Canvas(canvas, {});
    const baseGeo = {
      features: [{ type: "Feature", geometry: { type: "Polygon", coordinates: [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]] } }],
      hd_pack: {
        installed: true,
        pack_id: "pack_offline_geo_hd_v1",
        content_version: "v2",
        layers: { coastline: { url: "/api/hd/coastline.geojson" } },
      },
    };
    // Online boot (Tier-0 inactive): ZERO HD geometry prefetch!
    t0.setGeoData(baseGeo);
    assert.equal(fetchedUrls.length, 0, "Online boot must NOT eagerly prefetch Tier-0 HD geo pack");

    // Text tier: still ZERO fetch even if _maybeLoadHdGeoPack called
    t0.setRenderTier("text");
    t0._active = true;
    await t0._maybeLoadHdGeoPack(baseGeo.hd_pack);
    assert.equal(fetchedUrls.length, 0, "Text tier must NOT fetch HD geo layers");

    // Active non-text Tier-0 loads coastline with version query without clobbering land polygons
    t0.setRenderTier("full");
    await t0._maybeLoadHdGeoPack(baseGeo.hd_pack);
    assert.equal(fetchedUrls.length, 1);
    assert.ok(fetchedUrls[0].includes("v=v2"), `Expected versioned URL query, got ${fetchedUrls[0]}`);
    assert.equal(t0._hdLayers.countries, null, "Line-only coastline must NOT replace polygon countries layer");
    assert.equal(t0._hdLayers.coastline.length, 1);
    assert.equal(t0.geoData.features.length, 1, "Base 110m land polygon fallback must remain intact");

    // Version upgrade invalidates cache and fetches v3
    await t0._maybeLoadHdGeoPack({ ...baseGeo.hd_pack, content_version: "v3" });
    assert.equal(fetchedUrls.length, 2);
    assert.ok(fetchedUrls[1].includes("v=v3"));

    // Uninstall clears HD layers cleanly
    t0.setGeoData({ ...baseGeo, hd_pack: { installed: false } });
    assert.equal(t0._hdLayers.coastline, null);
    assert.equal(t0._hdLoadedPackId, "");

    // Honest previewOfflineGlobe toast when falling back to 2D Tier-0
    const toasts = [];
    const ctrl = new OfflinePacksUiController({
      switchView() {},
      isTextRenderTier: () => false,
      ui: { closeModal() {}, toast: (m, t) => toasts.push({ m, t }) },
      mapEngine: {
        renderTier: "full",
        activeTier: "tier0_offline",
        _offlineGlobeActive: false,
        _activateTier0Canvas() { this.activeTier = "tier0_offline"; this._offlineGlobeActive = false; },
      },
    }, createFakeEl("offline-sec"));
    await ctrl.previewOfflineGlobe();
    assert.ok(toasts.some((x) => x.m.includes("2D") || x.t === "warn"), `Expected honest 2D fallback toast, got ${JSON.stringify(toasts)}`);
  } finally {
    globalThis.fetch = prevFetch;
  }
});

// ============================================================================
// 10. Mobile & Android WebView #map-place-popover visibility fix (board #25)
// ============================================================================
test("Mobile & Android #map-place-popover stays hidden when closed but renders with >=44px touch targets when .is-open", () => {
  const mobileCss = fs.readFileSync(path.join(PAGE_ROOT, "css", "mobile-responsive.css"), "utf8");
  assert.equal(mobileCss.includes("#view-map .mc-place-popover,"), false, "Must not unconditionally hide open .mc-place-popover on mobile/Android");
  assert.ok(mobileCss.includes("#view-map .mc-place-popover:not(.is-open)"), "Closed .mc-place-popover remains hidden on mobile/Android");
  assert.ok(mobileCss.includes(':root[data-embed="android"] body:not(.mc-replay-active) #view-map .mc-place-popover.is-open'));
  assert.match(mobileCss, /#view-map \.mc-place-popover\.is-open \.mc-action-row \.mc-btn[\s\S]*?min-height:\s*44px/);
});

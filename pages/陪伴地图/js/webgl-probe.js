/**
 * 陪伴地图 · 单次缓存 WebGL 能力探针 (webgl-probe.js)
 * ----------------------------------------------------------------------------
 * 彻底消除重复 `canvas.getContext("webgl2")` 导致的 Chromium/Android WebView
 * 上下文配额耗尽（kMaxActiveContexts 8–16）与 FIFO 驱逐 live 3D 地球画布问题：
 * - 页面生命周期内最多创建 1 个 1×1 临时画布并探测一次；
 * - 探测完毕立即调用 `WEBGL_lose_context.loseContext()` 并归零 `canvas.width = canvas.height = 0`；
 * - 统一供 `mobile-ux-controller`、`map-tile-transport`、`offline-packs-ui`、
 *   `render-tier-manager` 与 `performance-tuner-page` 复用。
 */

const SOFTWARE_GPU_RE =
  /(swiftshader|llvmpipe|softpipe|lavapipe|microsoft basic render|software rasterizer|mesa offscreen|angle.*swiftshader)/i;

const NO_WEBGL_RESULT = Object.freeze({
  webgl: false,
  webgl2: false,
  softwareGpu: false,
  renderer: "",
  vendor: "",
});

let _cachedProbe = null;
let _cachedDoc = null;

/**
 * 探测当前文档的 WebGL / WebGL2 支持并按文档生命周期缓存。
 * 支持 `window.__MC_SIMULATE_NO_WEBGL__` 测试开关（零画布创建）。
 */
export function probeWebGLSupportCached({
  win = typeof window !== "undefined" ? window : null,
  doc = null,
} = {}) {
  const targetWin = win || (typeof window !== "undefined" ? window : null);
  if (targetWin?.__MC_SIMULATE_NO_WEBGL__) {
    return NO_WEBGL_RESULT;
  }

  const targetDoc =
    doc ||
    targetWin?.document ||
    (typeof document !== "undefined" ? document : null);

  if (!targetDoc || typeof targetDoc.createElement !== "function") {
    return NO_WEBGL_RESULT;
  }

  if (_cachedProbe !== null && _cachedDoc === targetDoc) {
    return _cachedProbe;
  }

  let webgl = false;
  let webgl2 = false;
  let renderer = "";
  let vendor = "";
  let softwareGpu = false;

  let canvas = null;
  let gl = null;
  try {
    canvas = targetDoc.createElement("canvas");
    if (canvas) {
      try {
        canvas.width = 1;
        canvas.height = 1;
      } catch (_) {}
      const gl2 = canvas.getContext?.("webgl2") || null;
      gl =
        gl2 ||
        canvas.getContext?.("webgl") ||
        canvas.getContext?.("experimental-webgl") ||
        null;
      webgl2 = Boolean(gl2);
      webgl = Boolean(gl);
      if (gl) {
        try {
          const dbg = gl.getExtension?.("WEBGL_debug_renderer_info");
          if (dbg) {
            renderer = String(gl.getParameter?.(dbg.UNMASKED_RENDERER_WEBGL) || "");
            vendor = String(gl.getParameter?.(dbg.UNMASKED_VENDOR_WEBGL) || "");
          } else {
            renderer = String(gl.getParameter?.(gl.RENDERER) || "");
            vendor = String(gl.getParameter?.(gl.VENDOR) || "");
          }
        } catch (_) {}
        softwareGpu = SOFTWARE_GPU_RE.test(renderer);
        try {
          gl.getExtension?.("WEBGL_lose_context")?.loseContext?.();
        } catch (_) {}
      }
    }
  } catch (_) {
    webgl = false;
    webgl2 = false;
  } finally {
    if (canvas) {
      try {
        canvas.width = 0;
        canvas.height = 0;
      } catch (_) {}
    }
  }

  const result = Object.freeze({
    webgl,
    webgl2,
    softwareGpu,
    renderer,
    vendor,
  });
  _cachedDoc = targetDoc;
  _cachedProbe = result;
  return result;
}

/**
 * 仅供单测重置页面级 WebGL 探针缓存。
 */
export function resetWebGLProbeCacheForTests() {
  _cachedProbe = null;
  _cachedDoc = null;
}

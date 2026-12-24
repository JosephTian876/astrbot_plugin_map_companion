/**
 * 陪伴地图 · 动态分块加载失败自愈与暖纸降级卡 (lazy-chunk-recovery.js)
 * ----------------------------------------------------------------------------
 * 当旧版缓存入口请求已被重建清理的 content-hash 分块（HTTP 404/401 / import() 失败）时：
 * 1) 60 秒冷却期内最多触发 1 次带 _cb= nonce 的防循环刷新；
 * 2) 若刷新后仍失败（或处于冷却期），立即激活目标视图并渲染暖纸重试卡，
 *    绝不留下空白淡绿屏、错误视图滞留或孤立悬浮的「昨夜梦境」卡。
 */

import { safeStorageGet, safeStorageSet } from "./state-store.js";

export const CHUNK_RELOAD_GUARD_KEY = "mc_chunk_reload_ts";
export const CHUNK_RELOAD_COOLDOWN_MS = 60_000;

const CHUNK_ERR_RE =
  /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module|ChunkLoadError|Loading chunk|MIME type|text\/html|application\/json|\b(?:404|401)\b/i;

export function isDynamicChunkLoadError(err) {
  if (!err) return false;
  if (err?.name === "ChunkLoadError") return true;
  const msg = String(err?.message || err || "");
  if (CHUNK_ERR_RE.test(msg)) return true;
  if (err instanceof TypeError && /fetch|import|module|load|script/i.test(msg)) return true;
  return false;
}

export function buildCacheBustedReloadUrl(href, nowMs = Date.now()) {
  try {
    const u = new URL(String(href || ""));
    u.searchParams.set("_cb", String(Math.floor(nowMs)));
    return u.toString();
  } catch (_) {
    const clean = String(href || "");
    const sep = clean.includes("?") ? "&" : "?";
    return `${clean}${sep}_cb=${Math.floor(nowMs)}`;
  }
}

function readLastReloadTs(win, storage = null) {
  let ts = 0;
  try {
    const raw = storage ? storage.getItem?.(CHUNK_RELOAD_GUARD_KEY) : safeStorageGet(CHUNK_RELOAD_GUARD_KEY);
    if (raw) ts = Math.max(ts, Number(raw) || 0);
  } catch (_) {}
  try {
    const sp = new URLSearchParams(win?.location?.search || "");
    const cb = Number(sp.get("_cb") || 0);
    if (Number.isFinite(cb) && cb > 0) ts = Math.max(ts, cb);
  } catch (_) {}
  return ts;
}

function writeLastReloadTs(nowMs, storage = null) {
  try {
    const val = String(Math.floor(nowMs));
    if (storage) storage.setItem?.(CHUNK_RELOAD_GUARD_KEY, val);
    else safeStorageSet(CHUNK_RELOAD_GUARD_KEY, val);
  } catch (_) {}
}

export function triggerGuardedChunkReload({ win = typeof window !== "undefined" ? window : null, storage = null, nowMs = Date.now(), force = false } = {}) {
  if (!win?.location) return false;
  const lastTs = readLastReloadTs(win, storage);
  if (!force && lastTs > 0 && nowMs - lastTs < CHUNK_RELOAD_COOLDOWN_MS) {
    return false;
  }
  writeLastReloadTs(nowMs, storage);
  const nextUrl = buildCacheBustedReloadUrl(win.location.href || "", nowMs);
  if (typeof win.location.replace === "function") {
    win.location.replace(nextUrl);
  } else if (typeof win.location.reload === "function") {
    win.location.reload();
  }
  return true;
}

const VIEW_LABELS = Object.freeze({
  scene: "此刻场景",
  indoor: "室内空间",
  custom: "手绘地图",
  workshop: "世界与家装工坊",
  modal: "功能窗口",
});

function activateTargetView(viewName, doc) {
  if (!doc) return;
  const viewKey = viewName === "scene" || viewName === "indoor" ? viewName : viewName === "custom" ? "map" : "";
  if (viewKey) {
    for (const k of ["map", "scene", "indoor"]) {
      const el = doc.getElementById?.(`view-${k}`);
      el?.classList?.toggle?.("is-active", k === viewKey);
    }
    const sheet = doc.getElementById?.("mobile-sheet");
    sheet?.classList?.toggle?.("is-hidden", viewKey !== "map");
  }
  if (viewName === "indoor") {
    const dream = doc.getElementById?.("indoor-last-dream-card");
    if (dream) dream.hidden = true;
  }
  if (viewName === "workshop") {
    const drawer = doc.getElementById?.("workshop-drawer");
    if (drawer) {
      drawer.inert = false;
      drawer.setAttribute?.("aria-hidden", "false");
      drawer.classList?.add?.("is-open");
    }
  }
}

function resolveFallbackHost(viewName, doc) {
  if (!doc?.getElementById) return null;
  if (viewName === "scene") return doc.getElementById("view-scene");
  if (viewName === "indoor") return doc.getElementById("indoor-renderer-root") || doc.getElementById("view-indoor");
  if (viewName === "custom") return doc.getElementById("map-layer-custom");
  if (viewName === "workshop") return doc.getElementById("workshop-drawer");
  return null;
}

export function renderChunkRetryCard(hostEl, { viewName = "scene", onReload = null, onBack = null, doc = typeof document !== "undefined" ? document : null } = {}) {
  if (!hostEl || !doc?.createElement) return null;
  const existing = hostEl.querySelector?.("[data-chunk-retry]");
  if (existing) existing.remove?.();

  const wrap = doc.createElement("div");
  wrap.className = "mc-chunk-retry-wrap";
  wrap.dataset.chunkRetry = viewName;
  wrap.setAttribute("role", "alert");

  const label = VIEW_LABELS[viewName] || "当前视图";
  const backLabel = viewName === "workshop" ? "关闭工坊" : "返回地图";

  wrap.innerHTML = `
    <section class="mc-chunk-retry-card">
      <div class="mc-chunk-retry-kicker">${label} · 资源同步提示</div>
      <h3 class="mc-chunk-retry-title">页面资源已更新，点此刷新加载</h3>
      <p class="mc-chunk-retry-desc">检测到前端资源版本发生变化或网络暂时波动，刷新后即可加载最新页面。</p>
      <div class="mc-chunk-retry-actions">
        <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-chunk-retry-reload>刷新加载</button>
        <button type="button" class="mc-btn mc-btn-quiet mc-btn-sm" data-chunk-retry-back>${backLabel}</button>
      </div>
    </section>
  `;

  wrap.querySelector?.("[data-chunk-retry-reload]")?.addEventListener?.("click", () => onReload?.());
  wrap.querySelector?.("[data-chunk-retry-back]")?.addEventListener?.("click", () => onBack?.());

  // 保留宿主可能携带的 data-lazy-view 属性，确保后续成功水合时可无缝覆盖降级卡片
  if (hostEl.replaceChildren) hostEl.replaceChildren(wrap);
  else {
    hostEl.innerHTML = "";
    hostEl.appendChild(wrap);
  }
  return wrap;
}

export function handleLazyChunkError(
  err,
  viewName = "scene",
  { app = null, store = null, storage = null, win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null, nowMs = Date.now() } = {}
) {
  if (typeof console !== "undefined" && typeof console.warn === "function") {
    console.warn(`[MapCompanion] lazy chunk load failed (${viewName}):`, err);
  }
  const chunkErr = isDynamicChunkLoadError(err);
  if (chunkErr && triggerGuardedChunkReload({ win, storage, nowMs })) {
    return { handled: true, reloaded: true, isChunkError: true };
  }

  const isModal = viewName === "modal" || String(viewName || "").startsWith("modal");
  if (isModal) {
    app?.ui?.toast?.("页面资源已更新，请刷新页面后重试。", "warn", 4800);
    return { handled: true, reloaded: false, isChunkError: chunkErr, shownFallback: "toast" };
  }

  activateTargetView(viewName, doc);
  const host = resolveFallbackHost(viewName, doc);
  if (host) {
    renderChunkRetryCard(host, {
      viewName,
      doc,
      onReload: () => triggerGuardedChunkReload({ win, storage, nowMs: Date.now(), force: true }),
      onBack: () => {
        if (viewName === "workshop") {
          store?.set?.({ workshopOpen: false }, "chunk_retry_close");
        } else if (typeof app?.switchView === "function") {
          app.switchView("map");
        } else {
          store?.set?.({ activeView: "map" }, "chunk_retry_back");
        }
      },
    });
    return { handled: true, reloaded: false, isChunkError: chunkErr, shownFallback: "card", containerId: host.id || "" };
  }

  app?.ui?.toast?.("页面资源已更新，点此刷新后重试。", "warn", 4800);
  return { handled: true, reloaded: false, isChunkError: chunkErr, shownFallback: "toast" };
}

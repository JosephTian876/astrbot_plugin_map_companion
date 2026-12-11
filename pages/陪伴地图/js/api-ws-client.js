/**
 * 陪伴地图 · WebSocket 心跳看门狗、反代子路径构造、重启 BootID 纠偏与 401 熔断器
 * (api-ws-client.js)
 * ----------------------------------------------------------------------------
 * - 28s 客户端 ping 心跳 + 45s pong/消息失活看门狗 + visibilitychange 回前台即时探活。
 * - 全链路保留 `/map/` 反向代理挂载子路径（兜底路径绝不硬编码根 `/ws`）。
 * - 追踪 `server_boot_id` 变化，后端重启 seq 归零时通知 SSE/轮询重置并全量刷新。
 * - 非 Android 独立浏览器 401 熔断与诚实重认证条，杜绝断网/失效重连风暴。
 */

import { resolveAppBaseDirUrl } from "./android-bridge-helpers.js";

export const WS_RETRY_MIN_MS = 1500;
export const WS_RETRY_MAX_MS = 20000;
export const WS_HEARTBEAT_INTERVAL_MS = 28000;
export const WS_PONG_TIMEOUT_MS = 45000;
const STANDALONE_401_TRIP_LIMIT = 2;

export const DEFAULT_API_TIMEOUT_MS = 15000;
export const TILE_STYLE_API_TIMEOUT_MS = 10000;
export const AI_GENERATION_API_TIMEOUT_MS = 60000;

export function resolveRequestTimeoutMs(cleanPath, overrideMs = null) {
  if (Number.isFinite(Number(overrideMs)) && Number(overrideMs) > 0) return Number(overrideMs);
  const p = String(cleanPath || "").toLowerCase();
  if (
    p.startsWith("tile-style") ||
    p.startsWith("tiles-b64") ||
    p.startsWith("tiles-batch-b64") ||
    p.startsWith("tile-proxy") ||
    p.startsWith("offline/tiles") ||
    p.startsWith("offline/style")
  ) return TILE_STYLE_API_TIMEOUT_MS;
  if (
    p.includes("generate-art") ||
    p.includes("backdrop/generate") ||
    p.includes("backdrop/edit") ||
    p.includes("ai-remodel") ||
    p.includes("build-from-prompt") ||
    p.includes("generate-from-persona") ||
    p.includes("vision-analyze-map")
  ) return AI_GENERATION_API_TIMEOUT_MS;
  return DEFAULT_API_TIMEOUT_MS;
}

export function withRequestTimeout(promise, timeoutMs, routeLabel = "") {
  const ms = Math.max(50, Number(timeoutMs) || DEFAULT_API_TIMEOUT_MS);
  let timer = null;
  const timeoutPromise = new Promise((_, reject) => {
    timer = setTimeout(() => {
      const err = new Error(`请求超时 (${Math.round(ms / 1000)}s)${routeLabel ? ` · ${routeLabel}` : ""}`);
      err.name = "TimeoutError";
      err.code = "REQUEST_TIMEOUT";
      reject(err);
    }, ms);
  });
  return Promise.race([promise, timeoutPromise]).finally(() => {
    if (timer !== null) { clearTimeout(timer); timer = null; }
  });
}

export function createConcurrencySemaphore(maxConcurrent = 3) {
  const limit = Math.max(1, Math.floor(Number(maxConcurrent) || 3));
  let active = 0;
  const queue = [];
  const next = () => {
    if (active >= limit || !queue.length) return;
    const job = queue.shift();
    active += 1;
    Promise.resolve().then(job.fn).then(job.resolve, job.reject).finally(() => { active -= 1; next(); });
  };
  return {
    get activeCount() { return active; },
    get pendingCount() { return queue.length; },
    get limit() { return limit; },
    run(fn) { return new Promise((resolve, reject) => { queue.push({ fn, resolve, reject }); next(); }); },
  };
}

export function buildPluginWsUrl(
  locationObj = typeof window !== "undefined" ? window.location : null,
  scope = "private",
  customBaseUrl = ""
) {
  const cleanScope = String(scope || "private").trim() || "private";
  const custom = String(customBaseUrl || "").trim();
  try {
    const baseDir = custom
      ? (custom.endsWith("/") ? custom : `${custom}/`)
      : resolveAppBaseDirUrl(locationObj) || String(locationObj?.href || "");
    if (baseDir) {
      const resolved = new URL("./ws", baseDir);
      resolved.protocol = resolved.protocol === "https:" ? "wss:" : "ws:";
      resolved.searchParams.set("scope", cleanScope);
      return resolved.toString();
    }
  } catch (_) {
    /* fall through to safe prefix-preserving builder */
  }
  const proto = String(locationObj?.protocol || "") === "https:" ? "wss:" : "ws:";
  const host = String(locationObj?.host || "127.0.0.1:18768");
  const rawPath = String(locationObj?.pathname || "/");
  let dir = "/";
  if (rawPath.endsWith("/")) dir = rawPath;
  else if (/\.(?:html?|js|mjs|css)$/i.test(rawPath)) dir = rawPath.slice(0, rawPath.lastIndexOf("/") + 1) || "/";
  else dir = `${rawPath}/`;
  return `${proto}//${host}${dir}ws?scope=${encodeURIComponent(cleanScope)}`;
}

export function isAndroidHostEnv(win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null) {
  return Boolean(
    win?.CompanionAndroidChannel ||
      win?.CompanionAndroidBridge ||
      doc?.documentElement?.dataset?.embed === "android"
  );
}

export function showStandaloneReauthBanner(client, reason = "", doc = typeof document !== "undefined" ? document : null) {
  if (!doc || typeof doc.getElementById !== "function" || !doc.body) return null;
  let bar = doc.getElementById("mc-standalone-reauth-banner");
  if (!bar) {
    bar = doc.createElement("div");
    bar.id = "mc-standalone-reauth-banner";
    bar.className = "mc-earth-reload-banner mc-reauth-banner";
    bar.setAttribute("role", "alert");
    const msg = doc.createElement("span");
    msg.className = "mc-reauth-banner-msg";
    const btn = doc.createElement("button");
    btn.type = "button";
    btn.className = "mc-btn mc-btn-primary mc-btn-sm";
    btn.textContent = "重新认证";
    btn.addEventListener("click", () => {
      resetStandaloneAuthCircuit(client, doc);
      if (typeof client?.probeAuthPing === "function") {
        void client.probeAuthPing().then((res) => {
          if (res?.ok) {
            client.connectWs?.();
            for (const fn of client._authRefreshedListeners || []) {
              try { fn(); } catch (_) {}
            }
          } else if (typeof window !== "undefined" && typeof window.location?.reload === "function") {
            window.location.reload();
          }
        });
      }
    });
    bar.appendChild(msg);
    bar.appendChild(btn);
    doc.body.appendChild(bar);
  }
  const msgEl = bar.querySelector?.(".mc-reauth-banner-msg");
  if (msgEl) {
    msgEl.textContent = reason
      ? `登录凭证已失效（${reason}），已暂停后台重连，请点击重新认证`
      : "登录已过期，已暂停自动重连，请点击重新认证";
  }
  bar.hidden = false;
  return bar;
}

export function dismissStandaloneReauthBanner(doc = typeof document !== "undefined" ? document : null) {
  try {
    doc?.getElementById?.("mc-standalone-reauth-banner")?.remove?.();
  } catch (_) {}
}

export function recordAuth401Failure(client, reason = "", { forceTrip = false, doc = typeof document !== "undefined" ? document : null } = {}) {
  if (!client) return false;
  if (isAndroidHostEnv(typeof window !== "undefined" ? window : null, doc) && !forceTrip) {
    return false;
  }
  client._standalone401Streak = (Number(client._standalone401Streak) || 0) + 1;
  if (forceTrip || client._standalone401Streak >= STANDALONE_401_TRIP_LIMIT) {
    client._authCircuitOpen = true;
    clearWsHeartbeatTimers(client);
    if (client._wsTimer) {
      clearTimeout(client._wsTimer);
      client._wsTimer = null;
    }
    showStandaloneReauthBanner(client, reason, doc);
    return true;
  }
  return false;
}

export function resetStandaloneAuthCircuit(client, doc = typeof document !== "undefined" ? document : null) {
  if (!client) return;
  client._standalone401Streak = 0;
  client._authCircuitOpen = false;
  dismissStandaloneReauthBanner(doc);
}

export function trackServerBootId(client, candidateBootId) {
  const clean = String(candidateBootId || "").trim();
  if (!client || !clean) return false;
  const prev = String(client._serverBootId || "").trim();
  if (!prev) {
    client._serverBootId = clean;
    return false;
  }
  if (prev === clean) return false;
  client._serverBootId = clean;
  for (const fn of client._bootIdListeners || []) {
    try { fn(clean, prev); } catch (_) {}
  }
  return true;
}

export function clearWsHeartbeatTimers(client) {
  if (!client) return;
  if (client._wsHeartbeatTimer) {
    clearInterval(client._wsHeartbeatTimer);
    client._wsHeartbeatTimer = null;
  }
}

export function startWsHeartbeat(client, ws, { now = () => Date.now() } = {}) {
  clearWsHeartbeatTimers(client);
  client._wsLastMessageAt = now();
  const intervalMs = Math.max(1000, Number(client._wsHeartbeatIntervalMs) || WS_HEARTBEAT_INTERVAL_MS);
  const timeoutMs = Math.max(intervalMs + 1000, Number(client._wsPongTimeoutMs) || WS_PONG_TIMEOUT_MS);
  client._wsHeartbeatTimer = setInterval(() => {
    if (client._ws !== ws || client._wsClosed) {
      clearWsHeartbeatTimers(client);
      return;
    }
    const elapsed = now() - (Number(client._wsLastMessageAt) || 0);
    if (elapsed >= timeoutMs) {
      clearWsHeartbeatTimers(client);
      try { ws.close(4000, "heartbeat_timeout"); } catch (_) {
        try { ws.close(); } catch (__) {}
      }
      return;
    }
    if (ws.readyState === 1 && typeof ws.send === "function") {
      try {
        ws.send(JSON.stringify({ type: "ping", ts: now() }));
      } catch (_) {}
    }
  }, intervalMs);
  client._wsHeartbeatTimer?.unref?.();
}

export function probeWsOnVisibilityResume(client, { now = () => Date.now() } = {}) {
  if (!client || client._wsClosed || client._authCircuitOpen) return false;
  if (typeof navigator !== "undefined" && navigator.onLine === false) return false;
  const ws = client._ws;
  if (ws && ws.readyState === 1) {
    const elapsed = now() - (Number(client._wsLastMessageAt) || 0);
    const timeoutMs = Math.max(5000, Number(client._wsPongTimeoutMs) || WS_PONG_TIMEOUT_MS);
    if (elapsed >= timeoutMs) {
      try { ws.close(4000, "visibility_stale"); } catch (_) {}
      return true;
    }
    if (typeof ws.send === "function") {
      try { ws.send(JSON.stringify({ type: "ping", ts: now() })); return true; } catch (_) {}
    }
    return false;
  }
  client._wsRetryMs = WS_RETRY_MIN_MS;
  if (client._wsTimer) { clearTimeout(client._wsTimer); client._wsTimer = null; }
  client.connectWs?.();
  return true;
}

export function bindClientWsLifecycleListeners(client, win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null) {
  if (!client) return;
  if (win && !client._wsOnlineHandler && typeof win.addEventListener === "function") {
    client._wsOnlineHandler = () => {
      if (client._wsClosed || client._wsConnected || client._authCircuitOpen) return;
      client._wsRetryMs = WS_RETRY_MIN_MS;
      if (client._wsTimer) { clearTimeout(client._wsTimer); client._wsTimer = null; }
      client.connectWs?.();
    };
    win.addEventListener("online", client._wsOnlineHandler);
  }
  if (win && !client._wsOfflineHandler && typeof win.addEventListener === "function") {
    client._wsOfflineHandler = () => {
      clearWsHeartbeatTimers(client);
      if (client._wsTimer) { clearTimeout(client._wsTimer); client._wsTimer = null; }
    };
    win.addEventListener("offline", client._wsOfflineHandler);
  }
  if (doc && !client._wsVisibilityHandler && typeof doc.addEventListener === "function") {
    client._wsVisibilityHandler = () => {
      if (!doc.hidden) probeWsOnVisibilityResume(client);
    };
    doc.addEventListener("visibilitychange", client._wsVisibilityHandler);
  }
}

export function unbindClientWsLifecycleListeners(client, win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null) {
  if (!client) return;
  clearWsHeartbeatTimers(client);
  if (win && client._wsOnlineHandler) {
    win.removeEventListener?.("online", client._wsOnlineHandler);
    client._wsOnlineHandler = null;
  }
  if (win && client._wsOfflineHandler) {
    win.removeEventListener?.("offline", client._wsOfflineHandler);
    client._wsOfflineHandler = null;
  }
  if (doc && client._wsVisibilityHandler) {
    doc.removeEventListener?.("visibilitychange", client._wsVisibilityHandler);
    client._wsVisibilityHandler = null;
  }
}

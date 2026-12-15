/**
 * 陪伴地图 · WebSocket 心跳看门狗、反代子路径构造、重启 BootID 纠偏与 401 熔断器
 * (api-ws-client.js)
 * ----------------------------------------------------------------------------
 * - 28s 客户端 ping 心跳 + 45s pong/消息失活看门狗 + visibilitychange 回前台即时探活。
 * - 全链路保留 `/map/` 反向代理挂载子路径（兜底路径绝不硬编码根 `/ws`）。
 * - 追踪 `server_boot_id` 变化，后端重启 seq 归零时通知 SSE/轮询重置并全量刷新。
 * - 非 Android 独立浏览器 401 熔断与诚实重认证条，杜绝断网/失效重连风暴。
 */

import { resolveAppBaseDirUrl } from "./app-transport.js";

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
  customBaseUrl = "",
  target = {}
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
      for (const key of ["role_id", "world_id"]) if (target[key]) resolved.searchParams.set(key, target[key]);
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
  const params = new URLSearchParams({ scope: cleanScope });
  for (const key of ["role_id", "world_id"]) if (target[key]) params.set(key, target[key]);
  return `${proto}//${host}${dir}ws?${params}`;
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
      if (btn.disabled) return;
      btn.disabled = true;
      if (typeof client?.probeAuthPing === "function") {
        void client.probeAuthPing().then((res) => {
          if (res?.ok) {
            resetStandaloneAuthCircuit(client, doc);
            for (const fn of client._authRefreshedListeners || []) {
              try { fn(); } catch (_) {}
            }
          } else {
            btn.disabled = false;
            showStandaloneReauthBanner(client, "暂时无法确认登录，请登录后再试", doc);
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
    msgEl.textContent = reason && reason !== "登录已过期"
      ? `${reason}。已暂停自动重连，请重新认证。`
      : "登录已过期。已暂停自动重连，请重新认证。";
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
    if (client._authCircuitOpen) return true;
    clearTimeout(client._nativeRefreshTimer);
    client._nativeRefreshTimer = null;
    client._authCircuitOpen = true;
    for (const fn of client._blockedListeners || []) fn();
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
  clearTimeout(client._nativeRefreshTimer);
  client._nativeRefreshTimer = null;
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
  if (client._wsProbeTimer) {
    clearTimeout(client._wsProbeTimer);
    client._wsProbeTimer = null;
  }
  if (client._wsHeartbeatTimer) {
    clearInterval(client._wsHeartbeatTimer);
    client._wsHeartbeatTimer = null;
  }
}

function retireSocket(client, ws, reason) {
  if (client._ws !== ws) return;
  clearWsHeartbeatTimers(client);
  client._loseWs?.(ws, { code: 4000, reason });
  try { ws.close(4000, reason); } catch (_) { try { ws.close(); } catch (_) {} }
}

export function startWsHeartbeat(client, ws, { now = () => Date.now() } = {}) {
  if (client._ws !== ws || client._wsClosed) return;
  clearWsHeartbeatTimers(client);
  client._wsLastMessageAt = now();
  const intervalMs = Math.max(1000, Number(client._wsHeartbeatIntervalMs) || WS_HEARTBEAT_INTERVAL_MS);
  const timeoutMs = Math.max(intervalMs + 1000, Number(client._wsPongTimeoutMs) || WS_PONG_TIMEOUT_MS);
  const timer = setInterval(() => {
    if (client._ws !== ws || client._wsHeartbeatTimer !== timer || client._wsClosed) return;
    if (now() - client._wsLastMessageAt >= timeoutMs || ws.readyState !== 1) {
      retireSocket(client, ws, "heartbeat_timeout");
      return;
    }
    try { ws.send(JSON.stringify({ type: "ping", ts: now() })); }
    catch (_) { retireSocket(client, ws, "heartbeat_failed"); }
  }, intervalMs);
  client._wsHeartbeatTimer = timer;
  timer?.unref?.();
}

export function probeWsOnVisibilityResume(client, { now = () => Date.now() } = {}) {
  if (!client || client._wsClosed || client._authCircuitOpen) return false;
  if (typeof navigator !== "undefined" && navigator.onLine === false) return false;
  const ws = client._ws;
  if (ws && ws.readyState <= 1) {
    if (ws.readyState === 1 && now() - client._wsLastMessageAt >= (client._wsPongTimeoutMs || WS_PONG_TIMEOUT_MS)) {
      retireSocket(client, ws, "visibility_stale");
      return true;
    }
    if (client._wsProbeTimer) return true;
    clearWsHeartbeatTimers(client);
    const timer = setTimeout(() => {
      if (client._wsProbeTimer === timer) retireSocket(client, ws, "probe_timeout");
    }, client._wsProbeMs || 5000);
    client._wsProbeTimer = timer;
    timer?.unref?.();
    if (ws.readyState === 1) {
      try { ws.send(JSON.stringify({ type: "ping", ts: now() })); }
      catch (_) { retireSocket(client, ws, "probe_failed"); }
    }
    return true;
  }
  client._wsRetryMs = WS_RETRY_MIN_MS;
  if (client._wsTimer) { clearTimeout(client._wsTimer); client._wsTimer = null; }
  client.connectWs?.();
  return true;
}

export function bindClientWsLifecycleListeners(client, win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null) {
  if (!client) return;
  if (win && !client._wsOnlineHandler && typeof win.addEventListener === "function") {
    client._wsOnlineHandler = () => probeWsOnVisibilityResume(client);
    win.addEventListener("online", client._wsOnlineHandler);
  }
  if (win && !client._wsOfflineHandler && typeof win.addEventListener === "function") {
    client._wsOfflineHandler = () => {
      clearWsHeartbeatTimers(client);
      if (client._wsConnected) {
        client._wsConnected = false;
        client._emitWs?.({ type: "ws_status", data: { connected: false } });
      }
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

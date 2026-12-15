// Shared request and asset helpers. Keep native UI hooks out of the API dependency tree.
export function postAndroidChannelMessage(action, fields = {}, win = typeof window !== "undefined" ? window : null) {
  const ch = win?.CompanionAndroidChannel;
  if (!ch || typeof ch.postMessage !== "function") return false;
  const cleanAction = String(action || "").trim().toLowerCase();
  if (!cleanAction) return false;
  try {
    const payload = { action: cleanAction, type: cleanAction, ...(fields && typeof fields === "object" ? fields : {}) };
    return ch.postMessage(JSON.stringify(payload)) !== false;
  } catch (_) {
    return false;
  }
}

export function resolveAppBaseDirUrl(locationObj = typeof window !== "undefined" ? window.location : null) {
  if (!locationObj) return "";
  const href = String(locationObj.href || "").trim();
  if (!href || /^(?:about:|blob:|data:|null$)/i.test(href)) return "";
  try {
    const parsed = new URL(href);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    const p = parsed.pathname || "/";
    let dirPath;
    if (p.endsWith("/")) dirPath = p;
    else if (/\.(?:html?|js|mjs|css|json|png|jpe?g|webp|svg|ico)$/i.test(p)) dirPath = p.slice(0, p.lastIndexOf("/") + 1) || "/";
    else dirPath = `${p}/`;
    return `${parsed.origin}${dirPath}`;
  } catch (_) {
    return "";
  }
}

export function resolveAppRelativeUrl(relPath, locationObj = typeof window !== "undefined" ? window.location : null) {
  const clean = String(relPath || "").replace(/^\.?\//, "");
  const base = resolveAppBaseDirUrl(locationObj);
  return base ? `${base}${clean}` : `./${clean}`;
}

export function resolvePluginAssetUrl(rawUrl, win = typeof window !== "undefined" ? window : null) {
  const safeUrl = String(rawUrl || "").trim();
  if (!safeUrl) return "";
  if (/^(?:data:|blob:|https?:\/\/)/i.test(safeUrl)) return safeUrl;
  const baseHref = resolveAppBaseDirUrl(win?.location) || String(win?.location?.href || "").trim();
  if (/^https?:\/\//i.test(baseHref)) {
    try {
      const baseParsed = new URL(baseHref);
      const basePrefix = baseParsed.pathname.replace(/\/+$/, "");
      // Preserve /map/ reverse-proxy mount prefix for leading /api/... or /assets/... paths
      if (basePrefix && /^\/(?:api|assets)\//i.test(safeUrl) && !safeUrl.startsWith(`${basePrefix}/`)) {
        return new URL(safeUrl.replace(/^\/+/, ""), baseHref).href;
      }
      return new URL(safeUrl, baseHref).href;
    } catch (_) {}
  }
  return safeUrl;
}

export function performAndroidHapticFeedback(style = "tick") {
  if (typeof window === "undefined") return false;
  const cleanStyle = String(style || "tick");
  if (postAndroidChannelMessage("haptic", { style: cleanStyle }, window)) return true;
  const bridge = window.CompanionAndroidBridge;
  if (!bridge) return false;
  try {
    if (typeof bridge.performHaptic === "function") {
      bridge.performHaptic(cleanStyle);
      return true;
    }
    if (typeof bridge.triggerHaptic === "function") {
      bridge.triggerHaptic(cleanStyle);
      return true;
    }
  } catch (_) {
    /* ignore non-Android or unsupported haptic */
  }
  return false;
}

export function probeStandaloneAuthPing(client) {
  if (client?._authProbeInFlight) return client._authProbeInFlight;
  if (!client || client.isDashboardHost || typeof fetch !== "function" ||
      (typeof navigator !== "undefined" && navigator.onLine === false)) {
    return Promise.resolve({ ok: false, status: 0 });
  }
  const scope = client.scope;
  const read = client.get("auth/ping", { scope }, { timeoutMs: 5000 }).then(
    data => ({ ok: data.ok === true && data.authenticated === true && data.scope === scope, status: 200 }),
    error => ({ ok: false, status: error.status || 0 })
  ).finally(() => {
    if (client._authProbeInFlight === read) client._authProbeInFlight = null;
  });
  client._authProbeInFlight = read;
  return read;
}

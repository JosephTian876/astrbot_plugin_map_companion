export function formatUnifiedTemp(tempC) {
  if (tempC === null || tempC === undefined || tempC === "") return "";
  const n = Number(tempC);
  if (!Number.isFinite(n)) return "";
  const r = Math.round(n);
  return `${Object.is(r, -0) ? 0 : r}°C`;
}

export function resolveWeatherSourceMeta(weather) {
  if (!weather || typeof weather !== "object") return { code: "unknown", label: "", detail: "", isFallback: false };
  const raw = String(weather.source || weather.weather_source || "").trim().toLowerCase();
  if (!raw) return { code: "unknown", label: "", detail: "", isFallback: false };
  if (raw.startsWith("host:") || raw === "host" || raw === "host_snapshot" || raw.includes("cottage") || raw.includes("companion") || raw.includes("qweather")) {
    return { code: "host", label: "与小屋同源", detail: "与陪伴小屋实时天气同源", isFallback: false };
  }
  if (raw.includes("fallback") || raw.includes("offline") || raw.includes("estimated") || raw.includes("synthetic")) {
    return { code: "fallback", label: "离线估算", detail: "离线季节估算温度", isFallback: true };
  }
  if (raw.includes("open-meteo") || raw.includes("open_meteo") || raw.includes("live") || raw.includes("online")) {
    return { code: raw.includes("stale") ? "live_cached" : "live", label: "实时天气", detail: raw.includes("stale") ? "较近实况缓存" : "实时气象实况", isFallback: false };
  }
  return { code: "live", label: "实时天气", detail: "实况天气数据", isFallback: false };
}

export function formatLiveClockHHMM(tzName, nowDate = new Date()) {
  try {
    return new Intl.DateTimeFormat("zh-CN", { timeZone: String(tzName || "Asia/Shanghai"), hour: "2-digit", minute: "2-digit", hour12: false }).format(nowDate);
  } catch (_) {
    const dt = nowDate instanceof Date ? nowDate : new Date();
    return `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
  }
}

export function resolveLinkageStatus(state = {}) {
  const s = state && typeof state === "object" ? state : {};
  const diag = s.linkage_diagnostics && typeof s.linkage_diagnostics === "object" ? s.linkage_diagnostics : null;
  const perms = s.companion_permissions && typeof s.companion_permissions === "object" ? s.companion_permissions : null;
  const connected = Boolean(diag?.connected ?? s.companion_connected);
  const granted = new Set();
  if (Array.isArray(diag?.capabilities)) for (const c of diag.capabilities) if (c?.key && (c.granted === true || c.status === "granted")) granted.add(String(c.key));
  if (Array.isArray(perms?.granted)) for (const k of perms.granted) if (k) granted.add(String(k));
  const explicit = Boolean(diag || (perms && (Array.isArray(perms.granted) || typeof perms.bound === "boolean" || typeof perms.authorized === "boolean")));
  let status = String(s.linkage_status || diag?.status || "").trim().toLowerCase();
  if (!["standalone", "pending_authorization", "partial", "full"].includes(status)) {
    if (!connected) status = "standalone";
    else if (explicit) {
      const def = Array.isArray(diag?.default_capabilities) && diag.default_capabilities.length
        ? diag.default_capabilities
        : ["role_identity.read", "role_context.read", "external_state.write", "room_state.sync", "device_context.read"];
      const n = def.filter((k) => granted.has(k)).length;
      if (diag?.authorized === false || perms?.authorized === false || perms?.bound === false || n === 0) status = "pending_authorization";
      else if (n < def.length) status = "partial";
      else status = "full";
    } else status = "full";
  }
  const map = {
    standalone: ["独立运行", "muted", "is-standalone"],
    pending_authorization: ["待开启同步", "warn", "is-pending"],
    partial: ["部分未同步", "soft-warn", "is-partial"],
    full: ["已联动小屋", "ok", "is-full"],
  };
  const [badgeLabel, tone, cls] = map[status] || map.standalone;
  const avatarGranted = typeof s.avatar?.avatar_permission_granted === "boolean"
    ? s.avatar.avatar_permission_granted
    : s.avatar?.source === "companion_sync" ? true : connected && (!explicit || granted.has("role_identity.read"));
  return { status, connected, explicit, granted, badgeLabel, tone, cls, avatarPermissionGranted: Boolean(connected && avatarGranted) };
}

export function applySidebarDualTab(activeTab, { isGroup = false } = {}) {
  if (typeof document === "undefined") return "routes";
  const resolved = isGroup ? "routes" : activeTab === "itinerary" ? "itinerary" : "routes";
  const ti = document.getElementById("tab-sidebar-itinerary"), tr = document.getElementById("tab-sidebar-routes");
  const pi = document.getElementById("sidebar-itinerary-panel"), pr = document.getElementById("sidebar-dest-list");
  if (ti) { ti.hidden = isGroup; ti.classList?.toggle?.("is-active", resolved === "itinerary"); ti.setAttribute?.("aria-selected", String(resolved === "itinerary")); }
  if (tr) { tr.classList?.toggle?.("is-active", resolved === "routes"); tr.setAttribute?.("aria-selected", String(resolved === "routes")); }
  if (pi) pi.hidden = isGroup || resolved !== "itinerary";
  if (pr) pr.hidden = resolved !== "routes";
  return resolved;
}

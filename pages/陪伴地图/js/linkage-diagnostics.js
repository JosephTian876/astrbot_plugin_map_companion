/**
 * 陪伴地图 · 小屋联动四态诊断、首屏日程与天气/时钟统一格式辅助 (linkage-diagnostics.js)
 * ----------------------------------------------------------------------------
 * 1. 四态联动诊断模型（独立运行 / 待开启同步 / 部分未同步 / 已联动小屋）与磨砂浮卡。
 * 2. 统一气温精度格式化与诚实天气来源标注（与小屋同源 / 实时天气 / 离线估算）。
 * 3. 头像权限缺失诚实文案 + 首屏进行中日程横幅 + 今日行程/下一站双标签卡联动。
 */

import { isImeEventGuarded } from "./ime-guard.js";
import {
  applySidebarDualTab,
  formatLiveClockHHMM,
  formatUnifiedTemp,
  resolveLinkageStatus,
  resolveWeatherSourceMeta,
} from "./linkage-core.js";
export { applySidebarDualTab, formatLiveClockHHMM, formatUnifiedTemp, resolveLinkageStatus, resolveWeatherSourceMeta };

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const AVATAR_SOURCE_DETAIL_ZH = Object.freeze({
  role_profile: "陪伴小屋「自我 → 角色档案」头像",
  companion_brand_icon: "陪伴小屋插件图标",
  together_bot: "陪伴联动账号头像",
  reference_asset: "角色参考立绘",
});

export async function openCottageAuthAction(
  app,
  store,
  { navigateToCottageFn = null, win = undefined, doc = undefined, section = "action", focus = "cep-auth" } = {}
) {
  const targetWin = win !== undefined ? win : (typeof window !== "undefined" ? window : null);
  const targetDoc = doc !== undefined ? doc : (typeof document !== "undefined" ? document : null);
  try {
    const navFn = typeof navigateToCottageFn === "function"
      ? navigateToCottageFn
      : (await import("./ecosystem-bridge.js?v=1.3.2")).navigateToCottage;
    if (typeof navFn !== "function") throw new Error("navigateToCottage_unavailable");
    const result = navFn(store?.state || {}, {
      win: targetWin,
      doc: targetDoc,
      onToast: (m, t, d) => app?.ui?.toast?.(m, t, d),
      section,
      focus,
      ext: "astrbot_plugin_map_companion",
    });
    const tip =
      section === "perception"
        ? "正在前往陪伴小屋「感知 → 天气」；配好城市天气后回到地图点「立即同步并测试天气」即生效。"
        : "正在前往陪伴小屋「行动 → 外部插件授权」；若官方 7.6.x 版「行动」页顶栏无窗口下拉框，先在「感知/决策」页选好具体私聊窗口再切回「行动」即可。";
    app?.ui?.toast?.(tip, "info", 5200);
    return result;
  } catch (_) {
    app?.ui?.toast?.(
      section === "perception"
        ? "请打开陪伴小屋「感知 → 天气」检查天气源与城市设置。"
        : "请打开陪伴小屋「行动 → 外部插件授权」为「陪伴地图」开启同步权限。",
      "info",
      4200
    );
    return null;
  }
}

export async function syncCompanionLinkageAction(app, store, apiClient) {
  const target = store.target;
  if (target.scope === "group") return store.state;
  try {
    await apiClient.syncCompanionLinkage({ role_id: target.role_id, world_id: target.world_id }).catch(() =>
      apiClient.syncAvatar({ role_id: target.role_id, world_id: target.world_id, switch_to_auto: false }).catch(() => null)
    );
    await app?.refreshState?.({ silent: true, full: true });
    await app?.itineraryPanel?.refresh?.({ force: true, silent: true });
    app?.ui?.toast?.("已向陪伴小屋重新同步最新授权、头像与今日日程。");
  } catch (err) {
    app?.ui?.toast?.(err?.message || "立即同步未完成，请稍后重试。", "warn");
  }
  return store.state;
}

export async function applyLinkagePresetAction(app, store, apiClient, preset = "standard") {
  const target = store.target;
  if (target.scope === "group") return store.state;
  try {
    const res = await apiClient.applyLinkagePreset(preset, {
      role_id: target.role_id,
      world_id: target.world_id,
    });
    await app?.refreshState?.({ silent: true, full: true });
    if (res?.already_satisfied) {
      app?.ui?.toast?.(res.message || "「标准陪伴联动」能力已全部就绪！");
      return store.state;
    }
    if (res?.requires_cottage_confirm) {
      app?.ui?.toast?.(res.message || "正在前往陪伴小屋确认「标准陪伴联动」权限…", "info", 4800);
      await openCottageAuthAction(app, store);
      return store.state;
    }
    app?.ui?.toast?.(res?.message || "未检测到陪伴小屋，可先独立使用地图。", "info", 3800);
  } catch (err) {
    app?.ui?.toast?.(err?.message || "联动预设检查未完成，请稍后重试。", "warn");
  }
  return store.state;
}

export function resolveLinkageDiagnostics(state = {}) {
  const s = state && typeof state === "object" ? state : {};
  const isGroup = String(s.scope || "").toLowerCase() === "group";
  const diag = s.linkage_diagnostics && typeof s.linkage_diagnostics === "object" ? s.linkage_diagnostics : null;
  const perms = s.companion_permissions && typeof s.companion_permissions === "object" ? s.companion_permissions : null;
  const base = resolveLinkageStatus(s);
  const connected = base.connected;
  const explicitModel = base.explicit;
  const grantedSet = base.granted;

  const hasCap = (key) => {
    if (!connected) return false;
    if (explicitModel) return grantedSet.has(key);
    return true;
  };

  const avatarGranted =
    typeof s.avatar?.avatar_permission_granted === "boolean"
      ? s.avatar.avatar_permission_granted
      : s.avatar?.source === "companion_sync"
        ? true
        : hasCap("role_identity.read");

  const contextGranted = hasCap("role_context.read");
  const roomSyncDiag = diag?.room_sync && typeof diag.room_sync === "object" ? diag.room_sync : null;
  const roomSyncSnap = s.cottage_room_sync && typeof s.cottage_room_sync === "object" ? s.cottage_room_sync : null;
  const roomDiagExplicit = Boolean(roomSyncDiag && typeof roomSyncDiag.confirmed === "boolean");
  const roomConfirmedRev = Math.max(
    0,
    Number(
      roomDiagExplicit
        ? (roomSyncDiag.confirmed ? (roomSyncDiag.confirmed_revision ?? roomSyncDiag.revision ?? 0) : 0)
        : (
            roomSyncDiag?.confirmed_revision ??
            roomSyncDiag?.revision ??
            roomSyncSnap?.confirmed_revision ??
            roomSyncSnap?.revision ??
            0
          )
    ) || 0
  );
  const roomConfirmed = Boolean(
    connected &&
      (roomDiagExplicit
        ? roomSyncDiag.confirmed === true
        : (roomSyncSnap?.confirmed === true || (roomSyncSnap?.confirmed !== false && roomConfirmedRev > 0)))
  );
  const roomGranted = Boolean(
    roomSyncDiag && (typeof roomSyncDiag.capability_granted === "boolean" || typeof roomSyncDiag.granted === "boolean")
      ? (roomSyncDiag.capability_granted === true || roomSyncDiag.granted === true)
      : (hasCap("room_state.sync") || roomConfirmed)
  );
  const deviceGranted = Boolean(hasCap("device_context.read") || (!isGroup && s.user_live_context?.available));

  const wxDiag = s.weather_diagnostics && typeof s.weather_diagnostics === "object" ? s.weather_diagnostics : null;
  const weatherMeta = resolveWeatherSourceMeta(s.scene_snapshot?.weather);
  const weatherOk = wxDiag
    ? Boolean(wxDiag.match_status === "synced_from_companion" || wxDiag.active_source_code === "live")
    : Boolean(
        weatherMeta.code === "host" ||
        (contextGranted && weatherMeta.code !== "fallback") ||
        (!connected && weatherMeta.code === "live")
      );
  const weatherNote = wxDiag?.status_badge
    ? String(wxDiag.status_badge)
    : weatherMeta.label
      ? weatherMeta.label
      : weatherOk
        ? "实时天气"
        : connected
          ? "待开启上下文授权"
          : "离线估算";

  const cfgTheme = String(s.config?.ui_theme_configured || s.config?.ui_theme || "").trim().toLowerCase();
  const followsCottageTheme = !cfgTheme || cfgTheme === "auto_follow_cottage" || cfgTheme === "follow_cottage";
  const themeOk = Boolean(connected && contextGranted && followsCottageTheme);
  const themeNote = !connected
    ? "本地主题"
    : !contextGranted
      ? "待开启同步授权"
      : followsCottageTheme
        ? "跟随小屋主题"
        : "已手动固定主题";

  const items = [
    {
      id: "avatar",
      capKey: "role_identity.read",
      label: "角色头像",
      ok: Boolean(connected && avatarGranted),
      detail: !connected
        ? "独立模式显示首字或自定义头像"
        : avatarGranted
          ? s.avatar?.source === "companion_sync"
            ? "已同步角色档案头像"
            : "已授权读取角色头像"
          : "未开启头像读取授权",
    },
    {
      id: "schedule",
      capKey: "role_context.read",
      label: "今日日程与活动",
      ok: Boolean(connected && contextGranted),
      detail: !connected
        ? "独立规划今日行程"
        : contextGranted
          ? "实时同步小屋今日日程与活动"
          : "未开启日程与上下文授权",
    },
    {
      id: "weather",
      capKey: "role_context.read",
      label: "实况天气",
      ok: wxDiag ? weatherOk : Boolean(weatherOk && !weatherMeta.isFallback),
      detail: weatherNote,
    },
    {
      id: "theme",
      capKey: "role_context.read",
      label: "小屋主题",
      ok: themeOk,
      detail: themeNote,
    },
    {
      id: "room_sync",
      capKey: "room_state.sync",
      label: "房间同步（屋舍风格）",
      ok: roomConfirmed,
      detail: !connected
        ? "本地空间独立展示"
        : roomConfirmed
          ? `屋舍外观风格已同步 · rev ${roomConfirmedRev || 1}`
          : roomGranted
            ? "已授权屋舍风格同步 · 等待小屋回执"
            : "未开启屋舍风格同步授权",
    },
    {
      id: "device_location",
      capKey: "device_context.read",
      label: "手机定位（可选）",
      optional: true,
      ok: Boolean(connected && deviceGranted),
      detail: isGroup
        ? "群聊模式自动隐匿私密定位"
        : !connected
          ? "未连接陪伴小屋"
          : deviceGranted
            ? s.user_live_context?.available
              ? "已接收手机实时坐标"
              : "已授权接收手机定位"
            : "手机端可选（纯 QQ 无需开启）",
    },
  ];

  // 四态判定：优先采信后端显式 linkage_status / linkage_diagnostics.status
  let status = String(s.linkage_status || diag?.status || "").trim().toLowerCase();
  if (!["standalone", "pending_authorization", "partial", "full"].includes(status)) {
    if (!connected) {
      status = "standalone";
    } else if (explicitModel) {
      const defaultKeys = Array.isArray(diag?.default_capabilities) && diag.default_capabilities.length
        ? diag.default_capabilities
        : ["role_identity.read", "role_context.read", "external_state.write", "room_state.sync"];
      const grantedCount = defaultKeys.filter((k) => grantedSet.has(k)).length;
      const explicitlyUnauthorized =
        diag?.authorized === false ||
        perms?.authorized === false ||
        perms?.bound === false ||
        grantedCount === 0;
      if (explicitlyUnauthorized) status = "pending_authorization";
      else if (grantedCount < defaultKeys.length) status = "partial";
      else status = "full";
    } else {
      status = "full";
    }
  }

  const metaByStatus = {
    standalone: {
      badgeLabel: "独立运行",
      tone: "muted",
      cls: "is-standalone",
      summary: "当前未连接陪伴小屋，地图正以独立模式运行；连接后可同步头像、日程与实况天气。",
    },
    pending_authorization: {
      badgeLabel: "待开启同步",
      tone: "warn",
      cls: "is-pending",
      summary: "已发现陪伴小屋，但尚未开启基础同频授权；前往小屋一键确认后即可自动同步。",
    },
    partial: {
      badgeLabel: "部分未同步",
      tone: "soft-warn",
      cls: "is-partial",
      summary: "已连通陪伴小屋，但部分同频项目未授权（下方灰灯项），可随时前往小屋补充开启。",
    },
    full: {
      badgeLabel: "已联动小屋",
      tone: "ok",
      cls: "is-full",
      summary: themeOk
        ? "已与陪伴小屋完成完整同频，头像、今日日程、实况天气与主题均自动保持一致。"
        : "头像、今日日程与实况天气已与陪伴小屋同步（界面主题按你的手动选择固定）。",
    },
  };
  const chosen = metaByStatus[status] || metaByStatus.standalone;

  // Honest extended capability audit (prevents "5/5 full" false green hiding 10+ denied capabilities)
  const rawExtended = Array.isArray(diag?.extended_capabilities) ? diag.extended_capabilities : [];
  const defaultExtendedDefs = [
    ["scene_chat.reply", "standard", "点哪聊哪 · 人设轻语", "点击地点或房间时以伙伴人设轻声互动"],
    ["memory.sync", "standard", "双向记忆同步", "与「我会牢牢记住你」互通足迹与永久里程碑"],
    ["image.generate", "standard", "复用小屋生图", "复用陪伴主插件绘景通道与角色参考图"],
    ["artifacts.read", "standard", "自拍自动钉图", "将陪伴日常自拍自动钉入地点照片墙"],
    ["album.write", "standard", "画作同步相册", "将地图场景画存入陪伴小屋图库"],
    ["role_activities.read", "standard", "伴随活动同频", "同步一起看/游戏/直播等活动，避免时空割裂"],
    ["device_context.read", "optional", "手机定位共鸣（移动端可选）", "连接手机端后同步实时坐标与距离弧线；纯 QQ 无需开启"],
    ["afterglow.record", "optional", "旅途余韵回响（宿主可选）", "抵达地标后写入对话余韵；旧版小屋暂未露出该开关，不影响正常联动"],
    ["scene_chat.deliver", "autonomous", "轻语同步私聊", "把地图轻语同步投递回私聊窗口"],
    ["proactive.signal", "autonomous", "主动分享信号", "抵达新地点时通过主插件主动节奏发起分享"],
    ["media_moment.submit", "autonomous", "到站自主留影", "遵守频率限制把旅途风景留影分享给你"],
    ["external_state.read", "autonomous", "扩展总线协同", "读取陪伴小屋外部扩展状态实现多插件联动"],
  ];
  const extendedItems = rawExtended.length
    ? rawExtended.map((c) => ({
        id: c.key,
        capKey: c.key,
        tier: c.tier || "standard",
        optional: Boolean(c.optional || c.tier === "optional"),
        label: c.label || c.key,
        ok: Boolean(connected && c.granted),
        status: c.status || (connected && c.granted ? "granted" : connected ? "pending" : "unavailable"),
        detail: c.granted
          ? "已开启"
          : c.status === "unavailable"
            ? "当前宿主版本暂未开放（不影响使用）"
            : c.tier === "optional" || c.optional
              ? (c.key === "afterglow.record" ? "可选 · 旧版小屋未露出时自动跳过" : "移动端可选（纯 QQ 无需开启）")
              : c.description || "未授权（需在陪伴小屋开启）",
      }))
    : defaultExtendedDefs.map(([key, tier, label, desc]) => {
        const granted = Boolean(connected && (explicitModel ? grantedSet.has(key) : false));
        return {
          id: key,
          capKey: key,
          tier,
          optional: tier === "optional",
          label,
          ok: granted,
          status: !connected ? "unavailable" : granted ? "granted" : "pending",
          detail: !connected ? "未连接陪伴小屋" : granted ? "已开启" : desc,
        };
      });

  const missingStandardItems = extendedItems.filter((it) => it.tier === "standard" && it.status === "pending");
  const missingAutonomousItems = extendedItems.filter((it) => it.tier === "autonomous" && it.status === "pending");
  const allGrantedCount =
    typeof diag?.all_granted_count === "number"
      ? diag.all_granted_count
      : items.filter((i) => i.ok).length + extendedItems.filter((i) => i.ok).length;
  const allTotalCount =
    typeof diag?.all_total_count === "number"
      ? diag.all_total_count
      : items.length + extendedItems.length;
  const multiTargetHint = String(diag?.multi_target_hint || "").trim() ||
    (String(diag?.reason || perms?.reason || "").trim().toLowerCase() === "ambiguous_target"
      ? "检测到陪伴小屋存在多个私聊通道或角色，已暂停自动授权；请在小屋扩展页绑定当前账号，或在「私聊与群聊权限边界」设置填入主人账号。"
      : "");
  const capabilityTier = String(diag?.capability_tier || "").trim() || (
    !connected
      ? "standalone"
      : status === "pending_authorization"
        ? "pending"
        : status === "partial"
          ? "partial_basic"
          : missingStandardItems.length > 0
            ? "basic"
            : missingAutonomousItems.length > 0
              ? "standard"
              : "full"
  );
  const coreItems = items.filter((i) => !i.optional);
  const hasUnunlockedStandard = Boolean(connected && status === "full" && explicitModel && missingStandardItems.length > 0);
  const effectiveSummary = multiTargetHint
    ? multiTargetHint
    : hasUnunlockedStandard
      ? `基础 4 项已同频，但「点哪聊哪 / 双向记忆 / 复用画图」等 ${missingStandardItems.length} 项进阶联动尚未授权；点击下方「标准陪伴联动」一键解锁。`
      : chosen.summary;
  const effectiveBadgeLabel = hasUnunlockedStandard ? "基础已联动" : chosen.badgeLabel;

  return {
    status,
    connected,
    badgeLabel: effectiveBadgeLabel,
    tone: chosen.tone,
    cls: chosen.cls,
    summary: effectiveSummary,
    capabilityTier,
    multiTargetHint,
    avatarPermissionGranted: Boolean(connected && avatarGranted),
    contextPermissionGranted: Boolean(connected && contextGranted),
    weatherMeta,
    items,
    extendedItems,
    hostCapabilityGaps: Array.isArray(diag?.host_capability_gaps) ? diag.host_capability_gaps : [],
    missingStandardCount: missingStandardItems.length,
    missingAutonomousCount: missingAutonomousItems.length,
    coreGrantedCount: coreItems.filter((i) => i.ok).length,
    coreTotalCount: coreItems.length,
    grantedItemsCount: items.filter((i) => i.ok).length,
    totalItemsCount: items.length,
    allGrantedCount,
    allTotalCount,
  };
}

/**
 * 诚实生成设置页「角色头像同步」状态文案：缺 role_identity.read 绝不甩锅给“角色档案没头像”。
 */
export function resolveAvatarSyncStatusCopy(state = {}) {
  const cfg = state?.config || {};
  const avSource = state?.avatar?.source || "monogram";
  const avDetail = state?.avatar?.source_detail || "";
  const avMode = cfg.character_avatar_mode || state?.avatar?.mode || "auto_sync";
  if (avMode === "custom") {
    return {
      needsAuthAction: false,
      text:
        avSource === "custom_upload"
          ? "当前正在使用本地上传的自定义头像；也可切换回「自动同步陪伴插件」。"
          : avSource === "custom_url"
            ? "当前正在使用自定义链接头像；加载失败时自动优雅回退为首字徽章。"
            : "自定义模式尚未上传图片或填写链接，请上传 PNG/JPG/WebP（≤5 MB）或填写链接。",
    };
  }
  if (avSource === "companion_sync") {
    const detailName = AVATAR_SOURCE_DETAIL_ZH[avDetail] || avDetail || "陪伴小屋";
    return {
      needsAuthAction: false,
      text: `已自动同步来自${detailName}的真实头像，点「同步成功后切为自动」可刷新。`,
    };
  }
  const diag = resolveLinkageDiagnostics(state);
  if (diag.connected && !diag.avatarPermissionGranted) {
    return {
      needsAuthAction: true,
      text: "已连接陪伴小屋，但尚未开启「角色头像」同步授权；请先前往陪伴小屋开启基础同频授权后再同步（或暂改用自定义头像）。",
    };
  }
  if (diag.connected) {
    return {
      needsAuthAction: false,
      text: "已连接陪伴小屋且头像读取权限已就绪，暂未在角色档案中检测到头像图片；可重试同步或改用自定义头像。",
    };
  }
  return {
    needsAuthAction: false,
    text: "当前未检测到陪伴小屋，暂显示雅致首字徽章；连接后自动同步或可直接自定义上传。",
  };
}

export function renderAvatarSyncStatus(el, state, { onOpenCottageAuth = null } = {}) {
  if (!el) return null;
  const res = resolveAvatarSyncStatusCopy(state);
  if (!res.needsAuthAction || typeof document === "undefined" || typeof el.appendChild !== "function") {
    el.textContent = res.text;
    return res;
  }
  el.textContent = "";
  const span = document.createElement("span");
  span.textContent = res.text + " ";
  el.appendChild(span);
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "mc-inline-link-btn";
  btn.id = "btn-avatar-open-cottage-auth";
  btn.textContent = "前往陪伴小屋开启授权 →";
  btn.addEventListener("click", () => onOpenCottageAuth?.());
  el.appendChild(btn);
  return res;
}

function fmtShortTime(raw, timeZone = "") {
  const s = String(raw || "").trim();
  if (!s) return "";
  const m = s.match(/^(\d{1,2}:\d{2})$/);
  if (m) return m[1];
  const dt = new Date(s);
  if (!Number.isNaN(dt.getTime())) return formatLiveClockHHMM(timeZone || undefined, dt);
  const hit = s.match(/(\d{1,2}:\d{2})/);
  return hit ? hit[1] : "";
}

/**
 * 解析当前进行中的陪伴日程横幅数据（直接呈现于左侧角色状态卡，100% 实时镜像陪伴小屋日程，绝不展示僵尸假出行）。
 */
export function resolveActiveScheduleBanner(state = {}, legs = []) {
  if (!state || String(state.scope || "").toLowerCase() === "group") return null;
  const snap = state.scene_snapshot || {};
  const presence = state.presence || {};
  const isActuallyCommuting =
    String(presence.state || snap.status || "").toLowerCase() === "commuting" && Boolean(presence.transit || snap.transit);
  const activeTransitLegId = String((presence.transit || snap.transit || {}).itinerary_leg_id || "").trim();
  const tz = snap.timezone || state.user_home?.timezone || "";

  const allLegs = Array.isArray(legs) ? legs.filter((l) => l && l.status !== "cancelled") : [];
  const hostLegs = allLegs.filter((l) => l.source === "companion_schedule");
  const todayCal = Array.isArray(snap.today_calendar_items)
    ? snap.today_calendar_items.filter((x) => x && typeof x === "object" && !["cancelled", "canceled", "deleted"].includes(String(x.status || "").toLowerCase()))
    : Array.isArray(state.today_calendar_items)
      ? state.today_calendar_items.filter((x) => x && typeof x === "object" && !["cancelled", "canceled", "deleted"].includes(String(x.status || "").toLowerCase()))
      : [];

  const isDoneStatus = (st) => ["completed", "done", "finished", "skipped"].includes(String(st || "").toLowerCase());
  const isUpcomingStatus = (st) => ["planned", "upcoming", "scheduled", "pending", ""].includes(String(st || "").toLowerCase());
  const isVerifiedDeparted = (leg) =>
    leg.status === "departed" && isActuallyCommuting && (!activeTransitLegId || activeTransitLegId === leg.id);

  // Use authoritative host schedule count whenever available (never diluted by stray autonomous_daily rows)
  const useHostCal = todayCal.length > 0;
  const list = hostLegs.length > 0 ? allLegs.filter((l) => l.source !== "autonomous_daily") : allLegs;
  const totalCount = useHostCal ? todayCal.length : list.length;
  const doneCount = useHostCal
    ? todayCal.filter((it) => isDoneStatus(it.status)).length
    : list.filter((l) => isDoneStatus(l.status)).length;
  const progressLabel = totalCount > 1 ? `${doneCount}/${totalCount}` : "";

  const cal = snap.active_calendar_item || state.active_schedule || snap.active_schedule || null;
  if (cal && typeof cal === "object" && (cal.title || cal.summary || cal.activity) && !isDoneStatus(cal.status)) {
    const start = fmtShortTime(cal.start_local || cal.start_time || cal.start_at, tz);
    const end = fmtShortTime(cal.end_local || cal.end_time || cal.end_at, tz);
    const windowStr = start && end ? `${start}–${end}` : start || "";
    const title = String(cal.title || cal.summary || cal.activity).trim();
    const placeLabel = String(cal.room_name || cal.place_name || cal.location || "").trim();
    const upcoming = cal.status === "planned" || cal.status === "upcoming";
    return {
      stateLabel: upcoming ? "即将" : "进行中",
      isLive: !upcoming,
      windowStr,
      title,
      placeLabel,
      progressLabel,
      source: "companion_schedule",
    };
  }

  // Live host today_calendar_items idle-gap mirror (e.g. "当前空闲 · 下一项 10:31" + exact "1/7")
  if (useHostCal) {
    const activeCalFromList = todayCal.find((it) => ["active", "in_progress", "ongoing", "running"].includes(String(it.status || "").toLowerCase()));
    if (activeCalFromList) {
      const start = fmtShortTime(activeCalFromList.start_local || activeCalFromList.start_time || activeCalFromList.start_at, tz);
      const end = fmtShortTime(activeCalFromList.end_local || activeCalFromList.end_time || activeCalFromList.end_at, tz);
      return {
        stateLabel: "进行中",
        isLive: true,
        windowStr: start && end ? `${start}–${end}` : start,
        title: String(activeCalFromList.title || activeCalFromList.summary || activeCalFromList.activity || "今日日程").trim(),
        placeLabel: String(activeCalFromList.room_name || activeCalFromList.place_name || activeCalFromList.location || "").trim(),
        progressLabel,
        source: "companion_schedule",
      };
    }
    const nextCal = todayCal.find((it) => isUpcomingStatus(it.status));
    if (nextCal) {
      const start = fmtShortTime(nextCal.start_local || nextCal.start_time || nextCal.start_at, tz);
      const end = fmtShortTime(nextCal.end_local || nextCal.end_time || nextCal.end_at, tz);
      const title = String(nextCal.title || nextCal.summary || nextCal.activity || "下一项日程").trim();
      const placeLabel = String(nextCal.room_name || nextCal.place_name || nextCal.location || snap.place_name || "").trim();
      return {
        stateLabel: "当前空闲 · 下一项",
        isLive: false,
        windowStr: start || (start && end ? `${start}–${end}` : ""),
        title,
        placeLabel: placeLabel === title ? "" : placeLabel,
        progressLabel,
        source: "companion_schedule",
      };
    }
    if (doneCount >= totalCount && totalCount > 0) {
      return {
        stateLabel: "当前空闲",
        isLive: false,
        windowStr: "",
        title: "今日日程已全部完成",
        placeLabel: String(snap.place_name || "").trim(),
        progressLabel,
        source: "companion_schedule",
      };
    }
  }

  // Fallback onto local itinerary_legs (NEVER accept a zombie departed leg when presence is not commuting!)
  const liveLeg =
    list.find((l) => l.source === "companion_schedule" && (l.status === "arrived" || isVerifiedDeparted(l))) ||
    list.find((l) => l.status === "arrived" || isVerifiedDeparted(l));
  const nextLeg = !liveLeg ? list.find((l) => l.status === "planned") : null;
  const chosen = liveLeg || nextLeg;
  if (!chosen) return null;

  const start = fmtShortTime(chosen.departure_local || chosen.planned_depart_at || chosen.start_at, tz);
  let end = fmtShortTime(chosen.end_local || chosen.end_at, tz);
  if (!end && start && Number.isFinite(Number(chosen.dwell_minutes)) && Number(chosen.dwell_minutes) > 0) {
    const [hh, mm] = start.split(":").map(Number);
    if (Number.isFinite(hh) && Number.isFinite(mm)) {
      const totalMin = (hh * 60 + mm + Number(chosen.dwell_minutes)) % (24 * 60);
      end = `${String(Math.floor(totalMin / 60)).padStart(2, "0")}:${String(totalMin % 60).padStart(2, "0")}`;
    }
  }
  const windowStr = start && end ? `${start}–${end}` : start;
  const title = String(chosen.title || chosen.place_name || "今日行程").trim();
  const placeLabel = chosen.room_name
    ? `${chosen.place_name || ""}${chosen.place_name ? " · " : ""}${chosen.room_name}`
    : String(chosen.place_name || "").trim();
  const isHostIdleGap = !liveLeg && chosen.source === "companion_schedule";

  return {
    stateLabel: chosen.status === "departed"
      ? "前往中"
      : chosen.status === "arrived"
        ? "进行中"
        : isHostIdleGap
          ? "当前空闲 · 下一项"
          : "下一项",
    isLive: chosen.status === "arrived" || chosen.status === "departed",
    windowStr: isHostIdleGap ? (start || windowStr) : windowStr,
    title,
    placeLabel: placeLabel === title ? "" : placeLabel,
    progressLabel,
    source: chosen.source || "autonomous_daily",
  };
}

export function renderActiveScheduleBanner(el, state, legs = [], { onClickBanner = null } = {}) {
  if (!el) return null;
  const item = resolveActiveScheduleBanner(state, legs);
  if (!item) {
    el.hidden = true;
    el.innerHTML = "";
    return null;
  }
  el.hidden = false;
  el.classList?.toggle?.("is-live", item.isLive);
  const timePart = item.windowStr ? `<span class="mc-asb-time">${esc(item.windowStr)}</span>` : "";
  const progPart = item.progressLabel ? `<span class="mc-asb-progress">${esc(item.progressLabel)}</span>` : "";
  const placePart = item.placeLabel ? `<div class="mc-asb-place">${esc(item.placeLabel)}</div>` : "";
  el.innerHTML = `
    <button type="button" class="mc-asb-btn" title="查看今日完整行程安排">
      <span class="mc-asb-top">
        <span class="mc-asb-dot" aria-hidden="true"></span>
        <span class="mc-asb-state">${esc(item.stateLabel)}</span>
        ${timePart}
        ${progPart}
      </span>
      <span class="mc-asb-title">${esc(item.title)}</span>
      ${placePart}
    </button>
  `;
  const btn = el.querySelector?.(".mc-asb-btn");
  if (btn && typeof onClickBanner === "function") {
    btn.addEventListener("click", () => onClickBanner(item));
  }
  return item;
}

export function createSidebarScheduleDualTabHelper(ui) {
  let activeTab = "routes";
  let manual = false;
  let cachedLegs = [];
  const setTab = (tab, { isManual = false, scroll = false } = {}) => {
    if (isManual) manual = true;
    activeTab = applySidebarDualTab(tab, { isGroup: ui?.state?.scope === "group" });
    if (scroll && typeof document !== "undefined") {
      document.getElementById("sidebar-schedule-route-card")?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    }
    return activeTab;
  };
  if (typeof document !== "undefined") {
    document.querySelectorAll?.("[data-sidebar-tab]")?.forEach?.((btn) => {
      btn.addEventListener("click", () => {
        setTab(btn.getAttribute("data-sidebar-tab") === "itinerary" ? "itinerary" : "routes", { isManual: true });
      });
    });
  }
  return {
    getTab: () => activeTab,
    setTab,
    sync(state = ui?.state, legs = cachedLegs) {
      if (Array.isArray(legs)) cachedLegs = legs;
      if (!state || typeof document === "undefined") return;
      renderActiveScheduleBanner(document.getElementById("sidebar-active-schedule-banner"), state, cachedLegs, {
        onClickBanner: () => setTab("itinerary", { isManual: true, scroll: true }),
      });
      const hasSchedule = Boolean(
        state.scene_snapshot?.active_calendar_item ||
        (Array.isArray(state.scene_snapshot?.today_calendar_items) && state.scene_snapshot.today_calendar_items.length > 0) ||
        cachedLegs.some((l) => l && l.status !== "cancelled")
      );
      if (!manual && state.scope !== "group") activeTab = applySidebarDualTab(hasSchedule ? "itinerary" : "routes", { isGroup: false });
      else applySidebarDualTab(activeTab, { isGroup: state.scope === "group" });
    },
  };
}

/**
 * 打开顶栏四态联动诊断磨砂轻浮卡（逐项绿/灰灯 + 前往小屋调整授权 + 立即同步）。
 */
export function openLinkageDiagnosticPopover(
  anchorEl,
  state,
  { onNavigateCottage = null, onSyncNow = null, onApplyStandardPreset = null, onOpenWeatherSettings = null, onClose = null } = {}
) {
  if (typeof document === "undefined" || !document.body) return null;
  const existing = document.getElementById("mc-linkage-popover");
  if (existing) {
    existing._mcClose?.();
    return null;
  }

  const pop = document.createElement("div");
  pop.id = "mc-linkage-popover";
  pop.className = "mc-linkage-popover";
  pop.setAttribute("role", "dialog");
  pop.setAttribute("aria-label", "陪伴小屋联动诊断");

  let syncing = false;
  let applyingPreset = false;
  const renderBody = (st) => {
    const diag = resolveLinkageDiagnostics(st);
    const rowsHtml = diag.items
      .map(
        (it) => `
          <div class="mc-lp-item ${it.ok ? "is-ok" : it.optional ? "is-optional" : "is-off"}" data-linkage-item="${esc(it.id)}">
            <span class="mc-lp-dot" aria-hidden="true"></span>
            <span class="mc-lp-label">${esc(it.label)}</span>
            <span class="mc-lp-detail" title="${esc(it.detail)}">${esc(it.detail)}</span>
          </div>
        `
      )
      .join("");
    const extList = Array.isArray(diag.extendedItems)
      ? diag.extendedItems.filter((it) => it && it.capKey !== "device_context.read")
      : [];
    const extGranted = extList.filter((it) => it.ok).length;
    const extRowsHtml = extList
      .map(
        (it) => `
          <div class="mc-lp-item ${it.ok ? "is-ok" : (it.optional || it.status === "unavailable") ? "is-optional" : "is-off"}" data-linkage-ext-item="${esc(it.id)}">
            <span class="mc-lp-dot" aria-hidden="true"></span>
            <span class="mc-lp-label">${esc(it.label)}</span>
            <span class="mc-lp-detail" title="${esc(it.detail)}">${esc(it.detail)}</span>
          </div>
        `
      )
      .join("");
    const showAuthGuide = diag.connected && (diag.status === "pending_authorization" || diag.status === "partial");
    const authGuideHtml = showAuthGuide
      ? `<details class="mc-auth-guide-details" id="mc-linkage-auth-guide"${diag.status === "pending_authorization" ? " open" : ""}>
           <summary class="mc-auth-guide-summary">📖 30 秒开启陪伴授权（含官方 7.6.x 小技巧）</summary>
           <ol class="mc-auth-guide-steps">
             <li>打开陪伴小屋：若「行动」页顶部看不到「配置范围」下拉框（官方 7.6.x 常见），先点左侧 <strong>「感知」或「决策」</strong>，在顶部把配置范围从「角色通用默认」切换为你的具体 <strong>私聊窗口</strong>（通配路由 <code>*</code> 不可授权）。</li>
             <li>切回左侧 <strong>「能力配置 → 行动 → 外部插件授权」</strong>，在「选择扩展」中点选 <strong>「陪伴地图」</strong>。</li>
             <li>点击 <strong>「勾选推荐同频」</strong>（纯 QQ 勾选基础 4 项即可绿灯联动；用手机端定位再按需勾选手机定位），最后点 <strong>「保存授权」</strong>，回地图即自动生效。</li>
           </ol>
         </details>`
      : "";
    const showPresetBtn = diag.connected && (diag.status !== "full" || diag.missingStandardCount > 0);
    pop.innerHTML = `
      <div class="mc-lp-head">
        <div class="mc-lp-title-wrap">
          <span class="mc-lp-status-pill ${esc(diag.cls)}">
            <span class="mc-lp-pill-dot" aria-hidden="true"></span>
            ${esc(diag.badgeLabel)}
          </span>
          <span class="mc-lp-count">核心 ${diag.coreGrantedCount}/${diag.coreTotalCount} · 进阶 ${extGranted}/${extList.length}</span>
        </div>
        <button type="button" class="mc-lp-close" aria-label="关闭诊断">✕</button>
      </div>
      <p class="mc-lp-summary">${esc(diag.summary)}</p>
      ${authGuideHtml}
      <div class="mc-lp-list">${rowsHtml}</div>
      ${
        extList.length
          ? `<details class="mc-lp-ext-group"${diag.missingStandardCount > 0 && diag.status !== "pending_authorization" ? " open" : ""}>
               <summary class="mc-lp-ext-summary">进阶与自主联动能力（${extGranted}/${extList.length} 已授权）</summary>
               <div class="mc-lp-list mc-lp-ext-list">${extRowsHtml}</div>
             </details>`
          : ""
      }
      <div class="mc-lp-actions">
        ${
          showPresetBtn
            ? `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-linkage-apply-standard" ${applyingPreset ? "disabled" : ""}>${applyingPreset ? "准备中…" : "✨ 一键开启「标准陪伴联动」"}</button>`
            : ""
        }
        <button type="button" class="mc-btn ${showPresetBtn ? "mc-btn-quiet" : "mc-btn-primary"} mc-btn-sm" id="btn-linkage-open-cottage">前往陪伴小屋调整授权 →</button>
        ${String(st?.scope || "").toLowerCase() === "group" ? "" : `<button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-linkage-weather-settings">🌦️ 天气同步设置</button>`}
        <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-linkage-sync-now" ${syncing ? "disabled" : ""}>${syncing ? "同步中…" : "立即同步"}</button>
      </div>
    `;
    pop.querySelector(".mc-lp-close")?.addEventListener("click", closePop);
    pop.querySelector("#btn-linkage-weather-settings")?.addEventListener("click", () => {
      closePop();
      onOpenWeatherSettings?.();
    });
    pop.querySelector("#btn-linkage-apply-standard")?.addEventListener("click", async () => {
      if (applyingPreset) return;
      applyingPreset = true;
      renderBody(st);
      try {
        if (typeof onApplyStandardPreset === "function") {
          const nextState = await onApplyStandardPreset("standard");
          applyingPreset = false;
          if (pop.isConnected !== false) renderBody(nextState || st);
        } else {
          applyingPreset = false;
          closePop();
          onNavigateCottage?.();
        }
      } catch (_) {
        applyingPreset = false;
        if (pop.isConnected !== false) renderBody(st);
      }
    });
    pop.querySelector("#btn-linkage-open-cottage")?.addEventListener("click", () => {
      closePop();
      onNavigateCottage?.();
    });
    pop.querySelector("#btn-linkage-sync-now")?.addEventListener("click", async () => {
      if (syncing) return;
      syncing = true;
      renderBody(st);
      try {
        const nextState = await onSyncNow?.();
        syncing = false;
        if (pop.isConnected !== false) renderBody(nextState || st);
      } catch (_) {
        syncing = false;
        if (pop.isConnected !== false) renderBody(st);
      }
    });
  };

  const positionPopover = () => {
    if (typeof anchorEl?.getBoundingClientRect !== "function" || !pop.style) return;
    const rect = anchorEl.getBoundingClientRect();
    const vw = typeof window !== "undefined" ? window.innerWidth || 1280 : 1280;
    const width = Math.min(340, Math.max(260, vw - 24));
    const left = Math.max(12, Math.min(rect.left || 14, vw - width - 12));
    const top = Math.max(44, (rect.bottom || 52) + 8);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  };

  const popAc = typeof AbortController === "function" ? new AbortController() : null;
  const closePop = () => {
    popAc?.abort?.();
    document.removeEventListener?.("keydown", onKey);
    document.removeEventListener?.("click", onOutside, true);
    if (typeof window !== "undefined") window.removeEventListener?.("resize", positionPopover);
    anchorEl?.setAttribute?.("aria-expanded", "false");
    pop.remove?.();
    onClose?.();
  };
  const onKey = (ev) => {
    if (isImeEventGuarded(ev)) return;
    if (ev?.key === "Escape") {
      closePop();
      anchorEl?.focus?.();
    }
  };
  const onOutside = (ev) => {
    const t = ev?.target;
    if (!t) return;
    if (pop.contains?.(t) || anchorEl?.contains?.(t)) return;
    closePop();
  };

  pop._mcClose = closePop;
  pop.dispose = closePop;
  pop._mcUpdate = (nextState) => renderBody(nextState);
  pop.setAttribute("tabindex", "-1");
  renderBody(state);
  positionPopover();

  anchorEl?.setAttribute?.("aria-expanded", "true");
  document.addEventListener?.("keydown", onKey, popAc ? { signal: popAc.signal } : undefined);
  document.addEventListener?.("click", onOutside, popAc ? { capture: true, signal: popAc.signal } : true);
  if (typeof window !== "undefined") {
    window.addEventListener?.("resize", positionPopover, popAc ? { passive: true, signal: popAc.signal } : { passive: true });
  }
  document.body.appendChild(pop);
  pop.focus?.({ preventScroll: true });
  return pop;
}

/**
 * 陪伴地图 · 设置面板表单值同步器 (settings-form-renderer.js)
 * 从 ui-panels.js 拆出以精简首屏 boot-shell，仅在打开设置弹窗时按需加载。
 */

import { displayTheme } from "./theme-core.js";
import { apiClient, resolveSafeAvatarSrc } from "./api-client.js";
import { store } from "./state-store.js";
import { renderAvatarSyncStatus, formatUnifiedTemp } from "./linkage-diagnostics.js";

function esc(str) {
  return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

export function normalizeSecretInput(raw) {
  let s = String(raw ?? "").trim();
  if (/^bearer\s+/i.test(s)) s = s.replace(/^bearer\s+/i, "").trim();
  return s;
}

export function isBareOpenAiBaseUrl(rawUrl) {
  const s = String(rawUrl ?? "").trim();
  if (!/^https?:\/\/[^/?#]+\/?$/i.test(s)) return false;
  try {
    const u = new URL(s);
    return (u.protocol === "http:" || u.protocol === "https:") && (!u.pathname || u.pathname === "/");
  } catch (_) {
    return false;
  }
}

/**
 * 同步独立生图密钥的四态视觉胶囊、本地草稿显隐眼、显式清除开关与非破坏式 URL 提示。
 * 四态：未配置 / ✓ 已保存 · sk-••••xxxx / ● 待保存新密钥 · 点击保存生效 / ⚠ 保存后清除
 */
export function syncCustomImageSecretUi(config = {}, { readOnly = false } = {}) {
  if (typeof document === "undefined") return null;
  const keyInput = document.getElementById("settings-custom-image-key");
  const urlInput = document.getElementById("settings-custom-image-url");
  const pill = document.getElementById("settings-custom-image-key-pill");
  const eyeBtn = document.getElementById("btn-toggle-custom-image-key-vis");
  const clearWrap = document.getElementById("settings-clear-custom-image-key-wrap");
  const clearCheck = document.getElementById("settings-clear-custom-image-key");
  const v1Hint = document.getElementById("settings-custom-image-url-v1-hint");
  const changeHint = document.getElementById("settings-custom-image-url-change-hint");

  const keySet = Boolean(
    config?.custom_image_api_key_set ??
      (config?.custom_image_api_configured && !config?.custom_image_api_key_cleared)
  );
  const keyHint = String(config?.custom_image_api_key_hint || "").trim();
  if (clearWrap) clearWrap.hidden = !keySet;
  if (clearCheck && !keySet) clearCheck.checked = false;
  const clearChecked = Boolean(keySet && clearCheck?.checked);
  const draftVal = normalizeSecretInput(keyInput?.value || "");

  let stateKey = "empty";
  if (clearChecked) {
    stateKey = "clearing";
  } else if (draftVal) {
    stateKey = "draft";
  } else if (keySet) {
    stateKey = "saved";
  }

  if (pill) {
    if (stateKey === "clearing") {
      pill.textContent = "⚠ 保存后清除";
      pill.className = "mc-secret-pill is-warn";
    } else if (stateKey === "draft") {
      pill.textContent = "● 待保存新密钥 · 点击保存生效";
      pill.className = "mc-secret-pill is-draft";
    } else if (stateKey === "saved") {
      pill.textContent = keyHint ? `✓ 已保存 · ${keyHint}` : "✓ 已保存";
      pill.className = "mc-secret-pill is-saved";
    } else {
      pill.textContent = "未配置";
      pill.className = "mc-secret-pill is-empty";
    }
    pill.dataset.secretState = stateKey;
  }

  if (keyInput) {
    keyInput.placeholder =
      stateKey === "clearing"
        ? "已勾选清除；取消勾选可重新输入新密钥"
        : keySet
          ? "已保存密钥，留空保持不变；输入新密钥以替换"
          : "未配置；粘贴 API Key 后点击保存";
    if (!readOnly) keyInput.disabled = clearChecked;
    if (!draftVal || clearChecked) {
      if (keyInput.type !== "password") keyInput.type = "password";
    }
  }

  if (eyeBtn) {
    const showEye = Boolean(draftVal && !clearChecked && !readOnly);
    eyeBtn.hidden = !showEye;
    const revealed = showEye && keyInput?.type === "text";
    eyeBtn.setAttribute("aria-pressed", String(revealed));
    eyeBtn.textContent = revealed ? "🙈" : "👁";
  }

  const currentUrl = String(urlInput?.value ?? config?.custom_image_api_url ?? "").trim();
  if (v1Hint) {
    v1Hint.hidden = !isBareOpenAiBaseUrl(currentUrl);
  }
  if (changeHint) {
    const savedUrl = String(config?.custom_image_api_url || "").trim().replace(/\/+$/, "");
    const nextUrl = currentUrl.replace(/\/+$/, "");
    changeHint.hidden = !(keySet && !clearChecked && !draftVal && savedUrl && nextUrl && nextUrl !== savedUrl);
  }

  return { stateKey, keySet, keyHint, clearChecked, hasDraft: Boolean(draftVal) };
}

export function renderWeatherSyncCard(state = {}, { forceForm = false, freezeForm = false } = {}) {
  if (typeof document === "undefined") return null;
  const section = document.getElementById("settings-weather-sync-section");
  if (!section) return null;
  const cfg = state?.config || {};
  const diag = state?.weather_diagnostics && typeof state.weather_diagnostics === "object"
    ? state.weather_diagnostics
    : null;
  const snap = state?.scene_snapshot || {};
  const activeW = diag?.active_weather || {
    condition: diag?.active_condition ?? snap.weather?.condition,
    temperature_c: diag?.active_temperature_c ?? snap.weather?.temperature_c,
  };
  const hostW = diag?.companion_weather || (
    diag?.host_weather_present || diag?.host_condition || diag?.host_location
      ? {
          city: diag?.host_location || "",
          condition: diag?.host_condition || "",
          temperature_c: diag?.host_temperature_c ?? null,
        }
      : null
  );
  const mode = String(diag?.mode || cfg.weather_sync_mode || "auto_match").trim().toLowerCase();
  const safeMode = ["auto_match", "follow_companion", "open_meteo_only"].includes(mode) ? mode : "auto_match";

  const modeSel = document.getElementById("settings-weather-sync-mode");
  if (modeSel && (!freezeForm || forceForm) && (forceForm || document.activeElement !== modeSel)) {
    modeSel.value = safeMode;
  }

  const badge = document.getElementById("settings-weather-sync-badge");
  const status = String(diag?.match_status || "").trim();
  const srcCode = String(diag?.active_source_code || "").trim();
  const needsAuth = Boolean(diag?.needs_cottage_auth || status === "permission_missing" || status === "permission_denied");
  const isWarnStatus = needsAuth || [
    "city_mismatch",
    "station_mismatch",
    "host_weather_empty",
    "host_weather_stale",
    "companion_no_weather",
    "offline_fallback",
    "standalone_offline",
  ].includes(status) || srcCode === "fallback";
  if (badge) {
    const label = diag?.status_badge || (srcCode === "host" ? "与陪伴小屋同源" : srcCode === "live" ? "实时公开天气" : "等待同步");
    const isOk = status === "synced_from_companion" || (!isWarnStatus && (srcCode === "live" || srcCode === "host"));
    badge.textContent = label;
    badge.className = `mc-badge ${isOk ? "mc-badge-ok" : isWarnStatus ? "mc-badge-warn" : ""}`;
  }

  const summaryEl = document.getElementById("settings-weather-sync-summary");
  if (summaryEl) {
    const mapCity = String(diag?.map_city || snap.city || snap.place_name || "当前地点").trim();
    const mapCond = String(activeW.condition || "晴").trim();
    const mapTemp = formatUnifiedTemp(activeW.temperature_c);
    const mapPart = `地图当前：${mapCity} · ${mapCond}${mapTemp ? ` ${mapTemp}` : ""}`;
    let hostPart = "";
    if (hostW && (hostW.condition || hostW.city)) {
      const hCity = String(hostW.city || "陪伴城市").trim();
      const hTemp = formatUnifiedTemp(hostW.temperature_c);
      hostPart = ` ｜ 陪伴小屋：${hCity}${hostW.condition ? ` · ${hostW.condition}` : ""}${hTemp ? ` ${hTemp}` : ""}`;
    } else if (diag?.companion_connected === false) {
      hostPart = " ｜ 陪伴小屋：未连接（独立模式）";
    } else if (diag) {
      hostPart = " ｜ 陪伴小屋：暂无缓存天气";
    }
    summaryEl.textContent = `${mapPart}${hostPart}`;
  }

  const diagEl = document.getElementById("settings-weather-sync-diagnosis");
  if (diagEl) {
    const text = String(diag?.diagnosis_zh || diag?.reason_zh || "").trim() ||
      (safeMode === "follow_companion"
        ? "当前已开启「始终跟随陪伴小屋天气」，点下方按钮可立即测试并刷新。"
        : "点击「立即同步并测试天气」可一键拉取最新实况并核对与陪伴小屋的同步状态。");
    diagEl.textContent = text;
    const isOk = status === "synced_from_companion" || (!isWarnStatus && srcCode === "live");
    diagEl.classList?.toggle?.("is-warn", Boolean(isWarnStatus));
    diagEl.classList?.toggle?.("is-ok", Boolean(!isWarnStatus && isOk));
  }

  const followBtn = document.getElementById("btn-weather-follow-companion");
  if (followBtn) {
    const canSwitch = Boolean(diag?.can_switch_follow_companion && safeMode !== "follow_companion" && state?.scope === "private");
    followBtn.hidden = !canSwitch;
  }

  const cottageBtn = document.getElementById("btn-weather-open-cottage");
  if (cottageBtn) {
    cottageBtn.hidden = state?.scope !== "private";
    cottageBtn.textContent = needsAuth
      ? "🔐 前往陪伴小屋开启授权 →"
      : "🏡 前往陪伴小屋调天气 →";
    if (cottageBtn.dataset) cottageBtn.dataset.cottageTarget = needsAuth ? "auth" : "weather";
  }

  return { mode: safeMode, status, srcCode };
}

export function renderSettingsFormValues(ui, state, { forceForm = false } = {}) {
  if (!state || typeof document === "undefined") return;
  if (!document.getElementById("modal-settings")) return;
  const cfg = state.config || {};
  const freezeForm = !forceForm && ui.isSettingsModalOpen();
  const activeTheme = displayTheme(state);

  document.querySelectorAll("[data-pick-theme]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.getAttribute("data-pick-theme") === activeTheme);
  });

  if (!freezeForm) {
    const setVal = (id, v) => {
      const el = document.getElementById(id);
      if (el && (forceForm || document.activeElement !== el)) el.value = v ?? "";
    };
    setVal("settings-engine-tier", cfg.map_engine_tier || "auto");
    setVal("settings-default-map-style", cfg.default_map_style || "3d_buildings");
    setVal("settings-route-line-mode", state.ui_prefs?.route_line_mode || cfg.route_line_mode || "arc_3d");
    setVal("settings-realism", String(cfg.commute_realism_level ?? 1));
    setVal("settings-world-familiarity", state.world?.world_familiarity || cfg.world_familiarity || "mostly_known");
    setVal("settings-home-city", cfg.user_home_city || "");
    setVal("settings-home-tz", cfg.user_home_timezone || state.user_home?.timezone || "Asia/Shanghai");
    setVal("settings-role-tz-mode", cfg.role_timezone_mode || "follow_user");
    const homeConfigured = Boolean(cfg.user_home_city || state.user_home?.city_configured);
    setVal("settings-home-lat", homeConfigured ? (cfg.user_home_lat ?? state.user_home?.lat ?? "") : (cfg.user_home_lat ?? ""));
    setVal("settings-home-lng", homeConfigured ? (cfg.user_home_lng ?? state.user_home?.lng ?? "") : (cfg.user_home_lng ?? ""));
    setVal("settings-proxy-url", cfg.proxy_url ?? cfg.http_proxy ?? "");
    const bypassArr = Array.isArray(cfg.proxy_bypass_domains)
      ? cfg.proxy_bypass_domains
      : ["localhost", "127.0.0.1", "::1", ".amap.com", "restapi.amap.com"];
    setVal("settings-proxy-bypass", bypassArr.join(", "));
    setVal("settings-avatar-mode", cfg.character_avatar_mode || state.avatar?.mode || "auto_sync");
    setVal("settings-avatar-url", cfg.character_avatar_url ?? state.avatar?.custom_url ?? "");
    setVal("settings-custom-image-url", cfg.custom_image_api_url || "");
    setVal("settings-custom-image-model", cfg.custom_image_model || "");
    syncCustomImageSecretUi(cfg, { readOnly: state.scope !== "private" });
  }
  renderWeatherSyncCard(state, { forceForm, freezeForm });

  const brandCustom = Boolean(state.brand_icon?.custom);
  const brandSrc =
    String(state.resolvedBrandIconSrc || "").trim() ||
    (brandCustom && typeof apiClient?.getBrandIconImageUrl === "function"
      ? apiClient.getBrandIconImageUrl(state.brand_icon?.version) || "./assets/plugin-icon.png"
      : "./assets/plugin-icon.png");
  ui._syncBrandIconDom?.(brandSrc);
  const brandBadge = document.getElementById("settings-brand-icon-badge");
  const brandStatus = document.getElementById("settings-brand-icon-status");
  if (brandBadge) {
    brandBadge.textContent = brandCustom ? "已使用自定义图标" : "内置默认图标";
    brandBadge.className = `mc-badge ${brandCustom ? "mc-badge-ok" : ""}`;
  }
  if (brandStatus) {
    brandStatus.textContent = brandCustom
      ? "当前左上角展示你的自定义插件图标（已开启首帧无闪烁缓存），点「恢复默认图标」可随时还原。"
      : "当前使用默认插件图标；支持上传 PNG / JPEG / WebP（≤ 5 MB），点击左上角图标亦可直达更换。";
  }

  const roleName = state.scene_snapshot?.role_name || state.world?.role_name || "你的伙伴";
  const avatarSrc = resolveSafeAvatarSrc(state, state.scene_snapshot, apiClient);
  ui._renderAvatarNode(document.getElementById("settings-avatar-preview"), avatarSrc, roleName);
  const avBadge = document.getElementById("settings-avatar-badge");
  const avStatus = document.getElementById("settings-avatar-status");
  const avSource = state.avatar?.source || "monogram";
  const avDetail = state.avatar?.source_detail || "";
  if (avBadge) {
    const sourceText =
      avSource === "companion_sync"
        ? avDetail === "role_profile" || avDetail.includes("角色档案")
          ? "已同步角色档案头像"
          : "已同步陪伴头像"
        : avSource === "custom_upload"
        ? "自定义本地上传"
        : avSource === "custom_url"
        ? "自定义图片链接"
        : "首字徽章";
    avBadge.textContent = sourceText;
    avBadge.className = `mc-badge ${avSource === "monogram" ? "" : "mc-badge-ok"}`;
  }
  if (avStatus) {
    renderAvatarSyncStatus(avStatus, ui.state || state, { onOpenCottageAuth: () => ui.callbacks.onOpenCottageAuth?.() });
  }

  const proxyBadge = document.getElementById("settings-proxy-badge");
  if (proxyBadge) {
    const pUrl = String(cfg.proxy_url ?? cfg.http_proxy ?? "").trim();
    const reachable = Boolean(state.engine_status?.proxy_reachable);
    if (pUrl || cfg.proxy_configured) {
      proxyBadge.textContent = reachable ? "代理已就绪" : "已填代理";
      proxyBadge.className = `mc-badge ${reachable ? "mc-badge-ok" : "mc-badge-warn"}`;
    } else {
      proxyBadge.textContent = reachable ? "系统代理可用" : "自动检测/直连";
      proxyBadge.className = `mc-badge ${reachable ? "mc-badge-ok" : ""}`;
    }
  }

  if (!freezeForm) {
    const autoArtCheck = document.getElementById("settings-auto-scene-art");
    if (autoArtCheck) autoArtCheck.checked = Boolean(cfg.scene_auto_generate ?? cfg.auto_generate_scene_art);
    const autoCooldownEl = document.getElementById("settings-scene-auto-cooldown");
    if (autoCooldownEl) autoCooldownEl.value = String(cfg.scene_auto_generate_cooldown_minutes ?? 30);
    const autoDailyEl = document.getElementById("settings-scene-auto-daily-limit");
    if (autoDailyEl) autoDailyEl.value = String(cfg.scene_auto_generate_daily_limit ?? 8);
    const autoGateEl = document.getElementById("settings-scene-auto-decision-gate");
    if (autoGateEl) autoGateEl.value = String(cfg.scene_auto_decision_gate || "auto_jev") === "off" ? "off" : "auto_jev";
    const liteCheck = document.getElementById("settings-lite-mode");
    if (liteCheck) liteCheck.checked = Boolean(cfg.lite_performance_mode);
  }

  const quota = state.quota || {};
  const used = Number(quota.used_count ?? 0);
  const cap = Math.max(1, Number(quota.hard_cap ?? cfg.google_3d_monthly_cap ?? 800));
  const pct = Math.min(100, Math.round((used / cap) * 100));

  const badge = document.getElementById("settings-fuse-badge");
  const fill = document.getElementById("settings-fuse-fill");
  if (badge) {
    badge.textContent = `${used} / ${cap} 会话`;
    badge.className = `mc-badge ${pct >= 100 ? "mc-badge-risk" : pct >= 80 ? "mc-badge-warn" : "mc-badge-ok"}`;
  }
  if (fill) {
    fill.style.width = `${pct}%`;
    fill.className = `mc-fuse-fill${pct >= 100 ? " is-tripped" : pct >= 80 ? " is-warn" : ""}`;
  }

  const amapNote = document.getElementById("settings-amap-proxy-note");
  if (amapNote) {
    const proxyReady = Boolean(state.engine_status?.tiers?.tier2_china_direct?.amap_proxy_available || cfg.amap_proxy_available);
    amapNote.hidden = !proxyReady;
  }
  if (!freezeForm) ui.callbacks.onSyncModelSettings?.(state);
}

export function renderWorkshopDrawer(ui, state) {
  const select = document.getElementById("workshop-world-select");
  if (select && (ui._worldOptions !== state.worlds || ui._worldPresets !== state.presets || ui._worldTarget !== store.target)) {
    ui._worldOptions = state.worlds;
    ui._worldPresets = state.presets;
    ui._worldTarget = store.target;
    select.replaceChildren();
    const worlds = state.worlds || [];
    const add = (kind, label, rows) => {
      if (!rows.length) return;
      const group = document.createElement("optgroup");
      group.label = label;
      for (const row of rows) {
        const id = kind === "world" ? row.world_id : row.preset_id || row.template_id;
        if (!id) continue;
        const option = new Option(row.name || id, id, false, kind === "world" && id === store.target.world_id);
        option.dataset.kind = kind;
        group.appendChild(option);
      }
      select.appendChild(group);
    };
    add("world", "已载入世界", worlds);
    const existing = new Set(worlds.map((w) => w.world_id));
    add("preset", "开箱预设包", (state.presets || []).filter((p) => !existing.has(p.preset_id || p.template_id)));
    select.disabled = state.scope !== "private" || !!ui._photoPinAppRef?._switching;
  }

  const dragBtn = document.getElementById("btn-toggle-drag-edit");
  if (dragBtn) {
    dragBtn.classList.toggle("is-active", Boolean(state.workshopEditMode));
    dragBtn.textContent = state.workshopEditMode ? "✅ 退出拖拽编辑" : "✋ 开启拖拽编辑";
  }
  document.getElementById("fab-drag-edit")?.classList.toggle("is-active", Boolean(state.workshopEditMode));
  const connBtn = document.getElementById("btn-toggle-connect-mode");
  if (connBtn) {
    connBtn.classList.toggle("is-active", Boolean(state.connectingFromPlaceId));
    connBtn.textContent = state.connectingFromPlaceId ? "🔗 取消连线模式" : "🔗 连接路线模式";
  }

  const placeList = document.getElementById("workshop-place-list");
  const placeCount = document.getElementById("workshop-place-count");
  const places = state.places || [];
  if (placeCount) placeCount.textContent = `${places.length} 处`;
  const calBtn = document.getElementById("btn-calibrate-world-places");
  if (calBtn) calBtn.hidden = state.world?.mode === "custom" || !places.length;
  if (placeList && (ui._workshopPlaces !== places || ui._placeTarget !== store.target)) {
    ui._workshopPlaces = places;
    const target = (ui._placeTarget = store.target);
    placeList.innerHTML = places
      .map(
        (p) => `
        <div class="mc-dest-item">
          <div class="mc-dest-info">
            <div class="mc-dest-name">${esc(p.name)}</div>
            <div class="mc-dest-meta">${esc(p.city || p.region_name || "")} · ${esc(p.kind || "地标")}</div>
          </div>
          <button type="button" class="mc-btn mc-btn-sm" data-edit-place="${esc(p.place_id)}">编辑</button>
        </div>
      `
      )
      .join("");
    placeList.querySelectorAll("[data-edit-place]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = places.find((item) => item.place_id === btn.getAttribute("data-edit-place"));
        if (p && target === store.target && btn.isConnected) ui._photoPinAppRef?.placeEditor?.edit(p);
      });
    });
  }
}

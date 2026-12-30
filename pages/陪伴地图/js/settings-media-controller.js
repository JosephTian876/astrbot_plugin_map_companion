/**
 * 陪伴地图 · 设置面板、品牌图标、角色头像、照片钉实景上传与同步控制器
 * ----------------------------------------------------------------------------
 * 保持 `app.js` 精炼模块化，将设置表单、左上角插件品牌图标上传/重置、
 * 角色头像自动同步/上传、系统代理连通测试以及地点照片钉（AI 生图 / 本地上传 / 陪伴生活照同步）
 * 统一封装于此。
 */

import { apiClient } from "./api-client.js";
import { bindSettingsForm, confirmDiscardUnsavedSettings } from "./settings-persistence.js";
import { renderWeatherSyncCard } from "./settings-form-renderer.js";
import { openCottageAuthAction } from "./linkage-diagnostics.js";
import { writeAvatar, receiveAvatarMode } from "./avatar-requests.js";
import { avatarBelongsTo } from "./avatar-state.js";
import { store } from "./state-store.js";
import { broadcastThemeChange, displayTheme, followsCottage, getThemeLabel, playThemeCrossfadeVeil, resolveCanonicalTheme } from "./ecosystem-bridge.js";

export function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export function downloadBase64File(base64, filename) {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  const blob = new Blob([bytes], { type: "application/zip" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename || "world.worldpack.zip";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ensurePhotoAutonomySettingsSection() {
  if (typeof document === "undefined") return null;
  let section = document.getElementById("settings-photo-autonomy-section");
  if (section) return section;
  const anchor = document.getElementById("settings-scene-auto-art-section");
  if (!anchor || !anchor.parentNode) return null;

  section = document.createElement("div");
  section.className = "mc-fuse-card";
  section.id = "settings-photo-autonomy-section";
  section.innerHTML = `
    <div class="mc-fuse-head">
      <span>📸 到达留影与角色自主分享</span>
      <span class="mc-badge">睡眠与群聊严格屏蔽</span>
    </div>
    <label style="display: flex; align-items: center; gap: 8px; cursor: pointer;">
      <input type="checkbox" id="settings-auto-photo-on-arrival" />
      <span class="mc-label">到达地点自动留影（跨地点抵达新地标时自动拍一张此刻实景并钉入地点照片钉，默认关闭）</span>
    </label>
    <div class="mc-field" style="margin-top: 8px;">
      <label class="mc-label" for="settings-autonomous-photo-share-mode">角色自主留影与分享策略</label>
      <select class="mc-select" id="settings-autonomous-photo-share-mode">
        <option value="proactive_budget">自主留影并择机发给用户（默认推荐 · 交由陪伴主插件预算决策）</option>
        <option value="pin_only">仅静默留影并钉入地图（不主动私聊发送）</option>
        <option value="off">关闭自主留影</option>
      </select>
    </div>
    <div class="mc-grid-2">
      <div class="mc-field">
        <label class="mc-label" for="settings-autonomous-photo-daily-limit">每日自主留影上限（次）</label>
        <input type="number" class="mc-input" id="settings-autonomous-photo-daily-limit" min="1" max="20" step="1" placeholder="2" />
      </div>
      <div class="mc-field">
        <label class="mc-label" for="settings-autonomous-photo-cooldown">自主留影冷却间隔（分钟）</label>
        <input type="number" class="mc-input" id="settings-autonomous-photo-cooldown" min="10" max="1440" step="5" placeholder="120" />
      </div>
    </div>
    <div class="mc-hint">仅在私聊视角下发生真实跨地点抵达且角色清醒时评估；未连接陪伴主插件时自动平滑降级为仅钉入地图。</div>
  `;
  anchor.insertAdjacentElement("afterend", section);
  return section;
}

export function syncPhotoAutonomySettingsControls(state = {}) {
  if (typeof document === "undefined") return;
  ensurePhotoAutonomySettingsSection();
  const cfg = state?.config || {};
  const arrCb = document.getElementById("settings-auto-photo-on-arrival");
  if (arrCb) arrCb.checked = Boolean(cfg.auto_photo_on_arrival);
  const modeSel = document.getElementById("settings-autonomous-photo-share-mode");
  if (modeSel) {
    const rawMode = String(cfg.autonomous_photo_share_mode || "proactive_budget").trim().toLowerCase();
    modeSel.value = ["off", "pin_only", "proactive_budget"].includes(rawMode) ? rawMode : "proactive_budget";
  }
  const limEl = document.getElementById("settings-autonomous-photo-daily-limit");
  if (limEl) limEl.value = String(cfg.autonomous_photo_daily_limit ?? 2);
  const cdEl = document.getElementById("settings-autonomous-photo-cooldown");
  if (cdEl) cdEl.value = String(cfg.autonomous_photo_cooldown_minutes ?? 120);
  const followCb = document.getElementById("settings-auto-follow-cottage");
  if (followCb) {
    const rawTheme = String(cfg.ui_theme_configured || cfg.ui_theme || "").trim().toLowerCase();
    followCb.checked = rawTheme === "auto_follow_cottage" || rawTheme === "auto" || rawTheme === "follow_cottage";
  }
}

export function openSettingsModal(app, sectionId = null) {
  const ui = app?.ui;
  ensurePhotoAutonomySettingsSection();
  if (!ui.isSettingsModalOpen()) syncPhotoAutonomySettingsControls(store.state);
  ui?.openModal?.("modal-settings");
  if (store.target.scope !== "private") return;
  app?.ensureUserAvatar?.()?.then?.((u) => u?.renderSettings?.(store.state)).catch?.(() => {});
  app?.ensureCinemaControllers?.();
  app?.offlinePacksUi?.refresh?.();
  app?.modelSettings?.refreshProviders?.();
  const target = store.target;
  apiClient.getWeatherStatus({ role_id: target.role_id, world_id: target.world_id })
    .then((res) => {
      if (target !== store.target || !res?.weather_diagnostics) return;
      store.applyLivePatch({ weather_diagnostics: res.weather_diagnostics }, "weather_status");
      renderWeatherSyncCard(store.state, { freezeForm: ui?.isSettingsModalOpen?.() });
    })
    .catch(() => {});
  if (sectionId) {
    requestAnimationFrame(() => {
      if (!ui?.isSettingsModalOpen?.()) return;
      const reduced = Boolean(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
      document.getElementById(sectionId)?.scrollIntoView?.({ behavior: reduced ? "auto" : "smooth", block: "center" });
    });
  }
}

export function bindSettingsAndMediaEvents(app) {
  if (!app || app._settingsMediaBound) return;
  app._settingsMediaBound = true;
  const { ui } = app;
  if (ui) ui._photoPinAppRef = app;
  ensurePhotoAutonomySettingsSection();
  syncPhotoAutonomySettingsControls(store.state);
  bindSettingsForm(app);
  store.subscribe?.((nextState, reason) => {
    if (ui.isSettingsModalOpen()) return;
    if (reason === "bootstrap" || reason === "settings_updated" || reason === "settings_update" || reason === "config") {
      syncPhotoAutonomySettingsControls(nextState);
    }
  });

  // ==================== 设置弹窗开关 & 滚动定位 ====================
  const openSettings = (sectionId = null) => openSettingsModal(app, sectionId);
  document.getElementById("btn-open-settings")?.addEventListener("click", () => openSettings());
  document.getElementById("btn-engine-status-pill")?.addEventListener("click", () => openSettings());
  document.getElementById("btn-brand-icon")?.addEventListener("click", () => openSettings("settings-brand-icon-section"));
  document.getElementById("sidebar-role-avatar")?.addEventListener("click", () => openSettings("settings-avatar-section"));
  const topLivePill = document.getElementById("topbar-live-pill");
  const openWeatherSettingsIfPrivate = () => {
    if (store.state.scope === "group") return;
    openSettings("settings-weather-sync-section");
  };
  topLivePill?.addEventListener("click", openWeatherSettingsIfPrivate);
  topLivePill?.addEventListener("keydown", (ev) => {
    if (store.state.scope === "group") return;
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      openWeatherSettingsIfPrivate();
    }
  });

  // ==================== 天气同步即时诊断 & 一键测试按钮 ====================
  const runWeatherSync = async (overrideMode = null) => {
    if (store.target.scope !== "private") {
      ui.toast("群聊视角仅可查看天气，请在私聊窗口同步或修改天气策略。", "warn");
      return;
    }
    const syncBtn = document.getElementById("btn-sync-weather-now");
    const followBtn = document.getElementById("btn-weather-follow-companion");
    const modeSel = document.getElementById("settings-weather-sync-mode");
    const mode = overrideMode || modeSel?.value || store.state.config?.weather_sync_mode || "auto_match";
    if (syncBtn) {
      syncBtn.disabled = true;
      syncBtn.textContent = "⏳ 正在同步并测试天气…";
    }
    if (followBtn) followBtn.disabled = true;
    try {
      const target = store.target;
      const res = await apiClient.syncWeather({
        role_id: target.role_id,
        world_id: target.world_id,
        mode,
      });
      if (target !== store.target) return;
      const patch = {};
      if (res?.weather_diagnostics) patch.weather_diagnostics = res.weather_diagnostics;
      if (res?.scene_snapshot) patch.scene_snapshot = res.scene_snapshot;
      if (res?.config) patch.config = res.config;
      if (Object.keys(patch).length) store.applyLivePatch(patch, "weather_sync");
      if (app.settingsSession && res?.config) {
        app.settingsSession.config = store.state.config;
        if (Number.isInteger(res.config.settings_revision)) {
          app.settingsSession.revision = res.config.settings_revision;
        }
        app.settingsSession.changed.delete("weather-sync-mode");
      }
      renderWeatherSyncCard(store.state, { forceForm: true });
      const tone = res?.weather_diagnostics?.match_status === "synced_from_companion" ||
        res?.weather_diagnostics?.active_source_code === "live"
        ? "info"
        : "warn";
      ui.toast(res?.message || "天气同步已完成。", tone, 4200);
    } catch (err) {
      ui.toast(err?.message || "天气同步失败，请稍后重试。", "risk");
    } finally {
      if (syncBtn) {
        syncBtn.disabled = false;
        syncBtn.textContent = "🔄 立即同步并测试天气";
      }
      if (followBtn) followBtn.disabled = false;
    }
  };
  document.getElementById("btn-sync-weather-now")?.addEventListener("click", () => runWeatherSync());
  document.getElementById("btn-weather-follow-companion")?.addEventListener("click", () => runWeatherSync("follow_companion"));
  document.getElementById("btn-weather-open-cottage")?.addEventListener("click", (ev) => {
    if (store.state?.scope !== "private") return;
    const isAuth = ev.currentTarget?.dataset?.cottageTarget === "auth";
    void openCottageAuthAction(app, store, {
      section: isAuth ? "action" : "perception",
      focus: isAuth ? "cep-auth" : "weather",
    });
  });

  const write = (kind, action, target = store.target) => writeAvatar(kind, target, async current => {
    try {
      await action(current, target);
    } catch (error) {
      if (current()) ui.toast(error.message || "图片操作失败，请重试。", "risk");
    }
  });

  for (const [kind, name] of [["role", "avatar"], ["brand", "brand-icon"]]) {
    const input = document.getElementById("settings-" + name + "-file");
    let recipient;
    document.getElementById("btn-upload-" + name)?.addEventListener("click", () => {
      recipient = store.target;
      input.click();
    });
    input?.addEventListener("change", () => {
      const file = input.files?.[0];
      input.value = "";
      if (!file || recipient !== store.target) return;
      if (file.size > 5 * 1024 * 1024) return ui.toast("请选择不超过 5 MB 的图片。", "risk");
      write(kind, async (active, target) => {
        const buffer = await file.arrayBuffer();
        if (!active()) return;
        const payload = { ...target, client_scope: store.state.client_scope || "", base64: arrayBufferToBase64(buffer), filename: file.name };
        const result = kind === "role" ? await apiClient.uploadAvatar({ ...payload, switch_to_custom: true }) :
          await apiClient.uploadBrandIcon(payload);
        if (!active()) return;
        const info = kind === "role" ? result?.avatar : result?.brand_icon;
        if (!result?.ok || !store.accepts(result) || !info?.etag || !(kind === "role"
          ? store.accepts(info) && avatarBelongsTo(info, target.role_id) && info.has_image && info.mode === "custom" : info.custom)) {
          throw new Error("未收到有效图片回执，请刷新核对。");
        }
        if (kind === "role") {
          receiveAvatarMode(app, result, "character_avatar_mode", "custom");
          store.applyAvatar(result.avatar, { isDashboardHost: apiClient.isDashboardHost });
          document.getElementById("settings-avatar-mode").value = "custom";
        } else store.applyBrandIcon(result.brand_icon, { isDashboardHost: apiClient.isDashboardHost });
        ui.toast(kind === "role" && result.cleanup_pending
          ? "已更新角色头像并切换全局模式，旧文件暂时无法清理。"
          : result.message || "图片已保存。");
      }, recipient);
    });
  }

  document.getElementById("btn-reset-brand-icon")?.addEventListener("click", () => write("brand", async active => {
    const result = await apiClient.resetBrandIcon({ ...store.target, client_scope: store.state.client_scope || "" });
    if (!active()) return;
    if (!result?.ok || !store.accepts(result) || result.brand_icon?.custom !== false) throw new Error("未确认恢复默认图标。");
    store.applyBrandIcon(result.brand_icon, { isDashboardHost: apiClient.isDashboardHost });
    ui.toast(result.message || "已恢复默认插件图标。");
  }));

  document.getElementById("settings-avatar-mode")?.addEventListener("change", event => {
    const mode = event.target.value === "custom" ? "custom" : "auto_sync";
    write("role", async active => {
      const saved = await app.updateSettingsPartial({ character_avatar_mode: mode }, { silent: true });
      if (!active()) return;
      if (!saved || store.state.config?.character_avatar_mode !== mode) {
        event.target.value = store.state.config?.character_avatar_mode || "auto_sync";
        return;
      }
      if (!app.settingsSession?.hostPending) ui.toast(mode === "auto_sync" ? "已切换为自动同步角色头像。" : "已切换为自定义头像。");
    });
  });
  document.getElementById("btn-sync-avatar")?.addEventListener("click", () => write("role", async (active, target) => {
    const result = await apiClient.syncAvatar({ ...target, client_scope: store.state.client_scope || "", switch_to_auto_sync: true });
    if (!active()) return;
    if (result?.removed && store.accepts(result) && store.accepts(result.avatar) && avatarBelongsTo(result.avatar, target.role_id)) {
      store.applyAvatar(result.avatar, { isDashboardHost: apiClient.isDashboardHost });
      ui.toast(result.cleanup_pending
        ? "已取消使用这位角色的同步头像，旧文件暂时无法清理。"
        : "这位角色的同步头像已移除。", "info");
      return;
    }
    if (!result?.ok && store.accepts(result) && store.accepts(result.avatar) &&
        avatarBelongsTo(result.avatar, target.role_id) && result.avatar.has_image === false) {
      store.applyAvatar(result.avatar, { isDashboardHost: apiClient.isDashboardHost });
      const revoked = ["identity_unavailable", "capability_denied", "permission_denied", "unauthorized"].includes(String(result.reason || ""));
      ui.toast(revoked
        ? "角色身份授权已撤销，已隐藏原同步头像并恢复首字徽章。"
        : "该角色当前无可用头像，已恢复首字徽章。", "warn");
      return;
    }
    if (!result?.ok || !store.accepts(result) || !result.synced || !store.accepts(result.avatar) || !avatarBelongsTo(result.avatar, target.role_id) ||
        !result.avatar.has_image || !result.avatar.etag || result.avatar.mode !== "auto_sync") {
      throw new Error("暂未确认这位角色的头像，保留原设置。");
    }
    receiveAvatarMode(app, result, "character_avatar_mode", "auto_sync");
    store.applyAvatar(result.avatar, { isDashboardHost: apiClient.isDashboardHost });
    document.getElementById("settings-avatar-mode").value = "auto_sync";
    ui.toast(result.cleanup_pending ? "头像已同步，旧文件暂时无法清理。" : "已同步角色头像。");
  }));

  // ==================== 系统代理测试 / 主题切换 / 谷歌 3D 熔断测试 / 保存并应用 ====================
  document.getElementById("btn-test-proxy")?.addEventListener("click", async () => {
    const btn = document.getElementById("btn-test-proxy");
    const proxyUrl = document.getElementById("settings-proxy-url")?.value?.trim() || "";
    const bypassRaw = document.getElementById("settings-proxy-bypass")?.value?.trim() || "";
    if (btn) btn.disabled = true;
    ui.setProxyTestStatus("正在检测代理连通性…", "warn");
    try {
      const res = await apiClient.testProxy({ proxy_url: proxyUrl, proxy_bypass_domains: bypassRaw });
      const ok = Boolean(res?.ok);
      ui.setProxyTestStatus(res?.message || (ok ? "代理连通正常" : "代理连通异常"), ok ? "ok" : "risk");
      ui.toast(res?.message || (ok ? "代理连通正常" : "代理连通异常"), ok ? "info" : "warn");
    } catch (err) {
      const msg = err.message || "代理连通测试失败";
      ui.setProxyTestStatus(msg, "risk");
      ui.toast(msg, "risk");
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  const follow = document.getElementById("settings-auto-follow-cottage");
  let themeRequest = 0;
  async function saveTheme(preference) {
    const target = store.target;
    const token = ++themeRequest;
    const before = displayTheme(store.state);
    const ok = await app.updateSettingsPartial({ ui_theme: preference }, { silent: true });
    if (target !== store.target || token !== themeRequest) return;
    if (follow) follow.checked = followsCottage(store.state.config);
    if (!ok) return;
    if (app.ecosystemBridge) app.ecosystemBridge._urlThemeLocked = false;
    store.set({ initialTheme: null }, "theme_saved");
    const effective = displayTheme(store.state);
    playThemeCrossfadeVeil(before, effective);
    if (!followsCottage(store.state.config)) broadcastThemeChange(effective, { state: store.state });
    app.mobileUx?.bridge?.triggerHaptic?.("light");
    if (!app.settingsSession?.hostPending) ui.toast(follow?.checked ? "已跟随小屋主题。" : "已切换到「" + getThemeLabel(effective) + "」。");
  }

  document.querySelectorAll("[data-pick-theme]").forEach(btn => {
    btn.addEventListener("click", () => saveTheme(resolveCanonicalTheme(btn.getAttribute("data-pick-theme"))));
  });
  follow?.addEventListener("change", () => saveTheme(follow.checked ? "auto_follow_cottage" : displayTheme(store.state)));

  document.getElementById("btn-test-google3d")?.addEventListener("click", async () => {
    const engine = app.mapEngine || (await app.ensureMapEngine?.());
    await engine?.switchTier?.("tier3_cesium_google", { silent: false });
  });

  document.getElementById("btn-replay-onboarding-tour")?.addEventListener("click", async () => {
    if (!(await confirmDiscardUnsavedSettings(app, "重播新手导览"))) return;
    ui.closeModal("modal-settings");
    app.replayOnboardingTour?.();
  });

  document.getElementById("btn-settings-reset-defaults")?.addEventListener("click", async () => {
    const ok = await app.updateSettingsPartial(
      {
        ui_theme: "dawn",
        map_engine_tier: "auto",
        default_map_style: "3d_buildings",
        route_line_mode: "arc_3d",
        commute_realism_level: 1,
        character_avatar_mode: "auto_sync",
        character_avatar_url: "",
        user_avatar_mode: "auto_qq",
        weather_sync_mode: "auto_match",
        proxy_url: "",
        proxy_bypass_domains: ["localhost", "127.0.0.1", "::1", ".amap.com", "restapi.amap.com"],
        scene_auto_generate: false,
        scene_auto_generate_cooldown_minutes: 30,
        scene_auto_generate_daily_limit: 8,
        auto_generate_scene_art: false,
        auto_photo_on_arrival: false,
        autonomous_photo_share_mode: "proactive_budget",
        autonomous_photo_daily_limit: 2,
        autonomous_photo_cooldown_minutes: 120,
        lite_performance_mode: false,
        world_familiarity: "mostly_known",
      },
      { reloadEngine: true, silent: true }
    );
    if (ok) {
      if (app.settingsSession) {
        app.settingsSession.config = store.state.config;
        app.settingsSession.changed.clear();
      }
      ui.syncSettingsForm?.(store.state);
      syncPhotoAutonomySettingsControls(store.state);
      if (!app.settingsSession?.hostPending) ui.toast("已恢复默认设置。");
    }
  });
}

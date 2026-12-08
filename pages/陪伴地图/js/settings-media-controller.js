/**
 * 陪伴地图 · 设置面板、品牌图标、角色头像、照片钉实景上传与同步控制器
 * ----------------------------------------------------------------------------
 * 保持 `app.js` 精炼模块化，将设置表单、左上角插件品牌图标上传/重置、
 * 角色头像自动同步/上传、系统代理连通测试以及地点照片钉（AI 生图 / 本地上传 / 陪伴生活照同步）
 * 统一封装于此。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { broadcastThemeChange, getThemeLabel, resolveCanonicalTheme } from "./ecosystem-bridge.js";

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
  syncPhotoAutonomySettingsControls(store.state);
  ui?.openModal?.("modal-settings");
  app?.ensureUserAvatar?.()?.then?.((u) => u?.renderSettings?.(store.state)).catch?.(() => {});
  app?.ensureCinemaControllers?.();
  app?.offlinePacksUi?.refresh?.();
  app?.modelSettings?.refreshProviders?.();
  if (sectionId) {
    requestAnimationFrame(() => {
      document.getElementById(sectionId)?.scrollIntoView?.({ behavior: "smooth", block: "center" });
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
  store.subscribe?.((nextState, reason) => {
    if (reason === "bootstrap" || reason === "settings_updated" || reason === "settings_update" || reason === "config") {
      syncPhotoAutonomySettingsControls(nextState);
    }
  });

  // ==================== 升级版地点照片钉（AI 绘制 / 上传本地照片 / 同步陪伴生活照 / HTTPS 链接） ====================
  document.getElementById("btn-add-photo")?.addEventListener("click", () => ui.openAddPhotoModal());

  document.getElementById("btn-photo-generate-ai")?.addEventListener("click", async () => {
    const btn = document.getElementById("btn-photo-generate-ai");
    const placeId = document.getElementById("photo-place-select")?.value;
    const caption = document.getElementById("photo-caption-input")?.value?.trim() || "";
    if (btn) btn.disabled = true;
    try {
      const ok = await app.generateSceneArt({
        force: false,
        placeId,
        pinToPlace: true,
        caption,
      });
      if (ok) ui.closeModal("modal-add-photo");
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  document.getElementById("btn-photo-upload-local")?.addEventListener("click", () => {
    document.getElementById("photo-local-file")?.click();
  });

  document.getElementById("photo-local-file")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 8 * 1024 * 1024) {
      ui.toast("照片超过 8 MB 大小上限，请压缩后再上传。", "risk");
      return;
    }
    const placeId = document.getElementById("photo-place-select")?.value || store.state.scene_snapshot?.place_id;
    const caption = document.getElementById("photo-caption-input")?.value?.trim() || "";
    const note = document.getElementById("photo-upload-preview-note");
    if (note) note.textContent = `正在上传「${file.name}」…`;
    try {
      const buf = await file.arrayBuffer();
      const base64 = arrayBufferToBase64(buf);
      const res = await apiClient.uploadPhotoPin({
        base64,
        filename: file.name,
        role_id: store.state.world?.role_id,
        place_id: placeId,
        caption,
        data: apiClient.isDashboardHost,
      });
      if (res?.pin) app._mergePhotoPins([res.pin]);
      ui.closeModal("modal-add-photo");
      ui.toast(res?.message || "本地实景照片已钉在地图上");
    } catch (err) {
      if (note) note.textContent = err.message || "上传照片失败";
      ui.toast(err.message || "上传照片失败", "risk");
    }
  });

  document.getElementById("btn-photo-sync-companion")?.addEventListener("click", async () => {
    const btn = document.getElementById("btn-photo-sync-companion");
    const placeId = document.getElementById("photo-place-select")?.value || store.state.scene_snapshot?.place_id;
    if (btn) btn.disabled = true;
    try {
      const res = await apiClient.syncCompanionPhotos({
        role_id: store.state.world?.role_id,
        place_id: placeId,
      });
      if (Array.isArray(res?.pins) && res.pins.length) {
        app._mergePhotoPins(res.pins);
        ui.closeModal("modal-add-photo");
      }
      const count = res?.synced_count ?? res?.imported_count ?? 0;
      ui.toast(
        res?.message || (count ? `已同步 ${count} 张生活照` : "暂未发现新的陪伴生活照"),
        count ? "info" : "warn"
      );
    } catch (err) {
      ui.toast(err.message || "同步陪伴生活照失败", "risk");
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  document.getElementById("add-photo-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const place_id = document.getElementById("photo-place-select").value;
    const caption = document.getElementById("photo-caption-input").value.trim();
    const thumb_ref = document.getElementById("photo-url-input").value.trim();
    if (!place_id || !caption) return;
    if (!thumb_ref) {
      ui.toast("请先点击上方按钮上传本地图片、调用生图绘制，或填写 HTTPS 图片链接。", "warn");
      return;
    }
    try {
      const res = await apiClient.pinPhoto({
        role_id: store.state.world?.role_id,
        place_id,
        caption,
        thumb_ref,
        visibility: "private_pair",
      });
      if (res?.pin) app._mergePhotoPins([res.pin]);
      ui.closeModal("modal-add-photo");
      ui.toast("照片已钉在地图上");
    } catch (err) {
      ui.toast(err.message || "添加照片钉失败", "risk");
    }
  });

  // ==================== 地点记忆胶囊 ====================
  document.getElementById("btn-add-memory")?.addEventListener("click", () => ui.openAddMemoryModal());
  document.getElementById("add-memory-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const place_id = document.getElementById("memory-place-select").value;
    const title = document.getElementById("memory-title-input").value.trim();
    const content = document.getElementById("memory-content-input").value.trim();
    if (!place_id || !content) return;
    try {
      const res = await apiClient.addMemory({
        role_id: store.state.world?.role_id,
        place_id,
        title: title || "地点记忆",
        content,
        visibility: "private_pair",
      });
      if (res?.memory) {
        store.set(
          { place_memories: [res.memory, ...(store.state.place_memories || [])] },
          "memory_added"
        );
      }
      ui.closeModal("modal-add-memory");
      ui.toast("地点记忆胶囊已封存");
    } catch (err) {
      ui.toast(err.message || "封存记忆失败", "risk");
    }
  });

  // ==================== 设置弹窗开关 & 滚动定位 ====================
  const openSettings = (sectionId = null) => openSettingsModal(app, sectionId);
  document.getElementById("btn-open-settings")?.addEventListener("click", () => openSettings());
  document.getElementById("btn-engine-status-pill")?.addEventListener("click", () => openSettings());
  document.getElementById("btn-brand-icon")?.addEventListener("click", () => openSettings("settings-brand-icon-section"));
  document.getElementById("sidebar-role-avatar")?.addEventListener("click", () => openSettings("settings-avatar-section"));

  // ==================== 左上角插件图标上传与重置 ====================
  document.getElementById("btn-upload-brand-icon")?.addEventListener("click", () => {
    document.getElementById("settings-brand-icon-file")?.click();
  });
  document.getElementById("settings-brand-icon-file")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) {
      ui.toast("插件图标超过 5 MB 大小上限，请压缩后再上传。", "risk");
      return;
    }
    try {
      const buf = await file.arrayBuffer();
      const base64 = arrayBufferToBase64(buf);
      const res = await apiClient.uploadBrandIcon({ base64, filename: file.name });
      if (res?.brand_icon) {
        store.applyBrandIcon(res.brand_icon, { isDashboardHost: apiClient.isDashboardHost });
      }
      ui.toast(res?.message || "插件图标已更换并开启无闪烁缓存");
    } catch (err) {
      ui.toast(err.message || "上传插件图标失败", "risk");
    }
  });
  document.getElementById("btn-reset-brand-icon")?.addEventListener("click", async () => {
    try {
      const res = await apiClient.resetBrandIcon();
      store.applyBrandIcon(res?.brand_icon || { custom: false }, { isDashboardHost: apiClient.isDashboardHost });
      ui.toast(res?.message || "已恢复默认插件图标");
    } catch (err) {
      ui.toast(err.message || "恢复默认图标失败", "risk");
    }
  });

  // ==================== 角色头像模式与上传同步 ====================
  document.getElementById("settings-avatar-mode")?.addEventListener("change", async (e) => {
    const mode = e.target.value === "custom" ? "custom" : "auto_sync";
    await app.updateSettingsPartial({ character_avatar_mode: mode }, { silent: true });
    ui.toast(mode === "auto_sync" ? "已切换为自动同步陪伴插件角色头像" : "已切换为自定义头像模式");
  });

  document.getElementById("btn-upload-avatar")?.addEventListener("click", () => {
    document.getElementById("settings-avatar-file")?.click();
  });

  document.getElementById("settings-avatar-file")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) {
      ui.toast("头像图片超过 5 MB 大小上限，请压缩后再上传。", "risk");
      return;
    }
    try {
      const buf = await file.arrayBuffer();
      const base64 = arrayBufferToBase64(buf);
      const res = await apiClient.uploadAvatar({
        base64,
        filename: file.name,
        role_id: store.state.world?.role_id,
        switch_to_custom: true,
      });
      if (res?.config) store.applyLivePatch({ config: res.config }, "avatar_config");
      if (res?.avatar) store.applyAvatar(res.avatar, { isDashboardHost: apiClient.isDashboardHost });
      ui.toast(res?.message || "自定义角色头像已上传生效");
    } catch (err) {
      ui.toast(err.message || "头像上传失败", "risk");
    }
  });

  document.getElementById("btn-sync-avatar")?.addEventListener("click", async () => {
    const btn = document.getElementById("btn-sync-avatar");
    if (btn) btn.disabled = true;
    try {
      const res = await apiClient.syncAvatar({
        role_id: store.state.world?.role_id,
        switch_to_auto_sync: true,
      });
      if (res?.config) store.applyLivePatch({ config: res.config }, "avatar_config");
      if (res?.avatar) store.applyAvatar(res.avatar, { isDashboardHost: apiClient.isDashboardHost });
      ui.toast(
        res?.message || (res?.synced ? "已同步陪伴小屋角色头像" : "暂未找到可同步的角色头像"),
        res?.synced ? "info" : "warn"
      );
    } catch (err) {
      ui.toast(err.message || "同步角色头像失败", "risk");
    } finally {
      if (btn) btn.disabled = false;
    }
  });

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

  document.querySelectorAll("[data-pick-theme]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const theme = resolveCanonicalTheme(btn.getAttribute("data-pick-theme"), "dawn");
      const followCb = document.getElementById("settings-auto-follow-cottage");
      if (followCb) followCb.checked = false;
      const prevTheme = resolveCanonicalTheme(
        document.documentElement?.dataset?.theme || store.state.config?.ui_theme || "dawn",
        "dawn"
      );
      if (app.ecosystemBridge?.applySyncedTheme) {
        app.ecosystemBridge.applySyncedTheme(theme, { persist: false, broadcast: true, crossfade: true });
      } else {
        document.documentElement.dataset.theme = theme;
        broadcastThemeChange(theme, { state: store.state });
      }
      app.mobileUx?.bridge?.triggerHaptic?.("light");
      ui.toast(`已切换主题：${getThemeLabel(theme)}`);
      try {
        const ok = await app.updateSettingsPartial({ ui_theme: theme }, { silent: true, suppressErrorToast: true });
        if (ok === false) throw new Error("主题保存失败");
      } catch (_) {
        if (prevTheme && prevTheme !== theme) {
          if (app.ecosystemBridge?.applySyncedTheme) {
            app.ecosystemBridge.applySyncedTheme(prevTheme, { persist: false, broadcast: true, crossfade: false });
          } else {
            document.documentElement.dataset.theme = prevTheme;
            broadcastThemeChange(prevTheme, { state: store.state });
          }
        }
        ui.toast(`主题保存失败，已回滚至「${getThemeLabel(prevTheme)}」`, "risk", 3400);
      }
    });
  });

  document.getElementById("settings-auto-follow-cottage")?.addEventListener("change", async (e) => {
    const follow = Boolean(e.target?.checked);
    const nextUiTheme = follow
      ? "auto_follow_cottage"
      : resolveCanonicalTheme(document.documentElement?.dataset?.theme || store.state.config?.ui_theme || "dawn", "dawn");
    const ok = await app.updateSettingsPartial({ ui_theme: nextUiTheme }, { silent: true, suppressErrorToast: true });
    if (ok === false) {
      if (e.target) e.target.checked = !follow;
      ui.toast("保存主题跟随策略失败，请稍后重试", "risk");
      return;
    }
    if (follow) {
      const synced =
        store.state.companion_snapshot?.ui_theme ||
        store.state.config?.cottage_ui_theme ||
        store.state.scene_snapshot?.ui_theme;
      if (synced && app.ecosystemBridge?.applySyncedTheme) {
        app.ecosystemBridge.applySyncedTheme(synced, { persist: false, broadcast: false, crossfade: true });
      }
      ui.toast("已开启：自动跟随陪伴小屋主题");
    } else {
      ui.toast(`已固定为当前主题：${getThemeLabel(nextUiTheme)}`);
    }
  });

  document.getElementById("btn-test-google3d")?.addEventListener("click", async () => {
    const engine = app.mapEngine || (await app.ensureMapEngine?.());
    await engine?.switchTier?.("tier3_cesium_google", { silent: false });
  });

  document.getElementById("settings-route-line-mode")?.addEventListener("change", async (e) => {
    await app.setRouteLineMode?.(e.target.value, { silent: false });
  });

  document.getElementById("btn-replay-onboarding-tour")?.addEventListener("click", () => {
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
    app.setRouteLineMode?.("arc_3d", { silent: true });
    if (ok) {
      ui.syncSettingsForm?.(store.state);
      syncPhotoAutonomySettingsControls(store.state);
      ui.toast("已恢复默认设置并生效");
    }
  });

  document.getElementById("settings-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const tier = document.getElementById("settings-engine-tier").value;
    const defaultMapStyle = document.getElementById("settings-default-map-style")?.value || "3d_buildings";
    const routeLineMode = document.getElementById("settings-route-line-mode")?.value || "arc_3d";
    const realism = Number(document.getElementById("settings-realism").value);
    const worldFamiliarity = document.getElementById("settings-world-familiarity")?.value || "mostly_known";
    const city = document.getElementById("settings-home-city").value.trim();
    const tz = document.getElementById("settings-home-tz").value.trim();
    const roleTzMode = document.getElementById("settings-role-tz-mode")?.value || "follow_user";
    const lat = parseFloat(document.getElementById("settings-home-lat").value);
    const lng = parseFloat(document.getElementById("settings-home-lng").value);
    const autoArt = Boolean(document.getElementById("settings-auto-scene-art")?.checked);
    const rawAutoCd = parseInt(document.getElementById("settings-scene-auto-cooldown")?.value ?? "30", 10);
    const autoCooldown = Number.isFinite(rawAutoCd) ? Math.max(5, Math.min(720, rawAutoCd)) : 30;
    const rawAutoDaily = parseInt(document.getElementById("settings-scene-auto-daily-limit")?.value ?? "8", 10);
    const autoDailyLimit = Number.isFinite(rawAutoDaily) ? Math.max(1, Math.min(50, rawAutoDaily)) : 8;
    const autoPhotoOnArrival = Boolean(document.getElementById("settings-auto-photo-on-arrival")?.checked);
    const rawShareMode = String(document.getElementById("settings-autonomous-photo-share-mode")?.value || "proactive_budget").trim().toLowerCase();
    const autonomousPhotoShareMode = ["off", "pin_only", "proactive_budget"].includes(rawShareMode) ? rawShareMode : "proactive_budget";
    const rawAutoPhotoDaily = parseInt(document.getElementById("settings-autonomous-photo-daily-limit")?.value ?? "2", 10);
    const autonomousPhotoDailyLimit = Number.isFinite(rawAutoPhotoDaily) ? Math.max(1, Math.min(20, rawAutoPhotoDaily)) : 2;
    const rawAutoPhotoCd = parseInt(document.getElementById("settings-autonomous-photo-cooldown")?.value ?? "120", 10);
    const autonomousPhotoCooldown = Number.isFinite(rawAutoPhotoCd) ? Math.max(10, Math.min(1440, rawAutoPhotoCd)) : 120;
    const lite = Boolean(document.getElementById("settings-lite-mode")?.checked);
    const proxyUrl = document.getElementById("settings-proxy-url")?.value?.trim() ?? "";
    const proxyBypassRaw = document.getElementById("settings-proxy-bypass")?.value ?? "";
    const proxyBypass = proxyBypassRaw
      .split(/[,，;\n]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const avatarMode = document.getElementById("settings-avatar-mode")?.value || "auto_sync";
    const avatarUrl = document.getElementById("settings-avatar-url")?.value?.trim() ?? "";
    const userAvatarMode = document.getElementById("settings-user-avatar-mode")?.value || "auto_qq";
    const customImgUrl = document.getElementById("settings-custom-image-url")?.value?.trim() ?? "";
    const customImgKey = document.getElementById("settings-custom-image-key")?.value?.trim() ?? "";
    const customImgModel = document.getElementById("settings-custom-image-model")?.value?.trim() ?? "";

    const modelCtrl = (await app.ensureModelSettings?.()) || app.modelSettings;
    const modelPatch = modelCtrl?.collectSettingsPatch?.() || {};
    const submitBtn = e.target?.querySelector?.('button[type="submit"]') || document.querySelector('#settings-form button[type="submit"]');
    const origLabel = submitBtn?.textContent || "";
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "保存中…";
    }
    try {
      const saved = await app.updateSettingsPartial(
        {
          map_engine_tier: tier,
          default_map_style: defaultMapStyle,
          route_line_mode: routeLineMode,
          commute_realism_level: realism,
          world_familiarity: worldFamiliarity,
          user_home_city: city,
          user_home_timezone: tz || "Asia/Shanghai",
          role_timezone_mode: roleTzMode,
          ...(Number.isFinite(lat) ? { user_home_lat: lat } : {}),
          ...(Number.isFinite(lng) ? { user_home_lng: lng } : {}),
          proxy_url: proxyUrl,
          proxy_bypass_domains: proxyBypass,
          character_avatar_mode: avatarMode,
          character_avatar_url: avatarUrl,
          user_avatar_mode: userAvatarMode,
          custom_image_api_url: customImgUrl,
          ...(customImgKey ? { custom_image_api_key: customImgKey } : {}),
          custom_image_model: customImgModel,
          ...modelPatch,
          scene_auto_generate: autoArt,
          scene_auto_generate_cooldown_minutes: autoCooldown,
          scene_auto_generate_daily_limit: autoDailyLimit,
          auto_generate_scene_art: autoArt,
          auto_photo_on_arrival: autoPhotoOnArrival,
          autonomous_photo_share_mode: autonomousPhotoShareMode,
          autonomous_photo_daily_limit: autonomousPhotoDailyLimit,
          autonomous_photo_cooldown_minutes: autonomousPhotoCooldown,
          lite_performance_mode: lite,
        },
        { reloadEngine: true, backgroundReload: true }
      );
      if (saved) {
        ui.syncSettingsForm?.(store.state);
        syncPhotoAutonomySettingsControls(store.state);
        ui.closeModal("modal-settings");
      }
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        if (origLabel) submitBtn.textContent = origLabel;
      }
    }
  });
}

/**
 * 陪伴地图 v2.4 · 用户真实头像控制器（「你」· 自动同步 QQ 头像 / 自定义上传 / 文字徽标）
 * ----------------------------------------------------------------------------
 * - 统一管理 3D 地图图钉、离线地球图钉、室内并肩陪伴与设置面板预览的用户头像。
 * - 自动适配独立 Web 服务（`./api/avatar/user`）与 AstrBot 沙盒 Dashboard 桥接（`data_url`）。
 * - 任意加载失败或后端未配置时，均无闪烁优雅回退至「你」文字徽标，绝不报错。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { readAvatar, writeAvatar, receiveAvatarMode } from "./avatar-requests.js";
import { avatarBelongsTo } from "./avatar-state.js";

const refreshFeedback = {
  updated: ["已更新你的头像。", "info"],
  unchanged: ["头像没有变化。", "info"],
  stale: ["暂时无法更新，正在显示同一来源的旧头像。", "warn"],
  unavailable: ["当前没有可用的头像，已显示文字徽标。", "warn"],
  failed: ["头像刷新失败，请稍后重试。", "risk"],
  initials: ["当前使用文字徽标，无需刷新图片。", "info"],
};

function _arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export const MAX_USER_AVATAR_BYTES = 4 * 1024 * 1024;
export const USER_AVATAR_MODES = Object.freeze(["auto_qq", "custom", "initials"]);

export function normalizeUserAvatarMode(raw) {
  const clean = String(raw || "").trim().toLowerCase();
  return USER_AVATAR_MODES.includes(clean) ? clean : "auto_qq";
}

/**
 * 原地同步更新已挂载的 MapLibre 用户定位图钉 DOM（用于 /api/avatar/user?data=1 加载完成或 SSE 推送时零闪现秒换头像）。
 */
export function updateUserPinElement(el, { avatarSrc = "", mode = "auto_qq" } = {}) {
  if (!el) return;
  const cleanMode = normalizeUserAvatarMode(mode);
  const cleanSrc = cleanMode === "initials" ? "" : String(avatarSrc || "").trim();
  const sig = `${cleanMode}|${cleanSrc}`;
  if (el.dataset && el.dataset.userPinSig === sig) return;
  if (el.dataset) el.dataset.userPinSig = sig;

  const preservePills = () =>
    [el.querySelector?.(".mc-user-travel-pill"), el.querySelector?.(".mc-user-gps-pill")].filter(Boolean);
  const reattachPills = (pills) => {
    for (const pill of pills) {
      if (pill && pill.parentElement !== el) el.appendChild?.(pill);
    }
  };

  const renderFallback = () => {
    const pills = preservePills();
    el.classList?.remove?.("has-photo");
    el.textContent = "你";
    reattachPills(pills);
  };

  if (cleanSrc) {
    const pills = preservePills();
    const existingImg = el.querySelector?.("img.mc-user-pin-img") || null;
    el.classList?.add?.("has-photo");
    if (existingImg && (existingImg.getAttribute?.("src") === cleanSrc || existingImg.src === cleanSrc)) {
      reattachPills(pills);
    } else {
      el.textContent = "";
      const img = document.createElement("img");
      img.className = "mc-user-pin-img";
      img.alt = "我的头像";
      img.src = cleanSrc;
      img.decoding = "async";
      img.addEventListener("error", () => {
        if (img.parentNode !== el || el.dataset?.userPinSig !== sig) return;
        delete el.dataset.userPinSig;
        renderFallback();
      }, { once: true });
      el.appendChild(img);
      reattachPills(pills);
    }
  } else {
    renderFallback();
  }
}

/**
 * 构建 3D 地图 / MapLibre 用户实时定位图钉元素：
 * 有真实头像时渲染圆形裁剪头像，加载失败或文字模式优雅回退为「你」。
 */
export function buildUserPinElement({ avatarSrc = "", mode = "auto_qq", title = "我的实时位置", onClick = null } = {}) {
  const el = document.createElement("button");
  el.type = "button";
  el.className = "mc-ml-user-marker";
  el.title = title;
  el.setAttribute("aria-label", title);

  updateUserPinElement(el, { avatarSrc, mode });

  el._mcOnClick = typeof onClick === "function" ? onClick : null;
  el.addEventListener("click", (ev) => {
    if (typeof el._mcOnClick === "function") {
      ev.stopPropagation();
      el._mcOnClick(ev);
    }
  });
  return el;
}

export class UserAvatarController {
  constructor(app) {
    this.app = app;
    this._bound = false;
    this._uploadRecipient = null;
  }

  bindEvents() {
    this._bindSettingsControls();
  }

  _bindSettingsControls() {
    if (typeof document === "undefined") return false;
    const modeSel = document.getElementById("settings-user-avatar-mode");
    const uploadBtn = document.getElementById("btn-upload-user-avatar");
    const refreshBtn = document.getElementById("btn-refresh-user-avatar");
    const fileInput = document.getElementById("settings-user-avatar-file");
    if (!modeSel && !uploadBtn && !refreshBtn && !fileInput) return false;

    if (modeSel && !modeSel._mcUserAvatarBound) {
      modeSel._mcUserAvatarBound = true;
      modeSel.addEventListener("change", async (ev) => {
        const mode = normalizeUserAvatarMode(ev.target.value);
        await this.setMode(mode);
      });
    }

    if (uploadBtn && !uploadBtn._mcUserAvatarBound) {
      uploadBtn._mcUserAvatarBound = true;
      uploadBtn.addEventListener("click", () => {
        this._uploadRecipient = store.target;
        document.getElementById("settings-user-avatar-file")?.click();
      });
    }

    if (refreshBtn && !refreshBtn._mcUserAvatarBound) {
      refreshBtn._mcUserAvatarBound = true;
      refreshBtn.addEventListener("click", async () => {
        refreshBtn.disabled = true;
        try {
          const target = store.target;
          const status = await this.refresh(true, null, { explicit: true });
          if (target === store.target && status) this.app.ui.toast(...refreshFeedback[status]);
        } finally {
          refreshBtn.disabled = false;
        }
      });
    }

    if (fileInput && !fileInput._mcUserAvatarBound) {
      fileInput._mcUserAvatarBound = true;
      fileInput.addEventListener("change", async (ev) => {
        const file = ev.target.files?.[0];
        ev.target.value = "";
        if (!file) return;
        if (this._uploadRecipient === store.target) await this.uploadFile(file);
      });
    }

    this._bound = true;
    return true;
  }

  async setMode(mode) {
    const target = store.target;
    const clean = normalizeUserAvatarMode(mode);
    return writeAvatar("user", target, async active => {
      const saved = await this.app.updateSettingsPartial({ user_avatar_mode: clean }, { silent: true });
      if (!active()) return false;
      if (!saved || store.state.config?.user_avatar_mode !== clean) {
        const select = document.getElementById("settings-user-avatar-mode");
        if (select) select.value = normalizeUserAvatarMode(store.state.config?.user_avatar_mode);
        this.app.ui.toast("头像模式未确认，保留原设置。", "warn");
        return false;
      }
      if (clean !== "initials") await this.refresh(true);
      else this.app.mapEngine?.syncUserAvatarPin?.();
      if (active() && !this.app.settingsSession?.hostPending) {
        const names = { auto_qq: "自动同步", custom: "自定义头像", initials: "文字徽标" };
        this.app.ui.toast("已切换为" + names[clean] + "。");
      }
      return true;
    });
  }

  async uploadFile(file) {
    if (!file) return false;
    if (file.size > MAX_USER_AVATAR_BYTES) {
      this.app?.ui?.toast?.("用户头像超过 4 MB 大小上限，请压缩后再上传。", "risk");
      return false;
    }
    const target = store.target;
    return writeAvatar("user", target, async active => {
      try {
        const buf = await file.arrayBuffer();
        if (!active()) return false;
        const res = await apiClient.uploadUserAvatar({
          ...target, client_scope: store.state.client_scope || "", base64: _arrayBufferToBase64(buf), filename: file.name || "user_avatar.png", mime_type: file.type,
        });
        if (!active()) return false;
        if (!res?.ok || !store.accepts(res) || !avatarBelongsTo(res, target.role_id) || res.user_avatar_mode !== "custom" || !res.has_image || !res.etag) {
          throw new Error("未能确认头像已保存，请刷新核对。");
        }
        receiveAvatarMode(this.app, res, "user_avatar_mode", "custom");
        store.applyUserAvatar({
          role_id: res.role_id, source_version: res.source_version, mode: "custom", source: "custom_upload",
          has_image: true, etag: res.etag, image_url: res.user_avatar_url || apiClient.getUserAvatarUrl(res.etag),
          data_url: res.data_url || "",
        }, { isDashboardHost: apiClient.isDashboardHost });
        this.app.mapEngine?.syncUserAvatarPin?.();
        this.app.ui.toast(res.cleanup_pending ? "新头像已保存，旧文件暂时无法清理。" : "自定义用户头像已保存。");
        return true;
      } catch (error) {
        if (active()) this.app.ui.toast(error.message || "上传用户头像失败", "risk");
        return false;
      }
    });
  }

  async refresh(force = false, hint = null, { commit = true, explicit = false } = {}) {
    const target = store.target;
    if (target.scope === "group" || hint && !store.accepts(hint)) return null;
    const active = readAvatar("user");
    const token = this._read = {};
    const current = () => active() && token === this._read;
    const mode = normalizeUserAvatarMode(store.state.config?.user_avatar_mode || store.state.user_avatar?.mode);
    const emit = (payload, status) => {
      if (!current()) return null;
      if (!commit) return { user_avatar: payload, isDashboardHost: apiClient.isDashboardHost };
      store.applyUserAvatar(payload, { isDashboardHost: apiClient.isDashboardHost });
      this.app?.mapEngine?.syncUserAvatarPin?.();
      return status;
    };
    if (mode === "initials") return emit({ mode, has_image: false }, "initials");
    if (!explicit && !force && store.state.resolvedUserAvatarSrc) return null;
    const clear = status => emit({ mode, has_image: false }, status);
    try {
      const res = await apiClient.getUserAvatarData(explicit ? { ...target, refresh: "1" } : target);
      if (!current()) return null;
      if (!avatarBelongsTo(res, target.role_id) || !store.accepts(res)) return clear("unavailable");
      const receivedMode = res.mode || res.user_avatar_mode || mode;
      if (receivedMode !== mode) return clear("unavailable");
      const status = res.refresh_status;
      if (status === "failed" || status === "unavailable") return clear(status);
      const hasImage = res.has_image && res.etag && (res.data_url || res.image_url || res.user_avatar_url);
      if (!hasImage || status === "stale" && !res.source_version) return clear("unavailable");
      const verified = ["updated", "unchanged", "stale"].includes(status);
      return emit({ ...res, mode, image_url: res.image_url || res.user_avatar_url || "" },
        verified ? status : "failed");
    } catch (_) {
      if (!current()) return null;
      if (mode === "auto_qq" && explicit) return clear("failed");
      return explicit ? "failed" : null;
    }
  }

  renderSettings(state) {
    if (typeof document === "undefined") return;
    this._bindSettingsControls();
    const mode = normalizeUserAvatarMode(state?.config?.user_avatar_mode || state?.user_avatar?.mode || "auto_qq");
    const src = mode === "initials" ? "" : String(state?.resolvedUserAvatarSrc || "").trim();

    const modeSel = document.getElementById("settings-user-avatar-mode");
    if (modeSel && document.activeElement !== modeSel) {
      modeSel.value = mode;
    }

    const preview = document.getElementById("settings-user-avatar-preview");
    if (preview) {
      const sig = `${mode}|${src}`;
      if (preview.dataset.userAvSig !== sig) {
        preview.dataset.userAvSig = sig;
        preview.textContent = "";
        if (src) {
          const img = document.createElement("img");
          img.className = "mc-avatar-img is-loaded";
          img.alt = "我的头像预览";
          img.src = src;
          img.addEventListener("error", () => {
            if (preview.dataset.userAvSig !== sig || img.parentNode !== preview) return;
            delete preview.dataset.userAvSig;
            preview.textContent = "你";
            preview.classList.remove("has-photo");
          }, { once: true });
          preview.classList.add("has-photo");
          preview.appendChild(img);
        } else {
          preview.classList.remove("has-photo");
          preview.textContent = "你";
        }
      }
    }

    const badge = document.getElementById("settings-user-avatar-badge");
    if (badge) {
      const badgeMap = {
        auto_qq: "自动同步 QQ 头像",
        custom: "自定义头像",
        initials: "文字徽标「你」",
      };
      badge.textContent = badgeMap[mode] || "自动同步 QQ 头像";
      badge.className = `mc-badge ${mode === "initials" ? "" : "mc-badge-ok"}`;
    }

    const statusEl = document.getElementById("settings-user-avatar-status");
    if (statusEl) {
      if (mode === "initials") {
        statusEl.textContent = "当前在 3D 地图定位与室内陪伴中统一显示简洁「你」徽标。";
      } else if (mode === "custom") {
        statusEl.textContent = "支持上传 PNG / JPEG / WebP（≤ 4 MB），将同步显示在地图定位与室内并肩陪伴中。";
      } else {
        statusEl.textContent = "默认自动从陪伴桥接同步你的 QQ 头像；若暂不可用将自动优雅回退为「你」文字徽标。";
      }
    }
  }
}

/**
 * 陪伴地图 v2.4 · 用户真实头像控制器（「你」· 自动同步 QQ 头像 / 自定义上传 / 文字徽标）
 * ----------------------------------------------------------------------------
 * - 统一管理 3D 地图图钉、离线地球图钉、室内并肩陪伴与设置面板预览的用户头像。
 * - 自动适配独立 Web 服务（`./api/avatar/user`）与 AstrBot 沙盒 Dashboard 桥接（`data_url`）。
 * - 任意加载失败或后端未配置时，均无闪烁优雅回退至「你」文字徽标，绝不报错。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";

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

  const preservePill = () => el.querySelector?.(".mc-user-travel-pill") || null;

  const renderFallback = () => {
    const pill = preservePill();
    el.classList?.remove?.("has-photo");
    el.textContent = "你";
    if (pill && pill.parentElement !== el) el.appendChild?.(pill);
  };

  if (cleanSrc) {
    const pill = preservePill();
    const existingImg = el.querySelector?.("img.mc-user-pin-img") || null;
    el.classList?.add?.("has-photo");
    if (existingImg) {
      if (existingImg.getAttribute?.("src") !== cleanSrc && existingImg.src !== cleanSrc) {
        existingImg.src = cleanSrc;
      }
      if (pill && pill.parentElement !== el) el.appendChild?.(pill);
    } else {
      el.textContent = "";
      const img = document.createElement("img");
      img.className = "mc-user-pin-img";
      img.alt = "我的头像";
      img.src = cleanSrc;
      img.decoding = "async";
      img.addEventListener("error", renderFallback, { once: true });
      el.appendChild(img);
      if (pill && pill.parentElement !== el) el.appendChild?.(pill);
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
    this._cacheBust = "";
    this._bound = false;
  }

  bindEvents() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    const modeSel = document.getElementById("settings-user-avatar-mode");
    const uploadBtn = document.getElementById("btn-upload-user-avatar");
    const refreshBtn = document.getElementById("btn-refresh-user-avatar");
    const fileInput = document.getElementById("settings-user-avatar-file");

    modeSel?.addEventListener("change", async (ev) => {
      const mode = normalizeUserAvatarMode(ev.target.value);
      await this.setMode(mode);
    });

    uploadBtn?.addEventListener("click", () => {
      fileInput?.click();
    });

    refreshBtn?.addEventListener("click", async () => {
      if (refreshBtn) refreshBtn.disabled = true;
      try {
        await this.refresh(true);
        this.app?.ui?.toast?.("已刷新用户头像状态");
      } finally {
        if (refreshBtn) refreshBtn.disabled = false;
      }
    });

    fileInput?.addEventListener("change", async (ev) => {
      const file = ev.target.files?.[0];
      ev.target.value = "";
      if (!file) return;
      await this.uploadFile(file);
    });
  }

  async setMode(mode) {
    const clean = normalizeUserAvatarMode(mode);
    store.applyUserAvatar(
      {
        ...(store.state.user_avatar || {}),
        mode: clean,
        ...(clean === "initials" ? { data_url: "", image_url: "", has_image: false } : {}),
      },
      { isDashboardHost: apiClient.isDashboardHost }
    );
    await this.app?.updateSettingsPartial?.({ user_avatar_mode: clean }, { silent: true });
    if (clean !== "initials") {
      await this.refresh(true);
    } else {
      this.app?.mapEngine?.syncUserAvatarPin?.();
    }
    const labelMap = {
      auto_qq: "已切换为自动同步 QQ 头像",
      custom: "已切换为自定义用户头像（可上传本地图片）",
      initials: "已切换为文字徽标「你」",
    };
    this.app?.ui?.toast?.(labelMap[clean] || "用户头像模式已更新");
  }

  async uploadFile(file) {
    if (!file) return false;
    if (file.size > MAX_USER_AVATAR_BYTES) {
      this.app?.ui?.toast?.("用户头像超过 4 MB 大小上限，请压缩后再上传。", "risk");
      return false;
    }
    try {
      const buf = await file.arrayBuffer();
      const base64 = _arrayBufferToBase64(buf);
      const mime = file.type || "image/png";
      const localPreviewDataUrl = `data:${mime};base64,${base64}`;
      const res = await apiClient.uploadUserAvatar({
        base64,
        filename: file.name || "user_avatar.png",
        mime_type: mime,
      });
      this._cacheBust = String(res?.etag || Date.now());
      const resolvedUrl = res?.user_avatar_url || apiClient.getUserAvatarUrl(this._cacheBust);
      store.applyUserAvatar(
        {
          mode: "custom",
          source: "custom",
          has_image: true,
          etag: this._cacheBust,
          image_url: resolvedUrl,
          data_url: res?.data_url || localPreviewDataUrl,
        },
        { isDashboardHost: apiClient.isDashboardHost }
      );
      this.app?.mapEngine?.syncUserAvatarPin?.();
      this.app?.ui?.toast?.(res?.message || "自定义用户头像已上传并生效");
      return true;
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "上传用户头像失败", "risk");
      return false;
    }
  }

  async refresh(force = false, hintPayload = null, { commit = true } = {}) {
    const emit = (payload, opts) => {
      if (!commit) return { user_avatar: payload, isDashboardHost: Boolean(opts?.isDashboardHost) };
      store.applyUserAvatar(payload, opts);
      this.app?.mapEngine?.syncUserAvatarPin?.();
      return null;
    };
    if (store.state.scope === "group") {
      return emit({ mode: "initials", has_image: false, data_url: "", image_url: "" }, { isDashboardHost: apiClient.isDashboardHost });
    }
    const mode = normalizeUserAvatarMode(
      hintPayload?.user_avatar_mode ||
        hintPayload?.user_avatar?.mode ||
        store.state.config?.user_avatar_mode ||
        store.state.user_avatar?.mode ||
        "auto_qq"
    );
    if (mode === "initials") {
      return emit({ mode: "initials", source: "initials", has_image: false, data_url: "", image_url: "" }, { isDashboardHost: apiClient.isDashboardHost });
    }

    if (force) this._cacheBust = String(hintPayload?.etag || hintPayload?.user_avatar?.etag || Date.now());
    const hintUrl = String(hintPayload?.user_avatar_url || hintPayload?.user_avatar?.image_url || store.state.user_avatar?.image_url || "").trim();
    const hintData = String(hintPayload?.data_url || hintPayload?.user_avatar?.data_url || "").trim();

    if (hintData) {
      return emit(
        { mode, source: mode, has_image: true, etag: this._cacheBust, image_url: hintUrl, data_url: hintData },
        { isDashboardHost: apiClient.isDashboardHost }
      );
    }

    const isPendingSource = String(store.state.user_avatar?.source || "") === "auto_qq_pending";
    if (!force && !apiClient.isDashboardHost && hintUrl && !isPendingSource) {
      const bustUrl =
        this._cacheBust && !hintUrl.includes("v=") && !hintUrl.startsWith("data:")
          ? `${hintUrl}${hintUrl.includes("?") ? "&" : "?"}v=${encodeURIComponent(this._cacheBust)}`
          : hintUrl;
      return emit(
        { mode, source: mode, has_image: true, etag: this._cacheBust, image_url: bustUrl },
        { isDashboardHost: false }
      );
    }

    // Query JSON metadata (HTTP 200 even when unconfigured) so standalone & sandboxed iframe resolve real data_url
    try {
      const res = await apiClient.getUserAvatarData({});
      if (res && typeof res === "object") {
        const resData = String(res.data_url || "").trim();
        const resUrl = String(res.image_url || res.user_avatar_url || "").trim();
        const hasImg = Boolean((res.has_image !== false) && (resData || resUrl));
        const bustUrl =
          hasImg && resUrl && !apiClient.isDashboardHost && this._cacheBust && !resUrl.includes("v=") && !resUrl.startsWith("data:")
            ? `${resUrl}${resUrl.includes("?") ? "&" : "?"}v=${encodeURIComponent(this._cacheBust)}`
            : resUrl;
        return emit(
          {
            mode: normalizeUserAvatarMode(res.mode || res.user_avatar_mode || mode),
            source: res.source || mode,
            has_image: hasImg,
            etag: String(res.etag || this._cacheBust),
            image_url: hasImg ? bustUrl : "",
            data_url: hasImg ? resData : "",
          },
          { isDashboardHost: apiClient.isDashboardHost }
        );
      }
    } catch (_) {
      /* 后端暂未配置用户头像时静默保持「你」文字徽标 */
    }
    return null;
  }

  renderSettings(state) {
    if (typeof document === "undefined") return;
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

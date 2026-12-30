import { store } from "./state-store.js";
import { apiClient } from "./api-client.js";
import { normalizeSecretInput, syncCustomImageSecretUi } from "./settings-form-renderer.js";

const keys = {
  "engine-tier": "map_engine_tier",
  "default-map-style": "default_map_style",
  "route-line-mode": "route_line_mode",
  realism: "commute_realism_level",
  "world-familiarity": "world_familiarity",
  "home-city": "user_home_city",
  "home-lat": "user_home_lat",
  "home-lng": "user_home_lng",
  "home-tz": "user_home_timezone",
  "role-tz-mode": "role_timezone_mode",
  "weather-sync-mode": "weather_sync_mode",
  "proxy-url": "proxy_url",
  "proxy-bypass": "proxy_bypass_domains",
  "avatar-url": "character_avatar_url",
  "custom-image-url": "custom_image_api_url",
  "custom-image-key": "custom_image_api_key",
  "custom-image-model": "custom_image_model",
  "image-model-custom-inline": "custom_image_model",
  "llm-scene-prompt": "llm_provider_scene_prompt",
  "llm-world-gen": "llm_provider_world_gen",
  "vision-map-analyze": "vision_provider_map_analyze",
  "image-backend-pref": "image_backend_preference",
  "companion-image-route": "companion_image_route",
  "enable-art-vision-review": "enable_art_vision_review",
  "enable-online-routing": "enable_online_routing",
  "auto-scene-art": "scene_auto_generate",
  "scene-auto-cooldown": "scene_auto_generate_cooldown_minutes",
  "scene-auto-daily-limit": "scene_auto_generate_daily_limit",
  "scene-auto-decision-gate": "scene_auto_decision_gate",
  "auto-photo-on-arrival": "auto_photo_on_arrival",
  "autonomous-photo-share-mode": "autonomous_photo_share_mode",
  "autonomous-photo-daily-limit": "autonomous_photo_daily_limit",
  "autonomous-photo-cooldown": "autonomous_photo_cooldown_minutes",
  "lite-mode": "lite_performance_mode",
};

const field = id => (typeof document !== "undefined" && typeof document.getElementById === "function"
  ? document.getElementById("settings-" + id)
  : null);
const mark = message => {
  const el = field("write-status");
  if (el) el.textContent = message;
};

export function hasUnsavedSettingsChanges(app) {
  const session = app?.settingsSession;
  if (!session || session.readOnly) return false;
  if (session.changed?.size > 0) return true;
  const keyEl = field("custom-image-key");
  if (keyEl && normalizeSecretInput(keyEl.value)) return true;
  const proxyEl = field("proxy-url");
  if (proxyEl && String(proxyEl.value || "").trim()) return true;
  if (field("clear-custom-image-key")?.checked) return true;
  if (field("clear-proxy")?.checked) return true;
  return false;
}

export async function confirmDiscardUnsavedSettings(app, actionLabel = "离开设置") {
  if (!hasUnsavedSettingsChanges(app)) return true;
  const label = String(actionLabel || "离开设置").trim();
  const message = `当前设置中有尚未保存的更改（含未保存密钥）。继续「${label}」将关闭设置弹窗并放弃这些修改，是否确认继续？`;
  if (typeof app?.confirmDiscardSettings === "function") {
    return Boolean(await app.confirmDiscardSettings({ actionLabel: label, message }));
  }
  if (
    typeof document !== "undefined" &&
    typeof document.createElement === "function" &&
    document.body &&
    typeof document.body.appendChild === "function"
  ) {
    const dialog = document.createElement("dialog");
    if (typeof dialog?.showModal === "function") {
      dialog.className = "mc-review";
      dialog.setAttribute("aria-label", "放弃未保存的设置更改");
      dialog.innerHTML = `
        <div class="mc-review-content">
          <h2>有未保存的设置更改</h2>
          <p></p>
        </div>
        <div class="mc-review-actions">
          <button type="button" class="mc-btn" data-unsaved-cancel autofocus>留下继续编辑</button>
          <button type="button" class="mc-btn mc-btn-primary" data-unsaved-confirm>放弃修改并继续</button>
        </div>`;
      dialog.querySelector("p").textContent = message;
      return await new Promise((resolve) => {
        let settled = false;
        const finish = (confirmed) => {
          if (settled) return;
          settled = true;
          resolve(Boolean(confirmed));
        };
        const cancelBtn = dialog.querySelector("[data-unsaved-cancel]");
        const confirmBtn = dialog.querySelector("[data-unsaved-confirm]");
        cancelBtn.onclick = () => {
          finish(false);
          dialog.close("cancel");
        };
        confirmBtn.onclick = () => {
          finish(true);
          dialog.close("confirm");
        };
        dialog.addEventListener("cancel", () => finish(false), { once: true });
        dialog.addEventListener("close", () => {
          finish(false);
          dialog.remove();
        }, { once: true });
        dialog.addEventListener("keydown", (ev) => ev.stopPropagation());
        document.body.appendChild(dialog);
        dialog.showModal();
      });
    }
  }
  if (typeof globalThis.confirm === "function") {
    return Boolean(globalThis.confirm(message));
  }
  return false;
}

function valueOf(input) {
  if (input.type === "checkbox") return input.checked;
  if (input.type === "number" || input.id === "settings-realism") {
    if (!input.value.trim() || !Number.isFinite(Number(input.value))) throw new Error("请填写有效的数值。");
    return Number(input.value);
  }
  return input.value.trim();
}

function changes(session) {
  const result = {};
  for (const id of session.changed) {
    const key = keys[id];
    if (!key) continue;
    const input = field(id);
    if (!input) continue;
    const rawValue = valueOf(input);
    const value = key === "custom_image_api_key" ? normalizeSecretInput(rawValue) : rawValue;
    if (key === "custom_image_api_key" && !value) continue;
    if (key === "proxy_url" && !value && session.config.proxy_configured) continue;
    const parsed = key === "proxy_bypass_domains" ? value.split(/[,，;\n]+/).map(item => item.trim()).filter(Boolean) : value;
    if (JSON.stringify(session.config[key]) !== JSON.stringify(parsed)) result[key] = parsed;
  }
  if (field("clear-proxy")?.checked) {
    delete result.proxy_url;
    result.clear_proxy = true;
  }
  if (field("clear-custom-image-key")?.checked) {
    delete result.custom_image_api_key;
    result.clear_custom_image_api_key = true;
  }
  if (Object.hasOwn(result, "scene_auto_generate")) result.auto_generate_scene_art = result.scene_auto_generate;
  return result;
}

function clearSecrets(config = null) {
  const keyEl = field("custom-image-key");
  if (keyEl) {
    keyEl.value = "";
    if (keyEl.type !== "password") keyEl.type = "password";
  }
  const clearKeyEl = field("clear-custom-image-key");
  if (clearKeyEl) clearKeyEl.checked = false;
  const proxyEl = field("proxy-url");
  if (proxyEl) proxyEl.value = "";
  const clearProxyEl = field("clear-proxy");
  if (clearProxyEl) clearProxyEl.checked = false;
  if (config) syncCustomImageSecretUi(config);
  else {
    const eyeBtn = document.getElementById("btn-toggle-custom-image-key-vis");
    if (eyeBtn) {
      eyeBtn.hidden = true;
      eyeBtn.setAttribute("aria-pressed", "false");
      eyeBtn.textContent = "👁";
    }
  }
}

export function bindSettingsForm(app) {
  const modal = document.getElementById("modal-settings");
  const form = field("form");
  if (!form || !modal) return;
  const close = () => {
    app.settingsSession = null;
    clearSecrets();
    app.modelSettings?.cancelCitySearch?.();
  };
  new MutationObserver(() => {
    if (!modal.classList.contains("is-open")) close();
  }).observe(modal, { attributes: true, attributeFilter: ["class"] });
  store.subscribe(() => {
    if (app.settingsSession && app.settingsSession.target !== store.target) {
      app.ui.closeModal("modal-settings");
      close();
    }
  });
  app.beginSettingsEdit = () => {
    if (app.settingsSession && app.settingsSession.target === store.target) return;
    const config = store.state.config;
    const readOnly = store.target.scope !== "private" || !store.target.role_id || !store.target.world_id ||
      !Number.isInteger(config?.settings_revision);
    app.settingsSession = { target: store.target, revision: config?.settings_revision, config, readOnly,
      changed: new Set(), version: 0, pending: false };
    const keyEl = field("custom-image-key");
    if (keyEl) {
      keyEl.value = "";
      if (keyEl.type !== "password") keyEl.type = "password";
    }
    const clearKeyEl = field("clear-custom-image-key");
    if (clearKeyEl) clearKeyEl.checked = false;
    if (field("clear-proxy")) field("clear-proxy").checked = false;
    if (field("clear-proxy-wrap")) field("clear-proxy-wrap").hidden = !config?.proxy_configured;
    for (const input of form.elements) {
      if (input.hasAttribute("data-close-modal")) continue;
      if (readOnly && !input.disabled) {
        input.dataset.scopeDisabled = "1";
        input.disabled = true;
      } else if (!readOnly && input.dataset.scopeDisabled) {
        delete input.dataset.scopeDisabled;
        input.disabled = false;
      }
    }
    syncCustomImageSecretUi(config || {}, { readOnly });
    const locked = Boolean(window.__MC_ANDROID_LOCKED_THEME__);
    for (const button of form.querySelectorAll("[data-pick-theme], #settings-auto-follow-cottage")) {
      button.disabled = readOnly || locked;
    }
    mark(readOnly ? "当前仅可查看。请在已更新的私人窗口中修改设置。" :
      locked ? "本页外观跟随手机主题，请在手机设置中切换。" : "");
    app.modelSettings?.resetCity?.();
  };
  const eyeBtn = document.getElementById("btn-toggle-custom-image-key-vis");
  eyeBtn?.addEventListener("click", () => {
    const session = app.settingsSession;
    const keyEl = field("custom-image-key");
    if (!keyEl || (session && session.readOnly)) return;
    if (!normalizeSecretInput(keyEl.value)) {
      keyEl.type = "password";
      syncCustomImageSecretUi(session?.config || store.state.config || {}, { readOnly: Boolean(session?.readOnly) });
      return;
    }
    keyEl.type = keyEl.type === "password" ? "text" : "password";
    syncCustomImageSecretUi(session?.config || store.state.config || {}, { readOnly: Boolean(session?.readOnly) });
  });

  const changed = event => {
    const session = app.settingsSession;
    if (!session || session.readOnly || !event.target?.id?.startsWith("settings-")) return;
    const id = event.target.id.slice(9);
    if (!(id in keys) && id !== "clear-proxy" && id !== "clear-custom-image-key") return;
    session.changed.add(id);
    session.version++;
    if (id === "proxy-url" && field("clear-proxy")) field("clear-proxy").checked = false;
    if (id === "custom-image-key") {
      const clearKeyEl = field("clear-custom-image-key");
      if (clearKeyEl && normalizeSecretInput(field("custom-image-key")?.value)) clearKeyEl.checked = false;
    }
    if (id === "clear-custom-image-key" && field("clear-custom-image-key")?.checked) {
      const keyEl = field("custom-image-key");
      if (keyEl) {
        keyEl.value = "";
        keyEl.type = "password";
      }
    }
    if (id === "custom-image-url" || id === "custom-image-key" || id === "clear-custom-image-key") {
      syncCustomImageSecretUi(session.config || {}, { readOnly: session.readOnly });
    }
  };
  form.addEventListener("input", changed);
  form.addEventListener("change", changed);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const session = app.settingsSession;
    if (!session || session.pending || session.readOnly || session.target !== store.target) return;
    const version = session.version;
    const submit = document.getElementById("btn-settings-save");
    session.pending = submit.disabled = true;
    try {
      const model = await app.ensureModelSettings();
      if (session !== app.settingsSession || session.version !== version) return;
      if (!model.validateCity?.()) return;
      const patch = changes(session);
      if (!Object.keys(patch).length && !session.hostPending) {
        app.ui.closeModal(modal.id);
        return;
      }
      mark("正在保存…");
      const success = await app.updateSettingsPartial(patch, { session, reloadEngine: true });
      if (session !== app.settingsSession) return;
      if (!success) {
        mark("未确认保存。你的修改已保留，请核对当前版本。");
        return;
      }
      if (session.version !== version) {
        session.config = store.state.config;
        mark("已保存提交时的内容，后续修改仍在这里。");
        return;
      }
      session.changed.clear();
      session.config = store.state.config;
      app.ui.syncSettingsForm?.(store.state);
      const keyEl = field("custom-image-key");
      if (keyEl) {
        keyEl.value = "";
        keyEl.type = "password";
      }
      if (field("clear-custom-image-key")) field("clear-custom-image-key").checked = false;
      if (field("clear-proxy")) field("clear-proxy").checked = false;
      if (field("clear-proxy-wrap")) field("clear-proxy-wrap").hidden = !session.config.proxy_configured;
      syncCustomImageSecretUi(session.config || {}, { readOnly: session.readOnly });
      if (session.hostPending) mark("本地已保存，宿主尚未确认。再次保存可重试同步。");
      else app.ui.closeModal(modal.id);
    } catch (error) {
      if (session === app.settingsSession) mark(error.message || "保存失败，请重试。");
    } finally {
      session.pending = false;
      if (session === app.settingsSession) submit.disabled = false;
    }
  });
}

async function applyChanges(app, partial, target, reloadEngine) {
  if ("character_avatar_mode" in partial || "character_avatar_url" in partial) await app._hydrateAvatar(true);
  if (target !== store.target) return;
  if ("weather_sync_mode" in partial) {
    await app.refreshState?.({ silent: true, full: false }).catch?.(() => {});
  }
  if ("route_line_mode" in partial) app.mapEngine?.setRouteLineMode?.(partial.route_line_mode, { persist: false, silent: true });
  const style = partial.default_map_style;
  const reload = reloadEngine && ["proxy_url", "clear_proxy", "proxy_bypass_domains", "map_engine_tier"].some(key => key in partial);
  if (!style && !reload) return;
  if (app.isTextRenderTier?.() || !app.mapEngine) return "地图设置已保存，下次开启地图时生效。";
  if (style === "vector") return app.switchMapSubView("custom");
  if (reload) {
    const tier = partial.map_engine_tier || store.state.config?.map_engine_tier || "auto";
    const result = await app.mapEngine.switchTier(tier, { silent: true });
    if (result === false || result?.ok === false) return "已保存，地图切换失败，请重试。";
  }
  if (style && target === store.target) await app.selectMapLayer(style);
}

async function persist(app, partial, { reloadEngine, silent, suppressErrorToast, session }, target) {
  if (target !== store.target || (session && session !== app.settingsSession)) return false;
  const revision = session?.revision ?? store.state.config?.settings_revision;
  if (target.scope !== "private" || !target.role_id || !target.world_id || !Number.isInteger(revision)) {
    if (!suppressErrorToast) app.ui.toast("请在最新的私人设置页中操作。", "warn");
    return false;
  }
  try {
    const res = await apiClient.updateSettings({ ...partial, ...target, base_settings_revision: revision });
    if (target !== store.target) return false;
    if (!res?.config || res.refused || res.conflict || res.ok === false || !Number.isInteger(res.settings_revision) ||
        res.world?.world_id !== target.world_id || res.world.role_id !== target.role_id) {
      throw new Error("服务未确认保存，请核对角色和世界。");
    }
    if (session) {
      session.revision = res.settings_revision;
      session.hostPending = res.host_status === "pending";
    }
    store.applyLivePatch({ ...res, scene_snapshot: undefined }, "settings_update");
    let notice;
    try {
      notice = await applyChanges(app, partial, target, reloadEngine);
    } catch {
      notice = "设置已保存。当前画面更新失败，请重新载入。";
    }
    if (target !== store.target) return false;
    if (res.host_status === "pending") app.ui.toast("已在本地保存，宿主尚未确认。", "warn");
    else if (notice) app.ui.toast(notice, "info");
    else if (!silent) app.ui.toast("已保存设置。");
    return true;
  } catch (error) {
    if (target === store.target && !suppressErrorToast) app.ui.toast(error.message || "设置保存失败", "risk");
    return false;
  }
}

// Immediate actions such as a theme change may share a revision with an open
// settings form. Serialize those writes and never retry a version conflict.
export function saveSettings(app, partial, options, target) {
  const previous = app._settingsWrite || Promise.resolve();
  const write = previous.then(() => persist(app, partial, options, target));
  app._settingsWrite = write.catch(() => false);
  return write;
}

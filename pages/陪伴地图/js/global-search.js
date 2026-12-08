/**
 * 陪伴地图 v2.4 · 生态标准 6 层 Ctrl+K 全局搜索命令面板 (IME-Safe · 触控友好)
 * ----------------------------------------------------------------------------
 * - `Ctrl+K` / `Cmd+K` 与顶部栏「🔍 搜索」按钮一键呼出。
 * - 严格中文输入法安全（`compositionstart` / `compositionend` + `ev.isComposing` / `keyCode === 229` 守卫）：
 *   拼音候选态按回车绝不误触跳转！
 * - 完整 6 层分类筛选芯片、键盘 `↑`/`↓`/`Tab`/`Enter`/`Esc` 导航、触控大点击热区。
 * - 第 6 层设置项回车直达设置弹窗，平滑滚动至目标控件并触发暖金脉冲高亮环（`.mc-setting-pulse`）。
 */

import { store } from "./state-store.js";
import {
  buildAllSixLayerItems,
  SEARCH_LAYERS,
  searchSixLayerItems,
} from "./global-search-index.js";
import { createSearchHelpButton, openSearchGuideModal } from "./search-guide-modal.js";
import { createImeGuard, isImeEventGuarded } from "./ime-guard.js";
import {
  ensurePhotoAutonomySettingsSection,
  syncPhotoAutonomySettingsControls,
} from "./settings-media-controller.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * 判断键盘事件是否处于 CJK 输入法组词态（必须放行给 IME 选词，严禁拦截 Enter）。
 */
export function isImeComposingEvent(ev, composingFlag = false) {
  return Boolean(composingFlag || isImeEventGuarded(ev));
}

export class GlobalSearchPalette {
  constructor(app) {
    this.app = app;
    this.isOpen = false;
    this.activeLayer = "all";
    this.query = "";
    this.activeIndex = 0;
    this._isComposing = false;
    this._allItems = [];
    this._visibleItems = [];
    this._bound = false;
    this._pulseTimer = null;
  }

  bindEvents() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    document.getElementById("btn-open-global-search")?.addEventListener("click", () => this.open());

    const backdrop = document.getElementById("modal-global-search");
    const input = document.getElementById("global-search-input");
    const clearBtn = document.getElementById("btn-global-search-clear");
    const closeBtn = document.getElementById("btn-global-search-close");
    this._ensureHelpButton(backdrop, closeBtn);

    backdrop?.addEventListener("click", (ev) => {
      if (ev.target === backdrop) this.close();
    });
    closeBtn?.addEventListener("click", () => this.close());
    clearBtn?.addEventListener("click", () => {
      this.query = "";
      if (input) {
        input.value = "";
        input.focus();
      }
      this.activeIndex = 0;
      this._render();
    });

    // 严格 CJK IME 组词安全守卫（含 Safari compositionend 80ms 宽限窗）
    this._imeGuard = createImeGuard(input);
    input?.addEventListener("compositionstart", () => {
      this._isComposing = true;
    });
    input?.addEventListener("compositionend", () => {
      this._isComposing = false;
      this.query = input.value || "";
      this.activeIndex = 0;
      this._render();
    });
    input?.addEventListener("input", (ev) => {
      if (this._isComposing || ev?.isComposing || ev?.keyCode === 229) return;
      this.query = input.value || "";
      this.activeIndex = 0;
      this._render();
    });

    input?.addEventListener("keydown", (ev) => {
      if (this._imeGuard?.isGuarded(ev) || isImeComposingEvent(ev, this._isComposing)) return;
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        if (this._visibleItems.length) {
          this.activeIndex = (this.activeIndex + 1) % this._visibleItems.length;
          this._syncSelectionHighlight();
        }
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        if (this._visibleItems.length) {
          this.activeIndex = (this.activeIndex - 1 + this._visibleItems.length) % this._visibleItems.length;
          this._syncSelectionHighlight();
        }
      } else if (ev.key === "Tab") {
        ev.preventDefault();
        const idx = SEARCH_LAYERS.findIndex((l) => l.id === this.activeLayer);
        const dir = ev.shiftKey ? -1 : 1;
        this.activeLayer = SEARCH_LAYERS[(idx + dir + SEARCH_LAYERS.length) % SEARCH_LAYERS.length].id;
        this.activeIndex = 0;
        this._render();
      } else if (ev.key === "Enter") {
        ev.preventDefault();
        const chosen = this._visibleItems[this.activeIndex];
        if (chosen) this.executeItem(chosen);
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        this.close();
      }
    });

    // 全局 Ctrl+K / Cmd+K 快捷键
    window.addEventListener("keydown", (ev) => {
      if (isImeComposingEvent(ev, this._isComposing)) return;
      if ((ev.ctrlKey || ev.metaKey) && String(ev.key || "").toLowerCase() === "k") {
        ev.preventDefault();
        if (this.isOpen) this.close();
        else this.open();
      }
    });
  }

  open({ initialLayer = "all", initialQuery = "" } = {}) {
    const backdrop = document.getElementById("modal-global-search");
    const input = document.getElementById("global-search-input");
    if (!backdrop) return;

    this.isOpen = true;
    this.activeLayer = SEARCH_LAYERS.some((l) => l.id === initialLayer) ? initialLayer : "all";
    this.query = String(initialQuery || "");
    this.activeIndex = 0;
    this._allItems = buildAllSixLayerItems(store.state);

    backdrop.classList.add("is-open");
    backdrop.removeAttribute("hidden");
    this._ensureHelpButton(backdrop, document.getElementById("btn-global-search-close"));
    if (input) {
      input.value = this.query;
      requestAnimationFrame(() => {
        input.focus();
        input.select?.();
      });
    }
    this._render();
  }

  _ensureHelpButton(backdrop, closeBtn) {
    if (!backdrop || typeof document === "undefined") return;
    if (document.getElementById("btn-global-search-help")) return;
    const row = backdrop.querySelector?.(".mc-gs-input-row") || closeBtn?.parentElement;
    if (!row) return;
    const helpBtn = createSearchHelpButton({
      id: "btn-global-search-help",
      label: "? 使用说明",
      context: "ctrl_k_search",
      className: "mc-ge-search-help mc-gs-help-btn",
    });
    if (!helpBtn) return;
    if (closeBtn && closeBtn.parentElement === row) row.insertBefore(helpBtn, closeBtn);
    else row.appendChild(helpBtn);
  }

  close() {
    const backdrop = typeof document !== "undefined" ? document.getElementById("modal-global-search") : null;
    this.isOpen = false;
    this._isComposing = false;
    if (backdrop) {
      backdrop.classList.remove("is-open");
    }
  }

  _render() {
    const chipsHost = document.getElementById("global-search-chips");
    const listHost = document.getElementById("global-search-results");
    const clearBtn = document.getElementById("btn-global-search-clear");
    const statusEl = document.getElementById("global-search-status");
    if (clearBtn) clearBtn.hidden = !this.query;

    const { results, countsByLayer } = searchSixLayerItems(this._allItems, this.query, {
      layer: this.activeLayer,
      limit: 42,
    });
    this._visibleItems = results;
    if (this.activeIndex >= results.length) this.activeIndex = 0;

    if (chipsHost) {
      chipsHost.innerHTML = SEARCH_LAYERS.map((layer) => {
        const count = countsByLayer[layer.id] || 0;
        const active = this.activeLayer === layer.id;
        return `<button type="button" class="mc-gs-chip${active ? " is-active" : ""}" data-gs-layer="${layer.id}">
          <span aria-hidden="true">${layer.icon}</span>
          <span>${esc(layer.label)}</span>
          <span class="mc-gs-chip-count">${count}</span>
        </button>`;
      }).join("");
      chipsHost.querySelectorAll("[data-gs-layer]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.activeLayer = btn.getAttribute("data-gs-layer") || "all";
          this.activeIndex = 0;
          this._render();
          document.getElementById("global-search-input")?.focus();
        });
      });
    }

    if (statusEl) {
      statusEl.textContent = this.query
        ? `找到 ${results.length} 项匹配 · ↑↓ 选择 · Enter 直达 · Tab 切分类`
        : `共索引 ${this._allItems.length} 项（6 层全覆盖 · 支持中文 / 拼音首字母 / 同义词）`;
    }

    if (!listHost) return;
    if (!results.length) {
      listHost.innerHTML = `
        <div class="mc-gs-empty">
          <strong>未找到与「${esc(this.query)}」匹配的结果</strong>
          <p class="mc-hint">试试搜索：3D建筑、卫星、手账、钢琴、代理、QQ头像、省电、迷雾，或输入拼音首字母（如 wxdq / sz / qqtx）。</p>
          <button type="button" class="mc-ge-search-help mc-gs-empty-help" id="btn-global-search-empty-help">? 查看搜索语法与 3D 漫游使用说明</button>
        </div>
      `;
      listHost.querySelector("#btn-global-search-empty-help")?.addEventListener("click", () => {
        openSearchGuideModal({ context: "ctrl_k_empty" });
      });
      return;
    }

    const layerLabelMap = Object.fromEntries(SEARCH_LAYERS.map((l) => [l.id, l.label]));
    listHost.innerHTML = results
      .map((item, idx) => {
        const isActive = idx === this.activeIndex;
        return `
          <button type="button" class="mc-gs-item${isActive ? " is-active" : ""}" data-gs-idx="${idx}" role="option" aria-selected="${isActive ? "true" : "false"}">
            <span class="mc-gs-item-ico" aria-hidden="true">${item.icon || "✦"}</span>
            <span class="mc-gs-item-body">
              <span class="mc-gs-item-title">${esc(item.title)}</span>
              ${item.subtitle ? `<span class="mc-gs-item-sub">${esc(item.subtitle)}</span>` : ""}
            </span>
            <span class="mc-gs-item-tag">${esc(layerLabelMap[item.layer] || item.layer)}</span>
          </button>
        `;
      })
      .join("");

    listHost.querySelectorAll("[data-gs-idx]").forEach((btn) => {
      btn.addEventListener("mouseenter", () => {
        this.activeIndex = Number(btn.getAttribute("data-gs-idx")) || 0;
        this._syncSelectionHighlight(false);
      });
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-gs-idx")) || 0;
        const chosen = this._visibleItems[idx];
        if (chosen) this.executeItem(chosen);
      });
    });
  }

  _syncSelectionHighlight(scrollIntoView = true) {
    const listHost = document.getElementById("global-search-results");
    if (!listHost) return;
    listHost.querySelectorAll("[data-gs-idx]").forEach((btn, idx) => {
      const active = idx === this.activeIndex;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
      if (active && scrollIntoView) {
        btn.scrollIntoView?.({ block: "nearest" });
      }
    });
  }

  executeItem(item) {
    if (!item || !item.action) return;
    const act = item.action;
    const app = this.app;
    this.close();

    switch (act.type) {
      case "map_layer":
        app?.selectMapLayer?.(act.mode);
        return;
      case "map_sub":
        app?.switchMapSubView?.(act.sub);
        return;
      case "globe_overview":
        store.set({ activeView: "map", mapSubView: "world" }, "globe_overview");
        requestAnimationFrame(() => {
          app?.mapEngine?.resize?.();
          app?.mapEngine?.flyToGlobe?.();
        });
        return;
      case "toggle_fog":
        app?.toggleFogWithToast?.() ?? store.set({ showFog: !store.state.showFog }, "toggle_fog");
        return;
      case "open_photo_wall":
        app?.photoWall?.open?.();
        return;
      case "set_route_line_mode":
        app?.setRouteLineMode?.(act.mode);
        return;
      case "replay_onboarding_tour":
        app?.replayOnboardingTour?.();
        return;
      case "toggle_expand":
        document.getElementById("btn-ge-expand")?.click();
        return;
      case "locate_role":
        app?.locateRole?.();
        return;
      case "locate_user":
        app?.locateUser?.();
        return;
      case "switch_view":
        app?.switchView?.(act.view);
        return;
      case "focus_place":
        app?.focusPlaceById?.(act.placeId);
        return;
      case "enter_indoor":
        store.set({ activeView: "indoor", activeIndoorSpaceId: act.spaceId, inspectedRoomId: null }, "gs_indoor_space");
        app?.indoorRenderer?.render?.(store.state);
        return;
      case "indoor_floor":
        store.set(
          { activeView: "indoor", activeIndoorSpaceId: act.spaceId, activeIndoorFloorId: act.floorId, inspectedRoomId: null },
          "gs_indoor_floor"
        );
        app?.indoorRenderer?.render?.(store.state);
        return;
      case "indoor_room":
        store.set(
          { activeView: "indoor", activeIndoorSpaceId: act.spaceId, activeIndoorFloorId: act.floorId, inspectedRoomId: act.roomId },
          "gs_indoor_room"
        );
        app?.indoorRenderer?.render?.(store.state);
        return;
      case "indoor_furniture":
        store.set(
          {
            activeView: "indoor",
            activeIndoorSpaceId: act.spaceId,
            activeIndoorFloorId: act.floorId,
            inspectedRoomId: act.roomId,
            indoorStudioOpen: false,
          },
          "gs_indoor_furniture"
        );
        app?.indoorRenderer?.focusFurniture?.(act.roomId, act.furnitureIndex);
        return;
      case "open_album":
        app?.travelAlbum?.open?.({ focusEntryId: act.entryId || null });
        return;
      case "open_scene_memory":
        if (act.memory && app?.memoryModal?.open) {
          app.memoryModal.open(act.memory);
        } else {
          store.set({ activeView: "scene", sceneDrawerOpen: true, sceneDrawerTab: "memories" }, "gs_memory");
        }
        return;
      case "open_skill_guide":
        app?.worldWelcome?.openSkillGuideModal?.();
        return;
      case "open_photo":
        if (act.pin) app?.ui?.openPhotoLightbox?.(act.pin);
        return;
      case "open_indoor_studio":
        store.set({ activeView: "indoor", indoorStudioOpen: true }, "gs_indoor_studio");
        app?.indoorRenderer?.render?.(store.state);
        return;
      case "open_workshop":
        store.set({ workshopOpen: true }, "gs_workshop");
        return;
      case "upload_map":
        app?.switchMapSubView?.("custom");
        setTimeout(() => document.getElementById("input-vector-backdrop-file")?.click(), 60);
        return;
      case "ai_vision":
        app?.switchMapSubView?.("custom");
        setTimeout(() => document.getElementById("btn-vector-vision-analyze")?.click(), 60);
        return;
      case "export_worldpack":
        document.getElementById("btn-export-worldpack")?.click();
        return;
      case "join_companion":
        app?.performPresenceAction?.("join");
        return;
      case "regenerate_scene_art":
        app?.switchView?.("scene");
        app?.generateSceneArt?.({ force: true });
        return;
      case "open_custom_scene_art":
        app?.switchView?.("scene");
        setTimeout(() => app?.customSceneArt?.open?.(), 50);
        return;
      case "open_mood_panel":
        app?.switchView?.("scene");
        setTimeout(() => app?.moodPopover?.open?.(document.getElementById("btn-scene-mood-cycle")), 50);
        return;
      case "restore_live_mood":
        app?.performPresenceAction?.("set_mood", null, null, "auto");
        return;
      case "open_custom_mood":
        app?.switchView?.("scene");
        setTimeout(() => app?.moodPopover?.open?.(document.getElementById("btn-scene-mood-cycle"), { focusCustom: true }), 50);
        return;
      case "open_standalone":
        if (document.getElementById("btn-ge-popout")) {
          document.getElementById("btn-ge-popout").click();
        } else {
          app?.openStandalonePage?.();
        }
        return;
      case "preview_offline_globe":
        app?.offlinePacksUi?.previewOfflineGlobe?.();
        return;
      case "open_perf_tuner":
        Promise.resolve(app?.ensureCinemaControllers?.())
          .then(() => {
            if (typeof app?.openPerformanceTuner === "function") {
              app.openPerformanceTuner();
            } else {
              this.jumpToSettingField("btn-open-perf-tuner");
            }
          })
          .catch(() => this.jumpToSettingField("btn-open-perf-tuner"));
        return;
      case "open_expansion_hub":
        Promise.resolve(app?.ensureCinemaControllers?.())
          .then(() => {
            if (typeof app?.openExpansionHub === "function") {
              app.openExpansionHub();
            } else {
              this.jumpToSettingField("btn-open-expansion-hub");
            }
          })
          .catch(() => this.jumpToSettingField("btn-open-expansion-hub"));
        return;
      case "open_setting":
        this.jumpToSettingField(act.targetId, {
          focusId: act.focusId || "",
          expandOfflinePanel: Boolean(act.expandOfflinePanel),
        });
        return;
      default:
        return;
    }
  }

  jumpToSettingField(targetId, opts = {}) {
    if (!targetId || typeof document === "undefined") return;
    ensurePhotoAutonomySettingsSection();
    syncPhotoAutonomySettingsControls(store.state);
    this.app?.ui?.openModal?.("modal-settings");
    this.app?.ensureCinemaControllers?.();
    this.app?.offlinePacksUi?.refresh?.();
    this.app?.modelSettings?.refreshProviders?.();
    if (opts.expandOfflinePanel || targetId === "settings-offline-packs-section") {
      this.app?.offlinePacksUi?.setExpanded?.(true);
    }
    requestAnimationFrame(() => {
      const target = (opts.focusId && document.getElementById(opts.focusId)) || document.getElementById(targetId);
      if (!target) return;
      const highlightBox = target.closest?.(".mc-fuse-card, .mc-field, label") || target;
      highlightBox.scrollIntoView?.({ behavior: "smooth", block: "center" });
      if (typeof target.focus === "function" && ["INPUT", "SELECT", "TEXTAREA", "BUTTON"].includes(target.tagName)) {
        try {
          target.focus({ preventScroll: true });
        } catch (_) {
          target.focus();
        }
      }
      document.querySelectorAll(".mc-setting-pulse").forEach((el) => el.classList.remove("mc-setting-pulse"));
      highlightBox.classList.add("mc-setting-pulse");
      if (this._pulseTimer) clearTimeout(this._pulseTimer);
      this._pulseTimer = setTimeout(() => {
        highlightBox.classList.remove("mc-setting-pulse");
        this._pulseTimer = null;
      }, 2400);
    });
  }
}

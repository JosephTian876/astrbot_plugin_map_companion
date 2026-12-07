/**
 * 陪伴地图 v2.4.3 · 「此刻场景 · 定制重绘与编图微调」悬浮面板 (SceneCustomArtPopover)
 * ----------------------------------------------------------------------------
 * - 顶部 Split Pill (`✨ 重新绘景` | `▾`) 右侧下拉触发展开：
 *   * 桌面端：轻量暖纸玻璃 Popover 锚定右上角工具栏下方，不遮挡画面主视觉；
 *   * 移动端 (<= 640px)：丝滑底部抽屉 Sheet + 半透明遮罩，390x844 零裁切零溢出。
 * - 支持自然语言画面需求（500 字计数）、6 个高频快捷氛围标签、
 *   「按需求重绘（文生图）」vs「基于当前图微调（编图）」双模式切换（后端能力感知）、
 *   5 档画幅比例、同步收录进陪伴「产出图库」开关（默认开启）、智能润色中文需求开关、
 *   留影备注，以及默认折叠的「高级：查看/微调最终生图提示词」实时预览。
 * - 完整键盘与输入法安全：Esc 关闭、Ctrl/Cmd+Enter 提交、中文 IME 组合输入零误触。
 */

import { apiClient } from "./api-client.js";
import { DEFAULT_NAI_MODEL_OPTIONS, buildProviderOptionList } from "./model-settings-panel.js";
import { detectStageAspectRatio } from "./scene-art-gallery.js";
import { safeStorageGet, safeStorageSet, store } from "./state-store.js";
import { createImeGuard, isImeEventGuarded } from "./ime-guard.js";

export const MAX_CUSTOM_NOTE_LEN = 500;
export const MAX_RAW_NAI_TAGS_LEN = 2200;
export const SCENE_PROMPT_MODES = Object.freeze(["blend_scene", "custom_priority", "raw_nai_tags"]);
export const SCENE_ART_RATIO_STORAGE_KEY = "mc_scene_art_aspect_ratio_v1";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export const QUICK_SCENE_ART_CHIPS = Object.freeze([
  { id: "dusk_backlight", label: "黄昏逆光", text: "黄昏逆光" },
  { id: "window_precip", label: "窗外飘雪/细雨", text: "窗外飘细雪" },
  { id: "wide_distance", label: "拉远景别", text: "镜头拉远一点展示更多空间与环境" },
  { id: "close_up", label: "近景特写", text: "近景特写突出神态与细节" },
  { id: "warm_indoor", label: "暖黄室内光", text: "柔和暖黄室内灯光氛围" },
  { id: "clean_comp", label: "精简构图", text: "精简构图保留自然呼吸感与留白" },
]);

export const SCENE_ART_ASPECT_RATIOS = Object.freeze(["16:9", "3:2", "4:3", "1:1", "3:4"]);

/**
 * 纯函数：解析此刻场景当前应高亮/沿用的画幅比例，确保面板高亮与实图画幅始终一致：
 * 1. 优先使用用户已持久化选择的画幅（server ui_prefs 或 safeStorage）；
 * 2. 否则沿用当前正在展示场景图的真实画幅（绝不在 16:9 实图上误高亮 4:3）；
 * 3. 均不存在时再按舞台容器尺寸自动匹配。
 */
export function resolvePreferredSceneAspectRatio(state = {}, stageEl = null, savedRatio = "") {
  const prefCandidates = [
    savedRatio,
    state?.ui_prefs?.scene_art_aspect_ratio,
    state?.scene_art?.aspect_ratio,
    state?.scene_snapshot?.scene_art?.aspect_ratio,
  ];
  for (const cand of prefCandidates) {
    const clean = String(cand || "").trim();
    if (SCENE_ART_ASPECT_RATIOS.includes(clean)) return clean;
  }
  return detectStageAspectRatio(stageEl);
}

/**
 * 纯函数：统一构造 `/api/scene/generate-art` 请求体（保持 app.js 简洁紧凑）。
 */
export function buildSceneArtRequestPayload(opts = {}, state = {}, stageEl = null, isDashboardHost = false) {
  const {
    force = false,
    placeId = null,
    pinToPlace = true,
    caption = "",
    auto = false,
    customNote = "",
    mode = "generate",
    promptMode = "blend_scene",
    negativePrompt = "",
    naiModelOverride = "",
    llmProviderId = "",
    aspectRatio = "",
    saveToCompanionAlbum = true,
    refinePromptWithLlm = null,
    promptOverride = "",
    triggerSource = "",
  } = opts || {};
  const persistedRatio = safeStorageGet(SCENE_ART_RATIO_STORAGE_KEY);
  const effRatio = SCENE_ART_ASPECT_RATIOS.includes(aspectRatio)
    ? aspectRatio
    : resolvePreferredSceneAspectRatio(state, stageEl, persistedRatio);
  const effPromptMode = SCENE_PROMPT_MODES.includes(promptMode) ? promptMode : "blend_scene";
  const maxNoteLen = effPromptMode === "raw_nai_tags" ? MAX_RAW_NAI_TAGS_LEN : MAX_CUSTOM_NOTE_LEN;
  const payload = {
    role_id: state?.world?.role_id,
    place_id: placeId || state?.scene_snapshot?.place_id,
    force: Boolean(force),
    pin_to_place: Boolean(pinToPlace),
    caption: String(caption || ""),
    aspect_ratio: effRatio,
    async_mode: true,
    scope: state?.scope || "private",
    mode: mode === "edit" ? "edit" : "generate",
    prompt_mode: effPromptMode,
    save_to_companion_album: Boolean(saveToCompanionAlbum),
    data: Boolean(isDashboardHost),
  };
  if (auto) payload.auto = true;
  if (String(customNote || "").trim()) payload.custom_note = String(customNote).trim().slice(0, maxNoteLen);
  if (String(negativePrompt || "").trim()) payload.negative_prompt = String(negativePrompt).trim().slice(0, 1200);
  if (String(naiModelOverride || "").trim()) payload.nai_model_override = String(naiModelOverride).trim().slice(0, 80);
  if (String(llmProviderId || "").trim()) payload.llm_provider_id = String(llmProviderId).trim().slice(0, 120);
  if (effPromptMode === "raw_nai_tags") {
    payload.refine_prompt_with_llm = false;
  } else if (typeof refinePromptWithLlm === "boolean") {
    payload.refine_prompt_with_llm = refinePromptWithLlm;
  }
  if (String(promptOverride || "").trim()) payload.prompt_override = String(promptOverride).trim();
  if (String(triggerSource || "").trim()) payload.trigger_source = String(triggerSource).trim();
  return payload;
}

/**
 * 纯函数：判断快捷标签是否已包含于画面需求文本中。
 */
export function isChipActiveInNote(note, chip) {
  const raw = String(note || "");
  if (!raw.trim() || !chip) return false;
  const target = String(chip.text || chip.label || "").trim();
  const label = String(chip.label || "").trim();
  return Boolean((target && raw.includes(target)) || (label && raw.includes(label)));
}

/**
 * 纯函数：点击快捷标签时，优雅追加或移除对应片段（中文顿号分隔，严格不超过 500 字）。
 */
export function toggleChipInNote(note, chip, maxLen = MAX_CUSTOM_NOTE_LEN) {
  const raw = String(note || "").trim();
  const text = String(chip?.text || chip?.label || "").trim();
  const label = String(chip?.label || "").trim();
  if (!text) return raw.slice(0, maxLen);

  const sepRe = /[、，,\s]+$/;
  const leadRe = /^[、，,\s]+/;
  const cleanJoin = (s) =>
    s
      .replace(/[、，,]{2,}/g, "、")
      .replace(/^[、，,\s]+|[、，,\s]+$/g, "")
      .trim();

  if (raw.includes(text)) {
    return cleanJoin(raw.replace(text, ""));
  }
  if (label && raw.includes(label)) {
    return cleanJoin(raw.replace(label, ""));
  }
  const base = raw.replace(sepRe, "");
  const next = base ? `${base}、${text.replace(leadRe, "")}` : text;
  return next.slice(0, maxLen);
}

/**
 * 纯函数：根据后端 `capabilities` 与当前场景是否存在底图，计算「基于当前图微调」可用状态与提示。
 */
export function computeEditModeAvailability(state) {
  const caps = state?.capabilities || {};
  const hasBaseArt = Boolean(
    state?.resolvedSceneArtSrc ||
      state?.scene_art?.has_art ||
      state?.scene_snapshot?.scene_art?.has_art ||
      state?.scene_snapshot?.backdrop_url
  );
  const backendSupported = Boolean(caps.scene_art_edit_supported);
  const available = hasBaseArt && backendSupported;

  let reason = "";
  if (!hasBaseArt) {
    reason = "当前地点尚未生成场景底图，请先生成一幅场景图后再基于当前图微调。";
  } else if (!backendSupported) {
    reason =
      String(caps.scene_art_edit_reason || "").trim() ||
      "当前生图后端暂不支持基于当前图微调，请使用「按需求重绘（文生图）」。";
  } else {
    reason =
      String(caps.scene_art_edit_reason || "").trim() ||
      "已就绪 · 将保留当前画面人物与构图基底，按需求进行编图微调。";
  }

  return {
    available,
    hasBaseArt,
    backendSupported,
    reason,
    llmRefineAvailable: Boolean(caps.scene_art_llm_refine_available),
  };
}

export class SceneCustomArtPopover {
  constructor(app) {
    this.app = app;
    this.isOpen = false;
    this.mode = "generate"; // "generate" | "edit"
    this.promptMode = "blend_scene"; // "blend_scene" | "custom_priority" | "raw_nai_tags"
    const initialSavedRatio = String(safeStorageGet(SCENE_ART_RATIO_STORAGE_KEY) || "").trim();
    this.aspectRatio = SCENE_ART_ASPECT_RATIOS.includes(initialSavedRatio) ? initialSavedRatio : "16:9";
    this._ratioTouchedByUser = SCENE_ART_ASPECT_RATIOS.includes(initialSavedRatio);
    this.saveToCompanionAlbum = true;
    this.refineWithLlm = true;
    this.selectedLlmProvider = "";
    this.selectedNaiModel = "";
    this._llmTouchedByUser = false;
    this._promptManuallyEdited = false;
    this._previewLoading = false;
    this._previewReqId = 0;
    this._isComposing = false;
    this._docBound = false;

    this._onDocKeyDown = (e) => this._handleDocKeyDown(e);
    this._onDocPointerDown = (e) => this._handleDocPointerDown(e);

    this._bindEvents();
  }

  _el(id) {
    return typeof document !== "undefined" ? document.getElementById(id) : null;
  }

  _bindEvents() {
    if (typeof document === "undefined") return;

    this._el("btn-scene-custom-art-trigger")?.addEventListener("click", (e) => {
      e.stopPropagation();
      this.toggle();
    });
    this._el("btn-close-custom-art")?.addEventListener("click", () => this.close());
    this._el("scene-custom-art-backdrop")?.addEventListener("click", () => this.close());

    // Textarea + IME safety (80ms Safari grace) + live counter + chip sync
    const noteEl = this._el("scene-custom-note");
    if (noteEl) {
      createImeGuard(noteEl);
      noteEl.addEventListener("compositionstart", () => {
        this._isComposing = true;
      });
      noteEl.addEventListener("compositionend", () => {
        this._isComposing = false;
        this._syncNoteUi();
      });
      noteEl.addEventListener("input", () => {
        const cap = this.promptMode === "raw_nai_tags" ? MAX_RAW_NAI_TAGS_LEN : MAX_CUSTOM_NOTE_LEN;
        if (noteEl.value.length > cap) {
          noteEl.value = noteEl.value.slice(0, cap);
        }
        this._clearInlineMsg();
        this._syncNoteUi();
      });
      noteEl.addEventListener("keydown", (e) => this._handleSubmitShortcut(e));
    }

    const captionEl = this._el("scene-custom-caption");
    if (captionEl) {
      createImeGuard(captionEl);
      captionEl.addEventListener("compositionstart", () => {
        this._isComposing = true;
      });
      captionEl.addEventListener("compositionend", () => {
        this._isComposing = false;
      });
      captionEl.addEventListener("keydown", (e) => this._handleSubmitShortcut(e));
    }

    // 6 Quick chips
    const chipsHost = this._el("scene-custom-art-chips");
    if (chipsHost) {
      chipsHost.querySelectorAll("[data-quick-chip]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const cid = btn.getAttribute("data-quick-chip");
          const chip = QUICK_SCENE_ART_CHIPS.find((c) => c.id === cid);
          if (!chip || !noteEl) return;
          noteEl.value = toggleChipInNote(noteEl.value, chip, MAX_CUSTOM_NOTE_LEN);
          this._clearInlineMsg();
          this._syncNoteUi();
          noteEl.focus();
          if (this._isAdvancedOpen() && !this._promptManuallyEdited) {
            this.loadPromptPreview();
          }
        });
      });
    }

    // 3 Prompt modes: blend_scene | custom_priority | raw_nai_tags
    const pmHost = this._el("scene-custom-prompt-mode-seg");
    if (pmHost) {
      pmHost.querySelectorAll("[data-prompt-mode]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const next = String(btn.getAttribute("data-prompt-mode") || "blend_scene");
          this.setPromptMode(next);
          if (this._isAdvancedOpen() && !this._promptManuallyEdited) {
            this.loadPromptPreview();
          }
        });
      });
    }

    // Inline T2I Prompt LLM Selector (#18)
    this._el("scene-custom-llm-provider")?.addEventListener("change", (e) => {
      this.selectedLlmProvider = String(e.target.value || "").trim();
      this._clearWarningBanner();
      if (this._isAdvancedOpen() && !this._promptManuallyEdited) {
        this.loadPromptPreview();
      }
    });
    this._el("btn-scene-llm-set-default")?.addEventListener("click", async () => {
      const pid = String(this._el("scene-custom-llm-provider")?.value || "").trim();
      this.selectedLlmProvider = pid;
      const ok = await this.app?.updateSettingsPartial?.(
        { llm_provider_scene_prompt: pid },
        { silent: true }
      );
      if (ok) {
        this.app?.ui?.toast?.(
          pid ? `已将「${pid}」设为默认场景提示词模型` : "已恢复默认（跟随陪伴任务路由 / AstrBot 默认模型）"
        );
        this.app?.modelSettings?.refreshProviders?.();
      }
    });
    this._el("btn-scene-llm-route-link")?.addEventListener("click", () => {
      this.close();
      this.app?.globalSearch?.jumpToSettingField?.("settings-model-config-section");
    });

    // Optional NAI model override + UC (Negative Prompt)
    this._el("scene-custom-nai-model")?.addEventListener("change", (e) => {
      this.selectedNaiModel = String(e.target.value || "").trim();
      this._clearWarningBanner();
    });
    const negEl = this._el("scene-custom-negative-prompt");
    if (negEl) {
      createImeGuard(negEl);
      negEl.addEventListener("compositionstart", () => { this._isComposing = true; });
      negEl.addEventListener("compositionend", () => { this._isComposing = false; });
      negEl.addEventListener("keydown", (e) => this._handleSubmitShortcut(e));
    }

    // Mode segmented buttons
    const modeHost = this._el("scene-custom-mode-seg");
    if (modeHost) {
      modeHost.querySelectorAll("[data-scene-art-mode]").forEach((btn) => {
        btn.addEventListener("click", () => {
          if (btn.disabled) return;
          const nextMode = btn.getAttribute("data-scene-art-mode") === "edit" ? "edit" : "generate";
          this.setMode(nextMode);
          if (this._isAdvancedOpen() && !this._promptManuallyEdited) {
            this.loadPromptPreview();
          }
        });
      });
    }

    // Aspect ratio pills
    const ratioHost = this._el("scene-custom-ratio-group");
    if (ratioHost) {
      ratioHost.querySelectorAll("[data-art-ratio]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const r = String(btn.getAttribute("data-art-ratio") || "16:9");
          if (SCENE_ART_ASPECT_RATIOS.includes(r)) {
            this._setAspectRatio(r, { persist: true });
          }
        });
      });
    }

    // Toggles
    this._el("scene-custom-save-album")?.addEventListener("change", (e) => {
      this.saveToCompanionAlbum = Boolean(e.target.checked);
    });
    this._el("scene-custom-llm-refine")?.addEventListener("change", (e) => {
      this._llmTouchedByUser = true;
      this.refineWithLlm = Boolean(e.target.checked);
      if (this._isAdvancedOpen() && !this._promptManuallyEdited) {
        this.loadPromptPreview();
      }
    });

    // Collapsible advanced prompt preview
    const detailsEl = this._el("scene-custom-prompt-details");
    if (detailsEl) {
      detailsEl.addEventListener("toggle", () => {
        if (detailsEl.open && !this._promptManuallyEdited) {
          this.loadPromptPreview();
        }
      });
    }
    this._el("btn-refresh-prompt-preview")?.addEventListener("click", () => {
      this._promptManuallyEdited = false;
      this._syncPromptBadge();
      this.loadPromptPreview();
    });
    this._el("btn-reset-prompt-override")?.addEventListener("click", () => {
      this._promptManuallyEdited = false;
      this._syncPromptBadge();
      this.loadPromptPreview();
    });

    const overrideEl = this._el("scene-custom-prompt-override");
    if (overrideEl) {
      overrideEl.addEventListener("compositionstart", () => {
        this._isComposing = true;
      });
      overrideEl.addEventListener("compositionend", () => {
        this._isComposing = false;
      });
      overrideEl.addEventListener("input", () => {
        this._promptManuallyEdited = Boolean(overrideEl.value.trim());
        this._syncPromptBadge();
      });
      overrideEl.addEventListener("keydown", (e) => this._handleSubmitShortcut(e));
      createImeGuard(overrideEl);
    }

    // Submit CTA
    this._el("btn-submit-custom-art")?.addEventListener("click", () => this.submit());
  }

  _handleSubmitShortcut(e) {
    if (this._isComposing || isImeEventGuarded(e)) return;
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      this.submit();
    }
  }

  _handleDocKeyDown(e) {
    if (!this.isOpen) return;
    if (this._isComposing || isImeEventGuarded(e)) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      this.close();
    }
  }

  _handleDocPointerDown(e) {
    if (!this.isOpen) return;
    const pop = this._el("scene-custom-art-popover");
    const split = this._el("scene-art-split-pill");
    const target = e.target;
    if (!target) return;
    if (pop?.contains(target) || split?.contains(target)) return;
    this.close();
  }

  _isAdvancedOpen() {
    return Boolean(this._el("scene-custom-prompt-details")?.open);
  }

  _clearInlineMsg() {
    const msgEl = this._el("scene-custom-art-inline-msg");
    if (msgEl) {
      msgEl.hidden = true;
      msgEl.textContent = "";
    }
  }

  _showInlineMsg(text) {
    const msgEl = this._el("scene-custom-art-inline-msg");
    if (msgEl) {
      msgEl.textContent = String(text || "");
      msgEl.hidden = !text;
    }
  }

  _clearWarningBanner() {
    const el = this._el("scene-custom-art-warning-banner");
    if (el) {
      el.hidden = true;
      el.innerHTML = "";
    }
  }

  /**
   * 展示可一键操作的中文警告条：润色模型拒答/失败 或 NAI Curated 模型 NSFW 冲突提示。
   */
  showActionableWarning(res = {}) {
    if (typeof document === "undefined" || !res) return;
    const banner = this._el("scene-custom-art-warning-banner");
    if (!banner) return;

    const refineStatus = String(res.llm_refine_status || "").trim();
    const refineWarn = String(res.llm_refine_warning || "").trim();
    const curated = res.curated_nsfw_warning && typeof res.curated_nsfw_warning === "object"
      ? res.curated_nsfw_warning
      : null;

    const isRefineIssue = refineStatus === "refused" || refineStatus === "failed" || refineStatus === "unavailable";
    if (!isRefineIssue && !curated) {
      this._clearWarningBanner();
      return;
    }

    if (!this.isOpen) {
      this.open();
    }

    if (isRefineIssue) {
      const title = refineStatus === "refused" ? "⚠️ 提示词润色模型拒绝了该描述" : "⚠️ 提示词润色失败（已拦截原始中文）";
      banner.innerHTML = `
        <div class="mc-custom-warn-head">${esc(title)}</div>
        <p class="mc-custom-warn-text">${esc(refineWarn || res.message || "请切换提示词模型，或切至原生 NAI 标签直通。")}</p>
        <div class="mc-custom-warn-actions">
          <button type="button" class="mc-custom-mini-btn is-accent" id="btn-warn-switch-llm">🧠 切换提示词模型</button>
          <button type="button" class="mc-custom-mini-btn" id="btn-warn-use-raw-nai">🏷️ 改用原生 NAI 标签直通</button>
        </div>
      `;
      banner.hidden = false;
      banner.querySelector("#btn-warn-switch-llm")?.addEventListener("click", () => {
        const sel = this._el("scene-custom-llm-provider");
        if (sel && sel.options.length > 1) {
          sel.scrollIntoView?.({ behavior: "smooth", block: "center" });
          sel.focus();
        } else {
          this.close();
          this.app?.globalSearch?.jumpToSettingField?.("settings-model-config-section");
        }
      });
      banner.querySelector("#btn-warn-use-raw-nai")?.addEventListener("click", () => {
        this.setPromptMode("raw_nai_tags");
        this._clearWarningBanner();
        this._el("scene-custom-note")?.focus();
      });
      return;
    }

    const recModel = String(curated.recommended_model || "nai-diffusion-5-full");
    banner.innerHTML = `
      <div class="mc-custom-warn-head">⚠️ 检测到 NAI Curated 模型与标签冲突</div>
      <p class="mc-custom-warn-text">${esc(curated.message || `建议一键切换至 ${recModel} 以完整保留所有标签效果。`)}</p>
      <div class="mc-custom-warn-actions">
        <button type="button" class="mc-custom-mini-btn is-accent" id="btn-warn-switch-nai-full">🚀 一键切换 ${esc(recModel)}</button>
      </div>
    `;
    banner.hidden = false;
    banner.querySelector("#btn-warn-switch-nai-full")?.addEventListener("click", async () => {
      this.selectedNaiModel = recModel;
      const sel = this._el("scene-custom-nai-model");
      if (sel) sel.value = recModel;
      await this.app?.updateSettingsPartial?.({ nai_model_override: recModel }, { silent: true });
      this._clearWarningBanner();
      this.app?.ui?.toast?.(`已切换 NAI 模型为「${recModel}」，可立即重新点击绘景！`);
    });
  }

  setPromptMode(nextMode) {
    this.promptMode = SCENE_PROMPT_MODES.includes(nextMode) ? nextMode : "blend_scene";
    const pmHost = this._el("scene-custom-prompt-mode-seg");
    pmHost?.querySelectorAll("[data-prompt-mode]").forEach((btn) => {
      const active = btn.getAttribute("data-prompt-mode") === this.promptMode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    const isRaw = this.promptMode === "raw_nai_tags";
    const noteEl = this._el("scene-custom-note");
    if (noteEl) {
      noteEl.maxLength = isRaw ? MAX_RAW_NAI_TAGS_LEN : MAX_CUSTOM_NOTE_LEN;
      noteEl.placeholder = isRaw
        ? "直接输入原生 NAI / Danbooru 标签（零样板包装），例如：1girl, solo, 1.2::warm sunset lighting::, indoors..."
        : this.promptMode === "custom_priority"
        ? "用户指令优先：剥离默认日常宽景样板词，仅保留角色外观与你的精确画面要求…"
        : "例如：换成黄昏逆光、窗外飘细雪、镜头拉远一点露出整架钢琴…";
    }
    const naiBox = this._el("scene-custom-nai-extras");
    if (naiBox) {
      const showNaiExtras = isRaw || Boolean(store.state.capabilities?.nai_available);
      naiBox.hidden = !showNaiExtras;
    }
    const llmRow = this._el("scene-custom-llm-row-wrap");
    if (llmRow) {
      llmRow.classList.toggle("is-dimmed", isRaw);
    }
    const llmCb = this._el("scene-custom-llm-refine");
    if (llmCb) {
      llmCb.disabled = isRaw;
      if (isRaw) llmCb.checked = false;
      else llmCb.checked = Boolean(this.refineWithLlm);
    }
    this._syncNoteUi();
  }

  _syncProvidersUi(state) {
    const cat = this.app?.modelSettings?.catalog || state?.providerCatalog || {};
    const cfg = state?.config || {};
    const textProviders = Array.isArray(cat.text_providers) ? cat.text_providers : [];
    const route = cat.companion_task_route || {};

    const llmSel = this._el("scene-custom-llm-provider");
    if (llmSel) {
      const defaultLbl = cfg.llm_provider_scene_prompt
        ? `跟随地图默认（${cfg.llm_provider_scene_prompt}）`
        : route.provider
        ? `跟随任务路由（${route.provider}）`
        : "跟随默认 / 任务路由";
      const opts = buildProviderOptionList(textProviders, defaultLbl, this.selectedLlmProvider);
      llmSel.innerHTML = opts.map((o) => `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join("");
      llmSel.value = this.selectedLlmProvider || "";
    }

    const naiSel = this._el("scene-custom-nai-model");
    if (naiSel) {
      const cur = this.selectedNaiModel || cfg.nai_model_override || "";
      const opts = Array.isArray(cat.nai_model_options) && cat.nai_model_options.length
        ? cat.nai_model_options
        : DEFAULT_NAI_MODEL_OPTIONS;
      const pluginM = cat.nai_default_model || cat.nai_plugin_model || state?.capabilities?.nai_plugin_model || "";
      naiSel.innerHTML = opts
        .map((m) => `<option value="${esc(m.id)}">${esc(m.id === "" && pluginM ? `${m.label} · 当前：${pluginM}` : m.label)}</option>`)
        .join("");
      if (cur && ![...naiSel.options].some((o) => o.value === cur)) {
        const extra = document.createElement("option");
        extra.value = cur;
        extra.textContent = `${cur}（已配置）`;
        naiSel.appendChild(extra);
      }
      naiSel.value = cur;
    }
  }

  _setAspectRatio(ratio, { persist = false } = {}) {
    const clean = String(ratio || "").trim();
    if (!SCENE_ART_ASPECT_RATIOS.includes(clean)) return;
    this.aspectRatio = clean;
    this._ratioTouchedByUser = true;
    this._syncRatioUi();
    if (persist) {
      safeStorageSet(SCENE_ART_RATIO_STORAGE_KEY, clean);
      if (store.state?.ui_prefs && typeof store.state.ui_prefs === "object") {
        store.state.ui_prefs.scene_art_aspect_ratio = clean;
      }
      apiClient.updateUiPrefs?.({ scene_art_aspect_ratio: clean })?.catch?.(() => {});
    }
  }

  open({ mode = null } = {}) {
    if (typeof document === "undefined") return;
    const pop = this._el("scene-custom-art-popover");
    const backdrop = this._el("scene-custom-art-backdrop");
    const trigger = this._el("btn-scene-custom-art-trigger");
    if (!pop) return;

    const savedRatio = String(safeStorageGet(SCENE_ART_RATIO_STORAGE_KEY) || "").trim();
    if (!this._ratioTouchedByUser || !SCENE_ART_ASPECT_RATIOS.includes(this.aspectRatio)) {
      this.aspectRatio = resolvePreferredSceneAspectRatio(store.state, this._el("scene-stage"), savedRatio);
    }
    this.syncFromState(store.state);
    this.app?.modelSettings?.refreshProviders?.().then(() => {
      if (this.isOpen) this._syncProvidersUi(store.state);
    });

    if (mode === "edit" || mode === "generate") {
      const avail = computeEditModeAvailability(store.state);
      this.setMode(mode === "edit" && avail.available ? "edit" : "generate");
    }

    this.app?.mobileUx?.closeSheet?.();
    this.app?.mobileUx?.bridge?.triggerHaptic?.("light");
    this.isOpen = true;
    this._clearInlineMsg();
    document.documentElement.classList.add("mc-custom-art-open");
    pop.hidden = false;
    if (backdrop) backdrop.hidden = false;
    if (trigger) trigger.setAttribute("aria-expanded", "true");
    requestAnimationFrame(() => {
      pop.classList.add("is-open");
      backdrop?.classList.add("is-open");
      if (!this.app?.mobileUx?.isMobileActive?.()) {
        this._el("scene-custom-note")?.focus?.({ preventScroll: true });
      }
    });

    if (!this._docBound) {
      document.addEventListener("keydown", this._onDocKeyDown, true);
      document.addEventListener("pointerdown", this._onDocPointerDown, true);
      this._docBound = true;
    }
  }

  close() {
    if (typeof document === "undefined") return;
    const pop = this._el("scene-custom-art-popover");
    const backdrop = this._el("scene-custom-art-backdrop");
    const trigger = this._el("btn-scene-custom-art-trigger");
    this.isOpen = false;
    this._isComposing = false;
    document.documentElement.classList.remove("mc-custom-art-open");
    if (trigger) trigger.setAttribute("aria-expanded", "false");
    if (pop) {
      pop.classList.remove("is-open");
      pop.hidden = true;
    }
    if (backdrop) {
      backdrop.classList.remove("is-open");
      backdrop.hidden = true;
    }
    if (this._docBound) {
      document.removeEventListener("keydown", this._onDocKeyDown, true);
      document.removeEventListener("pointerdown", this._onDocPointerDown, true);
      this._docBound = false;
    }
  }

  toggle() {
    if (this.isOpen) this.close();
    else this.open();
  }

  setMode(nextMode) {
    this.mode = nextMode === "edit" ? "edit" : "generate";
    const modeHost = this._el("scene-custom-mode-seg");
    modeHost?.querySelectorAll("[data-scene-art-mode]").forEach((btn) => {
      const active = btn.getAttribute("data-scene-art-mode") === this.mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    const submitBtn = this._el("btn-submit-custom-art");
    if (submitBtn && !submitBtn.disabled) {
      submitBtn.textContent = this.mode === "edit" ? "🪄 开始微调重绘" : "✨ 开始定制绘景";
    }
  }

  _syncNoteUi() {
    const noteEl = this._el("scene-custom-note");
    const countEl = this._el("scene-custom-note-count");
    const val = noteEl ? noteEl.value : "";
    const maxLen = this.promptMode === "raw_nai_tags" ? MAX_RAW_NAI_TAGS_LEN : MAX_CUSTOM_NOTE_LEN;
    if (countEl) {
      countEl.textContent = `${val.length} / ${maxLen}`;
      countEl.classList.toggle("is-near-limit", val.length >= Math.round(maxLen * 0.86) && val.length < maxLen);
      countEl.classList.toggle("is-at-limit", val.length >= maxLen);
    }
    const chipsHost = this._el("scene-custom-art-chips");
    if (chipsHost) {
      chipsHost.querySelectorAll("[data-quick-chip]").forEach((btn) => {
        const cid = btn.getAttribute("data-quick-chip");
        const chip = QUICK_SCENE_ART_CHIPS.find((c) => c.id === cid);
        const active = isChipActiveInNote(val, chip);
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-pressed", String(active));
      });
    }
  }

  _syncRatioUi() {
    const ratioHost = this._el("scene-custom-ratio-group");
    ratioHost?.querySelectorAll("[data-art-ratio]").forEach((btn) => {
      const active = btn.getAttribute("data-art-ratio") === this.aspectRatio;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  _syncPromptBadge() {
    const badge = this._el("scene-custom-prompt-badge");
    const resetBtn = this._el("btn-reset-prompt-override");
    if (badge) {
      if (this._previewLoading) {
        badge.textContent = "加载中…";
        badge.classList.remove("is-edited");
      } else if (this._promptManuallyEdited) {
        badge.textContent = "已手改";
        badge.classList.add("is-edited");
      } else {
        badge.textContent = "自动拼接";
        badge.classList.remove("is-edited");
      }
    }
    if (resetBtn) resetBtn.hidden = !this._promptManuallyEdited;
  }

  syncFromState(state) {
    if (typeof document === "undefined" || !state) return;

    // Close smoothly if user left Scene view
    if (this.isOpen && state.activeView !== "scene") {
      this.close();
    }

    const snap = state.scene_snapshot || {};
    const badge = this._el("custom-art-scene-badge");
    if (badge) {
      const w = snap.weather || {};
      const temp = Number.isFinite(w.temperature_c) ? ` ${w.temperature_c}°C` : "";
      const room = snap.room_name ? ` · ${snap.room_name}` : "";
      badge.textContent = `${snap.place_name || "当前场景"}${room} · ${w.condition || "晴"}${temp}`;
    }

    const editInfo = computeEditModeAvailability(state);
    const editBtn = this._el("btn-scene-mode-edit");
    const editHint = this._el("scene-custom-edit-hint");
    if (editBtn) {
      editBtn.disabled = !editInfo.available;
      editBtn.classList.toggle("is-disabled", !editInfo.available);
      editBtn.title = editInfo.reason;
    }
    if (!editInfo.available && this.mode === "edit") {
      this.setMode("generate");
    } else {
      this.setMode(this.mode);
    }
    if (editHint) {
      editHint.textContent = editInfo.reason;
      editHint.classList.toggle("is-ready", editInfo.available);
    }

    // Companion album toggle
    const isGroup = state.scope === "group";
    const albumCb = this._el("scene-custom-save-album");
    const albumHint = this._el("scene-custom-save-album-hint");
    if (albumCb) {
      albumCb.disabled = isGroup;
      albumCb.checked = isGroup ? false : this.saveToCompanionAlbum;
    }
    if (albumHint) {
      albumHint.textContent = isGroup
        ? "群聊预览模式不会收录进私密陪伴图库"
        : "每次定制重绘均以独立版本收录，可在陪伴小屋「产出图库」检索";
    }

    // LLM refine toggle
    const llmCb = this._el("scene-custom-llm-refine");
    const llmHint = this._el("scene-custom-llm-hint");
    if (!this._llmTouchedByUser) {
      this.refineWithLlm = editInfo.llmRefineAvailable;
    }
    if (llmCb) {
      llmCb.checked = Boolean(this.refineWithLlm);
    }
    if (llmHint) {
      llmHint.textContent = editInfo.llmRefineAvailable
        ? "自动将中文需求转译为纯净视觉词，不泄露元指令"
        : "当前未检测到可用对话模型，开启后将自动平滑回退为直拼提示词";
    }

    const generating = Boolean(state.sceneArtGenerating);
    const caretBtn = this._el("btn-scene-custom-art-trigger");
    if (caretBtn) caretBtn.disabled = generating;
    const submitBtn = this._el("btn-submit-custom-art");
    if (submitBtn) {
      submitBtn.disabled = generating;
      submitBtn.textContent = generating
        ? "✨ 后台绘制中…"
        : this.mode === "edit"
        ? "🪄 开始微调重绘"
        : "✨ 开始定制绘景";
    }

    this.setPromptMode(this.promptMode);
    this._syncProvidersUi(state);
    this._syncNoteUi();
    this._syncRatioUi();
    this._syncPromptBadge();
  }

  async loadPromptPreview() {
    const overrideEl = this._el("scene-custom-prompt-override");
    if (!overrideEl) return;
    const reqId = ++this._previewReqId;
    this._previewLoading = true;
    this._syncPromptBadge();
    try {
      const note = String(this._el("scene-custom-note")?.value || "").trim();
      const negPrompt = String(this._el("scene-custom-negative-prompt")?.value || "").trim();
      const res = await apiClient.previewScenePrompt({
        role_id: store.state.world?.role_id,
        place_id: store.state.scene_snapshot?.place_id,
        custom_note: note,
        mode: this.mode,
        prompt_mode: this.promptMode,
        negative_prompt: negPrompt,
        nai_model_override: this.selectedNaiModel || "",
        llm_provider_id: this.selectedLlmProvider || "",
        refine_prompt_with_llm: this.promptMode === "raw_nai_tags" ? false : this.refineWithLlm,
      });
      if (reqId !== this._previewReqId) return;
      if (
        res?.llm_refine_status === "refused" ||
        res?.llm_refine_status === "failed" ||
        res?.curated_nsfw_warning
      ) {
        this.showActionableWarning(res);
      } else {
        this._clearWarningBanner();
      }
      if (res?.prompt && !this._promptManuallyEdited) {
        overrideEl.value = res.prompt;
      }
    } catch (err) {
      if (reqId === this._previewReqId) {
        this._showInlineMsg(err?.message || "加载提示词预览失败，可直接开始绘景。");
      }
    } finally {
      if (reqId === this._previewReqId) {
        this._previewLoading = false;
        this._syncPromptBadge();
      }
    }
  }

  async submit() {
    if (store.state.sceneArtGenerating || this.app?.artJobTracker?.hasActiveSceneJob?.()) {
      return false;
    }
    const maxLen = this.promptMode === "raw_nai_tags" ? MAX_RAW_NAI_TAGS_LEN : MAX_CUSTOM_NOTE_LEN;
    const customNote = String(this._el("scene-custom-note")?.value || "").trim().slice(0, maxLen);
    const negativePrompt = String(this._el("scene-custom-negative-prompt")?.value || "").trim().slice(0, 1200);
    const caption = String(this._el("scene-custom-caption")?.value || "").trim().slice(0, 80);
    const promptOverride = this._promptManuallyEdited
      ? String(this._el("scene-custom-prompt-override")?.value || "").trim()
      : "";

    const editInfo = computeEditModeAvailability(store.state);
    const effMode = this.mode === "edit" ? "edit" : "generate";

    if (effMode === "edit") {
      if (!editInfo.available) {
        this._showInlineMsg(editInfo.reason);
        return false;
      }
      if (!customNote && !promptOverride) {
        this._showInlineMsg("请填写希望基于当前场景图微调的画面需求。");
        this._el("scene-custom-note")?.focus();
        return false;
      }
    }

    const triggerSource =
      effMode === "edit"
        ? "manual_edit"
        : customNote || promptOverride
        ? "manual_custom"
        : "manual";

    this._clearInlineMsg();
    this._clearWarningBanner();
    this._setAspectRatio(this.aspectRatio, { persist: true });
    this.close();

    return this.app.generateSceneArt({
      force: true,
      pinToPlace: true,
      customNote,
      negativePrompt,
      caption,
      aspectRatio: this.aspectRatio,
      mode: effMode,
      promptMode: this.promptMode,
      naiModelOverride: this.selectedNaiModel || "",
      llmProviderId: this.selectedLlmProvider || "",
      refinePromptWithLlm: this.promptMode === "raw_nai_tags" ? false : this.refineWithLlm,
      saveToCompanionAlbum: store.state.scope !== "group" && this.saveToCompanionAlbum,
      promptOverride,
      triggerSource,
    });
  }

  destroy() {
    this.close();
  }
}

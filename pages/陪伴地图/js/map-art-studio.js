/**
 * 陪伴地图 · 专业 AI 精绘与局部蒙版改图工坊 (Map Art Studio)
 * ----------------------------------------------------------------------------
 * 同时服务「🏠 室内平面图」与「🌿 手绘矢量地图」两大画布：
 * 1. 参考图生图（支持上传 1–3 张风格/布局参考图 + 0.25–0.90 强度滑杆 +
 *    一键「📐 以当前矢量布局为结构参考」将当前 SVG 栅格化后发送给生图模型，
 *    让房间与地标精准落在原有锚点位置！）。
 * 2. 局部蒙版改图（交互式双层 Canvas 蒙版涂抹器：画笔/橡皮擦、笔刷大小、
 *    撤销/清空、发光蒙版预览、导出黑白二值蒙版图 + 局部修改说明）。
 * 3. 历史版本回退条（展示最近 8 个版本缩略图，一键回退任意历史版本）。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";

const MAX_REFS = 3;
const MAX_UPLOAD_BYTES = 8 * 1024 * 1024;
const MASK_CANVAS_W = 768;
const MASK_CANVAS_H = 512;

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("读取图片文件失败"));
    reader.readAsDataURL(file);
  });
}

/**
 * 将当前 SVG 元素栅格化为 PNG Data URL（用于「以当前矢量布局为结构参考」）。
 */
export async function rasterizeSvgToPngDataUrl(svgEl, width = 960, height = 640) {
  if (!svgEl || typeof document === "undefined") return "";
  try {
    const clone = svgEl.cloneNode(true);
    // 内联关键 CSS 变量色值，确保脱离文档后的 SVG 渲染保留真实配色
    const cs = typeof getComputedStyle === "function" ? getComputedStyle(document.documentElement) : null;
    const inlineVars = [
      "--mc-indoor-bg",
      "--mc-indoor-floor",
      "--mc-indoor-floor-alt",
      "--mc-indoor-wall",
      "--mc-indoor-wall-fill",
      "--mc-indoor-furn",
      "--mc-indoor-furn-stroke",
      "--mc-indoor-wood",
      "--mc-indoor-fabric",
      "--mc-indoor-plant",
      "--mc-map-ocean",
      "--mc-map-ocean-deep",
      "--mc-map-land",
      "--mc-map-land-stroke",
      "--mc-map-park",
      "--mc-map-water",
      "--mc-map-road",
      "--mc-map-arc",
      "--mc-accent",
      "--mc-accent-solid",
      "--mc-surface",
      "--mc-surface-raised",
      "--mc-text-strong",
      "--mc-text-soft",
      "--mc-window-glow",
    ];
    if (cs) {
      const stylePairs = inlineVars
        .map((k) => {
          const val = cs.getPropertyValue(k).trim();
          return val ? `${k}:${val}` : "";
        })
        .filter(Boolean)
        .join(";");
      if (stylePairs) clone.setAttribute("style", stylePairs);
    }
    // 隐藏角色头像与文字标签，让结构参考图更纯净
    clone.querySelectorAll(".mc-indoor-role-avatar, .mc-indoor-user-avatar, .mc-custom-role-avatar, .mc-indoor-anchor-handle").forEach((n) => n.remove());
    clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    clone.setAttribute("width", String(width));
    clone.setAttribute("height", String(height));

    const xml = new XMLSerializer().serializeToString(clone);
    const svgBlob = new Blob([xml], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(svgBlob);
    try {
      const img = await new Promise((resolve, reject) => {
        const image = new Image();
        image.onload = () => resolve(image);
        image.onerror = () => reject(new Error("SVG rasterize load failed"));
        image.src = url;
      });
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d");
      if (!ctx) return "";
      ctx.fillStyle = "#f4f1ea";
      ctx.fillRect(0, 0, width, height);
      ctx.drawImage(img, 0, 0, width, height);
      return canvas.toDataURL("image/png");
    } finally {
      URL.revokeObjectURL(url);
    }
  } catch (_) {
    return "";
  }
}

export class MapArtStudio {
  constructor(app) {
    this.app = app;
    this.target = "indoor"; // "indoor" | "vector"
    this.space = null;
    this.activeTab = "generate"; // "generate" | "mask"
    this.refImages = []; // [{ name, data_url }]

    // 蒙版画笔状态
    this.maskTool = "brush"; // "brush" | "eraser"
    this.brushSize = 36;
    this._painting = false;
    this._hasStroke = false;
    this._undoStack = [];
    this._baseDataUrl = "";
    this._maskCanvas = null; // 离屏纯黑白蒙版画布（白=改图，黑=保留）
    this._maskCtx = null;

    this._bindEvents();
  }

  _el(id) {
    return typeof document !== "undefined" ? document.getElementById(id) : null;
  }

  async open(target = "indoor", space = null, { autoGenerate = false, tab = "generate" } = {}) {
    this.target = target === "vector" ? "vector" : "indoor";
    this.space = space || (this.target === "indoor" ? store.getActiveIndoorSpace() : null);
    this.activeTab = tab === "mask" ? "mask" : "generate";

    const titleEl = this._el("art-studio-title");
    if (titleEl) {
      titleEl.textContent =
        this.target === "indoor"
          ? `🎨 室内精绘与蒙版改图 · ${this.space?.name || "当前居所"}`
          : `🎨 手绘地图精绘与蒙版改图 · ${store.state.world?.name || "当前世界"}`;
    }
    const structLabel = this._el("art-studio-struct-label");
    if (structLabel) {
      structLabel.textContent =
        this.target === "indoor"
          ? "📐 以当前矢量户型为结构参考（让房间墙壁与锚点精准对齐）"
          : "📐 以当前矢量地图为结构参考（让地标分布与海岸/路网精准对齐）";
    }

    this._switchTab(this.activeTab);
    this._renderRefThumbs();
    this.app.ui.openModal("modal-art-studio");

    await this._prepareMaskBase();
    await this._loadHistory();

    if (autoGenerate) {
      await this._submitGenerate();
    }
  }

  _switchTab(tab) {
    this.activeTab = tab === "mask" ? "mask" : "generate";
    document.querySelectorAll("[data-art-studio-tab]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.getAttribute("data-art-studio-tab") === this.activeTab);
    });
    const genPanel = this._el("art-studio-panel-generate");
    const maskPanel = this._el("art-studio-panel-mask");
    if (genPanel) genPanel.hidden = this.activeTab !== "generate";
    if (maskPanel) maskPanel.hidden = this.activeTab !== "mask";
  }

  async _prepareMaskBase() {
    const baseCanvas = this._el("art-studio-base-canvas");
    const overlayCanvas = this._el("art-studio-mask-canvas");
    if (!baseCanvas || !overlayCanvas) return;

    baseCanvas.width = MASK_CANVAS_W;
    baseCanvas.height = MASK_CANVAS_H;
    overlayCanvas.width = MASK_CANVAS_W;
    overlayCanvas.height = MASK_CANVAS_H;

    if (!this._maskCanvas) {
      this._maskCanvas = document.createElement("canvas");
      this._maskCanvas.width = MASK_CANVAS_W;
      this._maskCanvas.height = MASK_CANVAS_H;
      this._maskCtx = this._maskCanvas.getContext("2d");
    }
    this._clearMask();

    const activeSrc =
      this.target === "indoor"
        ? store.state.resolvedIndoorBackdropSrc || this.space?.backdrop_image_url || ""
        : store.state.resolvedVectorBackdropSrc || store.state.world?.vector_map?.backdrop_image_url || "";

    let imgSrc = activeSrc;
    if (!imgSrc) {
      const svgEl =
        this.target === "indoor"
          ? this.app.indoorRenderer?.getSvgElement?.()
          : this.app.customCanvas?.getSvgElement?.();
      imgSrc = await rasterizeSvgToPngDataUrl(svgEl, MASK_CANVAS_W, MASK_CANVAS_H);
    }

    const ctx = baseCanvas.getContext("2d");
    if (!ctx) return;
    ctx.fillStyle = "#f4f1ea";
    ctx.fillRect(0, 0, MASK_CANVAS_W, MASK_CANVAS_H);

    if (!imgSrc) {
      this._baseDataUrl = "";
      return;
    }

    try {
      const img = await new Promise((resolve, reject) => {
        const im = new Image();
        if (/^https?:\/\//i.test(imgSrc)) im.crossOrigin = "anonymous";
        im.onload = () => resolve(im);
        im.onerror = () => reject(new Error("底图载入失败"));
        im.src = imgSrc;
      });
      ctx.drawImage(img, 0, 0, MASK_CANVAS_W, MASK_CANVAS_H);
      this._baseDataUrl = baseCanvas.toDataURL("image/png");
    } catch (_) {
      this._baseDataUrl = imgSrc.startsWith("data:") ? imgSrc : "";
    }
  }

  _clearMask() {
    this._undoStack = [];
    this._hasStroke = false;
    if (this._maskCtx) {
      this._maskCtx.fillStyle = "#000000";
      this._maskCtx.fillRect(0, 0, MASK_CANVAS_W, MASK_CANVAS_H);
    }
    const overlay = this._el("art-studio-mask-canvas");
    const octx = overlay?.getContext("2d");
    if (octx) octx.clearRect(0, 0, MASK_CANVAS_W, MASK_CANVAS_H);
  }

  _pushUndo() {
    if (!this._maskCtx) return;
    try {
      const snap = this._maskCtx.getImageData(0, 0, MASK_CANVAS_W, MASK_CANVAS_H);
      this._undoStack.push(snap);
      if (this._undoStack.length > 15) this._undoStack.shift();
    } catch (_) {
      /* ignore */
    }
  }

  _undoMask() {
    if (!this._maskCtx || !this._undoStack.length) return;
    const prev = this._undoStack.pop();
    this._maskCtx.putImageData(prev, 0, 0);
    this._syncOverlayFromMask();
  }

  _syncOverlayFromMask() {
    const overlay = this._el("art-studio-mask-canvas");
    const octx = overlay?.getContext("2d");
    if (!octx || !this._maskCtx) return;
    const src = this._maskCtx.getImageData(0, 0, MASK_CANVAS_W, MASK_CANVAS_H);
    const dst = octx.createImageData(MASK_CANVAS_W, MASK_CANVAS_H);
    const sp = src.data;
    const dp = dst.data;
    let anyWhite = false;
    for (let i = 0; i < sp.length; i += 4) {
      if (sp[i] > 120) {
        anyWhite = true;
        dp[i] = 236;
        dp[i + 1] = 112;
        dp[i + 2] = 68;
        dp[i + 3] = 148;
      }
    }
    this._hasStroke = anyWhite;
    octx.putImageData(dst, 0, 0);
  }

  _paintAt(clientX, clientY) {
    const overlay = this._el("art-studio-mask-canvas");
    if (!overlay || !this._maskCtx) return;
    const rect = overlay.getBoundingClientRect();
    const x = ((clientX - rect.left) / Math.max(1, rect.width)) * MASK_CANVAS_W;
    const y = ((clientY - rect.top) / Math.max(1, rect.height)) * MASK_CANVAS_H;
    const radius = Math.max(6, this.brushSize * 0.5);

    this._maskCtx.save();
    this._maskCtx.beginPath();
    this._maskCtx.arc(x, y, radius, 0, Math.PI * 2);
    this._maskCtx.fillStyle = this.maskTool === "eraser" ? "#000000" : "#ffffff";
    this._maskCtx.fill();
    this._maskCtx.restore();

    const octx = overlay.getContext("2d");
    if (octx) {
      octx.save();
      octx.beginPath();
      octx.arc(x, y, radius, 0, Math.PI * 2);
      if (this.maskTool === "eraser") {
        octx.globalCompositeOperation = "destination-out";
        octx.fillStyle = "rgba(0,0,0,1)";
      } else {
        octx.globalCompositeOperation = "source-over";
        octx.fillStyle = "rgba(236, 112, 68, 0.52)";
      }
      octx.fill();
      octx.restore();
    }
    if (this.maskTool === "brush") this._hasStroke = true;
  }

  exportMaskDataUrl() {
    if (!this._maskCanvas) return "";
    return this._maskCanvas.toDataURL("image/png");
  }

  _renderRefThumbs() {
    const host = this._el("art-studio-ref-thumbs");
    if (!host) return;
    if (!this.refImages.length) {
      host.innerHTML = `<span class="mc-hint">可选：最多添加 3 张参考图（PNG / JPEG / WebP），引导画风或布局。</span>`;
      return;
    }
    host.innerHTML = this.refImages
      .map(
        (ref, idx) => `
        <div class="mc-ref-thumb" title="${esc(ref.name)}">
          <img src="${esc(ref.data_url)}" alt="参考图 ${idx + 1}" />
          <button type="button" class="mc-ref-thumb-rm" data-rm-ref="${idx}" aria-label="移除参考图">✕</button>
        </div>
      `
      )
      .join("");
    host.querySelectorAll("[data-rm-ref]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-rm-ref"));
        this.refImages.splice(idx, 1);
        this._renderRefThumbs();
      });
    });
  }

  async _loadHistory() {
    const strip = this._el("art-studio-history-strip");
    if (!strip) return;
    strip.innerHTML = `<span class="mc-hint">正在载入历史版本…</span>`;
    try {
      const res = await apiClient.getWorldBackdropHistory({
        target: this.target,
        space_id: this.target === "indoor" ? this.space?.space_id : undefined,
        world_id: store.state.world?.world_id,
      });
      const versions = Array.isArray(res?.versions) ? res.versions : [];
      const capHint = this._el("art-studio-provider-hint");
      if (capHint && res?.capabilities) {
        capHint.textContent = res.capabilities.available
          ? `已就绪生图服务：${res.capabilities.default_label}`
          : "暂未检测到生图服务（你仍可在设置中填写自定义生图接口，或直接使用「自传底图」）。";
      }
      if (!versions.length) {
        strip.innerHTML = `<span class="mc-hint">暂无历史版本；生成精绘底图、局部改图或上传底图后会自动留存最近 8 个版本。</span>`;
        return;
      }
      strip.innerHTML = versions
        .map(
          (v) => `
          <button type="button" class="mc-history-card" data-revert-ver="${esc(v.version_id)}" title="点击回退到此版本">
            <div class="mc-history-thumb">
              <img src="${esc(v.thumb_data_url || v.image_url)}" alt="${esc(v.label || "历史版本")}" />
            </div>
            <div class="mc-history-label">${esc(v.label || "历史版本")}</div>
            <div class="mc-history-time">${esc(String(v.created_at || "").replace("T", " ").slice(5, 16))}</div>
          </button>
        `
        )
        .join("");
      strip.querySelectorAll("[data-revert-ver]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const vid = btn.getAttribute("data-revert-ver");
          if (!vid) return;
          try {
            const rv = await apiClient.revertWorldBackdrop({
              target: this.target,
              version_id: vid,
              space_id: this.target === "indoor" ? this.space?.space_id : undefined,
              world_id: store.state.world?.world_id,
            });
            this._applyBackdropResult(rv);
            await this._prepareMaskBase();
            this.app.ui.toast(rv?.message || "已回退至所选历史版本");
          } catch (err) {
            this.app.ui.toast(err.message || "回退历史版本失败", "risk");
          }
        });
      });
    } catch (_) {
      strip.innerHTML = `<span class="mc-hint">暂未载入历史版本。</span>`;
    }
  }

  _applyBackdropResult(res) {
    if (!res || !res.ok) return;
    const patch = {};
    if (res.indoor_spaces) patch.indoor_spaces = res.indoor_spaces;
    else if (res.indoor_space) {
      const list = store.state.indoor_spaces || [];
      patch.indoor_spaces = list.map((s) => (s.space_id === res.indoor_space.space_id ? res.indoor_space : s));
      this.space = res.indoor_space;
    }
    if (res.world) patch.world = res.world;
    const src = res.data_url || res.image_url || "";
    if (this.target === "indoor") {
      patch.resolvedIndoorBackdropSrc = src;
    } else {
      patch.resolvedVectorBackdropSrc = src;
    }
    store.set(patch, "backdrop_updated");
  }

  async _submitGenerate() {
    const btn = this._el("btn-art-studio-generate");
    if (store.state.backdropGenerating) return;
    const styleHint = this._el("art-studio-style-input")?.value?.trim() || "";
    const useStruct = Boolean(this._el("art-studio-use-structure")?.checked);
    const strength = Number(this._el("art-studio-strength")?.value || 0.65);

    store.set({ backdropGenerating: true }, "backdrop_gen_start");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "🎨 正在绘制底图…";
    }
    try {
      let structDataUrl = "";
      if (useStruct) {
        const svgEl =
          this.target === "indoor"
            ? this.app.indoorRenderer?.getSvgElement?.()
            : this.app.customCanvas?.getSvgElement?.();
        structDataUrl = await rasterizeSvgToPngDataUrl(svgEl, 960, 640);
      }
      const res = await apiClient.generateWorldBackdrop({
        target: this.target,
        space_id: this.target === "indoor" ? this.space?.space_id : undefined,
        world_id: store.state.world?.world_id,
        style_hint: styleHint,
        reference_images: this.refImages.map((r) => ({ data_url: r.data_url, filename: r.name })),
        structure_ref_data_url: structDataUrl,
        strength,
        force: Boolean(this.refImages.length || structDataUrl || styleHint),
        async_mode: true,
      });
      if (res?.async && res?.job) {
        this.app.artJobTracker?.trackJob(res.job);
        this.app.ui.toast(res.message || "✨ 已转入后台精绘底图，切换插件也不会中断！");
      } else if (res?.ok) {
        this._applyBackdropResult(res);
        await this._prepareMaskBase();
        await this._loadHistory();
        this.app.ui.toast(res.message || "AI 精绘底图已生成并缓存在本地！");
      } else {
        this.app.ui.toast(res?.message || "未检测到可用的生图后端。", "warn", 4800);
      }
    } catch (err) {
      this.app.ui.toast(err.message || "生成 AI 底图失败", "risk");
    } finally {
      if (!this.app.artJobTracker?.hasActiveBackdropJob?.()) {
        store.set({ backdropGenerating: false }, "backdrop_gen_done");
      }
      if (btn) {
        btn.disabled = false;
        btn.textContent = "✨ 开始生成 AI 精绘底图";
      }
    }
  }

  async _submitMaskEdit() {
    const btn = this._el("btn-art-studio-mask-submit");
    const editPrompt = this._el("art-studio-mask-prompt")?.value?.trim() || "";
    const strength = Number(this._el("art-studio-mask-strength")?.value || 0.72);
    if (!this._hasStroke) {
      this.app.ui.toast("请先用画笔在画面上涂抹需要修改的区域。", "warn");
      return;
    }
    if (!editPrompt) {
      this.app.ui.toast("请填写希望在涂抹区域内修改的内容描述。", "warn");
      return;
    }

    store.set({ backdropGenerating: true }, "backdrop_edit_start");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "🖌️ 正在局部重绘…";
    }
    try {
      const res = await apiClient.editWorldBackdrop({
        target: this.target,
        edit_prompt: editPrompt,
        base_image_data_url: this._baseDataUrl,
        mask_data_url: this.exportMaskDataUrl(),
        reference_images: this.refImages.map((r) => ({ data_url: r.data_url, filename: r.name })),
        strength,
        space_id: this.target === "indoor" ? this.space?.space_id : undefined,
        world_id: store.state.world?.world_id,
        async_mode: true,
      });
      if (res?.async && res?.job) {
        this.app.artJobTracker?.trackJob(res.job);
        this.app.ui.toast(res.message || "🖌️ 局部蒙版改图已转入后台运行，切换插件也不会中断！");
      } else if (res?.ok) {
        this._applyBackdropResult(res);
        await this._prepareMaskBase();
        await this._loadHistory();
        this.app.ui.toast(res.message || "局部蒙版改图已完成，未涂抹区域保持不变！");
      } else {
        this.app.ui.toast(res?.message || "未检测到可用的生图后端。", "warn", 4800);
      }
    } catch (err) {
      this.app.ui.toast(err.message || "局部蒙版改图失败", "risk");
    } finally {
      if (!this.app.artJobTracker?.hasActiveBackdropJob?.()) {
        store.set({ backdropGenerating: false }, "backdrop_edit_done");
      }
      if (btn) {
        btn.disabled = false;
        btn.textContent = "🖌️ 执行局部蒙版改图";
      }
    }
  }

  _bindEvents() {
    if (typeof document === "undefined") return;

    document.querySelectorAll("[data-art-studio-tab]").forEach((btn) => {
      btn.addEventListener("click", () => this._switchTab(btn.getAttribute("data-art-studio-tab")));
    });

    // 参考图上传（最多 3 张）
    this._el("btn-art-studio-add-ref")?.addEventListener("click", () => {
      if (this.refImages.length >= MAX_REFS) {
        this.app.ui.toast("最多支持同时添加 3 张参考图。", "warn");
        return;
      }
      this._el("input-art-studio-ref-file")?.click();
    });

    this._el("input-art-studio-ref-file")?.addEventListener("change", async (e) => {
      const files = Array.from(e.target.files || []);
      e.target.value = "";
      for (const file of files) {
        if (this.refImages.length >= MAX_REFS) break;
        if (file.size > MAX_UPLOAD_BYTES) {
          this.app.ui.toast(`参考图「${file.name}」超过 8 MB 上限，已跳过。`, "warn");
          continue;
        }
        try {
          const data_url = await readFileAsDataUrl(file);
          this.refImages.push({ name: file.name, data_url });
        } catch (_) {
          /* ignore */
        }
      }
      this._renderRefThumbs();
    });

    // 滑杆数值显示
    this._el("art-studio-strength")?.addEventListener("input", (e) => {
      const v = this._el("art-studio-strength-val");
      if (v) v.textContent = Number(e.target.value).toFixed(2);
    });
    this._el("art-studio-mask-strength")?.addEventListener("input", (e) => {
      const v = this._el("art-studio-mask-strength-val");
      if (v) v.textContent = Number(e.target.value).toFixed(2);
    });
    this._el("art-studio-brush-size")?.addEventListener("input", (e) => {
      this.brushSize = Number(e.target.value) || 36;
      const v = this._el("art-studio-brush-val");
      if (v) v.textContent = `${this.brushSize}px`;
    });

    // 蒙版工具按钮
    this._el("btn-mask-tool-brush")?.addEventListener("click", () => {
      this.maskTool = "brush";
      this._el("btn-mask-tool-brush")?.classList.add("is-active");
      this._el("btn-mask-tool-eraser")?.classList.remove("is-active");
    });
    this._el("btn-mask-tool-eraser")?.addEventListener("click", () => {
      this.maskTool = "eraser";
      this._el("btn-mask-tool-eraser")?.classList.add("is-active");
      this._el("btn-mask-tool-brush")?.classList.remove("is-active");
    });
    this._el("btn-mask-undo")?.addEventListener("click", () => this._undoMask());
    this._el("btn-mask-clear")?.addEventListener("click", () => this._clearMask());

    // Canvas 涂抹指针事件
    const overlay = this._el("art-studio-mask-canvas");
    if (overlay) {
      overlay.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        this._pushUndo();
        this._painting = true;
        overlay.setPointerCapture?.(e.pointerId);
        this._paintAt(e.clientX, e.clientY);
      });
      overlay.addEventListener("pointermove", (e) => {
        if (!this._painting) return;
        this._paintAt(e.clientX, e.clientY);
      });
      const stopPaint = () => {
        this._painting = false;
      };
      overlay.addEventListener("pointerup", stopPaint);
      overlay.addEventListener("pointercancel", stopPaint);
    }

    this._el("btn-art-studio-generate")?.addEventListener("click", () => this._submitGenerate());
    this._el("btn-art-studio-mask-submit")?.addEventListener("click", () => this._submitMaskEdit());
  }
}

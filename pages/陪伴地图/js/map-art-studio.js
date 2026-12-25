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
const MASK_PIXEL_THRESHOLD = 120;

const NON_STRUCTURE_SELECTOR = [
  "image",
  "text",
  "tspan",
  "foreignObject",
  ".mc-indoor-role-avatar",
  ".mc-indoor-user-avatar",
  ".mc-custom-role-avatar",
  ".mc-indoor-anchor-handle",
  ".mc-room-ribbon",
  ".mc-indoor-room-label",
  ".mc-indoor-weather",
  ".mc-indoor-badge",
  ".mc-indoor-effect",
  ".mc-indoor-firefly",
  ".mc-indoor-status-pill",
  ".mc-custom-label",
  ".mc-custom-place-label",
  ".mc-custom-photo-pin",
  ".mc-photo-pin",
  ".mc-custom-badge",
  "[data-non-structure]",
].join(", ");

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

function prefersReducedMotion() {
  if (typeof document !== "undefined" && document.documentElement?.dataset?.motion === "off") return true;
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    try { return window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (_) {}
  }
  return false;
}

function fitWithin(natW, natH, maxW = MASK_CANVAS_W, maxH = MASK_CANVAS_H) {
  const w = Math.max(1, Number(natW) || maxW);
  const h = Math.max(1, Number(natH) || maxH);
  const scale = Math.min(maxW / w, maxH / h, 1);
  return {
    width: Math.max(64, Math.round(w * scale)),
    height: Math.max(64, Math.round(h * scale)),
  };
}

/**
 * 纯结构数据 SVG 生成器：仅由地形、道路、地标锚点或房间墙体/门窗结构数据在原始视野生成，
 * 绝不纳入任何用户照片、自定义底图、头像、地标文字或房名。
 */
export function buildCleanStructureSvgMarkup(target, { state = null, space = null, width = 960, height = 640 } = {}) {
  if (target === "indoor") {
    const rooms = Array.isArray(space?.rooms) ? space.rooms : [];
    if (!rooms.length) return "";
    const cw = Math.max(120, Number(space?.canvas_width || space?.width || 480));
    const ch = Math.max(120, Number(space?.canvas_height || space?.height || 320));
    const floorId = space?.active_floor_id || state?.activeIndoorFloorId || null;
    const floorRooms = floorId ? rooms.filter((r) => !r.floor_id || r.floor_id === floorId) : rooms;
    const active = floorRooms.length ? floorRooms : rooms;
    const shapes = active.map((r) => {
      const x = Number(r.x ?? r.bounds?.x ?? 0);
      const y = Number(r.y ?? r.bounds?.y ?? 0);
      const rw = Math.max(10, Number(r.w ?? r.width ?? r.bounds?.w ?? 100));
      const rh = Math.max(10, Number(r.h ?? r.height ?? r.bounds?.h ?? 80));
      const doors = (Array.isArray(r.doors) ? r.doors : []).map((d) => {
        const dx = Number(d.x ?? x + rw * 0.5);
        const dy = Number(d.y ?? y + rh);
        return `<circle cx="${dx}" cy="${dy}" r="5" fill="#c79b6b" stroke="#4a3f35" stroke-width="1.5" />`;
      }).join("");
      const furn = (Array.isArray(r.furniture) ? r.furniture : []).map((f) => {
        const fx = Number(f.x ?? x + 12);
        const fy = Number(f.y ?? y + 12);
        const fw = Math.max(8, Number(f.w ?? f.width ?? 18));
        const fh = Math.max(8, Number(f.h ?? f.height ?? 14));
        return `<rect x="${fx}" y="${fy}" width="${fw}" height="${fh}" rx="2" fill="#d9d0c1" stroke="#7d7265" stroke-width="1" />`;
      }).join("");
      return `<rect x="${x}" y="${y}" width="${rw}" height="${rh}" fill="#ece5d8" stroke="#4a3f35" stroke-width="3" />${furn}${doors}`;
    }).join("");
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${cw} ${ch}" width="${width}" height="${height}"><rect width="${cw}" height="${ch}" fill="#f4f1ea" />${shapes}</svg>`;
  }

  const places = Array.isArray(state?.places) ? state.places : [];
  const edges = Array.isArray(state?.edges) ? state.edges : [];
  if (!places.length) return "";
  const byId = new Map(places.map((p) => [p.place_id, p]));
  const ptOf = (p) => {
    const cx = Number(p?.canvas_x);
    const cy = Number(p?.canvas_y);
    if (Number.isFinite(cx) && Number.isFinite(cy)) {
      return { x: cx <= 1 && cy <= 1 ? cx * width : cx, y: cx <= 1 && cy <= 1 ? cy * height : cy };
    }
    return null;
  };
  const validPts = places.map((p) => [p, ptOf(p)]).filter(([, pt]) => pt);
  if (!validPts.length) return "";
  const roads = edges.map((e) => {
    const a = ptOf(byId.get(e.from_place_id));
    const b = ptOf(byId.get(e.to_place_id));
    if (!a || !b) return "";
    return `<line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" stroke="#8d8272" stroke-width="3" stroke-linecap="round" />`;
  }).join("");
  const anchors = validPts.map(([, pt]) =>
    `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="7" fill="#d6c7b2" stroke="#4a3f35" stroke-width="2" />`
  ).join("");
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}"><rect width="${width}" height="${height}" fill="#e6efe9" /><rect x="48" y="48" width="${width - 96}" height="${height - 96}" rx="48" fill="#f3ede0" stroke="#c8bfa8" stroke-width="2" />${roads}${anchors}</svg>`;
}

/**
 * 清洗 SVG 克隆节点：移除全部图片、照片钉、文字标签、房名、天气特效与平移缩放，保留纯净结构。
 */
export function sanitizeStructureSvgClone(svgEl, width = 960, height = 640) {
  if (!svgEl) return null;
  const clone = svgEl.cloneNode(true);
  clone.querySelectorAll?.(NON_STRUCTURE_SELECTOR)?.forEach((n) => n.remove());
  // Reset any pan/zoom viewport transform back to original structural framing
  clone.querySelectorAll?.(".mc-custom-viewport, [data-pan-zoom-viewport]")?.forEach((vp) => {
    vp.removeAttribute?.("transform");
    if (vp.style) vp.style.transform = "";
  });
  clone.setAttribute?.("xmlns", "http://www.w3.org/2000/svg");
  clone.setAttribute?.("width", String(width));
  clone.setAttribute?.("height", String(height));
  return clone;
}

/**
 * 将纯净结构 SVG 栅格化为 PNG Data URL（用于「以当前矢量布局为结构参考」）。
 */
export async function rasterizeSvgToPngDataUrl(svgEl, width = 960, height = 640, { rawMarkup = "" } = {}) {
  if ((!svgEl && !rawMarkup) || typeof document === "undefined") return "";
  try {
    let xml = rawMarkup;
    if (!xml && svgEl) {
      const clone = sanitizeStructureSvgClone(svgEl, width, height);
      if (!clone) return "";
      const cs = typeof getComputedStyle === "function" ? getComputedStyle(document.documentElement) : null;
      const inlineVars = [
        "--mc-indoor-bg", "--mc-indoor-floor", "--mc-indoor-floor-alt", "--mc-indoor-wall",
        "--mc-indoor-wall-fill", "--mc-indoor-furn", "--mc-indoor-furn-stroke", "--mc-indoor-wood",
        "--mc-indoor-fabric", "--mc-indoor-plant", "--mc-map-ocean", "--mc-map-ocean-deep",
        "--mc-map-land", "--mc-map-land-stroke", "--mc-map-park", "--mc-map-water", "--mc-map-road",
        "--mc-map-arc", "--mc-accent", "--mc-accent-solid", "--mc-surface", "--mc-surface-raised",
        "--mc-text-strong", "--mc-text-soft", "--mc-window-glow",
      ];
      if (cs) {
        const stylePairs = inlineVars
          .map((k) => { const val = cs.getPropertyValue(k).trim(); return val ? `${k}:${val}` : ""; })
          .filter(Boolean).join(";");
        if (stylePairs) clone.setAttribute("style", stylePairs);
      }
      xml = new XMLSerializer().serializeToString(clone);
    }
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
    this._refBuckets = new Map();
    this._scopeKey = "";
    this._sessionScope = null;
    this._openSeq = 0;
    this._isOpen = false;
    this._strokeVersion = 0;
    this._structurePreviewUrl = "";
    this._structureAvailable = false;
    this._pendingNewVersion = null;

    // 蒙版画笔与原图分离状态
    this.maskTool = "brush"; // "brush" | "eraser"
    this.brushSize = 36;
    this._painting = false;
    this._hasStroke = false;
    this._undoStack = [];
    this._baseDataUrl = "";
    this._originalBaseDataUrl = "";
    this._baseArtKey = "";
    this._baseVersion = "";
    this._displayW = MASK_CANVAS_W;
    this._displayH = MASK_CANVAS_H;
    this._naturalW = MASK_CANVAS_W;
    this._naturalH = MASK_CANVAS_H;
    this._maskCanvas = null; // 离屏纯黑白蒙版画布（白=改图，黑=保留）
    this._maskCtx = null;

    this._bindEvents();
  }

  get refImages() {
    if (!this._scopeKey) return [];
    let list = this._refBuckets.get(this._scopeKey);
    if (!list) {
      list = [];
      this._refBuckets.set(this._scopeKey, list);
    }
    return list;
  }

  set refImages(val) {
    if (!this._scopeKey) return;
    this._refBuckets.set(this._scopeKey, Array.isArray(val) ? val : []);
  }

  _el(id) {
    return typeof document !== "undefined" ? document.getElementById(id) : null;
  }

  _computeScope(target = this.target, space = this.space) {
    const t = store.target || {};
    const worldId = String(t.world_id || store.state.world?.world_id || "");
    const roleId = String(t.role_id || store.state.world?.role_id || "");
    const scope = String(t.scope || store.state.scope || "private");
    const spaceId = target === "indoor" ? String(space?.space_id || "") : "";
    const backdropVer = target === "indoor"
      ? String(space?.backdrop_art_key || space?.backdrop_version || space?.backdrop_image_url || "")
      : String(store.state.world?.vector_map?.backdrop_art_key || store.state.world?.backdrop_revision || store.state.world?.vector_map?.backdrop_image_url || "");
    const key = [roleId, worldId, scope, target, spaceId, backdropVer].join("|");
    return { role_id: roleId, world_id: worldId, scope, target, space_id: spaceId, backdrop_version: backdropVer, key };
  }

  close() {
    this._isOpen = false;
    this._openSeq += 1;
    this._painting = false;
    this._pendingNewVersion = null;
    this._renderNewVersionBanner();
    this._el("modal-art-studio")?.classList?.remove("is-open");
  }

  async open(target = "indoor", space = null, { autoGenerate = false, tab = "generate" } = {}) {
    this.target = target === "vector" ? "vector" : "indoor";
    this.space = space || (this.target === "indoor" ? store.getActiveIndoorSpace() : null);
    this.activeTab = tab === "mask" ? "mask" : "generate";
    const nextScope = this._computeScope(this.target, this.space);
    this._sessionScope = nextScope;
    this._scopeKey = nextScope.key;
    this._openSeq += 1;
    const openSeq = this._openSeq;
    this._isOpen = true;
    this._strokeVersion = 0;
    this._pendingNewVersion = null;
    this._structurePreviewUrl = "";

    const modal = this._el("modal-art-studio");
    if (modal) modal._mcClose = () => this.close();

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
          ? "📐 以当前矢量户型为结构参考（不含照片、头像与房名）"
          : "📐 以当前矢量地图为结构参考（不含照片、头像与地标名）";
    }

    this._renderNewVersionBanner();
    this._switchTab(this.activeTab);
    this.app.ui.openModal("modal-art-studio");

    await this._prepareStructurePreview(openSeq);
    if (!this._isOpen || this._openSeq !== openSeq) return;
    await this._prepareMaskBase(openSeq);
    if (!this._isOpen || this._openSeq !== openSeq) return;
    this._renderRefThumbs();
    await this._loadHistory(openSeq);
    if (!this._isOpen || this._openSeq !== openSeq) return;

    if (autoGenerate) {
      await this._submitGenerate(openSeq);
    }
  }

  _switchTab(tab) {
    this.activeTab = tab === "mask" ? "mask" : "generate";
    if (typeof document !== "undefined") {
      document.querySelectorAll("[data-art-studio-tab]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.getAttribute("data-art-studio-tab") === this.activeTab);
      });
    }
    const genPanel = this._el("art-studio-panel-generate");
    const maskPanel = this._el("art-studio-panel-mask");
    if (genPanel) genPanel.hidden = this.activeTab !== "generate";
    if (maskPanel) maskPanel.hidden = this.activeTab !== "mask";
    this._renderRefThumbs();
  }

  async _prepareStructurePreview(openSeq = this._openSeq) {
    const structMarkup = buildCleanStructureSvgMarkup(this.target, { state: store.state, space: this.space, width: 960, height: 640 });
    const svgEl = !structMarkup
      ? (this.target === "indoor" ? this.app.indoorRenderer?.getSvgElement?.() : this.app.customCanvas?.getSvgElement?.())
      : null;
    const dataUrl = (structMarkup || svgEl)
      ? await rasterizeSvgToPngDataUrl(svgEl, 960, 640, { rawMarkup: structMarkup })
      : "";
    if (openSeq !== this._openSeq) return "";
    this._structurePreviewUrl = dataUrl;
    this._structureAvailable = Boolean(dataUrl || structMarkup);
    const checkbox = this._el("art-studio-use-structure");
    if (checkbox) {
      checkbox.disabled = !this._structureAvailable;
      if (!this._structureAvailable) checkbox.checked = false;
    }
    return dataUrl;
  }

  _renderNewVersionBanner() {
    const banner = this._el("art-studio-new-version-bar");
    if (!banner) return;
    if (!this._pendingNewVersion) {
      banner.hidden = true;
      banner.textContent = "";
      return;
    }
    banner.hidden = false;
    banner.innerHTML = `<span>新版本可查看（已保留你当前未提交的蒙版笔迹）</span> <button type="button" class="mc-btn mc-btn-sm" id="btn-art-studio-view-new">查看历史版本</button>`;
    banner.querySelector("#btn-art-studio-view-new")?.addEventListener("click", () => {
      this._loadHistory(this._openSeq);
      this._el("art-studio-history-strip")?.scrollIntoView?.({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
    });
  }

  async onBackdropJobReady(job, res) {
    if (!this._isOpen || !this._sessionScope) return;
    const jobTarget = job?.target || (job?.kind === "vector_backdrop" ? "vector" : job?.kind === "indoor_backdrop" ? "indoor" : "");
    const jobSpaceId = String(job?.space_id || res?.indoor_space?.space_id || "");
    const jobWorldId = String(job?.world_id || res?.world?.world_id || "");
    const jobRoleId = String(job?.role_id || "");
    const s = this._sessionScope;
    const sameWorld = !jobWorldId || !s.world_id || jobWorldId === s.world_id;
    const sameRole = !jobRoleId || !s.role_id || jobRoleId === s.role_id;
    const sameKind = !jobTarget || jobTarget === s.target;
    const sameSpace = s.target !== "indoor" || !jobSpaceId || !s.space_id || jobSpaceId === s.space_id;
    if (!sameWorld || !sameRole || !sameKind || !sameSpace) {
      return; // Different space/world/target: NEVER disturb active editor or mask
    }
    if (this._strokeVersion > 0 || this._hasStroke) {
      this._pendingNewVersion = { job_id: job?.job_id || "", at: Date.now() };
      this._renderNewVersionBanner();
      await this._loadHistory(this._openSeq);
      return;
    }
    const openSeq = this._openSeq;
    await this._prepareMaskBase(openSeq, { animateSwap: !prefersReducedMotion() });
    if (this._isOpen && this._openSeq === openSeq) {
      await this._loadHistory(openSeq);
    }
  }

  async _prepareMaskBase(openSeq = this._openSeq, { animateSwap = false } = {}) {
    const baseCanvas = this._el("art-studio-base-canvas");
    const overlayCanvas = this._el("art-studio-mask-canvas");
    if (!baseCanvas || !overlayCanvas) return;

    const activeSrc =
      this.target === "indoor"
        ? store.state.resolvedIndoorBackdropSrc || this.space?.backdrop_image_url || ""
        : store.state.resolvedVectorBackdropSrc || store.state.world?.vector_map?.backdrop_image_url || "";
    const artKey = this.target === "indoor"
      ? String(this.space?.backdrop_art_key || "")
      : String(store.state.world?.vector_map?.backdrop_art_key || "");
    const artVer = this.target === "indoor"
      ? String(this.space?.backdrop_version || this.space?.layout_rev || "")
      : String(store.state.world?.backdrop_revision || "");

    let imgSrc = activeSrc;
    let isGeneratedStructure = false;
    if (!imgSrc) {
      imgSrc = this._structurePreviewUrl || await this._prepareStructurePreview(openSeq);
      isGeneratedStructure = true;
    }
    if (openSeq !== this._openSeq) return;

    let displayW = MASK_CANVAS_W;
    let displayH = MASK_CANVAS_H;
    let natW = MASK_CANVAS_W;
    let natH = MASK_CANVAS_H;
    let loadedImg = null;
    if (imgSrc) {
      try {
        loadedImg = await new Promise((resolve, reject) => {
          const im = new Image();
          if (/^https?:\/\//i.test(imgSrc)) im.crossOrigin = "anonymous";
          im.onload = () => resolve(im);
          im.onerror = () => reject(new Error("底图载入失败"));
          im.src = imgSrc;
        });
        if (openSeq !== this._openSeq) return;
        natW = Math.max(1, loadedImg.naturalWidth || loadedImg.width || MASK_CANVAS_W);
        natH = Math.max(1, loadedImg.naturalHeight || loadedImg.height || MASK_CANVAS_H);
        const fitted = fitWithin(natW, natH, MASK_CANVAS_W, MASK_CANVAS_H);
        displayW = fitted.width;
        displayH = fitted.height;
      } catch (_) {
        // Keep original base intact on image load failure
        if (openSeq !== this._openSeq) return;
        this.app?.ui?.toast?.("底图载入失败，已保留当前画面。", "warn");
        return;
      }
    }

    this._displayW = displayW;
    this._displayH = displayH;
    this._naturalW = natW;
    this._naturalH = natH;
    this._baseArtKey = isGeneratedStructure ? "" : artKey;
    this._baseVersion = isGeneratedStructure ? "" : artVer;

    baseCanvas.width = displayW;
    baseCanvas.height = displayH;
    overlayCanvas.width = displayW;
    overlayCanvas.height = displayH;
    const stageWrap = this._el("art-studio-mask-stage");
    if (stageWrap?.style) {
      stageWrap.style.aspectRatio = `${displayW} / ${displayH}`;
    }

    if (!this._maskCanvas) {
      this._maskCanvas = document.createElement("canvas");
    }
    this._maskCanvas.width = displayW;
    this._maskCanvas.height = displayH;
    this._maskCtx = this._maskCanvas.getContext("2d");
    this._clearMask({ countStroke: false });

    const ctx = baseCanvas.getContext("2d");
    if (!ctx) return;
    ctx.fillStyle = "#f4f1ea";
    ctx.fillRect(0, 0, displayW, displayH);

    if (loadedImg) {
      if (animateSwap && baseCanvas.style) {
        baseCanvas.style.transition = "opacity 180ms ease";
        baseCanvas.style.opacity = "0.72";
      }
      ctx.drawImage(loadedImg, 0, 0, displayW, displayH);
      if (animateSwap && baseCanvas.style) {
        requestAnimationFrame(() => { baseCanvas.style.opacity = "1"; });
      }
      // Keep unscaled original data_url separate from display canvas so edits never degrade resolution
      this._originalBaseDataUrl = imgSrc.startsWith("data:") ? imgSrc : "";
      if (!this._originalBaseDataUrl && natW === displayW && natH === displayH) {
        try { this._originalBaseDataUrl = baseCanvas.toDataURL("image/png"); } catch (_) {}
      }
      this._baseDataUrl = this._originalBaseDataUrl || (() => {
        try { return baseCanvas.toDataURL("image/png"); } catch (_) { return ""; }
      })();
    } else {
      this._baseDataUrl = "";
      this._originalBaseDataUrl = "";
    }
    this._renderRefThumbs();
  }

  _hasEffectiveMaskPixels() {
    if (!this._maskCtx) return false;
    try {
      const data = this._maskCtx.getImageData(0, 0, this._displayW, this._displayH).data;
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] > MASK_PIXEL_THRESHOLD) return true;
      }
      return false;
    } catch (_) {
      return Boolean(this._hasStroke);
    }
  }

  _clearMask({ countStroke = true } = {}) {
    this._undoStack = [];
    this._hasStroke = false;
    if (countStroke) this._strokeVersion += 1;
    if (this._maskCtx) {
      this._maskCtx.fillStyle = "#000000";
      this._maskCtx.fillRect(0, 0, this._displayW, this._displayH);
    }
    const overlay = this._el("art-studio-mask-canvas");
    const octx = overlay?.getContext("2d");
    if (octx) octx.clearRect(0, 0, this._displayW, this._displayH);
  }

  _pushUndo() {
    if (!this._maskCtx) return;
    try {
      const snap = this._maskCtx.getImageData(0, 0, this._displayW, this._displayH);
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
    this._strokeVersion += 1;
    this._syncOverlayFromMask();
  }

  _syncOverlayFromMask() {
    const overlay = this._el("art-studio-mask-canvas");
    const octx = overlay?.getContext("2d");
    if (!octx || !this._maskCtx) return;
    const src = this._maskCtx.getImageData(0, 0, this._displayW, this._displayH);
    const dst = octx.createImageData(this._displayW, this._displayH);
    const sp = src.data;
    const dp = dst.data;
    let anyWhite = false;
    for (let i = 0; i < sp.length; i += 4) {
      if (sp[i] > MASK_PIXEL_THRESHOLD) {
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
    const x = ((clientX - rect.left) / Math.max(1, rect.width)) * this._displayW;
    const y = ((clientY - rect.top) / Math.max(1, rect.height)) * this._displayH;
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
    this._strokeVersion += 1;
    if (this.maskTool === "brush") this._hasStroke = true;
    else this._hasStroke = this._hasEffectiveMaskPixels();
  }

  exportMaskDataUrl(targetW = this._naturalW, targetH = this._naturalH) {
    if (!this._maskCanvas) return "";
    const outW = Math.max(1, Number(targetW) || this._displayW);
    const outH = Math.max(1, Number(targetH) || this._displayH);
    if (outW === this._displayW && outH === this._displayH) {
      return this._maskCanvas.toDataURL("image/png");
    }
    if (typeof document === "undefined") return this._maskCanvas.toDataURL("image/png");
    const scaled = document.createElement("canvas");
    scaled.width = outW;
    scaled.height = outH;
    const sctx = scaled.getContext("2d");
    if (!sctx) return this._maskCanvas.toDataURL("image/png");
    sctx.fillStyle = "#000000";
    sctx.fillRect(0, 0, outW, outH);
    sctx.drawImage(this._maskCanvas, 0, 0, outW, outH);
    return scaled.toDataURL("image/png");
  }

  _collectDedupedRefs() {
    const seen = new Set();
    const out = [];
    for (const ref of this.refImages) {
      const url = String(ref?.data_url || "").trim();
      if (!url || seen.has(url)) continue;
      seen.add(url);
      out.push({ data_url: url, filename: `reference_${out.length + 1}.png` });
    }
    return out;
  }

  _renderRefThumbs() {
    const host = this._el("art-studio-ref-thumbs");
    if (!host) return;
    const cards = [];
    if (this.activeTab === "mask" && this._baseDataUrl) {
      cards.push(`<div class="mc-ref-thumb is-base-ref" title="本次修改底图（${this._naturalW}×${this._naturalH}）"><img src="${esc(this._baseDataUrl)}" alt="当前底图" /><span class="mc-ref-thumb-tag">底图</span></div>`);
    }
    const useStruct = Boolean(this._el("art-studio-use-structure")?.checked);
    if (this.activeTab === "generate" && useStruct && this._structurePreviewUrl) {
      cards.push(`<div class="mc-ref-thumb is-struct-ref" title="纯净结构参考图（不含照片与文字）"><img src="${esc(this._structurePreviewUrl)}" alt="结构参考" /><span class="mc-ref-thumb-tag">结构</span></div>`);
    }
    this.refImages.forEach((ref, idx) => {
      cards.push(`
        <div class="mc-ref-thumb" title="额外参考图 ${idx + 1}">
          <img src="${esc(ref.data_url)}" alt="参考图 ${idx + 1}" />
          <button type="button" class="mc-ref-thumb-rm" data-rm-ref="${idx}" aria-label="移除参考图 ${idx + 1}">✕</button>
        </div>
      `);
    });
    if (!cards.length) {
      host.innerHTML = `<span class="mc-hint">可选：最多添加 3 张额外参考图（PNG / JPEG / WebP），生成页与蒙版页共用可见选择。</span>`;
      return;
    }
    host.innerHTML = cards.join("");
    host.querySelectorAll("[data-rm-ref]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-rm-ref"));
        this.refImages.splice(idx, 1);
        this._renderRefThumbs();
      });
    });
  }

  async _loadHistory(openSeq = this._openSeq) {
    const strip = this._el("art-studio-history-strip");
    if (!strip) return;
    const scope = this._sessionScope || this._computeScope();
    strip.innerHTML = `<span class="mc-hint">正在载入历史版本…</span>`;
    try {
      const res = await apiClient.getWorldBackdropHistory({
        target: scope.target,
        space_id: scope.target === "indoor" ? scope.space_id : undefined,
        world_id: scope.world_id,
        role_id: scope.role_id,
      });
      if (!this._isOpen || this._openSeq !== openSeq) return;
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
          if (!vid || !this._isOpen || this._openSeq !== openSeq) return;
          try {
            const rv = await apiClient.revertWorldBackdrop({
              target: scope.target,
              version_id: vid,
              space_id: scope.target === "indoor" ? scope.space_id : undefined,
              world_id: scope.world_id,
              role_id: scope.role_id,
            });
            if (!this._isOpen || this._openSeq !== openSeq) return;
            this._applyBackdropResult(rv, scope);
            this._pendingNewVersion = null;
            this._strokeVersion = 0;
            this._renderNewVersionBanner();
            await this._prepareMaskBase(openSeq);
            this.app.ui.toast(rv?.message || "已回退至所选历史版本");
          } catch (err) {
            if (this._isOpen && this._openSeq === openSeq) {
              this.app.ui.toast(err.message || "回退历史版本失败", "risk");
            }
          }
        });
      });
    } catch (_) {
      if (this._isOpen && this._openSeq === openSeq) {
        strip.innerHTML = `<span class="mc-hint">暂未载入历史版本。</span>`;
      }
    }
  }

  _applyBackdropResult(res, scope = this._sessionScope) {
    if (!res || !res.ok) return;
    if (scope && store.target?.world_id && scope.world_id && store.target.world_id !== scope.world_id) return;
    const patch = {};
    if (res.indoor_spaces) patch.indoor_spaces = res.indoor_spaces;
    else if (res.indoor_space) {
      const list = store.state.indoor_spaces || [];
      patch.indoor_spaces = list.map((s) => (s.space_id === res.indoor_space.space_id ? res.indoor_space : s));
      this.space = res.indoor_space;
    }
    if (res.world) patch.world = res.world;
    const src = res.data_url || res.image_url || "";
    if ((scope?.target || this.target) === "indoor") {
      patch.resolvedIndoorBackdropSrc = src;
    } else {
      patch.resolvedVectorBackdropSrc = src;
    }
    store.set(patch, "backdrop_updated");
  }

  async _submitGenerate(openSeq = this._openSeq) {
    const btn = this._el("btn-art-studio-generate");
    if (!this._isOpen || this._openSeq !== openSeq) return false;
    if (store.state.backdropGenerating || this.app.artJobTracker?.hasActiveBackdropJob?.()) return false;
    const scope = this._sessionScope || this._computeScope();
    const styleHint = this._el("art-studio-style-input")?.value?.trim() || "";
    const useStruct = Boolean(this._el("art-studio-use-structure")?.checked && this._structureAvailable);
    const strength = Number(this._el("art-studio-strength")?.value || 0.65);
    const refs = this._collectDedupedRefs();

    const submitToken = this.app.artJobTracker?.beginSubmission?.(`${scope.target}_backdrop`, scope);
    store.set({ backdropGenerating: true }, "backdrop_gen_start");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "🎨 正在绘制底图…";
    }
    try {
      let structDataUrl = "";
      if (useStruct) {
        structDataUrl = this._structurePreviewUrl || await this._prepareStructurePreview(openSeq);
        if (!this._isOpen || this._openSeq !== openSeq) return false;
      }
      const res = await apiClient.generateWorldBackdrop({
        target: scope.target,
        space_id: scope.target === "indoor" ? scope.space_id : undefined,
        world_id: scope.world_id,
        role_id: scope.role_id,
        style_hint: styleHint,
        reference_images: refs,
        structure_ref_data_url: structDataUrl,
        strength,
        force: Boolean(refs.length || structDataUrl || styleHint),
        async_mode: true,
      });
      if (res?.async && res?.job) {
        const job = {
          ...res.job,
          target: scope.target,
          space_id: scope.space_id,
          world_id: res.job.world_id || scope.world_id,
          role_id: res.job.role_id || scope.role_id,
          scope: res.job.scope || scope.scope,
        };
        await this.app.artJobTracker?.trackJob?.(job);
        const alreadySettled =
          job.status === "completed" || job.status === "failed" || Boolean(this.app.artJobTracker?.hasSettledJob?.(job.job_id));
        if (!alreadySettled) {
          this.app.ui.toast(
            res.message || "✨ 已转入后台精绘底图，切换插件也不会中断！",
            "info",
            3400,
            { key: "art-job-queued" }
          );
        }
        return true;
      } else if (res?.ok) {
        this._applyBackdropResult(res, scope);
        if (this._isOpen && this._openSeq === openSeq) {
          await this._prepareMaskBase(openSeq);
          await this._loadHistory(openSeq);
        }
        this.app.ui.toast(res.message || "AI 精绘底图已生成并缓存在本地！");
        return true;
      } else {
        this.app.ui.toast(res?.message || "未检测到可用的生图后端。", "warn", 4800);
        return false;
      }
    } catch (err) {
      this.app.ui.toast(err.message || "生成 AI 底图失败", "risk");
      return false;
    } finally {
      this.app.artJobTracker?.endSubmission?.(submitToken);
      if (!this.app.artJobTracker?.hasActiveBackdropJob?.()) {
        store.set({ backdropGenerating: false }, "backdrop_gen_done");
      }
      if (btn) {
        btn.disabled = false;
        btn.textContent = "✨ 开始生成 AI 精绘底图";
      }
    }
  }

  async _submitMaskEdit(openSeq = this._openSeq) {
    const btn = this._el("btn-art-studio-mask-submit");
    if (!this._isOpen || this._openSeq !== openSeq) return false;
    if (store.state.backdropGenerating || this.app.artJobTracker?.hasActiveBackdropJob?.()) return false;
    const editPrompt = this._el("art-studio-mask-prompt")?.value?.trim() || "";
    const strength = Number(this._el("art-studio-mask-strength")?.value || 0.72);
    this._hasStroke = this._hasEffectiveMaskPixels();
    if (!this._hasStroke) {
      this.app.ui.toast("请先用画笔在画面上涂抹需要修改的区域。", "warn");
      return false;
    }
    if (!editPrompt) {
      this.app.ui.toast("请填写希望在涂抹区域内修改的内容描述。", "warn");
      return false;
    }
    const scope = this._sessionScope || this._computeScope();
    const refs = this._collectDedupedRefs();

    const submitToken = this.app.artJobTracker?.beginSubmission?.(`${scope.target}_mask_edit`, scope);
    store.set({ backdropGenerating: true }, "backdrop_edit_start");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "🖌️ 正在局部重绘…";
    }
    try {
      const res = await apiClient.editWorldBackdrop({
        target: scope.target,
        edit_prompt: editPrompt,
        base_art_key: this._baseArtKey || undefined,
        base_version: this._baseVersion || undefined,
        base_width: this._naturalW,
        base_height: this._naturalH,
        base_image_data_url: this._originalBaseDataUrl || this._baseDataUrl,
        mask_data_url: this.exportMaskDataUrl(this._naturalW, this._naturalH),
        reference_images: refs,
        strength,
        space_id: scope.target === "indoor" ? scope.space_id : undefined,
        world_id: scope.world_id,
        role_id: scope.role_id,
        async_mode: true,
      });
      if (res?.async && res?.job) {
        const job = {
          ...res.job,
          target: scope.target,
          space_id: scope.space_id,
          world_id: res.job.world_id || scope.world_id,
          role_id: res.job.role_id || scope.role_id,
          scope: res.job.scope || scope.scope,
        };
        await this.app.artJobTracker?.trackJob?.(job);
        const alreadySettled =
          job.status === "completed" || job.status === "failed" || Boolean(this.app.artJobTracker?.hasSettledJob?.(job.job_id));
        if (!alreadySettled) {
          this.app.ui.toast(
            res.message || "🖌️ 局部蒙版改图已转入后台运行，切换插件也不会中断！",
            "info",
            3400,
            { key: "art-job-queued" }
          );
        }
        return true;
      } else if (res?.ok) {
        this._applyBackdropResult(res, scope);
        if (this._isOpen && this._openSeq === openSeq) {
          this._strokeVersion = 0;
          await this._prepareMaskBase(openSeq);
          await this._loadHistory(openSeq);
        }
        this.app.ui.toast(res.message || "局部蒙版改图已完成，未涂抹区域保持不变！");
        return true;
      } else {
        this.app.ui.toast(res?.message || "未检测到可用的生图后端。", "warn", 4800);
        return false;
      }
    } catch (err) {
      this.app.ui.toast(err.message || "局部蒙版改图失败", "risk");
      return false;
    } finally {
      this.app.artJobTracker?.endSubmission?.(submitToken);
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

    this._el("art-studio-use-structure")?.addEventListener("change", () => this._renderRefThumbs());

    // 参考图上传（最多 3 张，按目标隔离，废弃过时读文件回包）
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
      const readSeq = this._openSeq;
      const readScope = this._scopeKey;
      for (const file of files) {
        if (!this._isOpen || this._openSeq !== readSeq || this._scopeKey !== readScope) break;
        if (this.refImages.length >= MAX_REFS) break;
        if (file.size > MAX_UPLOAD_BYTES) {
          this.app.ui.toast(`参考图超过 8 MB 上限，已跳过。`, "warn");
          continue;
        }
        try {
          const data_url = await readFileAsDataUrl(file);
          if (!this._isOpen || this._openSeq !== readSeq || this._scopeKey !== readScope) break;
          if (!this.refImages.some((r) => r.data_url === data_url)) {
            this.refImages.push({ data_url });
          }
        } catch (_) {
          /* ignore */
        }
      }
      if (this._isOpen && this._openSeq === readSeq && this._scopeKey === readScope) {
        this._renderRefThumbs();
      }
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
        if (!this._painting) return;
        this._painting = false;
        this._hasStroke = this._hasEffectiveMaskPixels();
      };
      overlay.addEventListener("pointerup", stopPaint);
      overlay.addEventListener("pointercancel", stopPaint);
    }

    this._el("btn-art-studio-generate")?.addEventListener("click", () => this._submitGenerate());
    this._el("btn-art-studio-mask-submit")?.addEventListener("click", () => this._submitMaskEdit());
  }
}

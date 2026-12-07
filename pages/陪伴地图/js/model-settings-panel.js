/**
 * 陪伴地图 v2.6 · 「🧠 模型配置」面板 + 常驻城市智能联想地理编码 (ModelSettingsPanel)
 * ----------------------------------------------------------------------------
 * - 对接 `GET /api/providers`（零密钥暴露）：实时拉取 AstrBot 文本/多模态模型列表、
 *   已检测生图后端、6 款 NAI Curated/Full 模型、陪伴插件原生生图通道及任务路由。
 * - 左侧「场景生图后端偏好」切换时，右侧模型控件实时响应式切换：
 *   - `nai_image`: 展示全部 6 款 NAI Curated / Full 模型覆盖与当前插件默认模型
 *   - `private_companion`: 检测陪伴原生生图通道（走 NAI 时展示状态+6款覆盖；其他后端时展示实际路由）
 *   - `openai_compatible`: 切换为「独立生图接口模型」输入并与独立接口卡片双向同步
 *   - `auto`: 展示当前自动路由链徽标与对应生图模型控件
 * - 「你所在的城市」使用 `mode="city"` 城市级地理编码，彻底过滤异地餐馆/街道 POI 噪音。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export const DEFAULT_NAI_MODEL_OPTIONS = Object.freeze([
  { id: "", label: "跟随 NAI 插件设置", curated: false, version: "auto" },
  { id: "nai-diffusion-5-curated", label: "NovelAI V5 Curated · 清爽日常推荐", curated: true, version: "v5" },
  { id: "nai-diffusion-5-full", label: "NovelAI V5 Full · 全量精细", curated: false, version: "v5" },
  { id: "nai-diffusion-4-5-curated", label: "NovelAI V4.5 Curated · 清爽日常", curated: true, version: "v4.5" },
  { id: "nai-diffusion-4-5-full", label: "NovelAI V4.5 Full · 全量精细", curated: false, version: "v4.5" },
  { id: "nai-diffusion-4-curated", label: "NovelAI V4 Curated · 清爽经典", curated: true, version: "v4" },
  { id: "nai-diffusion-4-full", label: "NovelAI V4 Full · 全量经典", curated: false, version: "v4" },
]);

const BACKEND_LABELS_ZH = Object.freeze({
  private_companion: "陪伴插件原生生图",
  nai_image: "NAI 绘图插件",
  openai_compatible: "独立 OpenAI 兼容接口",
});

const NON_CITY_POI_KINDS = new Set([
  "restaurant",
  "fast_food",
  "cafe",
  "bar",
  "pub",
  "shop",
  "supermarket",
  "mall",
  "hotel",
  "amenity",
  "street",
  "road",
  "residential",
  "highway",
  "building",
  "house",
  "bus_stop",
  "station",
  "parking",
]);

/**
 * 常用通用城市速查表（无网/极速兜底联想，100% 通用中立城市）
 */
export const QUICK_CITY_PRESETS = Object.freeze([
  { name: "上海", region: "中国 · 上海", lat: 31.2304, lng: 121.4737, timezone: "Asia/Shanghai" },
  { name: "北京", region: "中国 · 北京", lat: 39.9042, lng: 116.4074, timezone: "Asia/Shanghai" },
  { name: "杭州", region: "中国 · 浙江", lat: 30.2741, lng: 120.1551, timezone: "Asia/Shanghai" },
  { name: "深圳", region: "中国 · 广东", lat: 22.5431, lng: 114.0579, timezone: "Asia/Shanghai" },
  { name: "广州", region: "中国 · 广东", lat: 23.1291, lng: 113.2644, timezone: "Asia/Shanghai" },
  { name: "成都", region: "中国 · 四川", lat: 30.5728, lng: 104.0668, timezone: "Asia/Shanghai" },
  { name: "重庆", region: "中国 · 重庆", lat: 29.563, lng: 106.5516, timezone: "Asia/Shanghai" },
  { name: "南京", region: "中国 · 江苏", lat: 32.0603, lng: 118.7969, timezone: "Asia/Shanghai" },
  { name: "武汉", region: "中国 · 湖北", lat: 30.5928, lng: 114.3055, timezone: "Asia/Shanghai" },
  { name: "苏州", region: "中国 · 江苏", lat: 31.2989, lng: 120.5853, timezone: "Asia/Shanghai" },
  { name: "天津", region: "中国 · 天津", lat: 39.0842, lng: 117.2009, timezone: "Asia/Shanghai" },
  { name: "青岛", region: "中国 · 山东", lat: 36.0671, lng: 120.3826, timezone: "Asia/Shanghai" },
  { name: "长沙", region: "中国 · 湖南", lat: 28.2282, lng: 112.9388, timezone: "Asia/Shanghai" },
  { name: "厦门", region: "中国 · 福建", lat: 24.4798, lng: 118.0894, timezone: "Asia/Shanghai" },
  { name: "哈尔滨", region: "中国 · 黑龙江", lat: 45.8038, lng: 126.5349, timezone: "Asia/Shanghai" },
  { name: "拉萨", region: "中国 · 西藏", lat: 29.6525, lng: 91.1721, timezone: "Asia/Shanghai" },
  { name: "昆明", region: "中国 · 云南", lat: 25.0389, lng: 102.7183, timezone: "Asia/Shanghai" },
  { name: "大连", region: "中国 · 辽宁", lat: 38.914, lng: 121.6147, timezone: "Asia/Shanghai" },
  { name: "宁波", region: "中国 · 浙江", lat: 29.8683, lng: 121.544, timezone: "Asia/Shanghai" },
  { name: "郑州", region: "中国 · 河南", lat: 34.7466, lng: 113.6253, timezone: "Asia/Shanghai" },
  { name: "济南", region: "中国 · 山东", lat: 36.6512, lng: 117.1201, timezone: "Asia/Shanghai" },
  { name: "沈阳", region: "中国 · 辽宁", lat: 41.8057, lng: 123.4315, timezone: "Asia/Shanghai" },
  { name: "福州", region: "中国 · 福建", lat: 26.0745, lng: 119.2965, timezone: "Asia/Shanghai" },
  { name: "合肥", region: "中国 · 安徽", lat: 31.8206, lng: 117.2272, timezone: "Asia/Shanghai" },
  { name: "贵阳", region: "中国 · 贵州", lat: 26.647, lng: 106.6302, timezone: "Asia/Shanghai" },
  { name: "南宁", region: "中国 · 广西", lat: 22.817, lng: 108.3665, timezone: "Asia/Shanghai" },
  { name: "乌鲁木齐", region: "中国 · 新疆", lat: 43.8256, lng: 87.6168, timezone: "Asia/Shanghai" },
  { name: "香港", region: "中国 · 香港", lat: 22.3193, lng: 114.1694, timezone: "Asia/Hong_Kong" },
  { name: "台北", region: "中国 · 台湾", lat: 25.033, lng: 121.5654, timezone: "Asia/Taipei" },
  { name: "东京", region: "日本 · 关东", lat: 35.6762, lng: 139.6503, timezone: "Asia/Tokyo" },
  { name: "京都", region: "日本 · 关西", lat: 35.0116, lng: 135.7681, timezone: "Asia/Tokyo" },
  { name: "大阪", region: "日本 · 关西", lat: 34.6937, lng: 135.5023, timezone: "Asia/Tokyo" },
  { name: "首尔", region: "韩国", lat: 37.5665, lng: 126.978, timezone: "Asia/Seoul" },
  { name: "新加坡", region: "新加坡", lat: 1.3521, lng: 103.8198, timezone: "Asia/Singapore" },
  { name: "伦敦", region: "英国", lat: 51.5074, lng: -0.1278, timezone: "Europe/London" },
  { name: "巴黎", region: "法国", lat: 48.8566, lng: 2.3522, timezone: "Europe/Paris" },
  { name: "苏黎世", region: "瑞士", lat: 47.3769, lng: 8.5417, timezone: "Europe/Zurich" },
  { name: "纽约", region: "美国 · 纽约", lat: 40.7128, lng: -74.006, timezone: "America/New_York" },
  { name: "旧金山", region: "美国 · 加州", lat: 37.7749, lng: -122.4194, timezone: "America/Los_Angeles" },
  { name: "温哥华", region: "加拿大", lat: 49.2827, lng: -123.1207, timezone: "America/Vancouver" },
  { name: "悉尼", region: "澳大利亚", lat: -33.8688, lng: 151.2093, timezone: "Australia/Sydney" },
]);

/**
 * 纯函数：根据经纬度与城市名粗略推断标准 IANA 时区。
 */
export function inferTimezoneFromCoords(lat, lng, cityName = "") {
  const clean = String(cityName || "").trim().toLowerCase();
  if (/东京|京都|大阪|札幌|福冈|tokyo|kyoto|osaka/.test(clean)) return "Asia/Tokyo";
  if (/首尔|釜山|seoul/.test(clean)) return "Asia/Seoul";
  if (/新加坡|singapore/.test(clean)) return "Asia/Singapore";
  if (/香港|hong\s*kong/.test(clean)) return "Asia/Hong_Kong";
  if (/台北|高雄|taipei/.test(clean)) return "Asia/Taipei";
  if (/伦敦|london/.test(clean)) return "Europe/London";
  if (/苏黎世|zurich/.test(clean)) return "Europe/Zurich";
  if (/巴黎|柏林|阿姆斯特丹|马德里|罗马|paris|berlin|rome/.test(clean)) return "Europe/Paris";
  if (/纽约|波士顿|多伦多|new\s*york|boston|toronto/.test(clean)) return "America/New_York";
  if (/温哥华|vancouver/.test(clean)) return "America/Vancouver";
  if (/洛杉矶|旧金山|西雅图|los\s*angeles|san\s*francisco|seattle/.test(clean)) return "America/Los_Angeles";
  if (/悉尼|墨尔本|sydney|melbourne/.test(clean)) return "Australia/Sydney";

  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return "Asia/Shanghai";
  if (lat >= 18 && lat <= 54 && lng >= 73 && lng <= 136) return "Asia/Shanghai";
  const offset = Math.round(lng / 15);
  if (offset === 9) return "Asia/Tokyo";
  if (offset === 8) return "Asia/Shanghai";
  if (offset === 0) return "Europe/London";
  if (offset === 1) return "Europe/Paris";
  if (offset === -5) return "America/New_York";
  if (offset === -8) return "America/Los_Angeles";
  if (offset === 10) return "Australia/Sydney";
  const sign = offset >= 0 ? "-" : "+";
  return `Etc/GMT${sign}${Math.abs(offset)}`;
}

/**
 * 纯函数：构建 `<select>` 的文本模型选项列表（始终保留当前已保存值防止丢失）。
 */
export function buildProviderOptionList(providers = [], defaultLabel = "跟随 AstrBot 默认模型", currentVal = "") {
  const list = [{ value: "", label: defaultLabel }];
  const seen = new Set([""]);
  for (const p of Array.isArray(providers) ? providers : []) {
    const id = String(p?.id || "").trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const suffix = p.is_default ? "（默认）" : "";
    list.push({
      value: id,
      label: `${p.label || id}${suffix}`,
    });
  }
  const cur = String(currentVal || "").trim();
  if (cur && !seen.has(cur)) {
    list.push({ value: cur, label: `${cur}（已配置）` });
  }
  return list;
}

/**
 * 纯函数：根据左侧「场景生图后端偏好」实时推导右侧模型控件形态与提示文案。
 */
export function resolveImageModelControlState(backendPref = "auto", catalog = {}, config = {}) {
  const pref = ["auto", "private_companion", "nai_image", "openai_compatible"].includes(backendPref)
    ? backendPref
    : "auto";
  const cat = catalog && typeof catalog === "object" ? catalog : {};
  const cfg = config && typeof config === "object" ? config : {};
  const backends = Array.isArray(cat.image_backends) ? cat.image_backends : [];
  const availIds = backends.map((b) => String(b?.id || "")).filter(Boolean);
  const naiDefault = String(cat.nai_default_model || cat.nai_plugin_model || "").trim();
  const compBackend = String(cat.companion_image_backend || "").trim().toLowerCase();
  const compModel = String(cat.companion_image_model || (compBackend === "nai" ? naiDefault : "")).trim();
  const customModel = String(cfg.custom_image_model || cat.custom_image_model || "").trim();
  const hasCompanion = availIds.includes("private_companion");
  const compUsesNai = compBackend === "nai" || (hasCompanion && !compBackend && Boolean(naiDefault) && availIds.includes("nai_image"));

  if (pref === "nai_image") {
    return {
      pref,
      resolvedBackend: "nai_image",
      controlType: "nai_select",
      label: "NAI 绘图模型（可选覆盖）",
      followDefaultLabel: naiDefault ? `跟随 NAI 插件设置 · 当前：${naiDefault}` : "跟随 NAI 插件设置",
      showNaiSelect: true,
      showCustomInput: false,
      statusText: naiDefault ? `🎨 NAI 插件当前默认模型：${naiDefault}` : "",
      routeSummary: naiDefault ? `当前使用 NAI 绘图插件（默认：${naiDefault}）` : "当前使用 NAI 绘图插件",
    };
  }

  if (pref === "openai_compatible") {
    return {
      pref,
      resolvedBackend: "openai_compatible",
      controlType: "custom_input",
      label: "独立生图接口模型",
      followDefaultLabel: "",
      showNaiSelect: false,
      showCustomInput: true,
      statusText: "已与下方「独立生图接口」模型名称同步，无需选择 NAI 模型。",
      routeSummary: customModel ? `当前使用独立生图接口（模型：${customModel}）` : "当前使用独立 OpenAI 兼容生图接口",
    };
  }

  if (pref === "private_companion") {
    if (compUsesNai) {
      return {
        pref,
        resolvedBackend: "private_companion",
        controlType: "nai_select",
        label: "陪伴原生生图路由",
        followDefaultLabel: compModel
          ? `跟随陪伴默认（NAI · ${compModel}）`
          : "跟随陪伴默认（NAI 通道）",
        showNaiSelect: true,
        showCustomInput: false,
        statusText: `🔗 陪伴插件当前走 NAI 通道${compModel ? `（${compModel}）` : ""}，可按需覆盖模型版本。`,
        routeSummary: `陪伴插件原生生图 → NAI 通道${compModel ? `（${compModel}）` : ""}`,
      };
    }
    const detail = compBackend
      ? `陪伴插件当前生图通道：${compBackend}${compModel ? ` · ${compModel}` : ""}`
      : hasCompanion
      ? "已连接陪伴原生生图通道（模型由陪伴插件内部路由自动托管）"
      : "未检测到陪伴原生生图通道，建议切回「自动选择」以自动回退";
    return {
      pref,
      resolvedBackend: "private_companion",
      controlType: "readonly_status",
      label: "陪伴原生生图路由",
      followDefaultLabel: "",
      showNaiSelect: false,
      showCustomInput: false,
      statusText: detail,
      routeSummary: detail,
    };
  }

  // auto mode: inspect live resolved chain
  const resolved =
    String(cat.active_resolved_backend || "").trim() ||
    availIds[0] ||
    (naiDefault ? "nai_image" : customModel ? "openai_compatible" : "");
  const resolvedZh = BACKEND_LABELS_ZH[resolved] || "未检测到生图后端";

  if (resolved === "openai_compatible") {
    return {
      pref: "auto",
      resolvedBackend: "openai_compatible",
      controlType: "custom_input",
      label: "独立生图接口模型（当前自动命中）",
      followDefaultLabel: "",
      showNaiSelect: false,
      showCustomInput: true,
      statusText: `当前自动路由：${resolvedZh}${customModel ? ` · ${customModel}` : ""}`,
      routeSummary: `当前自动路由：${resolvedZh}${customModel ? ` · ${customModel}` : ""}`,
    };
  }

  if (resolved === "private_companion" && !compUsesNai) {
    const modelTxt = compModel || (compBackend ? `${compBackend} 默认` : "由陪伴插件托管");
    return {
      pref: "auto",
      resolvedBackend: "private_companion",
      controlType: "readonly_status",
      label: "当前自动生图路由",
      followDefaultLabel: "",
      showNaiSelect: false,
      showCustomInput: false,
      statusText: `当前自动路由：${resolvedZh}（${modelTxt}）`,
      routeSummary: `当前自动路由：${resolvedZh}（${modelTxt}）`,
    };
  }

  const activeNai = compUsesNai && resolved === "private_companion" ? compModel || naiDefault : naiDefault;
  const chainDesc =
    resolved === "private_companion" && compUsesNai
      ? `陪伴原生（NAI 通道）${activeNai ? ` · ${activeNai}` : ""}`
      : `${resolvedZh}${activeNai ? ` · ${activeNai}` : ""}`;
  return {
    pref: "auto",
    resolvedBackend: resolved || "nai_image",
    controlType: "nai_select",
    label: "NAI 绘图模型（可选覆盖）",
    followDefaultLabel: activeNai ? `跟随 NAI 插件设置 · 当前：${activeNai}` : "跟随 NAI 插件设置",
    showNaiSelect: true,
    showCustomInput: false,
    statusText: `当前自动路由：${chainDesc}`,
    routeSummary: `当前自动路由：${chainDesc}`,
  };
}

export function estimateGeodesicDestination(origin, target, worldMode = "real") {
  const oLat = Number(origin?.lat);
  const oLng = Number(origin?.lng);
  const tLat = Number(target?.lat);
  const tLng = Number(target?.lng);
  let rawKm = 1.2;
  if (Number.isFinite(oLat) && Number.isFinite(oLng) && Number.isFinite(tLat) && Number.isFinite(tLng) && (oLat || oLng || tLat || tLng)) {
    const rad = Math.PI / 180;
    const dLat = (tLat - oLat) * rad;
    const dLng = (tLng - oLng) * rad;
    const a =
      Math.sin(dLat / 2) ** 2 +
      Math.cos(oLat * rad) * Math.cos(tLat * rad) * Math.sin(dLng / 2) ** 2;
    rawKm = 6371.0 * 2 * Math.asin(Math.min(1, Math.sqrt(Math.max(0, a))));
  } else {
    const dx = Number(target?.canvas_x ?? 0.5) - Number(origin?.canvas_x ?? 0.5);
    const dy = Number(target?.canvas_y ?? 0.5) - Number(origin?.canvas_y ?? 0.5);
    rawKm = Math.max(0.5, Math.hypot(dx, dy) * 8.0);
  }
  let mode = "walk";
  let label = "步行";
  let durationMin = 10;
  if (worldMode === "custom") {
    mode = rawKm < 8 ? "walk" : "custom";
    label = rawKm < 8 ? "步行" : "漫游";
    durationMin = Math.max(3, Math.round((rawKm * 1.15) / (rawKm < 8 ? 4.8 : 14) * 60 + 2));
  } else if (rawKm >= 450) {
    mode = "flight";
    label = "直飞航班";
    durationMin = Math.round((rawKm / 850) * 60 + 90);
  } else if (rawKm >= 55) {
    mode = "rail";
    label = "城际铁路";
    durationMin = Math.round(((rawKm * 1.22) / 140) * 60 + 12);
  } else if (rawKm >= 6.5) {
    mode = "subway";
    label = "地铁";
    durationMin = Math.round(((rawKm * 1.2) / 32) * 60 + 5);
  } else if (rawKm >= 1.6) {
    mode = "tram";
    label = "有轨电车";
    durationMin = Math.round(((rawKm * 1.28) / 18) * 60 + 4);
  } else {
    mode = "walk";
    label = "步行";
    durationMin = Math.max(2, Math.round(((rawKm * 1.25) / 4.8) * 60 + 1));
  }
  return { place: target, mode, label, duration_min: durationMin, distance_km: Number(rawKm.toFixed(1)) };
}

export class ModelSettingsPanel {
  constructor(app) {
    this.app = app;
    this.catalog = null;
    this._loading = false;
    this._cityTimer = null;
    this._cityReqId = 0;
    this._bound = false;
    this._listeners = new Set();
  }

  onCatalogChange(fn) {
    if (typeof fn === "function") this._listeners.add(fn);
    return () => this._listeners.delete(fn);
  }

  _emitCatalog() {
    for (const fn of this._listeners) {
      try {
        fn(this.catalog);
      } catch (_) {
        /* ignore */
      }
    }
  }

  bindEvents() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    document.getElementById("btn-refresh-providers")?.addEventListener("click", () => {
      this.refreshProviders({ toastOnDone: true });
    });

    const imgPrefEl = document.getElementById("settings-image-backend-pref");
    imgPrefEl?.addEventListener("change", () => {
      this.syncImageModelControl(imgPrefEl.value);
    });

    const inlineCustomEl = document.getElementById("settings-image-model-custom-inline");
    const mainCustomEl = document.getElementById("settings-custom-image-model");
    inlineCustomEl?.addEventListener("input", () => {
      if (mainCustomEl && mainCustomEl.value !== inlineCustomEl.value) {
        mainCustomEl.value = inlineCustomEl.value;
      }
    });
    mainCustomEl?.addEventListener("input", () => {
      if (inlineCustomEl && inlineCustomEl.value !== mainCustomEl.value) {
        inlineCustomEl.value = mainCustomEl.value;
      }
    });

    this._bindCityAutocomplete();
  }

  async refreshProviders({ toastOnDone = false } = {}) {
    if (this._loading) return this.catalog;
    this._loading = true;
    const btn = document.getElementById("btn-refresh-providers");
    if (btn) btn.disabled = true;
    try {
      const res = await apiClient.getProviders();
      if (res && typeof res === "object") {
        this.catalog = res;
        store.set({ providerCatalog: res }, "providers_loaded");
        const modalOpen = Boolean(document.getElementById("modal-settings")?.classList.contains("is-open"));
        this.syncFromState(store.state, { preserveDirty: modalOpen });
        this._emitCatalog();
        if (toastOnDone) {
          const n = (res.text_providers || []).length;
          this.app?.ui?.toast?.(`已刷新可用模型列表（检测到 ${n} 个文本/多模态模型）`);
        }
      }
      return this.catalog;
    } catch (err) {
      if (toastOnDone) {
        this.app?.ui?.toast?.(err?.message || "拉取模型列表失败", "warn");
      }
      return this.catalog;
    } finally {
      this._loading = false;
      if (btn) btn.disabled = false;
    }
  }

  syncImageModelControl(prefOverride = null, state = store.state) {
    if (typeof document === "undefined") return null;
    const cfg = state?.config || {};
    const cat = this.catalog || state?.providerCatalog || {};
    const prefEl = document.getElementById("settings-image-backend-pref");
    const pref = String(prefOverride ?? prefEl?.value ?? cfg.image_backend_preference ?? "auto").trim() || "auto";
    const mainCustomEl = document.getElementById("settings-custom-image-model");
    const customModelVal = mainCustomEl ? mainCustomEl.value.trim() : String(cfg.custom_image_model || "").trim();

    const ctrl = resolveImageModelControlState(pref, cat, { ...cfg, custom_image_model: customModelVal });

    const labelEl = document.getElementById("settings-image-model-label");
    const naiSel = document.getElementById("settings-nai-model-override");
    const inlineCustom = document.getElementById("settings-image-model-custom-inline");
    const statusEl = document.getElementById("settings-image-model-status");

    if (labelEl) {
      labelEl.textContent = ctrl.label;
      labelEl.setAttribute(
        "for",
        ctrl.showCustomInput ? "settings-image-model-custom-inline" : "settings-nai-model-override"
      );
    }

    if (naiSel) {
      const prevDomVal = naiSel.value;
      const curNai = String(
        prefOverride !== null ? prevDomVal : prevDomVal || cfg.nai_model_override || ""
      ).trim();
      const opts =
        Array.isArray(cat.nai_model_options) && cat.nai_model_options.length
          ? cat.nai_model_options
          : DEFAULT_NAI_MODEL_OPTIONS;
      naiSel.innerHTML = opts
        .map((m) => {
          const lbl = m.id === "" ? ctrl.followDefaultLabel || m.label : m.label;
          return `<option value="${esc(m.id)}">${esc(lbl)}</option>`;
        })
        .join("");
      if (curNai && ![...naiSel.options].some((o) => o.value === curNai)) {
        const extra = document.createElement("option");
        extra.value = curNai;
        extra.textContent = `${curNai}（已配置）`;
        naiSel.appendChild(extra);
      }
      naiSel.value = curNai;
      naiSel.hidden = !ctrl.showNaiSelect;
    }

    if (inlineCustom) {
      inlineCustom.hidden = !ctrl.showCustomInput;
      if (ctrl.showCustomInput && document.activeElement !== inlineCustom) {
        inlineCustom.value = customModelVal;
      }
    }

    if (statusEl) {
      statusEl.textContent = ctrl.statusText || "";
      statusEl.hidden = !ctrl.statusText;
    }

    return ctrl;
  }

  syncFromState(state = store.state, { preserveDirty = false } = {}) {
    if (typeof document === "undefined") return;
    const cfg = state?.config || {};
    const cat = this.catalog || state?.providerCatalog || {};
    const textProviders = Array.isArray(cat.text_providers) ? cat.text_providers : [];
    const route = cat.companion_task_route || {};
    const routeHint = route.provider
      ? `跟随默认 / 陪伴路由（${route.provider}）`
      : "跟随默认 / 任务路由";

    const curVal = (id, fallback) => {
      if (!preserveDirty) return fallback;
      const el = document.getElementById(id);
      return el ? el.value : fallback;
    };

    const scenePromptVal = curVal("settings-llm-scene-prompt", cfg.llm_provider_scene_prompt || "");
    const worldGenVal = curVal("settings-llm-world-gen", cfg.llm_provider_world_gen || "");
    const visionVal = curVal("settings-vision-map-analyze", cfg.vision_provider_map_analyze || "");

    this._fillSelect(
      "settings-llm-scene-prompt",
      buildProviderOptionList(textProviders, routeHint, scenePromptVal),
      scenePromptVal
    );
    this._fillSelect(
      "settings-llm-world-gen",
      buildProviderOptionList(textProviders, "跟随 AstrBot 默认对话模型", worldGenVal),
      worldGenVal
    );
    this._fillSelect(
      "settings-vision-map-analyze",
      buildProviderOptionList(textProviders, "跟随 AstrBot 默认模型", visionVal),
      visionVal
    );

    const imgPrefEl = document.getElementById("settings-image-backend-pref");
    if (imgPrefEl && !preserveDirty) {
      imgPrefEl.value = cfg.image_backend_preference || "auto";
    }
    const naiSel = document.getElementById("settings-nai-model-override");
    if (naiSel && !preserveDirty) {
      naiSel.value = String(cfg.nai_model_override || "").trim();
    }
    const vrEl = document.getElementById("settings-enable-art-vision-review");
    if (vrEl && !preserveDirty) {
      vrEl.checked = cfg.enable_art_vision_review !== false;
    }
    const routeEl = document.getElementById("settings-enable-online-routing");
    if (routeEl && !preserveDirty) {
      routeEl.checked = cfg.enable_online_routing !== false;
    }
    const ctrl = this.syncImageModelControl(preserveDirty ? imgPrefEl?.value ?? null : cfg.image_backend_preference || "auto", state);

    const badge = document.getElementById("settings-model-config-badge");
    if (badge) {
      const nText = textProviders.length;
      const nImg = (cat.image_backends || []).length;
      badge.textContent = nText || nImg ? `${nText} 对话 · ${nImg} 生图后端` : "自动跟随默认";
      badge.className = `mc-badge ${nText || nImg ? "mc-badge-ok" : ""}`;
    }

    const routeNote = document.getElementById("settings-model-route-note");
    if (routeNote) {
      if (route.connected && route.provider) {
        routeNote.textContent = `🔗 已检测到陪伴插件任务模型路由 (image.prompt_authoring)：${route.provider}${route.fallback ? `（备选：${route.fallback}）` : ""}；${ctrl?.routeSummary || "留空将自动遵循该路由"}。`;
      } else if (ctrl?.routeSummary) {
        routeNote.textContent = `🎨 ${ctrl.routeSummary}；留空项将自动遵循默认设置，无需重复填写密钥。`;
      } else {
        routeNote.textContent = "留空项将自动遵循陪伴插件任务路由与 AstrBot 默认模型；无需重复填写 API Key。";
      }
    }
  }

  _fillSelect(id, options, value) {
    const el = document.getElementById(id);
    if (!el) return;
    el.innerHTML = options.map((o) => `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join("");
    el.value = value || "";
  }

  collectSettingsPatch() {
    if (typeof document === "undefined") return {};
    const val = (id, fallback = "") => document.getElementById(id)?.value?.trim?.() ?? fallback;
    const pref = val("settings-image-backend-pref", "auto") || "auto";
    const inlineCustomEl = document.getElementById("settings-image-model-custom-inline");
    const customModel =
      inlineCustomEl && !inlineCustomEl.hidden
        ? inlineCustomEl.value.trim()
        : val("settings-custom-image-model", "");
    const vrEl = document.getElementById("settings-enable-art-vision-review");
    const routeEl = document.getElementById("settings-enable-online-routing");
    return {
      llm_provider_scene_prompt: val("settings-llm-scene-prompt", ""),
      llm_provider_world_gen: val("settings-llm-world-gen", ""),
      vision_provider_map_analyze: val("settings-vision-map-analyze", ""),
      image_backend_preference: pref,
      nai_model_override: val("settings-nai-model-override", ""),
      custom_image_model: customModel,
      ...(vrEl ? { enable_art_vision_review: Boolean(vrEl.checked) } : {}),
      ...(routeEl ? { enable_online_routing: Boolean(routeEl.checked) } : {}),
    };
  }

  // ==================== 我的常驻城市实时联想地理编码 ====================
  _bindCityAutocomplete() {
    const input = document.getElementById("settings-home-city");
    const listEl = document.getElementById("settings-home-city-suggestions");
    if (!input || !listEl) return;

    const closeList = () => {
      listEl.hidden = true;
      listEl.innerHTML = "";
    };

    const applyCityChoice = (item) => {
      if (!item) return;
      const cleanName = String(item.name || item.city || "").trim();
      input.value = cleanName;
      const latEl = document.getElementById("settings-home-lat");
      const lngEl = document.getElementById("settings-home-lng");
      const tzEl = document.getElementById("settings-home-tz");
      if (latEl && Number.isFinite(Number(item.lat))) latEl.value = Number(item.lat).toFixed(4);
      if (lngEl && Number.isFinite(Number(item.lng))) lngEl.value = Number(item.lng).toFixed(4);
      if (tzEl) {
        tzEl.value = item.timezone || inferTimezoneFromCoords(Number(item.lat), Number(item.lng), cleanName);
      }
      closeList();
      this.app?.ui?.toast?.(`已自动填充「${cleanName}」的经纬度与时区`);
    };

    const renderSuggestions = (items) => {
      if (!items.length) {
        closeList();
        return;
      }
      listEl.innerHTML = items
        .slice(0, 7)
        .map(
          (it, idx) => `
          <button type="button" class="mc-city-suggest-item" data-city-idx="${idx}">
            <span class="mc-city-suggest-name">📍 ${esc(it.name || it.city)}</span>
            <span class="mc-city-suggest-meta">${esc(it.region || it.subtitle || "")} · ${Number(it.lat).toFixed(2)}, ${Number(it.lng).toFixed(2)}</span>
          </button>
        `
        )
        .join("");
      listEl.hidden = false;
      listEl.querySelectorAll("[data-city-idx]").forEach((btn) => {
        btn.addEventListener("pointerdown", (ev) => {
          ev.preventDefault();
          const chosen = items[Number(btn.getAttribute("data-city-idx"))];
          applyCityChoice(chosen);
        });
      });
    };

    const queryCities = async (q) => {
      const clean = String(q || "").trim();
      if (!clean) {
        renderSuggestions(QUICK_CITY_PRESETS.slice(0, 8));
        return;
      }
      const normQ = clean.replace(/市$/, "").toLowerCase();
      const presetHits = QUICK_CITY_PRESETS.filter((c) => {
        const cn = c.name.toLowerCase();
        const cr = c.region.toLowerCase();
        return cn.includes(normQ) || normQ.includes(cn) || cr.includes(normQ);
      });
      if (presetHits.length) {
        renderSuggestions(presetHits);
      }
      const reqId = ++this._cityReqId;
      try {
        const res = await apiClient.searchPoi({ q: clean, mode: "city" });
        if (reqId !== this._cityReqId) return;
        const remote = (res?.results || [])
          .filter((r) => {
            if (!r || !Number.isFinite(Number(r.lat)) || !Number.isFinite(Number(r.lng))) return false;
            const kind = String(r.kind || "").trim().toLowerCase();
            if (kind && NON_CITY_POI_KINDS.has(kind)) return false;
            const candidateName = String(r.name || r.city || "").trim().toLowerCase();
            if (!candidateName) return false;
            const normCand = candidateName.replace(/市$/, "");
            return normCand.includes(normQ) || normQ.includes(normCand) || String(r.region || "").toLowerCase().includes(normQ);
          })
          .map((r) => {
            const label = String(r.name || r.city || "").trim();
            return {
              name: label,
              city: String(r.city || label).trim(),
              region: r.region || r.subtitle || "",
              lat: Number(r.lat),
              lng: Number(r.lng),
              timezone: r.timezone || inferTimezoneFromCoords(Number(r.lat), Number(r.lng), label),
            };
          });
        const merged = [];
        const seen = new Set();
        for (const cand of [...presetHits, ...remote]) {
          const normKey = String(cand.name || "").replace(/市$/, "").trim().toLowerCase();
          const key = `${normKey}|${cand.lat.toFixed(1)}|${cand.lng.toFixed(1)}`;
          if (!cand.name || seen.has(key)) continue;
          seen.add(key);
          merged.push(cand);
        }
        renderSuggestions(merged);
      } catch (_) {
        if (reqId === this._cityReqId && !presetHits.length) closeList();
      }
    };

    input.addEventListener("focus", () => {
      queryCities(input.value);
    });
    input.addEventListener("input", () => {
      clearTimeout(this._cityTimer);
      this._cityTimer = setTimeout(() => queryCities(input.value), 240);
    });
    input.addEventListener("blur", () => {
      setTimeout(closeList, 160);
    });
  }
}

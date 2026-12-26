/**
 * 陪伴地图 v2.6 · 「🧠 模型配置」面板 + 常驻城市智能联想地理编码 (ModelSettingsPanel)
 * ----------------------------------------------------------------------------
 * - 对接 `GET /api/providers`（零密钥暴露）：实时拉取 AstrBot 文本/多模态模型列表、
 *   已检测的生图通道及任务路由。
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

const BACKEND_LABELS_ZH = Object.freeze({
  private_companion: "陪伴插件原生生图",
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
    list.push({ value: cur, label: `${cur}（原配置，当前未检测到）` });
  }
  return list;
}

/**
 * 纯函数：构建「陪伴生图路线偏好」`<select>` 选项列表（留空=跟随陪伴主插件全局生图队列）。
 */
export function buildCompanionImageRouteOptions(
  routes = [],
  defaultRoute = "",
  currentVal = "",
  defaultPrefix = "跟随陪伴主插件全局生图队列",
) {
  const safeRoutes = Array.isArray(routes) ? routes : [];
  const defId = String(defaultRoute || "").trim();
  const defMatch = safeRoutes.find((r) => String(r?.route_id || "").trim() === defId);
  const defLabel = defMatch?.label
    ? `${defaultPrefix}（当前默认：${defMatch.label}）`
    : `${defaultPrefix}（默认）`;
  const list = [{ value: "", label: defLabel }];
  const seen = new Set([""]);
  for (const r of safeRoutes) {
    const rid = String(r?.route_id || "").trim();
    if (!rid || seen.has(rid)) continue;
    seen.add(rid);
    const lbl = String(r?.label || rid).trim();
    const tag = r?.prompt_mode === "tags" ? "标签模式" : r?.supports_edit ? "在线编图 · 附参考图" : "自然语言";
    list.push({ value: rid, label: `${lbl}（${tag}）` });
  }
  const cur = String(currentVal || "").trim();
  if (cur && !seen.has(cur)) {
    list.push({ value: cur, label: `${cur}（已保存路线，当前未上报）` });
  }
  return list;
}

/**
 * 纯函数：推导当前生效的「陪伴生图路线」状态胶囊与显隐策略（独立模式平滑隐藏/解释）。
 */
export function describeActiveCompanionRoute(routeVal = "", catalog = {}, backendPref = "auto") {
  const cat = catalog && typeof catalog === "object" ? catalog : {};
  const pref = String(backendPref || "auto").trim().toLowerCase() || "auto";
  const backends = Array.isArray(cat.image_backends) ? cat.image_backends : [];
  const hasCompanion = backends.some((b) => String(b?.id || "") === "private_companion");
  const routes = Array.isArray(cat.companion_image_routes) ? cat.companion_image_routes : [];
  const routesSupported = Boolean(cat.companion_image_routes_supported || routes.length > 0);
  const defaultRoute = String(cat.companion_image_default_route || "").trim();
  const selected = String(routeVal || "").trim();

  if (pref === "openai_compatible") {
    return {
      visible: false,
      selectEnabled: false,
      pillText: "",
      pillTone: "muted",
      hintText: "",
    };
  }
  if (!hasCompanion && !routesSupported) {
    return {
      visible: true,
      selectEnabled: false,
      pillText: "独立模式 · 仅联动生效",
      pillTone: "muted",
      hintText: "当前为独立运行模式（未连接陪伴主插件），安装并授权联动后可在此单独切换 NAI / 在线生图路线。",
    };
  }
  const effectiveId = selected || defaultRoute;
  const matched = routes.find((r) => String(r?.route_id || "").trim() === effectiveId);
  if (matched) {
    const modeNote = matched.prompt_mode === "tags"
      ? "Danbooru 标签模式"
      : matched.supports_edit
      ? "自动附带形象与今日穿搭参考图"
      : "自然语言模式";
    const prefix = selected ? "当前走：" : "跟随全局 · ";
    return {
      visible: true,
      selectEnabled: true,
      pillText: `${prefix}${matched.label || matched.route_id} · ${modeNote}`,
      pillTone: "ok",
      hintText: selected
        ? "已为陪伴地图单独锁定生图路线，不影响陪伴主插件日常聊天全局顺位。"
        : "留空默认跟随陪伴主插件全局生图队列；下拉可单独切换 NAI 或指定在线生图端点。",
    };
  }
  if (selected) {
    return {
      visible: true,
      selectEnabled: true,
      pillText: `已指定路线：${selected}`,
      pillTone: "accent",
      hintText: routesSupported
        ? "当前陪伴主插件未列出该路线，生图时会自动兼容回退至陪伴默认队列。"
        : "当前陪伴主插件版本暂不支持路线目录上报，保存后会在兼容版本生效、旧版本自动平滑回退。",
    };
  }
  return {
    visible: true,
    selectEnabled: routesSupported,
    pillText: routesSupported ? "跟随陪伴主插件全局生图队列" : "已连接陪伴生图 · 跟随主插件默认队列",
    pillTone: "ok",
    hintText: routesSupported
      ? "留空默认跟随陪伴主插件全局生图队列；下拉可单独切换 NAI 或指定在线生图端点。"
      : "当前陪伴主插件版本未暴露独立路线清单，将自动使用主插件默认生图队列。",
  };
}

/**
 * 纯函数：根据左侧「场景生图后端偏好」实时推导右侧模型控件形态与提示文案。
 */
export function resolveImageModelControlState(backendPref = "auto", catalog = {}, config = {}) {
  const pref = ["auto", "private_companion", "openai_compatible"].includes(backendPref)
    ? backendPref
    : "auto";
  const cat = catalog && typeof catalog === "object" ? catalog : {};
  const cfg = config && typeof config === "object" ? config : {};
  const backends = Array.isArray(cat.image_backends) ? cat.image_backends : [];
  const availIds = backends.map((b) => String(b?.id || "")).filter(Boolean);
  const compBackend = String(cat.companion_image_backend || "").trim().toLowerCase();
  const compModel = String(cat.companion_image_model || "").trim();
  const customModel = String(cfg.custom_image_model || cat.custom_image_model || "").trim();
  const hasCompanion = availIds.includes("private_companion");
  if (pref === "openai_compatible") {
    return {
      pref,
      resolvedBackend: "openai_compatible",
      controlType: "custom_input",
      label: "独立生图接口模型",
      followDefaultLabel: "",
      showCustomInput: true,
      statusText: "已与下方独立生图接口的模型名称同步。",
      routeSummary: customModel ? `当前使用独立生图接口（模型：${customModel}）` : "当前使用独立 OpenAI 兼容生图接口",
    };
  }

  if (pref === "private_companion") {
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
      showCustomInput: false,
      statusText: detail,
      routeSummary: detail,
    };
  }

  // auto mode: inspect live resolved chain
  const resolved = String(cat.active_resolved_backend || "").trim();
  const resolvedZh = BACKEND_LABELS_ZH[resolved] || "未检测到生图后端";

  if (resolved === "openai_compatible") {
    return {
      pref: "auto",
      resolvedBackend: "openai_compatible",
      controlType: "custom_input",
      label: "独立生图接口模型（当前自动命中）",
      followDefaultLabel: "",
      showCustomInput: true,
      statusText: `当前自动路由：${resolvedZh}${customModel ? ` · ${customModel}` : ""}`,
      routeSummary: `当前自动路由：${resolvedZh}${customModel ? ` · ${customModel}` : ""}`,
    };
  }

  if (resolved === "private_companion") {
    const modelTxt = compModel || (compBackend ? `${compBackend} 默认` : "由陪伴插件托管");
    return {
      pref: "auto",
      resolvedBackend: "private_companion",
      controlType: "readonly_status",
      label: "当前自动生图路由",
      followDefaultLabel: "",
      showCustomInput: false,
      statusText: `当前自动路由：${resolvedZh}（${modelTxt}）`,
      routeSummary: `当前自动路由：${resolvedZh}（${modelTxt}）`,
    };
  }

  return {
    pref,
    resolvedBackend: "",
    controlType: "status",
    label: "可用生图服务",
    showCustomInput: false,
    statusText: "暂无可用的生图服务。",
    routeSummary: "暂无可用的生图服务。",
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
      this.syncFromState(store.state, { preserveDirty: true });
    });

    const compRouteEl = document.getElementById("settings-companion-image-route");
    compRouteEl?.addEventListener("change", () => {
      this.syncCompanionImageRouteControl(null, store.state);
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
    const target = store.target;
    if (this._loading === target || target.scope !== "private") return this.catalog;
    this._loading = target;
    const btn = document.getElementById("btn-refresh-providers");
    if (btn) btn.disabled = true;
    try {
      const res = await apiClient.getProviders(target);
      if (target !== store.target) return null;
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
      if (this._loading === target) {
        this._loading = null;
        if (btn) btn.disabled = false;
      }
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
    const inlineCustom = document.getElementById("settings-image-model-custom-inline");
    const statusEl = document.getElementById("settings-image-model-status");

    if (labelEl) {
      labelEl.textContent = ctrl.label;
      labelEl.setAttribute("for", ctrl.showCustomInput ? "settings-image-model-custom-inline" : "settings-image-backend-pref");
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

    this.syncCompanionImageRouteControl(pref, state);
    return ctrl;
  }

  syncCompanionImageRouteControl(prefOverride = null, state = store.state) {
    if (typeof document === "undefined") return null;
    const cfg = state?.config || {};
    const cat = this.catalog || state?.providerCatalog || {};
    const prefEl = document.getElementById("settings-image-backend-pref");
    const pref = String(prefOverride ?? prefEl?.value ?? cfg.image_backend_preference ?? "auto").trim() || "auto";
    const wrapEl = document.getElementById("settings-companion-route-wrap");
    const selEl = document.getElementById("settings-companion-image-route");
    const pillEl = document.getElementById("settings-companion-route-pill");
    const hintEl = document.getElementById("settings-companion-route-hint");
    const routeVal = selEl ? selEl.value : String(cfg.companion_image_route || "").trim();
    const desc = describeActiveCompanionRoute(routeVal, cat, pref);
    if (wrapEl) wrapEl.hidden = !desc.visible;
    if (selEl) {
      const readOnlyLocked = selEl.dataset.scopeDisabled === "1";
      selEl.hidden = !desc.selectEnabled && !routeVal;
      selEl.disabled = readOnlyLocked || !desc.selectEnabled;
    }
    if (pillEl) {
      pillEl.textContent = desc.pillText || "";
      pillEl.hidden = !desc.pillText;
      pillEl.className = `mc-route-status-pill is-${desc.pillTone || "muted"}`;
    }
    if (hintEl && desc.hintText) {
      hintEl.textContent = desc.hintText;
    }
    return desc;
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
    const compRouteVal = curVal("settings-companion-image-route", cfg.companion_image_route || "");
    this._fillSelect(
      "settings-companion-image-route",
      buildCompanionImageRouteOptions(
        cat.companion_image_routes || [],
        cat.companion_image_default_route || "",
        compRouteVal,
      ),
      compRouteVal
    );
    const vrEl = document.getElementById("settings-enable-art-vision-review");
    if (vrEl && !preserveDirty) {
      vrEl.checked = cfg.enable_art_vision_review !== false;
    }
    const routeEl = document.getElementById("settings-enable-online-routing");
    if (routeEl && !preserveDirty) {
      routeEl.checked = cfg.enable_online_routing !== false;
    }
    const preference = preserveDirty ? imgPrefEl?.value ?? "auto" : cfg.image_backend_preference || "auto";
    const ctrl = this.syncImageModelControl(preference, state);

    const badge = document.getElementById("settings-model-config-badge");
    if (badge) {
      const nText = textProviders.length;
      const nImg = (cat.image_backends || []).length;
      badge.textContent = nText || nImg ? `${nText} 对话 · ${nImg} 生图后端` : "自动跟随默认";
      badge.className = `mc-badge ${nText || nImg ? "mc-badge-ok" : ""}`;
    }

    const routeNote = document.getElementById("settings-model-route-note");
    if (routeNote) {
      const saved = cfg.image_backend_preference || "auto";
      const pending = preference !== saved;
      const available = (cat.image_backends || []).some(item => item.id === preference);
      const text = preference === "auto"
        ? (ctrl.resolvedBackend && !pending ? ctrl.routeSummary : "自动选择，实际通道以服务确认为准。")
        : available ? "已检测到" + (BACKEND_LABELS_ZH[preference] || preference)
        : "当前未检测到所选通道，可保留原配置。";
      routeNote.textContent = (pending ? "待保存 · " : "已保存 · ") + text +
        (route.connected && route.provider ? " 文本模型跟随 " + route.provider + "。" : "");
      const detail = document.getElementById("settings-image-model-status");
      if (detail && (pending || !available)) {
        detail.textContent = routeNote.textContent;
        detail.hidden = false;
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
      companion_image_route: val("settings-companion-image-route", ""),
      custom_image_model: customModel,
      ...(vrEl ? { enable_art_vision_review: Boolean(vrEl.checked) } : {}),
      ...(routeEl ? { enable_online_routing: Boolean(routeEl.checked) } : {}),
    };
  }

  // ==================== 我的常驻城市实时联想地理编码 ====================
  cancelCitySearch() {
    this._cityReqId++;
    clearTimeout(this._cityTimer);
    this._cityTimer = null;
    this._cityReading = false;
    this._cityItems = [];
    this._cityActive = -1;
    const list = document.getElementById("settings-home-city-suggestions");
    if (list) { list.hidden = true; list.replaceChildren(); }
    const city = document.getElementById("settings-home-city");
    city?.setAttribute("aria-expanded", "false");
    city?.removeAttribute("aria-activedescendant");
  }

  resetCity() {
    this.cancelCitySearch();
    this._cityPending = false;
    document.getElementById("settings-home-confirm").hidden = true;
    document.getElementById("settings-home-status").textContent = "";
  }

  validateCity() {
    if (!this._cityPending) return true;
    const confirm = document.getElementById("settings-home-confirm");
    confirm.scrollIntoView({ block: "center" });
    confirm.focus();
    this.app.ui.toast("请先选择城市建议，或核对并确认自填坐标和时区。", "warn");
    return false;
  }

  _bindCityAutocomplete() {
    const input = document.getElementById("settings-home-city");
    const list = document.getElementById("settings-home-city-suggestions");
    if (!input || !list) return;
    const lat = document.getElementById("settings-home-lat");
    const lng = document.getElementById("settings-home-lng");
    const tz = document.getElementById("settings-home-tz");
    const status = document.getElementById("settings-home-status");
    const confirm = document.getElementById("settings-home-confirm");
    const pending = reason => {
      this._cityPending = true;
      status.textContent = reason;
      confirm.hidden = false;
    };
    const commit = () => {
      this._cityPending = false;
      confirm.hidden = true;
      this.cancelCitySearch();
      for (const field of [input, lat, lng, tz]) field.dispatchEvent(new Event("change", { bubbles: true }));
      status.textContent = "已确认 " + input.value.trim() + " · " + tz.value.trim() + "，保存后生效。";
    };
    const accept = item => {
      if (!item) return;
      input.value = item.name || item.city;
      lat.value = String(item.lat);
      lng.value = String(item.lng);
      if (item.timezone && item.timezone_known !== false) {
        tz.value = item.timezone;
        commit();
      } else {
        this.cancelCitySearch();
        pending("此地点的时区尚未确认，请核对下方时区。");
        tz.focus();
      }
    };
    confirm.addEventListener("click", () => {
      if (!input.value.trim() || !lat.value.trim() || !lng.value.trim() ||
          !lat.checkValidity() || !lng.checkValidity() || !tz.value.trim()) {
        status.textContent = "请填写城市、有效经纬度和时区。";
        return;
      }
      try {
        new Intl.DateTimeFormat("zh-CN", { timeZone: tz.value.trim() });
      } catch {
        status.textContent = "未识别这个时区，请使用有效的地区时区名称。";
        return;
      }
      commit();
    });
    for (const field of [lat, lng, tz]) field.addEventListener("input", () => pending("位置或时区已修改，请核对后确认。"));

    const render = suggestions => {
      this._cityActive = -1;
      this._cityItems = suggestions.slice(0, 7);
      input.removeAttribute("aria-activedescendant");
      input.setAttribute("aria-expanded", String(this._cityItems.length > 0));
      list.hidden = !this._cityItems.length;
      list.replaceChildren();
      this._cityItems.forEach((item, i) => {
        const option = document.createElement("button");
        option.type = "button";
        option.id = "mc-city-option-" + i;
        option.setAttribute("role", "option");
        option.className = "mc-city-suggest-item";
        option.textContent = [item.name || item.city, item.region || item.subtitle,
          Number(item.lat).toFixed(3) + ", " + Number(item.lng).toFixed(3)].filter(Boolean).join(" · ");
        option.addEventListener("click", () => accept(item));
        list.appendChild(option);
      });
    };
    const suggest = async () => {
      this._cityTimer = null;
      const target = store.target;
      const id = this._cityReqId;
      const q = input.value.trim();
      if (!q || target.scope !== "private") return;
      const norm = q.replace(/市$/, "").toLowerCase();
      const local = QUICK_CITY_PRESETS.filter(item => [item.name, item.region].some(s => s.toLowerCase().includes(norm)));
      render(local);
      this._cityReading = true;
      try {
        const result = await apiClient.searchPoi({ ...target, q, mode: "city", purpose: "suggest" });
        if (id !== this._cityReqId || target !== store.target || input.value.trim() !== q || list.contains(document.activeElement)) return;
        const seen = new Set();
        render([...local, ...(result?.results || [])].filter(item => {
          if ((!item?.name && !item?.city) || [item.lat, item.lng].some(n => n == null || n === "" || !Number.isFinite(Number(n))) ||
              NON_CITY_POI_KINDS.has(String(item.kind || "").toLowerCase())) return false;
          const key = JSON.stringify([item.name || item.city, item.region, Number(item.lat), Number(item.lng)]);
          if (seen.has(key)) return false;
          seen.add(key);
          return true;
        }));
      } catch {
        if (id === this._cityReqId && !local.length) pending("暂时无法联想城市，可以手动填写坐标和时区。");
      } finally {
        if (id === this._cityReqId) this._cityReading = false;
      }
    };
    const schedule = event => {
      this.cancelCitySearch();
      pending("地名已修改，请选择建议或核对下方坐标和时区。");
      if (!event.isComposing && input.value.trim()) this._cityTimer = setTimeout(suggest, 240);
    };
    input.addEventListener("input", schedule);
    input.addEventListener("compositionstart", () => this.cancelCitySearch());
    input.addEventListener("compositionend", schedule);
    input.addEventListener("focus", () => { if (!input.value && !input.disabled) render(QUICK_CITY_PRESETS); });
    input.addEventListener("keydown", event => {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape" && (!list.hidden || this._cityTimer || this._cityReading)) {
        event.preventDefault();
        event.stopPropagation();
        this.cancelCitySearch();
        return;
      }
      if (!this._cityItems?.length) return;
      if (event.key === "Enter" && this._cityActive >= 0) {
        event.preventDefault();
        accept(this._cityItems[this._cityActive]);
      } else if (["ArrowDown", "ArrowUp"].includes(event.key)) {
        event.preventDefault();
        const n = this._cityItems.length;
        this._cityActive = (this._cityActive + (event.key === "ArrowDown" ? 1 : -1) + n) % n;
        for (const [i, option] of Array.from(list.children).entries()) option.setAttribute("aria-selected", String(i === this._cityActive));
        const active = list.children[this._cityActive];
        input.setAttribute("aria-activedescendant", active.id);
        active.scrollIntoView({ block: "nearest" });
      }
    });
    const leave = event => {
      if (event.relatedTarget !== input && !list.contains(event.relatedTarget)) this.cancelCitySearch();
    };
    input.addEventListener("focusout", leave);
    list.addEventListener("focusout", leave);
  }
}

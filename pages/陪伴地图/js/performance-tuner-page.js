import { panelFocus } from "./panel-focus.js";
/**
 * 陪伴地图 v3.4.0 · 自适应性能调优面板 (Item #14 · 100% 对标陪伴小屋工艺)
 * ----------------------------------------------------------------------------
 * - 服务端 (RAM/CPU/cgroup) + 客户端 (WebGL2 GPU/deviceMemory/DPR/rAF Hz) 硬件自动体检。
 * - 五档预设卡片（自动推荐 / 省内存轻量化 / 平衡推荐 / 高性能流畅 / 兼容稳妥）+ 「本机推荐」徽章。
 * - 平滑折叠「展开高级性能微调」（3 组 × 14 项精细参数），支持无需刷新的实时热生效与防爆内存/显存护栏。
 * - 集成 Brainstorm Bonus #3 「实时性能浮窗 (FPS HUD)」开关。
 * - 严格零直接浏览器存储读写、零外部 CDN、全语义 CSS Token。
 */

import { apiClient } from "./api-client.js";
import { probeWebGLSupportCached } from "./webgl-probe.js";

function escHtml(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function classifyClientGpuTier(renderer = "") {
  const s = String(renderer || "").trim();
  if (!s) return "unknown";
  if (/(swiftshader|llvmpipe|softpipe|lavapipe|microsoft basic render|software rasterizer)/i.test(s)) {
    return "software";
  }
  if (/(nvidia|geforce|rtx|gtx|quadro|radeon\s*rx|radeon\s*pro|rx\s*\d{3,4}|arc(?:\s*\(tm\))?\s*[ab]\d{3}|arc(?:\s*\(tm\))?\s*pro|apple\s*m\d+\s*(pro|max|ultra))/i.test(s)) {
    return "discrete";
  }
  if (/(intel.*(arc|uhd|hd|iris|xe)|arc\s*\d{3}[tv]|arc\s*graphics|amd\s*radeon\(tm\)\s*graphics|radeon\s*[678]\d{2}m|vega\s*\d+|apple\s*m\d+|apple\s*gpu|adreno|mali|powervr)/i.test(s)) {
    return "integrated";
  }
  return "integrated";
}

export function formatClientGpuName(renderer = "") {
  let s = String(renderer || "").trim();
  if (!s) return "";
  const angleMatch = s.match(/^ANGLE\s*\((.+)\)$/i);
  if (angleMatch) {
    const inner = angleMatch[1];
    const parts = [];
    let depth = 0;
    let start = 0;
    for (let i = 0; i < inner.length; i++) {
      const ch = inner[i];
      if (ch === "(") depth += 1;
      else if (ch === ")" && depth > 0) depth -= 1;
      else if (ch === "," && depth === 0) {
        parts.push(inner.slice(start, i).trim());
        start = i + 1;
      }
    }
    parts.push(inner.slice(start).trim());
    s = (parts.length >= 2 && parts[1] ? parts[1] : parts[0] || inner).trim();
  }
  s = s
    .replace(/\((?:R|TM|C)\)/gi, "")
    .replace(/\s*\(0x[0-9a-f]+\)/gi, "")
    .replace(/\s+(?:Direct3D\d+|D3D\d+|OpenGL(?:\s*ES)?|Vulkan|Metal|vs_\d+_\d+|ps_\d+_\d+).*$/i, "")
    .replace(/,\s*(?:D3D\d+|OpenGL|Vulkan|Metal).*$/i, "")
    .replace(/\s{2,}/g, " ")
    .trim();
  return s;
}

export function resolveClientGpuTierBadge(renderer = "", serverTier = "", serverLabel = "") {
  const raw = String(renderer || "").trim();
  const clean = formatClientGpuName(raw);
  if (raw) {
    const baseTier = classifyClientGpuTier(raw);
    if (baseTier === "software") return "软件渲染";
    if (baseTier === "discrete") return "独立显卡";
    if (/(intel.*arc|arc\s*\d{3}[tv]|arc\s*graphics|iris\s*(?:xe|plus)|radeon\s*[678]\d{2}m|apple\s*m\d+|\b(?:8|12|16|24)\s*gb\b)/i.test(clean || raw)) {
      return "高性能核显";
    }
    return "基础核显";
  }
  const st = String(serverTier || "").trim().toLowerCase();
  if (st === "discrete") return "独立显卡";
  if (st === "software") return "软件渲染";
  if (st === "integrated") return "基础核显";
  if (serverLabel && serverLabel !== "待浏览器上报") return serverLabel;
  return "识别中";
}

/**
 * Probe client WebGL2 renderer, GPU tier, memory, CPU cores, and DPR safely.
 */
export function detectClientHardware(win = typeof window !== "undefined" ? window : null) {
  const report = {
    gpu_renderer: "",
    gpu_vendor: "",
    gpu_tier: "unknown",
    device_memory_gb: null,
    hardware_concurrency: null,
    device_pixel_ratio: 1.0,
    refresh_rate_hz: 60,
    webgl2_supported: false,
  };
  if (!win) return report;

  try {
    const nav = win.navigator || {};
    if (Number.isFinite(Number(nav.deviceMemory)) && Number(nav.deviceMemory) > 0) {
      report.device_memory_gb = Number(nav.deviceMemory);
    }
    if (Number.isFinite(Number(nav.hardwareConcurrency)) && Number(nav.hardwareConcurrency) > 0) {
      report.hardware_concurrency = Math.floor(Number(nav.hardwareConcurrency));
    }
    if (Number.isFinite(Number(win.devicePixelRatio)) && Number(win.devicePixelRatio) > 0) {
      report.device_pixel_ratio = Math.round(Number(win.devicePixelRatio) * 100) / 100;
    }
  } catch (_) {}

  try {
    const probed = probeWebGLSupportCached({ win });
    report.webgl2_supported = Boolean(probed.webgl2);
    if (probed.webgl) {
      report.gpu_renderer = probed.renderer || "";
      report.gpu_vendor = probed.vendor || "";
      report.gpu_tier = classifyClientGpuTier(report.gpu_renderer);
    }
  } catch (_) {}

  return report;
}

/**
 * Sample display refresh rate via requestAnimationFrame (~10 frames, ~160ms).
 */
export function measureDisplayRefreshHz(win = typeof window !== "undefined" ? window : null) {
  if (!win || typeof win.requestAnimationFrame !== "function") {
    return Promise.resolve(60);
  }
  return new Promise((resolve) => {
    const deltas = [];
    let prev = 0;
    let count = 0;
    const step = (ts) => {
      if (prev > 0) {
        const dt = ts - prev;
        if (dt > 2 && dt < 100) deltas.push(dt);
      }
      prev = ts;
      count += 1;
      if (count >= 12 || deltas.length >= 9) {
        if (!deltas.length) return resolve(60);
        deltas.sort((a, b) => a - b);
        const med = deltas[Math.floor(deltas.length / 2)];
        const rawHz = 1000 / Math.max(2, med);
        const buckets = [30, 60, 75, 90, 120, 144, 165, 240];
        let best = 60;
        let bestDiff = Infinity;
        for (const b of buckets) {
          const d = Math.abs(rawHz - b);
          if (d < bestDiff) {
            bestDiff = d;
            best = b;
          }
        }
        resolve(best);
        return;
      }
      win.requestAnimationFrame(step);
    };
    win.requestAnimationFrame(step);
  });
}

const WEATHER_DENSITY_SCALES = Object.freeze({ off: 0, low: 0.3, medium: 0.65, high: 1.0 });

/**
 * Live hot-apply performance tuning knobs (`max_dpr`, `indoor_shadow_quality`,
 * `weather_particle_density`, `target_fps`, `max_voxel_mesh_budget`) onto an
 * active `Indoor3DStage` without requiring a page reload.
 */
export function applyStagePerformanceTuning(stage, values = {}, snapshot = null) {
  if (!stage || !values || typeof values !== "object") return null;
  stage._perfTuningValues = { ...(stage._perfTuningValues || {}), ...values };
  stage._perfTuningSnapshot = snapshot || stage._perfTuningSnapshot || null;
  const applied = {};

  if (Number.isFinite(Number(values.max_dpr))) {
    const dprCap = Math.min(2.0, Math.max(1.0, Number(values.max_dpr)));
    stage.quality = { ...stage.quality, pixelRatioCap: dprCap };
    const hostDpr = typeof window !== "undefined" && Number(window.devicePixelRatio) > 0 ? Number(window.devicePixelRatio) : dprCap;
    const effDpr = Math.min(hostDpr, stage.renderMode === "voxel" ? Math.min(1.5, dprCap) : dprCap);
    stage.renderer?.setPixelRatio?.(effDpr);
    applied.max_dpr = effDpr;
  }

  if (values.indoor_shadow_quality !== undefined) {
    const raw = String(values.indoor_shadow_quality || "1024").trim().toLowerCase();
    const shadows = raw !== "off" && raw !== "false" && raw !== "0";
    const mapSize = shadows ? Math.min(2048, Math.max(512, Number(raw) || 1024)) : 512;
    const prevSize = Number(stage.quality?.shadowMapSize || 0);
    stage.quality = { ...stage.quality, shadows, shadowMapSize: mapSize };
    if (stage.renderer?.shadowMap) stage.renderer.shadowMap.enabled = shadows;
    const sun = stage._lights?.sun;
    if (sun) {
      sun.castShadow = shadows;
      if (sun.shadow) {
        if (prevSize !== mapSize) {
          sun.shadow.map?.dispose?.();
          sun.shadow.map = null;
        }
        sun.shadow.mapSize?.set?.(mapSize, mapSize);
      }
    }
    applied.indoor_shadow_quality = shadows ? String(mapSize) : "off";
  }

  if (values.weather_particle_density !== undefined) {
    const raw = String(values.weather_particle_density || "medium").trim().toLowerCase();
    const key = Object.prototype.hasOwnProperty.call(WEATHER_DENSITY_SCALES, raw) ? raw : "medium";
    const scale = WEATHER_DENSITY_SCALES[key];
    stage._weatherDensity = key;
    stage._weatherDensityScale = scale;
    if (stage._dustPoints) stage._dustPoints.visible = scale > 0;
    if (stage.atmosphere?.setPaused) stage.atmosphere.setPaused(scale === 0 || Boolean(stage._paused));
    stage._rebuildWeatherParticles?.();
    applied.weather_particle_density = key;
  }

  if (values.target_fps !== undefined) {
    const fps = Math.max(0, Math.round(Number(values.target_fps) || 0));
    stage._targetFps = fps;
    stage._minFrameIntervalMs = fps > 0 ? 1000 / fps : 0;
    applied.target_fps = fps;
  }

  if (Number.isFinite(Number(values.max_voxel_mesh_budget))) {
    const budget = Math.max(2000, Math.round(Number(values.max_voxel_mesh_budget)));
    stage._maxVoxelMeshBudget = budget;
    if (stage.voxelEngine) stage.voxelEngine._maxMeshBudget = budget;
    applied.max_voxel_mesh_budget = budget;
  }

  stage.markShadowsDirty?.();
  stage.requestFrame?.();
  return applied;
}

/**
 * Hot-apply resolved performance tuning knobs across globe, indoor 3D, and FPS HUD without reload.
 */
export function applyClientPerformancePlan(plan, app = null) {
  if (!plan || typeof plan !== "object") return null;
  const values = plan.values || {};
  const snapshot = {
    profile: plan.profile || "auto",
    resolved_profile: plan.resolved_profile || "balanced",
    render_tier: plan.render_tier || "auto",
    resolved_render_tier: plan.resolved_render_tier || plan.render_tier || "full",
    values: { ...values },
    show_fps_overlay: Boolean(plan.show_fps_overlay),
    applied_at: Date.now(),
  };

  if (typeof window !== "undefined") {
    window.__MC_PERF_TUNING__ = snapshot;
    try {
      window.dispatchEvent(new CustomEvent("mc:performance-tuning-applied", { detail: snapshot }));
    } catch (_) {}
  }

  if (app?.applyRenderTierFromPlan && plan.render_tier) {
    try {
      app.applyRenderTierFromPlan(plan);
    } catch (_) {}
  }

  if (typeof document !== "undefined" && document.documentElement) {
    const isLite = snapshot.resolved_profile === "eco" || snapshot.resolved_profile === "compat";
    document.documentElement.dataset.lite = isLite ? "true" : "false";
    document.documentElement.dataset.perfProfile = snapshot.resolved_profile;
    const activeTier =
      (app && typeof app._activeRenderTier === "string" && app._activeRenderTier) ||
      (snapshot.render_tier !== "auto"
        ? snapshot.resolved_render_tier
        : document.documentElement.dataset.renderTier || snapshot.resolved_render_tier);
    if (activeTier) {
      document.documentElement.dataset.renderTier = activeTier;
    }
  }

  if (app?.fpsHud && typeof app.fpsHud.setVisible === "function") {
    app.fpsHud.setVisible(snapshot.show_fps_overlay);
  }
  if (app?.mapEngine?.applyPerformanceTuning) {
    try {
      app.mapEngine.applyPerformanceTuning(values, snapshot);
    } catch (_) {}
  }
  if (app?.indoorStudio?.applyPerformanceTuning) {
    try {
      app.indoorStudio.applyPerformanceTuning(values, snapshot);
    } catch (_) {}
  } else if (app?.indoorStage?.applyPerformanceTuning) {
    try {
      app.indoorStage.applyPerformanceTuning(values, snapshot);
    } catch (_) {}
  }
  return snapshot;
}

export class PerformanceTunerPage {
  constructor(app = null, { client = apiClient } = {}) {
    this.app = app;
    this.client = client;
    this.root = null;
    this.state = {
      loading: true,
      busy: false,
      error: false,
      message: "",
      data: null,
      draftProfile: "auto",
      draftRenderTier: "auto",
      draftOverrides: {},
      draftShowFps: false,
      advancedOpen: false,
      pendingSwitchProfile: null,
    };
    this._clientHw = null;
    this._version = 0;
    this._boundClick = null;
    this._boundInput = null;
    this._boundChange = null;
  }

  async _getClientHardware() {
    if (!this._clientHw) {
      const hw = detectClientHardware();
      hw.refresh_rate_hz = await measureDisplayRefreshHz();
      this._clientHw = hw;
    }
    return this._clientHw;
  }

  hydrateOnBoot(b = null) { const p = b?.performance_tuning; if (p?.values && !this.state.data) { this._ingestData(p); applyClientPerformancePlan(p, this.app); } return this.load({ boot: true }); }

  _ingestData(data) {
    if (!data || typeof data !== "object") return;
    this.state.data = data;
    this.state.draftProfile = data.profile || "auto";
    this.state.draftRenderTier = data.render_tier || "auto";
    this.state.draftOverrides = { ...(data.overrides || {}) };
    this.state.draftShowFps = Boolean(data.show_fps_overlay);
    this.state.pendingSwitchProfile = null;
    this.state.loading = false;
    this.state.error = false;
  }

  mount(container) {
    this.unmount();
    this.root = container;
    if (!this.root) return;
    this._boundClick = (ev) => this._handleClick(ev);
    this._boundInput = (ev) => this._handleInput(ev);
    this._boundChange = (ev) => this._handleChange(ev);
    this.root.addEventListener("click", this._boundClick);
    this.root.addEventListener("input", this._boundInput);
    this.root.addEventListener("change", this._boundChange);
    this.render();
    this.load();
  }

  unmount() {
    this._version++;
    this._read = null;
    if (this.root && this._boundClick) {
      this.root.removeEventListener("click", this._boundClick);
      this.root.removeEventListener("input", this._boundInput);
      this.root.removeEventListener("change", this._boundChange);
    }
    this.root = null;
  }

  load({ boot = false } = {}) {
    if (this._read) return this._read;
    if ((!this.root && !boot) || this.state.busy) return Promise.resolve(null);
    const version = this._version;
    this.state.loading = !this.state.data;
    this.render();
    this._read = this._getClientHardware().then(hw => {
      if (version === this._version) return this.client.get("performance/tuning", hw);
    }).then(data => {
      if (version !== this._version) return null;
      if (!data?.profile) throw new Error("性能配置不完整，请重试。");
      const dirty = this._isDirty() || this.state.pendingSwitchProfile;
      if (dirty) {
        this.state.data = data;
        this.state.error = false;
        this.state.message = "已保留待保存的微调。";
      } else this._ingestData(data);
      applyClientPerformancePlan(data, this.app);
      return data;
    }).catch(error => {
      if (version === this._version) {
        this.state.error = true;
        this.state.message = error?.message || "读取性能调优配置失败";
      }
      return null;
    }).finally(() => {
      if (version !== this._version) return;
      this._read = null;
      this.state.loading = false;
      this.render();
    });
    return this._read;
  }

  _baselineFor(profileId) {
    const d = this.state.data;
    if (!d) return {};
    return (d.baselines && d.baselines[profileId]) || d.baseline || {};
  }

  _compactOverrides(profileId, overrides) {
    const base = this._baselineFor(profileId);
    const out = {};
    for (const [k, v] of Object.entries(overrides || {})) {
      if (v !== null && v !== undefined && base[k] !== v) out[k] = v;
    }
    return out;
  }

  _isDirty() {
    const d = this.state.data;
    if (!d) return false;
    if (this.state.draftProfile !== d.profile) return true;
    if (this.state.draftRenderTier !== (d.render_tier || "auto")) return true;
    if (Boolean(this.state.draftShowFps) !== Boolean(d.show_fps_overlay)) return true;
    const saved = this._compactOverrides(d.profile, d.overrides || {});
    const draft = this._compactOverrides(this.state.draftProfile, this.state.draftOverrides);
    const sk = Object.keys(saved).sort();
    const dk = Object.keys(draft).sort();
    if (sk.length !== dk.length) return true;
    return sk.some((k) => saved[k] !== draft[k]);
  }

  _profileLabel(profileId) {
    const found = (this.state.data?.profiles || []).find((p) => p.id === profileId);
    return found ? found.label : profileId;
  }

  async save() {
    if (this.state.busy || !this.state.data) return;
    this._version++;
    this._read = null;
    this.state.busy = true;
    this.state.message = "";
    this.render();
    try {
      const hw = await this._getClientHardware();
      const compact = this._compactOverrides(this.state.draftProfile, this.state.draftOverrides);
      const data = await this.client.post("performance/tuning", {
        profile: this.state.draftProfile,
        render_tier: this.state.draftRenderTier,
        overrides: compact,
        show_fps_overlay: Boolean(this.state.draftShowFps),
        client_hardware: hw,
      });
      this._ingestData(data);
      applyClientPerformancePlan(data, this.app);
      this.state.message = data.clamped_fields?.length ? "设置已保存，部分参数已按设备能力调整。" : "性能设置已保存。";
      if (data?.render_tier && this.app?.switchRenderTier) {
        try { await this.app.switchRenderTier(data.render_tier, { persistLocal: true }); }
        catch (_) { this.state.message = "设置已保存，地图档位未切换，请重新打开地图。"; }
      }
      this.app?.ui?.toast?.(this.state.message);
    } catch (err) {
      this.state.error = true;
      this.state.message = err?.message || "保存性能配置失败";
    } finally {
      this.state.busy = false;
      this.render();
    }
  }

  async resetFieldServer(fieldKey = "") {
    if (this.state.busy) return;
    this._version++;
    this._read = null;
    this.state.busy = true;
    this.render();
    try {
      const data = await this.client.post("performance/tuning/reset", {
        field: fieldKey,
        profile: this.state.draftProfile,
      });
      this._ingestData(data);
      applyClientPerformancePlan(data, this.app);
      this.state.message = fieldKey ? "该项已恢复档位默认并热生效。" : "已全部恢复档位默认。";
    } catch (err) {
      this.state.error = true;
      this.state.message = err?.message || "恢复默认失败";
    } finally {
      this.state.busy = false;
      this.render();
    }
  }

  _setFieldDraft(key, rawValue) {
    const spec = (this.state.data?.fields || []).find((f) => f.key === key);
    if (!spec) return;
    let parsed = rawValue;
    if (spec.kind === "bool") {
      parsed = Boolean(rawValue);
    } else if (spec.kind === "float") {
      const num = Number(rawValue);
      if (!Number.isFinite(num)) return;
      parsed = Math.max(spec.minimum ?? 1, Math.min(spec.maximum ?? 2, num));
    } else if (spec.kind === "int") {
      const num = Math.round(Number(rawValue));
      if (!Number.isFinite(num)) return;
      parsed = Math.max(spec.minimum ?? 0, Math.min(spec.maximum ?? 100000, num));
    } else {
      parsed = String(rawValue);
    }
    const base = this._baselineFor(this.state.draftProfile);
    if (base[key] === parsed) {
      delete this.state.draftOverrides[key];
    } else {
      this.state.draftOverrides[key] = parsed;
    }
  }

  _handleClick(ev) {
    const target = ev.target?.closest?.("button");
    if (!target || this.state.busy) return;

    if (target.hasAttribute("data-tuning-reload")) {
      this.load();
      return;
    }
    const tierId = target.getAttribute("data-tuning-render-tier");
    if (tierId) {
      this.state.draftRenderTier = tierId;
      this.render();
      return;
    }
    const profileId = target.getAttribute("data-tuning-profile");
    if (profileId) {
      if (profileId === this.state.draftProfile) return;
      const ovCount = Object.keys(this._compactOverrides(this.state.draftProfile, this.state.draftOverrides)).length;
      if (ovCount > 0) {
        this.state.pendingSwitchProfile = profileId;
      } else {
        this.state.draftProfile = profileId;
        this.state.draftOverrides = {};
      }
      this.render();
      return;
    }
    if (target.hasAttribute("data-tuning-switch-clear")) {
      this.state.draftProfile = this.state.pendingSwitchProfile || "auto";
      this.state.draftOverrides = {};
      this.state.pendingSwitchProfile = null;
      this.render();
      return;
    }
    if (target.hasAttribute("data-tuning-switch-keep")) {
      this.state.draftProfile = this.state.pendingSwitchProfile || "auto";
      this.state.pendingSwitchProfile = null;
      this.render();
      return;
    }
    if (target.hasAttribute("data-tuning-switch-cancel")) {
      this.state.pendingSwitchProfile = null;
      this.render();
      return;
    }
    if (target.hasAttribute("data-tuning-adv-toggle")) {
      const open = this.state.advancedOpen = !this.state.advancedOpen;
      const panel = target.closest(".mc-tuning-advanced-panel");
      const body = panel.querySelector(".mc-tuning-advanced-collapse");
      if (!open) target.focus({ preventScroll: true });
      panel.classList.toggle("is-open", open);
      body.inert = !open;
      body.setAttribute("aria-hidden", String(!open));
      target.setAttribute("aria-expanded", String(open));
      target.lastElementChild.textContent = this._advancedLabel();
      return;
    }
    const enumKey = target.getAttribute("data-tuning-enum-key");
    if (enumKey) {
      this._setFieldDraft(enumKey, target.getAttribute("data-tuning-enum-val"));
      this.render();
      return;
    }
    const resetKey = target.getAttribute("data-tuning-reset-field");
    if (resetKey) {
      delete this.state.draftOverrides[resetKey];
      this.render();
      return;
    }
    if (target.hasAttribute("data-tuning-reset-all")) {
      this.state.draftOverrides = {};
      this.render();
      return;
    }
    if (target.hasAttribute("data-tuning-discard")) {
      this._ingestData(this.state.data);
      this.state.message = "";
      this.render();
      return;
    }
    if (target.hasAttribute("data-tuning-save")) {
      this.save();
      return;
    }
    if (target.hasAttribute("data-tuning-reset-server")) {
      this.resetFieldServer("");
      return;
    }
    if (target.hasAttribute("data-tuning-fps-toggle")) {
      this.state.draftShowFps = !this.state.draftShowFps;
      this.render();
    }
  }

  _advancedLabel() {
    const data = this.state.data;
    return (this.state.advancedOpen ? "收起" : "展开") + "高级性能微调（" +
      (data.groups?.length || 0) + " 组 · " + (data.fields?.length || 0) + " 项）";
  }

  _handleInput(ev) {
    if (this.state.busy) return;
    const el = ev.target;
    const key = el?.getAttribute?.("data-tuning-range");
    if (!key) return;
    this._setFieldDraft(key, el.value);
    const numEl = this.root?.querySelector?.(`[data-tuning-number="${key}"]`);
    if (numEl) numEl.value = el.value;
    const save = this.root?.querySelector?.("[data-tuning-save]");
    if (save) save.disabled = !this._isDirty();
  }

  _handleChange(ev) {
    if (this.state.busy) return;
    const el = ev.target;
    if (!el) return;
    const numKey = el.getAttribute?.("data-tuning-number") || el.getAttribute?.("data-tuning-range");
    if (numKey) {
      this._setFieldDraft(numKey, el.value);
      this.render();
      return;
    }
    const boolKey = el.getAttribute?.("data-tuning-bool");
    if (boolKey) {
      this._setFieldDraft(boolKey, el.checked);
      this.render();
    }
  }

  _renderField(spec, baseline, effective, overridden, clampInfo) {
    const val = overridden ? this.state.draftOverrides[spec.key] : baseline[spec.key];
    const displayVal = val !== undefined ? val : effective[spec.key];
    const cls = ["mc-tuning-field", overridden ? "is-overridden" : "", clampInfo ? "is-clamped" : ""]
      .filter(Boolean)
      .join(" ");

    let control = "";
    if (spec.kind === "enum") {
      control = `<div class="mc-tuning-enum-group" role="radiogroup" aria-label="${escHtml(spec.label)}">${
        (spec.options || []).map((opt) => {
          const active = String(displayVal) === String(opt.value);
          return `<button type="button" class="mc-tuning-enum-btn${active ? " is-active" : ""}" role="radio" aria-checked="${active}" data-tuning-enum-key="${escHtml(spec.key)}" data-tuning-enum-val="${escHtml(opt.value)}"${this.state.busy ? " disabled" : ""}>${escHtml(opt.label)}</button>`;
        }).join("")
      }</div>`;
    } else if (spec.kind === "bool") {
      const checked = Boolean(displayVal);
      control = `<label style="display:inline-flex;align-items:center;gap:8px;cursor:pointer;font-size:var(--mc-text-xs);">
        <input type="checkbox" data-tuning-bool="${escHtml(spec.key)}"${checked ? " checked" : ""}${this.state.busy ? " disabled" : ""}>
        <span>${checked ? "已开启" : "已关闭"}（档位默认：${baseline[spec.key] ? "开启" : "关闭"}）</span>
      </label>`;
    } else {
      const min = spec.minimum ?? 0;
      const max = spec.maximum ?? 100;
      const step = spec.step ?? 1;
      control = `<div class="mc-tuning-field-control">
        <input class="mc-tuning-range" type="range" min="${min}" max="${max}" step="${step}" value="${escHtml(displayVal)}" data-tuning-range="${escHtml(spec.key)}" aria-label="${escHtml(spec.label)} 滑块"${this.state.busy ? " disabled" : ""}>
        <label class="mc-tuning-number-wrap">
          <input type="number" min="${min}" max="${max}" step="${step}" value="${escHtml(displayVal)}" data-tuning-number="${escHtml(spec.key)}" aria-label="${escHtml(spec.label)} 数值"${this.state.busy ? " disabled" : ""}>
          ${spec.unit ? `<span>${escHtml(spec.unit)}</span>` : ""}
        </label>
        <span class="mc-hint">默认 ${escHtml(baseline[spec.key])}${spec.unit ? ` ${escHtml(spec.unit)}` : ""}</span>
      </div>`;
    }

    const clampNote = clampInfo
      ? `<p class="mc-tuning-clamp-note">🛡️ 已自动安全限幅为 ${escHtml(clampInfo.effective)}${spec.unit ? ` ${escHtml(spec.unit)}` : ""}：${escHtml(clampInfo.reason)}</p>`
      : "";

    return `<div class="${cls}" data-tuning-field="${escHtml(spec.key)}">
      <div class="mc-tuning-field-top">
        <div class="mc-tuning-field-label-wrap">
          ${overridden ? `<span class="mc-tuning-override-dot" title="已微调"></span>` : ""}
          <span class="mc-tuning-field-label">${escHtml(spec.label)}</span>
          ${overridden ? `<span class="mc-tuning-badge">已微调</span>` : ""}
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="mc-tuning-badge is-subtle">${escHtml(spec.apply_mode || "立即热生效")}</span>
          ${overridden ? `<button type="button" class="mc-tuning-reset-link" data-tuning-reset-field="${escHtml(spec.key)}">恢复默认</button>` : ""}
        </div>
      </div>
      <p class="mc-tuning-field-hint">${escHtml(spec.effect_hint)}</p>
      ${control}
      ${clampNote}
    </div>`;
  }

  render() {
    if (!this.root) return;
    if (this.state.loading) {
      this.root.innerHTML = `<div class="mc-tuning-loading" role="status">正在探测服务端与浏览器 GPU 硬件能力…</div>`;
      return;
    }
    const d = this.state.data;
    if (!d) {
      this.root.innerHTML = `<div class="mc-tuning-dashboard">
        <p class="mc-tuning-clamp-note">${escHtml(this.state.message || "无法读取性能调优数据。")}</p>
        <div><button type="button" class="mc-btn mc-btn-sm" data-tuning-reload>重新读取</button></div>
      </div>`;
      return;
    }

    const hw = d.hardware || {};
    const cli = hw.client || {};
    const clamped = Array.isArray(d.clamped_fields) ? d.clamped_fields : [];
    const clampMap = Object.fromEntries(clamped.map((c) => [c.field, c]));
    const compact = this._compactOverrides(this.state.draftProfile, this.state.draftOverrides);
    const ovCount = Object.keys(compact).length;
    const dirty = this._isDirty();
    const baseline = this._baselineFor(this.state.draftProfile);
    const effective = d.values || {};

    const memText = hw.effective_memory_gib != null ? `${hw.effective_memory_gib} GB` : "未识别";
    const rawGpuRenderer = cli.gpu_renderer || this._clientHw?.gpu_renderer || "";
    const gpuTierLabel = resolveClientGpuTierBadge(
      rawGpuRenderer,
      cli.gpu_tier || this._clientHw?.gpu_tier || "",
      cli.gpu_tier_label || ""
    );
    const gpuText = formatClientGpuName(rawGpuRenderer) || gpuTierLabel || "未识别";
    const active = d.profile === "auto"
      ? "自动推荐（" + (hw.recommended_profile_label || this._profileLabel(hw.recommended_profile)) + "）"
      : this._profileLabel(d.profile);
    const activeBadge = "当前生效 · " + active +
      (dirty ? " ｜ 待保存 · " + this._profileLabel(this.state.draftProfile) : "") +
      (ovCount ? " · 已微调 " + ovCount + " 项" : "");

    const clampBanner = clamped.length
      ? `<div class="mc-tuning-clamp-banner" role="status">
          <strong>🛡️ 防爆内存 / 显存安全护栏已生效（自动限幅 ${clamped.length} 项）</strong>
          <ul class="mc-tuning-clamp-list">${clamped.map((c) =>
            `<li>${escHtml(c.label)}：请求 ${escHtml(c.requested)} → 生效 ${escHtml(c.effective)}（${escHtml(c.reason)}）</li>`
          ).join("")}</ul>
        </div>`
      : "";

    const profileCards = (d.profiles || []).map((p) => {
      const sel = this.state.draftProfile === p.id;
      const isRec = p.id !== "auto" && p.id === hw.recommended_profile;
      return `<button type="button" class="mc-tuning-profile-card${sel ? " is-selected" : ""}" role="radio" aria-checked="${sel}" data-tuning-profile="${escHtml(p.id)}"${this.state.busy ? " disabled" : ""}>
        <div class="mc-tuning-profile-head">
          <span class="mc-tuning-profile-name">${escHtml(p.label)}</span>
          <span class="mc-tuning-badge${isRec ? " is-ok" : sel ? "" : " is-subtle"}">${escHtml(isRec ? "本机推荐" : p.badge)}</span>
        </div>
        <p class="mc-tuning-profile-summary">${escHtml(p.summary)}</p>
        <p class="mc-tuning-profile-fit">适用：${escHtml(p.recommended_for)}</p>
        <div class="mc-tuning-profile-metrics">
          <span>地球：${escHtml(p.preview_render)}</span>
          <span>室内：${escHtml(p.preview_indoor)}</span>
          <span>缓存：${escHtml(p.preview_cache)}</span>
        </div>
      </button>`;
    }).join("");

    const switchPrompt = this.state.pendingSwitchProfile
      ? `<div class="mc-tuning-switch-prompt" role="region" aria-label="切换档位微调处理">
          <span>当前保留了 ${ovCount} 项手动微调，切换到「${escHtml(this._profileLabel(this.state.pendingSwitchProfile))}」时如何处理？</span>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-tuning-switch-clear>全部改用新档默认</button>
            <button type="button" class="mc-btn mc-btn-sm" data-tuning-switch-keep>保留这 ${ovCount} 项微调</button>
            <button type="button" class="mc-btn mc-btn-sm" data-tuning-switch-cancel>取消</button>
          </div>
        </div>`
      : "";

    const byGroup = {};
    for (const f of d.fields || []) {
      (byGroup[f.group] = byGroup[f.group] || []).push(f);
    }
    const groupsHtml = (d.groups || []).map((g) => {
      const items = (byGroup[g.id] || []).map((spec) =>
        this._renderField(spec, baseline, effective, Object.prototype.hasOwnProperty.call(compact, spec.key), clampMap[spec.key])
      ).join("");
      return `<section class="mc-tuning-group" data-tuning-group="${escHtml(g.id)}">
        <div class="mc-tuning-group-head">
          <h5>${escHtml(g.title)}</h5>
          <span>${escHtml(g.description)}</span>
        </div>
        <div class="mc-tuning-field-grid">${items}</div>
      </section>`;
    }).join("");

    const restoreFocus = panelFocus(this.root);
    this.root.innerHTML = `<div class="mc-tuning-dashboard">
      <div class="mc-tuning-hero">
        <div class="mc-tuning-hero-top">
          <div class="mc-tuning-hero-title">
            <div class="mc-tuning-hero-heading">
              <h4>⚡ 性能调优与硬件自适应</h4>
              <span class="mc-tuning-badge is-ok">${escHtml(activeBadge)}</span>
            </div>
            <p class="mc-tuning-hero-reason">${escHtml(hw.recommendation_reason || "自动平衡画质与内存占用。")}</p>
          </div>
          <button type="button" class="mc-btn mc-btn-sm${this.state.draftShowFps ? " mc-btn-primary" : ""}" data-tuning-fps-toggle>
            📊 实时性能浮窗：${this.state.draftShowFps ? "已开启" : "已关闭"}
          </button>
        </div>
        <div class="mc-tuning-hw-pills">
          <span class="mc-tuning-hw-pill">服务端内存 <strong>${escHtml(memText)}</strong>${hw.cgroup_limited ? "（容器限额）" : ""}</span>
          <span class="mc-tuning-hw-pill">服务端 CPU <strong>${escHtml(hw.cpu_count || 1)} 核</strong></span>
          <span class="mc-tuning-hw-pill">显卡分级 <strong>${escHtml(gpuTierLabel)}</strong></span>
          <span class="mc-tuning-hw-pill" title="${escHtml(rawGpuRenderer || gpuText)}">GPU <strong>${escHtml(gpuText)}</strong></span>
          <span class="mc-tuning-hw-pill">屏幕 <strong>${escHtml(cli.device_pixel_ratio || 1)}x · ${escHtml(cli.refresh_rate_hz || 60)} Hz</strong></span>
        </div>
      </div>

      ${clampBanner}

      <section class="mc-tuning-section">
        <div class="mc-tuning-section-head">
          <h4>渲染档位（3D 地球 / 轻量平面 / 纯文字）</h4>
          <p>按硬件能力或网络环境自由切换，纯文字模式零地图引擎开销</p>
        </div>
        <div class="mc-tuning-enum-group" role="radiogroup" aria-label="客户端渲染档位">${
          (d.render_tiers || [
            { id: "auto", label: "自动探测" },
            { id: "full", label: "完整 3D 地球" },
            { id: "flat", label: "轻量平面地图" },
            { id: "text", label: "纯文字陪伴" },
          ]).map((rt) => {
            const active = this.state.draftRenderTier === rt.id;
            return `<button type="button" class="mc-tuning-enum-btn${active ? " is-active" : ""}" role="radio" aria-checked="${active}" data-tuning-render-tier="${escHtml(rt.id)}"${this.state.busy ? " disabled" : ""}>${escHtml(rt.label)}</button>`;
          }).join("")
        }</div>
      </section>

      <section class="mc-tuning-section">
        <div class="mc-tuning-section-head">
          <h4>五档性能预设</h4>
          <p>切换档位后大部分渲染与缓存参数无需刷新立即热生效</p>
        </div>
        <div class="mc-tuning-profile-grid" role="radiogroup" aria-label="性能预设档位">${profileCards}</div>
        ${switchPrompt}
      </section>

      <section class="mc-tuning-advanced-panel${this.state.advancedOpen ? " is-open" : ""}">
        <div class="mc-tuning-advanced-header">
          <button type="button" class="mc-tuning-advanced-toggle" data-tuning-adv-toggle aria-expanded="${this.state.advancedOpen}">
            <span class="mc-tuning-chevron">▶</span>
            <span>${escHtml(this._advancedLabel())}</span>
          </button>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            ${ovCount > 0 ? `<button type="button" class="mc-tuning-reset-link" data-tuning-reset-all>全部恢复档位默认（${ovCount}）</button>` : `<span class="mc-hint">当前全部跟随档位基线</span>`}
          </div>
        </div>
        <div class="mc-tuning-advanced-collapse"${this.state.advancedOpen ? "" : " inert aria-hidden=\"true\""}>
          <div class="mc-tuning-advanced-inner">
            <div class="mc-tuning-advanced-body">${groupsHtml}</div>
          </div>
        </div>
      </section>

      <div class="mc-tuning-footer-bar">
        <span class="mc-hint">${escHtml(this.state.message || (dirty ? "有未保存的性能微调，点击保存立即热生效。" : "当前性能配置已生效，随时可切换档位或开启实时 FPS 浮窗。"))}</span>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          ${dirty ? `<button type="button" class="mc-btn mc-btn-sm" data-tuning-discard${this.state.busy ? " disabled" : ""}>撤销更改</button>` : ""}
          <button type="button" class="mc-btn mc-btn-sm" data-tuning-reset-server${this.state.busy ? " disabled" : ""}>重置为自动推荐</button>
          <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-tuning-save${this.state.busy || !dirty ? " disabled" : ""}>${this.state.busy ? "保存中…" : "保存并立即热生效"}</button>
        </div>
      </div>
    </div>`;
    restoreFocus();
  }
}

/**
 * 陪伴地图 · 此刻场景舞台 (🖼️ 此刻场景 · v2 Flagship)
 * ----------------------------------------------------------------------------
 * - 彻底移除诡异程序化 SVG 纸人立绘与无用网页模拟聊天框！
 * - 优先全幅展示真实 AI 生图生成的场景插画（按地点/时段/天气缓存于后端），
 *   叠加 Canvas2D 实时天气粒子与温色分级滤镜。
 * - 尚未绘制此地场景画作时，呈现雅致「植物明信片舞台（Botanical Postcard Stage）」：
 *   大气时段渐变 + 简约建筑线稿 + 角色真实同步头像拍立得框 + 场景随笔 +
 *   醒目「✨ 生成此刻场景图」一键生图按钮！
 * - 底部提供「🚶 过去陪伴 / 👀 回到旁观」、「✨ 生成/重新绘景」、「💬 同步到私聊」
 *   及右侧严格按 place_id 隔离的场景记录、真实地点照片与记忆胶囊抽屉。
 */

import { roleMonogram } from "./avatar-state.js";
import { apiClient, resolveSafeAvatarSrc } from "./api-client.js";
import { ensureAndSwitchToPlaceIndoor } from "./indoor-architect-panel.js";
import { resolveTransitModeMeta } from "./mc-icons.js";
import { store } from "./state-store.js";
import { mergeMemories } from "./memory-records.js";
import { resolvePhotoSrc } from "./photo-pin-hydrator.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function cleanPlaceLabel(name) {
  return String(name || "").replace(/\s*[\(（][^)）]*[\)）]\s*/g, "").trim() || String(name || "");
}

const INDOOR_CAPABLE_KINDS = new Set([
  "home",
  "residence",
  "base",
  "cafe",
  "hotel",
  "bookstore",
  "library",
  "concert_hall",
  "teahouse",
  "studio",
  "museum",
  "gallery",
  "airport",
  "station",
  "park",
]);

/**
 * 格式化通勤途中的实时徽标与标题（#12 旅途场景展示）。
 */
export function formatSceneTransitBadge(snap) {
  if (!snap || snap.status !== "commuting" || !snap.transit) return null;
  const transit = snap.transit;
  const rawMode = String(transit.active_leg_mode || transit.mode || "").toLowerCase();
  const meta = resolveTransitModeMeta(rawMode);
  const modeKey = rawMode || meta.mode;
  const modeLabel = String(transit.active_leg_label || transit.mode_label || meta.label).trim() || meta.label;
  const toName = cleanPlaceLabel(transit.to_place_name || snap.place_name || "目的地");
  const fromName = cleanPlaceLabel(transit.from_place_name || "");
  const phaseLabel = String(transit.phase_label || "").trim();
  const etaMin = Math.max(0, Math.round(Number(transit.eta_minutes ?? 0)));
  const rawPct =
    transit.progress_pct != null ? Number(transit.progress_pct) : Number(transit.progress || 0) * 100;
  const progressPct = Math.max(0, Math.min(100, Math.round(Number.isFinite(rawPct) ? rawPct : 0)));
  const title = `${modeLabel}前往 ${toName}${phaseLabel ? ` · ${phaseLabel}` : ""}`;
  return {
    icon: meta.icon,
    modeKey,
    modeLabel,
    fromName,
    toName,
    phaseLabel,
    etaMin,
    progressPct,
    title,
    displayTitle: `${meta.icon} ${title}`,
  };
}

/**
 * 判断当前场景是否应保留「进屋平面 / 展开平面」入口按钮（#13 多地点室内平面图）。
 */
export function shouldShowSceneIndoorButton(snap) {
  if (!snap || snap.status === "commuting") return false;
  if (snap.has_indoor_floorplan || snap.indoor_space_id) return true;
  if (String(snap.indoor_or_outdoor || "").toLowerCase() === "indoor") return true;
  const kind = String(snap.place_kind || snap.kind || "").toLowerCase();
  return INDOOR_CAPABLE_KINDS.has(kind);
}

const MOOD_LABELS = {
  focused: "专注",
  calm: "平静",
  smile: "愉悦",
  shy: "微赧",
  thinking: "思索",
  tired: "微倦",
  warm: "暖意",
};

const MOOD_ORDER = ["focused", "calm", "smile", "shy", "thinking", "tired", "warm"];

export function skyPalette(solar) {
  switch (String(solar || "").trim().toLowerCase()) {
    case "dawn":
      return {
        top: "var(--mc-vn-sky-dawn-top, #485d7d)",
        mid: "var(--mc-vn-sky-dawn-mid, #bf8f7e)",
        bot: "var(--mc-vn-sky-dawn-bot, #ecc6a7)",
        accent: "var(--mc-vn-sky-dawn-accent, #f8d8a8)",
      };
    case "morning":
      return {
        top: "var(--mc-vn-sky-morning-top, #5a82a6)",
        mid: "var(--mc-vn-sky-morning-mid, #9cb9cf)",
        bot: "var(--mc-vn-sky-morning-bot, #e5ded0)",
        accent: "var(--mc-vn-sky-morning-accent, #fff3d1)",
      };
    case "dusk":
    case "sunset":
      return {
        top: "var(--mc-vn-sky-dusk-top, #272d4d)",
        mid: "var(--mc-vn-sky-dusk-mid, #854c57)",
        bot: "var(--mc-vn-sky-dusk-bot, #d89566)",
        accent: "var(--mc-vn-sky-dusk-accent, #ffd296)",
      };
    case "blue_hour":
    case "twilight":
      return {
        top: "var(--mc-vn-sky-blue-top, #141e3c)",
        mid: "var(--mc-vn-sky-blue-mid, #2c4373)",
        bot: "var(--mc-vn-sky-blue-bot, #5f7aa8)",
        accent: "var(--mc-vn-sky-blue-accent, #f7d08a)",
      };
    case "night":
      return {
        top: "var(--mc-vn-sky-night-top, #0b1222)",
        mid: "var(--mc-vn-sky-night-mid, #17243f)",
        bot: "var(--mc-vn-sky-night-bot, #263654)",
        accent: "var(--mc-vn-sky-night-accent, #f5c978)",
      };
    default:
      return {
        top: "var(--mc-vn-sky-day-top, #4c6a8a)",
        mid: "var(--mc-vn-sky-day-mid, #8ca4b8)",
        bot: "var(--mc-vn-sky-day-bot, #dad1c1)",
        accent: "var(--mc-vn-sky-day-accent, #f7deb0)",
      };
  }
}

/**
 * 极简建筑线稿明信片背景（无任何诡异人物纸片！）
 */
function renderEditorialArchitectureBackdrop(backdropKey, solarPhase) {
  const sky = skyPalette(solarPhase);
  const line = "rgba(255, 250, 240, 0.22)";
  const lineStrong = "rgba(255, 250, 240, 0.36)";
  let motif = "";

  if (String(backdropKey || "").includes("apartment") || String(backdropKey || "").includes("hotel")) {
    motif = `
      <path d="M180 560 V190 A130 130 0 0 1 440 190 V560 M840 560 V190 A130 130 0 0 1 1100 190 V560" fill="none" stroke="${lineStrong}" stroke-width="2" />
      <line x1="310" y1="70" x2="310" y2="560" stroke="${line}" stroke-width="1.4" />
      <line x1="970" y1="70" x2="970" y2="560" stroke="${line}" stroke-width="1.4" />
      <line x1="120" y1="560" x2="1160" y2="560" stroke="${lineStrong}" stroke-width="1.6" />
    `;
  } else if (String(backdropKey || "").includes("cafe")) {
    motif = `
      <path d="M120 620 V280 A220 190 0 0 1 560 280 V620 M720 620 V280 A220 190 0 0 1 1160 280 V620" fill="none" stroke="${lineStrong}" stroke-width="1.8" />
      <ellipse cx="640" cy="595" rx="260" ry="38" fill="none" stroke="${line}" stroke-width="1.5" />
    `;
  } else if (String(backdropKey || "").includes("park") || String(backdropKey || "").includes("garden") || String(backdropKey || "").includes("pier")) {
    motif = `
      <path d="M0 475 Q320 420 640 462 T1280 448" fill="none" stroke="${lineStrong}" stroke-width="1.8" />
      <path d="M0 535 Q360 492 720 526 T1280 512" fill="none" stroke="${line}" stroke-width="1.2" stroke-dasharray="8 8" />
      <path d="M460 660 L600 470 M820 660 L680 470" fill="none" stroke="${line}" stroke-width="1.5" />
    `;
  } else {
    motif = `
      <polygon points="210,190 640,94 1070,190" fill="none" stroke="${lineStrong}" stroke-width="2" />
      <line x1="210" y1="190" x2="1070" y2="190" stroke="${lineStrong}" stroke-width="1.6" />
      ${[270, 390, 510, 770, 890, 1010]
        .map((x) => `<line x1="${x}" y1="196" x2="${x}" y2="520" stroke="${line}" stroke-width="1.6" />`)
        .join("")}
      <path d="M565 520 V305 A75 75 0 0 1 715 305 V520" fill="none" stroke="${lineStrong}" stroke-width="2" />
      <line x1="120" y1="520" x2="1160" y2="520" stroke="${lineStrong}" stroke-width="1.6" />
    `;
  }

  return `
    <svg viewBox="0 0 1280 720" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <linearGradient id="mcEdSky" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${sky.top}" />
          <stop offset="56%" stop-color="${sky.mid}" />
          <stop offset="100%" stop-color="${sky.bot}" />
        </linearGradient>
        <radialGradient id="mcEdHalo" cx="50%" cy="38%" r="48%">
          <stop offset="0%" stop-color="${sky.accent}" stop-opacity="0.24" />
          <stop offset="100%" stop-color="${sky.accent}" stop-opacity="0" />
        </radialGradient>
      </defs>
      <rect width="1280" height="720" fill="url(#mcEdSky)" />
      <rect width="1280" height="720" fill="url(#mcEdHalo)" />
      ${motif}
    </svg>
  `;
}

export class VnSceneStage {
  constructor(dom, callbacks = {}) {
    this.dom = dom;
    this.callbacks = callbacks;
    this.state = null;

    this._particles = [];
    this._raf = null;
    this._running = false;
    this._lastTime = 0;

    for (let i = 0; i < 48; i++) {
      this._particles.push({
        x: Math.random(),
        y: Math.random(),
        speed: 0.1 + Math.random() * 0.24,
        size: 1.4 + Math.random() * 2.6,
        drift: (Math.random() - 0.5) * 0.14,
        alpha: 0.32 + Math.random() * 0.48,
      });
    }

    // #13 Multi-place indoor floorplan: intercept #btn-scene-indoor when current place
    // has no floorplan yet so one click synthesizes & switches instantly (<5ms, 0 tokens).
    if (this.dom.btnSceneIndoor && typeof this.dom.btnSceneIndoor.addEventListener === "function") {
      this.dom.btnSceneIndoor.addEventListener("click", async (ev) => {
        const snap = this.state?.scene_snapshot;
        if (!snap || snap.status === "commuting") return;
        const hasFloorplan = Boolean(snap.has_indoor_floorplan || snap.indoor_space_id);
        if (hasFloorplan || !snap.place_id) return;
        ev?.stopImmediatePropagation?.();
        ev?.preventDefault?.();
        this.dom.btnSceneIndoor.disabled = true;
        try {
          await ensureAndSwitchToPlaceIndoor(snap.place_id, {
            apiClient: this.callbacks.apiClient || apiClient,
            store: this.callbacks.store || store,
          });
        } finally {
          this.dom.btnSceneIndoor.disabled = false;
        }
      });
    }
  }

  _currentActiveView() {
    return (this.callbacks?.store || store)?.state?.activeView || this.state?.activeView || "";
  }

  startWeatherLoop() {
    this._weatherLoopWanted = true;
    this._bindVisibilityGuard();
    if (this._running) return;
    if (typeof document !== "undefined" && document.hidden) return;
    const view = this._currentActiveView();
    if (view && view !== "scene") return;
    this._running = true;
    this._lastTime = typeof performance !== "undefined" ? performance.now() : Date.now();
    const tick = (now) => {
      if (!this._running) return;
      const curView = this._currentActiveView();
      if ((typeof document !== "undefined" && document.hidden) || (curView && curView !== "scene")) {
        this._pauseWeatherRafOnly();
        return;
      }
      const dt = Math.min(0.05, Math.max(0, (now - this._lastTime) / 1000));
      this._lastTime = now;
      this._renderWeatherCanvas(dt);
      this._raf = requestAnimationFrame(tick);
    };
    this._raf = requestAnimationFrame(tick);
  }

  _pauseWeatherRafOnly() {
    this._running = false;
    if (this._raf) {
      cancelAnimationFrame(this._raf);
      this._raf = null;
    }
  }

  _bindVisibilityGuard() {
    if (this._boundVis || typeof document === "undefined" || typeof document.addEventListener !== "function") return;
    this._boundVis = () => {
      const curView = this._currentActiveView();
      if (document.hidden) {
        this._pauseWeatherRafOnly();
      } else if (this._weatherLoopWanted && (!curView || curView === "scene")) {
        this.startWeatherLoop();
      }
    };
    document.addEventListener("visibilitychange", this._boundVis, { passive: true });
  }

  stopWeatherLoop() {
    this._weatherLoopWanted = false;
    this._pauseWeatherRafOnly();
  }

  destroy() {
    this.stopWeatherLoop();
    if (this._boundVis && typeof document !== "undefined") {
      document.removeEventListener?.("visibilitychange", this._boundVis);
      this._boundVis = null;
    }
  }

  render(state) {
    this.state = state;
    if (state?.activeView && state.activeView !== "scene") {
      this._pauseWeatherRafOnly();
      return;
    }
    this._renderSceneStage(state);
    this._renderSceneDrawer(state);
    if (this._weatherLoopWanted && !this._running && (typeof document === "undefined" || !document.hidden)) {
      this.startWeatherLoop();
    }
  }

  _renderSceneStage(state) {
    const snap = state?.scene_snapshot;
    if (!snap || !this.dom.stage) return;

    const solar = snap.solar_phase || "afternoon";
    const indoorFlag = snap.indoor_or_outdoor || "indoor";
    const transitBadge = formatSceneTransitBadge(snap);
    const isCommuting = Boolean(transitBadge);
    this.dom.stage.dataset.solar = solar;
    this.dom.stage.dataset.indoor = indoorFlag;
    this.dom.stage.dataset.commuting = isCommuting ? "true" : "false";

    const rawBackdrop = state.scene_art?.has_art === false ? "" : String(snap.backdrop_url || "").trim();
    const safeBackdrop =
      rawBackdrop && (!apiClient.isDashboardHost || /^(?:data:|blob:|https?:\/\/)/i.test(rawBackdrop))
        ? rawBackdrop
        : "";
    const artSrc = state.resolvedSceneArtSrc || safeBackdrop || "";
    const hasAiArt = Boolean(artSrc);
    const generating = Boolean(state.sceneArtGenerating);
    this.dom.stage.classList.toggle("has-scene-art", hasAiArt);

    // 1. 全屏背景：有 AI 生成场景图时渲染「柔和氛围衬底 + 完整画幅/铺满画布」双层结构，否则呈现建筑线稿明信片
    if (this.dom.backdrop) {
      const transitKey = isCommuting
        ? `${transitBadge.modeKey}|${snap.transit?.transit_phase || ""}|${snap.transit?.to_place_id || ""}`
        : "";
      const key = `${artSrc}|${snap.backdrop_key || "warm_apartment"}|${solar}|${transitKey}`;
      if (this.dom.backdrop.dataset.renderedKey !== key) {
        this.dom.backdrop.dataset.renderedKey = key;
        if (hasAiArt) {
          this.dom.backdrop.innerHTML = `
            <img class="mc-scene-art-matte" src="${esc(artSrc)}" alt="" aria-hidden="true" draggable="false" />
            <img class="mc-scene-art-img" src="${esc(artSrc)}" alt="${esc(transitBadge ? transitBadge.title : snap.place_name || "此刻场景画作")}" draggable="false" />
          `;
        } else {
          this.dom.backdrop.innerHTML = renderEditorialArchitectureBackdrop(
            snap.backdrop_key || "warm_apartment",
            solar
          );
        }
      }
    }

    // 2. 顶部场景地点胶囊（#12 通勤时动态切换为实时旅途徽标与进度）
    if (this.dom.placeName) {
      this.dom.placeName.textContent = transitBadge
        ? transitBadge.displayTitle
        : snap.place_name || "未知地点";
    }
    if (this.dom.placeMeta) {
      const w = snap.weather || {};
      const tempText = Number.isFinite(w.temperature_c) ? `${w.temperature_c}°C` : "";
      if (transitBadge) {
        const originTag = transitBadge.fromName ? `自 ${transitBadge.fromName}` : snap.city || "旅途中";
        const etaTag = transitBadge.etaMin > 0 ? ` · 约 ${transitBadge.etaMin} 分钟` : "";
        this.dom.placeMeta.innerHTML = `
          <span>${esc(originTag)}</span>
          <span>·</span>
          <span>进度 ${transitBadge.progressPct}%${esc(etaTag)}</span>
          <span>·</span>
          <span>${esc(w.condition || "晴")} ${esc(tempText)}</span>
          <span>·</span>
          <span>${esc(snap.local_time_label || "")}</span>
        `;
      } else {
        const envTag = indoorFlag === "indoor" ? "室内" : "室外";
        const roomTag = snap.room_name ? ` · ${snap.room_name}` : "";
        this.dom.placeMeta.innerHTML = `
          <span>${esc(snap.city || "")}${esc(roomTag)}</span>
          <span>·</span>
          <span>${esc(envTag)}</span>
          <span>·</span>
          <span>${esc(w.condition || "晴")} ${esc(tempText)}</span>
          <span>·</span>
          <span>${esc(snap.local_time_label || "")}</span>
        `;
      }
    }

    if (this.dom.btnSceneIndoor) {
      const hasFloorplan = Boolean(snap.has_indoor_floorplan || snap.indoor_space_id);
      this.dom.btnSceneIndoor.hidden = !shouldShowSceneIndoorButton(snap);
      this.dom.btnSceneIndoor.title = hasFloorplan
        ? "查看当前地点室内平面图"
        : "秒速展开当前地点室内平面图";
    }

    // 顶部生图 Split Pill 按钮文案联动
    if (this.dom.btnGenerateArt) {
      this.dom.btnGenerateArt.disabled = generating;
      const fullLbl = generating
        ? "后台绘制中…"
        : hasAiArt
        ? "重新绘景"
        : "生成此刻场景图";
      const shortLbl = generating
        ? "绘景中…"
        : hasAiArt
        ? "重绘"
        : "绘景";
      this.dom.btnGenerateArt.innerHTML = `✨ <span class="mc-art-label-full">${fullLbl}</span><span class="mc-art-label-short">${shortLbl}</span>`;
    }
    if (this.dom.btnCustomArtTrigger) {
      this.dom.btnCustomArtTrigger.disabled = generating;
    }

    // 3. 中央明信片前景（仅当未生成 AI 实景图时展示雅致植物明信片）
    const mood = snap.mood || snap.character_layer?.sprite_mood || "focused";
    const roleName = snap.role_name || state.world?.role_name || "你的伙伴";
    const avatarSrc = resolveSafeAvatarSrc(state, snap, apiClient);

    if (this.dom.charLayer) {
      const w = snap.weather || {};
      const tempText = Number.isFinite(w.temperature_c) ? `${w.temperature_c}°C` : "";
      const stampText = transitBadge
        ? `${transitBadge.modeLabel}途中 · 进度 ${transitBadge.progressPct}% · ${w.condition || ""} ${tempText}`
        : `${snap.city || ""} · ${w.condition || ""} ${tempText}`;
      const cardTitle = transitBadge ? transitBadge.displayTitle : snap.place_name || "";
      const quoteText = `“${snap.status_line || snap.activity || "微风安静地拂过这里。"}”`;
      const structSig = `${hasAiArt ? "art" : "postcard"}|${generating ? "gen" : "idle"}|${roleName}|${avatarSrc}|${snap.role_id || ""}|${snap.place_id || ""}`;
      if (this.dom.charLayer.dataset.sig !== structSig) {
        this.dom.charLayer.dataset.sig = structSig;
        if (hasAiArt) {
          this.dom.charLayer.innerHTML = `<div class="mc-live2d-mount" data-live2d-slot="${esc(snap.role_id || "default")}" hidden></div>`;
        } else {
          const portraitHtml = avatarSrc
            ? `<img src="${esc(avatarSrc)}" alt="${esc(roleName)}" class="mc-postcard-avatar-img" />`
            : `<span class="mc-postcard-avatar-mono">${esc(roleMonogram(roleName))}</span>`;

          this.dom.charLayer.innerHTML = `
            <div class="mc-live2d-mount" data-live2d-slot="${esc(snap.role_id || "default")}" hidden></div>
            <div class="mc-editorial-postcard">
              <div class="mc-postcard-frame">
                <div class="mc-postcard-portrait">${portraitHtml}</div>
                <div class="mc-postcard-meta">
                  <div class="mc-postcard-stamp">${esc(stampText)}</div>
                  <div class="mc-postcard-place">${esc(cardTitle)}</div>
                  <p class="mc-postcard-quote">${esc(quoteText)}</p>
                  <div class="mc-postcard-cta-row">
                    <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-postcard-generate-art" ${generating ? "disabled" : ""}>
                      ${generating
                        ? '✨ <span class="mc-postcard-cta-full">正在调用生图绘制…</span><span class="mc-postcard-cta-short">绘制中…</span>'
                        : '✨ <span class="mc-postcard-cta-full">调用生图绘制此刻场景</span><span class="mc-postcard-cta-short">绘制此刻场景</span>'}
                    </button>
                    <button type="button" class="mc-btn mc-btn-sm" id="btn-postcard-custom-art" ${generating ? "disabled" : ""}>
                      🎨 <span class="mc-postcard-cta-full">定制画面需求</span><span class="mc-postcard-cta-short">定制需求</span>
                    </button>
                  </div>
                </div>
              </div>
            </div>
          `;
          this.dom.charLayer
            .querySelector("#btn-postcard-generate-art")
            ?.addEventListener("click", () => this.callbacks.onGenerateSceneArt?.({ force: false }));
          this.dom.charLayer
            .querySelector("#btn-postcard-custom-art")
            ?.addEventListener("click", () => this.callbacks.onOpenCustomSceneArt?.());
        }
      } else if (!hasAiArt) {
        const stampEl = this.dom.charLayer.querySelector?.(".mc-postcard-stamp");
        const placeEl = this.dom.charLayer.querySelector?.(".mc-postcard-place");
        const quoteEl = this.dom.charLayer.querySelector?.(".mc-postcard-quote");
        if (stampEl && stampEl.textContent !== stampText) stampEl.textContent = stampText;
        if (placeEl && placeEl.textContent !== cardTitle) placeEl.textContent = cardTitle;
        if (quoteEl && quoteEl.textContent !== quoteText) quoteEl.textContent = quoteText;
      }
    }

    // 4. 底部玻璃叙事卡片（私聊上下文同步 + 同行陪伴）
    this._renderMiniAvatar(this.dom.speakerAvatar, avatarSrc, roleName);
    if (this.dom.speakerName) this.dom.speakerName.textContent = roleName;
    if (this.dom.moodPill) {
      const lm = snap.live_mood;
      const synced = Boolean(lm && lm.synced && !lm.manual_override);
      this.dom.moodPill.textContent = snap.mood_label || MOOD_LABELS[mood] || "平静";
      this.dom.moodPill.classList.toggle("is-live-synced", synced);
      this.dom.moodPill.title = lm?.mood_summary
        ? `${synced ? "已实时同步陪伴心情：" : "当前心情参考："}${lm.mood_summary}（点击查看详情）`
        : "点击查看情绪与陪伴心情详情";
    }

    const coPresent = Boolean(snap.co_present);
    if (this.dom.presenceStatus) {
      if (transitBadge) {
        this.dom.presenceStatus.textContent = coPresent
          ? `同行旅途中 · ${transitBadge.title}`
          : `正在关注旅途 · ${transitBadge.title}`;
      } else {
        this.dom.presenceStatus.textContent = coPresent
          ? `同行陪伴中 · ${snap.place_name || ""}`
          : `正在悄悄看 · ${snap.place_name || ""}`;
      }
    }
    if (this.dom.presenceCta) {
      this.dom.presenceCta.hidden = state.scope === "group";
      this.dom.presenceCta.textContent = coPresent ? "👀 回到旁观" : "🚶 过去陪伴";
      this.dom.presenceCta.dataset.nextAction = coPresent ? "observe" : "join";
    }
    const sync = this.dom.btnSceneSync;
    if (sync) sync.hidden = state.scope !== "private" || !state.world?.role_id || !state.world?.world_id || !snap.place_id;
    if (this.dom.chatBindBadge) {
      const bind = state.scope === "private" ? state.private_chat_binding : null;
      const bound = Boolean(bind?.bound);
      this.dom.chatBindBadge.hidden = !bound;
      this.dom.chatBindBadge.textContent = bound ? bind.badge_label || "🔗 已绑定私聊会话" : "";
    }

    if (this.dom.speechText) {
      const latestLog = (snap.place_logs || []).find((l) => l && l.place_id === snap.place_id && l.slice_text);
      this.dom.speechText.textContent =
        snap.status_line || latestLog?.slice_text || snap.activity || "此刻光线正好，微风安静地拂过这里。";
    }
  }

  _renderSceneDrawer(state) {
    if (!this.dom.drawer || !this.dom.drawerBody) return;
    const snap = state?.scene_snapshot;
    const placeId = snap?.place_id;
    const placeName = (snap?.place_name || "当前地点").replace(/\s*\([^)]*\)/g, "");

    this.dom.drawer.classList.toggle("is-collapsed", !state.sceneDrawerOpen);
    if (this.dom.btnToggleDrawer) {
      this.dom.btnToggleDrawer.classList.toggle("is-active", Boolean(state.sceneDrawerOpen));
      this.dom.btnToggleDrawer.setAttribute("aria-expanded", String(Boolean(state.sceneDrawerOpen)));
    }
    if (this.dom.drawerTitle) {
      const transitBadge = formatSceneTransitBadge(snap);
      this.dom.drawerTitle.textContent = transitBadge
        ? `${transitBadge.toName} · 旅途与场景记录`
        : `${placeName} · 场景记录`;
    }

    const tab = state.sceneDrawerTab || "logs";
    this.dom.drawer.querySelectorAll("[data-scene-tab]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.getAttribute("data-scene-tab") === tab);
    });

    if (tab === "logs") {
      // 严格 place_id 隔离：绝不允许其他地点的日志串入！
      const logs = (snap?.place_logs || []).filter((l) => l && l.place_id === placeId);
      if (!logs.length) {
        this.dom.drawerBody.innerHTML = `<p class="mc-hint">「${esc(placeName)}」暂时还没有独立场景记录，到达或同步到此地后会自动归档于此。</p>`;
        return;
      }
      this.dom.drawerBody.innerHTML = logs
        .map(
          (log) => `
          <article class="mc-scene-log-card">
            <div class="mc-scene-log-meta">
              <span>${esc(log.time_label || String(log.arrived_at || "").slice(11, 16) || "此刻")}</span>
              <span>${esc(log.weather_summary || "")}</span>
            </div>
            <div class="mc-scene-log-summary">${esc(log.summary || "")}</div>
            ${log.slice_text ? `<div class="mc-scene-log-slice">“${esc(log.slice_text)}”</div>` : ""}
          </article>
        `
        )
        .join("");
      return;
    }

    if (tab === "photos") {
      const photos = (state.photo_pins || []).filter(
        (p) => p && p.place_id === placeId && (p.thumb_ref || p.data_url)
      );
      if (!photos.length) {
        this.dom.drawerBody.innerHTML = `
          <div class="mc-empty-gallery">
            <p class="mc-hint">「${esc(placeName)}」还没有实景照片。</p>
            <div class="mc-action-row" style="margin-top:4px;">
              <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-drawer-add-photo">📷 钉一张照片</button>
              <button type="button" class="mc-btn mc-btn-sm" id="btn-drawer-sync-photos">🔄 同步生活照</button>
            </div>
          </div>
        `;
        this.dom.drawerBody
          .querySelector("#btn-drawer-add-photo")
          ?.addEventListener("click", () => this.callbacks.onOpenAddPhoto?.(placeId));
        this.dom.drawerBody
          .querySelector("#btn-drawer-sync-photos")
          ?.addEventListener("click", () => this.callbacks.onSyncCompanionPhotos?.(placeId));
        return;
      }
      this.dom.drawerBody.innerHTML = photos
        .map((pin) => {
          const src = resolvePhotoSrc(pin, apiClient, store.target);
          return `
          <button type="button" class="mc-polaroid-mini" data-open-pin="${esc(pin.pin_id)}" style="width:100%;">
            <div class="mc-polaroid-thumb${src ? "" : " is-photo-fallback"}">
              ${
                src
                  ? `<img src="${esc(src)}" alt="${esc(pin.caption || "")}" loading="lazy" />`
                  : `<span class="mc-ml-photo-fallback" aria-hidden="true">📷</span>`
              }
              <span class="mc-polaroid-date">${esc(String(pin.taken_at || "").slice(0, 10))}</span>
            </div>
            <div class="mc-polaroid-caption">${esc(pin.caption || "")}</div>
          </button>
        `;
        })
        .join("");
      this.dom.drawerBody.querySelectorAll("[data-open-pin]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const pin = photos.find((p) => p.pin_id === btn.getAttribute("data-open-pin"));
          if (pin) this.callbacks.onOpenPhoto?.(pin);
        });
      });
      return;
    }

    // memories tab: 融合本地地点记忆胶囊 + 「我会牢牢记住你」真实记忆桥接 (GET /api/scene/memories)
    const mems = state.scope === "group" ? [] : mergeMemories(state.memory_capsules, state.place_memories)
      .filter(memory => (memory.place_id || memory.metadata?.geo_place_id) === placeId);
    if (!mems.length) {
      this.dom.drawerBody.innerHTML = `
        <p class="mc-hint">「${esc(placeName)}」还没有封存的记忆胶囊，与伙伴在这里的对话与共同片段也会自动汇聚于此。</p>
        <button type="button" class="mc-btn mc-btn-quiet mc-btn-sm" id="btn-drawer-add-mem">💌 封存此地记忆</button>
      `;
      this.dom.drawerBody
        .querySelector("#btn-drawer-add-mem")
        ?.addEventListener("click", () => this.callbacks.onOpenAddMemory?.(placeId));
      return;
    }
    this.dom.drawerBody.innerHTML = mems
      .map((m, idx) => {
        const isLive = m.source === "memory_companion";
        const bodyTxt = m.summary || m.content || "";
        const locTag = [m.place_name || placeName, m.room_name].filter(Boolean).join(" · ");
        return `
        <button type="button" class="mc-memory-card mc-memory-card-btn${isLive ? " is-live-memory" : ""}" data-scene-mem-idx="${idx}">
          <div class="mc-memory-head-row">
            <div class="mc-memory-title">${esc(m.title || (isLive ? "共度记忆" : "地点记忆"))}</div>
            ${isLive ? `<span class="mc-badge mc-badge-ok">🧠 记忆联动</span>` : ""}
          </div>
          <div class="mc-memory-text">${esc(bodyTxt)}</div>
          <div class="mc-memory-foot">
            <span>${esc(locTag)}${m.emotion ? ` · ${esc(m.emotion)}` : ""}</span>
            <span>${esc(String(m.created_at || "").slice(0, 10))}</span>
          </div>
        </button>
      `;
      })
      .join("");
    this.dom.drawerBody.querySelectorAll("[data-scene-mem-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mem = mems[Number(btn.getAttribute("data-scene-mem-idx"))];
        if (mem) this.callbacks.onOpenMemoryDetail?.(mem);
      });
    });
  }

  _renderMiniAvatar(el, src, roleName) {
    if (!el) return;
    const mono = roleMonogram(roleName);
    const cleanSrc = typeof src === "string" ? src.trim() : "";
    const existingImg = el.querySelector("img.mc-avatar-img");
    if (cleanSrc && el.dataset.avatarSrc === cleanSrc && existingImg) return;
    const sig = `${cleanSrc}|${mono}`;
    if (!cleanSrc && el.dataset.avatarSig === sig && !existingImg) return;
    el.dataset.avatarSig = sig;
    const reqToken = String((Number(el.dataset.avatarReq || 0) || 0) + 1);
    el.dataset.avatarReq = reqToken;
    if (!cleanSrc) {
      delete el.dataset.avatarSrc;
      el.textContent = mono;
      return;
    }
    if (existingImg) {
      delete el.dataset.avatarSrc;
      el.textContent = mono;
    }
    const preloader = new Image();
    const commit = () => {
      if (el.dataset.avatarReq !== reqToken) return;
      el.dataset.avatarSrc = cleanSrc;
      el.textContent = "";
      const img = document.createElement("img");
      img.className = "mc-avatar-img";
      img.alt = roleName || "角色头像";
      img.src = cleanSrc;
      img.addEventListener("error", () => {
        if (img.parentNode !== el || el.dataset.avatarReq !== reqToken) return;
        delete el.dataset.avatarSrc;
        el.textContent = mono;
      });
      el.appendChild(img);
      requestAnimationFrame(() => img.classList.add("is-loaded"));
    };
    const fallback = () => {
      if (el.dataset.avatarReq !== reqToken) return;
      delete el.dataset.avatarSrc;
      el.textContent = mono;
    };
    preloader.src = cleanSrc;
    if (typeof preloader.decode === "function") {
      preloader.decode().then(commit, () => {
        if (preloader.complete && preloader.naturalWidth > 0) commit();
        else fallback();
      });
    } else {
      preloader.onload = commit;
      preloader.onerror = fallback;
    }
  }

  _renderWeatherCanvas(dt) {
    const canvas = this.dom.weatherCanvas;
    if (!canvas || !this.state || this.state.activeView !== "scene") return;

    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const lite = Boolean(this.state.config?.lite_performance_mode);
    const dpr = Math.min(window.devicePixelRatio || 1, lite ? 1 : 1.75);
    const w = Math.round(rect.width);
    const h = Math.round(rect.height);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }

    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);
    if (lite) {
      ctx.restore();
      return;
    }

    const snap = this.state.scene_snapshot || {};
    const code = String(snap.weather?.code || "");
    const indoor = snap.indoor_or_outdoor === "indoor";
    const isSnow = code.includes("snow");
    const isRain = code.includes("rain") || code.includes("drizzle");

    for (const p of this._particles) {
      if (isSnow && !indoor) {
        p.y += p.speed * dt * 0.45;
        p.x += (p.drift + Math.sin(p.y * 8) * 0.04) * dt;
      } else if (isRain && !indoor) {
        p.y += p.speed * dt * 2.2;
        p.x -= 0.25 * dt;
      } else {
        p.y -= p.speed * dt * 0.09;
        p.x += Math.sin(p.y * 6) * 0.03 * dt;
      }

      if (p.y > 1.02) {
        p.y = -0.02;
        p.x = Math.random();
      } else if (p.y < -0.02) {
        p.y = 1.02;
        p.x = Math.random();
      }
      if (p.x < 0) p.x += 1;
      if (p.x > 1) p.x -= 1;

      const px = p.x * w;
      const py = p.y * h;
      if (isSnow && !indoor) {
        ctx.fillStyle = `rgba(255, 255, 255, ${p.alpha})`;
        ctx.beginPath();
        ctx.arc(px, py, p.size, 0, Math.PI * 2);
        ctx.fill();
      } else if (isRain && !indoor) {
        ctx.strokeStyle = `rgba(186, 218, 245, ${p.alpha * 0.7})`;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(px, py);
        ctx.lineTo(px - 4, py + 15);
        ctx.stroke();
      } else {
        ctx.fillStyle = `rgba(255, 232, 184, ${p.alpha * 0.36})`;
        ctx.beginPath();
        ctx.arc(px, py, p.size * 0.85, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    ctx.restore();
  }

  getNextMood(currentMood, hasLiveMood = false) {
    const order = hasLiveMood ? [...MOOD_ORDER, "auto"] : MOOD_ORDER;
    const idx = order.indexOf(currentMood);
    return order[(idx + 1) % order.length];
  }
}

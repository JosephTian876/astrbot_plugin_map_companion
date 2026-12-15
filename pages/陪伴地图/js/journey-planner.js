/**
 * 陪伴地图 v2.2 · 世界熟知度防剧透迷雾、多日旅程进度与下一站预约控制器
 * ----------------------------------------------------------------------------
 * - 3 档世界熟知度（all_known / mostly_known / fog_explore）统一判定与工坊选择器
 * - 多日旅程进度（行进中 · 第 1/5 天）与短程预计抵达（预计 18 分钟抵达）清晰区分
 * - 预约下一站（queued_next_place_id）与到站自动续程提示卡片
 * - 全部使用内联矢量 SVG 图标，杜绝 Windows 缺字方块 □
 */

export function stopSelection(state) {
  const snap = state.scene_snapshot || {};
  const presence = state.presence || {};
  const prompt = snap.pending_arrival_prompt;
  return {
    queue_revision: snap.queue_revision ?? presence.queue_revision ?? "",
    expected_next_place_id: snap.queued_next_place_id ?? presence.queued_next_place_id ?? "",
    journey_id: snap.transit?.journey_id || presence.transit?.journey_id || prompt?.journey_id || "",
    ...(prompt?.prompt_revision ? { prompt_revision: prompt.prompt_revision } : {}),
  };
}

export function journeySignature(state) {
  const snap = state.scene_snapshot || {};
  return JSON.stringify([state.scope, state.world?.role_id, state.world?.world_id, snap.place_id,
    snap.status, snap.transit?.to_place_id, snap.transit?.active_leg_mode, stopSelection(state)]);
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export const FAMILIARITY_MODES = Object.freeze([
  {
    id: "all_known",
    title: "全部熟知",
    badge: "全图明朗",
    desc: "地图上所有地点清晰可见，伙伴对整片区域了如指掌。",
  },
  {
    id: "mostly_known",
    title: "大致熟知 · 默认",
    badge: "经典平衡",
    desc: "熟悉常去之地，仅将远处听闻的角落笼罩在轻柔薄雾里。",
  },
  {
    id: "fog_explore",
    title: "未知探索",
    badge: "防剧透模式",
    desc: "仅点亮已抵达之地，到站自动解锁新地标，聊天严防剧透未访之处。",
  },
]);

const JOURNEY_ICONS = Object.freeze({
  pin: '<path d="M8 2.2c-2.3 0-4.2 1.8-4.2 4.1 0 3 4.2 7.5 4.2 7.5s4.2-4.5 4.2-7.5C12.2 4 10.3 2.2 8 2.2z" /><circle cx="8" cy="6.2" r="1.5" />',
  compass: '<circle cx="8" cy="8" r="5.8" /><polygon points="10.4,5.6 9,9.2 5.6,10.4 7,6.8" />',
  fog: '<path d="M3 7.5h10M4.5 10.5h7M2.5 5h6.5" />',
  calendar: '<rect x="2.5" y="3.5" width="11" height="10" rx="1.6" /><path d="M5.5 2v3M10.5 2v3M2.5 6.8h11" />',
  arrow: '<path d="M3.5 8h9M9 4.8L12.5 8 9 11.2" />',
  check: '<path d="M3.2 8.4l3.1 3.1 6.5-6.8" />',
});

export function renderJourneySvgIcon(name = "pin", size = 14) {
  const path = JOURNEY_ICONS[name] || JOURNEY_ICONS.pin;
  return `<svg class="mc-inline-ico" viewBox="0 0 16 16" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
}

/**
 * 统一判定某个地点当前是否处于「待探索迷雾」状态。
 */
export function isPlaceUndiscovered(place, world, showFog = true) {
  if (!place || !showFog) return false;
  const mode = String(world?.world_familiarity || "mostly_known").trim().toLowerCase();
  if (mode === "all_known") return false;
  if (place.fog_state === "home") return false;
  const discList = Array.isArray(world?.discovered_place_ids) ? world.discovered_place_ids : [];
  if (discList.includes(place.place_id)) return false;
  if (mode === "fog_explore") {
    return true;
  }
  return place.fog_state === "heard" || place.fog_state === "hidden";
}

export function countDiscoveredPlaces(places = [], world = null) {
  const list = Array.isArray(places) ? places : [];
  const mode = String(world?.world_familiarity || "mostly_known").trim().toLowerCase();
  const modeMeta = FAMILIARITY_MODES.find((m) => m.id === mode) || FAMILIARITY_MODES[1];
  const discovered = list.filter((p) => !isPlaceUndiscovered(p, world, true)).length;
  return {
    discovered,
    total: list.length,
    mode,
    label: modeMeta.title,
  };
}

/**
 * 解析在途行程进度，清晰区分「行进中 · 第 1/5 天」与「预计 18 分钟抵达」及路线预估。
 */
export function formatJourneyProgress(transit) {
  if (!transit || typeof transit !== "object") {
    return {
      active: false,
      isMultiDay: false,
      currentDay: 1,
      totalDays: 1,
      pct: 0,
      pillText: "",
      estimateText: "",
      compactLabel: "",
    };
  }
  const pct = clamp(Number(transit.progress_pct ?? transit.progress ?? 0) || 0, 0, 1);
  const totalDays = Math.max(1, Math.round(Number(transit.total_days || 1)));
  const isMultiDay = Boolean(transit.is_multi_day) || totalDays > 1;
  const durationMin = Math.max(1, Math.round(Number(transit.duration_min || 10)));
  const remainingMin = Math.max(1, Math.ceil((1 - pct) * durationMin));

  if (isMultiDay) {
    const inferredDay = Math.max(1, Math.min(totalDays, Math.floor(pct * totalDays) + 1));
    const currentDay = Math.max(1, Math.min(totalDays, Math.round(Number(transit.current_day || inferredDay))));
    const pillText = String(transit.journey_progress_label || "").trim() || `行进中 · 第 ${currentDay}/${totalDays} 天`;
    const estimateText =
      String(transit.route_estimate_label || "").trim() ||
      `全程约 ${totalDays} 天（已完成 ${Math.round(pct * 100)}%）`;
    return {
      active: true,
      isMultiDay: true,
      currentDay,
      totalDays,
      pct,
      pillText,
      estimateText,
      compactLabel: `第 ${currentDay}/${totalDays} 天`,
    };
  }

  const pillText = String(transit.journey_progress_label || "").trim() || `预计 ${remainingMin} 分钟抵达`;
  const estimateText =
    String(transit.route_estimate_label || "").trim() ||
    `路线预估 · 约 ${durationMin} 分钟`;
  return {
    active: true,
    isMultiDay: false,
    currentDay: 1,
    totalDays: 1,
    pct,
    pillText,
    estimateText,
    compactLabel: pillText,
  };
}

/** 将路线预计耗时格式化为单行紧凑中文（>=90 分钟转为小时，避免侧栏「分钟」孤字换行）。 */
export function formatRouteDurationZh(durationMin) {
  const m = Number(durationMin);
  if (!Number.isFinite(m) || m <= 0) return "约 10 分钟";
  if (m >= 90) {
    const hours = Math.round((m / 60) * 10) / 10;
    const hText = Number.isInteger(hours) ? String(hours) : hours.toFixed(1).replace(/\.0$/, "");
    return `约 ${hText} 小时`;
  }
  const rounded = m >= 10 ? Math.round(m) : Math.round(m * 10) / 10;
  const mText = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1).replace(/\.0$/, "");
  return `约 ${mText} 分钟`;
}

/**
 * 渲染侧边栏多日行程副标签、预约下一站卡片与到站续程提示卡片。
 */
export function renderJourneyStatusAndQueue(state, callbacks = {}) {
  const snap = state?.scene_snapshot || {};
  const places = Array.isArray(state?.places) ? state.places : [];
  const transit = snap.transit || null;
  const progress = formatJourneyProgress(transit);

  // 1. 路线预估副标签（明确区分已行进天数 / 路线总预估）
  const estEl = document.getElementById("sidebar-transit-estimate");
  if (estEl) {
    if (progress.active) {
      estEl.textContent = progress.estimateText;
      estEl.hidden = false;
    } else {
      estEl.textContent = "";
      estEl.hidden = true;
    }
  }

  // 2. 到站自动续程提示卡片（已抵达 <目的地>，是否继续前往预约的下一站 <下一站>？）
  const selection = stopSelection(state);
  const signature = journeySignature(state);
  const promptHost = document.getElementById("sidebar-arrival-prompt");
  const prompt = snap.pending_arrival_prompt;
  if (promptHost && promptHost._mcJourney !== signature) {
    promptHost._mcJourney = signature;
    if (state.scope !== "group" && prompt?.next_place_id) {
      const msg =
        prompt.message ||
        `已抵达 ${prompt.arrived_place_name || snap.place_name || "目的地"}，是否继续前往预约的下一站 ${prompt.next_place_name || "下一站"}？`;
      promptHost.hidden = false;
      promptHost.innerHTML = `
        <div class="mc-arrival-prompt-card">
          <div class="mc-arrival-prompt-title">${renderJourneySvgIcon("compass", 14)} 下一站续程提醒</div>
          <p class="mc-arrival-prompt-text">${esc(msg)}</p>
          <div class="mc-action-row" style="margin-top:8px;">
            <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-arrival-action="continue">
              ${renderJourneySvgIcon("arrow", 13)} 继续前往 ${esc(prompt.next_place_name || "下一站")}
            </button>
            <button type="button" class="mc-btn mc-btn-quiet mc-btn-sm" data-arrival-action="dismiss">暂留此处</button>
          </div>
        </div>
      `;
      promptHost.querySelector('[data-arrival-action="continue"]')?.addEventListener("click", () => {
        callbacks.onRespondArrivalPrompt?.("continue", prompt.next_place_id, selection);
      });
      promptHost.querySelector('[data-arrival-action="dismiss"]')?.addEventListener("click", () => {
        callbacks.onRespondArrivalPrompt?.("dismiss", prompt.next_place_id, selection);
      });
    } else {
      promptHost.hidden = true;
      promptHost.innerHTML = "";
    }
  }

  // 3. 已预约下一站状态条（在途或停留时均可预约与取消）
  const queueHost = document.getElementById("sidebar-queued-next-card");
  const queuedId = selection.expected_next_place_id;
  if (queueHost && queueHost._mcJourney !== signature) {
    queueHost._mcJourney = signature;
    if (state.scope !== "group" && queuedId && !(prompt && prompt.next_place_id)) {
      const queuedPlace = places.find((p) => p.place_id === queuedId);
      const qName = snap.queued_next_place_name || queuedPlace?.name || queuedId;
      const isCommuting = Boolean(snap.transit || snap.presence_state === "commuting");
      queueHost.hidden = false;
      queueHost.innerHTML = `
        <div class="mc-queued-next-card">
          <div class="mc-queued-next-info">
            <span class="mc-badge mc-badge-accent">${renderJourneySvgIcon("pin", 12)} 已预约下一站</span>
            <strong class="mc-queued-next-name">${esc(qName)}</strong>
            <span class="mc-hint" style="font-size:11px;">${isCommuting ? "抵达当前目的地后将自动提醒续程" : "准备就绪，随时可以出发"}</span>
          </div>
          <div class="mc-queued-next-actions">
            ${
              !isCommuting
                ? `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-queue-depart="${esc(queuedId)}">出发</button>`
                : ""
            }
            <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-queue-clear="1" title="取消预约下一站">取消</button>
          </div>
        </div>
      `;
      queueHost.querySelector("[data-queue-depart]")?.addEventListener("click", () => {
        callbacks.onQueueNextStop?.(queuedId, { depart: true, selection });
      });
      queueHost.querySelector("[data-queue-clear]")?.addEventListener("click", () => {
        callbacks.onQueueNextStop?.(null, { clear: true, selection });
      });
    } else {
      queueHost.hidden = true;
      queueHost.innerHTML = "";
    }
  }
}

/**
 * 渲染「世界熟知度与防剧透迷雾」3 档选择器（挂载于世界工坊）。
 */
export function renderFamiliaritySelector(container, state, onChange) {
  if (!container) return;
  const world = state?.world || {};
  const places = Array.isArray(state?.places) ? state.places : [];
  const stats = countDiscoveredPlaces(places, world);

  const cardsHtml = FAMILIARITY_MODES.map((m) => {
    const active = m.id === stats.mode;
    return `
      <button type="button" class="mc-familiarity-card${active ? " is-active" : ""}" data-familiarity-mode="${esc(m.id)}" aria-pressed="${active ? "true" : "false"}">
        <div class="mc-familiarity-head">
          <strong>${esc(m.title)}</strong>
          <span class="mc-badge ${active ? "mc-badge-accent" : ""}">${esc(m.badge)}</span>
        </div>
        <p class="mc-familiarity-desc">${esc(m.desc)}</p>
      </button>
    `;
  }).join("");

  container.innerHTML = `
    <div class="mc-studio-subhead" style="margin-bottom:8px;">
      <span>${renderJourneySvgIcon("fog", 14)} 世界熟知度与防剧透迷雾</span>
      <span class="mc-badge mc-badge-ok">已点亮 ${stats.discovered} / ${stats.total} 处</span>
    </div>
    <div class="mc-familiarity-grid">${cardsHtml}</div>
    ${
      stats.mode === "fog_explore"
        ? `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:8px;">
             <span class="mc-hint">聊天中伙伴将严防剧透尚未点亮的地点，抵达后自动点亮。</span>
             <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-action="reset-explore-fog">重置未访迷雾</button>
           </div>`
        : ""
    }
  `;

  container.querySelectorAll("[data-familiarity-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-familiarity-mode");
      if (mode) onChange?.(mode, { resetFog: false });
    });
  });

  container.querySelector('[data-action="reset-explore-fog"]')?.addEventListener("click", () => {
    onChange?.("fog_explore", { resetFog: true });
  });
}

export function estimateGeodesicDestinationLite(origin, target, worldMode = "real") {
  const oLat = Number(origin?.lat), oLng = Number(origin?.lng), tLat = Number(target?.lat), tLng = Number(target?.lng);
  let rawKm = 1.2;
  if (Number.isFinite(oLat) && Number.isFinite(oLng) && Number.isFinite(tLat) && Number.isFinite(tLng) && (oLat || oLng || tLat || tLng)) {
    const rad = Math.PI / 180;
    const a = Math.sin(((tLat - oLat) * rad) / 2) ** 2 + Math.cos(oLat * rad) * Math.cos(tLat * rad) * Math.sin(((tLng - oLng) * rad) / 2) ** 2;
    rawKm = 6371.0 * 2 * Math.asin(Math.min(1, Math.sqrt(Math.max(0, a))));
  } else {
    rawKm = Math.max(0.5, Math.hypot(Number(target?.canvas_x ?? 0.5) - Number(origin?.canvas_x ?? 0.5), Number(target?.canvas_y ?? 0.5) - Number(origin?.canvas_y ?? 0.5)) * 8.0);
  }
  if (worldMode === "custom") {
    const walk = rawKm < 8;
    return { place: target, mode: walk ? "walk" : "custom", label: walk ? "步行" : "漫游", duration_min: Math.max(3, Math.round((rawKm * 1.15) / (walk ? 4.8 : 14) * 60 + 2)), distance_km: Number(rawKm.toFixed(1)) };
  }
  const [mode, label, durationMin] = rawKm >= 450
    ? ["flight", "直飞航班", Math.round((rawKm / 850) * 60 + 90)]
    : rawKm >= 55 ? ["rail", "城际铁路", Math.round(((rawKm * 1.22) / 140) * 60 + 12)]
    : rawKm >= 6.5 ? ["subway", "地铁", Math.round(((rawKm * 1.2) / 32) * 60 + 5)]
    : rawKm >= 1.6 ? ["tram", "有轨电车", Math.round(((rawKm * 1.28) / 18) * 60 + 4)]
    : ["walk", "步行", Math.max(2, Math.round(((rawKm * 1.25) / 4.8) * 60 + 1))];
  return { place: target, mode, label, duration_min: durationMin, distance_km: Number(rawKm.toFixed(1)) };
}

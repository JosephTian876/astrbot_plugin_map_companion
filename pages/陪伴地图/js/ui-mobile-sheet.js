/**
 * 陪伴地图 · 移动端底部抽屉渲染器 (ui-mobile-sheet.js)
 * 仅在移动端 / 窄屏视口按需加载（归属 mobile-shell 分块），桌面端冷启动 0 字节开销。
 */

import { mcIcon } from "./mc-icons.js";
import { formatUnifiedTemp } from "./linkage-core.js";

const MODE_LABELS = { walk: "步行", tram: "电车", subway: "地铁", rail: "铁路", flight: "航班", car: "乘车", ferry: "渡轮" };

function esc(str) {
  return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

export function renderMobileSheetDom(ui, state) {
  const snap = state?.scene_snapshot;
  if (!snap || typeof document === "undefined") return;

  const setText = (id, text) => {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
  };

  const w = snap.weather || {};
  const temp = formatUnifiedTemp(w.temperature_c);
  const followUserTz =
    snap.distance_arc?.timezone_mode === "follow_user" ||
    snap.timezone_mode === "follow_user" ||
    state.config?.role_timezone_mode === "follow_user";
  const rawTime = String(snap.local_time_label || "").trim();
  const timeText = rawTime && followUserTz && !rawTime.includes("同频") ? `${rawTime} · 同频` : rawTime;
  const transit = snap.transit && typeof snap.transit === "object" ? snap.transit : null;
  const inTransit = Boolean(transit && (snap.status === "commuting" || snap.status === "in_transit"));
  const cleanName = (s) => String(s || "").replace(/\s*[\(（][^)）]*[\)）]\s*/g, "").trim();
  const toName = inTransit ? cleanName(transit.to_place_name || transit.dest_city) : "";
  const fromName = inTransit ? cleanName(transit.from_place_name || snap.place_name) : "";
  const place = inTransit && toName ? `前往 ${toName}` : cleanName(snap.place_name);
  const placeDetail = inTransit && fromName && toName && fromName !== toName ? `${fromName} → ${toName}` : place;
  const originLead = snap.city || fromName || "";
  const weatherCore = [w.condition || "", temp].filter(Boolean).join(" ").trim();
  const weather = [originLead, weatherCore, timeText].filter(Boolean).join(" · ");
  setText("sheet-place-title", place);
  setText("sheet-place-detail", placeDetail);
  setText("sheet-weather-line", weather);
  const weatherDetailEl = document.getElementById("sheet-weather-detail");
  if (weatherDetailEl) {
    weatherDetailEl.textContent = weather;
    const isLargeType = Boolean(document.getElementById("mobile-sheet")?.classList?.contains?.("is-large-type"));
    const headerWeather = document.getElementById("sheet-weather-line")?.textContent?.trim() || "";
    weatherDetailEl.hidden = !weather || (!isLargeType && weather === headerWeather);
  }
  const detailsEl = document.getElementById("sheet-details");
  if (detailsEl) {
    detailsEl.dataset.transitRoute = inTransit && placeDetail !== place ? "1" : "0";
  }
  const sheetMood = document.getElementById("sheet-mood-badge");
  if (sheetMood) {
    const lm = snap.live_mood;
    const synced = Boolean(lm && lm.synced && !lm.manual_override);
    sheetMood.textContent = snap.mood_label || "平静";
    sheetMood.classList.toggle("is-live-synced", synced);
    sheetMood.classList.add("mc-mood-pill-btn");
  }
  setText("sheet-status-quote", snap.status_line || snap.activity || "");

  const isGroup = state.scope === "group";
  ui.syncActiveSchedule?.(state);
  ui._photoPinAppRef?.livingWindow?.render?.(state);
  const mobileStrip = document.getElementById("mobile-user-live-strip");
  const liveCtx = isGroup ? null : state.user_live_context || snap.user_live_context || null;
  if (mobileStrip) {
    const showStrip = Boolean(!isGroup && liveCtx && liveCtx.available);
    mobileStrip.hidden = !showStrip;
    if (showStrip) {
      const loc = liveCtx.location || {};
      const roleName = snap.role_name || state.world?.role_name || "她";
      const ageMin = Number(loc.age_minutes);
      const ageSec = Number(loc.age_seconds);
      const freshness = String(loc.freshness || "").trim().toLowerCase();
      const isLiveSync = Boolean(
        loc.available && loc.stale !== true && (
          freshness === "live" || freshness === "fresh" ||
          (Number.isFinite(ageMin) && ageMin <= 3) ||
          (Number.isFinite(ageSec) && ageSec <= 180) ||
          (!freshness && !Number.isFinite(ageMin) && !Number.isFinite(ageSec))
        )
      );
      const badgeEl = document.getElementById("mobile-user-precision-badge");
      if (badgeEl) {
        badgeEl.classList.toggle("is-live-sync", isLiveSync);
        badgeEl.textContent = isLiveSync
          ? (Number.isFinite(ageMin) && ageMin >= 1
              ? `实时定位 · ${Math.round(ageMin)}分钟前`
              : Number.isFinite(ageSec) && ageSec >= 60
              ? `实时定位 · ${Math.round(ageSec / 60)}分钟前`
              : "实时定位 · 刚刚同步")
          : (loc.precision_label || "手机已连接");
      }
      const placeText = loc.available
        ? `📱 ${loc.display_label || loc.city || "实时定位中"}${Number.isFinite(loc.accuracy_m) && loc.accuracy_m > 0 ? ` · ±${Math.round(loc.accuracy_m)}m` : ""}`
        : "📱 手机状态已同步";
      setText("mobile-user-place-line", placeText);

      const mCmp = document.getElementById("mobile-weather-compare");
      const uw = liveCtx.weather || snap.distance_arc?.user_weather;
      if (mCmp) {
        if (uw?.condition && w?.condition) {
          mCmp.hidden = false;
          const uT = Number.isFinite(uw.temperature_c) ? `${Math.round(uw.temperature_c)}°C` : "";
          const rT = Number.isFinite(w.temperature_c) ? `${Math.round(w.temperature_c)}°C` : "";
          mCmp.textContent = `你：${uw.condition} ${uT}  ↔  ${roleName}：${w.condition} ${rT}`;
        } else {
          mCmp.hidden = true;
        }
      }
      const mChips = document.getElementById("mobile-user-hud-chips");
      if (mChips) {
        const badges = Array.isArray(liveCtx.hud_badges) ? liveCtx.hud_badges : [];
        mChips.innerHTML = badges
          .slice(0, 4)
          .map((b) => `<span class="mc-user-hud-chip">${esc(b.icon || "•")} ${esc(b.label || "")}</span>`)
          .join("");
        mChips.hidden = badges.length === 0;
      }
    }
  }

  const chips = document.getElementById("sheet-quick-chips");
  if (chips) {
    const pinCount = (state.photo_pins || []).filter((p) => p && (p.thumb_ref || p.data_url)).length;
    const memCount = (state.place_memories || []).length;
    const distLabel = isGroup ? "" : snap.distance_arc?.compact_label || snap.distance_arc?.label || "";
    chips.innerHTML = `
      ${distLabel ? `<span class="mc-sheet-chip">${mcIcon("compass")} ${esc(distLabel)}</span>` : ""}
      <button type="button" class="mc-sheet-chip" id="sheet-chip-photo">${mcIcon("camera")} 照片钉 (${pinCount})</button>
      <button type="button" class="mc-sheet-chip" id="sheet-chip-memory">${mcIcon("mail")} 记忆 (${memCount})</button>
      <button type="button" class="mc-sheet-chip" id="sheet-chip-indoor">${mcIcon("home")} 室内平面</button>
    `;
    chips.querySelector("#sheet-chip-photo")?.addEventListener("click", () => ui.openAddPhotoModal());
    chips.querySelector("#sheet-chip-memory")?.addEventListener("click", () => ui.openAddMemoryModal());
    chips.querySelector("#sheet-chip-indoor")?.addEventListener("click", () => ui.callbacks.onSwitchView?.("indoor"));
  }

  const destEl = document.getElementById("sheet-dest-list");
  if (destEl) {
    const outgoing = ui._collectDestinations(state, snap.place_id).slice(0, 4);
    destEl.innerHTML = outgoing
      .map(
        (item) => `
        <div class="mc-dest-item">
          <div class="mc-dest-info">
            <div class="mc-dest-name">${esc(item.place.name.replace(/\s*\([^)]*\)/g, ""))}</div>
            <div class="mc-dest-meta">${esc(item.label || MODE_LABELS[item.mode] || "前往")} · ${esc(item.duration_min || 10)}m</div>
          </div>
          <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-sheet-travel="${esc(item.place.place_id)}" data-sheet-mode="${esc(item.mode || "walk")}">出发</button>
        </div>
      `
      )
      .join("");
    destEl.querySelectorAll("[data-sheet-travel]").forEach((btn) => {
      btn.addEventListener("click", () => {
        ui.callbacks.onStartTravel?.(
          btn.getAttribute("data-sheet-travel"),
          btn.getAttribute("data-sheet-mode")
        );
      });
    });
  }

  const tlEl = document.getElementById("sheet-timeline-list");
  if (tlEl) {
    const today = (state.timeline || []).filter((t) => Number(t.day_offset ?? 0) === 0).slice(0, 4);
    tlEl.innerHTML = today.length
      ? today
          .map(
            (t) => `
          <div class="mc-timeline-item">
            <span class="mc-timeline-time">${esc(t.time_label || "")}</span>
            <span class="mc-timeline-body">
              <div class="mc-timeline-summary">${esc(t.summary || "")}</div>
            </span>
          </div>
        `
          )
          .join("")
      : `<p class="mc-hint">今日行程记录同步中…</p>`;
  }
}

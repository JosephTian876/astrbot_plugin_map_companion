/**
 * 陪伴地图 v2.4 · 旅途手账画册与复古邮戳明信片导出器 (Travel Journal Album)
 * ----------------------------------------------------------------------------
 * 1. 按城市与日期优雅分组的时间线画册，展示已保存的「此刻场景」插画、天气、心情标签与随笔。
 * 2. 一键导出复古装裱明信片 PNG（100% 纯前端 Canvas 绘制：暖白博物馆画框 + 细框线 +
 *    高清场景画作 + 倾斜圆形朱砂复古城市/日期邮戳 + 波浪邮资戳纹 + 地点与心情配文，零外部字体/CDN）。
 * 3. 对接 `GET /api/album`、`DELETE /api/album/{entry_id}`（兼容 Dashboard 桥接 `POST /api/album/delete`）
 *    与 SSE `album_updated` 实时刷新；后端数据为空或加载中时始终优雅展示空状态。
 */

import { apiClient } from "./api-client.js";
import { resolveTransitModeMeta } from "./mc-icons.js";
import { store } from "./state-store.js";
import {
  buildJourneyGeoJson,
  buildJourneyGpx11,
  extractJourneyWaypoints,
  TravelTimelineReplayController,
  triggerTextDownload,
} from "./map-elevation-replay.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function normalizeAlbumDate(rawDate) {
  const raw = String(rawDate || "").trim();
  const isoMatch = raw.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (isoMatch) {
    return {
      dayKey: `${isoMatch[1]}-${isoMatch[2]}-${isoMatch[3]}`,
      stampDate: `${isoMatch[1]}.${isoMatch[2]}.${isoMatch[3]}`,
      timeShort: raw.slice(11, 16) || "",
    };
  }
  const d = raw ? new Date(raw) : new Date();
  const valid = Number.isFinite(d.getTime()) ? d : new Date();
  const y = valid.getFullYear();
  const m = String(valid.getMonth() + 1).padStart(2, "0");
  const day = String(valid.getDate()).padStart(2, "0");
  const hh = String(valid.getHours()).padStart(2, "0");
  const mm = String(valid.getMinutes()).padStart(2, "0");
  return {
    dayKey: `${y}-${m}-${day}`,
    stampDate: `${y}.${m}.${day}`,
    timeShort: `${hh}:${mm}`,
  };
}

/**
 * 将旅途手账条目按「城市 · 日期」分组，保持最新优先顺序。
 */
export function groupAlbumEntriesByCityDate(entries = []) {
  const clean = Array.isArray(entries) ? entries.filter((e) => e && typeof e === "object") : [];
  const sorted = [...clean].sort((a, b) =>
    String(b.created_at || "").localeCompare(String(a.created_at || ""))
  );
  const groupMap = new Map();
  for (const entry of sorted) {
    const city = String(entry.city || "旅途记忆").trim() || "旅途记忆";
    const { dayKey } = normalizeAlbumDate(entry.created_at);
    const key = `${city}|${dayKey}`;
    if (!groupMap.has(key)) {
      groupMap.set(key, { key, city, date: dayKey, entries: [] });
    }
    groupMap.get(key).entries.push(entry);
  }
  return [...groupMap.values()];
}

const COMMUTE_TITLE_PREFIX = "在途 · 前往";

export function resolveAlbumEntryHeadline(entry = {}) {
  const rawPlace = String(entry?.place_name || "").trim();
  const rawRoom = String(entry?.room_name || "").trim();
  const isCommute = rawPlace.startsWith(COMMUTE_TITLE_PREFIX) || Boolean(entry?.is_commute);
  const placeLabel = (rawPlace || "此刻场景").slice(0, isCommute ? 32 : 24) || "此刻场景";
  const roomLabel = isCommute ? "" : rawRoom;
  const headline = roomLabel ? `${placeLabel} · ${roomLabel}` : placeLabel;
  const commuteDestination = isCommute
    ? rawPlace.replace(/^在途\s*·\s*前往\s*/, "").trim()
    : "";
  return { placeLabel, roomLabel, headline, isCommute, commuteDestination };
}

export function formatPostmarkStampData(entry = {}) {
  const { stampDate } = normalizeAlbumDate(entry.created_at);
  const { placeLabel, roomLabel, headline, isCommute, commuteDestination } = resolveAlbumEntryHeadline(entry);
  const city = String(entry.city || (isCommute ? "在途驿站" : "旅途驿站")).trim().slice(0, 12) || "旅途驿站";
  const weather = String(entry.weather_label || "").trim();
  const mood = String(entry.mood_label || "").trim();
  const caption = String(entry.caption || entry.mood_summary || `${placeLabel}的温柔片刻`).trim();
  return {
    cityLabel: city,
    placeLabel,
    roomLabel,
    headline,
    isCommute,
    commuteDestination,
    dateLabel: stampDate,
    weatherTag: weather,
    moodTag: mood,
    caption,
    postmarkKind: isCommute ? "POSTMARK · 在途" : "POSTMARK · 旅途",
    sealFooter: isCommute ? "陪伴地图 · 在途邮戳" : "陪伴地图 · 旅途邮戳",
  };
}

export function buildPostcardSpec(entry = {}) {
  const width = 1200;
  const height = 900;
  const pad = 44;
  const artRect = { x: pad + 12, y: pad + 12, w: width - (pad + 12) * 2, h: 590 };
  const footerTop = artRect.y + artRect.h + 26;
  const postmark = { cx: width - 178, cy: footerTop + 98, rOuter: 74, rInner: 58, angleDeg: -8 };
  return {
    width,
    height,
    pad,
    artRect,
    footerTop,
    postmark,
    palette: {
      paper: "#f7f2e7",
      paperBorder: "#d9ccb6",
      innerFrame: "#b79e7c",
      inkStrong: "#2c241d",
      inkSoft: "#6a5c4c",
      stampInk: "#943b30",
      tagBg: "#efe5d4",
    },
    data: formatPostmarkStampData(entry),
  };
}

function wrapCanvasText(ctx, text, maxWidth, maxLines = 2) {
  const chars = [...String(text || "")];
  const lines = [];
  let current = "";
  for (const ch of chars) {
    const test = current + ch;
    if (ctx.measureText(test).width > maxWidth && current) {
      lines.push(current);
      current = ch;
      if (lines.length >= maxLines) break;
    } else {
      current = test;
    }
  }
  if (current && lines.length < maxLines) lines.push(current);
  if (lines.length === maxLines && chars.join("").length > lines.join("").length) {
    lines[maxLines - 1] = `${lines[maxLines - 1].slice(0, -1)}…`;
  }
  return lines;
}

/**
 * 纯客户端 Canvas 绘制博物馆装裱明信片 + 倾斜圆形复古城市日期邮戳（零外部字体/CDN）。
 */
export function renderPostcardToCanvas(canvas, entry = {}, imgEl = null) {
  if (!canvas || typeof canvas.getContext !== "function") return null;
  const spec = buildPostcardSpec(entry);
  canvas.width = spec.width;
  canvas.height = spec.height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const { width: W, height: H, pad, artRect, footerTop, postmark, palette, data } = spec;

  // 1. 暖白博物馆特种纸底板 + 细框线
  ctx.fillStyle = palette.paper;
  ctx.fillRect(0, 0, W, H);

  ctx.strokeStyle = palette.paperBorder;
  ctx.lineWidth = 3;
  ctx.strokeRect(20, 20, W - 40, H - 40);

  ctx.strokeStyle = palette.innerFrame;
  ctx.lineWidth = 1;
  ctx.strokeRect(30, 30, W - 60, H - 60);

  // 2. 插画画框与实景图绘制（缺失或跨域受限时绘优雅氛围底色兜底，绝不崩）
  ctx.save();
  ctx.fillStyle = "#e8dfd0";
  ctx.fillRect(artRect.x, artRect.y, artRect.w, artRect.h);
  ctx.beginPath();
  ctx.rect(artRect.x, artRect.y, artRect.w, artRect.h);
  ctx.clip();

  let drewArtwork = false;
  if (imgEl && imgEl.naturalWidth > 0 && imgEl.naturalHeight > 0) {
    try {
      const iw = imgEl.naturalWidth;
      const ih = imgEl.naturalHeight;
      const scale = Math.max(artRect.w / iw, artRect.h / ih);
      const dw = iw * scale;
      const dh = ih * scale;
      const dx = artRect.x + (artRect.w - dw) * 0.5;
      const dy = artRect.y + (artRect.h - dh) * 0.42;
      ctx.drawImage(imgEl, dx, dy, dw, dh);
      drewArtwork = true;
    } catch (_) {
      drewArtwork = false;
    }
  }
  if (!drewArtwork) {
    const grad = ctx.createLinearGradient(artRect.x, artRect.y, artRect.x + artRect.w, artRect.y + artRect.h);
    grad.addColorStop(0, "#d7c9b4");
    grad.addColorStop(0.55, "#c5b59d");
    grad.addColorStop(1, "#a7957f");
    ctx.fillStyle = grad;
    ctx.fillRect(artRect.x, artRect.y, artRect.w, artRect.h);
    ctx.fillStyle = "rgba(255,253,248,0.88)";
    ctx.font = '600 32px Georgia, "Noto Serif SC", "Songti SC", serif';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(data.placeLabel, artRect.x + artRect.w * 0.5, artRect.y + artRect.h * 0.5);
  }
  ctx.restore();

  ctx.strokeStyle = "rgba(88, 70, 50, 0.25)";
  ctx.lineWidth = 1.5;
  ctx.strokeRect(artRect.x, artRect.y, artRect.w, artRect.h);

  // 3. 底部左侧手账文字区（地点标题 / 天气心情标签 / 随笔配文）
  const textX = artRect.x + 8;
  const maxTextW = postmark.cx - postmark.rOuter - 60 - textX;

  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  ctx.fillStyle = palette.inkStrong;
  const headline = String(data.headline || (data.roomLabel ? `${data.placeLabel} · ${data.roomLabel}` : data.placeLabel)).slice(0, 32);
  const headlineFontPx = headline.length > 18 ? 26 : 32;
  ctx.font = `700 ${headlineFontPx}px "Noto Serif SC", "Songti SC", Georgia, serif`;
  ctx.fillText(headline, textX, footerTop + (headlineFontPx < 32 ? 8 : 4));

  const metaBits = [data.cityLabel, data.weatherTag, data.moodTag].filter(Boolean);
  let chipX = textX;
  const chipY = footerTop + 48;
  ctx.font = '500 17px "PingFang SC", "Microsoft YaHei", sans-serif';
  for (const tag of metaBits.slice(0, 3)) {
    const tw = ctx.measureText(tag).width + 22;
    if (chipX + tw > textX + maxTextW) break;
    ctx.fillStyle = palette.tagBg;
    ctx.beginPath();
    ctx.roundRect?.(chipX, chipY, tw, 28, 8) ?? ctx.rect(chipX, chipY, tw, 28);
    ctx.fill();
    ctx.fillStyle = palette.inkSoft;
    ctx.fillText(tag, chipX + 11, chipY + 5);
    chipX += tw + 10;
  }

  ctx.fillStyle = palette.inkSoft;
  ctx.font = '400 20px "Noto Serif SC", "PingFang SC", serif';
  const captionLines = wrapCanvasText(ctx, `“${data.caption}”`, maxTextW, 2);
  captionLines.forEach((line, idx) => {
    ctx.fillText(line, textX, footerTop + 92 + idx * 32);
  });

  // 4. 右下角倾斜圆形复古城市/日期邮戳 + 波浪销票纹
  ctx.save();
  ctx.translate(postmark.cx, postmark.cy);
  ctx.rotate((postmark.angleDeg * Math.PI) / 180);
  ctx.strokeStyle = palette.stampInk;
  ctx.fillStyle = palette.stampInk;
  ctx.globalAlpha = 0.84;

  // 外圈实线 + 内圈虚线双环
  ctx.lineWidth = 3.2;
  ctx.beginPath();
  ctx.arc(0, 0, postmark.rOuter, 0, Math.PI * 2);
  ctx.stroke();

  ctx.lineWidth = 1.6;
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.arc(0, 0, postmark.rInner, 0, Math.PI * 2);
  ctx.stroke();
  ctx.setLineDash([]);

  // 水平邮戳分隔杠
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.moveTo(-postmark.rInner + 6, -15);
  ctx.lineTo(postmark.rInner - 6, -15);
  ctx.moveTo(-postmark.rInner + 6, 17);
  ctx.lineTo(postmark.rInner - 6, 17);
  ctx.stroke();

  // 城市名（顶部）、日期（中部）、印记（底部）
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = '700 18px "Noto Serif SC", "Songti SC", serif';
  ctx.fillText(data.cityLabel.slice(0, 6), 0, -34);

  ctx.font = '700 15px ui-monospace, "Cascadia Mono", Consolas, monospace';
  ctx.fillText(data.dateLabel, 0, 2);

  ctx.font = '600 11px "PingFang SC", "Microsoft YaHei", sans-serif';
  ctx.fillText(data.postmarkKind || "POSTMARK · 旅途", 0, 35);

  // 左侧轻柔复古波浪邮戳销票纹
  ctx.lineWidth = 1.5;
  for (let row = -1; row <= 1; row += 1) {
    const wy = row * 12;
    ctx.beginPath();
    ctx.moveTo(-postmark.rOuter - 8, wy);
    ctx.quadraticCurveTo(-postmark.rOuter - 26, wy - 7, -postmark.rOuter - 44, wy);
    ctx.quadraticCurveTo(-postmark.rOuter - 62, wy + 7, -postmark.rOuter - 80, wy);
    ctx.stroke();
  }
  ctx.restore();

  return spec;
}

function loadImageForCanvas(src) {
  return new Promise((resolve) => {
    if (!src || typeof Image === "undefined") {
      resolve(null);
      return;
    }
    const img = new Image();
    if (/^https?:\/\//i.test(src)) img.crossOrigin = "anonymous";
    const timer = setTimeout(() => resolve(null), 6000);
    img.onload = () => {
      clearTimeout(timer);
      resolve(img.naturalWidth > 0 ? img : null);
    };
    img.onerror = () => {
      clearTimeout(timer);
      resolve(null);
    };
    img.src = src;
  });
}

function savePostcardDataUrl(dataUrl, filename) {
  if (typeof window !== "undefined") {
    if (window.McAndroidBridge?.downloadImage?.(dataUrl, filename)) return true;
    if (typeof window.CompanionAndroidBridge?.downloadImage === "function") {
      try {
        window.CompanionAndroidBridge.downloadImage(dataUrl, filename);
        return true;
      } catch (_) {}
    }
  }
  const a = document.createElement("a");
  a.href = dataUrl;
  a.download = filename;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  return true;
}

export async function exportPostcardPng(entry, onToast = () => {}) {
  if (typeof document === "undefined") return false;
  const imgSrc = String(entry?.data_url || entry?.image_url || "").trim();
  const img = await loadImageForCanvas(imgSrc);
  const canvas = document.createElement("canvas");
  renderPostcardToCanvas(canvas, entry, img);

  const safeCity = String(entry?.city || entry?.place_name || "travel")
    .replace(/[\\/:*?"<>|\s]+/g, "_")
    .slice(0, 24);
  const { dayKey } = normalizeAlbumDate(entry?.created_at);
  const filename = `明信片_${safeCity}_${dayKey}.png`;

  try {
    const dataUrl = canvas.toDataURL("image/png");
    savePostcardDataUrl(dataUrl, filename);
    onToast(`已导出复古邮戳明信片：${filename}`);
    return true;
  } catch (_) {
    // 若外链图片导致 canvas tainted，改用无跨域图兜底确保 100% 不报错
    renderPostcardToCanvas(canvas, entry, null);
    try {
      const fallbackUrl = canvas.toDataURL("image/png");
      savePostcardDataUrl(fallbackUrl, filename);
      onToast(`已导出明信片：${filename}`);
      return true;
    } catch (err) {
      onToast(err?.message || "导出明信片失败", "risk");
      return false;
    }
  }
}

export class TravelAlbumController {
  constructor(app) {
    this.app = app;
    this._cityFilter = "all";
    this._focusEntryId = null;
    this._loading = false;
    this._bound = false;
    this.replayController = new TravelTimelineReplayController({
      getMapEngine: () => this.app?.mapEngine || null,
      onToast: (m, t) => this.app?.ui?.toast?.(m, t),
    });
  }

  bindEvents() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    document.getElementById("btn-open-album")?.addEventListener("click", () => this.open());
    document.getElementById("btn-scene-open-album")?.addEventListener("click", () => this.open());
    document.getElementById("btn-album-refresh")?.addEventListener("click", () => this.loadEntries({ silent: false }));
    document.getElementById("btn-album-replay")?.addEventListener("click", () => this.startReplay());
    document.getElementById("btn-album-export-gpx")?.addEventListener("click", () => this.exportGpx());
    document.getElementById("btn-album-export-geojson")?.addEventListener("click", () => this.exportGeoJson());
  }

  _collectExportEntries() {
    const entries = Array.isArray(store.state?.album_entries) ? store.state.album_entries : [];
    return this._cityFilter === "all"
      ? entries
      : entries.filter((e) => String(e.city || "旅途记忆").trim() === this._cityFilter);
  }

  startReplay() {
    const stops = extractJourneyWaypoints(store.state, this._collectExportEntries());
    if (!stops.length) {
      this.app?.ui?.toast?.("暂无可重温的旅途足迹坐标", "warn");
      return false;
    }
    this.app?.ui?.closeModal?.("modal-travel-album");
    store.set({ selectedPlaceId: null }, "replay_start");
    this.app?.switchView?.("map");
    return this.replayController.start(stops, { autoPlay: true, speed: 1 });
  }

  exportGpx() {
    const stops = extractJourneyWaypoints(store.state, this._collectExportEntries());
    if (!stops.length) {
      this.app?.ui?.toast?.("暂无可导出的旅途坐标", "warn");
      return null;
    }
    const worldName = String(store.state?.world?.name || "陪伴地图旅途").trim();
    const xml = buildJourneyGpx11(stops, { name: worldName });
    const dayTag = new Date().toISOString().slice(0, 10);
    const filename = `journey_${dayTag}.gpx`;
    triggerTextDownload(xml, filename, "application/gpx+xml;charset=utf-8");
    this.app?.ui?.toast?.(`已导出 GPX 1.1 轨迹：${filename}（${stops.length} 个航点）`);
    return xml;
  }

  exportGeoJson() {
    const stops = extractJourneyWaypoints(store.state, this._collectExportEntries());
    if (!stops.length) {
      this.app?.ui?.toast?.("暂无可导出的旅途坐标", "warn");
      return null;
    }
    const worldName = String(store.state?.world?.name || "陪伴地图旅途").trim();
    const fc = buildJourneyGeoJson(stops, { name: worldName });
    const jsonText = JSON.stringify(fc, null, 2);
    const dayTag = new Date().toISOString().slice(0, 10);
    const filename = `journey_${dayTag}.geojson`;
    triggerTextDownload(jsonText, filename, "application/geo+json;charset=utf-8");
    this.app?.ui?.toast?.(`已导出 GeoJSON 路线：${filename}（${stops.length} 个足迹点）`);
    return fc;
  }

  async open({ focusEntryId = null } = {}) {
    this._focusEntryId = focusEntryId || null;
    this.app?.ui?.openModal?.("modal-travel-album");
    this.render(store.state);
    await this.loadEntries({ silent: true });
    if (this._focusEntryId) {
      requestAnimationFrame(() => {
        const card = document.querySelector(`[data-album-entry-id="${CSS.escape ? CSS.escape(this._focusEntryId) : this._focusEntryId}"]`);
        if (card) {
          card.scrollIntoView({ behavior: "smooth", block: "center" });
          card.classList.add("is-highlighted");
          setTimeout(() => card.classList.remove("is-highlighted"), 2000);
        }
      });
    }
  }

  async loadEntries({ silent = false } = {}) {
    if (this._loading) return;
    this._loading = true;
    try {
      const res = await apiClient.listAlbum({
        world_id: store.state.world?.world_id || "",
        limit: 80,
        ...(apiClient.isDashboardHost ? { data: "1" } : {}),
      });
      const list = Array.isArray(res?.entries)
        ? res.entries
        : Array.isArray(res?.items)
        ? res.items
        : Array.isArray(res)
        ? res
        : [];
      store.setAlbumEntries(list, "album_loaded");
      if (!silent) this.app?.ui?.toast?.(`已刷新旅途手账（共 ${list.length} 帧记忆）`);
    } catch (_) {
      if (!store.state.albumLoaded) {
        store.setAlbumEntries(store.state.album_entries || [], "album_fallback");
      }
    } finally {
      this._loading = false;
      this.render(store.state);
    }
  }

  async deleteEntry(entryId) {
    if (!entryId) return;
    try {
      await apiClient.deleteAlbumEntry(entryId);
      const next = (store.state.album_entries || []).filter((e) => e.entry_id !== entryId);
      store.setAlbumEntries(next, "album_deleted");
      this.app?.ui?.toast?.("已从旅途手账移除该记录");
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "删除手账记录失败", "risk");
    }
  }

  render(state) {
    if (typeof document === "undefined") return;
    const modal = document.getElementById("modal-travel-album");
    if (!modal || !modal.classList.contains("is-open")) return;

    const entries = Array.isArray(state?.album_entries) ? state.album_entries : [];
    const countBadge = document.getElementById("album-count-badge");
    if (countBadge) countBadge.textContent = `${entries.length} 帧手账`;

    const cities = [...new Set(entries.map((e) => String(e.city || "旅途记忆").trim()).filter(Boolean))];
    if (this._cityFilter !== "all" && !cities.includes(this._cityFilter)) {
      this._cityFilter = "all";
    }

    const filterHost = document.getElementById("album-city-filters");
    if (filterHost) {
      filterHost.innerHTML = [
        `<button type="button" class="mc-album-chip${this._cityFilter === "all" ? " is-active" : ""}" data-album-city="all">全部城市 (${entries.length})</button>`,
        ...cities.map(
          (c) =>
            `<button type="button" class="mc-album-chip${this._cityFilter === c ? " is-active" : ""}" data-album-city="${esc(c)}">${esc(c)}</button>`
        ),
      ].join("");
      filterHost.querySelectorAll("[data-album-city]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this._cityFilter = btn.getAttribute("data-album-city") || "all";
          this.render(store.state);
        });
      });
    }

    const body = document.getElementById("travel-album-body");
    if (!body) return;

    const filtered =
      this._cityFilter === "all"
        ? entries
        : entries.filter((e) => String(e.city || "旅途记忆").trim() === this._cityFilter);

    const snap = state?.scene_snapshot || store.state?.scene_snapshot || null;
    const milestoneHtml = snap && String(state?.scope || store.state?.scope || "private") !== "group"
      ? `<div class="mc-album-milestone-bar">
          <div class="mc-album-milestone-info">
            <span class="mc-album-milestone-title">💌 此刻旅途 · ${esc(snap.city || snap.place_name || "旅途驿站")}纸感明信片</span>
            <span class="mc-album-milestone-sub">纯前端实时冲印（0 Token），支持 3D 翻看背面两城气温与联名邮票</span>
          </div>
          <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-album-milestone-postcard">✨ 翻面赏图</button>
        </div>`
      : "";

    if (!filtered.length) {
      body.innerHTML = `${milestoneHtml}
        <div class="mc-album-empty">
          <div class="mc-album-empty-ico" aria-hidden="true">📮</div>
          <strong>旅途手账还是崭新的一页</strong>
          <p class="mc-hint">每次在「此刻场景」生成实景插画后，系统会自动珍藏到这里，并支持一键导出复古邮戳明信片。</p>
          <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-album-go-scene">✨ 前往此刻场景绘景</button>
        </div>
      `;
      body.querySelector("#btn-album-milestone-postcard")?.addEventListener("click", () => {
        this.openJourneyPostcard(null);
      });
      body.querySelector("#btn-album-go-scene")?.addEventListener("click", () => {
        this.app?.ui?.closeModal?.("modal-travel-album");
        this.app?.switchView?.("scene");
      });
      return;
    }

    const groups = groupAlbumEntriesByCityDate(filtered);
    body.innerHTML = milestoneHtml + groups
      .map(
        (g) => `
        <section class="mc-album-group">
          <div class="mc-album-group-head">
            <span class="mc-album-group-city">📍 ${esc(g.city)}</span>
            <span class="mc-album-group-date">${esc(g.date)}</span>
          </div>
          <div class="mc-album-grid">
            ${g.entries
              .map((entry) => {
                const imgSrc = entry.data_url || entry.image_url || "";
                const { timeShort } = normalizeAlbumDate(entry.created_at);
                const hInfo = resolveAlbumEntryHeadline(entry);
                const flyTitle = hInfo.isCommute && hInfo.commuteDestination
                  ? `飞往目的地：${hInfo.commuteDestination}`
                  : "飞往此地标";
                const transitMeta = hInfo.isCommute
                  ? resolveTransitModeMeta(entry.transit_mode || entry.active_leg_mode || entry.mode)
                  : null;
                return `
                  <article class="mc-album-card${hInfo.isCommute ? " is-commute" : ""}" data-album-entry-id="${esc(entry.entry_id || "")}">
                    <div class="mc-album-thumb">
                      ${
                        imgSrc
                          ? `<img src="${esc(imgSrc)}" alt="${esc(hInfo.headline || "旅途画作")}" loading="lazy" decoding="async" />`
                          : `<div class="mc-album-thumb-fallback">${esc(hInfo.placeLabel || "旅途记忆")}</div>`
                      }
                      <span class="mc-album-stamp-pill">${esc(timeShort || g.date)}</span>
                    </div>
                    <div class="mc-album-card-body">
                      <div class="mc-album-card-title">${esc(hInfo.headline || "未知地点")}</div>
                      <div class="mc-album-tags">
                        ${hInfo.isCommute ? `<span class="mc-badge mc-badge-warn">${transitMeta.icon} 在途</span>` : ""}
                        ${entry.weather_label ? `<span class="mc-badge">${esc(entry.weather_label)}</span>` : ""}
                        ${entry.mood_label ? `<span class="mc-badge mc-badge-accent">${esc(entry.mood_label)}</span>` : ""}
                      </div>
                      <p class="mc-album-caption">${esc(entry.caption || entry.mood_summary || "这一刻的风与光，悄悄收进手账里。")}</p>
                      <div class="mc-album-card-actions">
                        <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-album-flip-postcard="${esc(entry.entry_id || "")}">💌 翻面明信片</button>
                        <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-album-postcard="${esc(entry.entry_id || "")}">📮 导出</button>
                        ${entry.place_id ? `<button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-album-fly="${esc(entry.place_id)}" title="${esc(flyTitle)}">🗺️ 飞往</button>` : ""}
                        <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-album-delete="${esc(entry.entry_id || "")}" title="删除此手账记录" aria-label="删除">🗑️</button>
                      </div>
                    </div>
                  </article>
                `;
              })
              .join("")}
          </div>
        </section>
      `
      )
      .join("");

    body.querySelectorAll(".mc-album-thumb img").forEach((img) => {
      img.addEventListener("error", () => {
        const fb = document.createElement("div");
        fb.className = "mc-album-thumb-fallback";
        fb.textContent = img.alt || "旅途记忆";
        img.replaceWith(fb);
      }, { once: true });
    });

    const entryMap = new Map(filtered.map((e) => [String(e.entry_id || ""), e]));
    body.querySelector("#btn-album-milestone-postcard")?.addEventListener("click", () => {
      this.openJourneyPostcard(null);
    });
    body.querySelectorAll("[data-album-flip-postcard]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const entry = entryMap.get(btn.getAttribute("data-album-flip-postcard"));
        if (entry) this.openJourneyPostcard(entry);
      });
    });
    body.querySelectorAll("[data-album-postcard]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const entry = entryMap.get(btn.getAttribute("data-album-postcard"));
        if (!entry) return;
        btn.disabled = true;
        try {
          await exportPostcardPng(entry, (m, t) => this.app?.ui?.toast?.(m, t));
        } finally {
          btn.disabled = false;
        }
      });
    });

    body.querySelectorAll("[data-album-fly]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.getAttribute("data-album-fly");
        this.app?.ui?.closeModal?.("modal-travel-album");
        if (pid) this.app?.focusPlaceById?.(pid);
      });
    });

    body.querySelectorAll("[data-album-delete]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-album-delete");
        if (id) this.deleteEntry(id);
      });
    });
  }

  /**
   * 按需懒加载「时光明信片」3D 翻面查看器（+0 KB 首屏，0 LLM Token）。
   */
  async openJourneyPostcard(entry = null) {
    try {
      const mod = await import("./journey-postcard.js");
      const target = entry || mod.buildMilestonePostcardFromSnapshot(store.state);
      if (!target) {
        this.app?.ui?.toast?.("暂无可冲印的旅途明信片", "info");
        return null;
      }
      return mod.openJourneyPostcardModal(target, {
        app: this.app,
        state: store.state,
        onToast: (m, t) => this.app?.ui?.toast?.(m, t),
      });
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "加载时光明信片失败", "risk");
      return null;
    }
  }
}

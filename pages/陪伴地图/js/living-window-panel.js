/**
 * 陪伴地图 · 轻陪伴氛围小窗与双城足迹控制器 (living-window-panel.js)
 * ----------------------------------------------------------------------------
 * 统一承载 6 项情感闭环升级与 M3/M5 状态（零个人私货、零硬编码色值、零裸存储调用）：
 *   #1 「推窗见她」氛围小窗 + 3 颗直连私聊余韵微互动（递一杯热饮 / 轻轻碰她一下 / 寄一张此刻）
 *   #2 真实步数点亮巡演迷雾进度条与里程碑展开列表
 *   #3 「两城共雨 / 两城共雪 / 归途亮灯」双城真实奇遇徽章与玄关暖灯联动
 *   #4 复活历史旧照一键认领横幅 + 有声明信片迷你拍立得墙
 *   #5 3~5 天连载微剧情弧章节胶囊与章节推进
 *   #6 桌面侧栏 2 核心暖卡 + 丝滑滑出式高级工具抽屉
 *   M5 自动绘景透明状态条（「上次绘景时间 / 跳过原因」）
 */

import { apiClient, resolveAppRelativeUrl } from "./api-client.js";
import { store } from "./state-store.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const DEFAULT_MICRO_INTERACTIONS = Object.freeze([
  { action: "warm_drink", icon: "☕", label: "递一杯热饮", short_label: "递热饮", micro_label: "热饮" },
  { action: "gentle_nudge", icon: "✨", label: "轻轻碰她一下", short_label: "轻轻碰TA", micro_label: "轻碰" },
  { action: "send_moment", icon: "📮", label: "寄一张此刻", short_label: "寄此刻", micro_label: "寄此刻" },
]);

function formatShortTime(isoStr) {
  const s = String(isoStr || "").trim();
  if (!s) return "暂无记录";
  const m = s.match(/(\d{2}-\d{2})[T ](\d{2}:\d{2})/);
  return m ? `${m[1]} ${m[2]}` : s.slice(0, 16).replace("T", " ");
}

function formatStepCount(n) {
  const v = Math.max(0, Math.round(Number(n) || 0));
  if (v >= 10000) return `${(v / 10000).toFixed(1)} 万`;
  return v.toLocaleString("zh-CN");
}

function formatCompactPlaceName(raw) {
  const full = String(raw || "").trim();
  if (!full) return "";
  const stripped = full.replace(/\s*[（(][^)）]{1,48}[)）]\s*$/, "").trim();
  return stripped || full;
}

function resolvePostcardThumb(card) {
  if (!card || typeof card !== "object") return "";
  const raw = String(card.data_url || card.image_url || card.thumb_ref || "").trim();
  if (!raw || raw.startsWith("companion_media:")) return "";
  if (raw.startsWith("data:image/")) return raw;
  if (apiClient.isDashboardHost && /^\.?\/api\//.test(raw)) {
    const direct = String(apiClient.directLoopbackBase || "").trim().replace(/\/+$/, "");
    return direct ? `${direct}/${raw.replace(/^\.?\//, "")}` : "";
  }
  if (/^https?:\/\//i.test(raw)) return raw;
  return raw.startsWith("./") || raw.startsWith("/")
    ? resolveAppRelativeUrl(raw)
    : "";
}

export class LivingWindowController {
  constructor(app) {
    this.app = app;
    this._drawerOpen = false;
    this._stepDetailsOpen = false;
    this._arcPopoverOpen = false;
    this._busyAction = "";
    this._claimingLegacy = false;
    this._lastPostcardsSig = "";
    this._postcards = [];
    this._bound = false;
  }

  mount() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    document.getElementById("btn-toggle-tools-drawer")?.addEventListener("click", () => {
      this.setToolsDrawerOpen(!this._drawerOpen);
    });
    document.getElementById("btn-close-tools-drawer")?.addEventListener("click", () => {
      this.setToolsDrawerOpen(false);
    });
    document.getElementById("sidebar-tools-backdrop")?.addEventListener("click", () => {
      this.setToolsDrawerOpen(false);
    });
    document.getElementById("btn-open-postcards-wall")?.addEventListener("click", () => {
      void this.app?.travelAlbum?.open?.();
    });
    document.getElementById("btn-sidebar-window-scene")?.addEventListener("click", () => {
      this.app?.switchView?.("scene");
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && this._drawerOpen) {
        this.setToolsDrawerOpen(false);
      }
    });
  }

  setToolsDrawerOpen(open) {
    if (typeof document === "undefined") return;
    this._drawerOpen = Boolean(open);
    const drawer = document.getElementById("sidebar-tools-drawer");
    const backdrop = document.getElementById("sidebar-tools-backdrop");
    const trigger = document.getElementById("btn-toggle-tools-drawer");
    if (drawer) {
      drawer.classList.toggle("is-open", this._drawerOpen);
      drawer.setAttribute("aria-hidden", String(!this._drawerOpen));
      drawer.inert = !this._drawerOpen;
    }
    backdrop?.classList.toggle("is-open", this._drawerOpen);
    trigger?.setAttribute("aria-expanded", String(this._drawerOpen));
    trigger?.classList.toggle("is-active", this._drawerOpen);
  }

  render(state = store.state) {
    if (typeof document === "undefined" || !state) return;
    this.mount();
    const isGroup = String(state.scope || "").toLowerCase() === "group";
    this._renderWindowMicroStrip(state, isGroup);
    this._renderStoryArcStrip(state, isGroup);
    this._renderDualCityResonanceChip(state, isGroup);
    this._renderStepFogStrip(state, isGroup);
    this._renderLegacyClaimBanner(state, isGroup);
    this._renderPostcardMiniStrip(state, isGroup);
    this._renderAutoArtStatus(state, isGroup);
  }

  // ==================== #1 推窗见她 + 3 颗直连私聊余韵微互动 ====================

  _renderWindowMicroStrip(state, isGroup) {
    const hosts = [
      document.getElementById("sidebar-window-strip"),
      document.getElementById("scene-window-micro-bar"),
      document.getElementById("mobile-window-strip"),
    ].filter(Boolean);
    if (!hosts.length) return;

    const snap = state.scene_snapshot || {};
    const resonance = state.dual_city_resonance || {};
    const porchLit = Boolean(!isGroup && resonance.porch_light_on);

    for (const host of hosts) {
      if (isGroup) {
        host.hidden = true;
        continue;
      }
      host.hidden = false;
      host.dataset.solar = String(snap.solar_phase || "afternoon");
      host.classList.toggle("is-porch-lit", porchLit);

      const sig = `${this._busyAction}|${porchLit ? "1" : "0"}|${snap.place_id || ""}`;
      if (host.dataset.winSig === sig && host.childElementCount > 0) continue;
      host.dataset.winSig = sig;

      const isSceneBar = host.id === "scene-window-micro-bar";
      host.innerHTML = `
        <div class="mc-win-head">
          <span class="mc-win-kicker">${porchLit ? "🕯️ 推窗见TA · 暖灯已亮" : "🪟 推窗见TA · 直连私聊余韵"}</span>
          ${isSceneBar ? "" : `<button type="button" class="mc-win-open-btn" data-open-scene-window>全幅小窗 ›</button>`}
        </div>
        <div class="mc-win-actions" role="group" aria-label="氛围小窗微互动">
          ${DEFAULT_MICRO_INTERACTIONS.map((item) => {
            const busy = this._busyAction === item.action;
            const labelHtml = isSceneBar
              ? `<span class="mc-win-lbl-full">${esc(item.label)}</span><span class="mc-win-lbl-short">${esc(item.micro_label || item.short_label)}</span>`
              : esc(item.short_label);
            return `<button type="button" class="mc-win-pill${busy ? " is-sending" : ""}" data-win-action="${esc(item.action)}" ${busy ? "disabled" : ""} title="${esc(item.label)}（写入私聊余韵，稍后聊天时TA会自然提起）">
              <span class="mc-win-pill-ico" aria-hidden="true">${esc(item.icon)}</span>
              <span class="mc-win-pill-label">${labelHtml}</span>
            </button>`;
          }).join("")}
        </div>
      `;

      host.querySelector("[data-open-scene-window]")?.addEventListener("click", () => {
        this.app?.switchView?.("scene");
      });
      host.querySelectorAll("[data-win-action]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const act = btn.getAttribute("data-win-action");
          if (act) void this.triggerMicroInteraction(act);
        });
      });
    }
  }

  async triggerMicroInteraction(action) {
    if (this._busyAction || store.state?.scope === "group") return null;
    this._busyAction = action;
    this._renderWindowMicroStrip(store.state, false);
    try {
      const res = await apiClient.post("window/interact", {
        action,
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
      });
      if (res?.scene_snapshot) {
        store.applyLivePatch({ scene_snapshot: res.scene_snapshot }, "window_interaction");
      }
      const agOk = Boolean(res?.afterglow?.ok);
      const agReason = String(res?.afterglow?.reason || "");
      const suffix = agOk
        ? " · 已写入私聊余韵，稍后聊天时TA会自然提起"
        : agReason === "capability_denied"
          ? " · 前往小屋开启「旅途余韵」即可同步到私聊"
          : "";
      this.app?.ui?.toast?.(`${res?.icon || "✨"} ${res?.reaction_line || "已送出此刻心意"}${suffix}`, "info", 4200);
      return res;
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "微互动发送失败，请稍后重试。", "warn");
      return null;
    } finally {
      this._busyAction = "";
      this._renderWindowMicroStrip(store.state, false);
    }
  }

  // ==================== #5 3~5 天连载微剧情弧（统一暖卡 + 2 行不截断排版） ====================

  _renderStoryArcStrip(state, isGroup) {
    const arc = !isGroup && state.story_arc?.active ? state.story_arc : null;
    const hosts = [
      { el: document.getElementById("sidebar-story-arc-strip"), prefix: "" },
      { el: document.getElementById("mobile-story-arc-strip"), prefix: "m-" },
    ].filter((h) => Boolean(h.el));

    for (const { el: strip, prefix } of hosts) {
      if (!arc) {
        strip.hidden = true;
        continue;
      }
      strip.hidden = false;
      const cur = arc.current_chapter || {};
      const total = Number(arc.chapter_count || (arc.chapters || []).length || 1);
      const curNum = Number(arc.current_chapter_index || 0) + 1;
      const beatText = String(arc.display_beat || cur.beat_summary || "").trim();
      const dataSig = `${arc.arc_id}|${arc.current_chapter_index}|${arc.updated_at || ""}|${beatText}|${this._busyAction === "story_arc" ? "1" : "0"}`;
      if (strip.dataset.arcSig !== dataSig) {
        strip.dataset.arcSig = dataSig;
        const isNight = Boolean(arc.is_night_whisper);
        const busyArc = this._busyAction === "story_arc";
        const isOpen = Boolean(this._arcPopoverOpen);
        const toggleId = prefix ? `${prefix}btn-toggle-arc-chapters` : "btn-toggle-arc-chapters";
        const refreshId = prefix ? `${prefix}btn-refresh-story-arc` : "btn-refresh-story-arc";
        const advanceId = prefix ? `${prefix}btn-advance-story-arc` : "btn-advance-story-arc";
        strip.innerHTML = `
          <div class="mc-story-arc-card${isOpen ? " is-open" : ""}">
            <button type="button" class="mc-arc-pill" id="${toggleId}" aria-expanded="${String(isOpen)}" title="${esc(arc.title)} · ${esc(cur.title || "")}">
              <span class="mc-arc-pill-badge">📖 第 ${curNum}/${total} 幕</span>
              <span class="mc-arc-pill-title">${esc(arc.title)}</span>
              <span class="mc-arc-pill-caret" aria-hidden="true">▾</span>
            </button>
            <div class="mc-arc-drawer" role="region" aria-label="连载微剧情章节" aria-hidden="${String(!isOpen)}"${isOpen ? "" : " inert"}>
              <div class="mc-arc-drawer-inner">
                <div class="mc-arc-cur-head">
                  <span class="mc-arc-cur-title">${esc(cur.title || arc.title)}</span>
                  ${isNight ? `<span class="mc-arc-cur-tag">🌙 夜语</span>` : (arc.theme_tag ? `<span class="mc-arc-cur-tag">${esc(arc.theme_tag)}</span>` : "")}
                </div>
                <p class="mc-arc-beat">${esc(beatText)}</p>
                <ol class="mc-arc-chapters">
                  ${(arc.chapters || []).map((ch, idx) => {
                    const isCur = idx === arc.current_chapter_index;
                    const cls = isCur ? "is-current" : ch.completed ? "is-done" : "";
                    const fullPlace = String(ch.place_name || "").trim();
                    const shortPlace = formatCompactPlaceName(fullPlace);
                    return `<li class="mc-arc-ch ${cls}">
                      <div class="mc-arc-ch-row1">
                        <span class="mc-arc-ch-day">Day ${Number(ch.day_index || idx + 1)}</span>
                        <span class="mc-arc-ch-name">${esc(ch.title || "")}</span>
                      </div>
                      ${shortPlace ? `<div class="mc-arc-ch-place" title="${esc(fullPlace)}">📍 ${esc(shortPlace)}</div>` : ""}
                    </li>`;
                  }).join("")}
                </ol>
                <div class="mc-arc-foot">
                  <button type="button" class="mc-btn mc-btn-xs mc-btn-ghost" id="${refreshId}" ${busyArc ? "disabled" : ""} title="结合最新记忆与日程生成一段新的 4 天微故事">${busyArc ? "生成中…" : "✨ 换段新故事"}</button>
                  <button type="button" class="mc-btn mc-btn-xs mc-btn-quiet" id="${advanceId}" ${busyArc ? "disabled" : ""}>推进下一幕 ›</button>
                </div>
              </div>
            </div>
          </div>
        `;
        strip.querySelector(`#${toggleId}`)?.addEventListener("click", () => {
          this._arcPopoverOpen = !this._arcPopoverOpen;
          this._syncStoryArcOpenState();
        });
        strip.querySelector(`#${refreshId}`)?.addEventListener("click", () => {
          void this.advanceStoryArc({ startNew: true });
        });
        strip.querySelector(`#${advanceId}`)?.addEventListener("click", () => {
          void this.advanceStoryArc({ startNew: false });
        });
      } else {
        this._syncStoryArcOpenState(strip);
      }
    }

    const scenePill = document.getElementById("scene-story-arc-pill");
    const sceneRibbonBar = document.getElementById("scene-arc-ribbon-bar");
    if (scenePill) {
      if (!arc) {
        scenePill.hidden = true;
        if (sceneRibbonBar) sceneRibbonBar.hidden = true;
      } else {
        const cur = arc.current_chapter || {};
        const total = Number(arc.chapter_count || (arc.chapters || []).length || 1);
        const curNum = Number(arc.current_chapter_index || 0) + 1;
        const badge = arc.badge_label || `第 ${curNum}/${total} 幕`;
        const beat = String(arc.display_beat || cur.beat_summary || "").trim();
        scenePill.hidden = false;
        if (sceneRibbonBar) sceneRibbonBar.hidden = false;
        scenePill.textContent = `📖 ${arc.title} · ${badge}`;
        scenePill.title = beat ? `${arc.title}（${badge}）· ${beat}` : `${arc.title} · ${badge}`;
        scenePill._mcArcDetail = { title: arc.title, badge, chapter: cur.title || "", beat };
        if (!scenePill._mcArcBound) {
          scenePill._mcArcBound = true;
          scenePill.addEventListener("click", () => {
            const info = scenePill._mcArcDetail;
            if (!info) return;
            const summary = [info.chapter, info.beat].filter(Boolean).join(" · ");
            this.app?.ui?.toast?.(`📖 ${info.title}（${info.badge}）${summary ? `：${summary}` : ""}`, "info", 4800);
          });
        }
      }
    }
  }

  _syncStoryArcOpenState(targetStrip = null) {
    if (typeof document === "undefined") return;
    const isOpen = Boolean(this._arcPopoverOpen);
    const strips = targetStrip
      ? [targetStrip]
      : [
          document.getElementById("sidebar-story-arc-strip"),
          document.getElementById("mobile-story-arc-strip"),
        ].filter(Boolean);
    for (const strip of strips) {
      const card = strip.querySelector?.(".mc-story-arc-card");
      const btn = strip.querySelector?.(".mc-arc-pill");
      const drawer = strip.querySelector?.(".mc-arc-drawer");
      card?.classList?.toggle("is-open", isOpen);
      btn?.setAttribute?.("aria-expanded", String(isOpen));
      if (drawer) {
        drawer.setAttribute?.("aria-hidden", String(!isOpen));
        drawer.inert = !isOpen;
      }
    }
  }

  async advanceStoryArc({ startNew = false } = {}) {
    if (this._busyAction === "story_arc") return;
    this._busyAction = "story_arc";
    this._renderStoryArcStrip(store.state, false);
    try {
      const res = await apiClient.post("story-arc/advance", {
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        start_new: Boolean(startNew),
      });
      if (res) {
        store.set({ story_arc: res }, "story_arc_advance");
        this.app?.ui?.toast?.(
          startNew
            ? `✨ 已生成新微剧情「${res.title}」`
            : `📖 已进入「${res.title} · ${res.badge_label || ""}」`
        );
      }
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "推进微剧情失败，请稍后重试。", "warn");
    } finally {
      this._busyAction = "";
      this._renderStoryArcStrip(store.state, false);
    }
  }

  // ==================== #3 双城真实奇遇（共雨/共雪/归途亮灯） ====================

  _renderDualCityResonanceChip(state, isGroup) {
    const el = document.getElementById("sidebar-resonance-chip");
    if (!el) return;
    const res = !isGroup ? state.dual_city_resonance : null;
    const primary = res?.active ? res.primary : null;
    if (!primary) {
      el.hidden = true;
      return;
    }
    el.hidden = false;
    el.dataset.resonanceKind = String(primary.kind || "");
    const sig = `${primary.kind}|${primary.badge}|${primary.detail}`;
    if (el.dataset.resSig === sig) return;
    el.dataset.resSig = sig;
    el.innerHTML = `
      <span class="mc-res-ico" aria-hidden="true">${esc(primary.icon || "✨")}</span>
      <div class="mc-res-copy">
        <div class="mc-res-badge">${esc(primary.badge || primary.title || "")}</div>
        <div class="mc-res-detail">${esc(primary.detail || "")}</div>
      </div>
    `;
  }

  // ==================== #2 真实步数点亮巡演迷雾 ====================

  _renderStepFogStrip(state, isGroup) {
    const el = document.getElementById("sidebar-step-fog-strip");
    if (!el) return;
    const fog = !isGroup ? state.step_fog : null;
    if (!fog || (!fog.total_stops && !fog.cumulative_steps && !fog.today_steps)) {
      el.hidden = true;
      return;
    }
    el.hidden = false;
    const nxt = fog.next_milestone;
    const pct = nxt ? Math.max(0, Math.min(100, Number(nxt.progress_pct || 0))) : 100;
    const sig = `${fog.today_steps}|${fog.cumulative_steps}|${fog.unlocked_count}|${fog.total_stops}|${nxt?.place_id || ""}|${this._stepDetailsOpen ? "1" : "0"}`;
    if (el.dataset.stepSig === sig) return;
    el.dataset.stepSig = sig;

    const headline = nxt
      ? `点亮「${nxt.place_name}」· 还差 ${formatStepCount(nxt.remaining_steps)} 步`
      : `已点亮全部 ${fog.total_stops} 处巡演迷雾地标`;
    el.innerHTML = `
      <button type="button" class="mc-step-fog-btn" id="btn-toggle-step-milestones" aria-expanded="${String(this._stepDetailsOpen)}">
        <div class="mc-step-fog-top">
          <span class="mc-step-fog-label">👟 同行步数 · ${formatStepCount(fog.cumulative_steps)} 步</span>
          <span class="mc-step-fog-count">${fog.unlocked_count || 0}/${fog.total_stops || 0}</span>
        </div>
        <div class="mc-step-fog-track" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100">
          <div class="mc-step-fog-fill" style="width: ${pct}%"></div>
        </div>
        <div class="mc-step-fog-sub">${esc(headline)}</div>
      </button>
      ${this._stepDetailsOpen && Array.isArray(fog.milestones) && fog.milestones.length ? `
        <ul class="mc-step-milestone-list">
          ${fog.milestones.slice(0, 6).map((m) => `
            <li class="mc-step-ms-item${m.unlocked ? " is-unlocked" : ""}">
              <span class="mc-step-ms-dot" aria-hidden="true">${m.unlocked ? "✦" : "○"}</span>
              <span class="mc-step-ms-name">${esc(m.place_name)}</span>
              <span class="mc-step-ms-target">${formatStepCount(m.target_steps)} 步</span>
            </li>
          `).join("")}
        </ul>
      ` : ""}
    `;
    el.querySelector("#btn-toggle-step-milestones")?.addEventListener("click", () => {
      this._stepDetailsOpen = !this._stepDetailsOpen;
      this._renderStepFogStrip(store.state, false);
    });
  }

  // ==================== M3 复活历史旧照一键认领横幅 ====================

  _renderLegacyClaimBanner(state, isGroup) {
    const el = document.getElementById("sidebar-legacy-claim-banner");
    if (!el) return;
    const legacy = !isGroup ? state.unclaimed_legacy_footprints : null;
    const total = Number(legacy?.total || 0);
    if (!total || legacy?.can_claim === false) {
      el.hidden = true;
      return;
    }
    el.hidden = false;
    const sig = `${total}|${this._claimingLegacy ? "1" : "0"}`;
    if (el.dataset.claimSig === sig) return;
    el.dataset.claimSig = sig;
    const pins = Number(legacy.photo_pins || 0);
    const alb = Number(legacy.travel_album || 0);
    const mems = Number(legacy.place_memories || 0);
    el.innerHTML = `
      <div class="mc-legacy-copy">
        <strong>✨ 发现 ${total} 条历史足迹待认领</strong>
        <span>含 ${pins} 张旧照 · ${alb} 篇手账 · ${mems} 条回忆</span>
      </div>
      <button type="button" class="mc-btn mc-btn-primary mc-btn-xs" id="btn-claim-legacy-footprints" ${this._claimingLegacy ? "disabled" : ""}>
        ${this._claimingLegacy ? "认领中…" : "一键找回"}
      </button>
    `;
    el.querySelector("#btn-claim-legacy-footprints")?.addEventListener("click", () => {
      void this.claimLegacyFootprints();
    });
  }

  async claimLegacyFootprints() {
    if (this._claimingLegacy || store.state?.scope === "group") return null;
    this._claimingLegacy = true;
    this._renderLegacyClaimBanner(store.state, false);
    try {
      const res = await apiClient.post("footprints/claim-legacy", {
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
      });
      const count = Number(res?.claimed_total || 0);
      if (count > 0) {
        this.app?.ui?.toast?.(`✨ 已安全找回 ${count} 条历史足迹与旧照！`, "info", 4200);
        this._lastPostcardsSig = "";
        await this.app?.refreshState?.({ silent: true, full: true });
      } else {
        this.app?.ui?.toast?.("所有历史足迹均已归属完成。", "info", 2800);
      }
      store.set({ unclaimed_legacy_footprints: { total: 0, can_claim: false } }, "legacy_claimed");
      return res;
    } catch (err) {
      this.app?.ui?.toast?.(err?.message || "认领历史足迹失败，请稍后重试。", "warn");
      return null;
    } finally {
      this._claimingLegacy = false;
      this._renderLegacyClaimBanner(store.state, false);
    }
  }

  // ==================== #4 有声明信片迷你拍立得墙 ====================

  _renderPostcardMiniStrip(state, isGroup) {
    const el = document.getElementById("sidebar-postcard-strip");
    if (!el) return;
    if (isGroup) {
      el.hidden = true;
      return;
    }
    const pins = Array.isArray(state.photo_pins) ? state.photo_pins.filter((p) => p && (p.thumb_ref || p.data_url)) : [];
    const sig = `${state.world?.world_id || ""}|${pins.length}|${pins[0]?.pin_id || ""}`;
    if (sig !== this._lastPostcardsSig) {
      this._lastPostcardsSig = sig;
      void apiClient.get("postcards/feed", {
        role_id: state.world?.role_id || "",
        world_id: state.world?.world_id || "",
        limit: 8,
      }).then((feed) => {
        if (Array.isArray(feed?.items)) {
          this._postcards = feed.items;
          this._paintPostcardMiniStrip(el, this._postcards, pins);
        }
      }).catch(() => {
        this._paintPostcardMiniStrip(el, this._postcards, pins);
      });
    }
    this._paintPostcardMiniStrip(el, this._postcards, pins);
  }

  _paintPostcardMiniStrip(el, feedItems, fallbackPins) {
    const items = (feedItems && feedItems.length ? feedItems : fallbackPins.slice(0, 4).map((p) => ({
      postcard_id: `pin:${p.pin_id}`,
      pin_id: p.pin_id,
      place_name: p.place_name || p.caption || "留影",
      caption: p.caption || "",
      image_url: p.thumb_ref || "",
      data_url: p.data_url || "",
      postmark_date: String(p.taken_at || "").slice(5, 10),
      has_voice_note: false,
      _rawPin: p,
    })));
    if (!items.length) {
      el.hidden = true;
      return;
    }
    const buildMiniStampSvg = (card) => {
      const title = esc(String(card.place_name || card.city || "旅途足迹").slice(0, 8));
      const stamp = esc(String(card.city || "驿站").slice(0, 5));
      return `<svg class="mc-mini-postcard-stamp-svg" viewBox="0 0 160 120" role="img" aria-label="${title}">
        <rect width="160" height="120" fill="var(--mc-indoor-bg)" />
        <path d="M 0 88 Q 48 72 96 84 T 160 76 L 160 120 L 0 120 Z" fill="var(--mc-map-land)" opacity="0.65" />
        <path d="M 24 78 Q 80 28 134 66" fill="none" stroke="var(--mc-map-arc)" stroke-width="2" stroke-dasharray="4 3.5" stroke-linecap="round" />
        <circle cx="24" cy="78" r="4" fill="var(--mc-surface)" stroke="var(--mc-map-distance)" stroke-width="2" />
        <circle cx="134" cy="66" r="4.5" fill="var(--mc-accent)" stroke="var(--mc-surface)" stroke-width="2" />
        <g transform="translate(124 30) rotate(-10)">
          <circle r="16" fill="var(--mc-veil)" stroke="var(--mc-risk)" stroke-width="1.4" />
          <circle r="12.5" fill="none" stroke="var(--mc-accent)" stroke-width="0.8" stroke-dasharray="2.5 2" />
          <text y="3" text-anchor="middle" fill="var(--mc-risk)" font-size="6.5" font-weight="700" font-family="var(--mc-font-serif)">${stamp}</text>
        </g>
        <text x="14" y="106" fill="var(--mc-text-strong)" font-size="9.5" font-weight="600" font-family="var(--mc-font-serif)">${title}</text>
      </svg>`;
    };
    const sortedItems = [...items].sort((a, b) => (resolvePostcardThumb(b) ? 1 : 0) - (resolvePostcardThumb(a) ? 1 : 0));
    const displayItems = sortedItems.slice(0, 4);
    el.hidden = false;
    el.innerHTML = displayItems.map((card, idx) => {
      const src = resolvePostcardThumb(card);
      const dateLbl = String(card.postmark_date || card.created_at || "").slice(5, 10);
      return `<button type="button" class="mc-mini-postcard" data-postcard-idx="${idx}" title="${esc(card.caption || card.place_name || "明信片")}">
        <div class="mc-mini-postcard-frame">
          ${src ? `<img class="mc-mini-postcard-img" src="${esc(src)}" alt="${esc(card.place_name || "明信片")}" loading="lazy" />` : buildMiniStampSvg(card)}
          ${card.has_voice_note ? `<span class="mc-mini-postcard-voice" title="含语音便签">🎙️</span>` : ""}
          ${dateLbl ? `<span class="mc-mini-postcard-date">${esc(dateLbl)}</span>` : ""}
        </div>
        <span class="mc-mini-postcard-cap">${esc(card.place_name || card.caption || "此刻明信片")}</span>
      </button>`;
    }).join("");
    el.querySelectorAll("[data-postcard-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const card = displayItems[Number(btn.getAttribute("data-postcard-idx"))];
        if (!card) return;
        if (card._rawPin) {
          this.app?.ui?.openPhotoLightbox?.(card._rawPin);
        } else {
          void this.app?.travelAlbum?.open?.();
        }
      });
    });
  }

  // ==================== M5 自动绘景透明状态（「上次绘景时间 / 跳过原因」） ====================

  _renderAutoArtStatus(state, isGroup) {
    const autoSt = !isGroup ? state.scene_auto_art_status : null;
    const summaryText = !autoSt
      ? ""
      : !autoSt.enabled
        ? "自动绘景：未开启（可在设置按需启用）"
        : `上次绘景：${formatShortTime(autoSt.last_triggered_at)} · ${autoSt.last_skip_reason_zh || autoSt.status_label || "已就绪"}（今日 ${autoSt.daily_count || 0}/${autoSt.daily_limit || 8}）`;

    const sceneEl = document.getElementById("scene-auto-art-status-pill");
    if (sceneEl) {
      if (!summaryText) {
        sceneEl.hidden = true;
      } else {
        sceneEl.hidden = false;
        sceneEl.textContent = `🎨 ${summaryText}`;
      }
    }
    const settingsEl = document.getElementById("settings-scene-auto-status");
    if (settingsEl) {
      settingsEl.textContent = summaryText || "尚未触发自动绘景";
    }
  }
}

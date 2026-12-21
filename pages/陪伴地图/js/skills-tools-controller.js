/**
 * 陪伴地图 v1.1.0 · 内置 `world-architect` 3 域精简对话工具开关控制器 (SkillsToolsController)
 * ----------------------------------------------------------------------------
 * - 对接 `GET /api/skills/tools` 与 `POST /api/skills/tools/toggle`，实时读取并切换
 *   3 个高内聚地图域工具的启用状态（服务端即时同步 AstrBot `activate/deactivate_llm_tool`
 *   并双重持久化至 SQLite 与插件配置）。
 * - 首次打开以读取态呈现真实服务端状态，区分「宿主已确认」与「本地已保存、宿主待同步」，
 *   以单调请求序号隔离并发读取与写入，并在渲染时保留焦点。
 */

import { apiClient } from "./api-client.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function sanitizeSkillError(err, fallback) {
  const msg = String(err?.message || "").trim();
  if (!msg || /traceback|exception|sql|file "|at\s+\S+:\d+/i.test(msg)) return fallback;
  return msg.slice(0, 140);
}

export const BUILTIN_SKILL_TOOLS = Object.freeze([
  {
    name: "map_observe",
    title: "空间感知与查询（只读 · 群聊安全）",
    desc: "环顾当前室内空间与周边地标（look）、查询路线/天气/距离（check）、查看今日自主行程（itinerary）、回忆胶囊（memories）与旅途手账（album）",
    tier: "basic",
    enabled: true,
  },
  {
    name: "map_room_studio",
    title: "出行、室内共创与场景画作（私聊）",
    desc: "真实通勤与进房（move）、多站行程规划（plan_itinerary）、原子房间共创（cobuild）、多楼层户型改造（edit_indoor / design_floorplan）、L1–L3 共创提案（cocreate_draft）与此刻场景生图（generate_scene_art）",
    tier: "basic",
    enabled: true,
  },
  {
    name: "map_world_edit",
    title: "世界构筑、路网与回忆封存（私聊）",
    desc: "创建全新世界（create_world）、切换 7 套通用模板（apply_template）、编辑地标与路线（add_landmark / manage_place_or_route）、共同愿望清单（manage_wishlist）、封存回忆（pin_memory）与 AI 精绘底图（generate_illustrated_map）",
    tier: "advanced",
    enabled: true,
  },
]);

export function computeSkillToolStats(tools = []) {
  const list = Array.isArray(tools) ? tools : [];
  const total = list.length;
  const enabledCount = list.filter((t) => t && t.enabled !== false).length;
  return { total, enabledCount };
}

export function classifySkillSyncOutcome(res = {}) {
  if (!res || typeof res !== "object") return { ok: false, hostConfirmed: false, notice: "未收到服务端确认，请稍后重试。" };
  if (res.ok === false || res.error) {
    return {
      ok: false,
      hostConfirmed: false,
      notice: sanitizeSkillError({ message: res.message || res.error }, "切换地图工具失败，已恢复原状态。"),
    };
  }
  const warnings = Array.isArray(res.sync_warnings) ? res.sync_warnings.filter(Boolean) : [];
  const hostPending =
    res.host_status === "pending" ||
    res.host_synced === false ||
    warnings.length > 0;
  if (hostPending) {
    return {
      ok: true,
      hostConfirmed: false,
      notice: "本地配置已保存，宿主工具状态待同步（可点击重试或稍后刷新确认）。",
    };
  }
  return { ok: true, hostConfirmed: true, notice: "保存成功（宿主已确认生效）。" };
}

export class SkillsToolsController {
  constructor(app) {
    this.app = app;
    this.tools = BUILTIN_SKILL_TOOLS.map((t) => ({ ...t }));
    this._loading = false;
    this._loaded = false;
    this._busy = false;
    this._reqSeq = 0;
    this._writeSeq = 0;
    this._loadError = "";
    this._syncNotice = "";
    this._syncPending = false;
    this._lastAction = null;
  }

  async openModal() {
    this._syncNotice = "";
    this._loadError = "";
    if (this.app?.ensureModalDom) await this.app.ensureModalDom("modal-skill-guide");
    this.render();
    await this.app?.ui?.openModal?.("modal-skill-guide");
    await this.loadTools({ silent: true });
  }

  async loadTools({ silent = false } = {}) {
    const seq = ++this._reqSeq;
    const writeAtStart = this._writeSeq;
    this._loading = true;
    this._loadError = "";
    this.render();
    try {
      const res = await apiClient.getSkillTools();
      if (seq !== this._reqSeq || writeAtStart !== this._writeSeq) return this.tools;
      if (Array.isArray(res?.tools) && res.tools.length) {
        this.tools = res.tools.map((t) => ({ ...t, enabled: Boolean(t.enabled) }));
        this._loaded = true;
        this._loadError = "";
        if (res?.host_status === "pending" || (Array.isArray(res?.sync_warnings) && res.sync_warnings.length)) {
          this._syncPending = true;
          this._syncNotice = "当前显示最近保存的配置，宿主工具状态待同步。";
        }
      } else {
        throw new Error("未读取到有效工具清单，请稍后重试。");
      }
      return this.tools;
    } catch (err) {
      if (seq !== this._reqSeq || writeAtStart !== this._writeSeq) return this.tools;
      const msg = sanitizeSkillError(err, "读取地图技能工具状态失败，请稍后重试。");
      this._loadError = msg;
      if (!silent) this.app?.ui?.toast?.(msg, "warn");
      return this.tools;
    } finally {
      if (seq === this._reqSeq) {
        this._loading = false;
        this.render();
      }
    }
  }

  async toggleTool(toolName, enabled) {
    if (this._busy || !this._loaded) return false;
    const prev = this.tools.map((t) => ({ ...t }));
    const seq = ++this._reqSeq;
    const writeSeq = ++this._writeSeq;
    this._busy = true;
    this._syncNotice = "";
    this._syncPending = false;
    this._lastAction = { type: "toggle", toolName, enabled: Boolean(enabled) };
    this.tools = this.tools.map((t) => (t.name === toolName ? { ...t, enabled: Boolean(enabled) } : t));
    this.render();
    try {
      const res = await apiClient.toggleSkillTools({ tool_name: toolName, enabled: Boolean(enabled) });
      if (writeSeq !== this._writeSeq || seq !== this._reqSeq) return false;
      const outcome = classifySkillSyncOutcome(res);
      if (!outcome.ok) {
        this.tools = prev;
        this._syncNotice = outcome.notice;
        this._syncPending = false;
        this.app?.ui?.toast?.(outcome.notice, "risk");
        return false;
      }
      if (Array.isArray(res?.tools) && res.tools.length) {
        this.tools = res.tools.map((t) => ({ ...t, enabled: Boolean(t.enabled) }));
      }
      this._loaded = true;
      this._syncPending = !outcome.hostConfirmed;
      this._syncNotice = outcome.notice;
      const target = this.tools.find((t) => t.name === toolName);
      const statusSuffix = outcome.hostConfirmed ? "（宿主已确认）" : "（本地已保存，宿主待同步）";
      this.app?.ui?.toast?.(
        `${target?.title || toolName} 已${enabled ? "开启" : "关闭"}${statusSuffix}`,
        outcome.hostConfirmed ? undefined : "warn"
      );
      return true;
    } catch (err) {
      if (writeSeq !== this._writeSeq) return false;
      this.tools = prev;
      const msg = sanitizeSkillError(err, "切换工具开关失败，已保留原状态。");
      this._syncNotice = msg;
      this.app?.ui?.toast?.(msg, "risk");
      return false;
    } finally {
      if (writeSeq === this._writeSeq) {
        this._busy = false;
        this.render();
      }
    }
  }

  async applyPreset(preset) {
    if (this._busy || !this._loaded) return false;
    const prev = this.tools.map((t) => ({ ...t }));
    const seq = ++this._reqSeq;
    const writeSeq = ++this._writeSeq;
    this._busy = true;
    this._syncNotice = "";
    this._syncPending = false;
    this._lastAction = { type: "preset", preset };
    this.render();
    try {
      const res = await apiClient.toggleSkillTools({ preset });
      if (writeSeq !== this._writeSeq || seq !== this._reqSeq) return false;
      const outcome = classifySkillSyncOutcome(res);
      if (!outcome.ok) {
        this.tools = prev;
        this._syncNotice = outcome.notice;
        this.app?.ui?.toast?.(outcome.notice, "risk");
        return false;
      }
      if (Array.isArray(res?.tools) && res.tools.length) {
        this.tools = res.tools.map((t) => ({ ...t, enabled: Boolean(t.enabled) }));
      }
      this._loaded = true;
      this._syncPending = !outcome.hostConfirmed;
      this._syncNotice = outcome.notice;
      const totalCount = this.tools.length;
      const enabledCount = this.tools.filter((t) => t?.enabled !== false).length;
      const suffix = outcome.hostConfirmed ? "（宿主已确认）" : "（本地已保存，宿主待同步）";
      const label =
        preset === "all" || preset === "companion"
          ? `已开启全部 ${totalCount} 个地图域工具${suffix}`
          : `已切换为仅开启 ${enabledCount} 个基础工具${suffix}`;
      this.app?.ui?.toast?.(label, outcome.hostConfirmed ? undefined : "warn");
      return true;
    } catch (err) {
      if (writeSeq !== this._writeSeq) return false;
      this.tools = prev;
      const msg = sanitizeSkillError(err, "应用工具预设失败，已保留原状态。");
      this._syncNotice = msg;
      this.app?.ui?.toast?.(msg, "risk");
      return false;
    } finally {
      if (writeSeq === this._writeSeq) {
        this._busy = false;
        this.render();
      }
    }
  }

  async retryLastSync() {
    if (this._busy) return false;
    const act = this._lastAction;
    if (act?.type === "toggle") return this.toggleTool(act.toolName, act.enabled);
    if (act?.type === "preset") return this.applyPreset(act.preset);
    return this.loadTools({ silent: false });
  }

  render() {
    if (typeof document === "undefined") return;
    const body = document.getElementById("skill-guide-body");
    if (!body) return;

    const active = document.activeElement;
    const focusTool = active && body.contains?.(active) ? active.getAttribute?.("data-skill-tool") : null;
    const focusId = active && body.contains?.(active) ? active.id : "";

    const { total, enabledCount } = computeSkillToolStats(this.tools);
    const basicCount = this.tools.filter((t) => t?.tier === "basic").length;
    const controlsDisabled = this._busy || !this._loaded;
    const badgeText = !this._loaded
      ? (this._loading ? "正在读取…" : "尚未同步")
      : this._loading
      ? `${enabledCount} / ${total}（上次确认 · 刷新中）`
      : `${enabledCount} / ${total} 已开启`;

    const statusBanner = this._loadError
      ? `<div class="mc-hint" role="alert" id="skill-tools-status-banner" style="margin-top:8px;">⚠️ ${esc(this._loadError)} <button type="button" class="mc-btn mc-btn-xs" id="btn-skill-retry">重新读取</button></div>`
      : this._syncNotice
      ? `<div class="mc-hint" role="status" id="skill-tools-status-banner" style="margin-top:8px;">${this._syncPending ? "⏳" : "✅"} ${esc(this._syncNotice)}${this._syncPending ? ` <button type="button" class="mc-btn mc-btn-xs" id="btn-skill-retry">重试同步</button>` : ""}</div>`
      : "";

    const listMarkup = !this._loaded
      ? `<div class="mc-hint" id="skill-tools-loading-state" style="padding:14px 4px;">${this._loading ? "正在读取服务端实际工具启用状态…" : "暂未获取到服务端工具状态，请点击「重新读取」。"}</div>`
      : this.tools
          .map((t) => {
            const isOn = t.enabled !== false;
            const tierLabel = t.tier === "basic" ? "基础" : "进阶";
            return `
              <label class="mc-skill-tool-card ${isOn ? "is-on" : "is-off"}">
                <div class="mc-skill-tool-meta">
                  <div class="mc-skill-tool-head">
                    <strong class="mc-skill-tool-title">${esc(t.title || t.name)}</strong>
                    <span class="mc-badge ${t.tier === "basic" ? "mc-badge-ok" : ""}">${tierLabel}</span>
                  </div>
                  <code class="mc-skill-tool-code">${esc(t.name)}</code>
                  <span class="mc-skill-tool-desc">${esc(t.desc)}</span>
                </div>
                <span class="mc-switch">
                  <input
                    type="checkbox"
                    role="switch"
                    data-skill-tool="${esc(t.name)}"
                    ${isOn ? "checked" : ""}
                    ${controlsDisabled ? "disabled" : ""}
                    aria-label="切换工具 ${esc(t.title || t.name)}"
                  />
                  <span class="mc-switch-track" aria-hidden="true"></span>
                </span>
              </label>
            `;
          })
          .join("");

    body.innerHTML = `
      <div class="mc-skill-hero">
        <div class="mc-skill-hero-top">
          <span class="mc-badge mc-badge-ok">🧩 内置 Agent Skill</span>
          <span class="mc-badge ${this._loaded && enabledCount === total ? "mc-badge-ok" : "mc-badge-warn"}" id="skill-tools-count-badge">${esc(badgeText)}</span>
        </div>
        <code class="mc-skill-path">skills/world-architect/SKILL.md</code>
        <p class="mc-hint" style="margin:6px 0 0;">面向 AstrBot 对话与世界工坊的通用空间设计 & 自主行程技能，按当前服务端实际状态逐项启停对话工具。</p>
        ${statusBanner}
      </div>
      <div class="mc-skill-toolbar">
        <span class="mc-skill-h4">对话可用地图工具（${total} 项）</span>
        <div class="mc-skill-preset-btns">
          <button type="button" class="mc-btn mc-btn-xs" id="btn-skill-preset-all" ${controlsDisabled ? "disabled" : ""}>全部开启（${total} 项）</button>
          <button type="button" class="mc-btn mc-btn-xs" id="btn-skill-preset-basic" ${controlsDisabled ? "disabled" : ""}>仅基础工具（${basicCount} 项）</button>
        </div>
      </div>
      <div class="mc-skill-tools-grid" id="skill-tools-switch-list">${listMarkup}</div>
    `;

    body.querySelector("#btn-skill-preset-all")?.addEventListener("click", () => this.applyPreset("all"));
    body.querySelector("#btn-skill-preset-basic")?.addEventListener("click", () => this.applyPreset("basic"));
    body.querySelector("#btn-skill-retry")?.addEventListener("click", () => {
      if (this._loadError || !this._loaded) this.loadTools({ silent: false });
      else this.retryLastSync();
    });
    body.querySelectorAll("[data-skill-tool]").forEach((input) => {
      input.addEventListener("change", (ev) => {
        const name = input.getAttribute("data-skill-tool");
        if (name) this.toggleTool(name, Boolean(ev.target.checked));
      });
    });

    if (focusTool) {
      const target = [...body.querySelectorAll("[data-skill-tool]")].find((el) => el.getAttribute("data-skill-tool") === focusTool);
      if (target && !target.disabled) target.focus?.({ preventScroll: true });
    } else if (focusId) {
      const target = body.querySelector(`#${focusId}`);
      if (target && !target.disabled) target.focus?.({ preventScroll: true });
    }
  }
}

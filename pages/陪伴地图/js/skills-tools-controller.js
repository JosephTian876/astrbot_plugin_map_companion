/**
 * 陪伴地图 v1.1.0 · 内置 `world-architect` 3 域精简对话工具开关控制器 (SkillsToolsController)
 * ----------------------------------------------------------------------------
 * - 对接 `GET /api/skills/tools` 与 `POST /api/skills/tools/toggle`，实时读取并切换
 *   3 个高内聚地图域工具的启用状态（服务端即时同步 AstrBot `activate/deactivate_llm_tool`
 *   并双重持久化至 SQLite 与插件配置）。
 * - 提供「全部开启」「仅只读感知」一键预设与单工具即时开关（数量全部随服务端动态计算）。
 */

import { apiClient } from "./api-client.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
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

export class SkillsToolsController {
  constructor(app) {
    this.app = app;
    this.tools = BUILTIN_SKILL_TOOLS.map((t) => ({ ...t }));
    this._loading = false;
    this._busy = false;
  }

  async openModal() {
    this.render();
    this.app?.ui?.openModal?.("modal-skill-guide");
    await this.loadTools({ silent: true });
  }

  async loadTools({ silent = false } = {}) {
    if (this._loading) return this.tools;
    this._loading = true;
    try {
      const res = await apiClient.getSkillTools();
      if (Array.isArray(res?.tools) && res.tools.length) {
        this.tools = res.tools.map((t) => ({ ...t, enabled: Boolean(t.enabled) }));
      }
      this.render();
      return this.tools;
    } catch (err) {
      if (!silent) {
        this.app?.ui?.toast?.(err?.message || "拉取地图技能工具状态失败", "warn");
      }
      this.render();
      return this.tools;
    } finally {
      this._loading = false;
    }
  }

  async toggleTool(toolName, enabled) {
    if (this._busy) return;
    const prev = this.tools.map((t) => ({ ...t }));
    this._busy = true;
    this.tools = this.tools.map((t) => (t.name === toolName ? { ...t, enabled: Boolean(enabled) } : t));
    this.render();
    try {
      const res = await apiClient.toggleSkillTools({ tool_name: toolName, enabled: Boolean(enabled) });
      if (Array.isArray(res?.tools) && res.tools.length) {
        this.tools = res.tools.map((t) => ({ ...t, enabled: Boolean(t.enabled) }));
      }
      const target = this.tools.find((t) => t.name === toolName);
      this.app?.ui?.toast?.(
        `${target?.title || toolName} 已${enabled ? "开启" : "关闭"}（即时生效）`
      );
    } catch (err) {
      this.tools = prev;
      this.app?.ui?.toast?.(err?.message || "切换工具开关失败", "risk");
    } finally {
      this._busy = false;
      this.render();
    }
  }

  async applyPreset(preset) {
    if (this._busy) return;
    const prev = this.tools.map((t) => ({ ...t }));
    this._busy = true;
    try {
      const res = await apiClient.toggleSkillTools({ preset });
      if (Array.isArray(res?.tools) && res.tools.length) {
        this.tools = res.tools.map((t) => ({ ...t, enabled: Boolean(t.enabled) }));
      }
      const totalCount = this.tools.length;
      const basicCount = this.tools.filter((t) => t?.tier === "basic").length;
      const enabledCount = this.tools.filter((t) => t?.enabled !== false).length;
      const label =
        preset === "all"
          ? `已开启全部 ${totalCount} 个地图工具`
          : preset === "companion"
          ? `已切换为默认精简 3 域陪伴模式（${enabledCount} 个核心工具，省 78% Token）`
          : `已切换为仅开启 ${basicCount || enabledCount} 个基础工具`;
      this.app?.ui?.toast?.(label);
    } catch (err) {
      this.tools = prev;
      this.app?.ui?.toast?.(err?.message || "应用工具预设失败", "risk");
    } finally {
      this._busy = false;
      this.render();
    }
  }

  render() {
    if (typeof document === "undefined") return;
    const body = document.getElementById("skill-guide-body");
    if (!body) return;
    const { total, enabledCount } = computeSkillToolStats(this.tools);

    body.innerHTML = `
      <div class="mc-skill-hero">
        <div class="mc-skill-hero-top">
          <span class="mc-badge mc-badge-ok">🧩 内置 Agent Skill</span>
          <span class="mc-badge ${enabledCount === total ? "mc-badge-ok" : "mc-badge-warn"}" id="skill-tools-count-badge">${enabledCount} / ${total} 已开启</span>
        </div>
        <code class="mc-skill-path">skills/world-architect/SKILL.md</code>
        <p class="mc-hint" style="margin:6px 0 0;">面向 AstrBot 对话与世界工坊的 100% 角色中立通用空间设计 & 自主行程技能，可按需逐项启停对话工具（无需重启）。</p>
      </div>
      <div class="mc-skill-toolbar">
        <span class="mc-skill-h4">对话可用地图工具（${total} 项）</span>
        <div class="mc-skill-preset-btns">
          <button type="button" class="mc-btn mc-btn-xs" id="btn-skill-preset-companion" ${this._busy ? "disabled" : ""}>默认 3 域陪伴</button>
          <button type="button" class="mc-btn mc-btn-xs" id="btn-skill-preset-all" ${this._busy ? "disabled" : ""}>全部开启</button>
          <button type="button" class="mc-btn mc-btn-xs" id="btn-skill-preset-basic" ${this._busy ? "disabled" : ""}>仅基础工具</button>
        </div>
      </div>
      <div class="mc-skill-tools-grid" id="skill-tools-switch-list">
        ${this.tools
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
                    ${this._busy ? "disabled" : ""}
                    aria-label="切换工具 ${esc(t.title || t.name)}"
                  />
                  <span class="mc-switch-track" aria-hidden="true"></span>
                </span>
              </label>
            `;
          })
          .join("")}
      </div>
    `;

    body.querySelector("#btn-skill-preset-companion")?.addEventListener("click", () => this.applyPreset("companion"));
    body.querySelector("#btn-skill-preset-all")?.addEventListener("click", () => this.applyPreset("all"));
    body.querySelector("#btn-skill-preset-basic")?.addEventListener("click", () => this.applyPreset("basic"));
    body.querySelectorAll("[data-skill-tool]").forEach((input) => {
      input.addEventListener("change", (ev) => {
        const name = input.getAttribute("data-skill-tool");
        if (name) this.toggleTool(name, Boolean(ev.target.checked));
      });
    });
  }
}

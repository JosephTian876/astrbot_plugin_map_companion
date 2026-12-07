/**
 * 陪伴地图 v3.4.0 · 内置 `world-architect` Skill 工具逐项开关控制器 (SkillsToolsController)
 * ----------------------------------------------------------------------------
 * - 对接 `GET /api/skills/tools` 与 `POST /api/skills/tools/toggle`，实时读取并切换
 *   全部 14 个地图对话工具的启用状态（服务端即时同步 AstrBot `activate/deactivate_llm_tool`
 *   并双重持久化至 SQLite 与插件配置）。
 * - 提供「全部开启」「仅基础工具」一键预设与单工具即时开关（数量全部随服务端动态计算）。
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
    name: "map_look_around",
    title: "环顾当前地图与室内空间",
    desc: "看见当前室内平面灯光、摆设、墙地材质、周边地标、天气与地图画面",
    tier: "basic",
    enabled: true,
  },
  {
    name: "map_cobuild_room",
    title: "与用户原子共创室内房间",
    desc: "非破坏性增量摆放/移动/旋转家具、粉刷墙面地板与调节灯光氛围（含审批门控）",
    tier: "basic",
    enabled: true,
  },
  {
    name: "map_check_world",
    title: "查询周边地标/路线/天气/回忆",
    desc: "零冗余读取周边 POI、到用户城市距离与时差（仅私聊）、实时天气及此地回忆相册",
    tier: "basic",
    enabled: true,
  },
  {
    name: "map_pin_memory",
    title: "封存地点回忆或钉上照片",
    desc: "在当前地点或房间封存回忆胶囊或钉上照片，并同步写入记忆伴侣与实时墙面",
    tier: "advanced",
    enabled: true,
  },
  {
    name: "map_apply_world_template",
    title: "切换内置世界模板",
    desc: "一键切换 7 套零成本内置通用世界模板（公寓 / Loft / 江南雅院 / 校园 / 海滨 / 星象塔 / 陆行舰）",
    tier: "basic",
    enabled: false,
  },
  {
    name: "map_edit_indoor_layout",
    title: "精细改造室内户型",
    desc: "增量增删楼层与房间、更换 6 种地板材质、摆放/旋转 16 件家具或开启移动基地",
    tier: "basic",
    enabled: false,
  },
  {
    name: "map_design_floorplan",
    title: "整体构筑建筑平面图",
    desc: "一次性设计多房间建筑平面图、门窗开合与家具排版（自动防重叠）",
    tier: "basic",
    enabled: false,
  },
  {
    name: "map_add_landmark",
    title: "新增地标与路网",
    desc: "在当前真实或架空世界新增一处地标并自动连接通行路线",
    tier: "basic",
    enabled: false,
  },
  {
    name: "map_generate_illustrated_map",
    title: "AI 精绘室内/手绘底图",
    desc: "后台生成并永久缓存 AI 精绘室内俯视图或水彩手绘地图底图",
    tier: "basic",
    enabled: false,
  },
  {
    name: "map_create_world",
    title: "一句话创建全新世界",
    desc: "按自然语言描述从零构筑全新的真实城市或架空幻想世界（含地标、路网与居所）",
    tier: "advanced",
    enabled: false,
  },
  {
    name: "map_plan_itinerary",
    title: "规划多站自主行程",
    desc: "为伙伴编排带出发时间、交通方式与停留时长的多站日程计划，到点自动真实通勤",
    tier: "advanced",
    enabled: false,
  },
  {
    name: "map_move_to_place",
    title: "发起通勤或步入房间",
    desc: "发起前往任意地标的真实通勤动画，或自然步入当前居所的指定室内房间",
    tier: "advanced",
    enabled: true,
  },
  {
    name: "map_manage_place_or_route",
    title: "编辑地标与连接路线",
    desc: "修改/删除已有地标信息，或创建/调整任意两处地标间的交通路线与耗时",
    tier: "advanced",
    enabled: false,
  },
  {
    name: "map_generate_scene_art",
    title: "绘制此刻场景插画",
    desc: "为伙伴当前所在地点、天气与心境即时绘制「此刻场景」插画并收入旅途手账",
    tier: "advanced",
    enabled: false,
  },
  {
    name: "map_manage_wishlist",
    title: "管理共同愿望清单地标",
    desc: "仅限私聊：添加想去的地标到共同愿望清单、完成打卡或移出清单，并写入空间记忆桥接",
    tier: "advanced",
    enabled: false,
  },
  {
    name: "map_cocreate_draft",
    title: "统一地图共创引擎入口（便签/主题/小组件/小机关/建筑师）",
    desc: "按需读取共创指南，发起或回滚 L1 便利贴与故事线、L2 主题氛围与 MCBP2 蓝图、L3 安全小组件与温柔小机关，及 10 项建筑师工作流",
    tier: "basic",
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
          ? `已切换为默认精简陪伴 5+1（${enabledCount} 个核心工具，省 64% Token）`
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
          <button type="button" class="mc-btn mc-btn-xs" id="btn-skill-preset-companion" ${this._busy ? "disabled" : ""}>精简陪伴 (5+1)</button>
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

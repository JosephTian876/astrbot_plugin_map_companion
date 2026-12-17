/**
 * 陪伴地图 v2.5 · 首次「欢迎设定你的世界」引导卡 + 内置 `world-architect` Skill 速查窗
 * ----------------------------------------------------------------------------
 * 1. 当用户仍停留在默认未自定义的预置世界且未跳过时，展示柔和无打扰的「欢迎设定你的世界」浮卡：
 *    - 一键「✨ 从已连接人设自动生成」
 *    - 一键「🌍 搜任意真实城市建家」
 *    - 一键「🗂️ 挑选 7 套通用世界模板」
 *    - 「暂时跳过」写入服务端 `ui_prefs.dismissed_hints`（经由 StateStore 安全持久化）
 * 2. 提供 Ctrl+K 搜索 `skill` / `技能` / `内置技能` / `world-architect` 触发的中文内置技能速查弹窗。
 */

import { store } from "./state-store.js";
import { BUILTIN_SKILL_TOOLS } from "./skills-tools-controller.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export const BUILTIN_SKILL_SUMMARY = Object.freeze({
  name: "world-architect",
  title: "世界架构师内置技能（world-architect）",
  path: "skills/world-architect/SKILL.md",
  subtitle: "面向 AstrBot 对话与世界工坊的 100% 角色中立通用空间设计技能",
  tools: BUILTIN_SKILL_TOOLS.map((t) => ({ name: t.name, title: t.title, desc: t.desc, tier: t.tier })),
  highlights: [
    "7 套通用世界模板：现代暖光公寓 / 都市复式 Loft / 江南古风雅院 / 青春校园 / 海滨小屋 / 奇幻星象塔楼 / 移动陆行舰",
    "6 种建筑级矢量地板（原木条纹 / 人字拼木 / 榻榻米 / 石板 / 水磨石 / 编织地毯）与 16 件可 90° 旋转家具",
    "此刻场景支持智能融合与用户指令优先两种重绘模式，成图可保存至历史手账。",
    "可在「⚙️ 设置 → 🧠 模型配置」按任务为提示词润色、人设生世界与 AI 识图独立指派模型",
  ],
});

export class WorldWelcomeCardController {
  constructor(app) {
    this.app = app;
    this._bound = false;
    this._dismissedLocally = false;
  }

  bindEvents() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    const scrollBehavior = () =>
      Boolean(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) ? "auto" : "smooth";

    document.getElementById("btn-welcome-from-persona")?.addEventListener("click", () => {
      this.dismiss({ persist: false });
      store.set({ workshopOpen: true }, "welcome_persona");
      requestAnimationFrame(() => {
        if (!store.state.workshopOpen) return;
        const input = document.getElementById("persona-world-input");
        input?.scrollIntoView?.({ behavior: scrollBehavior(), block: "center" });
        input?.focus?.();
      });
    });

    document.getElementById("btn-welcome-real-city")?.addEventListener("click", () => {
      this.dismiss({ persist: false });
      this.app?.ui?.openModal?.("modal-ai-builder");
      const modeSel = document.getElementById("ai-builder-mode");
      if (modeSel) {
        modeSel.value = "real";
        modeSel.dispatchEvent?.(new Event("change"));
      }
      requestAnimationFrame(() => {
        if (!document.getElementById("modal-ai-builder")?.classList?.contains?.("is-open")) return;
        const promptEl = document.getElementById("ai-builder-prompt");
        if (promptEl && !promptEl.value.trim()) {
          promptEl.placeholder = "例如：帮我在京都鸭川边建一间温馨町屋，周围有咖啡馆、旧书店与哲学之道…";
        }
        promptEl?.focus?.();
      });
    });

    document.getElementById("btn-welcome-pick-template")?.addEventListener("click", () => {
      this.dismiss({ persist: false });
      store.set({ workshopOpen: true }, "welcome_templates");
      requestAnimationFrame(() => {
        if (!store.state.workshopOpen) return;
        document.getElementById("workshop-template-grid")?.scrollIntoView?.({ behavior: scrollBehavior(), block: "start" });
      });
    });

    document.getElementById("btn-welcome-dismiss")?.addEventListener("click", () => {
      this.dismiss({ persist: true });
    });

    document.getElementById("btn-skill-open-workshop")?.addEventListener("click", () => {
      this.app?.ui?.closeModal?.("modal-skill-guide");
      store.set({ workshopOpen: true }, "skill_open_workshop");
    });

    document.getElementById("btn-skill-open-models")?.addEventListener("click", () => {
      this.app?.ui?.closeModal?.("modal-skill-guide");
      this.app?.globalSearch?.jumpToSettingField?.("settings-model-config-section");
    });
  }

  shouldShow(state) {
    if (!state || this._dismissedLocally) return false;
    if (state.scope === "group") return false;
    if (state.activeView !== "map") return false;
    if (state.workshopOpen) return false;
    if (store.isHintDismissed?.("world_welcome_card")) return false;
    return Boolean(state.welcome_needed);
  }

  render(state) {
    if (typeof document === "undefined") return;
    const card = document.getElementById("world-welcome-card");
    if (!card) return;
    const visible = this.shouldShow(state);
    card.hidden = !visible;
    if (!visible) return;

    const sub = document.getElementById("welcome-card-sub");
    if (sub) {
      const prof = state.connected_role_profile;
      sub.textContent =
        prof?.connected && prof?.role_name
          ? `已连接伙伴「${prof.role_name}」，三选一即可为你们定制专属世界与常驻居所：`
          : "当前为默认示例世界，三选一即可在几秒内搭建属于你们的专属地图与居所：";
    }
  }

  isVisible() {
    if (typeof document !== "undefined") {
      const card = document.getElementById("world-welcome-card");
      if (card && !card.hidden) return true;
    }
    return this.shouldShow(store.state);
  }

  dismiss({ persist = true } = {}) {
    this._dismissedLocally = true;
    const card = typeof document !== "undefined" ? document.getElementById("world-welcome-card") : null;
    if (card) card.hidden = true;
    if (persist) {
      this.app?.dismissHint?.("world_welcome_card");
    }
    if (this.app?.tour?._deferredForWelcome) {
      this.app.tour.resumeAfterWelcome?.();
    }
  }

  openSkillGuideModal() {
    if (typeof document === "undefined") return;
    if (this.app?.skillsTools?.openModal) {
      this.app.skillsTools.openModal();
      return;
    }
    const body = document.getElementById("skill-guide-body");
    if (body) {
      const s = BUILTIN_SKILL_SUMMARY;
      body.innerHTML = `
        <div class="mc-skill-hero">
          <span class="mc-badge mc-badge-ok">🧩 内置 Agent Skill</span>
          <code class="mc-skill-path">${esc(s.path)}</code>
          <p class="mc-hint" style="margin:6px 0 0;">${esc(s.subtitle)}</p>
        </div>
        <div class="mc-skill-section">
          <h4 class="mc-skill-h4">对话中可直接调用的 ${s.tools.length} 个内置工具</h4>
          <ul class="mc-skill-list">
            ${s.tools
              .map(
                (t) =>
                  `<li><code>${esc(t.name)}</code><span>${esc(t.desc)}</span></li>`
              )
              .join("")}
          </ul>
        </div>
      `;
    }
    this.app?.ui?.openModal?.("modal-skill-guide");
  }
}

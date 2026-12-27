/**
 * 陪伴地图 v1.2 · 首次三步轻引导向导（人设世界 / 渲染档位 / 一键标准陪伴联动）
 * + 内置 `world-architect` Skill 速查窗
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

export const ONBOARDING_WIZARD_STEPS = Object.freeze([
  Object.freeze({ step: 1, key: "world", label: "起点世界" }),
  Object.freeze({ step: 2, key: "tier", label: "画质档位" }),
  Object.freeze({ step: 3, key: "linkage", label: "陪伴联动" }),
]);

export const ONBOARDING_TIER_OPTIONS = Object.freeze([
  Object.freeze({
    tier: "full",
    icon: "🌍",
    title: "完整 3D 地球",
    desc: "立体建筑、地形与天光（推荐）",
  }),
  Object.freeze({
    tier: "flat",
    icon: "🗺️",
    title: "轻量 2D 平面",
    desc: "清晰省电，核显与旧机流畅",
  }),
  Object.freeze({
    tier: "text",
    icon: "📝",
    title: "极速纯文字",
    desc: "零 WebGL 开销，秒开行程与状态",
  }),
]);

export const BUILTIN_SKILL_SUMMARY = Object.freeze({
  name: "world-architect",
  title: "世界架构师内置技能（world-architect）",
  path: "skills/world-architect/SKILL.md",
  subtitle: "面向 AstrBot 对话与世界工坊的 100% 角色中立通用空间设计技能",
  tools: BUILTIN_SKILL_TOOLS.map((t) => ({ name: t.name, title: t.title, desc: t.desc, tier: t.tier })),
  highlights: [
    "7 套通用世界模板：现代暖光公寓 / 都市复式 Loft / 江南古风雅院 / 青春校园 / 海滨小屋 / 奇幻星象塔楼 / 移动陆行舰",
    "6 种建筑级矢量地板（原木条纹 / 人字拼木 / 榻榻米 / 石板 / 水磨石 / 编织地毯）与 41 件可 90° 旋转家具",
    "此刻场景支持智能融合与用户指令优先两种重绘模式，成图可保存至历史手账。",
    "可在「⚙️ 设置 → 🧠 模型配置」按任务为提示词润色、人设生世界与 AI 识图独立指派模型",
  ],
});

function renderWizardSkeleton() {
  const stepTabs = ONBOARDING_WIZARD_STEPS.map(
    (s) =>
      `<button type="button" class="mc-welcome-step-pill${s.step === 1 ? " is-active" : ""}" data-welcome-step="${s.step}" aria-selected="${s.step === 1 ? "true" : "false"}"><span class="mc-welcome-step-num">${s.step}</span><span>${esc(s.label)}</span></button>`
  ).join("");
  const tierCards = ONBOARDING_TIER_OPTIONS.map(
    (opt) =>
      `<button type="button" class="mc-welcome-tier-card" data-wizard-tier="${esc(opt.tier)}"><span class="mc-welcome-tier-ico" aria-hidden="true">${opt.icon}</span><span class="mc-welcome-tier-copy"><strong>${esc(opt.title)}</strong><small>${esc(opt.desc)}</small></span></button>`
  ).join("");

  return `
    <div class="mc-welcome-head">
      <strong class="mc-welcome-title">✨ 欢迎来到陪伴地图</strong>
      <div class="mc-welcome-head-actions">
        <button type="button" class="mc-btn mc-btn-xs mc-btn-ghost" id="btn-welcome-toggle" aria-expanded="false">展开</button>
        <button type="button" class="mc-btn mc-btn-xs mc-btn-ghost" id="btn-welcome-dismiss" title="稍后再说（可随时在世界工坊定制）">稍后再说</button>
      </div>
    </div>
    <nav class="mc-welcome-stepper" role="tablist" aria-label="首次使用三步引导">${stepTabs}</nav>

    <div class="mc-welcome-pane" data-welcome-pane="1">
      <p class="mc-welcome-sub" id="welcome-card-sub">当前为开箱示例世界，选一种方式几秒搭建属于你们的专属地图与居所：</p>
      <div class="mc-welcome-actions">
        <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-welcome-from-persona">✨ 按当前人设生成</button>
        <button type="button" class="mc-btn mc-btn-sm" id="btn-welcome-real-city">🌍 搜真实城市建家</button>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-welcome-pick-template">🗂️ 挑选 7 套通用模板</button>
      </div>
    </div>

    <div class="mc-welcome-pane" data-welcome-pane="2" hidden>
      <p class="mc-welcome-sub">按当前设备性能挑选最顺手的地图模式（随时可在顶部切换）：</p>
      <div class="mc-welcome-tier-grid">${tierCards}</div>
      <p class="mc-welcome-tip">国内直连与多镜像兜底已自动就绪，无代理也能顺畅查看。</p>
    </div>

    <div class="mc-welcome-pane" data-welcome-pane="3" hidden>
      <p class="mc-welcome-sub" id="welcome-linkage-sub">连接「我会永远陪着你」后，可一键同步人设、头像、心情、日程与共同记忆。</p>
      <div class="mc-welcome-linkage-box" id="welcome-linkage-status"></div>
      <div class="mc-welcome-actions">
        <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-welcome-apply-standard">✨ 一键开启「标准陪伴联动」</button>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-welcome-finish">🚀 进入我的世界</button>
      </div>
    </div>

    <div class="mc-welcome-foot">
      <button type="button" class="mc-btn mc-btn-xs mc-btn-ghost" id="btn-welcome-prev" hidden>← 上一步</button>
      <span class="mc-welcome-step-caption" id="welcome-step-caption">第 1 / 3 步 · 定制起点世界</span>
      <button type="button" class="mc-btn mc-btn-xs mc-btn-quiet" id="btn-welcome-next">下一步 →</button>
    </div>
  `;
}

export class WorldWelcomeCardController {
  constructor(app) {
    this.app = app;
    this._bound = false;
    this._dismissedLocally = false;
    this._step = 1;
    this._applyingPreset = false;
  }

  _ensureMounted() {
    if (typeof document === "undefined") return null;
    const card = document.getElementById("world-welcome-card");
    if (!card) return null;
    if (!card.querySelector(".mc-welcome-stepper") && !document.getElementById("btn-welcome-from-persona")) {
      card.innerHTML = renderWizardSkeleton();
      card.dataset.wizardMounted = "true";
    }
    return card;
  }

  setStep(step) {
    const next = Math.max(1, Math.min(3, Number(step) || 1));
    this._step = next;
    if (typeof document === "undefined") return next;
    const card = document.getElementById("world-welcome-card");
    if (!card) return next;
    card.querySelectorAll?.("[data-welcome-step]")?.forEach?.((btn) => {
      const active = Number(btn.getAttribute("data-welcome-step")) === next;
      btn.classList?.toggle?.("is-active", active);
      btn.setAttribute?.("aria-selected", String(active));
    });
    card.querySelectorAll?.("[data-welcome-pane]")?.forEach?.((pane) => {
      pane.hidden = Number(pane.getAttribute("data-welcome-pane")) !== next;
    });
    const prevBtn = document.getElementById("btn-welcome-prev");
    const nextBtn = document.getElementById("btn-welcome-next");
    const cap = document.getElementById("welcome-step-caption");
    if (prevBtn) prevBtn.hidden = next <= 1;
    if (nextBtn) nextBtn.hidden = next >= 3;
    const captions = {
      1: "第 1 / 3 步 · 定制起点世界",
      2: "第 2 / 3 步 · 选择设备画质",
      3: "第 3 / 3 步 · 开启陪伴联动",
    };
    if (cap) cap.textContent = captions[next] || "";
    return next;
  }

  bindEvents() {
    if (this._bound || typeof document === "undefined") return;
    this._ensureMounted();
    this._bound = true;

    const scrollBehavior = () =>
      Boolean(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) ? "auto" : "smooth";

    document.getElementById("btn-welcome-from-persona")?.addEventListener("click", () => {
      this.dismiss({ persist: false });
      store.set({ workshopOpen: true }, "welcome_persona");
      this.app?.ensureWorldStudio?.().then(() => {
        requestAnimationFrame(() => {
          if (!store.state.workshopOpen) return;
          const input = document.getElementById("persona-world-input");
          input?.scrollIntoView?.({ behavior: scrollBehavior(), block: "center" });
          input?.focus?.();
        });
      });
    });

    document.getElementById("btn-welcome-real-city")?.addEventListener("click", () => {
      this.dismiss({ persist: false });
      Promise.resolve(this.app?.ui?.openModal?.("modal-ai-builder")).then(() => {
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
    });

    document.getElementById("btn-welcome-pick-template")?.addEventListener("click", () => {
      this.dismiss({ persist: false });
      store.set({ workshopOpen: true }, "welcome_templates");
      this.app?.ensureWorldStudio?.().then(() => {
        requestAnimationFrame(() => {
          if (!store.state.workshopOpen) return;
          document.getElementById("workshop-template-grid")?.scrollIntoView?.({ behavior: scrollBehavior(), block: "start" });
        });
      });
    });

    document.getElementById("btn-welcome-dismiss")?.addEventListener("click", () => {
      this.dismiss({ persist: true });
    });

    document.getElementById("btn-welcome-finish")?.addEventListener("click", () => {
      this.dismiss({ persist: true });
    });

    document.getElementById("btn-welcome-toggle")?.addEventListener("click", () => {
      const card = document.getElementById("world-welcome-card");
      const toggleBtn = document.getElementById("btn-welcome-toggle");
      if (!card) return;
      const expanded = card.classList.toggle("is-expanded");
      toggleBtn?.setAttribute?.("aria-expanded", String(expanded));
      if (toggleBtn) toggleBtn.textContent = expanded ? "收起" : "展开";
    });

    document.getElementById("btn-welcome-prev")?.addEventListener("click", () => this.setStep(this._step - 1));
    document.getElementById("btn-welcome-next")?.addEventListener("click", () => this.setStep(this._step + 1));

    const card = document.getElementById("world-welcome-card");
    card?.querySelectorAll?.("[data-welcome-step]")?.forEach?.((btn) => {
      btn.addEventListener("click", () => this.setStep(Number(btn.getAttribute("data-welcome-step"))));
    });
    card?.querySelectorAll?.("[data-wizard-tier]")?.forEach?.((btn) => {
      btn.addEventListener("click", () => {
        const tier = btn.getAttribute("data-wizard-tier");
        if (!tier) return;
        Promise.resolve(this.app?.switchRenderTier?.(tier)).then(() => {
          this.render(store.state);
        });
      });
    });

    document.getElementById("btn-welcome-apply-standard")?.addEventListener("click", async () => {
      if (this._applyingPreset) return;
      this._applyingPreset = true;
      const btn = document.getElementById("btn-welcome-apply-standard");
      if (btn) btn.disabled = true;
      try {
        await this.app?.applyLinkagePresetNow?.("standard");
        this.render(store.state);
      } finally {
        this._applyingPreset = false;
        if (btn) btn.disabled = false;
      }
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
    const card = this._ensureMounted();
    if (!card) return;
    const visible = this.shouldShow(state);
    card.hidden = !visible;
    if (!visible) return;
    if (!this._bound) this.bindEvents();

    const sub = document.getElementById("welcome-card-sub");
    if (sub) {
      const prof = state.connected_role_profile;
      sub.textContent =
        prof?.connected && prof?.role_name
          ? `已识别伙伴「${prof.role_name}」，三选一即可为你们定制专属世界与常驻居所：`
          : "当前为默认示例世界，三选一即可在几秒内搭建属于你们的专属地图与居所：";
    }

    const activeTier = String(state.renderTier || state.config?.render_tier || "full").toLowerCase();
    card.querySelectorAll?.("[data-wizard-tier]")?.forEach?.((btn) => {
      const isCurrent = btn.getAttribute("data-wizard-tier") === activeTier;
      btn.classList?.toggle?.("is-active", isCurrent);
      btn.setAttribute?.("aria-pressed", String(isCurrent));
    });

    const linkageBox = document.getElementById("welcome-linkage-status");
    const linkageBtn = document.getElementById("btn-welcome-apply-standard");
    const linkageSub = document.getElementById("welcome-linkage-sub");
    if (linkageBox) {
      const diag = state.linkage_diagnostics || {};
      const companionDetected = Boolean(
        diag.connected ||
        state.companion_connected ||
        state.connected_role_profile?.connected ||
        (diag.status && diag.status !== "standalone")
      );
      const granted = Number(diag.all_granted_count ?? diag.granted_count ?? 0);
      const total = Number(diag.all_total_count ?? diag.total_default_count ?? 16);
      const tier = String(diag.capability_tier || "");
      const bridgeTier = String(diag.bridge_tier || "").toLowerCase();
      const isReadonlyBridge =
        bridgeTier.endsWith("_readonly") || String(diag.reason || "").toLowerCase().endsWith("_readonly");
      const standardReady = tier === "standard" || tier === "full";
      if (!companionDetected) {
        linkageBox.innerHTML = `<span class="mc-badge">独立运行模式</span><span>未检测到「我会永远陪着你」主插件，陪伴地图全部 3D / 室内 / 相册功能均可独立使用。</span>`;
        if (linkageBtn) linkageBtn.hidden = true;
        if (linkageSub) linkageSub.textContent = "后续若安装「我会永远陪着你」，顶部状态胶囊会自动出现一键联动入口。";
      } else if (isReadonlyBridge) {
        linkageBox.innerHTML = `<span class="mc-badge mc-badge-warn">只读同频模式（${granted}/${total}）</span><span>当前陪伴小屋仅开放只读档案同步；升级至支持扩展授权的小屋版本后即可解锁完整双向联动。</span>`;
        if (linkageBtn) linkageBtn.hidden = true;
      } else if (standardReady) {
        linkageBox.innerHTML = `<span class="mc-badge mc-badge-ok">标准陪伴联动已就绪（${granted}/${total}）</span><span>人设、头像、心情、日程与记忆已自动打通，直接出发吧！</span>`;
        if (linkageBtn) linkageBtn.hidden = true;
      } else {
        const isPendingAuth = String(diag.status || "").toLowerCase() === "pending_authorization" || granted === 0;
        const guideTip = isPendingAuth
          ? `<details class="mc-auth-guide-details mc-welcome-auth-guide"><summary class="mc-auth-guide-summary">📖 30 秒开启陪伴授权</summary><ol class="mc-auth-guide-steps"><li>若官方 7.6.x 小屋「行动」页顶部无配置范围下拉框，先在「感知/决策」页切换到具体私聊窗口；</li><li>返回「能力配置 → 行动 → 外部插件授权」，选中「陪伴地图」；</li><li>点「勾选推荐同频」并「保存授权」，回地图即自动生效。</li></ol></details>`
          : "";
        linkageBox.innerHTML = `<span class="mc-badge mc-badge-warn">已发现陪伴主插件（当前 ${granted}/${total} 项联动）</span><span>点击下方按钮即可检查缺失的 10 项标准陪伴联动，并直达陪伴小屋授权面板一键确认。</span>${guideTip}`;
        if (linkageBtn) linkageBtn.hidden = false;
      }
    }

    this.setStep(this._step);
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

  async openSkillGuideModal() {
    if (typeof document === "undefined") return;
    if (this.app?.skillsTools?.openModal) {
      await this.app.skillsTools.openModal();
      return;
    }
    if (this.app?.ensureCinemaControllers) {
      await this.app.ensureCinemaControllers();
      if (this.app?.skillsTools?.openModal) {
        await this.app.skillsTools.openModal();
        return;
      }
    }
    if (this.app?.ensureModalDom) await this.app.ensureModalDom("modal-skill-guide");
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

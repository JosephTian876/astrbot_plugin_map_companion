/**
 * 陪伴地图 v3.4.0 · 新手友好搜索与 3D 漫游使用说明弹窗 (search-guide-modal.js)
 * ----------------------------------------------------------------------------
 * - 零修改 index.html：按需动态挂载至 document.body，支持 Esc / 遮罩点击关闭。
 * - 严格三阶同心圆角（--mc-r-panel / --mc-r-control / --mc-r-pill）与 6 套主题全语义令牌。
 * - 入口覆盖：Ctrl+K 全局搜索、地球搜索栏 (#ge-search-input) 及搜索结果详情卡片 (#ge-knowledge-card)。
 */

import { isImeEventGuarded } from "./ime-guard.js";

export const SEARCH_GUIDE_SECTIONS = Object.freeze([
  {
    id: "search_syntax",
    icon: "🔍",
    title: "搜索与直达语法",
    tips: [
      { keys: "Ctrl + K", text: "随时唤起 6 层全局搜索，支持地标、室内房间、家具、手账与设置项；按 Tab 切换分类。" },
      { keys: "地标 / 拼音", text: "输入中文城市、景点名或拼音首字母（如 sz / wxdq / qqtx），中文输入法选词回车安全不误触。" },
      { keys: "经纬度直达", text: "直接粘贴十进制坐标（如 47.3769, 8.5417）或度分秒坐标（如 31°13'49\"N 121°28'25\"E）秒速飞抵。" },
      { keys: "房间直达", text: "输入房间名（如 书房 / 露台）或家具名，可直接切入对应 3D 室内楼层并高亮定位。" },
    ],
  },
  {
    id: "walkthrough_keys",
    icon: "🎮",
    title: "3D 室内漫游与地球视角快捷键",
    tips: [
      { keys: "WASD / Shift", text: "在 3D 室内漫游中前后左右自由走动，按住 Shift 轻快小跑。" },
      { keys: "Alt / V / E", text: "按 Alt 切换自由环视视角，按 V 切换第一人称与俯视视角，按 E 互动台灯、黑胶与记忆相框。" },
      { keys: "N / U / O / X", text: "3D 地球视角下：N 回正北、U 垂直俯视、O 切换立体倾斜、X 飞向深空俯瞰完整蓝星。" },
      { keys: "Esc / ?", text: "Esc 退出漫游或关闭浮层，地球界面按 ? 可随时打开完整快捷键速查表。" },
    ],
  },
  {
    id: "companion_travel",
    icon: "🚆",
    title: "伙伴真实出行与定位状态",
    tips: [
      { keys: "真实路网动画", text: "步行、骑行、驾车与铁路通勤沿真实街道与铁道分段高亮推进；航班与跨洲连线呈 3D 轨道光弧。" },
      { keys: "街道连线罗盘", text: "缩放至 200 米街道级时，跨洲光弧自动衔接贴地指向射线与方向罗盘徽标，点击可直飞远端。" },
      { keys: "离线定位重连", text: "手机定位暂离线时会温和保留上次定位与离线提示，点击头像可查看 Tailscale 检查与「立即上报定位」指引。" },
    ],
  },
  {
    id: "snapshots_rollback",
    icon: "🕰️",
    title: "方案存档与一键安全回档",
    tips: [
      { keys: "进化史快照", text: "每次重要户型改造、多图 3D 重建或小镇共创都会自动留存轻量化历史快照与缩略图。" },
      { keys: "一键回档", text: "不满意新布局时，打开 3D 装修工坊「进化史时间轴」即可一键回退至任意历史版本，零数据丢失。" },
      { keys: "内置技能开关", text: "可在顶部「🧩 内置技能」面板按需逐项开启或关闭全部 15 个对话地图工具（即时生效，无需重启）。" },
    ],
  },
]);

let _escCleanup = null;

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function closeSearchGuideModal() {
  if (_escCleanup) {
    try { _escCleanup(); } catch (_) {}
    _escCleanup = null;
  }
  if (typeof document === "undefined") return false;
  const existing = document.getElementById("mc-search-guide-modal");
  if (!existing) return false;
  existing.remove();
  return true;
}

export function openSearchGuideModal({ context = "global", onClose = null } = {}) {
  if (typeof document === "undefined" || !document.body) return null;
  closeSearchGuideModal();

  const backdrop = document.createElement("div");
  backdrop.id = "mc-search-guide-modal";
  backdrop.className = "mc-search-guide-backdrop";
  backdrop.dataset.guideContext = String(context || "global");
  backdrop.style.zIndex = "var(--mc-z-search-guide, 92)";
  backdrop.setAttribute("role", "dialog");
  backdrop.setAttribute("aria-modal", "true");
  backdrop.setAttribute("aria-label", "陪伴地图搜索与漫游使用说明");

  const card = document.createElement("div");
  card.className = "mc-search-guide-modal";
  card.tabIndex = -1;

  const sectionsHtml = SEARCH_GUIDE_SECTIONS.map((sec) => {
    const rows = sec.tips
      .map(
        (tip) => `
          <li class="mc-sg-tip-row">
            <kbd class="mc-sg-kbd">${escHtml(tip.keys)}</kbd>
            <span class="mc-sg-tip-text">${escHtml(tip.text)}</span>
          </li>`
      )
      .join("");
    return `
      <section class="mc-sg-section" data-sg-section="${escHtml(sec.id)}">
        <h4 class="mc-sg-sec-title"><span aria-hidden="true">${sec.icon}</span> ${escHtml(sec.title)}</h4>
        <ul class="mc-sg-tip-list">${rows}</ul>
      </section>`;
  }).join("");

  card.innerHTML = `
    <div class="mc-sg-head">
      <div class="mc-sg-title-wrap">
        <span class="mc-sg-badge">使用说明 · 新手速查</span>
        <h3 class="mc-sg-title">陪伴地图搜索、3D 漫游与回档指南</h3>
      </div>
      <button type="button" class="mc-sg-close" id="btn-search-guide-close" aria-label="关闭使用说明">✕</button>
    </div>
    <div class="mc-sg-grid">${sectionsHtml}</div>
    <div class="mc-sg-foot">
      <span class="mc-sg-foot-hint">小贴士：在任何搜索框或结果详情卡片点「? 使用说明」都可随时呼出本页。</span>
      <button type="button" class="mc-sg-done-btn" id="btn-search-guide-done">我知道了</button>
    </div>
  `;

  const origin = document.activeElement;
  const handleClose = () => {
    closeSearchGuideModal();
    if (origin?.isConnected) origin.focus?.({ preventScroll: true });
    onClose?.();
  };

  backdrop.appendChild(card);
  backdrop.addEventListener("click", (ev) => {
    if (ev.target === backdrop) handleClose();
  });
  card.querySelector("#btn-search-guide-close")?.addEventListener("click", handleClose);
  card.querySelector("#btn-search-guide-done")?.addEventListener("click", handleClose);

  if (typeof window !== "undefined") {
    const onKeyDown = (ev) => {
      if (isImeEventGuarded(ev)) return;
      if (ev.key === "Tab") {
        const buttons = [...card.querySelectorAll("button, a[href]")];
        const first = buttons[0], last = buttons.at(-1);
        if (ev.shiftKey ? ev.target === first : ev.target === last) {
          ev.preventDefault();
          (ev.shiftKey ? last : first)?.focus();
        }
      }
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation?.();
        ev.stopImmediatePropagation?.();
        handleClose();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    _escCleanup = () => window.removeEventListener("keydown", onKeyDown, true);
  }

  document.body.appendChild(backdrop);
  const doneBtn = card.querySelector("#btn-search-guide-done");
  (doneBtn || card)?.focus?.();
  return backdrop;
}

export function createSearchHelpButton({
  id = "",
  label = "? 使用说明",
  title = "查看搜索语法、3D 漫游快捷键、伙伴出行与一键回档说明",
  context = "global",
  className = "mc-ge-search-help",
} = {}) {
  if (typeof document === "undefined") return null;
  const btn = document.createElement("button");
  btn.type = "button";
  if (id) btn.id = id;
  btn.className = className;
  const text = String(label || "? 使用说明");
  if (text.startsWith("?") && text.length > 1) {
    const qSpan = document.createElement("span");
    qSpan.className = "mc-ge-help-q";
    qSpan.setAttribute("aria-hidden", "true");
    qSpan.textContent = "?";
    const lblSpan = document.createElement("span");
    lblSpan.className = "mc-ge-help-label";
    lblSpan.textContent = text.slice(1);
    btn.appendChild(qSpan);
    btn.appendChild(lblSpan);
  } else {
    btn.textContent = text;
  }
  btn.title = title;
  btn.setAttribute("aria-label", text.replace(/^\?\s*/, "") || "使用说明");
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    openSearchGuideModal({ context });
  });
  return btn;
}

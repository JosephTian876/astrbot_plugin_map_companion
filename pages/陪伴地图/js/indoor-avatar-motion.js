/**
 * 陪伴地图 · 2D 室内角色活态步行、鞋印、闲逛选点与活动气泡模块
 * ----------------------------------------------------------------------------
 * - 恒速 ~90 px/s 沿门洞路点平滑行走（带起止柔缓、轻盈上下步态起伏、朝向翻转与交替鞋印）
 * - 自动在当前房间家具旁挑选安全停留点，展示柔和绘本风活动小气泡
 * - 独立维护 live-actors 图层 DOM，确保高频状态刷新绝不打断进行中的步行动画
 */

import { roleMonogram } from "./avatar-state.js";
import { renderSideBySideUserAvatarSvg } from "./indoor-living-effects.js";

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

export function polylineLength(pts = []) {
  let total = 0;
  for (let i = 0; i < pts.length - 1; i += 1) {
    total += Math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y);
  }
  return total;
}

export function softConstantVelocityEase(t) {
  const u = clamp(t, 0, 1);
  if (u < 0.12) {
    const k = u / 0.12;
    return 0.12 * (k * k * 0.5 + k * 0.5);
  }
  if (u > 0.88) {
    const k = (1 - u) / 0.12;
    return 1 - 0.12 * (k * k * 0.5 + k * 0.5);
  }
  return u;
}

export function samplePolylineWithTangent(pts = [], t = 0) {
  if (!pts.length) return { x: 0, y: 0, dx: 1, dy: 0 };
  if (pts.length === 1 || t <= 0) {
    const dx = pts.length > 1 ? pts[1].x - pts[0].x : 1;
    const dy = pts.length > 1 ? pts[1].y - pts[0].y : 0;
    return { x: pts[0].x, y: pts[0].y, dx, dy };
  }
  if (t >= 1) {
    const last = pts[pts.length - 1];
    const prev = pts[pts.length - 2];
    return { x: last.x, y: last.y, dx: last.x - prev.x, dy: last.y - prev.y };
  }
  const segs = [];
  let total = 0;
  for (let i = 0; i < pts.length - 1; i += 1) {
    const dx = pts[i + 1].x - pts[i].x;
    const dy = pts[i + 1].y - pts[i].y;
    const len = Math.hypot(dx, dy);
    segs.push({ a: pts[i], b: pts[i + 1], dx, dy, len });
    total += len;
  }
  if (total < 1e-3) return { x: pts[pts.length - 1].x, y: pts[pts.length - 1].y, dx: 1, dy: 0 };
  let dist = t * total;
  for (const s of segs) {
    if (dist <= s.len || s === segs[segs.length - 1]) {
      const ratio = s.len > 1e-3 ? clamp(dist / s.len, 0, 1) : 1;
      return { x: s.a.x + s.dx * ratio, y: s.a.y + s.dy * ratio, dx: s.dx, dy: s.dy };
    }
    dist -= s.len;
  }
  const last = pts[pts.length - 1];
  return { x: last.x, y: last.y, dx: 1, dy: 0 };
}

export function computeIdleSpotNearFurniture(room, item) {
  const rx = Number(room?.x || 0);
  const ry = Number(room?.y || 0);
  const rw = Math.max(60, Number(room?.w || 160));
  const rh = Math.max(60, Number(room?.h || 120));
  const fx = Number(item?.x || rx + rw * 0.5);
  const fy = Number(item?.y || ry + rh * 0.5);
  const fw = Math.max(16, Number(item?.w || 36));
  const fh = Math.max(16, Number(item?.h || 28));
  const cx = fx + fw * 0.5;
  const cy = fy + fh * 0.5;
  const minX = rx + 24;
  const maxX = Math.max(minX, rx + rw - 24);
  const minY = ry + 26;
  const maxY = Math.max(minY, ry + rh - 26);
  if (String(item?.type || "").toLowerCase() === "rug") {
    return { x: clamp(cx, minX, maxX), y: clamp(cy, minY, maxY) };
  }
  const belowY = fy + fh + 16;
  const aboveY = fy - 16;
  const chosenY = belowY <= maxY ? belowY : aboveY >= minY ? aboveY : cy;
  return { x: clamp(cx, minX, maxX), y: clamp(chosenY, minY, maxY) };
}

export function renderActivityBubbleSvg(pos, text, vbW = 640) {
  if (!pos || !text) return "";
  const clean = String(text).trim().slice(0, 14);
  const w = Math.max(66, [...clean].length * 9.5 + 18);
  const bx = clamp(pos.x, w * 0.5 + 8, Math.max(w + 16, vbW) - w * 0.5 - 8);
  const by = Math.max(30, pos.y - 36);
  return `
    <g class="mc-indoor-activity-bubble" transform="translate(${bx.toFixed(1)}, ${by.toFixed(1)})">
      <rect x="${(-w * 0.5).toFixed(1)}" y="-11" width="${w.toFixed(1)}" height="20" rx="10" fill="var(--mc-fp-ribbon-bg)" stroke="var(--mc-accent)" stroke-width="1" />
      <polygon points="-4,9 4,9 0,14" fill="var(--mc-fp-ribbon-bg)" stroke="var(--mc-accent)" stroke-width="0.9" />
      <text text-anchor="middle" y="2.5" fill="var(--mc-text-strong)" font-size="9.5" font-weight="600" font-family="var(--mc-font-sans)">${esc(clean)}</text>
    </g>
  `;
}

export function estimateSvgPillWidth(label = "", { minWidth = 60, maxWidth = 152, padX = 16 } = {}) {
  let units = 0;
  for (const ch of String(label || "")) {
    units += ch.charCodeAt(0) > 255 ? 10.5 : 6.2;
  }
  return clamp(Math.ceil(units + padX), minWidth, maxWidth);
}

export function truncateVisualLabel(label = "", maxChars = 14) {
  const chars = [...String(label || "").trim()];
  if (chars.length <= maxChars) return chars.join("");
  return `${chars.slice(0, Math.max(1, maxChars - 1)).join("")}…`;
}

export function buildLiveActorsMarkup({
  roleOnThisFloor,
  coPresent,
  calibrating,
  isSleeping = false,
  state,
  startPos,
  userAnchor,
  roleRoom,
  roleName,
  avatarSrc,
  userAvatarSrc,
  userAvatarMode,
  lite,
  reducedMotion = false,
}) {
  const staticMotion = Boolean(lite || reducedMotion);
  const displayRoleName = truncateVisualLabel(roleName, 12);
  const namePillW = estimateSvgPillWidth(displayRoleName, { minWidth: 60, maxWidth: 148, padX: 16 });
  const avatarImgSvg = avatarSrc
    ? `<image href="${esc(avatarSrc)}" x="-16" y="-16" width="32" height="32" preserveAspectRatio="xMidYMid slice" clip-path="url(#mc-indoor-avatar-clip)" />`
    : "";
  // 文字单字首字母独立于朝向翻转组之外，防止向左行走时 scale(-1, 1) 把文字镜像颠倒
  const avatarMonogramSvg = avatarSrc
    ? ""
    : `<text class="mc-indoor-role-monogram" text-anchor="middle" dy="4.5" fill="var(--mc-on-solid)" font-size="12" font-weight="700" font-family="var(--mc-font-serif)">${esc(roleMonogram(roleName))}</text>`;

  const coLineHtml =
    roleOnThisFloor && coPresent && !calibrating && state.scope !== "group"
      ? `<line id="mc-indoor-copresent-line" x1="${startPos.x.toFixed(1)}" y1="${startPos.y.toFixed(1)}" x2="${userAnchor.x.toFixed(1)}" y2="${userAnchor.y.toFixed(1)}" stroke="var(--mc-accent)" stroke-width="1.5" stroke-dasharray="4 3" opacity="0.72" />`
      : "";

  const sleepZzzHtml = isSleeping
    ? `<g class="mc-indoor-sleep-zzz" transform="translate(15, -18)" pointer-events="none" aria-label="休息中">
         <rect x="-12" y="-9" width="28" height="15" rx="7.5" fill="var(--mc-fp-ribbon-bg)" stroke="var(--mc-line-firm)" stroke-width="0.9" opacity="0.94" />
         <text x="2" y="1.5" text-anchor="middle" fill="var(--mc-text-soft)" font-size="8.5" font-weight="700" font-family="var(--mc-font-mono)">Zzz</text>
         ${staticMotion ? "" : '<animateTransform attributeName="transform" type="translate" values="15,-18;17,-22;15,-18" dur="3.4s" repeatCount="indefinite" />'}
       </g>`
    : "";

  const roleAvatarHtml =
    roleOnThisFloor && !calibrating
      ? `<g class="mc-indoor-role-avatar${isSleeping ? " is-sleeping" : ""}" id="mc-indoor-role-avatar" pointer-events="none" data-role-room="${esc(roleRoom?.room_id || "")}" transform="translate(${startPos.x.toFixed(1)}, ${startPos.y.toFixed(1)})">
           <g id="mc-indoor-role-body">
             <circle r="22" fill="var(--mc-fp-lamp)" opacity="${isSleeping ? "0.2" : "0.32"}">
               ${staticMotion ? "" : `<animate attributeName="r" values="18;24;18" dur="${isSleeping ? "4.2s" : "2.8s"}" repeatCount="indefinite" />`}
             </circle>
             <g id="mc-indoor-role-facing" transform="scale(1, 1)">
               <circle r="16.5" fill="var(--mc-accent-solid)" stroke="var(--mc-surface-raised)" stroke-width="2.6" />
               ${avatarImgSvg}
             </g>
             ${avatarMonogramSvg}
             ${sleepZzzHtml}
             <rect x="${(-namePillW * 0.5).toFixed(1)}" y="19" width="${namePillW.toFixed(1)}" height="16" rx="8" fill="var(--mc-surface-raised)" stroke="var(--mc-accent)" stroke-width="1" />
             <text text-anchor="middle" y="30.5" fill="var(--mc-text-strong)" font-size="9.5" font-weight="600">${esc(displayRoleName)}</text>
           </g>
         </g>`
      : "";

  const userAvatarHtml =
    roleOnThisFloor && coPresent && !calibrating && state.scope !== "group"
      ? renderSideBySideUserAvatarSvg({ userAnchor, userAvatarSrc, userAvatarMode })
      : "";

  return { coLineHtml, roleAvatarHtml, userAvatarHtml };
}

export function runCompanionWalkAnimation(renderer, pathPts, { speedPxPerSec = 90, reducedMotion = false, onArrive = null } = {}) {
  const svg = renderer.getSvgElement();
  const avatarGroup = svg?.querySelector("#mc-indoor-role-avatar");
  const bodyGroup = svg?.querySelector("#mc-indoor-role-body");
  const facingGroup = svg?.querySelector("#mc-indoor-role-facing");
  const stepsLayer = svg?.querySelector("#mc-indoor-footsteps");
  const coLine = svg?.querySelector("#mc-indoor-copresent-line");
  if (!avatarGroup || !Array.isArray(pathPts) || pathPts.length < 2) {
    onArrive?.();
    return;
  }
  const sysReduced = Boolean(
    reducedMotion ||
    (typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches)
  );
  if (sysReduced) {
    const end = pathPts[pathPts.length - 1];
    avatarGroup.setAttribute("transform", `translate(${end.x.toFixed(1)}, ${end.y.toFixed(1)})`);
    if (avatarGroup.style?.transform) avatarGroup.style.transform = "";
    if (bodyGroup) bodyGroup.setAttribute("transform", "translate(0, 0)");
    if (coLine) {
      coLine.setAttribute("x1", end.x.toFixed(1));
      coLine.setAttribute("y1", end.y.toFixed(1));
    }
    renderer._lastRolePos = { x: end.x, y: end.y };
    onArrive?.();
    return;
  }

  const totalLen = Math.max(1, polylineLength(pathPts));
  const durationMs = clamp(Math.round((totalLen / Math.max(30, speedPxPerSec)) * 1000), 420, 4200);
  const startTime = typeof performance !== "undefined" ? performance.now() : Date.now();
  let lastStepDist = -18;
  let stepParity = 1;
  let facing = 1;

  const tick = (now) => {
    if (!renderer.getSvgElement()?.contains(avatarGroup)) {
      renderer._walkRaf = null;
      return;
    }
    const rawT = Math.min(1, (now - startTime) / durationMs);
    const eased = softConstantVelocityEase(rawT);
    const sample = samplePolylineWithTangent(pathPts, eased);
    const walkedDist = eased * totalLen;
    const bobY = rawT < 1 ? -Math.abs(Math.sin(walkedDist * 0.22)) * 2.2 : 0;

    if (Math.abs(sample.dx) > 0.6) facing = sample.dx < 0 ? -1 : 1;

    avatarGroup.setAttribute("transform", `translate(${sample.x.toFixed(1)}, ${sample.y.toFixed(1)})`);
    if (bodyGroup) bodyGroup.setAttribute("transform", `translate(0, ${bobY.toFixed(2)})`);
    if (facingGroup) facingGroup.setAttribute("transform", `scale(${facing}, 1)`);
    renderer._lastRolePos = { x: sample.x, y: sample.y };

    if (coLine) {
      coLine.setAttribute("x1", sample.x.toFixed(1));
      coLine.setAttribute("y1", sample.y.toFixed(1));
    }

    if (stepsLayer && walkedDist - lastStepDist >= 18 && rawT < 0.96 && typeof document !== "undefined") {
      lastStepDist = walkedDist;
      stepParity *= -1;
      const angleRad = Math.atan2(sample.dy || 0, sample.dx || 1);
      const angleDeg = (angleRad * 180) / Math.PI;
      const sx = sample.x - Math.sin(angleRad) * 3.4 * stepParity;
      const sy = sample.y + Math.cos(angleRad) * 3.4 * stepParity;
      const step = document.createElementNS("http://www.w3.org/2000/svg", "ellipse");
      step.setAttribute("cx", sx.toFixed(1));
      step.setAttribute("cy", sy.toFixed(1));
      step.setAttribute("rx", "2.9");
      step.setAttribute("ry", "1.6");
      step.setAttribute("transform", `rotate(${angleDeg.toFixed(1)} ${sx.toFixed(1)} ${sy.toFixed(1)})`);
      step.setAttribute("fill", "var(--mc-fp-ink-soft)");
      step.setAttribute("opacity", "0.42");
      step.classList.add("mc-footstep-dot", "mc-footstep-glyph");
      stepsLayer.appendChild(step);
    }

    if (rawT < 1) {
      renderer._walkRaf = requestAnimationFrame(tick);
    } else {
      renderer._walkRaf = null;
      if (bodyGroup) bodyGroup.setAttribute("transform", "translate(0, 0)");
      renderer._walkStepTimer = setTimeout(() => {
        if (stepsLayer) stepsLayer.innerHTML = "";
        renderer._walkStepTimer = null;
      }, 720);
      onArrive?.();
    }
  };

  if (typeof requestAnimationFrame === "function") {
    renderer._walkRaf = requestAnimationFrame(tick);
  } else {
    const end = pathPts[pathPts.length - 1];
    avatarGroup.setAttribute("transform", `translate(${end.x.toFixed(1)}, ${end.y.toFixed(1)})`);
    renderer._lastRolePos = { ...end };
    onArrive?.();
  }
}

export function cancelAvatarWalk(renderer) {
  if (!renderer || typeof renderer !== "object") return;
  if (renderer._walkRaf && typeof cancelAnimationFrame === "function") {
    cancelAnimationFrame(renderer._walkRaf);
  }
  renderer._walkRaf = null;
  if (renderer._walkStepTimer) {
    clearTimeout(renderer._walkStepTimer);
    renderer._walkStepTimer = null;
  }
}

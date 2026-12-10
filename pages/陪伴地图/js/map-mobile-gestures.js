/**
 * 陪伴地图 v2.6.0 · Google-Maps 级移动端多点触控手势与惯性物理引擎 (map-mobile-gestures.js)
 * ----------------------------------------------------------------------------
 * 1. MapLibre v5 触控手感深度精调 (`enhanceMapLibreTouchGestures`)：
 *    - Google Earth 级 $C^1$ 速度连续惯性参数 `MAPLIBRE_DRAG_PAN_TUNING` (`linearity: 0.48, deceleration: 1550, maxSpeed: 2600`)
 *      及缩放自适应曲线 `resolveDragPanInertia(zoom)`（彻底消除旧 `linearity: 0.18` 松手急刹车掉速 70% 断崖）；
 *    - 旋转死区迟滞 (`computeTouchRotateDeadzoneDeg`)：约 10°–14° 有意识旋转即丝滑解锁，
 *      彻底告别 MapLibre 默认 40px 指距下高达 ~71° 的紧捏旋转锁死；
 *    - 双指 3D 俯仰倾角 (`isTwoFingerPitchOrientationAllowed` / `evaluateTwoFingerPitchMove`)：
 *      允许自然斜握双指（水平夹角 ≤ 62°）同步上下滑动丝滑倾斜 3D 建筑视角，不再误拒。
 * 2. 通用多指手势控制器 (`createMultiTouchController`)：
 *    - 赋能 Tier-0 离线手绘地球仪等画布：单指顺滑拖拽+惯性滑行、双指围绕中点缩放+同步平移、
 *      双指抬起一指零跳变无缝衔接单指拖拽、防误触点击检测。
 */

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

/**
 * Google Earth 级 C¹ 速度连续拖拽惯性默认调校（街景基准）：
 * MapLibre `dr()` 初始滑行速度 `v_release = v_drag * (linearity / 0.6)`；
 * 旧值 `0.18` 会瞬间砍掉 70% 速度，升级至 `0.48..0.56` 实现 80%–93% 平滑速度继承。
 */
export const MAPLIBRE_DRAG_PAN_TUNING = Object.freeze({
  linearity: 0.48,
  deceleration: 1550,
  maxSpeed: 2600,
});

export const GLOBE_DRAG_PAN_INERTIA = Object.freeze({
  linearity: 0.56,
  deceleration: 950,
  maxSpeed: 3200,
});

export const STREET_DRAG_PAN_INERTIA = MAPLIBRE_DRAG_PAN_TUNING;

/**
 * 缩放层级自适应 Google Earth 级 C¹ 惯性阻尼：
 * - 全球球面 (`z <= 5.5`)：高惯量低阻尼，丝滑地球仪滑行 (`v_release ≈ 0.93 * v_drag`)；
 * - 城市街景 (`z >= 12.5`)：适中阻尼干脆制动 (`v_release ≈ 0.80 * v_drag`)；
 * - 中间缩放线性平滑过渡。
 */
export function resolveDragPanInertia(zoom = 12) {
  const z = Number(zoom);
  if (!Number.isFinite(z) || z >= 12.5) return { ...STREET_DRAG_PAN_INERTIA };
  if (z <= 5.5) return { ...GLOBE_DRAG_PAN_INERTIA };
  const t = (z - 5.5) / (12.5 - 5.5);
  return {
    linearity: Number((GLOBE_DRAG_PAN_INERTIA.linearity + (STREET_DRAG_PAN_INERTIA.linearity - GLOBE_DRAG_PAN_INERTIA.linearity) * t).toFixed(3)),
    deceleration: Math.round(GLOBE_DRAG_PAN_INERTIA.deceleration + (STREET_DRAG_PAN_INERTIA.deceleration - GLOBE_DRAG_PAN_INERTIA.deceleration) * t),
    maxSpeed: Math.round(GLOBE_DRAG_PAN_INERTIA.maxSpeed + (STREET_DRAG_PAN_INERTIA.maxSpeed - GLOBE_DRAG_PAN_INERTIA.maxSpeed) * t),
  };
}

/**
 * 计算双指旋转解锁角度阈值（度）：
 * - 在保持纯双指捏合缩放防误触的同时，将窄指距死区从 MapLibre 默认的 ~71° 收敛至 10°–14.5°。
 */
export function computeTouchRotateDeadzoneDeg(fingerDistPx = 80, { active = false } = {}) {
  if (active) return 0;
  const dist = Math.max(24, Number(fingerDistPx) || 80);
  return Number(clamp(9.5 + 140 / dist, 10.0, 14.5).toFixed(2));
}

/**
 * 判断双指初始摆放是否允许触发双指上下推拉 3D 俯仰倾斜：
 * 放宽至允许自然斜角双指（约 62° 内，`|dy| <= max(28, |dx| * 1.88)`），不再像 MapLibre 原生 `|dy| > |dx|` 永久拒判。
 */
export function isTwoFingerPitchOrientationAllowed(dx, dy) {
  const adx = Math.abs(Number(dx) || 0);
  const ady = Math.abs(Number(dy) || 0);
  return ady <= Math.max(28, adx * 1.88);
}

/**
 * 评估双指同向纵向滑动是否构成 3D 俯仰倾角意图（带垂直主导与缩放隔离防误触）。
 */
export function evaluateTwoFingerPitchMove(moveA, moveB, { minPerFingerPx = 1.5, dominanceRatio = 1.12 } = {}) {
  const ax = Number(moveA?.x) || 0;
  const ay = Number(moveA?.y) || 0;
  const bx = Number(moveB?.x) || 0;
  const by = Number(moveB?.y) || 0;

  const magA = Math.hypot(ax, ay);
  const magB = Math.hypot(bx, by);
  if (magA < minPerFingerPx && magB < minPerFingerPx) {
    return { decided: false, valid: false, pitchDelta: 0 };
  }
  if (magA < minPerFingerPx || magB < minPerFingerPx) {
    return { decided: false, valid: false, pitchDelta: 0 };
  }

  const sameVerticalDir = (ay > 0 && by > 0) || (ay < 0 && by < 0);
  if (!sameVerticalDir) {
    return { decided: true, valid: false, pitchDelta: 0 };
  }

  const avgDx = (ax + bx) * 0.5;
  const avgDy = (ay + by) * 0.5;
  const verticalDominant = Math.abs(avgDy) >= Math.abs(avgDx) * dominanceRatio;
  if (!verticalDominant) {
    return { decided: true, valid: false, pitchDelta: 0 };
  }
  return { decided: true, valid: true, pitchDelta: avgDy * -0.5 };
}

/**
 * 无侵入增强 MapLibre GL JS v5 触控处理器：
 * - 更跟手的双指缩放阈值 (0.055)；
 * - ~10°–14° 旋转迟滞解锁；
 * - 支持自然斜握双指纵向滑倾 3D 俯仰；
 * - 返回干净的 `destroy()` 还原函数。
 */
export function enhanceMapLibreTouchGestures(map) {
  const restores = [];
  if (!map) return () => {};

  try {
    if (typeof map.touchZoomRotate?.setZoomThreshold === "function") {
      map.touchZoomRotate.setZoomThreshold(0.055);
      restores.push(() => {
        try { map.touchZoomRotate?.setZoomThreshold?.(0.1); } catch (_) {}
      });
    }
  } catch (_) {}

  // 1. 旋转死区迟滞优化（替换紧捏 70° 锁死公式）
  const touchRotate = map.touchZoomRotate?._touchRotate;
  if (touchRotate && typeof touchRotate._isBelowThreshold === "function") {
    const origIsBelow = touchRotate._isBelowThreshold;
    touchRotate._isBelowThreshold = function patchedIsBelowThreshold(vec) {
      const len = typeof vec?.mag === "function" ? vec.mag() : Math.hypot(vec?.x || 0, vec?.y || 0);
      this._minDiameter = Math.min(this._minDiameter || len || 80, len || 80);
      const threshDeg = computeTouchRotateDeadzoneDeg(this._minDiameter, { active: Boolean(this._active) });
      const sv = this._startVector;
      let angleDeg = 0;
      if (sv && typeof vec?.angleWith === "function") {
        angleDeg = (180 * vec.angleWith(sv)) / Math.PI;
      } else if (sv) {
        const cross = (vec?.x || 0) * (sv.y || 0) - (vec?.y || 0) * (sv.x || 0);
        const dot = (vec?.x || 0) * (sv.x || 0) + (vec?.y || 0) * (sv.y || 0);
        angleDeg = (Math.atan2(cross, dot) * 180) / Math.PI;
      }
      return Math.abs(angleDeg) < threshDeg;
    };
    restores.push(() => {
      touchRotate._isBelowThreshold = origIsBelow;
    });
  }

  // 2. 双指 3D 俯仰倾角支持自然斜角指位 + 垂直主导判定
  const touchPitch = map.touchPitch;
  if (touchPitch && typeof touchPitch._start === "function" && typeof touchPitch.gestureBeginsVertically === "function") {
    const origStart = touchPitch._start;
    const origVert = touchPitch.gestureBeginsVertically;
    touchPitch._start = function patchedPitchStart(points) {
      this._lastPoints = points;
      if (Array.isArray(points) && points.length >= 2) {
        const dx = (points[0]?.x || 0) - (points[1]?.x || 0);
        const dy = (points[0]?.y || 0) - (points[1]?.y || 0);
        if (!isTwoFingerPitchOrientationAllowed(dx, dy)) {
          this._valid = false;
        }
      }
    };
    touchPitch.gestureBeginsVertically = function patchedBeginsVertically(v0, v1, ts) {
      if (this._valid !== undefined) return this._valid;
      const res = evaluateTwoFingerPitchMove(v0, v1);
      if (!res.decided) {
        const mag0 = Math.hypot(v0?.x || 0, v0?.y || 0);
        const mag1 = Math.hypot(v1?.x || 0, v1?.y || 0);
        if ((mag0 >= 1.5) !== (mag1 >= 1.5)) {
          if (this._firstMove === undefined) this._firstMove = ts;
          return ts - this._firstMove < 120 ? undefined : false;
        }
        return undefined;
      }
      return res.valid;
    };
    restores.push(() => {
      touchPitch._start = origStart;
      touchPitch.gestureBeginsVertically = origVert;
    });
  }

  return () => {
    for (const fn of restores) {
      try { fn(); } catch (_) {}
    }
  };
}

/**
 * 通用多点触控控制器（用于 Tier-0 离线地球仪等 Canvas 视图）：
 * - 单指拖动 + 释放惯性；
 * - 双指捏合围绕中点缩放 + 同步中点平移；
 * - 抬起一指时无缝接管单指拖拽，零跳变、零误点击。
 */
export function createMultiTouchController(el, callbacks = {}) {
  if (!el) return () => {};
  const pointers = new Map();
  let moved = false;
  let hadMultiTouch = false;
  let lastDist = 0;
  let lastMid = null;
  let lastAngle = 0;
  let velX = 0;
  let velY = 0;
  let lastMoveTs = 0;

  const getPair = () => {
    const vals = [...pointers.values()];
    const a = vals[0];
    const b = vals[1];
    return {
      dist: Math.max(1, Math.hypot(b.x - a.x, b.y - a.y)),
      mid: { x: (a.x + b.x) * 0.5, y: (a.y + b.y) * 0.5 },
      angle: Math.atan2(b.y - a.y, b.x - a.x),
    };
  };

  const onDown = (e) => {
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY, startX: e.clientX, startY: e.clientY });
    try { el.setPointerCapture?.(e.pointerId); } catch (_) {}
    if (pointers.size === 1) {
      moved = false;
      hadMultiTouch = false;
      velX = 0;
      velY = 0;
      lastMoveTs = typeof performance !== "undefined" ? performance.now() : Date.now();
    } else if (pointers.size === 2) {
      hadMultiTouch = true;
      moved = true;
      const pair = getPair();
      lastDist = pair.dist;
      lastMid = pair.mid;
      lastAngle = pair.angle;
    }
  };

  const onMove = (e) => {
    const prev = pointers.get(e.pointerId);
    if (!prev) return;
    const dx = e.clientX - prev.x;
    const dy = e.clientY - prev.y;
    pointers.set(e.pointerId, { ...prev, x: e.clientX, y: e.clientY });

    if (pointers.size >= 2) {
      const pair = getPair();
      if (lastDist > 0 && lastMid) {
        const scaleRatio = pair.dist / lastDist;
        const zoomDelta = Math.log2(Math.max(0.25, Math.min(4, scaleRatio)));
        let dAngle = ((pair.angle - lastAngle) * 180) / Math.PI;
        if (dAngle > 180) dAngle -= 360;
        if (dAngle < -180) dAngle += 360;
        const rect = el.getBoundingClientRect?.() || { left: 0, top: 0 };
        callbacks.onPinch?.({
          scaleRatio,
          zoomDelta,
          panDx: pair.mid.x - lastMid.x,
          panDy: pair.mid.y - lastMid.y,
          angleDelta: dAngle,
          midX: pair.mid.x - rect.left,
          midY: pair.mid.y - rect.top,
        });
      }
      lastDist = pair.dist;
      lastMid = pair.mid;
      lastAngle = pair.angle;
      return;
    }

    if (Math.hypot(e.clientX - prev.startX, e.clientY - prev.startY) > 4) {
      moved = true;
    }
    const now = typeof performance !== "undefined" ? performance.now() : Date.now();
    const dt = Math.max(8, now - lastMoveTs);
    velX = dx / dt;
    velY = dy / dt;
    lastMoveTs = now;
    callbacks.onPan?.(dx, dy);
  };

  const onEnd = (e) => {
    const wasMulti = pointers.size >= 2;
    pointers.delete(e.pointerId);
    if (pointers.size === 1) {
      // 平滑单指交接：将剩余手指锚定到其当前坐标，消除抬指瞬间画面跳变
      const [remId, rem] = [...pointers.entries()][0];
      pointers.set(remId, { x: rem.x, y: rem.y, startX: rem.x, startY: rem.y });
      lastDist = 0;
      lastMid = null;
      velX = 0;
      velY = 0;
      return;
    }
    if (pointers.size === 0) {
      lastDist = 0;
      lastMid = null;
      if (!moved && !hadMultiTouch && !wasMulti && e.type === "pointerup") {
        const rect = el.getBoundingClientRect?.() || { left: 0, top: 0 };
        callbacks.onTap?.(e.clientX - rect.left, e.clientY - rect.top);
      } else if (moved && !hadMultiTouch && (Math.abs(velX) > 0.08 || Math.abs(velY) > 0.08)) {
        callbacks.onFling?.(velX, velY);
      }
    }
  };

  const onWheel = (e) => {
    e.preventDefault();
    const rect = el.getBoundingClientRect?.() || { left: 0, top: 0 };
    callbacks.onWheel?.(e.deltaY, e.clientX - rect.left, e.clientY - rect.top);
  };

  const onDblClick = (e) => {
    const rect = el.getBoundingClientRect?.() || { left: 0, top: 0 };
    callbacks.onDoubleClick?.(e.clientX - rect.left, e.clientY - rect.top);
  };

  el.addEventListener("pointerdown", onDown);
  el.addEventListener("pointermove", onMove);
  el.addEventListener("pointerup", onEnd);
  el.addEventListener("pointercancel", onEnd);
  el.addEventListener("wheel", onWheel, { passive: false });
  el.addEventListener("dblclick", onDblClick);

  return () => {
    el.removeEventListener("pointerdown", onDown);
    el.removeEventListener("pointermove", onMove);
    el.removeEventListener("pointerup", onEnd);
    el.removeEventListener("pointercancel", onEnd);
    el.removeEventListener("wheel", onWheel);
    el.removeEventListener("dblclick", onDblClick);
  };
}

/**
 * Tier-0 离线地球城市视图下的地标与居所拖拽编辑器。
 */
export function attachTier0PlaceDrag(canvas, tier0) {
  if (!canvas || !tier0) return () => {};
  const isEdit = () => Boolean(tier0.state?.workshopEditMode && tier0.zoom >= 4.8);
  const findHit = (x, y) => {
    for (let i = tier0._hitTargets.length - 1; i >= 0; i--) {
      const t = tier0._hitTargets[i];
      if (t.type === "place" && Math.hypot(x - t.x, y - t.y) <= (t.r || 26)) return t.place;
    }
    return null;
  };
  const onDown = (e) => {
    if (!isEdit() || e.button > 0) return;
    const rect = canvas.getBoundingClientRect?.();
    if (!rect) return;
    const x = e.clientX - rect.left, y = e.clientY - rect.top;
    const hit = findHit(x, y);
    if (!hit) return;
    e.stopImmediatePropagation?.();
    e.preventDefault();
    tier0._draggingPlace = { place: hit, lat: hit.lat, lng: hit.lng, pointerId: e.pointerId, moved: false, startX: x, startY: y };
    canvas.style.cursor = "grabbing";
    try { canvas.setPointerCapture?.(e.pointerId); } catch (_) {}
  };
  const onMove = (e) => {
    const dp = tier0._draggingPlace;
    if (!dp || (dp.pointerId !== undefined && e.pointerId !== dp.pointerId)) return;
    e.stopImmediatePropagation?.();
    const rect = canvas.getBoundingClientRect?.();
    if (!rect) return;
    const x = e.clientX - rect.left, y = e.clientY - rect.top;
    if (Math.hypot(x - dp.startX, y - dp.startY) > 4) dp.moved = true;
    const geo = tier0._unprojectCity(x, y);
    dp.lat = Number(geo.lat.toFixed(6));
    dp.lng = Number(geo.lng.toFixed(6));
    if (tier0.state && Array.isArray(tier0.state.places)) {
      tier0.state = {
        ...tier0.state,
        places: tier0.state.places.map((p) => (p.place_id === dp.place.place_id ? { ...p, lat: dp.lat, lng: dp.lng } : p)),
      };
    }
  };
  const onUp = (e) => {
    const dp = tier0._draggingPlace;
    if (!dp || (dp.pointerId !== undefined && e.pointerId !== dp.pointerId)) return;
    e.stopImmediatePropagation?.();
    tier0._draggingPlace = null;
    canvas.style.cursor = isEdit() ? "grab" : "";
    try { if (dp.pointerId !== undefined) canvas.releasePointerCapture?.(dp.pointerId); } catch (_) {}
    if (dp.moved && Number.isFinite(dp.lat) && Number.isFinite(dp.lng)) {
      tier0.callbacks.onMovePlace?.(dp.place, { lat: dp.lat, lng: dp.lng });
    } else {
      tier0.callbacks.onSelectPlace?.(dp.place);
    }
  };
  canvas.addEventListener("pointerdown", onDown, true);
  canvas.addEventListener("pointermove", onMove, true);
  canvas.addEventListener("pointerup", onUp, true);
  canvas.addEventListener("pointercancel", onUp, true);
  return () => {
    canvas.removeEventListener("pointerdown", onDown, true);
    canvas.removeEventListener("pointermove", onMove, true);
    canvas.removeEventListener("pointerup", onUp, true);
    canvas.removeEventListener("pointercancel", onUp, true);
  };
}

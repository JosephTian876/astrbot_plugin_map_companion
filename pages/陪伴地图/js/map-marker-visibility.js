/**
 * MapLibre 标记挂载队列退队管理与照片栈缩放分级助手 (map-marker-visibility.js)
 * ----------------------------------------------------------------------------
 * - 隐藏的地标/城市/照片 Marker 真正调用 `.remove()` 退队，恢复可见时再 `.addTo(map)`，
 *   避免不可见 DOM 标记在每帧缩放/平移中继续触发 `style.transform` 投影计算。
 * - 通过 WeakMap 绑定地图实例与聚合照片栈数组，保持 `applyZoomMarkerVisibility` 调用签名零破坏。
 */

const _photoEntriesByMap = typeof WeakMap === "function" ? new WeakMap() : null;

export function registerMapPhotoEntries(map, photoEntries = []) {
  if (_photoEntriesByMap && map && typeof map === "object") {
    _photoEntriesByMap.set(map, Array.isArray(photoEntries) ? photoEntries : []);
  }
}

export function getRegisteredMapPhotoEntries(map) {
  return (_photoEntriesByMap && map && typeof map === "object" && _photoEntriesByMap.get(map)) || [];
}

export function syncMarkerAttachment(map, item, shouldBeVisible) {
  const mk = item?.marker;
  if (!mk || typeof mk.remove !== "function" || typeof mk.addTo !== "function") return;
  if (!shouldBeVisible) {
    if (!item._detached) {
      try { mk.remove(); } catch (_) {}
      item._detached = true;
    }
  } else if (item._detached) {
    try { mk.addTo(map); } catch (_) {}
    item._detached = false;
  }
}

// Called only during marker reconciliation, after resize or when the camera
// settles. Read the fixed controls once, never each individual landmark.
export function mobileMarkerObstacles(map, roleMarker) {
  const host = map.getContainer?.();
  const view = host?.closest?.("#view-map");
  if (!view || !host.clientWidth) return [];
  const bounds = host.getBoundingClientRect();
  const rects = [];
  const obstacles = [...view.querySelectorAll([
    "#mc-m-mode-bar", ".mc-m-mode-actions", "#mc-m-top-stack", "#hud-travel-eta",
    "#btn-m-quick-map", "#mc-mobile-map-rail", "#mc-m-layers-popover",
    "#ge-gps-status-pill", "#world-welcome-card", ".mc-map-credits", "#mc-mobile-bottom-chrome",
  ].join(","))];
  const reconnect = view.ownerDocument?.getElementById("mc-sync-note");
  if (reconnect && !reconnect.hidden) obstacles.push(reconnect);
  for (const el of obstacles) {
    if (el.hidden) continue;
    const r = el.getBoundingClientRect();
    if (r.width && r.height) rects.push({
      left: r.left - bounds.left, right: r.right - bounds.left,
      top: r.top - bounds.top, bottom: r.bottom - bounds.top,
    });
  }
  const edge = bounds.width;
  rects.push(
    { left: -Infinity, right: -8, top: -Infinity, bottom: Infinity },
    { left: edge + 8, right: Infinity, top: -Infinity, bottom: Infinity },
    { left: 0, right: edge, top: bounds.height - 56, bottom: Infinity },
  );
  const root = roleMarker?.getElement?.();
  const label = root?.querySelector?.(".mc-role-pin-pill");
  const isCompact = view.classList.contains("is-compact-tools");
  const isMobile = Boolean(view.ownerDocument?.documentElement?.classList?.contains?.("mc-mobile-ui"));
  if (label && (isCompact || isMobile)) {
    const { x, y } = map.project(roleMarker.getLngLat());
    const half = label.offsetWidth / 2, height = label.offsetHeight;
    const top0 = isCompact || label.classList.contains("is-repositioned") ? y - root.offsetHeight - 4 - height : y - root.offsetHeight;
    const clear = (cx, top) =>
      cx - half >= 2 && cx + half <= edge - 2 && top >= 2 && rects.every(r =>
        top + height + 2 <= r.top || top >= r.bottom + 2 || cx + half + 2 <= r.left || cx - half >= r.right + 2);
    if (!isCompact && clear(x, top0)) {
      label.classList.remove("is-repositioned", "is-obscured");
      label.style.removeProperty("--mc-label-x"); label.style.removeProperty("--mc-label-y");
      rects.push({ left: x - half, right: x + half, top: top0, bottom: top0 + height });
      return rects;
    }
    const fit = [
      [x, top0], [x, y + 4], [x + half + 34, Math.max(2, y - 28 - height / 2)],
      [x - half - 34, Math.max(2, y - 28 - height / 2)], [x - half - 34, y - height / 2], [x + half + 34, y - height / 2],
    ].find(([cx, top]) => clear(cx, top));
    label.classList.toggle("is-obscured", !fit);
    if (!isCompact) label.classList.toggle("is-repositioned", Boolean(fit));
    if (!fit) return rects;
    const [cx, top] = fit;
    label.style.setProperty("--mc-label-x", (cx - x) + "px");
    label.style.setProperty("--mc-label-y", (top - y) + "px");
    rects.push({ left: cx - half, right: cx + half, top, bottom: top + height });
  }
  return rects;
}

/**
 * 照片栈按缩放分级展示：
 * - z < 6.5（全球视角）：隐藏并退队；
 * - 6.5 <= z < 15.0（城市/街区视角）：收拢为紧凑圆形微点 `.is-compact-dot`；
 * - z >= 15.0（街道视角）：展开完整拍立得相片栈。
 */
export function applyPhotoStackZoomVisibility(map, zoom, explicitEntries = null) {
  const photoEntries = Array.isArray(explicitEntries) ? explicitEntries : getRegisteredMapPhotoEntries(map);
  if (!photoEntries.length) return;
  const showPhotos = zoom >= 6.5;
  const compactDot = zoom < 15.0;
  if (!showPhotos && typeof document !== "undefined" && typeof document.getElementById === "function") {
    const sheet = document.getElementById("mc-photo-stack-sheet");
    if (sheet) { try { sheet._mcCleanup?.(); } catch (_) {} sheet.remove?.(); }
  }
  for (const item of photoEntries) {
    const el = item?.wrapEl || item?.el;
    el?.classList?.toggle?.("is-zoom-hidden", !showPhotos);
    el?.classList?.toggle?.("is-compact-dot", showPhotos && compactDot);
    syncMarkerAttachment(map, item, showPhotos);
  }
}

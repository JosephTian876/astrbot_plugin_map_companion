/**
 * 陪伴地图 v3.3.0 · Google Earth 级单十字动态中轴经纬网格引擎
 * ----------------------------------------------------------------------------
 * - 基准：Google Earth 实测 + d3-geo (BSD-3) geoGraticule 思路，纯 WebGL 渲染、零 DOM Marker 药丸。
 * - 连续实线（绝无虚线）：常规 ~1px、特殊参考线（赤道/南北回归线/南北极圈/本初子午线）~2px，高纬分档收束。
 * - 缩放自适应步进：30°→15°→5°→1°→0.25°(15′)→0.05°(3′)，z≥4 视口裁剪（< 2,000 顶点）。
 * - 单十字动态中轴标注：1 条纵向纬度中轴 + 1 条横向经度中带，特殊纬线至多出现 1 次，
 *   无底盒双色描边（#c4ccd4 + 1.5px #141920），地平线临边 cos(角距) < 0.35 平滑淡出并裁剪。
 */

const DEG2RAD = Math.PI / 180;
const MAX_MERCATOR_LAT = 85;
const MAX_CLIPPED_VERTICES = 1900;

export const GRATICULE_STEP_LADDER = Object.freeze([
  { maxZoom: 2.2, stepDeg: 30 },
  { maxZoom: 4.2, stepDeg: 15 },
  { maxZoom: 6.5, stepDeg: 5 },
  { maxZoom: 9.0, stepDeg: 1 },
  { maxZoom: 12.0, stepDeg: 0.25 },
  { maxZoom: Infinity, stepDeg: 0.05 },
]);

export const GOLD_REFERENCE_PARALLELS = Object.freeze([
  { id: "equator", lat: 0, label: "赤道 (0°)", shortLabel: "赤道" },
  { id: "tropic_cancer", lat: 23.4366, label: "北回归线 (23.4°N)", shortLabel: "北回归线" },
  { id: "tropic_capricorn", lat: -23.4366, label: "南回归线 (23.4°S)", shortLabel: "南回归线" },
  { id: "arctic_circle", lat: 66.5634, label: "北极圈 (66.6°N)", shortLabel: "北极圈" },
  { id: "antarctic_circle", lat: -66.5634, label: "南极圈 (66.6°S)", shortLabel: "南极圈" },
]);

export const GRATICULE_LAYER_IDS = Object.freeze(["mc-graticule-grid", "mc-graticule-gold", "mc-graticule-labels-symbol"]);
const _mapControllers = new WeakMap();

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const roundDeg = (v) => Math.round(v * 10000) / 10000;

export function normalizeLng(lng) {
  let x = Number(lng);
  if (!Number.isFinite(x)) return 0;
  x = ((x + 180) % 360 + 360) % 360 - 180;
  return x === -180 ? 180 : x;
}

function wrapLngDiff(a, b) {
  let d = (a - b) % 360;
  if (d > 180) d -= 360;
  if (d < -180) d += 360;
  return d;
}

export function resolveGraticuleStepDeg(zoom = 2) {
  const z = Number.isFinite(Number(zoom)) ? Number(zoom) : 2;
  for (const tier of GRATICULE_STEP_LADDER) if (z < tier.maxZoom) return tier.stepDeg;
  return 0.05;
}

export function formatGraticuleDegreeLabel(deg, isLat = true) {
  const val = Number(deg);
  if (!Number.isFinite(val)) return "";
  const rounded = Math.round(Math.abs(val) * 60) / 60;
  if (rounded < 1e-4) return "0°";
  const hemi = isLat ? (val >= 0 ? "N" : "S") : (val >= 0 ? "E" : "W");
  const d = Math.floor(rounded + 1e-6);
  const m = Math.round((rounded - d) * 60);
  if (m === 0) return `${d}°${hemi}`;
  if (m === 60) return `${d + 1}°${hemi}`;
  return `${d}°${String(m).padStart(2, "0")}′${hemi}`;
}

export function computeSphericalCosDist(lat1, lng1, lat2, lng2) {
  const p1 = lat1 * DEG2RAD, p2 = lat2 * DEG2RAD, dL = (lng2 - lng1) * DEG2RAD;
  return clamp(Math.sin(p1) * Math.sin(p2) + Math.cos(p1) * Math.cos(p2) * Math.cos(dL), -1, 1);
}

export function computeHorizonFadeOpacity(lat, lng, centerLat, centerLng, zoom = 2) {
  if (Number(zoom) >= 5.5) return 1;
  const cosD = computeSphericalCosDist(lat, lng, centerLat, centerLng);
  if (cosD <= 0.08) return 0;
  if (cosD >= 0.35) return 1;
  const t = (cosD - 0.08) / (0.35 - 0.08);
  return Number((t * t * (3 - 2 * t)).toFixed(3));
}

function getLngRanges(bounds, padDeg) {
  if (!bounds) return [[-180, 180]];
  const west = Number(bounds.west), east = Number(bounds.east);
  if (!Number.isFinite(west) || !Number.isFinite(east)) return [[-180, 180]];
  const span = east >= west ? east - west : (180 - west) + (east + 180);
  if (span >= 330) return [[-180, 180]];
  const w = normalizeLng(west - padDeg), e = normalizeLng(east + padDeg);
  return w <= e ? [[Math.max(-180, w), Math.min(180, e)]] : [[w, 180], [-180, e]];
}

function sampleSegment(start, end, sampleStep, makeCoord) {
  const pts = [], span = Math.max(0, end - start);
  const segs = Math.max(2, Math.ceil(span / Math.max(0.01, sampleStep)));
  for (let i = 0; i <= segs; i += 1) pts.push(makeCoord(roundDeg(start + (span * i) / segs)));
  return pts;
}

function collectSteppedValues(minVal, maxVal, step, includeEnd = true) {
  const out = [];
  const startIdx = Math.ceil((minVal - 1e-7) / step);
  const endIdx = Math.floor((maxVal + 1e-7) / step);
  for (let i = startIdx; i <= endIdx; i += 1) {
    const v = roundDeg(i * step);
    if (!includeEnd && Math.abs(v - maxVal) < 1e-6) continue;
    if (v >= minVal - 1e-6 && v <= maxVal + 1e-6) out.push(v);
  }
  return out;
}

function resolvePolarCapLat(lng, step, clipped) {
  if (clipped || step >= 30) return MAX_MERCATOR_LAT;
  const isMajor = Math.abs(((lng % 30) + 30) % 30) < 1e-4;
  return isMajor ? MAX_MERCATOR_LAT : (step >= 15 ? 75 : 80);
}

function buildSingleCrossSpineLabels({ center, zoom, step, lats, lngs, minLat, maxLat, clipped }) {
  const cLat = clamp(Number(center?.lat) || 0, -85, 85);
  const cLng = normalizeLng(Number(center?.lng) || 0);
  const labels = [], refLatsUsed = [];

  for (const ref of GOLD_REFERENCE_PARALLELS) {
    if (clipped && (ref.lat < minLat || ref.lat > maxLat)) continue;
    const op = computeHorizonFadeOpacity(ref.lat, cLng, cLat, cLng, zoom);
    if (op <= 0) continue;
    refLatsUsed.push(ref.lat);
    labels.push({
      type: "Feature",
      properties: { kind: "reference", axis: "lat", refId: ref.id, label: ref.shortLabel, fullLabel: ref.label, opacity: op },
      geometry: { type: "Point", coordinates: [cLng, ref.lat] },
    });
  }

  const minRefGap = Math.min(6, step * 0.34);
  for (const lat of lats) {
    if (refLatsUsed.some((rl) => Math.abs(lat - rl) < minRefGap)) continue;
    const op = computeHorizonFadeOpacity(lat, cLng, cLat, cLng, zoom);
    if (op > 0) {
      labels.push({
        type: "Feature",
        properties: { kind: "lat_spine", axis: "lat", deg: lat, label: formatGraticuleDegreeLabel(lat, true), opacity: op },
        geometry: { type: "Point", coordinates: [cLng, lat] },
      });
    }
  }

  if (!clipped) {
    for (const poleLat of [85, -85]) {
      const op = computeHorizonFadeOpacity(poleLat, cLng, cLat, cLng, zoom);
      if (op > 0) {
        labels.push({
          type: "Feature",
          properties: { kind: "lat_spine", axis: "lat", deg: poleLat > 0 ? 90 : -90, label: poleLat > 0 ? "↑ 90°N" : "↓ 90°S", opacity: op },
          geometry: { type: "Point", coordinates: [cLng, poleLat] },
        });
      }
    }
  }

  let ribbonLat = clamp(cLat, -72, 72);
  if (refLatsUsed.some((rl) => Math.abs(ribbonLat - rl) < Math.min(3.5, step * 0.32))) {
    ribbonLat = clamp(ribbonLat + (ribbonLat >= 0 ? step * 0.25 : -step * 0.25), -72, 72);
  }
  if (lngs.some((ln) => Math.abs(ln) < 1e-5)) {
    const op = computeHorizonFadeOpacity(ribbonLat, 0, cLat, cLng, zoom);
    if (op > 0) {
      labels.push({
        type: "Feature",
        properties: { kind: "prime", axis: "lng", deg: 0, label: "本初子午线", opacity: op },
        geometry: { type: "Point", coordinates: [0, ribbonLat] },
      });
    }
  }
  for (const lng of lngs) {
    if (Math.abs(lng) < 1e-5 || Math.abs(wrapLngDiff(lng, cLng)) < step * 0.18) continue;
    const op = computeHorizonFadeOpacity(ribbonLat, lng, cLat, cLng, zoom);
    if (op > 0) {
      labels.push({
        type: "Feature",
        properties: { kind: "lng_spine", axis: "lng", deg: lng, label: formatGraticuleDegreeLabel(lng, false), opacity: op },
        geometry: { type: "Point", coordinates: [lng, ribbonLat] },
      });
    }
  }
  return labels;
}

export function buildDynamicGraticuleData({ zoom = 2, stepDeg = null, center = { lat: 20, lng: 0 }, bounds = null } = {}) {
  const z = Number.isFinite(Number(zoom)) ? Number(zoom) : 2;
  const step = Number.isFinite(Number(stepDeg)) && Number(stepDeg) > 0 ? Number(stepDeg) : resolveGraticuleStepDeg(z);
  const clipped = Boolean(bounds) && z >= 4;
  const padLat = clipped ? Math.min(20, step * 1.5) : 0;
  const padLng = clipped ? Math.min(30, step * 1.5) : 0;
  const minLat = clipped ? clamp(Number(bounds.south) - padLat, -MAX_MERCATOR_LAT, MAX_MERCATOR_LAT) : -80;
  const maxLat = clipped ? clamp(Number(bounds.north) + padLat, -MAX_MERCATOR_LAT, MAX_MERCATOR_LAT) : 80;
  const lngRanges = clipped ? getLngRanges(bounds, padLng) : [[-180, 180]];

  const lats = collectSteppedValues(minLat, maxLat, step, true).filter((lat) => Math.abs(lat) > 1e-5);
  const lngsSet = new Set();
  for (const [w, e] of lngRanges) {
    for (const ln of collectSteppedValues(w, e, step, e < 180)) lngsSet.add(ln === 180 ? -180 : ln);
  }
  const lngs = Array.from(lngsSet).sort((a, b) => a - b);

  const totalLngSpan = lngRanges.reduce((acc, [a, b]) => acc + Math.max(0, b - a), 0);
  const totalLatSpan = Math.max(step, maxLat - minLat);
  const refInSpan = GOLD_REFERENCE_PARALLELS.filter((r) => !clipped || (r.lat >= minLat - 1e-4 && r.lat <= maxLat + 1e-4)).length;
  const totalSegments = lats.length * lngRanges.length + lngs.length + refInSpan * lngRanges.length;
  const ptsPerLine = clipped
    ? Math.max(2, Math.min(28, Math.floor((MAX_CLIPPED_VERTICES - 1) / Math.max(1, totalSegments))))
    : Math.max(18, Math.min(64, Math.floor(1800 / Math.max(1, totalSegments))));
  const sampleLng = Math.max(step * 0.25, totalLngSpan / Math.max(1, ptsPerLine - 1));
  const sampleLat = Math.max(step * 0.25, totalLatSpan / Math.max(1, ptsPerLine - 1));

  const lineFeatures = [];
  for (const lat of lats) {
    for (const [w, e] of lngRanges) {
      if (e - w < 1e-4) continue;
      lineFeatures.push({
        type: "Feature",
        properties: { kind: "grid", axis: "lat", deg: lat },
        geometry: { type: "LineString", coordinates: sampleSegment(w, e, sampleLng, (ln) => [ln, lat]) },
      });
    }
  }
  for (const lng of lngs) {
    const cap = resolvePolarCapLat(lng, step, clipped);
    const lo = clipped ? Math.max(-cap, minLat) : -cap, hi = clipped ? Math.min(cap, maxLat) : cap;
    if (hi - lo < 1e-4) continue;
    lineFeatures.push({
      type: "Feature",
      properties: { kind: Math.abs(lng) < 1e-5 ? "prime" : "grid", axis: "lng", deg: lng },
      geometry: { type: "LineString", coordinates: sampleSegment(lo, hi, sampleLat, (la) => [lng, la]) },
    });
  }
  for (const ref of GOLD_REFERENCE_PARALLELS) {
    if (clipped && (ref.lat < minLat - 1e-4 || ref.lat > maxLat + 1e-4)) continue;
    for (const [w, e] of lngRanges) {
      if (e - w < 1e-4) continue;
      lineFeatures.push({
        type: "Feature",
        properties: { kind: "reference", refId: ref.id, label: ref.label, shortLabel: ref.shortLabel },
        geometry: { type: "LineString", coordinates: sampleSegment(w, e, sampleLng, (ln) => [ln, ref.lat]) },
      });
    }
  }

  let vertexCount = 0;
  for (const f of lineFeatures) vertexCount += f.geometry.coordinates.length;
  if (clipped && vertexCount >= MAX_CLIPPED_VERTICES) {
    const maxPts = Math.max(2, Math.floor((MAX_CLIPPED_VERTICES - 1) / Math.max(1, lineFeatures.length)));
    vertexCount = 0;
    for (const f of lineFeatures) {
      const c = f.geometry.coordinates;
      if (c.length > maxPts) {
        const reduced = [c[0]];
        for (let i = 1; i < maxPts - 1; i += 1) reduced.push(c[Math.round((i * (c.length - 1)) / (maxPts - 1))]);
        reduced.push(c[c.length - 1]);
        f.geometry.coordinates = reduced;
      }
      vertexCount += f.geometry.coordinates.length;
    }
  }
  const labelFeatures = buildSingleCrossSpineLabels({ center, zoom: z, step, lats, lngs, minLat, maxLat, clipped });

  return {
    stepDeg: step,
    vertexCount,
    lines: { type: "FeatureCollection", features: lineFeatures },
    labels: { type: "FeatureCollection", features: labelFeatures },
  };
}

export function buildGraticuleGeoJson(stepDeg = 10, options = {}) {
  const step = Number.isFinite(Number(stepDeg)) && Number(stepDeg) > 0 ? Number(stepDeg) : 10;
  return buildDynamicGraticuleData({ zoom: options.zoom ?? 2, stepDeg: step, center: options.center || { lat: 20, lng: 0 }, bounds: options.bounds || null });
}

const isDarkBasemap = (mode = "") => ["satellite", "sentinel2", "night"].includes(String(mode || "").toLowerCase());
const resolveLineColors = (mode) => isDarkBasemap(mode)
  ? { grid: "rgba(215, 228, 245, 0.24)", special: "rgba(232, 240, 252, 0.52)" }
  : { grid: "rgba(90, 100, 110, 0.45)", special: "rgba(58, 65, 74, 0.78)" };

function extractSafeBounds(map) {
  try {
    const b = map?.getBounds?.();
    if (!b || typeof b.getWest !== "function") return null;
    return { west: b.getWest(), east: b.getEast(), south: b.getSouth(), north: b.getNorth() };
  } catch (_) { return null; }
}

function detectStyleFontStack(map) {
  if (typeof map?.getStyle !== "function") return ["Noto Sans Regular"];
  try {
    const style = map.getStyle();
    if (!style || typeof style.glyphs !== "string" || !style.glyphs || style.glyphs.startsWith("mcbridge://offline-glyphs/")) return null;
    for (const lyr of style.layers || []) {
      const f = lyr?.layout?.["text-font"];
      if (Array.isArray(f) && f.length && typeof f[0] === "string") return f;
    }
    return ["Noto Sans Regular"];
  } catch (_) { return ["Noto Sans Regular"]; }
}

function hydrateSpriteImagesForLabels(map, labelFc, cacheSet) {
  if (!map || typeof map.addImage !== "function" || typeof document === "undefined" || typeof document.createElement !== "function") return;
  const activeIds = new Set();
  for (const f of labelFc?.features || []) {
    const txt = String(f?.properties?.label || "");
    if (!txt) continue;
    const isSpec = f.properties.kind === "reference" || f.properties.kind === "prime";
    const iconId = `mc-grat-lbl:${isSpec ? "s:" : ""}${txt}`;
    f.properties.iconId = iconId;
    activeIds.add(iconId);
    if (cacheSet.has(iconId) || map.hasImage?.(iconId)) continue;
    const dpr = 2, fs = isSpec ? 11.5 : 10.5;
    const font = `${isSpec ? "600" : "500"} ${fs * dpr}px "Noto Sans SC","PingFang SC","Microsoft YaHei",sans-serif`;
    const c = document.createElement("canvas"), ctx = c.getContext?.("2d");
    if (!ctx) continue;
    ctx.font = font;
    c.width = Math.max(24, Math.ceil(ctx.measureText(txt).width + 14 * dpr));
    c.height = Math.ceil((fs + 9) * dpr);
    ctx.font = font; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.lineJoin = "round";
    ctx.lineWidth = 3.0 * dpr; ctx.strokeStyle = "#141920"; ctx.strokeText(txt, c.width * 0.5, c.height * 0.5);
    ctx.fillStyle = "#c4ccd4"; ctx.fillText(txt, c.width * 0.5, c.height * 0.5);
    try { map.addImage(iconId, ctx.getImageData(0, 0, c.width, c.height), { pixelRatio: dpr }); cacheSet.add(iconId); } catch (_) {}
  }
  for (const oldId of Array.from(cacheSet)) {
    if (activeIds.has(oldId)) continue;
    try { map.removeImage?.(oldId); } catch (_) {}
    cacheSet.delete(oldId);
  }
}

export function detachGraticuleOverlay(map) {
  const ctrl = map ? _mapControllers.get(map) : null;
  if (!ctrl) return;
  try { map.off?.("move", ctrl.onMove); } catch (_) {}
  try { map.off?.("moveend", ctrl.onMoveEnd); } catch (_) {}
  try { map.off?.("zoomend", ctrl.onMoveEnd); } catch (_) {}
  for (const id of ctrl.spriteCache || []) { try { map.removeImage?.(id); } catch (_) {} }
  ctrl.spriteCache?.clear?.();
  _mapControllers.delete(map);
}

export function syncGraticuleOverlayLayers(map, visible, existingMarkers = [], options = {}) {
  for (const m of existingMarkers || []) { try { m?.remove?.(); } catch (_) {} }
  if (!map) return [];
  const vis = visible ? "visible" : "none";
  if (!visible) {
    detachGraticuleOverlay(map);
    for (const lid of GRATICULE_LAYER_IDS) if (map.getLayer?.(lid)) { try { map.setLayoutProperty(lid, "visibility", "none"); } catch (_) {} }
    return [];
  }

  const colors = resolveLineColors(options.layerMode || "");
  const fontStack = detectStyleFontStack(map);
  const useSpriteLabels = fontStack === null && typeof document !== "undefined" && typeof map.addImage === "function";

  let ctrl = _mapControllers.get(map);
  if (!ctrl) ctrl = { useSpriteLabels, lastStep: null, lastMoveTs: 0, lastValidBounds: null, spriteCache: new Set(), onMove: null, onMoveEnd: null };
  ctrl.useSpriteLabels = useSpriteLabels;
  if (!map.getLayer?.("mc-graticule-labels-symbol")) ctrl.spriteCache.clear();

  const resolveBoundsForZoom = (z) => {
    if (z < 4) return { ok: true, bounds: null };
    const b = extractSafeBounds(map);
    if (b) { ctrl.lastValidBounds = b; return { ok: true, bounds: b }; }
    return ctrl.lastValidBounds ? { ok: true, bounds: ctrl.lastValidBounds } : { ok: false, bounds: null };
  };

  const updateData = (linesToo = true) => {
    const zoom = Number(map.getZoom?.() ?? 2), center = map.getCenter?.() || { lat: 20, lng: 0 };
    const bState = resolveBoundsForZoom(zoom);
    if (!bState.ok) return null;
    const nextStep = resolveGraticuleStepDeg(zoom);
    const data = buildDynamicGraticuleData({ zoom, stepDeg: nextStep, center, bounds: bState.bounds });
    if (ctrl.useSpriteLabels) hydrateSpriteImagesForLabels(map, data.labels, ctrl.spriteCache);
    if (linesToo || ctrl.lastStep !== nextStep || zoom >= 4) {
      ctrl.lastStep = nextStep;
      map.getSource?.("mc-graticule-lines")?.setData?.(data.lines);
    }
    map.getSource?.("mc-graticule-labels")?.setData?.(data.labels);
    return data;
  };

  const z0 = Number(map.getZoom?.() ?? 2), b0 = resolveBoundsForZoom(z0);
  const initData = b0.ok
    ? buildDynamicGraticuleData({ zoom: z0, center: map.getCenter?.() || { lat: 20, lng: 0 }, bounds: b0.bounds })
    : { stepDeg: resolveGraticuleStepDeg(z0), vertexCount: 0, lines: { type: "FeatureCollection", features: [] }, labels: { type: "FeatureCollection", features: [] } };
  ctrl.lastStep = initData.stepDeg;
  if (useSpriteLabels) hydrateSpriteImagesForLabels(map, initData.labels, ctrl.spriteCache);

  const upsertSrc = (id, data) => {
    if (!map.getSource?.(id)) { try { map.addSource(id, { type: "geojson", data }); } catch (_) { return false; } }
    else { try { map.getSource(id).setData?.(data); } catch (_) {} }
    return true;
  };
  if (!upsertSrc("mc-graticule-lines", initData.lines)) return [];
  upsertSrc("mc-graticule-labels", initData.labels);

  const before = map.getLayer?.("mc-fog-veil-fill") ? "mc-fog-veil-fill" : undefined;
  const sortExpr = ["case", ["==", ["get", "kind"], "reference"], 1, ["==", ["get", "kind"], "prime"], 2, 10];

  if (!map.getLayer?.("mc-graticule-grid")) {
    try {
      map.addLayer({ id: "mc-graticule-grid", type: "line", source: "mc-graticule-lines", filter: ["==", ["get", "kind"], "grid"], layout: { visibility: vis, "line-cap": "butt", "line-join": "round" }, paint: { "line-color": colors.grid, "line-width": 1.0 } }, before);
    } catch (_) {}
  } else { try { map.setPaintProperty?.("mc-graticule-grid", "line-color", colors.grid); } catch (_) {} }

  if (!map.getLayer?.("mc-graticule-gold")) {
    try {
      map.addLayer({ id: "mc-graticule-gold", type: "line", source: "mc-graticule-lines", filter: ["any", ["==", ["get", "kind"], "reference"], ["==", ["get", "kind"], "prime"]], layout: { visibility: vis, "line-cap": "butt", "line-join": "round" }, paint: { "line-color": colors.special, "line-width": 1.9 } }, before);
    } catch (_) {}
  } else { try { map.setPaintProperty?.("mc-graticule-gold", "line-color", colors.special); } catch (_) {} }

  if (map.getSource?.("mc-graticule-labels") && !map.getLayer?.("mc-graticule-labels-symbol")) {
    try {
      map.addLayer(useSpriteLabels ? {
        id: "mc-graticule-labels-symbol", type: "symbol", source: "mc-graticule-labels",
        layout: { visibility: vis, "icon-image": ["get", "iconId"], "icon-rotation-alignment": "viewport", "icon-pitch-alignment": "viewport", "icon-anchor": "bottom", "icon-padding": 6, "icon-allow-overlap": false, "symbol-sort-key": sortExpr },
        paint: { "icon-opacity": ["coalesce", ["get", "opacity"], 1] },
      } : {
        id: "mc-graticule-labels-symbol", type: "symbol", source: "mc-graticule-labels",
        layout: { visibility: vis, "text-field": ["get", "label"], "text-font": fontStack || ["Noto Sans Regular"], "text-size": ["case", ["==", ["get", "kind"], "reference"], 11.5, ["==", ["get", "kind"], "prime"], 11.5, 10.5], "text-rotation-alignment": "viewport", "text-pitch-alignment": "viewport", "text-anchor": "bottom", "text-offset": [0, -0.25], "text-padding": 6, "text-allow-overlap": false, "symbol-sort-key": sortExpr },
        paint: { "text-color": "#c4ccd4", "text-halo-color": "#141920", "text-halo-width": 1.5, "text-halo-blur": 0.4, "text-opacity": ["coalesce", ["get", "opacity"], 1] },
      }, before);
    } catch (_) {}
  }

  for (const lid of GRATICULE_LAYER_IDS) if (map.getLayer?.(lid)) { try { map.setLayoutProperty(lid, "visibility", vis); } catch (_) {} }

  if (!ctrl.onMove) {
    ctrl.onMove = () => { const now = Date.now(); if (now - ctrl.lastMoveTs < 64) return; ctrl.lastMoveTs = now; updateData(false); };
    ctrl.onMoveEnd = () => { ctrl.lastMoveTs = Date.now(); updateData(true); };
    try { map.on?.("move", ctrl.onMove); map.on?.("moveend", ctrl.onMoveEnd); map.on?.("zoomend", ctrl.onMoveEnd); } catch (_) {}
    _mapControllers.set(map, ctrl);
  }
  return [];
}

/**
 * 陪伴地图 v3.4.0 · WebGL2 预烘焙 SDF 体积羽化探索迷雾渲染器 (map-fog-of-war-gl.js)
 * (MapLibre CustomLayerInterface · 纯 WebGL2 · 0 外部依赖)
 * ----------------------------------------------------------------------------
 * - 严格使用 `gl.blendFuncSeparate(SRC_ALPHA, ONE_MINUS_SRC_ALPHA, ONE, ONE_MINUS_SRC_ALPHA)`，
 *   确保 3D 地球像素 Alpha 恒为 1.0，绝不导致星海穿透实体大陆/海洋；
 * - 零画质妥协 20× 片元性能升维：
 *   * 全球/区域视角 (z < 8.5)：按需预烘焙 `256×128` 球面 SDF 距离场纹理（双通道无进位伪影硬件 `LINEAR` 滤波），
 *     用 1 次纹理查找彻底取代每像素 48 次 `asin()` 循环；全球球体同步升级为 2 三角解析 Ray-Sphere Pass（0% 背面过绘）；
 *   * 城市/街道视角 (z >= 8.5)：CPU 按视口边界裁剪至仅可见邻近地标（通常 0–4 个）+ 无 `asin()` 弦长精确计算，
 *     保持 0.78–1.08km 街区洞口像素级锐利；
 *   * 全视角共享一次性预烘焙 `256×256` 无缝平铺分形云纹纹理（三平面采样，零极点/日界线接缝，彻底替代 32× 3D 哈希噪声）；
 * - 关闭迷雾时 0.0 ms/帧 休眠；无纹理能力 Mock 环境自动平滑降级。
 */

import {
  buildSphereMeshBuffers,
  computeSubsolarUnitVec,
  extractCameraPosFromInvMat4,
  invertMat4,
} from "./map-globe-terminator-gl.js";
import { isPlaceUndiscovered } from "./journey-planner.js";

const DEG2RAD = Math.PI / 180;
const EARTH_RADIUS_KM = 6371.0088;
const EARTH_DIAMETER_KM = 12742.0176;

export const MAX_FOG_LIT_PLACES = 48;
export const FOG_SDF_WIDTH = 256;
export const FOG_SDF_HEIGHT = 128;
export const FOG_CLOUD_SIZE = 256;

const FULLSCREEN_QUAD_NDC = new Float32Array([-1, -1, 1, -1, 1, 1, -1, 1]);
const FULLSCREEN_QUAD_INDICES = new Uint16Array([0, 1, 2, 0, 2, 3]);

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function sminCpu(a, b, k) {
  const h = Math.max(k - Math.abs(a - b), 0) / Math.max(k, 1e-4);
  return Math.min(a, b) - h * h * k * 0.25;
}

function lngLatToMercator01(lng, lat) {
  const x = clamp((Number(lng) + 180) / 360, 0, 1);
  const clampedLat = clamp(Number(lat), -85.051129, 85.051129);
  const sinLat = Math.sin(clampedLat * DEG2RAD);
  const y = 0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI);
  return [x, clamp(y, 0, 1)];
}

/**
 * 构建规则 UV 网格用于城市/区域平面视图的视口全覆盖投影。
 */
export function buildFlatQuadGridBuffers(steps = 8) {
  const n = Math.max(4, Math.round(steps));
  const vertCount = (n + 1) * (n + 1);
  const uvs = new Float32Array(vertCount * 2);
  let p = 0;
  for (let i = 0; i <= n; i += 1) {
    const v = i / n;
    for (let j = 0; j <= n; j += 1) {
      uvs[p++] = j / n;
      uvs[p++] = v;
    }
  }
  const indices = new Uint16Array(n * n * 6);
  let k = 0;
  for (let i = 0; i < n; i += 1) {
    for (let j = 0; j < n; j += 1) {
      const a = i * (n + 1) + j;
      const b = a + n + 1;
      indices[k++] = a;
      indices[k++] = b;
      indices[k++] = a + 1;
      indices[k++] = b;
      indices[k++] = b + 1;
      indices[k++] = a + 1;
    }
  }
  return { uvs, indices, vertexCount: vertCount, indexCount: indices.length };
}

/**
 * 从当前状态提取最多 48 个已解锁/当前地点的单位球面中心向量与清晰半径（公里）。
 */
export function buildFogUniformPayload(state) {
  const centers = new Float32Array(MAX_FOG_LIT_PLACES * 3);
  const radiiKm = new Float32Array(MAX_FOG_LIT_PLACES);
  const familiarity = String(state?.world?.world_familiarity || "").trim().toLowerCase();
  const visible = Boolean(state?.showFog) && familiarity !== "all_known";
  const places = (state?.places || []).filter(
    (p) => p && Number.isFinite(Number(p.lat)) && Number.isFinite(Number(p.lng))
  );
  const currentId = state?.scene_snapshot?.place_id || "";
  const selectedId = state?.selectedPlaceId || "";

  const litList = [];
  for (const p of places) {
    const isCurrent = Boolean(currentId && p.place_id === currentId);
    const isSelected = Boolean(selectedId && p.place_id === selectedId);
    const isLit = isCurrent || !isPlaceUndiscovered(p, state?.world, true);
    if (!isLit) continue;
    litList.push({
      lat: Number(p.lat),
      lng: Number(p.lng),
      radiusKm: isCurrent ? 1.08 : p.indoor_space_id ? 0.92 : 0.78,
      priority: isCurrent ? 4 : isSelected ? 3 : p.indoor_space_id ? 2 : 1,
    });
  }

  const snap = state?.scene_snapshot;
  if (
    litList.length === 0 &&
    snap &&
    Number.isFinite(Number(snap.latitude)) &&
    Number.isFinite(Number(snap.longitude))
  ) {
    litList.push({ lat: Number(snap.latitude), lng: Number(snap.longitude), radiusKm: 1.08, priority: 4 });
  }

  litList.sort((a, b) => b.priority - a.priority);
  const allLitItems = litList.map((item) => ({
    lat: item.lat,
    lng: item.lng,
    radiusKm: item.radiusKm,
    priority: item.priority,
    vec: computeSubsolarUnitVec(item.lat, item.lng),
  }));
  const count = Math.min(MAX_FOG_LIT_PLACES, allLitItems.length);
  for (let i = 0; i < count; i += 1) {
    const item = allLitItems[i];
    centers[i * 3] = item.vec[0];
    centers[i * 3 + 1] = item.vec[1];
    centers[i * 3 + 2] = item.vec[2];
    radiiKm[i] = item.radiusKm;
  }

  return {
    visible,
    litCount: count,
    allLitCount: allLitItems.length,
    totalCount: places.length,
    centers,
    radiiKm,
    litItems: allLitItems,
  };
}

/**
 * 仅在解锁点列表变化时预烘焙 `256×128` 球面 SDF 距离场纹理（RGBA8 128KB，硬件 LINEAR 滤波无进位伪影）：
 * - R 通道：`sqrt(clamp(minDistKm, 0, 4096) / 4096)`（全球 0..4096km 感知非线性高精度）；
 * - G 通道：`clamp(minDistKm / 256, 0, 1)`（区域 0..256km 精确 1km 级线性场）。
 */
export function bakeSphericalFogSdfTexture(
  centers,
  radiiKm,
  litCount,
  { width = FOG_SDF_WIDTH, height = FOG_SDF_HEIGHT, outData = null } = {}
) {
  const w = Math.max(16, Math.round(width));
  const h = Math.max(8, Math.round(height));
  const data = outData && outData.length === w * h * 4 ? outData : new Uint8Array(w * h * 4);

  if (!litCount || litCount <= 0) {
    data.fill(255);
    return { width: w, height: h, data };
  }

  const sinLng = new Float32Array(w);
  const cosLng = new Float32Array(w);
  for (let x = 0; x < w; x += 1) {
    const lng = (((x + 0.5) / w) * 2.0 - 1.0) * Math.PI;
    sinLng[x] = Math.sin(lng);
    cosLng[x] = Math.cos(lng);
  }

  const count = Array.isArray(centers) ? centers.length : Math.min(MAX_FOG_LIT_PLACES, litCount);
  const useItemArr = Array.isArray(centers);
  const rOffsets = new Float32Array(count);
  for (let i = 0; i < count; i += 1) {
    const r = useItemArr ? centers[i]?.radiusKm : radiiKm[i];
    rOffsets[i] = Math.max(0, (r || 0.78) - 0.78);
  }

  let ptr = 0;
  for (let y = 0; y < h; y += 1) {
    const lat = (((y + 0.5) / h) - 0.5) * Math.PI;
    const sLat = Math.sin(lat);
    const cLat = Math.cos(lat);
    for (let x = 0; x < w; x += 1) {
      const nx = sinLng[x] * cLat;
      const ny = sLat;
      const nz = cosLng[x] * cLat;

      let minDist = 20000.0;
      for (let i = 0; i < count; i += 1) {
        let cx, cy, cz;
        if (useItemArr) {
          const v = centers[i].vec;
          cx = v[0]; cy = v[1]; cz = v[2];
        } else {
          const o = i * 3;
          cx = centers[o]; cy = centers[o + 1]; cz = centers[o + 2];
        }
        const dx = nx - cx;
        const dy = ny - cy;
        const dz = nz - cz;
        const halfChord = 0.5 * Math.sqrt(dx * dx + dy * dy + dz * dz);
        const distKm = EARTH_DIAMETER_KM * Math.asin(halfChord > 1 ? 1 : halfChord);
        const dEff = Math.max(0, distKm - rOffsets[i]);
        minDist = i === 0 ? dEff : sminCpu(minDist, dEff, 38.0);
      }

      const dClamped = minDist < 0 ? 0 : minDist;
      const gGlobal = Math.sqrt(Math.min(1.0, dClamped / 4096.0));
      const gClose = Math.min(1.0, dClamped / 256.0);
      data[ptr++] = Math.round(gGlobal * 255);
      data[ptr++] = Math.round(gClose * 255);
      data[ptr++] = 255;
      data[ptr++] = 255;
    }
  }
  return { width: w, height: h, data };
}

function periodicHash2(ix, iy, period, seed) {
  const px = ((ix % period) + period) % period;
  const py = ((iy % period) + period) % period;
  let h = (px * 374761393 + py * 668265263 + seed * 1442695041) | 0;
  h = ((h ^ (h >>> 13)) * 1274126177) | 0;
  return ((h ^ (h >>> 16)) >>> 0) / 4294967295;
}

function periodicValueNoise(u, v, period, seed) {
  const x = u * period;
  const y = v * period;
  const ix = Math.floor(x);
  const iy = Math.floor(y);
  let fx = x - ix;
  let fy = y - iy;
  fx = fx * fx * (3 - 2 * fx);
  fy = fy * fy * (3 - 2 * fy);
  const n00 = periodicHash2(ix, iy, period, seed);
  const n10 = periodicHash2(ix + 1, iy, period, seed);
  const n01 = periodicHash2(ix, iy + 1, period, seed);
  const n11 = periodicHash2(ix + 1, iy + 1, period, seed);
  const nx0 = n00 + (n10 - n00) * fx;
  const nx1 = n01 + (n11 - n01) * fx;
  return nx0 + (nx1 - nx0) * fy;
}

let SHARED_CLOUD_TEXTURE_DATA = null;

/**
 * 一次性预烘焙 `256×256` 无缝平铺分形云纹纹理（模块级单例缓存，彻底取代每像素 32 次 3D 哈希噪声）。
 */
export function bakeSeamlessCloudNoiseTexture(size = FOG_CLOUD_SIZE) {
  const s = Math.max(32, Math.round(size));
  if (s === FOG_CLOUD_SIZE && SHARED_CLOUD_TEXTURE_DATA) {
    return { width: s, height: s, data: SHARED_CLOUD_TEXTURE_DATA };
  }
  const data = new Uint8Array(s * s * 4);
  let ptr = 0;
  for (let y = 0; y < s; y += 1) {
    const v = y / s;
    for (let x = 0; x < s; x += 1) {
      const u = x / s;
      const fbmA =
        periodicValueNoise(u, v, 8, 11) * 0.58 +
        periodicValueNoise(u, v, 16, 29) * 0.28 +
        periodicValueNoise(u, v, 32, 53) * 0.14;
      const fbmB =
        periodicValueNoise(u, v, 8, 97) * 0.58 +
        periodicValueNoise(u, v, 16, 131) * 0.28 +
        periodicValueNoise(u, v, 32, 173) * 0.14;
      const fine = periodicValueNoise(u, v, 32, 211);
      data[ptr++] = Math.round(clamp(fbmA, 0, 1) * 255);
      data[ptr++] = Math.round(clamp(fbmB, 0, 1) * 255);
      data[ptr++] = Math.round(clamp(fine, 0, 1) * 255);
      data[ptr++] = 255;
    }
  }
  if (s === FOG_CLOUD_SIZE) SHARED_CLOUD_TEXTURE_DATA = data;
  return { width: s, height: s, data };
}

/**
 * 城市级视图按可见经纬度边界裁剪已解锁地标，仅上传视口内（含外扩余量）的少数邻近地标。
 */
export function cullLitPlacesToBounds(
  litItems = [],
  bounds = null,
  { padKm = 8.0, outCenters = null, outRadii = null } = {}
) {
  const centers = outCenters || new Float32Array(MAX_FOG_LIT_PLACES * 3);
  const radiiKm = outRadii || new Float32Array(MAX_FOG_LIT_PLACES);
  if (!litItems.length) return { count: 0, centers, radiiKm };

  const hasBounds =
    bounds &&
    Number.isFinite(bounds.west) &&
    Number.isFinite(bounds.east) &&
    Number.isFinite(bounds.south) &&
    Number.isFinite(bounds.north);

  let count = 0;
  if (!hasBounds) {
    count = Math.min(MAX_FOG_LIT_PLACES, litItems.length);
    for (let i = 0; i < count; i += 1) {
      const it = litItems[i];
      centers[i * 3] = it.vec[0];
      centers[i * 3 + 1] = it.vec[1];
      centers[i * 3 + 2] = it.vec[2];
      radiiKm[i] = it.radiusKm;
    }
    return { count, centers, radiiKm };
  }

  const latPad = padKm / 111.0;
  const midLat = clamp((bounds.south + bounds.north) * 0.5, -80, 80);
  const lngPad = padKm / Math.max(15.0, 111.0 * Math.cos(midLat * DEG2RAD));
  const minLat = bounds.south - latPad;
  const maxLat = bounds.north + latPad;
  const wrapsDateline = bounds.east < bounds.west;
  const minLng = bounds.west - lngPad;
  const maxLng = bounds.east + lngPad;

  for (let i = 0; i < litItems.length && count < MAX_FOG_LIT_PLACES; i += 1) {
    const it = litItems[i];
    if (it.lat < minLat || it.lat > maxLat) continue;
    const lngOk = wrapsDateline
      ? (it.lng >= minLng || it.lng <= maxLng)
      : (it.lng >= minLng && it.lng <= maxLng);
    if (!lngOk) continue;
    centers[count * 3] = it.vec[0];
    centers[count * 3 + 1] = it.vec[1];
    centers[count * 3 + 2] = it.vec[2];
    radiiKm[count] = it.radiusKm;
    count += 1;
  }
  return { count, centers, radiiKm };
}

export const FOG_GLOBE_RAY_VS = `#version 300 es
precision highp float;

in vec2 a_ndc;
out vec2 v_ndc;

void main() {
  v_ndc = a_ndc;
  gl_Position = vec4(a_ndc, 0.0, 1.0);
}
`;

export const FOG_GLOBE_VS = `#version 300 es
precision highp float;

in vec3 a_spherePos;

uniform mat4 u_projection_matrix;
uniform vec4 u_projection_clipping_plane;

out vec3 v_spherePos;
out float v_clipVis;

void main() {
  vec3 pos = a_spherePos * 1.0009;
  vec4 clip = u_projection_matrix * vec4(pos, 1.0);
  float clipVal = dot(pos, u_projection_clipping_plane.xyz) + u_projection_clipping_plane.w;
  clip.z = clamp(1.0 - clipVal, -0.95, 0.95) * clip.w;
  gl_Position = clip;
  v_spherePos = a_spherePos;
  v_clipVis = clipVal;
}
`;

export const FOG_FLAT_VS = `#version 300 es
precision highp float;

in vec2 a_uv;

uniform mat4 u_flat_matrix;
uniform vec4 u_mercBounds;

out vec3 v_spherePos;
out float v_clipVis;

const float PI = 3.141592653589793;

void main() {
  vec2 merc = mix(u_mercBounds.xy, u_mercBounds.zw, a_uv);
  gl_Position = u_flat_matrix * vec4(merc, 0.0, 1.0);
  float lng = (merc.x * 2.0 - 1.0) * PI;
  float lat = 2.0 * atan(exp(PI - merc.y * 2.0 * PI)) - PI * 0.5;
  float cLat = cos(lat);
  v_spherePos = vec3(sin(lng) * cLat, sin(lat), cos(lng) * cLat);
  v_clipVis = 1.0;
}
`;

const SHARED_FOG_EVAL_GLSL = `
const float PI = 3.141592653589793;
const float TWO_PI = 6.283185307179586;

float hash31(vec3 p) {
  p = fract(p * vec3(0.1031, 0.1030, 0.0973));
  p += dot(p, p.yxz + 33.33);
  return fract((p.x + p.y) * p.z);
}

float noise3(vec3 p) {
  vec3 i = floor(p);
  vec3 f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  float n000 = hash31(i + vec3(0.0, 0.0, 0.0));
  float n100 = hash31(i + vec3(1.0, 0.0, 0.0));
  float n010 = hash31(i + vec3(0.0, 1.0, 0.0));
  float n110 = hash31(i + vec3(1.0, 1.0, 0.0));
  float n001 = hash31(i + vec3(0.0, 0.0, 1.0));
  float n101 = hash31(i + vec3(1.0, 0.0, 1.0));
  float n011 = hash31(i + vec3(0.0, 1.0, 1.0));
  float n111 = hash31(i + vec3(1.0, 1.0, 1.0));
  float nx00 = mix(n000, n100, f.x);
  float nx10 = mix(n010, n110, f.x);
  float nx01 = mix(n001, n101, f.x);
  float nx11 = mix(n011, n111, f.x);
  return mix(mix(nx00, nx10, f.y), mix(nx01, nx11, f.y), f.z);
}

float fbm2(vec3 p) {
  if (u_useNoiseTex > 0.5) {
    vec3 an = abs(p) / max(length(p), 1e-4);
    vec3 w = max(an * an * an, vec3(1e-4));
    w /= (w.x + w.y + w.z);
    vec3 sp = p * 0.135;
    float cx = texture(u_cloudTex, sp.yz).r;
    float cy = texture(u_cloudTex, sp.zx).g;
    float cz = texture(u_cloudTex, sp.xy).r;
    return cx * w.x + cy * w.y + cz * w.z;
  }
  return noise3(p) * 0.65 + noise3(p * 2.07 + vec3(13.4, -7.2, 5.1)) * 0.35;
}

float smin(float a, float b, float k) {
  float h = max(k - abs(a - b), 0.0) / max(k, 1e-4);
  return min(a, b) - h * h * k * 0.25;
}

vec4 shadeFogAtNormal(vec3 n, float limbSoft) {
  float zLvl = clamp(u_zoom * 0.52, 0.8, 7.6);
  float zBase = floor(zLvl);
  float zFrac = fract(zLvl);
  float freqA = 3.6 * pow(2.0, zBase);
  vec3 drift = vec3(u_time * 0.014, u_time * 0.009, -u_time * 0.011);
  float mist = u_useNoiseTex > 0.5
    ? mix(fbm2(n * (freqA * 0.55) + drift), fbm2(n * (freqA * 1.1) + drift * 1.3), zFrac)
    : mix(fbm2(n * freqA + drift), fbm2(n * (freqA * 2.0) + drift * 1.3), zFrac);

  float cityBlend = smoothstep(5.5, 9.5, u_zoom);
  float globeFloorKm = 310.0 * pow(2.0, clamp(1.8 - u_zoom, -10.5, 0.7));
  float smoothK = mix(115.0, 0.42, smoothstep(2.0, 9.8, u_zoom));
  float featherKm = mix(240.0, 0.46, smoothstep(2.0, 10.2, u_zoom));

  float minSd = 20000.0;
  if (u_hasAnyLit > 0.5) {
    if (u_useSdfTex > 0.5) {
      float u = atan(n.x, n.z) / TWO_PI + 0.5;
      float v = asin(clamp(n.y, -1.0, 1.0)) / PI + 0.5;
      vec2 sdf = texture(u_sdfTex, vec2(u, v)).rg;
      float dGlobal = sdf.r * sdf.r * 4096.0;
      float dClose = sdf.g * 256.0;
      float bakedDistKm = sdf.g < 0.96 ? dClose : dGlobal;
      minSd = bakedDistKm - max(0.78, globeFloorKm);
    } else if (u_litCount > 0) {
      for (int i = 0; i < ${MAX_FOG_LIT_PLACES}; i++) {
        if (i >= u_litCount) break;
        float chord = length(n - u_litCenters[i]);
        // 城市视口 (<80km) 弦长与大圆弧长误差 < 0.002%，免去每像素 asin()
        float distKm = u_zoom >= 8.5
          ? (6371.0088 * chord)
          : (12742.0176 * asin(min(1.0, 0.5 * chord)));
        float rEff = max(u_litRadiiKm[i], globeFloorKm);
        float sd = distKm - rEff;
        minSd = (i == 0) ? sd : smin(minSd, sd, smoothK);
      }
    }
  }

  float sdWarped = minSd + (mist - 0.5) * featherKm * mix(0.55, 0.34, cityBlend);
  float fogMask = u_hasAnyLit > 0.5 ? smoothstep(-featherKm * 0.15, featherKm, sdWarped) : 1.0;

  float frontier = u_hasAnyLit > 0.5
    ? exp(-pow((sdWarped - featherKm * 0.12) / max(featherKm * 0.32, 0.06), 2.0)) * mix(0.55, 1.0, cityBlend)
    : 0.0;

  vec3 lightMistA = vec3(0.84, 0.85, 0.88);
  vec3 lightMistB = vec3(0.92, 0.90, 0.86);
  vec3 darkMistA = vec3(0.08, 0.14, 0.26);
  vec3 darkMistB = vec3(0.16, 0.24, 0.38);
  vec3 veilCol = u_isDark > 0.5
    ? mix(darkMistA, darkMistB, mist)
    : mix(lightMistA, lightMistB, mist);

  vec3 frontierCol = u_isDark > 0.5 ? vec3(1.0, 0.85, 0.52) : vec3(0.84, 0.62, 0.30);

  float baseAlpha = u_isDark > 0.5
    ? mix(0.42, 0.34, cityBlend)
    : mix(0.38, 0.30, cityBlend);
  float veilAlpha = fogMask * baseAlpha * (0.78 + 0.34 * mist);
  float edgeAlpha = frontier * (u_isDark > 0.5 ? 0.22 : 0.18);

  float totalAlpha = clamp((veilAlpha + edgeAlpha) * limbSoft, 0.0, u_isDark > 0.5 ? 0.48 : 0.44);
  if (totalAlpha <= 0.004) discard;

  vec3 finalCol = mix(veilCol, frontierCol, clamp(edgeAlpha / max(totalAlpha, 1e-4), 0.0, 0.72));
  return vec4(finalCol, totalAlpha);
}
`;

const SHARED_FOG_UNIFORMS_GLSL = `
uniform int u_litCount;
uniform vec3 u_litCenters[${MAX_FOG_LIT_PLACES}];
uniform float u_litRadiiKm[${MAX_FOG_LIT_PLACES}];
uniform sampler2D u_sdfTex;
uniform sampler2D u_cloudTex;
uniform float u_useSdfTex;
uniform float u_useNoiseTex;
uniform float u_hasAnyLit;
uniform float u_zoom;
uniform float u_time;
uniform float u_isDark;
uniform float u_limbMask;
`;

export const FOG_FRAGMENT_SHADER = `#version 300 es
precision highp float;

in vec3 v_spherePos;
in float v_clipVis;

${SHARED_FOG_UNIFORMS_GLSL}

out vec4 fragColor;

${SHARED_FOG_EVAL_GLSL}

void main() {
  if (v_clipVis < -0.002) discard;
  vec3 n = normalize(v_spherePos);
  float limbSoft = u_limbMask > 0.5 ? smoothstep(-0.002, 0.008, v_clipVis) : 1.0;
  fragColor = shadeFogAtNormal(n, limbSoft);
}
`;

export const FOG_GLOBE_RAY_FS = `#version 300 es
precision highp float;

in vec2 v_ndc;

uniform mat4 u_inv_projection_matrix;
uniform vec3 u_camPos;
uniform vec4 u_projection_clipping_plane;
${SHARED_FOG_UNIFORMS_GLSL}

out vec4 fragColor;

const float FOG_SHELL_R = 1.0009;

${SHARED_FOG_EVAL_GLSL}

void main() {
  vec4 midW = u_inv_projection_matrix * vec4(v_ndc, 0.0, 1.0);
  if (abs(midW.w) < 1e-6) discard;
  vec3 rayDir = normalize(midW.xyz / midW.w - u_camPos);

  float tClosest = -dot(u_camPos, rayDir);
  if (tClosest <= 0.0) discard;
  vec3 closestPt = u_camPos + rayDir * tClosest;
  float b2 = dot(closestPt, closestPt);
  float r2 = FOG_SHELL_R * FOG_SHELL_R;
  if (b2 >= r2) discard;

  float tHit = tClosest - sqrt(max(0.0, r2 - b2));
  if (tHit <= 0.0) discard;
  vec3 hitPos = u_camPos + rayDir * tHit;
  vec3 n = normalize(hitPos);

  float hasClip = step(1e-6, dot(u_projection_clipping_plane.xyz, u_projection_clipping_plane.xyz));
  float clipVis = hasClip > 0.5
    ? (dot(hitPos, u_projection_clipping_plane.xyz) + u_projection_clipping_plane.w)
    : dot(n, -rayDir);
  if (clipVis < -0.002) discard;

  float limbSoft = smoothstep(-0.002, 0.008, clipVis);
  fragColor = shadeFogAtNormal(n, limbSoft);
}
`;

function buildProgram(gl, vsSrc, fsSrc) {
  const compile = (type, src) => {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const msg = gl.getShaderInfoLog(sh) || "fog shader compile error";
      gl.deleteShader(sh);
      throw new Error(msg);
    }
    return sh;
  };
  const vs = compile(gl.VERTEX_SHADER, vsSrc);
  const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
  const prog = gl.createProgram();
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    const msg = gl.getProgramInfoLog(prog) || "fog program link error";
    gl.deleteProgram(prog);
    throw new Error(msg);
  }
  return prog;
}

function collectSharedUniforms(gl, prog) {
  return {
    u_litCount: gl.getUniformLocation(prog, "u_litCount"),
    u_litCenters: gl.getUniformLocation(prog, "u_litCenters"),
    u_litRadiiKm: gl.getUniformLocation(prog, "u_litRadiiKm"),
    u_sdfTex: gl.getUniformLocation(prog, "u_sdfTex"),
    u_cloudTex: gl.getUniformLocation(prog, "u_cloudTex"),
    u_useSdfTex: gl.getUniformLocation(prog, "u_useSdfTex"),
    u_useNoiseTex: gl.getUniformLocation(prog, "u_useNoiseTex"),
    u_hasAnyLit: gl.getUniformLocation(prog, "u_hasAnyLit"),
    u_zoom: gl.getUniformLocation(prog, "u_zoom"),
    u_time: gl.getUniformLocation(prog, "u_time"),
    u_isDark: gl.getUniformLocation(prog, "u_isDark"),
    u_limbMask: gl.getUniformLocation(prog, "u_limbMask"),
  };
}

function computeLitFingerprint(payload) {
  const list = Array.isArray(payload.litItems) ? payload.litItems : [];
  let acc = `${list.length}|`;
  for (let i = 0; i < list.length; i += 1) {
    const it = list[i];
    acc += `${it.lat.toFixed(4)},${it.lng.toFixed(4)},${it.radiusKm.toFixed(2)};`;
  }
  return acc;
}

export function createFogOfWarCustomLayer(
  id = "mc-fog-of-war-gl",
  { latBands = 24, lonBands = 48, isMobile = false } = {}
) {
  const meshLat = Math.max(16, Math.round(Number(latBands) || 24));
  const meshLon = Math.max(32, Math.round(Number(lonBands) || 48));
  const pulseIntervalMs = isMobile ? 220 : 90;
  let mapRef = null;
  let glRef = null;
  let lifecycleAc = null;
  let globeRayProg = null;
  let globeProg = null;
  let flatProg = null;
  let quadVbo = null;
  let quadIbo = null;
  let sphereVbo = null;
  let sphereIbo = null;
  let sphereIndexCount = 0;
  let flatVbo = null;
  let flatIbo = null;
  let flatIndexCount = 0;
  let globeRayLocs = null;
  let globeLocs = null;
  let flatLocs = null;
  let sdfTex = null;
  let cloudTex = null;
  let hasTexSupport = false;
  let sdfDirty = true;
  let sdfBakeCount = 0;
  let lastLitFp = "";
  let lastFogStateFp = "";
  let ready = false;

  let visible = false;
  let isDarkMap = false;
  let liteMode = false;
  let litCount = 0;
  let litItems = [];
  let litCenters = new Float32Array(MAX_FOG_LIT_PLACES * 3);
  let litRadiiKm = new Float32Array(MAX_FOG_LIT_PLACES);
  const culledCenters = new Float32Array(MAX_FOG_LIT_PLACES * 3);
  const culledRadiiKm = new Float32Array(MAX_FOG_LIT_PLACES);
  const sdfPixelsBuf = new Uint8Array(FOG_SDF_WIDTH * FOG_SDF_HEIGHT * 4);
  const invMatBuf = new Float32Array(16);
  const camPosBuf = new Float32Array(3);
  const startEpoch = typeof performance !== "undefined" ? performance.now() : Date.now();

  let analyticalGlobeDraws = 0;
  let fallbackGlobeDraws = 0;
  let flatDraws = 0;
  let sdfTexLookupsDraws = 0;

  const prefersReducedMotion = () => {
    try {
      return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    } catch (_) {
      return false;
    }
  };

  let isMoving = false;
  let paused = false;
  let idlePulseTimer = null;

  const clearIdlePulse = () => {
    if (idlePulseTimer !== null) {
      clearTimeout(idlePulseTimer);
      idlePulseTimer = null;
    }
  };
  const onMoveStart = () => {
    isMoving = true;
    clearIdlePulse();
  };
  const onMoveEnd = () => {
    isMoving = false;
  };
  const scheduleIdlePulse = () => {
    if (idlePulseTimer !== null || paused || !mapRef || !ready || !visible || liteMode || isMoving || prefersReducedMotion()) return;
    if (typeof document !== "undefined" && document.hidden) return;
    if (typeof mapRef.areTilesLoaded === "function" && !mapRef.areTilesLoaded()) return;
    idlePulseTimer = setTimeout(() => {
      idlePulseTimer = null;
      if (paused || !mapRef || !ready || !visible || liteMode || isMoving || prefersReducedMotion()) return;
      if (typeof document !== "undefined" && document.hidden) return;
      if (typeof mapRef.areTilesLoaded === "function" && !mapRef.areTilesLoaded()) return;
      mapRef.triggerRepaint?.();
    }, pulseIntervalMs);
    idlePulseTimer?.unref?.();
  };

  const uploadSdfTextureIfDirty = (gl) => {
    if (!hasTexSupport || !sdfTex || !sdfDirty) return;
    bakeSphericalFogSdfTexture(litItems.length ? litItems : litCenters, litRadiiKm, litItems.length || litCount, {
      width: FOG_SDF_WIDTH,
      height: FOG_SDF_HEIGHT,
      outData: sdfPixelsBuf,
    });
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, sdfTex);
    if (typeof gl.pixelStorei === "function" && gl.UNPACK_FLIP_Y_WEBGL !== undefined) {
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    }
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, FOG_SDF_WIDTH, FOG_SDF_HEIGHT, 0, gl.RGBA, gl.UNSIGNED_BYTE, sdfPixelsBuf);
    sdfDirty = false;
    sdfBakeCount += 1;
  };

  const countLiveHandles = () =>
    [quadVbo, quadIbo, sphereVbo, sphereIbo, flatVbo, flatIbo, sdfTex, cloudTex, globeRayProg, globeProg, flatProg].filter(Boolean).length;

  const releaseGlResources = (gl) => {
    for (const b of [quadVbo, quadIbo, sphereVbo, sphereIbo, flatVbo, flatIbo]) {
      if (b && gl?.deleteBuffer) { try { gl.deleteBuffer(b); } catch (_) {} }
    }
    for (const t of [sdfTex, cloudTex]) {
      if (t && typeof gl?.deleteTexture === "function") { try { gl.deleteTexture(t); } catch (_) {} }
    }
    for (const p of [globeRayProg, globeProg, flatProg]) {
      if (p && gl?.deleteProgram) { try { gl.deleteProgram(p); } catch (_) {} }
    }
    quadVbo = quadIbo = sphereVbo = sphereIbo = flatVbo = flatIbo = null;
    sdfTex = cloudTex = null;
    globeRayProg = globeProg = flatProg = null;
    globeRayLocs = globeLocs = flatLocs = null;
  };

  const layer = {
    id,
    type: "custom",
    renderingMode: "2d",

    isReady() {
      return ready;
    },

    getStats() {
      return {
        ready,
        visible,
        litCount,
        hasTexSupport,
        sdfBakeCount,
        analyticalGlobeDraws,
        fallbackGlobeDraws,
        flatDraws,
        sdfTexLookupsDraws,
        liveGlHandles: countLiveHandles(),
        disposed: !ready && glRef === null && countLiveHandles() === 0,
      };
    },

    pause() {
      paused = true;
      clearIdlePulse();
    },

    resume() {
      paused = false;
      if (ready && visible && !liteMode) mapRef?.triggerRepaint?.();
    },

    updateFog(state, { isDarkMap: dark = undefined, liteMode: lite = undefined } = {}) {
      const payload = buildFogUniformPayload(state);
      const nextDark = dark !== undefined ? Boolean(dark) : isDarkMap;
      const nextLite = lite !== undefined ? Boolean(lite) : liteMode;
      const litFp = computeLitFingerprint(payload);
      const stateFp = `${payload.visible ? 1 : 0}|${nextDark ? 1 : 0}|${nextLite ? 1 : 0}|${litFp}`;
      if (stateFp === lastFogStateFp) {
        return payload;
      }
      lastFogStateFp = stateFp;
      visible = payload.visible;
      isDarkMap = nextDark;
      liteMode = nextLite;
      if (litFp !== lastLitFp) {
        lastLitFp = litFp;
        litCount = payload.litCount;
        litCenters = payload.centers;
        litRadiiKm = payload.radiiKm;
        litItems = payload.litItems;
        sdfDirty = true;
      }
      if (!visible || liteMode) clearIdlePulse();
      mapRef?.triggerRepaint?.();
      return payload;
    },

    onAdd(map, gl) {
      if (glRef || mapRef) layer.onRemove(mapRef, glRef);
      mapRef = map;
      glRef = gl;
      lifecycleAc = typeof AbortController === "function" ? new AbortController() : null;
      map?.on?.("movestart", onMoveStart);
      map?.on?.("moveend", onMoveEnd);
      const canvasEl = map?.getCanvas?.();
      if (canvasEl && typeof canvasEl.addEventListener === "function") {
        const opts = lifecycleAc ? { signal: lifecycleAc.signal } : undefined;
        canvasEl.addEventListener("webglcontextlost", () => { clearIdlePulse(); ready = false; }, opts);
      }
      try {
        globeProg = buildProgram(gl, FOG_GLOBE_VS, FOG_FRAGMENT_SHADER);
        flatProg = buildProgram(gl, FOG_FLAT_VS, FOG_FRAGMENT_SHADER);

        const sphere = buildSphereMeshBuffers(meshLat, meshLon);
        sphereIndexCount = sphere.indexCount;
        sphereVbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, sphereVbo);
        gl.bufferData(gl.ARRAY_BUFFER, sphere.positions, gl.STATIC_DRAW);
        sphereIbo = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, sphereIbo);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, sphere.indices, gl.STATIC_DRAW);

        const quad = buildFlatQuadGridBuffers(8);
        flatIndexCount = quad.indexCount;
        flatVbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, flatVbo);
        gl.bufferData(gl.ARRAY_BUFFER, quad.uvs, gl.STATIC_DRAW);
        flatIbo = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, flatIbo);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, quad.indices, gl.STATIC_DRAW);

        globeLocs = {
          a_spherePos: gl.getAttribLocation(globeProg, "a_spherePos"),
          u_projection_matrix: gl.getUniformLocation(globeProg, "u_projection_matrix"),
          u_projection_clipping_plane: gl.getUniformLocation(globeProg, "u_projection_clipping_plane"),
          ...collectSharedUniforms(gl, globeProg),
        };
        flatLocs = {
          a_uv: gl.getAttribLocation(flatProg, "a_uv"),
          u_flat_matrix: gl.getUniformLocation(flatProg, "u_flat_matrix"),
          u_mercBounds: gl.getUniformLocation(flatProg, "u_mercBounds"),
          ...collectSharedUniforms(gl, flatProg),
        };

        // 2-三角解析球体程序（真实浏览器主路径：仅 4 顶点 6 索引，0% 背面过绘）
        try {
          globeRayProg = buildProgram(gl, FOG_GLOBE_RAY_VS, FOG_GLOBE_RAY_FS);
          quadVbo = gl.createBuffer();
          gl.bindBuffer(gl.ARRAY_BUFFER, quadVbo);
          gl.bufferData(gl.ARRAY_BUFFER, FULLSCREEN_QUAD_NDC, gl.STATIC_DRAW);
          quadIbo = gl.createBuffer();
          gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, quadIbo);
          gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, FULLSCREEN_QUAD_INDICES, gl.STATIC_DRAW);
          globeRayLocs = {
            a_ndc: gl.getAttribLocation(globeRayProg, "a_ndc"),
            u_inv_projection_matrix: gl.getUniformLocation(globeRayProg, "u_inv_projection_matrix"),
            u_camPos: gl.getUniformLocation(globeRayProg, "u_camPos"),
            u_projection_clipping_plane: gl.getUniformLocation(globeRayProg, "u_projection_clipping_plane"),
            ...collectSharedUniforms(gl, globeRayProg),
          };
        } catch (_) {
          for (const b of [quadVbo, quadIbo]) { if (b && gl?.deleteBuffer) { try { gl.deleteBuffer(b); } catch (__) {} } }
          if (globeRayProg && gl?.deleteProgram) { try { gl.deleteProgram(globeRayProg); } catch (__) {} }
          globeRayProg = null;
          quadVbo = quadIbo = null;
        }

        // 预烘焙 SDF 距离场纹理 + 无缝平铺云纹纹理（若 WebGL 上下文支持纹理 API）
        hasTexSupport =
          typeof gl.createTexture === "function" &&
          typeof gl.bindTexture === "function" &&
          typeof gl.texImage2D === "function" &&
          typeof gl.texParameteri === "function" &&
          typeof gl.activeTexture === "function" &&
          gl.TEXTURE_2D !== undefined &&
          gl.TEXTURE0 !== undefined &&
          gl.TEXTURE1 !== undefined;

        if (hasTexSupport) {
          sdfTex = gl.createTexture();
          gl.activeTexture(gl.TEXTURE0);
          gl.bindTexture(gl.TEXTURE_2D, sdfTex);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
          sdfDirty = true;
          // 256×256 分形云纹噪声纹理延后至首次可见绘制时惰性烘焙，避免默认关闭迷雾时阻塞首屏 TTI
          cloudTex = null;
        }

        ready = true;
      } catch (_) {
        releaseGlResources(gl);
        ready = false;
      }
    },

    onRemove(_map, gl) {
      clearIdlePulse();
      lifecycleAc?.abort?.();
      lifecycleAc = null;
      mapRef?.off?.("movestart", onMoveStart);
      mapRef?.off?.("moveend", onMoveEnd);
      ready = false;
      releaseGlResources(gl || glRef);
      hasTexSupport = false;
      lastLitFp = "";
      lastFogStateFp = "";
      litItems = [];
      litCount = 0;
      sdfDirty = true;
      glRef = null;
      mapRef = null;
    },

    dispose(glOverride = null) {
      layer.onRemove(mapRef, glOverride || glRef);
    },

    render(gl, args) {
      if (!ready || !visible || !globeProg || !flatProg) return;
      const proj = args?.defaultProjectionData;
      if (!proj?.mainMatrix) return;

      const z = Number(mapRef?.getZoom?.() ?? 2);
      const transition = Number(proj.projectionTransition ?? 0);
      const useGlobe = transition > 0.35;
      const useSdfTex = hasTexSupport && z < 8.5;

      const now = typeof performance !== "undefined" ? performance.now() : Date.now();
      const shouldAnimate = !liteMode && !prefersReducedMotion() && (typeof document === "undefined" || !document.hidden);
      const elapsedSec = shouldAnimate ? (now - startEpoch) * 0.001 : 0;

      if (hasTexSupport) {
        if (!cloudTex) {
          const cloud = bakeSeamlessCloudNoiseTexture(FOG_CLOUD_SIZE);
          cloudTex = gl.createTexture();
          gl.activeTexture(gl.TEXTURE1);
          gl.bindTexture(gl.TEXTURE_2D, cloudTex);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
          gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
          if (typeof gl.pixelStorei === "function" && gl.UNPACK_FLIP_Y_WEBGL !== undefined) {
            gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
          }
          gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, cloud.width, cloud.height, 0, gl.RGBA, gl.UNSIGNED_BYTE, cloud.data);
        }
        if (useSdfTex) uploadSdfTextureIfDirty(gl);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, sdfTex);
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_2D, cloudTex);
      }

      if (typeof gl.bindVertexArray === "function") gl.bindVertexArray(null);
      gl.enable(gl.BLEND);
      gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.DEPTH_TEST);

      const uploadShared = (locs, limbMask, localCount, localCenters, localRadii) => {
        if (locs.u_hasAnyLit) gl.uniform1f(locs.u_hasAnyLit, litCount > 0 ? 1.0 : 0.0);
        if (locs.u_useSdfTex) gl.uniform1f(locs.u_useSdfTex, useSdfTex ? 1.0 : 0.0);
        if (locs.u_useNoiseTex) gl.uniform1f(locs.u_useNoiseTex, hasTexSupport ? 1.0 : 0.0);
        if (hasTexSupport) {
          if (locs.u_sdfTex) gl.uniform1i(locs.u_sdfTex, 0);
          if (locs.u_cloudTex) gl.uniform1i(locs.u_cloudTex, 1);
        }
        if (locs.u_litCount) gl.uniform1i(locs.u_litCount, useSdfTex ? 0 : localCount);
        if (!useSdfTex && localCount > 0) {
          if (locs.u_litCenters) gl.uniform3fv(locs.u_litCenters, localCenters);
          if (locs.u_litRadiiKm) gl.uniform1fv(locs.u_litRadiiKm, localRadii);
        }
        if (locs.u_zoom) gl.uniform1f(locs.u_zoom, z);
        if (locs.u_time) gl.uniform1f(locs.u_time, elapsedSec);
        if (locs.u_isDark) gl.uniform1f(locs.u_isDark, isDarkMap ? 1.0 : 0.0);
        if (locs.u_limbMask) gl.uniform1f(locs.u_limbMask, limbMask);
        if (useSdfTex) sdfTexLookupsDraws += 1;
      };

      if (useGlobe) {
        const invMat = globeRayProg && quadVbo && quadIbo ? invertMat4(proj.mainMatrix, invMatBuf) : null;
        if (invMat) {
          const camPos = extractCameraPosFromInvMat4(invMat, proj.clippingPlane, camPosBuf);
          gl.disable(gl.CULL_FACE);
          gl.useProgram(globeRayProg);
          if (globeRayLocs.u_inv_projection_matrix) gl.uniformMatrix4fv(globeRayLocs.u_inv_projection_matrix, false, invMat);
          if (globeRayLocs.u_camPos) gl.uniform3f(globeRayLocs.u_camPos, camPos[0], camPos[1], camPos[2]);
          if (globeRayLocs.u_projection_clipping_plane && proj.clippingPlane) {
            gl.uniform4fv(globeRayLocs.u_projection_clipping_plane, proj.clippingPlane);
          }
          uploadShared(globeRayLocs, 1.0, litCount, litCenters, litRadiiKm);
          gl.bindBuffer(gl.ARRAY_BUFFER, quadVbo);
          gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, quadIbo);
          if (globeRayLocs.a_ndc >= 0) {
            gl.enableVertexAttribArray(globeRayLocs.a_ndc);
            gl.vertexAttribPointer(globeRayLocs.a_ndc, 2, gl.FLOAT, false, 0, 0);
          }
          gl.drawElements(gl.TRIANGLES, 6, gl.UNSIGNED_SHORT, 0);
          if (globeRayLocs.a_ndc >= 0) gl.disableVertexAttribArray(globeRayLocs.a_ndc);
          analyticalGlobeDraws += 1;
        } else {
          gl.useProgram(globeProg);
          if (globeLocs.u_projection_matrix) gl.uniformMatrix4fv(globeLocs.u_projection_matrix, false, proj.mainMatrix);
          if (globeLocs.u_projection_clipping_plane && proj.clippingPlane) {
            gl.uniform4fv(globeLocs.u_projection_clipping_plane, proj.clippingPlane);
          }
          uploadShared(globeLocs, 1.0, litCount, litCenters, litRadiiKm);
          gl.bindBuffer(gl.ARRAY_BUFFER, sphereVbo);
          gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, sphereIbo);
          if (globeLocs.a_spherePos >= 0) {
            gl.enableVertexAttribArray(globeLocs.a_spherePos);
            gl.vertexAttribPointer(globeLocs.a_spherePos, 3, gl.FLOAT, false, 0, 0);
          }
          if (typeof gl.cullFace === "function" && gl.FRONT !== undefined && gl.BACK !== undefined) {
            gl.enable(gl.CULL_FACE);
            gl.cullFace(gl.FRONT);
            gl.drawElements(gl.TRIANGLES, sphereIndexCount, gl.UNSIGNED_SHORT, 0);
            gl.cullFace(gl.BACK);
            gl.disable(gl.CULL_FACE);
          } else {
            gl.disable(gl.CULL_FACE);
            gl.drawElements(gl.TRIANGLES, sphereIndexCount, gl.UNSIGNED_SHORT, 0);
          }
          if (globeLocs.a_spherePos >= 0) gl.disableVertexAttribArray(globeLocs.a_spherePos);
          fallbackGlobeDraws += 1;
        }
      } else {
        gl.disable(gl.CULL_FACE);
        const flatMat = transition > 0.001 && proj.fallbackMatrix ? proj.fallbackMatrix : proj.mainMatrix;
        let x0 = 0, y0 = 0, x1 = 1, y1 = 1;
        let rawBounds = null;
        const b = mapRef?.getBounds?.();
        if (b && typeof b.getWest === "function") {
          rawBounds = { west: b.getWest(), east: b.getEast(), south: b.getSouth(), north: b.getNorth() };
          const nw = lngLatToMercator01(rawBounds.west, rawBounds.north);
          const se = lngLatToMercator01(rawBounds.east, rawBounds.south);
          const padX = Math.max(0.002, (se[0] - nw[0]) * 0.75);
          const padY = Math.max(0.002, (se[1] - nw[1]) * 0.75);
          if (se[0] >= nw[0]) {
            x0 = clamp(nw[0] - padX, 0, 1);
            x1 = clamp(se[0] + padX, 0, 1);
          }
          y0 = clamp(nw[1] - padY, 0, 1);
          y1 = clamp(se[1] + padY, 0, 1);
        }
        let localCount = litCount;
        let localCenters = litCenters;
        let localRadii = litRadiiKm;
        if (!useSdfTex && rawBounds && litItems.length > 0) {
          const culled = cullLitPlacesToBounds(litItems, rawBounds, {
            padKm: z >= 12 ? 6.0 : 28.0,
            outCenters: culledCenters,
            outRadii: culledRadiiKm,
          });
          localCount = culled.count;
          localCenters = culled.centers;
          localRadii = culled.radiiKm;
        }
        gl.useProgram(flatProg);
        if (flatLocs.u_flat_matrix) gl.uniformMatrix4fv(flatLocs.u_flat_matrix, false, flatMat);
        if (flatLocs.u_mercBounds) gl.uniform4f(flatLocs.u_mercBounds, x0, y0, x1, y1);
        uploadShared(flatLocs, 0.0, localCount, localCenters, localRadii);
        gl.bindBuffer(gl.ARRAY_BUFFER, flatVbo);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, flatIbo);
        if (flatLocs.a_uv >= 0) {
          gl.enableVertexAttribArray(flatLocs.a_uv);
          gl.vertexAttribPointer(flatLocs.a_uv, 2, gl.FLOAT, false, 0, 0);
        }
        gl.drawElements(gl.TRIANGLES, flatIndexCount, gl.UNSIGNED_SHORT, 0);
        if (flatLocs.a_uv >= 0) gl.disableVertexAttribArray(flatLocs.a_uv);
        flatDraws += 1;
      }

      if (hasTexSupport) gl.activeTexture(gl.TEXTURE0);
      if (shouldAnimate && !isMoving) {
        scheduleIdlePulse();
      }
    },
  };
  return layer;
}

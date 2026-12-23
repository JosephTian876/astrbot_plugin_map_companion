/**
 * 陪伴地图 · 城市 3D 建筑大气天光与五态和谐光照预设 (map-lighting-presets.js)
 * ----------------------------------------------------------------------------
 * 核心解耦律：
 * - 浅色矢量底图 (`vector3d` / `classic`) 绝不被乘入暗冷蓝 `light.color` (#8fb3e8)，
 *   否则 MapLibre GL `fill_extrusion` 顶点着色器会把暖砂岩建筑乘成战舰冷灰蓝，与暖纸地面剧烈割裂！
 * - 浅色矢量底图统一使用 4 套温润同频预设：
 *     1) warm_daylight        — 暖阳白昼 (#fff8eb)
 *     2) golden_hour          — 黄金时刻 (#ffe3b8 @ polar 64°)
 *     3) cozy_rain            — 阵雨/阴天柔光 (#f5f1ea)
 *     4) warm_parchment_night — 暖灯柔夜 (#f4e6d0，书房微缩暖灯模型感)
 * - 深邃冷光 (#d4e2f7) 严格限定在深色 `night` 图层或暗色主题 (`night`/`starlight_blueprint`/`walnut`)。
 * - 全程 0 新增 WebGL Pass、0 额外瓦片请求、atmosphere-blend 保持 0（由定制瑞利大气层接管）。
 */

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const lerp = (a, b, t) => a + (b - a) * clamp(t, 0, 1);

function mixHex(hexA, hexB, t) {
  const k = clamp(t, 0, 1);
  const parse = (h) => {
    const c = String(h || "#000000").replace(/^#/, "");
    return [parseInt(c.slice(0, 2), 16) || 0, parseInt(c.slice(2, 4), 16) || 0, parseInt(c.slice(4, 6), 16) || 0];
  };
  const [r1, g1, b1] = parse(hexA);
  const [r2, g2, b2] = parse(hexB);
  const r = Math.round(lerp(r1, r2, k));
  const g = Math.round(lerp(g1, g2, k));
  const b = Math.round(lerp(b1, b2, k));
  return `#${((1 << 24) + (r << 16) + (g << 8) + b).toString(16).slice(1)}`;
}

const DARK_THEMES = new Set([
  "starlight_blueprint",
  "night",
  "midnight_ink",
  "walnut",
  "walnut_study",
  "dark",
]);

const COZY_PRECIP_RE = /(rain|drizzle|shower|storm|thunder|snow|sleet|fog|mist|overcast|haze|雨|雪|雾|阴)/i;

export function isDarkMapAppearance(layerMode = "vector3d", theme = "muji_paper") {
  const mode = String(layerMode || "").trim().toLowerCase();
  const th = String(theme || "").trim().toLowerCase();
  return mode === "night" || DARK_THEMES.has(th);
}

export function isCozyWeatherCondition(weatherCode = "") {
  const s = String(weatherCode || "").trim();
  return Boolean(s && COZY_PRECIP_RE.test(s));
}

/**
 * 为城市视角 (`z >= 7`) 解析和谐的 `sky` + `light` 预设。
 * 返回 `{ phase, phaseLabel, atmospherePreset, sky, light }`。
 */
export function resolveCityAtmospherePreset({
  effAlt = 42,
  azDeg = 215,
  realDayNight = true,
  layerMode = "vector3d",
  theme = "muji_paper",
  weatherCode = "",
} = {}) {
  const mode = String(layerMode || "vector3d").trim().toLowerCase();
  const darkMap = isDarkMapAppearance(mode, theme);
  const lightVector = (mode === "vector3d" || mode === "classic") && !darkMap;
  const cozyPrecip = isCozyWeatherCondition(weatherCode);
  const az = Math.round(realDayNight ? azDeg : 215);

  const phase = effAlt < -12 ? "night" : effAlt <= 8 ? "twilight" : "day";

  // 5. 深色夜景底图 / 深色主题：午夜蓝图 + 暖金冠顶
  if (darkMap) {
    return {
      phase: effAlt <= 8 ? (effAlt < -12 ? "night" : "twilight") : "night",
      phaseLabel: realDayNight ? "午夜蓝图" : "常亮清晰",
      atmospherePreset: "midnight_blueprint",
      sky: {
        "sky-color": "#071020",
        "horizon-color": "#182b4a",
        "fog-color": "#101d34",
        "sky-horizon-blend": 0.50,
        "horizon-fog-blend": 0.24,
        "fog-ground-blend": 0.42,
        "atmosphere-blend": 0,
      },
      light: {
        anchor: "map",
        color: "#d4e2f7",
        intensity: 0.44,
        position: [1.3, 210, 50],
      },
    };
  }

  // 1-4. 浅色矢量底图 (vector3d / classic)：绝对禁用冷蓝乘法光，4 套暖建筑同频预设
  if (lightVector) {
    // 4. 暖灯柔夜（凌晨 / 深夜，保留高红通道与柔和台灯琥珀感，绝不压成冷灰蓝！）
    if (effAlt < -4) {
      return {
        phase: effAlt < -12 ? "night" : "twilight",
        phaseLabel: realDayNight ? (cozyPrecip ? "暖灯雨夜" : "暖灯柔夜") : "常亮清晰",
        atmospherePreset: "warm_parchment_night",
        sky: {
          "sky-color": "#4a5c78",
          "horizon-color": "#d5cfc3",
          "fog-color": "#ded8cb",
          "sky-horizon-blend": 0.48,
          "horizon-fog-blend": 0.26,
          "fog-ground-blend": cozyPrecip ? 0.42 : 0.36,
          "atmosphere-blend": 0,
        },
        light: {
          anchor: "map",
          color: "#f4e6d0",
          intensity: 0.38,
          position: [1.3, 210, 52],
        },
      };
    }

    // 3. 阵雨 / 阴天柔光（非深夜的雨雪雾阴天气）
    if (cozyPrecip) {
      return {
        phase,
        phaseLabel: realDayNight ? "雨雾柔光" : "常亮清晰",
        atmospherePreset: "cozy_rain",
        sky: {
          "sky-color": "#b8c6d1",
          "horizon-color": "#e2e0da",
          "fog-color": "#e4e1da",
          "sky-horizon-blend": 0.46,
          "horizon-fog-blend": 0.32,
          "fog-ground-blend": 0.46,
          "atmosphere-blend": 0,
        },
        light: {
          anchor: "map",
          color: "#f5f1ea",
          intensity: 0.34,
          position: [1.25, Math.round(realDayNight ? azDeg : 200), 42],
        },
      };
    }

    // 2. 黄金时刻（晨昏 -4° <= alt <= 12°，极角 64° 拉出长斜阳雕塑感）
    if (effAlt <= 12) {
      return {
        phase: effAlt <= 8 ? "twilight" : "day",
        phaseLabel: realDayNight ? "黄金时刻" : "常亮清晰",
        atmospherePreset: "golden_hour",
        sky: {
          "sky-color": "#8ea4c4",
          "horizon-color": "#f3c89c",
          "fog-color": "#ebd7c2",
          "sky-horizon-blend": 0.46,
          "horizon-fog-blend": 0.28,
          "fog-ground-blend": 0.40,
          "atmosphere-blend": 0,
        },
        light: {
          anchor: "map",
          color: "#ffe3b8",
          intensity: 0.54,
          position: [1.45, az, 64],
        },
      };
    }

    // 1. 暖阳白昼 (alt > 12° 且晴/多云)
    const polarDay = clamp(Math.round(90 - Math.max(24, effAlt)), 36, 56);
    return {
      phase: "day",
      phaseLabel: realDayNight ? "暖阳白昼" : "常亮清晰",
      atmospherePreset: "warm_daylight",
      sky: {
        "sky-color": "#b9d4ea",
        "horizon-color": "#f2ece0",
        "fog-color": "#ece5d8",
        "sky-horizon-blend": 0.44,
        "horizon-fog-blend": 0.24,
        "fog-ground-blend": 0.32,
        "atmosphere-blend": 0,
      },
      light: {
        anchor: "map",
        color: "#fff8eb",
        intensity: 0.46,
        position: [1.35, az, polarDay],
      },
    };
  }

  // 卫星 / Sentinel-2 等影像底图：保留清晰真实光影，不压黑 3D 叠加建筑
  let skyColor = "#06152e", horizonColor = "#3d85d6", fogColor = "#122a4e";
  let lightColor = "#fff6e8", lightIntensity = 0.38;
  let polarDeg = clamp(Math.round(90 - Math.max(16, effAlt)), 28, 66);
  let phaseLabel = "白昼日光";
  let atmospherePreset = "satellite_day";

  if (effAlt < -12) {
    phaseLabel = "深邃夜幕";
    atmospherePreset = "satellite_night";
    skyColor = "#040b18"; horizonColor = "#244d8a"; fogColor = "#0b1a34";
    lightColor = "#d4e2f7"; lightIntensity = 0.36; polarDeg = 54;
  } else if (effAlt <= 8) {
    phaseLabel = "晨昏暮光";
    atmospherePreset = "satellite_twilight";
    const t = clamp((effAlt + 12) / 20, 0, 1);
    skyColor = mixHex("#061024", "#102854", t);
    horizonColor = t < 0.5 ? mixHex("#2c68b8", "#d68c5c", t * 2) : mixHex("#d68c5c", "#589ad8", (t - 0.5) * 2);
    fogColor = mixHex("#0f1e3a", "#4e5672", t);
    lightColor = mixHex("#c8d6ee", "#ffe0b2", t);
    lightIntensity = Number(lerp(0.36, 0.48, t).toFixed(2));
    polarDeg = Math.round(lerp(66, 52, t));
  } else {
    const t = clamp((effAlt - 8) / 48, 0, 1);
    skyColor = mixHex("#0d2a5c", "#081c40", t);
    horizonColor = mixHex("#4f91d4", "#3d7cc4", t);
    fogColor = mixHex("#1b3a66", "#142c4f", t);
    lightColor = "#fff6e8";
    lightIntensity = Number(lerp(0.36, 0.44, t).toFixed(2));
  }

  return {
    phase,
    phaseLabel: realDayNight ? phaseLabel : "常亮清晰",
    atmospherePreset,
    sky: {
      "sky-color": skyColor,
      "horizon-color": horizonColor,
      "fog-color": fogColor,
      "sky-horizon-blend": phase === "night" ? 0.50 : 0.42,
      "horizon-fog-blend": 0.18,
      "fog-ground-blend": 0.08,
      "atmosphere-blend": 0,
    },
    light: {
      anchor: "map",
      color: lightColor,
      intensity: lightIntensity,
      position: [1.3, az, polarDeg],
    },
  };
}

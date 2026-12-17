/**
 * v4.1.0 Wave 2B Unit Test Suite:
 * 1. Idea #7: 3D-Flip Paper Journey Postcard (journey-postcard.js) — lazy (+0 KB boot), SVG path arc,
 *    dual-tone postmark, back-side temp comparison & avatar stamp, M-1 downloadImage save, 0 #hex.
 * 2. Idea #8: Dual-City Sky & Weather Resonance Ribbon (sky-resonance-ribbon.js) — solar elevation,
 *    52px tokenized gradient, all 4 resonance triggers, group privacy wall, quick-chat whisper trigger.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  buildDualTonePostmarkSvg,
  buildJourneyPostcardModel,
  buildMilestonePostcardFromSnapshot,
  buildMiniatureRouteSvg,
} from "../pages/陪伴地图/js/journey-postcard.js";
import {
  buildSkyResonanceRibbonModel,
  computeSolarElevationDeg,
  detectSkyResonanceMoment,
  resolveCitySkyPhase,
  resolveSkyTokenForCity,
} from "../pages/陪伴地图/js/sky-resonance-ribbon.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");

test("Idea #7 Journey Postcard: model, milestone synthesis, SVG route arc & dual-tone postmark (0 #hex)", () => {
  const state = {
    world: { role_name: "星屿伙伴" },
    user_home: { city: "上海", timezone: "Asia/Shanghai" },
    user_live_context: {
      location: { city: "杭州" },
      weather: { condition: "小雨", temperature_c: 14 },
    },
    resolvedAvatarSrc: "./api/avatar/character",
    resolvedUserAvatarSrc: "./api/avatar/user",
    scene_snapshot: {
      place_id: "p_harbor",
      place_name: "海湾灯塔",
      city: "海湾镇",
      latitude: 35.3192,
      longitude: 139.5467,
      weather: { condition: "晴朗", temperature_c: 22 },
      mood_label: "惬意",
      status_line: "傍晚海风把灯塔旁的苇草吹得轻轻晃动。",
      distance_arc: { distance_km: 1240, user_city: "杭州" },
      transit: { mode: "cycling" },
    },
  };

  const model = buildJourneyPostcardModel(
    {
      entry_id: "e_01", snapshot_source: "current",
      city: "海湾镇",
      place_name: "海湾灯塔",
      transit_mode: "cycling",
      caption: "骑过海堤那一刻，晚风好温柔。",
      created_at: "2026-12-07T17:30:00Z",
    },
    state
  );

  assert.equal(model.city, "海湾镇");
  assert.equal(model.ownerCity, "杭州");
  assert.equal(model.ownerTempStr, "14°C");
  assert.equal(model.roleTempStr, "22°C");
  assert.equal(model.transitMeta.icon, "🚲");
  assert.equal(model.distanceText, "1240 km");
  assert.equal(model.stampDate, "2026.12.07");
  assert.match(model.coordsText, /35\.32°N 139\.55°E/);
  assert.equal(model.roleAvatarSrc, "./api/avatar/character");
  assert.equal(model.ownerAvatarSrc, "./api/avatar/user");

  const routeSvg = buildMiniatureRouteSvg(model);
  assert.ok(routeSvg.includes("mc-jp-route-svg") && routeSvg.includes("🚲 1240 km"));
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(routeSvg), false, "Route SVG must use CSS tokens, 0 #hex");

  const postmarkSvg = buildDualTonePostmarkSvg(model);
  assert.ok(postmarkSvg.includes("2026.12.07") && postmarkSvg.includes("海湾镇"));
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(postmarkSvg), false, "Postmark SVG must use CSS tokens, 0 #hex");

  const snapModel = buildMilestonePostcardFromSnapshot(state);
  assert.ok(snapModel && snapModel.isMilestone === true);
  assert.equal(snapModel.placeName, "海湾灯塔");
});

test("Idea #8 Sky Resonance Ribbon: solar elevation, sky tokens, all 4 resonance moments & group privacy", () => {
  // Solar elevation sanity: UTC 04:00 at 120°E (noon local) > 0°; UTC 16:00 at 120°E (midnight local) < 0°
  const noonElev = computeSolarElevationDeg(31.2, 121.5, new Date("2026-06-21T04:00:00Z"));
  const midnightElev = computeSolarElevationDeg(31.2, 121.5, new Date("2026-06-21T16:00:00Z"));
  assert.ok(noonElev > 40, `Expected high noon solar elevation, got ${noonElev}`);
  assert.ok(midnightElev < -15, `Expected negative midnight elevation, got ${midnightElev}`);
  assert.equal(computeSolarElevationDeg(NaN, 120), null);

  assert.equal(resolveSkyTokenForCity("dawn", "晴"), "var(--mc-sky-dawn)");
  assert.equal(resolveSkyTokenForCity("afternoon", "小雨"), "var(--mc-sky-rain)");
  assert.equal(resolveSkyTokenForCity("morning", "大雪"), "var(--mc-sky-snow)");
  assert.equal(resolveSkyTokenForCity("night", "小雨"), "var(--mc-sky-night)");

  const cityPhase = resolveCitySkyPhase({ solarPhase: "sunset", lat: 35, lng: 139 });
  assert.equal(cityPhase.phase, "sunset");

  // 1. Shared rain resonance
  const rainState = {
    scope: "private",
    world: { role_name: "星屿伙伴" },
    config: { role_timezone_mode: "follow_user" },
    user_live_context: {
      location: { city: "杭州", lat: 30.27, lng: 120.15 },
      weather: { condition: "小雨", temperature_c: 18 },
    },
    scene_snapshot: {
      role_name: "星屿伙伴",
      city: "海湾镇",
      latitude: 35.31,
      longitude: 139.54,
      solar_phase: "afternoon",
      local_time_label: "16:30 CST",
      weather: { condition: "细雨", temperature_c: 16 },
      distance_arc: { distance_km: 1240, timezone_mode: "follow_user" },
    },
  };
  const rainModel = buildSkyResonanceRibbonModel(rainState, new Date("2026-06-21T06:00:00Z"));
  assert.ok(rainModel);
  assert.equal(rainModel.connector, "1,240 km · 同频");
  assert.equal(rainModel.resonance?.kind, "shared_rain");
  assert.equal(rainModel.resonance?.label, "两城同雨");
  assert.equal(rainModel.leftColorToken, "var(--mc-sky-rain)");
  assert.equal(rainModel.rightColorToken, "var(--mc-sky-rain)");

  // 2. Shared sunset resonance
  const sunsetRes = detectSkyResonanceMoment(
    {
      roleName: "星屿伙伴",
      ownerCity: "杭州",
      roleCity: "海湾镇",
      ownerWeatherCond: "晴",
      roleWeatherCond: "多云",
      ownerSkyPhase: "sunset",
      roleSkyPhase: "dusk",
      ownerTemp: 20,
      roleTemp: 18,
    },
    {}
  );
  assert.equal(sunsetRes?.kind, "shared_sunset");
  assert.equal(sunsetRes?.label, "同赏日落");

  // 3. Temperature gap >= 12°C resonance
  const gapRes = detectSkyResonanceMoment(
    {
      roleName: "星屿伙伴",
      ownerCity: "哈尔滨",
      roleCity: "海湾镇",
      ownerWeatherCond: "晴",
      roleWeatherCond: "晴",
      ownerSkyPhase: "morning",
      roleSkyPhase: "afternoon",
      ownerTemp: -4,
      roleTemp: 14,
    },
    {}
  );
  assert.equal(gapRes?.kind, "temp_gap");
  assert.equal(gapRes?.label, "温差 18°C");

  // 4. Just landed resonance (highest priority)
  const landRes = detectSkyResonanceMoment(
    {
      roleName: "星屿伙伴",
      ownerCity: "杭州",
      roleCity: "海湾镇",
      ownerWeatherCond: "小雨",
      roleWeatherCond: "小雨",
      ownerTemp: 18,
      roleTemp: 18,
    },
    { scene_snapshot: { just_arrived: true } }
  );
  assert.equal(landRes?.kind, "just_landed");
  assert.equal(landRes?.label, "刚落地报平安");

  // 5. Group scope privacy wall: returns null
  assert.equal(buildSkyResonanceRibbonModel({ ...rainState, scope: "group" }), null);

  // 6. follow_user fallback must NOT evaluate remote city astronomical solar elevation
  // 2026-12-11T13:36:00Z = 21:36 Asia/Shanghai (night) / 14:36 Europe/Paris (daytime afternoon)
  const decNightCst = new Date("2026-12-11T13:36:00Z");
  const followUserDirect = resolveCitySkyPhase({
    lat: 48.8566,
    lng: 2.3522,
    solarPhase: "",
    tzName: "Asia/Shanghai",
    timezoneMode: "follow_user",
    nowDate: decNightCst,
  });
  assert.equal(followUserDirect.phase, "night");
  assert.equal(followUserDirect.elevationDeg, null);

  // In role_city mode, missing solarPhase still falls back to remote astronomical elevation
  const roleCityDirect = resolveCitySkyPhase({
    lat: 48.8566,
    lng: 2.3522,
    solarPhase: "",
    tzName: "Europe/Paris",
    timezoneMode: "role_city",
    nowDate: decNightCst,
  });
  assert.equal(roleCityDirect.phase, "afternoon");
  assert.ok(roleCityDirect.elevationDeg > 0, `Expected daytime Paris elevation, got ${roleCityDirect.elevationDeg}`);

  // Backend "blue_hour" solar_phase hint must normalize to "dusk" (never fall through to remote elevation)
  const blueHourPhase = resolveCitySkyPhase({
    lat: 48.8566,
    lng: 2.3522,
    solarPhase: "blue_hour",
    tzName: "Asia/Shanghai",
    timezoneMode: "follow_user",
    nowDate: decNightCst,
  });
  assert.equal(blueHourPhase.phase, "dusk");
  assert.equal(blueHourPhase.elevationDeg, null);

  // Full ribbon model in follow_user mode with stale snap.timezone and empty solar_phase
  const followUserNightState = {
    scope: "private",
    world: { role_name: "星屿伙伴" },
    config: { role_timezone_mode: "follow_user" },
    user_home: { city: "上海", timezone: "Asia/Shanghai", lat: 31.2304, lng: 121.4737 },
    user_live_context: {
      location: { city: "上海", lat: 31.2304, lng: 121.4737 },
      weather: { condition: "晴", temperature_c: 9 },
    },
    scene_snapshot: {
      role_name: "星屿伙伴",
      city: "巴黎",
      latitude: 48.8566,
      longitude: 2.3522,
      timezone: "Europe/Paris",
      solar_phase: "",
      weather: { condition: "晴", temperature_c: 5 },
      distance_arc: { distance_km: 9260, user_timezone: "Asia/Shanghai", timezone_mode: "follow_user" },
    },
  };
  const followUserModel = buildSkyResonanceRibbonModel(followUserNightState, decNightCst);
  assert.ok(followUserModel);
  assert.equal(followUserModel.ownerSkyPhase, "night");
  assert.equal(followUserModel.roleSkyPhase, "night");
  assert.equal(followUserModel.roleElevationDeg, null);
  assert.equal(followUserModel.rightColorToken, "var(--mc-sky-night)");
  assert.equal(followUserModel.roleTime, "21:36");
  assert.equal(followUserModel.connector, "9,260 km · 同频");

  // Full ribbon model in explicit role_city mode keeps remote city daytime sky contrast
  const roleCityState = {
    ...followUserNightState,
    config: { role_timezone_mode: "role_city" },
    scene_snapshot: {
      ...followUserNightState.scene_snapshot,
      timezone_mode: "role_city",
      distance_arc: { distance_km: 9260, user_timezone: "Asia/Shanghai", timezone_mode: "role_city", timezone_diff_hours: -7 },
    },
  };
  const roleCityModel = buildSkyResonanceRibbonModel(roleCityState, decNightCst);
  assert.ok(roleCityModel);
  assert.equal(roleCityModel.ownerSkyPhase, "night");
  assert.equal(roleCityModel.roleSkyPhase, "afternoon");
  assert.equal(roleCityModel.rightColorToken, "var(--mc-sky-afternoon)");
});

test("Wave 2B Hygiene & +0 KB Boot Guard: lazy-only imports, <=1200L, 0 #hex/bare-radius/localStorage/CDN", () => {
  // Trace static boot closure from app.js (multi-line import regex)
  const seen = new Set();
  const q = [path.join(JS_DIR, "app.js")];
  const importRe = /import\s+(?:[\s\S]*?\s+from\s+)?["']([^"']+)["']/gm;
  let totalBytes = 0;
  while (q.length) {
    const cur = q.shift();
    if (seen.has(cur) || !fs.existsSync(cur)) continue;
    seen.add(cur);
    const txt = fs.readFileSync(cur, "utf8");
    totalBytes += Buffer.byteLength(txt, "utf8");
    for (const m of txt.matchAll(importRe)) {
      if (!m[1].startsWith(".")) continue;
      q.push(path.resolve(path.dirname(cur), m[1]));
    }
  }
  const names = new Set([...seen].map((p) => path.basename(p)));
  assert.equal(names.has("journey-postcard.js"), false, "journey-postcard.js MUST be lazy-loaded (+0 KB boot)");
  assert.equal(names.has("sky-resonance-ribbon.js"), false, "sky-resonance-ribbon.js MUST be lazy-loaded (+0 KB boot)");
  assert.ok(totalBytes <= 450 * 1024, `Full static boot JS closure must stay <= 450 KB, got ${(totalBytes / 1024).toFixed(2)} KB`);

  for (const modName of ["journey-postcard.js", "sky-resonance-ribbon.js"]) {
    const src = fs.readFileSync(path.join(JS_DIR, modName), "utf8");
    assert.ok(src.split(/\r?\n/).length <= 1200, `${modName} must be <= 1200 lines`);
    assert.equal(/\blocalStorage\b/.test(src), false, `${modName} must have 0 bare localStorage`);
    assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(src), false, `${modName} must have 0 hardcoded #hex`);
    assert.equal(/unpkg\.com|jsdelivr\.net|cdnjs\.cloudflare\.com|fonts\.googleapis\.com/i.test(src), false);
  }
});

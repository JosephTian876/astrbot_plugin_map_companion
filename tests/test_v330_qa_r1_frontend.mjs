/**
 * Regression tests for v3.3.0 QA R1 frontend fixes:
 * 1. 「昨夜梦境」 card strictly gated on bedroom-containing spaces (hidden in Café Central) + mood pill ellipsis CSS.
 * 2. Topbar responsive flex/ellipsis prevents distance pill & 回到小屋 overlap at 1100–1280px.
 * 3. Globe telemetry bar offset clears MapLibre attribution.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_ROOT = path.join(ROOT, "pages", "陪伴地图");
const STYLES_ROOT = path.join(PAGE_ROOT, "styles");

test("QA R1 #4: 昨夜梦境 card hidden in Café Central (no bedroom) & mood pill has ellipsis CSS", async () => {
  const ecoMod = await import("../pages/陪伴地图/js/ecosystem-bridge.js");
  const dreamState = {
    scope: "private",
    activeView: "indoor",
    inspectedRoomId: null,
    scene_snapshot: {
      last_dream: {
        title: "雨夜书店的暖灯",
        summary: "梦到在暖灯下翻看旧地图集。",
        mood: "带着一点点怀旧又很安心的微暖情绪",
        date: "2026-12-04",
      },
    },
  };

  const cafeSpace = {
    space_id: "indoor:city_central_cafe",
    rooms: [
      { room_id: "window_seats", kind: "dining", name: "靠窗雅座区" },
      { room_id: "coffee_counter", kind: "kitchen", name: "吧台与甜点柜" },
      { room_id: "quiet_corner", kind: "living", name: "读报静谧角" },
    ],
  };
  const homeSpace = {
    space_id: "indoor:city_apartment",
    rooms: [
      { room_id: "piano_room", kind: "study", name: "琴房" },
      { room_id: "bedroom", kind: "bedroom", name: "卧室" },
    ],
  };

  assert.equal(ecoMod.shouldShowLastDreamCard(dreamState, { activeSpace: cafeSpace }), false, "Must NEVER show in Café Central");
  assert.equal(ecoMod.shouldShowLastDreamCard(dreamState, { activeSpace: null }), false, "Must NEVER show without active space");
  assert.equal(ecoMod.shouldShowLastDreamCard(dreamState, { activeSpace: homeSpace }), true, "Shows in home space with bedroom");
  assert.equal(
    ecoMod.shouldShowLastDreamCard({ ...dreamState, inspectedRoomId: "piano_room" }, { activeSpace: homeSpace }),
    false,
    "Hidden when specifically inspecting non-bedroom room"
  );

  const studioCss = fs.readFileSync(path.join(STYLES_ROOT, "world-studio.css"), "utf8");
  const moodRule = studioCss.match(/\.mc-dream-mood\s*\{([^}]*)\}/);
  assert.ok(moodRule, ".mc-dream-mood CSS rule must exist");
  assert.match(moodRule[1], /max-width\s*:/);
  assert.match(moodRule[1], /text-overflow\s*:\s*ellipsis/);
  assert.match(moodRule[1], /overflow\s*:\s*hidden/);
  assert.match(moodRule[1], /white-space\s*:\s*nowrap/);
});

test("QA R1 #6 & #8: Embedded topbar ellipsis/flex & Globe telemetry offset", () => {
  const layoutCss = fs.readFileSync(path.join(STYLES_ROOT, "layout.css"), "utf8");
  const distRule = layoutCss.match(/\.mc-distance-pill\s*\{([^}]*)\}/);
  assert.ok(distRule, ".mc-distance-pill rule must exist");
  assert.match(distRule[1], /overflow\s*:\s*hidden/);
  assert.match(layoutCss, /@media\s*\(max-width:\s*1320px\)[\s\S]*?\.mc-distance-pill\s*\{[^}]*flex:\s*0\s+1\s+auto/);

  const mapViewsCss = fs.readFileSync(path.join(STYLES_ROOT, "map-views.css"), "utf8");
  const hudRule = mapViewsCss.match(/\.mc-ge-right-hud\s*\{([^}]*)\}/);
  assert.ok(hudRule, ".mc-ge-right-hud rule must exist");
  assert.match(hudRule[1], /bottom\s*:\s*var\(--mc-hud-inset\)/, "Globe right HUD must align cleanly to unified --mc-hud-inset baseline (floating attribution removed)");
  assert.match(hudRule[1], /right\s*:\s*var\(--mc-hud-inset\)/, "Globe right HUD must flush-align right edge to --mc-hud-inset");
});

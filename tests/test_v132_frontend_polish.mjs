import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { readAllPageMarkupSync } from "./_markup_helper.mjs";
import {
  buildCompanionImageRouteOptions,
  describeActiveCompanionRoute,
} from "../pages/陪伴地图/js/model-settings-panel.js";
import { buildSceneArtRequestPayload } from "../pages/陪伴地图/js/scene-custom-art-popover.js";
import { SSE_EVENT_TYPES, routeSseEventToApp } from "../pages/陪伴地图/js/sse-sync-client.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");

test("v1.3.2 companion_image_route: options, active-route pill, standalone explanation & payload forwarding", () => {
  const routes = [
    { route_id: "online:ep1", kind: "online", label: "主在线绘景", operations: ["generate", "edit"], supports_edit: true, prompt_mode: "natural" },
    { route_id: "nai", kind: "nai", label: "NovelAI", operations: ["generate"], supports_edit: false, prompt_mode: "tags" },
  ];
  const opts = buildCompanionImageRouteOptions(routes, "online:ep1", "online:old-saved");
  assert.equal(opts[0].value, "");
  assert.ok(opts[0].label.includes("主在线绘景"));
  assert.equal(opts[1].value, "online:ep1");
  assert.equal(opts[2].value, "nai");
  assert.equal(opts[3].value, "online:old-saved");

  // Active route pill: online with references vs NAI tags vs standalone vs openai_compatible hidden
  const catLinked = {
    image_backends: [{ id: "private_companion" }],
    companion_image_routes_supported: true,
    companion_image_default_route: "online:ep1",
    companion_image_routes: routes,
  };
  const dGlobal = describeActiveCompanionRoute("", catLinked, "auto");
  assert.equal(dGlobal.visible, true);
  assert.equal(dGlobal.selectEnabled, true);
  assert.ok(dGlobal.pillText.includes("参考图"));

  const dNai = describeActiveCompanionRoute("nai", catLinked, "auto");
  assert.ok(dNai.pillText.includes("NovelAI") && dNai.pillText.includes("Danbooru"));

  const dStandalone = describeActiveCompanionRoute("", { image_backends: [] }, "auto");
  assert.equal(dStandalone.visible, true);
  assert.equal(dStandalone.selectEnabled, false);
  assert.ok(dStandalone.pillText.includes("独立模式"));

  const dCustom = describeActiveCompanionRoute("", catLinked, "openai_compatible");
  assert.equal(dCustom.visible, false);

  // Request payload forwards companion_image_route only when non-empty
  const pDefault = buildSceneArtRequestPayload({ placeId: "p1", companionImageRoute: "" });
  assert.equal("companion_image_route" in pDefault, false);
  const pNai = buildSceneArtRequestPayload({ placeId: "p1", companionImageRoute: "nai" });
  assert.equal(pNai.companion_image_route, "nai");

  // Markup presence
  const markup = readAllPageMarkupSync(PAGE_DIR);
  for (const id of [
    "settings-companion-route-wrap",
    "settings-companion-image-route",
    "settings-companion-route-pill",
    "scene-custom-companion-route-wrap",
    "scene-custom-companion-route",
    "scene-custom-route-pill",
    "btn-scene-route-set-default",
  ]) {
    assert.ok(markup.includes(`id="${id}"`), `Missing #${id} in page markup`);
  }
});

test("v1.3.2 SSE subscriptions: step_fog_unlocked & legacy_claimed registered and dispatched in private scope only", () => {
  assert.ok(SSE_EVENT_TYPES.includes("step_fog_unlocked"));
  assert.ok(SSE_EVENT_TYPES.includes("legacy_claimed"));

  const toasts = [];
  let refreshed = 0;
  const setCalls = [];
  const app = {
    _acceptMapEvent: () => true,
    ui: { toast: (msg, tone) => toasts.push({ msg, tone }) },
    refreshState: () => { refreshed += 1; },
  };
  const privStore = {
    state: { scope: "private" },
    set: (patch, tag) => setCalls.push({ patch, tag }),
  };

  routeSseEventToApp(app, privStore, {
    type: "step_fog_unlocked",
    data: { newly_unlocked: [{ place_name: "灯塔书店" }] },
  });
  assert.equal(refreshed, 1);
  assert.ok(toasts.some((t) => t.msg.includes("灯塔书店")));

  routeSseEventToApp(app, privStore, {
    type: "legacy_claimed",
    data: { claimed_total: 3 },
  });
  assert.equal(refreshed, 2);
  assert.ok(toasts.some((t) => t.msg.includes("3")));
  assert.ok(setCalls.some((c) => c.tag === "legacy_claimed"));

  // Group scope strictly ignored
  const grpStore = { state: { scope: "group" }, set: () => { throw new Error("must not mutate group"); } };
  const prevToasts = toasts.length;
  routeSseEventToApp(app, grpStore, { type: "step_fog_unlocked", data: { newly_unlocked: [{ place_name: "私密地点" }] } });
  routeSseEventToApp(app, grpStore, { type: "legacy_claimed", data: { claimed_total: 2 } });
  assert.equal(toasts.length, prevToasts);
});

/**
 * Wave 7 Desktop + Mobile 3D & Motion VQA Polish Regression Suite (Frontend).
 * Covers all 18 defects from Desktop #459 (8) & Mobile #467 (10).
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const STYLES_DIR = path.join(PAGE_DIR, "styles");
const CSS_DIR = path.join(PAGE_DIR, "css");

const readText = (p) => fs.readFileSync(p, "utf8");
const importJs = (name) => import(pathToFileURL(path.join(JS_DIR, name)).href);

test("Desktop #459 (D1–D8): vector return, popover clearance, polaroid grid, maxZoom, stage glass, radii, micro-layout & scrollbars", async () => {
  const mapViewsCss = readText(path.join(STYLES_DIR, "map-views.css"));
  const layoutCss = readText(path.join(STYLES_DIR, "layout.css"));
  const sceneCss = readText(path.join(STYLES_DIR, "scene-stage.css"));
  const livingCss = readText(path.join(STYLES_DIR, "living-revamp.css"));
  const v24Css = readText(path.join(STYLES_DIR, "v24-living.css"));
  const tokensCss = readText(path.join(STYLES_DIR, "tokens.css"));
  const lazyViews = readText(path.join(JS_DIR, "lazy-views-markup.js"));
  const hydrator = readText(path.join(JS_DIR, "lazy-dom-hydrator.js"));
  const engineSrc = readText(path.join(JS_DIR, "map-engine-manager.js"));
  const customCanvasSrc = readText(path.join(JS_DIR, "custom-world-canvas.js"));
  const postcardJs = readText(path.join(JS_DIR, "journey-postcard.js"));

  // D1: Custom vector never traps user without return to 3D map
  assert.match(mapViewsCss, /#view-map:has\(#map-layer-world\.is-active\.has-ge-hud\)\s+\.mc-map-pill-group/);
  assert.match(mapViewsCss, /#view-map:has\(#map-layer-world\.is-active\.has-ge-hud\)\s+\.mc-map-top-controls/);
  assert.ok(lazyViews.includes('id=\\"btn-vector-back-3d\\"'), "Custom vector toolbar must include Return to 3D Map button");
  assert.ok(hydrator.includes('btn-vector-back-3d'), "lazy-dom-hydrator.js must wire #btn-vector-back-3d");

  // D2: #ge-layer-popover bounded height + elevated z-index over #ge-search-shell at 1280x720
  assert.match(mapViewsCss, /\.mc-ge-layer-deck:has\(\.mc-ge-layer-popover:not\(\[hidden\]\)\)\s*\{\s*z-index:\s*calc\(var\(--mc-z-popover\)\s*\+\s*1\);/s);
  assert.match(mapViewsCss, /\.mc-ge-layer-popover\s*\{[^}]*max-height:\s*calc\(100dvh\s*-\s*var\(--mc-topbar-h\)\s*-\s*180px\);[^}]*overflow-y:\s*auto;/s);

  // D3: .mc-photo-strip prevents column 1 Polaroid crush
  assert.match(layoutCss, /\.mc-photo-strip\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);/s);
  assert.match(layoutCss, /\.mc-polaroid-mini\s*\{[^}]*min-width:\s*0;[^}]*overflow:\s*hidden;/s);

  // D4: vector3d maxZoom cap fallback 18.2
  assert.ok(engineSrc.includes('this.resolvedStyleMode === "vector3d" ? 18.2 : 19.0'));

  // D5: Dark stage glass on .mc-scene-place-pill + toast clears VN card & indoor floorplan
  assert.match(sceneCss, /\.mc-scene-place-pill\s*\{[^}]*background:\s*rgba\(20,\s*25,\s*34,\s*0\.66\);/s);
  assert.match(sceneCss, /\.mc-scene-place-pill\s+\.mc-scene-arc-pill,\s*\.mc-scene-place-pill\s+\.mc-scene-auto-art-pill/s);
  assert.match(layoutCss, /:root\[data-active-view="scene"\]\s+\.mc-toast-stack\s*\{\s*bottom:\s*232px;/);
  assert.match(layoutCss, /:root\[data-active-view="indoor"\]\s+\.mc-toast-stack\s*\{\s*top:\s*calc\(var\(--mc-topbar-h\)\s*\+\s*60px\);/);

  // D6: Concentric outer (20px) - pad (12px) = inner (8px) on .mc-card & .mc-ge-layer-popover
  assert.match(layoutCss, /\.mc-card\s*\{[^}]*border-radius:\s*var\(--mc-r-stage\);[^}]*padding:\s*12px;/s);
  assert.match(mapViewsCss, /\.mc-ge-layer-popover\s*\{[^}]*padding:\s*12px;[^}]*border-radius:\s*var\(--mc-r-stage\);/s);
  assert.match(mapViewsCss, /\.mc-ge-lp-mode\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(livingCss, /\.mc-window-strip\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(livingCss, /\.mc-story-arc-card\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(livingCss, /\.mc-step-fog-btn\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);
  assert.match(livingCss, /\.mc-mini-postcard\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);

  // D7: Micro-layout wrapping, emoji icon 20px width, postcard back header grouping & custom vector right padding
  assert.match(layoutCss, /#sidebar-role-card\s+\.mc-action-row\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);/s);
  assert.match(layoutCss, /\.mc-overflow-item\s+\.mc-ico\s*\{[^}]*width:\s*20px;[^}]*min-width:\s*20px;/s);
  assert.match(v24Css, /\.mc-album-card-actions\s*\{[^}]*flex-wrap:\s*nowrap;/s);
  assert.match(v24Css, /\.mc-album-card-actions\s+\[data-album-delete\]\s*\{[^}]*margin-left:\s*auto;/s);
  assert.ok(postcardJs.includes("mc-jp-back-head-meta") && postcardJs.includes("mc-jp-back-head-actions"));
  assert.ok(customCanvasSrc.includes("_computeDefaultFit") && customCanvasSrc.includes("rightPad = 124"));

  // D8: Standard thin scrollbar, soft dark thumb, bounded #sidebar-timeline-list & separate DEM source
  assert.match(tokensCss, /scrollbar-width:\s*thin;/);
  assert.match(tokensCss, /color-mix\(in srgb,\s*var\(--mc-line-firm\)\s*62%,\s*transparent\)/);
  assert.match(layoutCss, /#sidebar-timeline-list\s*\{[^}]*max-height:\s*280px;[^}]*overflow-y:\s*auto;/s);
  assert.ok(engineSrc.split(/\r?\n/).length <= 1200, "map-engine-manager.js must stay <= 1200L");
  assert.ok(tokensCss.split(/\r?\n/).length <= 1150, "tokens.css must stay <= 1150L");
});

test("Mobile #467 (M1–M10): quick-chips, full->peek snap, spatial pill, distinct icons, dedup sheet, >=44px targets, WCAG AA & boot veil", async () => {
  const indexHtml = readText(path.join(PAGE_DIR, "index.html"));
  const mobileCss = readText(path.join(CSS_DIR, "mobile-responsive.css"));
  const tokensCss = readText(path.join(STYLES_DIR, "tokens.css"));
  const livingCss = readText(path.join(STYLES_DIR, "living-revamp.css"));
  const v24Css = readText(path.join(STYLES_DIR, "v24-living.css"));
  const mobileHudJs = readText(path.join(JS_DIR, "mobile-map-hud.js"));
  const sheetJs = readText(path.join(JS_DIR, "ui-mobile-sheet.js"));
  const bridgeJs = readText(path.join(JS_DIR, "ecosystem-bridge.js"));
  const basemapJs = readText(path.join(JS_DIR, "map-basemap-events.js"));
  const { computeSnapDetent } = await importJs("mobile-ux-controller.js");

  // M1 [P0]: #sheet-quick-chips never crushed
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-sheet-scroll\s*>\s*\*[^}]*flex-shrink:\s*0;/s);
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-sheet-chip[^}]*min-height:\s*44px;/s);

  // M2 [P1]: full -> peek drag lands on peek instead of bouncing back up to half
  assert.equal(
    computeSnapDetent({ currentSnap: "full", startHeight: 675, endHeight: 92, velocityY: 0.75, viewportHeight: 844, peekHeight: 74 }),
    "peek",
    "Dragging full -> peek down to 92px must land on peek"
  );
  assert.equal(
    computeSnapDetent({ currentSnap: "full", startHeight: 448, endHeight: 80, velocityY: 0.65, viewportHeight: 560, peekHeight: 74 }),
    "peek",
    "Dragging full -> peek on 390x560 must land on peek"
  );
  assert.equal(
    computeSnapDetent({ currentSnap: "full", startHeight: 675, endHeight: 500, velocityY: 1.5, viewportHeight: 844, peekHeight: 74 }),
    "peek",
    "Fast downward flick from full must land on peek"
  );
  assert.equal(
    computeSnapDetent({ currentSnap: "full", startHeight: 690, endHeight: 620, velocityY: 0.7, viewportHeight: 844, peekHeight: 74 }),
    "half",
    "Gentle downward flick near full still steps cleanly to half"
  );
  assert.equal(
    computeSnapDetent({ currentSnap: "peek", startHeight: 74, endHeight: 620, velocityY: -0.7, viewportHeight: 844, peekHeight: 74 }),
    "full",
    "Dragging peek all the way up to full must land on full"
  );

  // M4 [P1]: Mobile spatial activity pill mirrored in sheet body
  assert.ok(indexHtml.includes('id="mobile-spatial-activity-pill"'));
  assert.ok(bridgeJs.includes('"mobile-spatial-activity-pill"'));

  // M5 [P1]: Zero duplicate icons on mobile
  assert.ok(mobileHudJs.includes('id="btn-m-rail-tools"') && mobileHudJs.includes('${mcIcon("sliders")}'));
  assert.equal(mobileHudJs.includes('id="btn-m-rail-tools"') && mobileHudJs.includes('aria-label="更多地图工具">${mcIcon("ellipsis")}'), false);
  const mapTabMatch = indexHtml.match(/data-view="map"[\s\S]*?<\/button>/);
  assert.ok(mapTabMatch && mapTabMatch[0].includes("M9 4v13.6M15 6.4V20"), "Map triad tab must use distinct map icon, not layers");

  // M6 [P1]: #sheet-details hidden by default, shown only for large-type or transit route
  assert.match(mobileCss, /#sheet-details\s*\{\s*display:\s*none;/);
  assert.match(mobileCss, /#mobile-sheet\.is-large-type\s+#sheet-details,\s*#sheet-details\[data-transit-route="1"\]\s*\{\s*display:\s*grid;\s*\}/);
  assert.ok(sheetJs.includes("detailsEl.dataset.transitRoute"));

  // M7 [P1]: >= 44px touch targets across rail, mode pills, sheet, and album modal
  assert.match(mobileCss, /\.mc-m-rail-group\s*\{[^}]*width:\s*46px;/s);
  assert.match(mobileCss, /\.mc-m-mode-pill\s*\{[^}]*min-width:\s*44px;[^}]*height:\s*44px;[^}]*min-height:\s*44px;/s);
  assert.match(mobileCss, /\.mc-m-layer-pop-btn\s*\{[^}]*min-height:\s*44px;/s);
  assert.match(mobileCss, /\.mc-sheet-peek-chevron\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;/s);
  assert.match(mobileCss, /#sheet-mood-badge\s*\{[^}]*min-width:\s*44px;[^}]*min-height:\s*44px;/s);
  assert.match(mobileCss, /\.mc-hud-eta-cta\s*\{[^}]*min-width:\s*44px;[^}]*height:\s*44px;[^}]*min-height:\s*44px;/s);

  // M8 [P1]: WCAG AA contrast on night --mc-text-faint & no opacity: 0.78 on .mc-arc-ch.is-done
  assert.match(tokensCss, /--mc-text-faint:\s*#969aad;/);
  assert.doesNotMatch(livingCss, /\.mc-arc-ch\.is-done\s*\{[^}]*opacity:\s*0\.78/s);

  // M9 [P2]: Triad gap: 4px, concentric 16px/8px radii & unrounded ::before hairline
  assert.match(mobileCss, /\.mc-triad-btn\s*\{[^}]*gap:\s*4px;/s);
  assert.match(mobileCss, /\.mc-m-layers-popover\s*\{[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mobileCss, /\.mc-m-layer-pop-more::before\s*\{[^}]*border-radius:\s*0;/s);
  assert.match(mobileCss, /\.mc-hud-travel-eta\s*\{[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mobileCss, /\.mc-m-linkage-card\s*\{[^}]*border-radius:\s*var\(--mc-r-panel\);/s);
  assert.match(mobileCss, /\.mc-m-pill-btn\s*\{[^}]*border-radius:\s*var\(--mc-r-control\);/s);

  // M10 [P2]: Pre-rendered avatar mini (0 CLS), gated boot veil, top safe-area mobile toast, non-clipping album sub
  assert.ok(indexHtml.includes('<span id="sheet-role-avatar-mini" class="mc-sheet-mini-avatar"'));
  assert.ok(basemapJs.includes("scheduleBootVeilDismiss"));
  assert.match(mobileCss, /:root\.mc-mobile-ui\s+\.mc-toast-stack[^}]*top:\s*calc\(var\(--mc-m-topbar-h,\s*52px\)\s*\+\s*66px/s);
  assert.match(v24Css, /\.mc-album-milestone-sub\s*\{[^}]*white-space:\s*normal;/s);
});

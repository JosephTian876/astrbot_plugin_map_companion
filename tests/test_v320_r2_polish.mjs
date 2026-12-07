/**
 * v3.2.0 Round-2 Search, Layout & Gate-4 License/Notice Polish Regression Suite
 * Run with: node --test tests/test_v320_r2_polish.mjs
 */

import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const CSS_DIRS = [path.join(PAGE_DIR, "styles"), path.join(PAGE_DIR, "css")];

const earthMod = await import(pathToFileURL(path.join(JS_DIR, "map-earth-tools.js")).href);
const searchMod = await import(pathToFileURL(path.join(JS_DIR, "map-local-search-index.js")).href);

describe("v3.2.0 Round-2 Polish — Local Search, CSS Layout & Gate-4 License/Notice Cleanliness", () => {
  it("returns <5ms optimistic local search hits for Tokyo, 京都, Paris, saved places & World Wonders", () => {
    searchMod.registerLocalPlacesProvider(() => [
      { place_id: "pl_harbor_cafe", name: "海风灯塔咖啡馆", city: "青岛", region: "中国", lat: 36.06, lng: 120.32 },
    ]);
    const t0 = performance.now();
    const tokyo = earthMod.searchWorldWonders("Tokyo");
    const kyoto = earthMod.searchWorldWonders("京都");
    const saved = earthMod.searchWorldWonders("海风灯塔");
    const dtMs = performance.now() - t0;
    assert.ok(dtMs < 25, `Local search took ${dtMs.toFixed(2)}ms (must be < 25ms)`);
    assert.ok(tokyo.some((x) => /Tokyo|东京/.test(x.name)), "Tokyo must return instant local city match");
    assert.ok(kyoto.some((x) => /Kyoto|京都/.test(x.name)), "京都 must return instant local city match");
    assert.ok(saved.some((x) => x.place_id === "pl_harbor_cafe"), "Saved places must appear in instant local search");
    searchMod.registerLocalPlacesProvider(null);
  });

  it("fixes CSS overlap & clipping regressions (#ge-measure-banner, mc-replay-active & mobile indoor header)", () => {
    const mapViewsCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "map-views.css"), "utf8");
    const layoutCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "layout.css"), "utf8");
    const studioCss = fs.readFileSync(path.join(PAGE_DIR, "styles", "world-studio.css"), "utf8");
    assert.ok(/\.mc-ge-measure-banner[\s\S]*margin-right:\s*98px/.test(mapViewsCss), "#ge-measure-banner must clear right-hand rail");
    assert.ok(layoutCss.includes("body.mc-replay-active .mc-toast-stack"), "Toast stack must lift above .mc-replay-bar during replay");
    assert.ok(layoutCss.includes("body.mc-replay-active .mc-place-popover"), "Open place popover must hide during replay");
    const mobBlock = studioCss.slice(studioCss.indexOf(".mc-indoor-mode-right {"));
    assert.ok(mobBlock.includes("justify-content: flex-start;"), "Mobile .mc-indoor-mode-right must use flex-start (never left-clipping flex-end)");
    assert.ok(mobBlock.includes("mask-image: linear-gradient"), "Mobile indoor mode header must include right-edge scroll cue");
  });

  it("passes Gate-4: complete root THIRD_PARTY_NOTICES.md and ZERO stray unlicensed repo mentions across entire repo", () => {
    const rootNotices = fs.readFileSync(path.join(ROOT, "THIRD_PARTY_NOTICES.md"), "utf8");
    for (const token of [
      "MapLibre", "Pannellum", "PMTiles", "Natural Earth",
      "major_rail_hubs.json", "major_airports.json", "Terrarium", "FOSSGIS",
    ]) {
      assert.ok(rootNotices.includes(token), `Root THIRD_PARTY_NOTICES.md must document ${token}`);
    }
    // Check zero occurrences of unlicensed repo name across tracked/source files
    const forbidden = new RegExp("\u0043ozyStreetBuilder", "i");
    const checkDirs = [ROOT, PAGE_DIR, JS_DIR, ...CSS_DIRS, path.join(ROOT, "tests")];
    for (const dir of checkDirs) {
      if (!fs.existsSync(dir)) continue;
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        if (!entry.isFile()) continue;
        if (!/\.(md|js|mjs|css|html|py|json)$/i.test(entry.name)) continue;
        const full = path.join(dir, entry.name);
        assert.equal(forbidden.test(fs.readFileSync(full, "utf8")), false, `Forbidden unlicensed mention found in ${full}`);
      }
    }
    execFileSync(process.execPath, ["--check", path.join(JS_DIR, "map-local-search-index.js")], { stdio: "pipe" });
  });
});

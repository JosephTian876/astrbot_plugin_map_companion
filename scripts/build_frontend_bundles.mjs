#!/usr/bin/env node
/**
 * Deterministic MIT esbuild static bundler for pages/陪伴地图/dist/.
 * - Produces ES2022 code-split ESM bundles (`splitting: true`, `format: "esm"`):
 *   1) `dist/boot.js`         — cold-start app shell, state store, UI panels & mobile UX
 *   2) `dist/chunks/engine-*` — 3D MapLibre globe engine (loaded on Tier 1/2 activation)
 *   3) `dist/chunks/lazy-*`   — non-boot studios, indoor/scene views & modals (loaded on demand)
 *   4) `dist/chunks/chunk-*`  — deterministic shared singleton runtime (store / apiClient / icons)
 *   5) `dist/app.css`         — W3C CSS `@layer reset, tokens, base, hud, themes, overrides;` bundle
 * - Leaves readable source modules in pages/陪伴地图/js/ and styles/ 100% untouched
 *   so Node unit tests import js/*.js directly with zero build step.
 * - Uses external dev-only MIT esbuild (E:/Tools/esbuild-pkg or ESBUILD_PATH); ZERO node_modules/ in repo.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const PAGE_DIR = path.join(REPO_ROOT, "pages", "陪伴地图");
const JS_DIR = path.join(PAGE_DIR, "js");
const DIST_DIR = path.join(PAGE_DIR, "dist");

function resolveEsbuildPath() {
  const candidates = [
    process.env.ESBUILD_PATH,
    "E:/Tools/esbuild-pkg/node_modules/esbuild/lib/main.js",
    path.join(REPO_ROOT, "node_modules", "esbuild", "lib", "main.js"),
  ].filter(Boolean);
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  throw new Error(
    `esbuild not found. Install MIT esbuild to E:/Tools/esbuild-pkg or set ESBUILD_PATH. Checked: ${candidates.join(", ")}`
  );
}

const esbuildMod = await import(pathToFileURL(resolveEsbuildPath()).href);
const esbuild = esbuildMod.default || esbuildMod;

const BOOT_INLINED = new Set([
  "photo-pin-hydrator.js",
  "mobile-ux-controller.js",
  "mobile-sheets-renderer.js",
  "mobile-map-hud.js",
  "map-synergy-hud.js",
  "sky-resonance-ribbon.js",
  "user-avatar-controller.js",
  "art-job-tracker.js",
  "linkage-diagnostics.js",
  "ecosystem-nav-helpers.js",
  "map-engine-manager.js",
  "webgl-recovery.js",
  "map-tile-transport.js",
  "map-earth-tools.js",
  "standalone-fullscreen.js",
]);

const LAZY_GROUP = new Set([
  "indoor-svg-renderer.js",
  "custom-world-canvas.js",
  "vn-scene-stage.js",
  "map-art-studio.js",
  "indoor-studio-controller.js",
  "model-settings-panel.js",
  "travel-album.js",
  "global-search.js",
  "offline-packs-ui.js",
  "scene-art-gallery.js",
  "memory-capsule-modal.js",
  "mood-popover.js",
  "scene-custom-art-popover.js",
  "world-studio-controller.js",
  "v241-cinema-bridge.js",
  "settings-media-controller.js",
  "world-welcome-card.js",
  "cocreate-studio.js",
  "indoor-actions.js",
  "travel-actions.js",
  "settings-persistence.js",
  "world-transfer.js",
  "place-records.js",
  "quick-chat-composer.js",
  "photo-lightbox-actions.js",
  "text-companion-panel.js",
  "journey-postcard.js",
]);

function resolveSourceFile(key) {
  if (key === "offline-packs-ui.js") return path.join(PAGE_DIR, "offline-packs-ui.js");
  return path.join(JS_DIR, key);
}

function buildGroupModuleSource(keys) {
  const lines = [];
  const entries = [];
  let idx = 0;
  for (const key of [...keys].sort()) {
    const abs = resolveSourceFile(key);
    if (!fs.existsSync(abs)) continue;
    const varName = `_m${idx++}`;
    lines.push(`import * as ${varName} from ${JSON.stringify(abs)};`);
    entries.push(`  ${JSON.stringify(key)}: ${varName},`);
  }
  lines.push(`export const MODULES = {\n${entries.join("\n")}\n};`);
  lines.push(`export function getModule(k) { return MODULES[k]; }`);
  return lines.join("\n") + "\n";
}

const VIRTUAL_BOOT_NS = "mc-virtual:boot-inlined";
const VIRTUAL_LAZY_NS = "mc-virtual:lazy-panels";

const bundleTopologyPlugin = {
  name: "mc-esm-3tier-topology",
  setup(build) {
    build.onResolve({ filter: /^mc-virtual:/ }, (args) => ({
      path: args.path,
      namespace: "mc-virtual",
    }));

    build.onResolve({ filter: /\?v=[^"'`]+$/ }, (args) => {
      const cleanSpec = args.path.replace(/\?v=[^"'`]+$/, "");
      if (!cleanSpec.startsWith(".")) return null;
      const resolved = path.resolve(args.resolveDir, cleanSpec);
      if (fs.existsSync(resolved)) return { path: resolved };
      return null;
    });

    build.onLoad({ filter: /.*/, namespace: "mc-virtual" }, (args) => {
      if (args.path === VIRTUAL_BOOT_NS) {
        return { contents: buildGroupModuleSource(BOOT_INLINED), resolveDir: JS_DIR, loader: "js" };
      }
      if (args.path === VIRTUAL_LAZY_NS) {
        return { contents: buildGroupModuleSource(LAZY_GROUP), resolveDir: JS_DIR, loader: "js" };
      }
      return null;
    });

    // Collapse scattered dynamic import("./foo.js?v=...") into boot / core-shared / lazy ESM chunks
    build.onLoad({ filter: /\.js$/ }, (args) => {
      const absPath = path.resolve(args.path);
      if (!absPath.startsWith(PAGE_DIR) || absPath.includes(`${path.sep}vendor${path.sep}`) || absPath.includes(`${path.sep}dist${path.sep}`)) {
        return null;
      }
      let src = fs.readFileSync(absPath, "utf8");
      if (!src.includes("import(")) return null;

      let needsBootStatic = false;
      // Handle mobile-ux-controller.js dynamic variable `import(src)` for mobile-sheets-renderer.js
      if (path.basename(absPath) === "mobile-ux-controller.js") {
        src = src.replace(
          /const src = "\.\/mobile-sheets-renderer\.js\?v=[^"]*" \+ \(attempt \? "&retry=" \+ attempt : ""\);\s*_sheetsRendererPromise = import\(src\)/,
          `needs_placeholder_mobile_sheets`
        );
        if (src.includes("needs_placeholder_mobile_sheets")) {
          needsBootStatic = true;
          src = src.replace(
            "needs_placeholder_mobile_sheets",
            `_sheetsRendererPromise = Promise.resolve(__mcBootInlined.getModule("mobile-sheets-renderer.js"))`
          );
        }
      }

      src = src.replace(
        /\bimport\(\s*["'](\.\.?\/[^"'?]+\.js)(?:\?[^"']*)?["']\s*\)/g,
        (full, relSpec) => {
          const base = path.basename(relSpec);
          if (BOOT_INLINED.has(base)) {
            needsBootStatic = true;
            return `Promise.resolve(__mcBootInlined.getModule(${JSON.stringify(base)}))`;
          }
          if (LAZY_GROUP.has(base)) {
            return `import(${JSON.stringify(VIRTUAL_LAZY_NS)}).then((m) => m.getModule(${JSON.stringify(base)}))`;
          }
          return full;
        }
      );

      if (needsBootStatic) {
        src = `import * as __mcBootInlined from ${JSON.stringify(VIRTUAL_BOOT_NS)};\n` + src;
      }
      return { contents: src, resolveDir: path.dirname(absPath), loader: "js" };
    });
  },
};

const metaYaml = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8");
const ASSET_VER = metaYaml.match(/^version:\s*["']?([^"'\s]+)["']?/m)?.[1] || "1.1.1";

fs.rmSync(DIST_DIR, { recursive: true, force: true });
fs.mkdirSync(DIST_DIR, { recursive: true });

const jsResult = await esbuild.build({
  entryPoints: {
    boot: path.join(JS_DIR, "app.js"),
  },
  outdir: DIST_DIR,
  absWorkingDir: REPO_ROOT,
  bundle: true,
  splitting: true,
  format: "esm",
  platform: "browser",
  target: ["es2022"],
  minify: true,
  legalComments: "none",
  entryNames: "[name]",
  chunkNames: "chunks/[name]-[hash]",
  metafile: true,
  plugins: [bundleTopologyPlugin],
});

const cssResult = await esbuild.build({
  entryPoints: {
    app: path.join(PAGE_DIR, "styles", "bundle-entry.css"),
  },
  outdir: DIST_DIR,
  absWorkingDir: REPO_ROOT,
  bundle: true,
  minify: true,
  legalComments: "none",
  target: ["chrome105", "safari15.4", "firefox105"],
  metafile: true,
  external: ["./assets/*", "../assets/*", "./vendor/*", "../vendor/*"],
});

const jsOutputs = jsResult.metafile.outputs;
const cssOutputs = cssResult.metafile.outputs;
const toRelPage = (outKey) => path.relative(PAGE_DIR, path.resolve(REPO_ROOT, outKey)).replace(/\\/g, "/");

const bootKey = Object.keys(jsOutputs).find((k) => toRelPage(k) === "dist/boot.js");
const staticBootJs = new Set();
const q = bootKey ? [bootKey] : [];
while (q.length) {
  const cur = q.shift();
  if (staticBootJs.has(cur)) continue;
  staticBootJs.add(cur);
  for (const imp of jsOutputs[cur]?.imports || []) {
    if (imp.kind === "import-statement" && jsOutputs[imp.path] && !staticBootJs.has(imp.path)) {
      q.push(imp.path);
    }
  }
}

const engineKey = Object.keys(jsOutputs).find((k) => /map-engine-/.test(k));
const engineDeps = new Set();
const qEng = engineKey ? [engineKey] : [];
while (qEng.length) {
  const cur = qEng.shift();
  if (staticBootJs.has(cur) || engineDeps.has(cur)) continue;
  engineDeps.add(cur);
  for (const imp of jsOutputs[cur]?.imports || []) {
    if (imp.kind === "import-statement" && jsOutputs[imp.path]) qEng.push(imp.path);
  }
}

// Stamp deterministic ?v=<ASSET_VER> onto relative chunk imports inside dist/*.js
// so <link rel="modulepreload" href="./dist/chunks/...js?v=1.1.1"> matches 1:1 with zero double loads
// and triggers immutable HTTP caching via handlers_core.py.
for (const outKey of Object.keys(jsOutputs)) {
  const absOut = path.resolve(REPO_ROOT, outKey);
  let code = fs.readFileSync(absOut, "utf8");
  const stamped = code.replace(
    /((?:from|import)\s*\(?\s*["'])(\.\.?\/(?:chunks\/)?[^"'?]+\.js)(["'])/g,
    `$1$2?v=${ASSET_VER}$3`
  );
  if (stamped !== code) {
    fs.writeFileSync(absOut, stamped, "utf8");
  }
}

const allChunks = Object.keys(jsOutputs).map((k) => {
  const absOut = path.resolve(REPO_ROOT, k);
  return {
    file: toRelPage(k),
    bytes: fs.statSync(absOut).size,
  };
}).sort((a, b) => a.file.localeCompare(b.file));

const cssChunks = Object.keys(cssOutputs).map((k) => ({
  file: toRelPage(k),
  bytes: cssOutputs[k].bytes,
}));

const coldStartAssets = [
  "index.html",
  "assets/plugin-icon.png",
  "vendor/maplibre-gl.css",
  "dist/app.css",
  ...[...staticBootJs].map(toRelPage).sort(),
  "vendor/maplibre-gl.js",
];

const totalDistBytes =
  allChunks.reduce((s, o) => s + o.bytes, 0) +
  cssChunks.reduce((s, o) => s + o.bytes, 0);

const manifest = {
  bundler: `esbuild@${esbuild.version}`,
  license: "MIT",
  format: "esm",
  splitting: true,
  boot_entry: "dist/boot.js",
  css_bundle: "dist/app.css",
  static_boot_js: [...staticBootJs].map(toRelPage).sort(),
  lazy_chunks: allChunks.filter((c) => !staticBootJs.has(Object.keys(jsOutputs).find((k) => toRelPage(k) === c.file))),
  all_js_outputs: allChunks,
  css_outputs: cssChunks,
  cold_start_assets: coldStartAssets,
  cold_start_request_count: coldStartAssets.length,
  total_dist_bytes: totalDistBytes,
};

fs.writeFileSync(path.join(DIST_DIR, "bundle-manifest.json"), JSON.stringify(manifest, null, 2) + "\n", "utf8");

// Keep index.html modulepreload tags 1:1 aligned with dist/boot.js + static shared chunk(s)
const indexPath = path.join(PAGE_DIR, "index.html");
const indexHtml = fs.readFileSync(indexPath, "utf8");
const preloadTags = manifest.static_boot_js
  .map((rel) => `  <link rel="modulepreload" href="./${rel}?v=${ASSET_VER}" />`)
  .join("\n");
const updatedHtml = indexHtml.replace(
  /(?:  <link rel="modulepreload" href="\.\/dist\/[^"]+" \/>\r?\n?)+/,
  preloadTags + "\n"
);
if (updatedHtml !== indexHtml) {
  fs.writeFileSync(indexPath, updatedHtml, "utf8");
}

console.log(JSON.stringify(manifest, null, 2));

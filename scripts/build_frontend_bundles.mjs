#!/usr/bin/env node
/**
 * Deterministic MIT esbuild static bundler for pages/陪伴地图/dist/.
 * True 3-Tier+ Domain Code-Splitting (`splitting: true`, `format: "esm"`):
 *   1) `dist/boot.js`             — lean cold-start app shell (<= 60 KB gzipped! ZERO WebGL / ZERO mobile-shell!)
 *   2) `dist/chunks/engine-*`     — 3D MapLibre globe engine (loaded ONLY in full/flat tiers; 0 bytes in text tier!)
 *   3) `dist/chunks/mobile-*`     — mobile bottom-sheet & Android bridge UX (loaded ONLY on <768px / Android!)
 *   4) `dist/chunks/lazy-text-*`  — ultra-light pure-text companion panel
 *   5) `dist/chunks/lazy-indoor-*`, `lazy-scene-*`, `lazy-studio-*`, `lazy-overlays-*`, `lazy-settings-*`, `lazy-modals-*`, `lazy-views-*`
 *   6) `dist/app.css`             — W3C CSS `@layer reset, tokens, base, hud, themes, overrides;` bundle
 * - Leaves readable source modules in pages/陪伴地图/js/ and styles/ 100% untouched
 *   so Node unit tests import js/*.js directly with zero build step.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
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

// Clean domain-split lazy ESM chunks (keeps static_boot_js <= 3 files / <= 60 KB gz,
// cold_start_request_count <= 8, ZERO WebGL in text tier, ZERO mobile-shell on desktop!)
const LAZY_CHUNKS = {
  "mc-virtual:engine-globe": [
    "map-engine-manager.js",
    "webgl-recovery.js",
    "map-tile-transport.js",
    "map-earth-tools.js",
  ],
  "mc-virtual:mobile-shell": [
    "mobile-ux-controller.js",
    "mobile-sheets-renderer.js",
    "mobile-map-hud.js",
    "ui-mobile-sheet.js",
  ],
  "mc-virtual:lazy-text": [
    "text-companion-panel.js",
  ],
  "mc-virtual:lazy-runtime": [
    "app-actions.js",
    "lazy-view-factories.js",
    "scene-context.js",
    "sse-sync-client.js",
    "ecosystem-bridge.js",
    "ecosystem-nav-helpers.js",
    "lazy-dom-hydrator.js",
    "linkage-diagnostics.js",
    "map-synergy-hud.js",
    "sky-resonance-ribbon.js",
    "user-avatar-controller.js",
    "art-job-tracker.js",
    "standalone-fullscreen.js",
    "settings-form-renderer.js",
    "ui-place-popover.js",
    "photo-pin-hydrator.js",
    "living-window-panel.js",
  ],
  "mc-virtual:lazy-indoor": [
    "indoor-svg-renderer.js",
    "indoor-studio-controller.js",
    "indoor-actions.js",
  ],
  "mc-virtual:lazy-scene": [
    "vn-scene-stage.js",
    "scene-art-gallery.js",
    "scene-custom-art-popover.js",
    "mood-popover.js",
    "photo-lightbox-actions.js",
  ],
  "mc-virtual:lazy-studio": [
    "custom-world-canvas.js",
    "world-studio-controller.js",
    "map-art-studio.js",
    "cocreate-studio.js",
    "world-transfer.js",
  ],
  "mc-virtual:lazy-overlays": [
    "model-settings-panel.js",
    "settings-media-controller.js",
    "settings-persistence.js",
    "offline-packs-ui.js",
    "travel-album.js",
    "journey-postcard.js",
    "global-search.js",
    "memory-capsule-modal.js",
    "world-welcome-card.js",
    "v241-cinema-bridge.js",
    "travel-actions.js",
    "place-records.js",
    "quick-chat-composer.js",
  ],
  "mc-virtual:lazy-views-markup": ["lazy-views-markup.js"],
  "mc-virtual:lazy-modals-markup": ["lazy-modals-markup.js"],
  "mc-virtual:lazy-settings-markup": ["lazy-settings-markup.js"],
};

const FILE_TO_CHUNK = new Map();
for (const [ns, files] of Object.entries(LAZY_CHUNKS)) {
  for (const f of files) FILE_TO_CHUNK.set(f, ns);
}

function resolveSourceFile(key) {
  if (key === "offline-packs-ui.js") return path.join(PAGE_DIR, "offline-packs-ui.js");
  return path.join(JS_DIR, key);
}

// Tree-shakeable core anchor: imports ONLY symbols already live in boot.js so esbuild
// collapses shared runtime into ONE cohesive chunk WITHOUT disabling tree-shaking!
const CORE_ANCHOR_IMPORTS = [
  ["state-store.js", "store"],
  ["api-client.js", "apiClient"],
  ["theme-core.js", "displayTheme"],
  ["ime-guard.js", "isImeEventGuarded"],
  ["linkage-core.js", "formatUnifiedTemp"],
  ["avatar-state.js", "roleMonogram"],
  ["journey-planner.js", "stopSelection"],
  ["quick-chat-slot.js", "closeQuickChat"],
  ["memory-records.js", "mergeMemories"],
  ["avatar-requests.js", "readAvatar"],
  ["webgl-probe.js", "probeWebGLSupportCached"],
  ["render-tier-manager.js", "RENDER_TIER_STORAGE_KEY"],
];

function buildCoreAnchorSource() {
  const lines = [];
  const refs = [];
  let idx = 0;
  for (const [key, sym] of CORE_ANCHOR_IMPORTS) {
    const abs = resolveSourceFile(key);
    if (!fs.existsSync(abs)) continue;
    const varName = `_c${idx++}`;
    lines.push(`import { ${sym} as ${varName} } from ${JSON.stringify(abs)};`);
    refs.push(varName);
  }
  lines.push(`export const __MC_CORE_ANCHOR__ = [${refs.join(", ")}];`);
  return lines.join("\n") + "\n";
}

function buildGroupModuleSource(keys) {
  const lines = [`import { __MC_CORE_ANCHOR__ } from "mc-virtual:core-anchor"; void __MC_CORE_ANCHOR__;`];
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
      if (args.path === "mc-virtual:core-anchor") {
        return { contents: buildCoreAnchorSource(), resolveDir: JS_DIR, loader: "js" };
      }
      const keys = LAZY_CHUNKS[args.path];
      if (!keys) return null;
      return { contents: buildGroupModuleSource(keys), resolveDir: JS_DIR, loader: "js" };
    });

    // Route dynamic import("./foo.js?v=...") to its dedicated lazy domain chunk
    build.onLoad({ filter: /\.js$/ }, (args) => {
      const absPath = path.resolve(args.path);
      if (
        !absPath.startsWith(PAGE_DIR) ||
        absPath.includes(`${path.sep}vendor${path.sep}`) ||
        absPath.includes(`${path.sep}dist${path.sep}`)
      ) {
        return null;
      }
      let src = fs.readFileSync(absPath, "utf8");
      const isAppEntry = path.basename(absPath) === "app.js";
      if (!src.includes("import(") && !isAppEntry) return null;

      // Keep mobile-sheets-renderer inside the mobile-shell lazy chunk
      if (path.basename(absPath) === "mobile-ux-controller.js") {
        src = src.replace(
          /const src = "\.\/mobile-sheets-renderer\.js\?v=[^"]*" \+ \(attempt \? "&retry=" \+ attempt : ""\);\s*_sheetsRendererPromise = import\(src\)/,
          `_sheetsRendererPromise = import("mc-virtual:mobile-shell").then((m) => m.getModule("mobile-sheets-renderer.js"))`
        );
      }

      if (src.includes("import(")) {
        src = src.replace(
          /\bimport\(\s*["'](\.\.?\/[^"'?]+\.js)(?:\?[^"']*)?["']\s*\)/g,
          (full, relSpec) => {
            const base = path.basename(relSpec);
            const targetNs = FILE_TO_CHUNK.get(base);
            if (targetNs) {
              return `import(${JSON.stringify(targetNs)}).then((m) => m.getModule(${JSON.stringify(base)}))`;
            }
            return full;
          }
        );
      }

      if (isAppEntry) {
        src = `import { __MC_CORE_ANCHOR__ } from "mc-virtual:core-anchor"; void __MC_CORE_ANCHOR__;\n` + src;
      }

      return { contents: src, resolveDir: path.dirname(absPath), loader: "js" };
    });
  },
};

const metaYaml = fs.readFileSync(path.join(REPO_ROOT, "metadata.yaml"), "utf8");
const ASSET_VER = metaYaml.match(/^version:\s*["']?([^"'\s]+)["']?/m)?.[1] || "1.2.0";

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

// Stamp deterministic ?v=<ASSET_VER> onto relative chunk imports inside dist/*.js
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

const allChunks = Object.keys(jsOutputs)
  .map((k) => {
    const absOut = path.resolve(REPO_ROOT, k);
    const buf = fs.readFileSync(absOut);
    return {
      file: toRelPage(k),
      bytes: buf.length,
      gzip_bytes: zlib.gzipSync(buf, { level: 9 }).length,
    };
  })
  .sort((a, b) => a.file.localeCompare(b.file));

const cssChunks = Object.keys(cssOutputs).map((k) => {
  const absOut = path.resolve(REPO_ROOT, k);
  const buf = fs.readFileSync(absOut);
  return {
    file: toRelPage(k),
    bytes: buf.length,
    gzip_bytes: zlib.gzipSync(buf, { level: 9 }).length,
  };
});

const staticBootList = [...staticBootJs].map(toRelPage).sort();
const staticBootSet = new Set(staticBootList);
const bootShellChunks = allChunks.filter((c) => staticBootSet.has(c.file));
const bootShellBytes = bootShellChunks.reduce((s, o) => s + o.bytes, 0);
const bootShellGzipBytes = bootShellChunks.reduce((s, o) => s + o.gzip_bytes, 0);

const coldStartAssets = [
  "index.html",
  "assets/plugin-icon.png",
  "vendor/maplibre-gl.css",
  "dist/app.css",
  ...staticBootList,
];

const totalDistBytes =
  allChunks.reduce((s, o) => s + o.bytes, 0) +
  cssChunks.reduce((s, o) => s + o.bytes, 0);

const bootBuf = fs.readFileSync(path.join(DIST_DIR, "boot.js"));
const appCssBuf = fs.readFileSync(path.join(DIST_DIR, "app.css"));
const bootHash8 = crypto
  .createHash("sha256")
  .update(bootBuf)
  .update(appCssBuf)
  .digest("hex")
  .slice(0, 8);
const ENTRY_VER = `${ASSET_VER}-${bootHash8}`;

const manifest = {
  bundler: `esbuild@${esbuild.version}`,
  license: "MIT",
  format: "esm",
  splitting: true,
  asset_version: ASSET_VER,
  build_hash: bootHash8,
  entry_version_tag: ENTRY_VER,
  boot_entry: "dist/boot.js",
  css_bundle: "dist/app.css",
  static_boot_js: staticBootList,
  boot_shell_bytes: bootShellBytes,
  boot_shell_gzip_bytes: bootShellGzipBytes,
  engine_chunk: allChunks.find((c) => c.file.includes("engine-globe"))?.file || null,
  mobile_chunk: allChunks.find((c) => c.file.includes("mobile-shell"))?.file || null,
  text_chunk: allChunks.find((c) => c.file.includes("lazy-text"))?.file || null,
  lazy_chunks: allChunks.filter((c) => !staticBootSet.has(c.file)),
  all_js_outputs: allChunks,
  css_outputs: cssChunks,
  cold_start_assets: coldStartAssets,
  cold_start_request_count: coldStartAssets.length,
  total_dist_bytes: totalDistBytes,
};

fs.writeFileSync(path.join(DIST_DIR, "bundle-manifest.json"), JSON.stringify(manifest, null, 2) + "\n", "utf8");

// Keep index.html dist/app.css, dist/boot.js, and modulepreload tags 1:1 aligned with content-hashed ?v=<ver>-<bootHash8>
const indexPath = path.join(PAGE_DIR, "index.html");
const indexHtml = fs.readFileSync(indexPath, "utf8");
const preloadTags = manifest.static_boot_js
  .map((rel) => {
    const qVer = rel === manifest.boot_entry ? ENTRY_VER : ASSET_VER;
    return `  <link rel="modulepreload" href="./${rel}?v=${qVer}" />`;
  })
  .join("\n");
let updatedHtml = indexHtml.replace(
  /(?:  <link rel="modulepreload" href="\.\/dist\/[^"]+" \/>\r?\n?)+/,
  preloadTags + "\n"
);
updatedHtml = updatedHtml.replace(
  /(<link\s+rel="stylesheet"\s+href="\.\/dist\/app\.css)(?:\?v=[^"]*)?("\s*\/>)/,
  `$1?v=${ENTRY_VER}$2`
);
updatedHtml = updatedHtml.replace(
  /(<script\s+type="module"\s+src="\.\/dist\/boot\.js)(?:\?v=[^"]*)?("><\/script>)/,
  `$1?v=${ENTRY_VER}$2`
);
if (updatedHtml !== indexHtml) {
  fs.writeFileSync(indexPath, updatedHtml, "utf8");
}

console.log(JSON.stringify(manifest, null, 2));

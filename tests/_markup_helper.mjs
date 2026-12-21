/**
 * Shared test helper: reads index.html plus v1.2 lazy-mounted DOM template modules
 * (lazy-views-markup.js, lazy-modals-markup.js, lazy-settings-markup.js)
 * so DOM-presence tests verify full hydrated markup while index.html stays <= 35 KB.
 */

import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

export async function readAllPageMarkupAsync(pageDir) {
  const html = fs.readFileSync(path.join(pageDir, "index.html"), "utf8");
  const jsDir = path.join(pageDir, "js");
  const [{ LAZY_VIEW_MARKUP }, { LAZY_MODAL_MARKUP }, { LAZY_SETTINGS_MODAL_HTML }] = await Promise.all([
    import(pathToFileURL(path.join(jsDir, "lazy-views-markup.js")).href),
    import(pathToFileURL(path.join(jsDir, "lazy-modals-markup.js")).href),
    import(pathToFileURL(path.join(jsDir, "lazy-settings-markup.js")).href),
  ]);
  return [
    html,
    ...Object.values(LAZY_VIEW_MARKUP),
    ...Object.values(LAZY_MODAL_MARKUP),
    LAZY_SETTINGS_MODAL_HTML,
  ].join("\n");
}

export function readAllPageMarkupSync(pageDir) {
  const html = fs.readFileSync(path.join(pageDir, "index.html"), "utf8");
  const jsDir = path.join(pageDir, "js");
  const parts = [html];
  for (const name of ["lazy-views-markup.js", "lazy-settings-markup.js", "lazy-modals-markup.js", "world-welcome-card.js"]) {
    const full = path.join(jsDir, name);
    if (!fs.existsSync(full)) continue;
    const raw = fs.readFileSync(full, "utf8");
    // Unescape JSON-encoded strings inside lazy-*-markup.js so id="foo" matches identically
    const unescaped = name.startsWith("lazy-")
      ? raw.replace(/\\"/g, '"').replace(/\\n/g, "\n").replace(/\\t/g, "\t")
      : raw;
    parts.push(unescaped);
  }
  return parts.join("\n");
}

export function readSettingsModalMarkupSync(pageDir) {
  const full = path.join(pageDir, "js", "lazy-settings-markup.js");
  if (!fs.existsSync(full)) return fs.readFileSync(path.join(pageDir, "index.html"), "utf8");
  const raw = fs.readFileSync(full, "utf8");
  return raw.replace(/\\"/g, '"').replace(/\\n/g, "\n").replace(/\\t/g, "\t");
}

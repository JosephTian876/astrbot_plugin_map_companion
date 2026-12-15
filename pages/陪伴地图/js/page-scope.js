import { readPluginViewContextQuery } from "./ecosystem-nav-helpers.js";

// A host restriction must survive links, nested frames and repeated parameters.
// A fresh document is required to widen a public view to a private one.
export function detectPageScope(win = globalThis.window, query = readPluginViewContextQuery(win)) {
  const values = new URLSearchParams(win?.location?.search || "").getAll("scope");
  if (query?.scope !== undefined) values.push(...[query.scope].flat());
  return values.some(value => String(value).trim().toLowerCase() !== "private") ? "group" : "private";
}

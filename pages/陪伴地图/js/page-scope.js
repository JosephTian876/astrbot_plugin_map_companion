export function resolvePluginViewBridge(win = typeof window !== "undefined" ? window : null) {
  if (!win || typeof win !== "object") return null;
  if (win.AstrBotPluginView || win.AstrBotPluginPage) return win.AstrBotPluginView || win.AstrBotPluginPage;
  try {
    if (win.parent && win.parent !== win && (win.parent.AstrBotPluginView || win.parent.AstrBotPluginPage)) {
      return win.parent.AstrBotPluginView || win.parent.AstrBotPluginPage;
    }
  } catch (_) {}
  return null;
}

export function readPluginViewContextQuery(win = typeof window !== "undefined" ? window : null) {
  const bridge = resolvePluginViewBridge(win);
  if (!bridge || typeof bridge !== "object") return null;
  try {
    const ctx = typeof bridge.getContext === "function" ? bridge.getContext() : bridge.context;
    const query = ctx && typeof ctx === "object" ? ctx.query : null;
    return query && typeof query === "object" ? query : null;
  } catch (_) {
    return null;
  }
}

// A host restriction must survive links, nested frames and repeated parameters.
// A fresh document is required to widen a public view to a private one.
export function detectPageScope(win = globalThis.window, query = readPluginViewContextQuery(win)) {
  const values = new URLSearchParams(win?.location?.search || "").getAll("scope");
  if (query?.scope !== undefined) values.push(...[query.scope].flat());
  return values.some(value => String(value).trim().toLowerCase() !== "private") ? "group" : "private";
}

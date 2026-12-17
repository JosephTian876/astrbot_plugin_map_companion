// Preserve an active control across a complete refresh of a settings panel.
export function panelFocus(root) {
  const current = globalThis.document?.activeElement;
  if (!current || !root?.contains?.(current)) return () => {};
  const attrs = [...current.attributes].filter(({ name }) => /^data-(hub|tuning)-/.test(name));
  if (!attrs.length) return () => {};
  const selector = attrs.map(({ name }) => "[" + name + "]").join("");
  return () => {
    const target = [...root.querySelectorAll(selector)].find(el => attrs.every(
      ({ name, value }) => el.getAttribute(name) === value
    ));
    const fallback = root.querySelector("[data-tuning-adv-toggle], [data-hub-refresh]");
    (target && !target.disabled && !target.closest("[inert]") ? target : fallback)?.focus({ preventScroll: true });
  };
}

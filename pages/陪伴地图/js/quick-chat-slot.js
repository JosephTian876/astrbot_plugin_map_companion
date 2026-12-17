import { store as defaultStore } from "./state-store.js";

const slots = new WeakMap();

export function closeQuickChat(slot) {
  const opened = slots.get(slot);
  if (!opened) return;
  slots.delete(slot);
  opened.unwatch?.();
  opened.handle?.destroy();
  if (opened.trigger?.isConnected) opened.trigger.setAttribute("aria-expanded", "false");
}

export async function toggleQuickChat(slot, trigger, load, options = {}) {
  if (!slot || slot.isConnected === false) return;
  if (slots.has(slot)) return closeQuickChat(slot);
  const store = options.store || defaultStore;
  const target = store.target;
  const { scene_snapshot: scene, activeView } = store.state;
  if (target?.scope !== "private") return;
  const opened = { trigger };
  const current = () => slots.get(slot) === opened && slot.isConnected !== false && target === store.target &&
    activeView === store.state.activeView && scene?.place_id === store.state.scene_snapshot?.place_id &&
    scene?.room_id === store.state.scene_snapshot?.room_id && !slot.parentElement?.closest("[hidden]");
  slots.set(slot, opened);
  // A return to the original view must not revive a pending import.
  opened.unwatch = store.subscribe?.(() => { if (!current()) closeQuickChat(slot); });
  const active = document.activeElement;
  try {
    const module = await load();
    opened.unwatch?.();
    opened.unwatch = null;
    if (!current()) return;
    opened.handle = module.mountInlineQuickChat(slot, {
      ...options, store, onClose: () => { if (slots.get(slot) === opened) closeQuickChat(slot); },
    });
    if (!opened.handle) return;
    trigger?.setAttribute("aria-expanded", "true");
    if (slot.id) trigger?.setAttribute("aria-controls", slot.id);
    if (document.activeElement === active && (active === trigger || active === document.body)) opened.handle.focus();
  } catch {
    if (current()) options.onToast?.("暂时打不开对话，请稍后再试。", "warn");
  } finally {
    if (!opened.handle && slots.get(slot) === opened) closeQuickChat(slot);
  }
}

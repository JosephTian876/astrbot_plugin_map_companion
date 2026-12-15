import { hasSearchCoordinates } from "./map-local-search-index.js";

// The same template can reuse a place ID in another world. Keep the exact
// target object until this card is retired, including across A → B → A.
export function createSearchPlaceActions(item, { store, apiClient, onToast, onManageWishlist }, isOpen) {
  const target = store?.target;
  const current = () => isOpen() && target === store?.target;
  let revision = store?.state.world_revision;
  let busy = false;
  const places = store?.state.places || [];
  const same = p => p.name === item.name && hasSearchCoordinates(p) &&
    Number(p.lat) === Number(item.lat) && Number(p.lng) === Number(item.lng);
  const candidates = places.filter(p => item.place_id ? p.place_id === item.place_id : same(p));
  let saved = candidates.length === 1 && same(candidates[0]) ? candidates[0] : null;
  const enabled = Boolean(target?.scope === "private" && target.role_id && target.world_id &&
    (!item.world_id || item.world_id === target.world_id) && revision && store.state.world_edit_version === 1 &&
    hasSearchCoordinates(item) && candidates.length <= 1 && (!item.place_id || saved));

  async function ensurePlace() {
    if (saved) return true;
    const result = await apiClient.upsertPlace({
      ...target, action: "create", base_world_revision: revision,
      place: {
        name: item.name || "探索地标", city: item.city || "", region_name: item.region_name || item.region || "",
        kind: ["mountain", "ocean", "coordinate"].includes(item.kind) ? "landmark" : item.kind || "landmark",
        lat: Number(item.lat), lng: Number(item.lng),
        ...(item.timezone && item.timezone_known !== false ? { timezone: item.timezone } : {}),
      },
    });
    if (!current()) return false;
    if (!result?.place?.place_id || !result.world_revision || result.conflict ||
        ![revision, result.world_revision].includes(store.state.world_revision) ||
        !store.applyLivePatch(result, "landmark_saved")) {
      throw new Error("收藏结果尚未确认，请刷新地图后核对。");
    }
    saved = result.place;
    revision = result.world_revision;
    return current();
  }

  async function run(action) {
    if (!current() || !enabled || busy) return;
    if (store.state.world_revision !== revision) {
      onToast?.("地图已更新，请重新选择地点。", "warn");
      return;
    }
    busy = true;
    try {
      if (!await ensurePlace() || !current() || revision !== store.state.world_revision) return;
      if (action === "save") {
        onToast?.("已收藏「" + saved.name + "」。");
        return;
      }
      if (action !== "invite") {
        const receipt = await onManageWishlist(saved, action);
        if (!current() || !receipt?.ok) return;
        if (store.state.world_revision === receipt.world_revision) revision = receipt.world_revision;
        return receipt;
      }
      const id = saved.place_id;
      if (store.state.scene_snapshot?.place_id === id) {
        onToast?.("伙伴已在这里。");
        return;
      }
      const receipt = await apiClient.startTravel({ ...target, to_place_id: id, base_world_revision: revision });
      if (!current()) return;
      if (receipt?.edge?.to_place_id === id || receipt?.presence?.transit?.to_place_id === id) {
        onToast?.("伙伴已出发，前往「" + saved.name + "」。");
      } else if (receipt?.scene_snapshot?.place_id === id) {
        onToast?.("伙伴已在这里。");
      } else {
        throw new Error("尚未确认是否出发，请核对行程。");
      }
    } catch (error) {
      if (current()) onToast?.(error.message || "操作尚未确认，请刷新地图后核对。", "warn");
    } finally {
      busy = false;
    }
  }

  return { enabled, run, get saved() { return saved; } };
}

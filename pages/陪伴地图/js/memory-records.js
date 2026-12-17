// IDs are unique within a source and a verified window. An old receipt for a
// deleted record must not put it back after a late response or replay.
const removed = new WeakMap();

export function memoryKey(record) {
  const id = String(record?.memory_id || record?.id || "").trim();
  if (!id) return "";
  return (record?.source === "memory_companion" ? "library:" : "local:") + id;
}

export function memoryVisible(record, target) {
  if (!record || target?.scope === "group") return false;
  if ((record.world_id && record.world_id !== target?.world_id) ||
      (record.role_id && record.role_id !== target?.role_id) ||
      (record.metadata?.geo_world_id && record.metadata.geo_world_id !== target?.world_id)) return false;
  const key = memoryKey(record);
  return Boolean(key && !removed.get(target)?.has(key));
}

export function mergeMemories(...lists) {
  const seen = new Set(), rows = [];
  for (const list of lists) {
    for (const item of list || []) {
      const key = memoryKey(item);
      if (!key || seen.has(key)) continue;
      seen.add(key);
      rows.push(item);
    }
  }
  return rows;
}

export function applyMemoryChange(store, record, deleted = false) {
  const target = store.target;
  const key = memoryKey(record);
  if (!target || !memoryVisible(record, target)) return false;
  if (deleted) {
    if (!removed.has(target)) removed.set(target, new Set());
    removed.get(target).add(key);
  }
  const patch = {};
  for (const field of ["place_memories", "memory_capsules", "inspectedMemories"]) {
    const list = store.state[field] || [];
    const index = list.findIndex(row => memoryKey(row) === key);
    if (deleted) {
      if (index >= 0) patch[field] = list.filter(row => memoryKey(row) !== key);
    } else if (index >= 0) {
      const previous = list[index];
      const update = Object.keys(record).some(k => record[k] !== previous[k]);
      if (update) {
        patch[field] = list.slice();
        patch[field][index] = { ...previous, ...record };
      }
    } else if (field === "place_memories") {
      patch[field] = [record, ...list];
    }
  }
  if (deleted || Object.keys(patch).length) store.set(patch, deleted ? "memory_deleted" : "memory_added");
  return true;
}

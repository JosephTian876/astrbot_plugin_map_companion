import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { describe, reviewDialog, requestId } from "./review-dialog.js";

const field = name => document.getElementById("place-form-" + name);
const names = ["name", "city", "kind", "lat", "lng", "summary"];
const read = () => Object.fromEntries(names.map(key => [key, field(key).value.trim()]));
const same = (a, b) => names.every(key => a[key] === b[key]);

export class PlaceEditor {
  constructor(app) {
    this.app = app;
    this.form = document.getElementById("workshop-place-form");
    this.removeButton = document.getElementById("btn-delete-place");
    this.search = document.getElementById("poi-search-input");
    this.results = document.getElementById("poi-search-results");
    this.drafts = new Map();
    this.query = 0;
    this.form.addEventListener("input", () => this._touch());
    this.form.addEventListener("submit", event => { event.preventDefault(); void this._save(); });
    this.search.addEventListener("input", () => this._clearResults());
    document.getElementById("poi-search-form").addEventListener("submit", event => {
      event.preventDefault();
      void this._find();
    });
    document.getElementById("btn-reset-place-form").addEventListener("click", () => this.edit(null));
    this.removeButton.addEventListener("click", () => this._confirmDelete());
    this._bindWorld();
    store.subscribe((state, _, previous) => {
      if (this.target !== store.target || this.mode !== state.world?.mode) {
        if (state.authEpoch !== previous.authEpoch || this.target.role_id !== store.target.role_id ||
            state.scope !== this.target.scope) this.drafts.clear();
        else if (this.active?.dirty) this.drafts.set(this.key, { ...this.active, values: read() });
        this._bindWorld();
      } else {
        if (!state.workshopOpen && previous.workshopOpen) this._clearResults();
        if (state.world_revision !== previous.world_revision) this._revisionChanged();
      }
    });
  }

  _bindWorld() {
    this.target = store.target;
    this.mode = store.state.world?.mode;
    this.key = JSON.stringify([this.target.role_id, this.target.world_id, this.mode]);
    const cached = this.drafts.get(this.key);
    this.drafts.delete(this.key);
    this.search.value = "";
    this._clearResults();
    this.search.closest("section").hidden = this.mode === "custom" || this.target.scope !== "private";
    this.edit(null, cached);
  }

  edit(place, restored = null) {
    this._clearResults();
    const custom = this.mode === "custom";
    const base = {
      name: place?.name || "", city: place?.city || place?.region_name || "",
      kind: place?.kind || "landmark", summary: place?.summary || "",
      lat: String((custom ? place?.canvas_x : place?.lat) ?? ""),
      lng: String((custom ? place?.canvas_y : place?.lng) ?? ""),
    };
    this.active = {
      ...(restored || { base, id: place?.place_id || "", revision: store.state.world_revision, dirty: false }),
      request: restored?.request || requestId(), pending: false, serial: 0,
    };
    field("id").value = this.active.id;
    const values = restored?.values || base;
    if (![...field("kind").options].some(option => option.value === values.kind)) {
      field("kind").add(new Option(values.kind + "（原类别）", values.kind));
    }
    for (const key of names) field(key).value = values[key];
    for (const [id, label, max] of [["lat", "画布 X", 90], ["lng", "画布 Y", 180]]) {
      const input = field(id);
      input.placeholder = custom ? "0 至 1" : id === "lat" ? "纬度" : "经度";
      input.min = custom ? "0" : String(-max);
      input.max = custom ? "1" : String(max);
      input.required = !place && !this.active.id;
      input.labels[0].textContent = custom ? label : input.placeholder;
    }
    this.removeButton.hidden = !this.active.id;
    this._describe();
    if (place) {
      this.form.scrollIntoView({ block: "nearest" });
      field("name").focus();
    }
  }

  _describe() {
    const { world } = store.state;
    const draft = this.active;
    const enabled = this.target.scope === "private" && store.state.world_edit_version === 1 && !!draft.revision;
    this.form.querySelector("button[type=submit]").disabled = !enabled || draft.pending;
    this.removeButton.disabled = !enabled || draft.pending;
    const label = draft.id ? "编辑「" + draft.base.name + "」" : "新增地点";
    field("target").textContent = (world?.name || "当前世界") + " · " + label;
    if (!enabled) field("status").textContent = "当前仅可查看。请在已更新的私人窗口中编辑。";
    else if (draft.revision !== store.state.world_revision) field("status").textContent = "世界已更新。输入已保留，请重新核对。";
    else if (draft.pending) field("status").textContent = "正在保存…";
    else field("status").textContent = draft.dirty ? "尚未保存" : "";
  }

  _touch() {
    this.active.dirty = !same(this.active.base, read());
    this.active.request = requestId();
    this.active.serial++;
    this._describe();
  }

  _revisionChanged() {
    const draft = this.active;
    if (!draft.dirty && !draft.pending) {
      const existing = draft.id && store.getPlaceById(draft.id);
      if (!draft.id || existing) return this.edit(existing || null);
    }
    this._describe();
  }

  _verify(draft) {
    if (draft !== this.active || draft.pending || this.target !== store.target || this.app._switching ||
        this.target.scope !== "private" || !this.target.role_id || !this.target.world_id ||
        store.state.world_edit_version !== 1 || !draft.revision) return false;
    if (draft.id && !store.getPlaceById(draft.id)) {
      field("status").textContent = "该地点已删除，请核对后重新选择。";
      return false;
    }
    if (draft.revision !== store.state.world_revision) {
      const target = this.target;
      const revision = store.state.world_revision;
      const current = draft.id ? store.getPlaceById(draft.id) : null;
      const review = reviewDialog("核对最新地点", target);
      describe(review.fields, store.state.world.name, "strong");
      describe(review.fields, "已保留本次填写的内容。请核对当前版本后，再次选择保存或删除。");
      if (current) describe(review.fields, [current.name, current.city, current.summary].filter(Boolean).join(" · "));
      review.next("保留修改并核对", () => {
        if (revision !== store.state.world_revision || this.active !== draft) throw new Error("世界已再次变化，请重新打开。");
        const values = read();
        const fields = names.filter(name => values[name] !== draft.base[name]);
        this.edit(current);
        for (const name of fields) field(name).value = values[name];
        this._touch();
        review.dialog.close();
      });
      return false;
    }
    return true;
  }

  async _save() {
    const draft = this.active;
    const target = this.target;
    if (!this._verify(draft)) return;
    const values = read();
    if (!values.name) return;
    const fields = names.filter(name => !draft.id || values[name] !== draft.base[name]);
    if (!fields.length) return this.app.ui.toast("地点没有变化。");
    const place = draft.id ? { place_id: draft.id } : {};
    for (const name of fields) {
      if (name === "lat" || name === "lng") {
        if (!values[name] || !Number.isFinite(Number(values[name]))) {
          field("status").textContent = "请明确填写两个坐标。";
          return;
        }
        const key = this.mode === "custom" ? (name === "lat" ? "canvas_x" : "canvas_y") : name;
        place[key] = Number(values[name]);
      } else place[name] = values[name];
    }
    draft.pending = true;
    const submitted = draft.serial;
    this._describe();
    try {
      const result = await apiClient.upsertPlace({ ...target, place, action: draft.id ? "update" : "create",
        request_id: draft.request, base_world_revision: draft.revision });
      if (target !== store.target) return;
      if (!result?.place?.place_id || (draft.id && result.place.place_id !== draft.id) ||
          !this._commit(result, draft)) throw new Error("没有确认保存结果，请刷新后核对。");
      if (this.active === draft && draft.serial === submitted) this.edit(null);
      else if (this.active === draft) {
        draft.revision = result.world_revision;
        draft.id = result.place.place_id;
        draft.base = values;
      }
      this.app.ui.toast("已保存「" + result.place.name + "」。");
    } catch (error) {
      if (target === store.target) this.app.ui.toast(error.message || "保存失败，输入已保留。", "risk");
    } finally {
      draft.pending = false;
      if (this.active === draft) this._describe();
    }
  }

  _commit(result, draft) {
    if (result.ok === false || result.conflict || !result.world_revision || !Array.isArray(result.places) ||
        !Array.isArray(result.edges) || ![draft.revision, result.world_revision].includes(store.state.world_revision)) return false;
    return store.applyLivePatch(result, "place_edited");
  }

  _confirmDelete() {
    const draft = this.active;
    const target = this.target;
    if (!draft.id || !this._verify(draft)) return;
    const place = store.getPlaceById(draft.id);
    const affected = store.state.edges.filter(edge => [edge.from_place_id, edge.to_place_id].includes(draft.id));
    const review = reviewDialog("删除地点", target);
    describe(review.fields, store.state.world.name + " · " + place.name, "strong");
    describe(review.fields, "将一并移除 " + affected.length + " 条相连路线。");
    if (store.state.scene_snapshot?.place_id === draft.id) describe(review.fields, "伙伴目前在这里，删除后会更新所在位置。");
    review.next("确认删除", async live => {
      if (this.active !== draft || this.app._switching || draft.revision !== store.state.world_revision) {
        throw new Error("目标已变化，请重新选择。");
      }
      const result = await apiClient.deletePlace({ ...target, place_id: draft.id, base_world_revision: draft.revision });
      if (!live()) return;
      if (!result?.deleted || result.place_id !== draft.id || !this._commit(result, draft)) {
        throw new Error("没有确认删除，请重新载入地点。");
      }
      review.dialog.close();
      if (this.active === draft) this.edit(null);
      this.app.ui.toast("已删除「" + place.name + "」。");
    }, "正在核对并删除…", true);
  }

  _clearResults() {
    this.query++;
    this.results.replaceChildren();
  }

  async _find() {
    this._clearResults();
    const q = this.search.value.trim(), target = this.target, draft = this.active;
    if (!q || this.mode === "custom" || target.scope !== "private") return;
    const id = this.query, serial = draft.serial;
    const live = () => target === store.target && id === this.query && this.active === draft && draft.serial === serial;
    try {
      const response = await apiClient.searchPoi({ ...target, q, purpose: "search" });
      if (!live()) return;
      for (const entry of (response?.results || []).slice(0, 7)) {
        if (![entry.lat, entry.lng].every(n => n != null && n !== "" && Number.isFinite(Number(n)))) continue;
        const button = describe(this.results, [entry.name, entry.region || entry.city, entry.lat, entry.lng].filter(v => v != null).join(" · "), "button");
        button.type = "button";
        button.className = "mc-btn";
        button.onclick = () => {
          if (!live()) return;
          if (!draft.id && !field("name").value) field("name").value = entry.name;
          if (!field("city").value) field("city").value = entry.city || "";
          field("lat").value = entry.lat;
          field("lng").value = entry.lng;
          this._clearResults();
          this._touch();
        };
      }
      if (!this.results.children.length) describe(this.results, "未找到地点，可手动输入。");
    } catch (error) {
      if (live()) describe(this.results, error.message || "检索失败，请重试。");
    }
  }
}

import assert from "node:assert/strict";
import test from "node:test";
import { store } from "../pages/陪伴地图/js/state-store.js";
import { resolveSafeAvatarSrc, apiClient } from "../pages/陪伴地图/js/api-client.js";
import { UserAvatarController } from "../pages/陪伴地图/js/user-avatar-controller.js";
import { readAvatar, writeAvatar } from "../pages/陪伴地图/js/avatar-requests.js";

import { roleMonogram } from "../pages/陪伴地图/js/avatar-state.js";

test("the default companion stays distinct from the owner and initials preserve one grapheme", () => {
  assert.equal(roleMonogram(" 你的伙伴 "), "伴");
  assert.equal(roleMonogram("你"), "你");
  assert.equal(roleMonogram(""), "伴");
  assert.equal(roleMonogram("甲松"), "甲");
  assert.equal(roleMonogram("👩‍🚀甲"), "👩‍🚀");
});

const role = "第一位";
const world = { world_id: "w", role_id: role };
const png = "data:image/png;base64,YQ==";
const avatar = { mode: "custom", role_id: role, source_version: "a", etag: "1", has_image: true,
  image_url: "./api/avatar/character?v=1" };
const user = { ...avatar, mode: "auto_qq", image_url: "./api/avatar/user?v=1" };

function boot(fields = {}) {
  store.clearSession();
  store.applyBootstrap({ world, scope: "private", client_scope: "s", ...fields });
}

test("character URL and inline bytes retain the same owner and version through a full and partial read", () => {
  boot({ avatar });
  const src = new URL(store.state.resolvedAvatarSrc, "https://fixture.invalid/map/");
  assert.equal(src.searchParams.get("role_id"), role);
  assert.equal(src.searchParams.get("v"), "1");
  store.applyAvatar({ ...avatar, data_url: png }, { isDashboardHost: true });
  store.applyLivePatch({ avatar });
  assert.equal(store.state.resolvedAvatarSrc, png);
  store.applyLivePatch({ avatar: { ...avatar, role_id: "另一位", data_url: png } });
  assert.equal(store.state.resolvedAvatarSrc, "");
  assert.equal(resolveSafeAvatarSrc(store.state, { character_layer: { avatar_url: "./api/avatar/character?v=1" } }), "");
  for (const image_url of ["./api/avatar/character?v=2", "./api/avatar/character?v=1&role_id=unknown"]) {
    store.applyLivePatch({ avatar: { ...avatar, image_url } });
    assert.equal(store.state.resolvedAvatarSrc, "");
  }
});

test("unavailable, changed and unbound user sources cannot reuse hydrated bytes", () => {
  for (const record of [
    { ...user, source_version: "b", image_url: "" }, { ...user, has_image: false },
    { ...user, client_scope: "other", data_url: png }, { ...user, role_id: "", data_url: png }, { ...user, role_id: "second", data_url: png },
    { ...user, refresh_status: "failed", data_url: png }, null,
  ]) {
    boot({ user_avatar: { ...user, data_url: png } });
    assert.equal(store.state.resolvedUserAvatarSrc, png);
    store.applyLivePatch({ user_avatar: record });
    assert.equal(store.state.resolvedUserAvatarSrc, "");
    assert.equal(store.state.user_avatar.data_url, "");
    store.applyBootstrap({ world, scope: "private", client_scope: "s", user_avatar: record });
    assert.equal(store.state.resolvedUserAvatarSrc, "");
  }
});

test("a group snapshot cannot display private metadata even when the service includes it", () => {
  boot();
  store.setScope("group");
  store.applyBootstrap({ world, scope: "group", avatar: { ...avatar, data_url: png }, user_avatar: { ...user, data_url: png } });
  assert.equal(store.state.resolvedAvatarSrc, "");
  assert.equal(store.state.resolvedUserAvatarSrc, "");
  store.setScope("private");
});

test("version changes, uploads and a role round trip invalidate older reads", async () => {
  boot({ user_avatar: user });
  const ownRead = readAvatar("user");
  store.applyLivePatch({ user_avatar: { ...user, source_version: "b" } });
  assert.equal(ownRead(), false);
  const next = readAvatar("user");
  await writeAvatar("user", store.target, () => true);
  assert.equal(next(), false);
  const roleRead = readAvatar("role");
  store.applyBootstrap({ world: { ...world, role_id: "second" } });
  store.applyBootstrap({ world });
  assert.equal(roleRead(), false);
});

test("an explicit refresh is one read and an older reply cannot undo initials", async t => {
  boot({ user_avatar: { ...user, data_url: png } });
  const original = apiClient.getUserAvatarData;
  t.after(() => { apiClient.getUserAvatarData = original; });
  let finish;
  const requests = [];
  apiClient.getUserAvatarData = args => new Promise(resolve => { requests.push(args); finish = resolve; });
  const controller = new UserAvatarController({});
  const pending = controller.refresh(true, null, { explicit: true });
  assert.deepEqual(requests, [{ ...store.target, refresh: "1" }]);
  store.applyLivePatch({ config: { user_avatar_mode: "initials" } });
  finish({ ...user, refresh_status: "updated", data_url: png });
  assert.equal(await pending, null);
  assert.equal(store.state.resolvedUserAvatarSrc, "");
  assert.equal(store.state.config.user_avatar_mode, "initials");
  assert.equal(await controller.refresh(true, null, { explicit: true }), "initials");
  assert.equal(requests.length, 1);
});

test("revoked role avatar sync (ok=false, has_image=false) immediately hides stale avatar while transient error keeps authorized avatar", async t => {
  const { bindSettingsAndMediaEvents } = await import("../pages/陪伴地图/js/settings-media-controller.js");
  const prevDoc = globalThis.document;
  const prevSync = apiClient.syncAvatar;
  const listeners = new Map();
  const makeBtn = (id) => ({
    id,
    disabled: false,
    value: "auto_sync",
    addEventListener(ev, fn) { if (!listeners.has(id)) listeners.set(id, []); listeners.get(id).push({ ev, fn }); },
    click() { for (const h of listeners.get(id) || []) if (h.ev === "click") h.fn({ currentTarget: this }); },
  });
  const syncBtn = makeBtn("btn-sync-avatar");
  const modeSel = makeBtn("settings-avatar-mode");
  globalThis.document = {
    documentElement: { dataset: {} },
    getElementById: (id) => (id === "btn-sync-avatar" ? syncBtn : id === "settings-avatar-mode" ? modeSel : null),
    querySelectorAll: () => [],
  };
  t.after(() => {
    globalThis.document = prevDoc;
    apiClient.syncAvatar = prevSync;
  });

  const toasts = [];
  const fakeApp = {
    ui: { toast: (m, tone) => toasts.push({ m, tone }), closeModal() {}, openModal() {}, isSettingsModalOpen: () => false },
    updateSettingsPartial: async () => true,
  };
  bindSettingsAndMediaEvents(fakeApp);

  const syncedBlue = {
    mode: "auto_sync",
    role_id: role,
    source: "companion_sync",
    source_detail: "role_profile",
    source_version: "v-blue",
    etag: "etag-blue",
    has_image: true,
    image_url: "./api/avatar/character?v=etag-blue&role_id=" + encodeURIComponent(role),
    data_url: png,
  };
  boot({ avatar: syncedBlue, scene_snapshot: { place_id: "p1", character_layer: { avatar_url: png } } });
  assert.equal(store.state.resolvedAvatarSrc, png);
  assert.equal(store.state.avatar.source, "companion_sync");

  // 1. Transient unavailability (authorized image still has_image=true) preserves existing avatar
  apiClient.syncAvatar = async () => ({
    ok: false,
    reason: "temporary_unavailable",
    role_id: role,
    avatar: { ...syncedBlue, has_image: true },
  });
  syncBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(store.state.resolvedAvatarSrc, png, "Transient error with authorized avatar must preserve existing image");

  // 2. Late revocation belonging to a different role_id must NOT clear current role's avatar
  apiClient.syncAvatar = async () => ({
    ok: false,
    reason: "identity_unavailable",
    role_id: "另一位",
    avatar: { role_id: "另一位", has_image: false, source: "monogram", etag: "", image_url: "", data_url: "" },
  });
  syncBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(store.state.resolvedAvatarSrc, png, "Revocation for another role must not hide current role avatar");

  // 3. Revoked authorization for current role (ok=false, reason=identity_unavailable, has_image=false) immediately hides stale blue avatar
  apiClient.syncAvatar = async () => ({
    ok: false,
    reason: "identity_unavailable",
    role_id: role,
    avatar: { role_id: role, has_image: false, source: "monogram", etag: "", image_url: "", data_url: "" },
  });
  syncBtn.click();
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(store.state.resolvedAvatarSrc, "", "Revoked authorization must immediately clear resolvedAvatarSrc");
  assert.equal(store.state.avatar.has_image, false);
  assert.equal(store.state.avatar.source, "monogram");
  assert.equal(store.state.avatarState, "default");
  assert.equal(store.state.scene_snapshot.character_layer.avatar_url, "");
  assert.ok(toasts.some((x) => x.m.includes("授权已撤销")), `Expected revocation toast, got ${JSON.stringify(toasts)}`);
});

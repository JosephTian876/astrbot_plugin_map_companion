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

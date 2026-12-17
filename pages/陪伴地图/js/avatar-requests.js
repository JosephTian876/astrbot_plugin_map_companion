import { store } from "./state-store.js";
import { sameAvatarVersion } from "./avatar-state.js";

const channels = new Map();

// An upload and a mode switch share one writer. Reads may finish out of order,
// but only the most recent action in the current window may update controls.
export function writeAvatar(channel, target, action) {
  if (target !== store.target || target.scope !== "private" || !target.role_id || !target.world_id) return Promise.resolve(false);
  const previous = channels.get(channel);
  const token = { target };
  const active = () => store.target === target && channels.get(channel) === token;
  const before = previous?.target === target ? previous.done : Promise.resolve();
  const result = before.then(() => active() ? action(active) : false);
  token.done = result.catch(() => false);
  channels.set(channel, token);
  return result;
}

// Uploading a picture may also change the global mode. Advance an open form
// only when this write accounts for the whole intervening settings change.
export function receiveAvatarMode(app, result, key, mode) {
  const revision = result.config?.settings_revision;
  const session = app.settingsSession;
  const config = { [key]: mode };
  if (Number.isInteger(revision) && revision >= store.state.config.settings_revision) {
    config.settings_revision = revision;
    if (session?.target === store.target && revision === session.revision + 1) session.revision = revision;
  }
  store.applyLivePatch({ config }, "avatar_config");
}

export function readAvatar(channel) {
  const target = store.target;
  const previous = channels.get(channel);
  const key = { role: "avatar", user: "user_avatar", brand: "brand_icon" }[channel];
  const before = store.state[key];
  return () => target === store.target && channels.get(channel) === previous &&
    sameAvatarVersion(before, store.state[key]);
}

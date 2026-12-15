let segmenter;
export function roleMonogram(value) {
  const name = String(value || "").trim();
  if (!name || name === "你的伙伴") return "伴";
  if (typeof Intl.Segmenter !== "function") return Array.from(name)[0];
  segmenter ??= new Intl.Segmenter(undefined, { granularity: "grapheme" });
  return segmenter.segment(name)[Symbol.iterator]().next().value.segment;
}

// Bind local image requests to the same identity and revision as their metadata.
export function avatarBelongsTo(info, role, client) {
  if (!info || typeof info !== "object") return false;
  if (client !== undefined && "client_scope" in info && info.client_scope !== client) return false;
  if (info.role_id && info.role_id !== role) return false;
  return !(info.source_version || client && info.has_image) || !!role && info.role_id === role;
}

export function sameAvatarVersion(before, next) {
  return before === next || ["role_id", "client_scope", "mode", "source", "source_version", "etag", "has_image"]
    .every(key => (before?.[key] ?? "") === (next?.[key] ?? ""));
}

function imageUrl(info, role, user) {
  const raw = String(info.image_url || "").trim();
  if (!raw || info.source === "custom_url" || raw.startsWith("data:image/")) return raw;
  const path = raw.split(/[?#]/, 1)[0];
  if (!/^\.?\/api\/avatar\/(character|user)$/.test(path)) return "";
  if (!info.etag || !user && !role) return "";
  const params = new URLSearchParams(raw.split("?")[1]);
  if (!path.endsWith(user ? "/user" : "/character") ||
      params.has("role_id") && params.get("role_id") !== role ||
      params.has("source_version") && params.get("source_version") !== info.source_version ||
      params.has("v") && params.get("v") !== info.etag) return "";
  if (user && info.source_version) params.set("source_version", info.source_version);
  if (role && (!user || info.role_id)) params.set("role_id", role);
  params.set("v", info.etag);
  return path + "?" + params;
}

export function normalizeAvatar(info, prior, role, { user = false, dashboard = false, client } = {}) {
  const own = avatarBelongsTo(info, role, client);
  const mode = own && info.mode || prior?.mode || (user ? "auto_qq" : "auto_sync");
  const usable = own && info.has_image !== false && mode !== "initials" &&
    !["unavailable", "failed"].includes(info.refresh_status);
  if (!usable) {
    return {
      ...(own ? info : {}), mode, source: user ? "initials" : "monogram", has_image: false,
      image_url: "", user_avatar_url: "", data_url: "", etag: "", resolved: "",
    };
  }
  const same = !!info.etag && info.etag === prior?.etag && mode === prior.mode &&
    (info.source_version || "") === (prior.source_version || "") &&
    (!info.source || !prior.source || info.source === prior.source) && avatarBelongsTo(prior, role, client);
  const image = imageUrl(info, role, user);
  const data = String(info.data_url || (same && prior.data_url) || "").trim();
  const resolved = data || (!dashboard || info.source === "custom_url" ? image : "");
  return { ...info, mode, has_image: Boolean(info.has_image || resolved), image_url: image, data_url: data, resolved };
}

export function userAvatarPatch(data, prior, config, role, dashboard, client) {
  const info = data.user_avatar;
  const mode = data.user_avatar_mode || info?.mode || config.user_avatar_mode || "auto_qq";
  if (!("user_avatar" in data || "user_avatar_url" in data) && mode === prior.mode) return {};
  const { resolved, ...avatar } = normalizeAvatar({
    ...info, mode, image_url: data.user_avatar_url ?? info?.image_url,
  }, prior, role, { user: true, dashboard, client });
  return { user_avatar: avatar, resolvedUserAvatarSrc: resolved, config: { ...config, user_avatar_mode: avatar.mode } };
}

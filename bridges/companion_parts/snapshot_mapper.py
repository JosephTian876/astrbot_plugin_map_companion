"""Host snapshot aggregation, persona/mood mapping, reconciliation, and private-chat binding mixin."""

from __future__ import annotations

import copy
import time
from collections.abc import Callable, Mapping
from dataclasses import replace as _dc_replace
from typing import Any

from .. import diagnostics
from .helpers import (
    DEFAULT_ROLE_NAME,
    DEFAULT_SYNC_CAPABILITIES,
    _TIMEZONE_POLICY_KEYS,
    ExtensionWindow,
    PeerCallable,
    _json_safe_mapping,
    current_memory_target,
    discard_awaitable,
    extract_sleep_state,
    probe_callable,
    sanitize_daily_outfit,
    sanitize_outfit_text,
)


class SnapshotMapperMixin:
    """Host persona/profile probing, live mood extraction, companion snapshot mapping, and reconciliation."""

    def _probe_astrbot_native_persona(self) -> tuple[str, str]:
        """Read-only synchronous probe of AstrBot's native ``context.persona_manager`` (or legacy ``persona_mgr``)."""
        ctx = self._astrbot_context or getattr(self._plugin, "context", None)
        if ctx is None:
            return "", ""
        pmgr = getattr(ctx, "persona_manager", None) or getattr(ctx, "persona_mgr", None)
        if pmgr is None:
            return "", ""

        def _extract_entry(entry: Any) -> tuple[str, str]:
            if entry is None:
                return "", ""
            if isinstance(entry, Mapping):
                nm = str(entry.get("name") or entry.get("persona_id") or "").strip()
                pr = str(entry.get("prompt") or entry.get("system_prompt") or "").strip()
                return nm, pr
            nm = str(getattr(entry, "persona_id", "") or getattr(entry, "name", "") or "").strip()
            pr = str(getattr(entry, "system_prompt", "") or getattr(entry, "prompt", "") or "").strip()
            return nm, pr

        candidates: list[Any] = []
        default_id = str(getattr(pmgr, "default_persona", "") or "").strip()
        getter = getattr(pmgr, "get_persona_v3_by_id", None)
        if default_id and callable(getter):
            try:
                candidates.append(getter(default_id))
            except Exception:
                pass
        for attr in ("selected_default_persona_v3", "selected_default_persona"):
            val = getattr(pmgr, attr, None)
            if val is not None:
                candidates.append(val)
        for list_attr in ("personas_v3", "personas"):
            items = getattr(pmgr, list_attr, None)
            if isinstance(items, (list, tuple)):
                if default_id:
                    for it in items:
                        nm, _ = _extract_entry(it)
                        if nm == default_id:
                            candidates.append(it)
                for it in items:
                    nm, _ = _extract_entry(it)
                    if nm and nm.lower() != "default":
                        candidates.append(it)
                candidates.extend(items[:2])

        best_name, best_prompt = "", ""
        generic_default_prompt = "you are a helpful and friendly assistant."
        for cand in candidates:
            nm, pr = _extract_entry(cand)
            if not nm and not pr:
                continue
            is_generic_name = nm.lower() in ("", "default")
            is_generic_prompt = pr.lower().strip() == generic_default_prompt
            if not is_generic_name and pr and not is_generic_prompt:
                return nm[:48], pr[:4000]
            if not best_prompt and pr and not is_generic_prompt:
                best_name = "" if is_generic_name else nm[:48]
                best_prompt = pr[:4000]
            elif not best_name and not is_generic_name:
                best_name = nm[:48]
        return best_name, best_prompt

    @property
    def has_readonly_host(self) -> bool:
        return self._reader is not None and self._reader.active()

    async def refresh_readonly_role(
        self,
        *,
        user_id: str = "",
        role_id: str = "",
        window_id: str = "",
    ) -> dict[str, Any]:
        """A role response is meaningful only while its originating host is still current."""
        reader = self._reader
        if reader is None:
            return {}
        result = await reader.refresh(user_id, role_id, window_id)
        if reader is not self._reader or not result:
            return {}
        return result

    def _readonly_projection(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
        reader = self._reader
        target = current_memory_target() or {}
        if not reader or target.get("scope") == "group":
            return {}
        return reader.read(
            user_id or str(target.get("user_id") or ""),
            role_id,
            str(target.get("window_id") or target.get("session_id") or ""),
        )

    def get_connected_role_profile(self) -> dict[str, Any]:
        """Dynamically pull connected character's name, persona, city & private-chat binding."""
        api = self._available_api()
        if isinstance(api, ExtensionWindow):
            self._window_target()
        if api is not None and not self._reader and self._role_profile_cache_ttl_s > 0:
            with self._cache_lock:
                cached = self._role_profile_cache
            if (
                cached is not None
                and cached[0] == id(api)
                and cached[1] == bool(self.is_connected)
                and (time.monotonic() - cached[2]) < self._role_profile_cache_ttl_s
            ):
                return copy.deepcopy(cached[3])
        profile: dict[str, Any] = {
            "connected": bool(self.is_connected or api is not None),
            "native_persona_available": False,
            "persona_source": "private_companion" if (self.is_connected or api is not None) else "default",
            "role_id": "",
            "role_name": "",
            "persona_text": "",
            "appearance_hint": "",
            "city": "",
            "world_hint": "",
            "timezone_mode": "",
            "effective_role_timezone": "",
            "private_chat_binding": {
                "bound": bool(self.is_connected),
                "platform_label": "私聊会话",
                "badge_label": "已自动绑定私聊会话" if self.is_connected else "",
            },
        }
        if self._reader:
            projected = self._readonly_projection()
            profile.update(
                connected=bool(projected),
                role_name=projected.get("role_name", ""),
                role_id=projected.get("role_id", ""),
                city=projected.get("city", ""),
                effective_role_timezone=projected.get("effective_timezone", ""),
                timezone_mode=projected.get("timezone_mode", ""),
                private_chat_binding={"bound": False, "platform_label": "只读", "badge_label": ""},
            )
            return profile
        if isinstance(api, ExtensionWindow) and not self._window_target():
            profile.update(connected=False, private_chat_binding={"bound": False})
            return profile
        if api is None:
            native_name, native_prompt = self._probe_astrbot_native_persona()
            if native_name or native_prompt:
                profile["role_name"] = native_name
                profile["persona_text"] = native_prompt
                profile["persona"] = native_prompt
                profile["native_persona_available"] = True
                profile["persona_source"] = "astrbot_native_persona"
            return profile

        def _norm_tz_mode(raw: Any) -> str:
            val = str(raw or "").strip().lower()
            return val if val in ("follow_user", "role_city") else ""

        caps = self._peer(api)
        ids = self._identity_kwargs(api)

        def _probe_call(pc: PeerCallable | None, **kwargs: Any) -> Any:
            if pc is None:
                return None
            filtered = pc.filter_kwargs({k: v for k, v in kwargs.items() if v})
            if pc.missing_required(0, filtered):
                return None
            try:
                res = pc.call(**filtered)
            except Exception as exc:
                diagnostics.logger.debug("Role profile probe %s skipped: %s", pc.name, type(exc).__name__)
                return None
            return None if discard_awaitable(res) else res

        # 1. Explicit helper methods if exposed by host API (legacy hosts)
        res = _probe_call(caps.first(("get_role_profile", "get_active_role_profile", "get_persona_profile")), **ids)
        if isinstance(res, Mapping):
            profile["role_name"] = str(res.get("name") or res.get("role_name") or res.get("display_name") or "").strip()
            profile["persona_text"] = str(res.get("persona") or res.get("persona_text") or res.get("bio") or res.get("description") or "").strip()
            app_hint = str(
                res.get("appearance_hint")
                or res.get("image_identity_hint")
                or res.get("appearance_points")
                or res.get("appearance")
                or ""
            ).strip()
            if app_hint:
                profile["appearance_hint"] = app_hint[:360]
            profile["city"] = str(res.get("city") or res.get("location") or "").strip()
            profile["world_hint"] = str(res.get("world") or res.get("setting") or "").strip()
            profile["timezone_mode"] = _norm_tz_mode(res.get("timezone_mode") or res.get("role_timezone_mode"))
            profile["effective_role_timezone"] = str(res.get("effective_role_timezone") or res.get("role_timezone") or "").strip()
            if res.get("platform_label"):
                profile["private_chat_binding"]["platform_label"] = str(res["platform_label"]).strip()
            binding = res.get("private_chat_binding")
            if isinstance(binding, Mapping):
                profile["private_chat_binding"] = {
                    "bound": binding.get("bound") is True,
                    "platform": str(binding.get("platform") or "")[:40],
                    "platform_label": str(binding.get("platform_label") or "私聊会话")[:60],
                    "badge_label": str(binding.get("badge_label") or "")[:80],
                }

        # 2. Plan-A single-source timezone policy (``companion.timezone-policy.v1``) + snapshot identity
        if not profile["timezone_mode"]:
            tz_res = _probe_call(caps.first(("get_timezone_policy", "get_role_timezone_policy")), user_id=ids.get("user_id", ""))
            if isinstance(tz_res, Mapping):
                profile["timezone_mode"] = _norm_tz_mode(tz_res.get("timezone_mode") or tz_res.get("role_timezone_mode"))
                if not profile["effective_role_timezone"]:
                    profile["effective_role_timezone"] = str(tz_res.get("effective_role_timezone") or tz_res.get("role_timezone") or "").strip()
        if not profile["role_name"] or not profile["timezone_mode"] or not profile["role_id"] or not profile["persona_text"] or not profile["appearance_hint"]:
            snap_res = _probe_call(caps.get("get_companion_snapshot"), **ids)
            if isinstance(snap_res, Mapping):
                host_rid = str(snap_res.get("role_id") or "").strip()
                if host_rid:
                    profile["role_id"] = host_rid[:64]
                    try:
                        self.bind_role_id_mapping(host_rid)
                    except Exception:
                        pass
                if not profile["role_name"]:
                    profile["role_name"] = str(snap_res.get("role_name") or "").strip()
                if not profile["appearance_hint"]:
                    rs_sub = snap_res.get("role_state") if isinstance(snap_res.get("role_state"), Mapping) else {}
                    rp_sub = snap_res.get("role_profile") if isinstance(snap_res.get("role_profile"), Mapping) else {}
                    snap_app = ""
                    for box in (snap_res, rp_sub, rs_sub):
                        for key in ("appearance_hint", "image_identity_hint", "appearance_points"):
                            cand = str(box.get(key) or "").strip()
                            if cand:
                                snap_app = cand
                                break
                        if snap_app:
                            break
                        if isinstance(box.get("appearance"), str) and box["appearance"].strip():
                            snap_app = box["appearance"].strip()
                            break
                    if snap_app:
                        profile["appearance_hint"] = snap_app[:360]
                if not profile["persona_text"]:
                    snap_persona = str(
                        snap_res.get("persona_text")
                        or snap_res.get("persona_prompt")
                        or snap_res.get("persona_summary")
                        or snap_res.get("persona")
                        or ""
                    ).strip()
                    if snap_persona:
                        profile["persona_text"] = snap_persona[:4000]
                        profile["persona"] = profile["persona_text"]
                        profile["persona_source"] = "companion_snapshot"
                if not profile["city"]:
                    profile["city"] = str(snap_res.get("city") or snap_res.get("location") or "").strip()
                if not profile["world_hint"]:
                    profile["world_hint"] = str(snap_res.get("world_hint") or snap_res.get("world") or "").strip()
                snap_binding = snap_res.get("private_chat_binding")
                if isinstance(snap_binding, Mapping) and not profile["private_chat_binding"].get("bound"):
                    profile["private_chat_binding"] = {
                        "bound": snap_binding.get("bound") is True,
                        "platform": str(snap_binding.get("platform") or "")[:40],
                        "platform_label": str(snap_binding.get("platform_label") or "私聊会话")[:60],
                        "badge_label": str(snap_binding.get("badge_label") or "")[:80],
                    }
                nested_tz = snap_res.get("timezone_policy") if isinstance(snap_res.get("timezone_policy"), Mapping) else {}
                if not profile["timezone_mode"]:
                    profile["timezone_mode"] = _norm_tz_mode(
                        snap_res.get("timezone_mode") or snap_res.get("role_timezone_mode") or nested_tz.get("timezone_mode")
                    )
                if not profile["effective_role_timezone"]:
                    profile["effective_role_timezone"] = str(
                        snap_res.get("effective_role_timezone")
                        or snap_res.get("role_timezone")
                        or nested_tz.get("effective_role_timezone")
                        or nested_tz.get("role_timezone")
                        or ""
                    ).strip()

        # 3. Graceful fallback to AstrBot native persona_manager if host snapshot omitted persona_text
        if not profile["persona_text"]:
            native_name, native_prompt = self._probe_astrbot_native_persona()
            if native_prompt:
                profile["persona_text"] = native_prompt
                profile["persona"] = native_prompt
                profile["native_persona_available"] = True
                profile["persona_source"] = "astrbot_native_fallback"
            if not profile["role_name"] and native_name:
                profile["role_name"] = native_name

        if self._role_profile_cache_ttl_s > 0:
            with self._cache_lock:
                self._role_profile_cache = (id(api), bool(self.is_connected), time.monotonic(), copy.deepcopy(profile))
        return profile

    def get_live_mood(
        self,
        user_id: str = "",
        role_id: str = "",
        *,
        _skip_snapshot_probe: bool = False,
    ) -> dict[str, Any] | None:
        """Pull secret-free live companion mood from ``private_companion`` (zero hard dependency)."""
        api = self._available_api()
        if api is None:
            return None

        if self._reader:
            return self._readonly_projection(user_id, role_id).get("mood")
        if isinstance(api, ExtensionWindow):
            target = self._window_target(role_id=role_id, user_id=user_id)
            if not target or "role_context.read" not in target["capabilities"]:
                return None
        req_uid = str(user_id or "").strip()
        req_rid = str(role_id or "").strip()
        with self._cache_lock:
            mood_cache_key = (id(api), req_uid, req_rid, bool(_skip_snapshot_probe), self._mood_cache_epoch)
            hit = self._mood_cache.get(mood_cache_key) if self._mood_cache_ttl_s > 0 else None
        if hit is not None and (time.monotonic() - hit[0]) < self._mood_cache_ttl_s:
            return copy.deepcopy(hit[1])

        def _store_mood(res: dict[str, Any] | None) -> dict[str, Any] | None:
            if self._mood_cache_ttl_s > 0:
                with self._cache_lock:
                    if len(self._mood_cache) > 64:
                        self._mood_cache.clear()
                    self._mood_cache[mood_cache_key] = (time.monotonic(), copy.deepcopy(res))
            return res

        def _normalize_axes(raw_axes: Any) -> dict[str, float]:
            if not isinstance(raw_axes, Mapping):
                return {}
            out: dict[str, float] = {}
            alias_pairs = (
                ("joy", ("joy", "happy", "happiness", "喜")),
                ("anger", ("anger", "annoyed", "怒")),
                ("sadness", ("sadness", "sorrow", "sad", "哀")),
                ("fear", ("fear", "anxious", "anxiety", "惧")),
            )
            for canonical, keys in alias_pairs:
                for k in keys:
                    if k in raw_axes and raw_axes[k] is not None:
                        try:
                            val = float(raw_axes[k])
                            if val == val:  # finite check
                                out[canonical] = round(val, 2)
                                break
                        except (TypeError, ValueError):
                            pass
            return out

        def _extract_mood(payload: Any) -> dict[str, Any] | None:
            if not isinstance(payload, Mapping):
                return None
            nested = payload.get("mood")
            role_state = payload.get("role_state") if isinstance(payload.get("role_state"), Mapping) else {}
            src: Mapping[str, Any] = nested if isinstance(nested, Mapping) else payload
            label = str(
                src.get("mood_label")
                or src.get("label")
                or payload.get("mood_label")
                or role_state.get("mood_label")
                or ""
            ).strip()
            summary = str(
                src.get("mood_summary")
                or src.get("summary")
                or payload.get("mood_summary")
                or role_state.get("mood_summary")
                or role_state.get("mood_text")
                or ""
            ).strip()
            axes = _normalize_axes(
                src.get("mood_axes")
                or src.get("axes")
                or payload.get("mood_axes")
                or role_state.get("mood_axes")
            )
            mood_key = str(
                (src.get("mood") if isinstance(src.get("mood"), str) else "")
                or src.get("mood_key")
                or src.get("dominant_axis")
                or (role_state.get("mood") if isinstance(role_state.get("mood"), str) else "")
                or role_state.get("dominant_axis")
                or ""
            ).strip().lower()
            intensity = src.get("intensity")
            if intensity is None:
                intensity = payload.get("intensity")
            if intensity is None:
                intensity = role_state.get("mood_intensity") if role_state.get("mood_intensity") is not None else role_state.get("intensity")
            baseline = src.get("baseline")
            if baseline is None:
                baseline = payload.get("baseline")
            if baseline is None:
                baseline = role_state.get("mood_baseline")
            updated_at = str(
                src.get("updated_at")
                or payload.get("updated_at")
                or role_state.get("updated_at")
                or ""
            ).strip() or None
            if not (label or summary or axes or mood_key):
                return None
            if not mood_key and axes:
                top_axis = max(axes.items(), key=lambda kv: kv[1])[0]
                mood_key = {
                    "joy": "happy",
                    "anger": "annoyed",
                    "sadness": "sad",
                    "fear": "anxious",
                }.get(top_axis, "calm")
            if not label:
                label = {
                    "happy": "开心",
                    "warm": "暖意",
                    "calm": "平静",
                    "sad": "低落",
                    "anxious": "轻颤",
                    "annoyed": "微烦",
                    "focused": "专注",
                    "smile": "微甜",
                    "shy": "轻赧",
                    "thinking": "沉思",
                }.get(mood_key, "平静")
            return {
                "synced": True,
                "source": "companion_live",
                "mood": mood_key or "calm",
                "mood_label": label[:24],
                "mood_summary": summary[:280],
                "mood_axes": axes,
                "baseline": baseline,
                "intensity": intensity,
                "updated_at": updated_at,
                "manual_override": False,
            }

        caps = self._peer(api)
        ids = self._identity_kwargs(api, user_id=user_id, role_id=role_id)
        mood_method_names = (
            ("get_companion_mood", "get_live_mood", "get_role_profile")
            if _skip_snapshot_probe
            else ("get_companion_mood", "get_live_mood", "get_companion_snapshot", "get_role_profile")
        )
        public_mood_sources = caps.available(mood_method_names)
        for pc in public_mood_sources:
            if pc.name == "get_companion_snapshot":
                raw = self.get_companion_snapshot(user_id=ids.get("user_id", ""), role_id=ids.get("role_id", ""))
                parsed = _extract_mood(raw)
                if parsed is not None:
                    return _store_mood(parsed)
                continue
            filtered = pc.filter_kwargs(ids)
            if pc.missing_required(0, filtered):
                continue
            try:
                raw = pc.call(**filtered)
            except Exception as exc:
                diagnostics.logger.debug("Live mood probe %s skipped: %s", pc.name, type(exc).__name__)
                continue
            if discard_awaitable(raw):
                continue
            parsed = _extract_mood(raw)
            if parsed is not None:
                return _store_mood(parsed)
        return _store_mood(None)

    def _resolve_bound_identity(self, api: Any, *, user_id: str = "", role_id: str = "") -> tuple[str, str]:
        """Deterministically resolve ``(user_id, role_id)`` so host snapshots never fall back on blank args."""
        if isinstance(api, ExtensionWindow):
            target = self._window_target(role_id=role_id, user_id=user_id)
            return (target["user_id"], target["role_id"]) if target else ("", "")
        event = current_memory_target() or {}
        eff_uid = str(user_id or event.get("user_id") or self._resolved_user_id or "").strip()
        req_rid = str(role_id or "").strip()
        eff_rid = self.resolve_host_role_id(req_rid) if req_rid else self.resolve_host_role_id("")
        if not eff_rid:
            eff_rid = str(self._resolved_role_id or "").strip()
        if not eff_rid:
            try:
                eff_rid = str(self.service.resolve_canonical_role_id(None) or "").strip()
            except Exception:
                eff_rid = ""

        return eff_uid, eff_rid

    @staticmethod
    def _invoke_with_identity(fn: Callable[..., Any] | PeerCallable, *, user_id: str, role_id: str) -> Any:
        """Invoke a host snapshot getter passing ``user_id`` / ``role_id`` exactly when its signature declares them."""
        pc = fn if isinstance(fn, PeerCallable) else PeerCallable.from_callable(getattr(fn, "__name__", "getter"), fn)
        wanted: dict[str, Any] = {}
        if user_id:
            wanted["user_id"] = user_id
        if role_id:
            wanted["role_id"] = role_id
        filtered = pc.filter_kwargs(wanted)
        if pc.missing_required(0, filtered):
            diagnostics.logger.debug("Host getter %s requires unsupported params; skipped", pc.name)
            return None
        res = pc.call(**filtered)
        return None if discard_awaitable(res) else res

    def get_companion_snapshot(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
        """Dynamically pull a secret-free companion snapshot (owner identity, schedule, sleep, timezone, mood).

        ZERO hardcoded QQ IDs, ZERO hard imports, 100% standalone-safe when
        ``astrbot_plugin_private_companion`` is absent.
        """
        api = self._available_api()
        snap: dict[str, Any] = {
            "connected": bool(self.is_connected or api is not None),
            "user_id": "",
            "role_id": "",
            "host_role_id": "",
            "map_role_id": "",
            "role_name": "",
            "user_avatar_url": "",
            "active_schedule": "",
            "schedule_title": "",
            "current_activity": "",
            "schedule_location": "",
            "schedule_slot_id": "",
            "sleep_status": "",
            "is_sleeping": False,
            "sleep_confirmed": False,
            "active_sleep_execution": None,
            "life_lease": None,
            "active_episode": None,
            "planned_wake_at": "",
            "effective_timezone": "",
            "timezone_mode": "",
            "active_calendar_item": None,
            "today_calendar_items": [],
            "role_state": {},
            "role_state_location": "",
            "role_state_busy": "",
            "weather": None,
            "mood": None,
            "today_outfit": "",
            "room_category": "",
            "outing_kind": "",
            "activity_kind": "",
            "room_hint": None,
            # Plan-A structured life signals (empty dicts when the host does not expose them)
            "daily_outfit": {},
            "last_dream": {},
            "body_clock": {},
            "timezone_policy": {},
            "mood_axes": {},
            "appearance_hint": "",
            "ui_theme": "",
        }
        if api is None:
            return snap

        if self._reader:
            projected = self._readonly_projection(user_id, role_id)
            if not projected:
                return {**snap, "connected": False, "available": False}
            snap.update(projected, connected=True, available=True)
            snap["host_role_id"] = snap["role_id"]
            snap["map_role_id"] = role_id or self._reader.primary
            snap["is_sleeping"] = bool(extract_sleep_state(snap)["is_sleeping"])
            return snap
        grant = self._window_target(role_id=role_id, user_id=user_id) if isinstance(api, ExtensionWindow) else None
        if isinstance(api, ExtensionWindow) and (not grant or "role_context.read" not in grant["capabilities"]):
            return {**snap, "connected": False, "available": False}
        generation = self._host_generation
        req_uid = str(user_id or "").strip()
        req_rid = str(role_id or "").strip()
        cache_key = (id(api), req_uid, req_rid)
        with self._cache_lock:
            epoch = self._snapshot_cache_epoch
            hit = self._snapshot_cache.get(cache_key) if self._snapshot_cache_ttl_s > 0 else None
        if hit is not None and (time.monotonic() - hit[0]) < self._snapshot_cache_ttl_s:
            return copy.deepcopy(hit[1])

        eff_user_id, eff_role_id = self._resolve_bound_identity(api, user_id=user_id, role_id=role_id)
        eff_key = (id(api), eff_user_id, eff_role_id)
        if self._snapshot_cache_ttl_s > 0 and eff_key != cache_key:
            with self._cache_lock:
                hit = self._snapshot_cache.get(eff_key)
            if hit is not None and (time.monotonic() - hit[0]) < self._snapshot_cache_ttl_s:
                return copy.deepcopy(hit[1])
        if eff_user_id:
            snap["user_id"] = eff_user_id

        def _merge_structured(raw: Mapping[str, Any]) -> None:
            for key in ("daily_outfit", "last_dream", "body_clock"):
                if not snap[key] and isinstance(raw.get(key), Mapping):
                    snap[key] = _json_safe_mapping(raw[key])
            # Plan-A ``today_outfit`` may already be the structured daily-outfit record ({local_date, summary, image_id})
            if not snap["daily_outfit"] and isinstance(raw.get("today_outfit"), Mapping):
                snap["daily_outfit"] = _json_safe_mapping(raw["today_outfit"])
            if not snap["timezone_policy"]:
                nested_tz = raw.get("timezone_policy")
                if isinstance(nested_tz, Mapping) and nested_tz:
                    tz_copy = _json_safe_mapping(nested_tz)
                    eff_tz = str(tz_copy.get("effective_role_timezone") or tz_copy.get("effective_timezone") or "").strip()
                    if eff_tz:
                        tz_copy.setdefault("effective_role_timezone", eff_tz)
                        tz_copy.setdefault("effective_timezone", eff_tz)
                    tz_mode = str(tz_copy.get("timezone_mode") or tz_copy.get("mode") or "").strip().lower()
                    if tz_mode:
                        tz_copy.setdefault("timezone_mode", tz_mode)
                        tz_copy.setdefault("mode", tz_mode)
                    snap["timezone_policy"] = tz_copy
                else:
                    spread = {k: raw[k] for k in _TIMEZONE_POLICY_KEYS if k in raw and raw[k] not in (None, "")}
                    if (
                        spread.get("timezone_mode")
                        or spread.get("effective_role_timezone")
                        or spread.get("effective_timezone")
                    ):
                        tz_copy = _json_safe_mapping(spread)
                        eff_tz = str(tz_copy.get("effective_role_timezone") or tz_copy.get("effective_timezone") or "").strip()
                        if eff_tz:
                            tz_copy.setdefault("effective_role_timezone", eff_tz)
                            tz_copy.setdefault("effective_timezone", eff_tz)
                        tz_mode = str(tz_copy.get("timezone_mode") or tz_copy.get("mode") or "").strip().lower()
                        if tz_mode:
                            tz_copy.setdefault("timezone_mode", tz_mode)
                            tz_copy.setdefault("mode", tz_mode)
                        snap["timezone_policy"] = tz_copy
            if not snap["mood_axes"]:
                mood_obj = raw.get("mood") if isinstance(raw.get("mood"), Mapping) else {}
                axes_src = raw.get("mood_axes") if isinstance(raw.get("mood_axes"), Mapping) else mood_obj.get("mood_axes")
                if isinstance(axes_src, Mapping):
                    axes: dict[str, float] = {}
                    for k, v in axes_src.items():
                        if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
                            axes[k] = float(v)
                    snap["mood_axes"] = axes

        def _merge_mapping(raw: Any) -> None:
            if not isinstance(raw, Mapping) or raw.get("ok") is False or raw.get("available") is False:
                return
            if grant:
                for key in ("user_id", "role_id", "window_id", "account_id"):
                    if raw.get(key) and grant[key] != raw[key]:
                        return
                for key in self._CALENDAR_FIELDS:
                    if key in raw:
                        snap[key] = raw[key]
                items = raw.get("today_calendar_items")
                if "calendar_complete" in raw and (
                    not isinstance(items, list) or len(items) > 48 or not all(isinstance(i, Mapping) for i in items)
                ):
                    snap["calendar_complete"] = False
                snap["_calendar_binding"] = self._calendar_binding(grant)
            _merge_structured(raw)
            if not snap["user_id"]:
                for key in ("user_id", "owner_user_id", "owner_qq", "qq_id", "owner_id", "target_user_id"):
                    val = str(raw.get(key) or "").strip()
                    if val:
                        snap["user_id"] = val[:64]
                        break
            if not snap["role_id"]:
                val_r = str(raw.get("role_id") or "").strip()
                if val_r:
                    snap["role_id"] = val_r[:64]
            if not snap["role_name"]:
                val_rn = str(raw.get("role_name") or "").strip()
                if val_rn:
                    snap["role_name"] = val_rn[:80]
            if not snap["appearance_hint"]:
                rp_sub = raw.get("role_profile") if isinstance(raw.get("role_profile"), Mapping) else {}
                rs_sub_app = raw.get("role_state") if isinstance(raw.get("role_state"), Mapping) else {}
                for box in (raw, rp_sub, rs_sub_app):
                    for key in ("appearance_hint", "image_identity_hint", "appearance_points"):
                        cand_app = str(box.get(key) or "").strip()
                        if cand_app:
                            snap["appearance_hint"] = cand_app[:360]
                            break
                    if snap["appearance_hint"]:
                        break
                    if isinstance(box.get("appearance"), str) and box["appearance"].strip():
                        snap["appearance_hint"] = box["appearance"].strip()[:360]
                        break
            if not snap["ui_theme"]:
                app_obj = raw.get("appearance") if isinstance(raw.get("appearance"), Mapping) else {}
                raw_theme = str(
                    raw.get("ui_theme") or raw.get("theme") or app_obj.get("theme") or ""
                ).strip().lower()
                if raw_theme:
                    snap["ui_theme"] = raw_theme[:40]
            if not snap["user_avatar_url"]:
                for key in ("user_avatar_url", "owner_avatar_url"):
                    val = str(raw.get(key) or "").strip()
                    if val:
                        snap["user_avatar_url"] = val[:1024]
                        break
            if snap["active_sleep_execution"] is None and isinstance(raw.get("active_sleep_execution"), Mapping):
                snap["active_sleep_execution"] = dict(raw["active_sleep_execution"])
                if not snap["planned_wake_at"]:
                    snap["planned_wake_at"] = str(
                        snap["active_sleep_execution"].get("planned_wake_at")
                        or snap["active_sleep_execution"].get("wake_at")
                        or ""
                    ).strip()
            if snap["life_lease"] is None and isinstance(raw.get("life_lease"), Mapping) and raw["life_lease"]:
                snap["life_lease"] = _json_safe_mapping(raw["life_lease"])
            if snap["active_episode"] is None:
                raw_ep = raw.get("active_episode") or raw.get("life_episode")
                if isinstance(raw_ep, Mapping) and raw_ep:
                    snap["active_episode"] = _json_safe_mapping(raw_ep)
            if not snap["effective_timezone"]:
                tz_pol = raw.get("timezone_policy") if isinstance(raw.get("timezone_policy"), Mapping) else {}
                tz_val = str(
                    raw.get("effective_timezone")
                    or raw.get("effective_role_timezone")
                    or tz_pol.get("effective_timezone")
                    or tz_pol.get("effective_role_timezone")
                    or ""
                ).strip()
                if tz_val:
                    snap["effective_timezone"] = tz_val[:64]
            if not snap["timezone_mode"]:
                tz_pol = raw.get("timezone_policy") if isinstance(raw.get("timezone_policy"), Mapping) else {}
                tm_val = str(
                    raw.get("timezone_mode")
                    or raw.get("role_timezone_mode")
                    or tz_pol.get("timezone_mode")
                    or tz_pol.get("mode")
                    or ""
                ).strip().lower()
                if tm_val in ("follow_user", "role_city"):
                    snap["timezone_mode"] = tm_val
            if snap["active_calendar_item"] is None and isinstance(raw.get("active_calendar_item"), Mapping) and raw["active_calendar_item"]:
                act_cal = _json_safe_mapping(raw["active_calendar_item"])
                snap["active_calendar_item"] = act_cal
                cal_title = str(act_cal.get("title") or "").strip()
                if cal_title:
                    if not snap["schedule_title"]:
                        snap["schedule_title"] = cal_title[:160]
                    if not snap["active_schedule"]:
                        snap["active_schedule"] = cal_title[:160]
                if not snap["schedule_slot_id"]:
                    cal_id = str(act_cal.get("id") or act_cal.get("slot_id") or "").strip()
                    if cal_id:
                        snap["schedule_slot_id"] = cal_id[:64]
                if not snap["schedule_location"]:
                    cal_loc = str(act_cal.get("location") or act_cal.get("place_hint") or "").strip()
                    if cal_loc:
                        snap["schedule_location"] = cal_loc[:120]
                if not snap["room_category"] and act_cal.get("room_category"):
                    snap["room_category"] = str(act_cal.get("room_category") or "").strip().lower()[:32]
                if not snap["outing_kind"] and act_cal.get("outing_kind"):
                    snap["outing_kind"] = str(act_cal.get("outing_kind") or "").strip().lower()[:32]
                if not snap["activity_kind"] and act_cal.get("activity_kind"):
                    snap["activity_kind"] = str(act_cal.get("activity_kind") or "").strip().lower()[:32]
            if not snap["today_calendar_items"] and isinstance(raw.get("today_calendar_items"), (list, tuple)):
                snap["today_calendar_items"] = [
                    _json_safe_mapping(x) for x in raw["today_calendar_items"] if isinstance(x, Mapping)
                ][:48]
            raw_rs = raw.get("role_state") if isinstance(raw.get("role_state"), Mapping) else None
            if raw_rs:
                if not snap["role_state"]:
                    snap["role_state"] = _json_safe_mapping(raw_rs)
                if not snap["role_state_location"]:
                    rs_loc = str(raw_rs.get("location") or "").strip()
                    if rs_loc:
                        snap["role_state_location"] = rs_loc[:120]
                if not snap["role_state_busy"]:
                    rs_busy = str(raw_rs.get("busy") or "").strip()
                    if rs_busy:
                        snap["role_state_busy"] = rs_busy[:240]
                if not snap["room_category"] and raw_rs.get("room_category"):
                    snap["room_category"] = str(raw_rs.get("room_category") or "").strip().lower()[:32]
                if not snap["outing_kind"] and raw_rs.get("outing_kind"):
                    snap["outing_kind"] = str(raw_rs.get("outing_kind") or "").strip().lower()[:32]
                if not snap["activity_kind"] and raw_rs.get("activity_kind"):
                    snap["activity_kind"] = str(raw_rs.get("activity_kind") or "").strip().lower()[:32]
                if "energy" not in snap and raw_rs.get("energy") is not None:
                    snap["energy"] = raw_rs["energy"]
            if not snap["role_state_location"]:
                loc_val = str(raw.get("role_state_location") or raw.get("location") or "").strip()
                if loc_val:
                    snap["role_state_location"] = loc_val[:120]
            if not snap["role_state_busy"]:
                busy_val = str(raw.get("role_state_busy") or raw.get("busy") or "").strip()
                if busy_val:
                    snap["role_state_busy"] = busy_val[:240]
            if snap["weather"] is None and isinstance(raw.get("weather"), Mapping) and raw["weather"]:
                snap["weather"] = _json_safe_mapping(raw["weather"])
            if not snap["active_schedule"]:
                sched = raw.get("active_schedule") or raw.get("current_schedule") or raw.get("schedule")
                if isinstance(sched, Mapping):
                    snap["active_schedule"] = str(
                        sched.get("title") or sched.get("label") or sched.get("name") or sched.get("activity") or ""
                    ).strip()[:160]
                    if not snap["schedule_location"]:
                        snap["schedule_location"] = str(sched.get("location") or sched.get("place") or "").strip()[:120]
                    if not snap["schedule_slot_id"]:
                        snap["schedule_slot_id"] = str(sched.get("slot_id") or sched.get("id") or "").strip()[:64]
                    if not snap["room_category"] and sched.get("room_category"):
                        snap["room_category"] = str(sched.get("room_category") or "").strip().lower()[:32]
                    if not snap["outing_kind"] and sched.get("outing_kind"):
                        snap["outing_kind"] = str(sched.get("outing_kind") or "").strip().lower()[:32]
                elif isinstance(sched, str) and sched.strip():
                    snap["active_schedule"] = sched.strip()[:160]
            if not snap["schedule_title"]:
                val = str(raw.get("schedule_title") or "").strip()
                if val:
                    snap["schedule_title"] = val[:160]
            if not snap["current_activity"]:
                raw_act = raw.get("current_activity") or raw.get("activity")
                if isinstance(raw_act, Mapping):
                    snap["current_activity"] = str(
                        raw_act.get("title") or raw_act.get("label") or raw_act.get("activity") or raw_act.get("detail") or ""
                    ).strip()[:160]
                    if not snap["active_schedule"] and snap["current_activity"]:
                        snap["active_schedule"] = snap["current_activity"]
                    if not snap["schedule_location"]:
                        snap["schedule_location"] = str(
                            raw_act.get("location") or raw_act.get("place_name") or raw_act.get("place_id") or ""
                        ).strip()[:120]
                    if not snap["room_category"] and raw_act.get("room_category"):
                        snap["room_category"] = str(raw_act.get("room_category") or "").strip().lower()[:32]
                    if not snap["outing_kind"] and raw_act.get("outing_kind"):
                        snap["outing_kind"] = str(raw_act.get("outing_kind") or "").strip().lower()[:32]
                else:
                    val = str(raw_act or "").strip()
                    if val:
                        snap["current_activity"] = val[:160]
            if not snap["room_category"] and raw.get("room_category"):
                snap["room_category"] = str(raw.get("room_category") or "").strip().lower()[:32]
            if not snap["outing_kind"] and raw.get("outing_kind"):
                snap["outing_kind"] = str(raw.get("outing_kind") or "").strip().lower()[:32]
            if snap["room_hint"] is None and raw.get("room_hint") is not None:
                rh = raw.get("room_hint")
                if isinstance(rh, Mapping):
                    snap["room_hint"] = {
                        "room": str(rh.get("room") or rh.get("room_id") or "").strip()[:64],
                        "mood": str(rh.get("mood") or "").strip()[:32],
                        "surprise": str(rh.get("surprise") or "").strip()[:80],
                    }
                elif isinstance(rh, str) and rh.strip():
                    snap["room_hint"] = {"room": rh.strip()[:64], "mood": "", "surprise": ""}
            if not snap["schedule_location"]:
                val = str(raw.get("schedule_location") or "").strip()
                if val:
                    snap["schedule_location"] = val[:120]
            if not snap["schedule_slot_id"]:
                val = str(raw.get("schedule_slot_id") or "").strip()
                if val:
                    snap["schedule_slot_id"] = val[:64]
            raw_sleep = raw.get("sleep") if isinstance(raw.get("sleep"), Mapping) else None
            if not snap["sleep_status"]:
                val = str(
                    (raw_sleep.get("status") if raw_sleep else "")
                    or raw.get("sleep_status")
                    or raw.get("sleep_state")
                    or ""
                ).strip()
                if val:
                    snap["sleep_status"] = val[:48]
            if not snap["planned_wake_at"]:
                pw = str(
                    (raw_sleep.get("planned_wake_at") if raw_sleep else "")
                    or raw.get("planned_wake_at")
                    or ""
                ).strip()
                if pw:
                    snap["planned_wake_at"] = pw
            if any(
                type(source.get(field)) is bool
                for source in (raw_sleep or {}, raw)
                for field in ("is_sleeping", "sleeping")
            ):
                snap["sleep_confirmed"] = True
            if not snap["is_sleeping"] and bool(
                (raw_sleep.get("is_sleeping") if raw_sleep else False)
                or raw.get("is_sleeping")
                or raw.get("sleeping")
            ):
                snap["is_sleeping"] = True
            if snap["mood"] is None and isinstance(raw.get("mood"), Mapping):
                snap["mood"] = dict(raw["mood"])
                if "energy" not in snap and raw["mood"].get("energy") is not None:
                    snap["energy"] = raw["mood"]["energy"]
            if "energy" not in snap and raw.get("energy") is not None:
                snap["energy"] = raw.get("energy")
            if "upcoming_schedule" not in snap and isinstance(raw.get("upcoming_schedule"), list):
                snap["upcoming_schedule"] = [dict(x) for x in raw["upcoming_schedule"] if isinstance(x, Mapping)][:12]
            if not snap["today_outfit"]:
                raw_outfit = raw.get("today_outfit") or raw.get("daily_outfit") or raw.get("outfit")
                if isinstance(raw_outfit, Mapping):
                    outfit_parts = [
                        sanitize_outfit_text(raw_outfit.get(k), 180)
                        for k in ("name", "label", "summary", "description", "outfit", "top", "bottom", "outerwear", "accessories", "style")
                    ]
                    joined = "，".join(p for p in outfit_parts if p)
                    if joined:
                        snap["today_outfit"] = joined[:220]
                elif isinstance(raw_outfit, str) and raw_outfit.strip():
                    clean_today = sanitize_outfit_text(raw_outfit, 220)
                    if clean_today:
                        snap["today_outfit"] = clean_today

        # 1. Explicit public methods on host API (incl. vanilla upstream companion.readonly-context.v1!)
        caps = self._peer(api)
        snapshot_sources = caps.available(
            (
                "get_companion_snapshot",
                "get_role_context_snapshot",
                "get_active_schedule",
                "get_live_schedule",
                "get_owner_identity",
                "get_user_profile",
                "get_today_outfit",
            )
        )
        has_public_snapshot = any(
            pc.name in ("get_companion_snapshot", "get_role_context_snapshot") for pc in snapshot_sources
        )
        for pc in snapshot_sources:
            try:
                res = self._invoke_with_identity(pc, user_id=eff_user_id, role_id=eff_role_id)
                # If host rejected a map-local default alias (e.g. "companion" -> available=False / lease_ctx=None),
                # retry once with blank role_id so single-target hosts return their canonical subject_id cleanly.
                if (
                    pc.name == "get_companion_snapshot"
                    and eff_role_id
                    and isinstance(res, Mapping)
                    and res.get("available") is False
                    and not str(res.get("role_id") or "").strip()
                ):
                    try:
                        primary_map_rid = str(self.service.resolve_canonical_role_id(None) or "").strip()
                    except Exception:
                        primary_map_rid = ""
                    if eff_role_id == primary_map_rid and eff_role_id not in self._pc_to_map_role_id:
                        retry_res = self._invoke_with_identity(pc, user_id=eff_user_id, role_id="")
                        if isinstance(retry_res, Mapping) and (
                            retry_res.get("available") is not False or retry_res.get("role_id")
                        ):
                            res = retry_res
                _merge_mapping(res)
            except Exception as exc:
                diagnostics.logger.debug("Companion snapshot probe %s skipped: %s", pc.name, type(exc).__name__)

        if snap["mood"] is None:
            snap["mood"] = self.get_live_mood(
                user_id=user_id or snap["user_id"],
                role_id=role_id,
                _skip_snapshot_probe=has_public_snapshot,
            )

        # 3a. Public timezone policy fallback (works even when controller/app is not exposed!)
        if not snap["timezone_policy"] and caps is not None:
            tz_getter = caps.first(("get_timezone_policy", "get_role_timezone_policy"))
            if tz_getter is not None:
                try:
                    tz_res = self._invoke_with_identity(tz_getter, user_id=eff_user_id, role_id=eff_role_id)
                    if isinstance(tz_res, Mapping) and tz_res:
                        _merge_mapping({"timezone_policy": tz_res})
                except Exception as exc:
                    diagnostics.logger.debug("Public timezone_policy probe skipped: %s", type(exc).__name__)

        # Defensive sanitization: discard accidental stringified dict/list reprs in outfit fields
        snap["today_outfit"] = sanitize_outfit_text(snap.get("today_outfit"), 220)
        if isinstance(snap.get("daily_outfit"), Mapping) and snap["daily_outfit"]:
            snap["daily_outfit"] = (
                sanitize_daily_outfit(snap["daily_outfit"], fallback_text=snap["today_outfit"]) or {}
            )

        # Derive authoritative sleep boolean & wake time from structured fields
        sleep_info = extract_sleep_state(snap)
        snap["is_sleeping"] = bool(sleep_info["is_sleeping"])
        if sleep_info["planned_wake_at"] and not snap["planned_wake_at"]:
            snap["planned_wake_at"] = sleep_info["planned_wake_at"]
        if generation != self._host_generation or api is not self._host_api or epoch != self._snapshot_cache_epoch:
            return {"connected": False, "available": False, "reason": "host_changed"}
        if grant and (not api.current(grant) or not snap.get("role_id")):
            return {"connected": False, "available": False, "reason": "authorization_changed"}
        if snap["user_id"]:
            self._resolved_user_id = snap["user_id"]
        host_returned_rid = str(snap.get("role_id") or "").strip()
        if host_returned_rid:
            # Bind host canonical role_id <-> map world role_id cleanly (eliminates dual-row presence splits)
            hint_map_rid = (
                req_rid
                if (req_rid and req_rid != host_returned_rid and self.service.storage.list_worlds(req_rid))
                else ""
            )
            pc_rid, mapped_rid = self.bind_role_id_mapping(host_returned_rid, map_role_id=hint_map_rid)
            snap["host_role_id"] = pc_rid
            snap["map_role_id"] = mapped_rid
            self._resolved_role_id = pc_rid
        elif eff_role_id:
            snap["role_id"] = eff_role_id
            snap["host_role_id"] = eff_role_id
            snap["map_role_id"] = self.resolve_map_role_id(eff_role_id)
            self._resolved_role_id = eff_role_id
        # Enrich mood from role_state.mood_summary / top-level mood_axes when live mood missed it
        rs_mood_sum = str((snap.get("role_state") or {}).get("mood_summary") or "").strip()
        if rs_mood_sum or snap.get("mood_axes"):
            if isinstance(snap.get("mood"), dict):
                if rs_mood_sum and not str(snap["mood"].get("mood_summary") or "").strip():
                    snap["mood"]["mood_summary"] = rs_mood_sum[:240]
                if snap.get("mood_axes") and not snap["mood"].get("mood_axes"):
                    snap["mood"]["mood_axes"] = dict(snap["mood_axes"])
            elif snap.get("mood") is None:
                axes_dict = dict(snap.get("mood_axes") or {})
                mood_key = "calm"
                if axes_dict:
                    top_ax = max(axes_dict.items(), key=lambda kv: kv[1])[0]
                    mood_key = {
                        "joy": "happy",
                        "anger": "annoyed",
                        "sadness": "sad",
                        "sorrow": "sad",
                        "fear": "anxious",
                    }.get(top_ax, "calm")
                snap["mood"] = {
                    "synced": True,
                    "source": "companion_live",
                    "mood": mood_key,
                    "mood_label": {"happy": "开心", "annoyed": "微烦", "sad": "低落", "anxious": "轻颤"}.get(mood_key, "平静"),
                    "mood_summary": rs_mood_sum[:280],
                    "mood_axes": axes_dict,
                    "baseline": None,
                    "intensity": None,
                    "updated_at": None,
                    "manual_override": False,
                }

        if self._snapshot_cache_ttl_s > 0:
            ts = time.monotonic()
            frozen = copy.deepcopy(snap)
            with self._cache_lock:
                self._snapshot_cache[cache_key] = (ts, frozen)
                for alt_key in (
                    eff_key,
                    (id(api), str(snap.get("user_id") or "").strip(), str(snap.get("role_id") or "").strip()),
                    (id(api), str(snap.get("user_id") or "").strip(), str(snap.get("map_role_id") or "").strip()),
                ):
                    if alt_key != cache_key:
                        self._snapshot_cache[alt_key] = (ts, copy.deepcopy(frozen))
                while len(self._snapshot_cache) > 64:
                    self._snapshot_cache.pop(next(iter(self._snapshot_cache)), None)

        return snap

    def reconcile_from_host_snapshot(
        self,
        *,
        force: bool = False,
        min_interval_seconds: float = 60.0,
        snapshot: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Pull full CEP v1 companion snapshot and idempotently reconcile today's schedule & live presence."""
        if not self._is_enabled_fn():
            return {"reconciled": False, "reason": "disabled"}
        now_m = time.monotonic()
        if not force and snapshot is None and (now_m - self._last_reconcile_mono) < max(5.0, float(min_interval_seconds)):
            return {"reconciled": False, "reason": "throttled"}
        self._last_reconcile_mono = now_m

        if snapshot is not None:
            snap = dict(snapshot)
        else:
            self.invalidate_snapshot_cache()
            snap = self.get_companion_snapshot()
        if not snap or not snap.get("connected"):
            return {"reconciled": False, "reason": "disconnected"}

        host_rid = str(snap.get("host_role_id") or snap.get("role_id") or "").strip()
        map_rid = str(snap.get("map_role_id") or "").strip()
        if host_rid:
            _, bound_map = self.bind_role_id_mapping(host_rid, map_role_id=map_rid)
            map_rid = bound_map or map_rid
        if not map_rid:
            map_rid = self.resolve_map_role_id(host_rid)

        schedule_committed = 0
        raw_items = snap.get("today_calendar_items")
        if isinstance(raw_items, list) and (raw_items or "calendar_complete" in snap):
            result = self._commit_calendar({**snap, "items": raw_items}, role_id=map_rid, from_snapshot=True)
            if not result.get("accepted"):
                return {"reconciled": False, "reason": result.get("reason", "invalid_calendar")}
            schedule_committed = result["planned_legs"]

        presence_res: dict[str, Any] = {}
        reconciler = getattr(self.service, "reconcile_authoritative_host_presence", None)
        if callable(reconciler):
            try:
                reconciler_pc = probe_callable(self.service, "reconcile_authoritative_host_presence")
                if reconciler_pc is not None and reconciler_pc.accepts("allow_commute"):
                    presence_res = reconciler(role_id=map_rid, snapshot=snap, allow_commute=not force) or {}
                else:
                    presence_res = reconciler(role_id=map_rid, snapshot=snap) or {}
            except Exception as exc:
                diagnostics.logger.debug("Authoritative host presence reconcile skipped: %s", type(exc).__name__)

        return {
            "reconciled": True,
            "host_role_id": host_rid,
            "map_role_id": map_rid,
            "schedule_committed": schedule_committed,
            "presence_updated": bool(presence_res.get("updated")),
            "room_id": presence_res.get("room_id", ""),
            "place_id": presence_res.get("place_id", ""),
        }

    def get_private_chat_binding(self) -> dict[str, Any]:
        """Return platform-agnostic private-chat binding metadata for UI badges."""
        if isinstance(self._host_api, ExtensionWindow):
            target = self._window_target()
            permissions = self._host_api.permissions()
            granted = set(permissions.get("granted") or ())
            unavailable = set(permissions.get("unavailable") or ())
            required_defaults = DEFAULT_SYNC_CAPABILITIES - unavailable
            authorized = bool(target and granted)
            if not authorized:
                badge_label = "尚未授权私聊窗口"
            elif required_defaults and not required_defaults.issubset(granted):
                badge_label = "已部分授权私聊窗口"
            else:
                badge_label = "已授权的私聊窗口"
            activities = self._activity_summaries.get(target["window_id"]) if target else None
            rows = activities[1] if activities and target and activities[0] == target["authorization_version"] else []
            return {
                "permissions": permissions,
                "activities": copy.deepcopy(rows),
                "bound": bool(target),
                "authorized": authorized,
                "host_connected": bool(self.is_connected),
                "bridge_tier": self.bridge_tier,
                "platform_label": "私聊会话",
                "badge_label": badge_label,
            }
        info = self.get_connected_role_profile()
        out = dict(
            info.get("private_chat_binding")
            or {
                "bound": bool(self.is_connected),
                "platform_label": "私聊会话",
                "badge_label": "已自动绑定私聊会话" if self.is_connected else "",
            }
        )
        out.setdefault("bridge_tier", self.bridge_tier)
        out.setdefault("host_connected", bool(self.is_connected))
        out.setdefault("authorized", bool(self.is_connected))
        return out

    def sync_role_profile_from_host(self) -> dict[str, Any]:
        """Apply connected companion's real name onto generic default worlds automatically."""
        profile = self.get_connected_role_profile()
        if isinstance(self._host_api, ExtensionWindow):
            return profile
        real_name = str(profile.get("role_name") or "").strip()
        if real_name and real_name != DEFAULT_ROLE_NAME:
            cur_default = str(self.service.config.get("default_role_name") or "").strip()
            if not cur_default or cur_default == DEFAULT_ROLE_NAME:
                self.service.config["default_role_name"] = real_name
            try:
                _, world, _, _ = self.service.resolve_active_context()
                if not world.role_name or world.role_name == DEFAULT_ROLE_NAME:
                    self.service.storage.upsert_world(_dc_replace(world, role_name=real_name))
            except Exception:
                pass
        return profile

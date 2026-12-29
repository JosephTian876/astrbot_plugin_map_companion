"""Low-coupling WorldProvider & CEP v1/v2 bridge facade to ``astrbot_plugin_private_companion``.

Composes cohesive domain mixins under ``bridges/companion_parts/`` while re-exporting
every public and legacy symbol for 100% backward compatibility:

  - ``bridges.companion_parts.helpers``: schema constants, privacy lists, normalization & compaction
  - ``bridges.companion_parts.cep_v2_adapter``: CEP v1/v2 hooks, bus subscribers, permission hot-heal, external state
  - ``bridges.companion_parts.snapshot_mapper``: persona/profile, live mood, companion snapshot & reconciliation
  - ``bridges.companion_parts.location_context``: location state, CEP resonance context, 3D globe telemetry, visual brief
  - ``bridges.companion_parts.room_sync_bridge``: room hint, spatial interaction, bidirectional cottage room sync
  - ``bridges.companion_parts.media_bridge``: photo auto-pin, artifact backfill, photo delivery, external album sync
  - ``bridges.companion_parts.legacy_compat``: host register/unregister lifecycle & legacy WorldProvider callbacks
"""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from . import diagnostics
try:
    from ..core.services.role_scope import current_memory_target, current_scope
except ImportError:
    from core.services.role_scope import current_memory_target, current_scope
from .companion_parts.cep_v2_adapter import CepV2AdapterMixin
from .companion_parts.helpers import (  # noqa: F401
    CEP_ACTIVITY_SCHEMA,
    CEP_V1_EVENT_TOPICS,
    DEFAULT_SYNC_CAPABILITIES,
    EXTENSION_PERMISSIONS_CHANGED_TOPIC,
    EXTERNAL_PROACTIVE_SCHEMA,
    EXTERNAL_STATE_SCHEMA,
    HOST_FEATURE_METHODS,
    LOCATION_SCHEMA,
    PLUGIN_ID,
    ROOM_HINT_SCHEMA,
    ROOM_SYNC_ORIGINS,
    ROOM_SYNC_SCHEMA,
    SPATIAL_INTERACTION_SCHEMA,
    STATUS_SCHEMA,
    VISUAL_BRIEF_SCHEMA,
    _ALBUM_DEDUP_MAX_ENTRIES,
    _ALBUM_DEDUP_SETTING_KEY,
    _GROUP_ALLOWED_PROMPT_KEYS,
    _GROUP_FORBIDDEN_CONTEXT_KEYS,
    _OPTIONAL_PROVIDER_CALLBACKS,
    _TIMEZONE_POLICY_KEYS,
    _VISUAL_BRIEF_EXCLUDED_INTENTS,
    COMPANION_ID,
    ExtensionWindow,
    MapCompanionService,
    MapGatewayMount,
    MapSceneWhisperRouter,
    PeerCapabilities,
    RoleReader,
    _clean_text,
    _infer_spatial_extension,
    _json_safe_mapping,
    _peer_result_ok,
    _room_confirmed,
    _truncate_chars,
    active_star,
    compact_prompt_context,
    discard_awaitable,
    estimate_compact_tokens,
    normalize_room_sync_payload,
    normalize_spatial_interaction,
)
from .companion_parts.legacy_compat import LegacyCompatMixin
from .companion_parts.location_context import LocationContextMixin
from .companion_parts.media_bridge import (  # noqa: F401
    MediaBridgeMixin,
    invoke_external_album_image_registration,
)
from .companion_parts.room_sync_bridge import RoomSyncBridgeMixin
from .companion_parts.snapshot_mapper import SnapshotMapperMixin


class _CepV2DecisionPortAdapter:
    """Pure CEP v2 ``decision.infer`` adapter implementing the LayaDecisionPort interface.

    Zero ``sys.modules`` / ``controller`` reflection: routes strictly through the
    host's authorized CEP v2 ``decision_infer`` capability.
    """

    def __init__(self, bridge: "CompanionBridge") -> None:
        self._bridge = bridge

    @staticmethod
    def _is_group_scope() -> bool:
        mem_t = current_memory_target() or {}
        return str(mem_t.get("scope") or "").strip().lower() == "group"

    def _target_identity(self) -> tuple[str, str]:
        scoped_uid, scoped_role = current_scope()
        mem_t = current_memory_target() or {}
        mem_uid = "" if str(mem_t.get("scope") or "").strip().lower() == "group" else str(mem_t.get("user_id") or "").strip()
        rid = str(scoped_role or getattr(self._bridge, "_resolved_role_id", "") or "").strip()
        if not rid:
            try:
                rid = str(self._bridge.service._primary_role_id() or "").strip()
            except Exception:
                rid = ""
        # Never fall back to shared mutable `_resolved_user_id` so multi-user unbound calls
        # fail closed on `ambiguous_target` instead of impersonating another user.
        uid = str(scoped_uid or mem_uid or "").strip()
        return rid, uid

    def is_ready(self) -> bool:
        if self._is_group_scope():
            return False
        api = self._bridge._available_api()
        if api is None:
            return False
        if isinstance(api, ExtensionWindow):
            rid, uid = self._target_identity()
            grant = self._bridge._window_target(role_id=rid, user_id=uid)
            return bool(grant and "decision.infer" in grant.get("capabilities", ()) and hasattr(api, "decision_infer"))
        caps = self._bridge._peer(api)
        return bool(caps is not None and caps.get("decision_infer") is not None)

    @property
    def supports_multimodal(self) -> bool:
        return self.is_ready()

    async def _invoke_infer(self, request_payload: Mapping[str, Any]) -> dict[str, Any] | None:
        if self._is_group_scope():
            return None
        api = self._bridge._available_api()
        if api is None:
            return None
        fn = getattr(api, "decision_infer", None)
        if not callable(fn):
            return None
        call_kwargs: dict[str, Any] = {"request": dict(request_payload)}
        rid, uid = self._target_identity()
        if isinstance(api, ExtensionWindow):
            if rid:
                call_kwargs["role_id"] = rid
            if uid:
                call_kwargs["user_id"] = uid
        else:
            try:
                params = inspect.signature(fn).parameters
                accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                if rid and (accepts_var_kw or "role_id" in params):
                    call_kwargs["role_id"] = rid
                if uid and (accepts_var_kw or "user_id" in params):
                    call_kwargs["user_id"] = uid
            except (TypeError, ValueError):
                pass
        try:
            if inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(getattr(fn, "__call__", None)):
                res = await fn(**call_kwargs)
            else:
                res = await asyncio.to_thread(fn, **call_kwargs)
                if inspect.isawaitable(res):
                    res = await res
            return dict(res) if isinstance(res, Mapping) else None
        except Exception as exc:
            diagnostics.logger.debug("CEP v2 decision_infer call failed: %s", type(exc).__name__)
            return None

    async def ask_boolean(
        self,
        question_name: str,
        instructions: str = "",
        state: Any = None,
        *,
        true_criteria: str = "",
        false_criteria: str = "",
        logical_source: str = "map_companion.decision",
        timeout_seconds: float = 5.0,
    ) -> dict[str, Any]:
        # Support legacy 2-arg call (instructions, state) as well as Laya 3-arg (question_name, instructions, state)
        if state is None and not instructions and question_name:
            q_name, q_inst, q_state = "answer", question_name, {}
        elif state is None and isinstance(instructions, Mapping):
            q_name, q_inst, q_state = "answer", question_name, instructions
        else:
            q_name = str(question_name or "answer").strip() or "answer"
            q_inst = str(instructions or "")
            q_state = state
        state_str = q_state if isinstance(q_state, str) else json.dumps(q_state or {}, ensure_ascii=False, separators=(",", ":"), default=str)
        criteria: dict[str, str] = {}
        if true_criteria:
            criteria["true"] = str(true_criteria)
        if false_criteria:
            criteria["false"] = str(false_criteria)
        req: dict[str, Any] = {
            "head_id": str(logical_source or "map_companion.decision")[:64],
            "system_prompt": q_inst[:1200],
            "prompt": state_str[:3000],
            "json_schema": {
                "type": "object",
                "properties": {
                    q_name: {
                        "type": "boolean",
                        "description": q_inst[:400],
                        **({"criteria": criteria} if criteria else {}),
                    }
                },
            },
            "timeout_seconds": max(1.0, min(30.0, float(timeout_seconds or 5.0))),
            "purpose": str(logical_source or "extension_decision")[:64],
        }
        res = await self._invoke_infer(req)
        if not res:
            return {"status": "error"}
        parsed = res.get("parsed_json") if res.get("ok") else res.get("answers")
        if not isinstance(parsed, Mapping) and res.get("status") == "ok" and isinstance(res.get("answers"), Mapping):
            parsed = res.get("answers")
        if isinstance(parsed, Mapping):
            val = parsed.get(q_name, parsed.get("answer"))
            if isinstance(val, bool):
                return {"status": "ok", "answer": val}
            if isinstance(val, Mapping):
                if isinstance(val.get("value"), bool):
                    return {"status": "ok", "answer": bool(val["value"])}
                if isinstance(val.get("answer"), bool):
                    return {"status": "ok", "answer": bool(val["answer"])}
                for prob_key in ("noul", "probability"):
                    if val.get(prob_key) is not None:
                        try:
                            prob = float(val[prob_key])
                        except (TypeError, ValueError):
                            continue
                        if math.isfinite(prob):
                            return {"status": "ok", "answer": prob >= 0.5}
        return {"status": "error"}

    async def classify_questions(
        self,
        state: Any,
        questions: Mapping[str, Any],
        *,
        images: Sequence[Any] | None = None,
        logical_source: str = "map_companion.decision",
        timeout_seconds: float = 10.0,
    ) -> dict[str, Any]:
        props: dict[str, Any] = {}
        for qid, spec in (questions or {}).items():
            if isinstance(spec, Mapping):
                prop: dict[str, Any] = {
                    "type": str(spec.get("type") or "choice"),
                    "description": str(spec.get("instructions") or spec.get("description") or qid)[:400],
                }
                if isinstance(spec.get("criteria"), Mapping):
                    prop["criteria"] = {str(k): str(v) for k, v in spec["criteria"].items()}
                props[str(qid)] = prop
            else:
                props[str(qid)] = {
                    "type": "choice",
                    "description": str(getattr(spec, "instructions", qid))[:400],
                    **(
                        {"criteria": {str(k): str(v) for k, v in getattr(spec, "criteria").items()}}
                        if isinstance(getattr(spec, "criteria", None), Mapping)
                        else {}
                    ),
                }
        state_str = state if isinstance(state, str) else json.dumps(state or {}, ensure_ascii=False, separators=(",", ":"), default=str)
        req: dict[str, Any] = {
            "head_id": str(logical_source or "map_companion.decision")[:64],
            "prompt": state_str[:3000],
            "json_schema": {"type": "object", "properties": props},
            "images": list(images) if images else [],
            "timeout_seconds": max(1.0, min(30.0, float(timeout_seconds or 10.0))),
            "purpose": str(logical_source or "extension_decision")[:64],
        }
        res = await self._invoke_infer(req)
        if not res:
            return {"status": "error", "answers": {}}
        if res.get("ok") and isinstance(res.get("parsed_json"), Mapping):
            return {"status": "ok", "answers": dict(res["parsed_json"])}
        if res.get("status") == "ok" and isinstance(res.get("answers"), Mapping):
            return {"status": "ok", "answers": dict(res["answers"])}
        return {"status": "error", "answers": {}}

    async def ask(
        self,
        questions: Mapping[str, Any],
        state: Any = None,
        *,
        images: Sequence[Any] | None = None,
    ) -> dict[str, Any]:
        res = await self.classify_questions(state, questions, images=images)
        answers = res.get("answers")
        return dict(answers) if isinstance(answers, Mapping) else {}


def discover_private_companion_api(context: Any | None = None) -> Any | None:
    """Resolve the public API of the exact active host plugin."""
    return getattr(active_star(context, COMPANION_ID), "extension_api", None)


class CompanionBridge(
    CepV2AdapterMixin,
    SnapshotMapperMixin,
    LocationContextMixin,
    RoomSyncBridgeMixin,
    MediaBridgeMixin,
    LegacyCompatMixin,
):
    """Bridge connecting ``MapCompanionService`` to ``private_companion`` V2 / CEP v1 / CEP v2."""

    SNAPSHOT_CACHE_TTL_S: float = 3.0
    MOOD_CACHE_TTL_S: float = 5.0
    ROLE_PROFILE_CACHE_TTL_S: float = 45.0

    def __init__(
        self,
        service: MapCompanionService,
        *,
        plugin: object | None = None,
        astrbot_context: Any | None = None,
        is_enabled_fn: Callable[[], bool] | None = None,
        is_ready_fn: Callable[[], bool] | None = None,
        scene_art_bridge: Any | None = None,
        avatar_sync_fn: Callable[..., Any] | None = None,
    ) -> None:
        self.service = service
        self._plugin = plugin
        self._astrbot_context: Any | None = astrbot_context or getattr(plugin, "context", None)
        self._is_enabled_fn = is_enabled_fn or (lambda: bool(service.config.get("enabled", True)))
        self._is_ready_fn = is_ready_fn or (lambda: True)
        self._avatar_sync_fn: Callable[..., Any] | None = avatar_sync_fn
        if scene_art_bridge is None:
            # A standalone server may already own this service's image store.
            server_bridge = getattr(getattr(plugin, "web_server", None), "scene_art_bridge", None)
            if getattr(server_bridge, "service", None) is service:
                scene_art_bridge = server_bridge
        self._scene_art_bridge: Any | None = scene_art_bridge
        self._host_api: Any | None = None
        self._registration_id: str | None = None
        self._resolved_user_id: str = ""
        self._resolved_role_id: str = ""
        self._pc_to_map_role_id: dict[str, str] = {}
        self._map_to_pc_role_id: dict[str, str] = {}
        self._last_reconcile_mono: float = 0.0
        self._caps: PeerCapabilities | None = None
        self._accepted_callbacks: frozenset[str] = frozenset()
        self._sleep_listener_token: str = ""
        self._room_hint_listener_token: str = ""
        self._room_hint_unreg_name: str = ""
        # CEP v1 / v2 & Tier-0 vanilla readonly registration handles
        self._cep_mode: bool = False
        self._cep_v2_state_active: bool = False
        self._cep_v2_proactive_active: bool = False
        self._cep_v2_state_token: str = ""
        self._tier0_readonly_mode: bool = False
        self._cep_context_token: str = ""
        self._cep_event_tokens: list[tuple[str, str]] = []
        self._cep_gateway_token: str = ""
        self._cep_ui_card_token: str = ""
        self._gateway_mount: MapGatewayMount | None = None
        self._whisper_router: MapSceneWhisperRouter | None = None
        self._snapshot_cache_ttl_s: float = self.SNAPSHOT_CACHE_TTL_S
        self._mood_cache_ttl_s: float = self.MOOD_CACHE_TTL_S
        self._role_profile_cache_ttl_s: float = self.ROLE_PROFILE_CACHE_TTL_S
        self._snapshot_cache: dict[tuple[int, str, str], tuple[float, dict[str, Any]]] = {}
        self._snapshot_cache_epoch: int = 0
        self._mood_cache: dict[tuple[int, str, str, bool, int], tuple[float, dict[str, Any] | None]] = {}
        self._mood_cache_epoch: int = 0
        self._role_profile_cache: tuple[int, bool, float, dict[str, Any]] | None = None
        self._explicit_host_api: bool = False
        self._host_generation = 0
        self._reader: RoleReader | None = None
        self._connection_lock = threading.RLock()
        self._cache_lock = threading.RLock()
        self._window_keys: dict[tuple[str, str], tuple[Any, ...]] = {}
        self._state_leases: dict[str, tuple[str, float, str]] = {}
        self._activity_summaries: dict[str, tuple[str, list[dict[str, Any]]]] = {}
        self._room_sync_receipts: dict[tuple[str, str], dict[str, Any]] = {}
        self._reconciled_role_alias_pairs: set[tuple[str, str]] = set()
        self._globe_telemetry_cache: dict[tuple[str, str | None, str], tuple[float, int, dict[str, Any]]] = {}
        self._globe_telemetry_ttl_s: float = 20.0
        self._globe_refresh_tasks: dict[tuple[str, str | None, str], asyncio.Task[Any]] = {}
        self._cep_bg_tasks: set[asyncio.Task[Any]] = set()
        self._last_granted_capabilities: frozenset[str] = frozenset()
        self._last_permission_version: str = ""
        self._avatar_synced_grant_version: str = ""
        self._avatar_heal_backoff_until: float = 0.0
        self._avatar_heal_fail_streak: int = 0
        self._perm_heal_in_progress: bool = False
        self._perm_heal_rerun: bool = False

    def set_avatar_sync_fn(self, fn: Callable[..., Any] | None) -> None:
        """Bind async avatar sync callback invoked when ``role_identity.read`` becomes available."""
        self._avatar_sync_fn = fn

    def _resolve_avatar_sync_fn(self) -> Callable[..., Any] | None:
        if callable(self._avatar_sync_fn):
            return self._avatar_sync_fn
        bridge = getattr(self._plugin, "avatar_bridge", None)
        fn = getattr(bridge, "sync_from_companion", None)
        return fn if callable(fn) else None

    def invalidate_snapshot_cache(
        self,
        *,
        user_id: str | None = None,
        role_id: str | None = None,
    ) -> None:
        """Bump snapshot epoch and invalidate cached ``get_companion_snapshot`` entries."""
        with self._cache_lock:
            self._snapshot_cache_epoch += 1
            if user_id is None and role_id is None:
                self._snapshot_cache.clear()
                return
            uid = str(user_id or "").strip()
            rid = str(role_id or "").strip()
            drop = [
                key
                for key in list(self._snapshot_cache)
                if (key[1] == "" and key[2] == "")
                or (uid and key[1] in ("", uid))
                or (rid and key[2] in ("", rid))
            ]
            for key in drop:
                self._snapshot_cache.pop(key, None)

    def invalidate_mood_cache(self) -> None:
        """Bump write-epoch and clear cached ``get_live_mood`` entries."""
        with self._cache_lock:
            self._mood_cache_epoch += 1
            self._mood_cache.clear()

    def invalidate_role_profile_cache(self) -> None:
        """Invalidate cached ``get_connected_role_profile`` entry."""
        with self._cache_lock:
            self._role_profile_cache = None

    def clear_caches(self) -> None:
        """Clear all short-TTL bridge caches (useful on reconnect, unregister, and tests)."""
        with self._cache_lock:
            self._snapshot_cache_epoch += 1
            if self._reader is not None:
                self._reader.clear()
            self._snapshot_cache.clear()
            self._mood_cache_epoch += 1
            self._mood_cache.clear()
            self._role_profile_cache = None
            self._globe_telemetry_cache.clear()
            self._room_sync_receipts.clear()
        clear_wx = getattr(self.service, "clear_host_weather_cache", None)
        if callable(clear_wx):
            clear_wx()

    def bind_role_id_mapping(self, pc_role_id: str, map_role_id: str = "") -> tuple[str, str]:
        """Maintain a stable bidirectional mapping ``canonical PC role_id <-> map world role_id``."""
        pc_rid = str(pc_role_id or "").strip()[:64]
        if not pc_rid:
            return "", ""
        explicit_map = str(map_role_id or "").strip()[:64]
        if explicit_map and explicit_map != pc_rid:
            # Verify explicit_map is a canonical map role (or resolve it)
            map_rid = self.service.resolve_canonical_role_id(explicit_map)
        else:
            map_rid = self.service.resolve_canonical_role_id(pc_rid)
        if not map_rid:
            map_rid = pc_rid
        self._pc_to_map_role_id[pc_rid] = map_rid
        self._map_to_pc_role_id[map_rid] = pc_rid
        if pc_rid != map_rid:
            pair = (pc_rid, map_rid)
            reconciled_pairs = getattr(self, "_reconciled_role_alias_pairs", None)
            already_done = isinstance(reconciled_pairs, set) and pair in reconciled_pairs
            if not already_done:
                remember = getattr(self.service, "_remember_role_alias", None)
                if callable(remember):
                    try:
                        # Only persist alias when pc_rid does not own its own dedicated world
                        if not self.service.storage.list_worlds(pc_rid):
                            remember(pc_rid, map_rid)
                            reconcile_fn = getattr(self.service.storage, "reconcile_aliased_role_footprints", None)
                            if callable(reconcile_fn):
                                reconcile_fn(pc_rid, map_rid)
                        if isinstance(reconciled_pairs, set):
                            reconciled_pairs.add(pair)
                    except Exception as exc:
                        diagnostics.logger.debug("Persisting role_id alias %s -> %s skipped: %s", pc_rid, map_rid, type(exc).__name__)
        if not self._resolved_role_id or self._resolved_role_id == map_rid:
            self._resolved_role_id = pc_rid
        return pc_rid, map_rid

    def resolve_host_role_id(self, role_id: str = "") -> str:
        """Translate a map world ``role_id`` (e.g. ``companion``) into the bound canonical PC ``role_id``."""
        req = str(role_id or "").strip()
        if req:
            if req in self._pc_to_map_role_id:
                return req
            mapped = self._map_to_pc_role_id.get(req)
            if mapped:
                return mapped
            rev_fn = getattr(self.service, "resolve_alias_for_canonical_role", None)
            if callable(rev_fn):
                try:
                    persisted = str(rev_fn(req) or "").strip()
                    if persisted:
                        self._pc_to_map_role_id[persisted] = req
                        self._map_to_pc_role_id[req] = persisted
                        return persisted
                except Exception:
                    pass
            return req
        if self._resolved_role_id:
            return self._resolved_role_id
        try:
            canon = str(self.service.resolve_canonical_role_id(None) or "").strip()
            if canon:
                if canon in self._map_to_pc_role_id:
                    return self._map_to_pc_role_id[canon]
                rev_fn = getattr(self.service, "resolve_alias_for_canonical_role", None)
                if callable(rev_fn):
                    persisted = str(rev_fn(canon) or "").strip()
                    if persisted:
                        self._pc_to_map_role_id[persisted] = canon
                        self._map_to_pc_role_id[canon] = persisted
                        return persisted
        except Exception:
            pass
        return ""

    def resolve_map_role_id(self, role_id: str = "") -> str:
        """Translate a canonical PC ``role_id`` (e.g. ``role-3884...``) into the map world ``role_id``."""
        req = str(role_id or "").strip()
        if req and req in self._pc_to_map_role_id:
            return self._pc_to_map_role_id[req]
        return self.service.resolve_canonical_role_id(req or None)

    def attach_scene_art_bridge(self, scene_art_bridge: Any | None) -> None:
        self._scene_art_bridge = scene_art_bridge

    @staticmethod
    def _is_host_api_alive(api: Any | None) -> bool:
        """Liveness probe for connected ``private_companion`` API (detects hot-reload & termination)."""
        if api is None:
            return False
        bus = getattr(api, "extension_bus", None)
        if bus is not None:
            if bool(getattr(bus, "closed", False)):
                return False
            is_live_fn = getattr(bus, "is_live", None)
            if callable(is_live_fn):
                try:
                    if not bool(is_live_fn()):
                        return False
                except Exception:
                    return False
        if getattr(api, "_terminated", False) is True:
            return False
        return True

    def _discover_host(self) -> Any | None:
        if self._astrbot_context is None:
            return discover_private_companion_api()
        return discover_private_companion_api(self._astrbot_context)

    def _window_target(self, *, role_id: str = "", user_id: str = "") -> dict[str, Any] | None:
        api = self._host_api
        if not isinstance(api, ExtensionWindow):
            return None
        grant = api.target(role_id=role_id, user_id=user_id)
        key = tuple(grant.get(k) for k in ("authorization_version", "account_id", "role_id", "window_id"))
        slot_role = str(grant.get("role_id") or role_id or "").strip()
        slot_user = str(grant.get("user_id") or user_id or "").strip()
        slot = (slot_role, slot_user)
        changed_window = False
        with self._cache_lock:
            if not grant["ok"] and not slot_user:
                # Never evict valid per-user slots merely because an unscoped call hit ambiguous_target.
                if str(grant.get("reason") or "") != "ambiguous_target":
                    doomed_slots = [
                        s for s in list(self._window_keys)
                        if (not slot_role) or s[0] == slot_role
                    ]
                    for s in doomed_slots:
                        old_k = self._window_keys.pop(s, None)
                        old_wid = old_k[3] if isinstance(old_k, tuple) and len(old_k) >= 4 else None
                        if old_wid:
                            self._state_leases.pop(old_wid, None)
                            self._activity_summaries.pop(old_wid, None)
                        s_role, s_user = s
                        m_rid = self.resolve_map_role_id(s_role) if s_role else ""
                        for r_key in list(self._room_sync_receipts):
                            if r_key[0] == s_user and (not s_role or r_key[1] in (m_rid, s_role)):
                                self._room_sync_receipts.pop(r_key, None)
                        for g_key in list(self._globe_telemetry_cache):
                            if len(g_key) >= 3 and g_key[2] == s_user:
                                self._globe_telemetry_cache.pop(g_key, None)
                        changed_window = True
                    if doomed_slots:
                        self._resolved_user_id = ""
                        self._resolved_role_id = ""
                        self._last_reconcile_mono = 0.0
            else:
                prev_key = self._window_keys.get(slot)
                if prev_key != key:
                    self._window_keys[slot] = key
                    prev_wid = prev_key[3] if isinstance(prev_key, tuple) and len(prev_key) >= 4 else None
                    if prev_wid:
                        self._state_leases.pop(prev_wid, None)
                        self._activity_summaries.pop(prev_wid, None)
                    if prev_key is not None or not grant["ok"]:
                        if (
                            not grant["ok"]
                            or (
                                self._resolved_role_id == slot_role
                                and (not self._resolved_user_id or self._resolved_user_id == slot_user)
                            )
                        ):
                            self._resolved_user_id = ""
                            self._resolved_role_id = ""
                        map_rid = self.resolve_map_role_id(slot_role) if slot_role else ""
                        for r_key in list(self._room_sync_receipts):
                            if r_key[0] == slot_user and (not slot_role or r_key[1] in (map_rid, slot_role)):
                                self._room_sync_receipts.pop(r_key, None)
                        for g_key in list(self._globe_telemetry_cache):
                            if len(g_key) >= 3 and g_key[2] == slot_user and (not map_rid or g_key[1] in (map_rid, slot_role, None, "")):
                                self._globe_telemetry_cache.pop(g_key, None)
                        self._last_reconcile_mono = 0.0
                        changed_window = True
        if changed_window:
            self.invalidate_snapshot_cache()
            invalidator = getattr(self.service, "_memory_cache_invalidator", None)
            if callable(invalidator):
                invalidator()
        return grant if grant["ok"] else None

    def _available_api(self, explicit: Any = None) -> Any | None:
        if not self._is_enabled_fn() or self.service.config.get("enable_companion_bridge", True) is not True:
            return None
        if explicit is not None:
            return explicit
        if isinstance(self._host_api, ExtensionWindow):
            return self._host_api if self._host_api.is_active() else None
        if self._host_api is not None:
            if not self._explicit_host_api and self._astrbot_context is not None and self._discover_host() is not self._host_api:
                return None
            return self._host_api if self._is_host_api_alive(self._host_api) else None
        return None

    @property
    def is_connected(self) -> bool:
        if not self._is_enabled_fn() or self.service.config.get("enable_companion_bridge", True) is not True:
            return False
        if isinstance(self._host_api, ExtensionWindow):
            return self._host_api.registered and self._host_api.is_active()
        if self._reader is not None:
            return self._reader.connected
        has_binding = bool(
            self._host_api is not None
            and (
                self._registration_id
                or self._cep_context_token
                or self._cep_v2_state_active
                or self._cep_v2_proactive_active
                or self._cep_gateway_token
                or self._cep_event_tokens
                or self._cep_ui_card_token
                or self._tier0_readonly_mode
            )
        )
        if not has_binding:
            return False
        if not self._is_host_api_alive(self._host_api):
            return False
        if not self._explicit_host_api:
            live_api = self._discover_host()
            if live_api is not self._host_api:
                return False
        return True

    @property
    def is_authorized(self) -> bool:
        """True only when connected AND (for CEP v2 ExtensionWindow) bound with >= 1 granted capability."""
        if not self.is_connected:
            return False
        if isinstance(self._host_api, ExtensionWindow):
            target = self._window_target()
            return bool(target and target.get("capabilities"))
        return True

    @property
    def host_handles_context_injection(self) -> bool:
        """True ONLY when the connected host injects map context (False in Tier-0 vanilla readonly mode)."""
        if isinstance(self._host_api, ExtensionWindow):
            grant = self._window_target()
            return bool(
                grant
                and "external_state.write" in grant["capabilities"]
                and (self._state_current(grant) or self._cep_context_token)
            )
        return bool(
            self.is_connected
            and (self._cep_context_token or self._cep_v2_state_active or self._registration_id)
        )

    @property
    def cep_v2_active(self) -> bool:
        """True when connected with CEP v2 external-state or external-proactive primitives."""
        return bool(self.is_connected and (self._cep_v2_state_active or self._cep_v2_proactive_active))

    @property
    def tier0_readonly_active(self) -> bool:
        """True when linked to upstream vanilla private_companion via readonly snapshot fallback."""
        return bool(self.is_connected and self._tier0_readonly_mode)

    @property
    def bridge_tier(self) -> str:
        """Return active companion bridge tier: cep_v2 | cep_v1 | legacy_world_provider | tier0_readonly | standalone."""
        if not self.is_connected:
            return "standalone"
        if self._cep_v2_state_active or self._cep_v2_proactive_active:
            return "cep_v2"
        if self._cep_mode:
            return "cep_v1"
        if self._registration_id:
            return "legacy_world_provider"
        if self._tier0_readonly_mode:
            return "tier0_readonly"
        return "standalone"

    @property
    def gateway_mount(self) -> MapGatewayMount | None:
        """Return active map-owned CEP v1 ``/map`` gateway mount when registered."""
        return self._gateway_mount

    @property
    def cep_v1_active(self) -> bool:
        """True when connected through CEP v1 generic pure opt-in hooks."""
        return bool(self._cep_mode and self.is_connected)

    # ------------------------------------------------ Capability probing
    def _peer(self, api: Any | None = None) -> PeerCapabilities | None:
        """Resolve (and cache per host object) the probed capabilities of ``private_companion``."""
        target = self._available_api(api)
        if target is None:
            return None
        if self._caps is None or self._caps.owner is not target:
            self._caps = PeerCapabilities(target)
        return self._caps

    def _host_declared_capabilities(self, api: Any | None = None) -> dict[str, Any]:
        """Safely read ``api.capabilities()`` metadata (e.g. ``cep_primitives``, ``amap_proxy``)."""
        caps = self._peer(api)
        if caps is None:
            return {}
        cap_fn = caps.get("capabilities")
        if cap_fn is None or not cap_fn.can_call():
            return {}
        try:
            raw = cap_fn.call()
            if discard_awaitable(raw) or not isinstance(raw, Mapping):
                return {}
            return _json_safe_mapping(raw)
        except Exception as exc:
            diagnostics.logger.debug("Host capabilities() probe skipped: %s", type(exc).__name__)
            return {}

    def host_capabilities(self) -> dict[str, Any]:
        """Secret-free diagnostics of which Plan-A seams & CEP v1 primitives the connected host exposes."""
        caps = self._peer()
        if caps is None:
            return {
                "connected": False,
                "api_version": "",
                "features": {},
                "accepted_callbacks": [],
                "cep_primitives": [],
                "amap_proxy": False,
            }
        declared = self._host_declared_capabilities(caps.owner)
        declared_prims = declared.get("cep_primitives")
        cep_primitives = (
            [str(p) for p in declared_prims if isinstance(p, str)]
            if isinstance(declared_prims, list)
            else [
                name
                for name in ("record_external_album_image", "submit_extension_media_moment", "sync_room_state")
                if caps.has(name)
            ]
        )
        amap_proxy_ready = (
            bool(declared.get("amap_proxy")) if "amap_proxy" in declared else caps.has("world_map_amap_request")
        )
        return {
            "connected": bool(self.is_connected),
            "authorized": self.is_authorized,
            "bridge_tier": self.bridge_tier,
            "cep_v2_active": self.cep_v2_active,
            "tier0_readonly": self.tier0_readonly_active,
            "host_handles_context_injection": self.host_handles_context_injection,
            "api_version": caps.api_version or str(declared.get("api_version") or ""),
            "features": caps.features(HOST_FEATURE_METHODS),
            "accepted_callbacks": sorted(self._accepted_callbacks),
            "cep_primitives": cep_primitives,
            "amap_proxy": amap_proxy_ready,
        }

    def _identity_kwargs(self, api: Any, *, user_id: str = "", role_id: str = "") -> dict[str, str]:
        uid, rid = self._resolve_bound_identity(api, user_id=user_id, role_id=role_id)
        out: dict[str, str] = {}
        if uid:
            out["user_id"] = uid
        if rid:
            out["role_id"] = rid
        return out

    def get_laya_decision_port(self) -> Any | None:
        """Return a pure CEP v2 ``decision.infer`` adapter when host exposes ``decision_infer``."""
        adapter = _CepV2DecisionPortAdapter(self)
        return adapter if adapter.is_ready() else None

    # ---------------------------------------------------- Hook 1: Sync Status
    def companion_v2_status(self) -> dict[str, Any]:
        """STRICTLY synchronous status contract (``companion.provider-status.v1``).

        Never returns raw config, paths, API keys, or user data.
        """
        return {
            "schema": STATUS_SCHEMA,
            "plugin_id": PLUGIN_ID,
            "enabled": bool(self._is_enabled_fn()),
            "runtime_ready": bool(self._is_ready_fn()),
        }

"""Weak-coupled spatial memory bridge to ``astrbot_plugin_memory_companion``.

STRICT FTS DISCIPLINE (``pc_hook_contract.md`` Hook 6):
- ALL geographic fields (``source_surface``, ``geo_world_id``, ``geo_place_id``,
  ``geo_place_name``, ``geo_city``, ``geo_coords``) are stored STRICTLY in
  ``metadata`` — NEVER in ``tags``!
- Seamlessly degrades to local SQLite ``place_memories`` when
  ``memory_companion`` is not installed, enforcing ``visibility == "private_pair"``
  isolation in group scopes.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import sys
import threading
import time
import weakref
from collections.abc import Mapping
from typing import Any

from . import diagnostics

try:
    from ..core.map_service import MapCompanionService
    from ..core.services.role_scope import current_scope
    from ..core.world_models import PlaceNode
    from .peer_probe import PeerCapabilities, discard_awaitable
except ImportError:
    from core.map_service import MapCompanionService
    from core.services.role_scope import current_scope
    from core.world_models import PlaceNode
    from bridges.peer_probe import PeerCapabilities, discard_awaitable

SOURCE_PLUGIN_ID = "astrbot_plugin_map_companion"
SOURCE_SURFACE = "map_companion"
LOCATION_CACHE_TTL_SECONDS = 20.0
LOCATION_CACHE_MAX_ENTRIES = 64
DEFAULT_BRIDGE_READ_TIMEOUT = 1.8

MEMORY_PEER_FEATURE_METHODS: tuple[str, ...] = (
    "record_capsule",
    "record_shared_experience",
    "record_persona_life",
    "query_geo_memories",
    "search",
)


def _clean_str(value: Any, max_len: int = 240) -> str:
    text = " ".join(str(value or "").split()).strip()
    if len(text) <= max_len:
        return text
    return text[: max(1, max_len - 1)].rstrip() + "…"


VALID_GEO_EVENT_KINDS: frozenset[str] = frozenset({
    "footprint",
    "room_build",
    "photo_pin",
    "co_build_milestone",
    "wishlist",
})

_DURABLE_EVENT_KINDS: frozenset[str] = frozenset({
    "journey_milestone",
    "co_build_milestone",
    "memory_seal",
    "milestone",
})

_PLACEHOLDER_IDS: frozenset[str] = frozenset({
    "",
    "default",
    "self",
    "bot",
    "bot_self",
    "unknown",
    "role",
    "none",
    "null",
})


def build_geo_metadata(
    world_id: str,
    place: PlaceNode,
    *,
    room_id: str = "",
    room_name: str = "",
    event_kind: str = "",
) -> dict[str, Any]:
    """Construct the canonical ``metadata.geo_*`` payload (NEVER put in ``tags``!)."""
    meta: dict[str, Any] = {
        "source_surface": SOURCE_SURFACE,
        "geo_world_id": world_id,
        "geo_place_id": place.place_id,
        "geo_place_name": place.name,
        "geo_city": place.city,
        "geo_coords": [round(float(place.lat), 6), round(float(place.lng), 6)],
    }
    clean_room_id = str(room_id or "").strip()[:64]
    clean_room_name = str(room_name or "").strip()[:64]
    clean_event_kind = str(event_kind or "").strip().lower()[:32]
    if clean_room_id:
        meta["geo_room_id"] = clean_room_id
    if clean_room_name:
        meta["geo_room_name"] = clean_room_name
    if clean_event_kind in VALID_GEO_EVENT_KINDS:
        meta["geo_event_kind"] = clean_event_kind
    return meta


def discover_memory_companion_bridge() -> Any | None:
    """Weakly locate ``astrbot_plugin_memory_companion.main.get_memory_companion_bridge()``."""
    direct = sys.modules.get("astrbot_plugin_memory_companion.main")
    candidates = [direct] if direct is not None else []
    for mod_name, mod in list(sys.modules.items()):
        if mod is None or mod is direct:
            continue
        if not (mod_name.endswith(".main") or "memory_companion" in mod_name):
            continue
        if hasattr(mod, "get_memory_companion_bridge"):
            candidates.append(mod)

    for mod in candidates:
        getter = getattr(mod, "get_memory_companion_bridge", None)
        if not callable(getter):
            continue
        try:
            bridge = getter()
            if bridge is not None:
                return bridge
        except Exception as exc:
            diagnostics.logger.debug("memory_companion bridge probe skipped: %s", type(exc).__name__)
    return None


class MemoryBridge:
    """Weak-coupled read/write bridge for geo-tagged memories."""

    def __init__(self, service: MapCompanionService) -> None:
        self.service = service
        self._cache_lock = threading.RLock()
        self._location_cache: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] = {}
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self._peer_ref: weakref.ReferenceType[Any] | None = None

    def invalidate_location_cache(self) -> None:
        """Clear the short-TTL location memory capsule cache after writes."""
        with self._cache_lock:
            self._location_cache.clear()

    def get_external_bridge(self) -> Any | None:
        if not self.service.config.get("enable_companion_bridge", True):
            return None
        return discover_memory_companion_bridge()

    @staticmethod
    def _is_external_bridge_usable(bridge: Any | None) -> bool:
        if bridge is None:
            return False
        if getattr(bridge, "_active", True) is False:
            return False
        svc = getattr(bridge, "_service", None)
        store = getattr(svc, "store", None) if svc is not None else getattr(bridge, "store", None)
        if store is not None and getattr(store, "_closed", False) is True:
            return False
        return True

    @staticmethod
    def _write_result_ok(res: Any) -> bool:
        """Interpret sync/async peer write results honestly (falsy / empty str / ok=False -> False)."""
        if res is None:
            return True
        if isinstance(res, bool):
            return res
        if isinstance(res, Mapping):
            for key in ("ok", "accepted", "stored", "forwarded", "emitted", "updated", "deleted"):
                if key in res:
                    return bool(res.get(key))
            return True
        if isinstance(res, str):
            return bool(res.strip())
        return bool(res)

    def _peer(self, external_bridge: Any | None = None) -> PeerCapabilities | None:
        """Resolve capabilities of ``memory_companion`` without pinning unloaded peers in RAM."""
        bridge = external_bridge if external_bridge is not None else self.get_external_bridge()
        if bridge is None or not self._is_external_bridge_usable(bridge):
            if external_bridge is None:
                self._peer_ref = None
            return None
        if external_bridge is None:
            try:
                self._peer_ref = weakref.ref(bridge)
            except TypeError:
                self._peer_ref = None
        return PeerCapabilities(bridge)

    def peer_capabilities(self, external_bridge: Any | None = None) -> dict[str, Any]:
        """Secret-free diagnostics of which Plan-A seams the connected memory peer exposes."""
        caps = self._peer(external_bridge)
        if caps is None:
            return {"connected": False, "features": {}}
        return {
            "connected": True,
            "features": caps.features(MEMORY_PEER_FEATURE_METHODS),
        }

    @property
    def is_connected(self) -> bool:
        bridge = self.get_external_bridge()
        if not self._is_external_bridge_usable(bridge):
            self._peer_ref = None
            return False
        return True

    async def drain_pending_tasks(self, timeout: float = 2.0) -> None:
        """Best-effort await for background async write tasks before plugin shutdown."""
        pending = [t for t in list(self._pending_tasks) if not t.done()]
        if not pending:
            return
        try:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=max(0.1, float(timeout)))
        except asyncio.TimeoutError:
            diagnostics.logger.debug("memory_companion pending write drain timed out (%d tasks)", len(pending))

    def _settle_maybe_async(self, result: Any, *, method: str = "") -> dict[str, Any]:
        """Settle sync or async peer write results honestly without silently dropping coroutines."""
        if not inspect.isawaitable(result):
            ok = self._write_result_ok(result)
            return {
                "ok": ok,
                "queued": False,
                "reason": "" if ok else "peer_rejected",
                "result": result,
            }

        def _on_done(fut: Any) -> None:
            try:
                res = fut.result()
                if not self._write_result_ok(res):
                    diagnostics.logger.warning(
                        "memory_companion async write (%s) returned non-ok result",
                        method or "write",
                    )
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                diagnostics.logger.warning("memory_companion async write (%s) failed: %s", method or "write", type(exc).__name__)
            finally:
                self.invalidate_location_cache()

        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(result)
            self._pending_tasks.add(task)

            def _cleanup_task(done: asyncio.Task[Any]) -> None:
                self._pending_tasks.discard(done)
                _on_done(done)

            task.add_done_callback(_cleanup_task)
            return {"ok": True, "queued": True, "reason": ""}
        except RuntimeError:
            pass

        main_loop = getattr(self.service, "_main_event_loop", None)
        if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
            try:
                cfut = asyncio.run_coroutine_threadsafe(result, main_loop)
                cfut.add_done_callback(_on_done)
                return {"ok": True, "queued": True, "reason": ""}
            except Exception as exc:
                diagnostics.logger.warning("memory_companion threadsafe schedule (%s) failed: %s", method or "write", type(exc).__name__)
                if inspect.iscoroutine(result):
                    result.close()
                return {"ok": False, "queued": False, "reason": "schedule_failed"}

        if inspect.iscoroutine(result):
            result.close()
        diagnostics.logger.warning(
            "memory_companion async write (%s) dropped: no running event loop available",
            method or "write",
        )
        return {"ok": False, "queued": False, "reason": "no_event_loop"}

    @staticmethod
    def _clean_identity_id(raw: Any, max_len: int = 120) -> str:
        val = str(raw or "").strip()[:max_len]
        if val.casefold() in _PLACEHOLDER_IDS:
            return ""
        return val

    def _resolve_mc_identity_envelope(
        self,
        *,
        explicit_user_id: str = "",
        role_id: str = "",
        scope: str = "private",
        group_id: str = "",
    ) -> dict[str, str]:
        """Resolve real user/bot/persona/platform/session identity (NEVER substitute role_id as user_id/persona_id)."""
        eff_scope = "group" if str(scope or "").strip().lower() == "group" else "private"
        scoped_uid, scoped_rid = current_scope()
        clean_rid = str(role_id or scoped_rid or "").strip()[:120]
        clean_gid = self._clean_identity_id(group_id, 120)

        snap: dict[str, Any] = {}
        snap_fn = getattr(self.service, "_companion_snapshot_fn", None)
        if callable(snap_fn):
            try:
                raw_snap = snap_fn(role_id=clean_rid) if clean_rid else snap_fn()
            except TypeError:
                try:
                    raw_snap = snap_fn()
                except Exception:
                    raw_snap = None
            except Exception:
                raw_snap = None
            if isinstance(raw_snap, Mapping):
                snap = dict(raw_snap)

        binding: dict[str, Any] = {}
        bind_fn = getattr(self.service, "_private_chat_binding_info", None)
        if callable(bind_fn):
            try:
                raw_bind = bind_fn()
                if isinstance(raw_bind, Mapping):
                    binding = dict(raw_bind)
            except Exception:
                pass

        if eff_scope == "group":
            uid = self._clean_identity_id(explicit_user_id, 64)
        else:
            uid = self._clean_identity_id(
                explicit_user_id
                or scoped_uid
                or snap.get("user_id")
                or snap.get("owner_user_id")
                or snap.get("qq_id")
                or binding.get("user_id")
                or "",
                64,
            )

        owner_bot_id = self._clean_identity_id(
            snap.get("owner_bot_id")
            or snap.get("bot_id")
            or binding.get("owner_bot_id")
            or binding.get("bot_id")
            or "",
            120,
        )
        bot_id = self._clean_identity_id(
            snap.get("bot_id")
            or owner_bot_id
            or binding.get("bot_id")
            or "",
            120,
        )
        owner_bot_id = owner_bot_id or bot_id
        persona_id = self._clean_identity_id(
            snap.get("persona_id") or binding.get("persona_id") or "",
            120,
        )
        platform = self._clean_identity_id(
            snap.get("platform") or binding.get("platform") or "",
            64,
        )
        session_id = str(
            snap.get("session_id")
            or snap.get("unified_msg_origin")
            or binding.get("session_id")
            or ""
        ).strip()[:200]
        if not session_id and platform:
            if eff_scope == "private" and uid:
                session_id = f"{platform}:FriendMessage:{uid}"
            elif eff_scope == "group" and clean_gid:
                session_id = f"{platform}:GroupMessage:{clean_gid}"

        return {
            "user_id": uid,
            "role_id": clean_rid,
            "bot_id": bot_id,
            "owner_bot_id": owner_bot_id,
            "platform": platform,
            "persona_id": persona_id,
            "session_id": session_id,
            "group_id": clean_gid,
            "scope": eff_scope,
        }

    def _try_record_event_fallback(
        self,
        caps: PeerCapabilities,
        *,
        env: dict[str, str],
        content: str,
        visibility: str,
        memory_type: str,
        metadata: dict[str, Any],
        idem_key: str = "",
        importance: float | None = None,
    ) -> dict[str, Any] | None:
        """Private/group-safe fallback onto ``MC.record_event`` with explicit visibility & attribution."""
        event_pc = caps.get("record_event")
        if event_pc is None:
            return None
        eff_scope = env["scope"]
        if eff_scope == "group" and not env["group_id"]:
            return {"ok": False, "emitted": False, "forwarded": False, "reason": "group_id_required"}

        ev_meta = dict(metadata)
        for id_k in ("user_id", "bot_id", "owner_bot_id", "persona_id", "platform", "session_id", "group_id"):
            if env.get(id_k) and id_k not in ev_meta:
                ev_meta[id_k] = env[id_k]
        if idem_key:
            ev_meta.setdefault("idempotency_key", idem_key)

        subject: dict[str, Any] | None = None
        if env["owner_bot_id"] or env["role_id"]:
            subject = {
                "kind": "bot",
                "id": env["owner_bot_id"] or env["role_id"],
                "name": "",
                "role": "companion",
            }
        obj: dict[str, Any] | None = None
        if eff_scope == "group" and env["group_id"]:
            obj = {
                "kind": "group",
                "id": env["group_id"],
                "name": "",
                "role": "group_target",
            }
        elif eff_scope == "private" and env["user_id"]:
            obj = {
                "kind": "user",
                "id": env["user_id"],
                "name": "",
                "role": "companion_partner",
            }

        ev_kwargs: dict[str, Any] = {
            "content": content,
            "memory_type": memory_type,
            "scope": eff_scope,
            "visibility": visibility,
            "session_id": env["session_id"],
            "platform": env["platform"],
            "group_id": env["group_id"] if eff_scope == "group" else "",
            "subject": subject,
            "object": obj,
            "tags": [],
            "metadata": ev_meta,
            "source_plugin": SOURCE_PLUGIN_ID,
            "memory_id": idem_key,
        }
        if importance is not None:
            ev_kwargs["importance"] = float(importance)
        ev_kwargs = {k: v for k, v in ev_kwargs.items() if v is not None}
        if not event_pc.can_call(**ev_kwargs):
            return None
        try:
            res = event_pc.call(**ev_kwargs)
            settled = self._settle_maybe_async(res, method="record_event")
            return {
                "ok": bool(settled["ok"]),
                "emitted": bool(settled["ok"]),
                "forwarded": bool(settled["ok"]),
                "method": "record_event",
                **({"reason": settled["reason"]} if settled["reason"] else {}),
                **({"idempotency_key": idem_key} if idem_key else {}),
                "metadata": ev_meta,
            }
        except Exception as exc:
            diagnostics.logger.debug("memory_companion record_event skipped: %s", type(exc).__name__)
            return None

    @staticmethod
    def _merge_bridge_meta(base_meta: dict[str, Any], *, role_id: str, title: str) -> dict[str, Any]:
        merged = dict(base_meta)
        clean_role = str(role_id or "").strip()[:120]
        clean_title = str(title or "").strip()[:120]
        if clean_role:
            merged.setdefault("role_id", clean_role)
        if clean_title:
            merged.setdefault("title", clean_title)
        return merged

    @staticmethod
    def _format_bridge_content(title: str, content: str) -> str:
        clean_title = str(title or "").strip()
        clean_body = str(content or "").strip()
        if clean_title and clean_body and not clean_body.startswith(clean_title):
            return f"{clean_title}：{clean_body}"
        return clean_body or clean_title

    def record_memory(
        self,
        *,
        role_id: str,
        world_id: str,
        place: PlaceNode,
        title: str,
        content: str,
        co_present: bool = False,
        user_id: str = "",
        room_id: str = "",
        room_name: str = "",
        geo_event_kind: str = "",
        scope: str = "private",
        visibility: str = "",
        group_id: str = "",
        external_bridge: Any | None = None,
    ) -> dict[str, Any]:
        """Write geo-tagged memory strictly via ``metadata`` (zero ``tags`` pollution)."""
        env = self._resolve_mc_identity_envelope(
            explicit_user_id=user_id,
            role_id=role_id,
            scope=scope,
            group_id=group_id,
        )
        eff_scope = env["scope"]
        raw_vis = str(visibility or "").strip().lower()
        eff_vis = raw_vis or ("public" if eff_scope == "group" else "private_pair")

        geo_meta = self._merge_bridge_meta(
            build_geo_metadata(
                world_id,
                place,
                room_id=room_id,
                room_name=room_name,
                event_kind=geo_event_kind,
            ),
            role_id=role_id,
            title=title,
        )
        formatted_content = self._format_bridge_content(title, content)
        self.invalidate_location_cache()

        raw_bridge = external_bridge if external_bridge is not None else self.get_external_bridge()
        if raw_bridge is None:
            return {"forwarded": False, "reason": "standalone", "metadata": geo_meta}
        if not self._is_external_bridge_usable(raw_bridge):
            return {"forwarded": False, "reason": "peer_inactive", "metadata": geo_meta}
        caps = self._peer(raw_bridge)
        if caps is None:
            return {"forwarded": False, "reason": "standalone", "metadata": geo_meta}

        if eff_scope == "group" and not env["group_id"]:
            diagnostics.logger.warning("memory_companion group write blocked (missing group_id)")
            return {"forwarded": False, "reason": "group_id_required", "metadata": geo_meta}

        # Real MC bridge (with record_event): ALWAYS write explicit visibility (private_pair / group public)
        # instead of record_shared_experience / record_persona_life which force bot_self!
        if raw_vis == "private_pair" or co_present or env["user_id"] or eff_scope == "group":
            ev_res = self._try_record_event_fallback(
                caps,
                env=env,
                content=formatted_content,
                visibility=eff_vis,
                memory_type="shared_experience" if co_present else "map_memory",
                metadata=geo_meta,
            )
            if ev_res is not None:
                return {
                    "forwarded": bool(ev_res.get("forwarded")),
                    "method": ev_res.get("method", "record_event"),
                    **({"reason": ev_res["reason"]} if ev_res.get("reason") else {}),
                    "metadata": geo_meta,
                }

        if eff_scope == "group":
            return {"forwarded": False, "reason": "no_group_channel", "metadata": geo_meta}

        if co_present:
            shared_pc = caps.get("record_shared_experience")
            if shared_pc is not None and (raw_vis != "private_pair" or shared_pc.accepts("visibility")):
                shared_kwargs: dict[str, Any] = {
                    "user_id": env["user_id"],
                    "content": formatted_content,
                    "experience_type": "journey",
                    "scope": "private",
                    "visibility": eff_vis,
                    "metadata": geo_meta,
                    "source_plugin": SOURCE_PLUGIN_ID,
                }
                if env["bot_id"]:
                    shared_kwargs["bot_id"] = env["bot_id"]
                if env["platform"]:
                    shared_kwargs["platform"] = env["platform"]
                if env["session_id"]:
                    shared_kwargs["session_id"] = env["session_id"]
                if shared_pc.can_call(**shared_kwargs):
                    try:
                        res = shared_pc.call(**shared_kwargs)
                        settled = self._settle_maybe_async(res, method="record_shared_experience")
                        return {
                            "forwarded": bool(settled["ok"]),
                            "method": "record_shared_experience",
                            **({"reason": settled["reason"]} if settled["reason"] else {}),
                            "metadata": geo_meta,
                        }
                    except Exception as exc:
                        diagnostics.logger.debug("memory_companion record_shared_experience skipped: %s", type(exc).__name__)

        # Fail-closed: NEVER downgrade private_pair or co_present memories to bot_self / record_persona_life!
        if raw_vis == "private_pair" or co_present or env["user_id"]:
            diagnostics.logger.warning("memory_companion private write blocked: no private-capable channel on peer")
            return {"forwarded": False, "reason": "no_private_channel", "metadata": geo_meta}

        persona_pc = caps.get("record_persona_life")
        if persona_pc is not None:
            persona_kwargs: dict[str, Any] = {
                "content": formatted_content,
                "metadata": geo_meta,
                "source_plugin": SOURCE_PLUGIN_ID,
            }
            if persona_pc.can_call(**persona_kwargs):
                try:
                    res = persona_pc.call(**persona_kwargs)
                    settled = self._settle_maybe_async(res, method="record_persona_life")
                    return {
                        "forwarded": bool(settled["ok"]),
                        "method": "record_persona_life",
                        **({"reason": settled["reason"]} if settled["reason"] else {}),
                        "metadata": geo_meta,
                    }
                except Exception as exc:
                    diagnostics.logger.debug("memory_companion record_persona_life skipped: %s", type(exc).__name__)

        return {"forwarded": False, "reason": "method_unavailable", "metadata": geo_meta}

    def emit_capsule(
        self,
        *,
        role_id: str,
        world_id: str,
        place: PlaceNode,
        event_kind: str,
        title: str,
        content: str,
        co_present: bool = False,
        user_id: str = "",
        room_id: str = "",
        room_name: str = "",
        geo_event_kind: str = "",
        scope: str = "private",
        visibility: str = "",
        group_id: str = "",
        durability: str = "",
        importance: float | None = None,
        extra_meta: dict[str, Any] | None = None,
        external_bridge: Any | None = None,
    ) -> dict[str, Any]:
        """Emit an optional low-coupling spatial memory capsule to ``memory_companion``.

        Zero hard imports, zero crashes if ``memory_companion`` is absent or disabled,
        fail-closed on private visibility (never falls back to ``bot_self``),
        and strictly stores all ``geo_*`` fields inside ``metadata`` (never ``tags``!).
        """
        if not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"emitted": False, "forwarded": False, "reason": "bridge_disabled"}

        extra_dict = extra_meta if isinstance(extra_meta, dict) else {}
        eff_scope = "group" if str(scope or extra_dict.get("scope") or "").strip().lower() == "group" else "private"
        eff_group_id = str(group_id or extra_dict.get("group_id") or "").strip()
        env = self._resolve_mc_identity_envelope(
            explicit_user_id=user_id or str(extra_dict.get("user_id") or ""),
            role_id=role_id,
            scope=eff_scope,
            group_id=eff_group_id,
        )

        raw_vis = str(visibility or extra_dict.get("visibility") or "").strip().lower()
        is_private_user_memory = (eff_scope == "private") and (
            raw_vis == "private_pair"
            or bool(co_present)
            or bool(env["user_id"])
            or bool(extra_dict.get("manual_seal"))
        )
        eff_visibility = raw_vis or ("public" if eff_scope == "group" else "private_pair")

        eff_geo_kind = str(geo_event_kind or "").strip().lower()
        ek_low = str(event_kind or "").strip().lower()
        if not eff_geo_kind:
            if ek_low in VALID_GEO_EVENT_KINDS:
                eff_geo_kind = ek_low
            elif "wishlist" in ek_low:
                eff_geo_kind = "wishlist"
            elif "photo" in ek_low:
                eff_geo_kind = "photo_pin"
            elif "cobuild" in ek_low or "co_build" in ek_low:
                eff_geo_kind = "co_build_milestone"
            elif "room" in ek_low or "build" in ek_low:
                eff_geo_kind = "room_build"
            else:
                eff_geo_kind = "footprint"

        eff_durability = str(durability or extra_dict.get("durability") or "").strip().lower()
        if not eff_durability:
            wish_status = str(extra_dict.get("wishlist_status") or "").strip().lower()
            if (
                ek_low in _DURABLE_EVENT_KINDS
                or eff_geo_kind == "co_build_milestone"
                or wish_status == "visited"
                or bool(extra_dict.get("manual_seal"))
            ):
                eff_durability = "durable"
        eff_importance = importance
        if eff_importance is None and eff_durability == "durable":
            eff_importance = 0.8

        geo_meta = build_geo_metadata(
            world_id,
            place,
            room_id=room_id or str(extra_dict.get("geo_room_id") or extra_dict.get("room_id") or ""),
            room_name=room_name or str(extra_dict.get("geo_room_name") or extra_dict.get("room_name") or ""),
            event_kind=eff_geo_kind,
        )
        seed_id = str(
            extra_dict.get("idempotency_key")
            or extra_dict.get("memory_id")
            or extra_dict.get("pin_id")
            or extra_dict.get("log_id")
            or f"{role_id}|{world_id}|{place.place_id}|{eff_geo_kind}|{title[:64]}|{content[:96]}"
        ).strip()
        idem_key = (
            seed_id[:64]
            if seed_id.startswith("cap_")
            else f"cap_{hashlib.sha256(seed_id.encode('utf-8')).hexdigest()[:16]}"
        )
        capsule_meta: dict[str, Any] = self._merge_bridge_meta(
            {
                **geo_meta,
                "capsule_kind": str(event_kind or "landmark_visit").strip()[:48],
                "idempotency_key": idem_key,
                "scope": eff_scope,
                "visibility": eff_visibility,
                **({"durability": eff_durability} if eff_durability else {}),
            },
            role_id=role_id,
            title=title,
        )
        if isinstance(extra_meta, dict):
            for k, v in extra_meta.items():
                key_clean = str(k)[:48]
                # Hook 6 purity: NEVER forward tags or geo_* tags outside metadata
                if key_clean == "tags":
                    continue
                if key_clean not in capsule_meta and v is not None and v != "":
                    capsule_meta[key_clean] = v
        formatted_content = self._format_bridge_content(title, content)
        self.invalidate_location_cache()

        raw_bridge = external_bridge if external_bridge is not None else self.get_external_bridge()
        if raw_bridge is None:
            return {"emitted": False, "forwarded": False, "reason": "standalone", "metadata": capsule_meta}
        if not self._is_external_bridge_usable(raw_bridge):
            return {"emitted": False, "forwarded": False, "reason": "peer_inactive", "metadata": capsule_meta}
        caps = self._peer(raw_bridge)
        if caps is None:
            return {"emitted": False, "forwarded": False, "reason": "standalone", "metadata": capsule_meta}

        if eff_scope == "group" and not env["group_id"]:
            diagnostics.logger.warning("memory_companion group capsule blocked (missing group_id)")
            return {"emitted": False, "forwarded": False, "reason": "group_id_required", "metadata": capsule_meta}

        # Priority 1: Official record_capsule seam (exact #173 signature filtered via PeerCallable!)
        capsule_pc = caps.get("record_capsule")
        if capsule_pc is not None:
            capsule_kwargs: dict[str, Any] = {
                "role_id": role_id,
                "user_id": env["user_id"],
                "title": title,
                "content": content,
                "capsule_kind": capsule_meta["capsule_kind"],
                "metadata": capsule_meta,
                "source_plugin": SOURCE_PLUGIN_ID,
                "idempotency_key": idem_key,
                "scope": eff_scope,
                "visibility": eff_visibility,
            }
            for id_k in ("bot_id", "owner_bot_id", "platform", "persona_id", "session_id", "group_id"):
                if env.get(id_k):
                    capsule_kwargs[id_k] = env[id_k]
            if eff_durability:
                capsule_kwargs["durability"] = eff_durability
            if eff_importance is not None:
                capsule_kwargs["importance"] = float(eff_importance)

            extra_flat: dict[str, Any] = {
                "geo_place_id": place.place_id,
                "geo_place_name": place.name,
                "geo_world_id": world_id,
                "geo_city": place.city,
                "geo_room_id": str(geo_meta.get("geo_room_id") or ""),
                "geo_room_name": str(geo_meta.get("geo_room_name") or ""),
                "geo_event_kind": eff_geo_kind,
                "lat": round(float(place.lat), 6),
                "lng": round(float(place.lng), 6),
                "source_surface": SOURCE_SURFACE,
            }
            mood_val = str(extra_dict.get("mood") or extra_dict.get("mood_label") or extra_dict.get("emotion") or "").strip()
            photo_val = str(extra_dict.get("photo_url") or extra_dict.get("image_url") or "").strip()
            if mood_val:
                extra_flat["mood"] = mood_val[:64]
            if photo_val:
                extra_flat["photo_url"] = photo_val[:512]
            for k, v in extra_flat.items():
                if v not in ("", None) and (not capsule_pc.accepts_var_keyword or k in ("source_surface", "geo_place_id", "geo_world_id", "geo_city", "geo_event_kind")):
                    if capsule_pc.accepts(k):
                        capsule_kwargs[k] = v

            if capsule_pc.can_call(**capsule_kwargs):
                try:
                    res = capsule_pc.call(**capsule_kwargs)
                    settled = self._settle_maybe_async(res, method="record_capsule")
                    return {
                        "emitted": bool(settled["ok"]),
                        "forwarded": bool(settled["ok"]),
                        "method": "record_capsule",
                        "idempotency_key": idem_key,
                        **({"reason": settled["reason"]} if settled["reason"] else {}),
                        "metadata": capsule_meta,
                    }
                except Exception as exc:
                    diagnostics.logger.debug("memory_companion record_capsule skipped: %s", type(exc).__name__)

        # Priority 2: Explicit-visibility record_event fallback (zero bot_self leak on older MC builds!)
        ev_res = self._try_record_event_fallback(
            caps,
            env=env,
            content=formatted_content,
            visibility=eff_visibility,
            memory_type="shared_experience" if co_present else "map_capsule",
            metadata=capsule_meta,
            idem_key=idem_key,
            importance=eff_importance,
        )
        if ev_res is not None:
            return {
                "emitted": bool(ev_res.get("emitted")),
                "forwarded": bool(ev_res.get("forwarded")),
                "method": ev_res.get("method", "record_event"),
                "idempotency_key": idem_key,
                **({"reason": ev_res["reason"]} if ev_res.get("reason") else {}),
                "metadata": capsule_meta,
            }

        if eff_scope == "group":
            return {"emitted": False, "forwarded": False, "reason": "no_group_channel", "metadata": capsule_meta}

        # Priority 3: Safe legacy fallback — ONLY if channel explicitly honours visibility (never bot_self!)
        if co_present:
            shared_pc = caps.get("record_shared_experience")
            if shared_pc is not None and shared_pc.accepts("visibility"):
                shared_kwargs = {
                    "user_id": env["user_id"],
                    "content": formatted_content,
                    "experience_type": "journey",
                    "scope": "private",
                    "visibility": eff_visibility,
                    "metadata": capsule_meta,
                    "source_plugin": SOURCE_PLUGIN_ID,
                }
                if shared_pc.can_call(**shared_kwargs):
                    try:
                        res = shared_pc.call(**shared_kwargs)
                        settled = self._settle_maybe_async(res, method="record_shared_experience")
                        return {
                            "emitted": bool(settled["ok"]),
                            "forwarded": bool(settled["ok"]),
                            "method": "record_shared_experience",
                            "idempotency_key": idem_key,
                            **({"reason": settled["reason"]} if settled["reason"] else {}),
                            "metadata": capsule_meta,
                        }
                    except Exception as exc:
                        diagnostics.logger.debug("memory_companion capsule shared write skipped: %s", type(exc).__name__)

        # Fail-closed for private user memories: NEVER write to record_persona_life (visibility="bot_self")!
        if is_private_user_memory:
            diagnostics.logger.warning(
                "memory_companion private capsule blocked (fail-closed): peer lacks record_capsule/record_event"
            )
            return {
                "emitted": False,
                "forwarded": False,
                "reason": "no_private_channel",
                "idempotency_key": idem_key,
                "metadata": capsule_meta,
            }

        persona_pc = caps.get("record_persona_life")
        if persona_pc is not None:
            persona_kwargs = {
                "content": formatted_content,
                "metadata": capsule_meta,
                "source_plugin": SOURCE_PLUGIN_ID,
            }
            if persona_pc.can_call(**persona_kwargs):
                try:
                    res = persona_pc.call(**persona_kwargs)
                    settled = self._settle_maybe_async(res, method="record_persona_life")
                    return {
                        "emitted": bool(settled["ok"]),
                        "forwarded": bool(settled["ok"]),
                        "method": "record_persona_life",
                        "idempotency_key": idem_key,
                        **({"reason": settled["reason"]} if settled["reason"] else {}),
                        "metadata": capsule_meta,
                    }
                except Exception as exc:
                    diagnostics.logger.debug("memory_companion capsule persona write skipped: %s", type(exc).__name__)

        return {"emitted": False, "forwarded": False, "reason": "method_unavailable", "metadata": capsule_meta}

    def update_capsule_sync(
        self,
        *,
        role_id: str = "",
        world_id: str = "",
        place: PlaceNode | None = None,
        memory_id: str = "",
        pin_id: str = "",
        title: str = "",
        content: str = "",
        user_id: str = "",
        scope: str = "private",
        group_id: str = "",
        extra_meta: dict[str, Any] | None = None,
        external_bridge: Any | None = None,
    ) -> dict[str, Any]:
        """Propagate edits of a sealed memory or photo pin to ``memory_companion`` (Hook-6 pure)."""
        if not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"updated": False, "reason": "bridge_disabled"}
        self.invalidate_location_cache()
        raw_bridge = external_bridge if external_bridge is not None else self.get_external_bridge()
        if raw_bridge is None:
            return {"updated": False, "reason": "standalone"}
        if not self._is_external_bridge_usable(raw_bridge):
            return {"updated": False, "reason": "peer_inactive"}
        caps = self._peer(raw_bridge)
        if caps is None:
            return {"updated": False, "reason": "standalone"}
        ref_id = str(memory_id or pin_id or "").strip()
        idem_key = (
            ref_id[:64]
            if ref_id.startswith("cap_")
            else (f"cap_{hashlib.sha256(ref_id.encode('utf-8')).hexdigest()[:16]}" if ref_id else "")
        )
        env = self._resolve_mc_identity_envelope(
            explicit_user_id=user_id,
            role_id=role_id,
            scope=scope,
            group_id=group_id,
        )
        upd_pc = caps.first(("update_capsule", "update_memory", "upsert_capsule"))
        if upd_pc is None:
            # Never fall back to emit_capsule on edit (prevents duplicate rows or silent dedup drops!)
            return {"updated": False, "reason": "method_unavailable", "idempotency_key": idem_key}

        upd_kwargs: dict[str, Any] = {
            "memory_id": memory_id,
            "pin_id": pin_id,
            "idempotency_key": idem_key,
            "external_event_id": idem_key,
            "role_id": role_id,
            "user_id": env["user_id"],
            "bot_id": env["bot_id"],
            "owner_bot_id": env["owner_bot_id"],
            "platform": env["platform"],
            "persona_id": env["persona_id"],
            "session_id": env["session_id"],
            "title": title,
            "content": content,
            "source_plugin": SOURCE_PLUGIN_ID,
            "source_surface": SOURCE_SURFACE,
        }
        if place is not None:
            upd_kwargs["metadata"] = self._merge_bridge_meta(
                {
                    **build_geo_metadata(world_id, place, event_kind="photo_pin" if pin_id else "footprint"),
                    **({"idempotency_key": idem_key} if idem_key else {}),
                    **(extra_meta if isinstance(extra_meta, dict) else {}),
                },
                role_id=role_id,
                title=title,
            )
        filtered = upd_pc.filter_kwargs({k: v for k, v in upd_kwargs.items() if v not in ("", None)})
        if upd_pc.missing_required(0, filtered):
            return {"updated": False, "reason": "signature_incompatible", "idempotency_key": idem_key}
        try:
            res = upd_pc.call(**filtered)
            settled = self._settle_maybe_async(res, method=upd_pc.name)
            return {
                "updated": bool(settled["ok"]),
                "method": upd_pc.name,
                "idempotency_key": idem_key,
                **({"reason": settled["reason"]} if settled["reason"] else {}),
            }
        except Exception as exc:
            diagnostics.logger.debug("memory_companion %s skipped: %s", upd_pc.name, type(exc).__name__)
            return {"updated": False, "reason": "error", "idempotency_key": idem_key}

    def delete_capsule_sync(
        self,
        *,
        memory_id: str = "",
        pin_id: str = "",
        role_id: str = "",
        world_id: str = "",
        place_id: str = "",
        user_id: str = "",
        scope: str = "private",
        group_id: str = "",
        external_bridge: Any | None = None,
    ) -> dict[str, Any]:
        """Propagate deletion of a sealed memory or photo pin to ``memory_companion`` cleanly."""
        if not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"deleted": False, "reason": "bridge_disabled"}
        self.invalidate_location_cache()
        raw_bridge = external_bridge if external_bridge is not None else self.get_external_bridge()
        if raw_bridge is None:
            return {"deleted": False, "reason": "standalone"}
        if not self._is_external_bridge_usable(raw_bridge):
            return {"deleted": False, "reason": "peer_inactive"}
        caps = self._peer(raw_bridge)
        if caps is None:
            return {"deleted": False, "reason": "standalone"}
        ref_id = str(memory_id or pin_id or "").strip()
        idem_key = (
            ref_id[:64]
            if ref_id.startswith("cap_")
            else (f"cap_{hashlib.sha256(ref_id.encode('utf-8')).hexdigest()[:16]}" if ref_id else "")
        )
        del_pc = caps.first(
            ("delete_capsule", "soft_delete_capsule", "delete_memory", "soft_delete_memory", "remove_capsule")
        )
        if del_pc is None:
            return {"deleted": False, "reason": "method_unavailable", "idempotency_key": idem_key}
        env = self._resolve_mc_identity_envelope(
            explicit_user_id=user_id,
            role_id=role_id,
            scope=scope,
            group_id=group_id,
        )
        del_kwargs: dict[str, Any] = {
            "memory_id": ref_id,
            "id": ref_id,
            "pin_id": pin_id,
            "idempotency_key": idem_key,
            "external_event_id": idem_key,
            "role_id": role_id,
            "user_id": env["user_id"],
            "bot_id": env["bot_id"],
            "owner_bot_id": env["owner_bot_id"],
            "geo_world_id": world_id,
            "geo_place_id": place_id,
            "source_plugin": SOURCE_PLUGIN_ID,
            "source_surface": SOURCE_SURFACE,
        }
        filtered = del_pc.filter_kwargs({k: v for k, v in del_kwargs.items() if v not in ("", None)})
        if del_pc.missing_required(0, filtered):
            return {"deleted": False, "reason": "signature_incompatible", "idempotency_key": idem_key}
        try:
            res = del_pc.call(**filtered)
            settled = self._settle_maybe_async(res, method=del_pc.name)
            return {
                "deleted": bool(settled["ok"]),
                "method": del_pc.name,
                "idempotency_key": idem_key,
                **({"reason": settled["reason"]} if settled["reason"] else {}),
            }
        except Exception as exc:
            diagnostics.logger.debug("memory_companion %s skipped: %s", del_pc.name, type(exc).__name__)
            return {"deleted": False, "reason": "error", "idempotency_key": idem_key}

    def query_place_memories(
        self,
        *,
        role_id: str,
        place_id: str,
        world_id: str | None = None,
        user_id: str = "",
        scope_kind: str = "private",
        limit: int = 5,
        external_bridge: Any | None = None,
    ) -> list[dict[str, Any]]:
        """Query place memories from external bridge if available, else local SQLite mirror.

        Safely bridges ``async def query_geo_memories`` peers without leaking unawaited
        coroutines, and strictly enforces fail-closed group privacy isolation.
        """
        is_group = (scope_kind or "private").strip().lower() == "group"
        results: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        env = self._resolve_mc_identity_envelope(
            explicit_user_id=user_id,
            role_id=role_id,
            scope="group" if is_group else "private",
        )

        # 1. External memory_companion query (private scope ONLY)
        if not is_group:
            caps = self._peer(external_bridge)
            query_pc = caps.get("query_geo_memories") if caps is not None else None
            if query_pc is not None:
                q_kwargs: dict[str, Any] = {
                    "user_id": env["user_id"],
                    "role_id": role_id,
                    "geo_place_id": place_id,
                    "scope": "private",
                    "include_private": True,
                    "limit": max(1, int(limit)),
                }
                for id_k in ("bot_id", "owner_bot_id", "platform", "persona_id", "session_id"):
                    if env.get(id_k):
                        q_kwargs[id_k] = env[id_k]
                if world_id:
                    q_kwargs["geo_world_id"] = world_id
                if query_pc.can_call(**q_kwargs):
                    ext_items: Any = []
                    try:
                        if not query_pc.is_coroutine_function:
                            ext_items = query_pc.call(**q_kwargs)
                            if discard_awaitable(ext_items):
                                ext_items = []
                        else:
                            cache_tag = (
                                "place_sync",
                                env["user_id"],
                                env["bot_id"],
                                env["persona_id"],
                                str(role_id or ""),
                                str(world_id or ""),
                                str(place_id or ""),
                            )
                            now_m = time.monotonic()
                            with self._cache_lock:
                                cached_hit = self._location_cache.get(cache_tag)
                            if external_bridge is None and cached_hit is not None and (now_m - cached_hit[0]) <= LOCATION_CACHE_TTL_SECONDS:
                                ext_items = [dict(x) for x in cached_hit[1]]
                            else:
                                try:
                                    running_loop = asyncio.get_running_loop()
                                except RuntimeError:
                                    running_loop = None
                                if running_loop is None:
                                    main_loop = getattr(self.service, "_main_event_loop", None)
                                    if (
                                        main_loop is not None
                                        and not main_loop.is_closed()
                                        and main_loop.is_running()
                                    ):
                                        fut = asyncio.run_coroutine_threadsafe(
                                            asyncio.wait_for(
                                                query_pc.call(**q_kwargs),
                                                timeout=DEFAULT_BRIDGE_READ_TIMEOUT,
                                            ),
                                            main_loop,
                                        )
                                        ext_items = fut.result(timeout=DEFAULT_BRIDGE_READ_TIMEOUT + 0.3)
                                    else:
                                        ext_items = asyncio.run(
                                            asyncio.wait_for(
                                                query_pc.call(**q_kwargs),
                                                timeout=DEFAULT_BRIDGE_READ_TIMEOUT,
                                            )
                                        )
                                    if isinstance(ext_items, list):
                                        with self._cache_lock:
                                            self._location_cache[cache_tag] = (
                                                now_m,
                                                [dict(x) for x in ext_items if isinstance(x, dict)],
                                            )
                                else:
                                    if cached_hit is not None:
                                        ext_items = [dict(x) for x in cached_hit[1]]

                                    async def _warm_geo_cache() -> None:
                                        try:
                                            rows = await asyncio.wait_for(
                                                query_pc.call(**q_kwargs),
                                                timeout=DEFAULT_BRIDGE_READ_TIMEOUT,
                                            )
                                            if isinstance(rows, list):
                                                with self._cache_lock:
                                                    self._location_cache[cache_tag] = (
                                                        time.monotonic(),
                                                        [dict(x) for x in rows if isinstance(x, dict)],
                                                    )
                                        except Exception:
                                            pass

                                    warm_task = running_loop.create_task(_warm_geo_cache())
                                    self._pending_tasks.add(warm_task)
                                    warm_task.add_done_callback(self._pending_tasks.discard)
                        for item in ext_items or []:
                            if isinstance(item, dict):
                                mid = str(item.get("memory_id") or item.get("id") or "")
                                if mid and mid not in seen_ids:
                                    seen_ids.add(mid)
                                    results.append(item)
                    except Exception as exc:
                        diagnostics.logger.debug("memory_companion query_geo_memories skipped: %s", type(exc).__name__)

        # 2. Local SQLite place_memories mirror (fail-closed public whitelist + role_id isolation!)
        resolved_world_id = world_id
        if not resolved_world_id:
            _, world, _, _ = self.service.resolve_active_context(role_id=role_id)
            resolved_world_id = world.world_id

        local_mems = self.service.storage.list_place_memories(
            resolved_world_id,
            place_id=place_id,
            include_private=not is_group,
            limit=max(1, int(limit)),
            role_id=role_id or None,
        )
        for mem in local_mems:
            if is_group and str(mem.visibility or "").strip().lower() != "public":
                continue
            if mem.memory_id not in seen_ids:
                seen_ids.add(mem.memory_id)
                results.append(mem.to_dict())

        return results[: max(1, int(limit))]

    def _resolve_private_user_id(self, explicit_user_id: str = "", role_id: str = "") -> str:
        return self._resolve_mc_identity_envelope(
            explicit_user_id=explicit_user_id,
            role_id=role_id,
            scope="private",
        )["user_id"]

    @staticmethod
    async def _invoke_bridge_read(
        fn: Any,
        *args: Any,
        timeout_seconds: float = DEFAULT_BRIDGE_READ_TIMEOUT,
        **kwargs: Any,
    ) -> Any:
        result = fn(*args, **kwargs)
        if inspect.isawaitable(result):
            return await asyncio.wait_for(result, timeout=max(0.1, float(timeout_seconds)))
        return result

    @staticmethod
    def _normalize_memory_capsule(
        raw: Any,
        *,
        source: str,
        fallback_place_name: str = "",
        fallback_city: str = "",
        fallback_room_name: str = "",
        fallback_furniture: str = "",
        match_scope: str = "place",
    ) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        raw_scope = str(raw.get("scope") or "").strip().lower()
        raw_vis = str(raw.get("visibility") or "").strip().lower()
        if source == "memory_companion":
            if raw_scope == "group" or raw_vis == "private_secret":
                return None

        eff_match_scope = str(match_scope or "place").strip().lower()
        if eff_match_scope not in ("place", "city", "search"):
            eff_match_scope = "place"

        meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        geo = raw.get("geo") if isinstance(raw.get("geo"), dict) else {}

        content = _clean_str(
            raw.get("content") or raw.get("evidence_preview") or raw.get("canonical_summary") or "",
            2000,
        )
        if not content:
            return None

        key_facts = raw.get("key_facts") if isinstance(raw.get("key_facts"), list) else []
        first_fact = _clean_str(key_facts[0], 120) if key_facts else ""
        canonical_summary = _clean_str(raw.get("canonical_summary") or raw.get("summary") or "", 160)

        # Never fabricate place_name/room_name/furniture for non-exact (city/search) fallback results!
        allow_place_fallback = eff_match_scope == "place"
        place_name = _clean_str(
            geo.get("geo_place_name")
            or meta.get("geo_place_name")
            or raw.get("place_name")
            or (fallback_place_name if allow_place_fallback else ""),
            80,
        )
        city = _clean_str(
            geo.get("geo_city")
            or meta.get("geo_city")
            or raw.get("city")
            or fallback_city,
            60,
        )
        room_name = _clean_str(
            geo.get("geo_room_name")
            or meta.get("geo_room_name")
            or meta.get("room_name")
            or raw.get("room_name")
            or (fallback_room_name if allow_place_fallback else ""),
            60,
        )
        furniture = _clean_str(
            geo.get("geo_anchor_item")
            or meta.get("geo_anchor_item")
            or meta.get("anchor_item")
            or meta.get("furniture")
            or meta.get("furniture_name")
            or raw.get("furniture")
            or (fallback_furniture if allow_place_fallback else ""),
            60,
        )
        anchor_item = _clean_str(
            geo.get("geo_anchor_item")
            or meta.get("geo_anchor_item")
            or meta.get("anchor_item")
            or meta.get("furniture_id")
            or raw.get("anchor_item")
            or furniture,
            60,
        )
        emotion = _clean_str(
            raw.get("emotion")
            or raw.get("mood")
            or meta.get("emotion")
            or meta.get("mood_label")
            or raw.get("mood_label")
            or meta.get("mood")
            or "",
            40,
        )
        title = _clean_str(
            raw.get("title")
            or meta.get("title")
            or (first_fact[:36] if first_fact else "")
            or (canonical_summary[:36] if canonical_summary else "")
            or (f"{place_name} · 记忆胶囊" if place_name else (f"{city} · 记忆胶囊" if city else "共同记忆")),
            80,
        )
        summary = canonical_summary or first_fact or _clean_str(content, 120)
        created_at = str(
            raw.get("occurred_at")
            or raw.get("created_at")
            or raw.get("updated_at")
            or ""
        ).strip()[:64]
        mem_id = str(raw.get("id") or raw.get("memory_id") or raw.get("memory_ref") or "").strip()[:120]
        if not mem_id:
            mem_id = f"{source}:{abs(hash((title, content[:80], created_at)))}"

        preserved_meta = dict(meta)
        for gk in (
            "geo_world_id",
            "geo_place_id",
            "geo_place_name",
            "geo_city",
            "geo_coords",
            "geo_room_id",
            "geo_room_name",
            "geo_anchor_item",
            "geo_event_kind",
            "geo_lat",
            "geo_lng",
        ):
            if gk in geo and gk not in preserved_meta:
                preserved_meta[gk] = geo[gk]
        if anchor_item and "geo_anchor_item" not in preserved_meta:
            preserved_meta["geo_anchor_item"] = anchor_item
        place_id = str(
            geo.get("geo_place_id")
            or preserved_meta.get("geo_place_id")
            or raw.get("place_id")
            or ""
        ).strip()[:120]
        world_id = str(
            geo.get("geo_world_id")
            or preserved_meta.get("geo_world_id")
            or raw.get("world_id")
            or ""
        ).strip()[:120]
        image_url = str(
            preserved_meta.get("image_url")
            or preserved_meta.get("photo_url")
            or raw.get("image_url")
            or raw.get("photo_url")
            or ""
        ).strip()[:512]
        art_key = str(
            preserved_meta.get("art_key")
            or raw.get("art_key")
            or ""
        ).strip()[:120]
        cache_key = str(
            preserved_meta.get("cache_key")
            or raw.get("cache_key")
            or ""
        ).strip()[:120]
        album_entry_id = str(
            preserved_meta.get("album_entry_id")
            or raw.get("album_entry_id")
            or ""
        ).strip()[:120]
        visibility = raw_vis or "private_pair"

        return {
            "id": mem_id,
            "memory_id": mem_id,
            "title": title,
            "summary": summary,
            "content": content,
            "place_id": place_id,
            "world_id": world_id,
            "place_name": place_name,
            "city": city,
            "room_name": room_name,
            "furniture": furniture,
            "anchor_item": anchor_item,
            "match_scope": eff_match_scope,
            "emotion": emotion,
            "created_at": created_at,
            "visibility": visibility,
            "source": source,
            "can_delete": bool(source == "local"),
            "image_url": image_url,
            "art_key": art_key,
            "cache_key": cache_key,
            "album_entry_id": album_entry_id,
            "metadata": preserved_meta,
        }

    async def query_location_memories(
        self,
        place_name: str,
        city: str = "",
        room_name: str = "",
        furniture_name: str = "",
        limit: int = 8,
        *,
        role_id: str = "",
        world_id: str = "",
        place_id: str = "",
        user_id: str = "",
        scope_kind: str = "private",
        external_bridge: Any | None = None,
        timeout_seconds: float = DEFAULT_BRIDGE_READ_TIMEOUT,
        include_local: bool = True,
        bypass_cache: bool = False,
        exact_place_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Safely query live ``memory_companion`` + local memories for a city/place/room/furniture.

        STRICT INVARIANTS:
        - Read-only, zero hard imports, timeout-guarded (never slows page loads).
        - Private scope ONLY: strictly returns ``[]`` in ``group`` (or any non-private) scope!
        - Short-TTL in-memory caching when querying the live external bridge.
        """
        if (scope_kind or "private").strip().lower() != "private":
            return []

        bounded_limit = max(1, min(30, int(limit or 8)))
        c_place = _clean_str(place_name, 80)
        c_city = _clean_str(city, 60)
        c_room = _clean_str(room_name, 60)
        c_furn = _clean_str(furniture_name, 60)
        c_pid = str(place_id or "").strip()[:120]
        c_wid = str(world_id or "").strip()[:120]
        c_rid = str(role_id or "").strip()[:120]

        env = self._resolve_mc_identity_envelope(
            explicit_user_id=user_id,
            role_id=c_rid,
            scope="private",
        )
        resolved_uid = env["user_id"]

        cache_key = (
            resolved_uid,
            env["bot_id"],
            env["persona_id"],
            "private",
            c_rid,
            c_wid,
            c_pid,
            c_place,
            c_city,
            c_room,
            c_furn,
            bounded_limit,
            bool(include_local),
            bool(exact_place_only),
        )
        now = time.monotonic()
        if external_bridge is None and not bypass_cache:
            with self._cache_lock:
                cached = self._location_cache.get(cache_key)
            if cached is not None and (now - cached[0]) <= LOCATION_CACHE_TTL_SECONDS:
                return [dict(item) for item in cached[1]]

        capsules: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_signatures: set[str] = set()

        def _append_capsule(item: dict[str, Any] | None) -> None:
            if not item:
                return
            cid = str(item.get("id") or "")
            sig = _clean_str(item.get("content") or "", 96).lower()
            if (cid and cid in seen_ids) or (sig and sig in seen_signatures):
                return
            if cid:
                seen_ids.add(cid)
            if sig:
                seen_signatures.add(sig)
            capsules.append(item)

        bridge_enabled = bool(self.service.config.get("enable_companion_bridge", True))
        bridge = external_bridge if external_bridge is not None else (
            self.get_external_bridge() if bridge_enabled else None
        )
        caps = self._peer(bridge) if bridge is not None else None
        mc_degraded_error = False

        if caps is not None:
            # 1. Exact geo-tagged memory recall via MemoryCompanionBridge.query_geo_memories
            geo_pc = caps.get("query_geo_memories")
            if geo_pc is not None and (c_pid or c_city or c_wid):
                geo_rows: Any = None
                geo_kwargs: dict[str, Any] = {
                    "user_id": resolved_uid,
                    "scope": "private",
                    "include_private": True,
                    "limit": bounded_limit,
                }
                if c_rid:
                    geo_kwargs["role_id"] = c_rid
                for id_k in ("bot_id", "owner_bot_id", "platform", "persona_id", "session_id"):
                    if env.get(id_k):
                        geo_kwargs[id_k] = env[id_k]
                if c_pid:
                    geo_kwargs["geo_place_id"] = c_pid
                elif c_city:
                    geo_kwargs["geo_city"] = c_city
                if c_wid and c_pid:
                    geo_kwargs["geo_world_id"] = c_wid
                # Only invoke if the peer accepts our primary spatial filter (or has **kwargs).
                filtered_geo = geo_pc.filter_kwargs(geo_kwargs)
                has_spatial_key = bool(
                    (not c_pid or "geo_place_id" in filtered_geo)
                    and (c_pid or not c_city or "geo_city" in filtered_geo)
                )
                if has_spatial_key and not geo_pc.missing_required(0, filtered_geo):
                    try:
                        geo_rows = await self._invoke_bridge_read(
                            geo_pc.fn,
                            timeout_seconds=timeout_seconds,
                            **filtered_geo,
                        )
                    except asyncio.TimeoutError:
                        mc_degraded_error = True
                        diagnostics.logger.debug("memory_companion query_geo_memories timed out after %.2fs", timeout_seconds)
                    except Exception as exc:
                        mc_degraded_error = True
                        diagnostics.logger.debug("memory_companion query_geo_memories skipped: %s", type(exc).__name__)

                primary_scope = "place" if c_pid else "city"
                for row in geo_rows or []:
                    _append_capsule(
                        self._normalize_memory_capsule(
                            row,
                            source="memory_companion",
                            fallback_place_name=c_place,
                            fallback_city=c_city,
                            fallback_room_name=c_room,
                            fallback_furniture=c_furn,
                            match_scope=primary_scope,
                        )
                    )

                # If place_id had fewer hits than limit and city is known, also check city-level geo memories
                # ONLY when not in strict ``exact_place_only`` mode AND the peer declares ``geo_city``.
                if not exact_place_only and c_pid and c_city and len(capsules) < bounded_limit and geo_pc.accepts("geo_city"):
                    city_kwargs: dict[str, Any] = {
                        "user_id": resolved_uid,
                        "geo_city": c_city,
                        "scope": "private",
                        "include_private": True,
                        "limit": bounded_limit,
                    }
                    if c_rid:
                        city_kwargs["role_id"] = c_rid
                    for id_k in ("bot_id", "owner_bot_id", "platform", "persona_id", "session_id"):
                        if env.get(id_k):
                            city_kwargs[id_k] = env[id_k]
                    filtered_city = geo_pc.filter_kwargs(city_kwargs)
                    if not geo_pc.missing_required(0, filtered_city):
                        try:
                            city_rows = await self._invoke_bridge_read(
                                geo_pc.fn,
                                timeout_seconds=timeout_seconds,
                                **filtered_city,
                            )
                            for row in city_rows or []:
                                _append_capsule(
                                    self._normalize_memory_capsule(
                                        row,
                                        source="memory_companion",
                                        fallback_place_name=c_place,
                                        fallback_city=c_city,
                                        fallback_room_name=c_room,
                                        fallback_furniture=c_furn,
                                        match_scope="city",
                                    )
                                )
                        except asyncio.TimeoutError:
                            mc_degraded_error = True
                            diagnostics.logger.debug("memory_companion city geo query timed out after %.2fs", timeout_seconds)
                        except Exception as exc:
                            mc_degraded_error = True
                            diagnostics.logger.debug("memory_companion city geo fallback skipped: %s", type(exc).__name__)

            # 2. Semantic + FTS recall via MemoryCompanionBridge.search (skipped when exact_place_only=True!)
            search_pc = caps.get("search")
            query_terms: list[str] = []
            for term in (c_city, c_place, c_room, c_furn):
                if term and term not in query_terms:
                    query_terms.append(term)
            query_text = " ".join(query_terms).strip()
            if not exact_place_only and search_pc is not None and query_text and len(capsules) < bounded_limit:
                session_ctx: dict[str, Any] = {"scope": "private"}
                if resolved_uid:
                    session_ctx["user_id"] = resolved_uid
                if env["bot_id"]:
                    session_ctx["bot_id"] = env["bot_id"]
                if env["owner_bot_id"]:
                    session_ctx["owner_bot_id"] = env["owner_bot_id"]
                if env["platform"]:
                    session_ctx["platform"] = env["platform"]
                if env["persona_id"]:
                    session_ctx["persona_id"] = env["persona_id"]
                if env["session_id"]:
                    session_ctx["session_id"] = env["session_id"]
                search_kwargs = search_pc.filter_kwargs({
                    "session_context": session_ctx,
                    "top_k": bounded_limit,
                })
                search_rows: Any = None
                if search_pc.accepts_positional(1) and not search_pc.missing_required(1, search_kwargs):
                    try:
                        search_rows = await self._invoke_bridge_read(
                            search_pc.fn,
                            query_text,
                            timeout_seconds=timeout_seconds,
                            **search_kwargs,
                        )
                    except asyncio.TimeoutError:
                        mc_degraded_error = True
                        diagnostics.logger.debug("memory_companion search timed out after %.2fs", timeout_seconds)
                    except Exception as exc:
                        mc_degraded_error = True
                        diagnostics.logger.debug("memory_companion search skipped: %s", type(exc).__name__)

                for row in search_rows or []:
                    _append_capsule(
                        self._normalize_memory_capsule(
                            row,
                            source="memory_companion",
                            fallback_place_name=c_place,
                            fallback_city=c_city,
                            fallback_room_name=c_room,
                            fallback_furniture=c_furn,
                            match_scope="search",
                        )
                    )

        # 3. Local SQLite place_memories mirror (offloaded off event loop + role_id isolated!)
        if include_local and len(capsules) < bounded_limit:
            def _load_local_mems_sync() -> list[Any]:
                resolved_wid = c_wid
                if not resolved_wid:
                    try:
                        _, active_world, _, _ = self.service.resolve_active_context(role_id=c_rid or None)
                        resolved_wid = active_world.world_id
                    except Exception:
                        resolved_wid = ""
                if not resolved_wid:
                    return []
                return self.service.storage.list_place_memories(
                    resolved_wid,
                    place_id=c_pid or None,
                    include_private=True,
                    limit=max(bounded_limit * 2, 16),
                    role_id=c_rid or None,
                )

            local_mems = await asyncio.to_thread(_load_local_mems_sync)
            if local_mems:
                # Prefer entries matching room/furniture if specified
                scored_local: list[tuple[int, Any]] = []
                for mem in local_mems:
                    md = mem.metadata if isinstance(mem.metadata, dict) else {}
                    hay = f"{mem.title} {mem.content} {md.get('room_name', '')} {md.get('furniture', '')}".lower()
                    score = 0
                    if c_furn and c_furn.lower() in hay:
                        score += 3
                    if c_room and c_room.lower() in hay:
                        score += 2
                    if c_place and c_place.lower() in hay:
                        score += 1
                    scored_local.append((score, mem))
                scored_local.sort(key=lambda pair: pair[0], reverse=True)
                for _score, mem in scored_local:
                    _append_capsule(
                        self._normalize_memory_capsule(
                            mem.to_dict(),
                            source="local",
                            fallback_place_name=c_place,
                            fallback_city=c_city,
                            fallback_room_name=c_room,
                            fallback_furniture=c_furn,
                            match_scope="place",
                        )
                    )

        final_items = capsules[:bounded_limit]
        if external_bridge is None and not mc_degraded_error:
            with self._cache_lock:
                if len(self._location_cache) >= LOCATION_CACHE_MAX_ENTRIES:
                    oldest_key = min(self._location_cache, key=lambda k: self._location_cache[k][0])
                    self._location_cache.pop(oldest_key, None)
                self._location_cache[cache_key] = (now, [dict(item) for item in final_items])
                if c_pid:
                    # Only write strictly exact-place items into place_sync cache (prevent city/search pollution!)
                    exact_items = [
                        dict(item)
                        for item in final_items
                        if item.get("match_scope") == "place"
                        and (not item.get("place_id") or item.get("place_id") == c_pid)
                    ]
                    if exact_items or exact_place_only:
                        self._location_cache[
                            ("place_sync", resolved_uid, env["bot_id"], env["persona_id"], c_rid, c_wid, c_pid)
                        ] = (
                            now,
                            exact_items,
                        )
        return final_items

    async def stage_atlas_jump(
        self,
        *,
        geo_place_id: str = "",
        place_name: str = "",
        memory_id: str = "",
        world_id: str = "",
        view: str = "atlas",
        tab: str = "vector",
        dim: str = "3d",
        ttl_seconds: float = 120.0,
        scope: str = "private",
        user_id: str = "",
    ) -> dict[str, Any]:
        """Stage an in-process 3D memory atlas navigation intent via weak-coupled duck typing.

        Degrades gracefully (zero error) when ``astrbot_plugin_memory_companion`` is not
        installed or is an older version without ``set_pending_atlas_intent``.
        """
        norm_scope = (scope or "private").strip().lower() or "private"
        clean_view = _clean_str(view or "atlas", 24) or "atlas"
        clean_tab = _clean_str(tab or "vector", 24) or "vector"
        clean_dim = _clean_str(dim or "3d", 16) or "3d"
        clean_place_id = _clean_str(geo_place_id, 96)
        clean_place_name = _clean_str(place_name, 80)
        clean_memory_id = _clean_str(memory_id, 96)
        clean_world_id = _clean_str(world_id, 96)
        clean_uid = _clean_str(user_id or current_scope()[0] or "", 64)
        clamped_ttl = max(15.0, min(600.0, float(ttl_seconds or 120.0)))

        query: dict[str, str] = {
            "view": clean_view,
            "tab": clean_tab,
            "dim": clean_dim,
        }
        if clean_place_id:
            query["geo_place_id"] = clean_place_id
        if clean_place_name:
            query["place_name"] = clean_place_name
        if clean_memory_id:
            query["memory_id"] = clean_memory_id
        if clean_world_id:
            query["world_id"] = clean_world_id

        base_resp: dict[str, Any] = {
            "ok": True,
            "installed": False,
            "intent_staged": False,
            "matched_count": None,
            "target_plugin": "astrbot_plugin_memory_companion",
            "target_page": "记忆面板",
            "query": query,
        }

        external_bridge = self.get_external_bridge()
        if not self._is_external_bridge_usable(external_bridge):
            base_resp["matched_count"] = 0
            return base_resp

        base_resp["installed"] = True
        if norm_scope != "private":
            base_resp["matched_count"] = 0
            return base_resp

        intent_payload: dict[str, Any] = {
            **query,
            "source": SOURCE_SURFACE,
        }
        if clean_uid:
            intent_payload["user_id"] = clean_uid

        # Duck-type across bridge / underlying service / plugin (newest first, fallback alias)
        candidates = (
            external_bridge,
            getattr(external_bridge, "_service", None),
            getattr(external_bridge, "service", None),
            getattr(external_bridge, "_plugin", None),
        )
        target_fn: Any = None
        for obj in candidates:
            if obj is None:
                continue
            for method_name in ("set_pending_atlas_intent", "stage_navigation_intent"):
                fn = getattr(obj, method_name, None)
                if callable(fn):
                    target_fn = fn
                    break
            if target_fn is not None:
                break

        if target_fn is None:
            return base_resp

        try:
            call_kwargs: dict[str, Any] = {}
            try:
                sig = inspect.signature(target_fn)
                if "ttl_seconds" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    call_kwargs["ttl_seconds"] = clamped_ttl
            except (TypeError, ValueError):
                pass
            raw_res = target_fn(intent_payload, **call_kwargs)
            if inspect.isawaitable(raw_res):
                raw_res = await asyncio.wait_for(raw_res, timeout=DEFAULT_BRIDGE_READ_TIMEOUT)
            if isinstance(raw_res, Mapping):
                if raw_res.get("ok") is False:
                    return base_resp
                base_resp["intent_staged"] = True
                mc = raw_res.get("matched_count")
                if isinstance(mc, (int, float)) and not isinstance(mc, bool):
                    base_resp["matched_count"] = max(0, int(mc))
                if raw_res.get("intent_id"):
                    base_resp["intent_id"] = str(raw_res["intent_id"])[:64]
            elif raw_res is not False:
                base_resp["intent_staged"] = True
        except Exception as exc:
            diagnostics.logger.debug("memory_companion set_pending_atlas_intent degraded safely: %s", type(exc).__name__)
        return base_resp

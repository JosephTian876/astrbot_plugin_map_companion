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
import inspect
import weakref
from collections.abc import Mapping
from typing import Any

from . import diagnostics
from .extension_window import MAP_ID, MEMORY_ID, active_star
from .memory_cache import RecallCache

try:
    from ..core.map_service import MapCompanionService
    from ..core.memory_recall import capsule_key, normalize_capsule, rank_capsules
    from ..core.private_identity import verified_identity
    from ..core.services.role_scope import current_scope
    from ..core.world_models import PlaceNode
    from .peer_probe import PeerCapabilities, discard_awaitable
except ImportError:
    from core.map_service import MapCompanionService
    from core.memory_recall import capsule_key, normalize_capsule, rank_capsules
    from core.private_identity import verified_identity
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


_DURABLE_EVENT_KINDS: frozenset[str] = frozenset({
    "journey_milestone",
    "co_build_milestone",
    "memory_seal",
    "milestone",
    "manual_pin",
})

VALID_GEO_EVENT_KINDS: frozenset[str] = frozenset({
    "footprint",
    "room_build",
    "photo_pin",
    "co_build_milestone",
    "wishlist",
}) | _DURABLE_EVENT_KINDS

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


def discover_memory_companion_bridge(context: Any | None = None) -> Any | None:
    """Resolve only the active memory plugin and respect its independent bridge toggle."""
    plugin = active_star(context, MEMORY_ID)
    bridge = getattr(plugin, "memory_companion", None)
    config = getattr(getattr(plugin, "service", None), "config", None)
    enabled = getattr(config, "bool", None)
    if callable(enabled) and not enabled("private_companion_bridge.enabled", True):
        return None
    return bridge


class WriteReceipt(dict[str, Any]):
    """Only the public response fields are serialized. In-process callers may await completion."""

    completion: asyncio.Task[None] | None = None
    worker_completion: Any = None


class MemoryBridge:
    """Weak-coupled read/write bridge for geo-tagged memories."""

    def __init__(self, service: MapCompanionService, *, context: Any = None) -> None:
        self.service = service
        self._context = context
        self._recall = RecallCache(limit=LOCATION_CACHE_MAX_ENTRIES, ttl=LOCATION_CACHE_TTL_SECONDS)
        self._location_cache = self._recall.rows
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self._thread_writes: set[Any] = set()
        self._peer_ref: weakref.ReferenceType[Any] | None = None

    def invalidate_location_cache(self) -> None:
        """Clear the short-TTL location memory capsule cache after writes."""
        self._recall.clear()

    def get_external_bridge(self) -> Any | None:
        if not self.service.config.get("enable_companion_bridge", True):
            return None
        return discover_memory_companion_bridge(self._context)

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
    def _apply_receipt(receipt: dict[str, Any], result: Any) -> None:
        """Queued work is not durable. Require a persistent ID for every new record."""
        writes = receipt["method"] in ("record_capsule", "record_event")
        doc = result if isinstance(result, Mapping) else {}
        raw_id = doc.get("memory_id") if doc else result
        memory_id = raw_id.strip() if isinstance(raw_id, str) else ""
        status = str(doc.get("status") or "").strip()
        if writes:
            ok = bool(memory_id and doc.get("ok") is not False and status in ("", "recorded", "deduplicated"))
        else:
            confirmed = doc.get(receipt["operation"], doc.get("ok"))
            ok = result is True or (confirmed is True and doc.get("ok") is not False)
        receipt.update(
            ok=ok, queued=False, status=(status or "recorded") if ok else ("unknown" if status == "unknown" else "rejected"),
            reason="" if ok else str(doc.get("reason") or "peer_rejected"),
        )
        if writes:
            receipt.update(memory_id=memory_id if ok else "", emitted=ok, forwarded=ok)
        else:
            receipt[receipt["operation"]] = ok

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
        await self._recall.close()
        pending = [t for t in list(self._pending_tasks) if not t.done()]
        pending.extend(asyncio.wrap_future(f) for f in list(self._thread_writes) if not f.done())
        if not pending:
            return
        try:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=max(0.1, float(timeout)))
        except asyncio.TimeoutError:
            diagnostics.logger.debug("memory_companion pending write drain timed out (%d tasks)", len(pending))

    def _settle_maybe_async(
        self, result: Any, *, method: str, key: str, operation: str = "emitted",
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        receipt = WriteReceipt({
            "method": method, "operation": operation, "ok": False, "queued": False, "status": "unknown",
            "idempotency_key": key, "reason": "", "emitted": False, "forwarded": False, operation: False,
        })
        if metadata is not None:
            receipt["metadata"] = dict(metadata)
        if not inspect.isawaitable(result):
            self._apply_receipt(receipt, result)
            self.invalidate_location_cache()
            return receipt

        async def finish() -> None:
            try:
                value = await asyncio.wait_for(result, timeout=15.0)
                self._apply_receipt(receipt, value)
            except asyncio.CancelledError:
                receipt.update(queued=False, status="unknown", reason="cancelled")
                raise
            except Exception as exc:
                receipt.update(queued=False, status="unknown", reason="write_unconfirmed")
                diagnostics.logger.warning("Memory write unconfirmed (%s): %s", method, type(exc).__name__)
            finally:
                self.invalidate_location_cache()

        receipt.update(queued=True, status="queued")
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            task = loop.create_task(finish())
            receipt.completion = task
            self._pending_tasks.add(task)
            task.add_done_callback(self._pending_tasks.discard)
        else:
            owner = getattr(self.service, "_main_event_loop", None)
            if owner is None or owner.is_closed() or not owner.is_running():
                discard_awaitable(result)
                receipt.update(queued=False, status="rejected", reason="no_event_loop")
            else:
                pending = finish()
                try:
                    future = asyncio.run_coroutine_threadsafe(pending, owner)
                    receipt.worker_completion = future
                    self._thread_writes.add(future)
                    future.add_done_callback(self._thread_writes.discard)
                except RuntimeError:
                    pending.close()
                    discard_awaitable(result)
                    receipt.update(queued=False, status="unknown", reason="schedule_failed")
        return receipt

    def _resolve_mc_identity_envelope(
        self, *, explicit_user_id: str = "", role_id: str = "", scope: str = "private", group_id: str = "",
    ) -> dict[str, Any]:
        target = self.service.memory_target(role_id)
        env: dict[str, Any] = verified_identity(
            target, explicit_user_id=explicit_user_id, role_id=role_id, scope=scope, group_id=group_id,
        )
        if target and target.get("extension_id") == MAP_ID:
            auth = {key: target.get(key) for key in (
                "extension_id", "authorization_version", "account_id", "window_id",
            )}
            if "memory.sync" not in target.get("capabilities", ()) or not all(auth.values()):
                env["identity_error"] = "capability_denied"
            else:
                env.update(role_id=target["role_id"], target_authorization=auth)
        return env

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
        if env.get("target_authorization"):
            return None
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
            ev_meta["idempotency_key"] = idem_key
            ev_meta["external_event_id"] = idem_key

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
        }
        if importance is not None:
            ev_kwargs["importance"] = float(importance)
        ev_kwargs = {k: v for k, v in ev_kwargs.items() if v is not None}
        if not all(event_pc.accepts(k) for k in ("visibility", "metadata", "scope")):
            return None
        ev_kwargs = event_pc.filter_kwargs(ev_kwargs)
        if not event_pc.can_call(**ev_kwargs):
            return None
        try:
            res = event_pc.call(**ev_kwargs)
            return self._settle_maybe_async(res, method="record_event", key=idem_key, metadata=metadata)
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
        return self.emit_capsule(
            role_id=role_id, world_id=world_id, place=place, event_kind=geo_event_kind or "footprint",
            title=title, content=content, co_present=co_present, user_id=user_id, room_id=room_id,
            room_name=room_name, scope=scope, visibility=visibility, group_id=group_id, external_bridge=external_bridge,
        )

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

        eff_visibility = "group_public" if eff_scope == "group" else "private_pair"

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
            or extra_dict.get("event_id")
            or f"{role_id}|{world_id}|{place.place_id}|{eff_geo_kind}|{title}|{content}"
        ).strip()
        idem_key = capsule_key(seed_id)
        capsule_meta: dict[str, Any] = self._merge_bridge_meta(
            {
                **geo_meta,
                "capsule_kind": str(event_kind or "landmark_visit").strip()[:48],
                "co_present": co_present,
                "idempotency_key": idem_key,
                "scope": eff_scope,
                "visibility": eff_visibility,
                **({"durability": eff_durability} if eff_durability else {}),
            },
            role_id=env["role_id"],
            title=title,
        )
        if isinstance(extra_meta, dict):
            for k, v in extra_meta.items():
                key_clean = str(k)[:48]
                if key_clean == "tags" or key_clean in env:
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

        if env["identity_error"] or not world_id or place.world_id != world_id:
            return {"emitted": False, "forwarded": False, "status": "rejected",
                    "reason": env["identity_error"] or "world_mismatch", "metadata": capsule_meta}
        if eff_scope == "group" and visibility not in ("public", "group_public"):
            return {"emitted": False, "forwarded": False, "status": "rejected", "reason": "visibility_conflict"}
        for key in ("user_id", "owner_bot_id", "bot_id", "persona_id", "session_id", "platform", "group_id", "role_id"):
            if extra_dict.get(key) and str(extra_dict[key]) != env[key]:
                return {"emitted": False, "forwarded": False, "status": "rejected", "reason": "identity_conflict"}
        capsule_meta["external_event_id"] = idem_key

        # Priority 1: Official record_capsule seam (exact #173 signature filtered via PeerCallable!)
        capsule_pc = caps.get("record_capsule")
        if capsule_pc is not None:
            capsule_kwargs: dict[str, Any] = {
                "role_id": env["role_id"],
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

            if "target_authorization" in env:
                if not capsule_pc.accepts("target_authorization"):
                    return {"emitted": False, "forwarded": False, "reason": "signature_incompatible"}
                capsule_kwargs["target_authorization"] = env["target_authorization"]
            if capsule_pc.accepts("return_receipt"):
                capsule_kwargs["return_receipt"] = True
            if capsule_pc.accepts("external_event_id"):
                capsule_kwargs["external_event_id"] = idem_key
            if not capsule_pc.accepts("visibility") or not capsule_pc.accepts("metadata"):
                return {"emitted": False, "forwarded": False, "reason": "signature_incompatible"}
            # Older capsule APIs receive attribution through their explicit metadata argument.
            missing = {k: v for k, v in env.items() if v and not capsule_pc.accepts(k)}
            capsule_kwargs["metadata"] = {**capsule_meta, **missing}
            filtered = capsule_pc.filter_kwargs(capsule_kwargs)
            if not capsule_pc.can_call(**filtered):
                return {"emitted": False, "forwarded": False, "reason": "signature_incompatible"}
            try:
                res = capsule_pc.call(**filtered)
                return self._settle_maybe_async(res, method="record_capsule", key=idem_key, metadata=capsule_meta)
            except Exception as exc:
                diagnostics.logger.debug("Memory capsule unconfirmed: %s", type(exc).__name__)
                return {"emitted": False, "forwarded": False, "status": "unknown", "reason": "write_unconfirmed"}

        fallback = self._try_record_event_fallback(
            caps, env=env, content=formatted_content, visibility=eff_visibility,
            memory_type="shared_experience" if co_present else "map_capsule",
            metadata=capsule_meta, idem_key=idem_key, importance=eff_importance,
        )
        if fallback is not None:
            return fallback
        return {"emitted": False, "forwarded": False, "metadata": capsule_meta,
                "reason": "no_group_channel" if eff_scope == "group" else "no_private_channel"}

    def update_capsule_sync(
        self,
        *,
        role_id: str = "",
        world_id: str = "",
        place: PlaceNode | None = None,
        memory_id: str = "",
        idempotency_key: str = "",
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
        idem_key = capsule_key(idempotency_key or ref_id)
        env = self._resolve_mc_identity_envelope(
            explicit_user_id=user_id,
            role_id=role_id,
            scope=scope,
            group_id=group_id,
        )
        upd_pc = caps.get("update_capsule")
        if upd_pc is None:
            # Never fall back to emit_capsule on edit (prevents duplicate rows or silent dedup drops!)
            return {"updated": False, "reason": "method_unavailable", "idempotency_key": idem_key}

        if env["identity_error"] or not world_id or not ref_id:
            return {"updated": False, "reason": env["identity_error"] or "missing_attribution"}
        if place is not None and place.world_id != world_id:
            return {"updated": False, "reason": "world_mismatch"}
        upd_kwargs: dict[str, Any] = {
            "memory_id": memory_id,
            "pin_id": pin_id,
            "idempotency_key": idem_key,
            "external_event_id": idem_key,
            "role_id": env["role_id"],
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
                role_id=env["role_id"],
                title=title,
            )
        upd_kwargs.update(
            platform=env["platform"], persona_id=env["persona_id"], session_id=env["session_id"],
            group_id=env["group_id"], geo_world_id=world_id, scope=env["scope"],
        )
        if "target_authorization" in env:
            if not upd_pc.accepts("target_authorization"):
                return {"updated": False, "reason": "signature_incompatible"}
            upd_kwargs["target_authorization"] = env["target_authorization"]
        filtered = upd_pc.filter_kwargs({k: v for k, v in upd_kwargs.items() if v not in ("", None)})
        if not self._can_mutate(upd_pc, filtered):
            return {"updated": False, "reason": "signature_incompatible", "idempotency_key": idem_key}
        try:
            res = upd_pc.call(**filtered)
            return self._settle_maybe_async(res, method=upd_pc.name, key=idem_key, operation="updated")
        except Exception as exc:
            diagnostics.logger.debug("memory_companion %s skipped: %s", upd_pc.name, type(exc).__name__)
            return {"updated": False, "reason": "error", "idempotency_key": idem_key}

    @staticmethod
    def _can_mutate(method: Any, params: dict[str, Any]) -> bool:
        fields = {"user_id", "owner_bot_id", "platform", "persona_id", "session_id", "role_id", "geo_world_id"}
        if params.get("scope") == "group":
            fields.add("group_id")
        return fields <= params.keys() and method.can_call(**params)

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
        idem_key = capsule_key(ref_id)
        del_pc = caps.first(("delete_capsule", "soft_delete_capsule"))
        if del_pc is None:
            return {"deleted": False, "reason": "method_unavailable", "idempotency_key": idem_key}
        env = self._resolve_mc_identity_envelope(
            explicit_user_id=user_id,
            role_id=role_id,
            scope=scope,
            group_id=group_id,
        )
        if env["identity_error"] or not world_id or not ref_id:
            return {"deleted": False, "reason": env["identity_error"] or "missing_attribution"}
        del_kwargs: dict[str, Any] = {
            "memory_id": ref_id,
            "id": ref_id,
            "pin_id": pin_id,
            "idempotency_key": idem_key,
            "external_event_id": idem_key,
            "role_id": env["role_id"],
            "user_id": env["user_id"],
            "bot_id": env["bot_id"],
            "owner_bot_id": env["owner_bot_id"],
            "geo_world_id": world_id,
            "geo_place_id": place_id,
            "source_plugin": SOURCE_PLUGIN_ID,
            "source_surface": SOURCE_SURFACE,
        }
        del_kwargs.update(
            platform=env["platform"], persona_id=env["persona_id"], session_id=env["session_id"],
            group_id=env["group_id"], geo_world_id=world_id, scope=env["scope"],
        )
        if "target_authorization" in env:
            if not del_pc.accepts("target_authorization"):
                return {"deleted": False, "reason": "signature_incompatible"}
            del_kwargs["target_authorization"] = env["target_authorization"]
        filtered = del_pc.filter_kwargs({k: v for k, v in del_kwargs.items() if v not in ("", None)})
        if not self._can_mutate(del_pc, filtered):
            return {"deleted": False, "reason": "signature_incompatible", "idempotency_key": idem_key}
        try:
            res = del_pc.call(**filtered)
            return self._settle_maybe_async(res, method=del_pc.name, key=idem_key, operation="deleted")
        except Exception as exc:
            diagnostics.logger.debug("memory_companion %s skipped: %s", del_pc.name, type(exc).__name__)
            return {"deleted": False, "reason": "error", "idempotency_key": idem_key}

    @staticmethod
    def _recall_key(env: Mapping[str, Any], world_id: str, place_id: str) -> tuple[str, ...]:
        auth = env.get("target_authorization", {})
        return (
            "place_sync", auth.get("authorization_version", ""), auth.get("account_id", ""), auth.get("window_id", ""), env["user_id"], env["owner_bot_id"], env["platform"],
            env["session_id"], env["persona_id"], env["role_id"], world_id, place_id,
        )

    def _recall_peer(self, env: Mapping[str, str], explicit_peer: Any = None) -> Any:
        if env["identity_error"] or not self.service.config.get("enable_companion_bridge", True):
            return None
        peer = explicit_peer if explicit_peer is not None else self.get_external_bridge()
        return peer if self._is_external_bridge_usable(peer) else None

    def query_place_memories(
        self, *, role_id: str, place_id: str, world_id: str | None = None, user_id: str = "",
        scope_kind: str = "private", limit: int = 5, external_bridge: Any | None = None,
    ) -> list[dict[str, Any]]:
        """Serve exact hits immediately and warm a missing asynchronous result once."""
        if not world_id:
            role_id, world, _, _ = self.service.resolve_active_context(role_id=role_id)
            world_id = world.world_id
        private = scope_kind == "private"
        limit = max(1, min(30, int(limit)))
        local = self.service.storage.list_place_memories(
            world_id, place_id=place_id, include_private=private, limit=limit, role_id=role_id,
        )
        rows = [mem.to_dict() for mem in local]
        if not private:
            return rows
        env = self._resolve_mc_identity_envelope(explicit_user_id=user_id, role_id=role_id)
        peer = self._recall_peer(env, external_bridge)
        epoch = self._recall.observe(peer)
        if peer is None:
            return rows
        key = self._recall_key(env, world_id, place_id)
        hits = self._recall.get(key, epoch)
        if hits is None:
            refresh = self.query_location_memories(
                "", role_id=role_id, world_id=world_id, place_id=place_id, user_id=user_id,
                limit=limit, exact_place_only=True, external_bridge=external_bridge, include_local=False,
            )
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                task = loop.create_task(refresh)
                self._pending_tasks.add(task)
                task.add_done_callback(self._pending_tasks.discard)
            else:
                owner = getattr(self.service, "_main_event_loop", None)
                try:
                    if owner is not None and owner.is_running():
                        request = asyncio.run_coroutine_threadsafe(refresh, owner)
                        hits = request.result(timeout=DEFAULT_BRIDGE_READ_TIMEOUT + 0.5)
                    else:
                        hits = asyncio.run(refresh)
                except Exception as exc:
                    refresh.close()
                    diagnostics.logger.debug("Memory refresh skipped: %s", type(exc).__name__)
        local_ids = {capsule_key(mem.memory_id) for mem in local}
        rows.extend(row for row in hits or () if row.get("external_event_id") not in local_ids)
        return rows[:limit]

    @staticmethod
    async def _invoke_bridge_read(
        fn: Any, *args: Any, timeout_seconds: float = DEFAULT_BRIDGE_READ_TIMEOUT, **kwargs: Any,
    ) -> list[Any]:
        async def read() -> Any:
            if inspect.iscoroutinefunction(fn):
                return await fn(*args, **kwargs)
            result = await asyncio.to_thread(fn, *args, **kwargs)
            return await result if inspect.isawaitable(result) else result

        result = await asyncio.wait_for(read(), timeout=max(0.1, float(timeout_seconds)))
        if not isinstance(result, list):
            raise ValueError("invalid recall response")
        return result

    async def _read_external(
        self, peer: Any, env: dict[str, str], *, world_id: str, place_id: str, place_name: str,
        city: str, room_id: str, query: str, exact: bool, limit: int, timeout_seconds: float,
    ) -> tuple[list[dict[str, Any]], bool]:
        caps = PeerCapabilities(peer)
        geo = caps.get("query_geo_memories")
        search = caps.get("search")
        target = {k: v for k, v in env.items() if k != "identity_error" and v}
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        valid = True

        async def collect(method: Any, section: str, *args: Any, **params: Any) -> None:
            nonlocal valid
            kwargs = method.filter_kwargs(params)
            if method.missing_required(len(args), kwargs):
                return
            try:
                raw_rows = await self._invoke_bridge_read(method.fn, *args, timeout_seconds=timeout_seconds, **kwargs)
            except Exception as exc:
                valid = False
                diagnostics.logger.debug("Memory recall skipped: %s", type(exc).__name__)
                return
            for raw in raw_rows:
                if not isinstance(raw, dict):
                    continue
                meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
                # The host is authoritative. Discard contradictory attribution before display.
                if any(row.get(k) and str(row[k]) != v for k, v in target.items() for row in (raw, meta)):
                    continue
                item = normalize_capsule(
                    raw, source="memory_companion", fallback_place_name=place_name,
                    fallback_city=city, match_scope=section,
                )
                if not item or item["id"] in seen:
                    continue
                if world_id and item["world_id"] and item["world_id"] != world_id:
                    continue
                if section == "place" and item["place_id"] and item["place_id"] != place_id:
                    continue
                if section == "city" and item["city"].casefold() != city.casefold():
                    continue
                seen.add(item["id"])
                rows.append(item)

        if "target_authorization" in env:
            search = None
            if not geo or not geo.accepts("target_authorization"):
                return [], False
        if geo and all(geo.accepts(k) for k in ("user_id", "owner_bot_id", "role_id", "persona_id", "session_id")):
            common = dict(target, include_private=True, geo_world_id=world_id, limit=limit)
            can_geo = not world_id or geo.accepts("geo_world_id")
            if can_geo and place_id and geo.accepts("geo_place_id"):
                if room_id and geo.accepts("geo_room_id"):
                    await collect(geo, "place", geo_place_id=place_id, geo_room_id=room_id, **common)
                if len(rows) < limit:
                    await collect(geo, "place", geo_place_id=place_id, **common)
            if can_geo and not exact and city and len(rows) < limit and geo.accepts("geo_city"):
                await collect(geo, "city", geo_city=city, **common)
        if not exact and query and len(rows) < limit and search and search.accepts("session_context") and search.accepts_positional(1):
            await collect(search, "search", query, session_context=target, top_k=limit)
        return rows, valid

    async def query_location_memories(
        self, place_name: str, city: str = "", room_name: str = "", furniture_name: str = "",
        limit: int = 8, *, role_id: str = "", world_id: str = "", place_id: str = "",
        room_id: str = "", furniture_id: str = "", user_id: str = "", scope_kind: str = "private",
        external_bridge: Any | None = None, timeout_seconds: float = DEFAULT_BRIDGE_READ_TIMEOUT,
        include_local: bool = True, bypass_cache: bool = False, exact_place_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Merge the authorized local and external results before applying the page limit."""
        if scope_kind != "private":
            return []
        limit = max(1, min(30, int(limit or 8)))
        place_name = _clean_str(place_name, 80)
        city = _clean_str(city, 60)
        room_name = _clean_str(room_name, 60)
        furniture_name = _clean_str(furniture_name, 60)
        if not role_id:
            role_id = self.service.resolve_canonical_role_id(current_scope()[1])
        env = self._resolve_mc_identity_envelope(explicit_user_id=user_id, role_id=role_id)
        peer = self._recall_peer(env, external_bridge)
        epoch = self._recall.observe(peer)
        key = self._recall_key(env, world_id, place_id)
        query = " ".join(dict.fromkeys(term for term in (city, place_name, room_name, furniture_name) if term))
        cache_key = ("location", key, query, room_id, furniture_id, limit, exact_place_only)
        rows: list[dict[str, Any]] = []
        if peer is not None:
            async def load() -> list[dict[str, Any]]:
                cached = self._recall.get(cache_key, epoch) if not bypass_cache else None
                if cached is not None:
                    return cached
                items, valid = await self._read_external(
                    peer, env, world_id=world_id, place_id=place_id, place_name=place_name, city=city,
                    room_id=room_id, query=query, exact=exact_place_only, limit=limit, timeout_seconds=timeout_seconds,
                )
                if not self._is_external_bridge_usable(peer):
                    return []
                if "target_authorization" in env:
                    current = await asyncio.to_thread(
                        self._resolve_mc_identity_envelope, explicit_user_id=user_id, role_id=role_id,
                    )
                    if current != env:
                        self.invalidate_location_cache()
                        return []
                if valid:
                    self._recall.put(cache_key, epoch, items)
                    if place_id:
                        exact = [item for item in items if item["match_scope"] == "place"]
                        self._recall.put(key, epoch, exact)
                return items

            rows = await self._recall.read((cache_key, timeout_seconds, bypass_cache), epoch, load)
        if include_local:
            def local_records() -> list[Any]:
                wid = world_id
                if not wid:
                    _, world, _, _ = self.service.resolve_active_context(role_id=role_id)
                    wid = world.world_id
                return self.service.storage.list_place_memories(
                    wid, place_id=place_id or None, include_private=True, role_id=role_id,
                    room_id=room_id, room_name=room_name, furniture_id=furniture_id, furniture=furniture_name,
                    limit=max(2 * limit, 16),
                )

            for mem in await asyncio.to_thread(local_records):
                item = normalize_capsule(mem.to_dict(), source="local", fallback_place_name=place_name, fallback_city=city)
                if item:
                    rows.append(item)
        return rank_capsules(
            rows, room_id=room_id, room_name=room_name, furniture_id=furniture_id,
            furniture_name=furniture_name, limit=limit,
        )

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

    async def get_story_grounding_snippets(
        self,
        *,
        role_id: str = "",
        world_id: str = "",
        city: str = "",
        scope: str = "private",
        user_id: str = "",
        limit: int = 5,
    ) -> dict[str, Any]:
        """Collect compact, private-only memory & bot personal profile snippets for 1-shot story arc grounding."""
        if str(scope or "private").strip().lower() != "private":
            return {"memories": [], "bot_profile": ""}
        lim = max(1, min(8, int(limit or 5)))
        rid = role_id or self.service.resolve_canonical_role_id(current_scope()[1])
        memories_out: list[str] = []
        seen_text: set[str] = set()
        bot_profile = ""

        # 1. Recent location / geo memories (merges memory_companion + local place_memories cleanly)
        try:
            capsules = await self.query_location_memories(
                "",
                city=_clean_str(city, 48),
                limit=lim,
                role_id=rid,
                world_id=world_id,
                user_id=user_id,
                scope_kind="private",
            )
            for item in capsules[:lim]:
                if not isinstance(item, Mapping):
                    continue
                place_lbl = _clean_str(item.get("place_name") or item.get("city") or "", 20)
                body = _clean_str(item.get("content") or item.get("summary") or item.get("title") or "", 64)
                if not body:
                    continue
                line = f"{place_lbl}：{body}" if (place_lbl and place_lbl not in body) else body
                line = _clean_str(line, 76)
                if line and line not in seen_text:
                    seen_text.add(line)
                    memories_out.append(line)
        except Exception as exc:
            diagnostics.logger.debug("Story grounding geo memories skipped: %s", type(exc).__name__)

        # 2. Concise bot personal profile from memory_companion (read-only, bounded <= 160 chars)
        try:
            env = self._resolve_mc_identity_envelope(explicit_user_id=user_id, role_id=rid)
            peer = self._recall_peer(env)
            if peer is not None:
                caps = PeerCapabilities(peer)
                prof_pc = caps.get("read_bot_personal_profile")
                if prof_pc is not None:
                    kwargs = prof_pc.filter_kwargs(
                        {k: v for k, v in env.items() if k != "identity_error" and v}
                    )
                    if not prof_pc.missing_required(0, kwargs):
                        raw_prof = prof_pc.call(**kwargs)
                        if inspect.isawaitable(raw_prof):
                            raw_prof = await asyncio.wait_for(raw_prof, timeout=DEFAULT_BRIDGE_READ_TIMEOUT)
                        if isinstance(raw_prof, str):
                            bot_profile = _clean_str(raw_prof, 160)
                        elif isinstance(raw_prof, Mapping):
                            bot_profile = _clean_str(
                                raw_prof.get("summary")
                                or raw_prof.get("profile")
                                or raw_prof.get("text")
                                or raw_prof.get("content")
                                or "",
                                160,
                            )
        except Exception as exc:
            diagnostics.logger.debug("Story grounding bot profile skipped: %s", type(exc).__name__)

        return {"memories": memories_out[:lim], "bot_profile": bot_profile}

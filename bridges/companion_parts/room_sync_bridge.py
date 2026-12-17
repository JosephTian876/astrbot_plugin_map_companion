"""Stage II room sync (``companion.room-sync.v1``), room hint, and spatial interaction bridge mixin."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from typing import Any

from .. import diagnostics
from .helpers import (
    CEP_ACTIVITY_SCHEMA,
    HOUSE_STYLE_PRESETS,
    PLUGIN_ID,
    ROOM_SYNC_SCHEMA,
    ExtensionWindow,
    _room_confirmed,
    discard_awaitable,
    normalize_house_style,
    normalize_room_sync_payload,
    normalize_spatial_interaction,
    probe_callable,
    settle_awaitable,
    utc_now_iso,
)


class RoomSyncBridgeMixin:
    """Room hints, native-extension spatial interactions, and bidirectional cottage room sync."""

    # ---------------------------------- Callback (I): Structured <pc_meta> Room Hint
    def on_room_hint(self, event: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Accept structured ``room_hint`` pushed from ``private_companion``.

        Accepts both the flat ``{room, mood, surprise}`` form and Plan-A's
        ``companion.room-hint.v1`` envelope (``{"schema", "room_hint": {...}, "role_id", ...}``).
        """
        if not self._is_enabled_fn() or not isinstance(event, Mapping):
            return {"accepted": False, "reason": "disabled_or_empty"}
        self.invalidate_snapshot_cache()
        return self.service.apply_room_hint(event)

    # ---------------------------------- Stage II: native-extension spatial interactions
    async def on_spatial_interaction(self, event: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Route together/game/live/reality spatial events into ``service.on_presence_interaction``."""
        if not self._is_enabled_fn():
            return {"accepted": False, "reason": "map_companion_disabled"}
        normalized = normalize_spatial_interaction(event)
        if normalized is None:
            return {"accepted": False, "reason": "not_spatial_interaction"}
        if (
            normalized["scope_kind"] != "private"
            or event.get("group_id")
            or event.get("scope", "private") != "private"
        ):
            return {"accepted": False, "reason": "private_scope_required"}
        api = self._host_api
        if isinstance(api, ExtensionWindow):
            grant = api.callback_target(event, "role_activities.read")
            if not grant or event.get("authorization_version", grant["authorization_version"]) != grant["authorization_version"]:
                return {"accepted": False, "reason": "authorization_changed"}
            normalized.update(role_id=self.resolve_map_role_id(grant["map_role_id"]), user_id=grant["user_id"])
            return await self.service.on_presence_interaction(
                normalized,
                still_current=lambda: self._host_api is api and api.current(grant),
            )
        if event.get("schema") == CEP_ACTIVITY_SCHEMA and not (normalized["user_id"] and normalized["role_id"]):
            return {"accepted": False, "reason": "missing_attribution"}
        handler = probe_callable(self.service, "on_presence_interaction")
        if handler is None or not handler.can_call_with_payload(normalized):
            return {"accepted": False, "reason": "service_handler_absent"}
        try:
            res = await settle_awaitable(handler.call_with_payload(normalized), timeout=3.0)
        except Exception as exc:
            diagnostics.logger.debug("Spatial interaction handling skipped: %s", type(exc).__name__)
            return {"accepted": False, "reason": f"error:{type(exc).__name__}"}
        return dict(res) if isinstance(res, Mapping) else {"accepted": bool(res)}

    # ---------------------------------- Stage II: cottage <-> map room sync (companion.room-sync.v1)
    def _room_enabled(self) -> bool:
        return bool(
            self._is_enabled_fn()
            and self.service.config.get("enable_companion_bridge", True)
            and self.service.config.get("sync_cottage_house_style", True) is True
        )

    def _read_window_room(self, api, grant):
        if (
            not self._room_enabled()
            or not grant
            or "room_state.sync" not in grant["capabilities"]
            or not callable(getattr(api, "sync_room_state", None))
        ):
            return None
        result = api.sync_room_state(
            "get",
            role_id=grant["map_role_id"],
            user_id=grant["user_id"],
            authorization_version=grant["authorization_version"],
        )
        if not isinstance(result, Mapping) or result.get("ok") is not True or not api.current(grant):
            return None
        state = result.get("state")
        if (
            not isinstance(state, Mapping)
            or state.get("role_id") != grant["role_id"]
            or type(state.get("revision")) is not int
        ):
            return None
        return state

    def _update_window_style(self, api, grant, style, expected=None):
        unavailable = {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "room_state_unavailable"}
        current = self._read_window_room(api, grant)
        if not current or not style or not self._room_enabled():
            return unavailable
        revision = current["revision"]
        if expected is not None and (type(expected) is not int or expected != revision):
            return {**unavailable, "reason": "revision_conflict"}
        if current.get("house_style") != style:
            result = api.sync_room_state(
                "apply",
                {"house_style": style, "source_plugin": PLUGIN_ID, "expected_revision": revision},
                role_id=grant["map_role_id"],
                user_id=grant["user_id"],
                authorization_version=grant["authorization_version"],
            )
            if not isinstance(result, Mapping) or result.get("ok") is not True:
                return {**unavailable, "reason": "host_rejected"}
            current = result.get("state")
            if (
                not isinstance(current, Mapping)
                or current.get("house_style") != style
                or current.get("revision") != revision + 1
                or current.get("role_id") != grant["role_id"]
            ):
                return unavailable
        if self._host_api is not api or not api.current(grant):
            return {**unavailable, "reason": "authorization_changed"}
        return {
            "schema": ROOM_SYNC_SCHEMA,
            "synced": True,
            "direction": "push",
            "house_style": style,
            "revision": current["revision"],
        }

    async def on_room_sync(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The bus carries a revision hint. Re-read the authorized document before applying it."""
        no = {"schema": ROOM_SYNC_SCHEMA, "accepted": False, "applied": False}
        if not self._room_enabled():
            return {**no, "reason": "room_sync_disabled"}
        if not isinstance(payload, Mapping) or payload.get("schema", ROOM_SYNC_SCHEMA) != ROOM_SYNC_SCHEMA:
            return {**no, "reason": "invalid_room_sync"}
        if payload.get("origin") == "map_companion" or payload.get("source_plugin") == PLUGIN_ID:
            return {**no, "reason": "echo_suppressed"}
        self.invalidate_snapshot_cache()
        api = self._available_api()
        grant = None
        role = self.resolve_map_role_id(str(payload.get("role_id") or ""))
        if isinstance(api, ExtensionWindow):
            grant = api.callback_target(payload, "room_state.sync")
            if not grant:
                return {**no, "reason": "authorization_changed"}
            role = self.resolve_map_role_id(grant["map_role_id"])
            position = await asyncio.to_thread(self.service.storage.get_presence, role)
            if not position:
                return {**no, "reason": "missing_position"}
            state = await asyncio.to_thread(self._read_window_room, api, grant)
            revision = payload.get("revision")
            if not state or (revision is not None and revision != state.get("revision")):
                return {**no, "reason": "stale_revision"}
            if state.get("source_plugin") == PLUGIN_ID:
                return {**no, "reason": "echo_suppressed"}
            payload = {**state, "role_id": role, "world_id": position.world_id, "origin": "private_companion"}
        elif payload.get("revision") is None:
            payload = await asyncio.to_thread(self.pull_room_sync, role_id=role)
            if not payload or payload.get("revision") is None:
                return {**no, "reason": "revision_required"}
        if not any(key in payload for key in ("house_style", "houseStyle", "decor_style")):
            return {**no, "reason": "style_unavailable"}
        if not self._room_enabled() or (grant and (self._host_api is not api or not api.current(grant))):
            return {**no, "reason": "authorization_changed"}
        apply = probe_callable(self.service, "apply_room_sync")
        if apply is None:
            return {**no, "reason": "service_handler_absent"}
        try:
            extra = {}
            if grant:
                extra["still_current"] = lambda: self._host_api is api and api.current(grant)
            result = await settle_awaitable(apply.call_with_payload(payload, **extra), timeout=3.0)
        except Exception as exc:
            diagnostics.logger.debug("Inbound room sync skipped: %s", type(exc).__name__)
            return {**no, "reason": "apply_failed"}
        return {"schema": ROOM_SYNC_SCHEMA, **dict(result)}

    async def push_room_sync(self, payload: Mapping[str, Any] | None) -> bool:
        """Outbound map -> cottage ``companion.room-sync.v1`` push (capability-probed, never raises).

        Prefers a native host room-sync endpoint (``apply_room_sync``); otherwise degrades to the
        lossless ``patch_cottage_room_layout({"houseStyle": ...})`` decor patch (stations preserved).
        Returns ``True`` only when the host acknowledged the sync.
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return False
        if not bool(self.service.config.get("sync_cottage_house_style", True)):
            return False
        doc = normalize_room_sync_payload(payload, default_origin="map_companion")
        if doc is None or doc["origin"] != "map_companion":
            return False  # never bounce cottage-originated documents back to the cottage
        api = self._available_api()
        caps = self._peer(api)
        if caps is None:
            return False
        style = doc["decor_style"]
        if not style:
            return False
        if isinstance(api, ExtensionWindow):
            grant = self._window_target(role_id=doc["role_id"], user_id=doc["user_id"])
            result = await asyncio.to_thread(
                self._update_window_style, api, grant, style, payload.get("expected_revision")
            )
            return bool(result["synced"])
        ids = self._identity_kwargs(api, user_id=doc["user_id"], role_id=doc["role_id"])
        doc = {key: doc[key] for key in ("schema", "origin", "role_id", "user_id", "decor_style", "updated_at")}
        try:
            sync_prim = caps.get("sync_room_state")
            if sync_prim is not None:
                prim_payload = {"source_plugin": PLUGIN_ID, "house_style": style}
                if type(payload.get("expected_revision")) is int:
                    prim_payload["expected_revision"] = payload["expected_revision"]
                if sync_prim.can_call("apply", prim_payload, **ids):
                    res = await settle_awaitable(sync_prim.call("apply", prim_payload, **ids), timeout=3.0)
                    return _room_confirmed(res)

            # Legacy fallback: apply_room_sync / patch_cottage_room_layout
            native = caps.first(("apply_room_sync", "push_room_sync", "on_room_sync"))
            if native is not None and native.can_call_with_payload(doc, **ids):
                return _room_confirmed(await settle_awaitable(native.call_with_payload(doc, **ids), timeout=3.0))
            style = normalize_house_style(doc["decor_style"]) if doc["decor_style"] else ""
            patcher = caps.get("patch_cottage_room_layout")
            if patcher is None or not style:
                return False
            patch = {
                "schema": ROOM_SYNC_SCHEMA,
                "houseStyle": style,
                "preserve_stations": True,
                "source_plugin": PLUGIN_ID,
                "updated_at": doc["updated_at"],
            }
            if not patcher.can_call_with_payload(patch, **ids):
                return False
            return _room_confirmed(await settle_awaitable(patcher.call_with_payload(patch, **ids), timeout=3.0))
        except Exception as exc:
            diagnostics.logger.debug("Outbound cottage room sync skipped: %s", type(exc).__name__)
            return False

    def pull_room_sync(
        self,
        *,
        user_id: str = "",
        role_id: str = "",
        host_api: Any | None = None,
    ) -> dict[str, Any] | None:
        """Read the latest cottage ``companion.room-sync.v1`` envelope (prefers CEP v1 ``sync_room_state('get')``)."""
        if not self._room_enabled():
            return None
        api = self._available_api(host_api)
        if isinstance(api, ExtensionWindow):
            grant = self._window_target(user_id=user_id, role_id=role_id)
            state = self._read_window_room(api, grant)
            if not state:
                return None
            return normalize_room_sync_payload(
                {
                    "role_id": self.resolve_map_role_id(grant["map_role_id"]),
                    "origin": "private_companion",
                    "revision": state["revision"],
                    "source_plugin": state.get("source_plugin") or "",
                    "house_style": state.get("house_style"),
                }
            )
        caps = self._peer(api)
        if caps is None:
            return None
        ids = self._identity_kwargs(api, user_id=user_id, role_id=role_id)

        # Priority 1: CEP v1 minimal primitive #3 — sync_room_state("get", **ids)
        sync_prim = caps.get("sync_room_state")
        if sync_prim is not None and sync_prim.can_call("get", **ids):
            try:
                raw = sync_prim.call("get", **ids)
                if not discard_awaitable(raw) and isinstance(raw, Mapping) and raw.get("ok") is not False:
                    st = raw.get("state") if isinstance(raw.get("state"), Mapping) else raw
                    meta = st.get("metadata") if isinstance(st.get("metadata"), Mapping) else {}
                    style = normalize_house_style(st.get("house_style") or st.get("houseStyle") or meta.get("decor_style"))
                    envelope: dict[str, Any] = {
                        "schema": ROOM_SYNC_SCHEMA,
                        "revision": st.get("revision"),
                        "source_plugin": st.get("source_plugin") or "",
                        "role_id": str(st.get("role_id") or ids.get("role_id") or ""),
                        "user_id": str(ids.get("user_id") or ""),
                        "origin": "private_companion",
                        "decor_style": style,
                        "window": meta.get("window") if isinstance(meta.get("window"), Mapping) else {},
                        "wardrobe": meta.get("wardrobe") if isinstance(meta.get("wardrobe"), Mapping) else {},
                        "travel_frame": meta.get("travel_frame") if isinstance(meta.get("travel_frame"), Mapping) else {},
                        "updated_at": str(st.get("updated_at") or meta.get("updated_at") or ""),
                    }
                    if style or envelope["window"] or envelope["wardrobe"] or envelope["travel_frame"] or st.get("revision"):
                        norm = normalize_room_sync_payload(envelope, default_origin="private_companion")
                        if norm is not None:
                            return norm
            except Exception as exc:
                diagnostics.logger.debug("sync_room_state('get') skipped: %s", type(exc).__name__)

        reader = caps.get("get_room_sync_state")
        if reader is not None and reader.can_call(**ids):
            try:
                raw = reader.call(**ids)
                if not discard_awaitable(raw) and isinstance(raw, Mapping) and raw:
                    norm = normalize_room_sync_payload(raw, default_origin="private_companion")
                    if norm is not None:
                        return norm
            except Exception as exc:
                diagnostics.logger.debug("get_room_sync_state skipped: %s", type(exc).__name__)
        getter = caps.get("get_cottage_room_layout")
        if getter is not None and getter.can_call(**ids):
            try:
                layout = getter.call(**ids)
                if not discard_awaitable(layout) and isinstance(layout, Mapping):
                    inner = layout.get("layout") if isinstance(layout.get("layout"), Mapping) else layout
                    style = normalize_house_style(inner.get("houseStyle") or inner.get("house_style"))
                    if style:
                        return normalize_room_sync_payload(
                            {
                                "schema": ROOM_SYNC_SCHEMA,
                                "role_id": ids.get("role_id", ""),
                                "user_id": ids.get("user_id", ""),
                                "origin": "private_companion",
                                "decor_style": style,
                            },
                            default_origin="private_companion",
                        )
            except Exception as exc:
                diagnostics.logger.debug("get_cottage_room_layout pull_room_sync skipped: %s", type(exc).__name__)
        return None

    # ---------------------- Opt-In Cottage House Style Sync (companion.room-sync.v1)
    def sync_cottage_house_style(
        self,
        house_style: str = "",
        *,
        direction: str = "push",
        user_id: str = "",
        host_api: Any | None = None,
        role_id: str = "",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """Opt-in ``companion.room-sync.v1`` sync for ``houseStyle`` with ``private_companion`` Cottage.

        Prefers CEP v1 minimal primitive ``sync_room_state("get"|"apply", ...)`` and falls back to
        legacy ``get_cottage_room_layout`` / ``patch_cottage_room_layout``.
        Strictly syncs ONLY ``houseStyle`` (``classic|cabin|coastal|french|loft|washitsu``)
        and NEVER overwrites Cottage's 10 functional capability stations!
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "bridge_disabled"}
        if not bool(self.service.config.get("sync_cottage_house_style", True)):
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "room_sync_disabled"}

        api = self._available_api(host_api)
        if api is None:
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "companion_absent"}

        norm_style = normalize_house_style(house_style)
        dir_norm = "pull" if str(direction or "").strip().lower() == "pull" else "push"
        if isinstance(api, ExtensionWindow):
            grant = self._window_target(user_id=user_id, role_id=role_id)
            if dir_norm == "push":
                return self._update_window_style(api, grant, norm_style, expected_revision)
            state = self._read_window_room(api, grant)
            style = normalize_house_style(state.get("house_style")) if state else ""
            return {
                "schema": ROOM_SYNC_SCHEMA,
                "synced": bool(style),
                "direction": "pull",
                "house_style": style,
                "revision": state.get("revision") if state else None,
            }
        uid = str(user_id or "").strip()
        if not uid:
            try:
                uid = str(self.get_companion_snapshot().get("user_id") or "").strip()
            except Exception:
                uid = ""

        caps = self._peer(api)
        ids: dict[str, str] = {"user_id": uid} if uid else {}
        if self._resolved_role_id:
            ids["role_id"] = self._resolved_role_id

        sync_prim = caps.get("sync_room_state") if caps is not None else None
        if dir_norm == "pull":
            if sync_prim is not None and sync_prim.can_call("get", **ids):
                try:
                    raw_res = sync_prim.call("get", **ids)
                except Exception:
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "host_unavailable"}
                if discard_awaitable(raw_res):
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "async_layout_requires_await"}
                if isinstance(raw_res, Mapping) and raw_res.get("ok") is not False:
                    st = raw_res.get("state") if isinstance(raw_res.get("state"), Mapping) else raw_res
                    pulled = normalize_house_style(st.get("house_style") or st.get("houseStyle"))
                    if pulled:
                        return {
                            "schema": ROOM_SYNC_SCHEMA,
                            "synced": True,
                            "direction": "pull",
                            "house_style": pulled,
                            "preset": HOUSE_STYLE_PRESETS.get(pulled, {}),
                        }
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "no_house_style"}
            getter = caps.get("get_cottage_room_layout") if caps is not None else None
            if getter is None:
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "api_method_absent"}
            if not getter.can_call(**ids):
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "api_signature_incompatible"}
            try:
                layout = getter.call(**ids)
            except Exception:
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "host_unavailable"}
            if discard_awaitable(layout):
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "async_layout_requires_await"}
            if not isinstance(layout, Mapping):
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "empty_layout"}
            inner = layout.get("layout") if isinstance(layout.get("layout"), Mapping) else layout
            pulled = normalize_house_style(inner.get("houseStyle") or inner.get("house_style"))
            if not pulled:
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "no_house_style"}
            return {
                "schema": ROOM_SYNC_SCHEMA,
                "synced": True,
                "direction": "pull",
                "house_style": pulled,
                "preset": HOUSE_STYLE_PRESETS.get(pulled, {}),
            }

        # Push ONLY houseStyle (never send/overwrite Cottage functional items!)
        if not norm_style:
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "invalid_house_style"}
        if sync_prim is not None:
            prim_payload = {
                "house_style": norm_style,
                "source_plugin": PLUGIN_ID,
                "metadata": {
                    "schema": ROOM_SYNC_SCHEMA,
                    "preserve_stations": True,
                    "updated_at": utc_now_iso(),
                },
            }
            if sync_prim.can_call("apply", prim_payload, **ids):
                try:
                    res = sync_prim.call("apply", prim_payload, **ids)
                    if inspect.isawaitable(res):
                        try:
                            task = asyncio.get_running_loop().create_task(res)
                            task.add_done_callback(lambda t: t.cancelled() or t.exception())
                            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "scheduled": True, "reason": "pending"}
                        except RuntimeError:
                            discard_awaitable(res)
                            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "async_patch_requires_loop"}
                    if not _room_confirmed(res):
                        return {
                            "schema": ROOM_SYNC_SCHEMA,
                            "synced": False,
                            "reason": str((res or {}).get("reason") or (res or {}).get("error") or "host_rejected")
                            if isinstance(res, Mapping)
                            else "host_rejected",
                        }
                    return {
                        "schema": ROOM_SYNC_SCHEMA,
                        "synced": True,
                        "direction": "push",
                        "house_style": norm_style,
                        "host_result": dict(res) if isinstance(res, Mapping) else {"ok": True},
                    }
                except Exception as exc:
                    diagnostics.logger.debug("Cottage sync_room_state houseStyle push skipped: %s", type(exc).__name__)
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "host_unavailable"}
        patcher = caps.get("patch_cottage_room_layout") if caps is not None else None
        if patcher is None:
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "api_method_absent"}
        patch_payload = {
            "schema": ROOM_SYNC_SCHEMA,
            "houseStyle": norm_style,
            "preserve_stations": True,
            "source_plugin": PLUGIN_ID,
            "updated_at": utc_now_iso(),
        }
        if not patcher.can_call_with_payload(patch_payload, **ids):
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "api_signature_incompatible"}
        try:
            res = patcher.call_with_payload(patch_payload, **ids)
            if inspect.isawaitable(res):
                # Sync call site: schedule the async host write without blocking (never leak the coroutine).
                try:
                    task = asyncio.get_running_loop().create_task(res)
                    task.add_done_callback(lambda t: t.cancelled() or t.exception())
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "scheduled": True, "reason": "pending"}
                except RuntimeError:
                    discard_awaitable(res)
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "async_patch_requires_loop"}
            if not _room_confirmed(res):
                return {
                    "schema": ROOM_SYNC_SCHEMA,
                    "synced": False,
                    "reason": str((res or {}).get("reason") or "host_rejected") if isinstance(res, Mapping) else "host_rejected",
                }
            return {
                "schema": ROOM_SYNC_SCHEMA,
                "synced": True,
                "direction": "push",
                "house_style": norm_style,
                "host_result": dict(res) if isinstance(res, Mapping) else {"ok": bool(res) if res is not None else True},
            }
        except Exception as exc:
            diagnostics.logger.debug("Cottage houseStyle sync skipped: %s", type(exc).__name__)
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "host_unavailable"}

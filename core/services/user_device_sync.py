"""User device sync domain: phone GPS/status, travel trails, flight arcs, user home & live mood.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import inspect
import math
import statistics
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from .. import diagnostics
from ..coord_transform import bd09_to_gcj02, gcj02_to_wgs84, haversine_km, wgs84_to_gcj02
from ..weather_service import is_valid_timezone
from ..world_models import DEFAULT_ROLE_ID
from .common import (
    PRECISION_LABELS_ZH,
    DEFAULT_UNSET_CITY_LABEL,
    ACTIVITY_CATEGORY_BADGES,
    MOTION_STATE_BADGES,
)
from .base import MapServiceBase
from .role_scope import PRIMARY_SCOPE, bind_scope, current_scope, role_scoped, scoped_state_property

LAST_KNOWN_USER_LOCATION_SETTING_KEY = "last_known_user_location_v1"


class UserDeviceSyncService(MapServiceBase):
    """User device sync domain: phone GPS/status, travel trails, flight arcs, user home & live mood."""

    # Soft-stale mobile GPS retention window (24h local / 7d traveling_away soft landing)
    FRESH_LOCATION_TTL_SECONDS: float = 1800.0
    SOFT_STALE_LOCATION_MAX_SECONDS: float = 24.0 * 3600.0
    STALE_TRAVEL_MAX_SECONDS: float = 7.0 * 24.0 * 3600.0
    _DOMAIN_ACTIVITY_TTL_SECONDS: float = 3600.0
    _DOMAIN_DEVICE_TTL_SECONDS: float = 3600.0
    _DOMAIN_HEALTH_TTL_SECONDS: float = 24.0 * 3600.0
    _DEVICE_PERSIST_DEBOUNCE_SECONDS: float = 20.0
    _DEVICE_BROADCAST_DEBOUNCE_SECONDS: float = 0.12
    _TRAIL_MAX_ACCURACY_M: float = 60.0
    _TRAIL_MIN_BASE_DIST_M: float = 25.0
    _TRAIL_HAMPEL_WINDOW: int = 7
    _TRAIL_HAMPEL_K: float = 3.0
    _TRAIL_MAX_GROUND_SPEED_MPS: float = 45.0
    _STATIONARY_STATES: frozenset[str] = frozenset({"stationary", "still", "idle"})
    _HIGH_SPEED_MODES: frozenset[str] = frozenset({"flight", "plane", "air", "train", "hsr", "rail"})
    _WIFI_ANCHOR_STATIONARY_KINDS: frozenset[str] = frozenset({"home", "work", "office", "dorm", "residence"})
    _WIFI_ANCHOR_NON_ANCHORED_KINDS: frozenset[str] = frozenset({
        "none",
        "off",
        "false",
        "unknown",
        "unanchored",
        "other",
    })
    _LIVE_NAV_ETA_SOURCES: frozenset[str] = frozenset({
        "amap",
        "gaode",
        "didi",
        "realtime_nav",
        "amap_nav",
        "didi_nav",
        "navigation",
        "live_nav",
        "device_live",
    })
    _ACTIVE_TRAVEL_PHASES: frozenset[str] = frozenset({
        "departing",
        "en_route",
        "arriving",
        "commuting",
        "departed",
        "in_transit",
        "in_flight",
        "navigating",
    })
    _LOCATION_REVOKED_REASONS: frozenset[str] = frozenset({
        "revoked",
        "permission_denied",
        "disabled",
        "share_off",
        "unregistered",
        "cleared",
    })

    # Owner-private live state, transparently isolated per ``(user_id, role_id)`` scope
    # (bound by ``@role_scoped`` entry points; unbound callers use the primary scope).
    _live_user_context = scoped_state_property("live_user_context")
    _last_known_user_location = scoped_state_property("last_known_user_location")
    _last_location_revoked = scoped_state_property("last_location_revoked")
    _user_travel_trail = scoped_state_property("user_travel_trail")
    _user_flight_arc = scoped_state_property("user_flight_arc")
    _user_trip_plan = scoped_state_property("user_trip_plan")
    _user_travel_state = scoped_state_property("user_travel_state")
    _manual_mood_override = scoped_state_property("manual_mood_override")

    # ---------------------------------------- Live Phone Device Sync (Private)
    @staticmethod
    def _last_known_location_setting_key() -> str:
        uid, rkey = current_scope()
        if (uid, rkey) == PRIMARY_SCOPE:
            return LAST_KNOWN_USER_LOCATION_SETTING_KEY
        return f"{LAST_KNOWN_USER_LOCATION_SETTING_KEY}:{uid}:{rkey}"

    def _location_barrier_key(self) -> str:
        return "location_reset_v1:" + self._last_known_location_setting_key()

    def _forget_location(self, *, revoke: bool) -> None:
        """Scrub travel data and invalidate both queued and already-drained writes."""
        state = self._scoped_device_state()
        state.location_generation += 1
        state.location_reset_at = time.time()
        state.last_known_user_location = None
        state.last_location_revoked = revoke
        state.cleanup_pending = True
        self._hydrated_location_scopes().add(current_scope())
        with self._device_io_lock():
            self._pending_device_io_map().pop(current_scope(), None)
        self._wipe_user_travel_state()
        if state.live_user_context:
            state.live_user_context = {
                name: value for name, value in state.live_user_context.items()
                if name in ("schema", "available", "observed_at", "activity", "device", "health", "privacy")
            }
            state.live_user_context["location"] = {
                "available": False, "freshness": "revoked" if revoke else "returned_home",
            }
        barrier = {"at": state.location_reset_at, "revoked": revoke, "grant": state.location_grant}
        try:
            with self.storage.transaction():
                self.storage.save_setting(self._location_barrier_key(), barrier)
                key = self._last_known_location_setting_key()
                self.storage.delete_setting(key)
                self._persisted_loc_meta_map().pop(key, None)
        except Exception as exc:
            # Keep a coordinate-free marker if the delete itself was interrupted.
            try:
                self.storage.save_setting(self._location_barrier_key(), {**barrier, "cleanup_pending": True})
            except Exception as failure:
                diagnostics.logger.warning("Location reset persistence unavailable: %s", type(failure).__name__)
            raise RuntimeError("定位清理未完成，已暂停使用旧位置。请稍后重试。") from exc
        state.cleanup_pending = False
        self._live_device_revision = getattr(self, "_live_device_revision", 0) + 1

    def _hydrated_location_scopes(self) -> set[tuple[str, str]]:
        scopes = getattr(self, "_hydrated_last_known_loc_scopes", None)
        if not isinstance(scopes, set):
            scopes = set()
            self._hydrated_last_known_loc_scopes = scopes
        return scopes

    def _persisted_loc_meta_map(self) -> dict[str, tuple[float, float, float, str, bool]]:
        meta = getattr(self, "_persisted_last_known_loc_meta", None)
        if not isinstance(meta, dict):
            meta = {}
            self._persisted_last_known_loc_meta = meta
        return meta

    def _pending_device_io_map(self) -> dict[tuple[str, str], dict[str, Any]]:
        pending = getattr(self, "_pending_device_io", None)
        if not isinstance(pending, dict):
            pending = {}
            self._pending_device_io = pending
        return pending

    def _domain_updated_at_map(self) -> dict[tuple[str, str], dict[str, float]]:
        mapping = getattr(self, "_device_domain_updated_at", None)
        if not isinstance(mapping, dict):
            mapping = {}
            self._device_domain_updated_at = mapping
        return mapping

    @classmethod
    def _extract_health_snapshot(
        cls,
        raw_health: Any,
        raw_telemetry: Any = None,
    ) -> tuple[dict[str, Any], bool]:
        """Parse flat top-level health keys AND nested ``measurements[]`` + ``activity{}`` schema.

        Returns ``(health_out, domain_supplied)`` where ``domain_supplied=False`` indicates
        health/telemetry were omitted from a partial update (safe to merge from prior state).
        """
        candidates: list[Mapping[str, Any]] = []
        if isinstance(raw_health, Mapping) and raw_health:
            candidates.append(raw_health)
        if isinstance(raw_telemetry, Mapping) and raw_telemetry and raw_telemetry is not raw_health:
            candidates.append(raw_telemetry)
        if not candidates:
            return {"available": False}, False

        usable = [
            src
            for src in candidates
            if src.get("available") is not False
        ]
        if not usable:
            return {"available": False}, True

        health_out: dict[str, Any] = {"available": True}
        resting_hr_fallback: int | float | None = None
        sleep_asleep_fallback: tuple[int | float, str] | None = None

        for src in usable:
            # 1. Flat top-level canonical fields (highest priority)
            for k in (
                "steps",
                "heart_rate",
                "sleep_duration",
                "sleep_unit",
                "active_calories",
                "activity_state",
                "activity_label",
                "activity_duration_minutes",
                "summary",
                "source",
                "date",
            ):
                if k not in health_out and src.get(k) not in (None, ""):
                    val = src.get(k)
                    if k == "steps":
                        num = cls._finite_float(val)
                        if num is not None and not isinstance(val, bool) and num >= 0:
                            health_out["steps"] = int(round(num))
                    elif k == "heart_rate":
                        num = cls._finite_float(val)
                        if num is not None and not isinstance(val, bool) and num > 0:
                            health_out["heart_rate"] = int(round(num)) if float(num).is_integer() else round(num, 1)
                    elif k == "activity_state":
                        cleaned = str(val).strip().lower()[:24]
                        if cleaned:
                            health_out["activity_state"] = cleaned
                    elif k == "activity_label":
                        cleaned = str(val).strip()[:32]
                        if cleaned:
                            health_out["activity_label"] = cleaned
                    elif k == "activity_duration_minutes":
                        num = cls._finite_float(val)
                        if num is not None and not isinstance(val, bool) and num >= 0:
                            health_out["activity_duration_minutes"] = round(num, 1)
                    else:
                        health_out[k] = val

            if resting_hr_fallback is None:
                for hr_alias in ("resting_hr", "resting_heart_rate"):
                    raw_rhr = src.get(hr_alias)
                    num = cls._finite_float(raw_rhr)
                    if num is not None and not isinstance(raw_rhr, bool) and num > 0:
                        resting_hr_fallback = int(round(num)) if float(num).is_integer() else round(num, 1)
                        break

            if "active_calories" not in health_out and src.get("active_energy_kcal") not in (None, ""):
                raw_kcal = src.get("active_energy_kcal")
                num = cls._finite_float(raw_kcal)
                if num is not None and not isinstance(raw_kcal, bool) and num >= 0:
                    health_out["active_calories"] = round(num, 1)

            if sleep_asleep_fallback is None and src.get("sleep_asleep_min") not in (None, ""):
                raw_slp = src.get("sleep_asleep_min")
                num = cls._finite_float(raw_slp)
                if num is not None and not isinstance(raw_slp, bool) and num > 0:
                    sleep_asleep_fallback = (int(round(num)), "min")

            # 2. Nested _mobile_telemetry_snapshot() / project_daily_health_context() measurements[]
            raw_meas = src.get("measurements")
            meas_entries: list[tuple[str, Mapping[str, Any]]] = []
            if isinstance(raw_meas, Sequence) and not isinstance(raw_meas, (str, bytes)):
                for entry in raw_meas:
                    if isinstance(entry, Mapping):
                        meas_entries.append((str(entry.get("type") or "").strip().lower(), entry))
            elif isinstance(raw_meas, Mapping):
                for mkey, entry in raw_meas.items():
                    if isinstance(entry, Mapping):
                        meas_entries.append((str(entry.get("type") or mkey or "").strip().lower(), entry))

            for mtype, entry in meas_entries:
                raw_val = entry.get("value")
                mval = cls._finite_float(raw_val)
                if mval is None or isinstance(raw_val, bool):
                    continue
                munit = str(entry.get("unit") or "").strip()[:16]
                if mtype == "steps" and mval >= 0 and "steps" not in health_out:
                    health_out["steps"] = int(round(mval))
                elif mtype == "heart_rate" and mval > 0 and "heart_rate" not in health_out:
                    health_out["heart_rate"] = int(round(mval)) if float(mval).is_integer() else round(mval, 1)
                elif mtype in ("resting_heart_rate", "resting_hr") and mval > 0 and resting_hr_fallback is None:
                    resting_hr_fallback = int(round(mval)) if float(mval).is_integer() else round(mval, 1)
                elif mtype == "sleep_duration" and mval > 0 and "sleep_duration" not in health_out:
                    health_out["sleep_duration"] = round(mval, 2)
                    if munit and "sleep_unit" not in health_out:
                        health_out["sleep_unit"] = munit
                elif mtype == "sleep_asleep_min" and mval > 0 and sleep_asleep_fallback is None:
                    sleep_asleep_fallback = (int(round(mval)), munit or "min")
                elif mtype in ("active_calories", "active_energy_kcal") and mval >= 0 and "active_calories" not in health_out:
                    health_out["active_calories"] = round(mval, 1)

            # 3. Nested activity: {state, type, label, duration_minutes}
            nested_act = src.get("activity") if isinstance(src.get("activity"), Mapping) else {}
            if nested_act:
                if "activity_state" not in health_out:
                    act_st = str(nested_act.get("state") or nested_act.get("type") or "").strip().lower()[:24]
                    if act_st:
                        health_out["activity_state"] = act_st
                if "activity_label" not in health_out:
                    act_lbl = str(nested_act.get("label") or "").strip()[:32]
                    if act_lbl:
                        health_out["activity_label"] = act_lbl
                if "activity_duration_minutes" not in health_out:
                    raw_dur = nested_act.get("duration_minutes")
                    dur = cls._finite_float(raw_dur)
                    if dur is not None and not isinstance(raw_dur, bool) and dur > 0:
                        health_out["activity_duration_minutes"] = round(dur, 1)

        if "heart_rate" not in health_out and resting_hr_fallback is not None:
            health_out["heart_rate"] = resting_hr_fallback
        if "sleep_duration" not in health_out and sleep_asleep_fallback is not None:
            health_out["sleep_duration"], sleep_unit = sleep_asleep_fallback
            if sleep_unit and "sleep_unit" not in health_out:
                health_out["sleep_unit"] = sleep_unit

        has_explicit_available = any(src.get("available") is True for src in usable)
        if not has_explicit_available and len(health_out) <= 1:
            return {"available": False}, True
        return health_out, True

    def _device_io_lock(self) -> threading.Lock:
        lock = getattr(self, "_pending_device_io_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._pending_device_io_lock = lock
        return lock

    def _persist_last_known_user_location(
        self,
        loc: Mapping[str, Any] | None,
        *,
        force: bool = False,
    ) -> bool:
        """Persist last-known user location in SQLite ``runtime_settings`` or scrub cleanly on revoke.

        Debounces redundant writes within ``_DEVICE_PERSIST_DEBOUNCE_SECONDS`` when movement is <20m
        and label/stale state are unchanged, while ALWAYS persisting first-fix, city/label change,
        and revocations immediately.
        """
        self._hydrated_location_scopes().add(current_scope())
        storage = getattr(self, "storage", None)
        if storage is None:
            return False
        key = self._last_known_location_setting_key()
        meta = self._persisted_loc_meta_map()
        try:
            if (
                isinstance(loc, Mapping)
                and loc.get("available")
                and self._finite_float(loc.get("lat")) is not None
                and self._finite_float(loc.get("lng")) is not None
            ):
                lat = float(loc["lat"])
                lng = float(loc["lng"])
                label = str(loc.get("display_label") or loc.get("city") or "").strip()
                is_stale = bool(loc.get("stale") or loc.get("freshness") == "stale_recent")
                now_m = time.monotonic()
                prev = meta.get(key)
                if not force and prev is not None:
                    prev_ts, prev_lat, prev_lng, prev_label, prev_stale = prev
                    if (
                        (now_m - prev_ts) < self._DEVICE_PERSIST_DEBOUNCE_SECONDS
                        and (haversine_km(prev_lat, prev_lng, lat, lng) * 1000.0) < 20.0
                        and prev_label == label
                        and prev_stale == is_stale
                    ):
                        return False
                row = dict(loc)
                grant = self._scoped_device_state().location_grant
                if grant:
                    row["_grant"] = grant
                storage.save_setting(key, row)
                meta[key] = (now_m, lat, lng, label, is_stale)
                return True
            meta.pop(key, None)
            if callable(getattr(storage, "delete_setting", None)):
                storage.delete_setting(key)
            else:
                storage.save_setting(key, None)
            return True
        except Exception as exc:
            diagnostics.logger.debug("Persist last_known_user_location_v1 skipped: %s", type(exc).__name__)
            return False

    def _broadcast_user_device_update_sync(self, *, clear_context: bool = False) -> None:
        """Assemble and schedule a ``user_device_update`` broadcast using cache-only engine status (zero TCP probe)."""
        _, world, presence, place = self.resolve_active_context()
        snap = self._build_snapshot_sync(
            world=world,
            presence=presence,
            place=place,
            scope_kind="private",
        )
        self._schedule_broadcast(
            "user_device_update",
            {
                "user_live_context": None if clear_context else snap.user_live_context,
                "user_home": self._user_home_dict(),
                "scene_snapshot": snap.to_dict(),
                "engine_status": self.geo_gateway.get_engine_status(
                    role_lat=place.lat,
                    role_lng=place.lng,
                    world_mode=world.mode,
                    allow_probe=False,
                ),
            },
        )

    def _execute_device_io_for_scope(
        self,
        scope: tuple[str, str],
        entry: Mapping[str, Any],
    ) -> None:
        """Run deferred SQLite persistence + snapshot broadcast for a single ``(user_id, role_id)`` scope."""
        uid, rkey = scope
        with bind_scope(uid, rkey), self._device_update_lock:
            state = self._scoped_device_state()
            if state.cleanup_pending or entry.get("generation", 0) != state.location_generation:
                return
            if entry.get("needs_persist"):
                self._persist_last_known_user_location(
                    entry.get("persist_loc"),
                    force=bool(entry.get("force_persist", False)),
                )
            if entry.get("broadcast", True):
                try:
                    self._broadcast_user_device_update_sync(clear_context=bool(entry.get("is_clear")))
                except Exception as exc:
                    diagnostics.logger.debug("Deferred user_device_update broadcast skipped: %s", type(exc).__name__)

    def flush_pending_device_io(self) -> int:
        """Synchronously drain any queued deferred device persistence/broadcasts (safe on shutdown)."""
        with self._device_io_lock():
            pending = self._pending_device_io_map()
            items = list(pending.items())
            pending.clear()
        for scope, entry in items:
            self._execute_device_io_for_scope(scope, entry)
        return len(items)

    def _schedule_deferred_device_io(
        self,
        *,
        persist_loc: Mapping[str, Any] | None,
        needs_persist: bool,
        force_persist: bool = False,
        is_clear: bool = False,
        immediate: bool = False,
    ) -> None:
        """Coalesce & offload SQLite persistence + snapshot broadcast off ``on_user_device_context``."""
        scope = current_scope()
        with self._device_io_lock():
            pending = self._pending_device_io_map()
            prev = pending.get(scope) or {}
            merged_persist = bool(needs_persist or prev.get("needs_persist"))
            merged_loc = (
                (dict(persist_loc) if isinstance(persist_loc, Mapping) else None)
                if needs_persist
                else prev.get("persist_loc")
            )
            pending[scope] = {
                "persist_loc": merged_loc,
                "generation": self._scoped_device_state().location_generation,
                "needs_persist": merged_persist,
                "force_persist": bool(force_persist or prev.get("force_persist")),
                "is_clear": bool(is_clear),
                "broadcast": True,
            }
            already_scheduled = bool(getattr(self, "_device_io_flush_scheduled", False))
            if not already_scheduled:
                self._device_io_flush_scheduled = True

        if already_scheduled:
            return

        delay = 0.0 if immediate else self._DEVICE_BROADCAST_DEBOUNCE_SECONDS

        async def _async_flush() -> None:
            try:
                if delay > 0.0:
                    await asyncio.sleep(delay)
                while True:
                    with self._device_io_lock():
                        pending_map = self._pending_device_io_map()
                        if not pending_map:
                            self._device_io_flush_scheduled = False
                            return
                        batch = list(pending_map.items())
                        pending_map.clear()
                    for sc, ent in batch:
                        await asyncio.to_thread(self._execute_device_io_for_scope, sc, ent)
            except asyncio.CancelledError:
                with self._device_io_lock():
                    self._device_io_flush_scheduled = False
            except Exception as exc:
                with self._device_io_lock():
                    self._device_io_flush_scheduled = False
                diagnostics.logger.debug("Async deferred device IO flush warning: %s", type(exc).__name__)

        loop: asyncio.AbstractEventLoop | None = None
        on_running_loop = False
        try:
            loop = asyncio.get_running_loop()
            on_running_loop = True
        except RuntimeError:
            main_loop = getattr(self, "_main_event_loop", None)
            if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
                loop = main_loop

        if loop is not None and not loop.is_closed():
            if on_running_loop:
                try:
                    task = loop.create_task(_async_flush())
                    bg_set = getattr(self, "_bg_tasks", None)
                    if isinstance(bg_set, set):
                        bg_set.add(task)
                        task.add_done_callback(bg_set.discard)
                    return
                except RuntimeError:
                    pass
            else:
                def _spawn_on_loop() -> None:
                    try:
                        task = loop.create_task(_async_flush())
                        bg_set = getattr(self, "_bg_tasks", None)
                        if isinstance(bg_set, set):
                            bg_set.add(task)
                            task.add_done_callback(bg_set.discard)
                    except RuntimeError:
                        with self._device_io_lock():
                            self._device_io_flush_scheduled = False

                try:
                    loop.call_soon_threadsafe(_spawn_on_loop)
                    return
                except RuntimeError:
                    with self._device_io_lock():
                        self._device_io_flush_scheduled = False

        # Fallback when invoked purely synchronously outside any running asyncio loop:
        # offload to a short-lived daemon thread so the caller never blocks >3s.
        def _thread_flush() -> None:
            try:
                if delay > 0.0:
                    time.sleep(min(0.05, delay))
                while True:
                    with self._device_io_lock():
                        pending_map = self._pending_device_io_map()
                        if not pending_map:
                            self._device_io_flush_scheduled = False
                            return
                        batch = list(pending_map.items())
                        pending_map.clear()
                    for sc, ent in batch:
                        self._execute_device_io_for_scope(sc, ent)
            except Exception as exc:
                with self._device_io_lock():
                    self._device_io_flush_scheduled = False
                diagnostics.logger.debug("Thread deferred device IO flush warning: %s", type(exc).__name__)

        t = threading.Thread(target=_thread_flush, name="map_device_io_flush", daemon=True)
        t.start()

    def _get_last_known_user_location(self) -> dict[str, Any] | None:
        """Return in-memory or lazily hydrated last-known user location from SQLite."""
        mem = self._last_known_user_location
        if isinstance(mem, dict) and mem.get("available"):
            return mem
        if self._last_location_revoked or self._scoped_device_state().cleanup_pending:
            return None
        scope = current_scope()
        hydrated = self._hydrated_location_scopes()
        if scope in hydrated:
            return mem
        hydrated.add(scope)
        storage = getattr(self, "storage", None)
        if storage is None or not callable(getattr(storage, "get_setting", None)):
            return None
        try:
            state = self._scoped_device_state()
            barrier = storage.get_setting(self._location_barrier_key())
            if isinstance(barrier, Mapping):
                state.location_reset_at = float(barrier["at"])
                state.last_location_revoked = bool(barrier.get("revoked"))
                state.location_grant = str(barrier.get("grant") or "")
                state.cleanup_pending = bool(barrier.get("cleanup_pending"))
                if state.last_location_revoked or state.cleanup_pending:
                    return None
            saved = storage.get_setting(self._last_known_location_setting_key(), None)
            if self._location_record_ts(saved) <= state.location_reset_at:
                return None
        except Exception as exc:
            self._scoped_device_state().cleanup_pending = True
            diagnostics.logger.debug("Hydrate last_known_user_location_v1 skipped: %s", type(exc).__name__)
            return None
        if not isinstance(saved, Mapping) or not saved.get("available"):
            return None
        lat = self._finite_float(saved.get("lat"))
        lng = self._finite_float(saved.get("lng"))
        if lat is None or lng is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
            return None
        restored = dict(saved)
        state.location_grant = str(restored.pop("_grant", "") or "")
        restored["lat"] = round(lat, 6)
        restored["lng"] = round(lng, 6)
        self._last_known_user_location = restored
        return restored

    @staticmethod
    def _finite_float(val: Any) -> float | None:
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None
        return num if math.isfinite(num) else None

    # ---------------------------------------- Default owner view (no explicit user_id)
    def _scope_has_own_location_state(self) -> bool:
        """True when the bound scope holds its own live, last-known or revoked location state."""
        ctx = self._live_user_context
        if (isinstance(ctx, dict) and ctx.get("available")) or self._last_location_revoked:
            return True
        if self._get_last_known_user_location() is not None:
            return True
        state = self._scoped_device_state()
        return bool(state.location_reset_at or state.cleanup_pending)

    @classmethod
    def _location_record_ts(cls, rec: Any) -> float:
        if not isinstance(rec, Mapping):
            return 0.0
        for key in ("captured_at", "observed_at", "received_at"):
            val = cls._finite_float(rec.get(key))
            if val:
                return val
        return 0.0

    def _stored_user_scoped_locations(self, role_key: str) -> list[tuple[str, dict[str, Any]]]:
        """Persisted ``last_known_user_location_v1:<user_id>:<role_key>`` records for one role key."""
        storage = getattr(self, "storage", None)
        prefix = f"{LAST_KNOWN_USER_LOCATION_SETTING_KEY}:"
        suffix = f":{role_key}"
        try:
            if callable(getattr(storage, "list_settings_by_prefix", None)):
                rows = storage.list_settings_by_prefix(prefix)
            elif callable(getattr(storage, "load_all_settings", None)):
                rows = {k: v for k, v in storage.load_all_settings().items() if str(k).startswith(prefix)}
            else:
                return []
        except Exception as exc:
            diagnostics.logger.debug("Scan of scoped last_known_user_location_v1 skipped: %s", type(exc).__name__)
            return []
        out: list[tuple[str, dict[str, Any]]] = []
        for key, rec in (rows or {}).items():
            key = str(key)
            if not key.endswith(suffix) or not isinstance(rec, Mapping) or not rec.get("available"):
                continue
            uid = key[len(prefix) : len(key) - len(suffix)]
            if uid and self._finite_float(rec.get("lat")) is not None and self._finite_float(rec.get("lng")) is not None:
                out.append((uid, dict(rec)))
        return out

    def _resolve_owner_view_scope(self) -> tuple[str, str] | None:
        """Resolve a fallback ``(user_id, role_key)`` scope for owner-private device reads.

        Preserves strict per-user and explicit per-role isolation while ensuring role-agnostic
        phone telemetry (pushed by ``device.context_updated`` with ``user_id`` and no ``role_id``,
        stored under ``(user_id, "")``) remains visible across migrated/secondary roles:

        1. If the bound ``(uid, role_key)`` already has its own state (live, persisted or revoked),
           never rebind (preserves explicit per-role overrides & per-role revocations).
        2. If ``uid`` is explicit and ``role_key`` is non-empty, fall back ONLY to ``(uid, "")``
           when that same user's role-agnostic phone scope is non-revoked and has state (never
           leaks across different users).
        3. If ``uid`` is empty (default owner view), prefer the freshest non-revoked per-user
           record of the SAME ``role_key``; if none exist and ``role_key`` is non-empty, fall
           back to the role-agnostic ``""`` phone bucket (``("", "")`` or freshest non-revoked
           ``(s_uid, "")`` in memory or SQLite).
        """
        uid, role_key = current_scope()
        if self._memory_target_fn is not None:
            target = self.memory_target(role_key or self._primary_role_id()) or {}
            owner = target.get("user_id")
            if owner and (not uid or uid == owner):
                return (owner, role_key)
            return None
        if self._scope_has_own_location_state():
            return None
        states = getattr(self, "_user_device_states", None) or {}

        def _has_live_or_persisted(target_uid: str, target_rkey: str) -> bool:
            st = states.get((target_uid, target_rkey))
            if st is not None:
                if st.last_location_revoked:
                    return False
                ctx = st.live_user_context if isinstance(st.live_user_context, dict) else {}
                ctx_loc = ctx.get("location") if ctx.get("available") else None
                loc = ctx_loc if isinstance(ctx_loc, Mapping) and ctx_loc.get("available") else st.last_known_user_location
                if ctx.get("available") or (isinstance(loc, Mapping) and loc.get("available")):
                    return True
            with bind_scope(target_uid, target_rkey):
                return (not self._last_location_revoked) and (self._get_last_known_user_location() is not None)

        if uid:
            if role_key and _has_live_or_persisted(uid, ""):
                return (uid, "")
            return None

        def _freshest_for_role(target_rkey: str) -> str | None:
            revoked = {
                s_uid for (s_uid, s_rkey), st in states.items() if s_rkey == target_rkey and st.last_location_revoked
            }
            best_uid, best_ts = "", -1.0
            for (s_uid, s_rkey), st in list(states.items()):
                if not s_uid or s_rkey != target_rkey or s_uid in revoked:
                    continue
                ctx = st.live_user_context if isinstance(st.live_user_context, dict) else {}
                ctx_loc = ctx.get("location") if ctx.get("available") else None
                loc = ctx_loc if isinstance(ctx_loc, Mapping) and ctx_loc.get("available") else st.last_known_user_location
                if not ctx.get("available") and not (isinstance(loc, Mapping) and loc.get("available")):
                    continue
                ts = max(self._location_record_ts(loc), self._finite_float(ctx.get("observed_at")) or 0.0)
                if ts > best_ts:
                    best_uid, best_ts = s_uid, ts
            for s_uid, rec in self._stored_user_scoped_locations(target_rkey):
                ts = self._location_record_ts(rec)
                if s_uid not in revoked and not rec.get("_grant") and ts > best_ts:
                    best_uid, best_ts = s_uid, ts
            return best_uid or None

        same_role_uid = _freshest_for_role(role_key)
        if same_role_uid:
            return (same_role_uid, role_key)

        if role_key:
            # Physical phone GPS is role-agnostic (stored under role_key == ""); surface it to
            # migrated/secondary roles unless this role explicitly set or revoked its own location.
            if _has_live_or_persisted("", ""):
                return ("", "")
            shared_uid = _freshest_for_role("")
            if shared_uid:
                return (shared_uid, "")
        return None

    def _resolve_owner_view_user_id(self) -> str | None:
        """Backward-compatible wrapper returning the resolved owner ``user_id`` (if any)."""
        resolved = self._resolve_owner_view_scope()
        return resolved[0] if resolved and resolved[0] else None

    @contextmanager
    def _owner_view_scope(self) -> Iterator[None]:
        """Rebind to the resolved owner/role-agnostic phone scope for owner-private reads."""
        resolved = self._resolve_owner_view_scope()
        if resolved is None:
            yield
            return
        with bind_scope(resolved[0], resolved[1]):
            yield

    @staticmethod
    def _build_user_hud_badges(
        loc: Mapping[str, Any],
        activity: Mapping[str, Any],
        health: Mapping[str, Any],
        device: Mapping[str, Any],
        travel: Mapping[str, Any] | None = None,
    ) -> list[dict[str, str]]:
        """Build at most 4 subtle, owner-private Chinese presence badges for the map HUD.

        Trusts vetted ``motion_state`` / ``health.activity_state`` and non-stale
        ``travel.current_phase`` — NEVER invents walking/driving/cycling badges from
        raw ``speed_mps`` Doppler noise.
        """
        badges: list[dict[str, str]] = []

        # 1. Vetted motion / commute state (strictly gated on non-stationary & non-stale!)
        raw_loc_motion = str(loc.get("motion_state") or "").strip().lower()
        raw_health_motion = str(health.get("activity_state") or "").strip().lower()
        motion_state = raw_health_motion or raw_loc_motion
        motion_label = str(health.get("activity_label") or "").strip()
        is_stationary = (
            raw_loc_motion in UserDeviceSyncService._STATIONARY_STATES
            or raw_health_motion in UserDeviceSyncService._STATIONARY_STATES
        )
        is_stale_loc = bool(loc.get("stale") or loc.get("freshness") == "stale_recent")

        if not is_stationary and not is_stale_loc and motion_state in MOTION_STATE_BADGES:
            icon, default_txt = MOTION_STATE_BADGES[motion_state]
            badges.append({"kind": "motion", "icon": icon, "label": motion_label or default_txt})
        elif (
            not is_stationary
            and not is_stale_loc
            and isinstance(travel, Mapping)
            and str(travel.get("current_phase") or "").strip().lower() in UserDeviceSyncService._ACTIVE_TRAVEL_PHASES
        ):
            t_mode = str(travel.get("mode") or "").strip().lower()
            t_label = str(travel.get("mode_label") or "").strip()
            mode_badge_map = {
                "walk": ("🚶", "步行中"),
                "walking": ("🚶", "步行中"),
                "bike": ("🚲", "骑行"),
                "cycling": ("🚲", "骑行"),
                "car": ("🚗", "乘车中"),
                "driving": ("🚗", "乘车中"),
                "taxi": ("🚕", "打车中"),
                "bus": ("🚌", "公交中"),
                "subway": ("🚇", "轨交中"),
                "ferry": ("⛴️", "轮渡中"),
                "transit": ("🚆", "通勤中"),
                "train": ("🚄", "列车旅途中"),
                "rail": ("🚄", "列车旅途中"),
                "hsr": ("🚄", "高铁旅途中"),
                "flight": ("✈️", "飞行中"),
            }
            if t_mode in mode_badge_map:
                icon, default_txt = mode_badge_map[t_mode]
                badges.append({"kind": "motion", "icon": icon, "label": t_label or default_txt})
        elif loc.get("activity_note"):
            badges.append({"kind": "note", "icon": "✨", "label": str(loc["activity_note"])[:20]})

        # 2. Daily steps
        steps = health.get("steps")
        if isinstance(steps, (int, float)) and steps > 0:
            badges.append({"kind": "steps", "icon": "👟", "label": f"{int(round(steps)):,} 步"})

        # 3. Heart rate
        hr = health.get("heart_rate")
        if isinstance(hr, (int, float)) and hr > 0:
            badges.append({"kind": "heart_rate", "icon": "💓", "label": f"{int(round(hr))} bpm"})

        # 4. Music or foreground app category (NEVER raw app_id!)
        music = activity.get("music") if isinstance(activity.get("music"), Mapping) else {}
        if music.get("playing"):
            src = str(music.get("source") or "").strip()
            badges.append({"kind": "music", "icon": "🎵", "label": f"听歌 · {src[:10]}" if src else "听歌中"})
        elif activity.get("available"):
            cat = str(activity.get("category") or "").strip().lower()
            if cat in ACTIVITY_CATEGORY_BADGES:
                icon, text = ACTIVITY_CATEGORY_BADGES[cat]
                badges.append({"kind": "activity", "icon": icon, "label": text})

        # 5. Low battery fallback badge if slots remain
        if len(badges) < 4 and device.get("available"):
            pct = device.get("battery_pct")
            if isinstance(pct, (int, float)) and 0 < pct <= 20:
                badges.append({"kind": "battery", "icon": "🪫", "label": f"电量 {int(round(pct))}%"})

        return badges[:4]

    @staticmethod
    def _normalize_city_name(city: str) -> str:
        clean = str(city or "").strip()
        for suffix in ("特别行政区", "自治州", "地区", "盟", "市"):
            if clean.endswith(suffix) and len(clean) > len(suffix) + 1:
                clean = clean[: -len(suffix)]
                break
        return clean.lower()

    def _build_home_base_dict(self) -> dict[str, Any]:
        """Return immutable configured home base (NEVER overwritten by traveling GPS fixes)."""
        raw_city = str(self.config.get("user_home_city") or "").strip()
        static_city = raw_city or DEFAULT_UNSET_CITY_LABEL
        raw_lat = self.config.get("user_home_lat")
        raw_lng = self.config.get("user_home_lng")
        static_lat = float(raw_lat) if raw_lat not in (None, "") else 0.0
        static_lng = float(raw_lng) if raw_lng not in (None, "") else 0.0
        coords_configured = bool(abs(static_lat) > 1e-6 or abs(static_lng) > 1e-6)
        static_tz = str(self.config.get("user_home_timezone") or "Asia/Shanghai")
        g_lat, g_lng = wgs84_to_gcj02(static_lat, static_lng) if coords_configured else (0.0, 0.0)
        return {
            "city": static_city,
            "display_label": static_city,
            "city_configured": bool(raw_city),
            "coords_configured": coords_configured,
            "lat": static_lat,
            "lng": static_lng,
            "gcj02_lat": round(g_lat, 6),
            "gcj02_lng": round(g_lng, 6),
            "timezone": static_tz,
        }

    @classmethod
    def classify_stay_mode(
        cls,
        home_base: Mapping[str, Any] | None,
        loc: Mapping[str, Any] | None,
        *,
        wifi_anchor: Mapping[str, Any] | None = None,
    ) -> tuple[str, float]:
        """Pure geometric + Wi-Fi anchor classification into ``at_home | local_out | traveling_away``."""
        if not isinstance(loc, Mapping) or loc.get("lat") is None or loc.get("lng") is None:
            return "at_home", 0.0
        if not isinstance(home_base, Mapping) or home_base.get("lat") is None or home_base.get("lng") is None:
            return "at_home", 0.0
        h_lat = float(home_base["lat"])
        h_lng = float(home_base["lng"])
        if home_base.get("coords_configured") is False or (abs(h_lat) <= 1e-6 and abs(h_lng) <= 1e-6):
            return "at_home", 0.0
        dist_km = round(
            haversine_km(
                h_lat,
                h_lng,
                float(loc["lat"]),
                float(loc["lng"]),
            ),
            1,
        )
        anchor = wifi_anchor if isinstance(wifi_anchor, Mapping) else (
            loc.get("wifi_anchor") if isinstance(loc.get("wifi_anchor"), Mapping) else None
        )
        anchor_kind = str((anchor or {}).get("kind") or "").strip().lower()
        if anchor_kind in ("home", "residence") and bool((anchor or {}).get("anchored", True)):
            return "at_home", dist_km

        home_configured = bool(home_base.get("city_configured", True))
        home_norm = cls._normalize_city_name(str(home_base.get("city") or ""))
        loc_norm = cls._normalize_city_name(str(loc.get("city") or ""))
        same_city = bool(
            home_norm
            and loc_norm
            and (home_norm == loc_norm or home_norm in loc_norm or loc_norm in home_norm)
        )
        if not home_configured:
            return ("at_home" if dist_km < 5.0 else "local_out"), dist_km
        if same_city and dist_km < 5.0:
            return "at_home", dist_km
        if not same_city and dist_km >= 50.0:
            return "traveling_away", dist_km
        if dist_km < 5.0:
            return "at_home", dist_km
        return "local_out", dist_km

    @staticmethod
    def _format_stale_age_label(age_seconds: float) -> str:
        mins = max(1, int(round(max(0.0, age_seconds) / 60.0)))
        if mins < 60:
            return f"约 {mins} 分钟"
        hours = age_seconds / 3600.0
        if hours < 10.0:
            return f"约 {hours:.1f}".rstrip("0").rstrip(".") + " 小时"
        if hours < 24.0:
            return f"约 {int(round(hours))} 小时"
        days = max(1, int(round(hours / 24.0)))
        return f"约 {days} 天"

    @classmethod
    def _make_stale_recent_location(
        cls,
        loc: Mapping[str, Any] | None,
        now_ts: float,
        *,
        home_base: Mapping[str, Any] | None = None,
        wifi_anchor: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if not isinstance(loc, Mapping) or not loc.get("available"):
            return None
        if loc.get("lat") is None or loc.get("lng") is None:
            return None
        ref_ts = float(loc.get("captured_at") or loc.get("received_at") or 0.0)
        if ref_ts <= 0.0:
            return None
        age = max(0.0, now_ts - ref_ts)
        stay_mode, dist_km = cls.classify_stay_mode(home_base, loc, wifi_anchor=wifi_anchor)
        is_traveling = stay_mode == "traveling_away"
        max_window = cls.STALE_TRAVEL_MAX_SECONDS if is_traveling else cls.SOFT_STALE_LOCATION_MAX_SECONDS
        if age > max_window:
            return None
        stale_loc = dict(loc)
        stale_loc["retained_until"] = ref_ts + max_window
        age_mins = max(1, int(round(age / 60.0)))
        age_label = cls._format_stale_age_label(age)
        label = str(stale_loc.get("display_label") or stale_loc.get("city") or "上次位置").strip()
        home_city = str((home_base or {}).get("city") or "").strip()
        anchor_kind = str(((wifi_anchor or {}).get("kind") or "")).strip().lower()
        if age > cls.SOFT_STALE_LOCATION_MAX_SECONDS and is_traveling:
            freshness = "stale_travel"
            hint = f"上次定位（旅途中）：{label}（{age_label}前）· 距常驻地{home_city or '家'} {int(round(dist_km))} km"
        else:
            freshness = "stale_recent"
            if stay_mode == "at_home" and anchor_kind in ("home", "residence"):
                hint = f"在家静止 · {age_label}前已确认"
            elif is_traveling and home_city:
                hint = f"上次定位（旅途中）：{label} · {age_label}前（距常驻地{home_city} {int(round(dist_km))} km）"
            else:
                hint = f"上次定位：{label} · {age_label}前，等待手机唤醒刷新"
        stale_loc["available"] = True
        stale_loc["freshness"] = freshness
        stale_loc["stale"] = True
        stale_loc["age_minutes"] = age_mins
        stale_loc["stale_hint"] = hint
        stale_loc["stay_mode"] = stay_mode
        stale_loc["distance_from_home_km"] = dist_km
        if home_city:
            stale_loc["home_city"] = home_city
        return stale_loc

    def _wipe_user_travel_state(self) -> None:
        """Immediately erase owner-private travel trail, flight arc, and trip plan."""
        self._user_travel_trail = []
        self._user_flight_arc = None
        self._user_trip_plan = None
        self._user_travel_state = None

    @staticmethod
    def _sanitize_trail_point(raw: Any, default_ts: float) -> dict[str, Any] | None:
        lat: float | None = None
        lng: float | None = None
        ts = default_ts
        mode = ""
        accuracy_m: float | None = None
        motion_state = ""
        coord_sys = "wgs84"
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            lat = UserDeviceSyncService._finite_float(raw[0])
            lng = UserDeviceSyncService._finite_float(raw[1])
            if len(raw) >= 3:
                t_val = UserDeviceSyncService._finite_float(raw[2])
                if t_val is not None:
                    ts = t_val
        elif isinstance(raw, Mapping):
            lat = UserDeviceSyncService._finite_float(raw.get("lat", raw.get("latitude")))
            lng = UserDeviceSyncService._finite_float(raw.get("lng", raw.get("longitude")))
            t_val = UserDeviceSyncService._finite_float(raw.get("ts", raw.get("captured_at")))
            if t_val is not None:
                ts = t_val
            mode = str(raw.get("mode") or "").strip().lower()[:20]
            accuracy_m = UserDeviceSyncService._finite_float(raw.get("accuracy_m", raw.get("accuracy")))
            motion_state = str(raw.get("motion_state") or "").strip().lower()[:24]
            raw_cs = str(raw.get("coord_system") or "").strip().lower()
            if raw_cs in ("gcj02", "gcj-02", "autonavi", "amap"):
                coord_sys = "gcj02"
        if lat is None or lng is None or not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
            return None
        # Canonical WGS-84 per-point conversion (NEVER apply latest fix's datum to a whole mixed trail!)
        if coord_sys == "gcj02":
            lat, lng = gcj02_to_wgs84(lat, lng)
        pt: dict[str, Any] = {
            "lat": round(lat, 6),
            "lng": round(lng, 6),
            "ts": round(float(ts), 1),
            "coord_system": "wgs84",
        }
        if mode:
            pt["mode"] = mode
        if accuracy_m is not None and accuracy_m >= 0.0:
            pt["accuracy_m"] = round(accuracy_m, 1)
        if motion_state:
            pt["motion_state"] = motion_state
        return pt

    def _recent_trail_speeds(self, window: int) -> list[float]:
        trail = self._user_travel_trail
        if len(trail) < 2:
            return []
        speeds: list[float] = []
        tail = trail[-(window + 1):]
        for prev, cur in zip(tail, tail[1:]):
            dt = abs(float(cur.get("ts", 0.0)) - float(prev.get("ts", 0.0)))
            if dt <= 0.0 or dt > 3600.0:
                continue
            d_m = haversine_km(prev["lat"], prev["lng"], cur["lat"], cur["lng"]) * 1000.0
            speeds.append(d_m / max(1.0, dt))
        return speeds[-window:]

    def _append_user_trail_points(
        self,
        points: Sequence[Any],
        *,
        now: float,
        motion_state: str = "",
        default_accuracy_m: float | None = None,
    ) -> list[dict[str, Any]]:
        """Merge vetted WGS-84 points into the owner-private bounded ring buffer (<= 120 pts).

        Enforces:
        1. Non-stationary gate (never append while ``stationary`` / ``still`` / ``idle``).
        2. Accuracy cap (``accuracy_m <= 60m``).
        3. Minimum displacement ``dist_m >= max(25m, 1.2 * (prev_acc + cur_acc))`` regardless of ``dt``.
        4. Hampel / MAD speed spike guard (W=7, K=3.0) + ground teleport cap (45 m/s),
           preserving legitimate flight / high-speed rail jumps.
        """
        default_motion = str(motion_state or "").strip().lower()
        for raw in points:
            pt = self._sanitize_trail_point(raw, now)
            if pt is None:
                continue
            pt_motion = str(pt.get("motion_state") or default_motion or "").strip().lower()
            if pt_motion in self._STATIONARY_STATES:
                continue
            pt_acc = pt.get("accuracy_m")
            if pt_acc is None and default_accuracy_m is not None:
                pt_acc = round(max(0.0, float(default_accuracy_m)), 1)
                pt["accuracy_m"] = pt_acc
            if pt_acc is not None and float(pt_acc) > self._TRAIL_MAX_ACCURACY_M:
                continue
            if self._user_travel_trail:
                prev = self._user_travel_trail[-1]
                dist_m = haversine_km(prev["lat"], prev["lng"], pt["lat"], pt["lng"]) * 1000.0
                prev_acc = float(prev.get("accuracy_m") or 0.0)
                cur_acc = float(pt_acc or 0.0)
                min_dist_m = max(self._TRAIL_MIN_BASE_DIST_M, 1.2 * (prev_acc + cur_acc))
                if dist_m < min_dist_m:
                    continue
                dt = abs(float(pt["ts"]) - float(prev["ts"]))
                pt_mode = str(pt.get("mode") or "").strip().lower()
                is_high_speed = (
                    pt_mode in self._HIGH_SPEED_MODES
                    or pt_motion in self._HIGH_SPEED_MODES
                    or dist_m >= 50_000.0
                )
                if not is_high_speed and dt <= 3600.0:
                    implied_speed = dist_m / max(1.0, dt)
                    if implied_speed > self._TRAIL_MAX_GROUND_SPEED_MPS:
                        continue
                    recent = self._recent_trail_speeds(self._TRAIL_HAMPEL_WINDOW)
                    if len(recent) >= 4:
                        med = statistics.median(recent)
                        mad = statistics.median([abs(s - med) for s in recent])
                        sigma = max(1.0, 1.4826 * mad)
                        if (
                            abs(implied_speed - med) > self._TRAIL_HAMPEL_K * sigma
                            and implied_speed > max(12.0, med * 3.0)
                        ):
                            continue
            self._user_travel_trail.append(pt)
        if len(self._user_travel_trail) > 120:
            self._user_travel_trail = self._user_travel_trail[-120:]
        return [dict(p) for p in self._user_travel_trail]

    @staticmethod
    def _sanitize_flight_arc(raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, Mapping):
            return None
        o_lat = UserDeviceSyncService._finite_float(raw.get("origin_lat", raw.get("from_lat")))
        o_lng = UserDeviceSyncService._finite_float(raw.get("origin_lng", raw.get("from_lng")))
        d_lat = UserDeviceSyncService._finite_float(raw.get("dest_lat", raw.get("to_lat")))
        d_lng = UserDeviceSyncService._finite_float(raw.get("dest_lng", raw.get("to_lng")))
        if None in (o_lat, o_lng, d_lat, d_lng):
            return None
        if not (-90.0 <= o_lat <= 90.0 and -180.0 <= o_lng <= 180.0 and -90.0 <= d_lat <= 90.0 and -180.0 <= d_lng <= 180.0):
            return None
        prog = UserDeviceSyncService._finite_float(raw.get("progress"))
        out: dict[str, Any] = {
            "origin_lat": round(o_lat, 6),
            "origin_lng": round(o_lng, 6),
            "dest_lat": round(d_lat, 6),
            "dest_lng": round(d_lng, 6),
            "origin_city": str(raw.get("origin_city") or raw.get("from_city") or "").strip()[:48],
            "dest_city": str(raw.get("dest_city") or raw.get("to_city") or "").strip()[:48],
            "origin_iata": str(raw.get("origin_iata") or "").strip().upper()[:8],
            "dest_iata": str(raw.get("dest_iata") or "").strip().upper()[:8],
            "flight_no": str(raw.get("flight_no") or "").strip().upper()[:24],
            "mode": str(raw.get("mode") or "flight").strip().lower()[:16],
            "status": str(raw.get("status") or "in_transit").strip().lower()[:24],
            "progress": round(max(0.0, min(1.0, prog)), 4) if prog is not None else 0.5,
            "distance_km": round(haversine_km(o_lat, o_lng, d_lat, d_lng), 1),
        }
        raw_wps = raw.get("waypoints")
        if isinstance(raw_wps, list) and raw_wps:
            wps = []
            for p in raw_wps[:96]:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    la = UserDeviceSyncService._finite_float(p[0])
                    lo = UserDeviceSyncService._finite_float(p[1])
                    if la is not None and lo is not None:
                        wps.append([round(la, 6), round(lo, 6)])
            if len(wps) >= 2:
                out["waypoints"] = wps
        return out

    @staticmethod
    def _sanitize_trip_plan(raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, Mapping):
            return None
        title = str(raw.get("title") or "").strip()[:80]
        dest_city = str(
            raw.get("dest_city")
            or raw.get("destination_city")
            or raw.get("destination")
            or raw.get("arrival_city")
            or raw.get("to_city")
            or ""
        ).strip()[:48]
        flight_no = str(raw.get("flight_no") or "").strip().upper()[:24]
        raw_status = str(raw.get("status") or "").strip().lower()[:24]
        if not raw_status:
            if raw.get("cancelled") or raw.get("canceled"):
                raw_status = "cancelled"
            elif raw.get("completed") or raw.get("finished"):
                raw_status = "completed"
            elif raw.get("active") or raw.get("in_transit"):
                raw_status = "in_transit"
            else:
                raw_status = "planned"
        elif raw_status == "canceled":
            raw_status = "cancelled"
        if not (title or dest_city or flight_no or raw.get("plan_id")):
            return None
        out: dict[str, Any] = {
            "plan_id": str(raw.get("plan_id") or "").strip()[:64],
            "title": title,
            "mode": str(raw.get("mode") or "flight").strip().lower()[:16],
            "flight_no": flight_no,
            "origin_city": str(raw.get("origin_city") or "").strip()[:48],
            "dest_city": dest_city,
            "departure_at": str(raw.get("departure_at") or "").strip()[:40],
            "eta_at": str(raw.get("eta_at") or "").strip()[:40],
            "status": raw_status,
        }
        for k in ("origin_lat", "origin_lng", "dest_lat", "dest_lng"):
            val = UserDeviceSyncService._finite_float(raw.get(k))
            if val is not None:
                out[k] = round(val, 6)
        return out

    @staticmethod
    def _sanitize_wifi_anchor(raw: Any) -> dict[str, Any] | None:
        """Sanitize privacy-safe Wi-Fi anchor state (never retains raw SSID/BSSID; treats ``other`` as non-anchored)."""
        non_anchored = UserDeviceSyncService._WIFI_ANCHOR_NON_ANCHORED_KINDS
        if isinstance(raw, str):
            kind = raw.strip().lower()[:24]
            if not kind or kind in non_anchored:
                return None
            return {"anchored": True, "kind": kind, "label": kind}
        if not isinstance(raw, Mapping):
            return None
        kind = str(
            raw.get("kind")
            or raw.get("anchor_type")
            or raw.get("type")
            or raw.get("place_kind")
            or raw.get("anchor")
            or ""
        ).strip().lower()[:24]
        if kind in non_anchored:
            return None
        label = str(raw.get("label") or raw.get("name") or kind).strip()[:48]
        anchored_raw = raw.get("anchored")
        if anchored_raw is None:
            anchored_raw = raw.get("active")
        if anchored_raw is None and raw.get("at_home"):
            anchored_raw = True
            if not kind:
                kind = "home"
        anchored = bool(anchored_raw) if anchored_raw is not None else bool(kind and kind not in non_anchored)
        if not anchored and not kind:
            return None
        out: dict[str, Any] = {
            "anchored": anchored,
            "kind": kind or ("anchored" if anchored else "none"),
            "label": label or kind,
        }
        since = UserDeviceSyncService._finite_float(raw.get("since") or raw.get("anchored_at"))
        if since is not None:
            out["since"] = since
        return out

    @role_scoped
    def update_user_device_context(
        self,
        snapshot: Mapping[str, Any] | None,
        *,
        user_id: str | None = None,
        role_id: str | None = None,
        defer_io: bool = False,
        verified_grant: str = "",
    ) -> dict[str, Any]:
        """Serialize a new sample with reset, revocation and deferred persistence."""
        with self._device_update_lock:
            previous = self._get_last_known_user_location()
            state = self._scoped_device_state()
            if verified_grant and verified_grant != self.client_scope(self._scoped_role_id() or self._primary_role_id()):
                return {"accepted": False, "reason": "authorization_changed"}
            if isinstance(snapshot, Mapping) and snapshot.get("available"):
                raw = snapshot.get("location")
                if isinstance(raw, Mapping) and raw.get("available"):
                    now = time.time()
                    sampled = self._location_record_ts(raw) if raw.get("captured_at") is not None else (
                        self._finite_float(snapshot.get("observed_at")) or self._location_record_ts(raw)
                    )
                    if state.cleanup_pending or (state.last_location_revoked and not verified_grant):
                        return {"accepted": False, "reason": "location_revoked"}
                    if (sampled > now + 120 or (state.location_reset_at and sampled <= state.location_reset_at)
                            or (sampled and sampled < self._location_record_ts(previous))):
                        return {"accepted": False, "reason": "stale_location"}
                    in_lat = self._finite_float(raw.get("lat", raw.get("latitude")))
                    in_lng = self._finite_float(raw.get("lng", raw.get("longitude")))
                    has_valid_coords = (
                        in_lat is not None
                        and in_lng is not None
                        and -90.0 <= in_lat <= 90.0
                        and -180.0 <= in_lng <= 180.0
                    )
                    if state.last_location_revoked and not has_valid_coords:
                        return {"accepted": False, "reason": "invalid_location"}
                    if state.location_grant and state.location_grant != verified_grant and not state.last_location_revoked:
                        if not verified_grant:
                            return {"accepted": False, "reason": "authorization_changed"}
                        self._wipe_user_travel_state()
                        state.live_user_context = None
                        self._domain_updated_at_map().pop(current_scope(), None)
                        state.location_generation += 1
                        self._persisted_loc_meta_map().pop(self._last_known_location_setting_key(), None)
                    if state.last_location_revoked and has_valid_coords:
                        state.last_location_revoked = False
                        self.storage.save_setting(self._location_barrier_key(), {
                            "at": state.location_reset_at, "revoked": False, "grant": verified_grant,
                        })
                    if verified_grant:
                        state.location_grant = verified_grant
            if verified_grant and not state.location_grant:
                state.location_grant = verified_grant
            return self._update_device_sample(snapshot, defer_io=defer_io)

    def _update_device_sample(
        self, snapshot: Mapping[str, Any] | None, *, defer_io: bool
    ) -> dict[str, Any]:
        """Accept owner-private phone GPS, address precision, activity, health & travel trail telemetry.

        State is isolated per ``(user_id, role_id)`` (explicit kwargs or ``snapshot`` keys);
        omitting both keeps the historical single-owner primary scope.

        Automatically converts ``GCJ-02 <-> WGS-84`` so canonical map coordinates remain
        WGS-84 (for MapLibre/OSM/Google 3D) while also retaining GCJ-02 for AMap Tier-2.
        Retains last-known GPS in ``stale_recent`` tier for up to 24h while distinguishing
        explicit revocation (``revoked``) cleanly and immediately wiping private travel trails.
        When ``defer_io=True`` (used by ``CompanionBridge.on_user_device_context``), SQLite
        persistence and snapshot broadcast are debounced & offloaded off the sync callback path.
        """
        now = time.time()
        self._live_device_revision = int(getattr(self, "_live_device_revision", 0) or 0) + 1
        if snapshot is None:
            self._live_user_context = None
            self._domain_updated_at_map().pop(current_scope(), None)
            self._forget_location(revoke=self._last_location_revoked)
            if defer_io:
                self._schedule_deferred_device_io(
                    persist_loc=None,
                    needs_persist=True,
                    force_persist=True,
                    is_clear=True,
                    immediate=True,
                )
            else:
                self._persist_last_known_user_location(None, force=True)
                self._broadcast_user_device_update_sync(clear_context=True)
            return {"accepted": True, "available": False, "location_available": False, "freshness": "cleared"}

        if not isinstance(snapshot, Mapping) or not snapshot.get("available"):
            reason = str(snapshot.get("reason") or "").strip().lower() if isinstance(snapshot, Mapping) else "revoked"
            nested_loc = (
                snapshot.get("location")
                if isinstance(snapshot, Mapping) and isinstance(snapshot.get("location"), Mapping)
                else {}
            )
            nested_loc_reason = str(nested_loc.get("reason") or "").strip().lower()
            explicit_revoked = isinstance(snapshot, Mapping) and (
                (snapshot.get("revoked") is True)
                or (nested_loc.get("revoked") is True)
                or (nested_loc_reason in self._LOCATION_REVOKED_REASONS)
            )
            is_revoked = (
                (not isinstance(snapshot, Mapping))
                or explicit_revoked
                or (reason in self._LOCATION_REVOKED_REASONS)
            )
            if is_revoked:
                self._live_user_context = None
                self._domain_updated_at_map().pop(current_scope(), None)
                self._forget_location(revoke=True)
            else:
                kind = str(snapshot.get("kind") or "").strip().lower() if isinstance(snapshot, Mapping) else ""
                is_partial_noop = (
                    isinstance(snapshot, Mapping)
                    and (("available" not in snapshot) or kind == "health_snapshot" or (not reason))
                )
                prev_existing = (
                    dict(self._live_user_context)
                    if isinstance(self._live_user_context, Mapping) and self._live_user_context.get("available")
                    else None
                )
                if is_partial_noop and prev_existing is not None:
                    pass
                else:
                    stale_loc = self._make_stale_recent_location(self._get_last_known_user_location(), now)
                    if stale_loc is not None:
                        self._last_location_revoked = False
                        prev = dict(self._live_user_context or {})
                        self._live_user_context = {
                            "schema": "companion.user-device-context.v1",
                            "available": True,
                            "observed_at": float(prev.get("observed_at") or now),
                            "location": stale_loc,
                            "activity": dict(prev.get("activity")) if isinstance(prev.get("activity"), Mapping) else {"available": False},
                            "health": dict(prev.get("health")) if isinstance(prev.get("health"), Mapping) else {"available": False},
                            "device": dict(prev.get("device")) if isinstance(prev.get("device"), Mapping) else {"available": False},
                            "hud_badges": list(prev.get("hud_badges") or []),
                            "privacy": dict(prev.get("privacy") or {
                                "scope": "owner_private_only",
                                "strip_in_group": True,
                                "address_precision": str(stale_loc.get("address_precision") or "district"),
                            }),
                        }
                    elif not is_partial_noop:
                        self._live_user_context = None
            if defer_io:
                self._schedule_deferred_device_io(
                    persist_loc=None,
                    needs_persist=is_revoked,
                    force_persist=is_revoked,
                    is_clear=False,
                    immediate=is_revoked,
                )
            else:
                self._broadcast_user_device_update_sync(clear_context=False)
            cur_loc = (
                (self._live_user_context.get("location") or {})
                if isinstance(self._live_user_context, dict)
                else {}
            )
            return {
                "accepted": True,
                "available": bool(self._live_user_context),
                "location_available": bool(cur_loc.get("available")),
                "freshness": (
                    "revoked"
                    if is_revoked
                    else (str(cur_loc.get("freshness") or "stale_recent") if self._live_user_context else "expired")
                ),
            }
        prev_ctx = (
            dict(self._live_user_context)
            if isinstance(self._live_user_context, Mapping) and self._live_user_context.get("available")
            else {}
        )
        prev_obs = self._finite_float(prev_ctx.get("observed_at")) or 0.0
        prev_loc_existing = prev_ctx.get("location") if isinstance(prev_ctx.get("location"), Mapping) else None
        domain_ts = self._domain_updated_at_map().setdefault(current_scope(), {})

        def _fresh_prev_domain(name: str, ttl: float) -> dict[str, Any] | None:
            prev_domain = prev_ctx.get(name)
            if not isinstance(prev_domain, Mapping) or not prev_domain.get("available"):
                return None
            recorded_at = domain_ts.get(name, prev_obs)
            if recorded_at > 0.0 and (now - recorded_at) > ttl:
                return None
            return dict(prev_domain)

        privacy_raw = snapshot.get("privacy") if isinstance(snapshot.get("privacy"), Mapping) else {}
        raw_loc = snapshot.get("location") if isinstance(snapshot.get("location"), Mapping) else {}
        raw_dev = snapshot.get("device") if isinstance(snapshot.get("device"), Mapping) else {}
        raw_act = snapshot.get("activity") if isinstance(snapshot.get("activity"), Mapping) else {}
        raw_health = snapshot.get("health") if isinstance(snapshot.get("health"), Mapping) else {}
        raw_telemetry = snapshot.get("telemetry") if isinstance(snapshot.get("telemetry"), Mapping) else {}
        parsed_health, health_supplied = self._extract_health_snapshot(raw_health, raw_telemetry)
        incoming_health_motion = str(parsed_health.get("activity_state") or "").strip().lower()

        precision = str(
            raw_loc.get("address_precision")
            or privacy_raw.get("address_precision")
            or (prev_loc_existing.get("address_precision") if isinstance(prev_loc_existing, Mapping) else "")
            or ((prev_ctx.get("privacy") or {}).get("address_precision") if isinstance(prev_ctx.get("privacy"), Mapping) else "")
            or "district"
        ).strip().lower()
        if precision not in PRECISION_LABELS_ZH:
            precision = "district"

        persist_loc_target: dict[str, Any] | None = None
        needs_persist = False
        force_persist = False
        loc_out: dict[str, Any] = {"available": False, "reason": str(raw_loc.get("reason") or "no_recent_location")}
        if raw_loc.get("available"):
            in_lat = self._finite_float(raw_loc.get("lat", raw_loc.get("latitude")))
            in_lng = self._finite_float(raw_loc.get("lng", raw_loc.get("longitude")))
            if in_lat is not None and in_lng is not None and -90.0 <= in_lat <= 90.0 and -180.0 <= in_lng <= 180.0:
                raw_coord_sys = str(raw_loc.get("coord_system") or "").strip().lower().replace("_", "-")
                raw_provider = str(raw_loc.get("location_provider") or raw_loc.get("provider") or "").strip().lower()
                already_normalized_wgs = bool(raw_loc.get("normalized_to_wgs84")) or bool(
                    str(raw_loc.get("raw_coord_system") or "").strip()
                )
                if raw_coord_sys in ("wgs84", "wgs-84", "gps", "epsg:4326", "4326"):
                    # Strictly honor explicit WGS-84 — NEVER re-run gcj02_to_wgs84 even if provider == "amap"!
                    coord_sys = "wgs84"
                elif raw_coord_sys in ("bd09", "bd-09", "bd09ll", "baidu"):
                    coord_sys = "bd09"
                elif raw_coord_sys in ("gcj02", "gcj-02", "autonavi", "amap", "mars"):
                    coord_sys = "gcj02"
                elif already_normalized_wgs:
                    # Gateway already normalized to WGS-84 (recorded raw_coord_system / normalized_to_wgs84)
                    coord_sys = "wgs84"
                else:
                    # "auto" or omitted (e.g. legacy v0.4.1 3-decimal payloads)
                    coord_sys = "gcj02" if raw_provider in ("amap", "autonavi", "gcj02") else "wgs84"
                if coord_sys == "bd09":
                    gcj_lat, gcj_lng = bd09_to_gcj02(in_lat, in_lng)
                    wgs_lat, wgs_lng = gcj02_to_wgs84(gcj_lat, gcj_lng)
                elif coord_sys == "gcj02":
                    wgs_lat, wgs_lng = gcj02_to_wgs84(in_lat, in_lng)
                    gcj_lat, gcj_lng = in_lat, in_lng
                else:
                    wgs_lat, wgs_lng = in_lat, in_lng
                    gcj_lat, gcj_lng = wgs84_to_gcj02(in_lat, in_lng)

                raw_place = raw_loc.get("place") if isinstance(raw_loc.get("place"), Mapping) else {}
                raw_place_amap = raw_place.get("amap") if isinstance(raw_place.get("amap"), Mapping) else {}
                raw_loc_amap = raw_loc.get("amap") if isinstance(raw_loc.get("amap"), Mapping) else {}
                addr_raw = (
                    raw_loc.get("address")
                    if isinstance(raw_loc.get("address"), Mapping) and raw_loc.get("address")
                    else (raw_place_amap or raw_loc_amap)
                )
                allowed_addr_keys = (
                    ("precision", "province", "city", "district", "area_label", "display_label")
                    if precision == "district"
                    else (
                        "precision", "province", "city", "district", "township", "street",
                        "business_area", "aoi", "area_label", "street_label", "display_label",
                    )
                    if precision == "street"
                    else (
                        "precision", "province", "city", "district", "township", "street", "number",
                        "business_area", "aoi", "building", "neighborhood", "poi", "poi_type",
                        "poi_distance_m", "formatted_address", "area_label", "street_label",
                        "precise_label", "display_label",
                    )
                )
                addr_clean = {
                    k: addr_raw[k]
                    for k in allowed_addr_keys
                    if k in addr_raw and addr_raw[k] not in (None, "")
                }
                addr_clean["precision"] = precision
                explicit_city = (
                    str(addr_clean.get("city") or "").strip()
                    or str(raw_loc.get("city") or "").strip()
                    or str(addr_clean.get("province") or "").strip()
                )
                if explicit_city:
                    city = explicit_city
                else:
                    # Never stamp a distant static home city onto live GPS coordinates from
                    # another city while reverse-geocoding is still in flight.
                    fallback_city = ""
                    prev_loc = self._last_known_user_location
                    if isinstance(prev_loc, Mapping) and prev_loc.get("available"):
                        p_lat = self._finite_float(prev_loc.get("lat"))
                        p_lng = self._finite_float(prev_loc.get("lng"))
                        p_city = str(prev_loc.get("city") or "").strip()
                        if (
                            p_lat is not None
                            and p_lng is not None
                            and p_city
                            and p_city != DEFAULT_UNSET_CITY_LABEL
                            and haversine_km(p_lat, p_lng, wgs_lat, wgs_lng) <= 25.0
                        ):
                            fallback_city = p_city
                    if not fallback_city:
                        home_city_cfg = str(self.config.get("user_home_city") or "").strip()
                        home_lat_cfg = self._finite_float(self.config.get("user_home_lat"))
                        home_lng_cfg = self._finite_float(self.config.get("user_home_lng"))
                        if home_city_cfg:
                            if (
                                home_lat_cfg is None
                                or home_lng_cfg is None
                                or haversine_km(home_lat_cfg, home_lng_cfg, wgs_lat, wgs_lng) <= 50.0
                            ):
                                fallback_city = home_city_cfg
                    city = fallback_city or "实时位置"
                if city.endswith("市") and len(city) > 2:
                    city_short = city[:-1]
                else:
                    city_short = city
                display_label = (
                    str(raw_loc.get("display_label") or "").strip()
                    or str(addr_clean.get("display_label") or "").strip()
                    or str(addr_clean.get("precise_label") or "").strip()
                    or str(addr_clean.get("street_label") or "").strip()
                    or str(addr_clean.get("area_label") or "").strip()
                    or city_short
                )
                ttl_s = max(60.0, float(self._finite_float(raw_loc.get("ttl_seconds")) or 1800.0))
                rec_at = float(self._finite_float(raw_loc.get("received_at")) or now)
                cap_at = float(
                    self._finite_float(raw_loc.get("captured_at"))
                    or self._finite_float(snapshot.get("observed_at"))
                    or rec_at
                )
                acc_m = self._finite_float(raw_loc.get("accuracy_m"))
                spd = self._finite_float(raw_loc.get("speed_mps")) or 0.0
                incoming_freshness = str(raw_loc.get("freshness") or "").strip().lower()
                is_incoming_stale = bool(
                    raw_loc.get("stale")
                    or incoming_freshness in ("stale_recent", "stale")
                    or (now >= min(rec_at, cap_at) + ttl_s)
                )
                age_sec = max(0.0, now - cap_at)
                age_mins = max(1, int(round(age_sec / 60.0))) if is_incoming_stale else 0
                stale_hint = (
                    f"上次定位：{display_label} · {self._format_stale_age_label(age_sec)}前，等待手机唤醒刷新"
                    if is_incoming_stale
                    else ""
                )
                loc_motion = str(
                    raw_loc.get("motion_state") or raw_act.get("motion_state") or ""
                ).strip().lower()[:24]
                loc_travel_phase = str(raw_loc.get("travel_phase") or "").strip().lower()[:24]
                loc_travel_mode = str(raw_loc.get("travel_mode") or "").strip().lower()[:24]
                if loc_motion in self._STATIONARY_STATES or is_incoming_stale:
                    if loc_travel_mode in ("bike", "cycling", "bicycle"):
                        loc_travel_mode = ""
                    if loc_motion in self._STATIONARY_STATES and loc_travel_phase in self._ACTIVE_TRAVEL_PHASES:
                        loc_travel_phase = "idle"
                loc_out = {
                    "available": True,
                    "lat": round(wgs_lat, 6),
                    "lng": round(wgs_lng, 6),
                    "gcj02_lat": round(gcj_lat, 6),
                    "gcj02_lng": round(gcj_lng, 6),
                    "source_coord_system": coord_sys,
                    "accuracy_m": round(max(0.0, acc_m), 1) if acc_m is not None else None,
                    "speed_mps": round(max(0.0, spd), 1),
                    "altitude_m": self._finite_float(raw_loc.get("altitude_m")),
                    "bearing": self._finite_float(raw_loc.get("bearing")),
                    "motion_state": loc_motion,
                    "geofence_event": str(raw_loc.get("geofence_event") or "").strip().lower()[:24],
                    "travel_phase": loc_travel_phase,
                    "travel_mode": loc_travel_mode,
                    "address_precision": precision,
                    "precision_label": PRECISION_LABELS_ZH[precision],
                    "city": city_short,
                    "address": addr_clean,
                    "display_label": display_label,
                    "place_matched": bool(
                        raw_loc.get("place_matched") if "place_matched" in raw_loc else raw_place.get("matched", False)
                    ),
                    "place_name": str(raw_loc.get("place_name") or raw_place.get("name") or "").strip(),
                    "place_kind": str(raw_loc.get("place_kind") or raw_place.get("kind") or "").strip(),
                    "activity_note": str(raw_loc.get("activity_note") or "").strip(),
                    "captured_at": cap_at,
                    "received_at": rec_at,
                    "expires_at": min(rec_at, cap_at) + ttl_s,
                    "ttl_seconds": int(ttl_s),
                    "freshness": "stale_recent" if is_incoming_stale else "fresh",
                    "stale": is_incoming_stale,
                    "age_minutes": age_mins,
                    "stale_hint": stale_hint,
                }
                if raw_loc.get("timezone"):
                    loc_out["timezone"] = str(raw_loc.get("timezone")).strip()[:64]
                self._last_known_user_location = dict(loc_out)
                self._last_location_revoked = False
                persist_loc_target = dict(loc_out)
                needs_persist = True
                if not defer_io:
                    self._persist_last_known_user_location(loc_out)
                if not is_incoming_stale:
                    eff_fix_motion = loc_motion or incoming_health_motion
                    self._append_user_trail_points(
                        [
                            {
                                "lat": wgs_lat,
                                "lng": wgs_lng,
                                "ts": cap_at,
                                "coord_system": "wgs84",
                                "accuracy_m": loc_out["accuracy_m"],
                                "motion_state": eff_fix_motion,
                                "mode": loc_out["travel_mode"] or eff_fix_motion,
                            }
                        ],
                        now=now,
                        motion_state=eff_fix_motion,
                        default_accuracy_m=loc_out["accuracy_m"],
                    )
        else:
            explicit_loc_unavailable = isinstance(raw_loc, Mapping) and ("available" in raw_loc) and (raw_loc.get("available") is False)
            loc_reason = str(raw_loc.get("reason") or "").strip().lower()
            loc_revoked_flag = isinstance(raw_loc, Mapping) and (raw_loc.get("revoked") is True)
            is_loc_revoked = (
                loc_revoked_flag
                or (loc_reason in self._LOCATION_REVOKED_REASONS)
                or (snapshot.get("revoked") is True)
            )
            if is_loc_revoked:
                eff_reason = loc_reason or "revoked"
                self._forget_location(revoke=True)
                persist_loc_target = None
                needs_persist = False
                force_persist = True
                loc_out = {
                    "available": False,
                    "freshness": "revoked",
                    "reason": eff_reason,
                    "status_label": "未共享定位",
                }
            else:
                prev_loc_exp = self._finite_float(prev_loc_existing.get("expires_at")) if isinstance(prev_loc_existing, Mapping) else None
                keep_fresh_prev = (
                    isinstance(prev_loc_existing, Mapping)
                    and prev_loc_existing.get("available")
                    and not prev_loc_existing.get("stale")
                    and (prev_loc_exp is None or prev_loc_exp > now)
                    and (not explicit_loc_unavailable or not loc_reason)
                )
                if keep_fresh_prev:
                    loc_out = dict(prev_loc_existing)
                    self._last_location_revoked = False
                else:
                    retained = self._make_stale_recent_location(self._get_last_known_user_location(), now)
                    if retained is not None:
                        loc_out = retained
                        self._last_location_revoked = False

        # Prompt-safe activity projection (strip any raw app_id defensively; preserve now_playing)
        act_supplied = isinstance(snapshot.get("activity"), Mapping) and bool(snapshot.get("activity"))
        act_out: dict[str, Any] = {"available": False}
        if raw_act.get("available"):
            music_raw = raw_act.get("music") if isinstance(raw_act.get("music"), Mapping) else {}
            act_out = {
                "available": True,
                "category": str(raw_act.get("category") or "other").strip().lower(),
                "app_label": str(raw_act.get("app_label") or "").strip()[:32],
                "display_title": str(raw_act.get("display_title") or "").strip()[:32],
                "stale": bool(raw_act.get("stale", False)),
                "music": {
                    "playing": bool(music_raw.get("playing", False)),
                    "source": str(music_raw.get("source") or "").strip()[:24],
                },
            }
            np_raw = raw_act.get("now_playing") if isinstance(raw_act.get("now_playing"), Mapping) else None
            if np_raw is not None:
                np_title = str(np_raw.get("title") or "").strip()[:100]
                np_artist = str(np_raw.get("artist") or "").strip()[:80]
                np_album = str(np_raw.get("album") or "").strip()[:80]
                np_app = str(np_raw.get("app") or "").strip()[:40]
                if np_title or np_artist:
                    np_out: dict[str, Any] = {
                        "title": np_title,
                        "artist": np_artist,
                        "app": np_app,
                        "is_playing": bool(np_raw.get("is_playing", music_raw.get("playing", True))),
                    }
                    if np_album:
                        np_out["album"] = np_album
                    act_out["now_playing"] = np_out
                    if np_out["is_playing"] and not act_out["music"]["playing"]:
                        act_out["music"]["playing"] = True
                    if np_app and not act_out["music"]["source"]:
                        act_out["music"]["source"] = np_app[:24]
            domain_ts["activity"] = now
        elif act_supplied:
            domain_ts.pop("activity", None)
        else:
            merged_act = _fresh_prev_domain("activity", self._DOMAIN_ACTIVITY_TTL_SECONDS)
            if merged_act is not None:
                act_out = merged_act

        # Health summary (supports flat keys + nested measurements[] & activity{}; merges when omitted)
        health_out: dict[str, Any] = {"available": False}
        if parsed_health.get("available"):
            health_out = parsed_health
            domain_ts["health"] = now
            raw_steps = health_out.get("steps")
            if isinstance(raw_steps, (int, float)) and not isinstance(raw_steps, bool) and raw_steps > 0:
                sync_steps_fn = getattr(self, "sync_health_steps", None)
                if callable(sync_steps_fn):
                    try:
                        sync_steps_fn(
                            daily_steps=int(round(raw_steps)),
                            date_key=str(health_out.get("date") or ""),
                            source="device_context",
                            role_id=self._scoped_role_id() or None,
                            scope="private",
                        )
                    except Exception as exc:
                        diagnostics.logger.debug("Auto step fog sync from device context skipped: %s", type(exc).__name__)
        elif health_supplied:
            domain_ts.pop("health", None)
        else:
            merged_health = _fresh_prev_domain("health", self._DOMAIN_HEALTH_TTL_SECONDS)
            if merged_health is not None:
                health_out = merged_health

        # Compact device status (no identifiers/tokens; accept both battery_pct and battery_percent; merges when omitted)
        dev_supplied = isinstance(snapshot.get("device"), Mapping) and bool(snapshot.get("device"))
        dev_out: dict[str, Any] = {"available": False}
        if raw_dev.get("available"):
            dev_out = {"available": True}
            if raw_dev.get("battery_pct") is not None:
                dev_out["battery_pct"] = raw_dev.get("battery_pct")
            elif raw_dev.get("battery_percent") is not None:
                dev_out["battery_pct"] = raw_dev.get("battery_percent")
            for k in ("charging", "network", "screen_on", "timezone"):
                if raw_dev.get(k) is not None:
                    dev_out[k] = raw_dev[k]
            domain_ts["device"] = now
        elif dev_supplied:
            domain_ts.pop("device", None)
        else:
            merged_dev = _fresh_prev_domain("device", self._DOMAIN_DEVICE_TTL_SECONDS)
            if merged_dev is not None:
                dev_out = merged_dev

        # Owner-private real-world travel / user_trail (<=120 ring buffer) / flight_arc / trip_plan / wifi_anchor
        raw_travel = snapshot.get("travel") if isinstance(snapshot.get("travel"), Mapping) else {}
        wifi_anchor_supplied = (
            ("wifi_anchor" in snapshot)
            or ("wifi_anchor" in raw_travel)
            or ("wifi_anchor" in raw_loc)
        )
        raw_wifi_anchor = (
            snapshot.get("wifi_anchor")
            if snapshot.get("wifi_anchor") is not None
            else (
                raw_travel.get("wifi_anchor")
                if raw_travel.get("wifi_anchor") is not None
                else raw_loc.get("wifi_anchor")
            )
        )
        if wifi_anchor_supplied:
            wifi_anchor_out = self._sanitize_wifi_anchor(raw_wifi_anchor)
        elif not self._last_location_revoked and isinstance(prev_ctx.get("wifi_anchor"), Mapping):
            wifi_anchor_out = dict(prev_ctx["wifi_anchor"])
        else:
            wifi_anchor_out = None
        is_wifi_anchored_stationary = bool(
            wifi_anchor_out
            and wifi_anchor_out.get("anchored")
            and str(wifi_anchor_out.get("kind") or "").lower() in self._WIFI_ANCHOR_STATIONARY_KINDS
        )
        eff_motion_now = str(
            loc_out.get("motion_state") or health_out.get("activity_state") or ""
        ).strip().lower()
        is_stationary_now = eff_motion_now in self._STATIONARY_STATES
        is_stale_now = bool(loc_out.get("stale") or loc_out.get("freshness") == "stale_recent")
        if not self._last_location_revoked:
            incoming_trail = snapshot.get("user_trail")
            if incoming_trail is None and isinstance(raw_travel, Mapping):
                incoming_trail = raw_travel.get("user_trail") or raw_travel.get("trail_points")
            if isinstance(incoming_trail, (list, tuple)) and incoming_trail:
                self._append_user_trail_points(
                    incoming_trail,
                    now=now,
                    motion_state=eff_motion_now,
                    default_accuracy_m=loc_out.get("accuracy_m"),
                )

            if "flight_arc" in snapshot:
                self._user_flight_arc = self._sanitize_flight_arc(snapshot.get("flight_arc"))
            elif isinstance(raw_travel, Mapping) and "flight_arc" in raw_travel:
                self._user_flight_arc = self._sanitize_flight_arc(raw_travel.get("flight_arc"))

            if "trip_plan" in snapshot:
                self._user_trip_plan = self._sanitize_trip_plan(snapshot.get("trip_plan"))
            elif isinstance(raw_travel, Mapping) and "trip_plan" in raw_travel:
                self._user_trip_plan = self._sanitize_trip_plan(raw_travel.get("trip_plan"))

            if raw_travel:
                recent_evs: list[dict[str, Any]] = []
                for ev in (raw_travel.get("recent_events") or [])[:12]:
                    if isinstance(ev, Mapping):
                        recent_evs.append(
                            {
                                "event_id": str(ev.get("event_id") or "")[:64],
                                "event_type": str(ev.get("event_type") or "")[:32],
                                "mode": str(ev.get("mode") or "")[:20],
                                "occurred_at": self._finite_float(ev.get("occurred_at")),
                                "distance_km": self._finite_float(ev.get("distance_km")),
                                "duration_min": self._finite_float(ev.get("duration_min")),
                            }
                        )
                t_phase = str(
                    raw_travel.get("current_phase") or raw_travel.get("phase") or loc_out.get("travel_phase") or "idle"
                ).strip().lower()[:24]
                t_mode = str(raw_travel.get("mode") or loc_out.get("travel_mode") or "unknown").strip().lower()[:20]
                t_mode_label = str(raw_travel.get("mode_label") or "").strip()[:24]
                eta_source = str(raw_travel.get("eta_source") or raw_travel.get("source") or "").strip().lower()[:32]
                is_live_nav = eta_source in self._LIVE_NAV_ETA_SOURCES
                explicit_active = raw_travel.get("active")
                if explicit_active is None and "in_transit" in raw_travel:
                    explicit_active = raw_travel.get("in_transit")

                # Gate sticky cycling/commuting pill strictly on non-stationary, non-stale,
                # and non-Wi-Fi-anchored-stationary telemetry (unless live navigation or high-speed mode).
                suppressed_by_anchor = (
                    is_wifi_anchored_stationary
                    and not is_live_nav
                    and t_mode not in self._HIGH_SPEED_MODES
                )
                suppressed_by_stationary = (
                    is_stationary_now
                    and not is_live_nav
                    and t_mode not in self._HIGH_SPEED_MODES
                )
                if is_stationary_now or is_stale_now or suppressed_by_anchor:
                    if t_mode in ("bike", "cycling", "bicycle") and not is_live_nav:
                        t_mode = "unknown"
                        t_mode_label = ""
                    if (suppressed_by_stationary or suppressed_by_anchor) and t_phase in self._ACTIVE_TRAVEL_PHASES:
                        t_phase = "idle"
                        if t_mode not in self._HIGH_SPEED_MODES:
                            t_mode = "unknown"
                            t_mode_label = ""

                eta_minutes = self._finite_float(raw_travel.get("eta_minutes"))
                if eta_minutes is not None:
                    eta_minutes = round(max(0.0, eta_minutes), 1)
                raw_eta_at = raw_travel.get("eta_at")
                eta_at: Any = None
                if isinstance(raw_eta_at, (int, float)) and not isinstance(raw_eta_at, bool):
                    eta_at = self._finite_float(raw_eta_at)
                elif isinstance(raw_eta_at, str) and raw_eta_at.strip():
                    eta_at = raw_eta_at.strip()[:64]

                progress_pct = self._finite_float(raw_travel.get("progress_pct"))
                if progress_pct is None:
                    progress_pct = self._finite_float(raw_travel.get("progress_percent"))
                if progress_pct is None:
                    raw_prog = self._finite_float(raw_travel.get("progress"))
                    if raw_prog is not None:
                        progress_pct = raw_prog * 100.0 if 0.0 <= raw_prog <= 1.0 else raw_prog
                if progress_pct is not None:
                    progress_pct = round(max(0.0, min(100.0, progress_pct)), 1)

                plan_status = str((self._user_trip_plan or {}).get("status") or "").strip().lower()
                plan_dest = (
                    str((self._user_trip_plan or {}).get("dest_city") or "").strip()
                    if plan_status not in ("cancelled", "completed")
                    else ""
                )
                destination = str(
                    raw_travel.get("destination")
                    or raw_travel.get("dest_city")
                    or raw_travel.get("to_place_name")
                    or raw_travel.get("arrival_city")
                    or raw_travel.get("to_city")
                    or plan_dest
                    or ""
                ).strip()[:80]

                if suppressed_by_anchor or suppressed_by_stationary:
                    t_active = False
                elif plan_status in ("cancelled", "completed") and eta_source == "trip_plan":
                    t_active = False
                elif explicit_active is not None:
                    t_active = bool(explicit_active) and not is_stale_now
                else:
                    t_active = bool(
                        (t_phase in self._ACTIVE_TRAVEL_PHASES or eta_minutes is not None)
                        and not is_stale_now
                    )

                self._user_travel_state = {
                    "available": True,
                    "active": t_active,
                    "expires_at": min(
                        self._finite_float(raw_travel.get("expires_at")) or now + self.FRESH_LOCATION_TTL_SECONDS,
                        loc_out.get("expires_at") or now + self.FRESH_LOCATION_TTL_SECONDS,
                    ),
                    "in_transit": t_active,
                    "current_phase": t_phase,
                    "mode": t_mode,
                    "mode_label": t_mode_label,
                    "destination": destination,
                    "from_city": str(raw_travel.get("from_city") or "").strip()[:48],
                    "to_city": str(raw_travel.get("to_city") or "").strip()[:48],
                    "duration_min": self._finite_float(raw_travel.get("duration_min")),
                    "eta_minutes": eta_minutes if t_active else None,
                    "eta_at": eta_at if t_active else None,
                    "progress_pct": progress_pct if t_active else None,
                    "eta_source": eta_source,
                    "wifi_anchor": dict(wifi_anchor_out) if wifi_anchor_out is not None else None,
                    "flight_offline": bool(raw_travel.get("flight_offline", False)),
                    "recent_events": recent_evs,
                }
                if self._user_trip_plan is not None:
                    self._user_travel_state["trip_plan"] = dict(self._user_trip_plan)
                if self._user_flight_arc is not None:
                    self._user_travel_state["flight_arc"] = dict(self._user_flight_arc)
            elif suppressed_by_anchor := is_wifi_anchored_stationary:
                # Clear stale in-transit state when anchored quietly at home/work Wi-Fi
                if isinstance(self._user_travel_state, dict) and self._user_travel_state.get("active"):
                    self._user_travel_state = {
                        **self._user_travel_state,
                        "active": False,
                        "in_transit": False,
                        "current_phase": "idle",
                        "eta_minutes": None,
                        "eta_at": None,
                        "progress_pct": None,
                        "wifi_anchor": dict(wifi_anchor_out) if wifi_anchor_out is not None else None,
                    }

        travel_out = dict(self._user_travel_state) if (not self._last_location_revoked and self._user_travel_state) else None
        trail_out = [dict(p) for p in self._user_travel_trail] if not self._last_location_revoked else []
        arc_out = dict(self._user_flight_arc) if (not self._last_location_revoked and self._user_flight_arc) else None
        plan_out = dict(self._user_trip_plan) if (not self._last_location_revoked and self._user_trip_plan) else None
        wifi_anchor_public = dict(wifi_anchor_out) if (not self._last_location_revoked and wifi_anchor_out is not None) else None

        has_any = bool(
            loc_out.get("available")
            or act_out.get("available")
            or health_out.get("available")
            or dev_out.get("available")
            or travel_out
            or trail_out
            or arc_out
            or plan_out
            or wifi_anchor_public
        )
        if not has_any:
            self._live_user_context = None
        else:
            badges = self._build_user_hud_badges(loc_out, act_out, health_out, dev_out, travel=travel_out)
            self._live_user_context = {
                "schema": "companion.user-device-context.v1",
                "available": True,
                "observed_at": float(self._finite_float(snapshot.get("observed_at")) or now),
                "location": loc_out,
                "activity": act_out,
                "health": health_out,
                "device": dev_out,
                "travel": travel_out,
                "wifi_anchor": wifi_anchor_public,
                "user_trail": trail_out,
                "flight_arc": arc_out,
                "trip_plan": plan_out,
                "hud_badges": badges,
                "privacy": {
                    "scope": "owner_private_only",
                    "strip_in_group": True,
                    "address_precision": precision,
                },
            }

        if defer_io:
            self._schedule_deferred_device_io(
                persist_loc=persist_loc_target,
                needs_persist=needs_persist,
                force_persist=force_persist,
                is_clear=False,
                immediate=force_persist,
            )
        else:
            self._broadcast_user_device_update_sync(clear_context=False)
        return {
            "accepted": True,
            "available": bool(self._live_user_context),
            "location_available": bool(loc_out.get("available")),
            "address_precision": precision,
        }

    def _active_user_live_context(self) -> dict[str, Any] | None:
        """Return live user phone context, retaining expired GPS in ``stale_recent`` for up to 24h."""
        with self._owner_view_scope():
            self._get_last_known_user_location()
            state = self._scoped_device_state()
            if state.cleanup_pending:
                return None
            if state.location_grant or self._memory_target_fn is not None:
                uid, key = current_scope()
                rid = key or self._primary_role_id()
                target = self.memory_target(rid) or {}
                if (not state.location_grant or uid != target.get("user_id")
                        or "device_context.read" not in target.get("capabilities", ())
                        or state.location_grant != self.client_scope(rid)):
                    return None
            return self._scope_user_live_context()

    def _scope_user_live_context(self) -> dict[str, Any] | None:
        ctx = self._live_user_context
        now = time.time()
        home_base = self._build_home_base_dict()
        if not isinstance(ctx, dict) or not ctx.get("available"):
            if self._last_location_revoked:
                return None
            retained = self._make_stale_recent_location(
                self._get_last_known_user_location(),
                now,
                home_base=home_base,
            )
            if retained is None:
                return None
            return {
                "schema": "companion.user-device-context.v1",
                "available": True,
                "observed_at": float(retained.get("received_at") or now),
                "location": retained,
                "activity": {"available": False},
                "health": {"available": False},
                "device": {"available": False},
                "hud_badges": [],
                "privacy": {
                    "scope": "owner_private_only",
                    "strip_in_group": True,
                    "address_precision": str(retained.get("address_precision") or "district"),
                },
            }
        out = dict(ctx)
        loc = dict(ctx.get("location") or {})
        wifi_anchor = out.get("wifi_anchor") if isinstance(out.get("wifi_anchor"), Mapping) else None
        if loc.get("available"):
            exp = float(loc.get("expires_at") or 0.0)
            if exp > 0.0 and now >= exp:
                stale_loc = self._make_stale_recent_location(loc, now, home_base=home_base, wifi_anchor=wifi_anchor)
                loc = stale_loc if stale_loc is not None else {"available": False, "freshness": "expired", "reason": "location_expired"}
            else:
                stay_mode, dist_km = self.classify_stay_mode(home_base, loc, wifi_anchor=wifi_anchor)
                loc.setdefault("freshness", "stale_recent" if loc.get("stale") else "fresh")
                loc.setdefault("stale", bool(loc.get("freshness") in ("stale_recent", "stale_travel")))
                loc.setdefault("stale_hint", "")
                loc["stay_mode"] = stay_mode
                loc["distance_from_home_km"] = dist_km
                if home_base.get("city_configured"):
                    loc["home_city"] = home_base["city"]
        elif not self._last_location_revoked:
            retained = self._make_stale_recent_location(
                self._get_last_known_user_location(),
                now,
                home_base=home_base,
                wifi_anchor=wifi_anchor,
            )
            if retained is not None:
                loc = retained
        if loc.get("available"):
            duration = (self.STALE_TRAVEL_MAX_SECONDS if loc.get("stay_mode") == "traveling_away"
                        else self.SOFT_STALE_LOCATION_MAX_SECONDS)
            loc["retained_until"] = self._location_record_ts(loc) + duration
        out["location"] = loc
        travel = out.get("travel")
        if travel and (loc.get("stale") or now >= travel.get("expires_at", float("inf"))):
            out["travel"] = {**travel, "active": False, "in_transit": False, "eta_minutes": None,
                             "eta_at": None, "progress_pct": None}
            out["hud_badges"] = self._build_user_hud_badges(
                {}, out.get("activity") or {}, out.get("health") or {}, out.get("device") or {}, travel=None,
            )
        if not (
            loc.get("available")
            or (out.get("activity") or {}).get("available")
            or (out.get("health") or {}).get("available")
            or (out.get("device") or {}).get("available")
            or out.get("travel")
            or out.get("user_trail")
            or out.get("flight_arc")
            or out.get("trip_plan")
        ):
            return None
        return out

    def _user_home_dict(self) -> dict[str, Any]:
        with self._owner_view_scope():
            return self._scope_user_home_dict()

    @staticmethod
    def _resolve_live_user_timezone(
        live: Mapping[str, Any] | None,
        fallback_tz: str = "Asia/Shanghai",
    ) -> str:
        """Resolve traveling user's live phone timezone when valid, else static fallback."""
        candidates: list[str] = []
        if isinstance(live, Mapping):
            dev = live.get("device")
            if isinstance(dev, Mapping) and dev.get("timezone"):
                candidates.append(str(dev.get("timezone")).strip())
            loc = live.get("location")
            if isinstance(loc, Mapping) and loc.get("timezone"):
                candidates.append(str(loc.get("timezone")).strip())
        for cand in candidates:
            if not cand or len(cand) > 64:
                continue
            if is_valid_timezone(cand):
                return cand
        fb = str(fallback_tz or "").strip()
        if is_valid_timezone(fb):
            return fb
        return "Asia/Shanghai"

    def _scope_user_home_dict(self) -> dict[str, Any]:
        home_base = self._build_home_base_dict()
        static_city = home_base["city"]
        static_lat = home_base["lat"]
        static_lng = home_base["lng"]
        static_tz = home_base["timezone"]

        live = self._active_user_live_context()
        live_tz = self._resolve_live_user_timezone(live, static_tz)
        loc = (live or {}).get("location") if isinstance(live, dict) else None
        wifi_anchor = (live or {}).get("wifi_anchor") if isinstance(live, dict) else None
        if isinstance(loc, dict) and loc.get("available"):
            freshness = str(loc.get("freshness") or ("stale_recent" if loc.get("stale") else "fresh"))
            is_stale = bool(loc.get("stale") or freshness in ("stale_recent", "stale_travel"))
            stay_mode, dist_km = self.classify_stay_mode(home_base, loc, wifi_anchor=wifi_anchor)
            presence_obj = {
                "city": str(loc.get("city") or static_city),
                "display_label": str(loc.get("display_label") or loc.get("city") or static_city),
                "lat": float(loc["lat"]),
                "lng": float(loc["lng"]),
                "gcj02_lat": float(loc.get("gcj02_lat", loc["lat"])),
                "gcj02_lng": float(loc.get("gcj02_lng", loc["lng"])),
                "timezone": live_tz,
                "accuracy_m": loc.get("accuracy_m"),
                "address_precision": str(loc.get("address_precision") or "district"),
                "source": "reality_phone_stale" if is_stale else "reality_phone",
                "captured_at": self._location_record_ts(loc),
                "expires_at": loc.get("expires_at"),
                "retained_until": loc.get("retained_until"),
                "freshness": freshness,
                "stale": is_stale,
                "age_minutes": loc.get("age_minutes"),
                "stale_hint": str(loc.get("stale_hint") or ""),
            }
            return {
                **presence_obj,
                "city_configured": True,
                "coords_configured": True,
                "home_base": home_base,
                "current_presence": presence_obj,
                "stay_mode": stay_mode,
                "distance_from_home_km": dist_km,
                "can_confirm_returned_home": bool(stay_mode == "traveling_away"),
            }
        presence_obj = {
            "city": static_city,
            "display_label": static_city,
            "lat": static_lat,
            "lng": static_lng,
            "gcj02_lat": home_base["gcj02_lat"],
            "gcj02_lng": home_base["gcj02_lng"],
            "timezone": live_tz,
            "address_precision": "district",
            "source": "static",
            "freshness": "revoked" if self._last_location_revoked else "static",
            "stale": False,
            "stale_hint": "未共享定位" if self._last_location_revoked else "",
        }
        return {
            **presence_obj,
            "city_configured": home_base["city_configured"],
            "coords_configured": home_base["coords_configured"],
            "home_base": home_base,
            "current_presence": presence_obj,
            "stay_mode": "at_home",
            "distance_from_home_km": 0.0,
            "can_confirm_returned_home": False,
        }

    @role_scoped
    def confirm_user_returned_home(
        self, *, role_id: str | None = None, world_id: str | None = None
    ) -> dict[str, Any]:
        """Clear the selected private trip after verifying the current map."""
        rid = self._scoped_role_id() or self._primary_role_id()
        with self._device_update_lock:
            presence = self.storage.get_presence(rid)
            if not presence or (world_id and world_id != presence.world_id):
                raise ValueError("地图目标已变更，请刷新后再确认。")
            world = self.storage.get_world(presence.world_id)
            place = self.storage.get_place(presence.world_id, presence.current_place_id)
            if not world or not place or world.role_id != rid:
                raise ValueError("当前位置不可用，请刷新地图。")
            owner = self._resolve_owner_view_scope()
            if not owner and self._memory_target_fn is not None:
                raise ValueError("无法确认本次定位的归属，请刷新授权。")
            owner = owner or current_scope()
            # Inherited locations belong to the shared phone. Hide them only for this role.
            with bind_scope(owner[0], current_scope()[1]):
                self._get_last_known_user_location()
                self._forget_location(revoke=self._last_location_revoked)
                home_dict = self._scope_user_home_dict()

        snap = self._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind="private")
        self._schedule_broadcast(
            "user_device_update",
            {
                "user_live_context": snap.user_live_context,
                "user_home": home_dict,
                "scene_snapshot": snap.to_dict(),
            },
        )
        return {
            "returned_home": True,
            "home_city": home_dict["home_base"]["city"],
            "user_home": home_dict,
            "user_live_context": snap.user_live_context,
            "scene_snapshot": snap.to_dict(),
        }

    @staticmethod
    def _call_with_optional_role_id(fn: Any, role_id: str | None) -> Any:
        rid = str(role_id or "").strip()
        if rid:
            try:
                sig = inspect.signature(fn)
                accepts_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
                if accepts_var_kw or "role_id" in sig.parameters:
                    return fn(role_id=rid)
            except (TypeError, ValueError):
                pass
        return fn()

    def _resolve_live_mood(self, role_id: str | None = None) -> dict[str, Any] | None:
        """Read live companion mood via optional host hook or pushed ``<pc_meta>`` mood hint."""
        rid = self.resolve_canonical_role_id(role_id) if role_id else self.resolve_canonical_role_id(None)
        raw: Any = None
        if callable(self._live_mood_fn):
            try:
                raw = self._call_with_optional_role_id(self._live_mood_fn, rid)
            except Exception as exc:
                diagnostics.logger.debug("Live mood hook failed: %s", type(exc).__name__)
        if not isinstance(raw, Mapping) and callable(self._role_profile_fn):
            try:
                prof = self._call_with_optional_role_id(self._role_profile_fn, rid)
                if isinstance(prof, Mapping) and isinstance(prof.get("mood"), Mapping):
                    raw = prof["mood"]
            except Exception:
                raw = None
        if not isinstance(raw, Mapping):
            hint_entry = self._pushed_mood_hints.get(rid) or self._pushed_mood_hints.get(DEFAULT_ROLE_ID)
            if hint_entry is not None:
                h_mood, h_ts = hint_entry
                if (time.monotonic() - h_ts) <= 3600.0 and isinstance(h_mood, Mapping):
                    raw = h_mood
                else:
                    self._pushed_mood_hints.pop(rid, None)
        if not isinstance(raw, Mapping):
            return None
        mood_label = str(raw.get("mood_label") or raw.get("label") or "").strip()
        mood_summary = str(raw.get("mood_summary") or raw.get("summary") or "").strip()
        mood_axes = raw.get("mood_axes") if isinstance(raw.get("mood_axes"), Mapping) else {}
        mood_key = str(raw.get("mood") or "").strip().lower()
        if not (mood_label or mood_summary or mood_axes or mood_key):
            return None
        out = {
            "synced": True,
            "source": str(raw.get("source") or "companion_live"),
            "mood": mood_key or "calm",
            "mood_label": mood_label or "平静",
            "mood_summary": mood_summary[:280],
            "mood_axes": dict(mood_axes),
            "baseline": raw.get("baseline"),
            "intensity": raw.get("intensity"),
            "updated_at": raw.get("updated_at"),
            "manual_override": bool(self._manual_mood_override),
        }
        return out

    def _serialize_live_mood_for_response(self, snap_dict: Mapping[str, Any]) -> dict[str, Any]:
        """Return clean top-level ``live_mood`` payload for atmosphere box (group-sanitized)."""
        lm = snap_dict.get("live_mood")
        if isinstance(lm, Mapping):
            return dict(lm)
        return {
            "synced": False,
            "source": "local_presence",
            "mood": str(snap_dict.get("mood") or "calm"),
            "mood_label": str(snap_dict.get("mood_label") or "平静"),
            "mood_summary": "",
            "mood_axes": {},
            "manual_override": bool(self._manual_mood_override),
        }

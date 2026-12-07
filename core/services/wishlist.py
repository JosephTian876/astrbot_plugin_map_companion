"""Shared Wishlist Pin domain: want-to-go & checked-in landmarks persisted in ``world.sqlite3``.

Mixin of :class:`core.map_service.MapCompanionService`.
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ..world_models import PlaceNode, new_id, utc_now_iso
from .base import MapServiceBase
from .role_scope import current_scope, role_scoped

logger = logging.getLogger(__name__)

WISHLIST_TAG_WANT = "wishlist:want"
WISHLIST_TAG_VISITED = "wishlist:visited"
_WISHLIST_TAGS = (WISHLIST_TAG_WANT, WISHLIST_TAG_VISITED)


class WishlistService(MapServiceBase):
    """Shared Wishlist Pin CRUD, check-off ("想去" -> "已打卡") & geo memory bridge emission."""

    @staticmethod
    def _apply_wishlist_tag(place: PlaceNode, status: str | None) -> PlaceNode:
        tags = [t for t in (place.tags or []) if t not in _WISHLIST_TAGS]
        if status == "want":
            tags.append(WISHLIST_TAG_WANT)
        elif status == "visited":
            tags.append(WISHLIST_TAG_VISITED)
        next_fog = place.fog_state
        if status == "visited" and next_fog in ("hidden", "heard"):
            next_fog = "visited"
        return replace(place, tags=tags, fog_state=next_fog)

    @role_scoped
    def list_wishlist(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        status: str | None = None,
    ) -> dict[str, Any]:
        """List shared wishlist pins for the active world/role (strictly empty in group scope)."""
        if (scope or "private").strip().lower() == "group":
            return {"items": [], "total": 0, "want_count": 0, "visited_count": 0}
        rid, world, _, _ = self.resolve_active_context(role_id=role_id, world_id=world_id)
        items = self.storage.list_wishlist_pins(world.world_id, rid, status=status)
        want_count = sum(1 for item in items if item.get("status") == "want")
        visited_count = sum(1 for item in items if item.get("status") == "visited")
        return {
            "items": items,
            "total": len(items),
            "want_count": want_count,
            "visited_count": visited_count,
            "world_id": world.world_id,
            "role_id": rid,
        }

    @role_scoped
    def manage_wishlist(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Add, check-in ("想去" -> "已打卡"), toggle, remove, or list shared wishlist pins."""
        scope = self._normalize_scope(payload)
        if scope == "group":
            return {
                "ok": False,
                "refused": True,
                "reason": "group_scope_restricted",
                "message": "共同愿望清单仅在私聊/主人模式下管理。",
                "items": [],
            }

        rid, world, _, current_place = self.resolve_active_context(
            role_id=payload.get("role_id"),
            world_id=payload.get("world_id"),
        )
        raw_action = str(payload.get("action") or "add").strip().lower()
        if raw_action in ("list", "get", "query"):
            res = self.list_wishlist(
                role_id=rid,
                world_id=world.world_id,
                scope="private",
                status=str(payload.get("status") or "").strip().lower() or None,
            )
            return {"ok": True, "action": "list", **res}

        wishlist_id = str(payload.get("wishlist_id") or "").strip()
        place_id = str(payload.get("place_id") or "").strip()
        place_name = str(payload.get("name") or payload.get("place_name") or "").strip()[:80]
        city = str(payload.get("city") or "").strip()[:60]
        region_name = str(payload.get("region_name") or payload.get("region") or "").strip()[:80]
        note = str(payload.get("note") or "").strip()[:240]
        added_by = str(payload.get("added_by") or "user").strip()[:32] or "user"

        existing = self.storage.get_wishlist_pin(wishlist_id) if wishlist_id else None
        if existing is None and (place_id or place_name):
            existing = self.storage.find_wishlist_pin(
                world.world_id,
                rid,
                place_id=place_id,
                name=place_name,
            )

        # Resolve target PlaceNode when referenced by id or name
        target_place: PlaceNode | None = None
        lookup_pid = place_id or (str(existing.get("place_id") or "") if existing else "")
        if lookup_pid:
            target_place = self.storage.get_place(world.world_id, lookup_pid)
        if target_place is None and place_name:
            target_place = self._resolve_place_by_id_or_name(
                world.world_id,
                place_name=place_name,
                fallback=None,
            )

        action = raw_action
        if action == "toggle":
            if existing is None:
                action = "add"
            elif existing.get("status") == "want":
                action = "checkin"
            else:
                action = "remove"
        elif action in ("check_in", "check_off", "complete", "visited", "done"):
            action = "checkin"
        elif action in ("delete", "del", "unpin"):
            action = "remove"
        elif action in ("pin", "want", "create"):
            action = "add"

        if action not in ("add", "checkin", "remove"):
            raise ValueError(f"不支持的愿望清单操作：{raw_action}（可选 add / checkin / remove / toggle / list）")

        if action == "remove":
            if existing is None:
                items = self.storage.list_wishlist_pins(world.world_id, rid)
                return {
                    "ok": True,
                    "action": "remove",
                    "removed": False,
                    "items": items,
                    "places": self._serialize_places_with_wishlist(world.world_id, rid, is_group=False),
                    "message": "该地点不在愿望清单中。",
                }
            deleted = self.storage.delete_wishlist_pin(existing["wishlist_id"])
            if target_place is not None:
                cleaned = self._apply_wishlist_tag(target_place, None)
                self.storage.upsert_place(cleaned)
            items = self.storage.list_wishlist_pins(world.world_id, rid)
            places_out = self._serialize_places_with_wishlist(world.world_id, rid, is_group=False)
            self._schedule_broadcast(
                "wishlist_updated",
                {"action": "remove", "wishlist_id": existing["wishlist_id"], "wishlist": items, "places": places_out},
            )
            return {
                "ok": True,
                "action": "remove",
                "removed": deleted,
                "wishlist_id": existing["wishlist_id"],
                "items": items,
                "places": places_out,
                "message": f"已将「{existing['name']}」移出共同愿望清单。",
            }

        # add or checkin
        now = utc_now_iso()
        target_status = "visited" if action == "checkin" else "want"

        # If place doesn't exist yet in places table and we have a name, materialize a subtle wishlist PlaceNode
        if target_place is None:
            resolved_name = place_name or (existing["name"] if existing else "") or current_place.name
            if not resolved_name:
                raise ValueError("请提供要加入愿望清单的地点名称或地标 ID。")
            raw_lat = payload.get("lat")
            raw_lng = payload.get("lng")
            lat_val = float(raw_lat) if raw_lat not in (None, "") else (
                float(existing["lat"]) if existing else float(current_place.lat)
            )
            lng_val = float(raw_lng) if raw_lng not in (None, "") else (
                float(existing["lng"]) if existing else float(current_place.lng)
            )
            target_place = PlaceNode(
                place_id=new_id("wish_pl"),
                world_id=world.world_id,
                name=resolved_name,
                city=city or (existing["city"] if existing else "") or current_place.city,
                region_name=region_name or (existing["region_name"] if existing else "") or current_place.region_name,
                kind="wishlist",
                indoor_or_outdoor="outdoor",
                lat=max(-85.0, min(85.0, lat_val)),
                lng=max(-180.0, min(180.0, lng_val)),
                timezone=current_place.timezone,
                fog_state="visited" if target_status == "visited" else "heard",
                summary=note or f"共同愿望清单地标 · {resolved_name}",
                tags=[WISHLIST_TAG_VISITED if target_status == "visited" else WISHLIST_TAG_WANT],
            )
            self.storage.upsert_place(target_place)
        else:
            target_place = self._apply_wishlist_tag(target_place, target_status)
            self.storage.upsert_place(target_place)

        pin_doc = {
            "wishlist_id": existing["wishlist_id"] if existing else new_id("wish"),
            "role_id": rid,
            "world_id": world.world_id,
            "place_id": target_place.place_id,
            "name": target_place.name,
            "city": city or target_place.city,
            "region_name": region_name or target_place.region_name,
            "lat": round(float(target_place.lat), 6),
            "lng": round(float(target_place.lng), 6),
            "status": target_status,
            "note": note or (existing["note"] if existing else ""),
            "added_by": existing["added_by"] if existing else added_by,
            "created_at": existing["created_at"] if existing else now,
            "visited_at": now if target_status == "visited" else "",
            "updated_at": now,
        }
        saved = self.storage.upsert_wishlist_pin(pin_doc)

        # Emit geo_event_kind="wishlist" through existing memory_companion bridge (graceful no-op if absent!)
        status_zh = "已打卡" if target_status == "visited" else "想去"
        cap_title = f"愿望清单 · {saved['name']}（{status_zh}）"
        cap_content = (
            f"在地图共同愿望清单中完成了「{saved['name']}」打卡"
            if target_status == "visited"
            else f"把「{saved['name']}」加入了我们的共同愿望清单"
        )
        if saved["note"]:
            cap_content += f"：{saved['note']}"
        geo_emit = self.emit_memory_capsule(
            role_id=rid,
            world_id=world.world_id,
            place=target_place,
            event_kind="wishlist",
            title=cap_title,
            content=cap_content,
            co_present=True,
            user_id=str(payload.get("user_id") or current_scope()[0] or "").strip()[:64],
            scope="private",
            visibility="private_pair",
            durability="durable" if target_status == "visited" else "",
            extra_meta={
                "geo_event_kind": "wishlist",
                "wishlist_id": saved["wishlist_id"],
                "wishlist_status": target_status,
                "idempotency_key": f"cap_wish_{saved['wishlist_id']}_{target_status}",
            },
        )

        items = self.storage.list_wishlist_pins(world.world_id, rid)
        places_out = self._serialize_places_with_wishlist(world.world_id, rid, is_group=False)
        self._schedule_broadcast(
            "wishlist_updated",
            {"action": action, "pin": saved, "wishlist": items, "places": places_out},
        )
        return {
            "ok": True,
            "action": action,
            "pin": saved,
            "place": next((p for p in places_out if p.get("place_id") == target_place.place_id), target_place.to_dict()),
            "items": items,
            "places": places_out,
            "geo_bridge": geo_emit,
            "message": (
                f"已为「{saved['name']}」完成愿望打卡 ✓"
                if target_status == "visited"
                else f"已将「{saved['name']}」加入共同愿望清单 ♡"
            ),
        }

    def _serialize_places_with_wishlist(
        self,
        world_id: str,
        role_id: str,
        *,
        places: list[PlaceNode] | None = None,
        wishlist_items: list[dict[str, Any]] | None = None,
        is_group: bool = False,
    ) -> list[dict[str, Any]]:
        pl_list = places if places is not None else self.storage.list_places(world_id)
        if is_group:
            out: list[dict[str, Any]] = []
            for p in pl_list:
                d = p.to_dict()
                d["tags"] = [t for t in d.get("tags", []) if t not in _WISHLIST_TAGS]
                d["wishlist_status"] = ""
                out.append(d)
            return out
        w_items = wishlist_items if wishlist_items is not None else self.storage.list_wishlist_pins(world_id, role_id)
        by_place = {str(item.get("place_id") or ""): item for item in w_items if item.get("place_id")}
        out = []
        for p in pl_list:
            d = p.to_dict()
            w = by_place.get(p.place_id)
            if w is not None:
                d["wishlist_status"] = str(w.get("status") or "want")
                d["wishlist_id"] = str(w.get("wishlist_id") or "")
                d["wishlist_note"] = str(w.get("note") or "")
            elif WISHLIST_TAG_VISITED in (p.tags or []):
                d["wishlist_status"] = "visited"
            elif WISHLIST_TAG_WANT in (p.tags or []) or p.kind == "wishlist":
                d["wishlist_status"] = "want"
            else:
                d["wishlist_status"] = ""
            out.append(d)
        return out

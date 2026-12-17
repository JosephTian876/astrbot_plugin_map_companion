"""Shared Wishlist Pin domain: want-to-go & checked-in landmarks persisted in ``world.sqlite3``.

Mixin of :class:`core.map_service.MapCompanionService`.
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ..world_editor import world_revision
from ..world_models import PlaceNode, new_id, utc_now_iso
from .base import MapServiceBase
from .role_scope import current_scope, role_scoped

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
        with self.storage.transaction():
            items = self.storage.list_wishlist_pins(world.world_id, rid, status=status)
            revision = self._wishlist_world_revision(world.world_id)
        want_count = sum(1 for item in items if item.get("status") == "want")
        visited_count = sum(1 for item in items if item.get("status") == "visited")
        return {
            "items": items,
            "total": len(items),
            "want_count": want_count,
            "visited_count": visited_count,
            "world_id": world.world_id,
            "role_id": rid,
            "world_revision": revision,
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

        rid, world, _, _ = self.resolve_active_context(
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

        with self.storage.transaction():
            active = self.storage.get_presence(rid)
            if not active or active.world_id != world.world_id:
                raise ValueError("世界已切换，请重新选择愿望。")
            action, pin, place, changed = self._change_wish(payload, raw_action, world.world_id, rid)
            items = self.storage.list_wishlist_pins(world.world_id, rid)
            pin = next((item for item in items if item["wishlist_id"] == pin.get("wishlist_id")), pin)
            places = self._serialize_places_with_wishlist(world.world_id, rid, wishlist_items=items)
            revision = self._wishlist_world_revision(world.world_id)
        # External effects follow a successful commit only. A retry must not write two memories.
        result = {"ok": True, "action": action, "items": items, "places": places, "changed": changed,
                  "role_id": rid, "world_id": world.world_id, "world_revision": revision}
        if action == "remove":
            result.update(
                removed=changed, wishlist_id=pin.get("wishlist_id", ""),
                message="已移出共同愿望清单。" if changed else "该地点不在愿望清单中。",
            )
        else:
            status_zh = "已打卡" if pin["status"] == "visited" else "想去"
            if place is None:
                receipt = {"ok": False, "reason": "location_pending"}
                message = f"已保存愿望「{pin['name']}」，待选地点。"
            elif not changed:
                receipt = {"ok": True, "deduplicated": True}
                message = f"「{pin['name']}」已在清单中。"
            else:
                message = f"「{pin['name']}」已标记为{status_zh}。"
                receipt = self.emit_memory_capsule(
                    role_id=rid, world_id=world.world_id, place=place, event_kind="wishlist",
                    title=f"愿望清单 · {pin['name']}（{status_zh}）", content=message,
                    co_present=True, user_id=current_scope()[0], scope="private",
                    visibility="private_pair", durability="durable" if pin["status"] == "visited" else "",
                    extra_meta={
                        "geo_event_kind": "wishlist", "wishlist_id": pin["wishlist_id"],
                        "wishlist_status": pin["status"],
                        "idempotency_key": f"cap_wish_{pin['wishlist_id']}_{pin['status']}",
                    },
                )
            result.update(
                pin=pin, place=next((p for p in places if p.get("place_id") == pin["place_id"]), None),
                message=message, geo_bridge=receipt,
            )
        if changed:
            self._schedule_broadcast("wishlist_updated", {
                "action": action, "world_id": world.world_id, "role_id": rid,
                "world_revision": revision, "sync_required": True,
            })
        return result

    def _wishlist_world_revision(self, world_id: str) -> str:
        return world_revision(
            self.storage.get_world(world_id), self.storage.list_places(world_id), self.storage.list_edges(world_id),
        )

    def _change_wish(
        self, payload: Mapping[str, Any], action: str, world_id: str, role_id: str,
    ) -> tuple[str, dict[str, Any], PlaceNode | None, bool]:
        wid = str(payload.get("wishlist_id") or "").strip()
        pid = str(payload.get("place_id") or "").strip()
        name = str(payload.get("name") or payload.get("place_name") or "").strip()[:80]
        city = str(payload.get("city") or "").strip()[:60]
        region = str(payload.get("region_name") or payload.get("region") or "").strip()[:80]
        existing = self.storage.get_wishlist_pin(wid) if wid else None
        if wid and (not existing or existing["role_id"] != role_id or existing["world_id"] != world_id):
            raise ValueError("愿望已变更，请刷新后重新选择。")
        if not wid and pid:
            existing = self.storage.find_wishlist_pin(world_id, role_id, place_id=pid)
        if not wid and not pid and name:
            matches = [
                item for item in self.storage.list_wishlist_pins(world_id, role_id)
                if item["name"].casefold() == name.casefold() and (not city or item["city"] == city)
            ]
            if len(matches) > 1:
                raise ValueError("有多个同名地点，请按愿望编号选择。")
            existing = matches[0] if matches else None
        if existing:
            if pid and existing["place_id"] and existing["place_id"] != pid:
                raise ValueError("所选愿望和地点不匹配。")
            pid = pid or existing["place_id"]
            name = name or existing["name"]
            city = city or existing["city"]
            region = region or existing["region_name"]
        if action == "toggle":
            action = "add" if not existing else ("checkin" if existing["status"] == "want" else "remove")
        elif action in ("check_in", "check_off", "complete", "visited", "done"):
            action = "checkin"
        elif action in ("delete", "del", "unpin"):
            action = "remove"
        elif action in ("pin", "want", "create"):
            action = "add"
        if action not in ("add", "checkin", "remove"):
            raise ValueError("不支持的愿望清单操作。")

        place = self.storage.get_place(world_id, pid) if pid else None
        if pid and not place:
            raise ValueError("所选地标已变更，请重新选择。")
        if action == "remove":
            if not existing:
                return action, {}, None, False
            self.storage.delete_wishlist_pin(existing["wishlist_id"])
            if place:
                self.storage.upsert_place(self._apply_wishlist_tag(place, None))
            return action, existing, place, True

        lat, lng = payload.get("lat"), payload.get("lng")
        has_coords = lat not in (None, "")
        if has_coords != (lng not in (None, "")):
            raise ValueError("请同时提供纬度和经度，或留空待选。")
        if not place and not name:
            raise ValueError("请提供愿望名称或地标编号。")
        if not place and has_coords:
            lat, lng = float(lat), float(lng)
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise ValueError("愿望坐标超出有效范围。")
            place = PlaceNode(
                place_id=new_id("wish_pl"), world_id=world_id, name=name, city=city, region_name=region,
                kind="wishlist", indoor_or_outdoor="outdoor", lat=lat, lng=lng, summary="",
            )
        if not place and action == "checkin":
            raise ValueError("请先选定愿望对应的地点。")
        # A retried add may arrive after another device confirmed the visit.
        if action == "add" and existing and existing["status"] == "visited":
            return action, existing, place, False
        status = "visited" if action == "checkin" else "want"
        note = str(payload.get("note") or "").strip()[:240] if "note" in payload else (existing or {}).get("note", "")
        if existing and existing["status"] == status and existing["note"] == note and (
            existing["place_id"] == (place.place_id if place else "")
        ):
            return action, existing, place, False
        if place:
            place = self._apply_wishlist_tag(place, status)
            self.storage.upsert_place(place)

        now = utc_now_iso()
        saved = self.storage.upsert_wishlist_pin({
            "wishlist_id": existing["wishlist_id"] if existing else new_id("wish"),
            "role_id": role_id, "world_id": world_id, "place_id": place.place_id if place else "",
            "name": place.name if place else name, "city": place.city if place else city,
            "region_name": place.region_name if place else region,
            "lat": place.lat if place else None, "lng": place.lng if place else None,
            "status": status, "note": note,
            "added_by": existing["added_by"] if existing else str(payload.get("added_by") or "user")[:32],
            "created_at": existing["created_at"] if existing else now,
            "visited_at": ((existing or {}).get("visited_at") or now) if status == "visited" else "",
            "updated_at": now,
        })
        if not place:
            saved.update(lat=None, lng=None, location_pending=True)
        return action, saved, place, True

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
                if p.kind == "wishlist":
                    continue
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
            elif WISHLIST_TAG_WANT in (p.tags or []):
                d["wishlist_status"] = "want"
            else:
                d["wishlist_status"] = ""
            out.append(d)
        return out

"""Local media attribution. File names alone never authorize a read."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .map_service import MapCompanionService


@dataclass(frozen=True)
class MediaTarget:
    owner: str
    role_id: str
    world_id: str

    @classmethod
    def resolve(
        cls, service: MapCompanionService, role_id: str = "", world_id: str = ""
    ) -> MediaTarget:
        rid = service.resolve_canonical_role_id(role_id)
        owner = service.private_owner(rid)
        if not owner:
            raise ValueError("当前窗口身份不可用。")
        if world_id:
            world = service.storage.get_world(world_id)
            if not world or world.role_id != rid:
                raise ValueError("当前世界不可用。")
        else:
            presence = service.storage.get_presence(rid)
            if not presence:
                raise ValueError("当前角色尚未选择世界。")
            world_id = presence.world_id
        return cls(owner, rid, world_id)

    def link(self, path: str, etag: str) -> str:
        return (
            path
            + "?"
            + urlencode({"v": etag, "role_id": self.role_id, "world_id": self.world_id})
        )

    def matches(self, source: Any) -> bool:
        return (
            self.role_id == source["role_id"]
            and self.world_id == source["world_id"]
            and self.owner == source["owner_key"]
        )

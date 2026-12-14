"""A public world should be portable without carrying any live user state."""

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from core.map_service import MapCompanionService
from core.world_sharing import public_template
from core.worldpack import TEMPLATE_DISPLAY_ORDER, WorldPackManager


def test_public_worldpack_excludes_private_fields_and_keeps_room_links(
    tmp_path: Path,
) -> None:
    manager = WorldPackManager(Path(__file__).parents[1] / "assets" / "presets")
    private = "PRIVATE_SENTINEL"
    for template in TEMPLATE_DISPLAY_ORDER:
        bundle = manager.load_preset(
            template, override_role_id=private, override_role_name=private
        )
        bundle.world.description = bundle.world.name = private
        bundle.world.world_canon["notes"] = private
        bundle.world.vector_map.update(
            backdrop_cache_key=private, custom_backdrop_url=private
        )
        bundle.initial_presence["activity"] = private
        for place in bundle.places:
            place.name = place.summary = private
            place.lat = 78.123456
        for space in bundle.indoor_spaces:
            space.name = private
            for room in space.rooms:
                room.name = room.ambient_text = private
                room.lighting["window_view"] = private
                for item in room.furniture:
                    item.update(photo_ref=private, label=private, glb_url=private)
        doc, assets = public_template(bundle, art_dir=tmp_path)
        assert not assets
        raw = manager.archive_payload(doc, assets)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            assert set(archive.namelist()) == {"manifest.json", "worldpack.json"}
            for name in archive.namelist():
                data = archive.read(name)
                assert private.encode() not in data and b"78.123456" not in data
            assert json.loads(archive.read("worldpack.json")) == doc
        restored = manager.import_worldpack_bytes(raw)
        assert len(restored.places) == len(bundle.places)
        assert len(restored.indoor_spaces) == len(bundle.indoor_spaces)
        for space in restored.indoor_spaces:
            room_ids = {room.room_id for room in space.rooms}
            assert all(
                door["to_room_id"] in room_ids
                for room in space.rooms
                for door in room.doorways
                if "to_room_id" in door
            )


@pytest.mark.asyncio
async def test_import_is_an_idempotent_copy_and_rolls_back_failed_install(
    tmp_path: Path,
) -> None:
    service = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
    try:
        storage = service.storage
        role = service._primary_role_id()
        before = storage.get_presence(role)
        doc = service.export_world_json()["worldpack"]
        doc["world"]["world_id"] = before.world_id
        payload = {"worldpack": doc, "request_id": "same-request"}
        preview = await service.import_world_json({**payload, "preview": True})
        assert preview["mode"] == "copy" and len(storage.list_worlds()) == 1
        payload["preview_hash"] = preview["preview_hash"]
        with patch.object(
            storage, "upsert_presence", side_effect=OSError("forced interruption")
        ):
            with pytest.raises(OSError):
                await service.import_world_json(payload)
        assert len(storage.list_worlds()) == 1
        assert storage.get_presence(role) == before
        assert not storage.list_world_snapshots(role)
        assert not list((tmp_path / "worlds").glob("*.json"))
        result = await service.import_world_json(payload)
        retry = await service.import_world_json(payload)
        assert retry["deduplicated"] and retry["world"] == result["world"]
        assert result["world"]["world_id"] != before.world_id
        assert len(storage.list_worlds()) == 2
        assert len(storage.list_world_snapshots(role)) == 1
    finally:
        service.close()

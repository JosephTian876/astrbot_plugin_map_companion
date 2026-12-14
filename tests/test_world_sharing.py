"""A public world should be portable without carrying any live user state."""

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from core.map_service import MapCompanionService
from core.private_backup import create_backup, restore_backup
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


def test_private_backup_round_trip_and_corruption_leave_original_untouched(
    tmp_path: Path,
) -> None:
    root = tmp_path / "source"
    service = MapCompanionService(data_dir=root, offline_weather_only=True)
    service.storage.save_setting("private_fixture", "only in personal backup")
    service.close()
    (root / ".standalone_auth_token").write_text("test-session")
    original = root / "scene_art" / "test.png"
    original.parent.mkdir(exist_ok=True)
    original.write_bytes(b"original")
    archive = tmp_path / "personal.zip"
    count = create_backup(root, archive)
    restored = tmp_path / "new"
    assert restore_backup(archive, restored) == count
    assert not (restored / ".standalone_auth_token").exists()
    assert (restored / "scene_art" / "test.png").read_bytes() == b"original"
    reopened = MapCompanionService(data_dir=restored, offline_weather_only=True)
    try:
        assert (
            reopened.storage.get_setting("private_fixture") == "only in personal backup"
        )
    finally:
        reopened.close()
    with pytest.raises(ValueError):
        restore_backup(archive, root)
    damaged = tmp_path / "damaged.zip"
    with zipfile.ZipFile(archive) as src, zipfile.ZipFile(damaged, "w") as out:
        for name in src.namelist():
            out.writestr(
                name, b"tampered" if name.endswith("test.png") else src.read(name)
            )
    with pytest.raises(ValueError, match="校验失败"):
        restore_backup(damaged, tmp_path / "failed")
    assert not (tmp_path / "failed").exists()
    assert original.read_bytes() == b"original"

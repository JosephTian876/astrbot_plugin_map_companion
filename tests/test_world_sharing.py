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
        payload = {"worldpack": doc, "request_id": "same-request", "expected_world_id": before.world_id}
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
        with pytest.raises(ValueError, match="切换"):
            await service.import_world_json({**payload, "request_id": "different"})
        with pytest.raises(ValueError):
            await service.import_world_json({**payload, "preview": "false"})
        assert result["world"]["world_id"] != before.world_id
        assert len(storage.list_worlds()) == 2
        assert len(storage.list_world_snapshots(role)) == 1
    finally:
        service.close()


@pytest.mark.asyncio
async def test_reviewed_save_copy_and_blueprint_use_the_selected_source_and_preserve_presence(tmp_path: Path) -> None:
    from dataclasses import replace
    from aiohttp.test_utils import TestClient, TestServer
    from bridges.web_server import MapWebServer
    from core.cocreate_themes import encode_mcbp2_blueprint

    svc = MapCompanionService(data_dir=tmp_path, offline_weather_only=True, config={"enable_online_routing": False})
    try:
        store = svc.storage
        rid, world, presence, place = svc.resolve_active_context()
        source = svc.create_world_snapshot({"name": "before rename"})
        store.upsert_place(replace(place, name="after rename"))
        original = {"role_id": rid, "world_id": world.world_id}
        saved = {**original, "mode": "copy", "snapshot_id": source["snapshot_id"], "preview": True,
                 "expected_world_id": world.world_id}
        server = MapWebServer(svc, port=0)
        async with TestClient(TestServer(server.app)) as client:
            boot = (await (await client.get("/api/bootstrap")).json())["data"]
            assert boot["transfer_version"] == 1
            route = "/api/world/snapshots/restore"
            before = store.write_revision
            result = await client.post(route, json=saved)
            assert result.status == 200, await result.text()
            preview = (await result.json())["data"]
            assert preview["preview"] and store.write_revision == before
            confirmed = {**saved, "preview": False, "preview_hash": preview["preview_hash"], "request_id": "copy_save"}
            assert (await client.post(route, json={**confirmed, "profile_name": "different"})).status == 400
            assert (await client.post(route, json={**confirmed, "role_id": "other"})).status == 400
            copied = (await (await client.post(route, json=confirmed)).json())["data"]
            assert copied["profile_world"]["world_id"] != world.world_id
            assert store.get_place(copied["world_id"], place.place_id).name == place.name
            assert store.get_place(world.world_id, place.place_id).name == "after rename"
            assert store.get_presence(rid) == presence
            assert (await (await client.post(route, json=confirmed)).json())["data"]["deduplicated"]
            assert len(store.list_worlds(rid)) == 2
            with pytest.raises(ValueError):
                await svc.apply_world_template({
                    **original, "world_id": copied["world_id"], "template_id": "campus_town",
                    "mode": "indoor_only", "target_place_id": place.place_id,
                })
            with pytest.raises(ValueError):
                await svc.apply_world_template({
                    **original, "template_id": "campus_town", "mode": "indoor_only", "base_rev": 0,
                    "target_space_id": "", "target_place_id": place.place_id,
                })
            with pytest.raises(ValueError):
                await svc.restore_world_snapshot(source["snapshot_id"], payload={"expected_world_id": copied["world_id"]})
            assert store.get_presence(rid) == presence
            assert store.get_place(world.world_id, place.place_id).name == "after rename"
            route = "/api/cocreate/blueprint/import"
            code = encode_mcbp2_blueprint({"sticky_notes": [{"text": "reviewed note"}]})
            bp = {**original, "blueprint": code, "base_rev": 1}
            before = store.write_revision
            draft = (await (await client.post(route, json=bp)).json())["data"]
            assert draft["mode"] == "copy" and draft["preview"] and store.write_revision == before
            confirm = {**bp, "preview_hash": draft["preview_hash"], "preview": False, "request_id": "new"}
            assert (await client.post(route, json={**confirm, "mode": "replace"})).status == 400
            with patch.object(svc.cocreate, "commit_reviewed_blueprint", side_effect=ValueError("interrupted")):
                assert (await client.post(route, json=confirm)).status == 400
            assert len(store.list_worlds(rid)) == 2
            result = await client.post(route, json=confirm)
            assert result.status == 200, await result.text()
            fresh = (await result.json())["data"]
            assert fresh["state"] == draft["state"] and fresh["world_id"] != world.world_id
            assert not svc.cocreate.get_state(world.world_id)["state"]["sticky_notes"]
            assert svc.cocreate.get_state(fresh["world_id"])["state"]["sticky_notes"] == draft["state"]["sticky_notes"]
            bp["mode"] = "replace"
            draft = (await (await client.post(route, json=bp)).json())["data"]
            overwrite = {**bp, "preview_hash": draft["preview_hash"], "preview": False, "request_id": "replace"}
            assert (await client.post(route, json=overwrite)).status == 200
            assert (await client.post(route, json={**overwrite, "request_id": "stale"})).status == 400
            assert svc.cocreate.get_state(world.world_id)["rev"] == 2
            assert store.get_presence(rid) == presence
    finally:
        svc.close()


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

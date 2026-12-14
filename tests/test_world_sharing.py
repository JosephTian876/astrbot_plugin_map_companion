"""A public world should be portable without carrying any live user state."""

import io
import json
import zipfile
from pathlib import Path

from core.world_sharing import public_template
from core.worldpack import TEMPLATE_DISPLAY_ORDER, WorldPackManager


def test_public_worldpack_excludes_private_fields_and_keeps_room_links(tmp_path: Path) -> None:
    manager = WorldPackManager(Path(__file__).parents[1] / "assets" / "presets")
    private = "PRIVATE_SENTINEL"
    for template in TEMPLATE_DISPLAY_ORDER:
        bundle = manager.load_preset(template, override_role_id=private, override_role_name=private)
        bundle.world.description = bundle.world.name = private
        bundle.world.world_canon["notes"] = private
        bundle.world.vector_map.update(backdrop_cache_key=private, custom_backdrop_url=private)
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
            assert all(door["to_room_id"] in room_ids for room in space.rooms
                       for door in room.doorways if "to_room_id" in door)

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

import pytest
from PIL import Image

from bridges.avatar_bridge import CharacterAvatarBridge
from core.map_service import MapCompanionService
from transport.handlers_media import h_avatar_character, h_avatar_data, h_avatar_info
from transport.http_core import NeutralRequest, RouterContext


def picture(color="red", fmt="PNG"):
    out = io.BytesIO()
    Image.new("RGB", (16, 16), color).save(out, format=fmt)
    return out.getvalue()


@pytest.fixture
def service(tmp_path):
    svc = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
    try:
        yield svc
    finally:
        svc.close()


def request(transport="standalone", **query):
    return NeutralRequest(transport=transport, query=query)


@pytest.mark.asyncio
async def test_avatar_read_never_creates_world_or_advances_trip(service):
    bridge = CharacterAvatarBridge(service)
    before = service.storage.list_worlds(), service.storage.list_presences(), service._role_aliases()
    with patch.object(service, "resolve_active_context", wraps=service.resolve_active_context) as active:
        for role in ("companion", "role-0123456789abcdef", "未知角色"):
            assert not bridge.get_avatar_info(role_id=role)["has_image"]
            assert bridge.get_avatar_bytes(role_id=role) is None
        active.assert_not_called()
    assert before == (service.storage.list_worlds(), service.storage.list_presences(), service._role_aliases())


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["standalone", "dashboard"])
async def test_role_and_version_pinned_on_all_avatar_reads(service, transport):
    bridge = CharacterAvatarBridge(service)
    ctx = RouterContext(SimpleNamespace(service=service, avatar_bridge=bridge))
    rid = "角色 & 2"
    service.resolve_active_context(role_id=rid)
    first = bridge.save_uploaded_avatar(role_id=rid, raw_bytes=picture())["avatar"]
    query = dict(parse_qsl(urlsplit(first["image_url"]).query))
    assert query["role_id"] == rid and query["v"] == first["etag"]
    for handler in (h_avatar_character, h_avatar_info, h_avatar_data):
        res = await handler(ctx, request(transport, **query))
        assert res.status == 200 and res.headers["Cache-Control"] == "private, no-store"
        assert (await handler(ctx, request(transport, **query, scope="group"))).status == 403
        if handler != h_avatar_character:
            assert res.body["data"]["role_id"] == rid
            assert res.body["data"]["etag"] == query["v"]
    bridge.save_uploaded_avatar(role_id=rid, raw_bytes=picture("blue"))
    for handler in (h_avatar_character, h_avatar_info, h_avatar_data):
        res = await handler(ctx, request(transport, **query))
        assert res.status == 409 and res.strict_status
        assert "data" not in res.body

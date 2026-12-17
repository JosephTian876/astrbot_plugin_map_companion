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
    before = (
        service.storage.list_worlds(),
        service.storage.list_presences(),
        service._role_aliases(),
    )
    with patch.object(
        service, "resolve_active_context", wraps=service.resolve_active_context
    ) as active:
        for role in ("companion", "role-0123456789abcdef", "未知角色"):
            assert not bridge.get_avatar_info(role_id=role)["has_image"]
            assert bridge.get_avatar_bytes(role_id=role) is None
        active.assert_not_called()
    assert before == (
        service.storage.list_worlds(),
        service.storage.list_presences(),
        service._role_aliases(),
    )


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
        assert (
            await handler(ctx, request(transport, **query, scope="group"))
        ).status == 403
        if handler != h_avatar_character:
            assert res.body["data"]["role_id"] == rid
            assert res.body["data"]["etag"] == query["v"]
    bridge.save_uploaded_avatar(role_id=rid, raw_bytes=picture("blue"))
    for handler in (h_avatar_character, h_avatar_info, h_avatar_data):
        res = await handler(ctx, request(transport, **query))
        assert res.status == 409 and res.strict_status
        assert "data" not in res.body


@pytest.mark.parametrize("target", ["brand", "character", "user"])
def test_invalid_image_cannot_replace_valid_display_or_emit_success(service, target):
    from bridges.avatar_bridge import UserAvatarBridge
    from bridges.brand_icon_bridge import BrandIconBridge

    brand, character, user = (
        BrandIconBridge(service),
        CharacterAvatarBridge(service),
        UserAvatarBridge(service),
    )
    save, read = {
        "brand": (brand.save_uploaded_icon, brand.get_icon_info),
        "character": (character.save_uploaded_avatar, character.get_avatar_info),
        "user": (user.save_uploaded_user_avatar, user.get_user_avatar_info),
    }[target]
    assert save(raw_bytes=picture())["ok"]
    before = read()["etag"]
    assert before
    with patch.object(service, "publish_sse_event") as publish:
        with pytest.raises(ValueError):
            save(raw_bytes=picture("blue")[:25])
        with patch("bridges.avatar_store.Image", None), pytest.raises(ValueError):
            save(raw_bytes=picture("blue"))
        with (
            patch.object(service.storage, "save_setting", side_effect=OSError("full")),
            pytest.raises(OSError),
        ):
            save(raw_bytes=picture("blue", "JPEG"))
        publish.assert_not_called()
    assert read()["etag"] == before


def test_brand_reset_is_committed_even_if_old_file_is_locked(service):
    from bridges.brand_icon_bridge import BrandIconBridge

    brand = BrandIconBridge(service)
    brand.save_uploaded_icon(raw_bytes=picture())
    with (
        patch.object(service.storage, "save_setting", side_effect=OSError("full")),
        pytest.raises(OSError),
    ):
        brand.reset_to_default()
    assert brand.get_icon_info()["custom"]
    with patch("pathlib.Path.unlink", side_effect=PermissionError("locked")):
        reset = brand.reset_to_default()
    assert (
        reset["ok"] and reset["cleanup_pending"] and not reset["brand_icon"]["custom"]
    )
    assert not BrandIconBridge(service).get_icon_info()["custom"]


def test_render_strips_metadata_and_limits_pixels(service):
    from PIL import PngImagePlugin
    from bridges.brand_icon_bridge import BrandIconBridge

    meta = PngImagePlugin.PngInfo()
    meta.add_text("Comment", "private marker")
    output = io.BytesIO()
    Image.new("RGB", (610, 180), "green").save(output, format="PNG", pnginfo=meta)
    brand = BrandIconBridge(service)
    brand.save_uploaded_icon(raw_bytes=output.getvalue())
    data = brand.get_icon_bytes()[0]
    assert b"private marker" not in data
    with Image.open(io.BytesIO(data)) as shown:
        assert max(shown.size) == 256
    with patch("bridges.avatar_store._MAX_PIXELS", 20), pytest.raises(ValueError):
        brand.save_uploaded_icon(raw_bytes=picture())


@pytest.mark.asyncio
async def test_role_sync_requires_matching_public_identity_and_live_account(service):
    from avatar_host_fixture import AvatarHost

    host = AvatarHost(picture())
    bridge = CharacterAvatarBridge(service, host_api_fn=lambda: host.window)
    assert (await bridge.sync_from_companion())["synced"]
    first = bridge.get_avatar_info()
    assert (
        first["has_image"]
        and first["role_id"] == "companion"
        and first["source_version"]
    )
    host.account = "two"
    assert bridge.get_avatar_bytes() is None
    host.image = None
    assert not (await bridge.sync_from_companion())["ok"]
    host.account = "one"
    assert bridge.get_avatar_info()["etag"] == first["etag"]
    host.wrong_role, host.image = True, picture("blue")
    assert not (await bridge.sync_from_companion())["synced"]
    assert bridge.get_avatar_info()["etag"] == first["etag"]
    host.wrong_role, host.removed = False, True
    assert (await bridge.sync_from_companion())["removed"]
    assert bridge.get_avatar_bytes() is None


@pytest.mark.asyncio
async def test_late_or_revoked_sync_never_overwrites_choice_or_notifies(service):
    import asyncio
    from avatar_host_fixture import AvatarHost

    host = AvatarHost(picture())
    bridge = CharacterAvatarBridge(service, host_api_fn=lambda: host.window)
    started, finish = asyncio.Event(), asyncio.Event()

    async def wait():
        started.set()
        await finish.wait()

    host.on_read = wait
    before = bridge.save_uploaded_avatar(raw_bytes=picture("blue"))["avatar"]
    with patch.object(service, "publish_sse_event") as notify:
        reading = asyncio.create_task(
            bridge.sync_from_companion(switch_to_auto_sync=True)
        )
        await asyncio.wait_for(started.wait(), timeout=2)
        host.allowed = False
        finish.set()
        assert not (await reading)["ok"]
        assert not (await bridge.sync_from_companion(switch_to_auto_sync=True))["ok"]
        notify.assert_not_called()
    after = bridge.get_avatar_info()
    assert after["mode"] == "custom" and after["etag"] == before["etag"]


@pytest.mark.asyncio
async def test_user_source_never_reuses_other_owner_or_old_url_on_outage(service):
    from bridges.avatar_bridge import UserAvatarBridge

    snapshot = {
        "user_id": "first",
        "user_avatar_url": "https://pic.example/one?private=one",
    }

    async def fetch(*args, **kwargs):
        if snapshot.get("offline"):
            raise OSError("no connection")
        return 200, picture(), "image/png"

    bridge = UserAvatarBridge(
        service, companion_snapshot_fn=lambda: snapshot, http_fetcher=fetch
    )
    first = await bridge.get_user_avatar_info_async()
    assert first["refresh_status"] == "updated" and first["data_url"]
    snapshot["offline"] = True
    same = await bridge.get_user_avatar_info_async(force_refresh=True)
    assert same["refresh_status"] == "stale" and same["data_url"] == first["data_url"]
    assert "private=one" not in str(service.storage.load_all_settings())
    assert "private=one" not in str(first)
    snapshot["user_id"] = "second"
    assert not bridge.get_user_avatar_info(include_data_url=True)["data_url"]
    assert await bridge.ensure_user_avatar_bytes() is None
    snapshot["user_id"], snapshot["user_avatar_url"] = (
        "first",
        "https://pic.example/two",
    )
    other = await bridge.get_user_avatar_info_async()
    assert other["refresh_status"] == "failed" and not other["data_url"]
    assert first["source_version"] != other["source_version"]
    assert not await bridge.ensure_user_avatar_bytes(
        expected_source=first["source_version"]
    )
    snapshot.clear()
    assert not (await bridge.get_user_avatar_info_async())["has_image"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["initials", "unbind", "owner", "source"])
async def test_late_user_download_cannot_publish_after_identity_or_mode_change(
    service, change
):
    import asyncio
    from bridges.avatar_bridge import UserAvatarBridge

    snapshot = {"user_id": "first", "user_avatar_url": "https://pic.example/one"}
    started, finish = asyncio.Event(), asyncio.Event()

    async def fetch(*args, **kwargs):
        started.set()
        await finish.wait()
        return 200, picture(), "image/png"

    bridge = UserAvatarBridge(
        service, companion_snapshot_fn=lambda: snapshot, http_fetcher=fetch
    )
    task = asyncio.create_task(bridge.get_user_avatar_info_async())
    await asyncio.wait_for(started.wait(), 2)
    if change == "initials":
        service.config["user_avatar_mode"] = "initials"
    elif change == "unbind":
        snapshot.clear()
    elif change == "owner":
        snapshot["user_id"] = "second"
    else:
        snapshot["user_avatar_url"] = "https://pic.example/two"
    finish.set()
    info = await task
    assert info["refresh_status"] == "unavailable" and not info["data_url"]
    assert not list(bridge.avatars_dir.glob("user-cache-*"))
    assert not service.storage.list_settings_by_prefix("display_image:user-cache-")


@pytest.mark.asyncio
async def test_concurrent_explicit_refresh_joins_one_fetch_across_adapters(service):
    import asyncio
    from bridges.avatar_bridge import UserAvatarBridge
    from transport.handlers_media import h_avatar_user_data, h_avatar_user

    calls = 0

    async def fetch(*args, **kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.08)
        return 200, picture(), "image/png"

    snapshot = {"user_id": "first", "user_avatar_url": "https://pic.example/one"}
    bridge = UserAvatarBridge(
        service, companion_snapshot_fn=lambda: snapshot, http_fetcher=fetch
    )
    ctx = RouterContext(SimpleNamespace(service=service, user_avatar_bridge=bridge))
    assert (await bridge.get_user_avatar_info_async())["refresh_status"] == "updated"
    a, b = await asyncio.gather(
        h_avatar_user_data(ctx, request("dashboard", refresh="1")),
        h_avatar_user(ctx, request("standalone", data="1", refresh="1")),
    )
    assert calls == 2
    for response in (a, b):
        assert response.body["data"]["refresh_status"] == "unchanged"
        assert response.headers["Cache-Control"] == "private, no-store"
    assert a.body["data"] == b.body["data"]
    info = a.body["data"]
    query = dict(parse_qsl(urlsplit(info["image_url"]).query))
    assert (await h_avatar_user(ctx, request(**query))).status == 200
    assert (
        await h_avatar_user(ctx, request(**{**query, "v": "obsolete"}))
    ).status == 409
    snapshot.clear()
    assert (await h_avatar_user(ctx, request(**query))).status == 404


@pytest.mark.parametrize("kind", ["character", "user"])
def test_old_window_cannot_install_upload_or_read_new_window(service, kind):
    from bridges.avatar_bridge import UserAvatarBridge

    if kind == "character":
        bridge = CharacterAvatarBridge(service)
        upload = bridge.save_uploaded_avatar
        read = bridge.get_avatar_info
    else:
        bridge = UserAvatarBridge(service)
        upload = bridge.save_uploaded_user_avatar
        read = bridge.get_user_avatar_info
    with patch.object(service, "client_scope", return_value="new"):
        with pytest.raises(ValueError):
            upload(raw_bytes=picture(), client_scope="old")
        with pytest.raises(ValueError):
            upload(raw_bytes=picture(), world_id="gone", client_scope="new")
        assert not read()["has_image"]
        assert upload(raw_bytes=picture(), client_scope="new")["ok"]
        assert read()["has_image"]


@pytest.mark.asyncio
async def test_stale_window_reads_fail_before_accessing_images(service):
    from transport.handlers_media import h_avatar_user_data
    from bridges.avatar_bridge import UserAvatarBridge

    ctx = RouterContext(
        SimpleNamespace(
            service=service,
            avatar_bridge=CharacterAvatarBridge(service),
            user_avatar_bridge=UserAvatarBridge(service),
        )
    )
    for handler in (
        h_avatar_character,
        h_avatar_info,
        h_avatar_data,
        h_avatar_user_data,
    ):
        for query in ({"world_id": "deleted"}, {"client_scope": "expired"}):
            response = await handler(ctx, request(**query))
            assert response.status == 409 and response.strict_status
            assert response.headers["Cache-Control"] == "private, no-store"


@pytest.mark.asyncio
async def test_brand_target_guard_and_empty_reset_compatibility(service):
    from bridges.brand_icon_bridge import BrandIconBridge
    from transport.handlers_media import h_brand_icon_reset

    bridge = BrandIconBridge(service)
    ctx = RouterContext(SimpleNamespace(service=service, brand_icon_bridge=bridge))
    saved = bridge.save_uploaded_icon(raw_bytes=picture())["brand_icon"]

    async def stale():
        return {"role_id": "companion", "client_scope": "previous"}

    result = await h_brand_icon_reset(
        ctx, NeutralRequest(transport="dashboard", method="POST", json_loader=stale)
    )
    assert result.status == 400 and bridge.get_icon_info()["etag"] == saved["etag"]
    result = await h_brand_icon_reset(
        ctx, NeutralRequest(transport="standalone", method="POST")
    )
    assert result.body["data"]["ok"] and not bridge.get_icon_info()["custom"]


def test_saved_image_and_mode_survive_restart_after_failed_replacement(tmp_path):
    svc = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
    try:
        bridge = CharacterAvatarBridge(svc)
        old = bridge.save_uploaded_avatar(raw_bytes=picture("blue"))["avatar"]
        save = svc.storage.save_setting

        def fail(key, value):
            if key == "character_avatar_mode":
                raise OSError("settings unavailable")
            save(key, value)

        with (
            patch.object(svc.storage, "save_setting", side_effect=fail),
            pytest.raises(OSError),
        ):
            bridge.save_uploaded_avatar(raw_bytes=picture("red", "JPEG"))
    finally:
        svc.close()
    restart = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
    try:
        info = CharacterAvatarBridge(restart).get_avatar_info()
        assert info["etag"] == old["etag"] and info["mode"] == "custom"
        assert len(list((tmp_path / "avatars").iterdir())) == 1
    finally:
        restart.close()


def test_reopen_retries_only_recorded_retired_images(tmp_path):
    from bridges.brand_icon_bridge import BrandIconBridge

    svc = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
    try:
        brand = BrandIconBridge(svc)
        brand.save_uploaded_icon(raw_bytes=picture("blue"))
        old = brand.store.root / brand.store.meta("brand_icon")["file"]
        unknown = old.with_name("brand_icon-" + "0" * 32 + ".png")
        unknown.write_bytes(old.read_bytes())
        with patch("pathlib.Path.unlink", side_effect=PermissionError("locked")):
            result = brand.save_uploaded_icon(raw_bytes=picture("red"))
            assert result["cleanup_pending"]
        assert old.exists()
    finally:
        svc.close()
    svc = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
    try:
        restored = BrandIconBridge(svc)
        assert restored.get_icon_info()["etag"] == result["brand_icon"]["etag"]
        assert not old.exists()
        assert unknown.exists()
        assert not svc.storage.list_settings_by_prefix("display_cleanup:")
    finally:
        svc.close()


def test_retired_pointer_is_not_permission_to_delete_a_replacement(service):
    from bridges.brand_icon_bridge import BrandIconBridge

    brand = BrandIconBridge(service)
    brand.save_uploaded_icon(raw_bytes=picture())
    old = brand.store.root / brand.store.meta("brand_icon")["file"]
    replacement = picture("blue")
    old.write_bytes(replacement)
    assert brand.reset_to_default()["cleanup_pending"]
    BrandIconBridge(service)
    assert old.read_bytes() == replacement


def test_recovery_does_not_remove_shared_image(service):
    from bridges.brand_icon_bridge import BrandIconBridge

    brand = BrandIconBridge(service)
    brand.save_uploaded_icon(raw_bytes=picture())
    meta = brand.store.meta("brand_icon")
    old = brand.store.root / meta["file"]
    service.storage.save_setting("display_image:other", meta)
    assert brand.reset_to_default()["cleanup_pending"]
    BrandIconBridge(service)
    assert old.exists()
    service.storage.delete_setting("display_image:other")
    BrandIconBridge(service)
    assert not old.exists()


def test_failed_journal_reservation_does_not_leave_empty_image(service):
    from bridges.brand_icon_bridge import BrandIconBridge

    brand = BrandIconBridge(service)
    with (
        patch.object(service.storage, "save_setting", side_effect=OSError("full")),
        pytest.raises(OSError),
    ):
        brand.save_uploaded_icon(raw_bytes=picture())
    assert not list(brand.store.root.iterdir())

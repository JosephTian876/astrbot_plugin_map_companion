"""End-to-end regression tests for CEP v1/v2 guard boundaries, role_id/user_id isolation, and zero side-effects."""

from __future__ import annotations

import inspect
import sys
import tempfile
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.extension_window import ExtensionWindow
from core.map_service import MapCompanionService
from core.services.role_scope import bind_scope
from core.world_models import PlaceNode, PresenceState, ProactiveCandidate
from main import MapCompanionExtensionAPI


class _CapturingCepV2Host:
    """CEP v2 host capturing every guarded callback and counting host calls for zero-reentry assertions."""

    def __init__(
        self,
        *,
        role_id: str = "companion",
        user_id: str = "user_001",
        authorized: bool = True,
        strict_multi_user: bool = False,
    ) -> None:
        self.role_id = role_id
        self.user_id = user_id
        self.authorized = authorized
        self.strict_multi_user = strict_multi_user
        self.context_providers: dict[str, dict[str, Any]] = {}
        self.event_handlers: dict[str, list[Any]] = {}
        self.ui_cards: dict[str, dict[str, Any]] = {}
        self.target_calls = 0
        self.snapshot_calls = 0

    def capabilities(self) -> dict[str, Any]:
        return {
            "cep_v2_primitives": [
                "register_extension",
                "unregister_extension",
                "get_extension_target",
                "get_extension_role_snapshot",
                "put_external_state",
                "clear_external_state",
            ],
            "extension_data_capabilities": [
                "external_state.write",
                "role_context.read",
                "role_activities.read",
                "device_context.read",
                "artifacts.read",
                "room_state.sync",
                "proactive.signal",
            ],
        }

    def register_extension(self, extension_id: str, **_kw: Any) -> str:
        return f"tok:{extension_id}"

    def unregister_extension(self, extension_id: str, **_kw: Any) -> bool:
        return True

    def get_extension_target(self, *, role_id: str = "", user_id: str = "", **_kw: Any) -> dict[str, Any]:
        self.target_calls += 1
        if not self.authorized:
            return {"ok": False, "reason": "account_not_authorized"}
        eff_role = str(role_id or self.role_id)
        eff_user = str(user_id or "").strip()
        if not eff_user:
            if self.strict_multi_user:
                return {"ok": False, "reason": "ambiguous_target", "error": "ambiguous_target"}
            eff_user = self.user_id
        return {
            "ok": True,
            "window_id": f"win:{eff_user}:{eff_role}",
            "account_id": f"acc:{eff_user}",
            "user_id": eff_user,
            "role_id": eff_role,
            "authorization_version": "v1",
            "platform": "test_platform",
            "session_id": f"test_platform:FriendMessage:{eff_user}",
            "owner_bot_id": "bot_001",
            "persona_id": f"persona:{eff_role}",
            "capabilities": [
                "external_state.write",
                "role_context.read",
                "role_activities.read",
                "device_context.read",
                "artifacts.read",
                "room_state.sync",
                "proactive.signal",
            ],
        }

    def get_extension_role_snapshot(self, **kwargs: Any) -> dict[str, Any]:
        self.snapshot_calls += 1
        return {
            "ok": True,
            "role_id": str(kwargs.get("role_id") or self.role_id),
            "user_id": str(kwargs.get("user_id") or self.user_id),
            "role_name": "测试角色",
        }

    def register_context_provider(self, provider_id: str, **kwargs: Any) -> str:
        self.context_providers[provider_id] = dict(kwargs)
        return f"ctx:{provider_id}"

    def unregister_context_provider(self, token: str) -> bool:
        return True

    def subscribe_event(self, topic: str, handler: Any, **_kw: Any) -> str:
        self.event_handlers.setdefault(topic, []).append(handler)
        return f"ev:{topic}"

    def unsubscribe_event(self, token: str) -> bool:
        return True

    def register_ui_extension_card(self, spec: dict[str, Any]) -> str:
        card_id = str(spec.get("id") or "card")
        self.ui_cards[card_id] = dict(spec)
        return f"card:{card_id}"

    def unregister_ui_extension_card(self, token: str) -> bool:
        return True

    def put_external_state(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "token": "lease_tok_1"}

    def clear_external_state(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": True}


class _CapturingCepV1Host:
    """Plain CEP v1 host without ExtensionWindow (no get_extension_target)."""

    def __init__(self) -> None:
        self.context_providers: dict[str, dict[str, Any]] = {}
        self.event_handlers: dict[str, list[Any]] = {}
        self.ui_cards: dict[str, dict[str, Any]] = {}

    def capabilities(self) -> dict[str, Any]:
        return {"api_version": "cep-v1", "cep_primitives": []}

    def register_context_provider(self, provider_id: str, **kwargs: Any) -> str:
        self.context_providers[provider_id] = dict(kwargs)
        return f"ctx:{provider_id}"

    def unregister_context_provider(self, token: str) -> bool:
        return True

    def subscribe_event(self, topic: str, handler: Any, **_kw: Any) -> str:
        self.event_handlers.setdefault(topic, []).append(handler)
        return f"ev:{topic}"

    def unsubscribe_event(self, token: str) -> bool:
        return True

    def register_ui_extension_card(self, spec: dict[str, Any]) -> str:
        card_id = str(spec.get("id") or "card")
        self.ui_cards[card_id] = dict(spec)
        return f"card:{card_id}"

    def unregister_ui_extension_card(self, token: str) -> bool:
        return True


def _seed_role_location(
    svc: MapCompanionService,
    *,
    role_id: str,
    place_id: str,
    place_name: str,
    city: str,
    lat: float,
    lng: float,
    activity: str,
    kind: str = "park",
) -> tuple[str, str]:
    rid, world, presence, _ = svc.resolve_active_context(role_id=role_id)
    place = PlaceNode(
        place_id=place_id,
        world_id=world.world_id,
        name=place_name,
        city=city,
        kind=kind,
        lat=lat,
        lng=lng,
        summary=f"{city}{place_name}的日常散步风景",
        subtitle=f"{city}地标",
    )
    svc.storage.upsert_place(place)
    svc.storage.upsert_presence(
        replace(
            presence,
            current_place_id=place.place_id,
            room_id=None,
            state="staying",
            activity=activity,
            transit=None,
        )
    )
    return rid, world.world_id


def test_guarded_group_context_and_visual_brief_with_role_id_end_to_end() -> None:
    """Group CEP calls with role_id never raise TypeError, write zero aliases, and trigger zero host re-entry."""
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        try:
            _seed_role_location(
                svc,
                role_id="companion",
                place_id="p_kamo_walk",
                place_name="鸭川步道",
                city="京都",
                lat=35.0116,
                lng=135.7681,
                activity="沿河散步看晚霞",
            )
            host = _CapturingCepV2Host(role_id="companion", user_id="user_001", authorized=True)
            bridge = CompanionBridge(svc)
            svc.attach_hooks(
                companion_connected_fn=lambda: bridge.is_connected,
                companion_snapshot_fn=bridge.get_companion_snapshot,
                role_profile_fn=bridge.get_connected_role_profile,
            )
            assert bridge.try_register(host_api=host) is True
            assert isinstance(bridge._host_api, ExtensionWindow)

            provider = host.context_providers["astrbot_plugin_map_companion"]
            guarded_ctx = provider["get_context"]
            guarded_vb = provider["get_visual_brief"]
            guarded_poll = provider["poll_proactive"]
            guarded_globe = host.ui_cards["map_companion"]["get_telemetry"]

            # Real host group-chat request_ctx carrying role_id="role-test-001"
            group_req = {
                "scope": "group",
                "scope_kind": "group",
                "group_id": "group-test-100",
                "role_id": "role-test-001",
            }
            ctx_res = guarded_ctx(group_req, scope="group")
            assert isinstance(ctx_res, dict)
            assert isinstance(ctx_res.get("summary"), str) and ctx_res["summary"].strip()
            assert "鸭川步道" in ctx_res["summary"] or "京都" in ctx_res["summary"]
            pctx = ctx_res.get("prompt_context")
            assert isinstance(pctx, dict) and pctx.get("place") == "鸭川步道"
            for private_key in ("co_present", "distance_km", "anchor_note", "user_city", "wx_gap"):
                assert private_key not in pctx

            vb_res = guarded_vb(group_req, scope="group")
            assert isinstance(vb_res, dict)
            assert isinstance(vb_res.get("summary"), str) and 1 <= len(vb_res["summary"]) <= 80
            assert "鸭川步道" in vb_res["summary"] or "京都" in vb_res["summary"]
            assert "image.edit" in (vb_res.get("exclude_actions") or [])

            # Group globe telemetry MUST incur ZERO host re-entry even on a default-name world
            host.target_calls = 0
            host.snapshot_calls = 0
            bridge._globe_telemetry_cache.clear()
            globe_res = guarded_globe(group_req, scope="group", role_id="role-test-001")
            assert isinstance(globe_res, dict)
            assert globe_res.get("companion_peer") is None
            assert globe_res["primary"]["label"] == "鸭川步道"
            assert host.target_calls == 0
            assert host.snapshot_calls == 0

            # Opaque 6+ hex role_id on read-only group callbacks MUST NOT write role_aliases or create worlds
            aliases_before = dict(svc.storage.get_setting("role_aliases", {}) or {})
            opaque_req = {"scope": "group", "group_id": "group-test-100", "role_id": "role-deadbeef"}
            ctx_opaque = guarded_ctx(opaque_req, scope="group")
            vb_opaque = guarded_vb(opaque_req, scope="group")
            assert isinstance(ctx_opaque, dict) and ctx_opaque["prompt_context"].get("place") == "鸭川步道"
            assert isinstance(vb_opaque, dict) and vb_opaque["summary"].strip()
            assert dict(svc.storage.get_setting("role_aliases", {}) or {}) == aliases_before
            assert svc.storage.list_worlds("role-test-001") == []
            assert svc.storage.list_worlds("role-deadbeef") == []

            # V2 attribute-style context object in group scope
            v2_group_ctx = SimpleNamespace(
                scope=SimpleNamespace(kind=SimpleNamespace(value="group")),
                group_id="group-test-100",
                role_binding=SimpleNamespace(role=SimpleNamespace(subject_id="role-test-001")),
            )
            ctx_v2 = guarded_ctx({"context": v2_group_ctx}, scope="group")
            vb_v2 = guarded_vb({"context": v2_group_ctx}, scope="group")
            assert isinstance(ctx_v2, dict) and ctx_v2["prompt_context"].get("place") == "鸭川步道"
            assert isinstance(vb_v2, dict) and vb_v2["summary"].strip()

            # Keyword-only calls preserve role_id and request= suppression semantics
            ctx_kw = guarded_ctx(scope="group", role_id="role-test-001")
            assert isinstance(ctx_kw, dict) and ctx_kw["prompt_context"].get("place") == "鸭川步道"
            assert (
                guarded_vb(request={"scope": "group", "role_id": "role-test-001", "action": "image.edit"})
                is None
            )

            # Group proactive polling stays fail-closed (no TypeError)
            assert guarded_poll(group_req) is None
        finally:
            svc.close()


def test_cep_v1_non_window_host_group_privacy_boundary_fail_closed() -> None:
    """CEP v1 (non-ExtensionWindow) hosts share the exact same fail-closed group privacy boundary as CEP v2."""
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        try:
            rid, world, presence, _ = svc.resolve_active_context("companion")
            wish = PlaceNode(
                place_id="p_secret_wishlist_cove",
                world_id=world.world_id,
                name="私密海湾秘境",
                city="冲绳",
                kind="wishlist",
                lat=26.2124,
                lng=127.6809,
                summary="仅限私聊的秘密约定地",
            )
            svc.storage.upsert_place(wish)
            svc.storage.upsert_presence(
                replace(
                    presence,
                    current_place_id=wish.place_id,
                    presence_mode="co_present",
                    co_present=True,
                    state="staying",
                    transit=None,
                )
            )
            svc.update_user_device_context(
                {
                    "available": True,
                    "observed_at": time.time(),
                    "location": {
                        "available": True,
                        "lat": 31.2304,
                        "lng": 121.4737,
                        "city": "私密主人城市",
                    },
                },
                user_id="",
                role_id=rid,
            )
            expires = (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()
            svc.storage.add_proactive_candidate(
                ProactiveCandidate(
                    "cand_priv_v1",
                    rid,
                    "first_visit",
                    "私密旅途线索",
                    "仅限私聊的主动信号",
                    wish.place_id,
                    expires_at=expires,
                )
            )

            host = _CapturingCepV1Host()
            bridge = CompanionBridge(svc)
            assert bridge.try_register(host_api=host) is True
            assert not isinstance(bridge._host_api, ExtensionWindow)

            provider = host.context_providers["astrbot_plugin_map_companion"]
            guarded_ctx = provider["get_context"]
            guarded_vb = provider["get_visual_brief"]
            guarded_poll = provider["poll_proactive"]
            guarded_globe = host.ui_cards["map_companion"]["get_telemetry"]

            group_obj = SimpleNamespace(
                scope=SimpleNamespace(kind=SimpleNamespace(value="group")),
                group_id="g1",
            )

            for res in (
                guarded_ctx(scope_kind="group", group_id="g1"),
                guarded_ctx(context=group_obj),
            ):
                assert isinstance(res, dict)
                pctx = res.get("prompt_context") or {}
                assert "co_present" not in pctx
                assert "distance_km" not in pctx
                assert "私密主人城市" not in str(res)
                assert "私密海湾秘境" not in str(res)

            # Visual brief suppresses image.edit and strips wishlist even when passed via context=
            assert (
                guarded_vb(
                    context=SimpleNamespace(
                        scope=SimpleNamespace(kind=SimpleNamespace(value="group")),
                        action="image.edit",
                    )
                )
                is None
            )
            vb_grp = guarded_vb(context=group_obj)
            assert isinstance(vb_grp, dict)
            assert "私密海湾秘境" not in str(vb_grp)

            # Globe telemetry strips companion_peer and wishlist on CEP v1 context=group_obj
            globe_grp = guarded_globe(context=group_obj)
            assert isinstance(globe_grp, dict)
            assert globe_grp.get("companion_peer") is None
            assert "私密主人城市" not in str(globe_grp)
            assert "私密海湾秘境" not in str(globe_grp)

            # Proactive polling and private bus listeners fail closed in group scope
            assert guarded_poll(scope_kind="group", group_id="g1") is None
            role_handlers = host.event_handlers.get("role.state_changed") or []
            assert len(role_handlers) == 1
            assert role_handlers[0](scope_kind="group", group_id="g1") is None
        finally:
            svc.close()


def test_multi_role_group_and_private_context_visual_brief_isolation() -> None:
    """Multi-role routing, orphan presence protection, ContextVar isolation, and planning-place wishlist guard."""
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            config={"default_role_id": "role_alpha", "enable_online_routing": False},
            offline_weather_only=True,
        )
        try:
            _seed_role_location(
                svc,
                role_id="role_alpha",
                place_id="p_charles_bridge",
                place_name="查理大桥",
                city="布拉格",
                lat=50.0865,
                lng=14.4114,
                activity="在石桥边写生",
            )
            _, world_beta_id = _seed_role_location(
                svc,
                role_id="role_beta",
                place_id="p_odori_park",
                place_name="大通公园",
                city="札幌",
                lat=43.0601,
                lng=141.3514,
                activity="在长椅上看雪景",
            )
            svc.storage.upsert_place(
                PlaceNode(
                    place_id="p_beta_secret_wish",
                    world_id=world_beta_id,
                    name="私密约定温室",
                    city="札幌",
                    kind="wishlist",
                    lat=43.07,
                    lng=141.36,
                )
            )
            # Insert an orphan presence_state row pointing to a nonexistent world
            svc.storage.upsert_presence(
                PresenceState(
                    role_id="role_orphan",
                    world_id="deleted_world_999",
                    current_place_id="deleted_place_999",
                )
            )

            host = _CapturingCepV2Host(role_id="role_alpha", user_id="user_001", authorized=True)
            bridge = CompanionBridge(svc)
            assert bridge.try_register(host_api=host) is True
            bridge.bind_role_id_mapping("host-alias-beta", "role_beta")

            provider = host.context_providers["astrbot_plugin_map_companion"]
            guarded_ctx = provider["get_context"]
            guarded_vb = provider["get_visual_brief"]
            guarded_globe = host.ui_cards["map_companion"]["get_telemetry"]

            # 1) Multi-role group dispatch via _guard_listener
            ctx_alpha = guarded_ctx({"scope": "group", "role_id": "role_alpha"}, scope="group")
            vb_alpha = guarded_vb({"scope": "group", "role_id": "role_alpha"}, scope="group")
            ctx_beta = guarded_ctx({"scope": "group", "role_id": "role_beta"}, scope="group")
            vb_beta = guarded_vb({"scope": "group", "role_id": "role_beta"}, scope="group")

            assert ctx_alpha is not None and ctx_alpha["prompt_context"].get("place") == "查理大桥"
            assert "大通公园" not in str(ctx_alpha)
            assert vb_alpha is not None and ("查理大桥" in vb_alpha["summary"] or "布拉格" in vb_alpha["summary"])
            assert "大通公园" not in vb_alpha["summary"]

            assert ctx_beta is not None and ctx_beta["prompt_context"].get("place") == "大通公园"
            assert "查理大桥" not in str(ctx_beta)
            assert vb_beta is not None and ("大通公园" in vb_beta["summary"] or "札幌" in vb_beta["summary"])
            assert "查理大桥" not in vb_beta["summary"]

            # 2) Host role_id alias resolves to the exact bound map role
            ctx_alias = guarded_ctx({"scope": "group", "role_id": "host-alias-beta"}, scope="group")
            vb_alias = guarded_vb({"scope": "group", "role_id": "host-alias-beta"}, scope="group")
            globe_alias = guarded_globe(
                context=SimpleNamespace(scope=SimpleNamespace(kind="group"), role_id="host-alias-beta", group_id="g2")
            )
            assert ctx_alias is not None and ctx_alias["prompt_context"].get("place") == "大通公园"
            assert vb_alias is not None and ("大通公园" in vb_alias["summary"] or "札幌" in vb_alias["summary"])
            assert globe_alias is not None and globe_alias["primary"]["label"] == "大通公园"

            # 3) role_id=None, unknown role_id, and orphan presence_state never leak ContextVar or spawn phantom worlds
            with bind_scope(user_id="user_001", role_key="role_beta"):
                ctx_none = guarded_ctx({"scope": "group"}, scope="group")
                vb_none = guarded_vb({"scope": "group"}, scope="group")
                ctx_unknown = guarded_ctx({"scope": "group", "role_id": "role-unknown-999"}, scope="group")
                vb_unknown = guarded_vb({"scope": "group", "role_id": "role-unknown-999"}, scope="group")
                ctx_orphan = guarded_ctx({"scope": "group", "role_id": "role_orphan"}, scope="group")
                vb_orphan = guarded_vb({"scope": "group", "role_id": "role_orphan"}, scope="group")
            for res in (ctx_none, ctx_unknown, ctx_orphan):
                assert isinstance(res, dict) and res["prompt_context"].get("place") == "查理大桥"
            for res in (vb_none, vb_unknown, vb_orphan):
                assert isinstance(res, dict) and ("查理大桥" in res["summary"] or "布拉格" in res["summary"])
            assert svc.storage.list_worlds("role-unknown-999") == []
            assert svc.storage.list_worlds("role_orphan") == []

            # Private call with unowned ContextVar role_key also degrades cleanly without spawning phantom world
            with bind_scope(user_id="user_001", role_key="role_phantom_ctx"):
                priv_live = bridge.get_live_location({"scope": "private"})
            assert priv_live is not None and priv_live["place_name"] == "查理大桥"
            assert svc.storage.list_worlds("role_phantom_ctx") == []

            # 4) get_planning_places filters private wishlist in group scope and handles non-numeric limit safely
            ext_api = MapCompanionExtensionAPI(SimpleNamespace(service=svc, companion_bridge=bridge, memory_bridge=None))
            live_beta = ext_api.get_live_location(scope="group", role_id="role_beta")
            brief_beta = ext_api.get_scene_visual_brief(scope="group", role_id="role_beta")
            places_priv = ext_api.get_planning_places(scope="private", role_id="role_beta")
            places_grp = ext_api.get_planning_places({"scope": "group", "limit": "not-an-int"}, role_id="role_beta")
            assert live_beta is not None and live_beta["place_name"] == "大通公园"
            assert brief_beta is not None and brief_beta["place_name"] == "大通公园"
            assert any(p["name"] == "私密约定温室" for p in places_priv)
            assert all(p["kind"] != "wishlist" and p["name"] != "私密约定温室" for p in places_grp)
            assert any(p["name"] == "大通公园" for p in places_grp)

            # 5) Authorized private call when CEP v2 state lease is expired resolves bound role cleanly
            bridge._state_leases.clear()
            priv_beta_req = {
                "scope": "private",
                "window_id": "win:user_001:role_beta",
                "account_id": "acc:user_001",
                "user_id": "user_001",
                "role_id": "role_beta",
                "authorization_version": "v1",
            }
            priv_ctx = guarded_ctx(priv_beta_req, scope="private")
            priv_vb = guarded_vb(priv_beta_req, scope="private")
            assert priv_ctx is not None and priv_ctx["prompt_context"].get("place") == "大通公园"
            assert priv_vb is not None and ("大通公园" in priv_vb["summary"] or "札幌" in priv_vb["summary"])
            assert guarded_ctx({**priv_beta_req, "window_id": "win:forged"}, scope="private") is None
        finally:
            svc.close()


def test_multi_user_private_context_and_external_state_strict_isolation() -> None:
    """Private CEP context, globe telemetry, and external state isolate multi-user GPS without cross-user leaks."""
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        try:
            _seed_role_location(
                svc,
                role_id="companion",
                place_id="p_shanghai_bund",
                place_name="外滩步道",
                city="上海",
                lat=31.2304,
                lng=121.4737,
                activity="沿江吹风",
            )
            host = _CapturingCepV2Host(role_id="companion", user_id="user_A", authorized=True)
            bridge = CompanionBridge(svc)
            assert bridge.try_register(host_api=host) is True

            now = time.time()
            # Report distinct live GPS for user_A (Tokyo, ~1760 km) and user_B (Paris, ~9270 km)
            res_a = bridge.on_user_device_context(
                {
                    "available": True,
                    "observed_at": now,
                    "window_id": "win:user_A:companion",
                    "account_id": "acc:user_A",
                    "user_id": "user_A",
                    "role_id": "companion",
                    "authorization_version": "v1",
                    "location": {"available": True, "lat": 35.6762, "lng": 139.6503, "city": "东京"},
                }
            )
            res_b = bridge.on_user_device_context(
                {
                    "available": True,
                    "observed_at": now,
                    "window_id": "win:user_B:companion",
                    "account_id": "acc:user_B",
                    "user_id": "user_B",
                    "role_id": "companion",
                    "authorization_version": "v1",
                    "location": {"available": True, "lat": 48.8566, "lng": 2.3522, "city": "巴黎"},
                }
            )
            assert res_a.get("accepted") is True and res_b.get("accepted") is True

            provider = host.context_providers["astrbot_plugin_map_companion"]
            guarded_ctx = provider["get_context"]
            guarded_globe = host.ui_cards["map_companion"]["get_telemetry"]
            bridge._state_leases.clear()

            req_b = {
                "scope": "private",
                "window_id": "win:user_B:companion",
                "account_id": "acc:user_B",
                "user_id": "user_B",
                "role_id": "companion",
                "authorization_version": "v1",
            }
            # Without outer bind_scope: user_B still gets Paris distance (> 8000 km)
            ctx_b_unbound = guarded_ctx(req_b, scope="private")
            assert isinstance(ctx_b_unbound, dict)
            dist_b_unbound = (ctx_b_unbound.get("prompt_context") or {}).get("distance_km")
            assert isinstance(dist_b_unbound, (int, float)) and dist_b_unbound > 8000

            # Inside stale user_A bind_scope: user_B MUST still see Paris distance, NEVER user_A's Tokyo distance
            with bind_scope(user_id="user_A", role_key=""):
                ctx_b_nested = guarded_ctx(req_b, scope="private")
                err_ext, prep_ext = bridge._prepare_cep_v2_external_state(
                    scope="private", role_id="companion", user_id="user_B"
                )
                globe_b = guarded_globe(req_b, scope="private")
            assert isinstance(ctx_b_nested, dict)
            dist_b_nested = (ctx_b_nested.get("prompt_context") or {}).get("distance_km")
            assert isinstance(dist_b_nested, (int, float)) and dist_b_nested > 8000

            assert err_ext is None and prep_ext is not None
            ext_dist = (prep_ext["payload"].get("facts") or {}).get("distance_km")
            assert isinstance(ext_dist, (int, float)) and ext_dist > 8000

            assert isinstance(globe_b, dict) and isinstance(globe_b.get("companion_peer"), dict)
            assert globe_b["companion_peer"]["distance_km"] > 8000
        finally:
            svc.close()


def test_guard_listener_and_bus_signal_alias_forwarding_and_signature_alignment() -> None:
    """Wrapped CEP callbacks expose explicit signatures, forward keyword aliases accurately, and tolerate extra kwargs."""
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        try:
            rid, _, _, place = svc.resolve_active_context("companion")
            host = _CapturingCepV2Host(role_id="companion", user_id="user_001", authorized=True)
            bridge = CompanionBridge(svc)
            assert bridge.try_register(host_api=host) is True
            expires = (datetime.now(timezone.utc) + timedelta(minutes=20)).isoformat()
            svc.storage.add_proactive_candidate(
                ProactiveCandidate(
                    "cand_alias_1",
                    rid,
                    "first_visit",
                    "河畔散步",
                    "发现了一家安静的书店",
                    place.place_id,
                    expires_at=expires,
                )
            )

            provider = host.context_providers["astrbot_plugin_map_companion"]
            for key in ("get_context", "get_visual_brief"):
                params = inspect.signature(provider[key]).parameters
                assert "scope" in params
                assert "role_id" in params
                assert "user_id" in params

            # Extra kwargs from newer/custom hosts never raise TypeError on guarded callbacks
            res_extra = provider["get_context"](
                {"scope": "group", "role_id": "role-test-001"},
                scope="group",
                scope_kind="group",
                extra_host_flag=True,
            )
            assert isinstance(res_extra, dict) and res_extra.get("summary")

            # poll_proactive forwards positional, request=, payload=, context=, and V2 object requests
            guarded_poll = provider["poll_proactive"]
            priv_req = {
                "scope": "private",
                "window_id": "win:user_001:companion",
                "account_id": "acc:user_001",
                "user_id": "user_001",
                "role_id": "companion",
                "authorization_version": "v1",
                "limit": 3,
            }
            v2_poll_obj = SimpleNamespace(
                scope=SimpleNamespace(kind="private", native_scope_id="user_001", account_id="acc:user_001"),
                key="win:user_001:companion",
                role_id="companion",
                authorization_version="v1",
                limit=3,
                since=None,
                mark_consumed=False,
                confirm_consume=False,
            )
            for out in (
                guarded_poll(priv_req),
                guarded_poll(request=priv_req),
                guarded_poll(payload=priv_req),
                guarded_poll(context=priv_req),
                guarded_poll(context=v2_poll_obj),
            ):
                assert isinstance(out, list) and len(out) == 1
                assert out[0]["signal_id"] == "cand_alias_1"

            # Private event listeners preserve request=/context= aliases without dropping payloads
            role_handlers = host.event_handlers.get("role.state_changed") or []
            assert len(role_handlers) == 1
            ev_payload = {**priv_req, "kind": "mood"}
            assert role_handlers[0](ev_payload) == {"accepted": True}
            assert role_handlers[0](request=ev_payload) == {"accepted": True}
            assert role_handlers[0](context=ev_payload) == {"accepted": True}

            # _guard_bus_signal preserves event= alias so other_extension filtering is NEVER bypassed
            perm_handlers = host.event_handlers.get("extension.permissions_changed") or []
            assert len(perm_handlers) == 1
            assert perm_handlers[0]({"extension_id": "other_plugin"}, unexpected_kw=True) == {
                "accepted": False,
                "reason": "other_extension",
            }
            assert perm_handlers[0](event={"extension_id": "other_plugin"}) == {
                "accepted": False,
                "reason": "other_extension",
            }
        finally:
            svc.close()

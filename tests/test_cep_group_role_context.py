"""End-to-end regression tests for CEP group/private callbacks, role_id propagation, and guard alignment."""

from __future__ import annotations

import inspect
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.extension_window import ExtensionWindow
from core.map_service import MapCompanionService
from core.world_models import PlaceNode
from main import MapCompanionExtensionAPI


class _CapturingCepV2Host:
    """Minimal CEP v2 host capturing every real guarded callback registered by CompanionBridge."""

    def __init__(self, *, role_id: str = "companion", user_id: str = "user_001", authorized: bool = True) -> None:
        self.role_id = role_id
        self.user_id = user_id
        self.authorized = authorized
        self.context_providers: dict[str, dict[str, Any]] = {}
        self.event_handlers: dict[str, list[Any]] = {}
        self.ui_cards: dict[str, dict[str, Any]] = {}

    def capabilities(self) -> dict[str, Any]:
        return {
            "cep_v2_primitives": [
                "register_extension",
                "unregister_extension",
                "get_extension_target",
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
        if not self.authorized:
            return {"ok": False, "reason": "account_not_authorized"}
        eff_role = str(role_id or self.role_id)
        eff_user = str(user_id or self.user_id)
        return {
            "ok": True,
            "window_id": f"win:{eff_user}:{eff_role}",
            "account_id": f"acc:{eff_user}",
            "user_id": eff_user,
            "role_id": eff_role,
            "authorization_version": "v1",
            "platform": "test_platform",
            "session_id": f"sess:{eff_user}",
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
) -> tuple[str, str]:
    rid, world, presence, _ = svc.resolve_active_context(role_id=role_id)
    place = PlaceNode(
        place_id=place_id,
        world_id=world.world_id,
        name=place_name,
        city=city,
        kind="park",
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
    """Group-chat CEP calls with role_id pass through _guard_listener without TypeError and return real context."""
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

            globe_res = guarded_globe(group_req, scope="group", role_id="role-test-001")
            assert isinstance(globe_res, dict)
            assert globe_res.get("companion_peer") is None
            assert globe_res["primary"]["label"] == "鸭川步道"

            # Unknown role_id must degrade gracefully to primary role without creating phantom worlds
            assert svc.storage.list_worlds("role-test-001") == []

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


def test_multi_role_group_and_private_context_visual_brief_isolation() -> None:
    """Passing distinct role_ids selects each role's exact world; None and unknown IDs degrade gracefully."""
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
            _seed_role_location(
                svc,
                role_id="role_beta",
                place_id="p_odori_park",
                place_name="大通公园",
                city="札幌",
                lat=43.0601,
                lng=141.3514,
                activity="在长椅上看雪景",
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

            # 3) role_id=None and unknown role_id degrade cleanly to primary role without creating phantom worlds
            from core.services.role_scope import bind_scope

            ctx_none = guarded_ctx({"scope": "group"}, scope="group")
            vb_none = guarded_vb({"scope": "group"}, scope="group")
            with bind_scope(user_id="user_001", role_key="role_beta"):
                ctx_unknown = guarded_ctx({"scope": "group", "role_id": "role-unknown-999"}, scope="group")
                vb_unknown = guarded_vb({"scope": "group", "role_id": "role-unknown-999"}, scope="group")
            for res in (ctx_none, ctx_unknown):
                assert isinstance(res, dict) and res["prompt_context"].get("place") == "查理大桥"
            for res in (vb_none, vb_unknown):
                assert isinstance(res, dict) and ("查理大桥" in res["summary"] or "布拉格" in res["summary"])
            assert svc.storage.list_worlds("role-unknown-999") == []

            # 4) Direct bridge and MapCompanionExtensionAPI keyword role_id parity
            ext_api = MapCompanionExtensionAPI(SimpleNamespace(service=svc, companion_bridge=bridge, memory_bridge=None))
            live_beta = ext_api.get_live_location(scope="group", role_id="role_beta")
            brief_beta = ext_api.get_scene_visual_brief(scope="group", role_id="role_beta")
            places_beta = ext_api.get_planning_places(role_id="role_beta")
            assert live_beta is not None and live_beta["place_name"] == "大通公园"
            assert brief_beta is not None and brief_beta["place_name"] == "大通公园"
            assert any(p["name"] == "大通公园" for p in places_beta)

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
            # Spoofed window_id still fails closed
            assert guarded_ctx({**priv_beta_req, "window_id": "win:forged"}, scope="private") is None
        finally:
            svc.close()


def test_guard_listener_and_bus_signal_signature_alignment() -> None:
    """Wrapped CEP callbacks expose explicit role_id/scope signatures and tolerate extra host kwargs."""
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        try:
            host = _CapturingCepV2Host(role_id="companion", user_id="user_001", authorized=True)
            bridge = CompanionBridge(svc)
            assert bridge.try_register(host_api=host) is True

            provider = host.context_providers["astrbot_plugin_map_companion"]
            for key in ("get_context", "get_visual_brief"):
                params = inspect.signature(provider[key]).parameters
                assert "scope" in params
                assert "role_id" in params

            # Extra kwargs from newer/custom hosts never raise TypeError on guarded context/signal callbacks
            res_extra = provider["get_context"](
                {"scope": "group", "role_id": "role-test-001"},
                scope="group",
                scope_kind="group",
                extra_host_flag=True,
            )
            assert isinstance(res_extra, dict) and res_extra.get("summary")

            perm_handlers = host.event_handlers.get("extension.permissions_changed") or []
            assert len(perm_handlers) == 1
            perm_res = perm_handlers[0]({"extension_id": "other_plugin"}, unexpected_kw=True)
            assert perm_res == {"accepted": False, "reason": "other_extension"}
        finally:
            svc.close()

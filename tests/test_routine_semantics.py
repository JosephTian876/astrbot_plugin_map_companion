"""Instance lifetime, privacy, dispatch and latency with local deterministic vectors."""

import asyncio
import gc
import time
import weakref

import pytest

from core.prototype_router import ROUTINE_INTENT_PROTOTYPE_ROUTES
from core.routine_semantics import CalendarTitleRouter, RoutineSemantics


class Provider:
    model = "one"
    dim = 2

    def __init__(self):
        self.provider_config = {"id": "selected"}
        self.calls = []
        self.elapsed = 0.0
        self.block = False
        self.query_started = asyncio.Event()
        self.cancelled = asyncio.Event()

    def get_model(self):
        return self.model

    def get_dim(self):
        return self.dim

    async def get_embeddings(self, texts):
        start = time.perf_counter()
        self.calls.append(tuple(texts))
        try:
            await asyncio.sleep(0)
            if len(texts) > 1:
                return [
                    [int(route.name == "kitchen"), int(route.name != "kitchen")]
                    for route in ROUTINE_INTENT_PROTOTYPE_ROUTES for _ in route.utterances
                ]
            self.query_started.set()
            if self.block:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.cancelled.set()  # Even a late returned vector must be discarded.
            return [[1, 0]]
        finally:
            self.elapsed += time.perf_counter() - start


def allowed():
    return True


@pytest.mark.asyncio
async def test_denied_missing_or_wrong_provider():
    provider = Provider()
    for selected in (None, ("other", provider), ("selected", None)):
        service = RoutineSemantics(lambda selected=selected: selected)
        assert await service.match("one", "scope", allowed) is None
    service = RoutineSemantics(lambda: ("selected", provider))
    assert await service.match("one", "", allowed) is None
    assert await service.match("one", "scope", lambda: False) is None
    assert await service.match("", "scope", allowed) is None
    assert not provider.calls


@pytest.mark.asyncio
async def test_coalesced_cold_hot_worker_and_model_change():
    provider = Provider()
    service = RoutineSemantics(lambda: ("selected", provider))
    sync = CalendarTitleRouter(service, asyncio.get_running_loop(), "scope", allowed)
    start = time.perf_counter()
    results = await asyncio.gather(
        asyncio.to_thread(sync.match_text, "one"),
        *(service.match("one", "scope", allowed) for _ in range(12)),
    )
    assert all(match.route == "kitchen" for match in results)
    assert len(provider.calls) == 2 and provider.calls[1] == ("one",)
    print("cold requests", len(provider.calls), "wait_ms", provider.elapsed * 1000,
          "match_ms", results[0].latency_ms, "total_ms", (time.perf_counter() - start) * 1000)
    start = time.perf_counter()
    assert await service.match("one", "scope", allowed) is results[0]
    assert len(provider.calls) == 2
    print("hot requests 0 wait_ms 0 match_ms 0 total_ms", (time.perf_counter() - start) * 1000)
    assert await service.match("one", "changed", allowed)
    assert len(provider.calls) == 3
    provider.model = "two"
    assert await service.match("one", "scope", allowed)
    assert len(provider.calls) == 5
    provider.dim = 3
    assert await service.match("one", "scope", allowed) is None
    assert len(provider.calls) == 6


@pytest.mark.asyncio
async def test_timeout_and_revocation_discard_late_response():
    provider = Provider()
    service = RoutineSemantics(lambda: ("selected", provider))
    assert await service.match("warm", "scope", allowed)
    provider.query_started.clear()
    provider.block = True
    service.timeout = 0.05
    assert await service.match("one", "scope", allowed) is None
    await asyncio.wait_for(provider.cancelled.wait(), timeout=1)
    assert len(provider.calls) == 3
    provider.block = False
    assert await service.match("one", "scope", allowed)
    assert len(provider.calls) == 4

    provider.query_started.clear()
    provider.block = True
    provider.cancelled.clear()
    service.timeout = 1
    task = asyncio.create_task(service.match("two", "scope", allowed))
    await asyncio.wait_for(provider.query_started.wait(), timeout=1)
    service.close()
    assert await task is None
    assert provider.cancelled.is_set()
    assert not service._pending and not service._cache and service._provider is None
    assert await service.match("one", "scope", allowed) is None


@pytest.mark.asyncio
async def test_reload_releases_provider_and_callback():
    provider = Provider()
    ref = weakref.ref(provider)
    service = RoutineSemantics(lambda target=provider: ("selected", target))
    assert await service.match("one", "scope", allowed)
    service.close()
    del provider
    await asyncio.sleep(0)
    gc.collect()
    assert ref() is None
    replacement = Provider()
    new_service = RoutineSemantics(lambda: ("selected", replacement))
    assert await new_service.match("one", "scope", allowed)
    assert len(replacement.calls) == 2


@pytest.mark.asyncio
async def test_private_calendar_opt_in_revocation_and_worker_parity(tmp_path):
    from core.living_routine import classify_routine_intent
    from core.map_service import MapCompanionService

    service = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
    service.set_main_event_loop(asyncio.get_running_loop())
    provider = Provider()
    grant = {
        "scope": "private", "authorized": True, "capabilities": ["role_context.read"],
        "role_id": "companion", "user_id": "sample", "owner_bot_id": "sample-bot",
        "account_id": "sample-account", "session_id": "local:FriendMessage:sample",
        "platform": "local", "persona_id": "sample-persona", "window_id": "sample-window",
        "authorization_version": "revision-1",
    }
    service.attach_hooks(
        routine_provider=lambda: ("selected", provider),
        memory_target_fn=lambda **_: grant,
    )
    try:
        assert service._resolve_routine_prototype_router("companion") is None
        service.config["routine_title_embedding_provider"] = "selected"
        assert service._resolve_routine_prototype_router("other") is None
        grant["scope"] = "group"
        assert service._resolve_routine_prototype_router("companion") is None
        grant["scope"] = "private"
        router = service._resolve_routine_prototype_router("companion")
        snap = {"active_calendar_item": {"title": "one", "detail": "never send"}}
        intent = await asyncio.to_thread(classify_routine_intent, snap, prototype_router=router)
        assert intent.category == "kitchen"
        assert len(provider.calls) == 2 and provider.calls[1] == ("one",)
        result = await service.sync_living_routine(role_id="companion", snapshot_override=snap, force=True)
        assert result["checked"] and result["reason"] != "routine_context_changed"
        assert len(provider.calls) == 2
        grant["authorization_version"] = "revision-2"
        assert await asyncio.to_thread(router.match_text, "one") is None
        router = service._resolve_routine_prototype_router("companion")
        assert await asyncio.to_thread(router.match_text, "one")
        assert len(provider.calls) == 3
        grant["capabilities"] = []
        assert await asyncio.to_thread(router.match_text, "one") is None
        assert len(provider.calls) == 3
    finally:
        service.close()


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_cancel_other_users_of_same_request():
    provider = Provider()
    service = RoutineSemantics(lambda: ("selected", provider))
    provider.block = True
    first = asyncio.create_task(service.match("one", "scope", allowed))
    second = asyncio.create_task(service.match("one", "scope", allowed))
    await asyncio.wait_for(provider.query_started.wait(), timeout=1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert not provider.cancelled.is_set() and len(service._pending) == 1
    service.close()
    assert await second is None
    assert provider.cancelled.is_set() and not service._waiters


@pytest.mark.asyncio
async def test_revocation_while_building_centroids_prevents_query():
    gate = {"allowed": True}

    class Revoked(Provider):
        async def get_embeddings(self, texts):
            gate["allowed"] = False
            return await super().get_embeddings(texts)

    provider = Revoked()
    service = RoutineSemantics(lambda: ("selected", provider))
    assert await service.match("one", "scope", lambda: gate["allowed"]) is None
    assert len(provider.calls) == 1 and "one" not in provider.calls[0]


@pytest.mark.asyncio
async def test_timeout_not_repeated_within_one_calendar_batch():
    provider = Provider()
    service = RoutineSemantics(lambda: ("selected", provider))
    assert await service.match("warm", "scope", allowed)
    provider.block = True
    service.timeout = 0.05
    router = CalendarTitleRouter(service, asyncio.get_running_loop(), "scope", allowed)
    assert await asyncio.to_thread(router.match_text, "one") is None
    assert await asyncio.to_thread(router.match_text, "one") is None
    assert len(provider.calls) == 3

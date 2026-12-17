"""Nearby lookup bounds, provider status and retry semantics with synthetic responses."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.geo_gateway import GeoGateway
from core.storage import MapStorage
from transport.handlers_core import geo_streetview, geo_wiki_summary
from transport.http_core import NeutralRequest


@pytest.fixture
def gateway(tmp_path):
    storage = MapStorage(tmp_path / "knowledge.db")
    try:
        yield GeoGateway(storage, {})
    finally:
        storage.close()


def response(payload):
    return 200, json.dumps(payload).encode(), "application/json"


def wiki_card():
    return response(
        {
            "query": {
                "pages": {
                    "1": {
                        "title": "Test Hill",
                        "coordinates": [{"lat": 0, "lon": 0.006}],
                    }
                }
            }
        }
    )


def nearby():
    return response(
        {
            "features": [
                {
                    "id": "near",
                    "geometry": {"coordinates": [0, 0]},
                    "assets": {"sd": {"href": "near.jpg"}},
                }
            ]
        }
    )


@pytest.mark.parametrize("handler", [geo_wiki_summary, geo_streetview])
@pytest.mark.parametrize(
    "query",
    [
        {"lat": "0"},
        {"lng": 0},
        {"lat": "nan", "lng": "0"},
        {"lat": 0, "lng": "inf"},
        {"lat": 91, "lng": 100},
        {"lat": 0, "lng": -181},
        {"lat": 0, "lng": 0, "radius": "bad"},
    ],
)
async def test_bad_center_does_not_launch_lookup(handler, query):
    service = SimpleNamespace(
        geo_gateway=SimpleNamespace(
            fetch_wiki_knowledge_card=AsyncMock(return_value={}),
            fetch_streetview_nearby=AsyncMock(return_value={}),
        )
    )
    result = await handler(
        SimpleNamespace(service=service),
        NeutralRequest(transport="standalone", query=query),
    )
    assert result.status == 400
    service.geo_gateway.fetch_wiki_knowledge_card.assert_not_called()
    service.geo_gateway.fetch_streetview_nearby.assert_not_called()


@pytest.mark.parametrize("radii", [(1000, 200), (200, 1000)])
async def test_wiki_cache_separates_radius_and_query_modes(monkeypatch, gateway, radii):
    mock = AsyncMock(return_value=wiki_card())
    monkeypatch.setattr("core.geo_gateway.http_get_bytes", mock)
    for radius in radii:
        card = await gateway.fetch_wiki_knowledge_card(0, 0, radius_m=radius)
        assert card["found"] == (radius == 1000)
    assert mock.call_count == 3
    await gateway.fetch_wiki_knowledge_card(0, 0, radius_m=12)
    assert mock.call_count == 3
    by_name = await gateway.fetch_wiki_knowledge_card(
        0, 0, query="Test Hill", radius_m=200
    )
    assert by_name["found"] and by_name["mode"] == "search"
    curated = await gateway.fetch_wiki_knowledge_card(
        0, 0, wiki_title="Test Hill", radius_m=200
    )
    assert curated["found"] and curated["mode"] == "curated"


@pytest.mark.parametrize("handler", [geo_wiki_summary, geo_streetview])
@pytest.mark.parametrize(
    "failure", [TimeoutError(), (503, b"", ""), response({"error": {"code": "busy"}})]
)
async def test_failure_is_retryable_then_recovers(
    handler, failure, monkeypatch, gateway
):
    mock = AsyncMock(
        side_effect=[
            failure,
            failure,
            wiki_card() if handler is geo_wiki_summary else nearby(),
        ]
    )
    monkeypatch.setattr("core.geo_gateway.http_get_bytes", mock)
    ctx = SimpleNamespace(service=SimpleNamespace(geo_gateway=gateway))
    req = NeutralRequest(transport="dashboard", query={"lat": "0", "lng": "0"})
    failed = await handler(ctx, req)
    assert failed.status == 502 and "重试" in str(failed.body)
    success = await handler(ctx, req)
    assert success.status == 200 and success.body["data"]["found"]
    assert (await handler(ctx, req)).body == success.body and mock.call_count == 3


async def test_outside_primary_and_rectangle_corners_do_not_hide_zero_distance(
    monkeypatch, gateway
):
    primary = response(
        {
            "features": [
                {
                    "id": "far",
                    "geometry": {"coordinates": [0.01, 0]},
                    "assets": {"sd": {"href": "far.jpg"}},
                }
            ]
        }
    )
    fallback = response(
        {
            "result": {
                "data": [
                    {
                        "id": "corner",
                        "lat": 0.0034,
                        "lng": 0.0034,
                        "fileurlProc": "corner.jpg",
                    },
                    {"id": "near", "lat": 0.0002, "lng": 0, "fileurlProc": "near.jpg"},
                    {"id": "here", "lat": 0, "lng": 0, "fileurlProc": "here.jpg"},
                ]
            }
        }
    )
    mock = AsyncMock(side_effect=[primary, fallback])
    monkeypatch.setattr("core.geo_gateway.http_get_bytes", mock)
    found = await gateway.fetch_streetview_nearby(0, 0, radius_m=400)
    assert [i["id"] for i in found["items"]] == ["here", "near"]
    assert found["best"]["distance_m"] == 0


async def test_confirmed_empty_results_are_cached(monkeypatch, gateway):
    mock = AsyncMock(
        side_effect=[
            response({"features": []}),
            response({"result": {"data": []}}),
            response({"query": {}}),
            response({"query": {}}),
        ]
    )
    monkeypatch.setattr("core.geo_gateway.http_get_bytes", mock)
    for _ in range(2):
        assert not (await gateway.fetch_streetview_nearby(0, 0))["found"]
        assert not (await gateway.fetch_wiki_knowledge_card(0, 0))["found"]
    assert mock.call_count == 4

"""All providers and all schedule fields here are synthetic."""

from types import SimpleNamespace

import pytest

from core.living_routine import classify_routine_intent


class RecordingRouter:
    def __init__(self):
        self.queries = []

    def match_text(self, title):
        self.queries.append(title)
        return SimpleNamespace(route="cafe")


def test_title_is_the_only_semantic_query():
    router = RecordingRouter()
    snapshot = {
        "active_calendar_item": {
            "title": "找个地方看书", "detail": "detail", "presence": "presence", "location": "road",
        },
        "role_state": {"busy": "busy"},
    }
    result = classify_routine_intent(snapshot, prototype_router=router)
    assert router.queries == ["找个地方看书"]
    assert result.outing_kind == "cafe"


@pytest.mark.parametrize("field,value", [
    ("room_category", "study"),
    ("activity_kind", "meal"),
    ("location", "cafe"),
])
def test_local_signals_precede_semantics(field, value):
    router = RecordingRouter()
    snapshot = {"active_calendar_item": {"title": "find a place", field: value}}
    assert classify_routine_intent(snapshot, prototype_router=router)
    assert not router.queries


def test_missing_title_does_not_submit_other_fields():
    router = RecordingRouter()
    classify_routine_intent({"role_state": {"location": "road", "busy": "text"}}, prototype_router=router)
    assert not router.queries

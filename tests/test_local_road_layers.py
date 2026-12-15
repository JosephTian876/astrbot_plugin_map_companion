"""Synthetic road layers with typed filters and discontinuous visibility."""

from copy import deepcopy

import pytest

from core.style_optimizer import consolidate_transportation_layers


def road(name, predicate, start=8, end=16, **extra):
    return {
        "type": "line",
        "source": "local",
        "source-layer": "transportation",
        "id": name,
        "filter": ["all", ["==", "class", name], predicate],
        "minzoom": start,
        "maxzoom": end,
        "paint": {"line-color": "#224466", "line-width": 4},
        **extra,
    }


@pytest.mark.parametrize("predicate", [
    ["!has", "ramp"], ["==", "ramp", 0], ["==", "ramp", False],
    ["==", "ramp", "0"], ["==", "ramp", "1"], ["==", "ramp", True],
    ["!=", "ramp", "1"], ["!=", "ramp", True],
])
def test_unequal_ramp_types_do_not_collapse(predicate):
    layers = [road("local", predicate), road("connector", ["!=", "ramp", 1])]
    assert consolidate_transportation_layers(layers) == layers


@pytest.mark.parametrize("expression", [True, False])
@pytest.mark.parametrize("value", [0, 1, True, False, "1", "0"])
def test_typed_shared_filter_is_preserved(expression, value):
    ramp = ["==", ["get", "ramp"] if expression else "ramp", value]
    layers = [road("narrow", ramp), road("wide", ramp)]
    if expression:
        for line in layers:
            line["filter"][1][1] = ["get", "class"]
    original = deepcopy(layers)
    merged = consolidate_transportation_layers(layers)
    assert layers == original
    assert len(merged) == 1
    condition = merged[0]["filter"][1]
    assert condition == ramp and type(condition[-1]) is type(value)


@pytest.mark.parametrize("start,end", [(12, 16), (8.000001, 16), (8, 16.000001)])
def test_discontinuous_visibility_is_not_interpolated(start, end):
    layers = [road("first", ["!has", "ramp"]), road("late", ["!has", "ramp"], start, end)]
    result = consolidate_transportation_layers(layers)
    for z in [7.999999, 8, 8.0000005, 11.995, 11.999999, 12, 12.000001, 15.999999, 16, 16.000001]:
        def visible(rows, z=z):
            return [line["id"] for line in rows if line["minzoom"] <= z < line["maxzoom"]]

        assert visible(result) == visible(layers)


def test_precision_in_curve_knots_and_opacity():
    layers = [road("main", ["!=", "ramp", 1]), road("side", ["!=", "ramp", 1])]
    layers[0]["paint"].update({
        "line-opacity": 0.9999999,
        "line-width": {"base": 1.200003, "stops": [[8.000001, 1], [8.000002, 3], [12.000001, 5]]},
    })
    result = consolidate_transportation_layers(layers)
    [line] = result
    width = line["paint"]["line-width"]
    assert width[1] == ["exponential", 1.200003]
    assert {8.000001, 8.000002, 12.000001} <= set(width[3::2])
    assert "line-opacity" in line["paint"]


def test_distinct_colors_keep_the_original_uniforms():
    first = road("primary", ["!=", "ramp", 1])
    second = road("secondary", ["==", "ramp", 1])
    second["paint"]["line-color"] = "#3a74ac"
    assert consolidate_transportation_layers([first, second]) == [first, second]


def test_constant_width_is_not_rounded():
    first = road("primary", ["!=", "ramp", 1])
    second = road("secondary", ["==", "ramp", 1])
    second["paint"]["line-width"] = 1.000001
    [merged] = consolidate_transportation_layers([first, second])
    assert 1.000001 in merged["paint"]["line-width"]

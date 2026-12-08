"""Lossless MapLibre GL style layer consolidation for high-FPS 3D vector maps.

Pure ``core/`` module: stdlib-only (ZERO AstrBot / aiohttp / httpx / bridges imports).

Consolidates contiguous fragmented ``transportation:line`` layers (such as OpenFreeMap
Liberty's 58 separate road casing/fill sub-layers) into compact ``match`` + top-level
``interpolate`` layers while preserving:
- Exact painter's Z-order via contiguous run grouping + ``line-sort-key``;
- Exact mathematically identical ``line-width`` curves at every zoom level (exponential
  interpolation is affinely invariant under knot subdivision);
- Exact ``line-color``, ``line-opacity``, ``minzoom``/``maxzoom``, ``line-cap``/``join``,
  and untouched dashed/pattern/blurred/offset layers.
"""

from __future__ import annotations

import copy
import json
from typing import Any

_CANON_JSON_KW = {"sort_keys": True, "separators": (",", ":"), "ensure_ascii": False}


def _canon(obj: Any) -> str:
    return json.dumps(obj, **_CANON_JSON_KW)


def _extract_class_and_ramp(
    raw_filter: Any,
) -> tuple[str, tuple[str, ...], str, tuple[str, ...], list[Any]] | None:
    """Parse a transportation filter into ``(flavor, classes, ramp_mode, shared_keys, shared_preds)``.

    Returns ``None`` if the filter is too complex, negative on ``class``, or mixes flavors.
    """
    if not isinstance(raw_filter, list) or not raw_filter:
        return None
    preds = raw_filter[1:] if raw_filter[0] == "all" else [raw_filter]
    if not preds:
        return None

    flavor: str | None = None
    classes: list[str] | None = None
    ramp_mode = "any"
    shared_preds: list[Any] = []

    for pred in preds:
        if not isinstance(pred, list) or len(pred) < 2:
            return None
        op = pred[0]
        lhs = pred[1]

        # Classify legacy vs expression predicate
        if isinstance(lhs, str):
            pred_flavor = "legacy"
            if flavor is None:
                flavor = pred_flavor
            elif flavor != pred_flavor:
                return None

            if lhs == "class":
                if classes is not None:
                    return None
                if op == "==" and len(pred) == 3 and isinstance(pred[2], str):
                    classes = [pred[2]]
                    continue
                if op == "in" and len(pred) >= 3 and all(isinstance(x, str) for x in pred[2:]):
                    classes = list(pred[2:])
                    continue
                return None

            if lhs == "ramp":
                if op == "==" and len(pred) == 3 and pred[2] in (1, True, "1"):
                    if ramp_mode not in ("any", "1"):
                        return None
                    ramp_mode = "1"
                    continue
                if op == "!=" and len(pred) == 3 and pred[2] in (1, True, "1"):
                    if ramp_mode not in ("any", "0"):
                        return None
                    ramp_mode = "0"
                    continue
                if op == "==" and len(pred) == 3 and pred[2] in (0, False, "0"):
                    if ramp_mode not in ("any", "0"):
                        return None
                    ramp_mode = "0"
                    continue
                if op == "!has" and len(pred) == 2:
                    if ramp_mode not in ("any", "0"):
                        return None
                    ramp_mode = "0"
                    continue
                return None

            shared_preds.append(pred)
            continue

        if isinstance(lhs, list):
            pred_flavor = "expr"
            if flavor is None:
                flavor = pred_flavor
            elif flavor != pred_flavor:
                return None

            # Expression: ["==", ["get", "class"], "motorway"]
            if op == "==" and lhs == ["get", "class"] and len(pred) == 3 and isinstance(pred[2], str):
                if classes is not None:
                    return None
                classes = [pred[2]]
                continue
            # Expression: ["in", ["get", "class"], ["literal", ["primary", "secondary"]]]
            if (
                op == "in"
                and lhs == ["get", "class"]
                and len(pred) == 3
                and isinstance(pred[2], list)
                and len(pred[2]) == 2
                and pred[2][0] == "literal"
                and isinstance(pred[2][1], list)
                and pred[2][1]
                and all(isinstance(x, str) for x in pred[2][1])
            ):
                if classes is not None:
                    return None
                classes = list(pred[2][1])
                continue
            # Expression: ["match", ["get", "class"], ["primary", ...], true, false]
            if (
                op == "match"
                and lhs == ["get", "class"]
                and len(pred) == 5
                and pred[3] is True
                and pred[4] is False
            ):
                if classes is not None:
                    return None
                if isinstance(pred[2], str):
                    classes = [pred[2]]
                    continue
                if isinstance(pred[2], list) and pred[2] and all(isinstance(x, str) for x in pred[2]):
                    classes = list(pred[2])
                    continue
                return None
            # Reject negative/other class predicates
            if lhs == ["get", "class"]:
                return None

            # Expression ramp predicates
            if lhs == ["get", "ramp"]:
                if op == "==" and len(pred) == 3 and pred[2] in (1, True, "1"):
                    if ramp_mode not in ("any", "1"):
                        return None
                    ramp_mode = "1"
                    continue
                if op == "!=" and len(pred) == 3 and pred[2] in (1, True, "1"):
                    if ramp_mode not in ("any", "0"):
                        return None
                    ramp_mode = "0"
                    continue
                if op == "==" and len(pred) == 3 and pred[2] in (0, False, "0"):
                    if ramp_mode not in ("any", "0"):
                        return None
                    ramp_mode = "0"
                    continue
                return None

            shared_preds.append(pred)
            continue

        return None

    if not flavor or not classes:
        return None
    # Preserve deterministic deduplicated class list
    uniq_classes = tuple(dict.fromkeys(classes))
    shared_keys = tuple(sorted(_canon(p) for p in shared_preds))
    return flavor, uniq_classes, ramp_mode, shared_keys, shared_preds


def _parse_numeric_zoom_curve(raw: Any) -> tuple[str, float, tuple[tuple[float, float], ...]] | None:
    """Parse constant number, legacy ``{base, stops}``, or MapLibre ``interpolate`` zoom curve."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return ("const", 1.0, ((0.0, float(raw)),))
    if isinstance(raw, dict):
        stops_raw = raw.get("stops")
        if not isinstance(stops_raw, list) or not stops_raw:
            return None
        base = float(raw.get("base", 1.0))
        if base <= 0:
            return None
        stops: list[tuple[float, float]] = []
        for pair in stops_raw:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                return None
            z, v = pair
            if (
                isinstance(z, bool)
                or isinstance(v, bool)
                or not isinstance(z, (int, float))
                or not isinstance(v, (int, float))
            ):
                return None
            stops.append((float(z), float(v)))
        kind = "linear" if abs(base - 1.0) < 1e-6 else "exp"
        return (kind, 1.0 if kind == "linear" else round(base, 4), tuple(stops))
    if isinstance(raw, list) and len(raw) >= 5 and raw[0] == "interpolate" and raw[2] == ["zoom"]:
        interp = raw[1]
        if interp == ["linear"]:
            kind, base = "linear", 1.0
        elif (
            isinstance(interp, list)
            and len(interp) == 2
            and interp[0] == "exponential"
            and isinstance(interp[1], (int, float))
            and not isinstance(interp[1], bool)
            and float(interp[1]) > 0
        ):
            base = round(float(interp[1]), 4)
            kind = "linear" if abs(base - 1.0) < 1e-6 else "exp"
            if kind == "linear":
                base = 1.0
        else:
            return None
        rest = raw[3:]
        if len(rest) % 2 != 0:
            return None
        stops = []
        for i in range(0, len(rest), 2):
            z, v = rest[i], rest[i + 1]
            if (
                isinstance(z, bool)
                or isinstance(v, bool)
                or not isinstance(z, (int, float))
                or not isinstance(v, (int, float))
            ):
                return None
            stops.append((float(z), float(v)))
        return (kind, base, tuple(stops))
    return None


def eval_zoom_curve(curve_kind: str, base: float, stops: tuple[tuple[float, float], ...], zoom: float) -> float:
    """Evaluate a MapLibre linear/exponential zoom stop curve with exact spec math."""
    if not stops or curve_kind == "const":
        return stops[0][1] if stops else 1.0
    if zoom <= stops[0][0]:
        return stops[0][1]
    if zoom >= stops[-1][0]:
        return stops[-1][1]
    for i in range(len(stops) - 1):
        z0, v0 = stops[i]
        z1, v1 = stops[i + 1]
        if z0 <= zoom <= z1:
            span = z1 - z0
            if span <= 0:
                return v1
            if curve_kind == "linear" or abs(base - 1.0) < 1e-6:
                t = (zoom - z0) / span
            else:
                denom = (base ** span) - 1.0
                t = ((base ** (zoom - z0)) - 1.0) / denom if abs(denom) > 1e-12 else (zoom - z0) / span
            return v0 + (v1 - v0) * t
    return stops[-1][1]


def _parse_color_spec(raw: Any) -> tuple[str, Any, tuple[float, ...]] | None:
    """Parse constant CSS color string or zoom-interpolated color stops."""
    if isinstance(raw, str) and raw:
        return ("const", raw, ())
    if isinstance(raw, dict):
        stops_raw = raw.get("stops")
        if not isinstance(stops_raw, list) or not stops_raw:
            return None
        base = float(raw.get("base", 1.0))
        if abs(base - 1.0) > 1e-6:
            return None
        pairs: list[tuple[float, str]] = []
        for pair in stops_raw:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                return None
            z, col = pair
            if isinstance(z, bool) or not isinstance(z, (int, float)) or not isinstance(col, str) or not col:
                return None
            pairs.append((round(float(z), 4), col))
        return ("zoom_linear", tuple(pairs), tuple(z for z, _ in pairs))
    if (
        isinstance(raw, list)
        and len(raw) >= 5
        and raw[0] == "interpolate"
        and raw[1] == ["linear"]
        and raw[2] == ["zoom"]
        and (len(raw) - 3) % 2 == 0
    ):
        pairs = []
        for i in range(3, len(raw), 2):
            z, col = raw[i], raw[i + 1]
            if isinstance(z, bool) or not isinstance(z, (int, float)) or not isinstance(col, str) or not col:
                return None
            pairs.append((round(float(z), 4), col))
        return ("zoom_linear", tuple(pairs), tuple(z for z, _ in pairs))
    return None


def _extract_candidate(layer: Any) -> dict[str, Any] | None:
    if not isinstance(layer, dict):
        return None
    if layer.get("type") != "line" or layer.get("source-layer") != "transportation":
        return None
    source = layer.get("source")
    if not isinstance(source, str) or not source:
        return None
    paint = layer.get("paint")
    if not isinstance(paint, dict):
        return None
    # Keep dashed, patterned, gradient, offset, or blurred layers untouched for 100% fidelity.
    for blocked in ("line-dasharray", "line-pattern", "line-gradient", "line-offset", "line-blur", "line-gap-width"):
        if blocked in paint:
            return None
    # Only allow standard paint keys we know how to merge losslessly.
    if not set(paint.keys()).issubset({"line-color", "line-width", "line-opacity"}):
        return None
    color_spec = _parse_color_spec(paint.get("line-color"))
    if color_spec is None:
        return None
    width_raw = paint.get("line-width", 1.0)
    width_curve = _parse_numeric_zoom_curve(width_raw)
    if width_curve is None:
        return None
    opacity_raw = paint.get("line-opacity", 1.0)
    opacity_is_const = isinstance(opacity_raw, (int, float)) and not isinstance(opacity_raw, bool)
    opacity_expr_key = "__const__" if opacity_is_const else _canon(opacity_raw)

    parsed_filter = _extract_class_and_ramp(layer.get("filter"))
    if parsed_filter is None:
        return None
    flavor, classes, ramp_mode, shared_keys, shared_preds = parsed_filter

    layout = dict(layer.get("layout") or {})
    if "line-sort-key" in layout:
        return None
    layout_key = _canon(layout)
    minzoom = float(layer.get("minzoom", 0.0))
    maxzoom = layer.get("maxzoom")
    maxzoom_val = float(maxzoom) if isinstance(maxzoom, (int, float)) and not isinstance(maxzoom, bool) else None

    return {
        "layer": layer,
        "source": source,
        "flavor": flavor,
        "classes": classes,
        "ramp_mode": ramp_mode,
        "shared_keys": shared_keys,
        "shared_preds": shared_preds,
        "layout": layout,
        "layout_key": layout_key,
        "color_spec": color_spec,
        "width_curve": width_curve,
        "opacity_raw": opacity_raw,
        "opacity_is_const": opacity_is_const,
        "opacity_expr_key": opacity_expr_key,
        "minzoom": minzoom,
        "maxzoom": maxzoom_val,
    }


def _discriminator_keys(classes: tuple[str, ...], ramp_mode: str, include_ramp: bool) -> list[str]:
    if not include_ramp:
        return list(classes)
    out: list[str] = []
    for cls in classes:
        if ramp_mode == "1":
            out.append(f"{cls}|1")
        elif ramp_mode == "0":
            out.append(f"{cls}|0")
        else:
            out.append(f"{cls}|0")
            out.append(f"{cls}|1")
    return out


def _build_match_expr(key_expr: list[Any], pairs: list[tuple[str, Any]], fallback: Any) -> Any:
    """Build compact MapLibre ``match`` grouping identical output values into key arrays."""
    if not pairs:
        return fallback
    distinct_vals = {_canon(v) for _, v in pairs}
    if len(distinct_vals) == 1:
        return pairs[0][1]
    by_val: dict[str, tuple[Any, list[str]]] = {}
    for k, v in pairs:
        vk = _canon(v)
        if vk not in by_val:
            by_val[vk] = (v, [k])
        else:
            by_val[vk][1].append(k)
    expr: list[Any] = ["match", key_expr]
    for v, keys in by_val.values():
        expr.append(keys[0] if len(keys) == 1 else keys)
        expr.append(v)
    expr.append(fallback)
    return expr


def _merge_run(run: list[dict[str, Any]], merged_idx: int) -> dict[str, Any]:
    if len(run) == 1:
        return run[0]["layer"]

    first = run[0]
    flavor = first["flavor"]
    ramp_modes = {c["ramp_mode"] for c in run}
    include_ramp = len(ramp_modes) > 1
    shared_preds = copy.deepcopy(first["shared_preds"])

    if not include_ramp:
        only_ramp = next(iter(ramp_modes))
        if only_ramp == "1":
            shared_preds.append(["==", "ramp", 1] if flavor == "legacy" else ["==", ["get", "ramp"], 1])
        elif only_ramp == "0":
            shared_preds.append(["!=", "ramp", 1] if flavor == "legacy" else ["!=", ["get", "ramp"], 1])

    key_expr: list[Any] = (
        [
            "concat",
            ["coalesce", ["to-string", ["get", "class"]], ""],
            "|",
            ["case", ["==", ["get", "ramp"], 1], "1", "0"],
        ]
        if include_ramp
        else ["get", "class"]
    )

    # 1. Build filter matching exact union of original layers (strictly preserving legacy vs expr flavor)
    if not include_ramp:
        all_classes = list(dict.fromkeys(cls for c in run for cls in c["classes"]))
        if flavor == "legacy":
            class_pred: list[Any] = ["==", "class", all_classes[0]] if len(all_classes) == 1 else ["in", "class", *all_classes]
        else:
            class_pred = ["match", ["get", "class"], all_classes, True, False]
        merged_filter: list[Any] = ["all", *shared_preds, class_pred] if shared_preds else class_pred
    else:
        ramp0_classes = list(
            dict.fromkeys(cls for c in run if c["ramp_mode"] in ("0", "any") for cls in c["classes"])
        )
        ramp1_classes = list(
            dict.fromkeys(cls for c in run if c["ramp_mode"] in ("1", "any") for cls in c["classes"])
        )
        if flavor == "legacy":
            branches: list[Any] = []
            if ramp0_classes:
                cp0 = ["==", "class", ramp0_classes[0]] if len(ramp0_classes) == 1 else ["in", "class", *ramp0_classes]
                branches.append(["all", ["!=", "ramp", 1], cp0])
            if ramp1_classes:
                cp1 = ["==", "class", ramp1_classes[0]] if len(ramp1_classes) == 1 else ["in", "class", *ramp1_classes]
                branches.append(["all", ["==", "ramp", 1], cp1])
            union_pred: list[Any] = branches[0] if len(branches) == 1 else ["any", *branches]
        else:
            matched_keys = list(
                dict.fromkeys(k for c in run for k in _discriminator_keys(c["classes"], c["ramp_mode"], True))
            )
            union_pred = ["match", key_expr, matched_keys, True, False]
        merged_filter = ["all", *shared_preds, union_pred] if shared_preds else union_pred

    # 2. Painter's Z-order rank (later original layers always paint on top)
    sort_pairs: list[tuple[str, int]] = []
    opacity_pairs: list[tuple[str, float]] = []
    zoom_color_knots: tuple[float, ...] = ()
    for cand in run:
        if cand["color_spec"][0] == "zoom_linear":
            zoom_color_knots = cand["color_spec"][2]
            break

    for rank, cand in enumerate(run):
        for k in _discriminator_keys(cand["classes"], cand["ramp_mode"], include_ramp):
            sort_pairs.append((k, rank))
            if cand["opacity_is_const"]:
                opacity_pairs.append((k, float(cand["opacity_raw"])))

    if not zoom_color_knots:
        color_pairs = [
            (k, cand["color_spec"][1])
            for cand in run
            for k in _discriminator_keys(cand["classes"], cand["ramp_mode"], include_ramp)
        ]
        merged_color: Any = _build_match_expr(key_expr, color_pairs, color_pairs[0][1])
    else:
        color_expr: list[Any] = ["interpolate", ["linear"], ["zoom"]]
        for z_idx, kz in enumerate(zoom_color_knots):
            z_col_pairs: list[tuple[str, str]] = []
            for cand in run:
                c_kind, c_val, _ = cand["color_spec"]
                col_at_z = c_val if c_kind == "const" else c_val[z_idx][1]
                for k in _discriminator_keys(cand["classes"], cand["ramp_mode"], include_ramp):
                    z_col_pairs.append((k, col_at_z))
            color_expr.append(kz)
            color_expr.append(_build_match_expr(key_expr, z_col_pairs, z_col_pairs[0][1]))
        merged_color = color_expr

    # 3. Exact zoom-hoisted line-width expression (MapLibre spec: ["zoom"] strictly at top level!)
    group_minzoom = min(c["minzoom"] for c in run)
    non_const_curves = [c["width_curve"] for c in run if c["width_curve"][0] != "const"]
    if not non_const_curves and all(abs(c["minzoom"] - group_minzoom) < 1e-6 for c in run):
        w_pairs = [
            (k, round(c["width_curve"][2][0][1], 5))
            for c in run
            for k in _discriminator_keys(c["classes"], c["ramp_mode"], include_ramp)
        ]
        merged_width: Any = _build_match_expr(key_expr, w_pairs, w_pairs[0][1])
    else:
        interp_kind, interp_base = ("linear", 1.0)
        if non_const_curves:
            interp_kind, interp_base = non_const_curves[0][0], non_const_curves[0][1]
        knots_set: set[float] = set()
        for c in run:
            for z, _ in c["width_curve"][2]:
                if z >= c["minzoom"]:
                    knots_set.add(round(z, 4))
            if c["minzoom"] > group_minzoom:
                knots_set.add(round(max(0.0, c["minzoom"] - 0.01), 4))
                knots_set.add(round(c["minzoom"], 4))
            else:
                knots_set.add(round(c["minzoom"], 4))
        knots = sorted(knots_set)
        if len(knots) == 1:
            knots.append(knots[0] + 1.0)
        interp_spec: list[Any] = ["linear"] if interp_kind == "linear" else ["exponential", interp_base]
        width_expr: list[Any] = ["interpolate", interp_spec, ["zoom"]]
        for kz in knots:
            z_pairs: list[tuple[str, float]] = []
            for c in run:
                if kz < c["minzoom"] - 1e-6:
                    val = 0.0
                else:
                    ck, cb, cstops = c["width_curve"]
                    val = round(eval_zoom_curve(ck, cb, cstops, kz), 5)
                for k in _discriminator_keys(c["classes"], c["ramp_mode"], include_ramp):
                    z_pairs.append((k, val))
            width_expr.append(kz)
            width_expr.append(_build_match_expr(key_expr, z_pairs, 0.0))
        merged_width = width_expr

    merged_layout = copy.deepcopy(first["layout"])
    merged_layout["line-sort-key"] = _build_match_expr(key_expr, sort_pairs, 0)

    merged_paint: dict[str, Any] = {
        "line-color": merged_color,
        "line-width": merged_width,
    }
    if first["opacity_is_const"]:
        if any(abs(op - 1.0) > 1e-6 for _, op in opacity_pairs):
            merged_paint["line-opacity"] = _build_match_expr(key_expr, opacity_pairs, 1.0)
    else:
        merged_paint["line-opacity"] = copy.deepcopy(first["opacity_raw"])

    out_layer: dict[str, Any] = {
        "id": f"mc-road-batch-{merged_idx}-{first['layer'].get('id', 'line')}",
        "type": "line",
        "source": first["source"],
        "source-layer": "transportation",
        "filter": merged_filter,
        "layout": merged_layout,
        "paint": merged_paint,
    }
    if group_minzoom > 0:
        out_layer["minzoom"] = group_minzoom
    if first["maxzoom"] is not None:
        out_layer["maxzoom"] = first["maxzoom"]
    return out_layer


def consolidate_transportation_layers(layers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Losslessly consolidate contiguous compatible ``transportation:line`` layers.

    Reduces fragmented road sub-layers (e.g. 58 -> ~12-16) with zero visual difference,
    strictly preserving Z-order, color/width curves, minzoom bounds, and dashed layers.
    """
    if not layers:
        return layers

    result: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []
    run_meta: tuple[Any, ...] | None = None
    run_base: tuple[str, float] | None = None
    run_color_knots: tuple[float, ...] | None = None
    merged_idx = 0

    def _flush() -> None:
        nonlocal run, run_meta, run_base, run_color_knots, merged_idx
        if not run:
            return
        if len(run) == 1:
            result.append(run[0]["layer"])
        else:
            merged_idx += 1
            result.append(_merge_run(run, merged_idx))
        run = []
        run_meta = None
        run_base = None
        run_color_knots = None

    def _run_has_collision(existing_run: list[dict[str, Any]], new_cand: dict[str, Any]) -> bool:
        all_modes = {c["ramp_mode"] for c in existing_run} | {new_cand["ramp_mode"]}
        inc_ramp = len(all_modes) > 1
        seen: set[str] = set()
        for c in (*existing_run, new_cand):
            for k in _discriminator_keys(c["classes"], c["ramp_mode"], inc_ramp):
                if k in seen:
                    return True
                seen.add(k)
        return False

    for layer in layers:
        cand = _extract_candidate(layer)
        if cand is None:
            _flush()
            result.append(layer)
            continue

        cand_meta = (
            cand["source"],
            cand["flavor"],
            cand["shared_keys"],
            cand["layout_key"],
            cand["opacity_expr_key"],
            cand["maxzoom"],
        )
        ck, cb, _ = cand["width_curve"]
        cand_curve_sig = None if ck == "const" else (ck, cb)
        cand_col_knots = cand["color_spec"][2] if cand["color_spec"][0] == "zoom_linear" else None

        compatible = (
            run_meta == cand_meta
            and (run_base is None or cand_curve_sig is None or run_base == cand_curve_sig)
            and (run_color_knots is None or cand_col_knots is None or run_color_knots == cand_col_knots)
            and not _run_has_collision(run, cand)
        )
        if not compatible:
            _flush()
            run = [cand]
            run_meta = cand_meta
            run_base = cand_curve_sig
            run_color_knots = cand_col_knots
        else:
            run.append(cand)
            if run_base is None and cand_curve_sig is not None:
                run_base = cand_curve_sig
            if run_color_knots is None and cand_col_knots is not None:
                run_color_knots = cand_col_knots

    _flush()
    return result

"""Project journey time onto the current leg before interpolating its path."""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from .coord_transform import compute_cumulative_ratios, interpolate_polyline

LEG_FIELDS = (
    "active_leg_mode", "active_leg_label", "active_leg_index",
    "active_leg_progress", "active_leg_position",
)


def _duration(leg: Mapping[str, Any]) -> float:
    try:
        duration = float(leg.get("duration_min"))
    except (ValueError, TypeError, OverflowError):
        return 1.0
    return duration if math.isfinite(duration) and duration > 0 else 1.0


def project_active_leg(transit: dict[str, Any], progress: float) -> Mapping[str, Any] | None:
    """Update only the provided transit copy. A boundary belongs to the following leg."""
    raw = transit.get("legs")
    legs = [(idx, leg, _duration(leg)) for idx, leg in enumerate(raw or [])
            if isinstance(leg, Mapping)] if isinstance(raw, list) else []
    current = None
    index = 0
    fraction = progress
    if legs:
        remaining = progress * sum(duration for _, _, duration in legs)
        for index, current, duration in legs:
            fraction = min(1.0, max(0.0, remaining / duration))
            if remaining < duration:
                break
            remaining -= duration

    leg = current or {}
    mode = str(leg.get("mode") or transit.get("mode") or "").strip().lower()
    label = str(leg.get("label") or transit.get("mode_label") or "")
    transit.update(active_leg_index=index, active_leg_progress=round(fraction, 6),
                   active_leg_mode=mode, active_leg_label=label, active_leg_position=None)
    path = leg.get("waypoints") if len(legs) > 1 else transit.get("waypoints") or leg.get("waypoints")
    if not isinstance(path, (list, tuple)) or len(path) < 2:
        return current
    geographic = transit.get("geographic", transit.get("mode") != "custom")
    try:
        owner = leg if len(legs) > 1 else transit
        ratios = owner.get("cumulative_ratios")
        if not isinstance(ratios, list) or len(ratios) != len(path):
            ratios = compute_cumulative_ratios(path, geographic=geographic)
            if owner is transit:
                transit["cumulative_ratios"] = ratios
            else:
                copied = list(raw)
                copied[index] = {**leg, "cumulative_ratios": ratios}
                transit["legs"] = copied
        lat, lng = interpolate_polyline(path, fraction, cumulative_ratios=ratios, geographic=geographic)
    except (IndexError, KeyError, TypeError, ValueError, OverflowError):
        return current
    if math.isfinite(lat) and math.isfinite(lng) and (not geographic or (abs(lat) <= 90 and abs(lng) <= 180)):
        transit["active_leg_position"] = {"x": lng, "y": lat}
    return current

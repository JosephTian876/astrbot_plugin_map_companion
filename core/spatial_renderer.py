"""Fast pure-Python Pillow spatial snapshot renderer & RAM-only live canvas cache.

Pure ``core/`` module (ZERO browser/Playwright, ZERO disk writes for user frames!):
- ``VisionSnapshotCache``: bounded RAM-only TTL cache (max 256 KB JPEG, 60s TTL)
  storing live MapLibre or canvas frames posted via
  ``POST /api/vision/snapshot`` so the Bot sees the exact frame when WebUI is open.
- ``render_room_snapshot_jpeg``: ``<25ms`` Pillow renderer (768x512 JPEG <= 180 KB)
  synthesizing a crisp, warm annotated floorplan diagram of ANY IndoorSpace
  as Tier-B fallback when no live browser frame is cached.
- ``render_map_snapshot_jpeg``: ``<25ms`` Pillow renderer of the local world/map
  neighborhood (strictly respects ``fog_of_war`` and ``scope_kind == "group"``).
"""

from __future__ import annotations

import base64
import io
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .fog_of_war import is_place_discovered, resolve_discovered_place_ids
from .indoor_3d_schema import (
    DEFAULT_PALETTE,
    FURNITURE_CATALOG_V280,
    normalize_furniture_type,
    normalize_lighting,
    normalize_palette,
    normalize_render_mode,
)
from .world_models import (
    DEFAULT_VIEWBOX_H,
    DEFAULT_VIEWBOX_W,
    IndoorSpace,
    PlaceNode,
    PresenceState,
    RoomSpec,
    TransitEdge,
    World,
)

DEFAULT_RENDER_WIDTH = 768
DEFAULT_RENDER_HEIGHT = 512
MAX_RENDERED_JPEG_BYTES = 180 * 1024
MAX_CACHED_SNAPSHOT_BYTES = 256 * 1024
DEFAULT_SNAPSHOT_TTL_SECONDS = 60.0
DEFAULT_SNAPSHOT_CACHE_ENTRIES = 16

VALID_SNAPSHOT_TARGETS: frozenset[str] = frozenset({"room", "map"})


def normalize_snapshot_target(raw: Any, *, kind: Any = None) -> str:
    """Normalize snapshot cache bucket key: ``room | map``."""
    raw_kind = str(kind or "").strip().lower().replace("-", "_")
    raw_tgt = str(raw or "").strip().lower().replace("-", "_")
    for cand in (raw_kind, raw_tgt):
        if cand in VALID_SNAPSHOT_TARGETS:
            return cand
    return "room"


# ---------------------------------------------- RAM-Only Live Snapshot Cache


@dataclass
class CachedSnapshot:
    jpeg_bytes: bytes
    target: str
    captured_at: float
    expires_at: float
    width: int = 0
    height: int = 0
    room_id: str = ""
    place_id: str = ""
    source: str = "live_webgl"
    owner_id: str = ""
    layout_rev: int = 0
    world_revision: int = 0


class VisionSnapshotCache:
    """RAM-only bounded LRU + TTL cache for live WebGL2/MapLibre snapshots (zero disk writes)."""

    def __init__(
        self,
        *,
        max_entries: int = DEFAULT_SNAPSHOT_CACHE_ENTRIES,
        max_bytes: int = MAX_CACHED_SNAPSHOT_BYTES,
        ttl_seconds: float = DEFAULT_SNAPSHOT_TTL_SECONDS,
    ) -> None:
        self._max_entries = max(4, int(max_entries))
        self._max_bytes = max(32 * 1024, int(max_bytes))
        self._ttl_seconds = max(5.0, float(ttl_seconds))
        self._lock = threading.RLock()
        self._entries: OrderedDict[tuple[str, str, str], CachedSnapshot] = OrderedDict()

    def _evict_expired_locked(self, now: float) -> None:
        expired = [k for k, v in self._entries.items() if v.expires_at <= now]
        for k in expired:
            self._entries.pop(k, None)

    @staticmethod
    def _coerce_jpeg(raw_bytes: bytes, *, max_bytes: int, max_width: int = 768) -> tuple[bytes, int, int]:
        if not raw_bytes:
            raise ValueError("快照数据为空。")
        with Image.open(io.BytesIO(raw_bytes)) as img:
            rgb = img.convert("RGB")
            w, h = rgb.size
            if w > max_width:
                nh = max(1, int(round(h * (max_width / float(w)))))
                rgb = rgb.resize((max_width, nh), Image.Resampling.BILINEAR)
                w, h = rgb.size
            for quality in (82, 72, 60, 48):
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=quality, optimize=False)
                out = buf.getvalue()
                if len(out) <= max_bytes:
                    return out, w, h
            # Hard resize fallback if extremely noisy
            rgb = rgb.resize((max(1, w // 2), max(1, h // 2)), Image.Resampling.BILINEAR)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=55, optimize=False)
            out = buf.getvalue()
            if len(out) > max_bytes:
                raise ValueError("快照压缩后仍超出 256 KB 上限。")
            return out, rgb.size[0], rgb.size[1]

    def put(
        self,
        *,
        role_id: str,
        world_id: str,
        target: str = "room",
        kind: str = "",
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        room_id: str = "",
        place_id: str = "",
        source: str = "live_webgl",
        owner_id: str = "",
        layout_rev: int = 0,
        world_revision: int = 0,
        ttl_seconds: float | None = None,
    ) -> dict[str, Any]:
        payload = raw_bytes
        if payload is None:
            encoded = str(data_url or base64_str or "").strip()
            if encoded.startswith("data:") and "," in encoded:
                encoded = encoded.split(",", 1)[1]
            if not encoded:
                raise ValueError("缺少快照图片数据（data_url / base64）。")
            try:
                payload = base64.b64decode(encoded, validate=False)
            except Exception as exc:
                raise ValueError(f"快照 base64 解码失败：{exc}") from exc
        if len(payload) > 4 * 1024 * 1024:
            raise ValueError("上传快照原始大小超过 4 MB 上限。")

        jpeg_bytes, w, h = self._coerce_jpeg(payload, max_bytes=self._max_bytes)
        tgt = normalize_snapshot_target(target, kind=kind)
        key = (str(role_id or "companion"), str(world_id or "default"), tgt)
        now = time.monotonic()
        eff_ttl = max(5.0, min(300.0, float(ttl_seconds or self._ttl_seconds)))
        entry = CachedSnapshot(
            jpeg_bytes=jpeg_bytes,
            target=tgt,
            captured_at=now,
            expires_at=now + eff_ttl,
            width=w,
            height=h,
            room_id=str(room_id or ""),
            place_id=str(place_id or ""),
            owner_id=owner_id, layout_rev=layout_rev, world_revision=world_revision,
            source=str(source or "live_webgl")[:32],
        )
        with self._lock:
            self._evict_expired_locked(now)
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return {
            "cached": True,
            "target": tgt,
            "kind": tgt,
            "bytes": len(jpeg_bytes),
            "width": w,
            "height": h,
            "ttl_seconds": eff_ttl,
            "storage": "ram_only",
        }

    def get(
        self,
        *,
        role_id: str,
        world_id: str,
        target: str = "room",
        kind: str = "",
    ) -> CachedSnapshot | None:
        tgt = normalize_snapshot_target(target, kind=kind)
        key = (str(role_id or "companion"), str(world_id or "default"), tgt)
        now = time.monotonic()
        with self._lock:
            self._evict_expired_locked(now)
            entry = self._entries.get(key)
            if entry is None or entry.expires_at <= now:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return entry

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    @property
    def size(self) -> int:
        with self._lock:
            self._evict_expired_locked(time.monotonic())
            return len(self._entries)


# ---------------------------------------------- Color & Font Helpers


def _hex_rgb(hex_str: str, fallback: tuple[int, int, int] = (230, 220, 205)) -> tuple[int, int, int]:
    s = str(hex_str or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except ValueError:
            pass
    return fallback


def _blend(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    tt = max(0.0, min(1.0, float(t)))
    return (
        int(round(c1[0] * (1.0 - tt) + c2[0] * tt)),
        int(round(c1[1] * (1.0 - tt) + c2[1] * tt)),
        int(round(c1[2] * (1.0 - tt) + c2[2] * tt)),
    )


def _shade(c: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return (
        max(0, min(255, int(round(c[0] * factor)))),
        max(0, min(255, int(round(c[1] * factor)))),
        max(0, min(255, int(round(c[2] * factor)))),
    )


_CACHED_FONT: Any = None


def _get_font() -> Any:
    global _CACHED_FONT
    if _CACHED_FONT is None:
        _CACHED_FONT = ImageFont.load_default()
    return _CACHED_FONT


def _ascii_safe_label(text: str, fallback: str = "", max_len: int = 16) -> str:
    """Keep crisp ASCII label for Pillow default bitmap font (avoids missing glyph boxes)."""
    raw = str(text or "").strip()
    ascii_only = "".join(ch for ch in raw if 32 <= ord(ch) < 127).strip()
    chosen = ascii_only if ascii_only else (fallback or "item")
    return chosen[:max_len]


def _encode_jpeg_bounded(img: Image.Image, max_bytes: int = MAX_RENDERED_JPEG_BYTES) -> bytes:
    rgb = img.convert("RGB")
    for quality in (82, 74, 64, 52):
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=False)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data
    while rgb.width > 1 or rgb.height > 1:
        rgb = rgb.resize((max(1, rgb.width * 3 // 4), max(1, rgb.height * 3 // 4)), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=60, optimize=False)
        if buf.tell() <= max_bytes:
            return buf.getvalue()
    raise ValueError("画面无法压缩到允许的大小。")


# ------------------------------------ Tier-B Fast Room & Voxel Renderer


def _draw_floor_pattern(
    draw: ImageDraw.ImageDraw,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    flooring: str,
    base_rgb: tuple[int, int, int],
) -> None:
    draw.rectangle((x0, y0, x1, y1), fill=base_rgb)
    line_rgb = _shade(base_rgb, 0.88)
    if flooring in ("oak_plank", "herringbone"):
        step = 14
        for py in range(y0 + step, y1, step):
            draw.line((x0, py, x1, py), fill=line_rgb, width=1)
        if flooring == "herringbone":
            for px in range(x0 + 18, x1, 24):
                draw.line((px, y0, px, y1), fill=_shade(base_rgb, 0.93), width=1)
    elif flooring == "tatami":
        draw.rectangle((x0 + 3, y0 + 3, x1 - 3, y1 - 3), outline=_shade(base_rgb, 0.72), width=2)
        mid_x = (x0 + x1) // 2
        mid_y = (y0 + y1) // 2
        draw.line((mid_x, y0 + 3, mid_x, y1 - 3), fill=_shade(base_rgb, 0.75), width=2)
        draw.line((x0 + 3, mid_y, x1 - 3, mid_y), fill=_shade(base_rgb, 0.75), width=2)
    elif flooring in ("slate_tile", "terrazzo"):
        step = 20
        for px in range(x0 + step, x1, step):
            draw.line((px, y0, px, y1), fill=line_rgb, width=1)
        for py in range(y0 + step, y1, step):
            draw.line((x0, py, x1, py), fill=line_rgb, width=1)
    elif flooring == "woven_rug":
        draw.rectangle((x0 + 6, y0 + 6, x1 - 6, y1 - 6), outline=_shade(base_rgb, 0.82), width=2)


def _draw_furniture_item(
    draw: ImageDraw.ImageDraw,
    item: Mapping[str, Any],
    *,
    sx: float,
    sy: float,
    ox: float,
    oy: float,
    palette: Mapping[str, str],
    lamps_on: bool,
    font: Any,
) -> None:
    ftype = normalize_furniture_type(item.get("type"))
    spec = FURNITURE_CATALOG_V280[ftype]
    x0 = int(round(ox + float(item.get("x", 0.0)) * sx))
    y0 = int(round(oy + float(item.get("y", 0.0)) * sy))
    x1 = int(round(ox + (float(item.get("x", 0.0)) + float(item.get("w", spec["w"]))) * sx))
    y1 = int(round(oy + (float(item.get("y", 0.0)) + float(item.get("h", spec["h"]))) * sy))
    x1 = max(x0 + 8, x1)
    y1 = max(y0 + 8, y1)

    base_rgb = _hex_rgb(spec["color"])
    if spec["category"] in ("living", "bedroom") and ftype in ("sofa", "l_sofa", "armchair", "rug"):
        base_rgb = _blend(base_rgb, _hex_rgb(palette.get("fabric", DEFAULT_PALETTE["fabric"])), 0.35)
    elif spec["category"] in ("study", "dining"):
        base_rgb = _blend(base_rgb, _hex_rgb(palette.get("wood", DEFAULT_PALETTE["wood"])), 0.35)

    surface = str(item.get("surface") or spec["surface"])
    # Contact drop shadow (skip for flat rugs)
    if surface != "rug":
        draw.rectangle((x0 + 3, y0 + 3, x1 + 3, y1 + 3), fill=(52, 44, 38))

    # Warm lamp glow ring
    is_light = ftype in ("lamp", "floor_lamp", "desk_lamp", "fairy_lights", "fireplace", "street_lamp")
    if is_light and lamps_on:
        glow_rgb = _hex_rgb(palette.get("glow", DEFAULT_PALETTE["glow"]))
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        rad = max(16, (x1 - x0 + y1 - y0) // 2)
        draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=glow_rgb, width=2)

    # Category-aware architectural glyph
    outline_rgb = _shade(base_rgb, 0.55)
    if ftype in ("plant", "potted_plant", "monstera", "bonsai", "hanging_plant", "sakura_tree", "pine_tree"):
        draw.ellipse((x0, y0, x1, y1), fill=base_rgb, outline=outline_rgb, width=2)
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        r = max(3, min(x1 - x0, y1 - y0) // 4)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=_shade(base_rgb, 1.18))
    elif ftype in ("round_table", "cafe_table", "fountain", "pond"):
        draw.ellipse((x0, y0, x1, y1), fill=base_rgb, outline=outline_rgb, width=2)
    else:
        draw.rectangle((x0, y0, x1, y1), fill=base_rgb, outline=outline_rgb, width=2)
        # Detail accent: pillows on beds, keys on pianos, cushion seam on sofas
        if ftype in ("bed", "double_bed", "bunk_bed"):
            ph = max(6, (y1 - y0) // 4)
            draw.rectangle((x0 + 4, y0 + 3, x1 - 4, y0 + ph + 3), fill=(248, 244, 238), outline=outline_rgb, width=1)
        elif ftype in ("piano", "grand_piano", "upright_piano"):
            kh = max(5, (y1 - y0) // 4)
            draw.rectangle((x0 + 4, y1 - kh - 2, x1 - 4, y1 - 2), fill=(246, 246, 244), outline=(40, 40, 40), width=1)
        elif ftype in ("sofa", "l_sofa"):
            bh = max(6, (y1 - y0) // 3)
            draw.rectangle((x0 + 2, y0 + 2, x1 - 2, y0 + bh), fill=_shade(base_rgb, 0.82))

    # Concise legible ASCII label + U/B owner dot
    owner = str(item.get("placed_by") or "user").lower()
    badge_color = (232, 134, 62) if owner == "bot" else (78, 136, 178)
    draw.ellipse((x1 - 7, y0 + 2, x1 - 2, y0 + 7), fill=badge_color)

    if (x1 - x0) >= 24 and (y1 - y0) >= 14:
        tag = _ascii_safe_label(spec["en"], fallback=ftype, max_len=12)
        draw.text((x0 + 3, y0 + 2), tag, fill=(32, 26, 22), font=font)


def render_room_snapshot_jpeg(
    space: IndoorSpace,
    *,
    room_id: str | None = None,
    presence: PresenceState | None = None,
    solar_phase: str = "afternoon",
    scope_kind: str = "private",
    width: int = DEFAULT_RENDER_WIDTH,
    height: int = DEFAULT_RENDER_HEIGHT,
) -> bytes:
    """Render an annotated 768x512 JPEG dollhouse visual of ANY 2D/3D/voxel IndoorSpace (<25ms)."""
    w = max(320, min(1024, int(width)))
    h = max(240, min(768, int(height)))
    palette = normalize_palette(getattr(space, "palette", None), house_style=getattr(space, "house_style", ""))
    lighting = normalize_lighting(getattr(space, "lighting", None))
    render_mode = normalize_render_mode(getattr(space, "render_mode", "3d"))
    lamps_on = bool(lighting.get("lamps_on", True))
    curtain_open = bool(lighting.get("curtain_open", True))

    # Background ambient tint driven by lighting preset & solar_phase
    ambient_preset = str(lighting.get("ambient_preset") or "auto")
    is_night = ambient_preset in ("night_warm", "moonlight") or (
        ambient_preset == "auto" and solar_phase in ("night", "blue_hour")
    )
    wall_rgb = _hex_rgb(palette["wall"])
    floor_base_rgb = _hex_rgb(palette["floor"])
    glow_rgb = _hex_rgb(palette["glow"])
    bg_rgb = _blend((24, 30, 44), wall_rgb, 0.22) if is_night else _blend((246, 241, 232), wall_rgb, 0.45)

    img = Image.new("RGB", (w, h), bg_rgb)
    draw = ImageDraw.Draw(img)
    font = _get_font()

    # Header bar
    header_h = 34
    header_bg = (36, 40, 52) if is_night else (68, 56, 46)
    draw.rectangle((0, 0, w, header_h), fill=header_bg)
    active_room = space.find_room(room_id) if room_id else None
    if active_room is None and presence is not None and presence.room_id:
        active_room = space.find_room(presence.room_id)
    if active_room is None and space.rooms:
        active_room = space.rooms[0]

    header_title = (
        f"ROOM VIEW | mode={render_mode.upper()} | rev={getattr(space, 'layout_rev', 1)} "
        f"| style={getattr(space, 'house_style', '') or space.theme} "
        f"| light={ambient_preset} lamps={'ON' if lamps_on else 'OFF'}"
    )
    draw.text((12, 10), header_title[:105], fill=(248, 244, 234), font=font)

    # Viewport transform from 640x440 world space to canvas with crisp margin
    pad_x, pad_top, pad_bot = 26, header_h + 16, 28
    avail_w = w - pad_x * 2
    avail_h = h - pad_top - pad_bot
    try:
        vx, vy, vw, vh = map(float, space.viewbox.split())
        if min(vw, vh) <= 0 or not all(math.isfinite(v) for v in (vx, vy, vw, vh)):
            raise ValueError
    except (ValueError, AttributeError):
        vx, vy, vw, vh = 0.0, 0.0, DEFAULT_VIEWBOX_W, DEFAULT_VIEWBOX_H
    scale = min(avail_w / vw, avail_h / vh)
    ox = pad_x + (avail_w - vw * scale) * 0.5 - vx * scale
    oy = pad_top + (avail_h - vh * scale) * 0.5 - vy * scale

    # Active floor rooms (show all rooms on active room's floor)
    target_floor_id = active_room.floor_id if active_room is not None else "F1"
    rooms_on_floor = [rm for rm in space.rooms if rm.floor_id == target_floor_id] or list(space.rooms)

    # 1. Draw architectural floor slabs + cutaway walls + windows + doors
    for rm in rooms_on_floor:
        rx0 = int(round(ox + rm.x * scale))
        ry0 = int(round(oy + rm.y * scale))
        rx1 = int(round(ox + (rm.x + rm.w) * scale))
        ry1 = int(round(oy + (rm.y + rm.h) * scale))

        rm_palette = normalize_palette(rm.palette or palette, house_style=space.house_style)
        rm_floor_rgb = _hex_rgb(rm_palette["floor"], floor_base_rgb)
        if is_night:
            rm_floor_rgb = _blend(rm_floor_rgb, glow_rgb if lamps_on else (30, 36, 52), 0.25)

        # Cutaway 3D wall extrusion drop shadow
        draw.rectangle((rx0 - 4, ry0 - 6, rx1 + 5, ry1 + 6), fill=_shade(wall_rgb, 0.55 if is_night else 0.72))
        _draw_floor_pattern(draw, rx0, ry0, rx1, ry1, rm.flooring, rm_floor_rgb)

        # Highlight active room border
        wall_stroke = _hex_rgb(palette["accent"]) if (active_room and rm.room_id == active_room.room_id) else _shade(wall_rgb, 0.45)
        draw.rectangle((rx0, ry0, rx1, ry1), outline=wall_stroke, width=3)

        # Windows with sunlight shafts when curtain_open
        for win in rm.windows[:6]:
            if not isinstance(win, Mapping):
                continue
            wx = int(round(ox + float(win.get("x", rm.x + 20)) * scale))
            wy = int(round(oy + float(win.get("y", rm.y)) * scale))
            ww = max(14, int(round(float(win.get("w", 72)) * scale)))
            side = str(win.get("side") or "top").lower()
            pane_color = (165, 215, 240) if curtain_open else (188, 178, 165)
            if side in ("top", "bottom"):
                draw.rectangle((wx, wy - 3, wx + ww, wy + 3), fill=pane_color, outline=(72, 92, 110), width=1)
                if curtain_open and not is_night:
                    shaft_y = wy + 36 if side == "top" else wy - 36
                    draw.line((wx + 4, wy + 4, wx + 12, shaft_y), fill=glow_rgb, width=2)
                    draw.line((wx + ww - 4, wy + 4, wx + ww - 12, shaft_y), fill=glow_rgb, width=2)
            else:
                draw.rectangle((wx - 3, wy, wx + 3, wy + ww), fill=pane_color, outline=(72, 92, 110), width=1)

        # Door arc
        if isinstance(rm.door, Mapping) and rm.door:
            dx = int(round(ox + float(rm.door.get("x", rm.x + rm.w * 0.5)) * scale))
            dy = int(round(oy + float(rm.door.get("y", rm.y + rm.h)) * scale))
            draw.ellipse((dx - 8, dy - 8, dx + 8, dy + 8), outline=(145, 110, 74), width=2)

        # Room tag in top-left corner
        rm_tag = _ascii_safe_label(rm.room_id, fallback=rm.kind, max_len=18)
        draw.text((rx0 + 6, ry0 + 4), f"[{rm_tag}]", fill=(56, 46, 38) if not is_night else (238, 232, 220), font=font)

        # 2. Draw rugs first, then floor/wall/tabletop furniture
        rugs = [f for f in rm.furniture if isinstance(f, Mapping) and str(f.get("surface") or "") == "rug" or str(f.get("type") or "") == "rug"]
        others = [f for f in rm.furniture if isinstance(f, Mapping) and f not in rugs]
        for f_item in rugs + others:
            _draw_furniture_item(
                draw,
                f_item,
                sx=scale,
                sy=scale,
                ox=ox,
                oy=oy,
                palette=rm_palette,
                lamps_on=lamps_on,
                font=font,
            )

    # 3. Draw companion & user presence markers
    if active_room is not None:
        ra = active_room.role_anchor or {"x": active_room.x + active_room.w * 0.5, "y": active_room.y + active_room.h * 0.5}
        cx = int(round(ox + float(ra.get("x", 0)) * scale))
        cy = int(round(oy + float(ra.get("y", 0)) * scale))
        draw.ellipse((cx - 12, cy - 12, cx + 12, cy + 12), fill=(244, 178, 86), outline=(255, 250, 240), width=2)
        draw.text((cx - 9, cy - 5), "BOT", fill=(42, 26, 12), font=font)

        if presence is not None and bool(presence.co_present) and str(scope_kind or "private").lower() != "group":
            ua = active_room.user_anchor or {"x": float(ra.get("x", 0)) + 34.0, "y": float(ra.get("y", 0)) + 12.0}
            ux = int(round(ox + float(ua.get("x", 0)) * scale))
            uy = int(round(oy + float(ua.get("y", 0)) * scale))
            draw.ellipse((ux - 11, uy - 11, ux + 11, uy + 11), fill=(96, 166, 224), outline=(255, 255, 255), width=2)
            draw.text((ux - 9, uy - 5), "YOU", fill=(255, 255, 255), font=font)

    # Footer legend
    draw.rectangle((0, h - 22, w, h), fill=header_bg)
    total_furn = sum(len(r.furniture) for r in rooms_on_floor)
    footer = f"Floor={target_floor_id} | Rooms={len(rooms_on_floor)} | Items={total_furn} | BlueDot=User OrangeDot=Bot"
    draw.text((12, h - 16), footer[:110], fill=(224, 218, 206), font=font)

    return _encode_jpeg_bounded(img, max_bytes=MAX_RENDERED_JPEG_BYTES)


# ------------------------------------ Tier-B Fast World/Map Neighborhood Renderer


def render_map_snapshot_jpeg(
    world: World,
    places: list[PlaceNode],
    edges: list[TransitEdge],
    presence: PresenceState,
    *,
    scope_kind: str = "private",
    distance_arc: Mapping[str, Any] | None = None,
    width: int = DEFAULT_RENDER_WIDTH,
    height: int = DEFAULT_RENDER_HEIGHT,
) -> bytes:
    """Render a crisp <25ms annotated neighborhood/world overview JPEG (fog & privacy safe)."""
    w = max(320, min(1024, int(width)))
    h = max(240, min(768, int(height)))
    is_group = str(scope_kind or "private").strip().lower() == "group"

    img = Image.new("RGB", (w, h), (242, 238, 228))
    draw = ImageDraw.Draw(img)
    font = _get_font()

    # Subtle cartographic grid
    for gx in range(32, w, 48):
        draw.line((gx, 36, gx, h - 24), fill=(228, 222, 210), width=1)
    for gy in range(48, h - 24, 48):
        draw.line((0, gy, w, gy), fill=(228, 222, 210), width=1)

    draw.rectangle((0, 0, w, 34), fill=(54, 62, 74))
    draw.text(
        (12, 10),
        f"WORLD MAP | mode={world.mode} | familiarity={world.world_familiarity} | places={len(places)}",
        fill=(246, 244, 238),
        font=font,
    )

    discovered_ids = resolve_discovered_place_ids(
        places,
        existing_ids=world.discovered_place_ids,
        current_place_id=presence.current_place_id,
    )

    # Project place coordinates onto canvas
    pad_x, pad_top, pad_bot = 56, 56, 48
    span_w = w - pad_x * 2
    span_h = h - pad_top - pad_bot

    pos_map: dict[str, tuple[int, int]] = {}
    if world.mode == "custom" or all(abs(p.lat) < 0.001 and abs(p.lng) < 0.001 for p in places):
        for p in places:
            px = int(round(pad_x + max(0.04, min(0.96, float(p.canvas_x))) * span_w))
            py = int(round(pad_top + max(0.04, min(0.96, float(p.canvas_y))) * span_h))
            pos_map[p.place_id] = (px, py)
    elif places:
        lats = [p.lat for p in places]
        lngs = [p.lng for p in places]
        min_lat, max_lat = min(lats), max(lats)
        min_lng, max_lng = min(lngs), max(lngs)
        d_lat = max(0.008, max_lat - min_lat)
        d_lng = max(0.008, max_lng - min_lng)
        for p in places:
            nx = (p.lng - min_lng) / d_lng
            ny = 1.0 - (p.lat - min_lat) / d_lat
            pos_map[p.place_id] = (
                int(round(pad_x + (0.08 + nx * 0.84) * span_w)),
                int(round(pad_top + (0.08 + ny * 0.84) * span_h)),
            )

    # Draw transit edges
    for edge in edges:
        p1 = pos_map.get(edge.from_place_id)
        p2 = pos_map.get(edge.to_place_id)
        if p1 and p2:
            draw.line((p1[0], p1[1], p2[0], p2[1]), fill=(154, 168, 182), width=2)

    # Draw active commute arc if commuting
    if presence.state == "commuting" and isinstance(presence.transit, Mapping):
        fp = pos_map.get(str(presence.transit.get("from_place_id") or ""))
        tp = pos_map.get(str(presence.transit.get("to_place_id") or ""))
        if fp and tp:
            draw.line((fp[0], fp[1], tp[0], tp[1]), fill=(228, 126, 62), width=4)

    # Draw places respecting fog_of_war
    for p in places:
        pt = pos_map.get(p.place_id)
        if not pt:
            continue
        known = is_place_discovered(
            p,
            world_familiarity=world.world_familiarity,
            discovered_place_ids=discovered_ids,
        )
        is_cur = p.place_id == presence.current_place_id
        r = 10 if is_cur else 7
        fill_c = (232, 134, 62) if is_cur else ((78, 138, 168) if known else (176, 174, 168))
        draw.ellipse((pt[0] - r, pt[1] - r, pt[0] + r, pt[1] + r), fill=fill_c, outline=(255, 255, 255), width=2)
        lbl = _ascii_safe_label(p.place_id.split(":")[-1], fallback=p.kind, max_len=16) if known else "???"
        draw.text((pt[0] + 12, pt[1] - 6), lbl, fill=(44, 44, 48), font=font)

    # Footer (private distance info stripped in group!)
    draw.rectangle((0, h - 24, w, h), fill=(54, 62, 74))
    footer = f"Status={presence.state} | Current={_ascii_safe_label(presence.current_place_id, max_len=24)}"
    if not is_group and isinstance(distance_arc, Mapping) and distance_arc.get("distance_km") is not None:
        footer += f" | UserDist={round(float(distance_arc['distance_km']), 1)}km"
    draw.text((12, h - 17), footer[:110], fill=(232, 230, 224), font=font)

    return _encode_jpeg_bounded(img, max_bytes=MAX_RENDERED_JPEG_BYTES)

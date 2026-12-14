"""Map-owned scene-whisper orchestrator targeting CEP v1 ``companion_whisper()``.

Moves all map-specific scene context assembly (landmark, indoor room, weather,
360° streetview orientation, memory capsule snippet, group-scope privacy strip,
and Mode A / Mode B ``sync_to_qq`` control) 100% into ``map_companion``.

The host plugin only provides a generic persona ``companion_whisper(...)`` API
with zero map-specific code or ``together`` coupling.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from typing import Any

from . import diagnostics

try:
    from .peer_probe import settle_awaitable
except ImportError:
    from bridges.peer_probe import settle_awaitable

WHISPER_LLM_TIMEOUT_SECONDS = 90.0


def _clean(value: Any, limit: int = 240) -> str:
    return " ".join(str(value or "").replace("\x00", " ").split()).strip()[:limit]


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"1", "true", "yes", "on"}:
            return True
        if low in {"0", "false", "no", "off", ""}:
            return False
    return default if value is None else bool(value)


def build_scene_whisper_hint(
    payload: Mapping[str, Any] | None,
    scene_snapshot: Mapping[str, Any] | None,
    *,
    is_group: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Assemble compact privacy-safe ``scene_hint`` + sanitized ``extra`` for ``companion_whisper()``."""
    raw = payload if isinstance(payload, Mapping) else {}
    snap = scene_snapshot if isinstance(scene_snapshot, Mapping) else {}
    ctx = raw.get("context") if isinstance(raw.get("context"), Mapping) else {}
    place_obj = snap.get("place") if isinstance(snap.get("place"), Mapping) else {}
    presence_obj = snap.get("presence") if isinstance(snap.get("presence"), Mapping) else {}
    world_obj = snap.get("world") if isinstance(snap.get("world"), Mapping) else {}
    weather = snap.get("weather") if isinstance(snap.get("weather"), Mapping) else {}

    surface = _clean(ctx.get("surface") or raw.get("surface") or "scene", 32).lower()
    if surface not in ("landmark", "streetview", "memory_capsule", "scene"):
        surface = "scene"

    place_name = _clean(
        raw.get("landmark_name")
        or ctx.get("landmark_name")
        or raw.get("place_name")
        or snap.get("place_name")
        or snap.get("location_name")
        or place_obj.get("name")
        or world_obj.get("name"),
        60,
    )
    room_name = _clean(
        raw.get("room_name")
        or ctx.get("room_name")
        or snap.get("room_name")
        or presence_obj.get("room_name")
        or presence_obj.get("room_id"),
        60,
    )
    city = _clean(ctx.get("city") or snap.get("city"), 48)
    w_cond = _clean(weather.get("condition") or weather.get("label"), 40)
    w_temp = weather.get("temperature_c")
    activity = _clean(snap.get("activity") or snap.get("status_line"), 80)

    parts: list[str] = []
    if place_name:
        parts.append(f"地点：{city + ' · ' if (city and city not in place_name) else ''}{place_name}")
    if room_name:
        parts.append(f"当前房间：{room_name}")
    if w_cond:
        temp_s = f" {round(float(w_temp))}°C" if isinstance(w_temp, (int, float)) and not isinstance(w_temp, bool) else ""
        parts.append(f"天气：{w_cond}{temp_s}")
    if activity:
        parts.append(f"当前状态：{activity}")

    extra_out: dict[str, Any] = {
        "surface": surface,
        "place_name": place_name,
        "room_name": room_name,
    }

    sv = raw.get("streetview") if isinstance(raw.get("streetview"), Mapping) else None
    if sv is None and surface == "streetview":
        sv = {
            k: ctx.get(k)
            for k in ("location", "landmark_name", "heading", "pitch", "fov")
            if ctx.get(k) is not None
        }
    if sv:
        sv_bits: list[str] = []
        sv_loc = _clean(sv.get("location") or sv.get("address") or sv.get("label") or sv.get("landmark_name"), 60)
        if sv_loc:
            sv_bits.append(sv_loc)
        if isinstance(sv.get("heading"), (int, float)) and not isinstance(sv.get("heading"), bool):
            sv_bits.append(f"朝向 {round(float(sv['heading']))}°")
        if isinstance(sv.get("pitch"), (int, float)) and not isinstance(sv.get("pitch"), bool):
            sv_bits.append(f"俯仰 {round(float(sv['pitch']))}°")
        if sv_bits:
            parts.append("360°街景：" + "，".join(sv_bits))
            extra_out["streetview"] = {"summary": "，".join(sv_bits)}

    # Strictly strip owner-private memory capsules & device info in group scope.
    if not is_group:
        capsule_title = _clean(raw.get("capsule_title") or ctx.get("title"), 60)
        capsule_snip = _clean(
            raw.get("memory_snippet") or raw.get("capsule_summary") or ctx.get("snippet") or ctx.get("summary"),
            140,
        )
        if capsule_title or capsule_snip:
            cap_desc = f"{capsule_title} — {capsule_snip}" if (capsule_title and capsule_snip) else (capsule_title or capsule_snip)
            parts.append(f"关联回忆胶囊：{cap_desc}")
            extra_out["capsule"] = cap_desc
    else:
        parts.append("群聊公开视角：严禁提及私密定位、距离、手机状态或私人回忆")

    hint = "；".join(parts)[:420]
    return hint, extra_out


class MapSceneWhisperRouter:
    """Scene-chat handler bridging ``MapCompanionService.scene_chat`` -> CEP v1 ``companion_whisper()``."""

    def __init__(
        self,
        *,
        whisper_fn: Callable[..., Any],
        resolve_user_id_fn: Callable[[], str] | None = None,
        resolve_role_id_fn: Callable[[], str] | None = None,
        default_sync_to_chat_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._whisper_fn = whisper_fn
        self._resolve_user_id_fn = resolve_user_id_fn or (lambda: "")
        self._resolve_role_id_fn = resolve_role_id_fn or (lambda: "")
        self._default_sync_to_chat_fn = default_sync_to_chat_fn or (lambda: False)

    async def __call__(
        self,
        payload: Mapping[str, Any] | None = None,
        scene_snapshot: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        raw = dict(payload or {})
        snap = dict(scene_snapshot or {})
        scope = _clean(raw.get("scope") or kwargs.get("scope") or "private", 16).lower() or "private"
        is_group = scope == "group"
        text = _clean(raw.get("text") or kwargs.get("user_text"), 600)
        if not text:
            return None

        # Mode A (default False): reply inside map + memory sync, no QQ spam.
        # Mode B (True): additionally mirror to private chat (always forced False in group scope).
        if is_group:
            sync_to_chat = False
        elif "sync_to_qq" in raw or "sync_to_chat" in raw:
            sync_to_chat = _coerce_bool(
                raw.get("sync_to_chat") if "sync_to_chat" in raw else raw.get("sync_to_qq"),
                default=False,
            )
        elif "sync_to_qq" in kwargs:
            sync_to_chat = _coerce_bool(kwargs.get("sync_to_qq"), default=False)
        else:
            sync_to_chat = bool(self._default_sync_to_chat_fn())

        scene_hint, extra = build_scene_whisper_hint(raw, snap, is_group=is_group)
        if is_group:
            # Privacy red line (P1-8): NEVER fall back to owner-private user_id or private persona in group scope.
            user_id = ""
            extra["allow_private_fallback"] = False
            extra["group_public_only"] = True
        else:
            user_id = _clean(raw.get("user_id") or self._resolve_user_id_fn(), 160)

        raw_role = _clean(raw.get("role_id") or kwargs.get("role_id"), 120)
        if not raw_role or raw_role.lower() == "default":
            resolved_role = _clean(self._resolve_role_id_fn(), 120)
            role_id = "" if (not resolved_role or resolved_role.lower() == "default") else resolved_role
        else:
            role_id = raw_role

        call_kwargs: dict[str, Any] = {
            "user_id": user_id,
            "text": text,
            "scene_hint": scene_hint,
            "scope": scope,
            "sync_to_chat": sync_to_chat,
            "request_id": _clean(raw.get("request_id"), 128),
            "role_id": role_id,
            "extra": extra,
        }

        try:
            sig = inspect.signature(self._whisper_fn)
            params = list(sig.parameters.values())
            accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            filtered = call_kwargs if accepts_var_kw else {k: v for k, v in call_kwargs.items() if k in sig.parameters}
            res = self._whisper_fn(**filtered)
            if inspect.isawaitable(res):
                res = await settle_awaitable(res, timeout=WHISPER_LLM_TIMEOUT_SECONDS)
        except Exception as exc:
            diagnostics.logger.debug("CEP v1 companion_whisper call failed: %s", type(exc).__name__)
            return {"ok": False, "error": "delivery_unknown"}

        if isinstance(res, Mapping):
            if res.get("ok") is False:
                return {"ok": False, "error": _clean(res.get("error"), 120)}
            reply = _clean(res.get("reply") or res.get("text"), 800)
            if not reply:
                return None
            synced = sync_to_chat and not is_group and (res.get("delivered") is True or res.get("synced_to_qq") is True)
            recorded = not is_group and (res.get("history_recorded") is True or res.get("synced_to_chat") is True)
            return {
                "ok": True,
                "reply": reply,
                "mood": _clean(res.get("mood"), 40),
                "synced_to_qq": synced,
                "synced_to_chat": recorded,
                "history_recorded": recorded,
                "delivered": synced,
                "delivery_status": "delivered" if synced else (
                    "failed" if res.get("delivery_status") == "failed" else "unknown"
                ) if sync_to_chat else "not_requested",
                "source": "cep_companion_whisper",
            }
        if isinstance(res, str) and res.strip():
            return {
                "ok": True,
                "reply": res.strip()[:800],
                "mood": "",
                "synced_to_qq": False,
                "synced_to_chat": False,
                "source": "cep_companion_whisper",
            }
        return None


__all__ = ["MapSceneWhisperRouter", "build_scene_whisper_hint"]

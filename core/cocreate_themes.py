"""Declarative L2 visual co-creation engine: ThemeOverlay, WCAG AA calibrator, atmosphere & MCBP2 codec.

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / httpx / bridges imports.

Security & accessibility invariants:
- Strict whitelist of 22 safe ``--mc-*`` semantic color tokens only (no layout, z-index, radius, font,
  ``url()``, ``expression()``, ``@import``, ``<script>``, ``javascript:``, or control characters).
- Deterministic WCAG 2.1 AA contrast validation and auto-calibration (``>= 4.5:1``) across all
  canonical foreground/background pairs before any theme preview or commit.
- Pure data-only atmosphere particles & multi-track soundscape mixer.
- Bounded ``MCBP2:`` blueprint codec with anti-zip-bomb size ceilings and re-sanitization on import.
"""

from __future__ import annotations

import base64
import copy
import json
import re
import zlib
from collections.abc import Mapping
from typing import Any

from .world_models import CANONICAL_UI_THEMES, normalize_ui_theme

MCBP2_PREFIX = "MCBP2:"
MCBP2_MAX_ENCODED_CHARS = 48_000
MCBP2_MAX_DECOMPRESSED_BYTES = 131_072
WCAG_AA_MIN_RATIO = 4.5
WCAG_AA_TARGET_RATIO = 4.75

ALLOWED_THEME_TOKENS: frozenset[str] = frozenset({
    "--mc-canvas",
    "--mc-surface",
    "--mc-surface-soft",
    "--mc-surface-raised",
    "--mc-surface-sunken",
    "--mc-veil",
    "--mc-veil-strong",
    "--mc-text",
    "--mc-text-strong",
    "--mc-text-soft",
    "--mc-text-faint",
    "--mc-text-invert",
    "--mc-accent",
    "--mc-accent-hover",
    "--mc-accent-quiet",
    "--mc-accent-ink",
    "--mc-accent-solid",
    "--mc-on-solid",
    "--mc-brand",
    "--mc-line",
    "--mc-line-firm",
    "--mc-window-glow",
    "--mc-map-ocean",
    "--mc-sky-dawn",
    "--mc-sky-dusk",
    "--mc-sky-night",
})

ALLOWED_PARTICLE_KINDS: frozenset[str] = frozenset({
    "none",
    "sakura",
    "snow",
    "fireflies",
    "dust_motes",
    "rain",
    "autumn_leaves",
})

ALLOWED_SOUNDSCAPE_TRACKS: frozenset[str] = frozenset({
    "rain",
    "fireplace",
    "cafe",
    "lofi",
    "wind",
    "ocean",
    "night_crickets",
})

# Base canonical palette seeds mirroring pages/陪伴地图/styles/tokens.css
BASE_THEME_PALETTES: dict[str, dict[str, str]] = {
    "dawn": {
        "--mc-canvas": "#f4f1ea",
        "--mc-surface": "#fffdf8",
        "--mc-surface-soft": "#f9f6ef",
        "--mc-surface-raised": "#ffffff",
        "--mc-surface-sunken": "#ece7dc",
        "--mc-veil": "rgba(255,253,248,0.84)",
        "--mc-veil-strong": "rgba(255,253,248,0.94)",
        "--mc-text": "#3b3730",
        "--mc-text-strong": "#282520",
        "--mc-text-soft": "#5e584d",
        "--mc-text-faint": "#666057",
        "--mc-text-invert": "#fffdf8",
        "--mc-accent": "#9a6f45",
        "--mc-accent-hover": "#7d5936",
        "--mc-accent-quiet": "#f2e8d9",
        "--mc-accent-ink": "#734f30",
        "--mc-accent-solid": "#7d5936",
        "--mc-on-solid": "#fffdf8",
        "--mc-brand": "#a87d52",
        "--mc-line": "rgba(120,105,85,0.16)",
        "--mc-line-firm": "rgba(120,105,85,0.28)",
        "--mc-window-glow": "#f5c978",
        "--mc-map-ocean": "#dce5e8",
        "--mc-sky-dawn": "#6d93b0",
        "--mc-sky-dusk": "#786596",
        "--mc-sky-night": "#253459",
    },
    "courtyard": {
        "--mc-canvas": "#eff3ee",
        "--mc-surface": "#fbfdf9",
        "--mc-surface-soft": "#f2f6f0",
        "--mc-surface-raised": "#ffffff",
        "--mc-surface-sunken": "#e4ebe2",
        "--mc-veil": "rgba(251,253,249,0.84)",
        "--mc-veil-strong": "rgba(251,253,249,0.94)",
        "--mc-text": "#2c3a31",
        "--mc-text-strong": "#1d2922",
        "--mc-text-soft": "#4c5f52",
        "--mc-text-faint": "#55685b",
        "--mc-text-invert": "#fbfdf9",
        "--mc-accent": "#4d7c60",
        "--mc-accent-hover": "#3c644c",
        "--mc-accent-quiet": "#e3efe6",
        "--mc-accent-ink": "#375c46",
        "--mc-accent-solid": "#3f6a50",
        "--mc-on-solid": "#fbfdf9",
        "--mc-brand": "#548266",
        "--mc-line": "rgba(74,104,84,0.16)",
        "--mc-line-firm": "rgba(74,104,84,0.28)",
        "--mc-window-glow": "#f3d28c",
        "--mc-map-ocean": "#d2e4e1",
        "--mc-sky-dawn": "#6b93a8",
        "--mc-sky-dusk": "#6f648e",
        "--mc-sky-night": "#223447",
    },
    "dusk": {
        "--mc-canvas": "#f5eee6",
        "--mc-surface": "#fffaf5",
        "--mc-surface-soft": "#f9f1e8",
        "--mc-surface-raised": "#ffffff",
        "--mc-surface-sunken": "#ece0d3",
        "--mc-veil": "rgba(255,250,245,0.86)",
        "--mc-veil-strong": "rgba(255,250,245,0.95)",
        "--mc-text": "#3f3229",
        "--mc-text-strong": "#2b2019",
        "--mc-text-soft": "#635144",
        "--mc-text-faint": "#6b584b",
        "--mc-text-invert": "#fffaf5",
        "--mc-accent": "#b5653d",
        "--mc-accent-hover": "#96502d",
        "--mc-accent-quiet": "#f6e5d9",
        "--mc-accent-ink": "#8b4725",
        "--mc-accent-solid": "#98512e",
        "--mc-on-solid": "#fffaf5",
        "--mc-brand": "#bc6d45",
        "--mc-line": "rgba(130,96,74,0.16)",
        "--mc-line-firm": "rgba(130,96,74,0.28)",
        "--mc-window-glow": "#ffbe6b",
        "--mc-map-ocean": "#d5dfe4",
        "--mc-sky-dawn": "#8e7f9e",
        "--mc-sky-dusk": "#8e5f7c",
        "--mc-sky-night": "#2c2b48",
    },
    "night": {
        "--mc-canvas": "#121722",
        "--mc-surface": "#1a2130",
        "--mc-surface-soft": "#161c29",
        "--mc-surface-raised": "#212a3d",
        "--mc-surface-sunken": "#0e131c",
        "--mc-veil": "rgba(26,33,48,0.88)",
        "--mc-veil-strong": "rgba(26,33,48,0.96)",
        "--mc-text": "#e7edf7",
        "--mc-text-strong": "#f7faff",
        "--mc-text-soft": "#b6c2d6",
        "--mc-text-faint": "#9aa8c0",
        "--mc-text-invert": "#121722",
        "--mc-accent": "#7db8f0",
        "--mc-accent-hover": "#98c9f7",
        "--mc-accent-quiet": "#22324a",
        "--mc-accent-ink": "#8cc2f5",
        "--mc-accent-solid": "#366ea8",
        "--mc-on-solid": "#f7faff",
        "--mc-brand": "#7db8f0",
        "--mc-line": "rgba(231,237,247,0.14)",
        "--mc-line-firm": "rgba(231,237,247,0.24)",
        "--mc-window-glow": "#ffd484",
        "--mc-map-ocean": "#101e33",
        "--mc-sky-dawn": "#3f5878",
        "--mc-sky-dusk": "#4a3e6b",
        "--mc-sky-night": "#0c1428",
    },
    "walnut": {
        "--mc-canvas": "#1d1814",
        "--mc-surface": "#27201b",
        "--mc-surface-soft": "#221c17",
        "--mc-surface-raised": "#302720",
        "--mc-surface-sunken": "#16120f",
        "--mc-veil": "rgba(39,32,27,0.88)",
        "--mc-veil-strong": "rgba(39,32,27,0.96)",
        "--mc-text": "#efe7dc",
        "--mc-text-strong": "#fbf6ee",
        "--mc-text-soft": "#c8bcae",
        "--mc-text-faint": "#afa191",
        "--mc-text-invert": "#1d1814",
        "--mc-accent": "#d9a366",
        "--mc-accent-hover": "#e5b680",
        "--mc-accent-quiet": "#382c21",
        "--mc-accent-ink": "#e2b278",
        "--mc-accent-solid": "#8b5d2f",
        "--mc-on-solid": "#fbf6ee",
        "--mc-brand": "#d9a366",
        "--mc-line": "rgba(239,231,220,0.14)",
        "--mc-line-firm": "rgba(239,231,220,0.24)",
        "--mc-window-glow": "#f6c978",
        "--mc-map-ocean": "#1d272c",
        "--mc-sky-dawn": "#574a42",
        "--mc-sky-dusk": "#5b4440",
        "--mc-sky-night": "#151210",
    },
    "contrast": {
        "--mc-canvas": "#ffffff",
        "--mc-surface": "#ffffff",
        "--mc-surface-soft": "#f4f4f4",
        "--mc-surface-raised": "#ffffff",
        "--mc-surface-sunken": "#e8e8e8",
        "--mc-veil": "rgba(255,255,255,0.92)",
        "--mc-veil-strong": "rgba(255,255,255,0.98)",
        "--mc-text": "#111111",
        "--mc-text-strong": "#000000",
        "--mc-text-soft": "#333333",
        "--mc-text-faint": "#444444",
        "--mc-text-invert": "#ffffff",
        "--mc-accent": "#004c99",
        "--mc-accent-hover": "#003366",
        "--mc-accent-quiet": "#e6f0fa",
        "--mc-accent-ink": "#003f80",
        "--mc-accent-solid": "#004c99",
        "--mc-on-solid": "#ffffff",
        "--mc-brand": "#004c99",
        "--mc-line": "rgba(17,17,17,0.24)",
        "--mc-line-firm": "rgba(17,17,17,0.44)",
        "--mc-window-glow": "#f5c978",
        "--mc-map-ocean": "#cfe2f3",
        "--mc-sky-dawn": "#3b6998",
        "--mc-sky-dusk": "#4b3b75",
        "--mc-sky-night": "#141c33",
    },
}

# Pairs that must strictly satisfy WCAG AA >= 4.5:1 (foreground_token, background_token)
WCAG_CONTRAST_PAIRS: tuple[tuple[str, str], ...] = (
    ("--mc-text", "--mc-canvas"),
    ("--mc-text", "--mc-surface"),
    ("--mc-text-strong", "--mc-surface"),
    ("--mc-text-soft", "--mc-surface"),
    ("--mc-text-strong", "--mc-veil-strong"),
    ("--mc-text-soft", "--mc-veil-strong"),
    ("--mc-accent-ink", "--mc-surface"),
    ("--mc-on-solid", "--mc-accent-solid"),
)

_FORBIDDEN_CSS_RE = re.compile(
    r"(?:url\s*\(|expression\s*\(|@import|</?\s*script|javascript\s*:|vbscript\s*:|"
    r"data\s*:|behavior\s*:|-moz-binding|[{};\\]|/\*|\*/|[\x00-\x1f\x7f])",
    re.IGNORECASE,
)
_HEX3_RE = re.compile(r"^#([0-9a-fA-F]{3})$")
_HEX6_RE = re.compile(r"^#([0-9a-fA-F]{6})$")
_RGB_RE = re.compile(r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$", re.IGNORECASE)
_RGBA_RE = re.compile(
    r"^rgba\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(0|1|0?\.\d+|1\.0+)\s*\)$",
    re.IGNORECASE,
)


def sanitize_plain_text(value: Any, max_len: int = 80) -> str:
    """Strip HTML tags, script schemes, and control characters from display labels."""
    raw = str(value or "")
    if re.search(r"<\s*/?\s*script", raw, re.IGNORECASE):
        raw = re.sub(r"<\s*script[^>]*>.*?<\s*/\s*script\s*>", "", raw, flags=re.IGNORECASE | re.DOTALL)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = re.sub(r"(?:javascript|vbscript|data)\s*:", "", raw, flags=re.IGNORECASE)
    raw = "".join(ch for ch in raw if ord(ch) >= 32 and ord(ch) != 127)
    return " ".join(raw.split()).strip()[:max_len]


def parse_safe_color(value: Any) -> tuple[int, int, int, float]:
    """Strictly parse a safe CSS color string into ``(r, g, b, alpha)`` or raise ValueError."""
    if not isinstance(value, str):
        raise ValueError("颜色值必须是字符串。")
    raw = value.strip()
    if not raw or len(raw) > 48:
        raise ValueError("颜色值长度非法。")
    if _FORBIDDEN_CSS_RE.search(raw):
        raise ValueError(f"检测到非法 CSS/脚本注入特征：{raw[:32]}")

    m6 = _HEX6_RE.match(raw)
    if m6:
        h = m6.group(1)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0

    m3 = _HEX3_RE.match(raw)
    if m3:
        h = m3.group(1)
        return int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16), 1.0

    mrgb = _RGB_RE.match(raw)
    if mrgb:
        r, g, b = (int(mrgb.group(i)) for i in (1, 2, 3))
        if not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255):
            raise ValueError("RGB 分量超出 0..255 范围。")
        return r, g, b, 1.0

    mrgba = _RGBA_RE.match(raw)
    if mrgba:
        r, g, b = (int(mrgba.group(i)) for i in (1, 2, 3))
        a = float(mrgba.group(4))
        if not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255 and 0.0 <= a <= 1.0):
            raise ValueError("RGBA 分量超出合法范围。")
        return r, g, b, a

    raise ValueError(f"仅支持安全 #RGB/#RRGGBB/rgb()/rgba() 颜色值，已拦截：{raw[:32]}")


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(round(r)))):02x}{max(0, min(255, int(round(g)))):02x}{max(0, min(255, int(round(b)))):02x}"


def _linearize_channel(c: int) -> float:
    v = max(0.0, min(1.0, c / 255.0))
    return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * _linearize_channel(r) + 0.7152 * _linearize_channel(g) + 0.0722 * _linearize_channel(b)


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    fr, fg, fb, alpha = parse_safe_color(fg_hex)
    br, bg, bb, _ = parse_safe_color(bg_hex)
    if alpha < 1:
        fr, fg, fb = _blend_rgb((br, bg, bb), (fr, fg, fb), alpha)
    l1 = relative_luminance((fr, fg, fb))
    l2 = relative_luminance((br, bg, bb))
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _blend_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, float(t)))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _calibrate_fg_against_bg(fg_hex: str, bg_hex: str, target_ratio: float = WCAG_AA_TARGET_RATIO) -> tuple[str, float]:
    cur = contrast_ratio(fg_hex, bg_hex)
    if cur >= WCAG_AA_MIN_RATIO:
        return fg_hex, round(cur, 2)
    fr, fg, fb, _ = parse_safe_color(fg_hex)
    br, bg, bb, _ = parse_safe_color(bg_hex)
    bg_lum = relative_luminance((br, bg, bb))
    # Decide whether dark ink or light ink achieves higher contrast against bg
    dark_target = (18, 18, 22)
    light_target = (250, 250, 252)
    dark_ratio = contrast_ratio(rgb_to_hex(*dark_target), bg_hex)
    light_ratio = contrast_ratio(rgb_to_hex(*light_target), bg_hex)
    anchor = dark_target if (bg_lum > 0.35 or dark_ratio >= light_ratio) else light_target

    # Binary search minimal blend toward anchor that achieves >= target_ratio
    lo, hi = 0.0, 1.0
    best_hex = rgb_to_hex(*anchor)
    for _ in range(18):
        mid = (lo + hi) / 2.0
        cand = rgb_to_hex(*_blend_rgb((fr, fg, fb), anchor, mid))
        if contrast_ratio(cand, bg_hex) >= target_ratio:
            best_hex = cand
            hi = mid
        else:
            lo = mid
    return best_hex, round(contrast_ratio(best_hex, bg_hex), 2)


def validate_and_calibrate_theme_overlay(raw_overlay: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a declarative ThemeOverlay patch, reject malicious tokens, and enforce WCAG AA >= 4.5:1."""
    if not isinstance(raw_overlay, Mapping):
        raise ValueError("ThemeOverlay 必须是 JSON 对象。")

    raw_base = str(raw_overlay.get("base_theme") or "dawn").strip().lower()
    norm_base = normalize_ui_theme(raw_base, default="dawn")
    if norm_base not in CANONICAL_UI_THEMES:
        norm_base = "dawn"
    base_palette = copy.deepcopy(BASE_THEME_PALETTES[norm_base])

    raw_tokens = raw_overlay.get("tokens")
    if raw_tokens is None:
        raw_tokens = {}
    if not isinstance(raw_tokens, Mapping):
        raise ValueError("tokens 必须是键值对象。")
    if len(raw_tokens) > len(ALLOWED_THEME_TOKENS):
        raise ValueError(f"单次主题覆盖令牌不得超过 {len(ALLOWED_THEME_TOKENS)} 项。")

    cleaned_overrides: dict[str, str] = {}
    for k, v in raw_tokens.items():
        key = str(k or "").strip()
        if key not in ALLOWED_THEME_TOKENS:
            raise ValueError(f"不允许修改非白名单主题令牌：{key[:40]}")
        r, g, b, a = parse_safe_color(v)
        # Text and the root canvas must remain opaque. Translucent surfaces retain their alpha.
        opaque = key == "--mc-canvas" or any(fg == key for fg, _ in WCAG_CONTRAST_PAIRS)
        cleaned_overrides[key] = rgb_to_hex(r, g, b) if opaque or a >= 0.999 else f"rgba({r},{g},{b},{round(a, 3)})"

    effective = {**base_palette, **cleaned_overrides}
    # Auto-derive glass veil & border tokens from effective surface/text whenever surface was customized
    if "--mc-surface" in cleaned_overrides:
        sr, sg, sb, _ = parse_safe_color(effective["--mc-surface"])
        if "--mc-veil" not in cleaned_overrides:
            effective["--mc-veil"] = f"rgba({sr},{sg},{sb},0.88)"
        if "--mc-veil-strong" not in cleaned_overrides:
            effective["--mc-veil-strong"] = f"rgba({sr},{sg},{sb},0.96)"

    def _flatten_on_canvas(color_str: str) -> str:
        r, g, b, a = parse_safe_color(color_str)
        if a >= 0.999:
            return rgb_to_hex(r, g, b)
        cr, cg, cb, _ = parse_safe_color(effective["--mc-canvas"])
        return rgb_to_hex(
            int(round(r * a + cr * (1.0 - a))),
            int(round(g * a + cg * (1.0 - a))),
            int(round(b * a + cb * (1.0 - a))),
        )

    adjustments: list[dict[str, Any]] = []
    # Run up to 2 passes to ensure shared foreground tokens satisfy every paired background
    for _ in range(2):
        for fg_tok, bg_tok in WCAG_CONTRAST_PAIRS:
            fg_val = _flatten_on_canvas(effective[fg_tok])
            bg_val = _flatten_on_canvas(effective[bg_tok])
            ratio_before = contrast_ratio(fg_val, bg_val)
            if ratio_before < WCAG_AA_MIN_RATIO:
                calibrated, ratio_after = _calibrate_fg_against_bg(fg_val, bg_val)
                effective[fg_tok] = calibrated
                cleaned_overrides[fg_tok] = calibrated
                adjustments.append({
                    "token": fg_tok,
                    "against": bg_tok,
                    "from": fg_val,
                    "to": calibrated,
                    "ratio_before": round(ratio_before, 2),
                    "ratio_after": ratio_after,
                })

    # A shared foreground has to work on every paired surface at once. Resolve
    # opposing surfaces together or reject the draft without changing the active theme.
    for foreground in dict.fromkeys(fg for fg, _ in WCAG_CONTRAST_PAIRS):
        backgrounds = [_flatten_on_canvas(effective[bg]) for fg, bg in WCAG_CONTRAST_PAIRS if fg == foreground]
        candidate = effective[foreground]
        if all(contrast_ratio(candidate, bg) >= WCAG_AA_MIN_RATIO for bg in backgrounds):
            continue
        alternatives = [rgb_to_hex(level, level, level) for level in range(256)]
        best = max(alternatives, key=lambda ink: min(contrast_ratio(ink, bg) for bg in backgrounds))
        if min(contrast_ratio(best, bg) for bg in backgrounds) < WCAG_AA_MIN_RATIO:
            raise ValueError("不同背景无法共用可读的文字颜色，请先调整背景明暗。")
        effective[foreground] = cleaned_overrides[foreground] = best

    # Re-derive subtle border tokens from final calibrated text color when text changed and lines not explicit
    if "--mc-text" in cleaned_overrides:
        tr, tg, tb, _ = parse_safe_color(effective["--mc-text"])
        if "--mc-line" not in cleaned_overrides:
            effective["--mc-line"] = f"rgba({tr},{tg},{tb},0.14)"
        if "--mc-line-firm" not in cleaned_overrides:
            effective["--mc-line-firm"] = f"rgba({tr},{tg},{tb},0.26)"

    wcag_report: dict[str, float] = {}
    for fg_tok, bg_tok in WCAG_CONTRAST_PAIRS:
        r_fg = _flatten_on_canvas(effective[fg_tok])
        r_bg = _flatten_on_canvas(effective[bg_tok])
        ratio = contrast_ratio(r_fg, r_bg)
        if ratio < WCAG_AA_MIN_RATIO:
            raise ValueError("主题文字对比度不足，请重新预览。")
        wcag_report[f"{fg_tok} / {bg_tok}"] = round(ratio, 2)

    name = sanitize_plain_text(raw_overlay.get("name") or f"共创主题 · {norm_base}", 40) or f"共创主题 · {norm_base}"
    paper_grain = raw_overlay.get("paper_grain", 0.25)
    try:
        grain_f = max(0.0, min(1.0, float(paper_grain)))
    except (TypeError, ValueError):
        grain_f = 0.25

    return {
        "enabled": bool(raw_overlay.get("enabled", True)),
        "name": name,
        "base_theme": norm_base,
        "tokens": cleaned_overrides,
        "effective_tokens": effective,
        "paper_grain": round(grain_f, 2),
        "wcag_passed": all(v >= WCAG_AA_MIN_RATIO for v in wcag_report.values()),
        "wcag_min_ratio": min(wcag_report.values()) if wcag_report else 21.0,
        "wcag_report": wcag_report,
        "wcag_adjustments": adjustments,
    }


def soften_theme_overlay(overlay: Mapping[str, Any], factor: float = 0.30) -> dict[str, Any]:
    """Blend overlay overrides gently toward its base theme for the '再柔和点' try-on action."""
    validated = validate_and_calibrate_theme_overlay(overlay)
    base_palette = BASE_THEME_PALETTES[validated["base_theme"]]
    blended_tokens: dict[str, str] = {}
    t = max(0.05, min(0.75, float(factor)))
    for tok, hex_val in validated["tokens"].items():
        if tok not in base_palette:
            continue
        r1, g1, b1, a1 = parse_safe_color(hex_val)
        r2, g2, b2, a2 = parse_safe_color(base_palette[tok])
        br, bg, bb = _blend_rgb((r1, g1, b1), (r2, g2, b2), t)
        a_out = a1 + (a2 - a1) * t
        blended_tokens[tok] = rgb_to_hex(br, bg, bb) if a_out >= 0.999 else f"rgba({br},{bg},{bb},{round(a_out, 3)})"
    return validate_and_calibrate_theme_overlay({
        **validated,
        "name": validated["name"],
        "tokens": blended_tokens,
        "paper_grain": round(max(0.0, validated["paper_grain"] * 0.85), 2),
    })


def normalize_atmosphere_config(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate declarative storybook particles, warmth, and multi-track soundscape mixer."""
    data = dict(raw or {}) if isinstance(raw, Mapping) else {}
    particles = str(data.get("particles") or "none").strip().lower()
    if particles not in ALLOWED_PARTICLE_KINDS:
        raise ValueError(f"不支持的氛围粒子类型：{particles}（可选 {', '.join(sorted(ALLOWED_PARTICLE_KINDS))}）")

    def _clamp01(v: Any, default: float) -> float:
        try:
            return round(max(0.0, min(1.0, float(v))), 2)
        except (TypeError, ValueError):
            return default

    density = _clamp01(data.get("particle_density", 0.45), 0.45)
    paper_grain = _clamp01(data.get("paper_grain", 0.25), 0.25)
    window_warmth = _clamp01(data.get("window_warmth", 0.55), 0.55)

    raw_mix = data.get("soundscape_mix")
    if raw_mix is None and isinstance(data.get("soundscape"), (list, tuple, Mapping)):
        raw_mix = data.get("soundscape")
    clean_mix: dict[str, float] = {}
    if isinstance(raw_mix, Mapping):
        for tk, vol in raw_mix.items():
            track = str(tk or "").strip().lower()
            if track not in ALLOWED_SOUNDSCAPE_TRACKS:
                raise ValueError(f"不支持的白噪音轨道：{track}")
            v = _clamp01(vol, 0.0)
            if v > 0.0:
                clean_mix[track] = v
    elif isinstance(raw_mix, (list, tuple)):
        for item in raw_mix:
            if isinstance(item, Mapping):
                track = str(item.get("track") or item.get("name") or "").strip().lower()
                vol = item.get("volume", 0.5)
            else:
                track = str(item or "").strip().lower()
                vol = 0.5
            if track not in ALLOWED_SOUNDSCAPE_TRACKS:
                raise ValueError(f"不支持的白噪音轨道：{track}")
            v = _clamp01(vol, 0.0)
            if v > 0.0:
                clean_mix[track] = v
    if len(clean_mix) > 3:
        # Keep top 3 loudest tracks deterministically
        top3 = sorted(clean_mix.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        clean_mix = dict(top3)

    return {
        "particles": particles,
        "particle_density": density,
        "paper_grain": paper_grain,
        "window_warmth": window_warmth,
        "soundscape_mix": clean_mix,
    }


def encode_mcbp2_blueprint(bundle: Mapping[str, Any]) -> str:
    """Encode an L1/L2/L3 co-creation bundle into a compact ``MCBP2:`` shareable string."""
    payload = {
        "schema": "mcbp.v2",
        "title": sanitize_plain_text(bundle.get("title") or "陪伴地图共创蓝图", 48),
        "theme_overlay": bundle.get("theme_overlay") or {},
        "atmosphere": bundle.get("atmosphere") or {},
        "sticky_notes": list(bundle.get("sticky_notes") or [])[:24],
        "story_routes": list(bundle.get("story_routes") or [])[:8],
        "widgets": list(bundle.get("widgets") or [])[:8],
        "rules": list(bundle.get("rules") or [])[:12],
    }
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(raw_bytes) > MCBP2_MAX_DECOMPRESSED_BYTES:
        raise ValueError("MCBP2 蓝图数据超过 128 KB 上限。")
    compressed = zlib.compress(raw_bytes, level=6)
    encoded = MCBP2_PREFIX + base64.urlsafe_b64encode(compressed).decode("ascii")
    if len(encoded) > MCBP2_MAX_ENCODED_CHARS:
        raise ValueError("MCBP2 蓝图编码超过安全长度上限。")
    return encoded


def decode_mcbp2_blueprint(code: str) -> dict[str, Any]:
    """Decode and bounds-check an ``MCBP2:`` blueprint string (anti-zip-bomb)."""
    text = str(code or "").strip()
    if not text.startswith(MCBP2_PREFIX):
        raise ValueError("蓝图码必须以 MCBP2: 开头。")
    if len(text) > MCBP2_MAX_ENCODED_CHARS:
        raise ValueError("蓝图码过长，已拒绝导入。")
    body = text[len(MCBP2_PREFIX):].strip()
    try:
        compressed = base64.urlsafe_b64decode(body.encode("ascii"))
    except Exception as exc:
        raise ValueError(f"MCBP2 Base64 解码失败：{exc}") from exc

    decomp = zlib.decompressobj()
    out = decomp.decompress(compressed, MCBP2_MAX_DECOMPRESSED_BYTES + 1)
    if len(out) > MCBP2_MAX_DECOMPRESSED_BYTES or not decomp.eof:
        raise ValueError("MCBP2 蓝图解压体超过 128 KB 安全上限。")
    try:
        parsed = json.loads(out.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"MCBP2 JSON 解析失败：{exc}") from exc
    if not isinstance(parsed, dict) or parsed.get("schema") != "mcbp.v2":
        raise ValueError("MCBP2 schema 版本非法。")
    return parsed

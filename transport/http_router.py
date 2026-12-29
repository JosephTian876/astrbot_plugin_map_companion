"""THE single declarative route table for astrbot_plugin_map_companion (ZERO aiohttp / quart imports).

Both transports register from :data:`ROUTES`:

* ``bridges/web_server.py`` -> aiohttp: every spec with ``standalone=True`` under
  :meth:`RouteSpec.standalone_full_paths` (``/api`` + ``path`` by default, plus aliases).
* ``main.py`` -> AstrBot ``register_web_api``: every spec with ``dashboard=True`` under
  ``PAGE_API_PREFIX + RouteSpec.dashboard_suffix()`` (``{p}`` -> ``<p>``, ``{p:.*}`` -> ``<path:p>``).

``handler`` names a shared neutral handler in :data:`transport.http_core.HANDLERS`; specs with
``adapter_side=True`` (WebSocket, SSE stream) are implemented natively by the adapter but are
still declared here so the table stays the single source of truth.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import handlers_cocreate as _handlers_cocreate  # noqa: F401
from . import handlers_core as _handlers_core  # noqa: F401  (registers shared handlers)
from . import handlers_indoor as _handlers_indoor  # noqa: F401
from . import handlers_living as _handlers_living  # noqa: F401
from . import handlers_media as _handlers_media  # noqa: F401
from .http_core import (
    HANDLERS,
    Handler,
    HttpResult,
    NeutralRequest,
    RouterContext,
    effective_request_scope,
    err,
)

KINDS: frozenset[str] = frozenset({"json", "binary", "mixed", "sse", "ws", "static", "stream"})

_PARAM_RE = re.compile(r"\{(\w+)(?::([^{}]*))?\}")


@dataclass(frozen=True)
class RouteSpec:
    """One logical endpoint.

    ``path``             canonical API-relative path, aiohttp ``{param}`` syntax (``{p:.*}`` = slashes).
    ``methods``          HTTP methods (``HEAD`` is implicit for aiohttp ``GET`` routes).
    ``handler``          shared handler key (``HANDLERS``) or adapter-side key.
    ``kind``             response kind: json | binary | mixed | sse | ws | static | stream.
    ``standalone_paths`` explicit full aiohttp paths (default ``("/api" + path,)``).
    ``dashboard_path``   explicit Dashboard suffix (default: translated ``path``).
    """

    path: str
    methods: tuple[str, ...]
    handler: str
    kind: str = "json"
    description: str = ""
    dashboard: bool = True
    standalone: bool = True
    standalone_paths: tuple[str, ...] = ()
    dashboard_path: str | None = None
    adapter_side: bool = False
    private_only: bool = True
    private_only_writes: bool = False
    accepts_multipart: bool = False

    def standalone_full_paths(self) -> tuple[str, ...]:
        return self.standalone_paths or (f"/api{self.path}",)

    def dashboard_suffix(self) -> str:
        return self.dashboard_path or to_dashboard_path(self.path)

    def param_names(self) -> tuple[str, ...]:
        if self.dashboard_path:
            return tuple(re.findall(r"<(?:path:)?(\w+)>", self.dashboard_path))
        return tuple(m.group(1) for m in _PARAM_RE.finditer(self.path))

    def standalone_methods(self) -> tuple[str, ...]:
        """Methods to register on aiohttp (``HEAD`` is folded into ``add_get``)."""
        if "GET" in self.methods:
            return tuple(m for m in self.methods if m != "HEAD")
        return self.methods


def to_dashboard_path(path: str) -> str:
    """Translate aiohttp ``{p}`` / ``{p:.*}`` placeholders into AstrBot/Quart ``<p>`` / ``<path:p>``."""

    def _sub(m: re.Match[str]) -> str:
        name, pattern = m.group(1), m.group(2)
        if pattern is None:
            return f"<{name}>"
        if pattern == ".*":
            return f"<path:{name}>"
        raise ValueError(f"Route {path!r}: regex placeholder {{{name}:{pattern}}} needs an explicit dashboard_path")

    return _PARAM_RE.sub(_sub, path)


def _r(path: str, methods: str, handler: str, description: str, kind: str = "json", **extra: object) -> RouteSpec:
    return RouteSpec(
        path=path,
        methods=tuple(m.strip().upper() for m in methods.split(",") if m.strip()),
        handler=handler,
        kind=kind,
        description=description,
        **extra,  # type: ignore[arg-type]
    )


_STANDALONE_ONLY = {"dashboard": False}
_PUBLIC_READ = {"private_only": False}
_MIXED_SCOPE = {"private_only": False, "private_only_writes": True}

ROUTES: tuple[RouteSpec, ...] = (
    # ---------------------------------------------------------------- Health, WS & real-time events
    _r("/health", "GET", "health", "Standalone health probe", standalone_paths=("/health",), **_STANDALONE_ONLY, **_PUBLIC_READ),
    _r("/auth/ping", "GET", "auth_ping", "Authenticated session liveness probe (Contract C)", **_PUBLIC_READ),
    _r("/ws", "GET", "ws", "Real-time WebSocket push", "ws", standalone_paths=("/ws",), adapter_side=True, **_STANDALONE_ONLY, **_PUBLIC_READ),
    _r("/events/stream", "GET", "events_stream", "Real-time SSE stream with Last-Event-ID replay", "sse",
       standalone_paths=("/api/events/stream", "/events/stream", "/api/events"), adapter_side=True, **_STANDALONE_ONLY, **_PUBLIC_READ),
    _r("/events/poll", "GET", "events_poll", "Poll bounded SSE event ring buffer for near-real-time co-build sync",
       standalone_paths=("/api/events/poll", "/events/poll"), **_PUBLIC_READ),
    # ---------------------------------------------------------------- Core REST API (docs/API_CONTRACT.md)
    _r("/bootstrap", "GET", "bootstrap", "MapCompanion bootstrap payload", **_PUBLIC_READ),
    _r("/state", "GET", "state", "MapCompanion live state snapshot", **_PUBLIC_READ),
    _r("/scene", "GET", "scene", "MapCompanion single-source SceneSnapshot", **_PUBLIC_READ),
    _r("/mobile-bundle", "GET", "mobile_bundle", "Single-RTT ETag delta bundle for Android / mobile clients (Contract C)", **_PUBLIC_READ),
    _r("/scene/memories", "GET", "scene_memories", "Query live location memory capsules", **_PUBLIC_READ),
    _r("/weather/status", "GET", "weather_status", "Weather sync status & plain-Chinese diagnostics", **_PUBLIC_READ),
    _r("/weather/sync", "POST", "weather_sync", "Force-refresh bidirectional weather sync & update policy"),
    _r("/companion/sync", "POST", "companion_sync", "Trigger immediate companion permission, avatar & schedule hot-sync"),
    _r("/companion/linkage/preset", "POST", "companion_linkage_preset", "Inspect or request a companion linkage capability preset (basic / standard / full)"),
    _r("/memory/atlas-jump", "POST", "memory_atlas_jump", "Stage in-process 3D memory atlas navigation intent", **_PUBLIC_READ),
    _r("/worlds", "GET", "worlds", "MapCompanion worlds and presets", **_PUBLIC_READ),
    _r("/worlds/switch", "POST", "worlds_switch", "Switch active world or preset"),
    _r("/worlds/create", "POST", "worlds_create", "Create new world"),
    _r("/worlds/build-from-prompt", "POST", "worlds_build_prompt", "Conversational NL World Builder"),
    _r("/places/upsert", "POST", "places_upsert", "Create or update place node"),
    _r("/places/delete", "POST", "places_delete", "Delete place node"),
    _r("/places/calibrate", "POST", "places_calibrate", "Geocode-calibrate real-world places via AMap"),
    _r("/edges/upsert", "POST", "edges_upsert", "Create or update transit edge"),
    _r("/travel/start", "POST", "travel_start", "Start deterministic commute"),
    _r("/travel/arrive", "POST", "travel_arrive", "Complete active commute"),
    _r("/travel/queue-next", "POST", "travel_queue_next", "Queue or clear next-stop destination"),
    _r("/travel/continue-next", "POST", "travel_continue_next", "Respond to queued arrival continuation prompt"),
    _r("/presence/action", "POST", "presence_action", "Presence interaction action"),
    _r("/scene/chat", "POST", "scene_chat", "Scene stage chat message", **_PUBLIC_READ),
    _r("/settings/update", "POST", "settings_update", "Update runtime settings"),
    _r("/settings-search-catalog", "GET", "settings_search_catalog", "Schema-driven global settings search catalog (declarations only)", **_PUBLIC_READ),
    _r("/user/location/return-home", "POST", "user_return_home", "Confirm traveler returned to immutable home_base"),
    _r("/proxy/test", "POST", "proxy_test", "Test proxy connectivity"),
    _r("/photos/pin", "POST", "photos_pin", "Add geo-tagged photo pin"),
    _r("/photos/update", "POST", "photos_update", "Update photo pin caption inline"),
    _r("/photos/delete", "POST", "photos_delete", "Delete photo pin"),
    _r("/memories/add", "POST", "memories_add", "Add geo-tagged memory capsule"),
    _r("/memories/{memory_id}", "DELETE", "memories_delete", "Delete locally sealed memory capsule"),
    _r("/memories/delete", "POST", "memories_delete_post", "Delete locally sealed memory capsule (bridge POST)"),
    _r("/wishlist", "GET", "wishlist_list", "List shared wishlist pins", **_PUBLIC_READ),
    _r("/wishlist/manage", "POST", "wishlist_manage", "Add, check-in, toggle or remove a shared wishlist pin", **_PUBLIC_READ),
    _r("/providers", "GET", "providers", "List live AstrBot text/vision providers, image backends and task routes"),
    _r("/skills/tools", "GET", "skills_tools", "List world-architect LLM tools and live toggle states"),
    _r("/skills/tools/toggle", "POST", "skills_tools_toggle", "Toggle world-architect LLM tools live"),
    _r("/itinerary", "GET", "itinerary_get", "List active and upcoming autonomous itinerary legs", **_PUBLIC_READ),
    _r("/itinerary/plan", "POST", "itinerary_plan", "Plan autonomous or custom multi-stop itinerary"),
    _r("/itinerary/cancel", "POST", "itinerary_cancel", "Cancel one or all planned itinerary legs"),
    _r("/poi/search", "GET", "poi_search", "Search local placebook and POI", **_PUBLIC_READ),
    _r("/geo/search", "GET", "poi_search", "Global geo search alias", **_PUBLIC_READ),
    _r("/geo/wiki-summary", "GET", "geo_wiki_summary", "CC-BY-SA Wikipedia landmark summary and thumbnail", **_PUBLIC_READ),
    _r("/geo/streetview", "GET", "geo_streetview", "Zero-key Panoramax/KartaView 360 streetview lookup", **_PUBLIC_READ),
    _r("/geo/solar", "GET", "geo_solar", "Real-time astronomical subsolar point and elevation", **_PUBLIC_READ),
    _r("/engine/google3d/session", "POST", "google3d_session", "Google 3D session with hard fuse"),
    _r("/worldpack/export", "GET", "worldpack_export", "Export WorldPack", "mixed"),
    _r("/worldpack/import", "POST", "worldpack_import", "Import WorldPack"),
    _r("/offline-geo", "GET", "offline_geo", "Offline world GeoJSON", **_PUBLIC_READ),
    # ---------------------------------------------------------------- Tiles & MapLibre style
    _r("/tiles/{source}/{z}/{x}/{y}", "GET", "tile", "Local open tile LRU proxy", "binary",
       standalone_paths=("/api/tiles/{source}/{z}/{x}/{y}", "/tiles/{source}/{z}/{x}/{y}"), **_PUBLIC_READ),
    _r("/tiles-b64/{source}/{z}/{x}/{y}", "GET", "tile_b64", "Bridge-native base64 open tile proxy", **_PUBLIC_READ),
    _r("/tiles-batch-b64", "POST", "tiles_batch_b64", "Batched allowlisted bridge base64 tile/proxy fetch", **_PUBLIC_READ),
    _r("/tiles/prefetch", "POST", "tiles_prefetch", "Rate-limited neighborhood tile prefetch", **_PUBLIC_READ),
    _r("/tile-proxy", "GET", "tile_proxy", "SSRF-safe allowlisted tile/style proxy", "binary",
       standalone_paths=("/api/tile-proxy", "/api/tile-proxy{suffix:(?:@2x)?\\.(?:json|png)}"), **_PUBLIC_READ),
    _r("/tile-proxy-b64", "GET", "tile_proxy_b64", "Bridge-native SSRF-safe base64 tile/style proxy", **_PUBLIC_READ),
    _r("/tile-style/{theme}", "GET", "tile_style", "MapLibre GL v5 globe style JSON", **_PUBLIC_READ),
    # ---------------------------------------------------------------- Character & user avatars
    _r("/avatar/character", "GET", "avatar_character", "Character avatar image bytes", "binary", **_PUBLIC_READ),
    _r("/avatar/info", "GET", "avatar_info", "Character avatar metadata", **_PUBLIC_READ),
    _r("/avatar/data", "GET", "avatar_data", "Bridge-native character avatar data URL", **_PUBLIC_READ),
    _r("/avatar/upload", "POST", "avatar_upload", "Upload custom character avatar", accepts_multipart=True),
    _r("/avatar/sync", "POST", "avatar_sync", "Auto-sync character avatar from private_companion"),
    _r("/avatar/user", "GET,POST", "avatar_user", "User QQ auto-sync or custom avatar", "mixed", accepts_multipart=True, **_MIXED_SCOPE),
    _r("/avatar/user/data", "GET", "avatar_user_data", "Bridge-native user avatar data URL", **_PUBLIC_READ),
    # ---------------------------------------------------------------- Travel Journal Album & UI prefs
    _r("/album", "GET", "album_list", "Travel Journal Album entries", **_PUBLIC_READ),
    _r("/album/{entry_id}", "DELETE", "album_delete", "Delete Travel Journal Album entry"),
    _r("/album/delete", "POST", "album_delete_post", "Delete Travel Journal Album entry (bridge POST)"),
    _r("/ui/prefs", "GET,POST", "ui_prefs", "Get or update server-persisted UI preferences", **_MIXED_SCOPE),
    _r("/ui/open-browser", "POST", "ui_open_browser", "Loopback-only safe local desktop browser opener"),
    # ---------------------------------------------------------------- Brand icon
    _r("/brand-icon/info", "GET", "brand_icon_info", "Plugin brand icon metadata", **_PUBLIC_READ),
    _r("/brand-icon/image", "GET", "brand_icon_image", "Plugin brand icon binary", "binary", **_PUBLIC_READ),
    _r("/brand-icon/upload", "POST", "brand_icon_upload", "Upload custom plugin brand icon", accepts_multipart=True),
    _r("/brand-icon/reset", "POST", "brand_icon_reset", "Reset plugin brand icon to built-in default"),
    # ---------------------------------------------------------------- AI scene art, photo sync & photo pins
    _r("/scene/generate-art", "POST", "scene_generate_art", "Generate AI scene illustration", **_PUBLIC_READ),
    _r("/scene/preview-prompt", "POST", "scene_preview_prompt", "Preview composed scene artwork prompt"),
    _r("/scene/art-framing", "POST", "scene_art_framing", "Persist scene artwork display fit and focal crop framing"),
    _r("/art/jobs", "GET", "art_jobs_list", "List active and recent background AI art generation jobs", **_PUBLIC_READ),
    _r("/art/jobs/{job_id}", "GET", "art_job_get", "Query single background AI art job status and result", **_PUBLIC_READ),
    _r("/scene/art/{cache_key}", "GET", "scene_art_image", "Cached AI scene illustration binary", "binary", **_PUBLIC_READ),
    _r("/scene/art-data/{cache_key}", "GET", "scene_art_data", "Bridge-native AI scene illustration data URL", **_PUBLIC_READ),
    _r("/scene/sync-chat", "POST", "scene_sync_chat", "Sync current scene context into private chat"),
    _r("/scene/sync-qq", "POST", "scene_sync_chat", "Backward-compatible private chat scene sync alias"),
    _r("/photos", "GET", "photos_list", "Unified landmark photo wall (uploads + travel album)", **_PUBLIC_READ),
    _r("/photos/upload", "POST", "photos_upload", "Upload local photo pin image", accepts_multipart=True),
    _r("/photos/sync-companion", "POST", "photos_sync_companion", "Sync real photos from private_companion"),
    _r("/photos/image/{photo_key}", "GET", "photo_pin_image", "Local photo pin binary", "binary", **_PUBLIC_READ),
    _r("/photos/data/{photo_key}", "GET", "photo_pin_data", "Bridge-native photo pin data URL", **_PUBLIC_READ),
    # ---------------------------------------------------------------- Universal World Engine
    _r("/world/templates", "GET", "world_templates", "List 7 built-in universal WorldPack templates", **_PUBLIC_READ),
    _r("/world/templates/preview", "GET", "world_template_preview_query",
       "Read-only sandbox preview of a WorldPack template (zero DB writes)", **_PUBLIC_READ),
    _r("/world/templates/{template_id}/preview", "GET", "world_template_preview",
       "Read-only sandbox preview of a WorldPack template by ID", **_PUBLIC_READ),
    _r("/world/snapshots", "GET", "world_snapshots_list", "List multi-slot save profiles & auto rollback snapshots"),
    _r("/world/snapshots", "POST", "world_snapshots_create",
       "Save current world, rooms, presence & theme as named profile snapshot"),
    _r("/world/snapshots/restore", "POST", "world_snapshot_restore_post",
       "1-click atomic rollback to a world snapshot (bridge POST)"),
    _r("/world/snapshots/{snapshot_id}/restore", "POST", "world_snapshot_restore",
       "1-click atomic rollback to a world snapshot by ID"),
    _r("/world/snapshots/delete", "POST", "world_snapshot_delete_post", "Delete a saved world snapshot (bridge POST)"),
    _r("/world/snapshots/{snapshot_id}", "DELETE", "world_snapshot_delete", "Delete a saved world snapshot by ID"),
    _r("/world/apply-template", "POST", "world_apply_template", "Switch active world to a built-in template"),
    _r("/world/generate-from-persona", "POST", "world_generate_from_persona", "Generate WorldPack from persona via LLM"),
    _r("/world/export", "GET", "world_export", "Export active world as WorldPack JSON", "mixed"),
    _r("/world/import", "POST", "world_import", "Import and validate WorldPack JSON"),
    _r("/world/backdrop/generate", "POST", "world_backdrop_generate",
       "Generate AI illustrated floorplan or vector map backdrop"),
    _r("/world/backdrop/edit", "POST", "world_backdrop_edit",
       "Localized mask inpainting edit for indoor or vector backdrop"),
    _r("/world/backdrop/upload", "POST", "world_backdrop_upload", "Upload custom DIY backdrop image", accepts_multipart=True),
    _r("/world/backdrop/mode", "POST", "world_backdrop_mode", "Switch indoor or vector backdrop display mode"),
    _r("/world/backdrop/history", "GET", "world_backdrop_history", "List recent backdrop versions", **_PUBLIC_READ),
    _r("/world/backdrop/revert", "POST", "world_backdrop_revert", "Revert backdrop to a stored history version"),
    _r("/world/art/{art_key}", "GET", "world_art_image", "Cached map/floorplan artwork binary", "binary", **_PUBLIC_READ),
    _r("/world/art-data/{art_key}", "GET", "world_art_data", "Bridge-native map/floorplan artwork data URL", **_PUBLIC_READ),
    _r("/world/map-image", "GET", "world_map_image", "Active world custom/AI uploaded map binary", "binary", **_PUBLIC_READ),
    _r("/world/map-image-data", "GET", "world_map_image_data", "Bridge-native active world map data URL", **_PUBLIC_READ),
    _r("/world/vision-analyze-map", "POST", "world_vision_analyze",
       "AI Vision auto-enrichment draft for uploaded world map"),
    _r("/world/editor/save", "POST", "world_editor_save", "Atomic save for custom/virtual world map editor draft"),
    _r("/world/anchors/update", "POST", "world_anchors_update",
       "Persist calibrated indoor room or vector landmark anchors"),
    _r("/world/familiarity", "POST", "world_familiarity", "Update world exploration familiarity & anti-spoiler fog"),
    _r("/indoor/ensure", "POST", "indoor_ensure", "Ensure or synthesize an indoor floorplan for any place"),
    _r("/indoor/update", "POST", "indoor_update",
       "Update multi-floor layout, mobile base, flooring & room furniture"),
    _r("/indoor/ai-remodel", "POST", "indoor_ai_remodel",
       "Generate non-destructive AI Draft Preview remodel for indoor layout"),
    # ---------------------------------------------------------------- Indoor co-building & live vision
    _r("/vision/snapshot", "POST", "vision_snapshot", "Cache live MapLibre canvas JPEG snapshot in RAM", accepts_multipart=True),
    _r("/indoor/cobuild", "POST", "indoor_cobuild", "Non-destructive atomic co-build delta with autonomy gate"),
    _r("/indoor/co-build", "POST", "indoor_cobuild", "Alias for atomic co-build delta"),
    _r("/indoor/proposals", "GET", "indoor_proposals_list", "List pending or decided bot room edit proposals", **_PUBLIC_READ),
    _r("/indoor/proposals/decide", "POST", "indoor_proposal_decide_post",
       "Approve or reject a pending room proposal (bridge POST)"),
    _r("/indoor/proposals/{proposal_id}/decide", "POST", "indoor_proposal_decide",
       "Approve or reject a pending room proposal"),
    _r("/indoor/history", "GET", "indoor_history_list", "List bounded room timeline revision snapshots", **_PUBLIC_READ),
    _r("/indoor/history/restore", "POST", "indoor_history_restore_post",
       "Restore a room timeline revision snapshot (bridge POST)"),
    _r("/indoor/history/{rev}/restore", "POST", "indoor_history_restore", "Restore a room timeline revision snapshot"),
    _r("/indoor/blueprint/export", "GET", "indoor_blueprint_export", "Export compact sanitized 4-12KB room blueprint"),
    _r("/indoor/blueprint/import", "POST", "indoor_blueprint_import", "Import and validate compact room blueprint"),
    _r("/indoor/interaction", "POST", "indoor_interaction",
       "Handle indoor interactive actions (lamp_toggle, vinyl_toggle, photo_frame_open)"),
    _r("/companion/room-hint", "POST", "companion_room_hint",
       "Accept structured <pc_meta> room_hint from private_companion"),
    _r("/companion/text-summary", "GET", "companion_text_summary",
       "Pure-text companion live summary card (zero map engine required)", **_PUBLIC_READ),
    # ---------------------------------------------------------------- Offline 4-tier map packs
    _r("/offline/packs", "GET", "offline_packs_list", "List installed offline map packs and active download jobs", **_PUBLIC_READ),
    _r("/offline/cities", "GET", "offline_cities_search", "Search offline city catalog for pack downloads", **_PUBLIC_READ),
    _r("/offline/packs/download", "POST", "offline_packs_download", "Start background open vector offline pack download"),
    _r("/offline/packs/copy-without-routes", "POST", "offline_packs_copy_without_routes",
       "Create a new local map archive without cached routes"),
    _r("/offline/packs/cancel", "POST", "offline_packs_cancel", "Cancel running offline pack download job"),
    _r("/offline/packs/mount", "POST", "offline_packs_mount", "Mount external local .pmtiles or .mbtiles archive"),
    _r("/offline/packs/{pack_id}", "DELETE", "offline_packs_delete",
       "Delete managed offline pack or unmount external archive"),
    _r("/offline/packs/delete", "POST", "offline_packs_delete_post",
       "Delete managed offline pack or unmount external archive"),
    _r("/offline/settings", "POST", "offline_settings", "Update offline packs storage directory and auto-fallback setting"),
    _r("/offline/natural-earth", "GET", "offline_natural_earth", "Built-in Tier 0 Natural Earth 110m vector bundle", **_PUBLIC_READ),
    _r("/offline/style/{theme}", "GET", "offline_style", "Offline 3D Museum Globe + installed packs MapLibre style JSON", **_PUBLIC_READ),
    _r("/offline/tiles/{pack_id}/{z}/{x}/{y}", "GET", "offline_tile",
       "Serve local offline MBTiles/PMTiles vector or raster tile", "binary", **_PUBLIC_READ),
    _r("/offline/tiles-b64/{pack_id}/{z}/{x}/{y}", "GET", "offline_tile_b64", "Bridge-native base64 offline tile", **_PUBLIC_READ),
    _r("/offline/dem/{z}/{x}/{y}", "GET", "offline_dem_tile",
       "Serve bundled offline low-res Terrarium DEM PNG tile (z0-z10)", "binary", **_PUBLIC_READ),
    _r("/offline/dem-b64/{z}/{x}/{y}", "GET", "offline_dem_tile_b64", "Bridge-native base64 offline DEM tile", **_PUBLIC_READ),
    _r("/offline/pmtiles/{pack_id}", "GET,HEAD", "offline_pmtiles",
       "RFC 7233 HTTP 206 Range streaming for local PMTiles v3 archives", "stream", **_PUBLIC_READ),
    _r("/offline/glyphs/{fontstack}/{range:.*}", "GET", "offline_glyphs", "Offline local empty glyph PBF stub", "binary",
       dashboard_path="/offline/glyphs/<fontstack>/<glyph_range>", **_PUBLIC_READ),
    # ---------------------------------------------------------------- Adaptive Performance Tuner & Expansion Hub
    _r("/performance/tuning", "GET", "performance_tuning_get",
       "Get hardware profile, 5 performance presets, 14 knobs, overrides & safety clamps", **_PUBLIC_READ),
    _r("/performance/tuning", "POST", "performance_tuning_update",
       "Save sparse performance profile & overrides and hot-apply backend settings"),
    _r("/performance/tuning/reset", "POST", "performance_tuning_reset",
       "Reset one performance field or all overrides back to preset defaults"),
    _r("/packs", "GET", "packs_list", "List optional expansion packs and install states", **_PUBLIC_READ),
    _r("/packs/capabilities", "GET", "packs_capabilities",
       "Return unlocked expansion pack capabilities & offline_packs bridge summary", **_PUBLIC_READ),
    _r("/packs/download", "POST", "packs_download", "Start or resume HTTP Range expansion pack download"),
    _r("/packs/pause", "POST", "packs_pause", "Pause active expansion pack download preserving .zip.part"),
    _r("/packs/cancel", "POST", "packs_cancel", "Cancel expansion pack download and remove partial file"),
    _r("/packs/import", "POST", "packs_import", "100% air-gapped manual .zip expansion pack import", accepts_multipart=True),
    _r("/packs/uninstall", "POST", "packs_uninstall_post", "1-click safe uninstall of an expansion pack (bridge POST)"),
    _r("/packs/{pack_id}", "DELETE", "packs_uninstall", "1-click safe uninstall of an expansion pack by ID"),
    _r("/packs/{pack_id}/files/{relpath:.*}", "GET", "packs_file_get",
       "Serve installed expansion pack asset with ETag/304 & path-traversal guard", "binary", **_PUBLIC_READ),
    # ---------------------------------------------------------------- M3 Co-Creation Studio & Optional MCP
    _r("/mcp", "POST,GET", "mcp_endpoint", "Optional Stateless MCP Streamable HTTP endpoint (disabled by default)",
       standalone_paths=("/mcp",), adapter_side=True, **_STANDALONE_ONLY, **_PUBLIC_READ),
    _r("/cocreate/state", "GET", "cocreate_state", "Get unified L1/L2/L3 co-creation scene graph state", **_PUBLIC_READ),
    _r("/cocreate/session", "POST", "cocreate_session", "Toggle 5-min active live co-build session"),
    _r("/cocreate/preview", "POST", "cocreate_preview", "Zero-DB-write ephemeral try-on preview for theme/atmosphere/widget/rule"),
    _r("/cocreate/draft", "POST", "cocreate_draft", "Submit L1/L2/L3 co-creation draft with base_rev optimistic lock"),
    _r("/cocreate/proposals", "GET", "cocreate_proposals_list", "List pending or decided co-creation proposals", **_PUBLIC_READ),
    _r("/cocreate/proposals/decide", "POST", "cocreate_proposal_decide_post", "Approve or reject a co-creation proposal (bridge POST)"),
    _r("/cocreate/proposals/{proposal_id}/decide", "POST", "cocreate_proposal_decide", "Approve or reject a co-creation proposal"),
    _r("/cocreate/ledger", "GET", "cocreate_ledger", "List unified world co-creation time-machine ledger", **_PUBLIC_READ),
    _r("/cocreate/rollback", "POST", "cocreate_rollback", "1-click lossless rollback to a co-creation ledger revision"),
    _r("/cocreate/blueprint/export", "GET", "cocreate_blueprint_export", "Export compact MCBP2 co-creation blueprint"),
    _r("/cocreate/blueprint/import", "POST", "cocreate_blueprint_import", "Import and validate MCBP2 co-creation blueprint"),
    _r("/cocreate/rules/evaluate", "POST", "cocreate_rules_evaluate", "Dry-run or evaluate deterministic Trigger-Action rules"),
    _r("/cocreate/guide", "GET", "cocreate_guide", "Get single-source progressive co-creation topic guide", **_PUBLIC_READ),
    # ---------------------------------------------------------------- Living Companion Revamp (M3, Laya & #1-#5)
    _r("/footprints/legacy-status", "GET", "legacy_footprints_status", "Inspect unclaimed legacy ownerless footprints", **_PUBLIC_READ),
    _r("/footprints/claim-legacy", "POST", "legacy_footprints_claim", "Safely claim legacy footprints for verified private owner"),
    _r("/laya/gate-status", "GET", "laya_gate_status", "Cross-plugin Laya Control Center gate status snapshot", **_PUBLIC_READ),
    _r("/laya/gate-update", "POST", "laya_gate_update", "Update Laya decision gate settings"),
    _r("/window/now", "GET", "window_now", "Light-first atmospheric window snapshot (no WebGL required)", **_PUBLIC_READ),
    _r("/window/interact", "POST", "window_interact", "Send atmospheric window micro-interaction writing CEP v2 afterglow"),
    _r("/steps/fog-progress", "GET", "steps_fog_progress", "Get real-steps tour fog milestone progress", **_PUBLIC_READ),
    _r("/steps/sync", "POST", "steps_sync", "Ingest Health Connect steps and unlock reached tour fog milestones"),
    _r("/resonance/dual-city", "GET", "dual_city_resonance", "Evaluate dual-city weather & homecoming light resonance", **_PUBLIC_READ),
    _r("/postcards/feed", "GET", "postcards_feed", "Unified audio postcard wall feed (claimed photos + scene art + milestones)", **_PUBLIC_READ),
    _r("/postcards/widget", "GET", "postcards_widget", "ETag-cached 4x2 Polaroid widget postcard payload", **_PUBLIC_READ),
    _r("/postcards/voice-note", "POST", "postcards_voice_note", "Attach lightweight voice note metadata to a postcard"),
    _r("/story-arc", "GET", "story_arc_get", "Get active 3-5 day serialized micro-story arc", **_PUBLIC_READ),
    _r("/story-arc/advance", "POST", "story_arc_advance", "Advance or rotate 3-5 day micro-story arc chapter"),
    # ---------------------------------------------------------------- Quick Tunnel
    _r("/tunnel/status", "GET", "tunnel_status", "Cloudflare Quick Tunnel status", **_PUBLIC_READ),
    _r("/tunnel/start", "POST", "tunnel_start", "Start Cloudflare Quick Tunnel"),
    _r("/tunnel/stop", "POST", "tunnel_stop", "Stop Cloudflare Quick Tunnel"),
    # ---------------------------------------------------------------- Static frontend (MUST stay last)
    _r("/", "GET", "static_index", "Static frontend index (pages/陪伴地图/index.html)", "static",
       standalone_paths=("/",), **_STANDALONE_ONLY, **_PUBLIC_READ),
    _r("/{path:.*}", "GET", "static_file", "Static frontend files (no-cache + ETag/304)", "static",
       standalone_paths=("/{path:.*}",), **_STANDALONE_ONLY, **_PUBLIC_READ),
)

#: Legacy Dashboard method aliases (``plugin._api_<alias>``) that map onto a shared handler key.
LEGACY_DASHBOARD_ALIASES: dict[str, str] = {"scene_sync_qq": "scene_sync_chat"}


def standalone_routes() -> tuple[RouteSpec, ...]:
    return tuple(spec for spec in ROUTES if spec.standalone)


def dashboard_routes() -> tuple[RouteSpec, ...]:
    return tuple(spec for spec in ROUTES if spec.dashboard)


def spec_for_handler(key: str, *, dashboard: bool | None = None) -> RouteSpec | None:
    key = LEGACY_DASHBOARD_ALIASES.get(key, key)
    for spec in ROUTES:
        if spec.handler == key and (dashboard is None or spec.dashboard == dashboard):
            return spec
    return None


def shared_handler(spec: RouteSpec) -> Handler:
    try:
        return HANDLERS[spec.handler]
    except KeyError as exc:  # pragma: no cover - guarded by validate_routes()
        raise LookupError(f"No shared handler registered for route key {spec.handler!r}") from exc


async def _is_group_scoped_request(req: NeutralRequest) -> bool:
    if effective_request_scope(req) != "private":
        return True
    if req.method not in ("GET", "HEAD") and not req.is_multipart:
        try:
            body = await req.json()
        except Exception:
            body = None
        if isinstance(body, dict) and effective_request_scope(req, payload=body) != "private":
            return True
    return False


async def dispatch_route(spec: RouteSpec, ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Centralized fail-closed transport dispatch enforcing ``RouteSpec.private_only``."""
    ctype_base = (req.content_type or "").split(";", 1)[0].strip().lower()
    if req.method not in ("GET", "HEAD") and (
        ctype_base == "application/x-www-form-urlencoded"
        or (req.is_multipart and not spec.accepts_multipart)
    ):
        return err("该接口不支持表单或 multipart 请求。", 403, strict=True)
    enforce_private = spec.private_only or (spec.private_only_writes and req.method not in ("GET", "HEAD"))
    if enforce_private and await _is_group_scoped_request(req):
        return err("群聊模式下禁止执行私密修改或敏感操作。", 403, strict=True)
    handler = shared_handler(spec)
    return await handler(ctx, req)


def validate_routes(routes: tuple[RouteSpec, ...] = ROUTES) -> None:
    """Fail fast on duplicate ``(method, path)`` pairs, unknown kinds or missing handlers."""
    seen_std: set[tuple[str, str]] = set()
    seen_dash: set[tuple[str, str]] = set()
    for spec in routes:
        if spec.kind not in KINDS:
            raise ValueError(f"Unknown route kind {spec.kind!r} for {spec.path}")
        if not spec.adapter_side and spec.handler not in HANDLERS:
            raise LookupError(f"Route {spec.path} references unregistered handler {spec.handler!r}")
        if spec.standalone:
            for path in spec.standalone_full_paths():
                for method in spec.methods:
                    pair = (method, path)
                    if pair in seen_std:
                        raise ValueError(f"Duplicate standalone route {pair}")
                    seen_std.add(pair)
        if spec.dashboard:
            suffix = spec.dashboard_suffix()
            for method in spec.methods:
                pair = (method, suffix)
                if pair in seen_dash:
                    raise ValueError(f"Duplicate dashboard route {pair}")
                seen_dash.add(pair)


validate_routes()

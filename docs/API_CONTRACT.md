# Internal Backend ↔ Frontend REST & WebSocket API Contract

Both the AstrBot Dashboard iframe (`window.AstrBotPluginPage.apiGet("page/...")` / `apiPost("page/...")`) and the standalone HTTP/WS server (`http://<host>:<port>/api/...`) expose the EXACT SAME logical routes and JSON envelopes.

## Envelope Format
- Dashboard routes register under `/page/<route>` and return `{"status": "ok", "data": ...}` or `{"status": "error", "message": "..."}`.
- Standalone server routes mount at `/api/<route>` (plus `/ws` and `/health`) and return `{"status": "ok", "data": ...}` (HTTP 200) or `{"status": "error", "message": "..."}` (HTTP 4xx/5xx).
- Frontend `api-client.js` unwraps `result.data ?? result` identically across both transports.

## Core Endpoints

| Method | Logical Path | Description | Payload / Query | Response `data` |
|---|---|---|---|---|
| `GET` | `bootstrap` | Initial full state for UI boot | `?role_id=&world_id=&scope=private` | `{world, worlds, places, edges, indoor_spaces, presence, scene_snapshot, timeline, photo_pins, place_memories, memory_capsules, story_arc, dual_city_resonance, step_fog, unclaimed_legacy_footprints, scene_auto_art_status, spatial_activity, linkage_status, engine_status, quota, config, ui_prefs, presets, user_home, companion_connected, connected_role_profile, private_chat_binding, capabilities, tunnel}` |
| `GET` | `state` | Live polling / refresh snapshot | `?role_id=&world_id=&scope=private` | `{presence, scene_snapshot, story_arc, dual_city_resonance, step_fog, unclaimed_legacy_footprints, scene_auto_art_status, spatial_activity, linkage_status, engine_status, quota, timeline, capabilities, ui_prefs}` |
| `POST` | `companion/sync` | Trigger immediate companion permission, avatar, schedule & weather hot-sync (private scope) | `?role_id=&world_id=` | `{ok, changed, reason, companion_connected, bridge_tier, linkage_status, linkage_diagnostics, companion_permissions, avatar}` |
| `POST` | `companion/linkage/preset` | Inspect or guide a 1-click companion linkage preset (`basic` \| `standard` \| `full`, private scope) | `{preset: "basic"\|"standard"\|"full"}` | `{ok, preset, preset_label, preset_description, requested_capabilities, missing_capabilities, unavailable_capabilities, already_satisfied, requires_cottage_confirm, message, companion_connected, linkage_status, linkage_diagnostics, companion_permissions}` |
| `GET` | `settings-search-catalog` | Schema-derived global settings search catalog (declarations & aliases only, zero secrets/values) | — | `{plugin_id, config_view, sections, entries, count}` |
| `POST` | `user/location/return-home` | Confirm traveler returned to immutable `home_base` (clears away `traveling_away` / `stale_travel` state) | `{role_id?, world_id?}` | `{ok, user_home, user_device, scene_snapshot}` |
| `GET` | `providers` | List live AstrBot text/vision LLM providers, image backends & companion task routes | `?scope=private` | `{text_providers, vision_providers, image_backends, task_routes}` |
| `GET` | `scene` | Single-source-of-truth `SceneSnapshot` | `?role_id=&place_id=&scope=private` | `{scene_snapshot, place_logs, place_photos, place_memories, memory_capsules, scene_art, capabilities}` |
| `GET` | `scene/memories` | Live bidirectional location memory capsules from `memory_companion` + local mirror (private scope only) | `?place_id=&room_id=&furniture=&limit=8&scope=private` | `{memories: [{id, title, summary, content, place_name, city, room_name, furniture, emotion, created_at, source}], total, connected}` |
| `GET` / `POST` | `ui/prefs` | Server-persisted UI preferences (immune to sandboxed iframe resets; syncs `route_line_mode` with settings) | `{dismissed_hints?, reset_hints?, onboarding_completed?, onboarding_version?, route_line_mode?}` | `{dismissed_hints, onboarding_completed, onboarding_version, route_line_mode}` |
| `GET` | `photos` | Unified landmark photo wall combining uploaded photo pins and Travel Journal Album illustrations | `?world_id=&place_id=&scope=private&limit=80&data=0\|1` | `{photos: [{photo_id, place_id, place_name, city, lat, lng, image_url, photo_key, cache_key, caption, source, created_at}], total, world_id}` |
| `GET` | `worlds` | List all worlds + available templates | `?role_id=` | `{worlds: [...], presets: [...]}` |
| `GET` | `world/templates` | List 7 built-in universal WorldPack v2 templates (incl. `mobile_ark`) | — | `{templates: [...]}` |
| `POST` | `world/apply-template` | Switch active world to one of the 7 built-in templates | `{template_id, role_id?}` | `{world, template_id, bootstrap}` |
| `POST` | `world/generate-from-persona` | 1-click Persona → WorldPack v2 generator (calls configured LLM once & persists under `data/worlds/`) | `{persona_text?, role_name?, role_id?, style_hint?}` | `{world, source, saved_path, bootstrap}` |
| `GET` | `world/export` | Export active world as clean WorldPack v2 `.json` | `?world_id=&role_id=` | `{filename, worldpack}` |
| `POST` | `world/import` | Validate & import a WorldPack v2/v1 `.json` payload (anti-XSS/HTML checked) | `{worldpack, role_id?}` | `{world, imported_places, imported_indoor, bootstrap}` |
| `POST` | `world/anchors/update` | Save calibrated room or landmark anchor coordinates (`0..1` normalized) | `{target: "indoor"\|"vector", world_id?, space_id?, anchors: {...}}` | `{target, updated_count, world, indoor_spaces}` |
| `POST` | `world/backdrop/mode` | Switch indoor floorplan or vector map backdrop mode (`vector` \| `ai_art` \| `custom_image`) | `{target: "indoor"\|"vector", backdrop_mode, world_id?, space_id?}` | `{target, mode, world, indoor_spaces}` |
| `POST` | `world/backdrop/generate` | Generate AI-illustrated top-down floorplan or watercolor map (supports 1–3 ref images, `strength`, `structure_ref_data_url`, disk cache under `data/map_art/`) | `{target: "indoor"\|"vector", space_id?, world_id?, style_hint?, force?, reference_images?, strength?, structure_ref_data_url?}` | `{ok, cached, image_url, data_url, version, history, world, indoor_spaces}` |
| `POST` | `world/backdrop/edit` | Interactive mask inpainting on active backdrop with 100% pixel-preserved unmasked compositing | `{target: "indoor"\|"vector", space_id?, world_id?, mask_data_url, edit_prompt, reference_images?, strength?}` | `{ok, image_url, data_url, version, history, composited, world, indoor_spaces}` |
| `POST` | `world/backdrop/upload` | Upload DIY custom backdrop image (PNG/JPEG/WebP ≤ 8 MiB, magic-byte checked, EXIF stripped) | `{target: "indoor"\|"vector", base64, filename, space_id?, world_id?}` | `{ok, image_url, data_url, version, history, world, indoor_spaces}` |
| `GET` | `world/backdrop/history` | List up to 8 historical generated/edited/uploaded backdrop versions | `?target=indoor\|vector&space_id=&world_id=` | `{versions: [...]}` |
| `POST` | `world/backdrop/revert` | 1-click revert active backdrop to any saved version in history | `{target: "indoor"\|"vector", version_id, space_id?, world_id?}` | `{ok, version, image_url, data_url, world, indoor_spaces}` |
| `GET` | `world/art/{art_key}` | Serve cached/uploaded map artwork bytes with ETag caching | — | Image bytes (PNG/JPEG/WebP) |
| `GET` | `world/art-data/{art_key}` | Serve cached/uploaded map artwork as `data:` URL (for sandboxed Dashboard iframe) | — | `{data_url, mime_type, etag}` |
| `POST` | `worlds/switch` | Switch active world or load preset | `{world_id?, preset_id?, role_id?}` | `{world, bootstrap}` |
| `POST` | `worlds/create` | Create new real or custom world | `{name, mode, role_id, theme_id, description?, places?}` | `{world}` |
| `POST` | `worlds/build-from-prompt` | Deterministic 0-token NL World Builder | `{prompt, mode?, theme_id?, role_id?}` | `{world, places_created, summary}` |
| `POST` | `places/upsert` | Create or update a PlaceNode | `{world_id, place: {...}}` | `{place, edges}` |
| `POST` | `places/delete` | Delete a PlaceNode | `{world_id, place_id}` | `{deleted: true}` |
| `POST` | `edges/upsert` | Create or update a TransitEdge | `{world_id, from_place_id, to_place_id, mode, duration_min?}` | `{edge}` |
| `POST` | `travel/start` | Start deterministic 0-LLM-token commute to target place (supports multi-day `journey_days`) | `{role_id?, world_id?, to_place_id, mode?, activity?, speed_multiplier?, journey_days?}` | `{presence, scene_snapshot, edge}` |
| `POST` | `travel/arrive` | Complete active commute immediately (auto-unlocks fog discovery & emits arrival prompt if next stop is queued) | `{role_id?, world_id?}` | `{world, places, presence, scene_snapshot, newly_discovered, pending_arrival_prompt, encounter?, proactive_candidate?}` |
| `POST` | `travel/queue-next` | Queue a stop or explicitly clear the current reservation. Include the visible prompt revision when clearing an arrival card. | `{role_id?, world_id?, place_id?, clear?, journey_id?, prompt_revision?}` | `{presence, scene_snapshot, queued_place}` |
| `GET` | `itinerary` | Read the current plan and active count | `role_id?, world_id?` | `{legs, plan_revision, cancelable_count, ...}` |
| `POST` | `itinerary/cancel` | Cancel a named leg or confirm all active legs using the reviewed plan revision | `{leg_id, role_id?, world_id?, plan_revision?}` or `{action:"all", role_id, world_id, plan_revision}` | `{cancelled, plan_revision, cancelable_count, ...}` |
| `POST` | `travel/continue-next` | Respond to auto arrival continuation prompt (`action: "continue" \| "dismiss"`) | `{role_id?, world_id?, action, next_place_id, prompt_revision, journey_days?}` | `{presence, scene_snapshot}` |
| `POST` | `world/familiarity` | Update 3-level exploration familiarity (`all_known` \| `mostly_known` \| `fog_explore`) & optionally reset fog | `{role_id?, world_id?, world_familiarity, reset_fog?}` | `{world, config, scene_snapshot}` |
| `POST` | `indoor/update` | Mutate multi-floor indoor space (`add_floor`, `rename_floor`, `delete_floor`, `reorder_floors`, `move_room_floor`, `set_mobile_base`, `set_room_flooring`, `update_room_furniture`, `add_room`, `update_room`, `delete_room`, atomic `save_draft`) | `{role_id?, world_id?, space_id?, action, ...}` | `{indoor_space, indoor_spaces, scene_snapshot}` |
| `POST` | `indoor/ai-remodel` | Non-destructive natural-language AI indoor floorplan remodel (returns Draft Preview only; never mutates SQLite until `indoor/update` `save_draft`) | `{role_id?, world_id?, space_id?, instruction}` | `{ok, preview_only, used_llm, summary, changes, draft_space}` |
| `POST` | `presence/action` | Spatial presence interaction (`join`, `observe`, `leave`, `enter_room`, `set_mood`) | `{role_id?, action, place_id?, room_id?, mood?}` | `{presence, scene_snapshot}` |
| `POST` | `scene/chat` | Programmatic contextual scene dialogue endpoint | `{role_id?, text, place_id?, mode?}` | `{user_message, reply_message, scene_snapshot}` |
| `POST` | `scene/sync-chat` | Sync current map/indoor scene context into bound private chat (alias: `scene/sync-qq`) | `{role_id?, place_id?, note?}` | `{ok, binding, message}` |
| `POST` | `scene/generate-art` | Submit/generate or edit real AI scene illustration (`mode="generate"\|"edit"`, 500-char high-priority `custom_note`, optional LLM prompt refinement, `prompt_override`, unique revision dedup for `private_companion` 「产出图库」) | `{role_id?, place_id?, force?, pin_to_place?, async_mode?, aspect_ratio?, mode?, custom_note?, caption?, refine_prompt_with_llm?, save_to_companion_album?, prompt_override?, trigger_source?, base_cache_key?}` | `{ok, accepted?, job?, cached?, mode?, source_label?, llm_refined?, save_to_companion_album?, scene_art?, album_entry?, companion_album?, pin?}` |
| `POST` | `scene/preview-prompt` | Return composed scene artwork prompt preview (optionally refined by LLM) + edit capability metadata | `{role_id?, place_id?, custom_note?, mode?, refine_prompt_with_llm?, scope?}` | `{ok, prompt, mode, custom_note, refined_note, llm_refined, llm_refine_available, edit_supported, edit_ready, edit_reason, has_base_art}` |
| `POST` | `scene/art-framing` | Persist per-artwork Scene Stage framing (`fit_mode: "contain"\|"cover"`, `focal_x`, `focal_y`, `zoom`) | `{cache_key?, place_id?, fit_mode, focal_x, focal_y, zoom}` | `{ok, framing}` |
| `GET` | `art/jobs` | List recent detached background art generation jobs (`scene` / `indoor` / `vector`) | `?world_id=&limit=12` | `{jobs: [...]}` |
| `GET` | `art/jobs/{job_id}` | Poll a detached background art job status & completed payload (`?data=1` includes `data_url`) | `?data=1` | `{job}` |
| `POST` | `settings/update` | Update runtime preferences (`map_engine_tier`, `commute_realism_level`, `ui_theme`, `lite_performance_mode`, `user_home_*`, `proxy_url`, `character_avatar_mode`, etc.) | `{...partial}` | `{config, engine_status, scene_snapshot, avatar}` |
| `POST` | `photos/pin` | Add a geo-tagged photo pin at current or specified place | `{role_id?, place_id, caption, thumb_ref?, artifact_id?, visibility?}` | `{pin}` |
| `POST` | `photos/upload` | Upload local image as geo-tagged photo pin | `{base64, filename, place_id?, caption?}` | `{ok, pin}` |
| `POST` | `photos/sync-companion` | Auto-sync companion life photos as map pins (deduplicated) | `{role_id?}` | `{ok, synced_count, pins}` |
| `POST` | `memories/add` | Add a geo-tagged memory capsule (`metadata.geo_*`) | `{role_id?, place_id, content, title?, visibility?}` | `{memory}` |
| `GET` | `poi/search` | Search local placebook + optional Photon/Nominatim/AMap POI (alias: `geo/search`) | `?q=&world_id=&lat=&lng=` | `{results: [...]}` |
| `GET` | `geo/wiki-summary` | Wikipedia intro and thumbnail. Nearby search uses 200–10,000 m (default 10,000 m). Name search accepts coordinates within 60 km. Explicit titles select an article directly. | `?lat=&lng=&q=&radius=10000` | `{found, mode, radius_m, lang, title, extract, thumbnail_url, page_url, license, attribution}` |
| `GET` | `geo/streetview` | Zero-key open 360° street-level imagery (Panoramax preferring `fov=360` + KartaView fallback) | `?lat=&lng=&radius=400` | `{found, radius_m, provider, is_360, best, items}` (50–5,000 m, default 400 m). Both nearby APIs require finite, valid coordinates. Confirmed empty results return `found=false`. Temporary lookup failures return an error and can be retried immediately. |
| `GET` | `geo/solar` | Real-time J2000 astronomical subsolar point & optional observer solar elevation | `?lat=&lng=` | `{subsolar_lat, subsolar_lng, elevation_deg?, phase?}` |
| `POST` | `engine/google3d/session` | Request / reuse a 3-hour Photorealistic 3D Tiles root session (800/month hard fuse) | `{force_new?: false}` | `{allowed, reused, session_token, expires_at, used_count, hard_cap, remaining, fallback_tier, message}` |
| `GET` | `worldpack/export` | Export active world as base64 or binary `.worldpack.zip` | `?world_id=&format=base64\|zip` | `{filename, base64}` or `application/zip` |
| `POST` | `worldpack/import` | Import `.worldpack.zip` or `.json` (ZipSlip & ZipBomb protected) | `{base64, filename?, role_id?}` | `{world, imported_places, imported_indoor}` |
| `GET` | `offline-geo` | Serve bundled `assets/offline_world_geo.json` | — | GeoJSON FeatureCollection |
| `GET` | `tiles/{source}/{z}/{x}/{y}` | Local proxy + disk/memory LRU tile cache (`osm`, `aws_terrarium` / `terrain`, `eox_sentinel2`, `nasa_black_marble`, `nasa_imerg_precip`, `nasa_modis_clouds`, `esri_satellite` / `esri_dark_gray` / `esri_dark_gray_ref` / `esri_street_map` / `esri_ref_labels` [memory-only], `tianditu`; ZERO CARTO, NEVER commercial 3D mesh!) | — | Tile bytes (PNG/JPEG/PBF/JSON) |
| `GET` | `tile-style/{theme}` | Serve MapLibre GL v5 style JSON (`?mode=3d_buildings\|vector3d\|satellite\|sentinel2\|classic\|night\|raster`) | — | MapLibre Style JSON |
| `GET` | `world/map-image` | Active world uploaded/AI custom world map binary (`ETag` + `image/png\|jpeg\|webp`) | `?world_id=&role_id=` | Image bytes |
| `POST` | `world/vision-analyze-map` | 1-click AI Vision auto-enrichment returning Draft Preview landmarks & routes | `{world_id?, context?, data_url?}` | `{ok, vision_available, draft?, message}` |
| `POST` | `world/editor/save` | Atomic batch save of custom/virtual world editor draft (places, routes, home/current) | `{world_id?, places, routes?, home_place_id?, current_place_id?}` | `{world, places, edges, nodes, routes, scene_snapshot}` |
| `WS` | `/ws` | Real-time push (`presence_tick`, `scene_update`, `backdrop_update`, `art_job_update`, `photo_pinned`, `memory_added`, `quota_update`, `user_device_update`) | `?scope=private\|group` | JSON `{type, data}` |

## Canonical `SceneSnapshot` Shape (Single Source of Truth)
Eliminates ALL weather/time/indoor contradictions across 3D Map, Scene Stage, and Indoor Floorplan views:

```json
{
  "snapshot_id": "snap_...",
  "captured_at": "2026-12-02T14:42:00+08:00",
  "role_id": "companion",
  "role_name": "你的伙伴",
  "world_id": "modern_apartment",
  "world_mode": "real",
  "place_id": "harbor:apartment",
  "place_name": "晨光海滨公寓",
  "place_kind": "home",
  "city": "晨光海滨城",
  "region": "晴海湾",
  "indoor_or_outdoor": "indoor",
  "has_indoor_floorplan": true,
  "indoor_space_id": "indoor:modern_apartment_home",
  "floor_id": "F1",
  "floor_label": "1层",
  "room_id": "living_room",
  "room_name": "暖光客厅",
  "world_familiarity": "mostly_known",
  "discovered_place_ids": ["harbor:apartment"],
  "anti_spoiler_hint": "",
  "queued_next_place_id": null,
  "queued_next_place_name": "",
  "pending_arrival_prompt": null,
  "latitude": 36.0671,
  "longitude": 120.3826,
  "timezone": "Asia/Shanghai",
  "local_time_label": "14:42 CST",
  "local_hour": 14,
  "solar_phase": "afternoon",
  "weather": {
    "code": "partly_cloudy",
    "condition": "多云微风",
    "temperature_c": 18.0,
    "humidity_pct": 62,
    "wind_kph": 10.0,
    "icon": "cloudy",
    "source": "open-meteo|fallback"
  },
  "status": "staying",
  "presence_mode": "observing",
  "co_present": false,
  "mood": "calm",
  "mood_label": "惬意",
  "activity": "在窗边整理手冲咖啡",
  "status_line": "午后的暖光斜斜铺在木地板上，窗外海风很轻。",
  "familiarity_score": 1.0,
  "visit_count": 24,
  "familiarity_label": "常驻小家 · 第 24 次停留",
  "backdrop_key": "warm_apartment",
  "backdrop_url": "",
  "character_layer": {
    "level": 1,
    "avatar_url": "",
    "sprite_mood": "calm",
    "live2d_slot": null
  },
  "transit": null,
  "distance_arc": {
    "user_city": "你的城市",
    "user_lat": 31.2304,
    "user_lng": 121.4737,
    "target_city": "晨光海滨城",
    "target_lat": 36.0671,
    "target_lng": 120.3826,
    "distance_km": 546,
    "timezone_diff_hours": 0,
    "label": "你的城市 ↔ 晨光海滨城 · 546 km · 同频时区",
    "compact_label": "你的城市 ↔ 晨光海滨城 · 546 km"
  },
  "place_logs": [
    {
      "log_id": "log_...",
      "place_id": "harbor:apartment",
      "arrived_at": "2026-12-02T14:35:00+08:00",
      "summary": "午后回到海滨公寓客厅泡了一壶热茶",
      "weather_summary": "多云微风 18°C",
      "slice_text": "拉开了落地窗的亚麻纱帘，室内暖洋洋的"
    }
  ],
  "recent_messages": []
}
```
> **CRITICAL INVARIANT**: `place_logs` in `SceneSnapshot` MUST strictly contain ONLY records where `log.place_id == scene_snapshot.place_id` (zero cross-location contamination). `weather`, `solar_phase`, and `indoor_or_outdoor` come from the SINGLE `SceneSnapshot`, driving Map, Header, Indoor Window, and Scene Stage grading simultaneously.

---

## v2.4.0 Real-Time SSE, User Avatar, Safe Browser Opener, Travel Album & Prefetch

### 1. Real-Time SSE Event Stream (`GET /api/events/stream`)
- Query: `?scope=private|group` (default `private`; `group` strips owner-private fields and drops private user avatar events).
- Response headers: `Content-Type: text/event-stream; charset=utf-8`, `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`, `Connection: keep-alive`.
- Heartbeat: `: ping\n\n` every `25s`; bounded per-client queue (`maxsize=64`), leak-free disconnect cleanup.
- Canonical event names: `connected`, `presence_updated`, `presence_tick`, `mood_updated`, `art_job_updated`, `avatar_updated`, `album_updated`, `routine_moved`, `room_cobuild_delta`, `room_interaction`, `room_proposal_created`, `room_proposal_decided`, `indoor_layout_updated`, `world_updated`, `photo_pinned`, `photo_pin_updated`, `photo_pin_deleted`, `sleep_state_changed`, `memory_added`, `memory_deleted`, `itinerary_updated`, `user_device_update`, `spatial_activity`, `story_arc_updated`, `legacy_claimed`, `room_sync_updated`, `ui_prefs_updated`, `cocreate_proposal_created`, `cocreate_proposal_decided`, `cocreate_scene_delta`, `cocreate_session_changed`, `cocreate_rule_fired`.

---

## v1.3.0 Living Companion, Laya Gate & Legacy Recovery Endpoints (`transport/handlers_living.py`)

All 14 routes below are mounted identically under `/api/<path>` (standalone) and `/<plugin>/page/<path>` (AstrBot Dashboard), use `asyncio.to_thread` for blocking storage reads/writes, and strictly enforce group-chat privacy redaction (all write endpoints require `scope=private` and verified owner access; otherwise HTTP `403`).

| Method | Logical Path | Description | Payload / Query | Response `data` |
|---|---|---|---|---|
| `GET` | `footprints/legacy-status` | Inspect unclaimed ownerless legacy footprints (photo pins, travel album & place memories) | `?role_id=&world_id=&scope=private` | `{unclaimed_count, can_claim, photo_pins_count, album_count, memories_count, reason?}` |
| `POST` | `footprints/claim-legacy` | Safely claim verified owner's legacy footprints & self-heal `private_media_files` index; emits `legacy_claimed` | `{role_id?, world_id?, scope: "private"}` | `{ok, claimed_total, photo_pins_claimed, album_claimed, memories_claimed, media_healed}` |
| `GET` | `laya/gate-status` | Cross-plugin Laya Control Center read-only auto-scene-art gate snapshot | `?role_id=` | `{detected, plugin_id, source, scene_auto_decision_gate, scene_auto_decision_gate_enabled, scene_auto_generate, scene_auto_generate_cooldown_minutes, scene_auto_generate_daily_limit, auto_art_status, config_path, deep_link}` |
| `POST` | `laya/gate-update` | Update Laya auto-scene-art decision gate settings (private scope) | `{scene_auto_decision_gate?, scene_auto_decision_gate_enabled?, scene_auto_generate?, scene_auto_generate_cooldown_minutes?, scene_auto_generate_daily_limit?}` | Updated `laya_gate_status` snapshot |
| `GET` | `window/now` | Light-first 「推窗见TA」 atmospheric window snapshot (zero WebGL required) | `?role_id=&world_id=&scope=private&user_id=` | `{scene_snapshot, interactions, dual_city_resonance, porch_light_on, story_arc, recent_interactions}` |
| `POST` | `window/interact` | Trigger atmospheric micro-interaction (`warm_drink` \| `gentle_nudge` \| `send_moment`) with 5-min idempotency bucket & CEP v2 `afterglow.record` write-back | `{action, note?, role_id?, world_id?, user_id?}` | `{ok, action, label, icon, event_id, afterglow_kind, summary, reaction, afterglow_recorded}` |
| `GET` | `steps/fog-progress` | Query Health Connect real-steps tour fog progress & 10 milestone tiers (`3,000`–`200,000` steps; stripped in group scope) | `?role_id=&world_id=&scope=private` | `{daily_steps, cumulative_steps, unlocked_count, total_milestones, next_milestone, milestones: [...], recent_days: [...]}` |
| `POST` | `steps/sync` | Monotonically merge daily/cumulative steps (retaining 180-day history), unlock reached tour fog landmarks & create milestone postcards | `{daily_steps?, cumulative_steps?, date?, source?: "health_connect", role_id?, world_id?}` | `{ok, daily_steps, cumulative_steps, newly_unlocked: [...], progress}` |
| `GET` | `resonance/dual-city` | Evaluate objective dual-city weather & evening homecoming resonance (`co_rain`, `co_snow`, `porch_light`, `temp_gap >= 15°C`; stripped in group scope) | `?role_id=&world_id=&scope=private` | `{active, resonances: [...], porch_light_on, user_city, role_city, temp_diff_c}` |
| `GET` | `postcards/feed` | Unified audio Polaroid postcard wall feed combining photo pins, travel album & step milestones (supports `ETag` / HTTP `304`) | `?role_id=&world_id=&scope=private&limit=24&offset=0&widget=0\|1` | `{role_id, role_name, world_id, world_name, items: [...], featured_widget_card, total, unclaimed_legacy_count, etag}` |
| `GET` | `postcards/widget` | Compact ETag-cached (`304` capable) 4×2 Polaroid widget payload for Android & desktop widgets | `?role_id=&world_id=&scope=private` | `{role_id, role_name, world_id, world_name, card, recent_cards, total, unclaimed_legacy_count, etag}` |
| `POST` | `postcards/voice-note` | Attach lightweight voice note text / audio URL / duration metadata to a postcard | `{postcard_id, voice_text?, voice_note_url?, voice_duration_sec?, role_id?, world_id?}` | `{ok, postcard_id, voice_note}` |
| `GET` | `story-arc` | Get active 3–5 day serialized micro-story arc (SQLite-cached 1-Shot LLM or bilingual deduplicated fallback; adapts to night/sleep mode) | `?role_id=&world_id=&scope=private` | `{arc_id, title, total_chapters, current_day, chapters: [...], active_chapter, night_whisper?, source}` |
| `POST` | `story-arc/advance` | Advance to next micro-story chapter or rotate to a new 3–5 day arc (`start_new: true`); emits `story_arc_updated` | `{role_id?, world_id?, start_new?: false}` | Updated `story_arc` payload |

### 2. User Avatar Auto-Sync & Custom Upload
- Setting `user_avatar_mode`: `"auto_qq"` (default) | `"custom"` | `"initials"` (updatable via `POST /api/settings/update`).
- Exposed in `/api/bootstrap` & `/api/state` (private scope): `user_avatar_mode`, `user_avatar_url`, `user_avatar`.
- `GET /api/avatar/user`: returns image binary with `ETag` / `304`, or `404` when `initials`/unavailable (`?fallback=svg` returns SVG `你`; `?data=1` or `GET /api/avatar/user/data` returns JSON with `data_url`).
- `POST /api/avatar/user` accepts `multipart/form-data` (`file`) or JSON `{base64|data_url, filename}`. User pictures allow 4 MiB. Character and brand uploads allow 5 MiB. PNG, JPEG and WebP inputs must decode as static images with at most 12 million pixels. The service strips metadata, publishes a bounded display image and commits the pointer and any mode change together. Removing an old file can fail independently, reported by `cleanup_pending`.
- Avatar endpoints are private. Pass `role_id`, `world_id` and the current opaque `client_scope` when available. Do not change the selected target on a failed request. The image selected for each role or account is separate, while `mode_scope="global"` retains the existing shared mode setting.
- Read character metadata from `GET /api/avatar/info` or `GET /api/avatar/data` (includes inline bytes). Follow the returned `image_url` for the binary. It includes the selected role and `v=etag`. A version mismatch gives 409. A GET has no travel or world side effects.
- `POST /api/avatar/sync` accepts the current private target and optional `switch_to_auto_sync`. A successful authorized public role identity is required to replace the synchronized image. An explicit removal clears it. An unavailable host cannot change the mode or supply an unrelated fallback.
- Both user JSON routes accept `refresh=1` for explicit revalidation. Check `refresh_status` for `updated`, `unchanged`, `stale`, `failed` or `unavailable`. Only the same authorized source can return stale bytes. The opaque `source_version` identifies the source, while `etag` identifies the display bytes. An unavailable identity falls back to initials. Never persist the source address or private data URL in browser storage.

### 3. Loopback-Only Local Browser Opener (`POST /api/ui/open-browser`)
- Strictly verifies `remote in ("127.0.0.1", "::1")`, loopback `Host` header, and zero proxy forwarding headers (`X-Forwarded-For`/`Forwarded`/`X-Real-IP`).
- Always returns HTTP `200` with `{ok, opened, reason}` (`"opened" | "remote_client" | "headless"`). Never accepts a user-supplied URL.

### 4. Travel Journal Album (`GET /api/album`, `DELETE /api/album/{entry_id}`, `POST /api/album/delete`)
- Auto-persists generated `此刻场景` illustrations into SQLite `travel_album` table and emits `album_updated`.
- `GET /api/album` (`?world_id=&all=0&limit=60&offset=0&data=0`) returns `{entries, items, total, groups}` sorted newest-first.

### 5. Smart Neighborhood Tile Prefetch (`POST /api/tiles/prefetch`)
- Body: `{provider, z, x, y}` (`source` alias accepted). Rate-limited, capped at `<= 8` adjacent neighbors, strictly preserves `persist_disk=False` memory-only compliance for Esri/AMap and blocks forbidden commercial sources (`403`).

---

## v1.3.1 Contract Clarifications & Hardening
- **Mobile Bundle `story_arc`**: `GET /api/mobile-bundle` exposes top-level `story_arc` in both full (`lite=0`) and glance (`lite=1`, `< 2048 B`) modes for `scope=private` (always `null` under `scope=group`).
- **Static Asset Immutable Caching**: `static_file` emits `Cache-Control: public, max-age=31536000, immutable` only for content-hashed chunks (`dist/chunks/*-<hash>.js`) or build-hashed entrypoint queries (`?v=<ver>-<8hex>`); plain / bare-semver entrypoints use `Cache-Control: no-cache` + `ETag` (`304 Not Modified`).
- **CEP v2 Scene Art Bridge & Media Persistence**: `POST /api/scene/generate-art` supports CEP v2 `ExtensionWindow` native image generation & artifact reads up to `300s` timeout and `32 MiB`, maps 9 structured Chinese failure messages, preserves `cache_key` across Dashboard `:6185` iframe refreshes, and enforces indoor cache/room fallback without clobbering freshly completed art.

---

## v1.3.2 Contract Clarifications & Hardening
- **Companion Image Route Preference (`companion_image_route`)**: `GET /api/providers` surfaces `companion_image_routes_supported`, `companion_image_routes`, `companion_image_default_route`, `companion_image_route`, and `effective_companion_image_route`; `POST /api/scene/generate-art` accepts optional `companion_image_route` / `preferred_route` and forwards `preferred_route` to CEP v2 `submit_extension_image` when non-empty (with transparent 1x legacy fallback if an older host rejects `unsupported_image_parameter`).
- **SSE Events**: `step_fog_unlocked` and `legacy_claimed` are emitted on private-scope step milestone unlocks / cross-world legacy claims and subscribed by `sse-sync-client.js`.
- **Chinese-Capable Online Image Polish Fallback**: On Chinese-capable online multimodal backends (`online:*`, `prompt_mode="natural"`, `openai_compatible`), polisher refusal/timeout gracefully falls back to direct prompt submission (`direct_cjk_fallback=True`) instead of aborting generation, while English-tag backends (NAI / SD WebUI / ComfyUI) preserve strict refusal diagnostics.

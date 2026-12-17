# Third-Party Open-Source Software & Geospatial Data Notices

This project (`astrbot_plugin_map_companion`) bundles permissive open-source frontend libraries locally (zero runtime CDN dependencies) and integrates open/public-domain geospatial data services with strict compliance guards.

---

## 1. Vendored Open-Source Software Libraries

### MapLibre GL JS `v5.24.1`
- **License**: BSD-3-Clause
- **Project**: https://github.com/maplibre/maplibre-gl-js
- **Local Vendor Files**: `pages/陪伴地图/vendor/maplibre-gl.js`, `pages/陪伴地图/vendor/maplibre-gl.css`
- [Full license and notices for MapLibre, Mapbox and other contributors](licenses/maplibre-gl-js-5.24.1-LICENSE.txt) from the maplibre-gl 5.24.1 distribution.

### Pannellum `v2.5.7`
- **License**: MIT
- **Project**: https://github.com/mpetroff/pannellum
- **Local Vendor Files**: `pages/陪伴地图/vendor/pannellum.js`, `pages/陪伴地图/vendor/pannellum.css`
- [Full license and copyright notice for Matthew Petroff](licenses/pannellum-2.5.7-COPYING.txt) from the pannellum 2.5.7 distribution.

### CesiumJS (Optional Runtime Mode)
- **License**: Apache-2.0
- **Project**: https://github.com/CesiumGS/cesium
- **Usage**: Optional user-configured Photorealistic 3D / Cesium Ion mode (requires user-provided API key/token; never cached on local disk).

### PMTiles v3 Specification & Local Archive Engine (Protomaps)
- **License**: BSD-3-Clause
- **Project**: https://github.com/protomaps/PMTiles
- **Implementation**: Pure-Python PMTiles v3 header/directory/Hilbert reader and RFC 7233 HTTP `206 Partial Content` Range streamer in `core/offline_packs.py` (zero full-file RAM loading, zero external CDN).

### MBTiles 1.3 Specification
- **License**: Open Specification (CC-BY-3.0)
- **Project**: https://github.com/mapbox/mbtiles-spec
- **Usage**: SQLite container format for authorized local archives and already-mounted vector or raster data (`core/offline_packs.py`). Existing packs retain their data-source credits. Commercial services (Esri, AMap, Google) are strictly blocked from offline disk packaging.

---

## 2. Geospatial Data & Open Media Attributions

| Source | Provider / Dataset | License & Compliance Policy |
| :--- | :--- | :--- |
| **GeoNames** (`geonames.org`) | Optional offline bilingual place-name gazetteer (`pack_offline_geocoder_routing_v1.zip`, `packs-v1.0.0`) | **CC-BY-4.0** (*GeoNames geographical database — https://www.geonames.org/, licensed under Creative Commons Attribution 4.0 International (CC BY 4.0).*). |
| **Natural Earth (`110m` & `10m` Cultural / Physical)** (`naturalearthdata.com`, `nvkelso/natural-earth-vector`) | Bundled `data/natural_earth_110m.json` (177 country polygons, coastlines, oceans & populated places) and optional `pack_offline_geo_hd_v1.zip` (`1:10m` coastlines/rivers/places) | **Public Domain / CC0-1.0** (*Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.*). Bundled `110m` (`<= 450 KB`) powers Tier 0 zero-download offline 3D globe. |
| **Poly Haven** (`polyhaven.com`) | Optional public-domain surface/environment material references | **CC0-1.0** (Public Domain Dedication; zero proprietary textures). |
| **Protomaps Basemaps** (`protomaps.com`) | Optional user-mounted `.pmtiles` v3 offline archives | **BSD-3-Clause / ODbL 1.0** (*© Protomaps © OpenStreetMap contributors*). Externally mounted files are streamed read-only and never deleted on unmount. |
| **NASA GIBS** (`gibs.earthdata.nasa.gov`) | VIIRS Black Marble Night Lights, MODIS Terra Cloud Fraction, GPM IMERG 30-Min Precipitation | **U.S. Government Public Domain** (zero key; attribution: *Imagery © NASA Earth Observatory / EOSDIS GIBS*). |
| **EOX Sentinel-2 Cloudless** (`tiles.maps.eox.at`) | `s2cloudless_3857` (2016 global mosaic) | **CC-BY-4.0** (*Sentinel-2 cloudless - https://s2maps.eu by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2016 & 2017)*). |
| **AWS Open Data / Mapzen Terrain Tiles** (`s3.amazonaws.com/elevation-tiles-prod/terrarium/`) | Global Terrarium PNG DEM (online & optional offline z0–z10 DEM packs) | **Open Data** (SRTM / GMTED / NED / ETOPO1 public-domain elevation sources; zero key). |
| **Bundled Global Transit Hubs** (`assets/major_rail_hubs.json`, `assets/major_airports.json`) | Curated coordinates for major high-speed rail stations and international airports powering 3D transit arcs & vehicles | **Public Domain / CC0** (clean-room curated geographic coordinates; zero proprietary routing database). |
| **OpenStreetMap & Nominatim / Photon** | Global map tiles, vector data, bilingual geocoding | **ODbL 1.0** (*© OpenStreetMap contributors*). |
| **Open-Meteo** (`open-meteo.com`, `api.open-meteo.com`) | Default zero-key real-time weather forecasts (`core/weather_service.py`) | **CC-BY-4.0** (*Weather data by Open-Meteo.com — https://open-meteo.com/, licensed under Creative Commons Attribution 4.0 International (CC BY 4.0).*). |
| **OpenFreeMap** (`tiles.openfreemap.org`) | Liberty 3D / Dark / Bright live vector styles & OpenMapTiles schema (viewport-only streaming; zero bulk offline scraping) | **MIT / ODbL** (*© OpenFreeMap © OpenStreetMap contributors*; zero key). |
| **FOSSGIS OSRM / Valhalla / BRouter** (`routing.openstreetmap.de`, `valhalla1.openstreetmap.de`, `brouter.de`) | Turn-by-turn pedestrian, cycling, driving, multimodal & rail street routing | **BSD-2-Clause / MIT / ODbL 1.0** (*Routing by FOSSGIS e.V. & OpenStreetMap contributors*; 30-day local cache in `cache/tiles.sqlite3`). |
| **Wikipedia & Wikimedia Commons** (`zh.wikipedia.org`, `en.wikipedia.org`, `upload.wikimedia.org`, `thumb.wikimedia.org`) | Place summaries & landmark thumbnails | **CC-BY-SA-4.0** (*Wikipedia / Wikimedia Commons contributors*; linked directly in every Knowledge Card). |
| **Panoramax** (`api.panoramax.xyz` & federated instances) | Open 360° street-level imagery | **CC-BY-SA-4.0 / Etalab-2.0** (author & license displayed in viewer; zero key). |
| **KartaView** (`api.kartaview.org`) | Open street-level imagery fallback | **CC-BY-SA-4.0** (author & license displayed in viewer; zero key). |
| **Esri World Imagery, Dark Gray Canvas, Street Map & Reference Overlays** (`server.arcgisonline.com`, `services.arcgisonline.com`) | High-resolution satellite imagery, dark/street fallback tiles & reference labels | **Esri Master Agreement** (*Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics*). **Strictly streamed in-memory only** (`persist_disk=False`, short memory TTL <= 30 min; **zero permanent disk or SQLite archiving**). |
| **Google Photorealistic 3D Tiles** (Optional user-key mode) | Google Maps Platform Map Tiles API | **Google Maps Platform Terms of Service**. Requires user's own API key; **strictly zero local disk/memory caching** (hard TOS guard enforced in `core/tile_cache.py` & `core/proxy_config.py`) with 3-hour session reuse and 800/month hard safety fuse. |

---

## 3. Permissive Algorithm Citations

- **Turf / `@turf/along`** (MIT, https://github.com/Turfjs/turf): Cumulative geodesic polyline distance interpolation and road-tangent bearing computation for real-world street/rail vehicle animation.
- **MapLibre GL CustomLayerInterface** (BSD-3-Clause, https://maplibre.org): Custom WebGL2 rendering layers for atmospheric starfield, fog-of-war, 3D transit arcs, and vehicle motion.

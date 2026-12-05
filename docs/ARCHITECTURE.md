# Architecture — Touracle 2.0

*Last updated: 2026-12-05. Feature status with evidence: `docs/BESTANDSAUFNAHME.md`.*

## High-level components
Touracle is a classic single-repo “static frontend + Flask backend” app.

### Frontend (browser)
Location: `project/frontend/`
- `index.html`: application shell, layout, CSS; exposes all sidebar controls
- `map.js`: Leaflet map logic, UI state, route/profile rendering, Explore, all tour workflows and the TourBook controller (loaded with the version from `/api/frontend_version` as cache buster)
- `profile.js` / `profile_hover_utils.js` / `profile_zoom.js`: elevation profile canvas and interactions
- `sidebar.js`: sidebar collapse/resize, preference bindings
- `i18n/`: UI texts in en, de, fr, es, zh-CN (`i18n.js` switches language, `#uiLanguage`)
- `config/basemaps.js`: basemap catalogue (OSM Standard, CARTO Positron, OpenTopoMap, CyclOSM)
- `diagnostics.js`: diagnostics console and performance timing (Developer Tools)
- `temperature_scale.js`: colour-scale definitions
- `tourbook/`: the TourBook PDF generator (see *TourBook PDF* below)
- `viewer/`: the integrated document viewer (see *TourBook viewer* below); PDF.js in `vendor/pdfjs/`

Core frontend responsibilities:
- render base maps (Leaflet; one user-selectable basemap for all modes, default OpenTopoMap)
- render route geometry and weather overlays/glyphs
- render **Tour day cards** on the map (one per day, perpendicular to route, re-rendered on `zoomend`) and on the profile strip
- render the editable **roadbook panel** (ride days, rest days, insert zones, stage-boundary drag handles)
- render the Explore climate overlays (temperature, precipitation, wind), wind flow lines and wind roses, and coastline/land masks (Natural Earth GeoJSON; zoom-dependent resolution)
- render the Explore climate profile panel for a clicked place (`/api/explore/climate_profile`)
- run the overnight planner UI (OSM accommodation search, user-owned overnight stops)
- manage the **Tour Project** lifecycle: `createTourPlan`, `serializeTourPlan`, `deserializeTourPlan`, open/save `.tour` files (File System Access API), one TourBook plan per tour in localStorage (`wm_tour_plan_store_v1`), autosave (1.8 s debounce)
- orchestrate the **Simulation**: collect payload, POST to `/api/tour_slot_optimizer/start`, poll `/api/tour_slot_optimizer/result/<job_id>`, render the results window (reliability, best period, year chart), apply the selected departure date
- manage `TOUR_PLAN` (central roadbook + settings object) and `WEATHER_CONTEXT` (mode, year, forecast date)
- manage user preferences in local storage (`touracle_settings`)
- fetch data from backend endpoints (including SSE streaming)

### Backend (Flask)
Location: `project/backend/`
Entry point: `project/backend/app.py`

Core backend responsibilities:
- serve static frontend assets
- serve cached coastline GeoJSON endpoints used by the frontend for land/shore rendering
- accept GPX uploads (`/api/upload_gpx`), serve embedded GPX content (`/api/gpx_content`, `/api/upload_gpx_text`) for `.tour` file round-trips
- persist session state
- sample routes into evenly spaced points; **guarantee at least one representative point per tour day** even when the sampling step exceeds the day-segment length
- fetch weather data from providers or offline stores
- compute derived, app-facing statistics; `_append_day_aggr` aggregates per-day stats across all emission branches
- run the **Tour Slot Optimizer** (`tour_slot_optimizer.py`): sweep week-aligned start candidates, score with composite weather penalty, return ranked results
- stream incremental results to the frontend (SSE)

Key backend modules:

| File | Purpose |
|---|---|
| `app.py` | Flask routes, session management, GPX upload/serve, all API endpoints |
| `route_sampling.py` | Sample GPX at regular km intervals; haversine distances |
| `weather_openmeteo.py` | Open-Meteo API; caching, circuit breaker, 429 backoff |
| `weather_meteostat.py` | Meteostat fallback provider |
| `weather_service.py` | Thread-safe provider wrapper |
| `weather.py` | Per-point statistics (percentiles, daily aggregates) |
| `climate_aggregation.py` | Multi-year climatology aggregation |
| `offline_weather_store.py` | SQLite tile DB reader; spatial lat/lon → tile lookup |
| `tour_slot_optimizer.py` | Candidate sweep, scoring model, ranked result serialiser |
| `stations.py` | Weather station index; reverse-geocoding fallback |
| `glyph_geometry.py` / `glyph_wind.py` | Glyph generation (`glyph.py` is no longer imported) |
| `period_arrays.py` / `wind_modes.py` | Per-period arrays and wind-rose accumulation for Explore |
| `overnight_planner.py` | Accommodation discovery via OpenStreetMap Overpass (`/api/overnight/discover`) |
| `stage_naming.py` | Automatic stage names (`/api/stage_names`) |
| `route_gradient.py` | Gradient data for route colouring and analysis |
| `map_tiles.py` | OpenTopoMap tiles for TourBook maps (`/api/map_image`) |
| `cover_images.py` | TourBook cover photo search and cache (`/api/cover_images/*`) |

### Offline tile store
Builder: `project/offline/build_offline_tiles_openmeteo.py`
Region jobs and budget: `project/offline/region_job.py`, `openmeteo_scheduler.py`
Offline Tile Manager (web UI, port 5003): `project/offline/manager_app.py`
Reader: `project/backend/offline_weather_store.py`

This provides a precomputed, restart-safe SQLite dataset so the Climatic Map can query climatology for many map points quickly without doing live API calls.

## Key data flows

### Tour planning (route-based)
1. Frontend uploads/chooses GPX route
2. Backend samples the route at a configured step (km); missing day buckets are filled with representative midpoint coordinates
3. Backend fetches weather (online APIs and/or cached results)
4. Backend computes statistics per sampled point and day; aggregates per-day summary via `_append_day_aggr`
5. Backend returns results to frontend via SSE (`/api/map_stream`)
6. Frontend renders map + profile; day cards placed at each day's midpoint perpendicular to the route, re-rendered on zoom

### Simulation (Tour Slot Optimizer)
1. Frontend collects TourBook shape (ride/rest day sequence, boundaries, direction `forward`/`reverse`, step daily/weekly, reference years from the Weather tab; the backend also supports `auto_compare`, which the UI does not offer)
2. `POST /api/tour_slot_optimizer/start` → returns `job_id`
3. Backend (`tour_slot_optimizer.py`) sweeps ~52 week-aligned start dates; scores each using historical weather from offline tiles or API; evaluates configured direction modes
4. Frontend polls `GET /api/tour_slot_optimizer/result/<job_id>` until done
5. Results returned as ranked candidate list; frontend renders the results window with the year chart and "Apply selected departure date"
6. Applying a date updates the start date (and direction), then re-runs the weather map stream

### Explore (tile grid)
1. Frontend chooses overlay + period (year / quarter / month) + reference years
2. Frontend requests `GET /api/strategic_grid?year=YYYY&years=...&timescale=year|quarter|month&date=MM-DD&lat_min=...&lat_max=...&lon_min=...&lon_max=...`
3. Backend loads the offline DBs for the selected years (if present) and aggregates them
4. Backend returns tile centers + climatology stats for the viewport
5. Frontend interpolates/visualizes the layer in the map view
6. A click requests `GET /api/explore/climate_profile?lat=..&lon=..&years=..` (monthly values and wind roses, bilinearly interpolated)

### TourBook PDF
The PDF is generated in the browser from the one TourBook of the tour (no second data model,
no GPX export needed). `map.js` (`_tourBookCollectInput`) gathers a plain input object: the
TourBook rows (the same values as the Excel/CSV export, unrounded), route geometry, the
elevation series, per-stage weather, overnight stops, countries along the route
(`/api/location_label`), Natural Earth coastlines and a land/water mask along the route
(`POST /api/land_mask`, GLOBE 1 km). The generator in `frontend/tourbook/` is split into:

1. `tourbook_model.js` — data preparation (pure): totals and consistency checks against the
   route, derived descent, climbs, gradient / altitude distributions, water crossings
   (ferry or bridge), climate summary, highlights.
2. `tourbook_layout.js` — theme tokens (A4 grid, colours, type scale), text wrapping and the
   page flow (a block is placed only when it fits; running headers on new pages).
3. `tourbook_components.js` — vector components: route map, elevation and climate charts,
   mini profiles, weather symbols, KPI tiles, bars, ruled note lines.
4. `tourbook_pages.js` — page modules registered in order: overview, roadbook, map,
   climate, terrain, journal. A new section is one more `register({ id, labelKey,
   available(model), render(ctx) })`.
5. `tourbook_pdf.js` — rendering: fonts (Inter, SIL OFL, `frontend/fonts/`), formatting,
   modules, footers, document properties.

Output formats (`options.format`, `layout.makeTheme`): orientation is a layout parameter,
not a transform. `portrait` (A4 portrait, the editorial TourBook), `landscape` (A4
landscape: page size, margins, footer and every module's composition change — side-by-side
charts, wider stage table with a notes column, stacked key figures, two-column terrain and
journal) and `ridebook` (the landscape system; the daily-stages module renders one page per
day: stage map, key figures, weather, climbs, overnight stay, notes, stage profile). Page
modules take their frame from the theme (`pages.frameOf`); none uses fixed coordinates.
Document order: overview, route map, daily stages, climate, terrain, journal. In portrait
the notes on the route sit under the map's stage index (no near-empty page); the climate
table continues on further pages for long tours and a wind chart uses free space.

Maps (`frontend/tourbook/tourbook_maps.js`, `backend/map_tiles.py`): the cover inset, the
main route map and the Ride Book stage maps are OpenTopoMap raster images with the tour
drawn on top as vectors (stage colours, stage numbers, start / finish, water crossings,
scale bar, north arrow, attribution). Frames are planned per format before layout
(`maps.plan`, images fetched through `options.mapImage` → `POST /api/map_image`), with the
zoom chosen so a tile pixel lands at 0.15–0.30 mm on paper (OpenTopoMap has no print
resolution; its labels keep their designed size). The backend fetches only the tiles of a
frame (≤ 120), at most two at a time server-wide, with a Touracle User-Agent, and keeps
every tile in `cache/map_tiles/opentopomap/` for good (regeneration needs no network).
Usage conditions checked on opentopomap.org/about: printed use allowed, CC-BY-SA,
attribution "Map data: © OpenStreetMap contributors, SRTM | Map style: © OpenTopoMap
(CC-BY-SA)" on every map, no mass downloads. The OSM standard tile servers are not used
(their policy forbids offline use). Without tiles the vector map (Natural Earth) is drawn.
Scale limit: a 2,000 km tour on one page is roughly 1:4,000,000 — small roads and contours
appear on the Ride Book stage maps (about 1:250,000–1:500,000), not on the overview.

Cover photo (optional): `backend/cover_images.py` searches, in parallel:
- Wikimedia Commons (MediaWiki API, no key): CirrusSearch `nearcoord:` queries around the
  route's peaks and evenly spaced route points, answered together with the file metadata
  (one request per query, at most 4 at a time): curated files (Quality images, Featured
  pictures, Valued images) within 25 km, any file within 10 km, and curated files for the
  countries.
- Openverse (no key; mostly Flickr) by the names of up to five stage towns, those next to
  the tour's peaks first. No camera position, Flickr's 1024 px rendition: ranked lower.
- Pexels, only with `PEXELS_API_KEY`. Unsplash is not used (its API requires hotlinking).

Licences: CC0 / public domain / CC BY / CC BY-SA, and CC BY-NC / BY-NC-SA while Touracle
is non-commercial (`TOURACLE_COVER_ALLOW_NC=0` turns NC off); ND licences never (the
cover crops the photo and overlays it). Excluded: photos more than 60 km from the route,
portrait formats, small files, space / satellite images, maps, vehicles and ships,
industry, people, interiors. Ranking: curated scenery first (curation counts half
without landscape or monument subject), then cultural monuments, then nice photos near
the route; distance to the route, the tour's mountains, resolution and format count;
aerial / drone views are marked down. The six shown are varied (at most two per
photographer and per spot). A Kolding–Frederiksberg search takes about 4.5 s (was 33 s).

Results and images are cached in `cache/cover_images/` (search 30 days; images forever).
Previews are Wikimedia's standard 960 px thumbnails (about 200 kB), fetched in the
background as soon as the search answers; the full image (stored 2400 px wide) is
downloaded only for the photo used. Endpoints `POST /api/cover_images/search`,
`GET /api/cover_images/<id>[/image]`. The dialog shows all six candidates as a 2 x 3 grid
(click or arrow keys; the checkbox switches to the route-map cover); the choice per tour
is kept in `localStorage` (`wm_tourbook_cover_v1`). The PDF draws the photo full-bleed
(centre crop) with a credit (title, author, licence, source; linked to the file page).
Without a photo the route-map cover is used.

The export dialog lets the user pick sections (stored in `localStorage`). Texts are
i18n keys `pdf.*`; a Chinese UI exports in English because the embedded font has no CJK
glyphs. If the generator fails, the previous single-table PDF is used as a fallback.

### TourBook workspace and viewer
TourBook is the third primary tab (`#modeNav`: Explore | Tour Planning | TourBook). It sets
`body[data-workspace="tourbook"]` on top of the `tour` app mode (the navigation script in
`index.html`, event `wm:workspacechange`), so entering and leaving never reloads or changes
the tour. The sidebar then shows `#wmZoneTourBook` (status, edition presets, contents,
cover, Download PDF / Print, Excel / CSV) and `#tourBookWorkspace` covers the map area with
the embedded viewer. Controller in `map.js` (`_initTourBookWorkspace`, `_tourBookGenerate`,
`_tourBookWorkspaceRender`); presets are section bundles (`TOURBOOK_PRESETS`, stored in
`wm_tourbook_preset_v1`; the sections themselves stay in `wm_tourbook_pdf_sections_v1`).
The Export menu is gone; its button ids moved into the workspace unchanged.
`frontend/viewer/doc_viewer.js` (+ `doc_viewer.css`) is a generic PDF viewer: it takes a
Blob, a title and optional toolbar actions and knows nothing about the TourBook. It uses
PDF.js 4.10.38 (Apache-2.0, `frontend/vendor/pdfjs/`, unmodified npm build; loaded on
first use with a dynamic `import()`, one shared worker; no CDN at runtime).

- Flow (`map.js`, `_tourBookGenerate`): the generator's jsPDF document becomes one Blob
  (`doc.output('blob')`, no base64) held as `TOURBOOK_CURRENT` together with a signature of
  the tour state it was built from (rows, stages, weather icons, wind, overnight stops,
  language). Opening the workspace shows that Blob without regenerating; a changed tour is
  marked out of date. Download PDF without a document creates one first (dialog).
- Embedded (`viewer.mount(container)`): no back button, keys only when focus is inside,
  toolbar layout by container queries (the viewer's own width).
- Rendering: pages are laid out at their PDF size, rendered lazily (IntersectionObserver)
  nearest to the current page first, at most two at a time; zooming keeps the old canvas
  scaled until the sharper one replaces it; canvases more than three pages from the view
  are released; thumbnails render one at a time when the main view is idle. PDF links
  (e.g. the photo credit) are clickable.
- Memory: one object URL while open, revoked on close / replace; the PDF.js document is
  destroyed on close / replace; nothing is stored persistently. `stats()` exposes the live
  resources (used by the tests).
- Print: where the browser shows PDFs itself (`navigator.pdfViewerEnabled`, not Safari) the
  generated PDF is printed from a hidden iframe; otherwise the pages are rendered at
  200 dpi and printed alone (`@page` = the PDF page size, the app is hidden in print media).
- Texts: i18n keys `viewer.*` (en, de, fr, es, zh-CN).

## Caching and persistence
- Uploaded GPX files: `project/data/sessions/<session>/uploads/` (older `project/data/uploaded_*.gpx` are still read)
- Session state: `project/data/session_state.json` (all sessions in one file)
- Debug artifacts: `project/debug_output/`
- Stats caches (online requests / derived stats): `project/cache/stats/` (backend-managed)
- Offline tile DBs: `project/cache/offline_weather_*.sqlite` (local only, not in Git); Open-Meteo request ledger `project/cache/openmeteo_request_ledger.sqlite`
- TourBook map tiles and cover photos: `project/cache/map_tiles/`, `project/cache/cover_images/`
- TourBook plan (one per tour): browser `localStorage['wm_tour_plan_store_v1']`, `wm_active_tour_plan_id_v1`, `wm_tour_snapshot_v1`
- Tour Project files (`.tour`, `format: touracle-tour-project`, `schemaVersion: 1`): user filesystem; embedded GPX + TourBook plan + settings + weather context
- Weather context (`WEATHER_CONTEXT`) and preferences (`touracle_settings`): browser localStorage

## Tech stack summary

| Layer | Stack |
|---|---|
| Backend | Python 3.11+, Flask, pandas, gpxpy, numpy, sqlite3 |
| Frontend | Vanilla JS + Leaflet 1.9.4, Canvas 2D (profile / glyphs) |
| Export | xlsx-js-style 1.2.0 (Excel), jsPDF 2.5.1 (TourBook PDF; autoTable for the fallback table PDF), PDF.js 4.10.38 (viewer, bundled) |
| Testing | pytest; 49 test files (snapshot, SSE, integration, frontend source checks) |
| Packaging | PyInstaller Windows EXE via GitHub Actions |

## Operational considerations
- Offline builder is single-threaded by design and can be rate-limited (HTTP 429). It is restart-safe using `build_state`.
- Offline SQLite databases are kept out of Git (Git LFS is configured only for `releases/windows/**`).
- Live Open-Meteo lookups (Premium, Forecast) share the IP and the daily limit with offline download jobs.
- Endpoints without a frontend caller (`/api/map`, `/api/weather_profile`, `/api/strategy_map`, `/api/tour_slot_optimizer/progress/<id>`, `/table`) and hidden code paths (season timeline, tour bands, profile priming) are listed in `docs/BESTANDSAUFNAHME.md`.


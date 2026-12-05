# Touracle 2.0 — App Description

*Last updated: 2026-12-05 · Touracle 2.0 · verified against the running app at commit `113c5e25` (see `docs/BESTANDSAUFNAHME.md`)*

## Purpose

Touracle (repository name: WeatherMap) is a local-first web application for planning cycling and bikepacking tours with weather awareness.

It has three modes, selected in the sidebar header:

| Mode | What it does |
|---|---|
| **Explore** (start mode) | Climate map of Europe from the offline tile store: temperature, precipitation or wind for a year, quarter or month, averaged over selectable reference years. A click on the map opens a climate profile of that place. |
| **Tour Planning** | Import a GPX route, load the weather along it day by day, plan stages and rest days, find accommodation, compare alternative start dates (simulation) and analyse the route. |
| **TourBook** | Create a designed PDF TourBook of the tour (three editions, three formats, cover photo) and read, print, share or download it in the built-in viewer. Excel and CSV exports of the tour days. |

The core design intent is to make route and date decisions easier by showing weather signals resolved in space and time (not a single city forecast) and by keeping map, profile and documents consistent.

---

## 1 — Explore

- **Period:** whole year, Q1–Q4 or a single month.
- **Map overlay:** Temperature, Precipitation, Wind (speed and dominant directions) or None.
- **Reference years:** seven mutually exclusive options: All years, Last three years, or a single year (2025 … 2021). The same choice drives the Tour Planning weather tab.
- **Wind visualization:** animated flow lines and dominant wind directions over any overlay. Arrows always point downwind.
- **Climate profile:** click any point for a panel with location name, mean annual temperature and precipitation, monthly temperature and precipitation charts (thirds of a month, P25/P75 whiskers) and twelve monthly wind roses. Values are interpolated between the four nearest ~50 km cells.
- **Cursor tooltip** with the climate values under the mouse, and an in-map legend.
- **Map preferences (Explore only):** wind density, animation speed, interpolation, include sea areas.

## 2 — Tour Planning

### Route
- **Import GPX** from the *Tour* menu or the drop zone in *Preferences → Route & GPX*. After import the tour starts on 1 June with 7 days, and the route, profile and weather load automatically.
- Route summary: start → finish (reverse geocoded), distance, elevation gain, riding and rest days.
- **Departure, arrival, duration** (1–60 days).
- *Route* menu: **Reverse tour**, **Fit entire tour on map**, **Route colours** (stage colours or gradient).
- **Export GPX** from the *Tour* menu.

### Weather (tab *Weather*)
- **Source:** *Historical* (climatology of the selected reference years) or *Forecast* (Open-Meteo, only when the whole tour lies within the next 14 days).
- **Route weather mode** (Preferences): *Standard* reads offline tiles only; *Premium* samples weather day by day along the route via Open-Meteo.
- **Load route weather** streams stations, profile and day cards (Server-Sent Events). A progress bar is shown, and a Stop button appears while loading.
- Summary: average temperature, total rain, average wind and lucky days.
- **Weather day cards** along the route: temperature, weather icon, rain, a lucky-day dot and the weekday.

### Route profile & tour weather
- Elevation profile with day boundaries, daytime temperature line, typical temperature range, daily precipitation bars and wind along the route (headwind/tailwind).
- Summary cards: average temperature, precipitation, headwind and good-weather days.
- Horizontal zoom (buttons, mouse wheel), pan with the middle mouse button, close/open, resizable height.
- The profile cursor is synchronised with a marker on the map; hovering the route shows a tooltip.

### Stages (button *Stages*)
- Day-by-day stage panel: date, start → finish, distance, climbing, weather, headwind.
- **Drag stage boundaries** on the profile.
- **Insert a ride or rest day** between two days (hover the gap), **delete a day**, **add a note** to a day.
- Stage names are derived automatically from places along the route.

### Overnight (tab *Overnight*)
- **Search accommodations** around the visible stage arrivals (OpenStreetMap via Overpass): camping, hotel, hostel, bivouac; radius 5–60 km.
- Toggle results and search areas on the map.
- **Your overnight stops:** right-click the map or pick a result, assign it to a stage, set the status (*Planned*/*Booked*) and add notes. Overnight stops are stored in the tour file.

### Simulation (tab *Simulation*)
- Compares alternative start dates for the planned tour shape (riding and rest days, stage boundaries), step *daily* or *weekly*, direction *forward* or *backward*. The reference years come from the Weather tab.
- The results window (movable) shows a reliability assessment, the best departure period, averages, and a chart of lucky days, precipitation, temperature and headwind across the year.
- **Apply selected departure date** sets the start date and reloads the weather.

### Analysis (tab *Analysis*)
- Distance, elevation gain, average climbing gradient, riding/rest days, stage lengths, gradient distribution, and a summary of the loaded weather.

### Tour files
- *Tour* menu: **Open Tour…**, **Save Tour**, **Save Tour As…** (`.tour`, JSON, `format: touracle-tour-project`, `schemaVersion: 1`, GPX embedded), **Import GPX…**, **Export GPX**.
- Saving uses the browser's file dialog (File System Access API: Chrome or Edge, on `localhost` or HTTPS). Other browsers show a hint instead.
- The sidebar shows *Saved* / *Modified* and the file name. The TourBook plan is autosaved in the browser 1.8 s after a change (one plan per tour).
- After a reload, the session restores the mode, route, dates and weather.

## 3 — TourBook

- **Create TourBook…** opens a dialog with the sections (Overview, Route map, Daily stages, Climate report, Terrain & difficulty, Travel journal) and up to six freely licensed cover photos from along the route, with credit. Sources: Wikimedia Commons, Openverse, optionally Pexels.
- **Edition:** Compact, Standard or Travel Edition.
- **Format:** Portrait (A4), Landscape (A4) or Ride Book (A4 landscape, one page per riding day).
- Topographic maps (OpenTopoMap, cached locally) with numbered stages.
- **Built-in viewer:** thumbnails, page navigation, zoom, fit page/width, full screen.
- **Document actions:** Download PDF, Print, Share (Web Share API; on macOS also Finder and Mail).
- Status: *not created*, *up to date* or *out of date* (offers an update after tour changes).
- **Tour data:** Excel (XLSX) and CSV of the tour days.

## 4 — Preferences

| Group | Contents |
|---|---|
| Language & Region | English, Deutsch, Français, Español, 简体中文 |
| Map & Display | Basemap (OpenStreetMap, CARTO Positron, OpenTopoMap (default), CyclOSM); wind look and map drawing (Explore) |
| Route & GPX | GPX drop zone, weather-station separation (5–200 km) |
| Weather Preferences | Lucky-day conditions (temperature range, max rain, max headwind, max tailwind), route weather mode (Standard/Premium), wind weighting, weather stream details |
| Data & Export | Save/restore a settings snapshot (settings also save automatically) |
| Developer Tools | Diagnostics console with status bar, performance timing |

The fold-out **How Values Are Calculated** explains the values of the current mode.

Further UI elements: a map button that downloads a PNG snapshot of the view, and a Client/Server version badge that warns when the server runs older code.

---

## Data Sources and Storage

| Data | Location | Note |
|---|---|---|
| Uploaded GPX files | `project/data/sessions/<session>/uploads/` | Older uploads in `project/data/uploaded_*.gpx` are still read |
| Session state | `project/data/session_state.json` | One entry per browser session |
| Offline tile DBs | `project/cache/offline_weather_YYYY.sqlite` | One per year (currently 2021–2026, plus `2021_wide`); local only, not in Git |
| Stats caches | `project/cache/stats/`, `project/cache/meteostat_daily/` | Online lookups |
| Map tiles for the TourBook | `project/cache/map_tiles/opentopomap/` | Kept, so regenerating works offline |
| Cover photos | `project/cache/cover_images/` | Search results 30 days, images permanent |
| Browser preferences | `localStorage['touracle_settings']` | Thresholds, display, years |
| TourBook plan | `localStorage['wm_tour_plan_store_v1']`, `wm_active_tour_plan_id_v1`, `wm_tour_snapshot_v1` | One plan per tour |
| Tour files | `.tour` on the user's disk | GPX embedded |

### Weather data
- **Offline first:** Explore and the Standard route weather mode read only the SQLite tile store (~50 km grid, Europe and nearby seas; an Africa extension is being downloaded by the Offline Tile Manager).
- **Online:** Premium mode and Forecast use the Open-Meteo API (archive and forecast), with Meteostat as fallback for historical values. A circuit breaker on HTTP 429 and a request ledger (`openmeteo_request_ledger.sqlite`) protect the API limits.

### Offline Tile Manager
`project/offline/manager_app.py` (port 5003) is a separate web UI that runs and monitors offline download jobs (`region_job.py`, `build_offline_tiles_openmeteo.py`). It respects a weighted Open-Meteo request budget. It is not part of the Touracle interface.

---

## Architecture Summary

| Layer | Stack |
|---|---|
| Backend | Python 3.11+, Flask, pandas, numpy, sqlite3, reverse_geocoder, meteostat |
| Frontend | Vanilla JS, Leaflet 1.9.4, Canvas 2D; i18n in 5 languages |
| Documents | jsPDF 2.5.1 (TourBook), PDF.js 4.10.38 (viewer, bundled), xlsx-js-style 1.2.0 (Excel), html2canvas (snapshot) |
| Testing | pytest, 49 test files |
| Packaging | PyInstaller Windows EXE via GitHub Actions |

Key architectural decisions:
- **Offline-first weather:** the SQLite tile DB is checked before any API call.
- **SSE streaming:** route, profile, weather stations and day segments are streamed incrementally (`/api/map_stream`).
- **Weather-free tour plan:** the saved plan stores geometry and settings only; weather is derived at render time.
- **Session scoping:** each browser session has its own server-side state.
- **Version from Git:** the app version is the Git commit (`/api/frontend_version`), shown in the UI.

---

## Privacy and Locality

The app runs on your own machine; GPX files, tour files and caches stay inside `project/` or on your disk. External requests are anonymous and contain coordinates or place names only:
- Open-Meteo / Meteostat (Premium, Forecast, fallback),
- OpenStreetMap Overpass (accommodation search),
- Wikimedia Commons, Openverse, optionally Pexels (cover photos),
- tile servers for the basemap (OSM, CARTO, OpenTopoMap, CyclOSM),
- CDNs for Leaflet, jsPDF, xlsx-js-style and html2canvas (unpkg, jsDelivr).

The map does not start without internet access, because Leaflet is loaded from a CDN.

---

## Known limitations (Touracle 2.0)

See `docs/BESTANDSAUFNAHME.md` for details and evidence.
- No working demo route: `project/data/milano_to_rome_demo.gpx` is a placeholder. Import your own GPX.
- *Wind weighting* in Preferences is stored but has no effect yet.
- After *Open Tour*, the title shows the internal upload name instead of the route name.
- Saving a tour file needs Chrome or Edge (File System Access API).

## Non-Goals (current scope)

- user accounts or authentication
- a hosted SaaS deployment
- forecasts beyond the Open-Meteo 14-day horizon
- perfect meteorological correctness in all edge cases
- worldwide offline tile coverage (Europe now, Africa in progress)

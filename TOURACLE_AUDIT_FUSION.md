# Touracle Independent Technical Project Audit

**Audit date:** 2026-11-25  
**Auditor/runtime model:** mai-code-2-flash (Copilot Fusion / Copilot SDK)

> Classification note: statements marked **Verified** were established from source, local runtime endpoints, browser state/screenshots, or repository state. **Observed** means a runtime symptom was seen in prior or current browser/server diagnostics. **Suspected** means source evidence exists but a complete runtime proof was not available. **Recommendation** is advisory.

## 1. Executive Summary

Touracle is substantially more than a prototype: it has a working Flask backend, a large offline SQLite dataset, an integrated Leaflet/Canvas frontend, Tour Project persistence, Tour Planning, Explore/climate rendering, overnight planning, simulation-run machinery, and export workflows. The project is demonstrably capable of useful local operation.

The overall implementation is still **medium-maturity and operationally fragile** rather than production-ready. The principal concern is architectural concentration: the backend entry point is 7,376 lines and the main frontend is 25,811 lines, with substantial duplicated state and legacy compatibility branches. Runtime behavior is sensitive to browser concurrency, frontend cache state, server restarts, and long-lived shared processes.

The current project is also internally inconsistent: documentation still describes Active/24h Explore behavior and a floating map period selector even though the implementation has moved toward Preferences-only 24h controls. The current server advertises the old startup HEAD `84fb629e-dirty`, while the repository HEAD is `1100716c`; this makes release identification ambiguous.

**Overall health:** Amber/red.

**Three most important findings**

1. **High architectural concentration and state duplication** in `project/backend/app.py`, `project/frontend/map.js`, and `project/frontend/index.html` creates broad blast radius and makes regressions likely.
2. **Frontend performance and request concurrency are still risky**, especially wind animation, repeated raster redraws, `requestAnimationFrame` loops, 429 responses, and stale/duplicate strategic-grid traffic.
3. **The verification system is not fully trustworthy**: many frontend tests assert source text rather than behavior, browser tools are separate scripts not integrated into pytest, and collecting the whole test tree currently reports two collection errors.

---

## 2. Product and Requirements Overview

### Intended product scope

Touracle is intended to combine:

- Tour Planning based on GPX routes.
- Per-day weather cards, elevation/profile overlays, day segmentation and rest stops.
- Tour Project persistence and `.tour` open/save workflows.
- Excel/PDF TourBook exports.
- Simulation runs/ranking candidate tour departure windows.
- Overnight/accommodation planning.
- Explore/climate map overlays for temperature, precipitation, wind and None.
- Offline-first climate and historical weather access.

The documentation describes Touracle as local-first and private, but it also includes live online fallback and external reverse-geocoding providers.

### Core modes

| Mode | Documented responsibility | Actual implementation |
|---|---|---|
| Tour Planning | Route sampling, per-day weather, roadbook, profile and TourBook exports | Broad implementation in Flask SSE and monolithic frontend; substantial tests and runtime code exist |
| Explore/Climatic Map | Area-level 24h climatology raster and climate workspace | Strategic grid, climate profile, canvas layers, preferences and 17 time buttons implemented |
| Simulation Run | Rank departure windows | Backend optimizer and frontend polling/result UI exist |
| OvernightPlanner | Discover and manage overnight stops | Implemented in frontend/backend, with offline and OSM-related code |

### Requirements evolution and contradictions

The repository contains several generations of requirements:

- Older Climatic Map docs describe `Active` and `24h` modes, an Active-time preference, and `mode=full_day|active`.
- The implementation is still partially compatible with Active in Tour Planning and backend helpers.
- Newer frontend work removes Explore Active UI and uses 24h-only state, but old docs and the Strategic Grid API documentation remain outdated.
- `project/STRATEGIC_AGGREGATION.md` and `docs/WEATHER_VALUE_REFERENCE.md` still describe both modes.
- `docs/USER_MANUAL.md` still describes floating climate controls and Active time in Climatic Map.
- The implementation now contains a Preferences 1+4+12 time selector and removed or hidden dropdown controls, which is not documented consistently.

These contradictions are a maintenance risk because future developers can implement against obsolete contracts.

---

## 3. Architecture Overview

### High-level architecture

```mermaid
flowchart TD
    Browser[Browser / Vanilla JS] --> Leaflet[Leaflet map]
    Browser --> Canvas[Canvas heat/wind/profile]
    Browser --> Settings[localStorage SETTINGS]
    Browser --> SSE[/api/map_stream SSE]
    Browser --> Strategic[/api/strategic_grid]
    Browser --> Profile[/api/explore/climate_profile]
    Browser --> Files[/api/upload_gpx / gpx_content / tour project]

    SSE --> App[Flask app.py]
    Strategic --> App
    Profile --> App
    Files --> App

    App --> WeatherService[WeatherService worker]
    App --> Offline[OfflineWeatherStore / year SQLite]
    App --> Climate[climate_aggregation.py]
    App --> Session[Session JSON files]
    App --> Cache[Stats / weather cache]
    WeatherService --> Online[Open-Meteo / Meteostat / Nominatim]
```

### Backend

- Framework: Flask with threaded server.
- Entry point: `project/backend/app.py`.
- Monolithic size: 7,376 lines.
- 28 Flask route decorators in the application.
- Major modules:
  - `weather_service.py`
  - `weather_openmeteo.py`
  - `climate_aggregation.py`
  - `offline_weather_store.py`
  - `route_sampling.py`
  - `weather.py`
  - `tour_slot_optimizer.py`
  - `stations.py`
  - `glyph_geometry.py`

The backend uses:

- SQLite for offline tile climatology.
- In-memory LRU/TTL caches.
- Session JSON files.
- Disk stats caches.
- A serialized WeatherService worker queue.
- `threading.Lock`, `Condition`, `Event`, `Queue`, and stream-token coordination.
- SSE for long-running route weather updates.
- Flask debug mode and reloader disabled.

### Frontend

- `project/frontend/index.html`: 5,219 lines.
- `project/frontend/map.js`: 25,811 lines.
- Additional profile/sidebar/config modules exist, but the main app behavior is concentrated in `map.js`.
- Leaflet manages the base map and panes.
- Custom canvas layers render temperature/rain/wind rasters and particles.
- Browser localStorage holds preferences and TourPlans.
- Server session cookies hold session identity.

The frontend has more than 50 RAF/timeout/setInterval or observer-related usages, and `map.js` has 57 direct `innerHTML` assignments plus many generated markup paths.

### Data storage

Offline SQLite databases are the principal Explore/Tour climate source:

- `tiles`
- `climatology`
- `riding_hourly`
- `build_state`
- `meta`

Important indexes:

- `tiles.tile_id`
- climatology composite primary key `(tile_id, month, day)`
- `idx_climatology_mmdd`
- `idx_riding_hourly_mmdd`

There is no longitude/latitude spatial index on `tiles`; tile lookup is primarily application-computed.

The cache footprint currently contains:

- 5.1 GB offline cache.
- 423 MB session directory.
- 7,025 cached stat files.

---

## 4. Data Structures and Interfaces

### Strategic Grid API

`GET /api/strategic_grid` is the Explore map data contract.

Inputs include:

- `years`
- `timescale`
- `date` or `start_date/duration_days`
- viewport bounds
- Lucky thresholds

The response contains tile points and:

- `temperature_c`
- `precipitation_mm`
- `rain_probability`
- `wind_speed_ms`
- `wind_dir_deg`
- `wind_var_deg`
- `lucky_day_count/lucky_ride_count`
- `years_selected`
- `mode`
- `timescale`
- `sample_days`
- `bbox`
- `tile_km`

### Climate Profile API

`GET /api/explore/climate_profile` supplies the lower climate workspace:

- location metadata
- monthly temperature thirds
- precipitation thirds
- 12 monthly wind sectors
- reference-year resolution
- backend timings

### Tour SSE API

`GET /api/map_stream` is the principal Tour Planning weather contract.

It is highly parameterized and emits:

- route/profile data
- station events
- done/error events
- progress events
- weather provenance

The many request parameters include GPX path, sampling step, historical year span, weather mode, active-hours fields, comfort thresholds and reuse flags.

### Shared state

Important duplicated state:

- `STRATEGIC_STATE` vs `SETTINGS`
- hidden legacy `strategicTimescaleSelect` vs contextual time buttons
- hidden legacy `strategicTemporalPeriodSelect`
- selected overlay in multiple selectors
- frontend cache key vs backend aggregation cache key
- server session state vs browser localStorage
- TourPlan state vs session GPX state

This duplication is a direct source of stale-response and stale-render risks.

### Interface inconsistencies

- Several frontend cache keys include `mode`, while the Explore implementation now fixes mode to 24h.
- Backend strategic endpoint still documents `mode=active|full_day`.
- Frontend and backend compatibility code still contains Active branches.
- The climate profile is independent of Explore time period in the frontend, but documentation and names still imply map-period coupling.
- Tour Planning active-hour logic remains in backend streaming code even though the Explore UI has removed Active mode.

---

## 5. Feature Status Matrix

| Feature/subsystem | Status | Evidence |
|---|---|---|
| Tour Project save/load/open | **Partially working** | `_tourPlanSaveAsFile`, `/api/gpx_content`, `/api/upload_gpx_text`, project serialization; runtime file-picker verification incomplete |
| GPX upload/import/export | **Partially working** | `/api/upload_gpx`, `/api/upload_gpx_text`, `/api/gpx_content`; browser file-dialog behavior not fully verified |
| Tour Planning route/SSE | **Partially working** | Broad implementation and tests exist; runtime degradation remains possible because of worker/SSE complexity |
| Tour roadbook/profile | **Working** | Significant source and browser-oriented scripts; no complete live Tour workflow proven in this audit |
| Tour slot optimizer | **Unverified** | Backend/frontend code and tests exist, but no live browser run in this audit |
| OvernightPlanner | **Partially working** | Implemented API/frontend; browser evidence is limited |
| Climate Profile | **Working/partially verified** | Live probe returned HTTP 200 in ~40 ms after warm cache; cold behavior can still be slow |
| Strategic Grid | **Partially working** | Live 2025 grid returned 200; a warm request took ~7.58 s in a direct probe; admission control is present |
| Temperature overlay | **Working/verified visually in prior runtime** | Browser screenshots showed spatial temperature distribution |
| Precipitation overlay | **Working/verified visually in prior runtime** | Browser screenshots showed spatial rain distribution |
| Wind raster and glyphs | **Partially working** | Current code has static arrows and particle animation, but browser responsiveness and stale-loop cleanup are not fully proven |
| Wind animation | **Partially working** | Separate canvases, 30 FPS throttle and clear/stop logic exist; rAF browser probe did not complete |
| None overlay | **Working** | Clear/remove code exists and None screenshots show basemap |
| 1+4+12 time selector | **Working/verified in browser code** | 17 buttons exist and the browser snapshot showed active state |
| Strategic year selection | **Working/partially verified** | Preferences buttons update state and backend years; backend response differed by year set |
| 24h Explore | **Partially working** | Frontend/backend normalize to 24h, but outdated Active code and docs remain |
| Three-section Preferences | **Working/partially verified** | DOM geometry screenshot showed global, contextual and advanced sections |
| Advanced Preferences scrolling | **Partially working** | Dedicated advanced container exists; live scroll behavior was not fully proven |
| File export toolbar | **Partially working** | Action bindings exist, but XLS/CSV/PDF/GPX runtime success was not all proven |
| Offline data | **Partially working** | 2021–2025 DB builds are complete; 2026 DB is 3574 errors |
| Concurrency protection | **Working** | Strategic Grid has one active computation, coalescing, 429 rejection and waiter limits |

---

## 6. Frontend and UX Assessment

### Strength

- The application uses an understandable local-first browser UI.
- Explore and Tour modes are visually separated.
- The new contextual time selector is compact and clear.
- The 24h/Explore label is consistent in recent runtime snapshots.
- Dedicated climate charts and wind roses exist.
- The Preferences advanced area is now conceptually separated and scrollable.

### Weaknesses

#### Frontend monolith

`map.js` is 25,811 lines and `index.html` 5,219 lines. The browser code combines:

- map setup
- weather fetching
- SVG/Canvas rendering
- Tour Planning
- Sidebar/Preferences
- export workflows
- overnight planning
- tour projects
- diagnostics
- session state

This creates hidden dependencies and makes focused review/testing difficult.

#### State duplication

Selected years exist in:

- `STRATEGIC_STATE`
- `SETTINGS`
- hidden year controls
- backend request parameters
- cache keys
- response metadata

Time selection exists in:

- `STRATEGIC_STATE`
- legacy hidden dropdown state
- new contextual buttons
- `SETTINGS.climateTimescale`
- backend requests

The implementation now contains synchronization functions, but there is still no single authoritative state object with one-way update semantics.

#### Wind animation

The wind implementation now has separate static and particle canvases and a 30 FPS throttle. However:

- Particle count is still dynamic up to 360.
- Static glyph count and particle count can scale with viewport.
- Move/zoom/resize triggers `_renderStrategic()` and can restart/rebind work.
- Browser rAF probes did not complete in the available shared page environment.
- Multiple Chrome renderer processes are present, and 429 console events have appeared during rapid state changes.

The animation should not be considered fully proven under sustained pan/zoom until a clean isolated Playwright browser run is completed.

#### Layout

The climate workspace has a responsive 66:34 map/workspace implementation, but exact behavior depends on persisted profile height and legacy height migration. The screenshot evidence showed top/bottom alignment in the current viewport.

At 1024×768 and 1920×1080, profile height needs to be recalculated as viewport changes. Legacy persisted heights can distort the first load.

#### Progress handling

Strategic Grid progress uses frontend cache/fetch status and only reports 12%/100%/canceled. This is not a real backend progress percentage. It is a coarse loading/completion indicator.

Climate Profile has an independent progress mechanism, but the two can overlap and are not coordinated.

#### Runtime browser responsiveness

Observed browser evidence:

- 429 console errors during rapid time/overlay changes.
- Repeated strategic-grid requests could be aborted or rejected.
- Shared browser performance probes stalled while wind and strategic traffic were active.
- Browser/process CPU was not measured cleanly enough to establish a precise FPS number.

It is reasonable to classify this as partially resolved, not fully resolved.

---

## 7. Backend and Data Assessment

### Backend structure

`app.py` is doing too many unrelated jobs:

- Flask routes
- session management
- GPX upload
- geocoding
- offline store resolution
- strategic aggregation
- climate profile
- SSE
- Tour slot optimizer
- static/debug serving

This is the main maintainability risk.

### Strategic Grid

Strength:

- One active strategic computation.
- Identical request coalescing.
- Maximum five waiters.
- 429 rejection for overlapping non-identical work.
- In-memory cache.

Weakness:

- Cold/large requests can still take many seconds.
- The frontend immediately retries 429s once, and rapid slider/time changes can produce abort/429 events.
- `timescale`/range cache keys and frontend cache keys must stay synchronized.
- The frontend currently has stale-response guard logic, but it does not cancel backend computation.

Current direct runtime probe:

- Climate profile: HTTP 200, 39.979 ms warm.
- Strategic grid: HTTP 200, 7.578951 s.

### Climate Profile

The code uses short-lived read-only SQLite connections for key tile reads, explicit cleanup and in-process reference-year caching.

Strength:

- Missing tile/valid follow-up behavior is designed to recover.
- Warm climate profile is now fast.

Residual risks:

- Cold reference-year evaluation can be expensive.
- The 30-second frontend timeout remains a safeguard.
- Concurrent strategic grid and climate profile are independent in current endpoints, but shared worker/process pressure can still affect the browser.

### Offline data

Verified on disk:

| Year | Size | Build state |
|---|---:|---|
| 2021 | 672 MB | 3716 done |
| 2022 | 733 MB | 4077 done |
| 2023 | 805 MB | 4503 done |
| 2024 | 966 MB | 5456 done |
| 2025 | 965 MB | 5456 done |
| 2026 | 496 KB | 3574 errors |

This means 2021–2025 coverage is complete, while 2026 is unusable at the present build state.

### Online fallback

The app still contains online weather fallback and external reverse geocoding. It does not satisfy an absolute offline-only Tour/Tour Planning guarantee in all branches.

The Explore climate profile and strategic tile store are intentionally offline-oriented, but the Tour route still uses online/fallback code. Documentation says local-first/offline-first, not exclusively offline.

### Session persistence

Session state uses:

- JSON session files.
- Cookies with session IDs.
- Uploaded GPX files under session directories.
- In-memory session maps.

The system currently has 423 MB of session data. There is no audit proof of bounded retention or cleanup.

### Security/operational exposure

`app.py` starts with:

- `host='0.0.0.0'`
- `debug=True`
- no reloader
- threaded server

It exposes:

- `/debug/<path>` artifacts.
- session state endpoints.
- GPX upload/export endpoints.
- SSE endpoints.
- externally accessible server if network-open.

There is no authentication or authorization model. For a local-only trusted-LAN prototype this may be intentional, but the current code is not suitable for an exposed public deployment.

### Runtime version

Critical inconsistency:

- Repository HEAD: `1100716c`
- `/api/session`/`/api/frontend_version` during this audit: `84fb629e-dirty`

This proves the browser-facing server was started from an older version marker or was not restarted after commit/change. The server process is tied to port 5002 and must be restarted or versioned explicitly for release verification.

---

## 8. Testing and Verification

### Automated tests

- 47 test files under `project/tests`.
- 253 test function definitions counted from source.
- 308 tests are parametrized/collected before collection errors.
- 43–45 relevant tests passed in prior targeted runs.
- 64 relevant tests passed in earlier mixed runs.

### Collection failure

Running pytest collection across the repository reports:

- `project/debug_output/test_wind_glyphs.py`
- `project/debug_output/test_wind_glyphs_centered.py`

Both fail with `ModuleNotFoundError: backend` when the repository is not in the expected import context.

Therefore, a plain repository-wide pytest collection is not currently clean.

### Test quality

There are strong backend tests for:

- session isolation
- Strategic Grid admission
- climate profile aggregation
- missing data
- SSE/session isolation
- offline route spans
- concurrency

There are many frontend tests that only read source text and assert for identifiers or substrings. These prove static structure, not visual behavior.

Browser scripts exist under `tools/`, including:

- `verify_explore_mode_isolation.py`
- `verify_explore_information_workspace.py`
- `verify_explore_monthly_chart_geometry.py`
- `verify_tour_route_info_sidebar.py`

They are useful, but they are standalone scripts rather than integrated CI gates.

### Browser verification

Browser snapshots from prior runtime sessions verified:

- Explore map loads.
- Climate profile location workspace renders.
- 17 time buttons can be visually presented.
- Temperature/precipitation/wind overlays and None could be selected.
- Wind particles and static glyphs were partially visible.
- 429 console events occurred during rapid requests.
- Browser responsiveness probes stalled in the shared browser environment.

The browser evidence is insufficient to claim precise FPS or sustained zero-regression performance.

---

## 9. Technical Debt and Risk Register

| Priority | Finding | Affected subsystem | Evidence | Severity | Practical consequence | Status |
|---|---|---|---|---:|---|---|
| P0 | Monolithic backend | `app.py` | 7,376 lines, 28 routes, session/SSE/offline/provider/export logic combined | Critical | Small changes have broad blast radius | Verified |
| P0 | Runtime version drift | Flask startup/app version | HEAD `1100716c`, server advertises `84fb629e-dirty` | Critical | Browser and backend acceptance can test different source states | Verified |
| P0 | Browser/main-thread wind pressure | `map.js` wind renderer | 25,811-line frontend, 360 particles, rAF loop, canvas + raster redraw | Critical | Panning, overlays and time selection can become delayed | Suspected/Observed |
| P1 | Shared frontend/backend state duplication | Strategic years/time/overlay state | `STRATEGIC_STATE`, `SETTINGS`, hidden dropdowns, cache keys and responses | High | Stale overlays or stale years | Verified |
| P1 | 429s under rapid selection | Strategic Grid frontend/backend | Browser console 429 events | High | Request loops/retries and poor responsiveness | Observed |
| P1 | Documentation/implementation contradiction | Docs | User manual and weather reference describe Active; implementation is 24h-only Explore | High | Incorrect operator/developer assumptions | Verified |
| P1 | Plain pytest collection fails | Test suite/debug scripts | 2 debug_output collection/import errors | High | CI/release gates are not reliable | Verified |
| P1 | Development server exposed with debug | Flask startup | `host=0.0.0.0`, `debug=True`, public debug route | High | Unsafe if exposed beyond trusted LAN | Verified |
| P1 | Incomplete 2026 offline DB | Offline cache | 3574 build-state errors, 496 KB file | High | Year selection cannot reliably use 2026 | Verified |
| P1 | Session/cache bloat | Session/cache storage | 423 MB sessions, 5.1 GB cache, 7,025 stat files | High | Disk growth, slower startup, privacy footprint | Verified |
| P2 | Frontend source-string test overuse | Test suite | Many `read_text()` and substring assertions | Medium | False confidence in runtime behavior | Verified |
| P2 | Online fallback ambiguity | Tour Planning provider branch | Nominatim/Open-Meteo/Meteostat and fallback branches | Medium | Offline-only claims can fail | Verified |
| P2 | Legacy Active/backend branches remain | app and climate aggregation | `mode=active`, active-hour helpers, lucky ride branches | Medium | Maintenance complexity | Verified |
| P2 | InnerHTML/XSS surface | `map.js`, `index.html` | 57 direct assignments and dynamic html builders | Medium | User-controlled names/notes could become unsafe if escaping misses a path | Suspected |
| P2 | Cold/large Strategic Grid cost | `climate_aggregation.py` | 7.58 s direct current probe | Medium | User waits despite concurrency fix | Verified |
| P2 | Prefs/advanced layout fixed sizing | index/CSS | `settingsView` 64vh, advanced section 135 px in snapshot | Medium | Smaller screens may reduce advanced usability | Verified/Observed |
| P2 | Shared worker queue can wait indefinitely | `weather_service.py` | Event waits have no visible request deadline | Medium | Tour requests can stall backend threads | Suspected |
| P2 | SQLite shared connection still in Tour store | `OfflineWeatherStore._conn` | shared lock/connection exists for Tour/offline classes | Medium | Different request paths may serialize differently | Verified |
| P3 | README/architecture version markers stale | Docs | map.js v151 notes, old Climatic Map wording | Low/Medium | Documentation drift | Verified |

---

## 10. Recommended Development Roadmap

### 1. Establish a known-good runtime baseline

Before feature work:

- Restart 5002 from the exact committed HEAD.
- Make version reporting include both git SHA and dirty state consistently.
- Record PID, source path, client bundle SHA and server SHA.
- Freeze a screenshot and API baseline.

### 2. Separate backend responsibilities

Do not rewrite everything. Extract in bounded steps:

- Session/store module.
- Strategic Grid route/module.
- Climate Profile route/module.
- Tour SSE route/worker module.
- Static/session/file upload utilities.

The 7,376-line `app.py` should become an application composition file rather than the complete system.

### 3. Remove Explore Active compatibility remnants

- Remove Active-mode API parameters for Explore.
- Remove Active-mode cache-key and response branches from Explore.
- Remove obsolete frontend helpers and lucky-ride Explore branches.
- Preserve only genuine Tour Planning active-hour use, if needed.
- Update all docs and tests.

### 4. Make one authoritative Explore state

Create a small typed state/controller with:

- overlay
- years
- timescale
- period
- wind on
- wind density
- animation speed
- viewport identity
- response serial

Eliminate hidden legacy dropdown synchronization and independent cache state.

### 5. Stabilize weather data requests

- Replace 429-prone rapid scrubbing with a single latest-request model.
- Use a short debounced fetch and stale-response cancellation.
- Keep separate but bounded worker queues for Strategic Grid and Climate Profile.
- Return real progress when backend stages are measurable.
- Add bounded queue/waiter metrics.

### 6. Optimize wind rendering

- Stop particles when overlays change or wind is disabled.
- Use a visible-particle cap and 30 FPS throttle.
- Separate raster, static glyph and particle canvases.
- Avoid `_renderStrategic()` on every observer event.
- Add a foreground-only loop and visibility API.
- Verify CPU and rAF after sustained 30-second interaction.

### 7. Improve test architecture

- Fix debug-output test imports or move debug tests out of pytest discovery.
- Replace source-substring frontend tests with browser interaction assertions.
- Integrate Playwright smoke tests into a small, defined suite.
- Add exact 2025 vs 2026 and quarter/month API-value tests.
- Add real file-action tests for save/load/export.
- Add file-size and session-retention limits.

### 8. Repair offline data operations

- Quarantine or rebuild 2026 database.
- Add completeness validation before exposing a year in UI.
- Detect stale/incomplete DBs at startup.
- Document expected bbox and year coverage.
- Consider a release manifest listing verified DB builds.

### 9. Security and deployment

- Do not expose Flask debug mode or `/debug` on a shared network.
- Add an explicit local-only bind default or authentication/allow-list.
- Protect session and GPX endpoints.
- Pin dependencies and Python runtime versions.
- Add environment-specific production server configuration.

### 10. Documentation and contracts

- Remove obsolete Active and mode=active Climatic Map descriptions.
- Reconcile `WEATHER_VALUE_REFERENCE.md`, `USER_MANUAL.md`, `STRATEGIC_AGGREGATION.md`, architecture docs and implementation.
- Add API version/contract notes.
- Document release/server startup procedure.

---

## 11. Open Questions

1. Is 2026 intended to be a supported historical year, or should incomplete 2026 be hidden?
2. Is Touracle intended to remain local/LAN-only, or should it be production-deployed?
3. Which offline databases are actually supported and shipped in release builds?
4. Which temperature and precipitation fields are authoritative for Explore 24h data in mixed-age stores?
5. Which Tour Planning Active-hour behavior must remain when Explore removes Active mode?
6. Is the browser wind animation required continuously, or would user-enabled particles be preferable?
7. Should Tour/Explore grid cache keys and DB reads share a common time-window abstraction?
8. Is session JSON cleanup expected to be automatic, manual or opt-out?
9. Are file actions expected to work in insecure LAN HTTP contexts, especially `showSaveFilePicker`?
10. Is 1100716c the intended committed source for the running port 5002 instance?

---

## 12. Overall Verdict

Touracle has a credible product architecture and useful implementation depth. It is not a thin demo. It contains real offline weather data, real aggregation, real Tour Planning/SSE functionality, real persistence and real browser visualizations.

However, the codebase has crossed the threshold where incremental feature work is riskier than architectural stabilization. The highest priorities are:

1. One authoritative state and one well-defined Explore data contract.
2. Browser/main-thread responsiveness and wind lifecycle.
3. A known-good test/release/runtime baseline.

The project should not be rewritten. It should be **modularized, versioned and verified incrementally**, starting with runtime baseline, state consolidation and request cancellation/admission before adding more weather features.

**Final classification:** Maturity is **medium**, but the current release state is **not yet fully trustworthy** due to runtime version drift, 429/prior browser instability, incomplete 2026 offline data, a large monolith, and test-collection/front-end verification gaps.

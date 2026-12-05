# Touracle – Independent Technical Audit

| | |
|---|---|
| **Audit date** | 2026-11-25 |
| **Auditor / model** | Claude Opus 5.5 (`claude-opus-5-5`), Claude Code |
| **Audited revision** | `1100716c` ("Fix Explore overlays and preferences architecture", 2026-11-25) plus the uncommitted working tree as found |
| **Uncommitted at audit time** | 5 modified tracked files (2 docs, 2 tests, 1 `.pyc`) and >100 untracked files (mostly `project/data/sessions/**`). No uncommitted changes to application source |
| **Independence** | `TOURACLE_AUDIT_FUSION.md` appeared during this audit. It was not opened |

## How to read this report

Evidence labels used throughout:

- **[V-RT] Verified at runtime**: observed in an isolated copy of the application (HTTP/SSE probes or headless Chromium).
- **[V-CODE] Verified in code**: follows directly from the source. Not separately executed.
- **[OBS] Observation**: seen, but the cause is not fully established.
- **[HYP] Hypothesis**: plausible, not proven.
- **[REC] Recommendation**.

Code references are `path:line` at the audited revision. `app.py` means `project/backend/app.py` and `map.js` means `project/frontend/map.js`.

**Method.** All project documents were read. The whole backend request path was read: `app.py` except for parts of the geocoding helpers and the legacy `/api/map` body, the aggregation, offline-store, weather and optimizer modules, and the overnight planner in outline. `map.js` (25,811 lines) was **not** read line by line. It was indexed completely and read in depth around loading, state, persistence, Explore fetching, roadbook, optimizer and export. The application, its tests and the six SQLite year databases that contain data (plus the empty 2026 one) were cloned into a scratch directory and run there on port 5099, with backend outbound network blocked. The user's own server (port 5002), source and data were not used or changed.

**Limitations.** See [§8.5](#85-what-this-audit-could-not-verify).

---

## 1. Executive Summary

**Touracle is a feature-rich, single-developer prototype with a good core idea and a good offline dataset. Its current state is not reliable enough to make travel decisions with.** The largest problems are not cosmetic. Several headline numbers are wrong in normal use, user planning work is silently discarded, and the main Explore overlay did not appear in any inspected fresh page load (two with an otherwise idle server, one under load).

What is solid:

- The offline store idea: yearly SQLite DBs, about 50 km tiles, Europe + Iceland. The 2024 and 2025 DBs are complete, with 5,456 tiles each.
- The local climate profile in Explore (`/api/explore/climate_profile`): clean contract, structured errors, about 28 ms warm, backed by real behavioural tests.
- GPX import, route/profile rendering, SSE delivery, offline reverse geocoding, and embedded-GPX `.tour` payloads. In the browser runs no uncaught JavaScript errors occurred.
- The optimizer module is a pure, testable function (its integration is faulty, see F-03).

What is not:

| # | Verified problem | Effect |
|---|---|---|
| F-01 | Daily rain is **summed over sample points** | Same tour: 55.5 mm / 5 lucky days at a 100 km step, **350.9 mm / 2 lucky days** at 10 km |
| F-02 | Extra points for short stages are added **without updating their distances** | Stages below about 60 km (a normal cycling day) get wrong distances and dates. The TourBook shows "NO DATA" although data exist |
| F-03 | The backend **does not know stage boundaries or rest days** | Weather after a rest day or a moved boundary belongs to another date. Simulation optimises a different tour |
| F-04 | Every full weather load **deletes rest days**, then autosaves the loss | "Get Weather", Explore→Tour, reload and "Open Tour" all lose them |
| F-05 | Explore **rejects its own second startup request** and gives up | No overlay after a fresh load. Still none after 45 s |
| F-06 | Werkzeug debugger on `0.0.0.0` while docs recommend public tunnelling | Remote code-execution risk |

The common root is architectural, not carelessness in single lines: **there is no authoritative tour model shared by frontend and backend**. Stage days, dates, boundaries, rest days and daily summaries are each computed two to four times, with different rules. Two monoliths (a 2,320-line endpoint and a 25,811-line closure), about 1,000 silently swallowed errors and a test suite that mostly asserts that *source text* exists allow such divergences to pass unnoticed.

**Maturity:** advanced prototype / pre-alpha for decision-relevant output. **A rewrite is not justified.** A freeze on new features and a short, ordered stabilisation (§10) is.

---

## 2. Product and Requirements Overview

### 2.1 Intended product

From `docs/APP_DESCRIPTION.md`, `docs/USER_MANUAL.md`, `docs/ProjectArchitecture.md`: a local-first web app for planning bikepacking tours with spatially resolved weather.

| Mode | Responsibility |
|---|---|
| **Tour Planning** | GPX → per-day weather, stage/roadbook editing with rest days, TourBook export, overnight stops |
| **Simulation Run** | Rank departure dates for the prepared TourBook |
| **Explore** (formerly "Climatic Map" / "Strategic") | Climatology overlay plus local climate profile |

Key documented decisions: offline-first; SSE streaming; *weather-free* TourPlan; `.tour` project as primary object; per-browser session isolation; fixed absolute temperature scale; original GPX geometry as ascent reference.

### 2.2 Evolution

Glyph route map (Feb 2026) → strategic/climate map (Mar) → session isolation (May) → roadbook, "P2/P3" refactors and stage naming (May–July) → `.tour` project (July) → diagnostics (July–Oct) → optimizer, export (Oct–Nov) → overnight planner (18–22 Nov) → Explore rework (25 Nov; one commit, +3,960/−1,141 lines).

Process observation [OBS]: work arrives in very large commits. `063cd2db` and `1100716c` each rewrite major areas, so a regression cannot be bisected to a small change.

### 2.3 Contradictions and outdated documents

These are reported, not resolved.

| # | Document says | Implementation shows |
|---|---|---|
| D-1 | 24h vs Active mode in Explore (`STRATEGIC_AGGREGATION.md`, `WEATHER_VALUE_REFERENCE.md`, `USER_MANUAL.md`) | Mode is hard-coded: `_normalize_climate_mode()` always returns `'full_day'` (`app.py:919`). The UI still prints "24h" |
| D-2 | "24h temperature" | The DB has no 24h field. `temperature_c` is *overwritten by daytime means* (`build_offline_tiles_openmeteo.py:747`). **The "24h" label is wrong** (F-11) |
| D-3 | `precipSum` is the *mean* across points (`WEATHER_VALUE_REFERENCE.md`) | It is the **sum** (`app.py:7072`, `map.js` `_tourSummarizeDayPoints`) |
| D-4 | Every tour day has at least one station (`WEATHER_CONSISTENCY_TESTING.md` §4) | Violated at runtime (F-02) |
| D-5 | Demo route works out of the box (`README`, `INSTALLATION_GUIDE`) | `project/data/milano_to_rome_demo.gpx` is a **71-byte text placeholder** and fails to parse [V-RT] |
| D-6 | Optimizer: composite penalty, lower is better, forward/reverse/auto, 52 weeks | Frontend always sends `most_lucky_days` (higher is better), no auto-compare. `balanced_penalty` is accepted by the API and **silently replaced** by `most_lucky_days` |
| D-7 | Optimizer plan: multi-year median with dispersion penalty, K-top refinement, cancellation, time budget | Not implemented. Years are averaged *before* scoring |
| D-8 | Lucky default 15–25 °C, 1 mm | Frontend default 5–30 °C, 10 mm. Backend stream fallback 15–25 °C/1 mm. Profile/optimizer fallback 5–30 °C/10 mm |
| D-9 | TourPlans in `touracle_tour_plans_*` | Key is `wm_tour_plan_store_v1` (`map.js`) |
| D-10 | Comfort / Lucky layer in Explore | The selector offers only `temperature`, `precipitation`, `wind_absolute`, `none`. Lucky is still computed on every request |
| D-11 | Offline DBs stored in Git LFS | `.gitattributes` has no sqlite rule. `project/cache/**` is ignored, so a fresh clone has no climate data |
| D-12 | `project/offline/README.md`: app does not use the offline store | It is the default source |
| D-13 | Uploads in `project/data/uploaded_*.gpx`; manual cache-buster `map.js?v=151` | Uploads live under `sessions/<id>/uploads`; version is dynamic (`/api/frontend_version`) |
| D-14 | Hybrid weather mode (tests/commits) | Disabled: `_hybrid_current_year_historical_spec()` returns `None`; plumbing remains |
| D-15 | `SPRINT3_SUMMARY.md`: scenic-region stage naming, "production-ready", "100% coverage" | `/api/stage_names` uses nearest-place labels. The engine is only a fallback, and candidates have invented `population: 10000` |
| D-16 | `index.html` comment "Always starts in Tour Planning" | Starts in Explore |
| D-17 | "No private data leaves your machine" / "Only anonymous lat/lon queries to Open-Meteo / Meteostat" | Also CDNs, tile servers and Overpass (three hosts). `session_state.json` is ignored, but 54 uploaded GPX files under `project/data/sessions` are **tracked in git** |

---

## 3. Architecture Overview (actual)

### 3.1 System map

```mermaid
flowchart LR
  subgraph Browser
    IDX["index.html · 5,219 lines<br/>CSS 3.8k + markup + mode nav + boot"]
    MAP["map.js · 25,811 lines<br/>one closure, 740 functions, 100+ mutable vars"]
    SMALL["temperature_scale · basemaps · diagnostics<br/>profile.js · profile_hover · profile_zoom · sidebar"]
    LS[("localStorage<br/>settings · plans · snapshot · last GPX · mode")]
    FILE[(".tour file")]
    IDX --> MAP
    SMALL --> MAP
    MAP <--> LS
    MAP <--> FILE
  end
  subgraph Flask["app.py · 7,376 lines · one process, threaded dev server"]
    STREAM["/api/map_stream<br/>2,320-line view"]
    GRID["/api/strategic_grid<br/>global single-flight + 429"]
    PROF["/api/explore/climate_profile"]
    OPT["/api/tour_slot_optimizer/*"]
    GEO["location_label · stage_names"]
    OVN["overnight/discover"]
    SESS["session · upload_gpx(_text) · gpx_content"]
  end
  MAP -- SSE --> STREAM
  MAP --> GRID & PROF & OPT & GEO & OVN & SESS
  STREAM --> STATS[("cache/stats<br/>7,025 JSON, no expiry")]
  STREAM & GRID & PROF & OPT --> DB[("offline_weather_YYYY.sqlite<br/>2021–2025")]
  STREAM --> WS["weather_openmeteo / weather_service / meteostat"]
  WS --> NET{{Open-Meteo · Meteostat}}
  OVN --> OSM{{Overpass}}
  SESS --> SJ[("session_state.json + sessions/*/uploads")]
  BUILDER["offline/build_*.py + manager_app.py :5003"] --> DB
```

### 3.2 Backend modules

| Module | Lines | Assessment |
|---|---|---|
| `app.py` | 7,376 | Routing, session, stores, geocoding, aggregation, jobs and HTML in one file. `api_map_stream` 2,320 lines; `_api_strategic_grid_impl` 371; `api_map` 334; `api_weather_profile` 313 |
| `climate_aggregation.py` | 1,310 | Three parallel aggregators (single range, single timescale, multi) with **different statistics** (F-12) |
| `tour_slot_optimizer.py` | 985 | Clean boundary via `weather_lookup` callback. Best-isolated domain module |
| `weather_openmeteo.py` / `weather_service.py` | 823 / 348 | Two overlapping clients, two circuit breakers, two dedup maps |
| `offline_weather_store.py` | 567 | Adequate. One shared connection + lock per DB |
| `stage_naming.py`, `stations.py`, `overnight_planner.py`, `route_sampling.py`, glyph modules | – | Reasonably separated |

**Active vs dead:** the current frontend does not call `/api/weather_profile`, `/api/map`, `/table` or `/api/strategy_map` (no such URL in `map.js`). `/api/map` and `/table` remain network-capable legacy code. `/table` also ignores the session's GPX (`gpx_path = GPX_FILE`). `project/backend/` contains a stray file named `wmClimateHoverDebug.enable()`.

### 3.3 Frontend structure

There are no components or modules. `map.js` is one IIFE with two-space top-level functions. The largest are `_makeTourBandsLayer` (1,575 lines), `drawProfile` (1,025), `loadMap` (966), `_renderTourSlotOptimizerResults` (624) and `_renderStrategic` (618). It has about 1,247 `catch` blocks, **978 of them empty**, 199 `addEventListener` calls and 55 `innerHTML` references. Dead branches persist (e.g. `if (false && !window.__WM_PROFILE_PRIME_DONE__)` in `loadMap`).

Mode switching is split between inline script in `index.html` and `setMode()` in `map.js`, communicating through `document.body.dataset.mode`.

### 3.4 Runtime flow of a tour load and where it diverges

```mermaid
sequenceDiagram
  participant U as User / TOUR_PLAN
  participant F as loadMap()
  participant B as /api/map_stream
  U->>F: stages 8,8,67,… km · rest day after stage 2
  F->>F: _roadbookResetState() → restStops = []  (F-04)
  F->>B: total_days=7, start_date  (no boundaries, no rest days)
  B->>B: route / 7 equal segments, consecutive dates  (F-03)
  B->>B: fill points inserted, distances not  (F-02)
  B-->>F: stations with tour_day_index, summed rain  (F-01)
  F->>F: re-bucket by own boundaries, recompute summaries, second lucky rule
```

---

## 4. Data Structures and Interfaces

### 4.1 Offline DB (verified by query)

Schema: `meta`, `tiles(tile_id,lat,lon,row,col)`, `climatology(tile_id,month,day,…)` PK `(tile_id,month,day)`, `build_state`, `riding_hourly`; secondary indexes on `(month,day)`.

| DB | Tiles | Rows | Note |
|---|---|---|---|
| 2021 | 3,716 | 1.36 M | Feb-29 rows are NULL placeholders |
| 2021_wide | 3,574 | 1.31 M | Overlaps 2021 |
| 2022 | 4,077 | 1.49 M | |
| 2023 | 4,503 | 1.65 M | |
| 2024 | 5,456 | 2.00 M | Complete |
| 2025 | 5,456 | 2.00 M | Complete |
| 2026 | 3,574 | 0 | All tiles `error` |

Consequences:

- Each yearly DB has `samples_daily` 0–1: "percentiles" and `rain_probability` in a single year are degenerate (0 or 1).
- "Complete" is judged relative to each DB's *own* tile count (`_evaluate_offline_year_database`), so 2021–2023 pass although they lack 17–32 % of tiles. `/api/explore/climate_profile?reference_years=5` for Freiburg therefore returns 422 "No climatology data for tile r31_c53 in year 2021" [V-RT].
- Schema drift: column order differs between DBs, and `temp_24h_c` is handled but never exists. There is no schema version.
- There is no index on `tiles(lat,lon)`. The `LEFT JOIN … (month=? AND day=?) OR …` pattern expands to up to 366 OR terms.

### 4.2 API contracts

| Endpoint | Contract quality |
|---|---|
| `/api/explore/climate_profile` | **Good**: typed error object, metadata, timings |
| `/api/map_stream` (SSE) | **Weak**: about 25 query params; events `route/profile/station/tour_summary/done/stream_error/error`; the server's custom event `error` collides with EventSource's own; skipped points and errors share the `station` event; about 40-key payload repeated in ~6 branches; a superseded stream ends **without any event** |
| `/api/strategic_grid` | Simple but heavy: 2.3–3.7 MB JSON per view, no compression |
| `/api/tour_slot_optimizer/*` | Reasonable, but `totalDays` is ambiguous (F-03) |
| Errors overall | Five shapes: `{error:str}`, `{error:{code}}`, `{error,code}`, SSE variants, HTML. `overnight/discover` returns 200 + `degraded` |

### 4.3 Duplicated state and rules

| Concept | Where it lives | Divergence |
|---|---|---|
| Stage boundaries | `TOUR_PLAN.roadbook.boundariesKm`, `TOUR_SEGMENTATION_STATE.boundariesKm`, `LAST_PROFILE.day_boundaries`, backend `segment_length` | Backend always equal split |
| Day count | `tourDaysInput` (ride days), `roadbook.days.length` (ride + rest), backend `total_days` (both meanings) | F-03 |
| Start date | input, `SETTINGS`, `TOUR_PLAN.settings`, `WEATHER_CONTEXT`, session file | Manual syncing |
| Daily summary | backend `reused` branch, backend per-point branch, `_tourBuildClientDaySummaries`, `_tourFallbackSummary` | Four implementations |
| Lucky rule | backend stream (×2), `_is_lucky_profile_day`, `climate_aggregation`, optimizer, `_tourLuckyFromDaySummary`, `_comfortScore` | Different wind logic, `<` vs `<=`, different defaults |
| Wind heading | backend start→end bearing per day; optimizer segment bearing; frontend local heading | Different headwind for the same day |
| Temperature "daytime" | live: every hour in 10–18; offline builder: 10/12/14/16 | Same field names |
| Precip across years | online **median**; offline multi-year **mean** | F-12 |
| Persistence | `.tour`, plan store, tour snapshot, settings, last GPX, session file | Six stores, no precedence rule |

### 4.4 Risky dependencies

- `tourDaysInput.value` is read in at least 10 places as the semantic source of the ride-day count.
- `loadMap` has side effects on the *plan* (`_roadbookResetState`), not just on the weather view.
- The statistics cache key (`stats_lat…_m…_d…_{span}`) is shared by offline, partial-offline, online and "premium" results, and omits active hours and provider.
- About 154 tests pin exact source lines, so even a harmless refactor of `map.js` breaks tests.

---

## 5. Feature Status Matrix

| Feature | Status | Basis |
|---|---|---|
| GPX upload / parse / route / profile drawing | **Working** | [V-RT] |
| Elevation diagnostics & original-geometry ascent | **Working** for GPX *with* elevation; **Partially working** without: missing elevation is shown as "0 hm" | [V-RT] real routes 1–5 contain no `<ele>` |
| Bundled demo route | **Broken** | 71-byte placeholder, D-5 |
| Offline weather, long stages (> step) | **Partially working** | Values arrive; totals wrong (F-01) |
| Offline weather, short stages | **Broken** | F-02 [V-RT] |
| Day cards / TourBook weather | **Broken** in affected tours | F-01/02/03 |
| Rest days | **Broken** (inserted, then lost; weather not re-dated) | F-03/04 [V-RT] |
| Custom stage boundaries | **Partially working**: geometry yes, weather dates no | F-03 [V-CODE] |
| Reverse direction | **Partially working**: backend reversal present and covered by a passing distance test; not restored from `.tour` | [V-RT] |
| `.tour` save | **Working**: GPX embedded, rest days in file | [V-RT] |
| `.tour` open | **Broken**: loses rest days/reverse; non-tour JSON wipes all plans | F-04/F-07 [V-RT] |
| TourPlan variants (localStorage) | **Partially working** | Autosave persists damaged state |
| Forecast mode | **Partially working**: no refresh within the process; active-hour path unreachable | F-09 |
| "Premium" mode | **Partially working**: may return cached offline values or fabricated values | F-08 [V-RT] |
| Simulation run, no rest days | **Working** technically (completed in under 45 s, daily steps, 3 years); ranking quality **Unverified** | [V-RT] |
| Simulation run, with rest days | **Broken** | F-03 [V-RT on the module, V-CODE on the payload] |
| Optimizer: composite/custom weights, auto-compare UI, cancel, refinement | **Not implemented** (documented) | D-6/7 |
| Excel export | **Partially working**: file is produced; missing weather exported as **0 °C / 0 mm** | [V-RT] |
| PDF export | **Partially working** (28 KB file produced; content not inspected; same number formatter) | [V-RT] |
| CSV export | **Broken**: header plus blank lines | F-10 [V-RT] |
| GPX export | **Working** (file produced) | [V-RT] |
| Explore overlay on fresh load | **Broken** | F-05 [V-RT] |
| Explore overlay after a later selection on idle server | **Working** (July, single year, ≈2 s) | [V-RT] |
| Explore layer selection | **Partially working**: selector is 29 px wide, below the fold of a 137 px scroll box inside a collapsed-by-default section | [V-RT] |
| Explore multi-year year/quarter | **Partially working**: impractically slow (58–145 s) | F-05 [V-RT] |
| Explore lucky/comfort layer | **Not implemented** in the current UI (code remains) | D-10 |
| Explore Active/24h | **Not implemented** (removed; docs remain) | D-1 |
| Local climate profile | **Working** for 3 reference years; **Partially** for 4–5 | [V-RT] |
| Playback / animation / wind flow | **Unverified** | |
| Overnight stops (manual) | **Unverified** in runtime | |
| Accommodation search | **Unverified** (network blocked); backend retry/degradation logic is sound | [V-CODE] |
| Session isolation across browsers | **Partially working**; two tabs of one browser fight each other | F-13 |
| Location labels | **Working** | [V-RT] |
| Windows bundle | **Unverified**; likely fails to build in CI | F-18 |
| Offline builder / manager | **Unverified** | Not run by design |

---

## 6. Frontend and UX Assessment

### 6.1 Strengths

- Visual concept is coherent: temperature scale, day cards, TourBook and profile are recognisable as one system.
- Progressive SSE rendering with progress text and a provenance line.
- Explore's climate panel is clear and informative.
- XSS awareness: an `_htmlEsc` helper exists. *[HYP] the 55 `innerHTML` references were not all audited for imported `.tour`/OSM strings.*

### 6.2 Verified behaviour problems

1. **Explore shows nothing on fresh load (F-05).** The base map, a temperature legend and an empty progress bar appear. There is no visible error. The requests were issued 0.1 s apart with different bounds (38.09–57.29 vs 37.61–56.97), apparently because the map resizes during startup.
2. **Legend inconsistent:** with "Jul" selected the legend still read "Timescale: Yearly". In Tour mode a "Temperature (24h) … Timescale: Custom" legend covers the route map.
3. **Misleading messages:** missing data in *climatology* mode is labelled "NO DATA / forecast" and "Weather unavailable".
4. **Returning from Tour to Explore** left an unused blank area of about 340 px where the TourBook had been [V-RT, 1600×1000].
5. **Entering Tour without a route** while Explore's profile was still loading left the Explore climate panels visible, with "Loading local climate profile…" below [V-RT, server under load]. Mode isolation is therefore incomplete despite 12 tests named for it.
6. **Sidebar clipping:** overnight panel and category chips overflow horizontally at the default width. Simulation selector labels sit to the *right* of the next control, so "Daily (finer)" appears labelled "Direction".
7. **Not responsive:** at 390 px the sidebar covers the screen and the map is a narrow strip.
8. **Colour legibility:** day cards and icons are semi-transparent over a saturated topographic base map.
9. **Wind rose clipped at 30 %** by design. The UI says so, but it can understate dominant wind.
10. **"Saved" after loss:** after rest-day deletion and autosave the status reads "Saved".

### 6.3 Event handling

`loadMap()` registers `keydown`, `reverse` change and "Fit" click listeners **on every load** (`map.js:24582–24600`). Verified: after two loads one press of `t` toggled the debug cursor twice; after more loads, four times. The handler does not exclude text inputs, so typing "t" in a note toggles debug state, and `[` / `]` shift cursor calibration by N pixels, where N is the number of loads (`CURSOR_X_OFFSET`). This is a concrete candidate cause for intermittent "cursor misaligned" reports [HYP for the link].

Reconnect backoff is ineffective: `retryMs` is local to `loadMap` (`map.js:24963`), so each retry starts again at 1 s, forever. This produces the two-tab livelock of F-13.

### 6.4 Network chatter

One GPX load caused **14** `/api/stage_names` and 7 `/api/location_label` requests [V-RT]; every roadbook render re-requests stage names. Each station event redraws the full profile canvas: O(stations × profile size), where the profile is the *original GPX geometry*. In addition, `zoomend` re-requests a profile at a zoom-dependent step that the backend now ignores in favour of the original geometry, so it resends the whole profile for nothing [V-CODE].

### 6.5 Local-first claim

Leaflet, XLSX, jsPDF and html2canvas load from CDNs without SRI. Without internet there is no map engine at all, although weather is offline-capable.

---

## 7. Backend and Data Assessment

### 7.1 Reliability

- **Fabricated weather.** `_dummy_stats()` (`app.py:5998`, used at 6181/6231/6260) invents 5/12/15/25 °C by month, 0 mm rain and 4 m/s from 180°. With the provider unreachable, "Premium" returned 2 of 5 points this way [V-RT]; in the test run whole tours were 100 % dummy (8 of 8 and 9 of 9 points). They are rendered as ordinary weather and contribute to "lucky days". The only hint is a status-line phrase.
- **Broad exception handling.** 329 of 330 handlers in `app.py` are broad, 102 of them `pass`. Example: two test fakes lack the newer `include_current_year` argument, the resulting error is swallowed and the user-visible outcome is merely "weather/stats error" [test failure V-RT; cause inferred from signatures].
- **Misplaced code.** In `api_map_stream`, the `except` around `reset_api_disable()` contains a session save that uses names not yet defined there (swallowed).
- **Progress SSE never terminates for unknown jobs** (`app.py:4478`): a thread loops every 0.1 s until the client disconnects [V-RT: 30 events in 3 s].

### 7.2 Caching

| Cache | Problem |
|---|---|
| `cache/stats/*.json` (7,025 files) | No version, no TTL. Key lacks active hours, provider and source quality. Partial multi-year results are stored under the full-span key; validation only compares first/last year. Non-atomic writes |
| `openmeteo_daily` hourly | **Empty and partial responses are cached permanently**: 253 of 3,198 files empty, at least 19 partial |
| `_PENDING_REQUESTS` (`weather_openmeteo.py:105`) | Entries are never removed, so it is a permanent response/error cache. Verified: after one HTTP 500, three further forecast calls made no upstream request; the forecast stayed empty after the provider "recovered" (1 upstream call in total) |
| `WeatherService.memory_cache`, `PROGRESS`, `TOUR_SLOT_JOBS`, reverse-geocode cache | Unbounded [V-CODE] |
| `_LRUTTLCache` | 128 entries × thousands of dicts. Process reached **≈3.5 GB RSS** after the probe series of about 25 Explore grid requests [V-RT; attribution to this cache is HYP] |
| `session_state.json` | Fully rewritten on every save. 308 sessions in the live file, never expired |

### 7.3 Concurrency

`/api/strategic_grid` allows exactly **one** computation process-wide and rejects any other key with 429 (`app.py:2357 ff.`). Three concurrent different requests returned 200/429/429 [V-RT]. The client's `AbortController` does not cancel the server's work, so every aborted request still blocks the endpoint for its full duration. The mechanism protects CPU but makes the normal UI behaviour (pan, scrub, startup resize) fail.

Forecast and archive fetches inside the SSE generator are sequential with about 1 request/s pacing.

### 7.4 Performance (isolated copy, local disk)

| Request | Result |
|---|---|
| Tour stream, offline, 14–71 stations | 0.8–1.3 s |
| Explore daily, 1 year, full bbox | 1.2 s |
| month / quarter / year, 1 year | 3.9 / 8.7 / 25.0 s |
| month / quarter / year, 5 years | 16.8 / 40.2 / **145.1 s** |
| Default Europe viewport, year, 1 year / 3 years (idle) | 14.0 / **58.0 s** |
| Warm cache | 0.1 s |
| Climate profile warm / first audit of DBs | 28 ms / up to about 22 s (test duration) |

The daily/month/quarter/year rows were measured while the test suite was also running, so treat them as upper bounds. The "Default Europe viewport" row was measured on an idle machine. The default startup view (Yearly) is the slowest single-year query. Aggregation is pure Python per row over up to 2 M rows per year, and lucky-day bookkeeping uses per-(tile, day) dicts although no visible layer uses it.

### 7.5 Scientific consistency

- `temperature_c` is the UTC 24h mean (online daily) or the local daytime mean (offline). Average |`temperature_c` − `temp_day_median`| is 0.3 °C (max 3.35) in the offline DB, because both come from the same four hours.
- Daily aggregates use UTC days while hourly use local time. For Europe this shifts rain by 1–2 h. Low impact.
- Wind: daily *dominant* direction plus mean speed. Multi-year direction is the circular mean of dominant directions and can represent a direction that never occurs. Averaged speed combined with averaged direction loses the resultant.
- **Climatology default is one year.** The client sends `years=2025` by default, so "historical median" and "typical" are one particular day; "Rain 1.2 mm (100 %)" in the UI is the outcome of a single date. No uncertainty is shown.
- Optimizer averages years before counting lucky days, so "7 lucky days" means "the mean weather is lucky", not "expected lucky days".

### 7.6 Security and operations

- `app.run(host='0.0.0.0', debug=True)` (`app.py:7374–7376`). `/console` answered 200 on loopback [V-RT]. A non-local `Host` header got 400 from the installed Werkzeug 3.1.5, so direct LAN exposure is *mitigated by the library version*, not by the app; `requirements.txt` is unpinned. Tunnels that rewrite `Host` to localhost would defeat this [HYP]. The README recommends LAN sharing, Cloudflare Tunnel and ngrok.
- `gpx_path` accepts any existing `.gpx` path on the machine (`_resolve_session_gpx`), and the stream returns its geometry. Combined with `/api/gpx_content` (the stream stores the path in the session) this yields the **file content** [V-CODE]. Absolute server paths are exposed to clients.
- No upload size limit, no rate limiting, no auth. `POST` routes accept cross-site form posts (SameSite=Lax mitigates).
- 81,831 of 82,083 tracked files are cache files that `.gitignore` claims to exclude; `.git` is 3.9 GB. 54 uploaded GPX (location data) and `.pyc` files are tracked.
- CI only builds a Windows bundle and **pushes to `main`**. No test, lint or type check runs in CI.

---

## 8. Testing and Verification

### 8.1 Result in the isolated copy (network blocked)

**308 collected: 283 passed, 24 failed, 1 skipped, 528 s.**

| Failures | Cause | Class |
|---|---|---|
| 7 × `test_route_mode_year_matrix_live … premium` | Network blocked by this audit; output consisted of dummy weather | Environmental (but confirms F-08) |
| 8 × same test `… standard` | Expects `_source_mode ∈ {offline_tile, disk_cache}`, app emits `tour_planning_offline` | Contract drift |
| 3 × `test_session_isolation` | Fixture GPX has no points; route setup now rejects it | Stale test, isolation effectively untested |
| 2 × `test_tour_weather_consistency` stream | No station emitted; fakes lack `include_current_year` | Stale test + swallowed error |
| 1 × daytime statistics | Expected 13.75, got 13.4; implementation changed from four fixed hours to all hours | Behaviour changed, doc/test not |
| 1 × `test_tour_summary_realistic_consistency[freiburg_bern]` | `8 == 10` days: **days are missing** | **True positive for F-02** |
| 2 × frontend source-string tests | Expected text no longer in `map.js` | Stale string pin |

The 17 non-network failures were re-run in a separate clone without prior cache and failed again. So the current commit does not have a green suite, and one red test correctly reports a severe bug.

### 8.2 Quality

- **154 of 253 test functions (61 %) only check that strings occur in `map.js`/`index.html`.** They prove text, not behaviour. The 29 rest-day tests all pass while rest days are destroyed by the main button.
- No test executes the frontend in pytest. `project/tools/browser_*_smoke.js` and `tools/verify_*.py` exist but are not part of the suite or CI. `test_profile_hover_utils.js` is not run by pytest.
- Strong areas: climate-profile backend (20 tests, 98 assertions), elevation diagnostics, overnight API, offline concurrency, optimizer unit tests.
- Three tests hard-code `/Users/ingolfhorsch/…` paths, and several "live" tests need multi-GB local DBs or internet.
- `test_meteostat_basic.py` has no tests.

### 8.3 Coverage gaps versus real workflows

Not covered: rain totals vs step size; tours with short stages; rest day → fetch → reopen; moved boundary → weather date; `.tour` round trip in a browser; Explore first load; two tabs; provider failure; forecast refresh; export content; listener accumulation.

### 8.4 Runtime evidence

| Probe | Observation |
|---|---|
| Vienna–Berlin, 7 days, same dates, step 100/60/25/10 km | stations 9/14/30/71 · rain **55.5/82.6/155.7/350.9 mm** · lucky **5/3/2/2** · rainy days 5/6/7/7 |
| Same route, 20 days, 100 km step | announced `total`=9, emitted 21 (progress "21/9"). Reported vs true km: 100→51, 200→100, 300→119, 600→221; 12 of 21 points reported at 681 km; days 2–4, 6, 7, 9, 10 … have no point |
| Freiburg–Bern, **default** 60 km step, 7 days | days with data: 0, 1, 5, 6 at API level; browser TourBook: days 4–5 "NO DATA forecast", day 3 "Wind unavailable" |
| Add rest day (browser) | no weather request; day 8 (Jun 8) shows what day 7 (Jun 7) showed before |
| Click "Get Offline Route Weather" | rest day gone; request contained `total_days=7` and no boundary/rest parameters |
| Save As → Explore → Tour | 1 rest day → 0 |
| Open that `.tour` (file contained `restStops:[r1@2]`, `reverse:true`) | 0 rest days; reverse not restored; local store `[[],[]]` |
| Open unrelated `{"foo":1}` | accepted without message; all stored plans replaced by one |
| Optimizer with the frontend's payload semantics for 7 ride + 2 rest days (`totalDays:7`, rests `[3,8]`, 6 boundaries) | `ride_days: 6`, rest 8 dropped, uneven 8/8/67/17/17/34/17 km replaced by six 28 km stages, window 7 days instead of 9 |
| Explore fresh load, waited 45 s | two requests 0.1 s apart; second 429; one retry 1 s later 429; no further attempt |

### 8.5 What this audit could not verify

- Live Open-Meteo, Meteostat, Overpass and forecast behaviour (network was blocked in the backend).
- Windows build, offline builder and tile manager.
- Browsers other than headless Chromium 1600×1000 / 390×844; high-DPI/5K; touch; native file pickers (stubbed).
- Playback, wind flow, snapshot, overnight editing, stage dragging, notes, plan variants UI.
- Visual correctness of interpolation and numerical correctness of the DB against Open-Meteo.
- Long-term memory growth (one series only).
- `map.js` areas outside those listed in Method.

One HTTP probe once timed out without the server logging the request; not reproduced, cause unknown, not counted.

---

## 9. Technical Debt and Risk Register

Type: **A** architectural, **B** isolated bug, **C** cosmetic/UX, **O** operational.

### 9.1 Critical

| ID | Type | Finding | Evidence | Consequence | Direction [REC] |
|---|---|---|---|---|---|
| **F-01** | B (domain) | Daily rain = sum over points | `app.py:7072` `_np.nansum(ag["precs"])`; `map.js` `_tourSummarizeDayPoints`; §8.4 · **Verified** | Rain, rainy and lucky days depend on display density. Corrupts TourBook, cards, export | Use mean (or distance-weighted mean) per day in one function; return precipitation per day, not per point count. Add an invariance test |
| **F-02** | B | Missing-day fill changes `sampled_points` but not `glyph_cum_km`/`total` | `app.py:5249`, `5266–5341`, `_glyph_dist_km`; §8.4; failing test · **Verified** | Wrong distance → wrong day → wrong *date* → wrong weather; "NO DATA"; progress over 100 % | Represent samples as `{lat,lon,km,day}` records. Never parallel arrays; also in reverse. Deduplicate (first two points coincide) |
| **F-03** | **A** | No shared day model. Backend splits the route equally; rest days and boundaries are not sent. Optimizer `totalDays` means ride days in the client, total days in the server | `map.js:24332`, `9316`; `app.py:5265`; `tour_slot_optimizer.py:176–191` · **Verified** (stream params, rest day, optimizer), V-CODE for dragged boundaries | Weather for wrong dates after any edit. Simulation ranks another tour | Introduce one `DaySchedule` (date, type, startKm, endKm) sent by POST or referenced by id; use it in stream, summaries, optimizer, export |
| **F-04** | **A**/B | Weather loading resets plan content | `map.js:24364` → `_roadbookResetState` `11413–11434` (`restStops: []`, `days: []` incl. notes); also `3880` after opening a file; autosave 1.8 s · **Verified** (rest days), V-CODE (notes) | Silent, persisted loss of user work | Separate view state from plan state. `loadMap` must never write to `TOUR_PLAN.roadbook` |

### 9.2 High

| ID | Type | Finding | Evidence | Consequence | Direction [REC] |
|---|---|---|---|---|---|
| **F-05** | **A** | Explore admission control rejects own requests; abort does not cancel the server; cost too high | `app.py:2357–2459`; `map.js` `_strategicFetchJsonWithSingleBusyRetry`; §7.4 · **Verified** | No overlay at startup and after quick interaction. Any second user is locked out | Client: settle viewport, one scheduler, retry until superseded. Server: latest-wins queue per session with cooperative cancel. Then reduce cost (SQL aggregates or precomputed month/quarter/year tables) |
| **F-06** | O | Debugger + all interfaces | `app.py:7374–7376`; `/console` 200 · **Verified** (exposure beyond loopback mitigated by Werkzeug) | Potential RCE when shared as README suggests (Critical if tunnelled) | Default `127.0.0.1`, `debug=False`, explicit opt-in, WSGI server |
| **F-07** | B | Opening a file overwrites all plans before validation; preferences not restored | `map.js:3831`; `parsed.format` falls back to legacy for any JSON; `preferences` written at 2946, never read on open · **Verified** | Data loss | Validate → confirm → swap; keep backup; restore `preferences` |
| **F-08** | **A** | Fabricated weather; cache mixes quality levels | `app.py:5998, 6181, 6231, 6260`; cache keys `6045`, `6554` · **Verified** | Invented values look real. Premium may show offline values | Remove dummy from user paths (`no data`). Add provider/mode/hours/schema version to key |
| **F-09** | B | Forecast dedup never expires; active-hour forecast unreachable | `weather_openmeteo.py:105–137`; `app.py:919`, `6930` · **Verified** (module test) | Stale or permanently failed forecast until restart | Remove pending entry in `finally`; short TTL cache; restore or delete the mode |
| **F-10** | B | Exports: CSV empty; missing weather becomes 0 | `map.js:25496–25505` (rows are objects); `_tourExportNumber` uses `Number(null)`=0 (`3075`) · **Verified** | Wrong travel documents | One row serializer; null → blank; content tests |
| **F-11** | A/domain | "24h" is daytime; semantics differ online/offline | Builder `:747`, §7.5 · **Verified** in schema/code | Misinformation, incomparable modes | Define a value dictionary; rename fields; add a real 24h column on next rebuild |
| **F-12** | A/domain | Single- and multi-year, online and offline use different statistics (median/mean, 0.1/0.5 mm, percentile vs mean) | `climate_aggregation.py` `aggregate_range` vs `_aggregate_multi_for_mmdd`; `weather.py`; `_aggregate_partial_year_stats` · **Verified** in code | Adding a year changes meaning, not only data | One aggregation kernel |
| **F-13** | B | Two tabs of one browser cancel each other; superseded stream ends silently; client retries forever at 1 s | `_issue_stream_token`; `map.js:24963`; server side **Verified** (first stream received no event), ping-pong V-CODE | Endless reload, API load | Token per tab/load id; emit `superseded`; real backoff and cap |
| **F-14** | **A** | Monoliths and swallowed errors | §3.2/3.3/7.1 · **Verified** | Every change is high-risk; defects invisible | Strangle by extraction (§10) |
| **F-15** | O | Test suite verifies text, is red, no CI gate | §8 · **Verified** | False confidence | Behavioural suite first; delete string pins when replaced |
| **F-16** | O | Single-year default presented as climatology | `_defaultSettings` `strategicYears:[2025]`; UI "100 %" rain · **Verified** | Over-trust | Default ≥3 years, show n; suppress probability for n<5 |

### 9.3 Medium

| ID | Type | Finding | Evidence / status | Direction [REC] |
|---|---|---|---|---|
| F-17 | B | Event listeners accumulate per load; global `t`, `[`, `]` | `map.js:24582–24600` · Verified | Bind once; ignore inputs; remove debug keys |
| F-18 | O | Windows bundle: `--add-data` needs an untracked DB; `assets/` not bundled though served by `/assets` and used for icons | `packaging/build_windows_exe.ps1` · Suspected (not built) | Fix inputs, smoke-test artefact |
| F-19 | B | Poisoned hourly cache | 253 empty files · Verified | Do not cache empty/partial; purge tool |
| F-20 | A | Stats cache key ignores active hours | `app.py:6554` · Verified in code; the client never sends `active_hours` to the stream, so the preference has no effect on Tour weather | Wire through or remove control |
| F-21 | B | Arbitrary `.gpx` path readable | `_resolve_session_gpx` · V-CODE | Accept route ids, confine to session dir |
| F-22 | A | Uneven DB coverage considered complete | §4.1 · Verified | Compare with reference grid; skip years per tile |
| F-23 | O | Unbounded memory structures / ≈3.5 GB RSS | §7.2 · RSS Verified, cause HYP | Bound by bytes; expire jobs |
| F-24 | B | Progress SSE endless for unknown job | `app.py:4478` · Verified | Timeout / 404 |
| F-25 | O | Repository bloat and tracked personal data | 81,831 cache files; 54 GPX · Verified | Untrack; history rewrite only as a separate, agreed step |
| F-26 | O | Unpinned dependencies; `.venv` has undeclared tools | `requirements.txt` · Verified | Lock file |
| F-27 | B | Optimizer confidence uses absolute gaps (≥6, ≥2) for all units | `tour_slot_optimizer.py:685–690`; "low" in both runs · Verified in code | Normalise or remove |
| F-28 | A | Optimizer treats fallback years as valid data (`missing` only if no dict) and samples one midpoint per stage | V-CODE | Count requested-year coverage |
| F-29 | B | `_ensure_temperature_summary_fields` backfills `temp_hist_min` only in one branch (mis-indentation); uses p25 as "min" | `app.py:268 ff.` · Verified | Fix or drop backfill |
| F-30 | C/B | Explore layer selector hidden; legend stale; layout gap | §6.2 · Verified | Layout fix after F-05 |
| F-31 | B | Missing elevation shown as "0 hm" | Verified | Show "n/a" |
| F-32 | O | Demo GPX placeholder | Verified | Ship a real, licensed file |

### 9.4 Low

| ID | Finding | Status |
|---|---|---|
| F-33 | Dead code: `/api/weather_profile`, `/api/map`, `/table`, hybrid mode, prime stream, mode plumbing, scenic naming path | V-CODE |
| F-34 | 14 redundant `stage_names` calls per load, unescaped growth of GET URL | Verified |
| F-35 | CDN dependencies without SRI/local fallback | Verified |
| F-36 | `index.html?autotest` query overwrites user settings (`setTestDemoSettings`) | V-CODE |
| F-37 | Slider writes 4.979999… instead of 5 °C (seen in simulation payload) | Verified |
| F-38 | Hard-coded default import date 2026-06-01, already in the past | Verified |
| F-39 | `wm_tour_snapshot_v1` ≈367 KB for a short route; quota failures are silent | Verified size; failure V-CODE |
| F-40 | Summary `total_days` is the requested count while aggregates cover only days with data, so averages silently exclude missing days | V-CODE |

### 9.5 Why small changes are risky here

1. Changing sampling step, station order or day count moves dates (F-02/03), rain (F-01), lucky days and optimizer inputs at once.
2. Changing `temperature_c` affects glyphs, cards, profile, Explore, optimizer and cached files, with no cache version.
3. Any `loadMap` caller may alter the plan (F-04).
4. Changing a lucky threshold default requires edits in at least six places.
5. Editing `map.js` text breaks string tests without a behavioural reason.

---

## 10. Recommended Development Roadmap

**Strategy:** no rewrite. The data layer, climate-profile endpoint, optimizer core and UI concept are worth keeping. The faults sit at a few seams that can be replaced one by one. Feature work should pause until step 4.

| Keep | Stabilise | Simplify | Refactor | Redesign | Do not touch yet |
|---|---|---|---|---|---|
| Offline DBs + builder; climate profile; GPX/elevation; `.tour` format; diagnostics; visual language | Tour stream correctness; plan persistence; Explore fetch; export | Caches (one key/version); one lucky rule; remove dead modes/endpoints | `api_map_stream` into sampler / schedule / provider / summariser / SSE; extract plan store + schedule from `map.js` | Tour↔backend contract (DaySchedule); Explore aggregation/admission | Canvas renderers (`drawProfile`, bands, wind flow), glyphs, framework migration, DB schema rebuild, overnight planner features |

**Baseline question.** There is no known-good Tour baseline in recent history [V-CODE]: the F-01 and F-02 code is already present in `063cd2db` (31 Oct), and the rest-day reset behind F-04 is present in `063cd2db` and `84fb629e`. The 429 admission logic behind F-05 does not exist before `1100716c`. Note also that `map.js` in `f6358df8` (15 Nov) has only 15,553 lines, compared with 22,138 in `063cd2db` and 25,151 in `84fb629e`; that commit should be checked before it is used as a reference point. *[REC]* Do not roll back the whole project. Commit/tag the current state, and treat the Explore **request scheduling and admission** part of `1100716c` as the only candidate for selective reversal (verify against its parent first). The good baseline for Tour must be *created* through steps 1–3, not found in history.

| Step | Work | Exit criterion | Rationale |
|---|---|---|---|
| **0. Safety net** (≈1–2 days) | Loopback + debug off (F-06). Clean commit/tag. Back up user plans. Add ~10 behavioural tests from §8.4 (mark expected-fail): step invariance, short stages, rest-day round trip, `.tour` round trip, Explore first load. One command, run in CI | Tests fail for the documented reasons | Makes every later step verifiable |
| **1. Stop data loss** | F-04, F-07 | Round-trip tests green | Smallest change, protects users |
| **2. Correct numbers** | F-02, then F-01; null handling in exports (F-10); remove dummy (F-08a) | Totals vary < a few % with step; every day has data or an explicit gap | F-02 before F-01: day assignment feeds totals |
| **3. One schedule** | `DaySchedule` contract; stream, client summaries, optimizer, export consume it (F-03); one summariser and one lucky rule, on the server | Moving a boundary or adding a rest day re-dates weather; optimizer echoes the same schedule | Main architectural fix. Depends on 1–2 |
| **4. Explore usable** | Settle viewport; single scheduler; cancellable latest-wins; remove lucky when not shown; precompute month/quarter/year per tile; compress | First overlay < 3 s; no 429 in single-user use | Independent of 3, may run in parallel |
| **5. Cache & provider hygiene** | Versioned key, no empty/partial writes, forecast TTL (F-08b, F-09, F-19, F-20); one Open-Meteo client; bounded memory | Cache test matrix | After semantics are fixed, or wrong values are cached again |
| **6. Value semantics** | Field dictionary, aggregation kernel, default ≥3 years, coverage rules (F-11, F-12, F-16, F-22) | Docs = code = UI label | Requires product decisions (§11) |
| **7. Structure** | Split `app.py` into blueprints/services; extract `map.js` modules in this order: plan store → schedule → API client → Explore scheduler → export → renderers. Replace silent `catch` at boundaries by logged errors. Delete dead code; replace string tests as modules gain real tests | No module > ~1,500 lines in touched areas | Only now is refactoring protected |
| **8. Housekeeping** | Untrack cache/uploads/pyc, pins, docs consolidation, demo GPX, packaging | Fresh clone works | Can be interleaved |

Rules of work [REC]: one finding per commit; no commit mixing Explore and Tour; each fix needs a test that failed before; stop accepting "tests pass" from string tests as proof.

---

## 11. Open Questions

1. Is rain per day meant to be the route mean, the maximum, or distance-weighted?
2. Should a moved boundary/rest day reload weather automatically or mark it stale?
3. Is Active/24h removed for good, and which hours define "daytime"?
4. Is single-year display a feature ("that year") or should it be excluded from "climatology"?
5. Is Touracle strictly single-user/local? This decides F-05, F-06, F-13 and session design.
6. What should Premium guarantee that offline does not?
7. Which Explore layers are in scope (Lucky/Comfort)?
8. What is authoritative: `.tour`, local plan store or session file?
9. Are 2021–2023 to be completed to 5,456 tiles? Is `2021_wide` still needed, and why did all 2026 tiles fail?
10. Is the Windows bundle still a target?
11. Is it intended that GPX uploads are in git, and has the repository been shared?
12. Which lucky defaults are authoritative (15–25 °C/1 mm or 5–30 °C/10 mm)?
13. Was the previous visible behaviour of Explore (before 25 Nov) satisfactory? Needed for the selective-reversal decision.

---

## 12. Overall Verdict

Touracle has a valuable concept, a useful offline dataset and several well-made parts. It is **not** a thin demo: the breadth is real and much of it runs.

But breadth has outpaced the model beneath it. The application computes the central question, *"what weather will I have on day N of my tour?"*, in several places with different answers. For ordinary cycling tours (stages under 60 km, rest days, adjusted stages) the answers are demonstrably wrong, and the act of fetching weather can delete part of the plan. Explore, the mode users see first, normally starts without its overlay. The test suite and several documents state the opposite, because they mostly check that code exists.

| Dimension | Rating (1–5) |
|---|---|
| Product concept | 4 |
| Offline data foundation | 3.5 |
| Correctness of tour results | **1.5** |
| Data safety (user plans) | **1.5** |
| Explore usability | 2 (profile panel 4) |
| Architecture / maintainability | 1.5 |
| Test effectiveness | 2 |
| Security for local use / for sharing | 3 / 1 |
| Documentation breadth / accuracy | 4 / 2 |

**Recommendation: stop feature work, execute steps 0–3, then 4.** They are bounded changes at identifiable seams. Until then, rain totals, lucky-day counts, per-day weather for tours with short stages or rest days, simulation results with rest days, and exported weather should not be used for decisions.

# User Manual — Touracle 2.0

*Last updated: 2026-12-05*

## Concepts
- **Explore:** area-centric. You explore the climate on the map for a period (year, quarter, month) and a set of reference years.
- **Tour Planning:** route-centric. You work with a GPX track, and weather is sampled along the route for each tour day.
- **TourBook:** the document of your tour, a PDF you create, read, print and share inside the app.
- **Tour project:** the working object. A tour holds one route (GPX, embedded) and one TourBook plan (stages, rest days, overnight stops, notes). It is saved as a `.tour` file.

The sidebar header switches between the three modes. Switching never reloads or changes the tour.

The sidebar has three sectors:
1. **Climate map** or **Tour**: the main controls.
2. **Reference data** or **Tasks**: in Tour Planning, the tabs Overnight, Weather, Simulation and Analysis.
3. **Preferences**: groups you can fold out.

The ☰ button collapses the sidebar, and you can drag its right edge to resize it.

## Explore (start mode)

### Period and overlay
- **Period:** *Year*, a quarter (*Q1–Q4*) or a month (*Jan–Dec*).
- **Map overlay:** Temperature, Precipitation, Wind (speed and dominant directions) or None. The status line under the selector shows what is loaded, for example "Temperature · Q2 (Apr–Jun)".

### Reference data
- **Reference years:** *All years*, *Last three years* or a single year. More years give a steadier climate picture. The same choice is used by the Tour Planning weather tab.
- **Wind visualization:** animated flow lines and dominant wind directions over any overlay. Arrows show where the wind pushes towards (downwind).

### Climate profile of a place
Click anywhere on the map. The panel below the map shows:
- the place name and coordinates,
- mean annual temperature and precipitation,
- monthly temperature (thirds of a month; bars show the mean, whiskers P25/P75),
- monthly precipitation,
- twelve monthly wind roses (primary and secondary direction).

Values are interpolated between the four nearest cells of the ~50 km climate grid. Local terrain (valleys, mountain tops, towns) is not resolved.

### Explore preferences
In *Preferences → Map & Display*: wind density, animation speed, interpolation and *Include sea areas*.

## Tour Planning

### 1) Import a route
- *Tour* menu → **Import GPX…**, or drop a `.gpx` file on the drop zone in *Preferences → Route & GPX*.
- After an import, the tour starts on 1 June with 7 days. Route, profile and weather load automatically.
- The route summary shows start → finish, distance, elevation gain and riding/rest days.

### 2) Dates
- **Departure**, **Arrival** and **Duration** (slider, 1–60 days; click the badge to type a value) are linked.

### 3) Weather (tab *Weather*)
- **Source:** *Historical* uses the climatology of the selected reference years. *Forecast* uses the Open-Meteo forecast and can only be selected when the whole tour lies within the next 14 days.
- **Reference years:** same options as in Explore.
- **Load offline route weather** (Standard mode) or **Load route weather** (Premium mode) streams the weather along the route. The progress bar and the stream status show the progress, and **Stop** cancels.
- The summary shows average temperature, total rain, average wind and lucky days (days that meet your lucky-day conditions).
- *Preferences → Weather Preferences*:
  - **Lucky Days:** temperature range, max rain, max headwind, max tailwind.
  - **Route weather mode:** *Standard* (offline tiles only) or *Premium* (day by day along the route via Open-Meteo).
  - **Wind weighting** (currently without effect).
  - Weather stream details.
- *Preferences → Route & GPX*: **Station separation** (5–200 km) between sampled weather stations.

### 4) Read the map
- The route is drawn in **stage colours**. *Route* menu → *Route colours → Gradient* colours it by slope instead.
- **Weather day cards** next to the route, one per day, show the temperature, a weather icon, rain in mm, a lucky-day dot (green = lucky) and the weekday. START and FINISH are marked.
- Hovering the route shows a tooltip for that position. The profile cursor and the map marker stay in sync.
- Right-click the map to create your own overnight stop (see *Overnight*).
- *Route* menu → **Fit entire tour on map**, **Reverse tour**. After reversing, load the weather again.
- The map button under the zoom controls downloads a PNG snapshot of the view.

### 5) Read the profile (*Route Profile & Tour Weather*)
- Elevation with day boundaries, daytime temperature (line), typical temperature range (band), daily precipitation (bars) and wind along the route (headwind and tailwind arrows per day).
- Summary cards: average temperature, precipitation, headwind, good-weather days (sunny or partly sunny days).
- **Zoom − / Zoom + / Reset** or the mouse wheel zoom horizontally. Drag with the middle mouse button to pan.
- **Drag a day boundary** (the small circles on the day lines) to move a stage end; the stage panel and the map update.
- Click a day in the profile to select it. × closes the profile window, and you can drag its upper edge to change its height.

### 6) Stages (button *Stages*)
The stage panel lists every day: date, temperature and rain, start → finish, distance, climbing, weather and headwind.
- Hover the gap between two days to show **+ Ride Day** and **+ Rest Day**.
- Per day: **Delete Day** and **Add Annotation**.
- Stage names are found automatically from places along the route.
- **Open TourBook** switches to the TourBook mode.

### 7) Overnight (tab *Overnight*)
- **Accommodation types:** All, Camping, Hotel, Hostel, Bivouac.
- **Search radius:** 5–60 km (default 30 km).
- **Search accommodations** queries OpenStreetMap (Overpass) around the visible stage arrivals plus the tour start. Search areas appear as dashed circles. New candidates are drawn as each zone answers, and the status shows the progress.
- **Results on map** and **Search areas** switch the layers on and off.
- If Overpass is temporarily unavailable, Touracle keeps running and shows a warning in the status line.
- **Your overnight stops** shows a count and a *Show on map* toggle.
- Right-click the map or an OSM result to open the overnight editor. It lets you set the title, stage, type, status (*Planned*/*Booked*), notes, website and phone (from OSM when available), and save or delete the stop.
- Each assigned stop is connected to the closest point of its stage with a dashed line labelled with the air distance.
- Overnight stops are saved in the `.tour` file.

### 8) Simulation (tab *Simulation*)
- Compares alternative start dates for your tour as planned (same riding/rest days and stage boundaries).
- **Step:** *Daily* or *Weekly*. **Direction:** *Forward* or *Backward*. The historical reference comes from the Weather tab.
- **Start simulation** opens the results window, which you can move or close and reopen with *Show results chart*. It shows:
  - the reliability of the results (with one reference year: "not assessable"),
  - the best departure period, with average temperature, precipitation and headwind,
  - a chart of lucky days, precipitation, temperature and headwind over the year.
- Click a date in the chart to inspect it. **Apply selected departure date** sets the start date and reloads the weather.

### 9) Analysis (tab *Analysis*)
Distance, elevation gain, average climbing gradient, riding/rest days, stage lengths, gradient distribution and a summary of the loaded weather.

### 10) Tour files (*Tour* menu)
- **Open Tour…** opens `.tour` or `.json` files.
- **Save Tour** and **Save Tour As…** write a `.tour` file (JSON) with the embedded GPX, the TourBook plan, settings and weather context.
- **Import GPX…** and **Export GPX** handle the plain route.
- The title line shows *● Saved* or *● Modified* and the file name.
- Saving uses the browser's file dialog. This works in Chrome or Edge when Touracle is opened from `localhost` or via HTTPS. Other browsers show a hint.
- Changes to the plan are also kept in the browser automatically, and a reload restores your last session.

## TourBook

The workspace shows the tour title, the status (*not created* / *up to date* / *out of date*) and the controls.

- **Create TourBook…** (later **New version…**) opens the options dialog:
  - **Sections:** Overview, Route map, Daily stages, Climate report, Terrain & difficulty, Travel journal.
  - **Cover photo:** Touracle suggests six freely licensed photos from along your route (Wikimedia Commons; Flickr via Openverse). Click one (or use the arrow keys), or untick *Use this photo* to keep the route-map cover. The credit is printed on the cover.
  - **Create** shows the PDF right away in the document area.
- **Edition:** *Compact* (overview, daily stages, route map), *Standard* (adds the climate report and terrain & difficulty) or *Travel Edition* (everything including the travel journal).
- **Format:** *Portrait* (A4, the editorial TourBook), *Landscape* (A4 landscape: wider maps, profiles, charts and tables) or *Ride Book* (A4 landscape, one page per riding day with a topographic stage map, profile, weather, climbs, overnight stay and space for notes). The file name shows the format (`…_Landscape.pdf`, `…_RideBook.pdf`).
- **Maps:** a small route map on the cover and a large topographic route map (OpenTopoMap) with numbered stages, scale bar and north arrow. Tiles are downloaded once and kept. Without internet, a simpler map is drawn.
- **Document:** **Download PDF**, **Print** and **Share** (the system share sheet; on a Mac opened locally, also *Show in Finder* and *New Mail*).
- **Tour data:** **Excel (XLSX)** and **CSV** of the tour days.
- **Viewer:** page thumbnails, previous/next page (also ← / →, Page Up / Page Down, Home / End), page number field, zoom (also + / −, Ctrl + mouse wheel or pinch), fit page, fit width and full screen.
- When the tour changes after creation, the document stays visible with a notice and an **Update** button.

## Preferences

| Group | Settings |
|---|---|
| Language & Region | Display language: English, Deutsch, Français, Español, 简体中文. Dates and numbers follow the language. |
| Map & Display | Basemap (OpenStreetMap Standard, CARTO Positron, OpenTopoMap, CyclOSM). In Explore also wind density, animation speed, interpolation, include sea areas. |
| Route & GPX | GPX drop zone, station separation. |
| Weather Preferences | Lucky Days, route weather mode, wind weighting, weather stream details. |
| Data & Export | **Save snapshot** / **Restore snapshot**. All other changes are saved automatically. |
| Developer Tools | **Diagnostics** (log console and status bar at the bottom), **Performance** (timings). |

**How Values Are Calculated** (below Preferences) explains the values of the current mode. See also `docs/WEATHER_VALUE_REFERENCE.md`.

## Troubleshooting
- **The map stays empty or shows "Map failed to load":** the browser needs internet access for Leaflet (unpkg/jsDelivr).
- **No climate overlay or no offline route weather:** check that `project/cache/offline_weather_YYYY.sqlite` exists for the selected reference years (see the Installation Guide).
- **"Save As destination dialog is unavailable":** open Touracle in Chrome or Edge via `http://localhost:…` or HTTPS (`WM_SSL_ADHOC=1`).
- **Forecast cannot be selected:** the tour must lie completely within the next 14 days.
- **Premium mode or Forecast fails with rate limiting:** Open-Meteo limits requests per minute, hour and day. Wait, or use Standard mode.
- **The version badge shows different Client and Server versions:** restart the server so it runs the current code.
- **With Diagnostics on, the console covers the toggle in Preferences:** collapse the console with *Collapse* first.

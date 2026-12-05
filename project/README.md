
# Touracle 2.0: Bikepacking Weather Planning

Touracle is a local web app for planning long-distance cycling and bikepacking tours with weather awareness. Explore the climate of Europe on a map, import your GPX route, see typical (or forecast) weather day by day along it, plan stages, rest days and overnight stops, find the best start date, and create a printable TourBook.

## Features

- **Explore:** climate map (temperature, precipitation, wind) for a year, quarter or month, averaged over selectable reference years. Includes an animated wind visualization and a climate profile of any place you click.
- **Tour Planning:** GPX import, route weather from offline tiles (Standard) or day by day from Open-Meteo (Premium), and a 14-day forecast when the tour is near.
- **Route profile:** elevation, temperature, rain and head/tailwind along the route, with day boundaries you can drag.
- **Stages:** ride and rest days, notes, automatic stage names, and per-day weather cards on the map.
- **Overnight:** accommodation search from OpenStreetMap, plus your own planned or booked stops.
- **Simulation:** compare alternative start dates and apply the best one.
- **Analysis:** stage lengths and gradient distribution.
- **TourBook:** a designed PDF (Compact / Standard / Travel Edition; Portrait / Landscape / Ride Book) with topographic maps and a freely licensed cover photo. Read it in the built-in viewer, then print, share or download it. Excel and CSV exports are also available.
- **Tour files** (`.tour`) with the GPX embedded, plus GPX export.
- **Five UI languages:** English, Deutsch, Français, Español, 简体中文.
- **Local-first:** weather comes from local SQLite tile stores, and your files stay on your machine.

## Quick Start

Mac/Linux

1. Create and activate a Python 3.11+ environment
	```bash
	python -m venv .venv
	source .venv/bin/activate
	```
2. Install dependencies
	```bash
	pip install -r project/requirements.txt
	```
3. Run the server on port 5002
	```bash
	PORT=5002 python project/backend/app.py
	```
4. Open http://localhost:5002 in Chrome or Edge. The app starts in **Explore**; switch to **Tour Planning** and import a GPX file from the *Tour* menu.

Windows (PowerShell)

1. Create and activate a Python 3.11+ environment
	```powershell
	py -3 -m venv .venv
	.\.venv\Scripts\Activate.ps1
	```
2. Install dependencies
	```powershell
	pip install -r project/requirements.txt
	```
3. Run the server on port 5002
	```powershell
	$env:PORT=5002; python project/backend/app.py
	```
4. Open http://localhost:5002 in your browser

Notes:
- The browser needs internet access: Leaflet and the export libraries are loaded from CDNs, and basemap tiles come from tile servers.
- Explore and the Standard route weather need the offline weather databases `project/cache/offline_weather_YYYY.sqlite`. They are **not** part of the Git repository. Build them with the offline tools (see `docs/INSTALLATION_GUIDE.md`) or copy them from an existing installation.
- Saving `.tour` files uses the browser's file dialog (Chrome or Edge, on `localhost` or HTTPS). For HTTPS on the LAN, start with `WM_SSL_ADHOC=1`.
- The bundled `project/data/milano_to_rome_demo.gpx` is currently a placeholder and cannot be loaded. Use your own GPX file.

## Windows executable (.exe)

This repo includes a GitHub Actions workflow (`.github/workflows/build-windows-exe.yml`) that builds a Windows executable using PyInstaller.

- Trigger it manually: GitHub → **Actions** → **Build Windows EXE** → **Run workflow**
- Or tag a release to build on tag push

The build output is published as an Actions artifact named **Touracle-windows**. Windows build outputs under `releases/windows/` are tracked via Git LFS.

## Project Structure

- `project/backend/`: Flask API: route sampling, weather (offline store, Open-Meteo, Meteostat), climate aggregation, tour slot optimizer, overnight planner, stage naming, TourBook map tiles and cover photos
- `project/frontend/`: Leaflet UI (`index.html`, `map.js`), TourBook generator (`tourbook/`), PDF viewer (`viewer/`), translations (`i18n/`)
- `project/offline/`: offline tile store builder, region jobs and the Offline Tile Manager (port 5003)
- `project/tests/`: pytest suite
- `project/data/`: uploads, session state and example routes

## Documentation

More detailed documentation lives in `docs/`:

- `docs/APP_DESCRIPTION.md`: product scope of Touracle 2.0
- `docs/BESTANDSAUFNAHME.md`: feature inventory verified against code and the running app (German)
- `docs/INSTALLATION_GUIDE.md`: install and run from a GitHub clone or ZIP
- `docs/USER_MANUAL.md`: how to use Explore, Tour Planning and TourBook
- `docs/ARCHITECTURE.md`: components and data flows
- `docs/DATABASE_OFFLINE_TILE_STORE.md`: offline SQLite tile store schema and usage
- `docs/WEATHER_VALUE_REFERENCE.md`: how weather values are derived
- `docs/DEVELOPMENT_TESTING.md`: development notes and running tests

## Demo & Sharing

- On the same Wi‑Fi: share http://YOUR_IP:5002 so others can access your running app (the server listens on all interfaces).
- For remote demos: use Cloudflare Tunnel or Ngrok to expose http://localhost:5002 with an HTTPS URL.

## Contributing & Testing

Optional dev/debug dependencies (not required to run the app):

```bash
pip install -r project/requirements-dev.txt
```

Run the tests from the repository root with `pytest project/tests`.

---
Touracle is a prototype; feedback and contributions are welcome!

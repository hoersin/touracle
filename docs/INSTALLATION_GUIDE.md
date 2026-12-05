# Installation Guide — Touracle 2.0 (GitHub download / clone)

*Last updated: 2026-12-05*

This guide assumes you run Touracle locally.

## Prerequisites
- Python **3.11+** (3.12+ recommended)
- `git` (if cloning)
- A current **Chrome or Edge** browser (saving `.tour` files uses the File System Access API) with internet access (Leaflet and export libraries load from CDNs)
- (Optional) **Git LFS**, only for the Windows build outputs under `releases/windows/`

## Option A — Clone via Git (recommended)
```bash
git clone <YOUR_REPO_URL>
cd WeatherMap
```

Git LFS is only needed for the Windows bundles under `releases/windows/`:
```bash
git lfs install
git lfs pull
```

The offline weather databases are **not** in the repository (older LFS versions on GitHub are outdated and not used). Copy them from an existing installation into `project/cache/` or build them (see “Offline tiles” below).

## Option B — Download ZIP from GitHub
1. GitHub → Code → Download ZIP
2. Unzip locally
3. Open the folder in VS Code (or your editor)

The ZIP does not contain the offline weather databases either; copy or build them (see “Offline tiles” below).

## Create a virtual environment
macOS / Linux:
```bash
python -m venv .venv
source .venv/bin/activate
```

Windows (PowerShell):
```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

## Install dependencies
```bash
pip install -r project/requirements.txt
```

## Run the server
Touracle is a Flask app served by `project/backend/app.py`.

macOS / Linux:
```bash
PORT=5002 python project/backend/app.py
```

Windows (PowerShell):
```powershell
$env:PORT=5002; python project/backend/app.py
```

Then open:
- http://127.0.0.1:5002/

The app starts in **Explore**. For a tour, switch to **Tour Planning** and import a GPX file (*Tour* menu → *Import GPX…*).

The server listens on all interfaces, so other devices on the LAN can open `http://<your-ip>:5002/`. The browser's file dialogs need HTTPS there: start with `WM_SSL_ADHOC=1` (self-signed certificate).

## Environment variables (optional)
- `PORT`: server port (default 5000; the docs use 5002)
- `GPX_PATH`: default GPX route for new sessions. If not set, `project/data/milano_to_rome_demo.gpx` is used; that file is currently a placeholder, so new sessions start without a route.
- `WM_SSL_ADHOC`: `1` serves HTTPS with a self-signed certificate
- `PEXELS_API_KEY`: also search Pexels for TourBook cover photos
- `TOURACLE_COVER_ALLOW_NC`: `0` excludes non-commercial (NC) licences for cover photos
- `TOURACLE_OVERPASS_ENDPOINTS`: Overpass servers for the accommodation search
- `TOURACLE_APP_VERSION`: overrides the version shown in the app (default: Git commit)
- `OFFLINE_WEATHER_DB`: explicit path to an offline sqlite tile store
- `OFFLINE_STRICT`: if set to `1/true`, the backend will avoid online fallback when offline mode is requested/available

Examples:
```bash
export OFFLINE_WEATHER_DB=project/cache/offline_weather_2025.sqlite
export OFFLINE_STRICT=1
PORT=5002 python project/backend/app.py
```

## Offline tiles (optional, but important for Climate mode)
The offline store builder is:
- `project/offline/build_offline_tiles_openmeteo.py`

It builds a SQLite DB (schema in `project/offline/offline_store_schema.sql`) for a tile grid over a bounding box.

Example (Europe + Iceland bbox, 50km tiles, coastal sea included):
```bash
python -u project/offline/build_offline_tiles_openmeteo.py \
  --db project/cache/offline_weather_2025.sqlite \
  --start-year 2025 --end-year 2025 \
  --tile-km 50 \
  --lat-min 34 --lat-max 72 \
  --lon-min -28 --lon-max 33 \
  --ocean coastal \
  --min-interval-s 2.0 \
  --chunk-count 1 --chunk-index 0
```

Tips:
- `--lon-min -28` is the **current default** and includes Iceland. Older DBs built with `--lon-min -11` will not cover Iceland tiles — rebuild with the wider bbox if you need it.
- `--pace-until-berlin-7am` auto-adjusts the request interval so the selected chunk finishes by 07:00 Europe/Berlin. Useful for nightly scheduled runs.
- The provider can rate limit (`HTTP 429`). If that happens, retry with a higher `--min-interval-s`.
- Builds are restart-safe: tiles are committed individually to `build_state` so you can rerun the command to continue.

### Offline Tile Manager
Larger downloads (for example new regions) run as jobs in the Offline Tile Manager, a separate web UI:
```bash
python project/offline/manager_app.py   # http://127.0.0.1:5003/
```
`OFFLINE_TILE_MANAGER_HOST` and `OFFLINE_TILE_MANAGER_PORT` change the address. Jobs (`project/offline/region_job.py`) respect a weighted Open-Meteo request budget and record every request in `project/cache/openmeteo_request_ledger.sqlite`. Details: `project/offline/README.md`.

## VS Code tasks (repo convenience)
If you open this repository in VS Code, you may have tasks such as:
- Start server (port 5002)
- Stop server

(Tasks are not required; they just wrap the commands above.)


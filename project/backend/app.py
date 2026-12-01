from flask import Flask, jsonify, send_from_directory, request, Response, g, has_request_context
from pathlib import Path
from typing import Dict, Any, Optional, Tuple
import os
import time
import threading
import uuid
import json
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
import pandas as pd
import datetime as _dt
import math
import calendar
import re
import requests
try:
    import geonamescache
except Exception:  # pragma: no cover
    geonamescache = None  # type: ignore
try:
    import reverse_geocoder as _offline_reverse_geocoder
except Exception:  # pragma: no cover
    _offline_reverse_geocoder = None  # type: ignore


def _json_default(obj: Any):
    """Best-effort conversion for JSON cache writes (numpy scalars, etc.)."""
    try:
        # numpy scalar / array
        import numpy as _np  # type: ignore

        if isinstance(obj, _np.integer):
            return int(obj)
        if isinstance(obj, _np.floating):
            return float(obj)
        if isinstance(obj, _np.ndarray):
            return obj.tolist()
    except Exception:
        pass
    try:
        # generic scalar protocol
        if hasattr(obj, 'item'):
            return obj.item()
    except Exception:
        pass
    return str(obj)

# Import sibling modules when running as a script
import logging
from route_sampling import (
    sample_route,
    sample_route_data,
    load_gpx_route,
    haversine_km,
    load_gpx,
    compute_elevation_stats_from_route_data,
    compute_elevation_stats_from_series,
    compare_elevation_stats,
    compute_segment_ascent_sum,
)
try:
    from stations import StationIndex
except Exception:  # pragma: no cover
    StationIndex = None  # type: ignore
from weather import compute_weather_statistics
from glyph_geometry import generate_glyph_v2
from weather_openmeteo import fetch_daily_weather, fetch_daily_weather_same_day, fetch_daily_weather_window, fetch_forecast_weather_window, fetch_hourly_weather_same_day, fetch_hourly_forecast_weather_window, reset_api_disable, set_force_online
from weather_service import WeatherService, reset_api_disable as reset_service_api_disable
from weather import compute_daytime_temperature_statistics

try:
    from climate_aggregation import aggregate_climate as _aggregate_climate
    from climate_aggregation import aggregate_range as _aggregate_range
    from climate_aggregation import aggregate_climate_multi as _aggregate_climate_multi
    from climate_aggregation import aggregate_range_multi as _aggregate_range_multi
    from climate_aggregation import aggregate_daily_multi as _aggregate_daily_multi
except Exception:  # pragma: no cover
    _aggregate_climate = None  # type: ignore
    _aggregate_range = None  # type: ignore
    _aggregate_climate_multi = None  # type: ignore
    _aggregate_range_multi = None  # type: ignore
    _aggregate_daily_multi = None  # type: ignore

try:
    from offline_weather_store import OfflineWeatherStore
except Exception:  # pragma: no cover
    OfflineWeatherStore = None  # type: ignore

from wind_modes import WindRoseAccumulator as _WindRoseAccumulator
import route_gradient as _route_gradient

try:
    from stage_naming import compute_stage_name, build_stage_names
except Exception:  # pragma: no cover
    def compute_stage_name(*args, **kwargs):  # type: ignore
        return "Stage"
    def build_stage_names(*args, **kwargs):  # type: ignore
        return []

try:
    from tour_slot_optimizer import optimize_tour_slots
except Exception:  # pragma: no cover
    optimize_tour_slots = None  # type: ignore
try:
    from overnight_planner import discover_overnight_stops
except Exception:  # pragma: no cover
    discover_overnight_stops = None  # type: ignore

app = Flask(__name__, static_folder=str(Path(__file__).resolve().parents[1] / 'frontend'))
# Development: disable static file caching to ensure fresh frontend assets
try:
    app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0
except Exception:
    pass
try:
    WeatherService.ensure_started()
except Exception:
    pass
BASE_DIR = Path(__file__).resolve().parents[1]
ASSETS_DIR = BASE_DIR.parent / 'assets'
DATA_DIR = BASE_DIR / 'data'
ENV_GPX = os.environ.get('GPX_PATH')
# Default to the repo-tracked demo route so fresh clones work out of the box.
GPX_FILE = Path(ENV_GPX) if ENV_GPX else (DATA_DIR / 'milano_to_rome_demo.gpx')
DEBUG_DIR = BASE_DIR / 'debug_output'
DEBUG_DIR.mkdir(exist_ok=True)
STATS_CACHE_DIR = BASE_DIR / 'cache' / 'stats'
STATS_CACHE_DIR.mkdir(parents=True, exist_ok=True)

_STRATEGIC_GRID_ADMISSION_LOCK = threading.Lock()
_STRATEGIC_GRID_ACTIVE_KEY: str | None = None
_STRATEGIC_GRID_IN_FLIGHT: dict[str, dict[str, Any]] = {}
_STRATEGIC_GRID_ACTIVE_COUNT = 0
_STRATEGIC_GRID_PEAK_CONCURRENCY = 0
_STRATEGIC_GRID_COALESCE_WAIT_SECONDS = 90.0
_STRATEGIC_GRID_MAX_WAITERS = 5


def _strategic_grid_request_key() -> str:
    items = sorted(
        (str(key), tuple(sorted(str(value) for value in values)))
        for key, values in request.args.lists()
    )
    return json.dumps(items, ensure_ascii=False, separators=(',', ':'))


def _strategic_grid_response_payload(response: Any) -> tuple[bytes, int, str]:
    status = 200
    mimetype = 'application/json'
    if isinstance(response, tuple):
        response, status = response
    if hasattr(response, 'status_code'):
        status = int(response.status_code)
    if hasattr(response, 'mimetype'):
        mimetype = str(response.mimetype or mimetype)
    if hasattr(response, 'get_data'):
        body = response.get_data()
    else:
        body = json.dumps(response, default=_json_default).encode('utf-8')
    return body, status, mimetype


def _strategic_grid_rebuild_response(record: dict[str, Any]) -> Response:
    return Response(
        record['body'],
        status=int(record['status']),
        mimetype=str(record['mimetype']),
    )

def _detect_app_version() -> str:
    override = str(os.environ.get('TOURACLE_APP_VERSION') or '').strip()
    if override:
        return override
    repo_root = BASE_DIR.parent

    def _git_head_from_files() -> str:
        git_dir = repo_root / '.git'
        head_path = git_dir / 'HEAD'
        if not head_path.exists():
            return ''
        head_raw = head_path.read_text(encoding='utf-8', errors='replace').strip()
        if not head_raw:
            return ''
        if head_raw.startswith('ref:'):
            ref_name = head_raw.split(':', 1)[1].strip()
            if not ref_name:
                return ''
            ref_path = git_dir / ref_name
            if ref_path.exists():
                ref_sha = ref_path.read_text(encoding='utf-8', errors='replace').strip()
                return ref_sha[:8] if ref_sha else ''
            packed_refs = git_dir / 'packed-refs'
            if packed_refs.exists():
                for line in packed_refs.read_text(encoding='utf-8', errors='replace').splitlines():
                    row = line.strip()
                    if not row or row.startswith('#') or row.startswith('^'):
                        continue
                    parts = row.split(' ', 1)
                    if len(parts) == 2 and parts[1].strip() == ref_name:
                        return parts[0].strip()[:8]
            return ''
        return head_raw[:8]

    try:
        sha = subprocess.check_output(
            ['git', 'rev-parse', '--short', 'HEAD'],
            cwd=str(repo_root),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        ).strip()
        if not sha:
            sha = _git_head_from_files()
            if not sha:
                return 'unknown'
        dirty = subprocess.check_output(
            ['git', 'status', '--porcelain', '--untracked-files=no'],
            cwd=str(repo_root),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        ).strip()
        return f'{sha}-dirty' if dirty else sha
    except Exception:
        try:
            sha = _git_head_from_files()
            return sha or 'unknown'
        except Exception:
            return 'unknown'


APP_VERSION = _detect_app_version()
# What the running backend was started from: the version above, the start time and
# the backend sources' modification times (to tell when the code on disk changed and
# a restart is needed to run it).
APP_STARTED_AT = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec='seconds')
_BACKEND_SOURCE_DIR = Path(__file__).resolve().parent


def _backend_source_mtimes() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        for f in _BACKEND_SOURCE_DIR.glob('*.py'):
            try:
                out[f.name] = int(f.stat().st_mtime_ns)
            except Exception:
                pass
    except Exception:
        pass
    return out


_BACKEND_SOURCE_MTIMES_AT_START = _backend_source_mtimes()
_LIVE_CODE_VERSION: dict[str, Any] = {'at': 0.0, 'value': ''}


def _live_code_version() -> str:
    """Version of the code currently on disk (same rules as APP_VERSION, re-read at most every 2 s).

    The client identifier uses it: the page and map.js are read from disk on every
    load, so they belong to the current checkout, not to the backend's start state.
    """
    now = time.monotonic()
    if _LIVE_CODE_VERSION['value'] and now - float(_LIVE_CODE_VERSION['at']) < 2.0:
        return str(_LIVE_CODE_VERSION['value'])
    value = _detect_app_version()
    _LIVE_CODE_VERSION.update(at=now, value=value)
    return value


def _backend_code_changed_since_start() -> bool:
    return _backend_source_mtimes() != _BACKEND_SOURCE_MTIMES_AT_START


def _stats_has_rain_percentiles(stats: Any) -> bool:
    """Detect whether a cached stats dict includes the newer rain percentile fields.

    Older cache files only had rain median/probability/typical; for tooltip spans
    we need at least p25/p75/p90 keys to exist.
    """
    try:
        if not isinstance(stats, dict):
            return False
        return (
            ('rain_hist_p25_mm' in stats)
            and ('rain_hist_p75_mm' in stats)
            and ('rain_hist_p90_mm' in stats)
        )
    except Exception:
        return False


def _stats_has_temperature_summary_fields(stats: Any) -> bool:
    """Detect whether a cached stats dict includes the newer explicit temp summary fields."""
    try:
        if not isinstance(stats, dict):
            return False
        return (
            ('temp_hist_median' in stats)
            and ('temp_hist_min' in stats)
            and ('temp_hist_max' in stats)
            and ('temp_day_typical_min' in stats)
            and ('temp_day_typical_max' in stats)
        )
    except Exception:
        return False


def _ensure_temperature_summary_fields(stats: Any) -> Any:
    """Backfill explicit temperature summary fields from legacy fields when needed."""
    try:
        if not isinstance(stats, dict):
            return stats
        if 'temp_hist_median' not in stats:
            if stats.get('temperature_c') is not None:
                stats['temp_hist_median'] = stats.get('temperature_c')
            elif stats.get('temp_day_median') is not None:
                stats['temp_hist_median'] = stats.get('temp_day_median')
            if 'temp_hist_min' not in stats and stats.get('temp_day_p25') is not None:
                stats['temp_hist_min'] = stats.get('temp_day_p25')
        if 'temp_hist_max' not in stats and stats.get('temp_p75') is not None:
            stats['temp_hist_max'] = stats.get('temp_p75')
        if 'temp_day_typical_min' not in stats and stats.get('temp_day_p25') is not None:
            stats['temp_day_typical_min'] = stats.get('temp_day_p25')
        if 'temp_day_typical_max' not in stats and stats.get('temp_day_p75') is not None:
            stats['temp_day_typical_max'] = stats.get('temp_day_p75')
        return stats
    except Exception:
        return stats
UPLOAD_DIR = BASE_DIR / 'data'
UPLOAD_DIR.mkdir(exist_ok=True)
SESSION_FILE = DATA_DIR / 'session_state.json'
SESSION_COOKIE_NAME = 'touracle_session_id'
SESSION_COOKIE_MAX_AGE = 60 * 60 * 24 * 30


def _normalize_tour_weather_mode(value: Any, default: str = 'climatology') -> str:
    try:
        raw = str(value or '').strip().lower()
    except Exception:
        raw = ''
    if raw == 'forecast':
        return 'forecast'
    if raw == 'hybrid':
        return 'climatology'
    if raw in ('climatology', 'climate', 'historical', 'historical-median', 'historical_median'):
        return 'climatology'
    return str(default or 'climatology')


SESSION_STATE_DEFAULTS: Dict[str, Any] = {
    "last_gpx_path": "",
    "last_gpx_name": "",
    "start_date": "",
    "tour_weather_mode": "climatology",
    "tour_days": 7,
    "glyph_spacing_km": 60,
    "first_year": 2016,
    "num_years": 10,
    "reverse": False,
}
SESSION_STORE: Dict[str, Dict[str, Any]] = {}
SESSION_STORE_LOCK = threading.Lock()
SESSION_STORE_LOADED = False


def _new_session_state() -> Dict[str, Any]:
    return dict(SESSION_STATE_DEFAULTS)


def _is_valid_session_id(value: Any) -> bool:
    try:
        text = str(value or '').strip()
        if len(text) < 16 or len(text) > 64:
            return False
        return all(ch.isalnum() or ch in ('-', '_') for ch in text)
    except Exception:
        return False


def _new_session_id() -> str:
    return uuid.uuid4().hex


def _normalize_session_state(state: Dict[str, Any] | None) -> Dict[str, Any]:
    normalized = _new_session_state()
    if isinstance(state, dict):
        for key, value in state.items():
            if value is not None:
                normalized[key] = value
    if 'tour_days' in normalized:
        try:
            normalized['tour_days'] = int(normalized['tour_days'])
        except Exception:
            normalized['tour_days'] = SESSION_STATE_DEFAULTS['tour_days']
    if 'glyph_spacing_km' in normalized:
        try:
            normalized['glyph_spacing_km'] = float(normalized['glyph_spacing_km'])
        except Exception:
            normalized['glyph_spacing_km'] = SESSION_STATE_DEFAULTS['glyph_spacing_km']
    if 'first_year' in normalized:
        try:
            normalized['first_year'] = int(normalized['first_year'])
        except Exception:
            normalized['first_year'] = SESSION_STATE_DEFAULTS['first_year']
    if 'num_years' in normalized:
        try:
            normalized['num_years'] = int(normalized['num_years'])
        except Exception:
            normalized['num_years'] = SESSION_STATE_DEFAULTS['num_years']
    normalized['tour_weather_mode'] = _normalize_tour_weather_mode(
        normalized.get('tour_weather_mode'),
        default=SESSION_STATE_DEFAULTS['tour_weather_mode'],
    )
    normalized['reverse'] = bool(normalized.get('reverse'))
    try:
        normalized['_updated_at'] = float(normalized.get('_updated_at') or time.time())
    except Exception:
        normalized['_updated_at'] = time.time()
    return normalized


def _write_session_store_locked() -> None:
    import json

    payload = {
        'sessions': {sid: _normalize_session_state(state) for sid, state in SESSION_STORE.items() if _is_valid_session_id(sid)}
    }
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = SESSION_FILE.with_name(f'{SESSION_FILE.name}.tmp')
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, SESSION_FILE)


def _load_session_store_locked() -> None:
    import json

    global SESSION_STORE_LOADED, SESSION_STORE
    if SESSION_STORE_LOADED:
        return
    SESSION_STORE = {}
    try:
        if SESSION_FILE.exists():
            with open(SESSION_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get('sessions'), dict):
                for session_id, state in data['sessions'].items():
                    if _is_valid_session_id(session_id) and isinstance(state, dict):
                        SESSION_STORE[session_id] = _normalize_session_state(state)
            elif isinstance(data, dict):
                # Backward-compatible migration from the previous single-session file.
                SESSION_STORE['legacy_session'] = _normalize_session_state(data)
        SESSION_STORE_LOADED = True
    except Exception:
        logging.getLogger('pipeline').warning('[SESSION] Corrupted session JSON; starting fresh')
        SESSION_STORE = {}
        SESSION_STORE_LOADED = True


def _select_restore_session_id_locked() -> Optional[str]:
    if not SESSION_STORE:
        return None
    try:
        return max(
            SESSION_STORE.items(),
            key=lambda item: float(item[1].get('_updated_at') or 0.0),
        )[0]
    except Exception:
        try:
            return next(iter(SESSION_STORE.keys()))
        except Exception:
            return None


def _resolve_request_session_id(create: bool = True) -> Optional[str]:
    if not has_request_context():
        return None
    current = getattr(g, 'touracle_session_id', None)
    if _is_valid_session_id(current):
        return str(current)
    cookie_sid = request.cookies.get(SESSION_COOKIE_NAME)
    if _is_valid_session_id(cookie_sid):
        g.touracle_session_id = str(cookie_sid)
        g.touracle_session_cookie_needs_set = False
        return str(cookie_sid)
    if not create:
        return None
    session_id = _new_session_id()
    g.touracle_session_id = session_id
    g.touracle_session_cookie_needs_set = True
    return session_id


@app.after_request
def _attach_session_cookie(response: Response) -> Response:
    try:
        if has_request_context() and getattr(g, 'touracle_session_cookie_needs_set', False):
            session_id = getattr(g, 'touracle_session_id', None)
            if _is_valid_session_id(session_id):
                response.set_cookie(
                    SESSION_COOKIE_NAME,
                    str(session_id),
                    max_age=SESSION_COOKIE_MAX_AGE,
                    httponly=True,
                    samesite='Lax',
                )
    except Exception:
        pass
    return response


def _session_upload_dir(session_id: str) -> Path:
    path = DATA_DIR / 'sessions' / session_id / 'uploads'
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_session_gpx(preferred: str | Path | None = None, session_id: Optional[str] = None) -> Path:
    try:
        if preferred:
            preferred_path = Path(preferred)
            if preferred_path.exists() and preferred_path.suffix.lower() == '.gpx':
                return preferred_path
    except Exception:
        pass
    try:
        st = load_session_state(session_id=session_id)
        session_path = st.get('last_gpx_path')
        if session_path:
            path = Path(str(session_path))
            if path.exists() and path.suffix.lower() == '.gpx':
                return path
    except Exception:
        pass
    return GPX_FILE


def _latest_available_gpx() -> Optional[Path]:
    try:
        candidates = [p for p in UPLOAD_DIR.glob('*.gpx') if p.is_file()]
        if not candidates:
            return None
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return candidates[0]
    except Exception:
        return None


def _resolve_default_gpx(preferred: str | Path | None = None) -> Path:
    try:
        if preferred:
            preferred_path = Path(preferred)
            if preferred_path.exists() and preferred_path.suffix.lower() == '.gpx':
                return preferred_path
    except Exception:
        pass
    latest = _latest_available_gpx()
    if latest is not None:
        return latest
    return GPX_FILE


def _gpx_path_is_usable(path_value: str | Path | None) -> bool:
    try:
        if not path_value:
            return False
        path = Path(path_value)
        if not path.exists() or path.suffix.lower() != '.gpx':
            return False
        ET.parse(path)
        return True
    except Exception:
        return False

logging.basicConfig(level=logging.INFO, format='[%(levelname)s] %(message)s')
log = logging.getLogger('pipeline')

_OFFLINE_STORE: Optional[Any] = None
_OFFLINE_STORE_TRIED = False
_OFFLINE_STORE_LOCK = threading.Lock()
_OFFLINE_STORES_BY_YEAR: Dict[int, Any] = {}
_OFFLINE_STORES_BY_YEAR_LOCK = threading.Lock()
_OFFLINE_STORES_BY_PATH: Dict[str, Any] = {}
_OFFLINE_STORES_BY_PATH_LOCK = threading.Lock()
_REVERSE_GEOCODE_CACHE: Dict[tuple[float, float], dict[str, str]] = {}
_REVERSE_GEOCODE_CACHE_LOCK = threading.Lock()
_REVERSE_GEOCODE_COOLDOWN_UNTIL = 0.0
_REVERSE_GEOCODE_COOLDOWN_LOCK = threading.Lock()
_REVERSE_STATION_INDEX_CACHE: Dict[tuple[int, int], Any] = {}
_REVERSE_STATION_INDEX_CACHE_LOCK = threading.Lock()
_REVERSE_OFFLINE_CITY_CANDIDATES: list[tuple[float, float, int, str, str]] | None = None
_REVERSE_OFFLINE_CITY_CANDIDATES_LOCK = threading.Lock()


def _offline_strict_enabled() -> bool:
    return str(os.environ.get('OFFLINE_STRICT', '')).strip().lower() in ('1', 'true', 'yes', 'on')


def _get_offline_store() -> Optional[Any]:
    global _OFFLINE_STORE, _OFFLINE_STORE_TRIED
    if _OFFLINE_STORE_TRIED:
        return _OFFLINE_STORE
    with _OFFLINE_STORE_LOCK:
        if _OFFLINE_STORE_TRIED:
            return _OFFLINE_STORE

        if OfflineWeatherStore is None:
            _OFFLINE_STORE = None
            _OFFLINE_STORE_TRIED = True
            return None

        try:
            store = OfflineWeatherStore.default_from_env()
        except Exception:
            store = None

        _OFFLINE_STORE = store
        _OFFLINE_STORE_TRIED = True

        if _OFFLINE_STORE is not None:
            try:
                log.info('[OFFLINE] enabled db=%s tile_km=%.1f', _OFFLINE_STORE.cfg.db_path, float(_OFFLINE_STORE.cfg.tile_km))
            except Exception:
                log.info('[OFFLINE] enabled')
        else:
            # Only warn if user explicitly asked for offline.
            if os.environ.get('OFFLINE_WEATHER_DB') or _offline_strict_enabled():
                log.warning('[OFFLINE] requested but unavailable (db missing/invalid)')
        return _OFFLINE_STORE


def _get_offline_store_for_year(year: int | None) -> Optional[Any]:
    """Return an OfflineWeatherStore for a specific year DB if present.

    This is used by the Strategic/Climatic map, which defaults to year=2025.
    Falls back to the default offline store selection when the year-specific DB
    doesn't exist.
    """
    # If caller doesn't specify a year, use default selection logic.
    if year is None:
        return _get_offline_store()

    try:
        y = int(year)
    except Exception:
        return _get_offline_store()

    with _OFFLINE_STORES_BY_YEAR_LOCK:
        if y in _OFFLINE_STORES_BY_YEAR:
            st = _OFFLINE_STORES_BY_YEAR[y]
            try:
                cfg = getattr(st, 'cfg', None)
                yrs = getattr(cfg, 'years', None) if cfg is not None else None
                if yrs is not None:
                    ys, ye = yrs
                    # Accept single-year DBs where ys == ye.
                    if int(ye) < int(ys) or not (int(ys) <= int(y) <= int(ye)):
                        try:
                            del _OFFLINE_STORES_BY_YEAR[y]
                        except Exception:
                            pass
                        return _get_offline_store()
            except Exception:
                pass
            return st

    # Build candidate path: project/cache/offline_weather_<year>.sqlite
    try:
        if OfflineWeatherStore is not None:
            p = BASE_DIR / 'cache' / f'offline_weather_{y}.sqlite'
            if p.exists():
                cfg = OfflineWeatherStore._load_config(p)  # type: ignore[attr-defined]
                if cfg is not None:
                    # Strategic/Climatic mode can use both multi-year and single-year DBs.
                    # If a year-specific DB exists, prefer it so the year selector actually
                    # changes the displayed values.
                    try:
                        if getattr(cfg, 'years', None) is not None:
                            ys, ye = cfg.years  # type: ignore[misc]
                            if int(ye) < int(ys):
                                return _get_offline_store()
                            if not (int(ys) <= int(y) <= int(ye)):
                                return _get_offline_store()
                    except Exception:
                        pass
                    store = OfflineWeatherStore(cfg)
                    with _OFFLINE_STORES_BY_YEAR_LOCK:
                        _OFFLINE_STORES_BY_YEAR[y] = store
                    try:
                        log.info('[OFFLINE][STRATEGIC] enabled year=%d db=%s', y, p)
                    except Exception:
                        pass
                    return store
    except Exception:
        pass

    # Fallback
    return _get_offline_store()


def _get_offline_store_for_path(path: Path | str | None) -> Optional[Any]:
    if path is None or OfflineWeatherStore is None:
        return None
    try:
        p = Path(path)
    except Exception:
        return None
    key = str(p.resolve())
    with _OFFLINE_STORES_BY_PATH_LOCK:
        if key in _OFFLINE_STORES_BY_PATH:
            return _OFFLINE_STORES_BY_PATH[key]
    try:
        if not p.exists():
            return None
        cfg = OfflineWeatherStore._load_config(p)  # type: ignore[attr-defined]
        if cfg is None:
            return None
        store = OfflineWeatherStore(cfg)
        with _OFFLINE_STORES_BY_PATH_LOCK:
            _OFFLINE_STORES_BY_PATH[key] = store
        return store
    except Exception:
        return None


def _store_coverage_boxes(store: Any) -> list[tuple[float, float, float, float]]:
    """Areas a store covers: meta coverage_bboxes (e.g. Europe + Africa) or its bbox."""
    try:
        cfg = getattr(store, 'cfg', None)
        boxes = list(getattr(cfg, 'coverage', ()) or ()) if cfg is not None else []
        if not boxes:
            bbox = getattr(cfg, 'bbox', None) if cfg is not None else None
            if not bbox or len(bbox) != 4:
                return []
            boxes = [bbox]
        return [(float(b[0]), float(b[1]), float(b[2]), float(b[3])) for b in boxes if b and len(b) == 4]
    except Exception:
        return []


def _store_bbox(store: Any) -> tuple[float, float, float, float] | None:
    """Bounding box of everything a store covers (union of its coverage boxes)."""
    boxes = _store_coverage_boxes(store)
    if not boxes:
        return None
    return (min(b[0] for b in boxes), max(b[1] for b in boxes), min(b[2] for b in boxes), max(b[3] for b in boxes))


def _store_supports_year(store: Any, year: int) -> bool:
    try:
        cfg = getattr(store, 'cfg', None)
        yrs = getattr(cfg, 'years', None) if cfg is not None else None
        if yrs is None:
            return True
        ys, ye = yrs
        return int(ys) <= int(year) <= int(ye)
    except Exception:
        return True


def _store_covers_point(store: Any, lat: float, lon: float) -> bool:
    return any(b[0] <= float(lat) <= b[1] and b[2] <= float(lon) <= b[3] for b in _store_coverage_boxes(store))


def _store_intersects_bbox(store: Any, lat_min: float, lat_max: float, lon_min: float, lon_max: float) -> bool:
    bbox = _store_bbox(store)
    if bbox is None:
        return False
    s_lat_min, s_lat_max, s_lon_min, s_lon_max = bbox
    q_lat_min, q_lat_max = sorted((float(lat_min), float(lat_max)))
    q_lon_min, q_lon_max = sorted((float(lon_min), float(lon_max)))
    return not (
        q_lat_max < s_lat_min
        or q_lat_min > s_lat_max
        or q_lon_max < s_lon_min
        or q_lon_min > s_lon_max
    )


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    try:
        lat1r = math.radians(float(lat1))
        lon1r = math.radians(float(lon1))
        lat2r = math.radians(float(lat2))
        lon2r = math.radians(float(lon2))
        d_lat = lat2r - lat1r
        d_lon = lon2r - lon1r
        a = math.sin(d_lat / 2.0) ** 2 + math.cos(lat1r) * math.cos(lat2r) * math.sin(d_lon / 2.0) ** 2
        return 6371.0 * (2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a))))
    except Exception:
        return float('inf')


def _nearest_coverage_box(store: Any, lat: float, lon: float) -> tuple[tuple[float, float, float, float] | None, float]:
    best: tuple[float, float, float, float] | None = None
    best_d = float('inf')
    for b in _store_coverage_boxes(store):
        d = _haversine_km(float(lat), float(lon), min(max(float(lat), b[0]), b[1]), min(max(float(lon), b[2]), b[3]))
        if d < best_d:
            best, best_d = b, d
    return best, best_d


def _distance_point_to_bbox_km(store: Any, lat: float, lon: float) -> float:
    return _nearest_coverage_box(store, lat, lon)[1]


def _resolve_offline_store_for_year(year: int | None, *, point: tuple[float, float] | None = None, bounds: tuple[float, float, float, float] | None = None) -> Optional[Any]:
    primary = _get_offline_store_for_year(year)
    explicit_candidates: list[Any] = []
    try:
        if year is not None:
            y = int(year)
            cache_dir = BASE_DIR / 'cache'
            explicit_candidates.extend([
                _get_offline_store_for_path(cache_dir / f'offline_weather_{y}.sqlite'),
                _get_offline_store_for_path(cache_dir / f'offline_weather_{y}_wide.sqlite'),
                _get_offline_store_for_path(cache_dir / 'offline_weather.sqlite'),
            ])
    except Exception:
        pass
    fallback = _get_offline_store()
    candidates: list[Any] = []
    seen: set[int] = set()
    for store in [primary, *explicit_candidates, fallback]:
        if store is None:
            continue
        try:
            key = id(store)
        except Exception:
            key = 0
        if key in seen:
            continue
        seen.add(key)
        if year is not None and not _store_supports_year(store, int(year)):
            continue
        candidates.append(store)

    if point is not None:
      for store in candidates:
          if _store_covers_point(store, float(point[0]), float(point[1])):
              return store
    if bounds is not None:
      for store in candidates:
          if _store_intersects_bbox(store, *bounds):
              return store
    return candidates[0] if candidates else None


def _tile_id_for_point_or_edge(store: Any, lat: float, lon: float, *, max_distance_km: float = 1400.0) -> str | None:
    try:
        tile_id = store._tile_id_for_point(float(lat), float(lon))  # type: ignore[attr-defined]
    except Exception:
        tile_id = None
    if tile_id:
        return str(tile_id)
    # Clamp into the covered areas, nearest first (a store can cover several, e.g.
    # Europe and Africa); a point just outside keeps using an area's edge tile.
    try:
        cfg = getattr(store, 'cfg', None)
        tile_km = float(getattr(cfg, 'tile_km', 50.0)) if cfg is not None else 50.0
    except Exception:
        tile_km = 50.0
    step_lat = max(1e-6, float(tile_km) / 111.32)
    boxes = []
    for b in _store_coverage_boxes(store):
        d = _haversine_km(float(lat), float(lon), min(max(float(lat), b[0]), b[1]), min(max(float(lon), b[2]), b[3]))
        boxes.append((d, b))
    for dist_km, (lat_min, lat_max, lon_min, lon_max) in sorted(boxes):
        if dist_km > float(max_distance_km):
            break
        inner_lat_min = min(lat_max, lat_min + 0.5 * step_lat)
        inner_lat_max = max(lat_min, lat_max - 0.5 * step_lat)
        clamped_lat = min(max(float(lat), inner_lat_min), inner_lat_max)
        c = max(0.05, math.cos(math.radians(clamped_lat)))
        step_lon = max(1e-6, float(tile_km) / (111.32 * c))
        inner_lon_min = min(lon_max, lon_min + 0.5 * step_lon)
        inner_lon_max = max(lon_min, lon_max - 0.5 * step_lon)
        clamped_lon = min(max(float(lon), inner_lon_min), inner_lon_max)
        try:
            tile_id = store._tile_id_for_point(clamped_lat, clamped_lon)  # type: ignore[attr-defined]
        except Exception:
            tile_id = None
        if tile_id:
            return str(tile_id)
    return None


def _store_tile_km(store: Any) -> float:
    try:
        return float(getattr(getattr(store, 'cfg', None), 'tile_km', 50.0) or 50.0)
    except Exception:
        return 50.0


def _row_layouts(store: Any, index: Any, row: int, tile_km: float) -> list[dict[str, Any]]:
    """Grid layouts of one tile row, in the map overlay's order of preference.

    The yearly databases hold tiles of two column layouts (origins about -11 deg and
    -28 deg) under the same r{row}_c{col} naming, sometimes both in one row (2023).
    Each layout is identified by the column origin its centres imply, exactly as
    _makeTileMap in map.js does, and the layouts are ordered by descending origin,
    the map's tie-break, so the panel and the map always pick the same layout.
    """
    cache = getattr(store, '_wm_row_layouts', None)
    if not isinstance(cache, dict) or getattr(store, '_wm_row_layouts_index', None) is not index:
        # A reloaded tile index (tiles appended by the offline builder) starts a new cache.
        cache = {}
        try:
            setattr(store, '_wm_row_layouts', cache)
            setattr(store, '_wm_row_layouts_index', index)
        except Exception:
            pass
    if row in cache:
        return cache[row]
    layouts: list[dict[str, Any]] = []
    lst = index.get(int(row)) if isinstance(index, dict) else None
    for c_lon, c_lat, tid in (lst or []):
        try:
            col = int(str(tid).rsplit('_c', 1)[1])
        except Exception:
            continue
        step = float(tile_km) / (111.32 * max(0.05, math.cos(math.radians(float(c_lat)))))
        origin = float(c_lon) - (col + 0.5) * step
        g = next((g for g in layouts if abs(g['origin'] - origin) < 0.05 * g['step']), None)
        if g is None:
            g = {'origin': origin, 'step': step, 'cols': {}}
            layouts.append(g)
        g['cols'][col] = (str(tid), float(c_lat), float(c_lon))
    layouts.sort(key=lambda g: -g['origin'])
    cache[row] = layouts
    return layouts


def _interpolation_tiles(store: Any, lat: float, lon: float) -> list[tuple[str, float, float, float]] | None:
    """Tiles and weights for a point value interpolated exactly like the Explore map overlay.

    Same scheme as _sampleInterpolated in map.js: per grid row the two tile centres of
    one column layout bracketing the longitude (linear in longitude; a layout with both
    neighbours is preferred, ties go to the layout with the larger origin), then the two
    rows around the latitude (linear in latitude). A clicked point therefore shows the
    value the map draws there, and moving it a few hundred metres never jumps to another
    tile. Missing neighbours (coverage edge, gaps) drop out and the remaining weights are
    renormalised. Returns [(tile_id, weight, tile_lat, tile_lon)] or None when the store
    has no tile index (callers then use the nearest tile).
    """
    try:
        cfg = getattr(store, 'cfg', None)
        load = getattr(store, '_load_tile_index', None)
        if cfg is None or load is None:
            return None
        index = getattr(store, '_tile_index', None)
        if index is None:
            index = load()
        lat_min = float(getattr(cfg, 'grid_origin_lat', cfg.bbox[0]))
        tile_km = float(getattr(cfg, 'tile_km', 50.0) or 50.0)
    except Exception:
        return None
    step_lat = tile_km / 111.32
    fr = (float(lat) - lat_min) / step_lat - 0.5
    row0 = int(math.floor(fr))
    t_lat = fr - row0
    if row0 not in index and (row0 + 1) not in index:
        # Rows may have been appended since the index was loaded (background download).
        refresh_s = float(getattr(store, 'TILE_INDEX_REFRESH_S', 60.0))
        if time.monotonic() - float(getattr(store, '_tile_index_loaded_at', 0.0) or 0.0) > refresh_s:
            try:
                index = load()
            except Exception:
                pass

    def row_parts(row: int) -> list[tuple[str, float, float, float]]:
        best = None
        best_dist = math.inf
        for g in _row_layouts(store, index, row, tile_km):
            fc = (float(lon) - g['origin']) / g['step'] - 0.5
            col0 = int(math.floor(fc))
            t_lon = fc - col0
            q0 = g['cols'].get(col0)
            q1 = g['cols'].get(col0 + 1)
            if q0 is None and q1 is None:
                continue
            dist = 0.0 if (q0 is not None and q1 is not None) else (t_lon if q0 is not None else 1.0 - t_lon)
            if dist < best_dist:
                best_dist = dist
                best = (q0, q1, t_lon)
        if best is None:
            return []
        q0, q1, t_lon = best
        if q0 is not None and q1 is not None:
            return [(q0[0], 1.0 - t_lon, q0[1], q0[2]), (q1[0], t_lon, q1[1], q1[2])]
        one = q0 or q1
        return [(one[0], 1.0, one[1], one[2])]

    parts: list[tuple[str, float, float, float]] = []
    for row, w_row in ((row0, 1.0 - t_lat), (row0 + 1, t_lat)):
        rp = row_parts(row)
        if not rp:
            continue
        parts.extend((tid, w * w_row, tlat, tlon) for tid, w, tlat, tlon in rp)
    parts = [p for p in parts if p[1] > 1e-9]
    total = sum(p[1] for p in parts)
    if not parts or total <= 0:
        return None
    merged: dict[str, list[float]] = {}
    for tid, w, tlat, tlon in parts:
        acc = merged.setdefault(tid, [0.0, tlat, tlon])
        acc[0] += w / total
    return [(tid, v[0], v[1], v[2]) for tid, v in sorted(merged.items(), key=lambda kv: -kv[1][0])]


_BLEND_SCALAR_FIELDS = (
    ('temp_day_median', 'samples_day_means'),
    ('temp_day_p25', 'samples_day_hours'),
    ('temp_day_p75', 'samples_day_hours'),
    ('precipitation_mm', 'samples_rain'),
    ('wind_speed_ms', 'samples_wind'),
)
_BLEND_SAMPLE_FIELDS = ('samples_daily', 'samples_rain', 'samples_wind', 'samples_day_means', 'samples_day_hours')


def _blend_climatology_rows(parts: list[tuple[list[dict[str, Any]], float]]) -> list[dict[str, Any]]:
    """Weighted per-day combination of several tiles' climatology rows.

    Scalars are weighted means over the tiles that have data for that day; the wind
    direction is the direction of the weighted mean wind vector (speed x direction),
    i.e. the wind field is interpolated as u/v components. Placeholder leap rows of a
    tile never contribute.
    """
    parts = [(rows, float(w)) for rows, w in parts if rows and w > 0]
    if not parts:
        return []
    if len(parts) == 1:
        return parts[0][0]
    maps = [(_group_rows_by_month_day(rows), w) for rows, w in parts]
    keys = sorted({k for m, _w in maps for k in m.keys()})
    out: list[dict[str, Any]] = []
    for key in keys:
        present = [(m[key], w) for m, w in maps if key in m]
        real = [
            (row, w) for row, w in present
            if not _is_placeholder_leap_row(
                key[0], key[1],
                samples_daily=row.get('samples_daily'), samples_rain=row.get('samples_rain'),
                samples_wind=row.get('samples_wind'), temp_day_median=row.get('temp_day_median'),
                precipitation_mm=row.get('precipitation_mm'), wind_speed_ms=row.get('wind_speed_ms'),
            )
        ]
        if not real:
            out.append(dict(present[0][0]))
            continue
        item: dict[str, Any] = {'month': int(key[0]), 'day': int(key[1])}
        for field, samples_key in _BLEND_SCALAR_FIELDS:
            vals = [(float(r[field]), w) for r, w in real if r.get(field) is not None and int(r.get(samples_key) or 0) > 0]
            sw = sum(w for _v, w in vals)
            item[field] = (sum(v * w for v, w in vals) / sw) if sw > 0 else None
        u = v = 0.0
        sw = 0.0
        for r, w in real:
            if int(r.get('samples_wind') or 0) <= 0 or r.get('wind_dir_deg') is None or r.get('wind_speed_ms') is None:
                continue
            rad = math.radians(float(r['wind_dir_deg']))
            spd = max(0.0, float(r['wind_speed_ms']))
            u += w * spd * math.sin(rad)
            v += w * spd * math.cos(rad)
            sw += w
        item['wind_dir_deg'] = (math.degrees(math.atan2(u, v)) % 360.0) if sw > 0 and math.hypot(u, v) > 1e-9 else (
            next((float(r['wind_dir_deg']) for r, _w in real if r.get('wind_dir_deg') is not None), None))
        for sk in _BLEND_SAMPLE_FIELDS:
            item[sk] = max(int(r.get(sk) or 0) for r, _w in real)
        out.append(item)
    return out


def _stores_union_bbox(stores: list[tuple[int, Any]]) -> tuple[float, float, float, float] | None:
    lat_min = None
    lat_max = None
    lon_min = None
    lon_max = None
    for _year, store in stores or []:
        bbox = _store_bbox(store)
        if bbox is None:
            continue
        b_lat_min, b_lat_max, b_lon_min, b_lon_max = bbox
        lat_min = b_lat_min if lat_min is None else min(lat_min, b_lat_min)
        lat_max = b_lat_max if lat_max is None else max(lat_max, b_lat_max)
        lon_min = b_lon_min if lon_min is None else min(lon_min, b_lon_min)
        lon_max = b_lon_max if lon_max is None else max(lon_max, b_lon_max)
    if None in (lat_min, lat_max, lon_min, lon_max):
        return None
    return (float(lat_min), float(lat_max), float(lon_min), float(lon_max))


def _parse_mmdd_or_date(raw: str) -> tuple[int, int]:
    s = str(raw).strip()
    if len(s) == 10 and s[4] == '-' and s[7] == '-':
        d = _dt.date.fromisoformat(s)
        return int(d.month), int(d.day)
    if len(s) == 5 and s[2] == '-':
        m, d = s.split('-', 1)
        return int(m), int(d)
    raise ValueError('Invalid date; expected YYYY-MM-DD or MM-DD')


def _parse_years_csv(raw: str | None) -> list[int]:
    if raw is None:
        return []
    out: list[int] = []
    for part in str(raw).split(','):
        s = str(part).strip()
        if not s:
            continue
        try:
            y = int(s)
        except Exception:
            continue
        if 1900 <= y <= 2200:
            out.append(int(y))
    seen: set[int] = set()
    uniq: list[int] = []
    for y in out:
        if y in seen:
            continue
        seen.add(y)
        uniq.append(y)
    return uniq


def _normalize_requested_years(
    *,
    years_selected: list[int] | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
) -> list[int]:
    out: list[int] = []
    seen: set[int] = set()

    for value in years_selected or []:
        try:
            year = int(value)
        except Exception:
            continue
        if year in seen:
            continue
        seen.add(year)
        out.append(year)

    if out:
        return out

    try:
        if start_year is not None and end_year is not None:
            ys = int(min(start_year, end_year))
            ye = int(max(start_year, end_year))
            for year in range(ys, ye + 1):
                out.append(int(year))
    except Exception:
        return []
    return out


def _normalize_climate_mode(raw: str | None) -> str:
    return 'full_day'


def _parse_active_hours(raw: Any) -> tuple[int, int]:
    txt = str(raw or '').strip()
    try:
        if '-' in txt:
            lhs, rhs = txt.split('-', 1)
            start_hour = int(lhs.strip())
            end_hour = int(rhs.strip())
        else:
            start_hour = 10
            end_hour = 18
    except Exception:
        start_hour = 10
        end_hour = 18
    start_hour = max(0, min(23, int(start_hour)))
    end_hour = max(0, min(23, int(end_hour)))
    if end_hour < start_hour:
        start_hour, end_hour = end_hour, start_hour
    if end_hour <= start_hour:
        end_hour = min(23, start_hour + 1)
    return start_hour, end_hour


def _opt_float_arg(name: str) -> float | None:
    v = request.args.get(name)
    if v is None or str(v).strip() == '':
        return None
    try:
        return float(v)
    except Exception:
        return None


def _finite_float(value: Any) -> float | None:
    try:
        x = float(value)
    except Exception:
        return None
    return x if math.isfinite(x) else None


def _percentile(values: list[float], q: float) -> float | None:
    xs = sorted(v for v in values if math.isfinite(v))
    if not xs:
        return None
    if len(xs) == 1:
        return float(xs[0])
    qq = max(0.0, min(100.0, float(q))) / 100.0
    pos = qq * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(xs[lo])
    frac = pos - lo
    return float(xs[lo] + (xs[hi] - xs[lo]) * frac)


def _median_value(values: list[float]) -> float | None:
    return _percentile(values, 50.0)


def _mean_value(values: list[float]) -> float | None:
    xs = [v for v in values if math.isfinite(v)]
    if not xs:
        return None
    return float(sum(xs) / len(xs))


def _circular_mean_deg(values: list[float]) -> float | None:
    xs = [v for v in values if math.isfinite(v)]
    if not xs:
        return None
    sum_cos = 0.0
    sum_sin = 0.0
    for deg in xs:
        rad = math.radians(float(deg))
        sum_cos += math.cos(rad)
        sum_sin += math.sin(rad)
    if abs(sum_cos) < 1e-12 and abs(sum_sin) < 1e-12:
        return None
    out = math.degrees(math.atan2(sum_sin, sum_cos))
    if out < 0:
        out += 360.0
    return float(out)


def _lookup_tile_center(store: Any, tile_id: str) -> tuple[float | None, float | None]:
    try:
        lock = getattr(store, '_lock', None)
        conn = getattr(store, '_conn', None)
        if conn is None:
            return (None, None)
        sql = 'SELECT lat, lon FROM tiles WHERE tile_id = ? LIMIT 1'
        if lock is None:
            row = conn.execute(sql, (str(tile_id),)).fetchone()
        else:
            with lock:
                row = conn.execute(sql, (str(tile_id),)).fetchone()
        if not row:
            return (None, None)
        return (_finite_float(row[0]), _finite_float(row[1]))
    except Exception:
        return (None, None)


_OFFLINE_YEAR_DB_RE = re.compile(r'^offline_weather_(\d{4})\.sqlite$')
_OFFLINE_REFERENCE_YEARS_CACHE_LOCK = threading.Lock()
_OFFLINE_REFERENCE_YEARS_CACHE: dict[
    tuple[tuple[int, str, int, int, int], ...],
    tuple[list[int], list[dict[str, Any]]],
] = {}
_OFFLINE_REFERENCE_YEARS_CACHE_IN_FLIGHT: set[tuple[tuple[int, str, int, int, int], ...]] = set()
_OFFLINE_REFERENCE_YEARS_CACHE_COND = threading.Condition(_OFFLINE_REFERENCE_YEARS_CACHE_LOCK)


def _discover_offline_year_databases() -> dict[int, Path]:
    out: dict[int, Path] = {}
    cache_dir = BASE_DIR / 'cache'
    try:
        for entry in cache_dir.glob('offline_weather_*.sqlite'):
            m = _OFFLINE_YEAR_DB_RE.match(entry.name)
            if not m:
                continue
            year = int(m.group(1))
            out[year] = entry
    except Exception:
        return {}
    return out


def _is_placeholder_leap_row(
    month: int,
    day: int,
    *,
    samples_daily: Any = None,
    samples_rain: Any = None,
    samples_wind: Any = None,
    temp_day_median: Any = None,
    precipitation_mm: Any = None,
    wind_speed_ms: Any = None,
) -> bool:
    if int(month) != 2 or int(day) != 29:
        return False
    return (
        int(samples_daily or 0) <= 0
        and int(samples_rain or 0) <= 0
        and int(samples_wind or 0) <= 0
        and temp_day_median is None
        and precipitation_mm is None
        and wind_speed_ms is None
    )


def _evaluate_offline_year_database(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        'path': str(path),
        'year': None,
        'exists': bool(path.exists()),
        'complete': False,
        'reason': 'unknown',
        'total_tiles': 0,
        'done_tiles': 0,
        'error_tiles': 0,
        'usable_tiles': 0,
        'min_usable_rows_per_tile': 0,
        'max_usable_rows_per_tile': 0,
        'distinct_usable_mmdd': 0,
        'usable_row_count': 0,
    }
    m = _OFFLINE_YEAR_DB_RE.match(path.name)
    if m:
        result['year'] = int(m.group(1))
    if not path.exists():
        result['reason'] = 'database-missing'
        return result

    try:
        conn = sqlite3.connect(str(path))
    except Exception as e:
        result['reason'] = f'open-failed:{e}'
        return result

    try:
        cur = conn.cursor()
        table_names = {str(r[0]) for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'climatology' not in table_names or 'tiles' not in table_names:
            result['reason'] = 'required-tables-missing'
            return result

        result['total_tiles'] = int(cur.execute('SELECT COUNT(*) FROM tiles').fetchone()[0] or 0)
        if 'build_state' in table_names:
            result['done_tiles'] = int(cur.execute("SELECT COUNT(*) FROM build_state WHERE status='done'").fetchone()[0] or 0)
            result['error_tiles'] = int(cur.execute("SELECT COUNT(*) FROM build_state WHERE status='error'").fetchone()[0] or 0)
        else:
            result['done_tiles'] = result['total_tiles']
            result['error_tiles'] = 0

        usable_where = """
            NOT (
              month = 2 AND day = 29
              AND COALESCE(samples_daily, 0) <= 0
              AND COALESCE(samples_rain, 0) <= 0
              AND COALESCE(samples_wind, 0) <= 0
              AND temp_day_median IS NULL
              AND precipitation_mm IS NULL
              AND wind_speed_ms IS NULL
            ) AND (
              COALESCE(samples_daily, 0) > 0
              OR COALESCE(samples_rain, 0) > 0
              OR COALESCE(samples_wind, 0) > 0
              OR temp_day_median IS NOT NULL
              OR precipitation_mm IS NOT NULL
              OR wind_speed_ms IS NOT NULL
            )
        """
        # One pass over the usable rows per tile gives row count, tile count and the
        # per-tile minimum/maximum (previously three separate full-table scans).
        per_tile = cur.execute(
            f"""
            SELECT COUNT(*), SUM(c), MIN(c), MAX(c)
            FROM (
              SELECT tile_id, COUNT(*) AS c
              FROM climatology
              WHERE {usable_where}
              GROUP BY tile_id
            )
            """
        ).fetchone()
        result['usable_tiles'] = int(per_tile[0] or 0) if per_tile else 0
        result['usable_row_count'] = int(per_tile[1] or 0) if per_tile else 0
        result['min_usable_rows_per_tile'] = int(per_tile[2] or 0) if per_tile else 0
        result['max_usable_rows_per_tile'] = int(per_tile[3] or 0) if per_tile else 0
        result['distinct_usable_mmdd'] = int(cur.execute(f'SELECT COUNT(DISTINCT printf("%02d-%02d", month, day)) FROM climatology WHERE {usable_where}').fetchone()[0] or 0)

        complete = (
            result['total_tiles'] > 0
            and result['usable_tiles'] == result['total_tiles']
            and result['min_usable_rows_per_tile'] >= 365
            and result['distinct_usable_mmdd'] >= 365
            and result['error_tiles'] == 0
        )
        result['complete'] = bool(complete)
        result['reason'] = 'complete' if complete else 'incomplete'
        return result
    except Exception as e:
        result['reason'] = f'evaluation-failed:{e}'
        return result
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _resolve_complete_reference_years(reference_year_count: int = 3) -> tuple[list[int], list[dict[str, Any]]]:
    wanted = int(reference_year_count)
    if wanted < 1:
        wanted = 1
    year_paths = _discover_offline_year_databases()
    signature_parts: list[tuple[int, str, int, int, int]] = []
    for year, path in sorted(year_paths.items()):
        try:
            st = path.stat()
            signature_parts.append((
                int(year),
                str(path),
                int(getattr(st, 'st_mtime_ns', int(st.st_mtime * 1_000_000_000))),
                int(getattr(st, 'st_ctime_ns', int(st.st_ctime * 1_000_000_000))),
                int(st.st_size),
            ))
        except Exception:
            signature_parts.append((int(year), str(path), 0, 0, 0))
    signature = tuple(signature_parts)
    with _OFFLINE_REFERENCE_YEARS_CACHE_COND:
        while signature in _OFFLINE_REFERENCE_YEARS_CACHE_IN_FLIGHT and signature not in _OFFLINE_REFERENCE_YEARS_CACHE:
            _OFFLINE_REFERENCE_YEARS_CACHE_COND.wait(timeout=0.1)
        cached = _OFFLINE_REFERENCE_YEARS_CACHE.get(signature)
        if cached is not None:
            complete_years_cached, audits_cached = cached
            years_selected = complete_years_cached[:wanted] if len(complete_years_cached) >= wanted else []
            return (list(years_selected), [dict(a) for a in audits_cached])
        _OFFLINE_REFERENCE_YEARS_CACHE_IN_FLIGHT.add(signature)

    try:
        audits: list[dict[str, Any]] = []
        for year, path in sorted(year_paths.items()):
            audit = _evaluate_offline_year_database(path)
            audit['year'] = int(year)
            audits.append(audit)
        complete_years = sorted(
            [int(a.get('year')) for a in audits if a.get('complete') and a.get('year') is not None],
            reverse=True,
        )
        with _OFFLINE_REFERENCE_YEARS_CACHE_COND:
            _OFFLINE_REFERENCE_YEARS_CACHE[signature] = (list(complete_years), [dict(a) for a in audits])
            _OFFLINE_REFERENCE_YEARS_CACHE_IN_FLIGHT.discard(signature)
            _OFFLINE_REFERENCE_YEARS_CACHE_COND.notify_all()
        years_selected = complete_years[:wanted] if len(complete_years) >= wanted else []
        return (years_selected, audits)
    except Exception:
        with _OFFLINE_REFERENCE_YEARS_CACHE_COND:
            _OFFLINE_REFERENCE_YEARS_CACHE_IN_FLIGHT.discard(signature)
            _OFFLINE_REFERENCE_YEARS_CACHE_COND.notify_all()
        raise


def _start_reference_year_warmup(reference_year_count: int = 3) -> threading.Thread:
    """Audit the offline year databases in the background after server start.

    The audit reads every yearly database completely (about 20 s on a cold disk
    cache) and is cached in memory only, so without warm-up the first Explore
    climate-profile request after each start pays for it. A request arriving while
    the warm-up runs waits for it (in-flight handling in
    _resolve_complete_reference_years) instead of repeating the work.
    """
    def run() -> None:
        try:
            _resolve_complete_reference_years(reference_year_count)
        except Exception:
            app.logger.exception('Offline reference-year warm-up failed')

    thread = threading.Thread(target=run, name='offline-reference-year-warmup', daemon=True)
    thread.start()
    return thread


def _start_period_arrays_warmup() -> threading.Thread:
    """Build the Explore period arrays of every yearly database in the background.

    One-time work per database (~10-15 s each, derived files next to the databases,
    see period_arrays.py); afterwards an Explore period switch takes well under a
    second instead of up to a minute. Requests arriving earlier use the SQL path.
    """
    def run() -> None:
        try:
            import re
            import period_arrays
            stores = []
            seen: set[int] = set()
            for p in sorted((BASE_DIR / 'cache').glob('offline_weather_*.sqlite'), reverse=True):
                m = re.fullmatch(r'offline_weather_(\d{4})\.sqlite', p.name)
                if not m:
                    continue
                st = _resolve_offline_store_for_year(int(m.group(1)))
                if st is not None and id(st) not in seen:
                    seen.add(id(st))
                    stores.append(st)
            period_arrays.ensure_async(stores)
        except Exception:
            app.logger.exception('Explore period arrays warm-up failed')

    thread = threading.Thread(target=run, name='period-arrays-warmup', daemon=True)
    thread.start()
    return thread


def _store_has_tile(store: Any, tile_id: str) -> bool:
    try:
        cfg = getattr(store, 'cfg', None)
        db_path = getattr(cfg, 'db_path', None) if cfg is not None else None
        if db_path is None:
            return False
        sql = 'SELECT 1 FROM tiles WHERE tile_id = ? LIMIT 1'
        conn = sqlite3.connect(
            f'file:{db_path}?mode=ro',
            uri=True,
            check_same_thread=False,
            timeout=30.0,
        )
        try:
            try:
                conn.execute('PRAGMA query_only = ON')
            except Exception:
                pass
            row = conn.execute(sql, (str(tile_id),)).fetchone()
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return bool(row)
    except Exception:
        return False


def _fetch_tile_climatology_rows(store: Any, tile_id: str) -> list[dict[str, Any]]:
    sql = """
        SELECT
          month,
          day,
          temp_day_median,
          temp_day_p25,
          temp_day_p75,
          precipitation_mm,
          wind_speed_ms,
          wind_dir_deg,
          samples_daily,
          samples_rain,
          samples_wind,
          samples_day_means,
          samples_day_hours
        FROM climatology
        WHERE tile_id = ?
        ORDER BY month, day
    """
    try:
        cfg = getattr(store, 'cfg', None)
        db_path = getattr(cfg, 'db_path', None) if cfg is not None else None
        if db_path is None:
            return []
        conn = sqlite3.connect(
            f'file:{db_path}?mode=ro',
            uri=True,
            check_same_thread=False,
            timeout=30.0,
        )
        try:
            try:
                conn.execute('PRAGMA query_only = ON')
            except Exception:
                pass
            rows = conn.execute(sql, (str(tile_id),)).fetchall()
        finally:
            try:
                conn.close()
            except Exception:
                pass
        out: list[dict[str, Any]] = []
        for row in rows:
            month = int(row[0])
            day = int(row[1])
            item = {
                'month': month,
                'day': day,
                'temp_day_median': _finite_float(row[2]),
                'temp_day_p25': _finite_float(row[3]),
                'temp_day_p75': _finite_float(row[4]),
                'precipitation_mm': _finite_float(row[5]),
                'wind_speed_ms': _finite_float(row[6]),
                'wind_dir_deg': _finite_float(row[7]),
                'samples_daily': int(row[8] or 0),
                'samples_rain': int(row[9] or 0),
                'samples_wind': int(row[10] or 0),
                'samples_day_means': int(row[11] or 0),
                'samples_day_hours': int(row[12] or 0),
            }
            out.append(item)
        return out
    except Exception:
        return []


def _month_third_periods(year: int, month: int) -> list[tuple[str, int, int]]:
    last_day = int(calendar.monthrange(int(year), int(month))[1])
    return [
        ('early', 1, min(10, last_day)),
        ('mid', 11, min(20, last_day)),
        ('late', 21, last_day),
    ]


def _group_rows_by_month_day(rows: list[dict[str, Any]]) -> dict[tuple[int, int], dict[str, Any]]:
    out: dict[tuple[int, int], dict[str, Any]] = {}
    for row in rows:
        try:
            key = (int(row.get('month')), int(row.get('day')))
        except Exception:
            continue
        out[key] = row
    return out


def _aggregate_temperature_thirds(rows_by_year: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    months: list[dict[str, Any]] = []
    for month in range(1, 13):
        period_records: list[dict[str, Any]] = []
        for period_index, (period_name, day_start, day_end) in enumerate(_month_third_periods(2024, month), start=1):
            year_mean_values: list[float] = []
            year_p25_values: list[float] = []
            year_p75_values: list[float] = []
            valid_days_mean = 0
            valid_days_p25 = 0
            valid_days_p75 = 0
            valid_years_mean = 0
            valid_years_p25 = 0
            valid_years_p75 = 0
            represented_years: list[int] = []

            for year in sorted(rows_by_year.keys()):
                rows_map = _group_rows_by_month_day(rows_by_year.get(year) or [])
                mean_days: list[float] = []
                p25_days: list[float] = []
                p75_days: list[float] = []
                for day in range(int(day_start), int(day_end) + 1):
                    row = rows_map.get((month, day))
                    if not row:
                        continue
                    if _is_placeholder_leap_row(
                        month,
                        day,
                        samples_daily=row.get('samples_daily'),
                        samples_rain=row.get('samples_rain'),
                        samples_wind=row.get('samples_wind'),
                        temp_day_median=row.get('temp_day_median'),
                        precipitation_mm=row.get('precipitation_mm'),
                        wind_speed_ms=row.get('wind_speed_ms'),
                    ):
                        continue
                    if int(row.get('samples_day_means') or 0) > 0 and row.get('temp_day_median') is not None:
                        mean_days.append(float(row['temp_day_median']))
                    if int(row.get('samples_day_hours') or 0) > 0 and row.get('temp_day_p25') is not None:
                        p25_days.append(float(row['temp_day_p25']))
                    if int(row.get('samples_day_hours') or 0) > 0 and row.get('temp_day_p75') is not None:
                        p75_days.append(float(row['temp_day_p75']))

                year_had_data = False
                if mean_days:
                    valid_years_mean += 1
                    valid_days_mean += len(mean_days)
                    year_mean_values.append(float(sum(mean_days) / len(mean_days)))
                    year_had_data = True
                if p25_days:
                    valid_years_p25 += 1
                    valid_days_p25 += len(p25_days)
                    year_p25_values.append(float(sum(p25_days) / len(p25_days)))
                    year_had_data = True
                if p75_days:
                    valid_years_p75 += 1
                    valid_days_p75 += len(p75_days)
                    year_p75_values.append(float(sum(p75_days) / len(p75_days)))
                    year_had_data = True
                if year_had_data:
                    represented_years.append(int(year))

            period_records.append({
                'period_index': int(period_index),
                'period': str(period_name),
                'day_start': int(day_start),
                'day_end': int(day_end),
                'mean_c': _mean_value(year_mean_values),
                'p25_c': _mean_value(year_p25_values),
                'p75_c': _mean_value(year_p75_values),
                'valid_years': int(valid_years_mean),
                'valid_days': int(valid_days_mean),
                'valid_years_p25': int(valid_years_p25),
                'valid_days_p25': int(valid_days_p25),
                'valid_years_p75': int(valid_years_p75),
                'valid_days_p75': int(valid_days_p75),
                'represented_years': represented_years,
            })
        months.append({
            'month': int(month),
            'periods': period_records,
        })
    return months


def _aggregate_precipitation_thirds(rows_by_year: dict[int, list[dict[str, Any]]]) -> dict[str, Any]:
    months: list[dict[str, Any]] = []
    annual_total_mm = 0.0
    annual_has_gap = False
    for month in range(1, 13):
        periods: list[dict[str, Any]] = []
        monthly_total = 0.0
        monthly_has_gap = False
        for period_index, (period_name, day_start, day_end) in enumerate(_month_third_periods(2024, month), start=1):
            year_period_sums: list[float] = []
            valid_days = 0
            represented_years: list[int] = []
            for year in sorted(rows_by_year.keys()):
                rows_map = _group_rows_by_month_day(rows_by_year.get(year) or [])
                vals: list[float] = []
                for day in range(int(day_start), int(day_end) + 1):
                    row = rows_map.get((month, day))
                    if not row:
                        continue
                    if _is_placeholder_leap_row(
                        month,
                        day,
                        samples_daily=row.get('samples_daily'),
                        samples_rain=row.get('samples_rain'),
                        samples_wind=row.get('samples_wind'),
                        temp_day_median=row.get('temp_day_median'),
                        precipitation_mm=row.get('precipitation_mm'),
                        wind_speed_ms=row.get('wind_speed_ms'),
                    ):
                        continue
                    if int(row.get('samples_rain') or 0) > 0 and row.get('precipitation_mm') is not None:
                        vals.append(max(0.0, float(row['precipitation_mm'])))
                if vals:
                    year_period_sums.append(float(sum(vals)))
                    valid_days += len(vals)
                    represented_years.append(int(year))
            period_mm = _mean_value(year_period_sums)
            if period_mm is None:
                monthly_has_gap = True
            else:
                monthly_total += float(period_mm)
            periods.append({
                'period_index': int(period_index),
                'period': str(period_name),
                'day_start': int(day_start),
                'day_end': int(day_end),
                'period_mm': period_mm,
                'valid_years': int(len(year_period_sums)),
                'valid_days': int(valid_days),
                'represented_years': represented_years,
            })

        month_total_mm = None if monthly_has_gap else float(monthly_total)
        if month_total_mm is None:
            annual_has_gap = True
        else:
            annual_total_mm += month_total_mm
        months.append({
            'month': int(month),
            'periods': periods,
            'monthly_total_mm': month_total_mm,
        })
    return {
        'months': months,
        'annual_total_mm': None if annual_has_gap else float(annual_total_mm),
    }


def _sector_index_16(direction_deg: float) -> int:
    deg = float(direction_deg) % 360.0
    return int(((deg + 11.25) % 360.0) // 22.5)


def _aggregate_wind_monthly_roses(rows_by_year: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    sector_labels = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW']
    speed_classes = [
        {'key': '0.5-<2', 'label': '0.5–<2 m/s', 'min_ms': 0.5, 'max_ms': 2.0},
        {'key': '2-<5', 'label': '2–<5 m/s', 'min_ms': 2.0, 'max_ms': 5.0},
        {'key': '5-<8', 'label': '5–<8 m/s', 'min_ms': 5.0, 'max_ms': 8.0},
        {'key': '>=8', 'label': '>=8 m/s', 'min_ms': 8.0, 'max_ms': None},
    ]

    out: list[dict[str, Any]] = []
    for month in range(1, 13):
        sectors = [{'count': 0, 'speed_counts': [0, 0, 0, 0]} for _ in range(16)]
        # Dominant directions with the classifier of the map wind roses (wind_modes.py),
        # fed with the same daily observations (calm days included, as on the map).
        modes_acc = _WindRoseAccumulator()
        total_valid = 0
        calm_count = 0
        represented_years: set[int] = set()

        for year in sorted(rows_by_year.keys()):
            rows_map = _group_rows_by_month_day(rows_by_year.get(year) or [])
            for day in range(1, 32):
                row = rows_map.get((month, day))
                if not row:
                    continue
                if _is_placeholder_leap_row(
                    month,
                    day,
                    samples_daily=row.get('samples_daily'),
                    samples_rain=row.get('samples_rain'),
                    samples_wind=row.get('samples_wind'),
                    temp_day_median=row.get('temp_day_median'),
                    precipitation_mm=row.get('precipitation_mm'),
                    wind_speed_ms=row.get('wind_speed_ms'),
                ):
                    continue
                if int(row.get('samples_wind') or 0) <= 0:
                    continue
                speed = row.get('wind_speed_ms')
                direction = row.get('wind_dir_deg')
                if speed is None:
                    continue
                speed_f = float(speed)
                if direction is not None:
                    modes_acc.add('m', direction, speed_f)
                if speed_f < 0.5:
                    total_valid += 1
                    represented_years.add(int(year))
                    calm_count += 1
                    continue
                if direction is None:
                    continue
                total_valid += 1
                represented_years.add(int(year))
                sector = _sector_index_16(float(direction))
                sectors[sector]['count'] += 1
                if speed_f < 2.0:
                    speed_idx = 0
                elif speed_f < 5.0:
                    speed_idx = 1
                elif speed_f < 8.0:
                    speed_idx = 2
                else:
                    speed_idx = 3
                sectors[sector]['speed_counts'][speed_idx] += 1

        sector_rows: list[dict[str, Any]] = []
        for idx in range(16):
            start_deg = (idx * 22.5 - 11.25) % 360.0
            end_deg = (idx * 22.5 + 11.25) % 360.0
            sector_count = int(sectors[idx]['count'])
            class_rows: list[dict[str, Any]] = []
            for sidx, cls in enumerate(speed_classes):
                class_count = int(sectors[idx]['speed_counts'][sidx])
                class_rows.append({
                    'key': cls['key'],
                    'label': cls['label'],
                    'min_ms': cls['min_ms'],
                    'max_ms': cls['max_ms'],
                    'count': class_count,
                    'pct_total': (class_count / total_valid * 100.0) if total_valid > 0 else None,
                    'pct_sector': (class_count / sector_count * 100.0) if sector_count > 0 else None,
                })
            sector_rows.append({
                'sector_index': int(idx),
                'label': sector_labels[idx],
                'start_deg': float(start_deg),
                'end_deg': float(end_deg),
                'count': sector_count,
                'pct_total': (sector_count / total_valid * 100.0) if total_valid > 0 else None,
                'speed_classes': class_rows,
            })

        out.append({
            'month': int(month),
            'total_valid_observations': int(total_valid),
            'calm_threshold_ms': 0.5,
            'calm_count': int(calm_count),
            'calm_pct': (calm_count / total_valid * 100.0) if total_valid > 0 else None,
            'represented_years': sorted(represented_years, reverse=True),
            'sectors': sector_rows,
            'wind_modes': modes_acc.modes('m'),
        })
    return out


def _api_error_response(status: int, code: str, message: str, *, details: dict[str, Any] | None = None):
    payload: dict[str, Any] = {
        'error': {
            'code': str(code),
            'message': str(message),
        }
    }
    if details:
        payload['error']['details'] = details
    return jsonify(payload), int(status)


def _format_location_label(lat: float | None, lon: float | None) -> str:
    if lat is None or lon is None:
        return 'selected location'
    return f'near {lat:.2f}, {lon:.2f}'


def _normalize_location_country(code: Any) -> str | None:
    try:
        s = str(code or '').strip().upper()
        return s[:2] if s else None
    except Exception:
        return None


def _location_admin_importance(kind: str | None) -> int:
    key = str(kind or '').strip().lower()
    return {
        'city': 6,
        'town': 5,
        'municipality': 4,
        'locality': 4,
        'village': 3,
        'suburb': 2,
        'city_district': 2,
        'hamlet': 0,
        'county': 1,
        'state_district': 1,
    }.get(key, 1)


def _location_candidate_score(distance_km: float, population: int, admin_importance: int) -> float:
    pop = max(0, int(population or 0))
    dist = max(0.0, float(distance_km or 0.0))
    pop_weight = min(18.0, math.log10(max(1, pop)) * 3.2)
    distance_weight = max(0.0, 20.0 - min(80.0, dist) * 0.55)
    admin_weight = float(admin_importance or 0) * 5.0
    if dist <= 5.0:
        distance_bias = 8.0
    elif dist <= 12.0:
        distance_bias = 4.0
    elif dist <= 20.0:
        distance_bias = 1.0
    elif dist <= 35.0:
        distance_bias = 0.0
    elif dist <= 50.0:
        distance_bias = -4.0
    else:
        distance_bias = -12.0
    return pop_weight + distance_weight + admin_weight + distance_bias


def _should_prefer_offline_city(online_choice: dict[str, Any] | None, offline_city: dict[str, Any] | None) -> bool:
    if offline_city is None:
        return False
    if online_choice is None:
        return True
    try:
        online_admin = int(online_choice.get('admin_importance') or 0)
        online_score = float(online_choice.get('score') or 0.0)
        offline_score = float(offline_city.get('score') or 0.0)
        offline_dist = float(offline_city.get('distance_km') or 999.0)
    except Exception:
        return False
    if offline_dist > 15.0:
        return False
    if online_admin >= 3:
        return False
    return offline_score >= (online_score + 6.0)


def _should_prefer_offline_local_name(online_choice: dict[str, Any] | None, offline_local: dict[str, str] | None) -> bool:
    if online_choice is None or offline_local is None:
        return False
    try:
        online_name = str(online_choice.get('name') or '').strip().lower()
        online_kind = str(online_choice.get('source_kind') or '').strip().lower()
        local_name = str(offline_local.get('name') or '').strip().lower()
        local_dist = float(offline_local.get('distance_km') or 999.0)
    except Exception:
        return False
    if not local_name or local_name == online_name:
        return False
    if local_dist > 12.0:
        return False
    online_source = str(online_choice.get('source') or '').strip().lower()
    # Allow override of broad online or offline-city candidates when a closer local match exists.
    if online_source == 'offline-city':
        chosen_dist = float(online_choice.get('distance_km') or 999.0)
        return local_dist < chosen_dist - 0.5
    # Allow reverse_geocoder to override a broad online city label when it is meaningfully closer.
    if online_source == 'online-reverse' and online_kind == 'city':
        return local_dist <= 5.0
    return online_kind in ('county', 'state_district', 'display_name', 'geonamescache', 'offline-nearby-city-override')


def _should_prefer_nearby_city_over_online(online_choice: dict[str, Any] | None, nearby_city: dict[str, Any] | None) -> bool:
    if online_choice is None or nearby_city is None:
        return False
    try:
        online_name = str(online_choice.get('name') or '').strip().lower()
        online_kind = str(online_choice.get('source_kind') or '').strip().lower()
        city_name = str(nearby_city.get('name') or '').strip().lower()
        city_dist = float(nearby_city.get('distance_km') or 999.0)
        city_pop = int(nearby_city.get('population') or 0)
    except Exception:
        return False
    if online_kind != 'city':
        return False
    if not city_name or city_name == online_name:
        return False
    if city_dist > 8.0:
        return False
    return city_pop >= 3000


def _reverse_candidate_effective_score(candidate: dict[str, Any] | None) -> float:
    if not isinstance(candidate, dict):
        return -1e9
    try:
        score = float(candidate.get('score') or 0.0)
    except Exception:
        score = 0.0
    try:
        zoom = int(candidate.get('zoom') or 0)
    except Exception:
        zoom = 0
    kind = str(candidate.get('source_kind') or '').strip().lower()
    zoom_bonus = max(0.0, float(zoom - 10) * 1.8)
    if kind in ('city', 'county', 'state_district') and zoom <= 13:
        zoom_bonus -= 6.0
    return score + zoom_bonus


def _pick_reverse_geocode_name(payload: Any) -> dict[str, Any] | None:
    try:
        if not isinstance(payload, dict):
            return None
        address = payload.get('address') if isinstance(payload.get('address'), dict) else {}
        region = (
            str(
                address.get('state_district')
                or address.get('state')
                or address.get('region')
                or address.get('province')
                or address.get('county')
                or ''
            ).strip()
        )
        # Prefer local administrative/place names before broad city labels.
        primary_keys = (
            'municipality',
            'town',
            'village',
            'locality',
            'suburb',
            'city_district',
            'hamlet',
            'city',
        )
        fallback_keys = (
            'county',
            'state_district',
        )
        try:
            payload_zoom = int(payload.get('_wm_zoom') or 0)
        except Exception:
            payload_zoom = 0
        best: dict[str, Any] | None = None
        for key in primary_keys:
            raw = address.get(key)
            if raw:
                name = str(raw).strip()
                if name:
                    candidate = {
                        'name': name,
                        'region': region,
                        'country': _normalize_location_country(address.get('country_code')),
                        'admin_importance': _location_admin_importance(key),
                        'population': 0,
                        'distance_km': 0.0,
                        'source': 'online-reverse',
                        'source_kind': key,
                        'zoom': payload_zoom,
                        'score': _location_candidate_score(0.0, 0, _location_admin_importance(key)),
                    }
                    if best is None:
                        best = candidate
        for key in fallback_keys:
            raw = address.get(key)
            if raw:
                name = str(raw).strip()
                if name:
                    candidate = {
                        'name': name,
                        'region': region,
                        'country': _normalize_location_country(address.get('country_code')),
                        'admin_importance': _location_admin_importance(key),
                        'population': 0,
                        'distance_km': 0.0,
                        'source': 'online-reverse',
                        'source_kind': key,
                        'zoom': payload_zoom,
                        'score': _location_candidate_score(0.0, 0, _location_admin_importance(key)),
                    }
                    if best is None or float(candidate['score']) > float(best['score']):
                        best = candidate
        display_name = str(payload.get('name') or payload.get('display_name') or '').strip()
        if display_name:
            first = display_name.split(',')[0].strip()
            if first:
                candidate = {
                    'name': first,
                    'region': region,
                    'country': _normalize_location_country(address.get('country_code')),
                    'admin_importance': 1,
                    'population': 0,
                    'distance_km': 0.0,
                    'source': 'online-reverse',
                    'source_kind': 'display_name',
                    'zoom': payload_zoom,
                    'score': _location_candidate_score(0.0, 0, 1),
                }
                if best is None or float(candidate['score']) > float(best['score']):
                    best = candidate
        return best
    except Exception:
        return None


def _reverse_station_fallback(lat: float, lon: float) -> dict[str, str] | None:
    try:
        if StationIndex is None:
            return None
        lat_f = float(lat)
        lon_f = float(lon)
    except Exception:
        return None

    cell_key = (int(math.floor(lat_f)), int(math.floor(lon_f)))
    with _REVERSE_STATION_INDEX_CACHE_LOCK:
        index = _REVERSE_STATION_INDEX_CACHE.get(cell_key)
        if index is None:
            try:
                index = StationIndex()
                index.load_for_bounds(lat_f - 1.0, lon_f - 1.0, lat_f + 1.0, lon_f + 1.0, margin_deg=0.75)
                _REVERSE_STATION_INDEX_CACHE[cell_key] = index
            except Exception:
                index = None
    if index is None:
        return None
    try:
        nearest = index.nearest_station(lat_f, lon_f)
    except Exception:
        nearest = None
    if not nearest:
        return None
    station, dist_km = nearest
    try:
        sid = str(getattr(station, 'id', '') or '')
        name = str(getattr(station, 'name', '') or '').strip()
    except Exception:
        return None
    if not name or sid.startswith('FALLBACK_'):
        return None
    if not (float(dist_km) <= 35.0):
        return None
    return {
        'name': name,
        'country': '',
        'label': name,
        'source': 'offline-station',
        'distance_km': f'{float(dist_km):.3f}',
    }


def _reverse_offline_city_candidate(lat: float, lon: float, *, prefer_nearest: bool = False) -> dict[str, Any] | None:
    global _REVERSE_OFFLINE_CITY_CANDIDATES
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except Exception:
        return None
    if geonamescache is None:
        return None
    with _REVERSE_OFFLINE_CITY_CANDIDATES_LOCK:
        if _REVERSE_OFFLINE_CITY_CANDIDATES is None:
            try:
                raw = geonamescache.GeonamesCache().get_cities()
                candidates: list[tuple[float, float, int, str, str]] = []
                for city in raw.values():
                    try:
                        population = int(city.get('population') or 0)
                        if population < 5000:
                            continue
                        candidates.append((
                            float(city['latitude']),
                            float(city['longitude']),
                            population,
                            str(city.get('name') or '').strip(),
                            _normalize_location_country(city.get('countrycode')) or '',
                        ))
                    except Exception:
                        continue
                _REVERSE_OFFLINE_CITY_CANDIDATES = candidates
            except Exception:
                _REVERSE_OFFLINE_CITY_CANDIDATES = []
        candidates = list(_REVERSE_OFFLINE_CITY_CANDIDATES or [])
    best: dict[str, Any] | None = None
    for city_lat, city_lon, population, city_name, country_code in candidates:
        if not city_name:
            continue
        if abs(city_lat - lat_f) > 1.5 or abs(city_lon - lon_f) > 1.5:
            continue
        dist_km = haversine_km(lat_f, lon_f, city_lat, city_lon)
        if dist_km > 35.0:
            continue
        candidate = {
            'name': city_name,
            'country': country_code,
            'distance_km': dist_km,
            'population': population,
            'admin_importance': 6 if population >= 100000 else (5 if population >= 25000 else 4),
            'source': 'offline-city',
            'source_kind': 'geonamescache',
        }
        candidate['score'] = _location_candidate_score(
            candidate['distance_km'],
            candidate['population'],
            candidate['admin_importance'],
        )
        if best is None:
            best = candidate
            continue
        if prefer_nearest:
            best_dist = float(best.get('distance_km') or 999.0)
            cand_dist = float(candidate.get('distance_km') or 999.0)
            if cand_dist < best_dist - 0.1:
                best = candidate
                continue
            if abs(cand_dist - best_dist) <= 0.1 and int(candidate.get('population') or 0) > int(best.get('population') or 0):
                best = candidate
                continue
        if float(candidate['score']) > float(best['score']):
            best = candidate
    if best is None:
        return None
    return best


def _reverse_offline_city_fallback(lat: float, lon: float) -> dict[str, str] | None:
    candidate = _reverse_offline_city_candidate(lat, lon)
    if candidate is None:
        return None
    city_name = str(candidate.get('name') or '').strip()
    country_code = str(candidate.get('country') or '').strip()
    return {
        'name': city_name,
        'country': country_code,
        'label': f'{city_name} ({country_code})' if country_code else city_name,
        'source': 'offline-city',
        'distance_km': f'{float(candidate.get("distance_km") or 0.0):.3f}',
    }


def _reverse_offline_nearest_place_fallback(lat: float, lon: float) -> dict[str, str] | None:
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except Exception:
        return None
    if _offline_reverse_geocoder is None:
        return None
    try:
        matches = _offline_reverse_geocoder.search((lat_f, lon_f), mode=1)
    except Exception:
        return None
    if not matches or not isinstance(matches, list):
        return None
    match = matches[0] if isinstance(matches[0], dict) else None
    if not isinstance(match, dict):
        return None
    name = str(match.get('name') or '').strip()
    country_code = _normalize_location_country(match.get('cc')) or ''
    try:
        match_lat = float(match.get('lat'))
        match_lon = float(match.get('lon'))
    except Exception:
        return None
    dist_km = haversine_km(lat_f, lon_f, match_lat, match_lon)
    if not name or dist_km > 20.0:
        return None
    return {
        'name': name,
        'country': country_code,
        'label': f'{name} ({country_code})' if country_code else name,
        'source': 'offline-nearest-place',
        'distance_km': f'{dist_km:.3f}',
    }


def _reverse_offline_fallback(lat: float, lon: float, *, include_station: bool = True) -> dict[str, str] | None:
    local_match = (
        _reverse_offline_nearest_place_fallback(lat, lon)
        or _reverse_offline_city_fallback(lat, lon)
    )
    if local_match:
        return local_match
    if include_station:
        return _reverse_station_fallback(lat, lon)
    return None


def _reverse_geocode_cache_key(lat: float, lon: float) -> tuple[float, float]:
    """Cache reverse-geocode results at neighborhood scale, not city scale."""
    return (round(float(lat), 3), round(float(lon), 3))


def _reverse_geocode_location(lat: float | None, lon: float | None, *, allow_online: bool = True) -> dict[str, str] | None:
    global _REVERSE_GEOCODE_COOLDOWN_UNTIL
    try:
        if lat is None or lon is None:
            return None
        lat_f = float(lat)
        lon_f = float(lon)
    except Exception:
        return None

    cache_key = _reverse_geocode_cache_key(lat_f, lon_f)
    with _REVERSE_GEOCODE_CACHE_LOCK:
        cached = _REVERSE_GEOCODE_CACHE.get(cache_key)
        if cached is not None:
            return dict(cached)

    if not allow_online:
        # Keep climate profile requests strictly offline and non-networked.
        fallback = _reverse_offline_fallback(lat_f, lon_f, include_station=False)
        if fallback:
            with _REVERSE_GEOCODE_CACHE_LOCK:
                if len(_REVERSE_GEOCODE_CACHE) >= 512:
                    try:
                        first_key = next(iter(_REVERSE_GEOCODE_CACHE.keys()))
                        del _REVERSE_GEOCODE_CACHE[first_key]
                    except Exception:
                        pass
                _REVERSE_GEOCODE_CACHE[cache_key] = dict(fallback)
            return dict(fallback)
        return None

    try:
        with _REVERSE_GEOCODE_COOLDOWN_LOCK:
            cooldown_until = float(_REVERSE_GEOCODE_COOLDOWN_UNTIL or 0.0)
        if cooldown_until > time.time():
            fallback = _reverse_offline_fallback(lat_f, lon_f)
            if fallback:
                with _REVERSE_GEOCODE_CACHE_LOCK:
                    _REVERSE_GEOCODE_CACHE[cache_key] = dict(fallback)
                return dict(fallback)
            return None
    except Exception:
        pass

    try:
        headers = {
            'User-Agent': 'WeatherMap/1.0 (weather profile reverse geocoding)'
        }
        payloads: list[dict[str, Any]] = []
        hit_rate_limit = False
        for zoom in ('18', '17', '16', '15', '14', '13', '12', '10'):
            resp = requests.get(
                'https://nominatim.openstreetmap.org/reverse',
                params={
                    'format': 'jsonv2',
                    'lat': f'{lat_f:.6f}',
                    'lon': f'{lon_f:.6f}',
                    'zoom': zoom,
                    'addressdetails': '1',
                },
                headers=headers,
                timeout=3.5,
            )
            if resp.status_code == 429:
                hit_rate_limit = True
                break
            if not resp.ok:
                continue
            payload = resp.json()
            if isinstance(payload, dict):
                payload['_wm_zoom'] = int(zoom)
                payloads.append(payload)

        chosen: dict[str, Any] | None = None
        for payload in payloads:
            candidate = _pick_reverse_geocode_name(payload)
            if candidate and (chosen is None or _reverse_candidate_effective_score(candidate) > _reverse_candidate_effective_score(chosen)):
                chosen = candidate
        offline_city = _reverse_offline_city_candidate(lat_f, lon_f)
        if _should_prefer_offline_city(chosen, offline_city):
            chosen = offline_city
        nearby_city = _reverse_offline_city_candidate(lat_f, lon_f, prefer_nearest=True)
        if _should_prefer_nearby_city_over_online(chosen, nearby_city):
            chosen = {
                **nearby_city,
                'source': 'offline-city',
                'source_kind': 'offline-nearby-city-override',
            }
        offline_local = _reverse_offline_nearest_place_fallback(lat_f, lon_f)
        if _should_prefer_offline_local_name(chosen, offline_local):
            chosen = {
                'name': str(offline_local.get('name') or '').strip(),
                'country': str(offline_local.get('country') or '').strip(),
                'distance_km': float(offline_local.get('distance_km') or 0.0),
                'population': 0,
                'admin_importance': 3,
                'source': 'offline-nearest-place',
                'source_kind': 'offline-nearest-place-override',
                'score': _location_candidate_score(float(offline_local.get('distance_km') or 0.0), 0, 3),
            }
        if chosen and chosen.get('name'):
            chosen_name = str(chosen.get('name') or '').strip()
            chosen_region = str(chosen.get('region') or '').strip()
            chosen_country = str(chosen.get('country') or '').strip()
            chosen_source = str(chosen.get('source') or 'online-reverse').strip()
            chosen_distance = chosen.get('distance_km')
            if chosen_region:
                label_core = f'{chosen_name}, {chosen_region}'
            else:
                label_core = chosen_name
            out = {
                'name': str(chosen_name),
                'region': str(chosen_region),
                'country': str(chosen_country or ''),
                'label': f'{label_core}, {chosen_country}' if chosen_country else label_core,
                'source': chosen_source,
            }
            if chosen_distance is not None:
                try:
                    out['distance_km'] = f'{float(chosen_distance):.3f}'
                except Exception:
                    pass
            with _REVERSE_GEOCODE_CACHE_LOCK:
                if len(_REVERSE_GEOCODE_CACHE) >= 512:
                    try:
                        first_key = next(iter(_REVERSE_GEOCODE_CACHE.keys()))
                        del _REVERSE_GEOCODE_CACHE[first_key]
                    except Exception:
                        pass
                _REVERSE_GEOCODE_CACHE[cache_key] = dict(out)
            return out
    except Exception:
        hit_rate_limit = True

    try:
        if hit_rate_limit:
            with _REVERSE_GEOCODE_COOLDOWN_LOCK:
                _REVERSE_GEOCODE_COOLDOWN_UNTIL = max(float(_REVERSE_GEOCODE_COOLDOWN_UNTIL or 0.0), time.time() + 90.0)
    except Exception:
        pass
    fallback = _reverse_offline_fallback(lat_f, lon_f)
    if fallback:
        with _REVERSE_GEOCODE_CACHE_LOCK:
            if len(_REVERSE_GEOCODE_CACHE) >= 512:
                try:
                    first_key = next(iter(_REVERSE_GEOCODE_CACHE.keys()))
                    del _REVERSE_GEOCODE_CACHE[first_key]
                except Exception:
                    pass
            _REVERSE_GEOCODE_CACHE[cache_key] = dict(fallback)
        return dict(fallback)
    return None


def _is_lucky_profile_day(temp_c: float | None, rain_mm: float | None, wind_ms: float | None, *, temp_cold: float, temp_hot: float, rain_max: float, wind_max: float) -> bool:
    if temp_c is None or rain_mm is None or wind_ms is None:
        return False
    return (
        float(temp_cold) <= float(temp_c) <= float(temp_hot)
        and float(rain_mm) <= float(rain_max)
        and float(wind_ms) <= float(wind_max)
    )


def _forecast_horizon_bounds() -> tuple[_dt.date, _dt.date]:
    today = _dt.date.today()
    return today, today + _dt.timedelta(days=13)


def _forecast_available_for_date(day_value: Any) -> bool:
    try:
        if isinstance(day_value, _dt.datetime):
            day_obj = day_value.date()
        elif isinstance(day_value, _dt.date):
            day_obj = day_value
        else:
            return False
        start_day, end_day = _forecast_horizon_bounds()
        return start_day <= day_obj <= end_day
    except Exception:
        return False


def _effective_tour_weather_mode(selected_mode: str, assigned_date: Any = None) -> str:
    mode = _normalize_tour_weather_mode(selected_mode, default='climatology')
    if mode == 'forecast' and _forecast_available_for_date(assigned_date):
        return 'forecast'
    return 'climatology'


def _hybrid_current_year_historical_spec(selected_mode: str, assigned_date: Any = None) -> dict[str, Any] | None:
    return None


_LAND_MASK_MAX_POINTS = 8000


@app.route('/api/land_mask', methods=['POST'])
def api_land_mask():
    """Land / water flag per point (GLOBE 1 km land mask, package global-land-mask).

    Read-only helper for the TourBook PDF: route stretches over water are ferries or
    bridges. Body: {"points": [[lat, lon], ...]} (at most 8000 points).
    """
    payload = request.get_json(silent=True) or {}
    points = payload.get('points')
    if not isinstance(points, list) or len(points) > _LAND_MASK_MAX_POINTS:
        return jsonify({'error': 'points must be a list of at most %d [lat, lon] pairs' % _LAND_MASK_MAX_POINTS}), 400
    try:
        lats = [float(p[0]) for p in points]
        lons = [float(p[1]) for p in points]
    except Exception:
        return jsonify({'error': 'invalid point'}), 400
    if any(not (-90.0 <= la <= 90.0) or not (-180.0 <= lo <= 180.0) for la, lo in zip(lats, lons)):
        return jsonify({'error': 'point out of range'}), 400
    try:
        from global_land_mask import globe  # type: ignore
    except Exception:
        return jsonify({'error': 'land_mask_unavailable'}), 503
    import numpy as _np
    flags = globe.is_land(_np.asarray(lats, dtype=float), _np.asarray(lons, dtype=float)) if lats else []
    return jsonify({'land': [bool(v) for v in flags], 'source': 'GLOBE 1 km land mask (global-land-mask)'})


COVER_IMAGE_DIR = BASE_DIR / 'cache' / 'cover_images'


def _cover_store():
    import cover_images  # local module; imported lazily (optional feature)
    return cover_images.CoverStore(COVER_IMAGE_DIR)


@app.route('/api/cover_images/search', methods=['POST'])
def api_cover_images_search():
    """Cover photo candidates for the TourBook PDF (Wikimedia Commons, Openverse, Pexels with key).

    Body: {"points": [{"lat", "lon", "label"}], "terms": ["Norway landscape", ...],
           "route": [[lat, lon], ...], "places": ["Aurland", ...]}.
    The previews of the answer are downloaded in the background right away.
    Never fails because a source is unreachable: the answer then has no candidates.
    """
    payload = request.get_json(silent=True) or {}
    points, terms, route = payload.get('points') or [], payload.get('terms') or [], payload.get('route') or []
    places = payload.get('places') or []
    try:
        points = [{'lat': round(float(p['lat']), 4), 'lon': round(float(p['lon']), 4), 'label': str(p.get('label') or '')[:80]}
                  for p in points[:12] if -90 <= float(p['lat']) <= 90 and -180 <= float(p['lon']) <= 180]
        terms = [str(t)[:80] for t in terms[:4] if str(t).strip()]
        places = [str(t)[:80] for t in places[:5] if str(t).strip()] if isinstance(places, list) else []
        route = [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in route[:400]
                 if -90 <= float(p[0]) <= 90 and -180 <= float(p[1]) <= 180]
    except Exception:
        return jsonify({'error': 'invalid points'}), 400
    try:
        result = _cover_store().search(points, terms, route, places=places, warm=True)
    except Exception as exc:
        return jsonify({'candidates': [], 'errors': [str(exc)]})
    return jsonify(result)


@app.route('/api/cover_images/<cid>/image')
def api_cover_image_file(cid):
    """Local copy of a candidate (downloaded once): ?kind=preview|full."""
    kind = 'preview' if request.args.get('kind') == 'preview' else 'full'
    store = _cover_store()
    if not store.meta(cid):
        return jsonify({'error': 'unknown image'}), 404
    try:
        path = store.file(cid, kind)
    except Exception as exc:
        return jsonify({'error': f'download failed: {exc}'}), 502
    if not path:
        return jsonify({'error': 'image unavailable'}), 502
    resp = send_from_directory(str(path.parent), path.name, mimetype='image/jpeg')
    resp.headers['Cache-Control'] = 'private, max-age=31536000, immutable'
    return resp


@app.route('/api/cover_images/<cid>')
def api_cover_image_meta(cid):
    m = _cover_store().meta(cid)
    return (jsonify(m), 200) if m else (jsonify({'error': 'unknown image'}), 404)


SHARE_DOWNLOADS_DIR = Path.home() / 'Downloads'
SHARE_MAX_BYTES = 60 * 1024 * 1024
_LOCAL_ADDRS = ('127.0.0.1', '::1', '::ffff:127.0.0.1')


@app.route('/api/tourbook/local_share', methods=['POST'])
def api_tourbook_local_share():
    """Download & share on this Mac: save the TourBook PDF in ~/Downloads (never
    overwriting a file) and hand it to macOS: ?action=finder (show it in Finder, whose
    Share button offers Messages, Mail, AirDrop) or ?action=mail (new Mail message with
    the PDF attached). Only for requests from this computer itself."""
    import subprocess
    import sys as _sys
    if (request.remote_addr or '') not in _LOCAL_ADDRS:
        return jsonify({'error': 'only available on this computer'}), 403
    if _sys.platform != 'darwin':
        return jsonify({'error': 'only available on macOS'}), 501
    action = str(request.args.get('action') or '')
    if action not in ('finder', 'mail'):
        return jsonify({'error': 'unknown action'}), 400
    data = request.get_data(cache=False) or b''
    if not data.startswith(b'%PDF-'):
        return jsonify({'error': 'not a PDF'}), 400
    if len(data) > SHARE_MAX_BYTES:
        return jsonify({'error': 'too large'}), 413
    name = re.sub(r'[^\w.\-–]+', '_', str(request.args.get('name') or 'TourBook.pdf')).strip('._')[:120] or 'TourBook'
    if not name.lower().endswith('.pdf'):
        name += '.pdf'
    SHARE_DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    path = SHARE_DOWNLOADS_DIR / name
    n = 2
    while path.exists():
        path = SHARE_DOWNLOADS_DIR / f"{name[:-4]} ({n}).pdf"
        n += 1
    path.write_bytes(data)
    cmd = ['open', '-R', str(path)] if action == 'finder' else ['open', '-a', 'Mail', str(path)]
    try:
        subprocess.run(cmd, check=False, timeout=20)
    except Exception as exc:
        return jsonify({'error': f'could not open: {exc}', 'path': str(path), 'name': path.name}), 500
    return jsonify({'path': str(path), 'name': path.name, 'action': action})


MAP_TILE_DIR = BASE_DIR / 'cache' / 'map_tiles' / 'opentopomap'


def _map_tiles():
    import map_tiles  # local module; imported lazily (optional feature)
    return map_tiles.TileStore(MAP_TILE_DIR)


@app.route('/api/map_image', methods=['POST'])
def api_map_image():
    """Topographic map image (OpenTopoMap tiles, cached) for the TourBook PDF.

    Body: {"z": zoom, "x": left, "y": top, "w": width, "h": height} in global Web
    Mercator pixels at zoom z. Answers a JPEG; 400 for an invalid window, 502 when no
    tile is available (the PDF then draws its own vector map).
    """
    payload = request.get_json(silent=True) or {}
    try:
        z, x, y = int(payload['z']), float(payload['x']), float(payload['y'])
        w, h = int(payload['w']), int(payload['h'])
    except Exception:
        return jsonify({'error': 'invalid map window'}), 400
    store = _map_tiles()
    try:
        data, info = store.image(z, x, y, w, h)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'error': f'map unavailable: {exc}'}), 502
    resp = Response(data, mimetype='image/jpeg')
    resp.headers['X-Map-Tiles'] = str(info['tiles'])
    resp.headers['X-Map-Missing'] = str(info['missing'])
    resp.headers['Cache-Control'] = 'private, max-age=86400'
    return resp


@app.route('/api/location_label')
def api_location_label():
    try:
        lat = float(request.args.get('lat', ''))
        lon = float(request.args.get('lon', ''))
    except Exception:
        return jsonify({'error': 'Invalid lat/lon'}), 400

    # Explore/Tour map labels must stay offline-first and never block on
    # external geocoding/network availability.
    resolved = _reverse_geocode_location(lat, lon, allow_online=False)
    if not resolved:
        return jsonify({
            'lat': lat,
            'lon': lon,
            'location': None,
            'location_name': None,
            'location_region': None,
            'location_country': None,
        })

    return jsonify({
        'lat': lat,
        'lon': lon,
        'location': str(resolved.get('label') or ''),
        'location_name': str(resolved.get('name') or ''),
        'location_region': str(resolved.get('region') or ''),
        'location_country': str(resolved.get('country') or ''),
        'location_source': str(resolved.get('source') or ''),
        'location_distance_km': str(resolved.get('distance_km') or ''),
    })


@app.route('/api/stage_names')
def api_stage_names():
    """
    Compute meaningful stage names using the Stage Naming Engine.
    
    Query params:
        - stages: JSON array of [start_lat, start_lon, end_lat, end_lon] tuples
        - previous_end_name: optional name from previous stage's endpoint (for continuity)
    
    Returns:
        JSON with computed stage names and stage descriptions.
    """
    try:
        import json
        stages_json = request.args.get('stages', '[]')
        stages = json.loads(stages_json)
        if not isinstance(stages, list) or not stages:
            return jsonify({'error': 'Invalid stages parameter'}), 400
        
        stage_names = []
        previous_end_name = request.args.get('previous_end_name', '')

        def _geo_to_stage_candidate(lat: float, lon: float) -> list[dict[str, Any]] | None:
            """Offline-geocode a stage endpoint and return it as a compute_stage_name candidate."""
            try:
                geo = _reverse_geocode_location(lat, lon, allow_online=False)
                if not geo:
                    return None
                name = str(geo.get('name') or '').strip()
                country = str(geo.get('country') or '').strip()
                if not name:
                    return None
                full_label = f'{name} ({country})' if country else name
                try:
                    dist_km = float(geo.get('distance_km') or 0.0)
                except Exception:
                    dist_km = 0.0
                return [{
                    'name': full_label,
                    'population': 10000,
                    'admin_type': 'town',
                    'lat': lat,
                    'lon': lon,
                    'distance_km': dist_km,
                }]
            except Exception:
                return None

        def _geo_stage_label(lat: float, lon: float) -> str:
            """Return a formatted 'Name (CC)' label for a stage endpoint, or empty string."""
            cands = _geo_to_stage_candidate(lat, lon)
            if cands and cands[0].get('name'):
                return str(cands[0]['name'])
            return ''

        for stage in stages:
            if not isinstance(stage, (list, tuple)) or len(stage) < 4:
                stage_names.append('Stage')
                continue

            try:
                start_lat = float(stage[0])
                start_lon = float(stage[1])
                end_lat = float(stage[2])
                end_lon = float(stage[3])

                start_label = _geo_stage_label(start_lat, start_lon)
                end_label = _geo_stage_label(end_lat, end_lon)

                if start_label and end_label:
                    name = f'{start_label} → {end_label}'
                elif start_label:
                    name = start_label
                elif end_label:
                    name = end_label
                else:
                    # Fallback: scenic region / coordinate approach via compute_stage_name
                    name = compute_stage_name(
                        start_lat, start_lon, end_lat, end_lon,
                        previous_stage_end_name=previous_end_name if previous_end_name else None
                    )
                stage_names.append(name)

                # Extract end name for continuity
                if ' → ' in name:
                    previous_end_name = name.split(' → ')[-1].strip()
                else:
                    previous_end_name = name
            except Exception:
                stage_names.append('Stage')
        
        return jsonify({
            'stage_names': stage_names,
            'status': 'ok',
        })
    
    except Exception as e:
        return jsonify({'error': str(e)}), 400


@app.route('/api/strategic_grid')
def api_strategic_grid():
    global _STRATEGIC_GRID_ACTIVE_KEY
    global _STRATEGIC_GRID_ACTIVE_COUNT
    global _STRATEGIC_GRID_PEAK_CONCURRENCY

    key = _strategic_grid_request_key()
    wait_record: dict[str, Any] | None = None

    with _STRATEGIC_GRID_ADMISSION_LOCK:
        existing = _STRATEGIC_GRID_IN_FLIGHT.get(key)
        if existing is not None:
            waiters = int(existing.get('coalesced', 0))
            if waiters >= _STRATEGIC_GRID_MAX_WAITERS:
                app.logger.warning(
                    'Strategic Grid identical request rejected: waiter_limit=%s key=%s',
                    _STRATEGIC_GRID_MAX_WAITERS,
                    key,
                )
                response = jsonify({
                    'error': 'Strategic Grid is busy',
                    'code': 'strategic-grid-busy',
                })
                response.headers['Retry-After'] = '1'
                return response, 429
            existing['coalesced'] = waiters + 1
            wait_record = existing
            app.logger.info(
                'Strategic Grid request coalesced: key=%s waiters=%s',
                key,
                existing['coalesced'],
            )
        elif _STRATEGIC_GRID_ACTIVE_KEY is not None:
            app.logger.warning(
                'Strategic Grid request rejected: key=%s active_key=%s',
                key,
                _STRATEGIC_GRID_ACTIVE_KEY,
            )
            response = jsonify({
                'error': 'Strategic Grid is busy',
                'code': 'strategic-grid-busy',
            })
            response.headers['Retry-After'] = '1'
            return response, 429
        else:
            wait_record = {
                'event': threading.Event(),
                'coalesced': 0,
                'body': None,
                'status': 503,
                'mimetype': 'application/json',
            }
            _STRATEGIC_GRID_IN_FLIGHT[key] = wait_record
            _STRATEGIC_GRID_ACTIVE_KEY = key
            _STRATEGIC_GRID_ACTIVE_COUNT = 1
            _STRATEGIC_GRID_PEAK_CONCURRENCY = max(
                _STRATEGIC_GRID_PEAK_CONCURRENCY,
                _STRATEGIC_GRID_ACTIVE_COUNT,
            )
            app.logger.info('Strategic Grid computation active: key=%s', key)

    if existing is not None:
        if not wait_record['event'].wait(timeout=_STRATEGIC_GRID_COALESCE_WAIT_SECONDS):
            app.logger.warning(
                'Strategic Grid coalesced request timed out: key=%s',
                key,
            )
            return jsonify({
                'error': 'Strategic Grid computation did not complete in time',
                'code': 'strategic-grid-coalesce-timeout',
            }), 503
        return _strategic_grid_rebuild_response(wait_record)

    started = time.perf_counter()
    try:
        impl_response = _api_strategic_grid_impl()
        body, status, mimetype = _strategic_grid_response_payload(impl_response)
        wait_record['body'] = body
        wait_record['status'] = int(status)
        wait_record['mimetype'] = mimetype
        return Response(body, status=status, mimetype=mimetype)
    except Exception as exc:
        body = json.dumps({
            'error': f'Strategic Grid aggregation failed: {exc}',
        }, default=_json_default).encode('utf-8')
        wait_record['body'] = body
        wait_record['status'] = 500
        wait_record['mimetype'] = 'application/json'
        app.logger.exception('Strategic Grid computation failed')
        return Response(body, status=500, mimetype='application/json')
    finally:
        duration_ms = (time.perf_counter() - started) * 1000.0
        with _STRATEGIC_GRID_ADMISSION_LOCK:
            wait_record['event'].set()
            _STRATEGIC_GRID_IN_FLIGHT.pop(key, None)
            _STRATEGIC_GRID_ACTIVE_KEY = None
            _STRATEGIC_GRID_ACTIVE_COUNT = 0
        app.logger.info(
            'Strategic Grid computation finished: key=%s duration_ms=%.2f peak_concurrency=%s',
            key,
            duration_ms,
            _STRATEGIC_GRID_PEAK_CONCURRENCY,
        )


def _api_strategic_grid_impl():
    """Strategic/Climatic map: return offline grid nodes + climatology for a day.

        Query params (backward compatible):
            - Preferred (Phase 2):
                    - start_date: YYYY-MM-DD
                    - duration_days: int >= 1
            - Legacy (Phase 1):
                    - date: YYYY-MM-DD or MM-DD
                    - timescale: daily|week|two_week|month|quarter|year
            - year: int (optional anchor year; default 2025)
            - years: comma-separated years (e.g. 2025,2024,2023). If provided,
              data is aggregated across the selected years.
            - mode: active|full_day (optional; default active). Mode controls
              which temperature semantics to prefer when aggregating.
            - lat_min, lat_max, lon_min, lon_max: viewport bounds (required)
    """
    if OfflineWeatherStore is None:
        return jsonify({"error": "Offline store unavailable"}), 400

    start_date_raw = request.args.get('start_date')
    duration_raw = request.args.get('duration_days')
    date_raw = request.args.get('date')
    if not start_date_raw and not date_raw:
        return jsonify({"error": "Missing 'start_date' (Phase 2) or 'date' (legacy)"}), 400

    def _parse_years(raw: str | None) -> list[int]:
        if raw is None:
            return []
        out: list[int] = []
        for part in str(raw).split(','):
            s = str(part).strip()
            if not s:
                continue
            try:
                y = int(s)
            except Exception:
                continue
            if 1900 <= y <= 2200:
                out.append(int(y))
        # De-dup preserving order
        seen: set[int] = set()
        uniq: list[int] = []
        for y in out:
            if y in seen:
                continue
            seen.add(y)
            uniq.append(y)
        return uniq

    # Anchor year (legacy single-year behavior uses this).
    try:
        year_raw = request.args.get('year')
        year = int(year_raw) if year_raw is not None else 2025
    except Exception:
        year = 2025

    years_selected = _parse_years(request.args.get('years'))
    if not years_selected:
        years_selected = [int(year)]
    # Use latest selected year as seasonal anchor.
    try:
        year = int(max(years_selected))
    except Exception:
        year = int(year)

    mode = 'full_day'

    month = None
    day = None
    start_date_iso = None
    duration_days = None
    try:
        if start_date_raw:
            d0 = _dt.date.fromisoformat(str(start_date_raw).strip())
            start_date_iso = d0.isoformat()
            month = int(d0.month)
            day = int(d0.day)
            try:
                duration_days = int(str(duration_raw).strip()) if duration_raw is not None else 1
            except Exception:
                duration_days = 1
            if duration_days < 1:
                duration_days = 1
        else:
            m2, d2 = _parse_mmdd_or_date(date_raw)
            month = int(m2)
            day = int(d2)
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    # Climate aggregation timescale (defaults to daily / existing behavior)
    try:
        ts_raw = request.args.get('timescale')
        if ts_raw is None:
            ts_raw = request.args.get('climate_timescale')
        timescale = str(ts_raw).strip() if ts_raw is not None else 'daily'
        if not timescale:
            timescale = 'daily'
    except Exception:
        timescale = 'daily'

    def _f(name: str) -> float:
        v = request.args.get(name)
        if v is None:
            raise ValueError(f"Missing '{name}'")
        return float(v)

    try:
        lat_min = _f('lat_min')
        lat_max = _f('lat_max')
        lon_min = _f('lon_min')
        lon_max = _f('lon_max')
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    # Optional Lucky Weather conditions for counting lucky days within a timescale.
    # Frontend passes these when layers `comfort_day` / `comfort_ride` are active.
    def _opt_float(name: str) -> float | None:
        v = request.args.get(name)
        if v is None or str(v).strip() == "":
            return None
        try:
            return float(v)
        except Exception:
            return None

    lucky_temp_cold = _opt_float('lucky_temp_cold')
    lucky_temp_hot = _opt_float('lucky_temp_hot')
    lucky_rain_max = _opt_float('lucky_rain_max')
    lucky_wind_max = _opt_float('lucky_wind_max')
    want_lucky = all(x is not None for x in (lucky_temp_cold, lucky_temp_hot, lucky_rain_max, lucky_wind_max))

    # Expand bounds slightly to support interpolation near edges.
    try:
        pad_lat = 0.6  # ~65km
        pad_lon = 0.8
        lat_min_q = min(lat_min, lat_max) - pad_lat
        lat_max_q = max(lat_min, lat_max) + pad_lat
        lon_min_q = min(lon_min, lon_max) - pad_lon
        lon_max_q = max(lon_min, lon_max) + pad_lon
    except Exception:
        lat_min_q, lat_max_q, lon_min_q, lon_max_q = lat_min, lat_max, lon_min, lon_max

    # Resolve stores (one per selected year). Missing years are ignored unless
    # none are available.
    stores_by_year: list[tuple[int, Any]] = []
    for y in years_selected:
        try:
            st = _resolve_offline_store_for_year(
                int(y),
                bounds=(float(lat_min_q), float(lat_max_q), float(lon_min_q), float(lon_max_q)),
            )
        except Exception:
            st = None
        if st is not None:
            stores_by_year.append((int(y), st))

    if not stores_by_year:
        return jsonify({"error": "Offline store not configured"}), 400

    # Backward-compat: keep a single store reference when only one year is used.
    store = stores_by_year[0][1]

    try:
        cfg = getattr(store, 'cfg', None)
        bbox = _stores_union_bbox(stores_by_year) or (cfg.bbox if cfg is not None else None)
        tile_km = float(cfg.tile_km) if cfg is not None else 50.0
        years = cfg.years if cfg is not None else None
    except Exception:
        bbox = _stores_union_bbox(stores_by_year)
        tile_km = 50.0
        years = None

    # Day-of-year center for caching/window logic (year-aware for leap years).
    try:
        center_doy = 1 + (_dt.date(int(year), int(month), int(day)) - _dt.date(int(year), 1, 1)).days
    except Exception:
        center_doy = 1

    # Phase 2: explicit range aggregation.
    if start_date_iso and duration_days is not None and _aggregate_range is not None:
        try:
            if len(stores_by_year) > 1 and _aggregate_range_multi is not None:
                pts = _aggregate_range_multi(
                    stores=stores_by_year,
                    anchor_year=int(year),
                    start_date=str(start_date_iso),
                    duration_days=int(duration_days),
                    lat_min=float(lat_min_q),
                    lat_max=float(lat_max_q),
                    lon_min=float(lon_min_q),
                    lon_max=float(lon_max_q),
                    lucky_temp_cold=lucky_temp_cold,
                    lucky_temp_hot=lucky_temp_hot,
                    lucky_rain_max=lucky_rain_max,
                    lucky_wind_max=lucky_wind_max,
                )
            else:
                pts = _aggregate_range(
                    store=store,
                    selected_year=int(year),
                    start_date=str(start_date_iso),
                    duration_days=int(duration_days),
                    lat_min=float(lat_min_q),
                    lat_max=float(lat_max_q),
                    lon_min=float(lon_min_q),
                    lon_max=float(lon_max_q),
                    lucky_temp_cold=lucky_temp_cold,
                    lucky_temp_hot=lucky_temp_hot,
                    lucky_rain_max=lucky_rain_max,
                    lucky_wind_max=lucky_wind_max,
                )
        except Exception as e:
            return jsonify({"error": f"Range aggregation failed: {e}"}), 500

        try:
            d0 = _dt.date.fromisoformat(str(start_date_iso))
            end_date = (d0 + _dt.timedelta(days=max(1, int(duration_days)) - 1)).isoformat()
        except Exception:
            end_date = str(start_date_iso)

        return jsonify(
            {
                "year": int(year),
                "years_selected": [int(y) for (y, _st) in stores_by_year],
                "mode": str(mode),
                "month": int(month),
                "day": int(day),
                "timescale": "range",
                "center_doy": int(center_doy),
                "start_date": str(start_date_iso),
                "end_date": str(end_date),
                "duration_days": int(duration_days),
                "sample_days": int(max(1, int(duration_days)) * max(1, len(stores_by_year))),
                "tile_km": float(tile_km),
                "bbox": bbox,
                "years": {
                    "start": int(min([y for (y, _st) in stores_by_year])),
                    "end": int(max([y for (y, _st) in stores_by_year])),
                } if stores_by_year else ({"start": int(years[0]), "end": int(years[1])} if years else None),
                "count": int(len(pts)),
                "points": pts,
            }
        )

    # Existing behavior: daily climatology.
    if str(timescale) == 'daily' or _aggregate_climate is None:
        try:
            if len(stores_by_year) > 1 and _aggregate_daily_multi is not None:
                pts = _aggregate_daily_multi(
                    stores=stores_by_year,
                    month=int(month),
                    day=int(day),
                    lat_min=float(lat_min_q),
                    lat_max=float(lat_max_q),
                    lon_min=float(lon_min_q),
                    lon_max=float(lon_max_q),
                    lucky_temp_cold=lucky_temp_cold,
                    lucky_temp_hot=lucky_temp_hot,
                    lucky_rain_max=lucky_rain_max,
                    lucky_wind_max=lucky_wind_max,
                )
            else:
                pts = store.get_climatology_grid(lat_min_q, lat_max_q, lon_min_q, lon_max_q, month, day)
        except Exception as e:
            return jsonify({"error": f"Query failed: {e}"}), 500

        if want_lucky:
            def _is_lucky(temp_c: float | None, rain_mm: float | None, wind_ms: float | None) -> bool:
                try:
                    if temp_c is None or rain_mm is None or wind_ms is None:
                        return False
                    t = float(temp_c)
                    r = float(rain_mm)
                    w = float(wind_ms)
                    return (
                        t >= float(lucky_temp_cold) and t <= float(lucky_temp_hot)
                        and r <= float(lucky_rain_max)
                        and w <= float(lucky_wind_max)
                    )
                except Exception:
                    return False

            for p in pts or []:
                try:
                    t_day = p.get('temperature_c')
                    t_ride = p.get('temp_day_median')
                    r = p.get('precipitation_mm')
                    w = p.get('wind_speed_ms')
                    p['lucky_day_count'] = 1 if _is_lucky(t_day, r, w) else 0
                    p['lucky_ride_count'] = 1 if _is_lucky(t_ride, r, w) else 0
                except Exception:
                    continue
    else:
        try:
            if len(stores_by_year) > 1 and _aggregate_climate_multi is not None:
                pts = _aggregate_climate_multi(
                    str(timescale),
                    int(center_doy),
                    int(year),
                    stores=stores_by_year,
                    lat_min=float(lat_min_q),
                    lat_max=float(lat_max_q),
                    lon_min=float(lon_min_q),
                    lon_max=float(lon_max_q),
                    lucky_temp_cold=lucky_temp_cold,
                    lucky_temp_hot=lucky_temp_hot,
                    lucky_rain_max=lucky_rain_max,
                    lucky_wind_max=lucky_wind_max,
                )
            else:
                pts = _aggregate_climate(
                    str(timescale),
                    int(center_doy),
                    int(year),
                    store=store,
                    lat_min=float(lat_min_q),
                    lat_max=float(lat_max_q),
                    lon_min=float(lon_min_q),
                    lon_max=float(lon_max_q),
                    lucky_temp_cold=lucky_temp_cold,
                    lucky_temp_hot=lucky_temp_hot,
                    lucky_rain_max=lucky_rain_max,
                    lucky_wind_max=lucky_wind_max,
                )
        except Exception as e:
            return jsonify({"error": f"Aggregation failed: {e}"}), 500

    # For tooltip denominators: estimate number of aggregated sample-days.
    try:
        ts = str(timescale or 'daily')
        if ts == 'daily':
            window_days = 1
        elif ts == 'week':
            window_days = 7
        elif ts == 'two_week':
            window_days = 15
        elif ts == 'month':
            window_days = 31
        elif ts == 'quarter':
            window_days = 91
        elif ts == 'year':
            y = int(year)
            window_days = 366 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 365
        else:
            window_days = 1
        sample_days = int(window_days * max(1, len(stores_by_year)))
    except Exception:
        sample_days = None

    return jsonify(
        {
            "year": int(year),
            "years_selected": [int(y) for (y, _st) in stores_by_year],
            "mode": str(mode),
            "month": int(month),
            "day": int(day),
            "timescale": str(timescale),
            "center_doy": int(center_doy),
            "sample_days": sample_days,
            "tile_km": float(tile_km),
            "bbox": bbox,
            "years": {
                "start": int(min([y for (y, _st) in stores_by_year])),
                "end": int(max([y for (y, _st) in stores_by_year])),
            } if stores_by_year else ({"start": int(years[0]), "end": int(years[1])} if years else None),
            "count": int(len(pts)),
            "points": pts,
        }
    )


@app.route('/api/weather_profile')
def api_weather_profile():
    if OfflineWeatherStore is None:
        return jsonify({"error": "Offline store unavailable"}), 400

    session_id = _resolve_request_session_id(create=True)
    job_id = str(request.args.get('job_id') or '').strip()
    progress_session_id = str(session_id) if session_id else None
    progress_active = False

    try:
        lat = float(request.args.get('lat', ''))
        lon = float(request.args.get('lon', ''))
    except Exception:
        return jsonify({"error": "Missing or invalid lat/lon"}), 400

    years_selected = _parse_years_csv(request.args.get('years'))
    if not years_selected:
        try:
            year_raw = request.args.get('year')
            years_selected = [int(year_raw)] if year_raw is not None else [2025]
        except Exception:
            years_selected = [2025]

    mode = _normalize_climate_mode(request.args.get('mode'))
    start_date_raw = str(request.args.get('start_date') or '').strip()
    end_date_raw = str(request.args.get('end_date') or '').strip()
    if not start_date_raw or not end_date_raw:
        return jsonify({"error": "Missing start_date/end_date"}), 400

    try:
        start_in = _dt.date.fromisoformat(start_date_raw)
        end_in = _dt.date.fromisoformat(end_date_raw)
    except Exception:
        return jsonify({"error": "Invalid start_date/end_date"}), 400

    anchor_year = int(max(years_selected))
    try:
        start_date = _dt.date(anchor_year, int(start_in.month), int(start_in.day))
        end_date = _dt.date(anchor_year, int(end_in.month), int(end_in.day))
    except Exception:
        return jsonify({"error": "Date range is not valid for selected years"}), 400
    if end_date < start_date:
        return jsonify({"error": "end_date must be on or after start_date"}), 400

    temp_cold = _opt_float_arg('lucky_temp_cold')
    temp_hot = _opt_float_arg('lucky_temp_hot')
    rain_max = _opt_float_arg('lucky_rain_max')
    wind_max = _opt_float_arg('lucky_wind_max')
    if temp_cold is None:
        temp_cold = 5.0
    if temp_hot is None:
        temp_hot = 30.0
    if rain_max is None:
        rain_max = 10.0
    if wind_max is None:
        wind_max = 4.0

    stores_by_year: list[tuple[int, Any, str]] = []
    tile_center_lat = None
    tile_center_lon = None
    for y in years_selected:
        try:
            store = _resolve_offline_store_for_year(int(y), point=(float(lat), float(lon)))
        except Exception:
            store = None
        if store is None:
            continue
        tile_id = _tile_id_for_point_or_edge(store, float(lat), float(lon))
        if not tile_id:
            continue
        if tile_center_lat is None or tile_center_lon is None:
            tlat, tlon = _lookup_tile_center(store, str(tile_id))
            tile_center_lat = tlat if tlat is not None else tile_center_lat
            tile_center_lon = tlon if tlon is not None else tile_center_lon
        stores_by_year.append((int(y), store, str(tile_id)))

    if not stores_by_year:
        return jsonify({"error": "Selected point is outside offline weather coverage"}), 400

    total_days = (end_date - start_date).days + 1
    monthly_total_steps = 0
    for sample_year, _store, _tile_id in stores_by_year:
        for month in range(1, 13):
            try:
                if int(month) == 12:
                    month_end = _dt.date(int(sample_year) + 1, 1, 1) - _dt.timedelta(days=1)
                else:
                    month_end = _dt.date(int(sample_year), int(month) + 1, 1) - _dt.timedelta(days=1)
            except Exception:
                continue
            monthly_total_steps += int(month_end.day)
    finalize_steps = 1
    if job_id:
        progress_total = (total_days * len(stores_by_year)) + monthly_total_steps + finalize_steps
        progress_init(job_id, progress_total, session_id=progress_session_id)
        progress_active = True
    series: list[dict[str, Any]] = []
    summary_temps: list[float] = []
    summary_rains: list[float] = []
    summary_winds: list[float] = []
    summary_dirs: list[float] = []
    summary_temp_p25s: list[float] = []
    summary_temp_p75s: list[float] = []
    lucky_days = 0
    rain_days = 0
    calm_days = 0

    try:
        for idx in range(total_days):
            d = start_date + _dt.timedelta(days=idx)
            day_temp_vals: list[float] = []
            day_temp_low_vals: list[float] = []
            day_temp_high_vals: list[float] = []
            day_rain_vals: list[float] = []
            day_wind_vals: list[float] = []
            day_dir_vals: list[float] = []
            for _year, store, tile_id in stores_by_year:
                try:
                    stats = store.get_stats_for_tile(tile_id, int(d.month), int(d.day))
                except Exception:
                    stats = None
                if progress_active:
                    progress_tick(job_id, 1, session_id=progress_session_id)
                if not stats:
                    continue

                if mode == 'full_day':
                    temp_val = _finite_float(stats.get('temperature_c'))
                    temp_low = _finite_float(stats.get('temp_hist_p25'))
                    temp_high = _finite_float(stats.get('temp_hist_p75'))
                else:
                    temp_val = _finite_float(stats.get('temp_day_median'))
                    temp_low = _finite_float(stats.get('temp_day_p25'))
                    temp_high = _finite_float(stats.get('temp_day_p75'))
                    if temp_low is None:
                        temp_low = _finite_float(stats.get('temp_hist_p25'))
                    if temp_high is None:
                        temp_high = _finite_float(stats.get('temp_hist_p75'))
                if temp_val is None and temp_low is not None and temp_high is not None:
                    temp_val = 0.5 * (temp_low + temp_high)

                rain_val = _finite_float(stats.get('precipitation_mm'))
                if rain_val is None:
                    rain_val = _finite_float(stats.get('rain_typical_mm'))
                wind_speed = _finite_float(stats.get('wind_speed_ms'))
                wind_dir = _finite_float(stats.get('wind_dir_deg'))

                if temp_val is not None:
                    day_temp_vals.append(temp_val)
                if temp_low is not None:
                    day_temp_low_vals.append(temp_low)
                if temp_high is not None:
                    day_temp_high_vals.append(temp_high)
                if rain_val is not None:
                    day_rain_vals.append(max(0.0, rain_val))
                if wind_speed is not None:
                    day_wind_vals.append(max(0.0, wind_speed))
                if wind_dir is not None:
                    day_dir_vals.append(wind_dir)

            temp_series = _median_value(day_temp_vals)
            temp_p25 = _percentile(day_temp_vals, 25.0) if len(day_temp_vals) >= 2 else _mean_value(day_temp_low_vals)
            temp_p75 = _percentile(day_temp_vals, 75.0) if len(day_temp_vals) >= 2 else _mean_value(day_temp_high_vals)
            rain_series = _mean_value(day_rain_vals)
            wind_speed_series = _mean_value(day_wind_vals)
            wind_dir_series = _circular_mean_deg(day_dir_vals)
            lucky = _is_lucky_profile_day(
                temp_series,
                rain_series,
                wind_speed_series,
                temp_cold=float(temp_cold),
                temp_hot=float(temp_hot),
                rain_max=float(rain_max),
                wind_max=float(wind_max),
            )

            if temp_series is not None:
                summary_temps.append(temp_series)
            if rain_series is not None:
                summary_rains.append(rain_series)
                if rain_series >= 1.0:
                    rain_days += 1
            if wind_speed_series is not None:
                summary_winds.append(wind_speed_series)
                if wind_speed_series <= 2.0:
                    calm_days += 1
            if wind_dir_series is not None:
                summary_dirs.append(wind_dir_series)
            if temp_p25 is not None:
                summary_temp_p25s.append(temp_p25)
            if temp_p75 is not None:
                summary_temp_p75s.append(temp_p75)
            if lucky:
                lucky_days += 1

            series.append(
                {
                    "day_index": int(idx + 1),
                    "date": d.isoformat(),
                    "temp": temp_series,
                    "temp_p25": temp_p25,
                    "temp_p75": temp_p75,
                    "rain": rain_series,
                    "wind_speed": wind_speed_series,
                    "wind_dir": wind_dir_series,
                    "lucky": lucky,
                }
            )

        if not series:
            return jsonify({"error": "No profile data available for selected point"}), 404

        resolved_location = _reverse_geocode_location(float(lat), float(lon), allow_online=False)
        resolved_label = resolved_location.get('label') if isinstance(resolved_location, dict) else None

        summary = {
            "temp_mean": _mean_value(summary_temps),
            "temp_min": min(summary_temps) if summary_temps else None,
            "temp_max": max(summary_temps) if summary_temps else None,
            "rain_mean": _mean_value(summary_rains),
            "rain_sum": float(sum(summary_rains)) if summary_rains else 0.0,
            "rain_days": int(rain_days),
            "wind_speed": _mean_value(summary_winds),
            "wind_dir": _circular_mean_deg(summary_dirs),
            "calm_days": int(calm_days),
            "lucky_days": int(lucky_days),
            "total_days": int(total_days),
            "typical_temp_min": _mean_value(summary_temp_p25s),
            "typical_temp_max": _mean_value(summary_temp_p75s),
            "typical_rain": _median_value(summary_rains),
        }
        monthly_temp_means: list[float | None] = []
        monthly_rain_totals: list[float | None] = []
        for month in range(1, 13):
            month_temp_per_year: list[float] = []
            month_rain_per_year: list[float] = []
            for sample_year, store, tile_id in stores_by_year:
                try:
                    if int(month) == 12:
                        month_end = _dt.date(int(sample_year) + 1, 1, 1) - _dt.timedelta(days=1)
                    else:
                        month_end = _dt.date(int(sample_year), int(month) + 1, 1) - _dt.timedelta(days=1)
                except Exception:
                    continue

                year_temp_vals: list[float] = []
                year_rain_vals: list[float] = []
                for day in range(1, int(month_end.day) + 1):
                    try:
                        stats = store.get_stats_for_tile(tile_id, int(month), int(day))
                    except Exception:
                        stats = None
                    if progress_active:
                        progress_tick(job_id, 1, session_id=progress_session_id)
                    if not stats:
                        continue

                    if mode == 'full_day':
                        temp_val = _finite_float(stats.get('temperature_c'))
                    else:
                        temp_val = _finite_float(stats.get('temp_day_median'))
                        if temp_val is None:
                            low_val = _finite_float(stats.get('temp_day_p25'))
                            high_val = _finite_float(stats.get('temp_day_p75'))
                            if low_val is not None and high_val is not None:
                                temp_val = 0.5 * (low_val + high_val)
                    rain_val = _finite_float(stats.get('precipitation_mm'))
                    if rain_val is None:
                        rain_val = _finite_float(stats.get('rain_typical_mm'))

                    if temp_val is not None:
                        year_temp_vals.append(float(temp_val))
                    if rain_val is not None:
                        year_rain_vals.append(max(0.0, float(rain_val)))

                if year_temp_vals:
                    month_temp_per_year.append(float(sum(year_temp_vals) / len(year_temp_vals)))
                if year_rain_vals:
                    month_rain_per_year.append(float(sum(year_rain_vals)))

            monthly_temp_means.append(_mean_value(month_temp_per_year))
            monthly_rain_totals.append(_mean_value(month_rain_per_year))

        response_payload = {
            "meta": {
                "location": str(resolved_label or _format_location_label(tile_center_lat, tile_center_lon)),
                "location_name": str(resolved_location.get('name')) if isinstance(resolved_location, dict) and resolved_location.get('name') else None,
                "location_country": str(resolved_location.get('country')) if isinstance(resolved_location, dict) and resolved_location.get('country') else None,
                "app_version": APP_VERSION,
                "point": {"lat": float(lat), "lon": float(lon)},
                "tile_center": {
                    "lat": tile_center_lat,
                    "lon": tile_center_lon,
                },
                "years": [int(y) for (y, _store, _tile) in stores_by_year],
                "mode": str(mode),
                "start": start_date.isoformat(),
                "end": end_date.isoformat(),
            },
            "summary": summary,
            "monthly": {
                "month_labels": ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'],
                "temp_mean_c": monthly_temp_means,
                "rain_total_mm": monthly_rain_totals,
            },
            "series": series,
        }
        if progress_active:
            progress_tick(job_id, finalize_steps, session_id=progress_session_id)
        return jsonify(response_payload)
    finally:
        if progress_active:
            progress_done(job_id, session_id=progress_session_id)


@app.route('/api/explore/climate_profile')
def api_explore_climate_profile():
    req_started = time.perf_counter()
    timings_ms: dict[str, float] = {}
    if OfflineWeatherStore is None:
        return _api_error_response(400, 'offline-store-unavailable', 'Offline store unavailable')

    try:
        t_ref0 = time.perf_counter()
        ref_count_raw = request.args.get('reference_years')
        ref_count = int(ref_count_raw) if ref_count_raw is not None else 3
    except Exception:
        ref_count = 3
    ref_count = max(1, min(5, int(ref_count)))

    # Explicit years (the Explore reference-year selection: all years, the last three
    # or one single year) take precedence over the count; every requested year must be
    # a complete reference year, otherwise the request fails instead of silently
    # showing a different period.
    explicit_years = _parse_years_csv(request.args.get('years'))
    if explicit_years:
        _latest, audits = _resolve_complete_reference_years(1)
        complete_set = {int(a.get('year')) for a in audits if a.get('complete') and a.get('year') is not None}
        if not audits:
            for n in range(5, 0, -1):
                ys, _a = _resolve_complete_reference_years(n)
                if ys:
                    complete_set = {int(y) for y in ys}
                    break
        missing = [y for y in explicit_years if y not in complete_set]
        if missing:
            return _api_error_response(
                422,
                'incomplete-reference-year',
                f'Not a complete reference year: {", ".join(str(y) for y in missing)}',
                details={'requested_years': explicit_years, 'available_complete_years': sorted(complete_set, reverse=True)},
            )
        reference_years = sorted(explicit_years, reverse=True)
        ref_count = len(reference_years)
    else:
        reference_years, audits = _resolve_complete_reference_years(ref_count)
    timings_ms['reference_year_resolver'] = max(0.0, (time.perf_counter() - t_ref0) * 1000.0)
    if not reference_years:
        complete_years = sorted([int(a.get('year')) for a in audits if a.get('complete') and a.get('year') is not None], reverse=True)
        return _api_error_response(
            422,
            'insufficient-complete-reference-years',
            f'Need {ref_count} complete years, found {len(complete_years)}',
            details={
                'required_years': ref_count,
                'available_complete_years': complete_years,
                'year_audit': audits,
            },
        )

    tile_id_raw = str(request.args.get('tile_id') or '').strip()
    lat_raw = request.args.get('lat')
    lon_raw = request.args.get('lon')
    point_lat = None
    point_lon = None
    if lat_raw is not None or lon_raw is not None:
        try:
            point_lat = float(lat_raw)
            point_lon = float(lon_raw)
        except Exception:
            return _api_error_response(400, 'invalid-coordinates', 'Missing or invalid lat/lon')

    if not tile_id_raw and (point_lat is None or point_lon is None):
        return _api_error_response(400, 'missing-location', 'Provide lat/lon or tile_id')

    year_rows: dict[int, list[dict[str, Any]]] = {}
    tile_ids_by_year: dict[int, str] = {}
    sources_by_year: dict[int, list[dict[str, Any]]] = {}
    stores_by_year: dict[int, Any] = {}
    tile_id = str(tile_id_raw) if tile_id_raw else ''

    t_tile0 = time.perf_counter()
    for year in reference_years:
        store = _resolve_offline_store_for_year(int(year), point=(point_lat, point_lon) if point_lat is not None and point_lon is not None else None)
        if store is None:
            return _api_error_response(
                422,
                'missing-database',
                f'Missing offline database for year {year}',
                details={'year': int(year)},
            )
        stores_by_year[int(year)] = store
        if tile_id:
            if not _store_has_tile(store, tile_id):
                return _api_error_response(
                    404,
                    'tile-not-found',
                    f'Tile {tile_id} not found for year {year}',
                    details={'tile_id': tile_id, 'year': int(year)},
                )
            tile_ids_by_year[int(year)] = tile_id
            sources_by_year[int(year)] = [{'tile_id': tile_id, 'weight': 1.0}]
            continue
        # A point is interpolated between the surrounding tile centres, as the map
        # overlay draws it. Without interpolation the value would jump wherever the
        # nearest centre changes (Freiburg lies halfway between a Rhine-plain and a
        # Black-Forest tile ~50 km apart: 500 m changed the annual mean by 2.6 K).
        parts = _interpolation_tiles(store, float(point_lat), float(point_lon))
        if not parts:
            candidate = _tile_id_for_point_or_edge(store, float(point_lat), float(point_lon))
            if not candidate:
                return _api_error_response(
                    404,
                    'tile-not-found',
                    f'No tile found for selected coordinates in year {year}',
                    details={'year': int(year), 'lat': float(point_lat), 'lon': float(point_lon)},
                )
            c_lat, c_lon = _lookup_tile_center(store, str(candidate))
            parts = [(str(candidate), 1.0, c_lat, c_lon)]
        tile_ids_by_year[int(year)] = str(parts[0][0])
        srcs = []
        for tid, w, tlat, tlon in parts:
            src = {'tile_id': str(tid), 'weight': round(float(w), 4),
                   'lat': _finite_float(tlat), 'lon': _finite_float(tlon), 'distance_km': None}
            if tlat is not None and tlon is not None:
                src['distance_km'] = round(_haversine_km(float(point_lat), float(point_lon), float(tlat), float(tlon)), 1)
            srcs.append(src)
        sources_by_year[int(year)] = srcs
    timings_ms['tile_resolution'] = max(0.0, (time.perf_counter() - t_tile0) * 1000.0)

    # Each year uses its own real tiles. The yearly databases do not share one grid
    # layout, so the same place can carry different tile ids per year (and the same id
    # can name different places); requiring one shared id would either fail or mix places.
    if not tile_id:
        tile_id = tile_ids_by_year[int(reference_years[0])]

    t_rows0 = time.perf_counter()
    for year in reference_years:
        parts_rows: list[tuple[list[dict[str, Any]], float]] = []
        for src in sources_by_year[int(year)]:
            rows = _fetch_tile_climatology_rows(stores_by_year[int(year)], src['tile_id'])
            if rows:
                parts_rows.append((rows, float(src['weight'])))
        if not parts_rows:
            year_tile = tile_ids_by_year[int(year)]
            return _api_error_response(
                422,
                'missing-climatology-data',
                f'No climatology data for tile {year_tile} in year {year}',
                details={'tile_id': year_tile, 'year': int(year)},
            )
        year_rows[int(year)] = _blend_climatology_rows(parts_rows)
    timings_ms['sqlite_row_fetch'] = max(0.0, (time.perf_counter() - t_rows0) * 1000.0)

    try:
        t_agg0 = time.perf_counter()
        temp_months = _aggregate_temperature_thirds(year_rows)
        precip = _aggregate_precipitation_thirds(year_rows)
        wind_months = _aggregate_wind_monthly_roses(year_rows)
        timings_ms['aggregation'] = max(0.0, (time.perf_counter() - t_agg0) * 1000.0)
    except Exception as e:
        return _api_error_response(
            500,
            'aggregation-failed',
            'Failed to aggregate climate profile',
            details={'error': str(e)},
        )

    center_lat = None
    center_lon = None
    try:
        newest_year = int(reference_years[0])
        center_lat, center_lon = _lookup_tile_center(stores_by_year[newest_year], tile_id)
    except Exception:
        center_lat, center_lon = (None, None)

    timings_ms['total_backend'] = max(0.0, (time.perf_counter() - req_started) * 1000.0)
    return jsonify(
        {
            'meta': {
                'tile_id': str(tile_id),
                'tile_ids_by_year': {str(y): str(t) for y, t in tile_ids_by_year.items()},
                'point': {
                    'lat': _finite_float(point_lat) if point_lat is not None else center_lat,
                    'lon': _finite_float(point_lon) if point_lon is not None else center_lon,
                },
                'tile_center': {
                    'lat': center_lat,
                    'lon': center_lon,
                },
                'reference_years': [int(y) for y in reference_years],
                'reference_year_count': int(len(reference_years)),
                'reference_year_rule': 'explicit_years' if explicit_years else f'latest_{int(ref_count)}_complete_years',
                'spatial': {
                    'method': 'bilinear' if any(len(v) > 1 for v in sources_by_year.values()) else 'single_tile',
                    'grid_km': _store_tile_km(stores_by_year[int(reference_years[0])]),
                    'sources_by_year': {str(y): v for y, v in sources_by_year.items()},
                },
                'timings_ms': {k: round(float(v), 2) for k, v in timings_ms.items()},
                'units': {
                    'temperature': '°C',
                    'precipitation': 'mm',
                    'wind_speed': 'm/s',
                    'wind_direction': 'deg',
                },
                'wind_note': 'Wind rose is computed from daily dominant directions and daily mean speeds.',
            },
            'temperature': {
                'months': temp_months,
            },
            'precipitation': {
                'months': precip['months'],
                'annual_total_mm': precip['annual_total_mm'],
            },
            'wind': {
                'sector_count': 16,
                'sector_width_deg': 22.5,
                'direction_frequency_denominator': 'all_valid_wind_observations_including_calm',
                'speed_distribution_denominator': 'observations_in_direction_sector',
                'empty_sector_pct_representation': None,
                'speed_classes': [
                    {'key': '0.5-<2', 'label': '0.5–<2 m/s', 'min_ms': 0.5, 'max_ms': 2.0},
                    {'key': '2-<5', 'label': '2–<5 m/s', 'min_ms': 2.0, 'max_ms': 5.0},
                    {'key': '5-<8', 'label': '5–<8 m/s', 'min_ms': 5.0, 'max_ms': 8.0},
                    {'key': '>=8', 'label': '>=8 m/s', 'min_ms': 8.0, 'max_ms': None},
                ],
                'months': wind_months,
            },
        }
    )


@app.route('/api/strategy_map')
def api_strategy_map():
    """Alias for /api/strategic_grid (Phase 3 naming)."""
    return api_strategic_grid()


def _get_offline_stats(
    lat: float,
    lon: float,
    month: int,
    day: int,
    *,
    start_year: int | None = None,
    end_year: int | None = None,
    years_selected: list[int] | None = None,
    allow_span_mismatch: bool = False,
    include_per_year: bool = False,
) -> Optional[Dict[str, Any]]:
    requested_years = _normalize_requested_years(
        years_selected=years_selected,
        start_year=start_year,
        end_year=end_year,
    )

    def _annotate_years(stats: Dict[str, Any], years: list[int]) -> Dict[str, Any]:
        used_years = []
        seen_years: set[int] = set()
        for year in years:
            try:
                y = int(year)
            except Exception:
                continue
            if y in seen_years:
                continue
            seen_years.add(y)
            used_years.append(y)
        out = dict(stats)
        if used_years:
            out['_years_start'] = int(min(used_years))
            out['_years_end'] = int(max(used_years))
            out['_years_used'] = [int(year) for year in used_years]
        return out

    def _weighted_mean(values: list[tuple[float, float]]) -> float | None:
        total_weight = 0.0
        total_value = 0.0
        for value, weight in values:
            if not math.isfinite(value):
                continue
            w = float(weight)
            if not math.isfinite(w) or w <= 0:
                continue
            total_weight += w
            total_value += value * w
        if total_weight <= 0:
            return None
        return float(total_value / total_weight)

    def _aggregate_partial_year_stats(stats_by_year: list[tuple[int, Dict[str, Any]]]) -> Dict[str, Any] | None:
        if not stats_by_year:
            return None
        if len(stats_by_year) == 1:
            year, stats = stats_by_year[0]
            return _annotate_years(stats, [year])

        years = [int(year) for year, _stats in stats_by_year]
        first = dict(stats_by_year[0][1])

        temp_vals: list[float] = []
        temp_p25_vals: list[float] = []
        temp_p75_vals: list[float] = []
        temp_std_vals: list[float] = []
        precip_vals: list[float] = []
        rain_prob_vals: list[tuple[float, float]] = []
        rain_typical_vals: list[float] = []
        rain_p25_vals: list[float] = []
        rain_p75_vals: list[float] = []
        rain_p90_vals: list[float] = []
        wind_speed_vals: list[float] = []
        wind_dir_vals: list[float] = []
        wind_var_vals: list[float] = []
        temp_hist_p25_vals: list[float] = []
        temp_hist_p75_vals: list[float] = []
        temp_day_vals: list[float] = []
        temp_day_p25_vals: list[float] = []
        temp_day_p75_vals: list[float] = []
        match_days_total = 0
        samples_daily_total = 0
        samples_day_means_total = 0
        samples_day_hours_total = 0
        samples_rain_total = 0
        samples_wind_total = 0

        for _year, stats in stats_by_year:
            temp = _finite_float(stats.get('temperature_c'))
            if temp is not None:
                temp_vals.append(temp)
            temp_p25 = _finite_float(stats.get('temp_p25'))
            if temp_p25 is not None:
                temp_p25_vals.append(temp_p25)
            temp_p75 = _finite_float(stats.get('temp_p75'))
            if temp_p75 is not None:
                temp_p75_vals.append(temp_p75)
            temp_std = _finite_float(stats.get('temp_std'))
            if temp_std is not None:
                temp_std_vals.append(temp_std)

            precip = _finite_float(stats.get('precipitation_mm'))
            if precip is not None:
                precip_vals.append(max(0.0, precip))
            rain_prob = _finite_float(stats.get('rain_probability'))
            if rain_prob is not None:
                rain_weight = _finite_float(stats.get('_samples_rain'))
                if rain_weight is None:
                    rain_weight = _finite_float(stats.get('_match_days'))
                rain_prob_vals.append((max(0.0, min(1.0, rain_prob)), rain_weight if rain_weight is not None else 1.0))
            rain_typical = _finite_float(stats.get('rain_typical_mm'))
            if rain_typical is not None:
                rain_typical_vals.append(max(0.0, rain_typical))
            rain_p25 = _finite_float(stats.get('rain_hist_p25_mm'))
            if rain_p25 is not None:
                rain_p25_vals.append(max(0.0, rain_p25))
            rain_p75 = _finite_float(stats.get('rain_hist_p75_mm'))
            if rain_p75 is not None:
                rain_p75_vals.append(max(0.0, rain_p75))
            rain_p90 = _finite_float(stats.get('rain_hist_p90_mm'))
            if rain_p90 is not None:
                rain_p90_vals.append(max(0.0, rain_p90))

            wind_speed = _finite_float(stats.get('wind_speed_ms'))
            if wind_speed is not None:
                wind_speed_vals.append(max(0.0, wind_speed))
            wind_dir = _finite_float(stats.get('wind_dir_deg'))
            if wind_dir is not None:
                wind_dir_vals.append(wind_dir)
            wind_var = _finite_float(stats.get('wind_var_deg'))
            if wind_var is not None:
                wind_var_vals.append(max(0.0, wind_var))

            temp_hist_p25 = _finite_float(stats.get('temp_hist_p25'))
            if temp_hist_p25 is not None:
                temp_hist_p25_vals.append(temp_hist_p25)
            temp_hist_p75 = _finite_float(stats.get('temp_hist_p75'))
            if temp_hist_p75 is not None:
                temp_hist_p75_vals.append(temp_hist_p75)
            temp_day = _finite_float(stats.get('temp_day_median'))
            if temp_day is not None:
                temp_day_vals.append(temp_day)
            temp_day_p25 = _finite_float(stats.get('temp_day_p25'))
            if temp_day_p25 is not None:
                temp_day_p25_vals.append(temp_day_p25)
            temp_day_p75 = _finite_float(stats.get('temp_day_p75'))
            if temp_day_p75 is not None:
                temp_day_p75_vals.append(temp_day_p75)

            match_days_total += int(_finite_float(stats.get('_match_days')) or 0)
            samples_daily_total += int(_finite_float(stats.get('_samples_daily')) or 0)
            samples_day_means_total += int(_finite_float(stats.get('_samples_day_means')) or 0)
            samples_day_hours_total += int(_finite_float(stats.get('_samples_day_hours')) or 0)
            samples_rain_total += int(_finite_float(stats.get('_samples_rain')) or 0)
            samples_wind_total += int(_finite_float(stats.get('_samples_wind')) or 0)

        aggregated: Dict[str, Any] = {
            '_offline': True,
            '_provider': first.get('_provider', 'open-meteo'),
            '_temp_source': first.get('_temp_source', 'offline_tile'),
            '_tile_id': first.get('_tile_id'),
            'temperature_c': _median_value(temp_vals),
            'temp_p25': (_percentile(temp_vals, 25.0) if len(temp_vals) >= 2 else _mean_value(temp_p25_vals)),
            'temp_p75': (_percentile(temp_vals, 75.0) if len(temp_vals) >= 2 else _mean_value(temp_p75_vals)),
            'temp_std': _mean_value(temp_std_vals),
            'precipitation_mm': _mean_value(precip_vals),
            'rain_probability': _weighted_mean(rain_prob_vals),
            'rain_typical_mm': _mean_value(rain_typical_vals),
            'rain_hist_p25_mm': _mean_value(rain_p25_vals),
            'rain_hist_p75_mm': _mean_value(rain_p75_vals),
            'rain_hist_p90_mm': _mean_value(rain_p90_vals),
            'wind_speed_ms': _mean_value(wind_speed_vals),
            'wind_dir_deg': _circular_mean_deg(wind_dir_vals),
            'wind_var_deg': _mean_value(wind_var_vals),
            'temp_hist_p25': _mean_value(temp_hist_p25_vals),
            'temp_hist_p75': _mean_value(temp_hist_p75_vals),
            'temp_day_median': _median_value(temp_day_vals),
            'temp_day_p25': (_percentile(temp_day_vals, 25.0) if len(temp_day_vals) >= 2 else _mean_value(temp_day_p25_vals)),
            'temp_day_p75': (_percentile(temp_day_vals, 75.0) if len(temp_day_vals) >= 2 else _mean_value(temp_day_p75_vals)),
            '_match_days': int(match_days_total),
            '_samples_daily': int(samples_daily_total),
            '_samples_day_means': int(samples_day_means_total),
            '_samples_day_hours': int(samples_day_hours_total),
            '_samples_rain': int(samples_rain_total),
            '_samples_wind': int(samples_wind_total),
        }
        if include_per_year:
            # The individual years behind the aggregate (read anyway): lets the tour
            # simulation show the spread between reference years without extra lookups.
            aggregated['_per_year'] = {
                int(year): {k: stats.get(k) for k in ('temp_day_median', 'temperature_c', 'precipitation_mm',
                                                      'wind_speed_ms', 'wind_dir_deg')}
                for year, stats in stats_by_year
            }
        return _annotate_years(aggregated, years)

    candidate_stores: list[Any] = []
    seen: set[int] = set()

    def _add_candidate(store: Any) -> None:
        if store is None:
            return
        try:
            key = id(store)
        except Exception:
            key = 0
        if key in seen:
            return
        if not _store_covers_point(store, float(lat), float(lon)):
            return
        seen.add(key)
        candidate_stores.append(store)

    if requested_years:
        # Explicit year requests must prefer exact-year stores. A global/default
        # offline DB is only a last-resort fallback after the requested spans are
        # exhausted; otherwise a newer single-year DB (for example 2026) can
        # incorrectly satisfy a historical request for 2024/2025.
        probe_years: list[int] = [requested_years[0], requested_years[-1], *reversed(requested_years)]
        for probe_year in probe_years:
            store = _resolve_offline_store_for_year(int(probe_year), point=(float(lat), float(lon)))
            if store is None:
                continue
            if all(_store_supports_year(store, int(year)) for year in requested_years):
                _add_candidate(store)

    for store in candidate_stores:
        try:
            st = store.get_stats(float(lat), float(lon), int(month), int(day))
            if st is None:
                continue
            try:
                if getattr(store, 'cfg', None) is not None and getattr(store.cfg, 'years', None):
                    ys, ye = store.cfg.years  # type: ignore[misc]
                    st = _annotate_years(dict(st), [int(ys), int(ye)])
            except Exception:
                pass
            return st
        except Exception:
            continue

    if allow_span_mismatch and requested_years:
        partial_stats_by_year: list[tuple[int, Dict[str, Any]]] = []
        for probe_year in requested_years:
            try:
                year_int = int(probe_year)
            except Exception:
                continue
            try:
                store = _resolve_offline_store_for_year(year_int, point=(float(lat), float(lon)))
            except Exception:
                store = None
            if store is None or not _store_supports_year(store, year_int) or not _store_covers_point(store, float(lat), float(lon)):
                continue
            try:
                st = store.get_stats(float(lat), float(lon), int(month), int(day))
            except Exception:
                st = None
            if st is None:
                continue
            partial_stats_by_year.append((year_int, _annotate_years(dict(st), [year_int])))

        if partial_stats_by_year:
            aggregated = _aggregate_partial_year_stats(partial_stats_by_year)
            if aggregated is not None:
                return aggregated
            return partial_stats_by_year[0][1]

        try:
            current_default_year = int(_dt.date.today().year) - 1
        except Exception:
            current_default_year = 2025
        search_start = max([current_default_year, *[int(year) for year in requested_years]])
        search_floor = 2000
        try:
            fallback_cfg = getattr(_get_offline_store(), 'cfg', None)
            fallback_years = getattr(fallback_cfg, 'years', None) if fallback_cfg is not None else None
            if fallback_years:
                search_start = max(search_start, int(fallback_years[1]))
                search_floor = min(search_floor, int(fallback_years[0]))
        except Exception:
            pass

        requested_set = {int(year) for year in requested_years}
        for probe_year in range(int(search_start), int(search_floor) - 1, -1):
            if probe_year in requested_set:
                continue
            try:
                store = _resolve_offline_store_for_year(probe_year, point=(float(lat), float(lon)))
            except Exception:
                store = None
            if store is None or not _store_supports_year(store, probe_year) or not _store_covers_point(store, float(lat), float(lon)):
                continue
            try:
                st = store.get_stats(float(lat), float(lon), int(month), int(day))
            except Exception:
                st = None
            if st is None:
                continue
            return _annotate_years(dict(st), [probe_year])

    fallback_store = _get_offline_store()
    if fallback_store is not None and _store_covers_point(fallback_store, float(lat), float(lon)):
        try:
            st = fallback_store.get_stats(float(lat), float(lon), int(month), int(day))
            if st is not None:
                try:
                    if getattr(fallback_store, 'cfg', None) is not None and getattr(fallback_store.cfg, 'years', None):
                        ys, ye = fallback_store.cfg.years  # type: ignore[misc]
                        st = _annotate_years(dict(st), [int(ys), int(ye)])
                except Exception:
                    pass
                return st
        except Exception:
            pass
    return None

# In-memory progress tracking for SSE
PROGRESS: Dict[str, Dict[str, Any]] = {}
PROGRESS_LOCK = threading.Lock()

TOUR_SLOT_JOBS: Dict[str, Dict[str, Any]] = {}
TOUR_SLOT_JOBS_LOCK = threading.Lock()

# Session-scoped SSE stream control to prevent parallel heavy streams
STREAM_LOCK = threading.Lock()
STREAM_TOKENS_BY_SESSION: Dict[str, int] = {}

def _progress_key(job_id: str, session_id: Optional[str]) -> str:
    sid = str(session_id) if _is_valid_session_id(session_id) else 'global'
    return f'{sid}:{job_id}'


def _empty_progress() -> Dict[str, Any]:
    return {"total": 0, "completed": 0, "done": False, "known": False}


def _issue_stream_token(session_id: Optional[str], is_dry_run: bool) -> int:
    if is_dry_run:
        return 0
    sid = str(session_id) if _is_valid_session_id(session_id) else 'global'
    with STREAM_LOCK:
        token = int(STREAM_TOKENS_BY_SESSION.get(sid, 0)) + 1
        STREAM_TOKENS_BY_SESSION[sid] = token
        return token


def _is_stream_token_current(session_id: Optional[str], token: int, is_dry_run: bool) -> bool:
    if is_dry_run:
        return True
    sid = str(session_id) if _is_valid_session_id(session_id) else 'global'
    with STREAM_LOCK:
        return int(STREAM_TOKENS_BY_SESSION.get(sid, 0)) == int(token)


def progress_init(job_id: str, total: int, session_id: Optional[str] = None) -> None:
    with PROGRESS_LOCK:
        PROGRESS[_progress_key(job_id, session_id)] = {
            "total": int(total),
            "completed": 0,
            "done": False,
            "known": True,
            "session_id": str(session_id) if _is_valid_session_id(session_id) else '',
        }

def progress_tick(job_id: str, inc: int = 1, session_id: Optional[str] = None) -> None:
    with PROGRESS_LOCK:
        st = PROGRESS.get(_progress_key(job_id, session_id))
        if st:
            st["completed"] = min(st["completed"] + inc, st["total"])

def progress_done(job_id: str, session_id: Optional[str] = None) -> None:
    with PROGRESS_LOCK:
        st = PROGRESS.get(_progress_key(job_id, session_id))
        if st:
            st["completed"] = st.get("total", st.get("completed", 0))
            st["done"] = True

def _get_progress(job_id: str, session_id: Optional[str] = None) -> Dict[str, Any]:
    with PROGRESS_LOCK:
        st = PROGRESS.get(_progress_key(job_id, session_id))
        if not st:
            return _empty_progress()
        out = dict(st)
        out['known'] = True
        return out


def _tour_slot_job_key(job_id: str, session_id: Optional[str]) -> str:
    return _progress_key(job_id, session_id)


def _set_tour_slot_job(job_id: str, session_id: Optional[str], payload: Dict[str, Any]) -> None:
    with TOUR_SLOT_JOBS_LOCK:
        TOUR_SLOT_JOBS[_tour_slot_job_key(job_id, session_id)] = dict(payload)


def _get_tour_slot_job(job_id: str, session_id: Optional[str]) -> Dict[str, Any] | None:
    with TOUR_SLOT_JOBS_LOCK:
        item = TOUR_SLOT_JOBS.get(_tour_slot_job_key(job_id, session_id))
        return dict(item) if isinstance(item, dict) else None


def _merge_tour_slot_job(job_id: str, session_id: Optional[str], updates: Dict[str, Any]) -> None:
    with TOUR_SLOT_JOBS_LOCK:
        key = _tour_slot_job_key(job_id, session_id)
        cur = dict(TOUR_SLOT_JOBS.get(key) or {})
        cur.update(dict(updates or {}))
        TOUR_SLOT_JOBS[key] = cur


def _slot_start_count(anchor_year: int, step_days: int) -> int:
    try:
        step_i = max(1, int(step_days))
        d = _dt.date(int(anchor_year), 1, 1)
        end = _dt.date(int(anchor_year), 12, 31)
        count = 0
        while d <= end:
            count += 1
            d += _dt.timedelta(days=step_i)
        return max(1, count)
    except Exception:
        return 53 if int(step_days or 7) >= 7 else 366


SIM_CACHE_DIR = BASE_DIR / 'cache' / 'simulations'
SIM_CACHE_TTL_S = 30 * 86400
SIM_CACHE_VERSION = 1
_SIM_FILE_HASHES: Dict[str, tuple] = {}


def _sim_file_hash(path: str) -> str:
    """Content hash of the route file (cached by path, size and mtime)."""
    import hashlib
    st = os.stat(path)
    sig = (st.st_size, st.st_mtime_ns)
    hit = _SIM_FILE_HASHES.get(path)
    if hit and hit[0] == sig:
        return hit[1]
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    _SIM_FILE_HASHES[path] = (sig, h.hexdigest())
    return h.hexdigest()


def _sim_cache_key(meta: Dict[str, Any]) -> Optional[str]:
    """Everything the simulation result depends on. Not the exact start date: the run
    evaluates every start date of the anchor year, so another date in the same year gives
    the same result."""
    import hashlib
    try:
        parts = {k: v for k, v in meta.items() if k != 'gpx_path'}
        parts['gpx_sha1'] = _sim_file_hash(str(meta['gpx_path']))
        parts['boundaries_km'] = [round(float(v), 3) for v in meta.get('boundaries_km') or []]
        parts['v'] = SIM_CACHE_VERSION
        return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]
    except Exception:
        return None


def _sim_cache_get(key: Optional[str]) -> Optional[Dict[str, Any]]:
    if not key:
        return None
    path = SIM_CACHE_DIR / f'{key}.json'
    try:
        if time.time() - path.stat().st_mtime > SIM_CACHE_TTL_S:
            return None
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return None


def _sim_cache_put(key: Optional[str], result: Any) -> None:
    if not key or not isinstance(result, dict):
        return
    try:
        SIM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SIM_CACHE_DIR / f'{key}.{threading.get_ident()}.part'
        tmp.write_text(json.dumps({'created_at': time.time(), 'result': result}, default=str), encoding='utf-8')
        tmp.replace(SIM_CACHE_DIR / f'{key}.json')
    except Exception:
        pass


def _run_tour_slot_optimizer_job(
    *,
    cache_key: Optional[str] = None,
    job_id: str,
    session_id: Optional[str],
    route_data: Dict[str, Any],
    total_days: int,
    rest_day_indexes: list[int],
    boundaries_km: list[float],
    years_selected: list[int],
    anchor_year: int,
    direction_mode: str,
    objective_mode: str,
    slot_step_days: int,
    lucky_thresholds: Dict[str, float],
    top_n: int,
) -> None:
    try:
        _merge_tour_slot_job(job_id, session_id, {
            'status': 'running',
            'started_at': time.time(),
            'error': None,
        })

        def _weather_lookup(lat: float, lon: float, month: int, day: int, years: list[int]) -> Dict[str, Any] | None:
            try:
                stats = _get_offline_stats(
                    float(lat),
                    float(lon),
                    int(month),
                    int(day),
                    years_selected=[int(y) for y in years],
                    allow_span_mismatch=True,
                    include_per_year=True,
                )
                return dict(stats) if isinstance(stats, dict) else None
            except Exception:
                return None

        result = optimize_tour_slots(  # type: ignore[misc]
            route_data=route_data,
            total_days=int(total_days),
            rest_day_indexes=list(rest_day_indexes or []),
            boundaries_km=list(boundaries_km or []),
            years_selected=[int(y) for y in years_selected],
            anchor_year=int(anchor_year),
            direction_mode=str(direction_mode or 'auto_compare'),
            objective_mode=str(objective_mode or 'most_lucky_days'),
            slot_step_days=int(slot_step_days),
            lucky_thresholds=dict(lucky_thresholds or {}),
            top_n=int(top_n),
            weather_lookup=_weather_lookup,
            progress_cb=lambda: progress_tick(job_id, 1, session_id=session_id),
        )
        progress_done(job_id, session_id=session_id)
        _sim_cache_put(cache_key, result)
        _merge_tour_slot_job(job_id, session_id, {
            'status': 'done',
            'finished_at': time.time(),
            'result': result,
            'error': None,
        })
    except Exception as exc:
        progress_done(job_id, session_id=session_id)
        _merge_tour_slot_job(job_id, session_id, {
            'status': 'error',
            'finished_at': time.time(),
            'error': str(exc),
        })


# -------------------- Session persistence --------------------
def _read_gpx_track_name(path_like: Any) -> str:
    try:
        path = Path(str(path_like or ''))
        if not path.exists() or not path.is_file():
            return ''
        root = ET.parse(str(path)).getroot()
        for xpath in ('.//{*}trk/{*}name', './/{*}rte/{*}name', './/{*}name'):
            node = root.find(xpath)
            text = str(getattr(node, 'text', '') or '').strip()
            if text:
                return text.replace('/', ' - ').replace('\\', ' - ').strip()
    except Exception:
        return ''
    return ''


def _display_gpx_name_for_path(path_like: Any, preferred_name: Any = None) -> str:
    try:
        path = Path(str(path_like or ''))
        preferred = str(preferred_name or '').strip()
        if preferred:
            return preferred
        if path.name.startswith('uploaded_'):
            track_name = _read_gpx_track_name(path)
            if track_name:
                return f'{track_name}.gpx'
        if path.name:
            return path.name
    except Exception:
        pass
    return str(preferred_name or '').strip() or 'Loaded route.gpx'


def load_session_state(session_id: Optional[str] = None) -> Dict[str, Any]:
    if session_id is None:
        session_id = _resolve_request_session_id(create=True)
    with SESSION_STORE_LOCK:
        _load_session_store_locked()
        selected_session_id = session_id
        if not _is_valid_session_id(selected_session_id):
            selected_session_id = _select_restore_session_id_locked()
        if not _is_valid_session_id(selected_session_id):
            selected_session_id = _new_session_id()
        state = SESSION_STORE.get(str(selected_session_id))
        if state is None:
            state = _normalize_session_state(None)
            SESSION_STORE[str(selected_session_id)] = state
            _write_session_store_locked()
        return dict(state)


def save_session_state(updates: Dict[str, Any], session_id: Optional[str] = None) -> None:
    try:
        log.info('[SESSION] Saving state')
        if session_id is None:
            session_id = _resolve_request_session_id(create=True)
        with SESSION_STORE_LOCK:
            _load_session_store_locked()
            if not _is_valid_session_id(session_id):
                session_id = _select_restore_session_id_locked() or _new_session_id()
            state = dict(SESSION_STORE.get(str(session_id)) or _normalize_session_state(None))
            state.update({
                key: value
                for key, value in updates.items()
                if value is not None
            })
            state['_updated_at'] = time.time()
            SESSION_STORE[str(session_id)] = _normalize_session_state(state)
            _write_session_store_locked()
    except Exception as e:
        log.warning('[SESSION] Save failed: %s', e)


def restore_gpx_on_start() -> None:
    """If a last GPX path exists, try sampling to verify and warm up."""
    try:
        st = load_session_state()
        p = st.get('last_gpx_path')
        if p:
            path = Path(p)
            if path.exists():
                log.info('[SESSION] Restored previous session')
                log.info('[SESSION] GPX loaded: %s', path)
                step_km = float(st.get('glyph_spacing_km') or 60.0)
                try:
                    sampled_points, route_feature = sample_route(str(path), step_km=step_km)
                    # Warm debug artifacts minimally
                    import json
                    with open(DEBUG_DIR / 'sampled_points.json', 'w', encoding='utf-8') as fsp:
                        json.dump([{"lat": lat, "lon": lon} for (lat, lon) in sampled_points], fsp, ensure_ascii=False, indent=2)
                    log.info('[SESSION] GPX restored successfully')
                except Exception as e:
                    log.warning('[SESSION] GPX restore sampling failed: %s', e)
            else:
                log.warning('[SESSION] Last GPX missing: %s', path)
        else:
            # No prior session
            pass
    except Exception as e:
        log.warning('[SESSION] Restore failed: %s', e)


@app.route('/')
def index():
    resp = send_from_directory(app.static_folder, 'index.html')
    try:
        resp.headers['Cache-Control'] = 'no-store, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
    except Exception:
        pass
    return resp


@app.route('/map.js')
def map_js():
    resp = send_from_directory(app.static_folder, 'map.js')
    try:
        resp.headers['Cache-Control'] = 'no-store, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
    except Exception:
        pass
    return resp


def _frontend_bundle_version() -> str:
    try:
        map_path = Path(app.static_folder) / 'map.js'
        st = map_path.stat()
        return f'{_live_code_version()}:{int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000)))}'
    except Exception:
        return str(APP_VERSION)


@app.route('/api/frontend_version')
def api_frontend_version():
    # version: the client bundle served now (code on disk + map.js stamp);
    # app_version: the running backend (code it was started from).
    resp = jsonify({
        'version': _frontend_bundle_version(),
        'app_version': APP_VERSION,
        'server_started_at': APP_STARTED_AT,
        'server_code_changed': _backend_code_changed_since_start(),
    })
    try:
        resp.headers['Cache-Control'] = 'no-store, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
    except Exception:
        pass
    return resp


@app.route('/assets/<path:filename>')
def shared_assets(filename):
    resp = send_from_directory(str(ASSETS_DIR), filename)
    try:
        resp.headers['Cache-Control'] = 'no-store, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
    except Exception:
        pass
    return resp


@app.route('/profile.js')
def profile_js():
    resp = send_from_directory(app.static_folder, 'profile.js')
    try:
        resp.headers['Cache-Control'] = 'no-store, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
    except Exception:
        pass
    return resp


@app.route('/ne_110m_land.geojson')
def ne_110m_land_geojson():
    """Public-domain Natural Earth land polygons (110m) for coastline masking."""
    resp = send_from_directory(app.static_folder, 'ne_110m_land.geojson')
    try:
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    except Exception:
        pass
    return resp


@app.route('/ne_50m_land.geojson')
def ne_50m_land_geojson():
    """Public-domain Natural Earth land polygons (50m) for improved shoreline rendering."""
    resp = send_from_directory(app.static_folder, 'ne_50m_land.geojson')
    try:
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    except Exception:
        pass
    return resp


@app.route('/ne_10m_land.geojson')
def ne_10m_land_geojson():
    """Public-domain Natural Earth land polygons (10m) for high-zoom shoreline rendering."""
    resp = send_from_directory(app.static_folder, 'ne_10m_land.geojson')
    try:
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    except Exception:
        pass
    return resp


@app.route('/ne_10m_land_europe.geojson')
def ne_10m_land_europe_geojson():
    """Public-domain Natural Earth land polygons (10m), preclipped to Europe+Med+Iceland for faster loading."""
    resp = send_from_directory(app.static_folder, 'ne_10m_land_europe.geojson')
    try:
        resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    except Exception:
        pass
    return resp


@app.route('/api/upload_gpx', methods=['POST'])
def upload_gpx():
    try:
        session_id = _resolve_request_session_id(create=True)
        f = request.files.get('file')
        if not f:
            return jsonify({"error": "No file uploaded"}), 400
        name = f.filename or 'route.gpx'
        try:
            original_name = Path(name).name
        except Exception:
            original_name = str(name)
        if not name.lower().endswith('.gpx'):
            return jsonify({"error": "Only .gpx files allowed"}), 400
        ts = int(time.time())
        upload_dir = _session_upload_dir(str(session_id))
        safe_name = f"uploaded_{ts}_{uuid.uuid4().hex[:12]}.gpx"
        out_path = upload_dir / safe_name
        f.save(str(out_path))
        log.info('[UPLOAD] Saved %s', out_path)
        # Persist session update
        try:
            save_session_state({
                "last_gpx_path": str(out_path),
                "last_gpx_name": _display_gpx_name_for_path(out_path, original_name),
            }, session_id=str(session_id))
        except Exception:
            pass
        return jsonify({"path": str(out_path), "name": safe_name, "original_name": str(original_name)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/upload_gpx_text', methods=['POST'])
def upload_gpx_text():
    """Import embedded GPX XML text (used by Tour project files)."""
    try:
        session_id = _resolve_request_session_id(create=True)
        data = request.get_json(silent=True) or {}
        content = str(data.get('content') or '')
        name = str(data.get('name') or 'route.gpx').strip() or 'route.gpx'
        original_name = Path(name).name
        if not original_name.lower().endswith('.gpx'):
            original_name = f"{original_name}.gpx"
        if not content.strip():
            return jsonify({"error": "No GPX content provided"}), 400
        if '<gpx' not in content.lower():
            return jsonify({"error": "Invalid GPX content"}), 400

        ts = int(time.time())
        upload_dir = _session_upload_dir(str(session_id))
        safe_name = f"uploaded_{ts}_{uuid.uuid4().hex[:12]}.gpx"
        out_path = upload_dir / safe_name
        out_path.write_text(content, encoding='utf-8')

        # Quick structural validation before activating as current route.
        try:
            ET.parse(out_path)
        except Exception:
            try:
                out_path.unlink(missing_ok=True)
            except Exception:
                pass
            return jsonify({"error": "Uploaded GPX content is not parseable"}), 400

        save_session_state({
            "last_gpx_path": str(out_path),
            "last_gpx_name": _display_gpx_name_for_path(out_path, original_name),
        }, session_id=str(session_id))

        log.info('[UPLOAD] Saved embedded GPX %s', out_path)
        return jsonify({
            "path": str(out_path),
            "name": safe_name,
            "original_name": str(original_name),
            "session_id": str(session_id),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/gpx_content', methods=['GET'])
def api_gpx_content():
    """Return the active GPX as raw XML text for .tour project serialization."""
    try:
        session_id = _resolve_request_session_id(create=True)
        path = _resolve_session_gpx(None, session_id=str(session_id) if session_id else None)
        if not path.exists() or path.suffix.lower() != '.gpx':
            return jsonify({"error": "No active GPX route"}), 404
        text = path.read_text(encoding='utf-8', errors='replace')
        name = _display_gpx_name_for_path(path, str(path.name))
        return jsonify({
            "path": str(path),
            "name": str(name),
            "content": text,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/map')
def api_map():
    date = request.args.get('date', None)  # expected MM-DD
    gpx_override = request.args.get('gpx_path')
    tour_planning_param = request.args.get('tour_planning', '1')  # default ON
    job_id = request.args.get('job_id')
    session_id = _resolve_request_session_id(create=True)
    if not date or len(date) != 5 or '-' not in date:
        return jsonify({"error": "Provide date as MM-DD"}), 400
    try:
        month, day = map(int, date.split('-'))
    except Exception:
        return jsonify({"error": "Invalid date format"}), 400

    try:
        gpx_path = _resolve_session_gpx(gpx_override, session_id=str(session_id) if session_id else None)
        log.info('[STEP] Loading GPX track: %s', gpx_path)
        # Optional sampling controls
        step_km_param = request.args.get('step_km')
        max_points_param = request.args.get('max_points')
        grid_deg_param = request.args.get('grid_deg')
        fetch_mode = request.args.get('mode', 'single_day')  # default to 'single_day'
        active_hours_param = request.args.get('active_hours') or request.args.get('ride_hours')
        active_hour_start, active_hour_end = _parse_active_hours(active_hours_param)
        try:
            step_km = float(step_km_param) if step_km_param else 25.0
        except Exception:
            step_km = 25.0
        sampled_points, route_feature = sample_route(str(gpx_path), step_km=step_km)
        if max_points_param:
            try:
                max_points = int(max_points_param)
                if max_points > 0:
                    sampled_points = sampled_points[:max_points]
            except Exception:
                pass
        try:
            grid_deg = float(grid_deg_param) if grid_deg_param else 0.25
            if grid_deg <= 0:
                grid_deg = 0.25
        except Exception:
            grid_deg = 0.25
        log.info('[STEP] Sampling route points: %d points sampled; first=%s', len(sampled_points), sampled_points[0])
        if job_id:
            progress_init(job_id, len(sampled_points), session_id=str(session_id) if session_id else None)
    except Exception as e:
        return jsonify({"error": f"Route error: {e}"}), 500

    # Point-based weather retrieval for each sampled route point using Open-Meteo
    stations_features = []
    links_collection = {"type": "FeatureCollection", "features": []}  # No links in point-based approach
    debug_first = []

    # Simple in-memory cache to reduce API calls for nearby points
    df_cache: Dict[str, Any] = {}

    # Tour planning optimization: compute stats once per day and reuse
    tour_planning = tour_planning_param not in ('0', 'false', 'False')
    if tour_planning and sampled_points:
        log.info('[PLAN] Tour planning mode: single fetch per day (reuse stats)')
        # Representative point: midpoint of route
        idx = len(sampled_points) // 2
        rep_lat, rep_lon = sampled_points[idx]
        # Stats cache key by rounded lat/lon + month/day
        key_latlon = f"{round(rep_lat, 2)},{round(rep_lon, 2)}"
        stats_cache_name = f"stats_lat{round(rep_lat,2):.2f}_lon{round(rep_lon,2):.2f}_m{month:02d}_d{day:02d}.json"
        stats_cache_path = STATS_CACHE_DIR / stats_cache_name
        stats: Dict[str, Any]
        matches: int
        if stats_cache_path.exists():
            try:
                stats = __import__('json').load(open(stats_cache_path, 'r', encoding='utf-8'))
                matches = int(stats.get('_match_days', 0))
                if not _stats_has_temperature_summary_fields(stats):
                    stats = {}
                    matches = 0
                    log.info('[CACHE] stale %s (missing temp summary fields) -> recompute', stats_cache_name)
                else:
                    stats = _ensure_temperature_summary_fields(stats)
                    log.info('[CACHE] hit %s', stats_cache_name)
            except Exception:
                stats = {}
                matches = 0
        if not stats_cache_path.exists() or not stats:
            # Offline-first: try tile store before any online requests
            offline_stats = _get_offline_stats(rep_lat, rep_lon, month, day)
            if offline_stats is not None:
                stats = dict(offline_stats)
                stats = _ensure_temperature_summary_fields(stats)
                matches = int(stats.get('_match_days', 0) or 0)
                log.info('[OFFLINE] Representative hit tile=%s match_days=%d', stats.get('_tile_id'), matches)
            else:
                if _offline_strict_enabled() and _get_offline_store() is not None:
                    log.warning('[OFFLINE] strict mode: representative point not covered by offline DB')
                    stations_collection = {"type": "FeatureCollection", "features": []}
                    return jsonify({
                        "route": route_feature,
                        "stations": stations_collection,
                        "links": links_collection,
                        "note": "Offline strict mode: no offline data for representative point/day."
                    }), 503

                # Build date range and fetch using Open-Meteo with built-in caching/rate-limit
                log.info('[STEP] Fetching Open-Meteo daily: representative (%.5f, %.5f) mode=%s', rep_lat, rep_lon, fetch_mode)
                if fetch_mode == 'single_day':
                    df = fetch_daily_weather_same_day(rep_lat, rep_lon, month, day)
                else:
                    df = fetch_daily_weather(rep_lat, rep_lon, month, day)
                # Threshold depends on mode: in single-day mode expect ~years_window rows
                min_rows = 1 if fetch_mode == 'single_day' else 30
                if df is None or len(df) < min_rows:
                    log.warning('[PLAN] Representative fetch unavailable (429/cache miss); returning empty stations')
                    stations_collection = {"type": "FeatureCollection", "features": []}
                    return jsonify({
                        "route": route_feature,
                        "stations": stations_collection,
                        "links": links_collection,
                        "note": "Weather temporarily unavailable; try again shortly."
                    })
                stats, matches = compute_weather_statistics(df, month, day)
                # Compute daytime temperature from hourly data and override temp fields
                try:
                    dfh = fetch_hourly_weather_same_day(rep_lat, rep_lon, month, day)
                    dt_stats, dt_points = compute_daytime_temperature_statistics(
                        dfh,
                        month,
                        day,
                        start_hour=active_hour_start,
                        end_hour=active_hour_end,
                    )
                    stats.update(dt_stats)
                    stats['_temp_source'] = 'hourly_daytime'
                except Exception as e:
                    log.warning('[WEATHER] Daytime temp unavailable: %s', e)
                stats = _ensure_temperature_summary_fields(stats)
                # Save stats to cache
                try:
                    s = {**stats, '_match_days': matches}
                    __import__('json').dump(s, open(stats_cache_path, 'w', encoding='utf-8'))
                    log.info('[CACHE] miss -> saved %s', stats_cache_name)
                except Exception:
                    pass

        # Reuse stats for all points (single tour day)
        for i, (lat, lon) in enumerate(sampled_points):
            try:
                svg = generate_glyph_v2(stats, debug=False)
                feature = {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "properties": {
                        **stats,
                        "svg": svg,
                        "station_id": f"point_{i}",
                        "station_name": f"Route Point {i}",
                        "station_lat": lat,
                        "station_lon": lon,
                        "min_distance_to_route_km": 0.0,
                        "usage_count": 1,
                        "_match_days": matches,
                        "_source_mode": "tour_planning_reused"
                    }
                }
                stations_features.append(feature)
                if i < 5:
                    debug_first.append({
                        "route_point": {"lat": lat, "lon": lon},
                        "stats_preview": feature["properties"],
                    })
            except Exception as e:
                log.warning('Point %d: stats compose error: %s', i, e)
        # Skip individual per-point fetching in tour planning mode
    else:
        # Per-point mode: provider already uses monthly window
        def _quantize(v: float, g: float) -> float:
            return round(v / g) * g

        for i, (lat, lon) in enumerate(sampled_points):
            try:
                # Priority: (1) disk stats cache, (2) offline SQLite tile DB, (3) online API.
                qlat = _quantize(lat, grid_deg)
                qlon = _quantize(lon, grid_deg)
                stats_name = f"stats_lat{qlat:.2f}_lon{qlon:.2f}_m{month:02d}_d{day:02d}_{fetch_mode}.json"
                stats_path = STATS_CACHE_DIR / stats_name

                cache_hit = False
                stats: Dict[str, Any]
                matching: int
                if stats_path.exists():
                    try:
                        stats = __import__('json').load(open(stats_path, 'r', encoding='utf-8'))
                        matching = int(stats.get('_match_days', 0) or 0)
                        if _stats_has_rain_percentiles(stats) and _stats_has_temperature_summary_fields(stats):
                            stats = _ensure_temperature_summary_fields(stats)
                            cache_hit = True
                            log.info('[CACHE] hit %s', stats_name)
                        else:
                            cache_hit = False
                            log.info('[CACHE] stale %s (missing rain percentiles or temp summary fields) -> recompute', stats_name)
                    except Exception:
                        cache_hit = False

                if not cache_hit:
                    offline_stats = _get_offline_stats(lat, lon, month, day)
                    if offline_stats is not None:
                        stats = dict(offline_stats)
                        matching = int(stats.get('_match_days', 0) or 0)
                        log.info('[OFFLINE] Point %d hit tile=%s match_days=%d', i, stats.get('_tile_id'), matching)
                        # Persist offline stats into disk cache to avoid re-checking the DB next time.
                        try:
                            s = {**stats, '_match_days': matching}
                            import json as _json
                            _json.dump(s, open(stats_path, 'w', encoding='utf-8'), default=_json_default)
                            log.info('[CACHE] offline -> saved %s', stats_name)
                        except Exception:
                            pass
                    else:
                        if _offline_strict_enabled() and _get_offline_store() is not None:
                            log.warning('[OFFLINE] strict mode: no offline data for point %d; skipping', i)
                            continue

                        log.info('[STEP] Fetching Open-Meteo daily: point #%d (%.5f, %.5f) mode=%s grid=%.2f', i, lat, lon, fetch_mode, grid_deg)
                        key = f"{qlat:.4f},{qlon:.4f}:{fetch_mode}"
                        if key in df_cache:
                            df = df_cache[key]
                        else:
                            if fetch_mode == 'single_day':
                                df = fetch_daily_weather_same_day(qlat, qlon, month, day)
                            else:
                                df = fetch_daily_weather(qlat, qlon, month, day)
                            df_cache[key] = df
                        min_rows = 1 if fetch_mode == 'single_day' else 30
                        if df is None or len(df) < min_rows:
                            log.warning('Point %d: insufficient rows (%s); skipping', i, len(df) if df is not None else 0)
                            continue

                        stats, matching = compute_weather_statistics(df, month, day)
                        # Compute daytime temperature from hourly data and override temp (online only).
                        try:
                            dfh = fetch_hourly_weather_same_day(qlat, qlon, month, day)
                            dt_stats, dt_points = compute_daytime_temperature_statistics(
                                dfh,
                                month,
                                day,
                                start_hour=active_hour_start,
                                end_hour=active_hour_end,
                            )
                            stats.update(dt_stats)
                            stats['_temp_source'] = 'hourly_daytime'
                        except Exception as e:
                            log.warning('Point %d: daytime temp unavailable: %s', i, e)

                        # Save stats to disk cache AFTER daytime adjustments.
                        try:
                            s = {**stats, '_match_days': matching}
                            import json as _json
                            _json.dump(s, open(stats_path, 'w', encoding='utf-8'), default=_json_default)
                            log.info('[CACHE] miss -> saved %s', stats_name)
                        except Exception:
                            pass

                log.info('[STEP] Stats computed: match_days=%d temp=%.2f wind=%.2f', matching, stats.get('temperature_c', 0.0), stats.get('wind_speed_ms', 0.0))
                svg = generate_glyph_v2(stats, debug=False)
                feature = {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "properties": {
                        **stats,
                        "svg": svg,
                        "station_id": f"point_{i}",
                        "station_name": f"Route Point {i}",
                        "station_lat": lat,
                        "station_lon": lon,
                        "min_distance_to_route_km": 0.0,
                        "usage_count": 1,
                        "_match_days": matching,
                        "_source_mode": ("offline_tile" if bool(stats.get('_offline')) else f"per_point_{fetch_mode}"),
                        "_grid_deg": grid_deg
                    }
                }
                # Wind warning flag for tooltip highlight
                try:
                    wspd = float(stats.get('wind_speed_ms', 0.0))
                    gmax = float(stats.get('wind_gust_ms', 0.0)) if 'wind_gust_ms' in stats else 0.0
                    feature['properties']['_wind_warning'] = (wspd >= 17.2) or (gmax >= 20.0)
                except Exception:
                    feature['properties']['_wind_warning'] = False
                stations_features.append(feature)
                if i < 5:
                    debug_first.append({
                        "route_point": {"lat": lat, "lon": lon},
                        "stats_preview": feature["properties"],
                    })
                if job_id:
                    progress_tick(job_id, 1, session_id=str(session_id) if session_id else None)
                # Write per-point debug artifacts
                try:
                    (DEBUG_DIR / f'weather_raw_point_{i}.csv').write_text(df.to_csv(index=False))
                    (DEBUG_DIR / f'glyph_preview_point_{i}.svg').write_text(svg)
                except Exception:
                    pass
            except Exception as e:
                log.warning('Point %d: weather/stats error: %s', i, e)
                if job_id:
                    progress_tick(job_id, 1, session_id=str(session_id) if session_id else None)
                continue

    stations_collection = {"type": "FeatureCollection", "features": stations_features}

    # Save intermediate artifacts
    try:
        import json
        # sampled points
        with open(DEBUG_DIR / 'sampled_points.json', 'w', encoding='utf-8') as fsp:
            json.dump([{"lat": lat, "lon": lon} for (lat, lon) in sampled_points], fsp, ensure_ascii=False, indent=2)
        # links (empty)
        with open(DEBUG_DIR / 'links.json', 'w', encoding='utf-8') as fl:
            json.dump(links_collection, fl, ensure_ascii=False, indent=2)
        # stations collection
        with open(DEBUG_DIR / 'stations.json', 'w', encoding='utf-8') as fs:
            json.dump(stations_collection, fs, ensure_ascii=False, indent=2)
        # debug summary
        with open(DEBUG_DIR / 'debug_summary.json', 'w', encoding='utf-8') as fd:
            json.dump({"first_points": debug_first}, fd, ensure_ascii=False, indent=2)
        log.info('[STEP] Writing GeoJSON output: stations=%d links=%d', len(stations_features), len(links_collection))
    except Exception:
        pass

    if job_id:
        progress_done(job_id, session_id=str(session_id) if session_id else None)
    return jsonify({
        "route": route_feature,
        "stations": stations_collection,
        "links": links_collection,
    })


@app.route('/debug/<path:filename>')
def debug_files(filename: str):
    # Serve debug_output artifacts (PNGs, JSON)
    return send_from_directory(str(DEBUG_DIR), filename)


@app.route('/api/progress/<job_id>')
def api_progress(job_id: str):
    session_id = _resolve_request_session_id(create=True)

    def event_stream():
        # Emit progress until done
        while True:
            st = _get_progress(job_id, session_id=str(session_id) if session_id else None)
            msg = __import__('json').dumps(st)
            yield f"data: {msg}\n\n"
            if st.get('known') and st.get('done'):
                break
            time.sleep(0.1)
    headers = {
        'Cache-Control': 'no-cache',
        'Content-Type': 'text/event-stream',
        'Connection': 'keep-alive'
    }
    return Response(event_stream(), headers=headers)


@app.route('/api/session', methods=['GET'])
def api_session():
    """Return persisted session state. Includes a convenience flag if GPX exists."""
    import json
    try:
        session_id = _resolve_request_session_id(create=True)
        st = load_session_state(session_id=str(session_id) if session_id else None)
        p = st.get('last_gpx_path')
        exists = _gpx_path_is_usable(p)
        if exists:
            current_name = str(st.get('last_gpx_name') or '').strip()
            repaired_name = _display_gpx_name_for_path(p, current_name)
            if repaired_name and not current_name:
                save_session_state({'last_gpx_name': repaired_name}, session_id=str(session_id) if session_id else None)
                st['last_gpx_name'] = repaired_name
        elif p:
            log.warning('[SESSION] Clearing unusable GPX from session: %s', p)
            save_session_state({'last_gpx_path': '', 'last_gpx_name': ''}, session_id=str(session_id) if session_id else None)
            st['last_gpx_path'] = ''
            st['last_gpx_name'] = ''
        st_out = {**st, 'gpx_exists': exists, 'session_id': session_id, 'app_version': APP_VERSION}
        return Response(json.dumps(st_out), mimetype='application/json')
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/overnight/discover', methods=['POST'])
def api_overnight_discover():
    if discover_overnight_stops is None:
        return jsonify({'error': 'overnight planner unavailable'}), 501
    try:
        session_id = _resolve_request_session_id(create=True)
        payload = request.get_json(silent=True) or {}
        corridor_km_raw = payload.get('corridorKm', 5.0)
        sample_step_km_raw = payload.get('sampleStepKm', 12.0)
        categories_payload = payload.get('categories')
        categories = []
        if isinstance(categories_payload, list):
            for entry in categories_payload:
                value = str(entry or '').strip().lower()
                if value:
                    categories.append(value)
        try:
            corridor_km = float(corridor_km_raw)
        except Exception:
            corridor_km = 5.0
        try:
            sample_step_km = float(sample_step_km_raw)
        except Exception:
            sample_step_km = 12.0
        route_points_payload = payload.get('routePoints')
        lat_lon_points = []
        route_points_source = 'payload'
        if isinstance(route_points_payload, list):
            for item in route_points_payload:
                try:
                    if isinstance(item, dict):
                        lat = float(item.get('lat'))
                        lon_raw = item.get('lon')
                        if lon_raw is None:
                            lon_raw = item.get('lng')
                        lon = float(lon_raw)
                    elif isinstance(item, (tuple, list)) and len(item) >= 2:
                        lat = float(item[0])
                        lon = float(item[1])
                    else:
                        continue
                except Exception:
                    continue
                if math.isfinite(lat) and math.isfinite(lon):
                    lat_lon_points.append((lat, lon))

        if len(lat_lon_points) < 1:
            route_points_source = 'gpx'
            gpx_override = payload.get('gpx_path')
            gpx_path = _resolve_session_gpx(gpx_override, session_id=str(session_id) if session_id else None)
            route_data = load_gpx_route(str(gpx_path))
            points = route_data.get('points') or []
            lat_lon_points = []
            for pt in points:
                if not isinstance(pt, (tuple, list)) or len(pt) < 2:
                    continue
                try:
                    lat = float(pt[0])
                    lon = float(pt[1])
                except Exception:
                    continue
                if math.isfinite(lat) and math.isfinite(lon):
                    lat_lon_points.append((lat, lon))
        bbox = None
        if lat_lon_points:
            lats = [pt[0] for pt in lat_lon_points]
            lons = [pt[1] for pt in lat_lon_points]
            bbox = {
                'minLat': min(lats),
                'maxLat': max(lats),
                'minLon': min(lons),
                'maxLon': max(lons),
            }
        log.info(
            '[OVERNIGHT] discover request session=%s source=%s points=%d corridorKm=%.2f sampleStepKm=%.2f categories=%s bbox=%s',
            str(session_id) if session_id else '-',
            route_points_source,
            len(lat_lon_points),
            max(0.5, min(60.0, corridor_km)),
            max(0.5, min(50.0, sample_step_km)),
            categories,
            bbox,
        )
        result = discover_overnight_stops(
            lat_lon_points,
            corridor_km=max(0.5, min(60.0, corridor_km)),
            sample_step_km=max(0.5, min(50.0, sample_step_km)),
            max_sample_points=28,
            timeout_seconds=30,
            categories=categories,
        )
        items = list(result.get('items') or [])
        meta = dict(result.get('meta') or {})
        log.info(
            '[OVERNIGHT] discover result session=%s items=%d samplePoints=%s queryChunks=%s rawCount=%s',
            str(session_id) if session_id else '-',
            len(items),
            meta.get('samplePoints'),
            meta.get('queryChunks'),
            meta.get('rawCount'),
        )
        return jsonify({
            'items': items,
            'meta': meta,
        })
    except requests.RequestException as e:
        attempts = getattr(e, 'attempts', None)
        warning = f'Overpass request failed: {e}'
        if isinstance(attempts, list) and attempts:
            warning = f'{warning} (attempts={len(attempts)})'
        log.warning(
            '[OVERNIGHT] discover degraded session=%s warning=%s attempts=%s',
            str(session_id) if 'session_id' in locals() and session_id else '-',
            warning,
            attempts if isinstance(attempts, list) else None,
        )
        return jsonify({
            'items': [],
            'meta': {
                'degraded': True,
                'warning': warning,
                'overpassAttempts': attempts if isinstance(attempts, list) else [],
            },
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/tour_slot_optimizer/start', methods=['POST'])
def api_tour_slot_optimizer_start():
    if optimize_tour_slots is None:
        return jsonify({'error': 'tour slot optimizer unavailable'}), 501

    try:
        session_id = _resolve_request_session_id(create=True)
        payload = request.get_json(silent=True) or {}
        state = load_session_state(session_id=str(session_id) if session_id else None)

        gpx_override = payload.get('gpx_path')
        gpx_path = _resolve_session_gpx(gpx_override, session_id=str(session_id) if session_id else None)
        route_data = load_gpx_route(str(gpx_path))

        total_days_raw = payload.get('totalDays', state.get('tour_days', 7))
        try:
            total_days = max(1, int(total_days_raw))
        except Exception:
            total_days = 7

        rest_day_indexes_raw = payload.get('restDayIndexes')
        if not isinstance(rest_day_indexes_raw, list):
            rest_day_indexes_raw = []
        rest_day_indexes: list[int] = []
        for item in rest_day_indexes_raw:
            try:
                rest_day_indexes.append(int(item))
            except Exception:
                continue

        boundaries_raw = payload.get('boundariesKm')
        if not isinstance(boundaries_raw, list):
            boundaries_raw = []
        boundaries_km: list[float] = []
        for item in boundaries_raw:
            try:
                boundaries_km.append(float(item))
            except Exception:
                continue

        direction_mode = str(payload.get('directionMode') or 'auto_compare').strip().lower()
        if direction_mode not in ('forward', 'reverse', 'auto_compare'):
            direction_mode = 'auto_compare'

        objective_mode = str(payload.get('objectiveMode') or 'most_lucky_days').strip().lower()
        if objective_mode not in (
            'most_lucky_days',
            'highest_avg_temperature',
            'lowest_precip_sum',
            'lowest_headwind_sum',
            'balanced_penalty',
        ):
            objective_mode = 'most_lucky_days'

        slot_granularity = str(payload.get('slotGranularity') or 'week').strip().lower()
        if slot_granularity not in ('day', 'week'):
            slot_granularity = 'week'
        slot_step_days = 1 if slot_granularity == 'day' else 7

        lucky_thresholds_raw = payload.get('luckyThresholds')
        lucky_thresholds: Dict[str, float] = {}
        if isinstance(lucky_thresholds_raw, dict):
            for src_key, dst_key, default_value in (
                ('tempCold', 'temp_cold', 5.0),
                ('tempHot', 'temp_hot', 30.0),
                ('rainHigh', 'rain_high', 10.0),
                ('windHeadComfort', 'wind_head_comfort', 4.0),
                ('windTailComfort', 'wind_tail_comfort', 10.0),
            ):
                try:
                    v = float(lucky_thresholds_raw.get(src_key, default_value))
                except Exception:
                    v = float(default_value)
                if not math.isfinite(v):
                    v = float(default_value)
                lucky_thresholds[dst_key] = float(v)
        if not lucky_thresholds:
            lucky_thresholds = {
                'temp_cold': 5.0,
                'temp_hot': 30.0,
                'rain_high': 10.0,
                'wind_head_comfort': 4.0,
                'wind_tail_comfort': 10.0,
            }

        top_n_raw = payload.get('topN', 5)
        try:
            top_n = max(1, min(20, int(top_n_raw)))
        except Exception:
            top_n = 5

        anchor_year = None
        try:
            anchor_year = int(payload.get('anchorYear'))
        except Exception:
            anchor_year = None
        if anchor_year is None:
            try:
                start_date_raw = str(payload.get('startDate') or state.get('start_date') or '').strip()
                if start_date_raw:
                    anchor_year = int(_dt.date.fromisoformat(start_date_raw).year)
            except Exception:
                anchor_year = None
        if anchor_year is None:
            anchor_year = int(_dt.date.today().year)

        years_selected_raw = payload.get('yearsSelected')
        years_selected: list[int] = []
        if isinstance(years_selected_raw, list):
            for item in years_selected_raw:
                try:
                    y = int(item)
                    if 1900 <= y <= 2200:
                        years_selected.append(y)
                except Exception:
                    continue
        if not years_selected:
            horizon_raw = payload.get('horizonYears', 3)
            try:
                horizon = int(horizon_raw)
            except Exception:
                horizon = 3
            if horizon not in (1, 3, 5):
                horizon = 3
            end_year = int(_dt.date.today().year) - 1
            start_year = end_year - int(horizon) + 1
            years_selected = list(range(start_year, end_year + 1))

        dirs = 2 if direction_mode == 'auto_compare' else 1
        progress_total = max(1, _slot_start_count(int(anchor_year), int(slot_step_days)) * dirs)

        job_id = uuid.uuid4().hex
        progress_init(job_id, progress_total, session_id=str(session_id) if session_id else None)
        meta = {
            'gpx_path': str(gpx_path),
            'total_days': int(total_days),
            'rest_day_indexes': list(rest_day_indexes),
            'boundaries_km': list(boundaries_km),
            'years_selected': list(years_selected),
            'anchor_year': int(anchor_year),
            'direction_mode': direction_mode,
            'objective_mode': objective_mode,
            'slot_granularity': slot_granularity,
            'slot_step_days': int(slot_step_days),
            'lucky_thresholds': dict(lucky_thresholds),
            'top_n': int(top_n),
        }
        # Same inputs as an earlier run (e.g. only the start date moved within the year):
        # answer from the cache at once, unless the client asks for a fresh run.
        cache_key = _sim_cache_key(meta)
        cached = None if bool(payload.get('force')) else _sim_cache_get(cache_key)
        if cached is not None:
            progress_done(job_id, session_id=str(session_id) if session_id else None)
            result = dict(cached.get('result') or {})
            result['cache'] = {'hit': True, 'created_at': cached.get('created_at')}
            _set_tour_slot_job(job_id, str(session_id) if session_id else None, {
                'job_id': job_id, 'status': 'done', 'created_at': time.time(), 'finished_at': time.time(),
                'result': result, 'error': None, 'meta': meta,
            })
            return jsonify({'job_id': job_id, 'status': 'done', 'progress_total': progress_total, 'cached': True})
        _set_tour_slot_job(job_id, str(session_id) if session_id else None, {
            'job_id': job_id,
            'status': 'queued',
            'created_at': time.time(),
            'result': None,
            'error': None,
            'meta': meta,
        })

        worker = threading.Thread(
            target=_run_tour_slot_optimizer_job,
            kwargs={
                'job_id': job_id,
                'cache_key': cache_key,
                'session_id': str(session_id) if session_id else None,
                'route_data': route_data,
                'total_days': int(total_days),
                'rest_day_indexes': list(rest_day_indexes),
                'boundaries_km': list(boundaries_km),
                'years_selected': list(years_selected),
                'anchor_year': int(anchor_year),
                'direction_mode': direction_mode,
                'objective_mode': objective_mode,
                'slot_step_days': int(slot_step_days),
                'lucky_thresholds': dict(lucky_thresholds),
                'top_n': int(top_n),
            },
            daemon=True,
        )
        worker.start()

        return jsonify({
            'job_id': job_id,
            'status': 'queued',
            'progress_total': progress_total,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/tour_slot_optimizer/progress/<job_id>', methods=['GET'])
def api_tour_slot_optimizer_progress(job_id: str):
    try:
        session_id = _resolve_request_session_id(create=True)
        st = _get_progress(job_id, session_id=str(session_id) if session_id else None)
        job = _get_tour_slot_job(job_id, str(session_id) if session_id else None)
        status = str((job or {}).get('status') or ('done' if st.get('done') else 'running'))
        return jsonify({
            'job_id': str(job_id),
            'status': status,
            'progress': st,
            'error': (job or {}).get('error'),
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/tour_slot_optimizer/result/<job_id>', methods=['GET'])
def api_tour_slot_optimizer_result(job_id: str):
    try:
        session_id = _resolve_request_session_id(create=True)
        st = _get_progress(job_id, session_id=str(session_id) if session_id else None)
        job = _get_tour_slot_job(job_id, str(session_id) if session_id else None)
        if not job:
            return jsonify({'error': 'Unknown optimizer job id'}), 404
        return jsonify({
            'job_id': str(job_id),
            'status': str(job.get('status') or 'unknown'),
            'progress': st,
            'meta': dict(job.get('meta') or {}),
            'result': job.get('result'),
            'error': job.get('error'),
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/map_stream')
def api_map_stream():
    date = request.args.get('date', None)
    gpx_override = request.args.get('gpx_path')
    tour_planning_param = request.args.get('tour_planning', '1')
    offline_only_param = request.args.get('offline_only')
    step_km_param = request.args.get('step_km')
    max_points_param = request.args.get('max_points')
    grid_deg_param = request.args.get('grid_deg')
    fetch_mode = request.args.get('mode', 'single_day')
    profile_step_km_param = request.args.get('profile_step_km')
    elevation_validation_param = request.args.get('elevation_validation')
    # Tour-day assignment params
    start_date_param = request.args.get('start_date')  # YYYY-MM-DD
    tour_weather_mode_param = request.args.get('tour_weather_mode')
    tour_days_param = request.args.get('total_days')
    # Optional schedule; total_days keeps counting ride stages. Absent: equal stages on consecutive days.
    boundaries_km_param = request.args.get('boundaries_km')  # CSV, km along the travelled direction
    rest_days_param = request.args.get('rest_days')  # CSV, 0-based calendar positions
    hist_years_param = request.args.get('hist_years')
    hist_start_param = request.args.get('hist_start')
    years_selected_req = _parse_years_csv(request.args.get('years'))
    reverse_param = request.args.get('reverse')
    dry_run_param = request.args.get('dry_run')
    weather_only_param = request.args.get('weather_only')
    reset_api_param = request.args.get('reset_api')
    force_online_param = request.args.get('force_online')
    # Comfort thresholds from frontend settings
    temp_cold_param = request.args.get('temp_cold')
    temp_hot_param = request.args.get('temp_hot')
    rain_high_param = request.args.get('rain_high')
    wind_head_comfort_param = request.args.get('wind_head_comfort')
    wind_tail_comfort_param = request.args.get('wind_tail_comfort')
    reuse_per_day_param = request.args.get('reuse_per_day')
    temp_mode_param = request.args.get('temp_mode')
    active_hours_param = request.args.get('active_hours') or request.args.get('ride_hours')

    session_id = _resolve_request_session_id(create=True)

    if not date or len(date) != 5 or '-' not in date:
        return Response("data: {\"error\": \"Provide date as MM-DD\"}\n\n", mimetype='text/event-stream')
    try:
        month, day = map(int, date.split('-'))
    except Exception:
        return Response("data: {\"error\": \"Invalid date format\"}\n\n", mimetype='text/event-stream')

    def _quantize(v: float, g: float) -> float:
        return round(v / g) * g

    def _parse_stage_marks(raw: Any, stages: int, total_km: float) -> list[float]:
        """Stage ends in km; unusable input means equal stages."""
        try:
            marks = [float(v) for v in str(raw or '').split(',') if v.strip()]
            edges = [0.0] + marks + [float(total_km)]
            if len(marks) == stages - 1 and all(a < b for a, b in zip(edges, edges[1:])):
                return marks
        except ValueError:
            pass
        seg = max(0.0001, float(total_km) / stages)
        return [seg * k for k in range(1, stages)]

    def _parse_rest_days(raw: Any, stages: int) -> list[int]:
        out: list[int] = []
        for n in sorted({int(v) for v in str(raw or '').split(',') if v.strip().isdecimal()}):
            # Only rests before, between or directly after the stages exist.
            if n <= stages + len(out) and len(out) < 365:
                out.append(n)
        return out

    def _parse_tour_days(val: Any) -> int | None:
        try:
            s = str(val).strip()
            n = int(s)
            if n < 1:
                return None
            # Clamp to a reasonable upper bound to avoid extreme segmentation
            return min(n, 365)
        except Exception:
            return None

    def event_stream():
        log.info('[SSE] map_stream start date=%s mode=%s', date, fetch_mode)
        session_state = load_session_state(session_id=str(session_id) if session_id else None)
        # Prevent parallel heavy streams: assign token; dry-run streams do not cancel main
        is_dry_run = str(dry_run_param).lower() in ('1','true','yes')
        weather_only_stream = str(weather_only_param).lower() in ('1', 'true', 'yes', 'on')
        elevation_validation_mode = str(elevation_validation_param).lower() in ('1', 'true', 'yes', 'on')
        offline_only = str(offline_only_param).lower() in ('1', 'true', 'yes', 'on')
        force_online = str(force_online_param).lower() in ('1', 'true', 'yes', 'on')
        tour_weather_mode = _normalize_tour_weather_mode(
            tour_weather_mode_param or session_state.get('tour_weather_mode') or '',
            default='climatology',
        )
        temp_mode = _normalize_climate_mode(temp_mode_param)
        active_hour_start, active_hour_end = _parse_active_hours(active_hours_param)
        if tour_weather_mode == 'forecast':
            if offline_only:
                tour_weather_mode = 'climatology'
            else:
                offline_only = False
                force_online = True
        local_token = _issue_stream_token(str(session_id) if session_id else None, is_dry_run)
        try:
            gpx_path = _resolve_session_gpx(gpx_override, session_id=str(session_id) if session_id else None)
            gpx_path_str = str(gpx_path)
            try:
                gpx_is_uploaded = Path(gpx_path_str).name.startswith('uploaded_')
            except Exception:
                gpx_is_uploaded = False
            # Optional: reset circuit breaker to re-enable online requests
            try:
                if str(reset_api_param).lower() in ('1','true','yes'):
                    reset_api_disable()
                    reset_service_api_disable()
            except Exception:
                try:
                    td = _parse_tour_days(tour_days_param)
                    if td is None:
                        td = int(session_state.get('tour_days', 7))
                    save_session_state({
                        "last_gpx_path": str(gpx_path),
                        "last_gpx_name": _display_gpx_name_for_path(gpx_path_str, session_state.get('last_gpx_name')),
                        "glyph_spacing_km": float(step_km),
                        "reverse": (str(reverse_param).lower() in ('1','true','yes')),
                        "start_date": (start_date_param or session_state.get('start_date') or ''),
                        "tour_weather_mode": tour_weather_mode,
                        "tour_days": int(td),
                        "first_year": int(first_year),
                        "num_years": int(num_years)
                    }, session_id=str(session_id) if session_id else None)
                    session_state = load_session_state(session_id=str(session_id) if session_id else None)
                except Exception:
                    pass
            # Optional: force online/offline for debugging.
            # IMPORTANT: `set_force_online` is global state in `weather_openmeteo`, so
            # we must reset it when not explicitly requested to avoid sticky behavior
            # across requests.
            try:
                if force_online_param is not None:
                    set_force_online(str(force_online_param).lower() in ('1', 'true', 'yes'))
                else:
                    set_force_online(False)
            except Exception:
                pass
            elevation_diagnostics = None
            elevation_perf_ms = {}
            elevation_source_dist_km = []
            elevation_source_m = []
            profile_display_geometry_key = 'profile_sampling'
            profile_display_geometry_reason = 'sampled_profile_for_rendering'
            try:
                step_km = float(step_km_param) if step_km_param else 25.0
                t0_gpx = time.perf_counter()
                route_data = load_gpx_route(str(gpx_path))
                elevation_perf_ms['gpx_import_ms'] = (time.perf_counter() - t0_gpx) * 1000.0
                t0_weather_sample = time.perf_counter()
                sampled_route = sample_route_data(route_data, step_km=step_km)
                elevation_perf_ms['weather_sampling_ms'] = (time.perf_counter() - t0_weather_sample) * 1000.0
                sampled_points = sampled_route['sampled_points']
                glyph_cum_km = [float(v) for v in sampled_route['sampled_dist_km']]
                route_feature = route_data['route_geojson']
                source_points = list(route_data.get('points') or [])
                elevation_source_dist_km = [float(v) for v in list(route_data.get('cum_km') or [])]
                elevation_source_m = [
                    (float(pt[2]) if (isinstance(pt, (tuple, list)) and len(pt) >= 3 and pt[2] is not None) else None)
                    for pt in source_points
                ]
                if weather_only_stream:
                    # Weather-only refresh: keep route sampling for station lookup,
                    # but skip dense profile recalculation and profile diagnostics.
                    profile_points = sampled_points
                    profile_dist_km = list(glyph_cum_km)
                    profile_elev_m = list(sampled_route.get('sampled_elev_m', []))
                else:
                    # Denser sampling for elevation profile (no weather fetching)
                    # Keep relief detail about 3x finer than the weather glyph spacing.
                    try:
                        if profile_step_km_param:
                            profile_step_km = float(profile_step_km_param)
                        else:
                            profile_step_km = max(0.5, min(step_km / 3.0, 10.0))
                    except Exception:
                        profile_step_km = max(0.5, min(step_km / 3.0, 10.0))
                    try:
                        t0_profile_sample = time.perf_counter()
                        profile_route = sample_route_data(route_data, step_km=profile_step_km)
                        elevation_perf_ms['profile_sampling_ms'] = (time.perf_counter() - t0_profile_sample) * 1000.0
                        profile_points = profile_route['sampled_points']
                        profile_dist_km = [float(v) for v in profile_route['sampled_dist_km']]
                        profile_elev_m = list(profile_route['sampled_elev_m'])
                    except Exception:
                        profile_points = sampled_points
                        profile_dist_km = list(glyph_cum_km)
                        profile_elev_m = [None for _ in profile_points]

                    # Prefer original GPX geometry for profile rendering so ascent/descent
                    # shown in the chart remain consistent with the high-fidelity source.
                    try:
                        source_profile_points = [
                            (float(pt[0]), float(pt[1]))
                            for pt in source_points
                            if isinstance(pt, (tuple, list)) and len(pt) >= 2
                        ]
                        source_profile_dist_km = [float(v) for v in list(route_data.get('cum_km') or [])]
                        if len(source_profile_points) >= 2 and len(source_profile_points) == len(source_profile_dist_km):
                            profile_points = source_profile_points
                            profile_dist_km = source_profile_dist_km
                            profile_elev_m = list(elevation_source_m)
                            profile_display_geometry_key = 'original_gpx'
                            profile_display_geometry_reason = 'source_profile_prevents_elevation_loss'
                    except Exception:
                        pass

                    original_stats = compute_elevation_stats_from_route_data(route_data, stage_key='original_gpx', label='Original GPX')
                    weather_stats = compute_elevation_stats_from_series(
                        [float(v) for v in sampled_route.get('sampled_dist_km', [])],
                        list(sampled_route.get('sampled_elev_m', [])),
                        stage_key='weather_sampling',
                        label=f'Weather Sampling ({step_km:.2f} km)',
                    )
                    profile_stats = compute_elevation_stats_from_series(
                        [float(v) for v in profile_dist_km],
                        list(profile_elev_m),
                        stage_key='profile_sampling',
                        label=f'Profile Sampling ({profile_step_km:.2f} km)',
                    )
                    weather_loss = compare_elevation_stats(original_stats, weather_stats)
                    profile_loss = compare_elevation_stats(original_stats, profile_stats)
                    weather_stats.update({
                        'ascent_loss_m': float(weather_loss.get('ascent_loss_m', 0.0)),
                        'ascent_loss_pct': float(weather_loss.get('ascent_loss_pct', 0.0)),
                        'descent_loss_m': float(weather_loss.get('descent_loss_m', 0.0)),
                        'descent_loss_pct': float(weather_loss.get('descent_loss_pct', 0.0)),
                    })
                    profile_stats.update({
                        'ascent_loss_m': float(profile_loss.get('ascent_loss_m', 0.0)),
                        'ascent_loss_pct': float(profile_loss.get('ascent_loss_pct', 0.0)),
                        'descent_loss_m': float(profile_loss.get('descent_loss_m', 0.0)),
                        'descent_loss_pct': float(profile_loss.get('descent_loss_pct', 0.0)),
                    })
                    elevation_diagnostics = {
                        'version': 1,
                        'validation_mode': bool(elevation_validation_mode),
                        'displayed_geometry_key': str(profile_display_geometry_key),
                        'displayed_geometry_reason': str(profile_display_geometry_reason),
                        'ascent_source_geometry_key': 'original_gpx',
                        'profile_matches_ascent_source': bool(profile_display_geometry_key == 'original_gpx'),
                        'stages': [original_stats, weather_stats, profile_stats],
                        'comparisons': {
                            'weather_vs_original': weather_loss,
                            'profile_vs_original': profile_loss,
                        },
                        'timings_ms': {k: float(v) for k, v in elevation_perf_ms.items()},
                        'validation': {
                            'distance_conserved_weather': abs(float(weather_stats.get('distance_km', 0.0)) - float(original_stats.get('distance_km', 0.0))) <= 0.2,
                            'distance_conserved_profile': abs(float(profile_stats.get('distance_km', 0.0)) - float(original_stats.get('distance_km', 0.0))) <= 0.2,
                            'profile_sampling_acceptable': float(profile_loss.get('ascent_loss_pct', 0.0)) <= 10.0,
                            'no_missing_elevation_in_source': int(original_stats.get('missing_elevation_points', 0)) == 0,
                            'stage_ascent_matches_total': None,
                            'stage_ascent_delta_m': None,
                        },
                    }
                    try:
                        log.info(
                            '[ELEV] %s: %d pts, %.2f km, min=%s m, max=%s m, ascent=%.1f m, descent=%.1f m, missing=%d',
                            original_stats.get('label'),
                            int(original_stats.get('points', 0)),
                            float(original_stats.get('distance_km', 0.0)),
                            str(original_stats.get('min_elevation_m')),
                            str(original_stats.get('max_elevation_m')),
                            float(original_stats.get('ascent_m', 0.0)),
                            float(original_stats.get('descent_m', 0.0)),
                            int(original_stats.get('missing_elevation_points', 0)),
                        )
                        log.info(
                            '[ELEV] %s: %d pts, %.2f km, ascent=%.1f m (loss %.1f m / %.1f%%), descent=%.1f m (loss %.1f m / %.1f%%)',
                            weather_stats.get('label'),
                            int(weather_stats.get('points', 0)),
                            float(weather_stats.get('distance_km', 0.0)),
                            float(weather_stats.get('ascent_m', 0.0)),
                            float(weather_stats.get('ascent_loss_m', 0.0)),
                            float(weather_stats.get('ascent_loss_pct', 0.0)),
                            float(weather_stats.get('descent_m', 0.0)),
                            float(weather_stats.get('descent_loss_m', 0.0)),
                            float(weather_stats.get('descent_loss_pct', 0.0)),
                        )
                        log.info(
                            '[ELEV] %s: %d pts, %.2f km, ascent=%.1f m (loss %.1f m / %.1f%%), descent=%.1f m (loss %.1f m / %.1f%%)',
                            profile_stats.get('label'),
                            int(profile_stats.get('points', 0)),
                            float(profile_stats.get('distance_km', 0.0)),
                            float(profile_stats.get('ascent_m', 0.0)),
                            float(profile_stats.get('ascent_loss_m', 0.0)),
                            float(profile_stats.get('ascent_loss_pct', 0.0)),
                            float(profile_stats.get('descent_m', 0.0)),
                            float(profile_stats.get('descent_loss_m', 0.0)),
                            float(profile_stats.get('descent_loss_pct', 0.0)),
                        )
                    except Exception:
                        pass
            except Exception as exc:
                log.warning('[SSE] route setup failed for %s: %s', gpx_path_str, exc, exc_info=True)
                if not is_dry_run:
                    try:
                        active_gpx = str(session_state.get('last_gpx_path') or '')
                        if active_gpx == gpx_path_str:
                            save_session_state({'last_gpx_path': '', 'last_gpx_name': ''}, session_id=str(session_id) if session_id else None)
                            session_state['last_gpx_path'] = ''
                            session_state['last_gpx_name'] = ''
                    except Exception:
                        pass
                err_payload = json.dumps({
                    'code': 'route_setup_failed',
                    'message': str(exc),
                    'fatal': True,
                    'gpx_path': gpx_path_str,
                })
                yield f"event: stream_error\ndata: {err_payload}\n\n"
                return
            # Persist session change (gpx, spacing, reverse flag are known here)
            if not is_dry_run:
                try:
                    # Derive years start if provided; otherwise compute from current year
                    import datetime as _dt
                    num_years = int(hist_years_param) if hist_years_param else session_state.get('num_years', 10)
                    first_year = None
                    if hist_start_param:
                        try:
                            first_year = int(hist_start_param)
                        except Exception:
                            first_year = None
                    if first_year is None:
                        try:
                            today_year = _dt.date.today().year
                            first_year = today_year - num_years
                        except Exception:
                            first_year = session_state.get('first_year', 2016)
                    save_session_state({
                        "last_gpx_path": str(gpx_path),
                        "last_gpx_name": _display_gpx_name_for_path(gpx_path_str, session_state.get('last_gpx_name')),
                        "glyph_spacing_km": float(step_km),
                        "reverse": (str(reverse_param).lower() in ('1','true','yes')),
                        "start_date": (start_date_param or session_state.get('start_date') or ''),
                        "tour_weather_mode": tour_weather_mode,
                        "tour_days": (int(tour_days_param) if (tour_days_param and tour_days_param.isdigit()) else session_state.get('tour_days', 7)),
                        "first_year": int(first_year),
                        "num_years": int(num_years)
                    }, session_id=str(session_id) if session_id else None)
                    session_state = load_session_state(session_id=str(session_id) if session_id else None)
                except Exception:
                    pass
            # Optional reverse tour order
            try:
                reversed_tour = True if str(reverse_param).lower() in ('1', 'true', 'yes') else False
            except Exception:
                reversed_tour = False
            if reversed_tour:
                try:
                    route_total_km = float(route_data.get('total_km') or 0.0)
                    route_feature['geometry']['coordinates'] = list(reversed(route_feature['geometry']['coordinates']))
                    sampled_points = list(reversed(sampled_points))
                    glyph_cum_km = [route_total_km - float(d) for d in reversed(glyph_cum_km)]
                    # Also reverse profile sampling points to preserve forward progression in the profile
                    try:
                        profile_points = list(reversed(profile_points))
                        profile_dist_km = [route_total_km - float(d) for d in reversed(profile_dist_km)]
                        profile_elev_m = list(reversed(profile_elev_m))
                    except Exception:
                        pass
                    try:
                        if elevation_source_dist_km and elevation_source_m:
                            elevation_source_dist_km = [route_total_km - float(d) for d in reversed(elevation_source_dist_km)]
                            elevation_source_m = list(reversed(elevation_source_m))
                    except Exception:
                        pass
                    log.info('[PLAN] Reversed route and sampled points for tour')
                except Exception as e:
                    log.warning('[PLAN] Reverse failed: %s', e)
            # Frontend no longer caps points; ignore max_points_param
            try:
                grid_deg = float(grid_deg_param) if grid_deg_param else 0.25
                if grid_deg <= 0:
                    grid_deg = 0.25
            except Exception:
                grid_deg = 0.25
        except Exception as exc:
            try:
                active_gpx = str(session_state.get('last_gpx_path') or '')
                if gpx_path_str and active_gpx == gpx_path_str:
                    save_session_state({'last_gpx_path': '', 'last_gpx_name': ''}, session_id=str(session_id) if session_id else None)
                    session_state['last_gpx_path'] = ''
                    session_state['last_gpx_name'] = ''
            except Exception:
                pass
            err_payload = json.dumps({
                'code': 'route_setup_failed',
                'message': f'Route error: {str(exc)}',
                'fatal': True,
                'gpx_path': gpx_path_str if 'gpx_path_str' in locals() else '',
            })
            yield f"event: stream_error\ndata: {err_payload}\n\n"
            return

        total = len(sampled_points)
        # Compute total route distance and tour-day setup BEFORE emitting route
        try:
            total_distance_km = float(route_data.get('total_km') or 0.0)
        except Exception:
            total_distance_km = None
        import datetime as _dt
        tour_days = _parse_tour_days(tour_days_param)
        start_date = None
        if start_date_param:
            try:
                start_date = _dt.date.fromisoformat(start_date_param)
            except Exception:
                start_date = None
        segment_length = None
        if total_distance_km and tour_days and tour_days > 0:
            segment_length = max(0.0001, total_distance_km / tour_days)
            log.info('[PLAN] Total distance=%.1f km, Total days=%d, Segment length=%.2f km', total_distance_km, tour_days, segment_length)

        stage_marks: list[float] = []
        rest_indexes: list[int] = []
        ride_indexes: list[int] = list(range(int(tour_days or 0)))
        if segment_length:
            stage_marks = _parse_stage_marks(boundaries_km_param, int(tour_days), total_distance_km)
            if start_date is not None:
                rest_indexes = _parse_rest_days(rest_days_param, int(tour_days))
            ride_indexes = [n for n in range(int(tour_days) + len(rest_indexes)) if n not in rest_indexes]

        def _tour_date(day_key: int) -> Any:
            # Ride stages are keyed 0..tour_days-1, rest days follow after them.
            n = int(day_key)
            calendar = ride_indexes + rest_indexes
            return start_date + _dt.timedelta(days=(calendar[n] if 0 <= n < len(calendar) else n))

        def _stage_mid_km(stage_idx: int) -> float:
            edges = [0.0] + stage_marks + [float(total_distance_km)]
            return (edges[int(stage_idx)] + edges[int(stage_idx) + 1]) * 0.5

        rest_points: list[tuple[float, float]] = []
        rest_dist_km: list[float] = []

        try:
            tour_planning_active = str(tour_planning_param).lower() not in ('0', 'false')
            if tour_planning_active and sampled_points and segment_length and tour_days and tour_days > 0:
                coords_for_fill = list(route_feature['geometry']['coordinates'] or [])
                if len(coords_for_fill) >= 2:
                    import bisect as _bisect
                    import math as _m

                    route_cum_km_fill = [0.0]
                    acc_fill = 0.0
                    for idx_fill in range(1, len(coords_for_fill)):
                        lon1_fill, lat1_fill = coords_for_fill[idx_fill - 1]
                        lon2_fill, lat2_fill = coords_for_fill[idx_fill]
                        acc_fill += haversine_km(lat1_fill, lon1_fill, lat2_fill, lon2_fill)
                        route_cum_km_fill.append(acc_fill)

                    def _nearest_route_distance_km_fill(lat_value: float, lon_value: float) -> float:
                        best_idx = 0
                        best_d2 = float('inf')
                        for route_idx, (lon_route, lat_route) in enumerate(coords_for_fill):
                            mx = (lat_value + lat_route) * 0.5
                            dx = (lon_route - lon_value) * (_m.pi / 180.0) * max(0.1, abs(_m.cos(mx * _m.pi / 180.0)))
                            dy = (lat_route - lat_value) * (_m.pi / 180.0)
                            d2 = dx * dx + dy * dy
                            if d2 < best_d2:
                                best_d2 = d2
                                best_idx = route_idx
                        return float(route_cum_km_fill[best_idx]) if 0 <= best_idx < len(route_cum_km_fill) else 0.0

                    def _route_point_at_km_fill(target_km: float) -> tuple[float, float]:
                        if len(coords_for_fill) < 2:
                            lat0_fill = float(coords_for_fill[0][1])
                            lon0_fill = float(coords_for_fill[0][0])
                            return lat0_fill, lon0_fill
                        clamped_km = max(0.0, min(float(route_cum_km_fill[-1]), float(target_km)))
                        route_pos = _bisect.bisect_left(route_cum_km_fill, clamped_km)
                        if route_pos <= 0:
                            return float(coords_for_fill[0][1]), float(coords_for_fill[0][0])
                        if route_pos >= len(coords_for_fill):
                            return float(coords_for_fill[-1][1]), float(coords_for_fill[-1][0])
                        prev_km = float(route_cum_km_fill[route_pos - 1])
                        next_km = float(route_cum_km_fill[route_pos])
                        lon_prev, lat_prev = coords_for_fill[route_pos - 1]
                        lon_next, lat_next = coords_for_fill[route_pos]
                        frac = 0.0 if next_km <= prev_km else max(0.0, min(1.0, (clamped_km - prev_km) / (next_km - prev_km)))
                        lat_interp = float(lat_prev) + (float(lat_next) - float(lat_prev)) * frac
                        lon_interp = float(lon_prev) + (float(lon_next) - float(lon_prev)) * frac
                        return lat_interp, lon_interp

                    marks_fill = stage_marks
                    sampled_with_dist = []
                    covered_days = set()
                    for idx_sample, (lat_fill, lon_fill) in enumerate(sampled_points):
                        # The sampler already knows the true along-route distance.
                        if len(glyph_cum_km) == len(sampled_points):
                            dist_fill = float(glyph_cum_km[idx_sample])
                        else:
                            dist_fill = _nearest_route_distance_km_fill(float(lat_fill), float(lon_fill))
                        day_fill = int(max(0, min(int(tour_days) - 1, _bisect.bisect_left(marks_fill, dist_fill))))
                        sampled_with_dist.append((dist_fill, (float(lat_fill), float(lon_fill))))
                        covered_days.add(day_fill)

                    added_days = []
                    for missing_day in range(int(tour_days)):
                        if missing_day in covered_days:
                            continue
                        target_km_fill = _stage_mid_km(missing_day)
                        lat_added, lon_added = _route_point_at_km_fill(target_km_fill)
                        sampled_with_dist.append((target_km_fill, (lat_added, lon_added)))
                        added_days.append(int(missing_day))

                    if added_days:
                        sampled_with_dist.sort(key=lambda item: float(item[0]))
                        sampled_points = [point for _, point in sampled_with_dist]
                        # Keep distances and the announced total aligned with the points.
                        glyph_cum_km = [float(dist) for dist, _ in sampled_with_dist]
                        total = len(sampled_points)
                        try:
                            log.info('[PLAN] Added representative sampled points for missing days: %s', added_days)
                        except Exception:
                            pass

                    # A rest day is spent where the previous stage ended.
                    stage_ends = [0.0] + stage_marks + [float(total_distance_km)]
                    for k, n in enumerate(rest_indexes):
                        rest_km = float(stage_ends[n - k])
                        rest_points.append(_route_point_at_km_fill(rest_km))
                        rest_dist_km.append(rest_km)
                    total += len(rest_points)
        except Exception as fill_exc:
            log.warning('[PLAN] Missing-day sample augmentation failed: %s', fill_exc)

        # Emit route first
        try:
            # Build day-segmented route if tour params available
            route_segments = None
            start_marker = None
            end_marker = None
            day_headings: Dict[int, float] = {}
            try:
                coords = route_feature['geometry']['coordinates']
                if coords and len(coords) >= 2:
                    if not is_dry_run:
                        # Always provide start/end markers when start_date is known
                        if start_date is not None:
                            start_marker = {
                                "type": "Feature",
                                "geometry": {"type": "Point", "coordinates": coords[0]},
                                "properties": {"date": start_date.isoformat(), "label": start_date.isoformat()}
                            }
                            try:
                                log.info('[FLAGS] Start flag rendered at %.5f, %.5f', coords[0][1], coords[0][0])
                            except Exception:
                                pass
                            end_date = _tour_date(tour_days - 1) if tour_days else start_date
                            end_marker = {
                                "type": "Feature",
                                "geometry": {"type": "Point", "coordinates": coords[-1]},
                                "properties": {"date": end_date.isoformat(), "label": end_date.isoformat()}
                            }
                            try:
                                log.info('[FLAGS] Finish flag rendered at %.5f, %.5f', coords[-1][1], coords[-1][0])
                            except Exception:
                                pass
                        # Exact split into `tour_days` segments using distance marks
                        if segment_length and start_date is not None and tour_days and tour_days > 0:
                            marks = stage_marks
                            segs = []
                            acc = 0.0
                            cur = [coords[0]]
                            next_mark_idx = 0
                            def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
                                import math as _m
                                phi1 = _m.radians(lat1); phi2 = _m.radians(lat2)
                                dl = _m.radians(lon2 - lon1)
                                y = _m.sin(dl) * _m.cos(phi2)
                                x = _m.cos(phi1)*_m.sin(phi2) - _m.sin(phi1)*_m.cos(phi2)*_m.cos(dl)
                                ang = (_m.degrees(_m.atan2(y, x)) + 360.0) % 360.0
                                return ang
                            for i in range(1, len(coords)):
                                lon1, lat1 = coords[i-1]
                                lon2, lat2 = coords[i]
                                seg_km = haversine_km(lat1, lon1, lat2, lon2)
                                if seg_km <= 0:
                                    cur.append(coords[i])
                                    continue
                                # Process any marks that lie within this segment
                                while next_mark_idx < len(marks) and (acc + seg_km) >= marks[next_mark_idx]:
                                    mark_dist = marks[next_mark_idx]
                                    t = max(0.0, min(1.0, (mark_dist - acc) / seg_km))
                                    split_lon = lon1 + (lon2 - lon1) * t
                                    split_lat = lat1 + (lat2 - lat1) * t
                                    split_pt = [split_lon, split_lat]
                                    # close current segment at split point
                                    cur.append(split_pt)
                                    day_idx = next_mark_idx  # 0-based day index
                                    d = _tour_date(day_idx)
                                    # compute representative heading for this segment (start->end)
                                    try:
                                        seg_coords = cur
                                        h = _bearing_deg(seg_coords[0][1], seg_coords[0][0], seg_coords[-1][1], seg_coords[-1][0])
                                        day_headings[int(day_idx)] = float(h)
                                    except Exception:
                                        pass
                                    segs.append({
                                        "type": "Feature",
                                        "geometry": {"type": "LineString", "coordinates": cur},
                                        "properties": {"day_index": int(day_idx), "date": d.isoformat()}
                                    })
                                    # start new segment from split point
                                    cur = [split_pt]
                                    next_mark_idx += 1
                                # add the segment end point
                                cur.append(coords[i])
                                acc += seg_km
                            # Append last segment
                            last_day_idx = int(tour_days) - 1
                            dlast = _tour_date(last_day_idx)
                            try:
                                hlast = _bearing_deg(cur[0][1], cur[0][0], cur[-1][1], cur[-1][0])
                                day_headings[int(last_day_idx)] = float(hlast)
                            except Exception:
                                pass
                            segs.append({
                                "type": "Feature",
                                "geometry": {"type": "LineString", "coordinates": cur},
                                "properties": {"day_index": last_day_idx, "date": dlast.isoformat()}
                            })
                            route_segments = {"type": "FeatureCollection", "features": segs}
                            log.info('[PLAN] Route segmentation created: %d segments for %d days', len(segs), tour_days)
            except Exception as e:
                log.warning('[SSE] route segmentation error: %s', e)
            # Years span used by fetchers
            try:
                # Derive span from request params if provided; fallback to recent years ending last year
                num_years = int(hist_years_param) if hist_years_param else session_state.get('num_years', 10)
                start_year = None
                if hist_start_param:
                    try:
                        start_year = int(hist_start_param)
                    except Exception:
                        start_year = None
                if start_year is None:
                    today_year = _dt.date.today().year
                    years_end = today_year - 1
                    years_start = years_end - int(num_years) + 1
                else:
                    years_start = int(start_year)
                    years_end = years_start + int(num_years) - 1
            except Exception:
                years_start = None
                years_end = None
            if not weather_only_stream:
                route_msg = json.dumps({
                    "route": route_feature,
                    "route_segments": route_segments,
                    "start_marker": start_marker,
                    "end_marker": end_marker,
                    # Echo the GPX actually used so the frontend can keep the
                    # "Loaded GPX" label consistent even when an override is missing.
                    "gpx_path": str(gpx_path),
                    "gpx_name": _display_gpx_name_for_path(gpx_path, session_state.get('last_gpx_name')),
                    "years_start": years_start,
                    "years_end": years_end,
                    "total": total
                })
                # Abort if a newer non-dry-run stream started
                if not _is_stream_token_current(str(session_id) if session_id else None, local_token, is_dry_run):
                    log.info('[SSE] stream cancelled before route emit')
                    return
                yield f"event: route\ndata: {route_msg}\n\n"
                log.info('[SSE] route emitted: points=%d', total)
            else:
                log.info('[SSE] weather_only=1: skipping route emit')
        except Exception:
            pass
        sampled_total_km = float(profile_dist_km[-1]) if profile_dist_km else 0.0

        # Compute simple route heading at each sampled point (bearing prev→next)
        def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
            import math as _m
            phi1 = _m.radians(lat1); phi2 = _m.radians(lat2)
            dl = _m.radians(lon2 - lon1)
            y = _m.sin(dl) * _m.cos(phi2)
            x = _m.cos(phi1)*_m.sin(phi2) - _m.sin(phi1)*_m.cos(phi2)*_m.cos(dl)
            ang = (_m.degrees(_m.atan2(y, x)) + 360.0) % 360.0
            return ang
        sampled_heading_deg = []
        for i in range(len(profile_points)):
            if i == 0 and len(profile_points) > 1:
                lat1, lon1 = profile_points[i]
                lat2, lon2 = profile_points[i+1]
            elif i == len(profile_points)-1 and len(profile_points) > 1:
                lat1, lon1 = profile_points[i-1]
                lat2, lon2 = profile_points[i]
            else:
                lat1, lon1 = profile_points[i-1]
                lat2, lon2 = profile_points[i+1]
            sampled_heading_deg.append(_bearing_deg(lat1, lon1, lat2, lon2))

        # Monotonic glyph distance from start (based on route cumulative distance).
        # IMPORTANT: Do NOT use haversine distance between glyph points here — that
        # underestimates the true along-route distance (chord vs path) and causes
        # glyphs to end early on the profile chart.
        try:
            prev = 0.0
            monotonic_glyph_cum_km = []
            for d in glyph_cum_km:
                d = float(d)
                if d < prev:
                    d = prev
                monotonic_glyph_cum_km.append(d)
                prev = d
            glyph_cum_km = monotonic_glyph_cum_km

            # Optional: ensure the series reaches the full profile length.
            # (The profile chart x-axis uses `sampled_total_km`.)
            try:
                route_total_km = float(sampled_total_km) if sampled_total_km else float(route_data.get('total_km') or 0.0)
                last_d = float(glyph_cum_km[-1]) if glyph_cum_km else 0.0
                if route_total_km > 0.0 and last_d > 0.0:
                    rel_err = abs(route_total_km - last_d) / route_total_km
                    if rel_err > 0.10:
                        scale = route_total_km / last_d
                        glyph_cum_km = [float(x) * float(scale) for x in glyph_cum_km]
            except Exception:
                pass
        except Exception:
            glyph_cum_km = [float(v) for v in glyph_cum_km]

        # The sampler emits the GPX start twice; it must not weigh twice in the daily rain.
        repeated_points = {
            i for i in range(1, len(glyph_cum_km))
            if i < len(sampled_points) and tuple(sampled_points[i]) == tuple(sampled_points[i - 1])
            and float(glyph_cum_km[i]) == float(glyph_cum_km[i - 1])
        }
        first_rest_point = len(sampled_points)
        sampled_points = list(sampled_points) + rest_points
        glyph_cum_km = list(glyph_cum_km) + rest_dist_km

        def _glyph_dist_km(i: int) -> float:
            try:
                ii = int(i)
                if 0 <= ii < len(glyph_cum_km):
                    return float(glyph_cum_km[ii])
            except Exception:
                pass
            if glyph_cum_km:
                idx = max(0, min(int(i), len(glyph_cum_km) - 1))
                return float(glyph_cum_km[idx])
            return 0.0

        # Day boundaries marks (distance in km from start)
        day_boundaries = []
        try:
            if segment_length and start_date is not None and tour_days and tour_days > 0:
                marks = stage_marks
                for k, m in enumerate(marks):
                    d = _tour_date(k)
                    day_boundaries.append({"distance_km": float(m), "day_index": int(k), "date": d.isoformat()})
                try:
                    if elevation_diagnostics:
                        seg_stats = compute_segment_ascent_sum(elevation_source_dist_km, elevation_source_m, marks)
                        stage_sum = float(seg_stats.get('sum_ascent_m', 0.0))
                        source_total = 0.0
                        for st in list(elevation_diagnostics.get('stages') or []):
                            if str(st.get('key')) == 'original_gpx':
                                source_total = float(st.get('ascent_m', 0.0))
                                break
                        delta = abs(stage_sum - source_total)
                        tol = max(1.0, source_total * 0.002)
                        validation = dict(elevation_diagnostics.get('validation') or {})
                        validation['stage_ascent_matches_total'] = bool(delta <= tol)
                        validation['stage_ascent_delta_m'] = float(delta)
                        validation['stage_ascent_sum_m'] = float(stage_sum)
                        validation['stage_ascent_tol_m'] = float(tol)
                        elevation_diagnostics['validation'] = validation
                        elevation_diagnostics['segment_ascent_m'] = list(seg_stats.get('segment_ascent_m') or [])
                except Exception:
                    pass
        except Exception:
            pass

        # Emit profile event with necessary arrays
        if not weather_only_stream:
            # Gradient colouring: sections of the original GPX elevation in the
            # direction of travel (arrays are already reversed for a reversed tour).
            try:
                gradient_sections = _route_gradient.gradient_sections(elevation_source_dist_km, elevation_source_m)
            except Exception:
                log.exception('Route gradient sections failed')
                gradient_sections = []
            try:
                prof_msg = json.dumps({
                    "profile": {
                        "sampled_points": [[float(lon), float(lat)] for (lat, lon) in profile_points],
                        "sampled_dist_km": [float(v) for v in profile_dist_km],
                        "sampled_heading_deg": sampled_heading_deg,
                        "elev_m": profile_elev_m,
                        "day_boundaries": day_boundaries,
                        "elevation_source": {
                            "key": "original_gpx",
                            "label": "Original GPX",
                            "dist_km": [float(v) for v in elevation_source_dist_km],
                            "elev_m": elevation_source_m,
                        },
                        "elevation_diagnostics": elevation_diagnostics,
                        "gradient_sections": gradient_sections,
                        "gradient_classes": _route_gradient.legend(),
                    }
                })
                # Cancel check before profile emit
                if not _is_stream_token_current(str(session_id) if session_id else None, local_token, is_dry_run):
                    log.info('[SSE] stream cancelled before profile emit')
                    return
                yield f"event: profile\ndata: {prof_msg}\n\n"
                # Optional dry-run: after sending profile, finish without station fetching
                try:
                    if str(dry_run_param).lower() in ('1','true','yes'):
                        yield "event: done\ndata: {\"stations_count\": 0}\n\n"
                        log.info('[SSE] dry-run done (profile only)')
                        return
                except Exception:
                    pass
            except Exception as _e:
                log.warning('[SSE] profile emit failed: %s', _e)
        else:
            log.info('[SSE] weather_only=1: skipping profile emit')

        # Helper: nearest segment day assignment using route_segments
        def _nearest_segment_day(lat: float, lon: float):
            try:
                rs = route_segments
            except Exception:
                rs = None
            if not rs or not rs.get('features'):
                return None
            import math
            best_d2 = float('inf')
            best_day = None
            for seg in rs['features']:
                try:
                    day_val = seg['properties'].get('day_index')
                    if day_val is None:
                        continue
                    coords_seg = seg['geometry']['coordinates']
                    # Use simple equirectangular projection for distance
                    for j in range(1, len(coords_seg)):
                        lon1, lat1 = coords_seg[j-1]
                        lon2, lat2 = coords_seg[j]
                        mx = (lat1 + lat2) * 0.5
                        dx = (lon2 - lon1) * (3.141592653589793 / 180.0) * max(0.1, abs(math.cos(mx * 3.141592653589793 / 180.0)))
                        dy = (lat2 - lat1) * (3.141592653589793 / 180.0)
                        # segment vector
                        sx = dx
                        sy = dy
                        # point vector
                        px = (lon - lon1) * (3.141592653589793 / 180.0) * max(0.1, abs(math.cos(mx * 3.141592653589793 / 180.0)))
                        py = (lat - lat1) * (3.141592653589793 / 180.0)
                        denom = sx * sx + sy * sy
                        t = 0.0 if denom <= 1e-12 else max(0.0, min(1.0, (px * sx + py * sy) / denom))
                        cx = sx * t
                        cy = sy * t
                        rx = px - cx
                        ry = py - cy
                        d2 = rx * rx + ry * ry
                        if d2 < best_d2:
                            best_d2 = d2
                            best_day = int(day_val)
                except Exception:
                    continue
            return best_day

        tour_planning = tour_planning_param not in ('0', 'false', 'False')
        df_cache: Dict[str, Any] = {}
        completed = 0

        # Optional override for historical years window
        try:
            years_window = int(hist_years_param) if hist_years_param else 10
            if years_window < 1:
                years_window = 10
        except Exception:
            years_window = 10

        # Requested historical year span (aligns with frontend settings).
        # Used both for cache keying and for providers that support explicit year ranges.
        try:
            import datetime as _dt
            years_end_req = _dt.date.today().year - 1
            if hist_start_param:
                years_start_req = int(hist_start_param)
                years_end_req = min(years_end_req, years_start_req + int(years_window) - 1)
            else:
                years_start_req = years_end_req - int(years_window) + 1
            years_start_req = int(years_start_req)
            years_end_req = int(years_end_req)
        except Exception:
            years_start_req = None
            years_end_req = None

        if years_selected_req:
            try:
                years_start_req = int(min(years_selected_req))
                years_end_req = int(max(years_selected_req))
            except Exception:
                pass
        requested_years_list = _normalize_requested_years(
            years_selected=years_selected_req,
            start_year=years_start_req,
            end_year=years_end_req,
        )

        def _span_tag() -> str:
            if years_selected_req:
                return f"ysel{'-'.join(str(int(year)) for year in years_selected_req)}"
            if years_start_req is None or years_end_req is None:
                return f"yspan{int(years_window)}"
            return f"y{int(years_start_req)}-{int(years_end_req)}"

        def _span_exact_match(st: Any) -> bool:
            """True iff `st` explicitly matches the requested historical year span.

            This prevents offline/cached single-year tiles (e.g. 2025-only) from being
            used when the user explicitly selected a different year (e.g. 2020).
            """
            try:
                if years_start_req is None or years_end_req is None:
                    return True
                if not isinstance(st, dict):
                    return False
                ys = st.get('_years_start')
                ye = st.get('_years_end')
                if ys is None or ye is None:
                    return False
                return int(ys) == int(years_start_req) and int(ye) == int(years_end_req)
            except Exception:
                return False

        def _years_span_from_stats(st: Any) -> int:
            try:
                if not isinstance(st, dict):
                    return 0
                ys = st.get('_years_start')
                ye = st.get('_years_end')
                if ys is not None and ye is not None:
                    ys_i = int(ys)
                    ye_i = int(ye)
                    if ye_i >= ys_i:
                        return int(ye_i - ys_i + 1)
                md = st.get('_match_days')
                if isinstance(md, (int, float)):
                    return int(md)
                return 0
            except Exception:
                return 0

        # Track what data was actually used (for accurate UI messaging).
        provenance_counts: Dict[str, int] = {
            'disk_cache': 0,
            'offline_tile': 0,
            'api': 0,
            'dummy': 0,
            'skipped': 0,
        }
        provenance_providers: set[str] = set()
        years_used_min: int | None = None
        years_used_max: int | None = None
        years_used_set: set[int] = set()

        def _record_years(ys: Any = None, ye: Any = None, years_used: Any = None) -> None:
            nonlocal years_used_min, years_used_max, years_used_set
            if isinstance(years_used, (list, tuple, set)):
                normalized_years: list[int] = []
                for year in years_used:
                    try:
                        normalized_years.append(int(year))
                    except Exception:
                        continue
                if not normalized_years:
                    return
                for year in normalized_years:
                    years_used_set.add(int(year))
                ys_i = min(normalized_years)
                ye_i = max(normalized_years)
                if years_used_min is None or ys_i < years_used_min:
                    years_used_min = ys_i
                if years_used_max is None or ye_i > years_used_max:
                    years_used_max = ye_i
                return
            try:
                ys_i = int(ys)
                ye_i = int(ye)
            except Exception:
                return
            if years_used_min is None or ys_i < years_used_min:
                years_used_min = ys_i
            if years_used_max is None or ye_i > years_used_max:
                years_used_max = ye_i
            if ye_i < ys_i:
                return
            for year in range(ys_i, ye_i + 1):
                years_used_set.add(int(year))

        def _record_stats_years(stats: Any) -> None:
            try:
                if not isinstance(stats, dict):
                    return
                years_used = stats.get('_years_used')
                if isinstance(years_used, (list, tuple, set)) and years_used:
                    _record_years(years_used=years_used)
                    return
                ys = stats.get('_years_start')
                ye = stats.get('_years_end')
                if ys is not None and ye is not None:
                    _record_years(ys, ye)
            except Exception:
                return

        def _record_provider(p: Any) -> None:
            try:
                if p is None:
                    return
                s = str(p).strip()
                if not s:
                    return
                provenance_providers.add(s)
            except Exception:
                return

        def _df_year_span(df: Any) -> tuple[int, int] | None:
            try:
                if df is None or getattr(df, 'empty', False):
                    return None
                ser = None
                if isinstance(df, pd.DataFrame):
                    if 'date' in df.columns:
                        ser = pd.to_datetime(df['date'], errors='coerce')
                    elif 'time' in df.columns:
                        ser = pd.to_datetime(df['time'], errors='coerce')
                if ser is None:
                    try:
                        ser = pd.to_datetime(getattr(df, 'index', None), errors='coerce')
                    except Exception:
                        ser = None
                if ser is None:
                    return None
                years = pd.Series(ser).dropna().dt.year
                years = years[pd.notna(years)]
                if len(years) == 0:
                    return None
                return (int(years.min()), int(years.max()))
            except Exception:
                return None

        def _df_provider(df: Any) -> str | None:
            try:
                if df is None or getattr(df, 'empty', False):
                    return None
                if isinstance(df, pd.DataFrame) and '_provider' in df.columns:
                    vals = df['_provider'].dropna().astype(str)
                    if len(vals) == 0:
                        return None
                    return str(vals.iloc[0])
            except Exception:
                return None
            return None

        def _format_years_span(ys: int | None, ye: int | None) -> str | None:
            if ys is None or ye is None:
                return None
            try:
                if int(ys) == int(ye):
                    return f"{int(ys)}"
                return f"{int(ys)}..{int(ye)}"
            except Exception:
                return None

        def _station_source_text() -> str | None:
            used = [k for k, v in provenance_counts.items() if int(v) > 0]
            if not used:
                return None

            forecast_mode_active = (tour_weather_mode == 'forecast')
            years_txt = _format_years_span(years_used_min, years_used_max)
            providers = sorted(list(provenance_providers))
            provider_txt = None
            if len(providers) == 1:
                p = providers[0].lower()
                if p in ('openmeteo', 'open-meteo', 'open_meteo'):
                    provider_txt = 'Open-Meteo'
                elif p in ('openmeteo_forecast', 'openmeteo_forecast_hourly'):
                    provider_txt = 'Open-Meteo'
                elif p == 'meteostat':
                    provider_txt = 'Meteostat'
                else:
                    provider_txt = providers[0]

            if used == ['offline_tile']:
                base = 'offline Open-Meteo tile DB'
            elif used == ['disk_cache']:
                if forecast_mode_active:
                    base = f"cached {provider_txt} forecast stats" if provider_txt else 'cached forecast stats'
                else:
                    base = f"cached {provider_txt} station stats" if provider_txt else 'cached station stats'
            elif used == ['api']:
                if forecast_mode_active:
                    base = f"live {provider_txt} forecast" if provider_txt else 'live forecast data'
                else:
                    base = f"historical {provider_txt} weather data" if provider_txt else 'historical weather data'
            elif used == ['dummy']:
                base = 'fallback dummy data'
            else:
                parts = []
                if provenance_counts.get('offline_tile', 0) > 0:
                    parts.append('offline tiles')
                if provenance_counts.get('disk_cache', 0) > 0:
                    parts.append('cached forecast stats' if forecast_mode_active else 'cached stats')
                if provenance_counts.get('api', 0) > 0:
                    parts.append('forecast data' if forecast_mode_active else 'historical data')
                if provenance_counts.get('dummy', 0) > 0:
                    parts.append('dummy fallback')
                if provenance_counts.get('skipped', 0) > 0:
                    parts.append('skipped points')
                base = 'mixed sources' + (f" ({' / '.join(parts)})" if parts else '')

            if years_txt and (not forecast_mode_active) and 'dummy' not in used:
                base = f"{base} {years_txt}"
            return f"from {base}"

        def _year_coverage_provenance() -> Dict[str, Any]:
            requested = [int(year) for year in requested_years_list]
            used_set = {int(year) for year in years_used_set}
            requested_set = {int(year) for year in requested}
            used = [int(year) for year in requested if int(year) in used_set]
            missing_requested = [int(year) for year in requested if int(year) not in years_used_set]
            used_unrequested = sorted((int(year) for year in used_set if int(year) not in requested_set), reverse=True)
            skipped_points = int(provenance_counts.get('skipped', 0) or 0)
            fallback_active = bool(missing_requested or used_unrequested or int(provenance_counts.get('dummy', 0) or 0) > 0 or skipped_points > 0)

            def _fmt_years(values: list[int]) -> str:
                return ', '.join(str(int(value)) for value in values)

            summary_parts: list[str] = []
            if used:
                summary_parts.append(f"Contributing selected years: {_fmt_years(used)}")
            if missing_requested:
                summary_parts.append(f"Missing selected: {_fmt_years(missing_requested)}")
            if used_unrequested:
                summary_parts.append(f"Fallback outside selection: {_fmt_years(used_unrequested)}")
            if int(provenance_counts.get('dummy', 0) or 0) > 0:
                summary_parts.append('Dummy fallback used')
            if skipped_points > 0:
                summary_parts.append(f"Skipped points: {skipped_points}")

            return {
                'requested_years': requested,
                'used_years': used,
                'missing_requested_years': missing_requested,
                'used_unrequested_years': used_unrequested,
                'skipped_points': skipped_points,
                'fallback_active': bool(fallback_active),
                'summary_text': ' ; '.join(summary_parts) if summary_parts else None,
            }

        def _emit_skipped_route_point(index: int, lat: float, lon: float, reason: str, assigned_date: Any = None, day_idx: Any = None) -> str:
            nonlocal completed
            try:
                provenance_counts['skipped'] += 1
            except Exception:
                pass
            completed += 1
            payload: Dict[str, Any] = {
                'skipped': True,
                'reason': str(reason or 'No valid weather data for this route point'),
                'point_index': int(index),
                'lat': float(lat),
                'lon': float(lon),
                'distance_from_start_km': _glyph_dist_km(index),
                'completed': int(completed),
                'total': int(total),
            }
            try:
                if assigned_date is not None:
                    payload['date'] = assigned_date.isoformat()
            except Exception:
                pass
            try:
                if day_idx is not None:
                    payload['tour_day_index'] = int(day_idx)
            except Exception:
                pass
            return json.dumps(payload)

        reuse_per_day = str(reuse_per_day_param).lower() in ('1', 'true', 'yes', 'on')
        require_point_level_offline_stats = bool(reuse_per_day and (offline_only or (_offline_strict_enabled() and _get_offline_store() is not None)))
        route_start_effective_mode = _effective_tour_weather_mode(tour_weather_mode, start_date)

        if tour_planning and sampled_points and reuse_per_day and route_start_effective_mode == 'climatology' and (not require_point_level_offline_stats):
            # Tour Planning (optional): reuse stats PER DAY (not for the whole tour).
            # Default behavior is per-point stats (day + coordinate) so long routes
            # do not show repeated glyphs within a day segment.
            use_per_day = bool(segment_length and start_date is not None and tour_days is not None and tour_days > 0)

            def _dummy_stats(m: int, d: int) -> Dict[str, Any]:
                base_t = 15.0 if m in (4, 5, 6, 9, 10) else (25.0 if m in (7, 8) else (5.0 if m in (1, 2, 12) else 12.0))
                return {
                    'temperature_c': base_t,
                    'temp_p25': base_t - 2.0,
                    'temp_p75': base_t + 2.0,
                    'precipitation_mm': 0.0,
                    'wind_dir_deg': 180.0,
                    'wind_var_deg': 20.0,
                    'wind_speed_ms': 4.0,
                    '_temp_source': 'dummy_offline',
                }

            stats_by_day: Dict[int, Tuple[Dict[str, Any], int]] = {}
            rep_by_day: Dict[int, Tuple[float, float]] = {}
            source_by_day: Dict[int, Dict[str, Any]] = {}

            if use_per_day:
                # Choose a representative glyph point per day by distance-to-midpoint of day segment.
                for d_idx in range(int(tour_days)):
                    target_km = _stage_mid_km(d_idx)
                    best_i = 0
                    best_abs = float('inf')
                    for i in range(first_rest_point):
                        dk = _glyph_dist_km(i)
                        a = abs(dk - target_km)
                        if a < best_abs:
                            best_abs = a
                            best_i = i
                    rep_by_day[d_idx] = (float(sampled_points[best_i][0]), float(sampled_points[best_i][1]))
                for k, rest_point in enumerate(rest_points):
                    rep_by_day[int(tour_days) + k] = rest_point
            else:
                # Legacy: single representative point.
                idx = len(sampled_points) // 2
                rep_by_day[0] = (float(sampled_points[idx][0]), float(sampled_points[idx][1]))

            for d_idx, (rep_lat, rep_lon) in rep_by_day.items():
                if use_per_day and start_date is not None:
                    assigned_date = _tour_date(d_idx)
                    mm = int(assigned_date.month)
                    dd = int(assigned_date.day)
                else:
                    assigned_date = None
                    mm = int(month)
                    dd = int(day)

                rep_qlat = _quantize(rep_lat, grid_deg)
                rep_qlon = _quantize(rep_lon, grid_deg)
                rep_stats_name = f"stats_lat{rep_qlat:.2f}_lon{rep_qlon:.2f}_m{mm:02d}_d{dd:02d}_{fetch_mode}_{_span_tag()}.json"
                rep_stats_path = STATS_CACHE_DIR / rep_stats_name

                rep_cache_hit = False
                offline_stats = None
                stats: Dict[str, Any] | None = None
                matches = 0
                try:
                    if rep_stats_path.exists():
                        stats = __import__('json').load(open(rep_stats_path, 'r', encoding='utf-8'))
                        matches = int(stats.get('_match_days', 0) or 0)
                        if not _stats_has_rain_percentiles(stats):
                            rep_cache_hit = False
                            stats = None
                            matches = 0
                            log.info('[CACHE][SSE] stale %s (missing rain percentiles) -> recompute', rep_stats_name)
                        elif not _stats_has_temperature_summary_fields(stats):
                            rep_cache_hit = False
                            stats = None
                            matches = 0
                            log.info('[CACHE][SSE] stale %s (missing temp summary fields) -> recompute', rep_stats_name)
                        elif not _span_exact_match(stats):
                            rep_cache_hit = False
                            stats = None
                            matches = 0
                            log.info('[CACHE][SSE] stale %s (years span mismatch) -> recompute', rep_stats_name)
                        else:
                            stats = _ensure_temperature_summary_fields(stats)
                            rep_cache_hit = True
                            log.info('[CACHE][SSE] hit %s', rep_stats_name)
                except Exception:
                    rep_cache_hit = False

                # Prefer multi-year if requested: cached may be single-year from an offline DB.
                cached_span = _years_span_from_stats(stats) if rep_cache_hit else 0

                # Always probe offline availability (cheap) to support fallback when API is unavailable.
                # Only accept offline/cached data that matches the requested year span unless the
                # request explicitly disallows online (offline-only/strict).
                must_accept_offline_anyway = bool((not force_online) and (offline_only or (_offline_strict_enabled() and _get_offline_store() is not None)))
                offline_stats_raw = None if force_online else _get_offline_stats(
                    rep_lat,
                    rep_lon,
                    mm,
                    dd,
                    start_year=years_start_req,
                    end_year=years_end_req,
                    years_selected=years_selected_req,
                    allow_span_mismatch=must_accept_offline_anyway,
                )
                offline_stats = offline_stats_raw if (offline_stats_raw is not None and (_span_exact_match(offline_stats_raw) or must_accept_offline_anyway)) else None
                offline_span = _years_span_from_stats(offline_stats) if offline_stats is not None else 0

                need_multi = int(years_window) >= 2
                has_multi_cached = cached_span >= 2
                has_multi_offline = offline_span >= 2

                # If we don't have multi-year cached, and offline is only single-year, we will try online
                # to warm the stats cache (unless offline-strict prevents outbound requests).
                if (not rep_cache_hit) and (offline_stats is not None) and (not need_multi):
                    # Simple path: no multi-year requested; offline is good enough.
                    stats = dict(offline_stats)
                    stats = _ensure_temperature_summary_fields(stats)
                    matches = int(stats.get('_match_days', 0) or 0)
                    log.info('[OFFLINE][SSE] Representative hit tile=%s match_days=%d', stats.get('_tile_id'), matches)
                    try:
                        s = {**stats, '_match_days': matches}
                        import json as _json
                        _json.dump(s, open(rep_stats_path, 'w', encoding='utf-8'), default=_json_default)
                        log.info('[CACHE][SSE] offline -> saved %s', rep_stats_name)
                    except Exception:
                        pass
                    # Continue to provenance tracking below.
                elif rep_cache_hit and (has_multi_cached or (not need_multi)):
                    # Cached stats already satisfy requested multi-year-ness.
                    pass
                elif (offline_stats is not None) and has_multi_offline:
                    # Multi-year offline DB (rare): use it.
                    stats = dict(offline_stats)
                    stats = _ensure_temperature_summary_fields(stats)
                    matches = int(stats.get('_match_days', 0) or 0)
                    log.info('[OFFLINE][SSE] Representative hit tile=%s match_days=%d (multi-year)', stats.get('_tile_id'), matches)
                    try:
                        s = {**stats, '_match_days': matches}
                        import json as _json
                        _json.dump(s, open(rep_stats_path, 'w', encoding='utf-8'), default=_json_default)
                        log.info('[CACHE][SSE] offline -> saved %s', rep_stats_name)
                    except Exception:
                        pass

                df = None

                # If cache does not satisfy the requested multi-year window, try online (warm cache).
                # If offline strict is enabled, we can only use offline/cached data.
                must_skip_online = bool((not force_online) and (offline_only or (_offline_strict_enabled() and _get_offline_store() is not None)))

                if ((not rep_cache_hit) or (need_multi and (not has_multi_cached))) and (stats is None) and (not must_skip_online):
                    if (not force_online) and _offline_strict_enabled() and _get_offline_store() is not None:
                        yield "event: error\ndata: {\"error\": \"Offline strict mode: no offline data for representative point/day.\"}\n\n"
                        return
                    if fetch_mode == 'single_day':
                        df = fetch_daily_weather_same_day(
                            rep_lat,
                            rep_lon,
                            mm,
                            dd,
                            years_window=years_window,
                            start_year=years_start_req,
                            end_year=years_end_req,
                        )
                    else:
                        df = fetch_daily_weather(
                            rep_lat,
                            rep_lon,
                            mm,
                            dd,
                            years_window=years_window,
                            start_year=years_start_req,
                            end_year=years_end_req,
                        )

                df_span = _df_year_span(df)
                df_prov = _df_provider(df)
                if df_span is not None:
                    _record_years(df_span[0], df_span[1])
                _record_provider(df_prov)

                if (stats is None) and (df is None or len(df) < (1 if fetch_mode == 'single_day' else 30)):
                    # If API is unavailable, fall back to OFFLINE only if it matches the requested span.
                    # Otherwise use dummy stats to avoid showing a different year than selected.
                    if offline_stats is not None:
                        stats = dict(offline_stats)
                        stats = _ensure_temperature_summary_fields(stats)
                        matches = int(stats.get('_match_days', 0) or 0)
                        log.info('[OFFLINE][SSE] Representative fallback tile=%s match_days=%d', stats.get('_tile_id'), matches)
                    else:
                        stats = _dummy_stats(mm, dd)
                        matches = 0
                elif rep_cache_hit and isinstance(stats, dict) and (has_multi_cached or (not need_multi)):
                    pass
                elif stats is not None and isinstance(stats, dict) and (offline_stats is not None):
                    # already handled above, including aggregated partial multi-year offline coverage
                    pass
                else:
                    stats, matches = compute_weather_statistics(df, mm, dd)
                    # Attach provenance for later accurate UI messaging.
                    try:
                        if df_span is not None:
                            stats['_years_start'] = int(df_span[0])
                            stats['_years_end'] = int(df_span[1])
                        if df_prov:
                            stats['_provider'] = str(df_prov)
                    except Exception:
                        pass
                    # Representative daytime temperature from hourly data (online only).
                    try:
                        dfh = fetch_hourly_weather_same_day(
                            rep_lat,
                            rep_lon,
                            mm,
                            dd,
                            years_window=years_window,
                            start_year=years_start_req,
                            end_year=years_end_req,
                        )
                        dt_stats, _dt_points = compute_daytime_temperature_statistics(
                            dfh,
                            mm,
                            dd,
                            start_hour=active_hour_start,
                            end_hour=active_hour_end,
                        )
                        stats.update(dt_stats)
                        stats['_temp_source'] = 'hourly_daytime'
                    except Exception as e:
                        log.warning('[SSE] Daytime temp unavailable (rep): %s', e)
                    stats = _ensure_temperature_summary_fields(stats)
                    try:
                        s = {**stats, '_match_days': matches}
                        import json as _json
                        _json.dump(s, open(rep_stats_path, 'w', encoding='utf-8'), default=_json_default)
                        log.info('[CACHE][SSE] miss -> saved %s', rep_stats_name)
                    except Exception:
                        pass

                if stats is None:
                    stats = _dummy_stats(mm, dd)
                    matches = 0

                # Attach date metadata to reused stats (safe to override per day).
                try:
                    stats = dict(stats)
                    if assigned_date is not None:
                        stats['_assigned_date'] = assigned_date.isoformat()
                except Exception:
                    pass
                stats_by_day[int(d_idx)] = (dict(stats), int(matches))

                # Track per-day provenance so per-glyph counts are accurate.
                try:
                    src = 'dummy' if str(stats.get('_temp_source', '')).startswith('dummy') else ('offline_tile' if bool(stats.get('_offline')) else ('disk_cache' if rep_cache_hit else 'api'))
                    _record_stats_years(stats)
                    _record_provider(stats.get('_provider'))
                    source_by_day[int(d_idx)] = {
                        'source': src,
                        'years_start': stats.get('_years_start'),
                        'years_end': stats.get('_years_end'),
                        'years_used': list(stats.get('_years_used') or []),
                        'provider': stats.get('_provider'),
                    }
                except Exception:
                    source_by_day[int(d_idx)] = {'source': 'unknown'}

            if not stats_by_day:
                # Should not happen, but keep UI responsive.
                stats_by_day[0] = (_dummy_stats(month, day), 0)

            for i, (lat, lon) in enumerate(sampled_points):
                # Cancel check to prevent parallel streams
                if not _is_stream_token_current(str(session_id) if session_id else None, local_token, is_dry_run):
                    log.info('[SSE] stream cancelled during station loop')
                    return
                try:
                    day_idx = 0
                    assigned_date = None
                    if use_per_day and start_date is not None:
                        try:
                            day_idx = _nearest_segment_day(lat, lon)
                        except Exception:
                            day_idx = None
                        d_km = _glyph_dist_km(i)

                        day_idx_by_dist = None
                        try:
                            import bisect as _bisect
                            marks = stage_marks
                            day_idx_by_dist = int(max(0, min(int(tour_days) - 1, _bisect.bisect_left(marks, d_km))))
                        except Exception:
                            try:
                                day_idx_by_dist = int(max(0, min(int(tour_days) - 1, int(d_km // float(segment_length)))))
                            except Exception:
                                day_idx_by_dist = None

                        if day_idx is None:
                            day_idx = day_idx_by_dist if day_idx_by_dist is not None else 0
                        else:
                            try:
                                if (day_idx_by_dist is not None) and (abs(int(day_idx) - int(day_idx_by_dist)) > 1):
                                    day_idx = int(day_idx_by_dist)
                            except Exception:
                                pass

                        try:
                            day_idx = int(max(0, min(int(tour_days) - 1, int(day_idx))))
                        except Exception:
                            day_idx = 0
                        if i >= first_rest_point:
                            day_idx = int(tour_days) + (i - first_rest_point)
                        assigned_date = _tour_date(day_idx)

                    stats, matches = stats_by_day.get(int(day_idx), next(iter(stats_by_day.values())))

                    # Count provenance per glyph based on its assigned day.
                    try:
                        sm = source_by_day.get(int(day_idx), {})
                        src = str(sm.get('source', '') or '')
                        if src in provenance_counts:
                            provenance_counts[src] += 1
                        _record_years(sm.get('years_start'), sm.get('years_end'), sm.get('years_used'))
                        _record_provider(sm.get('provider'))
                    except Exception:
                        pass

                    svg = generate_glyph_v2(stats, debug=False)
                    feature = {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [lon, lat]},
                        "properties": {
                            **stats,
                            "svg": svg,
                            "station_id": f"point_{i}",
                            "station_name": f"Route Point {i}",
                            "station_lat": lat,
                            "station_lon": lon,
                            "min_distance_to_route_km": 0.0,
                            "usage_count": 1,
                            "_match_days": matches,
                            "_source_mode": ("tour_planning_offline" if bool(stats.get('_offline')) else "tour_planning_reused"),
                            "distance_from_start_km": _glyph_dist_km(i)
                        }
                    }
                    if use_per_day and assigned_date is not None:
                        feature['properties']['tour_day_index'] = int(day_idx)
                        feature['properties']['tour_total_days'] = int(tour_days)
                        feature['properties']['date'] = assigned_date.isoformat()
                    try:
                        wspd = float(stats.get('wind_speed_ms', 0.0))
                        gmax = float(stats.get('wind_gust_ms', 0.0)) if 'wind_gust_ms' in stats else 0.0
                        feature['properties']['_wind_warning'] = (wspd >= 17.2) or (gmax >= 20.0)
                    except Exception:
                        feature['properties']['_wind_warning'] = False
                    completed += 1
                    msg = json.dumps({"feature": feature, "completed": completed, "total": total})
                    yield f"event: station\ndata: {msg}\n\n"
                    if completed % 5 == 0 or completed == total:
                        log.info('[SSE] station emitted %d/%d', completed, total)
                except Exception:
                    completed += 1
                    yield f"event: station\ndata: {{\"error\": \"compose error\", \"completed\": {completed}, \"total\": {total}}}\n\n"
            # Aggregate tour summary (reused stats per day)
            try:
                import numpy as _np, math as _m, json as _json
                total_days_val = int(tour_days) if tour_days else 0
                def _cos_rel(wdir_deg: float, route_deg: float) -> float:
                    # wind dir is FROM; convert to TO
                    wto = (float(wdir_deg) + 180.0) % 360.0
                    ang = _m.radians(wto - float(route_deg))
                    return float(_m.cos(ang))
                # Comfort thresholds
                T_COLD = float(temp_cold_param) if temp_cold_param is not None else 15.0
                T_HOT = float(temp_hot_param) if temp_hot_param is not None else 25.0
                R_MAX = float(rain_high_param) if rain_high_param is not None else 1.0
                W_HEAD = float(wind_head_comfort_param) if wind_head_comfort_param is not None else 4.0
                W_TAIL = float(wind_tail_comfort_param) if wind_tail_comfort_param is not None else 10.0
                rain_days = 0; headwind_days = 0; tailwind_days = 0; comfort_days = 0; extreme_hot = 0; extreme_cold = 0
                temps = []; winds = []; precs = []
                day_summaries = []
                for d_idx in range(total_days_val):
                    st, _mch = stats_by_day.get(int(d_idx), next(iter(stats_by_day.values())))
                    # Prefer daytime/ride-hours median temperature when available.
                    try:
                        t_src = st.get('temp_day_median', None)
                        if t_src is None:
                            t_src = st.get('temperature_c', 0.0)
                        t = float(t_src)
                    except Exception:
                        t = float(st.get('temperature_c', 0.0))
                    w = float(st.get('wind_speed_ms', 0.0))
                    pmm = float(st.get('precipitation_mm', 0.0))
                    temps.append(t); winds.append(w); precs.append(pmm)
                    if pmm >= 1.0: rain_days += 1
                    # relative wind sign vs segment heading
                    seg_head = float(day_headings.get(d_idx, st.get('wind_dir_deg', 0.0)))
                    eff = _cos_rel(float(st.get('wind_dir_deg', 0.0)), seg_head)
                    if eff > 0.33: tailwind_days += 1
                    elif eff < -0.33: headwind_days += 1
                    # comfort criteria
                    # Comfort: temp within [T_COLD..T_HOT], rain below R_MAX, wind threshold varies by effective wind direction
                    is_lucky_day = False
                    if (T_COLD <= t <= T_HOT) and (pmm < R_MAX):
                        # eff < -0.33 → headwind, eff > 0.33 → tailwind, else crosswind → treat like headwind
                        if eff < -0.33:
                            if w < W_HEAD:
                                comfort_days += 1
                                is_lucky_day = True
                        elif eff > 0.33:
                            if w < W_TAIL:
                                comfort_days += 1
                                is_lucky_day = True
                        else:
                            if w < W_HEAD:
                                comfort_days += 1
                                is_lucky_day = True
                    if t >= 30.0: extreme_hot += 1
                    if t <= 5.0: extreme_cold += 1
                    day_summaries.append({
                        "day_index": int(d_idx),
                        "temp_median": float(t),
                        "wind_mean": float(w),
                        "precip_sum": float(pmm),
                        "precip_mean": float(pmm),
                        "eff_mean": float(eff),
                        "lucky": bool(is_lucky_day),
                        "weather_source": "climatology",
                    })
                rest_day_summaries = []
                for k, n in enumerate(rest_indexes):
                    if (int(tour_days) + k) not in stats_by_day:
                        continue
                    st = stats_by_day[int(tour_days) + k][0]
                    t_rest = st.get('temp_day_median')
                    rest_day_summaries.append({
                        "calendar_index": int(n),
                        "date": _tour_date(int(tour_days) + k).isoformat(),
                        "temp_median": float(t_rest if t_rest is not None else st.get('temperature_c', 0.0)),
                        "wind_mean": float(st.get('wind_speed_ms', 0.0)),
                        "precip_sum": float(st.get('precipitation_mm', 0.0)),
                        "weather_source": "climatology",
                    })
                med_t = float(_np.nanmedian(temps)) if temps else None
                max_t = float(_np.nanmax(temps)) if temps else None
                min_t = float(_np.nanmin(temps)) if temps else None
                total_prec = float(_np.nansum(precs)) if precs else 0.0
                mean_wind = float(_np.nanmean(winds)) if winds else None
                tour_summary = {
                    "total_days": total_days_val,
                    "rain_days": int(rain_days),
                    "headwind_days": int(headwind_days),
                    "tailwind_days": int(tailwind_days),
                    "comfort_days": int(comfort_days),
                    "lucky_days": int(comfort_days),
                    "extreme_days_hot": int(extreme_hot),
                    "extreme_days_cold": int(extreme_cold),
                    "median_temperature": med_t,
                    "max_temperature": max_t,
                    "min_temperature": min_t,
                    "total_precipitation": total_prec,
                    "mean_wind_speed": mean_wind,
                    "day_summaries": day_summaries,
                }
                if rest_indexes:
                    tour_summary["rest_day_summaries"] = rest_day_summaries
                try:
                    save_session_state({"tour_summary": tour_summary, "tour_day_summaries": day_summaries}, session_id=str(session_id) if session_id else None)
                    session_state = load_session_state(session_id=str(session_id) if session_id else None)
                except Exception:
                    pass
                yield f"event: tour_summary\ndata: {_json.dumps(tour_summary)}\n\n"
            except Exception as e:
                log.warning('[SSE] summary aggregation (reused) failed: %s', e)
        else:
            # Per-point mode
            # Prepare per-day aggregation containers
            day_aggr: Dict[int, Dict[str, Any]] = {}

            def _append_day_aggr(stats_obj: Dict[str, Any], day_idx_value: Any, assigned_date_value: Any) -> None:
                try:
                    if not (segment_length and start_date is not None and assigned_date_value is not None):
                        return
                    dkey = int(day_idx_value)
                except Exception:
                    return
                ag = day_aggr.get(dkey)
                if ag is None:
                    ag = {"temps": [], "winds": [], "precs": [], "effs": [], "weather_sources": []}
                    day_aggr[dkey] = ag
                try:
                    t_day = stats_obj.get('temp_day_median')
                    t_use = t_day if (t_day is not None) else stats_obj.get('temperature_c', 0.0)
                    ag["temps"].append(float(t_use))
                    ag["winds"].append(float(stats_obj.get('wind_speed_ms', 0.0)))
                    if i not in repeated_points:
                        ag["precs"].append(float(stats_obj.get('precipitation_mm', 0.0)))
                    ag["weather_sources"].append(str(stats_obj.get('_weather_source') or _effective_tour_weather_mode(tour_weather_mode, assigned_date_value)))
                    import math as _m
                    seg_head = float(day_headings.get(dkey, 0.0))
                    wdir_to = (float(stats_obj.get('wind_dir_deg', 0.0)) + 180.0) % 360.0
                    eff = _m.cos(_m.radians(wdir_to - seg_head))
                    ag["effs"].append(float(eff))
                except Exception:
                    pass

            for i, (lat, lon) in enumerate(sampled_points):
                # Cancel check to prevent parallel streams
                if not _is_stream_token_current(str(session_id) if session_id else None, local_token, is_dry_run):
                    log.info('[SSE] stream cancelled during station loop')
                    return
                try:
                    qlat = _quantize(lat, grid_deg)
                    qlon = _quantize(lon, grid_deg)
                    # Assign per-glyph date if tour planning provided
                    assigned_date = None
                    if segment_length and start_date is not None:
                        # Prefer mapping via precomputed route segments for robust boundary assignment
                        day_idx = _nearest_segment_day(lat, lon)
                        # Use monotonic glyph distance (NOT profile distances)
                        d_km = _glyph_dist_km(i)

                        # Distance-based day (monotonic fallback). If segment-based assignment
                        # looks implausible, prefer the distance-based one.
                        day_idx_by_dist = None
                        try:
                            import bisect as _bisect
                            marks = stage_marks
                            day_idx_by_dist = int(max(0, min(int(tour_days) - 1, _bisect.bisect_left(marks, d_km))))
                        except Exception:
                            try:
                                day_idx_by_dist = int(max(0, min(int(tour_days) - 1, int(d_km // float(segment_length)))))
                            except Exception:
                                day_idx_by_dist = None

                        if day_idx is None:
                            day_idx = day_idx_by_dist
                        else:
                            try:
                                if (day_idx_by_dist is not None) and (abs(int(day_idx) - int(day_idx_by_dist)) > 1):
                                    day_idx = int(day_idx_by_dist)
                            except Exception:
                                pass

                        try:
                            day_idx = int(max(0, min(int(tour_days) - 1, int(day_idx))))
                        except Exception:
                            day_idx = 0
                        if i >= first_rest_point:
                            day_idx = int(tour_days) + (i - first_rest_point)
                        assigned_date = _tour_date(day_idx)
                        log.info('[SSE][PLAN] Glyph #%d: dist=%.1f km → day %d date %s', i, d_km, day_idx, assigned_date.isoformat())
                    mm = month
                    dd = day
                    if assigned_date is not None:
                        mm = assigned_date.month
                        dd = assigned_date.day
                    point_weather_mode = _effective_tour_weather_mode(tour_weather_mode, assigned_date)
                    hybrid_hist_spec = _hybrid_current_year_historical_spec(tour_weather_mode, assigned_date)
                    point_years_window = int(hybrid_hist_spec.get('years_window')) if hybrid_hist_spec else int(years_window)
                    point_years_start_req = int(hybrid_hist_spec.get('start_year')) if hybrid_hist_spec else years_start_req
                    point_years_end_req = int(hybrid_hist_spec.get('end_year')) if hybrid_hist_spec else years_end_req
                    point_span_tag = str(hybrid_hist_spec.get('span_tag')) if hybrid_hist_spec else _span_tag()
                    point_include_current_year = bool(hybrid_hist_spec.get('include_current_year')) if hybrid_hist_spec else False
                    point_weather_source = str(hybrid_hist_spec.get('weather_source')) if hybrid_hist_spec else point_weather_mode

                    def _point_span_exact_match(st: Any) -> bool:
                        try:
                            if point_years_start_req is None or point_years_end_req is None:
                                return True
                            if not isinstance(st, dict):
                                return False
                            ys = st.get('_years_start')
                            ye = st.get('_years_end')
                            if ys is None or ye is None:
                                return False
                            return int(ys) == int(point_years_start_req) and int(ye) == int(point_years_end_req)
                        except Exception:
                            return False

                    # Disk cache by quantized lat/lon + month/day + fetch_mode
                    stats_name = None
                    stats_path = None
                    if point_weather_mode != 'forecast':
                        stats_name = f"stats_lat{qlat:.2f}_lon{qlon:.2f}_m{mm:02d}_d{dd:02d}_{fetch_mode}_{point_span_tag}.json"
                        stats_path = STATS_CACHE_DIR / stats_name
                    if stats_path and stats_path.exists():
                        try:
                            stats = __import__('json').load(open(stats_path, 'r', encoding='utf-8'))
                            matching = int(stats.get('_match_days', 0) or 0)
                            if not _stats_has_rain_percentiles(stats):
                                raise RuntimeError('stale cache (missing rain percentiles)')
                            if not _stats_has_temperature_summary_fields(stats):
                                raise RuntimeError('stale cache (missing temp summary fields)')
                            if not _point_span_exact_match(stats):
                                raise RuntimeError('stale cache (years span mismatch)')
                            stats = _ensure_temperature_summary_fields(stats)
                            try:
                                provenance_counts['disk_cache'] += 1
                                _record_stats_years(stats)
                                _record_provider(stats.get('_provider'))
                            except Exception:
                                pass
                            svg = generate_glyph_v2(stats, debug=False)
                            feature = {
                                "type": "Feature",
                                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                                "properties": {
                                    **stats,
                                    "svg": svg,
                                    "station_id": f"point_{i}",
                                    "station_name": f"Route Point {i}",
                                    "station_lat": lat,
                                    "station_lon": lon,
                                    "min_distance_to_route_km": 0.0,
                                    "usage_count": 1,
                                    "_match_days": matching,
                                    "_source_mode": "tour_planning_offline",
                                    "_grid_deg": grid_deg,
                                    "distance_from_start_km": _glyph_dist_km(i)
                                }
                            }
                            try:
                                feature['properties']['weather_source'] = str(stats.get('_weather_source') or point_weather_source)
                            except Exception:
                                pass
                            if segment_length and start_date is not None and assigned_date is not None:
                                feature['properties']['tour_day_index'] = day_idx
                                feature['properties']['tour_total_days'] = tour_days
                                feature['properties']['date'] = assigned_date.isoformat()
                            _append_day_aggr(stats, day_idx, assigned_date)
                            completed += 1
                            msg = json.dumps({"feature": feature, "completed": completed, "total": total})
                            yield f"event: station\ndata: {msg}\n\n"
                            if completed % 5 == 0 or completed == total:
                                log.info('[SSE] station emitted %d/%d (cache)', completed, total)
                            continue
                        except Exception:
                            pass

                    # Offline-first per point/day: if tile stats exist, skip any network requests.
                    must_accept_offline_anyway = False
                    offline_stats = None
                    offline_fallback_stats = None
                    if point_weather_mode != 'forecast':
                        must_accept_offline_anyway = bool((not force_online) and (offline_only or (_offline_strict_enabled() and _get_offline_store() is not None)))
                        offline_stats_raw = None if force_online else _get_offline_stats(
                            lat,
                            lon,
                            mm,
                            dd,
                            start_year=point_years_start_req,
                            end_year=point_years_end_req,
                            years_selected=years_selected_req,
                            allow_span_mismatch=must_accept_offline_anyway,
                        )
                        offline_stats = offline_stats_raw if (offline_stats_raw is not None and (_point_span_exact_match(offline_stats_raw) or must_accept_offline_anyway)) else None
                    try:
                        want_multi_year = (point_years_start_req is not None and point_years_end_req is not None and int(point_years_end_req) - int(point_years_start_req) + 1 >= 2)
                    except Exception:
                        want_multi_year = False

                    if offline_stats is not None:
                        stats = dict(offline_stats)
                        stats = _ensure_temperature_summary_fields(stats)
                        matching = int(stats.get('_match_days', 0) or 0)
                        offline_span = _years_span_from_stats(stats)
                        if (not want_multi_year) or offline_span >= 2:
                            try:
                                provenance_counts['offline_tile'] += 1
                                _record_stats_years(stats)
                                _record_provider(stats.get('_provider'))
                            except Exception:
                                pass
                            try:
                                if not stats_path:
                                    raise RuntimeError('skip cache write')
                                s = {**stats, '_match_days': matching}
                                import json as _json
                                _json.dump(s, open(stats_path, 'w', encoding='utf-8'), default=_json_default)
                                log.info('[CACHE][SSE] offline -> saved %s', stats_name)
                            except Exception:
                                pass
                            svg = generate_glyph_v2(stats, debug=False)
                            feature = {
                                "type": "Feature",
                                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                                "properties": {
                                    **stats,
                                    "svg": svg,
                                    "station_id": f"point_{i}",
                                    "station_name": f"Route Point {i}",
                                    "station_lat": lat,
                                    "station_lon": lon,
                                    "min_distance_to_route_km": 0.0,
                                    "usage_count": 1,
                                    "_match_days": matching,
                                    "_source_mode": "tour_planning_offline",
                                    "_grid_deg": grid_deg,
                                    "distance_from_start_km": _glyph_dist_km(i)
                                }
                            }
                            try:
                                feature['properties']['weather_source'] = str(stats.get('_weather_source') or point_weather_source)
                            except Exception:
                                pass
                            if segment_length and start_date is not None and assigned_date is not None:
                                feature['properties']['tour_day_index'] = day_idx
                                feature['properties']['tour_total_days'] = tour_days
                                feature['properties']['date'] = assigned_date.isoformat()
                            _append_day_aggr(stats, day_idx, assigned_date)
                            completed += 1
                            msg = json.dumps({"feature": feature, "completed": completed, "total": total})
                            yield f"event: station\ndata: {msg}\n\n"
                            if completed % 5 == 0 or completed == total:
                                log.info('[SSE] station emitted %d/%d (offline)', completed, total)
                            continue
                        # Multi-year requested but offline is single-year: keep offline as fallback and continue to online/cached fetch.
                        offline_fallback_stats = stats

                    if (not force_online) and _offline_strict_enabled() and _get_offline_store() is not None:
                        # Strict mode: do not use online fallback or dummy glyphs.
                        if offline_fallback_stats is not None:
                            stats = dict(offline_fallback_stats)
                            matching = int(stats.get('_match_days', 0) or 0)
                            try:
                                provenance_counts['offline_tile'] += 1
                                _record_stats_years(stats)
                                _record_provider(stats.get('_provider'))
                            except Exception:
                                pass
                            svg = generate_glyph_v2(stats, debug=False)
                            feature = {
                                "type": "Feature",
                                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                                "properties": {
                                    **stats,
                                    "svg": svg,
                                    "station_id": f"point_{i}",
                                    "station_name": f"Route Point {i}",
                                    "station_lat": lat,
                                    "station_lon": lon,
                                    "min_distance_to_route_km": 0.0,
                                    "usage_count": 1,
                                    "_match_days": matching,
                                    "_source_mode": "tour_planning_offline",
                                    "_grid_deg": grid_deg,
                                    "distance_from_start_km": _glyph_dist_km(i)
                                }
                            }
                            if segment_length and start_date is not None and assigned_date is not None:
                                feature['properties']['tour_day_index'] = day_idx
                                feature['properties']['tour_total_days'] = tour_days
                                feature['properties']['date'] = assigned_date.isoformat()
                            _append_day_aggr(stats, day_idx, assigned_date)
                            completed += 1
                            msg = json.dumps({"feature": feature, "completed": completed, "total": total})
                            yield f"event: station\ndata: {msg}\n\n"
                            continue
                        completed += 1
                        yield f"event: station\ndata: {{\"error\": \"Offline strict mode: no offline data for this point/day\", \"completed\": {completed}, \"total\": {total}}}\n\n"
                        continue

                    if offline_only:
                        # Request-level offline mode: never perform online fetches.
                        if offline_fallback_stats is not None:
                            stats = dict(offline_fallback_stats)
                            matching = int(stats.get('_match_days', 0) or 0)
                            try:
                                provenance_counts['offline_tile'] += 1
                                _record_stats_years(stats)
                                _record_provider(stats.get('_provider'))
                            except Exception:
                                pass
                            src_mode = 'tour_planning_offline'
                        else:
                            msg = _emit_skipped_route_point(i, lat, lon, 'No offline weather data available for this route point across the selected or fallback years', assigned_date, day_idx)
                            yield f"event: station\ndata: {msg}\n\n"
                            continue
                        svg = generate_glyph_v2(stats, debug=False)
                        feature = {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [lon, lat]},
                            "properties": {
                                **stats,
                                "svg": svg,
                                "station_id": f"point_{i}",
                                "station_name": f"Route Point {i}",
                                "station_lat": lat,
                                "station_lon": lon,
                                "min_distance_to_route_km": 0.0,
                                "usage_count": 1,
                                "_match_days": matching,
                                "_source_mode": src_mode,
                                "_grid_deg": grid_deg,
                                "distance_from_start_km": _glyph_dist_km(i)
                            }
                        }
                        try:
                            feature['properties']['weather_source'] = str(stats.get('_weather_source') or point_weather_source)
                        except Exception:
                            pass
                        if segment_length and start_date is not None and assigned_date is not None:
                            feature['properties']['tour_day_index'] = day_idx
                            feature['properties']['tour_total_days'] = tour_days
                            feature['properties']['date'] = assigned_date.isoformat()
                        _append_day_aggr(stats, day_idx, assigned_date)
                        completed += 1
                        msg = json.dumps({"feature": feature, "completed": completed, "total": total})
                        yield f"event: station\ndata: {msg}\n\n"
                        continue

                    # Tour optimization: when start_date+tour_days is known, fetch ONE contiguous
                    # daily window per year for the whole tour, then reuse it for all points.
                    use_tour_window = bool(segment_length and start_date is not None and tour_days is not None)
                    use_tour_window_for_point = bool(use_tour_window and not hybrid_hist_spec)
                    if use_tour_window_for_point:
                        span_days = int(tour_days) + len(rest_indexes)
                        window_key = f"{qlat:.4f},{qlon:.4f}:{fetch_mode}:window:{start_date.isoformat()}:{span_days}:{point_span_tag}"
                        if window_key in df_cache:
                            df = df_cache[window_key]
                        else:
                            if point_weather_mode == 'forecast':
                                df = fetch_forecast_weather_window(
                                    qlat,
                                    qlon,
                                    start_date,
                                    span_days,
                                )
                            else:
                                df = fetch_daily_weather_window(
                                    qlat,
                                    qlon,
                                    start_date.month,
                                    start_date.day,
                                    span_days,
                                    years_window=point_years_window,
                                    start_year=point_years_start_req,
                                    end_year=point_years_end_req,
                                    include_current_year=point_include_current_year,
                                )
                            df_cache[window_key] = df
                        min_rows = 1 if point_weather_mode == 'forecast' else max(1, int(span_days))
                    else:
                        # Fetch daily data using assigned mm/dd and cache per date
                        key = f"{qlat:.4f},{qlon:.4f}:{fetch_mode}:{mm:02d}-{dd:02d}:{point_span_tag}"
                        if key in df_cache:
                            df = df_cache[key]
                        else:
                            if fetch_mode == 'single_day':
                                df = fetch_daily_weather_same_day(
                                    qlat,
                                    qlon,
                                    mm,
                                    dd,
                                    years_window=point_years_window,
                                    start_year=point_years_start_req,
                                    end_year=point_years_end_req,
                                    include_current_year=point_include_current_year,
                                )
                            else:
                                df = fetch_daily_weather(
                                    qlat,
                                    qlon,
                                    mm,
                                    dd,
                                    years_window=point_years_window,
                                    start_year=point_years_start_req,
                                    end_year=point_years_end_req,
                                    include_current_year=point_include_current_year,
                                )
                            df_cache[key] = df
                        min_rows = (1 if fetch_mode == 'single_day' else 30)

                    if df is None or len(df) < int(min_rows):
                        if offline_fallback_stats is not None:
                            stats = dict(offline_fallback_stats)
                            matching = int(stats.get('_match_days', 0) or 0)
                            try:
                                provenance_counts['offline_tile'] += 1
                                _record_stats_years(stats)
                                _record_provider(stats.get('_provider'))
                            except Exception:
                                pass
                            try:
                                if not stats_path:
                                    raise RuntimeError('skip cache write')
                                s = {**stats, '_match_days': matching}
                                import json as _json
                                _json.dump(s, open(stats_path, 'w', encoding='utf-8'), default=_json_default)
                                log.info('[CACHE][SSE] offline-fallback -> saved %s', stats_name)
                            except Exception:
                                pass
                            svg = generate_glyph_v2(stats, debug=False)
                            feature = {
                                "type": "Feature",
                                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                                "properties": {
                                    **stats,
                                    "svg": svg,
                                    "station_id": f"point_{i}",
                                    "station_name": f"Route Point {i}",
                                    "station_lat": lat,
                                    "station_lon": lon,
                                    "min_distance_to_route_km": 0.0,
                                    "usage_count": 1,
                                    "_match_days": matching,
                                    "_source_mode": "tour_planning_offline",
                                    "_grid_deg": grid_deg,
                                    "distance_from_start_km": _glyph_dist_km(i)
                                }
                            }
                            try:
                                feature['properties']['weather_source'] = str(stats.get('_weather_source') or point_weather_source)
                            except Exception:
                                pass
                            if segment_length and start_date is not None and assigned_date is not None:
                                feature['properties']['tour_day_index'] = day_idx
                                feature['properties']['tour_total_days'] = tour_days
                                feature['properties']['date'] = assigned_date.isoformat()
                            _append_day_aggr(stats, day_idx, assigned_date)
                            completed += 1
                            msg = json.dumps({"feature": feature, "completed": completed, "total": total})
                            yield f"event: station\ndata: {msg}\n\n"
                            if completed % 5 == 0 or completed == total:
                                log.info('[SSE] station emitted %d/%d (offline fallback)', completed, total)
                            continue
                        msg = _emit_skipped_route_point(i, lat, lon, 'No valid weather data available for this route point', assigned_date, day_idx)
                        yield f"event: station\ndata: {msg}\n\n"
                        continue
                    if point_weather_mode == 'forecast' and assigned_date is not None:
                        try:
                            date_series = pd.to_datetime(df['date']).dt.date
                            df = df.loc[date_series == assigned_date]
                        except Exception:
                            df = pd.DataFrame([])
                        if df is None or len(df) < 1:
                            msg = _emit_skipped_route_point(i, lat, lon, 'No forecast data available for this route point within the 14-day horizon', assigned_date, day_idx)
                            yield f"event: station\ndata: {msg}\n\n"
                            continue
                    # Compute stats for this mm/dd
                    stats, matching = compute_weather_statistics(df, mm, dd)
                    stats = _ensure_temperature_summary_fields(stats)
                    # Attach provenance and count usage.
                    try:
                        provenance_counts['api'] += 1
                        span = _df_year_span(df)
                        prov = _df_provider(df)
                        if span is not None:
                            stats['_years_start'] = int(span[0])
                            stats['_years_end'] = int(span[1])
                            _record_years(span[0], span[1])
                        if prov:
                            stats['_provider'] = str(prov)
                            _record_provider(prov)
                    except Exception:
                        pass
                    # Daytime variability (hourly across years / forecast window) — cache by quantized lat/lon and date
                    if point_weather_mode == 'forecast':
                        stats['_temp_source'] = 'daily_forecast'
                        if temp_mode == 'active' and assigned_date is not None and use_tour_window:
                            try:
                                hourly_window_key = f"{qlat:.4f},{qlon:.4f}:forecast:hourly_window:{start_date.isoformat()}:{span_days}:{active_hour_start}-{active_hour_end}"
                                dfh = df_cache.get(hourly_window_key)
                                if dfh is None:
                                    dfh = fetch_hourly_forecast_weather_window(
                                        qlat,
                                        qlon,
                                        start_date,
                                        span_days,
                                    )
                                    df_cache[hourly_window_key] = dfh
                                if dfh is not None and len(dfh) >= 2:
                                    date_series_h = pd.to_datetime(dfh['time']).dt.date
                                    dfh = dfh.loc[date_series_h == assigned_date]
                                if dfh is not None and len(dfh) >= 2:
                                    dt_stats, _dt_points = compute_daytime_temperature_statistics(
                                        dfh,
                                        mm,
                                        dd,
                                        start_hour=active_hour_start,
                                        end_hour=active_hour_end,
                                    )
                                    for k in (
                                        'temperature_c',
                                        'temp_hist_median', 'temp_hist_min', 'temp_hist_max',
                                        'temp_hist_p25', 'temp_hist_p75',
                                        'temp_day_typical_min', 'temp_day_typical_max',
                                        'temp_day_p25', 'temp_day_p75', 'temp_day_median'
                                    ):
                                        if k in dt_stats:
                                            stats[k] = dt_stats[k]
                                    stats['_temp_source'] = 'forecast_hourly_active'
                            except Exception as e:
                                log.warning('[SSE] Forecast active-hour temp unavailable (per-point %s,%s %s %02d-%02d %02d-%02d): %s', qlat, qlon, assigned_date, mm, dd, active_hour_start, active_hour_end, e)
                    else:
                        try:
                            dt_key = f"{qlat:.4f},{qlon:.4f}:{mm:02d}-{dd:02d}:hourly:{point_span_tag}"
                            dfh = df_cache.get(dt_key)
                            if dfh is None:
                                dfh = fetch_hourly_weather_same_day(
                                    qlat,
                                    qlon,
                                    mm,
                                    dd,
                                    years_window=point_years_window,
                                    start_year=point_years_start_req,
                                    end_year=point_years_end_req,
                                    include_current_year=point_include_current_year,
                                )
                                df_cache[dt_key] = dfh
                            if dfh is not None and len(dfh) >= 4:
                                dt_stats, _dt_points = compute_daytime_temperature_statistics(
                                    dfh,
                                    mm,
                                    dd,
                                    start_hour=active_hour_start,
                                    end_hour=active_hour_end,
                                )
                                for k in (
                                    'temp_hist_median', 'temp_hist_min', 'temp_hist_max',
                                    'temp_day_typical_min', 'temp_day_typical_max',
                                    'temp_day_p25', 'temp_day_p75', 'temp_day_median'
                                ):
                                    if k in dt_stats:
                                        stats[k] = dt_stats[k]
                                if 'temp_hist_p25' in dt_stats and 'temp_hist_p75' in dt_stats:
                                    stats['temp_hist_p25'] = dt_stats['temp_hist_p25']
                                    stats['temp_hist_p75'] = dt_stats['temp_hist_p75']
                                stats['_temp_source'] = 'daily+hourly'
                        except Exception as e:
                            log.warning('[SSE] Daytime temp unavailable (per-point %s,%s m%d d%d): %s', qlat, qlon, mm, dd, e)
                    try:
                        stats['_weather_source'] = point_weather_source
                    except Exception:
                        pass
                    # Save computed stats to disk cache AFTER daytime adjustments.
                    if stats_path and stats_name:
                        try:
                            s = {**stats, '_match_days': matching}
                            import json as _json
                            _json.dump(s, open(stats_path, 'w', encoding='utf-8'), default=_json_default)
                            log.info('[CACHE][SSE] miss -> saved %s', stats_name)
                        except Exception:
                            pass
                    # Optional: Skip per-point hourly to reduce request load
                    # (Representative hourly is computed in tour_planning mode)
                    svg = generate_glyph_v2(stats, debug=False)
                    feature = {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [lon, lat]},
                        "properties": {
                            **stats,
                            "svg": svg,
                            "station_id": f"point_{i}",
                            "station_name": f"Route Point {i}",
                            "station_lat": lat,
                            "station_lon": lon,
                            "min_distance_to_route_km": 0.0,
                            "usage_count": 1,
                            "_match_days": matching,
                            "_source_mode": f"per_point_{fetch_mode}_window" if use_tour_window else f"per_point_{fetch_mode}",
                            "_grid_deg": grid_deg,
                            "distance_from_start_km": _glyph_dist_km(i)
                        }
                    }
                    try:
                        feature['properties']['weather_source'] = str(stats.get('_weather_source') or point_weather_source)
                    except Exception:
                        pass
                    if segment_length and start_date is not None and assigned_date is not None:
                        feature['properties']['tour_day_index'] = day_idx
                        feature['properties']['tour_total_days'] = tour_days
                        feature['properties']['date'] = assigned_date.isoformat()
                    # Aggregate per-day stats
                    _append_day_aggr(stats, day_idx, assigned_date)
                    completed += 1
                    msg = json.dumps({"feature": feature, "completed": completed, "total": total})
                    yield f"event: station\ndata: {msg}\n\n"
                    if completed % 5 == 0 or completed == total:
                        log.info('[SSE] station emitted %d/%d', completed, total)
                except Exception:
                    completed += 1
                    yield f"event: station\ndata: {{\"error\": \"weather/stats error\", \"completed\": {completed}, \"total\": {total}}}\n\n"
            # After station loop: compute tour summary from day_aggr
            try:
                import numpy as _np, json as _json
                total_days_val = int(tour_days) if tour_days else (len(day_aggr) if day_aggr else 0)
                # Comfort thresholds
                T_COLD = float(temp_cold_param) if temp_cold_param is not None else 15.0
                T_HOT = float(temp_hot_param) if temp_hot_param is not None else 25.0
                R_MAX = float(rain_high_param) if rain_high_param is not None else 1.0
                W_HEAD = float(wind_head_comfort_param) if wind_head_comfort_param is not None else 4.0
                W_TAIL = float(wind_tail_comfort_param) if wind_tail_comfort_param is not None else 10.0
                rain_days = 0; headwind_days = 0; tailwind_days = 0; comfort_days = 0; extreme_hot = 0; extreme_cold = 0
                day_meds = []
                winds_means = []
                prec_sums = []
                day_summaries = []
                rest_day_summaries = []
                for dkey, ag in sorted(day_aggr.items()):
                    if rest_indexes and dkey >= int(tour_days):
                        # One place, not a ride stage: reported but not counted below.
                        rest_day_summaries.append({
                            "calendar_index": int(rest_indexes[dkey - int(tour_days)]),
                            "date": _tour_date(dkey).isoformat(),
                            "temp_median": float(ag["temps"][0]),
                            "wind_mean": float(ag["winds"][0]),
                            "precip_sum": float(ag["precs"][0]),
                            "weather_source": str(ag["weather_sources"][0]),
                        })
                        continue
                    t_med = float(_np.nanmedian(ag["temps"])) if ag["temps"] else float('nan')
                    w_mean = float(_np.nanmean(ag["winds"])) if ag["winds"] else float('nan')
                    p_mean = float(_np.nanmean(ag["precs"])) if ag["precs"] else float('nan')
                    # Daily rain is the mean over the day's route points (see
                    # docs/WEATHER_VALUE_REFERENCE.md); the payload key keeps its name.
                    p_sum = float(p_mean) if _np.isfinite(p_mean) else 0.0
                    e_mean = float(_np.nanmean(ag["effs"])) if ag["effs"] else float('nan')
                    day_meds.append(t_med)
                    winds_means.append(w_mean)
                    prec_sums.append(p_sum)
                    if p_sum >= 1.0: rain_days += 1
                    if _np.isfinite(e_mean):
                        if e_mean > 0.33: tailwind_days += 1
                        elif e_mean < -0.33: headwind_days += 1
                    # Comfort: temp within [T_COLD..T_HOT], rain below R_MAX, wind varies by effective wind
                    is_lucky_day = False
                    if (_np.isfinite(t_med) and T_COLD <= t_med <= T_HOT) and (p_sum < R_MAX):
                        # eff < -0.33 → headwind, eff > 0.33 → tailwind, else crosswind → treat as headwind
                        if _np.isfinite(e_mean):
                            if e_mean < -0.33:
                                if _np.isfinite(w_mean) and w_mean < W_HEAD:
                                    comfort_days += 1
                                    is_lucky_day = True
                            elif e_mean > 0.33:
                                if _np.isfinite(w_mean) and w_mean < W_TAIL:
                                    comfort_days += 1
                                    is_lucky_day = True
                            else:
                                if _np.isfinite(w_mean) and w_mean < W_HEAD:
                                    comfort_days += 1
                                    is_lucky_day = True
                        else:
                            if _np.isfinite(w_mean) and w_mean < W_HEAD:
                                comfort_days += 1
                                is_lucky_day = True
                    if _np.isfinite(t_med) and t_med >= 30.0: extreme_hot += 1
                    if _np.isfinite(t_med) and t_med <= 5.0: extreme_cold += 1
                    source_counts: Dict[str, int] = {}
                    for src in ag.get("weather_sources", []):
                        source_counts[str(src)] = int(source_counts.get(str(src), 0) or 0) + 1
                    day_weather_source = 'climatology'
                    if source_counts:
                        day_weather_source = sorted(source_counts.items(), key=lambda item: (-int(item[1]), item[0]))[0][0]
                    day_summaries.append({
                        "day_index": int(dkey),
                        "date": (_tour_date(dkey).isoformat() if start_date is not None else None),
                        "temp_median": (float(t_med) if _np.isfinite(t_med) else None),
                        "wind_mean": (float(w_mean) if _np.isfinite(w_mean) else None),
                        "precip_sum": float(p_sum),
                        "precip_mean": (float(p_mean) if _np.isfinite(p_mean) else None),
                        "eff_mean": (float(e_mean) if _np.isfinite(e_mean) else None),
                        "lucky": bool(is_lucky_day),
                        "weather_source": str(day_weather_source),
                    })
                med_t = float(_np.nanmedian(day_meds)) if day_meds else None
                max_t = float(_np.nanmax(day_meds)) if day_meds else None
                min_t = float(_np.nanmin(day_meds)) if day_meds else None
                total_prec = float(_np.nansum(prec_sums)) if prec_sums else 0.0
                mean_wind = float(_np.nanmean(winds_means)) if winds_means else None
                tour_summary = {
                    "weather_mode": tour_weather_mode,
                    "total_days": total_days_val,
                    "rain_days": int(rain_days),
                    "headwind_days": int(headwind_days),
                    "tailwind_days": int(tailwind_days),
                    "comfort_days": int(comfort_days),
                    "lucky_days": int(comfort_days),
                    "extreme_days_hot": int(extreme_hot),
                    "extreme_days_cold": int(extreme_cold),
                    "median_temperature": med_t,
                    "max_temperature": max_t,
                    "min_temperature": min_t,
                    "total_precipitation": total_prec,
                    "mean_wind_speed": mean_wind,
                    "day_summaries": day_summaries,
                }
                if rest_indexes:
                    tour_summary["rest_day_summaries"] = rest_day_summaries
                try:
                    save_session_state({"tour_summary": tour_summary, "tour_day_summaries": day_summaries}, session_id=str(session_id) if session_id else None)
                    session_state = load_session_state(session_id=str(session_id) if session_id else None)
                except Exception:
                    pass
                yield f"event: tour_summary\ndata: {_json.dumps(tour_summary)}\n\n"
            except Exception as e:
                log.warning('[SSE] summary aggregation failed: %s', e)
        # Emit done with optional summary echo
        try:
            import json as _json
            done_payload = {"stations_count": completed}
            try:
                done_payload["tour_summary"] = session_state.get('tour_summary')
                done_payload["tour_day_summaries"] = session_state.get('tour_day_summaries')
            except Exception:
                pass
            try:
                coverage = _year_coverage_provenance()
                done_payload['provenance'] = {
                    'counts': dict(provenance_counts),
                    'providers': sorted(list(provenance_providers)),
                    'years_used_start': years_used_min,
                    'years_used_end': years_used_max,
                    'requested_years': coverage.get('requested_years'),
                    'used_years': coverage.get('used_years'),
                    'missing_requested_years': coverage.get('missing_requested_years'),
                    'used_unrequested_years': coverage.get('used_unrequested_years'),
                    'skipped_points': coverage.get('skipped_points'),
                    'fallback_active': coverage.get('fallback_active'),
                    'summary_text': coverage.get('summary_text'),
                }
                done_payload['station_source_text'] = _station_source_text()
            except Exception:
                pass
            yield f"event: done\ndata: {_json.dumps(done_payload)}\n\n"
        except Exception:
            yield f"event: done\ndata: {{\"stations_count\": {completed}}}\n\n"
        log.info('[SSE] done, stations=%d', completed)

    headers = {
        'Cache-Control': 'no-cache',
        'Content-Type': 'text/event-stream',
        'Connection': 'keep-alive'
    }
    return Response(event_stream(), headers=headers, mimetype='text/event-stream')


@app.route('/table')
def table_view():
    # Query params
    date = request.args.get('date')
    idx_param = request.args.get('index', '1')  # 1-based index per user wording
    step_km_param = request.args.get('step_km')
    max_points_param = request.args.get('max_points')
    grid_deg_param = request.args.get('grid_deg')
    fetch_mode = request.args.get('mode', 'single_day')

    if not date or len(date) != 5 or '-' not in date:
        return Response('<h3>Error: Provide date as MM-DD</h3>', mimetype='text/html')
    try:
        month, day = map(int, date.split('-'))
    except Exception:
        return Response('<h3>Error: Invalid date format</h3>', mimetype='text/html')
    try:
        idx1 = max(1, int(idx_param))
        idx0 = idx1 - 1
    except Exception:
        idx0 = 0

    def _quantize(v: float, g: float) -> float:
        return round(v / g) * g

    # Sample route with same parameters used in the map
    try:
        gpx_path = GPX_FILE
        step_km = float(step_km_param) if step_km_param else 60.0
        sampled_points, route_feature = sample_route(str(gpx_path), step_km=step_km)
        if max_points_param:
            try:
                max_points = int(max_points_param)
                if max_points > 0:
                    sampled_points = sampled_points[:max_points]
            except Exception:
                pass
        try:
            grid_deg = float(grid_deg_param) if grid_deg_param else 0.25
            if grid_deg <= 0:
                grid_deg = 0.25
        except Exception:
            grid_deg = 0.25
    except Exception as e:
        return Response(f'<h3>Route error: {e}</h3>', mimetype='text/html')

    if not sampled_points or idx0 >= len(sampled_points):
        return Response('<h3>Error: Waypoint index out of range</h3>', mimetype='text/html')

    lat, lon = sampled_points[idx0]
    qlat = _quantize(lat, grid_deg)
    qlon = _quantize(lon, grid_deg)

    # Offline strict mode: avoid any online requests.
    if _offline_strict_enabled() and _get_offline_store() is not None:
        stats_off = _get_offline_stats(lat, lon, month, day)
        if stats_off is None:
            return Response('<h3>Offline strict mode: no offline data for selected waypoint</h3>', mimetype='text/html'), 503
        stats = dict(stats_off)
        svg = generate_glyph_v2(stats, debug=False)
        html = (
            f"<html><head><title>Waypoint {idx1} Offline Stats</title>"
            f"<style>body{{font-family:system-ui, -apple-system, sans-serif;padding:12px}}.glyph{{width:64px;height:64px;vertical-align:middle;margin-left:10px}}</style>"
            f"</head><body>"
            f"<div><strong>Waypoint:</strong> {idx1} &nbsp; <strong>Lat/Lon:</strong> {lat:.5f}, {lon:.5f} &nbsp; <strong>Date:</strong> {month:02d}-{day:02d}</div>"
            f"<div><strong>Offline Tile:</strong> {stats.get('_tile_id','-')} &nbsp; <strong>Match days:</strong> {int(stats.get('_match_days',0) or 0)}</div>"
            f"<div><strong>Stats:</strong> Temp {float(stats.get('temperature_c',0) or 0):.2f} °C, Rain {float(stats.get('precipitation_mm',0) or 0):.2f} mm, Wind {float(stats.get('wind_speed_ms',0) or 0):.2f} m/s @ {float(stats.get('wind_dir_deg',0) or 0):.0f}° <span class='glyph'>{svg}</span></div>"
            f"<div><em>Detailed daily/hourly tables are not available in offline strict mode.</em></div>"
            f"</body></html>"
        )
        return Response(html, mimetype='text/html')

    # Fetch the daily data for this quantized cell
    if fetch_mode == 'single_day':
        df = fetch_daily_weather_same_day(qlat, qlon, month, day)
    else:
        df = fetch_daily_weather(qlat, qlon, month, day)
    if df is None or len(df) == 0:
        return Response('<h3>Weather unavailable for selected waypoint</h3>', mimetype='text/html')

    # Compute stats and glyph for consistency with the map
    stats, matching = compute_weather_statistics(df, month, day)
    svg = generate_glyph_v2(stats, debug=False)

    # Build HTML table (daily rows)
    def _fmt(x, digits=2):
        try:
            return f"{float(x):.{digits}f}"
        except Exception:
            return '-' 

    rows = []
    try:
        # Normalize columns names from fetchers
        times = df['date'] if 'date' in df.columns else df['time']
        for i in range(len(df)):
            dt = str(pd.to_datetime(times.iloc[i]).date())
            tavg = df['tavg'].iloc[i] if 'tavg' in df.columns else None
            prcp = df['prcp'].iloc[i] if 'prcp' in df.columns else None
            wspd = df['wspd'].iloc[i] if 'wspd' in df.columns else None
            wdir = df['wdir'].iloc[i] if 'wdir' in df.columns else None
            rows.append((dt, tavg, prcp, wspd, wdir))
    except Exception as e:
        rows.append((f'Error building rows: {e}', None, None, None, None))

    # Minimal HTML with inline styling for clarity
    html_rows = ''.join([
        f"<tr><td>{dt}</td><td>{_fmt(tavg)}</td><td>{_fmt(prcp)}</td><td>{_fmt(wspd)}</td><td>{_fmt(wdir,0)}</td></tr>"
        for (dt, tavg, prcp, wspd, wdir) in rows
    ])
    # Fetch hourly data for the same quantized cell and build per-day hourly table
    hourly_section = ''
    try:
        dfh = fetch_hourly_weather_same_day(qlat, qlon, month, day)
        # Prepare mapping from daily tavg by date string
        daily_tavg = {}
        try:
            dtmp = df.copy()
            dtmp['date_str'] = pd.to_datetime(dtmp['date']).dt.date.astype(str)
            for _, r in dtmp.iterrows():
                daily_tavg[str(pd.to_datetime(r['date']).date())] = r.get('tavg')
        except Exception:
            pass
        ts = pd.to_datetime(dfh['time'])
        dfh = pd.DataFrame({
            'date': ts.dt.date.astype(str),
            'hour': ts.dt.hour,
            'temp': pd.to_numeric(dfh['temperature_2m'], errors='coerce')
        })
        # Build wide table: Date | t_avg_24hrs | tavg_daily | h00 ... h23
        hours_cols = [f"h{h:02d}" for h in range(24)]
        rows_hourly = []
        for d, g in dfh.groupby('date'):
            row = {'Date': d}
            # Fill hour temps
            for h in range(24):
                v = g.loc[g['hour'] == h, 'temp']
                row[f"h{h:02d}"] = float(v.iloc[0]) if len(v) > 0 and pd.notna(v.iloc[0]) else None
            # Compute t_avg_24hrs
            valid = g['temp'].dropna()
            row['t_avg_24hrs'] = float(valid.mean()) if len(valid) > 0 else None
            # Daily mean from daily dataset, if available
            row['tavg_daily'] = float(daily_tavg.get(d)) if d in daily_tavg and pd.notna(daily_tavg.get(d)) else None
            rows_hourly.append(row)
        def _fmt_or_blank(x, digits=1):
            return (f"{float(x):.{digits}f}" if x is not None else '')
        # Header
        hdr = ''.join([f"<th>{c}</th>" for c in (['Date','t_avg_24hrs','tavg_daily'] + hours_cols)])
        body_rows = []
        for r in rows_hourly:
            cells = [
                f"<td>{r['Date']}</td>",
                f"<td>{_fmt_or_blank(r.get('t_avg_24hrs'),1)}</td>",
                f"<td>{_fmt_or_blank(r.get('tavg_daily'),1)}</td>"
            ] + [f"<td>{_fmt_or_blank(r.get(h),1)}</td>" for h in hours_cols]
            body_rows.append('<tr>' + ''.join(cells) + '</tr>')
        hourly_table = (
            f"<div class='hdr'><strong>Hourly Data:</strong> {len(rows_hourly)} matching days</div>"
            f"<div class='hrtable'><table><thead><tr>{hdr}</tr></thead><tbody>{''.join(body_rows)}</tbody></table></div>"
        )
        hourly_section = hourly_table
    except Exception as e:
        hourly_section = f"<div class='hdr'><em>Hourly data unavailable: {e}</em></div>"

    html = (
        f"<html><head><title>Waypoint {idx1} Weather Table</title>"
        f"<style>body{{font-family:system-ui, -apple-system, sans-serif;padding:12px}}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:4px 6px}}.hdr{{margin-bottom:8px}}.glyph{{width:64px;height:64px;vertical-align:middle;margin-left:10px}}.hrtable{{overflow-x:auto;max-width:100%}}</style>"
        f"</head><body>"
        f"<div class='hdr'><strong>Waypoint:</strong> {idx1} &nbsp; <strong>Lat/Lon:</strong> {lat:.5f}, {lon:.5f} &nbsp; <strong>Quantized:</strong> {qlat:.5f}, {qlon:.5f} &nbsp; <strong>Date:</strong> {month:02d}-{day:02d} &nbsp; <strong>Mode:</strong> {fetch_mode} &nbsp; <strong>Grid:</strong> {grid_deg:.2f}</div>"
        f"<div class='hdr'><strong>Stats:</strong> Temp {stats.get('temperature_c',0):.2f} °C, Rain {stats.get('precipitation_mm',0):.2f} mm, Wind {stats.get('wind_speed_ms',0):.2f} m/s @ {stats.get('wind_dir_deg',0):.0f}° <span class='glyph'>{svg}</span></div>"
        f"<table><thead><tr><th>Date</th><th>tavg (°C)</th><th>prcp (mm)</th><th>wspd (m/s)</th><th>wdir (°)</th></tr></thead><tbody>{html_rows}</tbody></table>"
        f"{hourly_section}"
        f"</body></html>"
    )
    return Response(html, mimetype='text/html')

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    use_ssl_adhoc = str(os.environ.get('WM_SSL_ADHOC', '')).strip().lower() in ('1', 'true', 'yes', 'on')
    # Attempt restoring session on startup
    restore_gpx_on_start()
    _start_reference_year_warmup()
    _start_period_arrays_warmup()
    if use_ssl_adhoc:
        app.run(host='0.0.0.0', port=port, debug=True, use_reloader=False, ssl_context='adhoc', threaded=True)
    else:
        app.run(host='0.0.0.0', port=port, debug=True, use_reloader=False, threaded=True)

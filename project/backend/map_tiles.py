"""Topographic map images for the TourBook PDF, stitched from OpenTopoMap tiles.

Usage conditions (https://opentopomap.org/about, checked 2026-11): the map may be
embedded and used for printed products; licence CC-BY-SA, attribution "Map data:
© OpenStreetMap contributors, SRTM | Map style: © OpenTopoMap (CC-BY-SA)"; no mass
downloads that strain the volunteer-run servers; there is no resolution above the
256 px web tiles.

So this module:
* fetches only the tiles one map frame of a TourBook needs (at most MAX_TILES), with
  a clear User-Agent and at most PARALLEL requests at a time across the whole server;
* keeps every tile in a local cache for good (a TourBook can be regenerated offline,
  and the same area is never fetched twice);
* never retries aggressively: a failed tile is drawn blank and reported.
Tiles are placed at print scale by the caller (about 0.2 mm per tile pixel), so the
map's own labels stay at their designed size.
"""
from __future__ import annotations

import io
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import requests

TILE_URL = 'https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png'
SUBDOMAINS = 'abc'
USER_AGENT = 'Touracle/1.0 (TourBook print maps; https://github.com/hoersin/touracle)'
ATTRIBUTION = 'Map data: © OpenStreetMap contributors, SRTM | Map style: © OpenTopoMap (CC-BY-SA)'
TILE = 256
MIN_ZOOM, MAX_ZOOM = 2, 15
MAX_TILES = 120            # per map image
PARALLEL = 2               # concurrent tile requests, whole server
TIMEOUT_S = 15
BACKGROUND = (242, 239, 233)

_gate = threading.BoundedSemaphore(PARALLEL)
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_local = threading.local()


def _session() -> requests.Session:
    s = getattr(_local, 'session', None)
    if s is None:
        s = _local.session = requests.Session()
        s.headers['User-Agent'] = USER_AGENT
    return s


def http_get(url: str):
    return _session().get(url, timeout=TIMEOUT_S)


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def tile_range(z: int, x0: float, y0: float, w: int, h: int) -> list[tuple[int, int]]:
    """Tiles (x, y) covering the global pixel window at zoom z."""
    n = 2 ** z
    out = []
    for ty in range(int(math.floor(y0 / TILE)), int(math.floor((y0 + h - 1) / TILE)) + 1):
        if ty < 0 or ty >= n:
            continue
        for tx in range(int(math.floor(x0 / TILE)), int(math.floor((x0 + w - 1) / TILE)) + 1):
            out.append((tx, ty))
    return out


class TileStore:
    def __init__(self, root: Path, get: Callable | None = None):
        self.root = Path(root)
        self.get = get

    def _http(self) -> Callable:
        return self.get or globals()['http_get']

    def path(self, z: int, x: int, y: int) -> Path:
        return self.root / str(z) / str(x) / f'{y}.png'

    def tile(self, z: int, x: int, y: int, get: Callable | None = None) -> bytes | None:
        """One tile: from the cache, else fetched once and kept. None if unavailable."""
        n = 2 ** z
        if not (0 <= y < n):
            return None
        x %= n
        path = self.path(z, x, y)
        if path.exists() and path.stat().st_size > 0:
            return path.read_bytes()
        with _lock(str(path)):
            if path.exists() and path.stat().st_size > 0:
                return path.read_bytes()
            url = TILE_URL.format(s=SUBDOMAINS[(x + y) % len(SUBDOMAINS)], z=z, x=x, y=y)
            with _gate:
                r = (get or self._http())(url)
            if getattr(r, 'status_code', 200) != 200:
                return None
            data = r.content
            if data[:8] != b'\x89PNG\r\n\x1a\n':
                return None
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f'{path.name}.{threading.get_ident()}.part')
            tmp.write_bytes(data)
            tmp.replace(path)
            return data

    def image(self, z: int, x0: float, y0: float, w: int, h: int, quality: int = 90) -> tuple[bytes, dict]:
        """JPEG of the global pixel window (x0, y0, w, h) at zoom z."""
        from PIL import Image
        z, w, h = int(z), int(w), int(h)
        if not (MIN_ZOOM <= z <= MAX_ZOOM) or not (16 <= w <= 4096) or not (16 <= h <= 4096):
            raise ValueError('map window out of range')
        tiles = tile_range(z, x0, y0, w, h)
        if not tiles or len(tiles) > MAX_TILES:
            raise ValueError(f'{len(tiles)} tiles: outside 1..{MAX_TILES}')
        get = self._http()

        def fetch(t):
            try:
                return t, self.tile(z, t[0], t[1], get)
            except Exception:
                return t, None

        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            results = list(pool.map(fetch, tiles))
        canvas = Image.new('RGB', (w, h), BACKGROUND)
        ox, oy = int(math.floor(x0)), int(math.floor(y0))
        missing = 0
        for (tx, ty), data in results:
            if not data:
                missing += 1
                continue
            with Image.open(io.BytesIO(data)) as im:
                canvas.paste(im.convert('RGB'), (tx * TILE - ox, ty * TILE - oy))
        if missing == len(results):
            raise RuntimeError('no map tiles available')
        buf = io.BytesIO()
        canvas.save(buf, 'JPEG', quality=quality, optimize=True)
        return buf.getvalue(), {'tiles': len(results), 'missing': missing, 'attribution': ATTRIBUTION}

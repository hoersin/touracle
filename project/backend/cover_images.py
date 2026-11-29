"""TourBook cover photographs: search, selection and local cache.

Sources (official APIs only, no scraping):
* Wikimedia Commons (MediaWiki API, no key). CirrusSearch ``nearcoord:`` queries around
  points of the route, each answered together with the file metadata (one request per
  query): curated photos (Quality images, Featured pictures, Valued images) within 25 km,
  any photo within 10 km, and curated photos for the countries. Each file carries its own
  licence in ``extmetadata``; author, licence and source are kept for the credit.
* Openverse (openverse.org API, no key; mostly Flickr): photos found by the names of
  places on the route. Openverse has no camera position, so these rank below photos
  that are known to be near the route.
* Pexels (optional, only with ``PEXELS_API_KEY``).
Unsplash is not used: its API guidelines require hotlinking the image URLs, which
conflicts with rendering the PDF from a local copy.

Licences: CC0, public domain, CC BY and CC BY-SA; as long as Touracle is non-commercial
also CC BY-NC and CC BY-NC-SA (``TOURACLE_COVER_ALLOW_NC=0`` switches that off).
No-derivatives (ND) licences are always refused: the cover crops the photo and lays a
gradient and text over it.

Every request goes through ``http_get`` (tests replace it). Search results and image
files are cached under ``cache/cover_images``; a cached image is never fetched again,
so a TourBook can be regenerated without network access.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from typing import Any, Callable

import requests

USER_AGENT = 'Touracle/1.0 (TourBook cover photo search; https://github.com/hoersin/touracle)'
COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
OPENVERSE_API = 'https://api.openverse.org/v1/images/'
PEXELS_API = 'https://api.pexels.com/v1/search'
TIMEOUT_S = 12
IMAGE_WIDTH = 2400          # rendition stored for the PDF
PREVIEW_WIDTH = 960         # rendition for the export dialog (a standard Wikimedia thumbnail step)
MIN_WIDTH = 1600            # Commons / Pexels
MIN_WIDTH_OPENVERSE = 1024  # Flickr's "large" rendition; ranked lower for its resolution
SEARCH_TTL_S = 30 * 86400
COMMONS_PARALLEL = 4        # concurrent Commons requests (moderate: Wikimedia API etiquette)
SEARCH_VERSION = 2          # part of the cache key: older cached searches are not reused

QUALITY_SEARCH = 'incategory:Quality_images|Featured_pictures_on_Wikimedia_Commons|Valued_images'
ALLOWED_LICENSES = ('cc0', 'pd', 'public domain', 'cc by', 'cc-by', 'cc by-sa', 'cc-by-sa')
LANDSCAPE_WORDS = ('landscape', 'panorama', 'view', 'fjord', 'mountain', 'valley', 'lake', 'river', 'coast',
                   'plateau', 'vidda', 'hill', 'forest', 'sea', 'bay', 'beach', 'glacier', 'waterfall',
                   'scenery', 'nature', 'national park', 'field', 'meadow', 'island', 'shore', 'sunset',
                   'sunrise', 'gorge', 'canyon', 'cliff', 'dune', 'vineyard', 'pass', 'summit', 'peak',
                   # the same in the languages of most routes (Commons titles are often local)
                   'fjell', 'vatn', 'vann', 'dal', 'sø', 'sjö', 'sjø', 'skov', 'strand', 'klint', 'bjerg', 'älv',
                   'berg', 'see', 'tal', 'schlucht', 'küste', 'lac', 'mont', 'col', 'vallée', 'gorges', 'côte',
                   'lago', 'monte', 'valle', 'sierra', 'playa', 'costa', 'puerto', 'cascada', 'cascade')
MONUMENT_WORDS = ('castle', 'cathedral', 'stave church', 'church', 'monastery', 'abbey', 'fortress', 'palace',
                  'lighthouse', 'bridge', 'old town', 'ruin', 'windmill', 'cultural heritage', 'world heritage',
                  'unesco', 'landmark', 'chapel', 'citadel', 'aqueduct', 'harbour', 'harbor', 'village')
# Never a cover, whatever else the photo shows.
NEGATIVE_WORDS = ('map', 'diagram', 'logo', 'coat of arms', 'flag', 'interior', 'portrait', 'document', 'plan',
                  'drawing', 'painting', 'car', 'truck', 'bus', 'hilux', 'train', 'locomotive', 'aircraft',
                  'airplane', 'ship', 'ferry', 'cruise', 'selfie', 'food', 'insect', 'flower', 'bird', 'animal',
                  'goat', 'sheep', 'cow', 'screenshot', 'hotel room', 'concert', 'tent', 'parking',
                  'power plant', 'power station', 'factory', 'industrial', 'industry', 'mine', 'quarry', 'pylon',
                  'warehouse', 'office', 'construction', 'airport', 'motorway', 'highway', 'container',
                  'wind turbine', 'substation', 'refinery', 'kalkgrube', 'kalkgruber')
# Not a cover unless the photo is about a monument (a church on a street is fine).
SOFT_NEGATIVE_WORDS = ('house', 'street', 'station', 'people', 'person', 'sign', 'museum', 'statue', 'grave',
                       'shop', 'restaurant')
# Space and satellite imagery is not a travel photograph.
SPACE_RE = re.compile(r'\b(satellite|from space|space station|iss\d{3}|iss expedition|astronaut|landsat|sentinel[- ]?[12]|'
                      r'copernicus|modis|earth observatory|nasa|orbit|orthophoto|esa\b)', re.I)
AERIAL_RE = re.compile(r'\b(aerial|drone|from the air|bird.?s.?eye|luftbild|flyfoto)', re.I)
CURATED = (('featured picture', 40), ('picture of the year', 40), ('pictures of the year', 40),
           ('quality image', 32), ('valued image', 30))

_local = threading.local()
_file_locks: dict[str, threading.Lock] = {}
_file_locks_guard = threading.Lock()


def _session() -> requests.Session:
    s = getattr(_local, 'session', None)
    if s is None:
        s = _local.session = requests.Session()
        s.headers['User-Agent'] = USER_AGENT
    return s


def http_get(url: str, params: dict | None = None, headers: dict | None = None, stream: bool = False):
    return _session().get(url, params=params, headers=headers or None, timeout=TIMEOUT_S, stream=stream)


def allow_nc() -> bool:
    return os.environ.get('TOURACLE_COVER_ALLOW_NC', '1').strip().lower() not in ('0', 'false', 'no', 'off')


def _strip_html(s: Any) -> str:
    return re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]+>', ' ', str(s or '')))).strip()


def _meta(info: dict, key: str) -> str:
    v = ((info.get('extmetadata') or {}).get(key) or {}).get('value')
    return _strip_html(v)


def _license_ok(short: str, nc: bool | None = None) -> bool:
    """CC0, public domain, CC BY, CC BY-SA; CC BY-NC(-SA) while Touracle is non-commercial.
    No-derivatives licences are always refused (the cover is an adaptation)."""
    s = short.lower().strip()
    tokens = set(re.split(r'[\s\-_/,.()]+', s))
    if not s or tokens & {'nd', 'noderivs', 'noderivatives'}:
        return False
    if tokens & {'nc', 'noncommercial'} and not (allow_nc() if nc is None else nc):
        return False
    return any(s.startswith(a) for a in ALLOWED_LICENSES)


def candidate_id(source: str, url: str) -> str:
    return hashlib.sha1(f'{source}|{url}'.encode()).hexdigest()[:20]


# ----------------------------------------------------------------- Commons ---
def commons_thumb(url: str, width: int) -> str:
    """URL of a Commons thumbnail `width` px wide (standard widths only: 500, 960, 1280,
    1920, 3840 — Wikimedia refuses others)."""
    u = str(url or '').split('?')[0]
    if '/thumb/' in u:
        return re.sub(r'/\d+px-([^/]+)$', rf'/{width}px-\1', u)
    m = re.match(r'(https://upload\.wikimedia\.org/wikipedia/commons)/([0-9a-f]/[0-9a-f]{2})/([^/]+)$', u)
    return f'{m.group(1)}/thumb/{m.group(2)}/{m.group(3)}/{width}px-{m.group(3)}' if m else u


INFO_PARAMS = {
    'prop': 'imageinfo|categories', 'clshow': '!hidden', 'cllimit': 'max',
    'iiprop': 'url|size|mime|extmetadata', 'iiurlwidth': IMAGE_WIDTH,
    'iiextmetadatafilter': 'LicenseShortName|LicenseUrl|Artist|Credit|ImageDescription|ObjectName|Categories|AttributionRequired|GPSLatitude|GPSLongitude',
}


def _commons_search(get: Callable, query: str, limit: int) -> list[dict]:
    """One CirrusSearch query over files, answered with their metadata, in result order."""
    r = get(COMMONS_API, params={'action': 'query', 'format': 'json', 'generator': 'search', 'gsrnamespace': 6,
                                 'gsrlimit': limit, 'gsrsearch': query, **INFO_PARAMS})
    r.raise_for_status()
    pages = list((((r.json() or {}).get('query') or {}).get('pages') or {}).values())
    return sorted(pages, key=lambda p: int(p.get('index') or 0))


def _commons_candidate(page: dict, origin: dict) -> dict | None:
    infos = page.get('imageinfo') or []
    if not infos:
        return None
    info = infos[0]
    if info.get('mime') != 'image/jpeg':
        return None
    w, h = int(info.get('width') or 0), int(info.get('height') or 0)
    if w < MIN_WIDTH or h <= 0:
        return None
    aspect = w / h
    if aspect < 1.25 or aspect > 3.2:
        return None
    lic = _meta(info, 'LicenseShortName')
    if not _license_ok(lic):
        return None
    title = str(page.get('title') or '')
    cats = ' '.join(str(c.get('title', '')) for c in page.get('categories') or []) + ' ' + _meta(info, 'Categories')
    text = ' '.join([title, _meta(info, 'ImageDescription'), _meta(info, 'ObjectName'), cats]).lower()
    url = str(info.get('thumburl') or info.get('url') or '').split('?')[0]
    try:
        lat, lon = float(_meta(info, 'GPSLatitude')), float(_meta(info, 'GPSLongitude'))
    except ValueError:
        lat = lon = None
    return {
        'lat': lat, 'lon': lon,
        'id': candidate_id('commons', info.get('url') or url),
        'source': 'Wikimedia Commons',
        'title': re.sub(r'^File:|\.[a-z]+$', '', title, flags=re.I),
        'page_url': info.get('descriptionurl') or '',
        'image_url': url,
        'preview_url': commons_thumb(url, PREVIEW_WIDTH),
        'original_url': info.get('url') or '',
        'width': w, 'height': h,
        'author': _meta(info, 'Artist') or 'unknown',
        'license': lic,
        'license_url': _meta(info, 'LicenseUrl'),
        'attribution_required': _meta(info, 'AttributionRequired').lower() != 'false',
        '_text': text,
        **origin,
    }


ORIGIN_RANK = {'quality': 0, 'geo': 1, 'text': 2}


def search_commons(points: list[dict], terms: list[str], get: Callable) -> tuple[list[dict], list[str]]:
    """Commons candidates and the errors of failed queries (others still count)."""
    jobs = []
    for p in points[:12]:
        lat, lon = float(p['lat']), float(p['lon'])
        near = {'near': p.get('label', '')}
        jobs.append(({'origin': 'quality', **near}, f'nearcoord:25km,{lat:.4f},{lon:.4f} filetype:bitmap {QUALITY_SEARCH}', 30))
        jobs.append(({'origin': 'geo', **near}, f'nearcoord:10km,{lat:.4f},{lon:.4f} filetype:bitmap', 40))
    for term in terms[:4]:
        jobs.append(({'origin': 'text', 'term': term}, f'{term} filetype:bitmap {QUALITY_SEARCH}', 30))

    def run(job):
        origin, query, limit = job
        return origin, _commons_search(get, query, limit)

    best: dict[str, tuple[dict, dict]] = {}
    errors = []
    with ThreadPoolExecutor(max_workers=COMMONS_PARALLEL) as pool:
        futures = [pool.submit(run, j) for j in jobs]
        for f in futures:
            try:
                origin, pages = f.result()
            except Exception as exc:
                errors.append(f'commons: {exc}')
                continue
            for rank, page in enumerate(pages):
                t = page.get('title')
                o = {**origin, 'rank': rank}
                if t and (t not in best or ORIGIN_RANK[o['origin']] < ORIGIN_RANK[best[t][1]['origin']]):
                    best[t] = (page, o)
    if jobs and len(errors) == len(jobs):
        raise RuntimeError(errors[0])
    out = []
    for page, origin in best.values():
        c = _commons_candidate(page, origin)
        if c:
            out.append(c)
    return out, errors


# --------------------------------------------------------------- Openverse ---
def _openverse_license(item: dict) -> str:
    lic = str(item.get('license') or '').lower()
    ver = str(item.get('license_version') or '').strip()
    if lic == 'cc0':
        return 'CC0 1.0'
    if lic == 'pdm':
        return 'Public Domain Mark 1.0'
    return f"CC {lic.upper()} {ver}".strip()


def search_openverse(places: list[str], get: Callable) -> tuple[list[dict], list[str]]:
    """Photos found by place name (mostly Flickr). Licence filtered in the query."""
    licences = ['cc0', 'pdm', 'by', 'by-sa'] + (['by-nc', 'by-nc-sa'] if allow_nc() else [])

    def run(place):
        r = get(OPENVERSE_API, params={'q': place, 'page_size': 20, 'mature': 'false', 'license': ','.join(licences)})
        r.raise_for_status()
        return place, (r.json() or {}).get('results') or []

    out, errors = [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, p) for p in places[:5]]
        for f in futures:
            try:
                place, items = f.result()
            except Exception as exc:
                errors.append(f'openverse: {exc}')
                continue
            for rank, it in enumerate(items):
                if str(it.get('source') or '').lower() == 'wikimedia':      # found on Commons anyway
                    continue
                w, h = int(it.get('width') or 0), int(it.get('height') or 0)
                url = str(it.get('url') or '')
                if w < MIN_WIDTH_OPENVERSE or not h or not (1.25 <= w / h <= 3.2) or not url.startswith('https://'):
                    continue
                if not re.search(r'\.jpe?g($|\?)', url, re.I) and str(it.get('filetype') or '').lower() not in ('jpg', 'jpeg'):
                    continue
                lic = _openverse_license(it)
                if not _license_ok(lic):
                    continue
                provider = str(it.get('source') or it.get('provider') or 'openverse')
                tags = ' '.join(str(t.get('name', '')) for t in it.get('tags') or [])
                out.append({
                    'lat': None, 'lon': None,
                    'id': candidate_id('openverse', url),
                    'source': f"{provider.capitalize()} via Openverse",
                    'title': _strip_html(it.get('title')) or place,
                    'page_url': it.get('foreign_landing_url') or '',
                    'image_url': url,
                    'preview_url': url,
                    'original_url': url,
                    'width': w, 'height': h,
                    'author': _strip_html(it.get('creator')) or 'unknown',
                    'license': lic,
                    'license_url': it.get('license_url') or '',
                    'attribution_required': not lic.startswith(('CC0', 'Public Domain')),
                    'origin': 'openverse', 'term': place, 'rank': rank,
                    '_text': f"{_strip_html(it.get('title'))} {tags} {place}".lower(),
                })
    if places and len(errors) == len(places[:5]):
        raise RuntimeError(errors[0])
    return out, errors


# ------------------------------------------------------------------ Pexels ---
def search_pexels(terms: list[str], get: Callable) -> tuple[list[dict], list[str]]:
    key = os.environ.get('PEXELS_API_KEY', '').strip()
    if not key:
        return [], []
    out = []
    for term in terms[:3]:
        r = get(PEXELS_API, params={'query': term, 'orientation': 'landscape', 'per_page': 15},
                headers={'Authorization': key})
        r.raise_for_status()
        for rank, p in enumerate((r.json() or {}).get('photos') or []):
            w, h = int(p.get('width') or 0), int(p.get('height') or 0)
            if w < MIN_WIDTH or not h or not (1.25 <= w / h <= 3.2):
                continue
            src = p.get('src') or {}
            url = f"{src.get('original')}?auto=compress&cs=tinysrgb&w={IMAGE_WIDTH}" if src.get('original') else src.get('large2x')
            out.append({
                'lat': None, 'lon': None,
                'id': candidate_id('pexels', str(p.get('id'))), 'source': 'Pexels', 'title': p.get('alt') or term,
                'page_url': p.get('url') or '', 'image_url': url, 'preview_url': src.get('large') or url,
                'original_url': src.get('original') or '',
                'width': w, 'height': h, 'author': p.get('photographer') or 'unknown',
                'license': 'Pexels License', 'license_url': 'https://www.pexels.com/license/',
                'attribution_required': False, 'origin': 'text', 'term': term, 'rank': rank,
                '_text': f"{p.get('alt') or ''} {term}".lower(),
            })
    return out, []


# --------------------------------------------------------------- selection ---
def _km(lat1, lon1, lat2, lon2) -> float:
    import math
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def route_distance_km(c: dict, route: list) -> float | None:
    """Distance of the photo's camera position from the route (sampled points)."""
    if c.get('lat') is None or c.get('lon') is None or not route:
        return None
    return min(_km(c['lat'], c['lon'], float(p[0]), float(p[1])) for p in route)


def _has_word(text: str, w: str) -> bool:
    return re.search(rf'\b{re.escape(w)}(s|es)?\b', text) is not None


def score(c: dict) -> float:
    """Iconic landscapes and curated photos first, then monuments, then nice photos near
    the route. Space / satellite images, maps, vehicles, people and interiors never."""
    text = c.get('_text', '')
    if SPACE_RE.search(text):
        return -100.0
    monument = sum(1 for w in MONUMENT_WORDS if _has_word(text, w))
    if any(_has_word(text, w) for w in NEGATIVE_WORDS):
        return -100.0
    if not monument and any(_has_word(text, w) for w in SOFT_NEGATIVE_WORDS):
        return -100.0
    s = 0.0
    d = c.get('route_km')
    if d is not None:                       # where the photo was taken
        s += 25.0 if d <= 5 else (25 * max(0.0, 1 - (d - 5) / 25) if d <= 30 else 4 * max(0.0, 1 - (d - 30) / 30))
        if c.get('near') in ('highest point', 'peak') and d <= 15:
            s += 12                         # the tour's mountains: its most distinctive scenery
    elif c.get('origin') == 'text':         # country-wide text hit without a camera position: anywhere
        s -= 30
    else:                                   # found by place name (Openverse): position unknown
        s += 10 * max(0.0, 1 - int(c.get('rank') or 0) / 20)
    landscape = sum(1 for w in LANDSCAPE_WORDS if _has_word(text, w))
    # Curated on Commons (Quality / Featured / Valued): found by the curated query, or named so.
    curated = max([pts for name, pts in CURATED if name in text] + [32 if c.get('origin') in ('quality', 'text') else 0])
    if not (landscape or monument):
        curated *= 0.5                      # technically excellent, but not scenery
    s += curated
    if 'wiki loves earth' in text or 'wiki loves monuments' in text:
        s += 8
    s += min(20, 5 * landscape)
    s += min(8, 5 * monument)               # after landscapes (iconic scenery first)
    if AERIAL_RE.search(text):
        s -= 20                             # drone / aircraft views: rarely a good cover
    if 'panoramio' in text:                 # bulk import of snapshots
        s -= 5
    w, h = c['width'], c['height']
    s += 8 if w >= 3000 else (5 if w >= 2000 else (2 if w >= 1600 else -8))
    a = w / h
    s += 8 if 1.45 <= a <= 2.6 else 2
    lic = str(c.get('license', '')).lower()
    s += 2 if (lic.startswith('cc0') or lic.startswith('pd') or 'public domain' in lic) else 0
    return round(s, 2)


def pick(ranked: list[dict], limit: int) -> list[dict]:
    """Best first, but varied: at most two photos per photographer and per spot."""
    out, authors, spots = [], {}, {}
    for c in ranked:
        a = re.sub(r'\W+', ' ', str(c.get('author') or '')).strip().lower() or c['id']
        spot = (round(c['lat'] / 0.03), round(c['lon'] / 0.03)) if c.get('lat') is not None else c['id']
        if authors.get(a, 0) >= 2 or spots.get(spot, 0) >= 2:
            continue
        authors[a] = authors.get(a, 0) + 1
        spots[spot] = spots.get(spot, 0) + 1
        out.append(c)
        if len(out) >= limit:
            break
    return out


def public(c: dict) -> dict:
    return {k: v for k, v in c.items() if not k.startswith('_')}


def credit(c: dict) -> str:
    parts = [f"Photo: {c.get('author') or 'unknown'}"]
    if c.get('license'):
        parts.append(str(c['license']))
    parts.append(str(c.get('source') or ''))
    return ' · '.join(p for p in parts if p)


def _lock_for(path: Path) -> threading.Lock:
    with _file_locks_guard:
        return _file_locks.setdefault(str(path), threading.Lock())


class CoverStore:
    def __init__(self, root: Path, get: Callable | None = None):
        self.root = Path(root)
        self.get = get

    def _http(self) -> Callable:
        # Resolved now (not at call time): background downloads keep the same client.
        return self.get or globals()['http_get']

    def _search_path(self, key: str) -> Path:
        return self.root / 'searches' / f'{key}.json'

    def meta_path(self, cid: str) -> Path:
        return self.root / f'{cid}.json'

    def image_path(self, cid: str, kind: str = 'full') -> Path:
        return self.root / (f'{cid}.jpg' if kind == 'full' else f'{cid}.preview.jpg')

    def search(self, points: list[dict], terms: list[str], route: list | None = None, limit: int = 6,
               places: list[str] | None = None, warm: bool = False) -> dict:
        """Candidates, best first. Cached per query; network errors give no candidates.
        `route` ([[lat, lon], ...]) drops photos taken more than 60 km from the route.
        `warm` downloads the previews in the background right away."""
        route = route or [[p['lat'], p['lon']] for p in points]
        places = [p for p in (places or []) if str(p).strip()]
        key = hashlib.sha1(json.dumps({'v': SEARCH_VERSION, 'p': points, 't': terms, 'r': route, 'pl': places,
                                       'nc': allow_nc()}, sort_keys=True).encode()).hexdigest()[:20]
        path = self._search_path(key)
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                if time.time() - float(data.get('created', 0)) < SEARCH_TTL_S:
                    if warm:
                        self.warm([c['id'] for c in data.get('candidates') or []])
                    return {**data, 'cached': True}
            except Exception:
                pass
        get = self._http()
        t0 = time.time()
        found, errors, failed = [], [], 0
        sources = ((search_commons, (points, terms, get)), (search_openverse, (places, get)), (search_pexels, (terms, get)))
        with ThreadPoolExecutor(max_workers=len(sources)) as pool:
            futures = [(fn.__name__, pool.submit(fn, *args)) for fn, args in sources]
            for name, f in futures:
                try:
                    cands, errs = f.result()
                    found.extend(cands)
                    errors.extend(errs)
                except Exception as exc:  # one source failing must not stop the others
                    errors.append(f'{name}: {exc}')
                    failed += 1
        kept = []
        for c in found:
            c['route_km'] = route_distance_km(c, route)
            if c['route_km'] is not None and c['route_km'] > 60:
                continue
            c['_score'] = score(c)
            if c['_score'] >= 20:
                kept.append(c)
        seen, ranked = set(), []
        for c in sorted(kept, key=lambda x: x['_score'], reverse=True):
            if c['id'] in seen:
                continue
            seen.add(c['id'])
            ranked.append(c)
        chosen = [{**public(c), 'score': c['_score'], 'credit': credit(c)} for c in pick(ranked, limit)]
        data = {'key': key, 'created': time.time(), 'seconds': round(time.time() - t0, 2),
                'candidates': chosen, 'errors': errors}
        if failed == 0 or chosen:                    # do not cache a failed search
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            for c in chosen:
                mp = self.meta_path(c['id'])
                if not mp.exists():
                    mp.write_text(json.dumps(c, ensure_ascii=False), encoding='utf-8')
        if warm:
            self.warm([c['id'] for c in chosen])
        return {**data, 'cached': False}

    def warm(self, ids: list[str]) -> None:
        """Download previews in the background (the dialog shows them right after)."""
        todo = [i for i in ids if not self.image_path(i, 'preview').exists()]
        if not todo:
            return
        get = self._http()

        def run():
            with ThreadPoolExecutor(max_workers=6) as pool:   # one slow thumbnail must not hold back the rest
                list(pool.map(lambda i: self._safe_file(i, 'preview', get), todo))
        threading.Thread(target=run, name='cover-preview-warm', daemon=True).start()

    def _safe_file(self, cid: str, kind: str, get: Callable | None = None):
        try:
            return self.file(cid, kind, get)
        except Exception:
            return None

    def meta(self, cid: str) -> dict | None:
        try:
            return json.loads(self.meta_path(cid).read_text(encoding='utf-8'))
        except Exception:
            return None

    def file(self, cid: str, kind: str = 'full', get: Callable | None = None) -> Path | None:
        """Local copy of a candidate image, downloaded once. The full image is stored at
        most IMAGE_WIDTH wide (JPEG quality 88). The preview comes from the full copy if
        there is one, otherwise from the source's small rendition."""
        if not re.fullmatch(r'[0-9a-f]{20}', cid or ''):
            return None
        get = get or self._http()
        path = self.image_path(cid, kind)
        if path.exists() and path.stat().st_size > 0:
            return path
        with _lock_for(path):
            if path.exists() and path.stat().st_size > 0:
                return path
            full = self.image_path(cid, 'full')
            if kind == 'preview':
                if full.exists() and full.stat().st_size > 0:
                    self._save_jpeg(full.read_bytes(), path, PREVIEW_WIDTH)
                    return path
                m = self.meta(cid)
                url = (m or {}).get('preview_url') or (m or {}).get('image_url')
                if not url:
                    return None
                data = self._download(url, get)
                if data is None:
                    return None
                self._save_jpeg(data, path, PREVIEW_WIDTH)
                return path
            m = self.meta(cid)
            if not m or not m.get('image_url'):
                return None
            data = self._download(m['image_url'], get)
            if data is None:
                return None
            self._save_jpeg(data, full, IMAGE_WIDTH)
            return full

    @staticmethod
    def _download(url: str, get: Callable) -> bytes | None:
        r = get(url)
        r.raise_for_status()
        data = r.content
        return data if data[:3] == b'\xff\xd8\xff' else None

    @staticmethod
    def _save_jpeg(data: bytes, path: Path, max_width: int) -> None:
        import io
        from PIL import Image
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f'{path.name}.{threading.get_ident()}.part')
        with Image.open(io.BytesIO(data)) as im:
            if im.width <= max_width and len(data) <= 1_600_000:
                tmp.write_bytes(data)
            else:
                im = im.convert('RGB')
                if im.width > max_width:
                    im = im.resize((max_width, round(im.height * max_width / im.width)), Image.LANCZOS)
                im.save(tmp, 'JPEG', quality=88, optimize=True, progressive=False)
        tmp.replace(path)

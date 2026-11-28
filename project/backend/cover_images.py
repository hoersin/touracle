"""TourBook cover photographs: search, selection and local cache.

Sources (official APIs only):
* Wikimedia Commons (MediaWiki API, no key): photos geotagged near points of the
  route (``list=geosearch``) plus a text search for the countries / regions. Each file
  carries its own licence in ``extmetadata``; only CC0, public domain, CC BY and
  CC BY-SA are accepted, and author, licence and source are kept for the credit.
* Pexels (optional, only with ``PEXELS_API_KEY``): Pexels licence, photographer credit.
Unsplash is not used: its API guidelines require hotlinking the image URLs, which
conflicts with rendering the PDF from a local copy.

Every request goes through ``http_get`` (tests replace it). Search results and image
files are cached under ``cache/cover_images``; a cached image is never fetched again,
so a TourBook can be regenerated without network access.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from html import unescape
from pathlib import Path
from typing import Any, Callable

import requests

USER_AGENT = 'Touracle/1.0 (TourBook cover photo search; https://github.com/hoersin/touracle)'
COMMONS_API = 'https://commons.wikimedia.org/w/api.php'
PEXELS_API = 'https://api.pexels.com/v1/search'
TIMEOUT_S = 12
IMAGE_WIDTH = 2400          # rendition stored for the PDF
PREVIEW_WIDTH = 640         # rendition for the export dialog
MIN_WIDTH = 1600
SEARCH_TTL_S = 30 * 86400

ALLOWED_LICENSES = ('cc0', 'pd', 'public domain', 'cc by', 'cc-by', 'cc by-sa', 'cc-by-sa')
LANDSCAPE_WORDS = ('landscape', 'panorama', 'view', 'fjord', 'mountain', 'valley', 'lake', 'river', 'coast',
                   'plateau', 'vidda', 'hill', 'forest', 'sea', 'bay', 'beach', 'glacier', 'waterfall', 'road',
                   'scenery', 'nature', 'national park', 'field', 'meadow', 'island', 'shore', 'sunset')
NEGATIVE_WORDS = ('map', 'diagram', 'logo', 'coat of arms', 'flag', 'interior', 'portrait', 'sign', 'museum',
                  'document', 'plan', 'drawing', 'painting', 'car', 'truck', 'bus', 'hilux', 'train', 'locomotive',
                  'aircraft', 'ship', 'ferry', 'building', 'church', 'house', 'street', 'station', 'people',
                  'person', 'selfie', 'food', 'statue', 'grave', 'insect', 'flower', 'bird', 'animal', 'screenshot')
QUALITY_CATEGORIES = ('featured pictures', 'quality images', 'valued images', 'pictures of the year')


def http_get(url: str, params: dict | None = None, headers: dict | None = None, stream: bool = False):
    h = {'User-Agent': USER_AGENT}
    h.update(headers or {})
    return requests.get(url, params=params, headers=h, timeout=TIMEOUT_S, stream=stream)


def _strip_html(s: Any) -> str:
    return re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]+>', ' ', str(s or '')))).strip()


def _meta(info: dict, key: str) -> str:
    v = ((info.get('extmetadata') or {}).get(key) or {}).get('value')
    return _strip_html(v)


def _license_ok(short: str) -> bool:
    """CC0, public domain, CC BY and CC BY-SA only; any NC / ND variant is refused."""
    s = short.lower().strip()
    tokens = set(re.split(r'[\s\-_/,.()]+', s))
    if not s or tokens & {'nc', 'nd', 'noncommercial', 'noderivs', 'noderivatives'}:
        return False
    return any(s.startswith(a) for a in ALLOWED_LICENSES)


def candidate_id(source: str, url: str) -> str:
    return hashlib.sha1(f'{source}|{url}'.encode()).hexdigest()[:20]


# ----------------------------------------------------------------- Commons ---
def _commons_imageinfo(titles: list[str], get: Callable) -> list[dict]:
    out = []
    for i in range(0, len(titles), 40):
        r = get(COMMONS_API, params={
            'action': 'query', 'format': 'json', 'titles': '|'.join(titles[i:i + 40]),
            'prop': 'imageinfo|categories', 'clshow': '!hidden', 'cllimit': 'max',
            'iiprop': 'url|size|mime|extmetadata', 'iiurlwidth': IMAGE_WIDTH,
            'iiextmetadatafilter': 'LicenseShortName|LicenseUrl|Artist|Credit|ImageDescription|ObjectName|Categories|AttributionRequired|GPSLatitude|GPSLongitude',
        })
        r.raise_for_status()
        pages = ((r.json() or {}).get('query') or {}).get('pages') or {}
        out.extend(pages.values())
    return out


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
    url = info.get('thumburl') or info.get('url')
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
        'original_url': info.get('url') or '',
        'width': w, 'height': h,
        'author': _meta(info, 'Artist') or 'unknown',
        'license': lic,
        'license_url': _meta(info, 'LicenseUrl'),
        'attribution_required': _meta(info, 'AttributionRequired').lower() != 'false',
        '_text': text,
        **origin,
    }


def search_commons(points: list[dict], terms: list[str], get: Callable) -> list[dict]:
    titles: dict[str, dict] = {}
    for p in points[:12]:
        r = get(COMMONS_API, params={
            'action': 'query', 'format': 'json', 'list': 'geosearch', 'gsnamespace': 6,
            'gscoord': f"{float(p['lat']):.5f}|{float(p['lon']):.5f}", 'gsradius': 10000, 'gslimit': 40,
        })
        r.raise_for_status()
        for g in ((r.json() or {}).get('query') or {}).get('geosearch') or []:
            t = g.get('title')
            if t and t not in titles:
                titles[t] = {'origin': 'geo', 'distance_km': float(g.get('dist') or 0) / 1000.0, 'near': p.get('label', '')}
    for term in terms[:4]:
        r = get(COMMONS_API, params={
            'action': 'query', 'format': 'json', 'list': 'search', 'srnamespace': 6, 'srlimit': 30,
            'srsearch': f'{term} filetype:bitmap',
        })
        r.raise_for_status()
        for rank, s in enumerate(((r.json() or {}).get('query') or {}).get('search') or []):
            t = s.get('title')
            if t and t not in titles:
                titles[t] = {'origin': 'text', 'term': term, 'rank': rank}
    out = []
    for page in _commons_imageinfo(list(titles), get):
        c = _commons_candidate(page, titles.get(page.get('title'), {}))
        if c:
            out.append(c)
    return out


# ------------------------------------------------------------------ Pexels ---
def search_pexels(terms: list[str], get: Callable) -> list[dict]:
    key = os.environ.get('PEXELS_API_KEY', '').strip()
    if not key:
        return []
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
                'id': candidate_id('pexels', str(p.get('id'))), 'source': 'Pexels', 'title': p.get('alt') or term,
                'page_url': p.get('url') or '', 'image_url': url, 'original_url': src.get('original') or '',
                'width': w, 'height': h, 'author': p.get('photographer') or 'unknown',
                'license': 'Pexels License', 'license_url': 'https://www.pexels.com/license/',
                'attribution_required': False, 'origin': 'text', 'term': term, 'rank': rank,
                '_text': f"{p.get('alt') or ''} {term}".lower(),
            })
    return out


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


def score(c: dict) -> float:
    s = 0.0
    d = c.get('route_km')
    if d is not None:                       # where the photo was taken
        s += 45 * max(0.0, 1 - d / 15.0) if d <= 15 else 12 * max(0.0, 1 - (d - 15) / 45.0)
    elif c.get('origin') == 'geo':
        s += 45 * max(0.0, 1 - float(c.get('distance_km') or 0) / 10.0)
    else:                                   # text match without a location
        s += 6 * max(0.0, 1 - int(c.get('rank') or 0) / 30)
    if c.get('origin') == 'geo' and c.get('near') in ('highest point', 'peak'):
        s += 10                             # the tour's mountains: its most distinctive scenery
    text = c.get('_text', '')
    s += min(25, 8 * sum(1 for w in LANDSCAPE_WORDS if w in text))
    if any(re.search(rf'\b{re.escape(w)}s?\b', text) for w in NEGATIVE_WORDS):
        return -100.0                       # maps, vehicles, buildings, people: never a cover
    if any(q in text for q in QUALITY_CATEGORIES):
        s += 20
    if 'panoramio' in text:                 # bulk import of snapshots
        s -= 5
    w, h = c['width'], c['height']
    s += 10 if w >= 3000 else (6 if w >= 2400 else 2)
    a = w / h
    s += 10 if 1.45 <= a <= 2.6 else 3
    lic = str(c.get('license', '')).lower()
    s += 3 if (lic.startswith('cc0') or lic.startswith('pd') or 'public domain' in lic) else 1
    return round(s, 2)


def public(c: dict) -> dict:
    return {k: v for k, v in c.items() if not k.startswith('_')}


def credit(c: dict) -> str:
    parts = [f"Photo: {c.get('author') or 'unknown'}"]
    if c.get('license'):
        parts.append(str(c['license']))
    parts.append(str(c.get('source') or ''))
    return ' · '.join(p for p in parts if p)


class CoverStore:
    def __init__(self, root: Path, get: Callable | None = None):
        self.root = Path(root)
        self.get = get

    def _http(self):
        return self.get or (lambda *a, **k: http_get(*a, **k))

    def _search_path(self, key: str) -> Path:
        return self.root / 'searches' / f'{key}.json'

    def meta_path(self, cid: str) -> Path:
        return self.root / f'{cid}.json'

    def image_path(self, cid: str, kind: str = 'full') -> Path:
        return self.root / (f'{cid}.jpg' if kind == 'full' else f'{cid}.preview.jpg')

    def search(self, points: list[dict], terms: list[str], route: list | None = None, limit: int = 6) -> dict:
        """Candidates, best first. Cached per query; network errors give no candidates.
        `route` ([[lat, lon], ...]) drops photos taken more than 60 km from the route."""
        route = route or [[p['lat'], p['lon']] for p in points]
        key = hashlib.sha1(json.dumps({'p': points, 't': terms, 'r': route}, sort_keys=True).encode()).hexdigest()[:20]
        path = self._search_path(key)
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                if time.time() - float(data.get('created', 0)) < SEARCH_TTL_S:
                    return {**data, 'cached': True}
            except Exception:
                pass
        get = self._http()
        found, errors = [], []
        for fn, args in ((search_commons, (points, terms, get)), (search_pexels, (terms, get))):
            try:
                found.extend(fn(*args))
            except Exception as exc:  # one source failing must not stop the other
                errors.append(f'{fn.__name__}: {exc}')
        kept = []
        for c in found:
            c['route_km'] = route_distance_km(c, route)
            if c['route_km'] is not None and c['route_km'] > 60:
                continue
            kept.append(c)
        seen, ranked = set(), []
        for c in sorted(kept, key=score, reverse=True):
            if c['id'] in seen or score(c) < 20:
                continue
            seen.add(c['id'])
            ranked.append({**public(c), 'score': score(c), 'credit': credit(c)})
        data = {'key': key, 'created': time.time(), 'candidates': ranked[:limit], 'errors': errors}
        if not errors or ranked:                     # do not cache a failed search
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            for c in data['candidates']:
                mp = self.meta_path(c['id'])
                if not mp.exists():
                    mp.write_text(json.dumps(c, ensure_ascii=False), encoding='utf-8')
        return {**data, 'cached': False}

    def meta(self, cid: str) -> dict | None:
        try:
            return json.loads(self.meta_path(cid).read_text(encoding='utf-8'))
        except Exception:
            return None

    def file(self, cid: str, kind: str = 'full') -> Path | None:
        """Local copy of a candidate image: downloaded once, stored at most IMAGE_WIDTH
        wide (JPEG quality 88); the preview is derived from that copy."""
        if not re.fullmatch(r'[0-9a-f]{20}', cid or ''):
            return None
        path = self.image_path(cid, kind)
        if path.exists() and path.stat().st_size > 0:
            return path
        full = self.image_path(cid, 'full')
        if not (full.exists() and full.stat().st_size > 0):
            m = self.meta(cid)
            if not m or not m.get('image_url'):
                return None
            r = self._http()(m['image_url'])
            r.raise_for_status()
            data = r.content
            if data[:3] != b'\xff\xd8\xff':
                return None
            self._save_jpeg(data, full, IMAGE_WIDTH)
        if kind == 'full':
            return full
        self._save_jpeg(full.read_bytes(), path, PREVIEW_WIDTH)
        return path

    @staticmethod
    def _save_jpeg(data: bytes, path: Path, max_width: int) -> None:
        import io
        from PIL import Image
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.part')
        with Image.open(io.BytesIO(data)) as im:
            if im.width <= max_width and len(data) <= 1_600_000:
                tmp.write_bytes(data)
            else:
                im = im.convert('RGB')
                if im.width > max_width:
                    im = im.resize((max_width, round(im.height * max_width / im.width)), Image.LANCZOS)
                im.save(tmp, 'JPEG', quality=88, optimize=True, progressive=False)
        tmp.replace(path)

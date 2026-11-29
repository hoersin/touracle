"""TourBook cover photo: search, selection, licences, local cache, dialog and PDF.

The Wikimedia Commons and Openverse APIs are replaced by fakes (same request/response
shapes); images are generated JPEGs. Nothing here touches the network.
"""
from __future__ import annotations

import io
import json
import threading
import time

import pytest
from PIL import Image

import cover_images as ci

ROUTE = [[48.0, 5.0 + i * 0.05] for i in range(60)]          # synthetic route: 48 N, 5..8 E


def _jpeg(w, h, color=(40, 120, 110)):
    buf = io.BytesIO()
    Image.new('RGB', (w, h), color).save(buf, 'JPEG', quality=90)
    return buf.getvalue()


class _Resp:
    def __init__(self, data=None, content=b'', status=200):
        self._data, self.content, self.status_code = data, content, status

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'HTTP {self.status_code}')


def _file(title, w, h, lic, lat, lon, desc='Mountain landscape view', cats=(), author='Ann Example'):
    return {'title': f'File:{title}.jpg', 'categories': [{'title': f'Category:{c}'} for c in cats],
            'imageinfo': [{'mime': 'image/jpeg', 'width': w, 'height': h,
                           'url': f'https://upload.example/{title}.jpg',
                           'thumburl': f'https://upload.example/thumb/{title}.jpg/3840px-{title}.jpg',
                           'descriptionurl': f'https://commons.example/wiki/File:{title}.jpg',
                           'extmetadata': {'LicenseShortName': {'value': lic}, 'LicenseUrl': {'value': 'https://creativecommons.org/licenses/by/4.0'},
                                           'Artist': {'value': f'<a href="x">{author}</a>'}, 'ImageDescription': {'value': desc},
                                           'GPSLatitude': {'value': str(lat)}, 'GPSLongitude': {'value': str(lon)}}}]}


FILES = {
    'Valley near the route': _file('Valley near the route', 4000, 2250, 'CC BY-SA 4.0', 48.01, 5.5),
    'Lake on the route': _file('Lake on the route', 3000, 2000, 'CC BY 4.0', 48.0, 6.0, desc='Lake panorama', author='Bo Lake'),
    'Portrait tower': _file('Portrait tower', 2000, 3000, 'CC BY 4.0', 48.0, 5.6),
    'Non commercial view': _file('Non commercial view', 4000, 2000, 'CC BY-NC 2.0', 48.0, 5.7, author='Cy Nc'),
    'No derivatives view': _file('No derivatives view', 4000, 2000, 'CC BY-NC-ND 2.0', 48.0, 5.75),
    'Road map of the area': _file('Road map of the area', 4000, 2000, 'CC0', 48.0, 5.8, desc='map'),
    'Famous far away landscape': _file('Famous far away landscape', 5000, 2500, 'CC0', 63.0, 10.0, cats=('Featured pictures',)),
    'Small snapshot': _file('Small snapshot', 1200, 800, 'CC0', 48.0, 5.9),
    'Europe from the ISS': _file('Europe from the ISS', 5000, 2800, 'Public domain', 48.0, 6.2,
                                 desc='Satellite image, International Space Station', author='NASA'),
    'Old bridge and castle': _file('Old bridge and castle', 4000, 2600, 'CC BY-SA 4.0', 48.0, 6.5,
                                   desc='Medieval castle above the river', author='Di Castle'),
    'Drone shot of fields': _file('Drone shot of fields', 4000, 2250, 'CC BY 4.0', 48.0, 6.8,
                                  desc='Aerial view of fields', author='Ed Drone'),
}
QUALITY = {'Valley near the route', 'Old bridge and castle'}          # answered by the curated query


def _openverse(title, lic, w=2048, h=1365, source='flickr', n=1):
    return {'id': f'ov{n}', 'title': title, 'creator': 'Fay Flickr', 'license': lic, 'license_version': '2.0',
            'license_url': f'https://creativecommons.org/licenses/{lic}/2.0/', 'source': source, 'provider': source,
            'url': f'https://live.staticflickr.example/{n}_b.jpg', 'foreign_landing_url': f'https://flickr.example/p/{n}',
            'width': w, 'height': h, 'filetype': 'jpg', 'tags': [{'name': 'landscape'}, {'name': 'hills'}]}


OPENVERSE = [_openverse('Hills above the town', 'by-nc-sa', n=1),
             _openverse('Valley no derivatives', 'by-nd', n=2),
             _openverse('Tiny photo', 'by', w=800, h=533, n=3),
             _openverse('Already on Commons', 'by', source='wikimedia', n=4)]


class FakeCommons:
    """Commons (CirrusSearch generator with metadata), Openverse and image downloads."""

    def __init__(self, fail=False, delay=0.0):
        self.calls, self.downloads, self.fail, self.delay = [], [], fail, delay
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def __call__(self, url, params=None, headers=None, stream=False):
        with self.lock:
            self.calls.append((url, dict(params or {})))
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.fail:
                raise ConnectionError('offline')
            return self._answer(url, params or {})
        finally:
            with self.lock:
                self.active -= 1

    def _answer(self, url, p):
        if url.startswith(('https://upload.example/', 'https://live.staticflickr.example/')):
            self.downloads.append(url)
            return _Resp(content=_jpeg(3000, 1700) if '/960px-' not in url else _jpeg(960, 544))
        if url.startswith(ci.OPENVERSE_API):
            return _Resp({'results': OPENVERSE})
        if p.get('generator') == 'search':
            q = p['gsrsearch']
            if q.startswith('nearcoord:'):
                names = [t for t in FILES if t != 'Famous far away landscape' and ('incategory:' not in q or t in QUALITY)]
            else:
                names = ['Famous far away landscape']
            return _Resp({'query': {'pages': {str(i): {**FILES[t], 'index': i + 1} for i, t in enumerate(names)}}})
        return _Resp(status=404)


@pytest.fixture
def store(tmp_path):
    fake = FakeCommons()
    return ci.CoverStore(tmp_path / 'covers', get=fake), fake


def _search(store, places=('Hilltown',)):
    s, _ = store
    return s.search([{'lat': 48.0, 'lon': 5.5, 'label': 'highest point'}], ['France landscape'], ROUTE, places=list(places))


# ------------------------------------------------------------------ search ---
def test_search_keeps_free_landscape_photos_near_the_route(store):
    r = _search(store)
    titles = [c['title'] for c in r['candidates']]
    assert titles[0] == 'Valley near the route'                    # curated, near the tour's highest point
    assert {'Lake on the route', 'Old bridge and castle'} <= set(titles)
    for excluded in ('Portrait tower', 'No derivatives view', 'Road map of the area', 'Famous far away landscape',
                     'Small snapshot', 'Europe from the ISS', 'Valley no derivatives', 'Tiny photo', 'Already on Commons'):
        assert excluded not in titles                              # format, ND, map, 1,700 km away, size, space, duplicate
    c = r['candidates'][0]
    assert c['author'] == 'Ann Example' and c['license'] == 'CC BY-SA 4.0' and c['source'] == 'Wikimedia Commons'
    assert c['page_url'].endswith('Valley near the route.jpg') and c['original_url']
    assert c['preview_url'].endswith('/960px-Valley near the route.jpg')     # a standard Wikimedia thumbnail
    assert c['credit'] == 'Photo: Ann Example · CC BY-SA 4.0 · Wikimedia Commons'


def test_non_commercial_licences_while_touracle_is_non_commercial(store, monkeypatch):
    r = _search(store)
    by_title = {c['title']: c for c in r['candidates']}
    assert by_title['Non commercial view']['license'] == 'CC BY-NC 2.0'
    ov = by_title['Hills above the town']                          # Openverse (Flickr), found by place name
    assert ov['license'] == 'CC BY-NC-SA 2.0' and ov['source'] == 'Flickr via Openverse'
    assert ov['author'] == 'Fay Flickr' and ov['page_url'] == 'https://flickr.example/p/1'
    # Switched off (e.g. for a commercial edition): no NC photo, and Openverse is asked without NC.
    monkeypatch.setenv('TOURACLE_COVER_ALLOW_NC', '0')
    s, fake = store
    r = _search(store, places=('Othertown',))
    assert not any('NC' in c['license'] for c in r['candidates'])
    ov_query = [p for u, p in fake.calls if u.startswith(ci.OPENVERSE_API)][-1]
    assert 'nc' not in ov_query['license']
    for lic, ok in (('CC BY-NC-ND 4.0', False), ('CC BY-ND 2.0', False), ('CC BY-SA 3.0', True), ('CC0', True)):
        assert ci._license_ok(lic, nc=True) is ok


def test_ranking_prefers_scenery_and_monuments_over_aerial_views(store):
    r = _search(store)
    titles = [c['title'] for c in r['candidates']]
    assert titles.index('Old bridge and castle') < titles.index('Lake on the route')   # curated monument
    assert 'Drone shot of fields' not in titles[:4]
    base = {'width': 4000, 'height': 2400, 'license': 'CC BY 4.0', 'route_km': 2.0, 'origin': 'geo'}
    assert ci.score({**base, '_text': 'view from the international space station'}) < 0
    assert ci.score({**base, '_text': 'aerial view of the valley'}) < ci.score({**base, '_text': 'view of the valley'})
    assert ci.score({**base, '_text': 'castle on the hill'}) > ci.score({**base, '_text': 'hill'})
    assert ci.score({**base, '_text': 'power plant by the lake'}) < 0
    assert ci.score({**base, '_text': 'cruise ship in the harbour'}) < 0                 # monument words do not rescue ships


def test_six_varied_candidates(store):
    many = [{'id': f'{i:020x}', 'author': 'Same Person' if i < 5 else f'Author {i}', 'lat': 48.0 + i * 0.1, 'lon': 5.0,
             '_score': 100 - i} for i in range(10)]
    picked = ci.pick(many, 6)
    assert len(picked) == 6 and sum(c['author'] == 'Same Person' for c in picked) == 2


def test_commons_queries_run_in_parallel_with_the_metadata(tmp_path):
    fake = FakeCommons(delay=0.15)
    s = ci.CoverStore(tmp_path / 'covers', get=fake)
    points = [{'lat': 48.0, 'lon': 5.0 + i * 0.3, 'label': 'route'} for i in range(8)]
    t0 = time.time()
    r = s.search(points, ['France landscape'], ROUTE)
    took = time.time() - t0
    commons = [p for u, p in fake.calls if u == ci.COMMONS_API]
    assert len(commons) == 17 and all(p['generator'] == 'search' and 'imageinfo' in p['prop'] for p in commons)
    assert 1 < fake.peak <= ci.COMMONS_PARALLEL + 2                # moderate concurrency (+ other sources)
    assert took < 17 * 0.15 / 2 and r['candidates']               # well below sequential time


def test_search_is_cached(store):
    s, fake = store
    first = _search(store)
    n = len(fake.calls)
    again = _search(store)
    assert again['cached'] is True and len(fake.calls) == n
    assert [c['id'] for c in again['candidates']] == [c['id'] for c in first['candidates']]


def test_search_failure_gives_no_candidates_and_is_not_cached(tmp_path):
    fake = FakeCommons(fail=True)
    s = ci.CoverStore(tmp_path / 'covers', get=fake)
    r = s.search([{'lat': 48.0, 'lon': 5.5}], ['x'], ROUTE)
    assert r['candidates'] == [] and r['errors']
    fake.fail = False
    assert s.search([{'lat': 48.0, 'lon': 5.5}], ['x'], ROUTE)['candidates']   # retried, not a cached failure


# ------------------------------------------------------------------- files ---
def test_image_is_downloaded_once_downscaled_and_served_offline(store):
    s, fake = store
    cid = _search(store)['candidates'][0]['id']
    full = s.file(cid, 'full')
    with Image.open(full) as im:
        assert im.size == (2400, 1360)                             # 3000 x 1700 scaled, not distorted
    preview = s.file(cid, 'preview')
    with Image.open(preview) as im:
        assert im.width == ci.PREVIEW_WIDTH
    assert len(fake.downloads) == 1                                # the preview comes from the local copy
    fake.fail = True                                               # offline from here on
    assert s.file(cid, 'full') == full and s.file(cid, 'preview') == preview
    assert s.meta(cid)['license'] == 'CC BY-SA 4.0'


def test_previews_are_small_renditions_fetched_in_the_background(store):
    s, fake = store
    r = s.search([{'lat': 48.0, 'lon': 5.5, 'label': 'peak'}], [], ROUTE, warm=True)
    ids = [c['id'] for c in r['candidates']]
    deadline = time.time() + 10
    while time.time() < deadline and not all(s.image_path(i, 'preview').exists() for i in ids):
        time.sleep(0.05)
    assert all(s.image_path(i, 'preview').exists() for i in ids)
    assert all('/960px-' in u for u in fake.downloads)             # never the full image for a preview
    assert len(fake.downloads) == len(ids)
    assert not any(s.image_path(i, 'full').exists() for i in ids)
    assert ci.commons_thumb('https://upload.wikimedia.org/wikipedia/commons/a/ab/X_y.jpg', 960) == \
        'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/X_y.jpg/960px-X_y.jpg'


def test_unknown_or_malformed_ids(store):
    s, _ = store
    assert s.file('0' * 20) is None and s.file('../../etc/passwd') is None


# --------------------------------------------------------------- endpoints ---
def test_endpoints(backend, monkeypatch, tmp_path):
    fake = FakeCommons()
    monkeypatch.setattr(backend.module, 'COVER_IMAGE_DIR', tmp_path / 'covers')
    monkeypatch.setattr(ci, 'http_get', fake)
    c = backend.app.test_client()
    r = c.post('/api/cover_images/search', json={'points': [{'lat': 48.0, 'lon': 5.5}], 'terms': ['x'], 'route': ROUTE,
                                                  'places': ['Hilltown', 7, '']})
    cands = r.get_json()['candidates']
    assert r.status_code == 200 and cands
    assert [p['q'] for u, p in fake.calls if u.startswith(ci.OPENVERSE_API)] == ['Hilltown', '7']
    cid = cands[0]['id']
    assert c.get(f'/api/cover_images/{cid}').get_json()['author'] == 'Ann Example'
    img = c.get(f'/api/cover_images/{cid}/image?kind=preview')
    assert img.status_code == 200 and img.mimetype == 'image/jpeg' and img.data[:3] == b'\xff\xd8\xff'
    assert c.get('/api/cover_images/ffffffffffffffffffff/image').status_code == 404
    assert c.post('/api/cover_images/search', json={'points': [{'lat': 'x'}]}).status_code == 400
    fake.fail = True
    r = c.post('/api/cover_images/search', json={'points': [{'lat': 10, 'lon': 10}], 'terms': []})
    assert r.status_code == 200 and r.get_json()['candidates'] == []


# --------------------------------------------------------------- UI and PDF ---
def _open_dialog(page, button='tourPlanExportPdfBtn'):
    page.evaluate("b => document.getElementById(b).click()", button)
    page.wait_for_selector('.wm-tourbook-pdf-dialog:not([hidden])')
    page.wait_for_function("() => !/…/.test(document.querySelector('[data-role=cover-status]').textContent)", timeout=20000)


def test_dialog_grid_select_disable_and_pdf(loaded, monkeypatch, tmp_path):
    fake = FakeCommons()
    monkeypatch.setattr(loaded.backend.module, 'COVER_IMAGE_DIR', tmp_path / 'covers')
    monkeypatch.setattr(ci, 'http_get', fake)
    page = loaded.page
    _open_dialog(page)
    # All candidates at once: a 2 x 3 grid of previews.
    page.wait_for_function("() => [...document.querySelectorAll('[data-role=cover-option] img')].every(i => i.complete && i.naturalWidth > 0)")
    tiles = page.locator('[data-role=cover-option]')
    assert tiles.count() == 6
    boxes = [tiles.nth(i).bounding_box() for i in range(6)]
    assert len({round(b['y']) for b in boxes}) == 2 and len({round(b['x']) for b in boxes}) == 3
    assert page.is_checked('[data-role=cover-use]')
    assert page.get_attribute('[data-role=cover-option][data-idx="0"]', 'aria-checked') == 'true'
    first = page.inner_text('[data-role=cover-credit]')
    assert 'Valley near the route' in first and 'CC BY-SA 4.0' in first and 'Wikimedia Commons' in first
    # Choose another photo directly in the grid (mouse), then with the keyboard.
    lake_idx = int(page.get_attribute("[data-role=cover-option][aria-label*='Lake on the route']", 'data-idx'))
    page.click(f'[data-role=cover-option][data-idx="{lake_idx}"]')
    assert 'Lake on the route' in page.inner_text('[data-role=cover-credit]')
    assert page.locator('[data-role=cover-option][aria-checked=true]').count() == 1
    page.keyboard.press('ArrowRight' if lake_idx < 5 else 'ArrowLeft')
    page.keyboard.press('ArrowLeft' if lake_idx < 5 else 'ArrowRight')
    assert 'Lake on the route' in page.inner_text('[data-role=cover-credit]')
    with page.expect_download(timeout=30000) as dl:
        page.click('.wm-tourbook-pdf-create')
    pdf = (tmp_path / 'photo.pdf')
    dl.value.save_as(str(pdf))
    assert pdf.read_bytes()[:5] == b'%PDF-' and b'/Subtype /Image' in pdf.read_bytes()
    saved = json.loads(page.evaluate("localStorage.getItem('wm_tourbook_cover_v1')"))
    chosen = list(saved.values())[0]
    lake = [c for c in json.loads(next((tmp_path / 'covers' / 'searches').glob('*.json')).read_text())['candidates']
            if c['title'] == 'Lake on the route'][0]
    assert chosen == lake['id']
    # Reopening (TourBook: New version) keeps the choice; the hook renders it from the local cache, offline.
    fake.fail = True
    _open_dialog(page, 'tourBookCreateBtn')
    assert 'Lake on the route' in page.inner_text('[data-role=cover-credit]')
    assert page.get_attribute(f'[data-role=cover-option][data-id="{lake["id"]}"]', 'aria-checked') == 'true'
    page.click('[data-role=cover-use]')                               # photo off: route-map cover
    assert page.locator('[data-role=cover-option][aria-checked=true]').count() == 0
    page.click('.wm-tourbook-pdf-create')
    page.wait_for_function("() => { const c = window.__WM_TOURBOOK_PDF__.current(); return c && c.coverId === null; }", timeout=30000)
    assert json.loads(page.evaluate("localStorage.getItem('wm_tourbook_cover_v1')")) == {list(saved)[0]: 'map'}
    r = page.evaluate("id => window.__WM_TOURBOOK_PDF__.render({ coverId: id, now: '2026-11-28T12:00:00Z' })", lake['id'])
    assert r['cover'] == {'id': lake['id'], 'source': 'Wikimedia Commons'}
    r = page.evaluate("() => window.__WM_TOURBOOK_PDF__.render({ now: '2026-11-28T12:00:00Z' })")
    assert r['cover'] is None
    assert loaded.errors == []


def test_cover_query_sends_stage_towns(loaded):
    q = loaded.page.evaluate("window.__WM_TOURBOOK_PDF__.coverQuery()")
    assert 1 <= len(q['places']) <= 5 and all(isinstance(p, str) and p and not p.endswith(')') for p in q['places'])


def test_no_photo_found_falls_back_to_the_route_map(loaded, monkeypatch, tmp_path):
    # The regression backend has no network: the search finds nothing.
    monkeypatch.setattr(loaded.backend.module, 'COVER_IMAGE_DIR', tmp_path / 'covers')
    page = loaded.page
    _open_dialog(page)
    assert page.inner_text('[data-role=cover-status]').startswith('No suitable photo')
    assert page.is_disabled('[data-role=cover-use]') and not page.is_checked('[data-role=cover-use]')
    assert not page.is_visible('[data-role=cover-grid]')
    with page.expect_download(timeout=30000) as dl:
        page.click('.wm-tourbook-pdf-create')
    path = tmp_path / 'map.pdf'
    dl.value.save_as(str(path))
    assert path.read_bytes()[:5] == b'%PDF-'
    assert page.evaluate("localStorage.getItem('wm_tourbook_cover_v1')") is None

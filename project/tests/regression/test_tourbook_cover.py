"""TourBook cover photo: search, selection, licences, local cache, dialog and PDF.

The Wikimedia Commons API is replaced by a fake (same request/response shapes);
images are generated JPEGs. Nothing here touches the network.
"""
from __future__ import annotations

import io
import json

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


def _file(title, w, h, lic, lat, lon, desc='Mountain landscape view', cats=()):
    return {'title': f'File:{title}.jpg', 'categories': [{'title': f'Category:{c}'} for c in cats],
            'imageinfo': [{'mime': 'image/jpeg', 'width': w, 'height': h,
                           'url': f'https://upload.example/{title}.jpg',
                           'thumburl': f'https://upload.example/2400px-{title}.jpg',
                           'descriptionurl': f'https://commons.example/wiki/File:{title}.jpg',
                           'extmetadata': {'LicenseShortName': {'value': lic}, 'LicenseUrl': {'value': 'https://creativecommons.org/licenses/by/4.0'},
                                           'Artist': {'value': '<a href="x">Ann Example</a>'}, 'ImageDescription': {'value': desc},
                                           'GPSLatitude': {'value': str(lat)}, 'GPSLongitude': {'value': str(lon)}}}]}


FILES = {
    'Valley near the route': _file('Valley near the route', 4000, 2250, 'CC BY-SA 4.0', 48.01, 5.5, cats=('Quality images',)),
    'Lake on the route': _file('Lake on the route', 3000, 2000, 'CC BY 4.0', 48.0, 6.0, desc='Lake panorama'),
    'Portrait tower': _file('Portrait tower', 2000, 3000, 'CC BY 4.0', 48.0, 5.6),
    'Non commercial view': _file('Non commercial view', 4000, 2000, 'CC BY-NC 2.0', 48.0, 5.7),
    'Road map of the area': _file('Road map of the area', 4000, 2000, 'CC0', 48.0, 5.8, desc='map'),
    'Famous far away landscape': _file('Famous far away landscape', 5000, 2500, 'CC0', 63.0, 10.0, cats=('Featured pictures',)),
    'Small snapshot': _file('Small snapshot', 1200, 800, 'CC0', 48.0, 5.9),
}


class FakeCommons:
    def __init__(self, fail=False):
        self.calls, self.downloads, self.fail = [], [], fail

    def __call__(self, url, params=None, headers=None, stream=False):
        self.calls.append((url, dict(params or {})))
        if self.fail:
            raise ConnectionError('offline')
        if url.startswith('https://upload.example/'):
            self.downloads.append(url)
            return _Resp(content=_jpeg(3000, 1700))
        p = params or {}
        if p.get('list') == 'geosearch':
            return _Resp({'query': {'geosearch': [{'title': f'File:{t}.jpg', 'dist': 500} for t in FILES if t != 'Famous far away landscape']}})
        if p.get('list') == 'search':
            return _Resp({'query': {'search': [{'title': 'File:Famous far away landscape.jpg'}]}})
        if 'titles' in p:
            pages = {str(i): FILES[t[5:-4]] for i, t in enumerate(p['titles'].split('|')) if t[5:-4] in FILES}
            return _Resp({'query': {'pages': pages}})
        return _Resp(status=404)


@pytest.fixture
def store(tmp_path):
    fake = FakeCommons()
    return ci.CoverStore(tmp_path / 'covers', get=fake), fake


def _search(store):
    s, _ = store
    return s.search([{'lat': 48.0, 'lon': 5.5, 'label': 'highest point'}], ['France landscape'], ROUTE)


# ------------------------------------------------------------------ search ---
def test_search_keeps_free_landscape_photos_near_the_route(store):
    r = _search(store)
    titles = [c['title'] for c in r['candidates']]
    assert titles[0] == 'Valley near the route'                    # near the route, quality image
    assert 'Lake on the route' in titles
    for excluded in ('Portrait tower', 'Non commercial view', 'Road map of the area',
                     'Famous far away landscape', 'Small snapshot'):
        assert excluded not in titles                              # format, licence, map, 1,700 km away, size
    c = r['candidates'][0]
    assert c['author'] == 'Ann Example' and c['license'] == 'CC BY-SA 4.0' and c['source'] == 'Wikimedia Commons'
    assert c['page_url'].endswith('Valley near the route.jpg') and c['original_url']
    assert c['credit'] == 'Photo: Ann Example · CC BY-SA 4.0 · Wikimedia Commons'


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
        assert im.width == 640
    assert len(fake.downloads) == 1                                # the preview comes from the local copy
    fake.fail = True                                               # offline from here on
    assert s.file(cid, 'full') == full and s.file(cid, 'preview') == preview
    assert s.meta(cid)['license'] == 'CC BY-SA 4.0'


def test_unknown_or_malformed_ids(store):
    s, _ = store
    assert s.file('0' * 20) is None and s.file('../../etc/passwd') is None


# --------------------------------------------------------------- endpoints ---
def test_endpoints(backend, monkeypatch, tmp_path):
    fake = FakeCommons()
    monkeypatch.setattr(backend.module, 'COVER_IMAGE_DIR', tmp_path / 'covers')
    monkeypatch.setattr(ci, 'http_get', fake)
    c = backend.app.test_client()
    r = c.post('/api/cover_images/search', json={'points': [{'lat': 48.0, 'lon': 5.5}], 'terms': ['x'], 'route': ROUTE})
    cands = r.get_json()['candidates']
    assert r.status_code == 200 and cands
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
def _open_dialog(page):
    page.evaluate("document.getElementById('tourPlanExportPdfBtn').click()")
    page.wait_for_selector('.wm-tourbook-pdf-dialog:not([hidden])')
    page.wait_for_function("() => !/…/.test(document.querySelector('[data-role=cover-status]').textContent)", timeout=20000)


def test_dialog_preview_switch_disable_and_pdf(loaded, monkeypatch, tmp_path):
    fake = FakeCommons()
    monkeypatch.setattr(loaded.backend.module, 'COVER_IMAGE_DIR', tmp_path / 'covers')
    monkeypatch.setattr(ci, 'http_get', fake)
    page = loaded.page
    _open_dialog(page)
    page.wait_for_function("() => { const i = document.querySelector('[data-role=cover-img]'); return !i.hidden && i.complete && i.naturalWidth > 0; }")
    assert page.is_checked('[data-role=cover-use]')
    first = page.inner_text('[data-role=cover-credit]')
    assert 'Valley near the route' in first and 'CC BY-SA 4.0' in first and 'Wikimedia Commons' in first
    page.click('[data-role=cover-next]')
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
    # Reopening keeps the choice; the hook renders it from the local cache, offline.
    fake.fail = True
    _open_dialog(page)
    assert 'Lake on the route' in page.inner_text('[data-role=cover-credit]')
    page.click('[data-role=cover-use]')                               # photo off: route-map cover
    with page.expect_download(timeout=30000) as dl:
        page.click('.wm-tourbook-pdf-create')
    assert json.loads(page.evaluate("localStorage.getItem('wm_tourbook_cover_v1')")) == {list(saved)[0]: 'map'}
    r = page.evaluate("id => window.__WM_TOURBOOK_PDF__.render({ coverId: id, now: '2026-11-28T12:00:00Z' })", lake['id'])
    assert r['cover'] == {'id': lake['id'], 'source': 'Wikimedia Commons'}
    r = page.evaluate("() => window.__WM_TOURBOOK_PDF__.render({ now: '2026-11-28T12:00:00Z' })")
    assert r['cover'] is None
    assert loaded.errors == []


def test_no_photo_found_falls_back_to_the_route_map(loaded, monkeypatch, tmp_path):
    # The regression backend has no network: the search finds nothing.
    monkeypatch.setattr(loaded.backend.module, 'COVER_IMAGE_DIR', tmp_path / 'covers')
    page = loaded.page
    _open_dialog(page)
    assert page.inner_text('[data-role=cover-status]').startswith('No suitable photo')
    assert page.is_disabled('[data-role=cover-use]') and not page.is_checked('[data-role=cover-use]')
    with page.expect_download(timeout=30000) as dl:
        page.click('.wm-tourbook-pdf-create')
    path = tmp_path / 'map.pdf'
    dl.value.save_as(str(path))
    assert path.read_bytes()[:5] == b'%PDF-'
    assert page.evaluate("localStorage.getItem('wm_tourbook_cover_v1')") is None

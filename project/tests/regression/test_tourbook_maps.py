"""TourBook print maps: OpenTopoMap tiles (fake server here), cache, limits, endpoint.

No network: the tile server is replaced by a fake that answers PNG tiles and counts
requests and their concurrency.
"""
from __future__ import annotations

import io
import threading
import time

import pytest
from PIL import Image

import map_tiles as mt


def _png(color):
    buf = io.BytesIO()
    Image.new('RGB', (256, 256), color).save(buf, 'PNG')
    return buf.getvalue()


class _Resp:
    def __init__(self, content=b'', status=200):
        self.content, self.status_code = content, status


class FakeTiles:
    def __init__(self, fail=(), delay=0.0):
        self.urls, self.fail, self.delay = [], set(fail), delay
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def __call__(self, url):
        with self.lock:
            self.urls.append(url)
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            z, x, y = url.rsplit('/', 3)[-3:]
            y = y.split('.')[0]
            if (int(z), int(x), int(y)) in self.fail:
                return _Resp(status=503)
            return _Resp(_png(((int(x) * 40) % 256, (int(y) * 40) % 256, 120)))
        finally:
            with self.lock:
                self.active -= 1


def test_image_stitches_the_window_and_caches_every_tile(tmp_path):
    fake = FakeTiles()
    st = mt.TileStore(tmp_path / 'tiles', get=fake)
    # 600 x 300 px from pixel (868, 562): tiles x 3..5 and y 2..3 at zoom 4 (6 tiles).
    data, info = st.image(4, 3 * 256 + 100, 2 * 256 + 50, 600, 300)
    assert info == {'tiles': 6, 'missing': 0, 'attribution': mt.ATTRIBUTION}
    assert len(fake.urls) == 6 and all(u.startswith('https://') and '.tile.opentopomap.org/4/' in u for u in fake.urls)
    with Image.open(io.BytesIO(data)) as im:
        assert im.size == (600, 300) and im.format == 'JPEG'
        # Pixel (0, 0) comes from tile (3, 2): colour (120, 80, 120).
        r, g, b = im.getpixel((5, 5))
        assert abs(r - 120) < 12 and abs(g - 80) < 12 and abs(b - 120) < 12
    # Cached for good: the same window again needs no request.
    st.image(4, 3 * 256 + 100, 2 * 256 + 50, 600, 300)
    assert len(fake.urls) == 6
    assert (tmp_path / 'tiles' / '4' / '3' / '2.png').exists()


def test_requests_are_limited_and_failures_are_drawn_blank(tmp_path):
    fake = FakeTiles(fail={(5, 10, 10)}, delay=0.05)
    st = mt.TileStore(tmp_path / 'tiles', get=fake)
    data, info = st.image(5, 9 * 256, 9 * 256, 3 * 256, 3 * 256)
    assert info['tiles'] == 9 and info['missing'] == 1
    assert fake.peak <= mt.PARALLEL
    assert not (tmp_path / 'tiles' / '5' / '10' / '10.png').exists()    # a failure is not cached
    with pytest.raises(ValueError):
        st.image(12, 0, 0, 4096, 4096)                               # 289 tiles: refused
    with pytest.raises(ValueError):
        st.image(18, 0, 0, 512, 512)                                 # beyond the zoom range
    st_off = mt.TileStore(tmp_path / 'empty', get=FakeTiles(fail={(3, x, y) for x in range(8) for y in range(8)}))
    with pytest.raises(RuntimeError):
        st_off.image(3, 0, 0, 512, 512)


def test_endpoint(backend, monkeypatch, tmp_path):
    fake = FakeTiles()
    monkeypatch.setattr(backend.module, 'MAP_TILE_DIR', tmp_path / 'tiles')
    monkeypatch.setattr(mt, 'http_get', fake)
    c = backend.app.test_client()
    r = c.post('/api/map_image', json={'z': 6, 'x': 8000, 'y': 5000, 'w': 400, 'h': 300})
    assert r.status_code == 200 and r.mimetype == 'image/jpeg' and r.data[:3] == b'\xff\xd8\xff'
    assert r.headers['X-Map-Tiles'] == str(len(mt.tile_range(6, 8000, 5000, 400, 300))) and r.headers['X-Map-Missing'] == '0'
    assert c.post('/api/map_image', json={'z': 'x'}).status_code == 400
    assert c.post('/api/map_image', json={'z': 14, 'x': 0, 'y': 0, 'w': 4096, 'h': 4096}).status_code == 400
    monkeypatch.setattr(mt, 'http_get', lambda url: _Resp(status=503))
    assert c.post('/api/map_image', json={'z': 7, 'x': 100, 'y': 100, 'w': 300, 'h': 300}).status_code == 502

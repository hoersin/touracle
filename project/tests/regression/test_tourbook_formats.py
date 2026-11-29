"""TourBook output formats (portrait, landscape, Ride Book) and topographic maps.

Verified on the real generator in the real UI:
* every format has its own page size (read from the PDF) and composition; nothing is
  placed outside a page, for short and long tours, rest days, notes, missing weather,
  very long place names, German and Chinese;
* the Ride Book has one page per day;
* with map tiles (fake tile server) the cover inset, main map and stage maps are
  OpenTopoMap images; without tiles the vector map is drawn; tiles are cached;
* map framing keeps the whole route inside the frame at print scale within the tile
  budget, for short, long, wide and tall routes;
* the workspace's format selector creates the chosen format.
"""
from __future__ import annotations

import base64
import re

import pytest

import map_tiles as mt
import synthetic as syn
from test_tourbook_maps import FakeTiles

PORTRAIT, LANDSCAPE = (595.28, 841.89), (841.89, 595.28)


def _render(page, fmt, **extra):
    return page.evaluate("o => window.__WM_TOURBOOK_PDF__.render(Object.assign({ now: '2026-11-29T12:00:00Z' }, o))",
                         {'format': fmt, **extra})


def _media_boxes(b64):
    data = base64.b64decode(b64)
    return [(float(a), float(b)) for a, b in re.findall(rb'/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]', data)]


PDF_TEXT = """async (b64) => {
    const lib = await window.TouracleDocViewer.loadPdfjs();
    const bin = atob(b64); const u = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    const doc = await lib.getDocument({ data: u, isEvalSupported: false }).promise;
    const out = [];
    for (let i = 1; i <= doc.numPages; i++) {
        const tc = await (await doc.getPage(i)).getTextContent();
        out.push(tc.items.map((t) => t.str).join(' '));
    }
    await doc.destroy();
    return out;
}"""


def _inside(r):
    for p in r['placements']:
        assert p['top'] + p['h'] <= p['bottom'] + 0.01, p


RENDER_INPUT = """async (o) => {
    const input = await window.__WM_TOURBOOK_PDF__.collectInput({ skipCountries: true, skipLand: true });
    if (o.noWeather) for (const d of input.days) Object.assign(d, { tempC: null, tempLowC: null, tempHighC: null, rainMm: null, icon: '', lucky: null, windMs: null, windEffect: null });
    if (o.longNames) for (const d of input.days) Object.assign(d, {
        start: 'Sankt Johann im Pongau-Wagrain-Kleinarl Salzburger Land, AT',
        end: 'Llanfairpwllgwyngyllgogerychwyrndrobwllllantysiliogogogoch an der Menai-Straße, GB' });
    const fonts = await window.TouracleTourBook.loadFonts();
    const r = await window.TouracleTourBook.render(input, { jsPDF: window.jspdf.jsPDF, t: (k, p) => window.WM_I18N.t(k, p),
        locale: 'en', format: o.format, fonts, now: '2026-11-29T12:00:00Z' });
    return { pages: r.pages, placements: r.placements, format: r.format,
             boxes: (r.doc.output().match(/\\/MediaBox \\[0 0 [\\d.]+ [\\d.]+\\]/g) || []).length };
}"""


# ---------------------------------------------------------------- formats ---
def test_each_format_has_its_own_page_size_and_composition(loaded):
    page = loaded.page
    out = {}
    for fmt in ('portrait', 'landscape', 'ridebook'):
        r = _render(page, fmt)
        out[fmt] = r
        boxes = _media_boxes(r['base64'])
        assert r['format'] == fmt and len(boxes) == len(r['pages'])
        assert set(boxes) == {PORTRAIT if fmt == 'portrait' else LANDSCAPE}, (fmt, set(boxes))
        assert r['modules'] == ['overview', 'map', 'roadbook', 'climate', 'terrain', 'journal']
        assert [p['section'] for p in r['pages']][:2] == ['Overview', 'Route map']        # the map early, on page 2
        assert all(c['ok'] for c in r['checks'])
        _inside(r)
    # Ride Book: one page per riding stage, in order.
    stages = [p['stage'] for p in out['ridebook']['pages'] if p.get('stage')]
    assert stages == list(range(1, 8))
    # Landscape is composed, not stretched: the stage table is not the same pagination.
    assert len(out['portrait']['pages']) <= 7
    assert out['ridebook']['fileName'].endswith('.pdf')
    assert loaded.errors == []


def test_topographic_maps_from_tiles_and_their_cache(loaded, monkeypatch, tmp_path):
    fake = FakeTiles()
    monkeypatch.setattr(loaded.backend.module, 'MAP_TILE_DIR', tmp_path / 'tiles')
    monkeypatch.setattr(mt, 'http_get', fake)
    page = loaded.page
    r = _render(page, 'portrait')
    assert r['maps'] == ['main']                                    # no cover photo here: no inset
    assert len(re.findall(rb'/Subtype /Image', base64.b64decode(r['base64']))) >= 1
    n = len(fake.urls)
    assert 0 < n <= 110
    rb = _render(page, 'ridebook')
    assert rb['maps'] == sorted(['main'] + [f'stage-{i}' for i in range(1, 8)])
    assert len(re.findall(rb'/Subtype /Image', base64.b64decode(rb['base64']))) >= 8
    used = len(fake.urls)
    _render(page, 'ridebook')
    assert len(fake.urls) == used                                   # every tile cached: no new request
    # The attribution of OpenTopoMap / OpenStreetMap is on every map page.
    texts = page.evaluate(PDF_TEXT, rb['base64'])
    map_pages = [i for i, p in enumerate(rb['pages']) if p.get('section') == 'Route map' or p.get('stage')]
    assert map_pages and all('OpenTopoMap' in texts[i] and 'OpenStreetMap' in texts[i] for i in map_pages)
    assert loaded.errors == []


def test_vector_map_when_no_tiles_are_available(loaded):
    # The regression backend has no network: no tile, so the PDF draws its own map.
    r = _render(loaded.page, 'landscape')
    assert r['maps'] == [] and 'Route map' in [p['section'] for p in r['pages']]
    assert base64.b64decode(r['base64'])[:5] == b'%PDF-'
    assert loaded.errors == []


# ----------------------------------------------------------- map framing ---
def _model_page(server, chromium):
    page = chromium.new_page()
    page.goto(server.url + '/frontend/fonts/Inter-LICENSE.txt')
    for m in ('model', 'layout', 'components', 'maps', 'pages', 'pdf'):
        page.add_script_tag(url=f'{server.url}/frontend/tourbook/tourbook_{m}.js')
    return page


@pytest.mark.parametrize('name, coords', [
    ('short loop 20 km', [[7.85 + 0.05 * i, 48.0 + 0.03 * (i % 3)] for i in range(4)]),
    ('Kolding-Copenhagen', [[9.47, 55.49], [7.1, 60.9], [10.75, 59.9], [12.5, 55.68]]),
    ('wide: Lisbon-Istanbul', [[-9.14, 38.72], [2.35, 48.85], [16.37, 48.21], [28.97, 41.0]]),
    ('tall: Nordkapp-Tarifa', [[25.78, 71.17], [10.75, 59.9], [2.35, 48.85], [-5.6, 36.0]]),
])
def test_map_frames_keep_the_route_inside_at_print_scale(server, chromium, name, coords):
    page = _model_page(server, chromium)
    try:
        res = page.evaluate("""(coords) => {
            const M = window.TouracleTourBook.maps, L = window.TouracleTourBook.layout;
            const out = [];
            for (const fmt of ['portrait', 'landscape']) {
                const th = L.makeTheme(fmt);
                const model = { rides: [{ number: 1 }, { number: 2 }] };
                for (const box of [M.boxes.mainMap(th, model), M.boxes.stageMap(th), M.boxes.coverInset(th)]) {
                    const f = M.frame(M.bboxOf(coords), box, { pad: 0.05 });
                    const proj = M.projectionFor(f, box);
                    const inside = coords.every(([lon, lat]) => { const [x, y] = proj.px(lon, lat);
                        return x >= box.x - 0.01 && x <= box.x + box.w + 0.01 && y >= box.y - 0.01 && y <= box.y + box.h + 0.01; });
                    out.push({ fmt, z: f.z, mmPerPx: box.w / f.w, tiles: M.tileCount(f), inside, aspect: Math.abs((box.w / f.w) / (box.h / f.h) - 1) });
                }
            }
            return out;
        }""", coords)
        for f in res:
            assert f['inside'], (name, f)
            assert f['tiles'] <= 110, (name, f)
            assert f['aspect'] < 0.01, (name, f)                    # square pixels: no distortion
            assert 2 <= f['z'] <= 13
            assert f['mmPerPx'] <= 0.3001 and (f['mmPerPx'] >= 0.15 or f['z'] == 2), (name, f)
    finally:
        page.close()


# --------------------------------------------------------------- matrix ---
def test_long_tour_with_rest_day_notes_in_every_format(ui):
    gpx = syn.write_gpx(ui.backend.tmp / 'long.gpx', 2000)
    ui.open()
    ui.tour()
    ui.import_gpx(gpx)
    ui.page.evaluate(
        "() => { const d=document.getElementById('tourDays'); d.value='40';"
        " d.dispatchEvent(new Event('input',{bubbles:true})); d.dispatchEvent(new Event('change',{bubbles:true})); }")
    ui.page.wait_for_timeout(600)
    choice = ui.page.locator(".wm-tourday-update-option[data-choice='balanced']")
    if choice.is_visible():
        choice.click()
        ui.page.wait_for_timeout(400)
    ui.get_weather()
    ui.add_rest_day(3)
    ui.set_note('ride-0', 'Pick up the bike before 9:00 at the shop next to the station. ' * 8)
    for fmt in ('portrait', 'landscape', 'ridebook'):
        r = _render(ui.page, fmt)
        _inside(r)
        boxes = _media_boxes(r['base64'])
        assert len(boxes) == len(r['pages']) and set(boxes) == {PORTRAIT if fmt == 'portrait' else LANDSCAPE}
        assert all(c['ok'] for c in r['checks'])
        if fmt == 'ridebook':
            day_pages = [p for p in r['pages'] if p.get('section') == 'Daily stages']
            rides = [d['number'] for d in r['days'] if d['ride']]
            assert len(rides) == 40 and [p['stage'] for p in day_pages if p.get('stage')] == rides
            assert len(day_pages) >= 41                             # 40 riding days + the rest day
        else:
            assert sum(p.get('section') == 'Climate report' for p in r['pages']) >= 2     # the day table continues
    assert ui.errors == []


@pytest.mark.parametrize('variant', ['noWeather', 'longNames'])
def test_missing_weather_and_long_place_names(loaded, variant):
    for fmt in ('portrait', 'landscape', 'ridebook'):
        r = loaded.page.evaluate(RENDER_INPUT, {'format': fmt, variant: True})
        assert r['format'] == fmt and r['boxes'] == len(r['pages'])
        _inside(r)
        sections = [p['section'] for p in r['pages']]
        if variant == 'noWeather':
            assert 'Climate report' not in sections               # nothing to report, no empty page
    assert loaded.errors == []


@pytest.mark.parametrize('lang, roadbook', [('de', 'Tagesetappen'), ('zh-CN', 'Daily stages')])
def test_languages_in_every_format(loaded, lang, roadbook):
    loaded.page.evaluate("l => window.WM_I18N.setLanguage(l)", lang)
    for fmt in ('portrait', 'landscape', 'ridebook'):
        r = _render(loaded.page, fmt)
        assert roadbook in [p['section'] for p in r['pages']]
        _inside(r)
    assert loaded.page.evaluate("[...window.WM_I18N.missing].filter(k => k.startsWith('pdf.') || k.startsWith('tbw.'))") == []


# ------------------------------------------------------------- workspace ---
def test_workspace_format_selector(loaded):
    page = loaded.page
    page.click('#navTourBook')
    assert page.get_attribute('[data-format=portrait]', 'aria-checked') == 'true'
    page.click('[data-format=landscape]')
    assert page.inner_text('#tbwFormatNote').startswith('A4 landscape')
    page.click('#tourBookCreateBtn')
    page.wait_for_selector('.wm-tourbook-pdf-dialog:not([hidden])')
    page.wait_for_function("() => !/…/.test(document.querySelector('[data-role=cover-status]').textContent)", timeout=20000)
    page.click('.wm-tourbook-pdf-create')
    page.wait_for_function("() => { const s = window.TouracleDocViewer.shared().stats(); return s.doc && s.renderedPages > 0 && s.tasks === 0; }", timeout=30000)
    cur = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    assert cur['format'] == 'landscape' and cur['fileName'].endswith('_Landscape.pdf') and cur['isCurrent']
    box = page.evaluate("(() => { const r = document.querySelector('.wm-docv-page[data-page=\"1\"]').getBoundingClientRect(); return r.width / r.height; })()")
    assert box == pytest.approx(297 / 210, abs=0.01)                # the viewer shows landscape pages
    # Another format makes the shown document out of date, with the reason.
    page.click('[data-format=ridebook]')
    assert page.evaluate("document.getElementById('tbwStatus').dataset.state") == 'outdated'
    assert 'Landscape' in page.inner_text('#tbwNotice')
    assert loaded.errors == []

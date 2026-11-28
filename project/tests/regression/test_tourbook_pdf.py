"""TourBook PDF: the modular generator (frontend/tourbook/*) through the real UI.

What is verified:
* the export dialog lists the sections, remembers the choice and downloads a real PDF;
* the PDF is built from the TourBook values (one TourBook, no second model): stage
  distances add up to the route length, stage ascents add up to the route's ascent
  (the rise across a stage boundary is no longer dropped), cumulative values agree;
* pagination: every placed block stays inside the page for 1, 7 and 40 riding days,
  with rest days and long notes; output is deterministic;
* the Chinese UI exports in English (font limitation), other languages localise;
* Excel / CSV exports keep their columns;
* /api/land_mask and the water-crossing / climb detection of the model.
"""
from __future__ import annotations

import base64
import csv
import io

import pytest

import synthetic as syn


def _render(ui, sections=None):
    return ui.page.evaluate(
        "s => window.__WM_TOURBOOK_PDF__.render({ sections: s || undefined, now: '2026-11-28T12:00:00Z' })", sections)


def _assert_inside_pages(result):
    assert result['placements'], 'flow placed nothing'
    for p in result['placements']:
        assert p['top'] >= 15 - 1e-6, p
        assert p['top'] + p['h'] <= p['bottom'] + 0.01, p


def _load(ui, km, days):
    """Import a synthetic route, set the number of ride days (balanced plan), load weather."""
    gpx = syn.write_gpx(ui.backend.tmp / f'tour{km}.gpx', km)
    ui.open()
    ui.tour()
    ui.import_gpx(gpx)
    ui.page.evaluate(
        "n => { const d=document.getElementById('tourDays'); d.value=String(n);"
        " d.dispatchEvent(new Event('input',{bubbles:true})); d.dispatchEvent(new Event('change',{bubbles:true})); }", days)
    ui.page.wait_for_timeout(600)
    choice = ui.page.locator(".wm-tourday-update-option[data-choice='balanced']")
    if choice.is_visible():
        choice.click()
        ui.page.wait_for_timeout(400)
    ui.get_weather()
    n = ui.page.evaluate("window.__WM_TOURBOOK_PDF__.collectInput({ skipCountries: true, skipLand: true }).then(i => i.days.filter(d => d.type === 'ride').length)")
    assert n == days
    return gpx


# ------------------------------------------------------------------- UI flow ---
def test_dialog_lists_sections_remembers_choice_and_downloads_pdf(loaded):
    page = loaded.page
    page.evaluate("document.getElementById('tourPlanExportPdfBtn').click()")
    page.wait_for_selector('.wm-tourbook-pdf-dialog:not([hidden])')
    ids = page.evaluate("[...document.querySelectorAll('.wm-tourbook-pdf-section input')].map(b => [b.value, b.checked])")
    assert ids == [[s, True] for s in ('overview', 'roadbook', 'map', 'climate', 'terrain', 'journal')]
    # Untick the journal; the choice is stored for the next export.
    page.click(".wm-tourbook-pdf-section input[value='journal']")
    with page.expect_download(timeout=30000) as dl:
        page.click('.wm-tourbook-pdf-create')
    path = loaded.backend.tmp / 'out.pdf'
    dl.value.save_as(str(path))
    data = path.read_bytes()
    assert data[:5] == b'%PDF-' and len(data) > 20000
    assert dl.value.suggested_filename.endswith('.pdf')
    stored = page.evaluate("JSON.parse(localStorage.getItem('wm_tourbook_pdf_sections_v1'))")
    assert stored == ['overview', 'roadbook', 'map', 'climate', 'terrain']
    assert loaded.errors == []


def test_pdf_is_built_from_the_tourbook_and_checks_pass(loaded):
    r = _render(loaded)
    assert r['modules'] == ['overview', 'roadbook', 'map', 'climate', 'terrain', 'journal']
    sections = [p.get('section') for p in r['pages']]
    assert sections[0] == 'Overview' and sections[-1] == 'Travel journal' and 'Daily stages' in sections
    assert {c['key']: c['ok'] for c in r['checks']} == {
        'distance_matches_route': True, 'gain_matches_route': True,
        'cumulative_consistent': True, 'stages_contiguous': True}
    # The same days as the TourBook cards: 7 ride days of 60 km.
    rides = [d for d in r['days'] if d['ride']]
    assert len(rides) == 7 and all(abs(d['distanceKm'] - 60) < 0.2 for d in rides)
    assert r['totals']['waterKm'] == 0 and r['water'] == []          # inland route
    _assert_inside_pages(r)
    assert base64.b64decode(r['base64'])[:5] == b'%PDF-'


def test_stage_ascent_adds_up_to_the_route_ascent(ui):
    # 431 km in 7 days: stage ends fall between the 1 km samples, on the sine's slopes.
    _load(ui, 431, 7)
    inp = ui.page.evaluate("window.__WM_TOURBOOK_PDF__.collectInput({ skipCountries: true, skipLand: true })")
    gains = [d['gainM'] for d in inp['days'] if d['type'] == 'ride']
    assert len(gains) == 7
    assert inp['routeAscentM'] and inp['routeAscentM'] > 1000
    # Whole metres per stage: at most 0.5 m rounding each.
    assert abs(sum(gains) - inp['routeAscentM']) <= 0.5 * len(gains) + 0.01, (gains, inp['routeAscentM'])
    cum = 0
    for d in inp['days']:
        cum += d['gainM']
        assert abs(d['cumulativeGainM'] - cum) < 1e-6


def test_section_choice_limits_the_document(loaded):
    r = _render(loaded, ['roadbook'])
    assert r['modules'] == ['roadbook']
    assert {p['section'] for p in r['pages']} == {'Daily stages'}


def test_long_tour_with_rest_day_and_notes_paginates_cleanly(ui):
    _load(ui, 2000, 40)
    ui.add_rest_day(3)
    ui.set_note('ride-0', 'Pick up the bike before 9:00. ' * 12)
    r = _render(ui)
    rides = [d for d in r['days'] if d['ride']]
    rests = [d for d in r['days'] if not d['ride']]
    assert len(rides) == 40 and len(rests) == 1
    assert rides[0]['notes'].startswith('Pick up the bike')
    roadbook_pages = [p for p in r['pages'] if p.get('section') == 'Daily stages']
    assert len(roadbook_pages) >= 4
    _assert_inside_pages(r)
    assert {c['key']: c['ok'] for c in r['checks']}['cumulative_consistent'] is True


def test_one_day_tour(ui):
    _load(ui, 80, 1)
    r = _render(ui)
    assert [d['ride'] for d in r['days']] == [True]
    _assert_inside_pages(r)
    assert all(c['ok'] for c in r['checks'])


def test_output_is_deterministic(loaded):
    a, b = _render(loaded), _render(loaded)
    assert a['base64'] == b['base64']


# --------------------------------------------------------------- languages ---
@pytest.mark.parametrize('lang, overview, roadbook', [
    ('de', 'Überblick', 'Tagesetappen'), ('fr', 'Vue d’ensemble', 'Étapes du jour'),
    ('es', 'Resumen', 'Etapas diarias'), ('zh-CN', 'Overview', 'Daily stages'),
])
def test_languages(loaded, lang, overview, roadbook):
    loaded.page.evaluate("l => window.WM_I18N.setLanguage(l)", lang)
    r = _render(loaded)
    sections = [p.get('section') for p in r['pages']]
    assert sections[0] == overview and roadbook in sections          # zh-CN falls back to English
    assert loaded.page.evaluate("[...window.WM_I18N.missing].filter(k => k.includes('pdf.'))") == []


def test_chinese_ui_explains_the_english_pdf(loaded):
    loaded.page.evaluate("window.WM_I18N.setLanguage('zh-CN')")
    loaded.page.evaluate("document.getElementById('tourPlanExportPdfBtn').click()")
    loaded.page.wait_for_selector('.wm-tourbook-pdf-dialog:not([hidden])')
    assert loaded.page.evaluate("!document.querySelector('.wm-tourbook-pdf-dialog [data-role=note]').hidden")
    assert loaded.page.inner_text('.wm-tourbook-pdf-create') == '生成 PDF'


# ---------------------------------------------------------- other exports ---
def test_csv_export_keeps_its_columns(loaded):
    page = loaded.page
    with page.expect_download(timeout=30000) as dl:
        page.evaluate("document.getElementById('prefsExportTourCsv').click()")
    path = loaded.backend.tmp / 'days.csv'
    dl.value.save_as(str(path))
    rows = list(csv.reader(io.StringIO(path.read_text(encoding='utf-8-sig'))))
    assert rows[0] == ['Day', 'Date', 'Stage', 'Distance (km)', 'Cum. Distance (km)', 'Elevation (hm)',
                       'Cum. Elevation (hm)', 'Temperature (°C)', 'Rain (mm)', 'Notes']
    assert len(rows) == 8 and rows[1][0] == '1' and rows[7][4] == '420'


# ----------------------------------------------------------------- backend ---
def test_land_mask_endpoint(backend):
    c = backend.app.test_client()
    pts = [[48.0, 7.85], [57.8, 9.6], [40.42, -3.70], [40.0, -30.0]]   # Freiburg, Skagerrak, Madrid, Atlantic
    r = c.post('/api/land_mask', json={'points': pts})
    assert r.status_code == 200
    assert r.get_json()['land'] == [True, False, True, False]
    assert c.post('/api/land_mask', json={'points': [[95, 0]]}).status_code == 400
    assert c.post('/api/land_mask', json={'points': 'x'}).status_code == 400
    assert c.post('/api/land_mask', json={'points': [[0, 0]] * 8001}).status_code == 400


# ------------------------------------------------------------- pure model ---
def _model_page(server, chromium):
    page = chromium.new_page()
    page.goto(server.url + '/frontend/fonts/Inter-LICENSE.txt')
    for m in ('model', 'layout', 'components', 'pages', 'pdf'):
        page.add_script_tag(url=f'{server.url}/frontend/tourbook/tourbook_{m}.js')
    return page


def test_water_crossings_need_open_water_and_merge_short_gaps(server, chromium):
    page = _model_page(server, chromium)
    try:
        res = page.evaluate("""() => {
            const M = window.TouracleTourBook.model;
            const L = (n, v) => new Array(n).fill(v);
            // 0.5 km steps: 10 km land, 8 km water (open), 1 km land (pier), 3 km water, 10 km land,
            // then 4 km water along a beach (land on one side: not open).
            const land = [...L(20, true), ...L(16, false), ...L(2, true), ...L(6, false), ...L(20, true), ...L(8, false), ...L(10, true)];
            const open = land.map((v, i) => !v && i < 64);
            return M.detectWaterCrossings(null, { stepKm: 0.5, land, open }, { minKm: 2 });
        }""")
        assert len(res) == 1
        assert res[0]['fromKm'] == pytest.approx(9.75) and res[0]['toKm'] == pytest.approx(21.75)
    finally:
        page.close()


def test_climbs_and_place_labels(server, chromium):
    page = _model_page(server, chromium)
    try:
        res = page.evaluate("""() => {
            const M = window.TouracleTourBook.model;
            // 20 km flat, a 10 km climb of 500 m, 5 km descent, 20 km flat.
            const x = [], y = [];
            for (let k = 0; k <= 55; k += 0.1) {
              x.push(k);
              y.push(k < 20 ? 100 : k < 30 ? 100 + (k - 20) * 50 : k < 35 ? 600 - (k - 30) * 100 : 100);
            }
            const s = M.resample(x, y, 0.1);
            return { climbs: M.detectClimbs(s), coord: M.parsePlace('60.370, 7.491'), named: M.parsePlace('Larvik, NO'),
                     paren: M.parsePlace('Larvik (NO)') };
        }""")
        assert len(res['climbs']) == 1
        c = res['climbs'][0]
        assert c['gainM'] == pytest.approx(500, abs=25) and c['avgGradePct'] == pytest.approx(5, abs=0.4)
        assert res['coord']['isCoordinate'] and res['coord']['lat'] == pytest.approx(60.37)
        assert res['named']['name'] == 'Larvik' and res['named']['country'] == 'NO'
        assert res['paren']['name'] == 'Larvik' and res['paren']['country'] == 'NO'
    finally:
        page.close()

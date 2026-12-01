"""TourBook workspace: the primary navigation tab "TourBook" (Explore | Tour Planning | TourBook).

The whole workflow through the real UI: open the TourBook tab -> create the TourBook with the
existing options dialog -> the PDF in the embedded viewer (frontend/viewer/doc_viewer.js,
PDF.js bundled locally) without any download; navigation, thumbnails, zoom, fit, full screen,
print, download; Excel / CSV; editions (presets); back to Tour Planning with the tour intact;
reopening without regeneration, new versions, outdated documents, repeated visits without
leaked resources, languages, the fallback, long tours and smaller windows.
"""
from __future__ import annotations

import csv
import io

import pytest

import synthetic as syn

STATS = "window.TouracleDocViewer.shared().stats()"


def _stats(page):
    return page.evaluate(STATS)


def _wait_rendered(page, n=1):
    page.wait_for_function(
        f"() => {{ const s = {STATS}; return s.open && s.doc && s.pages > 0 && s.renderedPages >= {n} && s.tasks === 0 && s.stalePages === 0; }}",
        timeout=30000)


def _create_from_dialog(page, untick=()):
    page.wait_for_selector('.wm-tourbook-pdf-dialog:not([hidden])')
    page.wait_for_function("() => !/…/.test(document.querySelector('[data-role=cover-status]').textContent)", timeout=20000)
    for sec in untick:
        page.click(f".wm-tourbook-pdf-section input[value='{sec}']")
    page.click('.wm-tourbook-pdf-create')


def _workspace(page):
    page.click('#navTourBook')
    page.wait_for_selector('#tourBookWorkspace', state='visible')


def _create(page, untick=()):
    """TourBook tab -> Create TourBook… -> dialog -> the document in the workspace."""
    _workspace(page)
    page.click('#tourBookCreateBtn')
    _create_from_dialog(page, untick)
    _wait_rendered(page)


def _no_downloads(page):
    seen = []
    page.on('download', lambda d: seen.append(d.suggested_filename))
    return seen


def _page_box(page, n):
    return page.evaluate(f"""() => {{ const el = document.querySelector('.wm-docv-page[data-page="{n}"]');
        const r = el.getBoundingClientRect(); return {{ w: r.width, h: r.height }}; }}""")


def _canvas_ink(page, n):
    """Share of non-white pixels on the rendered canvas of page n."""
    return page.evaluate(f"""() => {{
        const c = document.querySelector('.wm-docv-page[data-page="{n}"] canvas');
        if (!c) return -1;
        const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
        let ink = 0;
        for (let i = 0; i < d.length; i += 4 * 7) if (d[i] < 235 || d[i + 1] < 235 || d[i + 2] < 235) ink++;
        return ink / (d.length / (4 * 7));
    }}""")


def _tour_state(page):
    """What Tour Planning shows and keeps: cards, dates, the stored plan."""
    return page.evaluate("""() => ({
        cards: [...document.querySelectorAll('#roadbookList article.wm-roadbook-card')].map(c => c.dataset.dayKey + '|' + c.querySelector('.wm-roadbook-card-row2').textContent.trim()),
        start: document.getElementById('startDate').value, days: document.getElementById('tourDays').value,
        title: document.getElementById('tourProjectTitle').textContent,
        plan: localStorage.getItem('wm_tour_plan_store_v1') })""")


# ----------------------------------------------------------- navigation -------
def test_tourbook_is_a_primary_tab_with_its_own_workspace(loaded):
    page = loaded.page
    assert page.evaluate("[...document.querySelectorAll('#modeNav [role=tab]')].map(b => b.id)") == ['navClimate', 'navTour', 'navTourBook']
    before = _tour_state(page)
    streams = loaded.stream_count()
    _workspace(page)
    assert page.get_attribute('#navTourBook', 'aria-selected') == 'true' and page.get_attribute('#navTour', 'aria-selected') == 'false'
    assert page.evaluate("document.body.dataset.mode") == 'tour'           # Tour Planning stays alive underneath
    # The sidebar shows the TourBook, not Tour Planning; the main area shows the document area.
    assert page.is_visible('#wmZoneTourBook') and not page.is_visible('#wmZonePrimary') and not page.is_visible('#wmZoneContext')
    box = page.evaluate("(() => { const r = document.getElementById('tourBookWorkspace').getBoundingClientRect(), s = document.getElementById('wmSidebar').getBoundingClientRect(); return [r.left, s.right, r.right, innerWidth]; })()")
    assert abs(box[0] - box[1]) <= 1 and box[2] == box[3]
    # Nothing created yet: an empty state with the action.
    assert page.is_visible('#tbwEmpty') and page.inner_text('#tbwEmpty [data-role=action]') == 'Create TourBook…'
    assert page.inner_text('#tbwStatus') == 'Not created yet'
    assert page.is_disabled('#tourBookPrintBtn') and not page.is_disabled('#tourPlanExportPdfBtn')
    # Back to Tour Planning: nothing reloaded, nothing changed, the weather status still says done.
    status = page.inner_text('#sseStatus')
    page.click('#navTour')
    page.wait_for_timeout(300)
    assert page.is_visible('#wmZonePrimary') and not page.is_visible('#tourBookWorkspace')
    assert _tour_state(page) == before and loaded.stream_count() == streams
    assert page.inner_text('#sseStatus') == status and status.startswith('Stream: done')
    # The panel button opens the workspace too; the Stages toggle still toggles the panel.
    page.click('#tourBookReadBtn')
    assert page.evaluate("document.body.dataset.workspace") == 'tourbook'
    page.click('#navTour')
    assert page.inner_text('#tourBookShowBtn') == 'Stages'
    assert loaded.errors == []


def test_create_view_and_return_without_download(loaded):
    page = loaded.page
    downloads = _no_downloads(page)
    before = _tour_state(page)
    count = page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()")
    _create(page)
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == count + 1
    cur = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    s = _stats(page)
    assert s['pages'] == cur['pages'] >= 6 and s['current'] == 1 and s['mode'] == 'page-fit'
    assert page.is_visible('.wm-docv.is-embedded') and not page.is_visible('.wm-docv-back') and not page.is_visible('#tbwEmpty')
    assert page.text_content('.wm-docv-kicker') == 'TourBook'
    assert _canvas_ink(page, 1) > 0.05
    box = _page_box(page, 1)
    assert box['h'] / box['w'] == pytest.approx(297 / 210, abs=0.01)
    # Sidebar: up to date, contents, the actions enabled.
    assert page.inner_text('#tbwStatus').startswith('Up to date') and f"{cur['pages']} pages" in page.inner_text('#tbwStatus')
    assert page.inner_text('#tourBookCreateBtn') == 'New version…'
    assert not page.is_disabled('#tourBookPrintBtn')
    assert page.evaluate("[...document.querySelectorAll('#tbwContents li')].map(l => l.dataset.section)") == \
        ['overview', 'map', 'roadbook', 'climate', 'terrain', 'journal']
    # Back to Tour Planning: the viewer releases its resources, the tour is unchanged.
    page.click('#navTour')
    s = _stats(page)
    assert s['doc'] is False and s['url'] is False and s['canvases'] == 0
    assert _tour_state(page) == before
    # Back to the TourBook: the same document, no regeneration.
    _workspace(page)
    _wait_rendered(page)
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == count + 1
    assert downloads == [] and loaded.errors == []


def test_navigation_thumbnails_zoom_and_fit(loaded):
    page = loaded.page
    _create(page)
    n = _stats(page)['pages']
    page.click('.wm-docv-btn[data-act=next]')
    assert _stats(page)['current'] == 2 and page.input_value('[data-role=page]') == '2'
    page.keyboard.press('ArrowRight')
    assert _stats(page)['current'] == 3
    page.keyboard.press('ArrowLeft')
    assert _stats(page)['current'] == 2
    page.fill('[data-role=page]', '5')
    page.press('[data-role=page]', 'Enter')
    assert _stats(page)['current'] == 5
    page.click('.wm-docv-stage')
    page.keyboard.press('End')
    assert _stats(page)['current'] == n and page.is_disabled('.wm-docv-btn[data-act=next]')
    page.keyboard.press('Home')
    assert _stats(page)['current'] == 1
    # Keys typed in the Tour Planning sidebar are not the viewer's.
    page.focus('#tourBookCreateBtn')
    page.keyboard.press('End')
    assert _stats(page)['current'] == 1
    assert page.locator('.wm-docv-thumb').count() == n
    page.wait_for_function("() => document.querySelectorAll('.wm-docv-thumb canvas').length >= 3", timeout=20000)
    page.click('.wm-docv-thumb[data-page="4"]')
    assert _stats(page)['current'] == 4
    assert page.get_attribute('.wm-docv-thumb[data-page="4"]', 'aria-current') == 'page'
    _wait_rendered(page)
    assert _canvas_ink(page, 4) > 0.01
    page.evaluate("() => { const s = document.querySelector('.wm-docv-stage'); s.scrollTop = document.querySelector('.wm-docv-page[data-page=\"2\"]').offsetTop + 30; }")
    page.wait_for_function(f"() => {STATS}.current === 2")
    page.click('.wm-docv-btn[data-act=thumbs]')
    assert not page.is_visible('.wm-docv-thumbs')
    page.click('.wm-docv-btn[data-act=thumbs]')
    fit = _stats(page)['zoom']
    w0 = _page_box(page, 2)['w']
    page.click('.wm-docv-btn[data-act=zoomIn]')
    page.click('.wm-docv-btn[data-act=zoomIn]')
    s = _stats(page)
    assert s['zoom'] > fit and s['mode'] == 'custom' and s['current'] == 2
    box = _page_box(page, 2)
    assert box['w'] > w0 and box['h'] / box['w'] == pytest.approx(297 / 210, abs=0.01)
    _wait_rendered(page)
    assert page.evaluate("document.querySelector('.wm-docv-page[data-page=\"2\"] canvas').width") >= round(box['w']) - 2
    page.click('.wm-docv-btn[data-act=fitWidth]')
    inner = page.evaluate("""(() => { const st = document.querySelector('.wm-docv-stage'), pg = document.querySelector('.wm-docv-pages');
        const cs = getComputedStyle(pg); return st.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight); })()""")
    assert _stats(page)['mode'] == 'page-width' and _page_box(page, 2)['w'] == pytest.approx(inner, abs=4)
    page.click('.wm-docv-btn[data-act=fitPage]')
    assert _stats(page)['zoom'] == pytest.approx(fit, abs=0.002)
    assert loaded.errors == []


def test_fullscreen_print_download_and_data_exports(loaded):
    page = loaded.page
    _create(page)
    page.click('.wm-docv-btn[data-act=fullscreen]')
    page.wait_for_function("() => document.fullscreenElement === document.querySelector('.wm-docv')")
    page.click('.wm-docv-btn[data-act=fullscreen]')
    page.wait_for_function("() => !document.fullscreenElement")
    # Print from the sidebar: the test browser has no PDF viewer -> 200 dpi pages, alone in print media.
    page.evaluate("() => { window.__printed = []; window.TouracleDocViewer.setPrintHook((el, how) => window.__printed.push(how)); }")
    page.click('#tourBookPrintBtn')
    page.wait_for_function("() => window.__printed.length === 1", timeout=30000)
    n = _stats(page)['pages']
    assert page.evaluate("document.querySelectorAll('.wm-docv-print img').length") == n
    page.emulate_media(media='print')
    visible = page.evaluate("""() => [...document.body.children].filter(e => getComputedStyle(e).display !== 'none').map(e => e.className)""")
    assert visible == ['wm-docv-print']
    page.emulate_media(media='screen')
    page.evaluate("window.dispatchEvent(new Event('afterprint')); window.TouracleDocViewer.setPrintHook(null)")
    assert page.evaluate("document.querySelectorAll('.wm-docv-print').length") == 0
    chosen = page.evaluate("""() => {
        const v = window.TouracleDocViewer.shared(), frame = v._printFrame, out = [];
        v._printFrame = () => out.push('frame');
        Object.defineProperty(navigator, 'pdfViewerEnabled', { configurable: true, get: () => true });
        v.print();
        Object.defineProperty(navigator, 'pdfViewerEnabled', { configurable: true, get: () => false });
        v._printFrame = frame;
        return out; }""")
    assert chosen == ['frame']
    # Download PDF (sidebar and viewer): the displayed document, no regeneration.
    count = page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()")
    cur = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    for selector in ('#tourPlanExportPdfBtn', '.wm-docv-btn[data-act=download]'):
        with page.expect_download(timeout=15000) as dl:
            page.click(selector)
        path = loaded.backend.tmp / 'tb.pdf'
        dl.value.save_as(str(path))
        assert dl.value.suggested_filename == cur['fileName'] and len(path.read_bytes()) == cur['size']
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == count
    # Tour data: CSV with its columns; XLSX needs the CDN library the test browser does not load.
    with page.expect_download(timeout=15000) as dl:
        page.click('#prefsExportTourCsv')
    path = loaded.backend.tmp / 'days.csv'
    dl.value.save_as(str(path))
    rows = list(csv.reader(io.StringIO(path.read_text(encoding='utf-8-sig'))))
    assert rows[0][:4] == ['Day', 'Date', 'Stage', 'Distance (km)'] and len(rows) == 8
    assert page.is_visible('#tourPlanExportExcelBtn') and not page.is_disabled('#tourPlanExportExcelBtn')
    assert loaded.errors == []


def test_editions_set_the_contents(loaded):
    page = loaded.page
    _workspace(page)
    assert page.get_attribute('[data-preset=travel]', 'aria-checked') == 'true'       # default: everything
    page.click('[data-preset=compact]')
    assert page.get_attribute('[data-preset=compact]', 'aria-checked') == 'true'
    assert page.evaluate("[...document.querySelectorAll('#tbwContents li:not(.is-off)')].map(l => l.dataset.section)") == \
        ['overview', 'map', 'roadbook']
    assert page.inner_text('#tbwPresetNote').startswith('Overview, daily stages and route map')
    # The dialog starts from the edition; its checkboxes fine-tune it ("Custom").
    page.click('#tourBookCreateBtn')
    page.wait_for_selector('.wm-tourbook-pdf-dialog:not([hidden])')
    ticked = page.evaluate("[...document.querySelectorAll('.wm-tourbook-pdf-section input:checked')].map(b => b.value)")
    assert ticked == ['overview', 'map', 'roadbook']
    page.click(".wm-tourbook-pdf-section input[value='climate']")
    _create_from_dialog(page)
    _wait_rendered(page)
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.current().sections") == ['overview', 'map', 'roadbook', 'climate']
    assert page.locator('#tbwPreset [aria-checked=true]').count() == 0
    assert page.inner_text('#tbwPresetNote').startswith('Your own selection')
    page.click('[data-preset=standard]')
    assert page.evaluate("JSON.parse(localStorage.getItem('wm_tourbook_pdf_sections_v1'))") == \
        ['overview', 'map', 'roadbook', 'climate', 'terrain']
    assert loaded.errors == []


def test_new_version_replaces_the_document_and_no_leaks(loaded):
    page = loaded.page
    downloads = _no_downloads(page)
    _create(page)
    first = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    count = page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()")
    cdp = page.context.new_cdp_session(page)
    cdp.send('Performance.enable')

    def heap():
        cdp.send('HeapProfiler.collectGarbage')
        return next(m['value'] for m in cdp.send('Performance.getMetrics')['metrics'] if m['name'] == 'JSHeapUsedSize')

    page.click('#navTour')
    h0 = heap()
    for _ in range(10):
        _workspace(page)
        _wait_rendered(page)
        page.click('#navTour')
    h1 = heap()
    s = _stats(page)
    assert s['urlsCreated'] == s['urlsRevoked'] and s['docsLoaded'] == s['docsDestroyed'] and s['canvases'] == 0
    assert h1 - h0 < 6e6, (h0, h1)
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == count
    # New version: dialog above the workspace -> new document in place.
    _workspace(page)
    _wait_rendered(page)
    page.click('#tourBookCreateBtn')
    _create_from_dialog(page, untick=('journal', 'terrain'))
    page.wait_for_function(f"() => window.__WM_TOURBOOK_PDF__.renderCount() === {count + 1}")
    page.wait_for_function(f"() => {STATS}.pages > 0 && {STATS}.pages < {first['pages']}", timeout=30000)
    _wait_rendered(page)
    s = _stats(page)
    assert s['urlsCreated'] - s['urlsRevoked'] == 1 and s['docsLoaded'] - s['docsDestroyed'] == 1
    # Cancelling the dialog keeps the shown document.
    pages = s['pages']
    page.click('#tourBookCreateBtn')
    page.click('.wm-tourbook-pdf-dialog [data-role=cancel]')
    assert _stats(page)['pages'] == pages and page.is_visible('.wm-docv')
    assert downloads == [] and loaded.errors == []


def test_outdated_tourbook_is_marked_and_updated(loaded):
    page = loaded.page
    _create(page)
    page.click('#navTour')
    loaded.set_note('ride-1', 'Ferry at 10:15')
    _workspace(page)
    _wait_rendered(page)                                           # the old document is still shown ...
    assert page.evaluate("document.getElementById('tbwStatus').dataset.state") == 'outdated'
    assert page.is_visible('#tbwNotice') and page.inner_text('#tourBookCreateBtn') == 'Update TourBook…'
    page.click('#tbwNotice [data-role=update]')                    # ... with a direct way to update it
    _create_from_dialog(page)
    page.wait_for_function("() => document.getElementById('tbwStatus').dataset.state === 'current'", timeout=30000)
    assert not page.is_visible('#tbwNotice')


def test_languages(loaded):
    page = loaded.page
    _create(page)
    expected = {'de': ('TourBook-Arbeitsbereich', 'PDF herunterladen', 'Reiseausgabe', 'von'),
                'fr': ('Espace TourBook', 'Télécharger le PDF', 'Édition voyage', 'sur'),
                'es': ('Espacio TourBook', 'Descargar PDF', 'Edición de viaje', 'de'),
                'zh-CN': ('行程手册工作区', '下载 PDF', '旅行版', '/'),
                'en': ('TourBook workspace', 'Download PDF', 'Travel Edition', 'of')}
    for lang, (zone, download, travel, of) in expected.items():
        page.evaluate("l => window.WM_I18N.setLanguage(l)", lang)
        assert page.get_attribute('#wmZoneTourBook', 'aria-label') == zone
        assert page.inner_text('#tourPlanExportPdfBtn') == download
        assert page.inner_text('[data-preset=travel]') == travel
        assert page.inner_text('[data-role=of]').startswith(of)
    missing = page.evaluate("[...window.WM_I18N.missing].filter(k => /^(viewer|tbw|nav|menu)\\./.test(k) || k.startsWith('tourbook.read'))")
    assert missing == []
    assert loaded.errors == []


def test_generator_failure_falls_back_to_the_table_pdf(loaded):
    page = loaded.page
    page.evaluate("""() => { window.TouracleTourBook.render = async () => { throw new Error('boom'); };
        const api = window.jspdf.jsPDF.API; if (!api.autoTable) api.autoTable = function () { this.lastAutoTable = { finalY: 60 }; return this; }; }""")
    _workspace(page)
    page.click('#tourBookCreateBtn')
    with page.expect_download(timeout=30000) as dl:
        _create_from_dialog(page)
    assert dl.value.suggested_filename.endswith('.pdf')
    assert page.is_visible('#tbwEmpty') and not page.is_disabled('#tourBookCreateBtn')


def test_no_tour_loaded(ui):
    ui.open()
    ui.tour()
    page = ui.page
    _workspace(page)
    assert page.inner_text('#tbwEmpty h2') == 'No tour loaded'
    assert page.is_disabled('#tourBookCreateBtn') and page.is_disabled('#tourPlanExportPdfBtn')
    page.click('#tbwEmpty [data-role=action]')                    # "Go to Tour Planning"
    assert page.evaluate("document.body.dataset.workspace || ''") == '' and page.is_visible('#wmZonePrimary')
    # From Explore, the TourBook tab switches to Tour Planning underneath.
    ui.explore()
    _workspace(page)
    assert page.evaluate("document.body.dataset.mode") == 'tour'
    assert ui.errors == []


def test_unreadable_document_shows_an_error(loaded):
    page = loaded.page
    page.evaluate("() => window.TouracleDocViewer.shared().open({ blob: new Blob(['not a pdf'], { type: 'application/pdf' }), title: 'X', name: 'broken' })")
    page.wait_for_selector('.wm-docv-status[data-state=error]')
    assert page.inner_text('.wm-docv-status') == 'The document could not be displayed.'
    page.evaluate("window.TouracleDocViewer.shared().close()")
    assert _stats(page)['url'] is False


def test_long_tour_document(ui):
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
    page = ui.page
    _create(page)
    n = _stats(page)['pages']
    assert n >= 10
    page.click('.wm-docv-stage')
    page.keyboard.press('End')
    _wait_rendered(page)
    s = _stats(page)
    assert s['current'] == n and _canvas_ink(page, n) > 0.001
    assert s['renderedPages'] <= 9, s
    page.click('#navTour')
    assert _stats(page)['canvases'] == 0
    assert ui.errors == []


def test_workspace_fits_smaller_windows(loaded):
    page = loaded.page
    _create(page)
    for width, height in ((1920, 1080), (1440, 900), (1280, 800), (1024, 700)):
        page.set_viewport_size({'width': width, 'height': height})
        page.wait_for_timeout(250)
        bad = page.evaluate("""() => [...document.querySelectorAll('.wm-docv-bar button, .wm-docv-bar input, #modeNav button, #wmZoneTourBook button')]
            .filter(e => e.offsetParent).filter(e => { const r = e.getBoundingClientRect();
              return r.left < -0.5 || r.right > innerWidth + 0.5 || e.scrollWidth > e.clientWidth + 1; })
            .map(e => e.id || e.dataset.act || e.dataset.role || e.dataset.preset)""")
        assert bad == [], (width, bad)
        nav = page.evaluate("(() => { const n = document.getElementById('modeNav').getBoundingClientRect(), s = document.getElementById('wmSidebar').getBoundingClientRect(); return n.right <= s.right + 0.5; })()")
        assert nav, width                                           # the three tabs stay in the sidebar header
        _wait_rendered(page)
        assert _stats(page)['mode'] == 'page-fit'
    assert loaded.errors == []


# ---------------------------------------------------------------- sharing ---
def test_share_uses_the_system_share_sheet_with_the_pdf(loaded):
    page = loaded.page
    _create(page)
    page.evaluate("""() => { window.__shared = [];
        Object.defineProperty(navigator, 'canShare', { configurable: true, value: (d) => !!(d && d.files && d.files.length) });
        Object.defineProperty(navigator, 'share', { configurable: true, value: async (d) => {
            window.__shared.push({ n: d.files.length, name: d.files[0].name, type: d.files[0].type, size: d.files[0].size, title: d.title }); } }); }""")
    cur = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    page.click('#tourBookShareBtn')
    page.click('.wm-docv-btn[data-act="x:share"]')                 # the same from the viewer toolbar
    page.wait_for_function("() => window.__shared.length === 2")
    shared = page.evaluate("window.__shared")
    assert all(s == {'n': 1, 'name': cur['fileName'], 'type': 'application/pdf', 'size': cur['size'],
                     'title': shared[0]['title']} for s in shared) and shared[0]['title'].startswith('TourBook')
    assert page.locator('#wmSharePop').count() == 0                # no fallback menu
    assert loaded.errors == []


def _fake_open(monkeypatch, backend, tmp_path):
    import subprocess
    import sys
    calls = []
    monkeypatch.setattr(backend.module, 'SHARE_DOWNLOADS_DIR', tmp_path / 'Downloads')
    monkeypatch.setattr(subprocess, 'run', lambda cmd, **kw: calls.append(list(cmd)))
    monkeypatch.setattr(sys, 'platform', 'darwin')
    return calls


def test_share_fallback_download_and_share_on_this_mac(loaded, monkeypatch, tmp_path):
    calls = _fake_open(monkeypatch, loaded.backend, tmp_path)
    page = loaded.page
    _create(page)
    page.evaluate("() => { Object.defineProperty(navigator, 'canShare', { configurable: true, value: () => false }); }")
    cur = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    page.click('#tourBookShareBtn')
    page.wait_for_selector('#wmSharePop')
    assert page.evaluate("[...document.querySelectorAll('#wmSharePop [data-share]')].map(b => b.dataset.share)") == ['finder', 'mail', 'download']
    assert 'Downloads' in page.inner_text('#wmSharePop [data-role=note]')
    # Save & show in Finder: the PDF itself, in Downloads, revealed in Finder.
    page.click('#wmSharePop [data-share=finder]')
    page.wait_for_function("() => document.getElementById('wmSharePop').dataset.saved")
    saved = tmp_path / 'Downloads' / cur['fileName']
    assert saved.read_bytes()[:5] == b'%PDF-' and saved.stat().st_size == cur['size']
    assert calls == [['open', '-R', str(saved)]]
    assert page.inner_text('#wmSharePop [data-role=note]').startswith('Saved as')
    # Save & new Mail message: a second copy (never overwritten), attached to a new message.
    page.evaluate("document.getElementById('wmSharePop').dataset.saved = ''")
    page.click('#wmSharePop [data-share=mail]')
    page.wait_for_function("() => document.getElementById('wmSharePop').dataset.saved")
    second = tmp_path / 'Downloads' / (cur['fileName'][:-4] + ' (2).pdf')
    assert second.exists() and calls[-1] == ['open', '-a', 'Mail', str(second)]
    # Plain download.
    with page.expect_download(timeout=15000) as dl:
        page.click('#wmSharePop [data-share=download]')
    assert dl.value.suggested_filename == cur['fileName']
    assert page.locator('#wmSharePop').count() == 0
    assert loaded.errors == []


def test_local_share_endpoint(backend, monkeypatch, tmp_path):
    calls = _fake_open(monkeypatch, backend, tmp_path)
    c = backend.app.test_client()
    pdf = b'%PDF-1.3 test'
    other = c.post('/api/tourbook/local_share?action=finder&name=x.pdf', data=pdf, environ_base={'REMOTE_ADDR': '192.168.178.20'})
    assert other.status_code == 403 and calls == []                    # never from another device
    assert c.post('/api/tourbook/local_share?action=finder&name=x.pdf', data=b'hello').status_code == 400
    assert c.post('/api/tourbook/local_share?action=rm&name=x.pdf', data=pdf).status_code == 400
    r = c.post('/api/tourbook/local_share?action=finder&name=../../etc/Kolding – Frederiksberg', data=pdf)
    j = r.get_json()
    assert r.status_code == 200 and j['name'].endswith('.pdf') and '/' not in j['name']
    assert (tmp_path / 'Downloads' / j['name']).read_bytes() == pdf
    assert calls == [['open', '-R', str(tmp_path / 'Downloads' / j['name'])]]

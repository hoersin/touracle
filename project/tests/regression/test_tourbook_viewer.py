"""Integrated TourBook viewer (frontend/viewer/doc_viewer.js, PDF.js bundled locally).

The whole workflow through the real UI: Read TourBook -> options dialog -> the PDF opens
in Touracle without a download; navigation, thumbnails, zoom, fit, full screen, print,
download, close, reopen without regeneration, replacement, outdated documents, repeated
open/close without leaked resources, languages, and the existing exports and fallback.
"""
from __future__ import annotations

import base64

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


def _open_new(page, untick=()):
    """Read TourBook from the TourBook panel; creates the PDF through the dialog."""
    page.click('#tourBookReadBtn')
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


# ------------------------------------------------------------- the workflow ---
def test_read_tourbook_creates_and_shows_the_pdf_without_download(loaded):
    page = loaded.page
    downloads = _no_downloads(page)
    assert page.is_visible('#tourBookReadBtn')
    before = page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()")
    _open_new(page)
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == before + 1
    cur = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    s = _stats(page)
    assert s['pages'] == cur['pages'] >= 6 and s['current'] == 1 and s['mode'] == 'page-fit'
    assert page.is_visible('.wm-docv') and not page.is_visible('.wm-tourbook-pdf-dialog')
    assert page.text_content('.wm-docv-kicker') == 'TourBook'
    assert page.input_value('[data-role=page]') == '1'
    assert page.inner_text('[data-role=of]') == f"of {cur['pages']}"
    assert _canvas_ink(page, 1) > 0.05                        # the cover is drawn, not blank
    # Fit page: the whole page is visible, with the PDF's proportions.
    box = _page_box(page, 1)
    stage = page.evaluate("(() => { const r = document.querySelector('.wm-docv-stage').getBoundingClientRect(); return { w: r.width, h: r.height }; })()")
    assert box['h'] <= stage['h'] and box['w'] <= stage['w']
    assert box['h'] / box['w'] == pytest.approx(297 / 210, abs=0.01)
    assert downloads == [] and loaded.errors == []


def test_navigation_thumbnails_zoom_and_fit(loaded):
    page = loaded.page
    _open_new(page)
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
    assert _stats(page)['current'] == 1 and page.is_disabled('.wm-docv-btn[data-act=prev]')
    # Thumbnails: one per page, rendered lazily, the current one highlighted; a click navigates.
    assert page.locator('.wm-docv-thumb').count() == n
    page.wait_for_function("() => document.querySelectorAll('.wm-docv-thumb canvas').length >= 3", timeout=20000)
    page.click('.wm-docv-thumb[data-page="4"]')
    assert _stats(page)['current'] == 4
    assert page.get_attribute('.wm-docv-thumb[data-page="4"]', 'aria-current') == 'page'
    assert page.locator('.wm-docv-thumb.is-current').count() == 1
    _wait_rendered(page)
    assert _canvas_ink(page, 4) > 0.01
    # Scrolling moves the current page.
    page.evaluate("() => { const s = document.querySelector('.wm-docv-stage'); s.scrollTop = document.querySelector('.wm-docv-page[data-page=\"2\"]').offsetTop + 30; }")
    page.wait_for_function(f"() => {STATS}.current === 2")
    # Collapse and restore the thumbnail panel.
    page.click('.wm-docv-btn[data-act=thumbs]')
    assert not page.is_visible('.wm-docv-thumbs')
    page.click('.wm-docv-btn[data-act=thumbs]')
    assert page.is_visible('.wm-docv-thumbs')
    # Zoom: steps, proportions kept, the page re-rendered sharper.
    fit = _stats(page)['zoom']
    w0 = _page_box(page, 2)['w']
    page.click('.wm-docv-btn[data-act=zoomIn]')
    page.click('.wm-docv-btn[data-act=zoomIn]')
    s = _stats(page)
    assert s['zoom'] > fit and s['mode'] == 'custom' and s['current'] == 2
    box = _page_box(page, 2)
    assert box['w'] > w0 and box['h'] / box['w'] == pytest.approx(297 / 210, abs=0.01)
    assert page.inner_text('[data-role=zoom]') == f"{round(s['zoom'] * 100)} %"
    _wait_rendered(page)
    width_px = page.evaluate("document.querySelector('.wm-docv-page[data-page=\"2\"] canvas').width")
    assert width_px >= round(box['w']) - 2                    # backing store matches the new size
    page.click('.wm-docv-btn[data-act=zoomOut]')
    assert _stats(page)['zoom'] < s['zoom']
    # Fit width: the widest page spans the document area.
    page.click('.wm-docv-btn[data-act=fitWidth]')
    s = _stats(page)
    assert s['mode'] == 'page-width'
    assert page.get_attribute('.wm-docv-btn[data-act=fitWidth]', 'aria-pressed') == 'true'
    inner = page.evaluate("""(() => { const st = document.querySelector('.wm-docv-stage'), pg = document.querySelector('.wm-docv-pages');
        const cs = getComputedStyle(pg); return st.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight); })()""")
    assert _page_box(page, 2)['w'] == pytest.approx(inner, abs=4)
    page.click('.wm-docv-btn[data-act=fitPage]')
    assert _stats(page)['zoom'] == pytest.approx(fit, abs=0.002)
    assert loaded.errors == []


def test_fullscreen_print_and_download(loaded):
    page = loaded.page
    _open_new(page)
    page.click('.wm-docv-btn[data-act=fullscreen]')
    page.wait_for_function("() => document.fullscreenElement === document.querySelector('.wm-docv')")
    assert page.get_attribute('.wm-docv-btn[data-act=fullscreen]', 'aria-pressed') == 'true'
    page.click('.wm-docv-btn[data-act=fullscreen]')
    page.wait_for_function("() => !document.fullscreenElement")
    assert page.is_visible('.wm-docv')
    # Print. The test browser has no PDF viewer, so the pages are printed as 200 dpi images;
    # only the print container is visible in print media.
    page.evaluate("() => { window.__printed = []; window.TouracleDocViewer.setPrintHook((el, how) => window.__printed.push(how)); }")
    page.click('.wm-docv-btn[data-act=print]')
    page.wait_for_function("() => window.__printed.length === 1", timeout=30000)
    n = _stats(page)['pages']
    info = page.evaluate("""() => ({ how: window.__printed[0], imgs: document.querySelectorAll('.wm-docv-print img').length,
        page: [...document.querySelectorAll('style')].some(s => /@page\\s*\\{\\s*size:\\s*210mm 297mm/.test(s.textContent)),
        cls: document.documentElement.classList.contains('wm-docv-printing'),
        w: document.querySelector('.wm-docv-print img').naturalWidth })""")
    assert abs(info.pop('w') - 210 / 25.4 * 200) <= 1                 # 200 dpi
    assert info == {'how': 'raster', 'imgs': n, 'page': True, 'cls': True}
    page.emulate_media(media='print')
    visible = page.evaluate("""() => [...document.body.children].filter(e => getComputedStyle(e).display !== 'none').map(e => e.className)""")
    assert visible == ['wm-docv-print']
    page.emulate_media(media='screen')
    page.evaluate("window.dispatchEvent(new Event('afterprint'))")
    assert page.evaluate("document.querySelectorAll('.wm-docv-print').length") == 0
    # Where the browser shows PDFs itself, the generated PDF is printed from a hidden frame
    # (checked in Google Chrome; this test browser has no PDF viewer, so only the choice is tested).
    chosen = page.evaluate("""() => {
        const v = window.TouracleDocViewer.shared(), frame = v._printFrame, out = [];
        v._printFrame = () => out.push('frame');
        Object.defineProperty(navigator, 'pdfViewerEnabled', { configurable: true, get: () => true });
        v.print();
        Object.defineProperty(navigator, 'pdfViewerEnabled', { configurable: true, get: () => false });
        v._printFrame = frame;
        return out; }""")
    assert chosen == ['frame']
    page.evaluate("window.TouracleDocViewer.setPrintHook(null)")
    # Download: the displayed PDF itself, with the TourBook file name, no regeneration.
    count = page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()")
    cur = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    with page.expect_download(timeout=15000) as dl:
        page.click('.wm-docv-btn[data-act=download]')
    path = loaded.backend.tmp / 'viewer.pdf'
    dl.value.save_as(str(path))
    data = path.read_bytes()
    assert dl.value.suggested_filename == cur['fileName'] and data[:5] == b'%PDF-' and len(data) == cur['size']
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == count
    assert loaded.errors == []


def test_close_reopen_replace_and_no_leaks(loaded):
    page = loaded.page
    downloads = _no_downloads(page)
    _open_new(page)
    first = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    count = page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()")
    # Back to Tour Planning: everything held for display is released, the Blob stays.
    page.click('.wm-docv-back')
    s = _stats(page)
    assert not page.is_visible('.wm-docv') and page.is_visible('#roadbookPanel')
    assert s['open'] is False and s['doc'] is False and s['url'] is False and s['canvases'] == 0 and s['pages'] == 0
    # Reopen: no dialog, no regeneration.
    page.click('#tourBookReadBtn')
    _wait_rendered(page)
    assert not page.is_visible('.wm-tourbook-pdf-dialog')
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == count
    # Escape also returns to Tour Planning.
    page.keyboard.press('Escape')
    assert not page.is_visible('.wm-docv')
    # Repeated open/close: resources go back to zero, the JS heap does not grow.
    cdp = page.context.new_cdp_session(page)
    cdp.send('Performance.enable')

    def heap():
        cdp.send('HeapProfiler.collectGarbage')
        return next(m['value'] for m in cdp.send('Performance.getMetrics')['metrics'] if m['name'] == 'JSHeapUsedSize')

    page.click('#tourBookReadBtn'); _wait_rendered(page); page.click('.wm-docv-back')
    h0 = heap()
    for _ in range(10):
        page.click('#tourBookReadBtn')
        _wait_rendered(page)
        page.click('.wm-docv-back')
    h1 = heap()
    s = _stats(page)
    assert s['urlsCreated'] == s['urlsRevoked'] and s['docsLoaded'] == s['docsDestroyed']
    assert s['canvases'] == 0 and s['tasks'] == 0
    assert h1 - h0 < 6e6, (h0, h1)
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == count
    # Replace from inside the viewer: New version -> dialog above the viewer -> new document.
    page.click('#tourBookReadBtn')
    _wait_rendered(page)
    page.click('.wm-docv-btn[data-act="x:tourbook-new"]')
    assert page.is_visible('.wm-tourbook-pdf-dialog')
    _create_from_dialog(page, untick=('journal', 'terrain'))
    page.wait_for_function(f"() => window.__WM_TOURBOOK_PDF__.renderCount() === {count + 1}")
    page.wait_for_function(f"() => {STATS}.pages > 0 && {STATS}.pages < {first['pages']}", timeout=30000)
    _wait_rendered(page)
    second = page.evaluate("window.__WM_TOURBOOK_PDF__.current()")
    assert second['sections'] == ['overview', 'roadbook', 'map', 'climate'] and second['pages'] == _stats(page)['pages']
    s = _stats(page)
    assert s['urlsCreated'] - s['urlsRevoked'] == 1 and s['docsLoaded'] - s['docsDestroyed'] == 1
    # Cancelling the dialog keeps the shown document.
    page.click('.wm-docv-btn[data-act="x:tourbook-new"]')
    page.click('.wm-tourbook-pdf-dialog [data-role=cancel]')
    assert page.is_visible('.wm-docv') and _stats(page)['pages'] == second['pages']
    page.click('.wm-docv-back')
    assert downloads == [] and loaded.errors == []


def test_outdated_tourbook_asks_again(loaded):
    page = loaded.page
    _open_new(page)
    page.click('.wm-docv-back')
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.current().isCurrent") is True
    loaded.set_note('ride-1', 'Ferry at 10:15')
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.current().isCurrent") is False
    page.click('#tourBookReadBtn')
    page.wait_for_selector('.wm-tourbook-pdf-dialog:not([hidden])')
    assert not page.is_visible('.wm-docv')
    page.click('.wm-tourbook-pdf-dialog [data-role=cancel]')
    assert not page.is_visible('.wm-docv')


def test_tour_menu_entry_and_languages(loaded):
    page = loaded.page
    page.click('.wm-menu[data-menu=tour] > .wm-menu-btn')
    page.click('#tourBookReadMenuBtn')
    _create_from_dialog(page)
    _wait_rendered(page)
    expected = {'de': ('Herunterladen', 'Tourplanung', 'von'), 'fr': ('Télécharger', 'Planification', 'sur'),
                'es': ('Descargar', 'Planificación', 'de'), 'zh-CN': ('下载', '行程规划', '/'),
                'en': ('Download', 'Tour Planning', 'of')}
    for lang, (download, back, of) in expected.items():
        page.evaluate("l => window.WM_I18N.setLanguage(l)", lang)
        assert page.inner_text('[data-role=download-label]') == download
        assert page.inner_text('[data-role=back-label]') == back
        assert page.inner_text('[data-role=of]').startswith(of)
        assert page.get_attribute('.wm-docv-btn[data-act=zoomIn]', 'aria-label')
    missing = page.evaluate("[...window.WM_I18N.missing].filter(k => k.startsWith('viewer.') || k.includes('readTourbook') || k.startsWith('tourbook.read'))")
    assert missing == []
    page.click('.wm-docv-back')
    assert loaded.errors == []


def test_export_menu_still_downloads_and_the_viewer_reuses_it(loaded):
    page = loaded.page
    page.evaluate("document.getElementById('tourPlanExportPdfBtn').click()")
    with page.expect_download(timeout=30000) as dl:
        _create_from_dialog(page)
    assert dl.value.suggested_filename.endswith('.pdf')
    count = page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()")
    page.click('#tourBookReadBtn')
    _wait_rendered(page)
    assert page.evaluate("window.__WM_TOURBOOK_PDF__.renderCount()") == count
    assert not page.is_visible('.wm-tourbook-pdf-dialog')
    page.click('.wm-docv-back')


def test_generator_failure_falls_back_to_the_table_pdf(loaded):
    page = loaded.page
    # The table PDF needs jspdf-autotable (a CDN script the test browser does not load): a minimal stand-in.
    page.evaluate("""() => { window.TouracleTourBook.render = async () => { throw new Error('boom'); };
        const api = window.jspdf.jsPDF.API; if (!api.autoTable) api.autoTable = function () { this.lastAutoTable = { finalY: 60 }; return this; }; }""")
    page.click('#tourBookReadBtn')
    with page.expect_download(timeout=30000) as dl:
        _create_from_dialog(page)
    assert dl.value.suggested_filename.endswith('.pdf')
    assert not page.is_visible('.wm-docv')


def test_unreadable_document_shows_an_error(loaded):
    page = loaded.page
    page.evaluate("() => window.TouracleDocViewer.shared().open({ blob: new Blob(['not a pdf'], { type: 'application/pdf' }), title: 'X', name: 'broken' })")
    page.wait_for_selector('.wm-docv-status[data-state=error]')
    assert page.inner_text('.wm-docv-status') == 'The document could not be displayed.'
    page.click('.wm-docv-back')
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
    if not page.is_visible('#tourBookReadBtn'):
        page.click('#tourBookShowBtn')
    _open_new(page)
    n = _stats(page)['pages']
    assert n >= 10
    page.click('.wm-docv-stage')
    page.keyboard.press('End')
    _wait_rendered(page)
    s = _stats(page)
    assert s['current'] == n and _canvas_ink(page, n) > 0.001
    # Only pages around the view keep a canvas.
    assert s['renderedPages'] <= 9, s
    page.click('.wm-docv-back')
    assert _stats(page)['canvases'] == 0
    assert ui.errors == []


def test_toolbar_fits_smaller_windows(loaded):
    page = loaded.page
    _open_new(page)
    for width, height in ((1280, 800), (1024, 700), (820, 700), (420, 800)):
        page.set_viewport_size({'width': width, 'height': height})
        page.wait_for_timeout(200)
        bad = page.evaluate("""() => [...document.querySelectorAll('.wm-docv-bar button, .wm-docv-bar input')]
            .filter(e => e.offsetParent).filter(e => { const r = e.getBoundingClientRect();
              return r.left < -0.5 || r.right > innerWidth + 0.5 || e.scrollWidth > e.clientWidth + 1; })
            .map(e => e.dataset.act || e.dataset.role)""")
        assert bad == [], (width, bad)
        assert page.is_visible('.wm-docv-back') and page.is_visible('.wm-docv-btn[data-act=download]')
        _wait_rendered(page)
        assert _stats(page)['mode'] == 'page-fit' and _page_box(page, 1)['w'] <= width
    page.click('.wm-docv-back')

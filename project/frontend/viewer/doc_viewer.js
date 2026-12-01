/* Touracle document viewer: reads a PDF inside the app (PDF.js 4.10, bundled in
 * /frontend/vendor/pdfjs, no CDN). Generic: it knows nothing about the TourBook,
 * it displays a PDF Blob and offers page navigation, thumbnails, zoom, print,
 * download and full screen. Callers can add their own toolbar actions.
 *
 *   const v = window.TouracleDocViewer.shared();
 *   v.open({ blob, fileName, title, name, meta, actions: [{ id, labelKey, icon, onClick }] });
 *   v.showPending({ title, name, message });  v.close();
 *
 * Memory: the viewer keeps the caller's Blob (no copy), one object URL while it is
 * open (revoked on close / replace) and one PDF.js document (destroyed on close /
 * replace). Pages are rendered lazily, nearest to the current page first; canvases
 * far from the view are released.
 */
(function () {
  'use strict';

  const BASE = '/frontend/vendor/pdfjs/';
  const PX_PER_PT = 96 / 72;                    // 100 % = the page at its printed size
  const ZOOMS = [0.25, 0.33, 0.5, 0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4];
  const MIN_ZOOM = 0.2, MAX_ZOOM = 5;
  const MAX_CANVAS_PIXELS = 12e6;               // per page canvas (backing store)
  const KEEP_RADIUS = 3;                        // rendered pages kept around the current page
  const THUMB_W = 104;                          // CSS px
  const PRINT_DPI = 200;                        // raster print fallback

  const stats = { urlsCreated: 0, urlsRevoked: 0, docsLoaded: 0, docsDestroyed: 0, renders: 0 };
  let pdfjsPromise = null;
  let sharedWorker = null;

  function loadPdfjs() {
    if (!pdfjsPromise) {
      pdfjsPromise = import(BASE + 'pdf.min.mjs').then((lib) => {
        lib.GlobalWorkerOptions.workerSrc = BASE + 'pdf.worker.min.mjs';
        return lib;
      });
      pdfjsPromise.catch(() => { pdfjsPromise = null; });
    }
    return pdfjsPromise;
  }

  function t(key, params) {
    try {
      if (window.WM_I18N && typeof window.WM_I18N.t === 'function') return window.WM_I18N.t(key, params);
    } catch (_) {}
    return key;
  }

  const ICONS = {
    back: '<path d="M15 18l-6-6 6-6"/>',
    thumbs: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16M5.5 8h1.5M5.5 11.5h1.5M5.5 15h1.5"/>',
    prev: '<path d="M14.5 6l-6 6 6 6"/>',
    next: '<path d="M9.5 6l6 6-6 6"/>',
    zoomOut: '<circle cx="11" cy="11" r="6.5"/><path d="M8 11h6M16 16l4.5 4.5"/>',
    zoomIn: '<circle cx="11" cy="11" r="6.5"/><path d="M8 11h6M11 8v6M16 16l4.5 4.5"/>',
    fitPage: '<rect x="6" y="3" width="12" height="18" rx="1.5"/><path d="M9.5 8.5 12 6l2.5 2.5M9.5 15.5 12 18l2.5-2.5"/>',
    fitWidth: '<rect x="3" y="5" width="18" height="14" rx="1.5"/><path d="M8.5 9.5 6 12l2.5 2.5M15.5 9.5 18 12l-2.5 2.5M6 12h12"/>',
    print: '<path d="M7 9V3h10v6"/><rect x="3" y="9" width="18" height="8" rx="2"/><path d="M7 14h10v7H7z"/>',
    download: '<path d="M12 4v11m0 0-4.5-4.5M12 15l4.5-4.5M5 19h14"/>',
    fullscreen: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    exitFullscreen: '<path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/>',
    share: '<path d="M12 15V3m0 0L8 7m4-4 4 4"/><path d="M8 11H6a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-6a2 2 0 0 0-2-2h-2"/>',
    refresh: '<path d="M20 11a8 8 0 0 0-14.3-4.9L4 8M4 4v4h4M4 13a8 8 0 0 0 14.3 4.9L20 16m0 4v-4h-4"/>',
  };
  const svg = (name) => `<svg class="wm-docv-ico" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] || ''}</svg>`;

  function isCancel(e) {
    return !!e && (e.name === 'RenderingCancelledException' || /cancel/i.test(String(e.message || '')));
  }

  function prefersRasterPrint() {
    // Printing the PDF itself (iframe) needs the browser's PDF viewer; Safari prints
    // blank pages from a PDF iframe. Both cases print rendered pages instead.
    try {
      if (navigator.pdfViewerEnabled === false) return true;
      const ua = String(navigator.userAgent || '');
      return /Safari\//.test(ua) && !/Chrome\/|Chromium\/|Edg\/|Firefox\//.test(ua);
    } catch (_) {
      return true;
    }
  }

  class DocViewer {
    constructor() {
      this.root = null;
      this.isOpen = false;
      this.blob = null;
      this.url = null;
      this.fileName = 'document.pdf';
      this.info = {};
      this.doc = null;
      this.loadingTask = null;
      this.pages = [];
      this.scale = PX_PER_PT;
      this.mode = 'page-fit';
      this.current = 1;
      this.gen = 0;
      this.tasks = new Set();
      this.thumbTask = null;
      this.lockUntil = 0;
      this.printFrame = null;
      this.printJob = null;
      this.onClose = null;
      this._scheduled = 0;
      this._renderTimer = 0;
      this._onKey = (e) => this._key(e);
      this._onFs = () => this._fsChanged();
    }

    // ---------------------------------------------------------------- public ---
    /** Places the viewer inside `container` (e.g. a workspace) instead of as a full-screen
     *  overlay. Embedded, it has no back button and handles keys only when focused. */
    mount(container) {
      this._ensureDom();
      this.embedded = true;
      this.root.classList.add('is-embedded');
      this.root.setAttribute('role', 'region');
      this.root.removeAttribute('aria-modal');
      if (this.root.parentNode !== container) container.appendChild(this.root);
    }

    /** Shows a document. The same Blob again keeps the current view (no reload). */
    async open(opts = {}) {
      this._ensureDom();
      this.info = { ...opts };
      this.onClose = typeof opts.onClose === 'function' ? opts.onClose : this.onClose;
      this._show();
      this._renderMeta();
      if (opts.blob && opts.blob === this.blob && (this.doc || this.loadingTask)) {
        this._setStatus('');
        this._focusStage();
        return;
      }
      this._releaseDoc();
      this._revokeUrl();
      this.blob = opts.blob || null;
      this.fileName = String(opts.fileName || 'document.pdf');
      if (!this.blob) return;
      await this._load();
    }

    /** Opens the workspace with a progress message (e.g. while the PDF is created). */
    showPending(opts = {}) {
      this._ensureDom();
      if (!this.isOpen) this.info = { ...opts, actions: opts.actions || this.info.actions };
      this._show();
      this._renderMeta();
      this._setStatus(opts.message || t('viewer.loading'), 'busy');
    }

    /** Leaves a shown document in place and hides the progress message. */
    clearPending() {
      if (this.doc) this._setStatus('');
      else if (this.isOpen && !this.blob) this.close();
    }

    showError(message) {
      this._ensureDom();
      this._show();
      this._setStatus(message || t('viewer.error'), 'error');
    }

    close() {
      if (!this.root) return;
      if (this._isFullscreen()) { try { (document.exitFullscreen || document.webkitExitFullscreen).call(document); } catch (_) {} }
      this.root.hidden = true;
      this.isOpen = false;
      document.removeEventListener('keydown', this._onKey, true);
      this._releaseDoc();
      this._revokeUrl();
      this.blob = null;
      this._setStatus('');
      document.documentElement.classList.remove('wm-docv-open');
      const cb = this.onClose;
      this.onClose = null;
      if (cb) { try { cb(); } catch (_) {} }
    }

    goTo(n, opts = {}) {
      if (!this.pages.length) return;
      const p = this.pages[Math.max(1, Math.min(this.pages.length, Math.round(Number(n) || 1))) - 1];
      this.current = p.n;
      this.lockUntil = performance.now() + 250;
      this.stage.scrollTop = Math.max(0, this._pageTop(p) - 14);
      if (opts.left !== false) this.stage.scrollLeft = Math.max(0, (this.stage.scrollWidth - this.stage.clientWidth) / 2);
      this._indicate();
      this._schedule();
    }

    next() { this.goTo(this.current + 1); }
    prev() { this.goTo(this.current - 1); }

    zoomIn() { this._setZoom(ZOOMS.find((z) => z > this._zoom() * 1.001) || MAX_ZOOM, 'custom'); }
    zoomOut() { this._setZoom([...ZOOMS].reverse().find((z) => z < this._zoom() * 0.999) || MIN_ZOOM, 'custom'); }
    fitPage() { this._setMode('page-fit'); }
    fitWidth() { this._setMode('page-width'); }

    toggleThumbs(force) {
      const on = typeof force === 'boolean' ? force : this.root.classList.contains('is-thumbs-off');
      this.root.classList.toggle('is-thumbs-off', !on);
      this._btn('thumbs').setAttribute('aria-pressed', on ? 'true' : 'false');
      try { localStorage.setItem('wm_docviewer_thumbs_v1', on ? '1' : '0'); } catch (_) {}
      if (on) { this._indicate(); this._schedule(); }
    }

    toggleFullscreen() {
      try {
        if (this._isFullscreen()) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
        else (this.root.requestFullscreen || this.root.webkitRequestFullscreen).call(this.root);
      } catch (_) {}
    }

    download() {
      if (!this.blob) return;
      const url = this.url || URL.createObjectURL(this.blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = this.fileName;
      a.rel = 'noopener';
      a.hidden = true;
      document.body.appendChild(a);
      a.click();
      a.remove();
      if (url !== this.url) setTimeout(() => URL.revokeObjectURL(url), 30000);
    }

    /** Prints the PDF itself (browser PDF viewer in a hidden frame) or, where that is
     *  unreliable, the pages rendered at 200 dpi. The app UI is never printed. */
    print(opts = {}) {
      if (!this.blob || !this.doc) return;
      const method = opts.method || (prefersRasterPrint() ? 'raster' : 'frame');
      if (method === 'frame') this._printFrame();
      else this._printRaster();
    }

    /** Diagnostics (tests): live resources held by the viewer. */
    stats() {
      return {
        ...stats,
        open: this.isOpen,
        doc: !!this.doc,
        url: !!this.url,
        pages: this.pages.length,
        current: this.current,
        zoom: Math.round(this._zoom() * 1000) / 1000,
        mode: this.mode,
        canvases: this.root ? this.root.querySelectorAll('canvas').length : 0,
        renderedPages: this.pages.filter((p) => p.canvas).length,
        stalePages: this.pages.filter((p) => p.near && Math.abs(p.renderedScale - this.scale) > 1e-6).length,
        tasks: this.tasks.size + (this.thumbTask ? 1 : 0),
        printFrame: !!this.printFrame,
        fileName: this.fileName,
      };
    }

    // ------------------------------------------------------------------- DOM ---
    _ensureDom() {
      if (this.root) return;
      const root = document.createElement('div');
      root.className = 'wm-docv';
      root.hidden = true;
      root.setAttribute('role', 'dialog');
      root.setAttribute('aria-modal', 'true');
      root.setAttribute('aria-labelledby', 'wmDocvTitle');
      root.innerHTML = `
        <header class="wm-docv-bar" role="toolbar">
          <div class="wm-docv-group wm-docv-left">
            <button type="button" class="wm-docv-back" data-act="close">${svg('back')}<span data-role="back-label"></span></button>
            <span class="wm-docv-div" aria-hidden="true"></span>
            <button type="button" class="wm-docv-btn" data-act="thumbs" aria-pressed="true">${svg('thumbs')}</button>
            <div class="wm-docv-titles">
              <span class="wm-docv-kicker" id="wmDocvTitle" data-role="title"></span>
              <span class="wm-docv-name" data-role="name"></span>
            </div>
          </div>
          <div class="wm-docv-group wm-docv-center">
            <button type="button" class="wm-docv-btn" data-act="prev">${svg('prev')}</button>
            <label class="wm-docv-pageno"><input type="text" inputmode="numeric" autocomplete="off" data-role="page" value="1"><span data-role="of"></span></label>
            <button type="button" class="wm-docv-btn" data-act="next">${svg('next')}</button>
            <span class="wm-docv-div" aria-hidden="true"></span>
            <button type="button" class="wm-docv-btn" data-act="zoomOut">${svg('zoomOut')}</button>
            <span class="wm-docv-zoom" data-role="zoom" aria-live="polite">100 %</span>
            <button type="button" class="wm-docv-btn" data-act="zoomIn">${svg('zoomIn')}</button>
            <button type="button" class="wm-docv-btn" data-act="fitPage" aria-pressed="false">${svg('fitPage')}</button>
            <button type="button" class="wm-docv-btn" data-act="fitWidth" aria-pressed="false">${svg('fitWidth')}</button>
          </div>
          <div class="wm-docv-group wm-docv-right">
            <span class="wm-docv-extra" data-role="extra"></span>
            <button type="button" class="wm-docv-btn wm-docv-labeled" data-act="print">${svg('print')}<span data-role="print-label"></span></button>
            <button type="button" class="wm-docv-btn wm-docv-labeled wm-docv-primary" data-act="download">${svg('download')}<span data-role="download-label"></span></button>
            <button type="button" class="wm-docv-btn" data-act="fullscreen" aria-pressed="false">${svg('fullscreen')}</button>
          </div>
        </header>
        <div class="wm-docv-body">
          <nav class="wm-docv-thumbs" data-role="thumbs"></nav>
          <main class="wm-docv-stage" data-role="stage" tabindex="0">
            <div class="wm-docv-pages" data-role="pages"></div>
          </main>
          <div class="wm-docv-status" data-role="status" hidden><span class="wm-docv-spinner" aria-hidden="true"></span><span data-role="status-text"></span></div>
        </div>`;
      document.body.appendChild(root);
      this.root = root;
      const q = (r) => root.querySelector(`[data-role="${r}"]`);
      this.stage = q('stage');
      this.pagesEl = q('pages');
      this.thumbsEl = q('thumbs');
      this.pageInput = q('page');
      this.statusEl = q('status');
      root.addEventListener('click', (e) => {
        const b = e.target.closest('[data-act]');
        if (!b || b.disabled || !root.contains(b)) return;
        const act = b.getAttribute('data-act');
        if (act === 'close') this.close();
        else if (act === 'thumbs') this.toggleThumbs();
        else if (act === 'prev') this.prev();
        else if (act === 'next') this.next();
        else if (act === 'zoomIn') this.zoomIn();
        else if (act === 'zoomOut') this.zoomOut();
        else if (act === 'fitPage') this.fitPage();
        else if (act === 'fitWidth') this.fitWidth();
        else if (act === 'print') this.print();
        else if (act === 'download') this.download();
        else if (act === 'fullscreen') this.toggleFullscreen();
        else if (act.startsWith('x:')) {
          const a = (this.info.actions || []).find((x) => `x:${x.id}` === act);
          if (a && typeof a.onClick === 'function') a.onClick();
        }
      });
      this.thumbsEl.addEventListener('click', (e) => {
        const b = e.target.closest('[data-page]');
        if (b) this.goTo(Number(b.getAttribute('data-page')));
      });
      const commitPage = () => {
        const n = parseInt(String(this.pageInput.value).replace(/\D+/g, ''), 10);
        if (Number.isFinite(n)) this.goTo(n);
        else this._indicate();
      };
      this.pageInput.addEventListener('change', commitPage);
      this.pageInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); commitPage(); this.pageInput.select(); }
      });
      this.pageInput.addEventListener('focus', () => this.pageInput.select());
      this.stage.addEventListener('scroll', () => this._onScroll(), { passive: true });
      this.stage.addEventListener('wheel', (e) => {
        if (!e.ctrlKey || !this.pages.length) return;       // pinch / ctrl + wheel zooms the page
        e.preventDefault();
        this._setZoom(this._zoom() * Math.exp(-e.deltaY * 0.01), 'custom');
      }, { passive: false });
      try {
        this._ro = new ResizeObserver(() => {
          if (!this.isOpen || !this.pages.length) return;
          if (this.mode !== 'custom') this._setMode(this.mode, true);
        });
        this._ro.observe(this.stage);
      } catch (_) {}
      document.addEventListener('fullscreenchange', this._onFs);
      document.addEventListener('webkitfullscreenchange', this._onFs);
      window.addEventListener('wm:languagechange', () => { if (this.root) this._relabel(); });
      let thumbsOn = window.innerWidth >= 900;
      try { const s = localStorage.getItem('wm_docviewer_thumbs_v1'); if (s === '0' || s === '1') thumbsOn = s === '1'; } catch (_) {}
      root.classList.toggle('is-thumbs-off', !thumbsOn);
      this._btn('thumbs').setAttribute('aria-pressed', thumbsOn ? 'true' : 'false');
      this._relabel();
    }

    _btn(act) { return this.root.querySelector(`[data-act="${act}"]`); }

    _relabel() {
      const q = (r) => this.root.querySelector(`[data-role="${r}"]`);
      const set = (act, key, params) => {
        const b = this._btn(act);
        if (!b) return;
        const label = t(key, params);
        b.title = label;
        b.setAttribute('aria-label', label);
      };
      q('back-label').textContent = t('viewer.back');
      set('close', 'viewer.backTitle');
      set('thumbs', 'viewer.thumbs');
      set('prev', 'viewer.prev');
      set('next', 'viewer.next');
      set('zoomOut', 'viewer.zoomOut');
      set('zoomIn', 'viewer.zoomIn');
      set('fitPage', 'viewer.fitPage');
      set('fitWidth', 'viewer.fitWidth');
      set('print', 'viewer.print');
      set('download', 'viewer.download');
      set('fullscreen', this._isFullscreen() ? 'viewer.exitFullscreen' : 'viewer.fullscreen');
      q('print-label').textContent = t('viewer.print');
      q('download-label').textContent = t('viewer.download');
      this.pageInput.setAttribute('aria-label', t('viewer.pageInput'));
      this.thumbsEl.setAttribute('aria-label', t('viewer.thumbs'));
      this.stage.setAttribute('aria-label', t('viewer.document'));
      this.root.querySelector('.wm-docv-bar').setAttribute('aria-label', t('viewer.toolbar'));
      q('of').textContent = this.pages.length ? t('viewer.of', { total: this.pages.length }) : '';
      for (const p of this.pages) {
        p.el.setAttribute('aria-label', t('viewer.pageLabel', { n: p.n }));
        if (p.thumbEl) p.thumbEl.setAttribute('aria-label', t('viewer.pageLabel', { n: p.n }));
      }
      this._renderMeta();
      if (this.statusKey) this._setStatus(t(this.statusKey), this.statusState, this.statusKey);
    }

    _renderMeta() {
      if (!this.root) return;
      const info = this.info || {};
      const q = (r) => this.root.querySelector(`[data-role="${r}"]`);
      q('title').textContent = String(info.title || '');
      const name = String(info.name || info.fileName || '');
      q('name').textContent = info.meta ? `${name} · ${info.meta}` : name;
      q('name').title = String(info.fileName || name);
      const extra = q('extra');
      extra.innerHTML = '';
      for (const a of info.actions || []) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'wm-docv-btn wm-docv-labeled';
        b.setAttribute('data-act', `x:${a.id}`);
        b.innerHTML = `${svg(a.icon || 'refresh')}<span></span>`;
        b.querySelector('span').textContent = t(a.labelKey);
        b.title = t(a.titleKey || a.labelKey);
        b.setAttribute('aria-label', b.title);
        extra.appendChild(b);
      }
      this._syncControls();
    }

    _syncControls() {
      const has = !!(this.doc && this.pages.length);
      for (const act of ['prev', 'next', 'zoomIn', 'zoomOut', 'fitPage', 'fitWidth', 'print', 'download']) {
        const b = this._btn(act);
        if (b) b.disabled = !has;
      }
      this.pageInput.disabled = !has;
      if (has) {
        this._btn('prev').disabled = this.current <= 1;
        this._btn('next').disabled = this.current >= this.pages.length;
        this._btn('zoomIn').disabled = this._zoom() >= MAX_ZOOM - 1e-6;
        this._btn('zoomOut').disabled = this._zoom() <= MIN_ZOOM + 1e-6;
      }
      this._btn('fitPage').setAttribute('aria-pressed', String(has && this.mode === 'page-fit'));
      this._btn('fitWidth').setAttribute('aria-pressed', String(has && this.mode === 'page-width'));
      const zoom = this.root.querySelector('[data-role="zoom"]');
      zoom.textContent = has ? `${Math.round(this._zoom() * 100)} %` : '';
    }

    _setStatus(text, state, key) {
      if (!this.statusEl) return;
      this.statusKey = key || null;
      this.statusState = state || '';
      this.statusEl.hidden = !text;
      this.statusEl.setAttribute('data-state', state || '');
      this.statusEl.setAttribute('role', state === 'error' ? 'alert' : 'status');
      this.statusEl.querySelector('[data-role="status-text"]').textContent = text || '';
      this.root.classList.toggle('is-busy', state === 'busy');
    }

    _show() {
      if (this.isOpen) return;
      this.isOpen = true;
      this.root.hidden = false;
      if (!this.embedded) document.documentElement.classList.add('wm-docv-open');
      document.addEventListener('keydown', this._onKey, true);
      this._focusStage();
    }

    _focusStage() { if (this.embedded) return; try { this.stage.focus({ preventScroll: true }); } catch (_) {} }

    _isFullscreen() {
      const el = document.fullscreenElement || document.webkitFullscreenElement;
      return !!el && el === this.root;
    }

    _fsChanged() {
      if (!this.root) return;
      const on = this._isFullscreen();
      const b = this._btn('fullscreen');
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.innerHTML = svg(on ? 'exitFullscreen' : 'fullscreen');
      const label = t(on ? 'viewer.exitFullscreen' : 'viewer.fullscreen');
      b.title = label;
      b.setAttribute('aria-label', label);
      this.root.classList.toggle('is-fullscreen', on);
    }

    // --------------------------------------------------------------- loading ---
    async _load() {
      const gen = ++this.gen;
      this._setStatus(t('viewer.loading'), 'busy', 'viewer.loading');
      try {
        const lib = await loadPdfjs();
        if (gen !== this.gen || !this.blob) return;
        if (!this.url) { this.url = URL.createObjectURL(this.blob); stats.urlsCreated += 1; }
        if (!sharedWorker) sharedWorker = new lib.PDFWorker({ name: 'touracle-docviewer' });
        const task = lib.getDocument({
          url: this.url,
          worker: sharedWorker,
          standardFontDataUrl: BASE + 'standard_fonts/',
          isEvalSupported: false,
          enableXfa: false,
        });
        this.loadingTask = task;
        const doc = await task.promise;
        if (gen !== this.gen) { try { doc.destroy(); } catch (_) {} return; }
        this.doc = doc;
        this.loadingTask = null;
        stats.docsLoaded += 1;
        const pdfPages = await Promise.all(Array.from({ length: doc.numPages }, (_, i) => doc.getPage(i + 1)));
        if (gen !== this.gen) return;
        this._layout(pdfPages);
        this._setStatus('');
      } catch (e) {
        if (gen !== this.gen) return;
        try { console.error('[DocViewer]', e); } catch (_) {}
        this._setStatus(t('viewer.error'), 'error', 'viewer.error');
      }
    }

    _layout(pdfPages) {
      this.pagesEl.innerHTML = '';
      this.thumbsEl.innerHTML = '';
      this.pages = pdfPages.map((page, i) => {
        const vp = page.getViewport({ scale: 1 });
        const el = document.createElement('div');
        el.className = 'wm-docv-page';
        el.setAttribute('data-page', String(i + 1));
        el.setAttribute('role', 'img');
        this.pagesEl.appendChild(el);
        const thumbEl = document.createElement('button');
        thumbEl.type = 'button';
        thumbEl.className = 'wm-docv-thumb';
        thumbEl.setAttribute('data-page', String(i + 1));
        const frame = document.createElement('span');
        frame.className = 'wm-docv-thumb-frame';
        frame.style.width = `${THUMB_W}px`;
        frame.style.height = `${Math.round(THUMB_W * vp.height / vp.width)}px`;
        const num = document.createElement('span');
        num.className = 'wm-docv-thumb-no';
        num.textContent = String(i + 1);
        thumbEl.append(frame, num);
        this.thumbsEl.appendChild(thumbEl);
        return { n: i + 1, page, w: vp.width, h: vp.height, el, thumbEl, frame, canvas: null, renderedScale: 0, task: null, near: false, thumbNear: false, thumbDone: false, links: false };
      });
      this.maxW = Math.max(...this.pages.map((p) => p.w));
      this.maxH = Math.max(...this.pages.map((p) => p.h));
      try { if (this._io) this._io.disconnect(); } catch (_) {}
      try { if (this._tio) this._tio.disconnect(); } catch (_) {}
      const byEl = new Map(this.pages.map((p) => [p.el, p]));
      const byThumb = new Map(this.pages.map((p) => [p.thumbEl, p]));
      this._io = new IntersectionObserver((entries) => {
        for (const en of entries) { const p = byEl.get(en.target); if (p) p.near = en.isIntersecting; }
        this._schedule();
      }, { root: this.stage, rootMargin: '60% 0px 60% 0px' });
      this._tio = new IntersectionObserver((entries) => {
        for (const en of entries) { const p = byThumb.get(en.target); if (p) p.thumbNear = en.isIntersecting; }
        this._schedule();
      }, { root: this.thumbsEl, rootMargin: '200px 0px' });
      for (const p of this.pages) { this._io.observe(p.el); this._tio.observe(p.thumbEl); }
      this.current = 1;
      this.mode = this.info.mode || 'page-fit';
      this._setMode(this.mode, true);
      this._relabel();
      this.goTo(1);
    }

    _releaseDoc() {
      this.gen += 1;
      clearTimeout(this._renderTimer);
      for (const task of this.tasks) { try { task.cancel(); } catch (_) {} }
      this.tasks.clear();
      if (this.thumbTask) { try { this.thumbTask.cancel(); } catch (_) {} this.thumbTask = null; }
      try { if (this._io) this._io.disconnect(); } catch (_) {}
      try { if (this._tio) this._tio.disconnect(); } catch (_) {}
      this._io = this._tio = null;
      for (const p of this.pages) {
        if (p.canvas) { p.canvas.width = 0; p.canvas.height = 0; }
        for (const c of p.frame.querySelectorAll('canvas')) { c.width = 0; c.height = 0; }
      }
      if (this.pagesEl) this.pagesEl.innerHTML = '';
      if (this.thumbsEl) this.thumbsEl.innerHTML = '';
      this.pages = [];
      if (this.loadingTask) { try { this.loadingTask.destroy(); } catch (_) {} this.loadingTask = null; }
      if (this.doc) {
        try { this.doc.destroy(); } catch (_) {}
        this.doc = null;
        stats.docsDestroyed += 1;
      }
      this._cancelPrint();
      if (this.root) { this.root.querySelector('[data-role="of"]').textContent = ''; this.pageInput.value = ''; this._syncControls(); }
    }

    _revokeUrl() {
      if (!this.url) return;
      URL.revokeObjectURL(this.url);
      stats.urlsRevoked += 1;
      this.url = null;
    }

    // ------------------------------------------------------------ zoom / fit ---
    _zoom() { return this.scale / PX_PER_PT; }

    _fitScale(mode) {
      const cs = getComputedStyle(this.pagesEl);
      const padX = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
      const padY = (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0);
      const w = Math.max(80, this.stage.clientWidth - padX - 2);
      const h = Math.max(80, this.stage.clientHeight - padY - 2);
      if (mode === 'page-width') return w / this.maxW;
      const p = this.pages[this.current - 1] || this.pages[0];
      return Math.min(w / p.w, h / p.h);
    }

    _setMode(mode, quiet) {
      if (!this.pages.length) return;
      this.mode = mode;
      this._applyScale(this._fitScale(mode), quiet);
    }

    _setZoom(zoom, mode) {
      if (!this.pages.length) return;
      this.mode = mode || 'custom';
      this._applyScale(Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, zoom)) * PX_PER_PT);
    }

    _applyScale(scale, quiet) {
      if (!this.pages.length) return;
      const changed = Math.abs(scale - this.scale) > 1e-6;
      // Keep the reading position: same fraction of the current page at the top.
      const p = this.pages[this.current - 1];
      const top = this._pageTop(p);
      const frac = p.el.offsetHeight ? (this.stage.scrollTop - top) / p.el.offsetHeight : 0;
      const cx = this.stage.scrollWidth > this.stage.clientWidth
        ? (this.stage.scrollLeft + this.stage.clientWidth / 2) / this.stage.scrollWidth : 0.5;
      this.scale = scale;
      for (const pg of this.pages) {
        pg.el.style.width = `${Math.round(pg.w * scale)}px`;
        pg.el.style.height = `${Math.round(pg.h * scale)}px`;
      }
      if (changed || !quiet) {
        this.lockUntil = performance.now() + 250;
        this.stage.scrollTop = Math.max(0, this._pageTop(p) + frac * p.el.offsetHeight);
        this.stage.scrollLeft = Math.max(0, cx * this.stage.scrollWidth - this.stage.clientWidth / 2);
      }
      if (changed) {
        // Rendered pages stay (scaled by CSS) until the new rendering replaces them.
        for (const pg of this.pages) if (pg.task) { try { pg.task.cancel(); } catch (_) {} }
        clearTimeout(this._renderTimer);
        this._renderTimer = setTimeout(() => this._schedule(), 120);
      } else {
        this._schedule();
      }
      this._syncControls();
    }

    // ------------------------------------------------------------ navigation ---
    _pageTop(p) { return p.el.offsetTop; }

    _onScroll() {
      if (!this.pages.length) return;
      if (this._scrollRaf) return;
      this._scrollRaf = requestAnimationFrame(() => {
        this._scrollRaf = 0;
        const wait = this.lockUntil - performance.now();
        if (wait > 0) {                      // just navigated: look again once the jump has settled
          clearTimeout(this._lockTimer);
          this._lockTimer = setTimeout(() => this._onScroll(), wait + 20);
          return;
        }
        const top = this.stage.scrollTop;
        const bottom = top + this.stage.clientHeight;
        let best = this.current, bestOverlap = -1;
        if (top <= 1) best = 1;
        else if (bottom >= this.stage.scrollHeight - 1) best = this.pages.length;
        else {
          for (const p of this.pages) {
            const a = p.el.offsetTop, b = a + p.el.offsetHeight;
            const ov = Math.min(b, bottom) - Math.max(a, top);
            if (ov > bestOverlap + 0.5) { bestOverlap = ov; best = p.n; }
            if (a > bottom) break;
          }
        }
        if (best !== this.current) { this.current = best; this._indicate(); }
        this._schedule();
      });
    }

    _indicate() {
      if (!this.pages.length) return;
      if (document.activeElement !== this.pageInput) this.pageInput.value = String(this.current);
      for (const p of this.pages) {
        const on = p.n === this.current;
        p.thumbEl.classList.toggle('is-current', on);
        if (on) p.thumbEl.setAttribute('aria-current', 'page'); else p.thumbEl.removeAttribute('aria-current');
      }
      const cur = this.pages[this.current - 1];
      if (cur && !this.root.classList.contains('is-thumbs-off')) {
        const tb = this.thumbsEl, el = cur.thumbEl;
        if (el.offsetTop < tb.scrollTop || el.offsetTop + el.offsetHeight > tb.scrollTop + tb.clientHeight) {
          tb.scrollTop = Math.max(0, el.offsetTop - (tb.clientHeight - el.offsetHeight) / 2);
        }
      }
      this._syncControls();
    }

    _key(e) {
      if (!this.isOpen || e.defaultPrevented) return;
      const tgt = e.target;
      // Leave dialogs above the viewer (e.g. the TourBook options) alone; embedded, only
      // keys typed inside the viewer are ours.
      if (this.embedded ? !(tgt && this.root.contains(tgt)) : (tgt && tgt !== document.body && !this.root.contains(tgt))) return;
      const other = Array.from(document.querySelectorAll('[aria-modal="true"]'))
        .some((el) => !this.root.contains(el) && el.offsetParent !== null);
      if (other) return;
      if ((e.metaKey || e.ctrlKey) && (e.key === 'p' || e.key === 'P')) { e.preventDefault(); this.print(); return; }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (tgt === this.pageInput) {
        if (e.key === 'Escape') { e.preventDefault(); this._indicate(); this._focusStage(); }
        return;
      }
      const k = e.key;
      if (k === 'Escape') { if (!this._isFullscreen() && !this.embedded) { e.preventDefault(); this.close(); } return; }
      if (tgt && tgt.tagName === 'BUTTON' && (k === 'Enter' || k === ' ')) return;
      if (k === 'ArrowRight' || k === 'PageDown') { e.preventDefault(); this.next(); }
      else if (k === 'ArrowLeft' || k === 'PageUp') { e.preventDefault(); this.prev(); }
      else if (k === 'Home') { e.preventDefault(); this.goTo(1); }
      else if (k === 'End') { e.preventDefault(); this.goTo(this.pages.length); }
      else if (k === '+' || k === '=') { e.preventDefault(); this.zoomIn(); }
      else if (k === '-' || k === '_') { e.preventDefault(); this.zoomOut(); }
      else if (k === 'Tab' && !this.embedded) this._trapTab(e);
    }

    _trapTab(e) {
      const items = Array.from(this.root.querySelectorAll('button:not([disabled]), input:not([disabled]), [tabindex="0"], a[href]'))
        .filter((el) => el.offsetParent !== null);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }

    // ------------------------------------------------------------- rendering ---
    _schedule() {
      if (this._scheduled) return;
      this._scheduled = requestAnimationFrame(() => { this._scheduled = 0; this._pump(); });
    }

    _pump() {
      if (!this.isOpen || !this.pages.length) return;
      const cur = this.current;
      // Release pages far from the view.
      for (const p of this.pages) {
        if (!p.near && Math.abs(p.n - cur) > KEEP_RADIUS && p.canvas && !p.task) {
          p.canvas.width = 0; p.canvas.height = 0; p.canvas.remove(); p.canvas = null; p.renderedScale = 0;
          p.el.classList.remove('is-rendered');
        }
        if (!p.near && p.task && Math.abs(p.n - cur) > KEEP_RADIUS) { try { p.task.cancel(); } catch (_) {} }
      }
      const todo = this.pages
        .filter((p) => p.near && !p.task && Math.abs(p.renderedScale - this.scale) > 1e-6)
        .sort((a, b) => Math.abs(a.n - cur) - Math.abs(b.n - cur));
      while (this.tasks.size < 2 && todo.length) this._renderPage(todo.shift());
      if (!this.tasks.size && !todo.length && !this.thumbTask && !this.root.classList.contains('is-thumbs-off')) {
        const th = this.pages.filter((p) => p.thumbNear && !p.thumbDone)
          .sort((a, b) => Math.abs(a.n - cur) - Math.abs(b.n - cur))[0];
        if (th) this._renderThumb(th);
      }
    }

    async _renderPage(p) {
      const gen = this.gen, scale = this.scale;
      const dpr = Math.min(3, Math.max(1, window.devicePixelRatio || 1));
      let px = scale * dpr;
      if (p.w * p.h * px * px > MAX_CANVAS_PIXELS) px = Math.sqrt(MAX_CANVAS_PIXELS / (p.w * p.h));
      const vp = p.page.getViewport({ scale: px });
      const canvas = document.createElement('canvas');
      canvas.width = Math.floor(vp.width);
      canvas.height = Math.floor(vp.height);
      canvas.className = 'wm-docv-canvas';
      const task = p.page.render({ canvasContext: canvas.getContext('2d', { alpha: false }), viewport: vp, background: '#ffffff' });
      p.task = task;
      this.tasks.add(task);
      let ok = false;
      try { await task.promise; ok = true; } catch (e) { if (!isCancel(e)) { try { console.warn('[DocViewer] page', p.n, e); } catch (_) {} } }
      this.tasks.delete(task);
      p.task = null;
      if (!ok || gen !== this.gen || Math.abs(scale - this.scale) > 1e-6) {
        canvas.width = 0; canvas.height = 0;
        if (gen === this.gen) this._schedule();
        return;
      }
      stats.renders += 1;
      if (p.canvas) { p.canvas.width = 0; p.canvas.height = 0; p.canvas.remove(); }
      p.el.insertBefore(canvas, p.el.firstChild);
      p.canvas = canvas;
      p.renderedScale = scale;
      p.el.classList.add('is-rendered');
      if (!p.links) this._addLinks(p, gen);
      this._schedule();
    }

    async _renderThumb(p) {
      const gen = this.gen;
      const dpr = Math.min(2, Math.max(1, window.devicePixelRatio || 1));
      const vp = p.page.getViewport({ scale: (THUMB_W * dpr) / p.w });
      const canvas = document.createElement('canvas');
      canvas.width = Math.floor(vp.width);
      canvas.height = Math.floor(vp.height);
      const task = p.page.render({ canvasContext: canvas.getContext('2d', { alpha: false }), viewport: vp, background: '#ffffff' });
      this.thumbTask = task;
      let ok = false;
      try { await task.promise; ok = true; } catch (_) {}
      if (this.thumbTask === task) this.thumbTask = null;
      if (!ok || gen !== this.gen) { canvas.width = 0; canvas.height = 0; if (gen === this.gen) this._schedule(); return; }
      p.frame.appendChild(canvas);
      p.thumbDone = true;
      this._schedule();
    }

    /** Clickable links of the PDF (e.g. the photo credit), positioned in % of the page. */
    async _addLinks(p, gen) {
      p.links = true;
      let annots = [];
      try { annots = await p.page.getAnnotations({ intent: 'display' }); } catch (_) { return; }
      if (gen !== this.gen) return;
      const vp = p.page.getViewport({ scale: 1 });
      for (const a of annots) {
        if (a.subtype !== 'Link' || (!a.url && !a.dest)) continue;
        const [x1, y1, x2, y2] = vp.convertToViewportRectangle(a.rect);
        const el = document.createElement('a');
        el.className = 'wm-docv-link';
        el.style.left = `${(Math.min(x1, x2) / vp.width) * 100}%`;
        el.style.top = `${(Math.min(y1, y2) / vp.height) * 100}%`;
        el.style.width = `${(Math.abs(x2 - x1) / vp.width) * 100}%`;
        el.style.height = `${(Math.abs(y2 - y1) / vp.height) * 100}%`;
        if (a.url && /^https?:\/\//i.test(a.url)) {
          el.href = a.url;
          el.target = '_blank';
          el.rel = 'noopener noreferrer';
          el.title = a.url;
        } else if (a.dest) {
          el.href = '#';
          el.addEventListener('click', async (ev) => {
            ev.preventDefault();
            try {
              const dest = typeof a.dest === 'string' ? await this.doc.getDestination(a.dest) : a.dest;
              const ref = Array.isArray(dest) ? dest[0] : null;
              const idx = typeof ref === 'number' ? ref : await this.doc.getPageIndex(ref);
              this.goTo(idx + 1);
            } catch (_) {}
          });
        } else continue;
        p.el.appendChild(el);
      }
    }

    // ----------------------------------------------------------------- print ---
    _printFrame() {
      this._cancelPrint();
      const f = document.createElement('iframe');
      f.className = 'wm-docv-printframe';
      f.setAttribute('aria-hidden', 'true');
      f.tabIndex = -1;
      f.addEventListener('load', () => {
        try {
          const hook = DocViewer.printHook;
          if (typeof hook === 'function') hook(f, 'frame');
          else { f.contentWindow.focus(); f.contentWindow.print(); }
        } catch (_) {
          this._printRaster();
        }
      }, { once: true });
      f.src = this.url;
      document.body.appendChild(f);
      this.printFrame = f;
    }

    async _printRaster() {
      this._cancelPrint();
      const job = { cancelled: false, urls: [], el: null, style: null };
      this.printJob = job;
      const gen = this.gen;
      this._setStatus(t('viewer.preparingPrint'), 'busy', 'viewer.preparingPrint');
      const box = document.createElement('div');
      box.className = 'wm-docv-print';
      job.el = box;
      try {
        for (const p of this.pages) {
          const vp = p.page.getViewport({ scale: PRINT_DPI / 72 });
          const c = document.createElement('canvas');
          c.width = Math.floor(vp.width);
          c.height = Math.floor(vp.height);
          await p.page.render({ canvasContext: c.getContext('2d', { alpha: false }), viewport: vp, background: '#ffffff', intent: 'print' }).promise;
          const blob = await new Promise((res) => c.toBlob(res, 'image/jpeg', 0.92));
          c.width = 0; c.height = 0;
          if (job.cancelled || gen !== this.gen) return;
          const url = URL.createObjectURL(blob);
          job.urls.push(url);
          const img = document.createElement('img');
          img.src = url;
          img.alt = '';
          img.style.aspectRatio = `${p.w} / ${p.h}`;
          box.appendChild(img);
        }
        const first = this.pages[0];
        const mm = (pt) => `${Math.round((pt / 72) * 25.4 * 10) / 10}mm`;
        const style = document.createElement('style');
        style.textContent = `@page { size: ${mm(first.w)} ${mm(first.h)}; margin: 0; }`;
        job.style = style;
        document.head.appendChild(style);
        document.body.appendChild(box);
        await Promise.all(Array.from(box.querySelectorAll('img')).map((im) => (im.decode ? im.decode().catch(() => {}) : null)));
        if (job.cancelled || gen !== this.gen) return;
        this._setStatus('');
        document.documentElement.classList.add('wm-docv-printing');
        const done = () => { window.removeEventListener('afterprint', done); if (this.printJob === job) this._cancelPrint(); };
        window.addEventListener('afterprint', done);
        const hook = DocViewer.printHook;
        if (typeof hook === 'function') hook(box, 'raster');
        else window.print();
      } catch (e) {
        if (this.printJob === job) { this._cancelPrint(); this._setStatus(t('viewer.printError'), 'error', 'viewer.printError'); }
      }
    }

    _cancelPrint() {
      if (this.printFrame) { this.printFrame.remove(); this.printFrame = null; }
      const job = this.printJob;
      if (job) {
        job.cancelled = true;
        for (const u of job.urls) URL.revokeObjectURL(u);
        if (job.el) job.el.remove();
        if (job.style) job.style.remove();
        this.printJob = null;
        document.documentElement.classList.remove('wm-docv-printing');
        if (this.statusKey === 'viewer.preparingPrint') this._setStatus('');
      }
    }
  }

  DocViewer.printHook = null;     // tests: replaces the browser print call
  let shared = null;
  window.TouracleDocViewer = {
    shared() { if (!shared) shared = new DocViewer(); return shared; },
    create() { return new DocViewer(); },
    loadPdfjs,
    stats: () => ({ ...stats }),
    setPrintHook(fn) { DocViewer.printHook = typeof fn === 'function' ? fn : null; },
  };
})();

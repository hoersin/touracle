/* Touracle TourBook PDF — 5. rendering.
 *
 *   TouracleTourBook.render(input, options) -> { doc, model, pages }
 *
 * input    the TourBook input collected by map.js (_tourBookCollectInput)
 * options  { jsPDF, t(key, params), locale, sections: [module ids], fonts, now }
 *
 * The pipeline: model.buildModel (data) -> page modules (layout + components) ->
 * footers -> jsPDF document. Fonts: Inter (SIL OFL, frontend/fonts) embedded; when
 * the font files cannot be loaded the standard Helvetica is used with ASCII symbols.
 */
(function (root) {
  'use strict';
  const NS = (root.TouracleTourBook = root.TouracleTourBook || {});
  const L = NS.layout;
  const C = NS.components;
  const isNum = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));

  const FONT_FILES = { normal: 'Inter-Regular.ttf', semibold: 'Inter-SemiBold.ttf', bold: 'Inter-Bold.ttf' };
  let FONT_CACHE = null;

  function toBase64(buf) {
    const bytes = new Uint8Array(buf);
    let s = '';
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) s += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    return root.btoa(s);
  }

  async function loadFonts(baseUrl = '/frontend/fonts/') {
    if (FONT_CACHE) return FONT_CACHE;
    const out = {};
    for (const [style, file] of Object.entries(FONT_FILES)) {
      const r = await root.fetch(baseUrl + file, { cache: 'force-cache' });
      if (!r.ok) throw new Error(`font ${file}: HTTP ${r.status}`);
      out[style] = toBase64(await r.arrayBuffer());
    }
    FONT_CACHE = out;
    return out;
  }

  function makeFormat(locale, t) {
    const nf = {};
    const n = (v, d) => {
      const k = `${d}`;
      if (!nf[k]) nf[k] = new Intl.NumberFormat(locale, { minimumFractionDigits: d, maximumFractionDigits: d });
      return isNum(v) ? nf[k].format(Number(v)) : '—';
    };
    const date = (iso, o) => {
      try {
        if (!iso) return '';
        return new Intl.DateTimeFormat(locale, { ...o, timeZone: 'UTC' }).format(new Date(`${String(iso).slice(0, 10)}T00:00:00Z`));
      } catch (_) { return String(iso || ''); }
    };
    let regions = null;
    try { regions = new Intl.DisplayNames([locale], { type: 'region' }); } catch (_) { regions = null; }
    const fmt = {
      int: (v) => n(Math.round(Number(v)), 0),
      dec: (v, d) => n(v, d),
      km: (v) => n(v, 1),
      temp: (v) => (isNum(v) ? `${n(v, 0)} °C` : '—'),
      tempRange: (a, b) => `${n(a, 0)}–${n(b, 0)} °C`,
      weekday: (iso) => date(iso, { weekday: 'short' }),
      dayMonth: (iso) => date(iso, { day: 'numeric', month: 'short' }),
      dayMonthWeekday: (iso) => date(iso, { weekday: 'short', day: 'numeric', month: 'short' }),
      dateLong: (iso) => date(iso, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }),
      dateRange: (a, b) => (a && b && a !== b ? `${fmt.dateLong(a)} – ${fmt.dateLong(b)}` : fmt.dateLong(a || b)),
      country: (code) => {
        try { return (regions && regions.of(code)) || code; } catch (_) { return code; }
      },
      coord: (lat, lon) => `${n(Math.abs(lat), 2)}° ${lat >= 0 ? 'N' : 'S'}, ${n(Math.abs(lon), 2)}° ${lon >= 0 ? 'E' : 'W'}`,
      overnightStatus: (s) => (String(s || '').toLowerCase() === 'booked' ? t('overnight.status.booked') : t('overnight.status.planned')),
      weatherBasis: (cl) => {
        const years = Array.isArray(cl.years) ? cl.years.filter(isNum) : [];
        if (cl.mode === 'forecast') return t('pdf.basis.forecast');
        if (cl.mode === 'historical-year' && isNum(cl.year)) return t('pdf.basis.year', { year: cl.year });
        if (years.length >= 2 && years[0] !== years[years.length - 1]) return t('pdf.basis.medianYears', { from: years[0], to: years[years.length - 1] });
        if (years.length) return t('pdf.basis.medianYear', { year: years[0] });
        return t('pdf.basis.median');
      },
    };
    return fmt;
  }

  /** Module ids in document order; `sections` limits them (the cover always comes first). */
  function selectModules(model, sections) {
    const wanted = Array.isArray(sections) && sections.length ? new Set(sections) : null;
    return NS.pages.MODULES.filter((m) => (!wanted || wanted.has(m.id)) && m.available(model));
  }

  function footers(ctx) {
    const { doc, theme: th } = ctx;
    const total = doc.getNumberOfPages();
    for (let i = 1; i <= total; i++) {
      doc.setPage(i);
      const x = th.margin.left, w = th.page.w - th.margin.left - th.margin.right;
      C.drawC(ctx, 'rule', 0.25);
      doc.line(x, th.footerY - 3.2, x + w, th.footerY - 3.2);
      const mid = x + w / 2 + 12;
      L.setType(ctx, 'micro');
      const expW = ctx.exportedLabel ? L.measure(ctx, ctx.exportedLabel) : 0;
      // The title gives way (ellipsis) before it reaches the centred date.
      L.text(ctx, ctx.t('pdf.footer', { title: ctx.model.titleShort }), x, th.footerY - 1.6, 'micro', { maxWidth: Math.max(20, mid - expW / 2 - 4 - x) });
      if (ctx.exportedLabel) L.text(ctx, ctx.exportedLabel, mid, th.footerY - 1.6, 'micro', { align: 'center' });
      L.text(ctx, ctx.t('export.page', { n: i, total }), x + w, th.footerY - 1.6, 'micro', { align: 'right', type: { weight: 'semibold', color: 'muted' } });
    }
  }

  async function render(input, options = {}) {
    const jsPDF = options.jsPDF || (root.jspdf && root.jspdf.jsPDF);
    if (!jsPDF) throw new Error('jsPDF is not available');
    const tRaw = typeof options.t === 'function' ? options.t : (k) => k;
    const locale = options.locale || 'en';
    const model = NS.model.buildModel(input, options.modelEnv || {});
    const theme = L.makeTheme(options.format);
    const doc = new jsPDF({ orientation: theme.orientation, unit: 'mm', format: 'a4', compress: true });
    let weights = { normal: 'normal', semibold: 'semibold', bold: 'bold' };
    let symbols = true;
    if (options.fonts && options.fonts.normal) {
      for (const [style, file] of Object.entries(FONT_FILES)) {
        doc.addFileToVFS(file, options.fonts[style]);
        doc.addFont(file, 'Inter', style);
      }
      theme.font = 'Inter';
    } else {
      theme.font = 'helvetica';
      weights = { normal: 'normal', semibold: 'bold', bold: 'bold' };
      symbols = false;
    }
    // Symbols the fallback font cannot draw.
    const sym = symbols ? (s) => s : (s) => String(s).replace(/→/g, '->').replace(/↑/g, '+').replace(/↓/g, '-').replace(/✓/g, 'x').replace(/…/g, '...');
    const t = (k, p) => sym(tRaw(k, p));
    const fmt = makeFormat(locale, t);
    model.titleShort = `${NS.pages.placeName({ fmt }, model.startPlace)} – ${NS.pages.placeName({ fmt }, model.endPlace)}`.replace(/^ – | – $/g, '') || model.title;

    const pages = [];
    let fresh = true;
    let pluralRules = null;
    try { pluralRules = new Intl.PluralRules(locale); } catch (_) { pluralRules = null; }
    const plural = (base, n) => t(`${base}.${pluralRules && pluralRules.select(Number(n)) === 'one' ? 'one' : 'other'}`, { n });
    const ctx = {
      doc, theme, t, fmt, model, weights, sym, plural, placements: [],
      // Optional cover photo: { id, data (base64 JPEG), width, height, title, author,
      // license, license_url, source, page_url }.
      cover: options.cover && options.cover.data ? options.cover : null,
      newPage(meta = {}) {
        if (fresh) fresh = false; else doc.addPage('a4', theme.orientation);
        pages.push({ ...meta });
        return pages.length;
      },
    };
    // Text drawing goes through layout.setType: honour the weight mapping and symbols.
    const setFont = doc.setFont.bind(doc);
    doc.setFont = (family, style) => setFont(family, weights[style] || style);
    const text = doc.text.bind(doc);
    doc.text = (str, x, y, o) => text(Array.isArray(str) ? str.map(sym) : sym(str), x, y, o);
    const exported = options.now ? new Date(options.now) : new Date();
    ctx.exportedLabel = t('pdf.exportedOn', { date: fmt.dateLong(exported.toISOString().slice(0, 10)) });

    const modules = selectModules(model, options.sections);
    // Topographic map images are fetched before layout (modules draw synchronously).
    ctx.maps = {};
    // Portrait: the notes on the route sit under the map's stage index (no near-empty page).
    ctx.mapExtraH = theme.orientation === 'portrait' && modules.some((m) => m.id === 'map') ? NS.pages.routeNotesHeight(ctx) : 0;
    const plan = NS.maps ? NS.maps.plan(model, theme, { modules: modules.map((m) => m.id), coverPhoto: !!ctx.cover, mapExtraH: ctx.mapExtraH }) : [];
    if (plan.length && typeof options.mapImage === 'function') {
      let next = 0;
      const worker = async () => {
        while (next < plan.length) {
          const req = plan[next++];
          try {
            const data = await options.mapImage(req);
            if (data) ctx.maps[req.key] = { ...req, data };
          } catch (_) {}
        }
      };
      await Promise.all([worker(), worker(), worker()]);
    }
    for (const mod of modules) mod.render(ctx);
    if (!pages.length) ctx.newPage({});
    footers(ctx);
    doc.setDocumentProperties({
      title: `${t('pdf.brand')} – ${model.titleShort}`,
      subject: t('pdf.coverKicker'),
      creator: 'Touracle',
      keywords: 'Touracle, TourBook',
      ...(ctx.cover ? { subject: `${t('pdf.coverKicker')} · ${t('pdf.cover.credit', { title: ctx.cover.title || '', author: ctx.cover.author || '', license: ctx.cover.license || '', source: ctx.cover.source || '' })} ${ctx.cover.page_url || ''}`.trim() } : {}),
    });
    if (options.now) {
      try { doc.setCreationDate(exported); } catch (_) {}
      try { doc.setFileId('0123456789abcdef0123456789abcdef'); } catch (_) {}
    }
    return { doc, model, pages, format: theme.format, maps: Object.keys(ctx.maps).sort(), mapPlan: plan.map((r) => ({ key: r.key, z: r.z, w: r.w, h: r.h })),
      modules: modules.map((m) => m.id), placements: ctx.placements,
      cover: ctx.cover && modules.some((m) => m.id === 'overview') ? { id: ctx.cover.id || null, source: ctx.cover.source || '' } : null };
  }

  NS.render = render;
  NS.loadFonts = loadFonts;
  NS.makeFormat = makeFormat;
  NS.SECTIONS = () => NS.pages.MODULES.map((m) => ({ id: m.id, labelKey: m.labelKey }));
})(typeof window !== 'undefined' ? window : globalThis);

/* Touracle TourBook PDF — 4. page modules.
 *
 * Each module renders one section of the TourBook through the shared layout and
 * components. Modules are registered in document order; the renderer runs the ones
 * selected in the export options. New sections are added by registering another
 * module ({ id, labelKey, available(model), render(ctx) }) — nothing else changes.
 *
 * Formats (ctx.theme.format): every module takes its frame from the theme and composes
 * its page for the orientation — portrait (editorial A4), landscape (A4 landscape:
 * side-by-side compositions, wider tables) and ridebook (the landscape system with one
 * page per riding stage instead of the stage table).
 */
(function (root) {
  'use strict';
  const NS = (root.TouracleTourBook = root.TouracleTourBook || {});
  const L = NS.layout;
  const C = NS.components;
  const M = () => NS.maps;
  const isNum = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
  const MODULES = [];
  const ORDER = ['overview', 'map', 'roadbook', 'climate', 'terrain', 'journal'];

  function register(mod) {
    const i = MODULES.findIndex((m) => m.id === mod.id);
    if (i >= 0) MODULES.splice(i, 1, mod); else MODULES.push(mod);
    MODULES.sort((a, b) => (ORDER.indexOf(a.id) + 1 || 99) - (ORDER.indexOf(b.id) + 1 || 99));
  }

  // ------------------------------------------------------------- shared bits ---
  /** Content frame of the page: x, w, right edge, orientation flags. */
  function frameOf(ctx) {
    const th = ctx.theme;
    const x = th.margin.left, w = th.page.w - th.margin.left - th.margin.right;
    return { x, w, r: x + w, land: th.orientation === 'landscape', ride: th.format === 'ridebook', bottom: th.footerY - 7 };
  }

  function placeName(ctx, p, opts = {}) {
    if (!p) return '';
    if (p.isCoordinate) return ctx.fmt.coord(p.lat, p.lon);
    if (opts.withCountry && p.country) return `${p.name}, ${p.country}`;
    return p.name || p.raw || '';
  }

  function stageTitle(ctx, d) {
    return `${placeName(ctx, d.start)} → ${placeName(ctx, d.end)}`;
  }

  /** Running header on inner pages; returns the y where content starts. */
  function runningHeader(ctx, sectionLabel) {
    const th = ctx.theme;
    const x = th.margin.left, w = th.page.w - th.margin.left - th.margin.right;
    const bw = L.text(ctx, ctx.t('pdf.brand'), x, 9.2, 'kicker', { type: { color: 'teal' } });
    L.text(ctx, ctx.model.titleShort, x + bw + 3, 9.2, 'kicker', { type: { color: 'muted', weight: 'normal' }, maxWidth: w * 0.6 - bw });
    L.text(ctx, sectionLabel, x + w, 9.2, 'kicker', { align: 'right', type: { color: 'muted' } });
    C.drawC(ctx, 'rule', 0.25);
    ctx.doc.line(x, 13.2, x + w, 13.2);
    return 19;
  }

  function weatherNote(ctx) {
    return ctx.fmt.weatherBasis(ctx.model.climate);
  }

  function climateLegend(ctx, x, y) {
    C.legend(ctx, x, y, [
      { kind: 'line', color: 'temp', label: ctx.t('pdf.legend.temp') },
      ...(ctx.model.climate.hasRange ? [{ kind: 'band', color: 'tempWash', label: ctx.t('pdf.legend.range') }] : []),
      { kind: 'bar', color: 'rain', label: ctx.t('pdf.legend.rain') },
    ]);
  }

  // ======================================================== 1. overview / cover ===
  register({
    id: 'overview',
    labelKey: 'pdf.section.overview',
    available: () => true,
    render(ctx) {
      const { doc, theme: th, model: m } = ctx;
      const F = frameOf(ctx);
      ctx.newPage({ section: ctx.t('pdf.section.overview'), cover: true });
      const W = th.page.w;
      const heroH = M().boxes.heroH(th);
      const hero = { x: 0, y: 0, w: W, h: heroH };
      // Hero: a cover photo when one was chosen, else the real route on a dark map,
      // else a plain panel.
      const photo = ctx.cover && ctx.cover.data ? ctx.cover : null;
      const titleW = F.land ? 130 : 92;
      if (photo) {
        coverPhoto(ctx, hero, photo);
      } else if (m.route) {
        C.mapView(ctx, hero, m, {
          style: 'hero', focus: { x: titleW + 4, y: 9, w: W - titleW - 4 - 9, h: heroH - 18 },
          stageMarkers: 'dots', labels: 'ends', countries: true,
          reserve: [{ x: 0, y: heroH - 52, w: titleW + 8, h: 52 }, { x: 0, y: 0, w: 70, h: 16 }],
        });
      } else {
        C.fillC(ctx, 'heroSea');
        doc.rect(hero.x, hero.y, hero.w, hero.h, 'F');
      }
      // Legibility scrim behind the title block (left edge, fading out).
      const span = photo ? titleW + 43 : titleW + 20;
      if (!C.fade(ctx, { x: 0, y: 0, w: span, h: heroH }, 'heroSea', photo ? 0.9 : 0.82, 'right', photo ? 1.05 : 1)) {
        const steps = 40;
        C.fillC(ctx, 'heroSea');
        C.alpha(ctx, 1 - Math.pow(1 - 0.8, 1 / steps));
        for (let i = 0; i < steps; i++) doc.rect(0, 0, span * (1 - i / steps), heroH, 'F');
      }
      C.alpha(ctx, 1);
      if (photo) {
        photoCredit(ctx, hero, photo);
        coverInset(ctx);
      }
      const x = F.x;
      L.text(ctx, 'Touracle', x, 9, 'h3', { type: { color: 'paper', size: 10 } });
      L.text(ctx, ctx.t('pdf.coverKicker'), x, 14.2, 'kicker', { type: { color: 'tealLight' } });
      // Title (shrinks to fit two lines).
      const title = m.titleShort;
      let size = 28;
      let lines;
      for (; size >= 18; size -= 1) {
        L.setType(ctx, 'display', { size });
        lines = L.wrap(ctx, title, titleW, 3);
        if (lines.length <= 2) break;
      }
      const tH = L.textHeight(ctx, lines.length, 'display') * (size / th.type.display.size);
      let y = heroH - 16 - tH - 9;
      L.textBlock(ctx, lines, x, y, 'display', { type: { size } });
      y += tH + 3.2;
      const countries = m.countries.map((cn) => ctx.fmt.country(cn.code)).filter(Boolean);
      if (countries.length) {
        L.text(ctx, countries.join('  ·  '), x, y, 'h3', { type: { color: 'tealLight', size: 9.5 }, maxWidth: titleW + 8 });
        y += 5.4;
      }
      C.icon(ctx, 'calendar', x, y - 0.2, 3.2, 'paper');
      L.text(ctx, ctx.fmt.dateRange(m.dateFrom, m.dateTo), x + 4.6, y, 'small', { type: { color: 'paper', weight: 'semibold' }, maxWidth: titleW + 3 });
      y += 4.4;
      L.text(ctx, `${ctx.plural('pdf.rideDays', m.rideDays)} · ${ctx.plural('pdf.restDays', m.restDays)}`, x + 4.6, y, 'small', { type: { color: 'tealLight' } });

      // Tour at a glance.
      let top = heroH + (F.land ? 5.5 : 7);
      top += C.sectionTitle(ctx, x, top, F.w, ctx.t('pdf.atAGlance'), { rule: false });
      const kpis = keyFigures(ctx);
      const perRow = F.land ? 8 : 4;
      const gap = F.land ? 4 : 6;
      const colW = (F.w - (perRow - 1) * gap) / perRow;
      kpis.slice(0, 8).forEach((k, i) => {
        C.kpi(ctx, x + (i % perRow) * (colW + gap), top + Math.floor(i / perRow) * 14, colW, k.v, k.u, k.l, { icon: k.icon });
      });
      top += Math.ceil(Math.min(8, kpis.length) / perRow) * 14 + 2;
      top = missingPanel(ctx, top);

      if (F.land) {
        // Elevation and climate side by side.
        const half = (F.w - 8) / 2;
        const chartH = 38;
        let used = 0;
        if (m.elevation) {
          const ew = m.climate.available ? half : F.w;
          C.sectionTitle(ctx, x, top, ew, ctx.t('pdf.elevationProfile'), { note: m.water.length ? ctx.t('pdf.waterLegend') : '' });
          C.elevationChart(ctx, { x, y: top + 7, w: ew, h: chartH }, m, { stages: true, maxMarker: true, compact: !m.climate.available ? false : true });
          used = 7 + chartH;
        }
        if (m.climate.available) {
          const cx = m.elevation ? x + half + 8 : x;
          const cw = m.elevation ? half : F.w;
          C.sectionTitle(ctx, cx, top, cw, ctx.t('pdf.climateOverview'), { note: weatherNote(ctx) });
          C.climateChart(ctx, { x: cx, y: top + 7, w: cw, h: chartH }, m);
          climateLegend(ctx, cx + 8, top + 7 + chartH + 0.8);
          used = 7 + chartH + 5;
        }
        top += used + (used ? 3 : 0);
      } else {
        if (m.elevation) {
          top += C.sectionTitle(ctx, x, top, F.w, ctx.t('pdf.elevationProfile'), { note: m.water.length ? ctx.t('pdf.waterLegend') : '' });
          C.elevationChart(ctx, { x, y: top, w: F.w, h: 42 }, m, { stages: true, maxMarker: true, compact: true });
          top += 42 + 4;
        }
        if (m.climate.available) {
          top += C.sectionTitle(ctx, x, top, F.w, ctx.t('pdf.climateOverview'), { note: weatherNote(ctx) });
          C.climateChart(ctx, { x, y: top, w: F.w, h: 41 }, m);
          top += 41 + 0.8;
          climateLegend(ctx, x + 8, top);
          top += 6;
        }
      }
      // Highlights (the highest point is already a key figure above).
      const cards = highlightCards(ctx).filter((c) => !(m.highest && c.kind === 'highest')).slice(0, 4);
      const room = th.footerY - 7 - top;
      if (cards.length && room >= 24) {
        top += C.sectionTitle(ctx, x, top, F.w, ctx.t('pdf.highlights'), { rule: false });
        const cw = (F.w - 3 * 4) / 4;
        // One label style for the whole row: capitals only when every label fits.
        L.setType(ctx, 'kicker');
        const caps = cards.every((card) => L.spacedWidth(ctx, String(card.kicker).toUpperCase(), 0.3) <= cw - 12);
        cards.forEach((card, i) => highlightCard(ctx, { x: x + i * (cw + 4), y: top, w: cw, h: Math.min(25, th.footerY - 7 - top) }, card, caps));
      }
    },
  });

  function keyFigures(ctx) {
    const m = ctx.model;
    const T = m.totals;
    const kpis = [
      { icon: 'route', v: ctx.fmt.int(T.distanceKm), u: ctx.t('pdf.unit.km'), l: T.waterKm >= 2 ? ctx.t('pdf.kpi.distanceWater', { km: ctx.fmt.int(T.waterKm) }) : ctx.t('pdf.kpi.distance') },
      { icon: 'mountain', v: ctx.fmt.int(T.gainM), u: ctx.t('unit.ascent'), l: ctx.t('pdf.kpi.gain') },
      { icon: 'calendar', v: String(m.rideDays), u: '', l: `${ctx.t('pdf.kpi.ridingDays')} · ${ctx.plural('pdf.restDays', m.restDays)}` },
      { icon: 'stage', v: ctx.fmt.km(T.avgStageKm), u: ctx.t('pdf.unit.km'), l: ctx.t('pdf.kpi.avgStage') },
      { icon: 'mountain', v: ctx.fmt.int(T.avgGainM), u: ctx.t('unit.ascent'), l: ctx.t('pdf.kpi.avgGain') },
      { icon: 'gauge', v: ctx.fmt.dec(T.climbDensity, 1), u: ctx.t('pdf.unit.mPerKm'), l: T.waterKm >= 2 ? ctx.t('pdf.kpi.densityRiding') : ctx.t('pdf.kpi.density') },
    ];
    if (m.highest) kpis.push({ icon: 'peak', v: ctx.fmt.int(m.highest.elevM), u: ctx.t('pdf.unit.m'), l: ctx.t('pdf.kpi.highest', { n: m.highest.stage || '–' }) });
    if (T.waterKm >= 2) kpis.push({ icon: 'water', v: ctx.fmt.int(T.waterKm), u: ctx.t('pdf.unit.km'), l: ctx.t('pdf.kpi.water', { n: m.water.length }) });
    else if (isNum(T.descentM)) kpis.push({ icon: 'mountain', v: ctx.fmt.int(T.descentM), u: ctx.t('unit.ascent'), l: ctx.t('pdf.kpi.descent') });
    return kpis;
  }

  function missingPanel(ctx, top) {
    const m = ctx.model;
    const F = frameOf(ctx);
    const missing = [];
    if (!m.route) missing.push(ctx.t('pdf.missing.route'));
    if (!m.elevation) missing.push(ctx.t('pdf.missing.elevation'));
    if (!m.climate.available) missing.push(ctx.t('pdf.missing.weather'));
    if (!missing.length) return top;
    const h = 8 + missing.length * 4;
    C.fillC(ctx, 'panel');
    ctx.doc.roundedRect(F.x, top, F.w, h, 1.6, 1.6, 'F');
    L.text(ctx, ctx.t('pdf.missing.title'), F.x + 4, top + 2.6, 'kicker', { type: { color: 'muted' } });
    missing.forEach((line, i) => L.text(ctx, line, F.x + 4, top + 6.6 + i * 4, 'small', { maxWidth: F.w - 8 }));
    return top + h + 5;
  }

  /** Cover photo, scaled to fill the hero without distortion (centre crop). */
  function coverPhoto(ctx, box, photo) {
    const a = Number(photo.width) / Number(photo.height);
    let w = box.w, h = box.w / a;
    if (h < box.h) { h = box.h; w = box.h * a; }
    const x = box.x + (box.w - w) / 2;
    const y = box.y + (box.h - h) * 0.5;
    C.clip(ctx, box, () => {
      ctx.doc.addImage(photo.data, 'JPEG', x, y, w, h, `cover-${photo.id || 'photo'}`, 'NONE');
      // Soft shade along the bottom edge for the credit line.
      if (!C.fade(ctx, { x: box.x, y: box.y + box.h - 14, w: box.w, h: 14 }, 'heroSea', 0.55, 'up', 1.2)) {
        C.fillC(ctx, 'heroSea');
        C.alpha(ctx, 0.3);
        ctx.doc.rect(box.x, box.y + box.h - 7, box.w, 7, 'F');
        C.alpha(ctx, 1);
      }
    });
  }

  /** Small route map in the lower right of the photo: where the tour goes. */
  function coverInset(ctx) {
    const box = M().boxes.coverInset(ctx.theme);
    if (!ctx.maps || !ctx.maps.cover) return;
    const doc = ctx.doc;
    // Soft shadow, then the map in a white frame.
    C.fillC(ctx, 'heroSea');
    C.alpha(ctx, 0.35);
    doc.roundedRect(box.x - 0.2, box.y + 0.9, box.w + 0.4, box.h + 0.4, 1.4, 1.4, 'F');
    C.alpha(ctx, 1);
    C.fillC(ctx, 'paper');
    doc.roundedRect(box.x - 1.1, box.y - 1.1, box.w + 2.2, box.h + 2.2, 1.4, 1.4, 'F');
    M().topoMap(ctx, box, ctx.model, 'cover', { kind: 'inset' });
  }

  /** Photo credit (author, licence, source) at the hero's lower right, linked to the
   *  file page and the licence. */
  function photoCredit(ctx, box, photo) {
    const title = String(photo.title || '').length > 48 ? `${String(photo.title).slice(0, 47)}…` : String(photo.title || '');
    const text = ctx.t('pdf.cover.credit', { title, author: photo.author || '?', license: photo.license || '', source: photo.source || '' });
    const right = box.x + box.w - ctx.theme.margin.right;
    const y = box.y + box.h - 4.3;
    const w = L.text(ctx, text, right, y, 'micro', { align: 'right', maxWidth: 150, type: { color: 'paper', size: 5.6 } });
    try {
      if (photo.page_url) ctx.doc.link(right - w, y - 0.3, w, 2.6, { url: photo.page_url });
    } catch (_) {}
  }

  function highlightCards(ctx) {
    const m = ctx.model;
    const out = [];
    for (const h of m.highlights) {
      if (h.kind === 'highest') {
        out.push({ kind: 'highest', icon: 'peak', kicker: ctx.t('pdf.hl.highest'), value: `${ctx.fmt.int(h.value)} ${ctx.t('pdf.unit.m')}`,
          text: ctx.t('pdf.hl.highestText', { n: h.stage || '–', km: ctx.fmt.int(h.km) }) });
      } else if (h.kind === 'toughest') {
        out.push({ icon: 'mountain', kicker: ctx.t('pdf.hl.toughest'), value: `${ctx.fmt.int(h.stage.gainM)} ${ctx.t('unit.ascent')}`,
          text: ctx.t('pdf.hl.toughestText', { n: h.stage.number, route: stageTitle(ctx, h.stage) }) });
      } else if (h.kind === 'climb') {
        out.push({ icon: 'gauge', kicker: ctx.t('pdf.hl.climb'), value: `${ctx.fmt.int(h.climb.gainM)} ${ctx.t('unit.ascent')}`,
          text: ctx.t('pdf.hl.climbText', { km: ctx.fmt.dec(h.climb.lengthKm, 1), pct: ctx.fmt.dec(h.climb.avgGradePct, 1), n: h.climb.stage }) });
      } else if (h.kind === 'weather') {
        out.push({ icon: 'calendar', kicker: ctx.t('pdf.hl.weather'), value: ctx.plural('pdf.days', h.run.days),
          text: ctx.t('pdf.hl.weatherText', { from: h.run.from.number, to: h.run.to.number }) });
      } else if (h.kind === 'water') {
        out.push({ icon: 'water', kicker: ctx.t('pdf.hl.water'), value: `${ctx.fmt.int(h.crossing.lengthKm)} ${ctx.t('pdf.unit.km')}`,
          text: ctx.t('pdf.hl.waterText', { n: stagesFor(m, h.crossing.fromKm, h.crossing.toKm), km: ctx.fmt.int(h.crossing.fromKm) }) });
      } else if (h.kind === 'overnight') {
        out.push({ icon: 'bed', kicker: ctx.t('pdf.hl.overnight'), value: String(h.count), text: ctx.t('pdf.hl.overnightText') });
      }
    }
    return out;
  }

  function highlightCard(ctx, box, card, caps = true) {
    C.fillC(ctx, 'panel');
    ctx.doc.roundedRect(box.x, box.y, box.w, box.h, 1.6, 1.6, 'F');
    C.fillC(ctx, 'teal');
    ctx.doc.rect(box.x, box.y + 2.5, 0.7, box.h - 5, 'F');
    const x = box.x + 4, w = box.w - 7;
    C.icon(ctx, card.icon, box.x + box.w - 6.6, box.y + 3, 3.4, 'tealMid');
    // Letter-spaced capitals when they fit, otherwise the narrower mixed-case label.
    if (caps) {
      L.text(ctx, card.kicker, x, box.y + 3.5, 'kicker', { type: { charSpace: 0.3 } });
    } else {
      L.text(ctx, card.kicker, x, box.y + 3.2, 'smallStrong', { maxWidth: w - 5, type: { color: 'teal' } });
    }
    L.text(ctx, card.value, x, box.y + 8.4, 'value', { maxWidth: w });
    L.setType(ctx, 'small');
    const lines = L.wrap(ctx, card.text, w, Math.max(1, Math.floor((box.h - 14.5) / 3.3)));
    L.textBlock(ctx, lines, x, box.y + 14, 'small');
  }

  // =============================================================== 2. route map ===
  register({
    id: 'map',
    labelKey: 'pdf.section.map',
    available: (m) => !!m.route,
    render(ctx) {
      const m = ctx.model;
      const F = frameOf(ctx);
      const label = ctx.t('pdf.section.map');
      ctx.newPage({ section: label });
      const y = runningHeader(ctx, label);
      const box = M().boxes.mainMap(ctx.theme, m, ctx.mapExtraH || 0);
      const topo = !!(ctx.maps && ctx.maps.main);
      C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.routeMap'), { style: 'h1', rule: false, note: topo ? ctx.t('pdf.mapSourceTopo') : ctx.t('pdf.mapSource') });
      if (!(topo && M().topoMap(ctx, box, m, 'main', { kind: 'main' }))) {
        const proj = C.mapView(ctx, box, m, { style: 'light', stageMarkers: 'numbered', labels: 'all', countries: true });
        C.drawC(ctx, 'ruleStrong', 0.25);
        ctx.doc.rect(box.x, box.y, box.w, box.h, 'S');
        if (proj) vectorScaleBar(ctx, box, proj);
      }
      // Stage index: under the map (portrait, two columns) or beside it (landscape).
      if (F.land) {
        const lx = box.x + box.w + 6, lw = F.r - lx;
        let ly = box.y;
        L.text(ctx, ctx.t('pdf.dailyStages'), lx, ly, 'kicker', { type: { color: 'muted' } });
        ly += 5.5;
        const rowH = Math.min(4.6, (box.y + box.h - ly) / Math.max(1, m.rides.length));
        m.rides.forEach((d, i) => stageIndexRow(ctx, lx, ly + i * rowH, lw, d, i, rowH));
      } else {
        const top = box.y + box.h + 6;
        const half = Math.ceil(m.rides.length / 2);
        const colW = (F.w - 6) / 2;
        m.rides.forEach((d, i) => {
          const colX = i < half ? F.x : F.x + colW + 6;
          const ry = top + (i < half ? i : i - half) * 4.6;
          if (ry > ctx.theme.footerY - 9) return;
          stageIndexRow(ctx, colX, ry, colW, d, i, 4.6);
        });
        if (ctx.mapExtraH) {
          const ny = top + Math.min(half, 26) * 4.6 + 4;
          drawRouteNotes(ctx, ny);
          ctx.routeNotesDone = true;
        }
      }
    },
  });

  function stageIndexRow(ctx, x, y, w, d, i, rowH) {
    const topo = !!(ctx.maps && ctx.maps.main);
    const col = topo ? M().ROUTE[i % 2] : null;
    const r = Math.min(1.7, rowH * 0.37);
    if (col) ctx.doc.setFillColor(col); else C.fillC(ctx, i % 2 ? 'tealMid' : 'teal');
    ctx.doc.circle(x + 1.8, y + 1.4, r, 'F');
    L.text(ctx, String(d.number), x + 1.8, y + 1.4 - r * 0.66, 'micro', { align: 'center', type: { color: 'paper', weight: 'bold', size: Math.min(5.4, r * 3.2) } });
    L.setType(ctx, 'small', { weight: 'semibold' });
    const kmW = L.measure(ctx, `${ctx.fmt.km(9999.9)} ${ctx.t('pdf.unit.km')}`);
    L.text(ctx, stageTitle(ctx, d), x + 5, y + 0.1, 'small', { type: { color: 'text', size: rowH < 4 ? 6.4 : 7.2 }, maxWidth: w - 7 - kmW });
    L.text(ctx, `${ctx.fmt.km(d.distanceKm)} ${ctx.t('pdf.unit.km')}`, x + w, y + 0.1, 'small', { align: 'right', type: { color: 'ink', weight: 'semibold', size: rowH < 4 ? 6.4 : 7.2 } });
  }

  function vectorScaleBar(ctx, box, proj) {
    const kmPerMm = 111.32 / proj.scale;
    const km = C.niceStep(28 * kmPerMm, 1);
    const w = km / kmPerMm;
    const x = box.x + 5, y = box.y + box.h - 7;
    C.fillC(ctx, 'paper');
    C.alpha(ctx, 0.85);
    ctx.doc.roundedRect(x - 2, y - 3.6, w + 4 + 16, 7.4, 1, 1, 'F');
    C.alpha(ctx, 1);
    C.drawC(ctx, 'ink', 0.35);
    ctx.doc.line(x, y, x + w, y);
    ctx.doc.line(x, y - 1, x, y + 1);
    ctx.doc.line(x + w, y - 1, x + w, y + 1);
    L.text(ctx, `${ctx.fmt.int(km)} ${ctx.t('pdf.unit.km')}`, x + w + 2, y - 1.2, 'micro', { type: { color: 'ink', weight: 'semibold' } });
  }

  // ========================================================= 3. daily roadbook ===
  /** Columns of the stage table, from the content frame. Landscape: notes get their
   *  own column instead of a line under the row. */
  function rbColumns(ctx) {
    const F = frameOf(ctx);
    if (F.land) {
      const fixed = { no: 14, route: 74, profile: 56, dist: 27, wx: 34 };
      const gap = 3;
      let x = F.x;
      const out = {};
      for (const k of ['no', 'route', 'profile', 'dist', 'wx']) { out[k] = { x, w: fixed[k] }; x += fixed[k] + gap; }
      out.notes = { x: x + 1, w: F.r - x - 1 };
      return out;
    }
    return {
      no: { x: F.x, w: 15 }, route: { x: F.x + 17, w: 64 }, profile: { x: F.x + 84, w: 36 },
      dist: { x: F.x + 123, w: 24 }, wx: { x: F.x + 150, w: 30 }, notes: null,
    };
  }

  function roadbookColumns(ctx, y, RB) {
    const F = frameOf(ctx);
    const lab = (k, key, align) => L.text(ctx, ctx.t(key), align === 'right' ? RB[k].x + RB[k].w : RB[k].x, y, 'kicker', { align, type: { color: 'muted' } });
    lab('no', 'pdf.col.stage');
    lab('route', 'pdf.col.route');
    lab('profile', 'pdf.col.profile');
    lab('dist', 'pdf.col.distance', 'right');
    lab('wx', 'pdf.col.weather');
    if (RB.notes) lab('notes', 'pdf.notes');
    C.drawC(ctx, 'ruleStrong', 0.3);
    ctx.doc.line(F.x, y + 4, F.r, y + 4);
    return y + 5.5;
  }

  function stageRowLayout(ctx, d, RB) {
    const F = frameOf(ctx);
    L.setType(ctx, 'bodyStrong');
    const title = d.ride ? stageTitle(ctx, d) : ctx.t('pdf.restDayAt', { place: placeName(ctx, d.end) });
    const titleLines = L.wrap(ctx, title, RB.route.w, 2);
    L.setType(ctx, 'small');
    const noteLines = d.notes ? L.wrap(ctx, d.notes, RB.notes ? RB.notes.w : F.r - RB.route.x - 12, RB.notes ? 5 : 4) : [];
    const overnight = d.overnight.map((o) => [o.name, ctx.fmt.overnightStatus(o.status)].filter(Boolean).join(' · ')).join('  |  ');
    const overnightLine = overnight ? L.wrap(ctx, overnight, RB.route.w - 4.5, 1) : [];
    const titleH = L.textHeight(ctx, titleLines.length, 'bodyStrong');
    let left = 3 + titleH + 1.6 + 3.2; // title + km line
    if (d.waterKm >= 2) left += 4.2;
    if (overnightLine.length) left += 3.8;
    let main = Math.max(d.ride ? 17 : 11, left + 2.4);
    let notesH = 0;
    if (RB.notes) main = Math.max(main, 3 + L.textHeight(ctx, noteLines.length, 'small') + 2);
    else if (noteLines.length) notesH = L.textHeight(ctx, noteLines.length, 'small') + 2.2;
    return { titleLines, noteLines, overnightLine, main, notesH, h: main + notesH + 1.8 };
  }

  function stageRow(ctx, y, d, lay, scale, RB) {
    const doc = ctx.doc;
    const F = frameOf(ctx);
    if (!d.ride) {
      C.fillC(ctx, 'panelAlt');
      doc.rect(F.x, y + 0.6, F.w, lay.h - 1.2, 'F');
    }
    L.text(ctx, d.ride ? String(d.number).padStart(2, '0') : ctx.t('pdf.restShort'), RB.no.x, y + 3, 'stageNo', { type: d.ride ? {} : { color: 'muted', size: 11 } });
    L.text(ctx, ctx.fmt.weekday(d.dateIso), RB.no.x, y + 10, 'micro', { type: { color: 'muted', weight: 'semibold' } });
    L.text(ctx, ctx.fmt.dayMonth(d.dateIso), RB.no.x, y + 13, 'micro', { type: { color: 'muted' } });
    let ty = y + 3;
    L.textBlock(ctx, lay.titleLines, RB.route.x, ty, 'bodyStrong');
    ty += L.textHeight(ctx, lay.titleLines.length, 'bodyStrong') + 1.6;
    if (d.ride) {
      const kmLine = ctx.t('pdf.kmRange', { from: ctx.fmt.int(d.startKm), to: ctx.fmt.int(d.endKm) });
      const cumLine = ctx.t('pdf.cumulative', { km: ctx.fmt.km(d.cumulativeKm), gain: ctx.fmt.int(d.cumulativeGainM), unit: ctx.t('unit.ascent') });
      L.text(ctx, `${kmLine}   ·   ${cumLine}`, RB.route.x, ty, 'micro', { maxWidth: RB.route.w });
      ty += 3.2;
      if (d.waterKm >= 2) {
        C.pill(ctx, RB.route.x, ty + 0.2, ctx.t('pdf.waterPill', { km: ctx.fmt.int(d.waterKm) }), { fill: 'rainWash', color: 'rain' });
        ty += 4.2;
      }
    }
    if (lay.overnightLine.length) {
      C.icon(ctx, 'bed', RB.route.x, ty + 0.15, 2.9, 'teal');
      L.text(ctx, lay.overnightLine[0], RB.route.x + 4.2, ty + 0.2, 'micro', { type: { color: 'text', weight: 'semibold' } });
    }
    if (d.ride && d.profile && d.profile.x.length > 1) {
      C.miniProfile(ctx, { x: RB.profile.x, y: y + 3.2, w: RB.profile.w, h: 10.5 }, ctx.model, d, scale);
      if (isNum(d.maxElevM)) L.text(ctx, ctx.t('pdf.maxElev', { m: ctx.fmt.int(d.maxElevM) }), RB.profile.x, y + 14.6, 'micro');
    }
    if (d.ride) {
      const vx = RB.dist.x + RB.dist.w;
      const w1 = L.text(ctx, ctx.t('pdf.unit.km'), vx, y + 4.3, 'kpiUnit', { align: 'right', type: { size: 7 } });
      L.text(ctx, ctx.fmt.km(d.distanceKm), vx - w1 - 0.8, y + 2.8, 'value', { align: 'right' });
      L.text(ctx, `↑ ${ctx.fmt.int(d.gainM)} ${ctx.t('unit.ascent')}`, vx, y + 8.6, 'bodyStrong', { align: 'right' });
      if (isNum(d.descentM)) L.text(ctx, `↓ ${ctx.fmt.int(d.descentM)} ${ctx.t('unit.ascent')}`, vx, y + 12.4, 'micro', { align: 'right' });
    }
    const wx = RB.wx.x;
    if (isNum(d.tempC) || isNum(d.rainMm)) {
      if (d.icon) C.weatherIcon(ctx, wx + 3.4, y + 6.2, 6.4, d.icon);
      const tx = wx + 8.6;
      if (isNum(d.tempC)) L.text(ctx, ctx.fmt.temp(d.tempC), tx, y + 2.8, 'value');
      if (isNum(d.tempLowC) && isNum(d.tempHighC)) L.text(ctx, ctx.fmt.tempRange(d.tempLowC, d.tempHighC), tx, y + 7.6, 'micro');
      if (isNum(d.rainMm)) L.text(ctx, `${ctx.fmt.dec(d.rainMm, 1)} ${ctx.t('pdf.unit.mm')}`, tx, y + 10.6, 'micro', { type: { color: 'rain', weight: 'semibold' } });
      if (d.goodWeather === true) C.pill(ctx, tx, y + 13.4, ctx.t('pdf.goodWeather'));
    } else {
      L.text(ctx, '—', wx + 8.6, y + 3, 'value', { type: { color: 'faint' } });
    }
    if (RB.notes) {
      if (lay.noteLines.length) L.textBlock(ctx, lay.noteLines, RB.notes.x, y + 3, 'small', { type: { color: 'text' } });
      else if (d.ride) C.ruledLines(ctx, RB.notes.x, y + 4.5, RB.notes.w, lay.main - 6, 5.6);
    } else if (lay.noteLines.length) {
      const ny = y + lay.main;
      L.text(ctx, ctx.t('pdf.notes'), RB.route.x, ny, 'micro', { type: { color: 'teal', weight: 'semibold' } });
      L.textBlock(ctx, lay.noteLines, RB.route.x + 12, ny - 0.4, 'small', { type: { color: 'text' } });
    }
    C.drawC(ctx, 'rule', 0.22);
    doc.line(F.x, y + lay.h, F.r, y + lay.h);
  }

  register({
    id: 'roadbook',
    labelKey: 'pdf.section.roadbook',
    available: (m) => m.days.length > 0,
    render(ctx) {
      if (ctx.theme.format === 'ridebook') { rideBook(ctx); return; }
      const m = ctx.model;
      const F = frameOf(ctx);
      const RB = rbColumns(ctx);
      const label = ctx.t('pdf.section.roadbook');
      let first = true;
      const flow = new L.Flow(ctx, {
        meta: { section: label },
        header: (c) => {
          let y = runningHeader(c, label);
          if (first) {
            y += C.sectionTitle(c, F.x, y, F.w, ctx.t('pdf.dailyStages'), { style: 'h1', rule: false,
              note: m.equalSplit ? ctx.t('pdf.equalSplitNote') : '' }) + 1;
            first = false;
          }
          return roadbookColumns(c, y, RB);
        },
      });
      const longest = Math.max(1, ...m.rides.map((d) => d.endKm - d.startKm));
      const scale = { mmPerKm: RB.profile.w / longest, minM: m.elevation ? Math.min(0, m.elevation.min) : 0, maxM: m.elevation ? Math.max(200, m.elevation.max) : 200 };
      for (const d of m.days) {
        const lay = stageRowLayout(ctx, d, RB);
        const y = flow.place(lay.h);
        stageRow(ctx, y, d, lay, scale, RB);
      }
      // Practical notes (the key figures are on the cover; not repeated here).
      practicalNotesBlock(ctx, flow);
    },
  });

  function routeNoteLines(ctx, width) {
    L.setType(ctx, 'small');
    return practicalNotes(ctx).map((n) => L.wrap(ctx, n, width));
  }

  /** Height of the notes block (title + notes) at the full content width. */
  function routeNotesHeight(ctx) {
    const lines = routeNoteLines(ctx, frameOf(ctx).w - 4);
    if (!lines.length) return 0;
    return 4 + 7.5 + lines.reduce((s, ls) => s + L.textHeight(ctx, ls.length, 'small') + 1.8, 0);
  }

  function drawRouteNotes(ctx, y) {
    const F = frameOf(ctx);
    const lines = routeNoteLines(ctx, F.w - 4);
    if (!lines.length) return y;
    y += C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.practicalNotes'));
    lines.forEach((ls) => {
      C.fillC(ctx, 'teal');
      ctx.doc.circle(F.x + 1, y + 1.3, 0.55, 'F');
      L.textBlock(ctx, ls, F.x + 4, y, 'small', { type: { color: 'text' } });
      y += L.textHeight(ctx, ls.length, 'small') + 1.8;
    });
    return y;
  }

  function practicalNotesBlock(ctx, flow) {
    if (ctx.routeNotesDone) return;
    const F = frameOf(ctx);
    const notes = practicalNotes(ctx);
    if (!notes.length) return;
    L.setType(ctx, 'small');
    const noteLines = notes.map((n) => L.wrap(ctx, n, F.w - 4));
    const notesH = noteLines.reduce((s, ls) => s + L.textHeight(ctx, ls.length, 'small') + 1.8, 0);
    flow.gap(6);
    let y;
    if (flow.started && flow.remaining() < 7.5 + notesH) {
      // A page of their own: the plain running header, not the stage table's columns.
      ctx.newPage({ section: ctx.t('pdf.section.roadbook') });
      y = runningHeader(ctx, ctx.t('pdf.section.roadbook'));
    } else {
      y = flow.place(7.5 + notesH);
    }
    y += C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.practicalNotes'));
    noteLines.forEach((ls) => {
      C.fillC(ctx, 'teal');
      ctx.doc.circle(F.x + 1, y + 1.3, 0.55, 'F');
      L.textBlock(ctx, ls, F.x + 4, y, 'small', { type: { color: 'text' } });
      y += L.textHeight(ctx, ls.length, 'small') + 1.8;
    });
  }

  // ----------------------------------------------------------------- Ride Book ---
  /** One landscape page per day: stage map, profile, weather, facts, overnight stay,
   *  notes — the page to carry on the handlebar bag. */
  function rideBook(ctx) {
    const m = ctx.model;
    const label = ctx.t('pdf.section.roadbook');
    for (const d of m.days) {
      ctx.newPage({ section: label, stage: d.ride ? d.number : null });
      if (d.ride) ridePage(ctx, d, label);
      else restPage(ctx, d, label);
    }
    // Practical notes after the last stage page, if there is room; else on a new page.
    const flow = new L.Flow(ctx, { meta: { section: label }, header: (c) => runningHeader(c, label) });
    practicalNotesBlock(ctx, flow);
  }

  function rideHeader(ctx, d, label, y) {
    const F = frameOf(ctx);
    const noW = L.text(ctx, String(d.number).padStart(2, '0'), F.x, y - 0.5, 'stageNo', { type: { size: 30 } });
    const tx = F.x + noW + 5;
    L.text(ctx, `${ctx.t('pdf.stageN', { n: d.number })} · ${ctx.fmt.dateLong(d.dateIso)}`, tx, y, 'kicker');
    L.setType(ctx, 'h1');
    const titleW = F.w - (tx - F.x) - 118;
    const lines = L.wrap(ctx, stageTitle(ctx, d), titleW, 1);
    L.textBlock(ctx, lines, tx, y + 3.6, 'h1');
    const kmLine = ctx.t('pdf.kmRange', { from: ctx.fmt.int(d.startKm), to: ctx.fmt.int(d.endKm) });
    const cumLine = ctx.t('pdf.cumulative', { km: ctx.fmt.km(d.cumulativeKm), gain: ctx.fmt.int(d.cumulativeGainM), unit: ctx.t('unit.ascent') });
    L.text(ctx, `${kmLine}   ·   ${cumLine}`, tx, y + 11.6, 'small', { maxWidth: titleW });
    // Key figures at the right.
    const figs = [
      [ctx.fmt.km(d.distanceKm), ctx.t('pdf.unit.km'), ctx.t('pdf.kpi.distance')],
      [ctx.fmt.int(d.gainM), ctx.t('unit.ascent'), ctx.t('pdf.kpi.gain')],
      [isNum(d.descentM) ? ctx.fmt.int(d.descentM) : '—', ctx.t('unit.ascent'), ctx.t('pdf.kpi.descent')],
      [isNum(d.maxElevM) ? ctx.fmt.int(d.maxElevM) : '—', ctx.t('pdf.unit.m'), ctx.t('pdf.kpi.maxElev')],
    ];
    const fw = 27, fx0 = F.r - figs.length * fw - (figs.length - 1) * 3;
    figs.forEach((f, i) => C.kpi(ctx, fx0 + i * (fw + 3), y + 0.5, fw, f[0], f[1], f[2]));
  }

  function ridePage(ctx, d, label) {
    const m = ctx.model;
    const F = frameOf(ctx);
    const y = runningHeader(ctx, label);
    rideHeader(ctx, d, label, y);
    // Stage map.
    const box = M().boxes.stageMap(ctx.theme);
    const key = `stage-${d.number}`;
    if (!(ctx.maps && ctx.maps[key] && M().topoMap(ctx, box, m, key, { kind: 'stage', stage: d }))) {
      const coords = M().routeSlice(m.route || { coords: [], km: [] }, d.startKm, d.endKm);
      if (coords.length > 1) {
        C.mapView(ctx, box, m, { style: 'light', stageMarkers: 'numbered', labels: 'all', bbox: M().bboxOf(coords) });
      } else {
        C.fillC(ctx, 'panel');
        ctx.doc.rect(box.x, box.y, box.w, box.h, 'F');
      }
      C.drawC(ctx, 'ruleStrong', 0.25);
      ctx.doc.rect(box.x, box.y, box.w, box.h, 'S');
    }
    // Right column: weather, facts, overnight, notes.
    const rx = box.x + box.w + 7, rw = F.r - rx;
    let ry = box.y;
    ry = weatherCard(ctx, rx, ry, rw, d) + 4;
    ry = stageFacts(ctx, rx, ry, rw, d) + 3;
    ry = overnightBlock(ctx, rx, ry, rw, d) + 3;
    notesBlock(ctx, rx, ry, rw, box.y + box.h - ry, d);
    // Stage profile across the page.
    const py = box.y + box.h + 5;
    const ph = F.bottom - py;
    if (m.elevation && ph > 18) {
      L.text(ctx, ctx.t('pdf.elevationProfile'), F.x, py, 'kicker', { type: { color: 'muted' } });
      C.elevationChart(ctx, { x: F.x, y: py + 3, w: F.w, h: ph - 3 }, m, { range: { fromKm: d.startKm, toKm: d.endKm }, maxMarker: true });
    }
  }

  function restPage(ctx, d, label) {
    const F = frameOf(ctx);
    let y = runningHeader(ctx, label);
    L.text(ctx, ctx.t('pdf.restShort'), F.x, y - 0.5, 'stageNo', { type: { size: 24, color: 'muted' } });
    L.text(ctx, ctx.fmt.dateLong(d.dateIso), F.x + 30, y, 'kicker');
    L.text(ctx, ctx.t('pdf.restDayAt', { place: placeName(ctx, d.end) }), F.x + 30, y + 3.6, 'h1', { maxWidth: F.w - 30 });
    y += 20;
    const half = (F.w - 10) / 2;
    let ly = weatherCard(ctx, F.x, y, half, d) + 4;
    ly = overnightBlock(ctx, F.x, ly, half, d) + 3;
    notesBlock(ctx, F.x + half + 10, y, half, F.bottom - y, d);
  }

  function weatherCard(ctx, x, y, w, d) {
    const doc = ctx.doc;
    const h = 24;
    C.fillC(ctx, 'panel');
    doc.roundedRect(x, y, w, h, 1.6, 1.6, 'F');
    L.text(ctx, ctx.t('pdf.col.weather'), x + 3.5, y + 2.6, 'kicker', { type: { color: 'muted' } });
    if (!(isNum(d.tempC) || isNum(d.rainMm))) {
      L.text(ctx, ctx.t('pdf.noWeather'), x + 3.5, y + 9, 'small', { maxWidth: w - 7 });
      return y + h;
    }
    if (d.icon) C.weatherIcon(ctx, x + 9, y + 14, 11, d.icon);
    const tx = x + 18;
    if (isNum(d.tempC)) L.text(ctx, ctx.fmt.temp(d.tempC), tx, y + 7.2, 'value', { type: { size: 15 } });
    if (isNum(d.tempLowC) && isNum(d.tempHighC)) L.text(ctx, ctx.fmt.tempRange(d.tempLowC, d.tempHighC), tx, y + 13.6, 'small');
    const parts = [];
    if (isNum(d.rainMm)) parts.push(`${ctx.fmt.dec(d.rainMm, 1)} ${ctx.t('pdf.unit.mm')}`);
    if (isNum(d.windMs)) parts.push(`${ctx.fmt.dec(d.windMs, 1)} ${ctx.t('pdf.unit.ms')}`);
    if (parts.length) L.text(ctx, parts.join(' · '), tx, y + 17.4, 'small', { type: { color: 'rain', weight: 'semibold' }, maxWidth: w - (tx - x) - 2 });
    if (d.goodWeather === true) C.pill(ctx, x + w - 3 - ((() => { L.setType(ctx, 'micro', { weight: 'semibold' }); return L.measure(ctx, ctx.t('pdf.goodWeather')) + 3; })()), y + 2, ctx.t('pdf.goodWeather'));
    return y + h;
  }

  function stageFacts(ctx, x, y, w, d) {
    const m = ctx.model;
    const facts = [];
    const climbs = (m.climbs || []).filter((cb) => cb.stage === d.number).sort((a, b) => b.gainM - a.gainM).slice(0, 3);
    for (const cb of climbs) {
      facts.push(ctx.t('pdf.climbFact', { km: ctx.fmt.int(cb.fromKm - d.startKm), len: ctx.fmt.dec(cb.lengthKm, 1), gain: ctx.fmt.int(cb.gainM), pct: ctx.fmt.dec(cb.avgGradePct, 1) }));
    }
    if (d.waterKm >= 2) facts.push(ctx.t('pdf.waterPill', { km: ctx.fmt.int(d.waterKm) }));
    if (!facts.length) return y;
    L.text(ctx, ctx.t('pdf.stageFacts'), x, y, 'kicker', { type: { color: 'muted' } });
    let fy = y + 4.4;
    L.setType(ctx, 'small');
    for (const f of facts) {
      const ls = L.wrap(ctx, f, w - 3.5, 2);
      C.fillC(ctx, 'teal');
      ctx.doc.circle(x + 1, fy + 1.3, 0.55, 'F');
      L.textBlock(ctx, ls, x + 3.5, fy, 'small', { type: { color: 'text' } });
      fy += L.textHeight(ctx, ls.length, 'small') + 1.4;
    }
    return fy;
  }

  function overnightBlock(ctx, x, y, w, d) {
    if (!d.overnight.length) return y;
    L.text(ctx, ctx.t('pdf.accommodation'), x, y, 'kicker', { type: { color: 'muted' } });
    let oy = y + 4.4;
    L.setType(ctx, 'small');
    for (const o of d.overnight.slice(0, 2)) {
      C.icon(ctx, 'bed', x, oy + 0.1, 2.9, 'teal');
      L.text(ctx, [o.name, ctx.fmt.overnightStatus(o.status)].filter(Boolean).join(' · '), x + 4.2, oy, 'smallStrong', { maxWidth: w - 4.2 });
      oy += 3.6;
      const info = [o.address, o.phone, o.website].filter(Boolean).join(' · ');
      if (info) {
        const ls = L.wrap(ctx, info, w - 4.2, 2);
        L.textBlock(ctx, ls, x + 4.2, oy, 'micro');
        oy += L.textHeight(ctx, ls.length, 'micro') + 1.4;
      }
    }
    return oy;
  }

  function notesBlock(ctx, x, y, w, h, d) {
    if (h < 12) return;
    L.text(ctx, ctx.t('pdf.notes'), x, y, 'kicker', { type: { color: 'muted' } });
    let ny = y + 4.6;
    if (d.notes) {
      L.setType(ctx, 'small');
      const ls = L.wrap(ctx, d.notes, w, Math.max(1, Math.floor((h - 6) / 3.4)));
      L.textBlock(ctx, ls, x, ny, 'small', { type: { color: 'text' } });
      ny += L.textHeight(ctx, ls.length, 'small') + 2;
    }
    if (y + h - ny > 6) C.ruledLines(ctx, x, ny, w, y + h - ny, 6.2);
  }

  /** Stage numbers a km range touches, as "2" or "2–3". */
  function stagesFor(m, fromKm, toKm) {
    const ns = m.rides.filter((d) => Math.min(d.endKm, toKm) - Math.max(d.startKm, fromKm) > 0.5).map((d) => d.number);
    if (!ns.length) return '–';
    return ns.length === 1 ? String(ns[0]) : `${ns[0]}–${ns[ns.length - 1]}`;
  }

  /** Short, factual notes derived from the TourBook (no advice beyond the data). */
  function practicalNotes(ctx) {
    const m = ctx.model;
    const out = [];
    const hard = m.rides.filter((d) => d.gainM > 0).sort((a, b) => b.gainM - a.gainM).slice(0, 3).sort((a, b) => a.number - b.number);
    if (hard.length) {
      out.push(ctx.t('pdf.note.hardest', { list: hard.map((d) => d.number).join(', '),
        gain: ctx.fmt.int(hard.reduce((s, d) => s + d.gainM, 0)), unit: ctx.t('unit.ascent') }));
    }
    for (const w of m.water) {
      out.push(ctx.t('pdf.note.water', { km: ctx.fmt.int(w.lengthKm), from: ctx.fmt.int(w.fromKm), to: ctx.fmt.int(w.toKm), n: stagesFor(m, w.fromKm, w.toKm) }));
    }
    const cl = m.climate;
    if (cl.available && cl.minDay && cl.maxDay) {
      out.push(ctx.t('pdf.note.temps', { cold: ctx.fmt.temp(cl.minDay.tempC), coldN: cl.minDay.number, warm: ctx.fmt.temp(cl.maxDay.tempC), warmN: cl.maxDay.number }));
    }
    if (cl.available && cl.wettest && cl.wettest.rainMm >= 1) {
      out.push(ctx.t('pdf.note.wettest', { n: cl.wettest.number, mm: ctx.fmt.dec(cl.wettest.rainMm, 1), days: cl.rainDays }));
    }
    if (m.equalSplit) out.push(ctx.t('pdf.note.equalSplit'));
    const unnamed = m.rides.filter((d) => d.end.isCoordinate).map((d) => d.number);
    if (unnamed.length) out.push(ctx.t('pdf.note.unnamed', { list: unnamed.join(', ') }));
    if (cl.available) out.push(ctx.t('pdf.note.weatherBasis', { basis: weatherNote(ctx) }));
    return out;
  }

  // ============================================================ 4. climate report ===
  register({
    id: 'climate',
    labelKey: 'pdf.section.climate',
    available: (m) => m.climate.available,
    render(ctx) {
      const m = ctx.model;
      const cl = m.climate;
      const F = frameOf(ctx);
      const label = ctx.t('pdf.section.climate');
      ctx.newPage({ section: label });
      let y = runningHeader(ctx, label);
      y += C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.climateReport'), { style: 'h1', rule: false }) + 0.5;
      L.text(ctx, weatherNote(ctx), F.x, y, 'small', { type: { color: 'teal', weight: 'semibold' }, maxWidth: F.w });
      y += 7;
      const k = [
        [isNum(cl.meanTempC) ? ctx.fmt.dec(cl.meanTempC, 1) : '—', '°C', ctx.t('pdf.kpi.meanTemp')],
        [cl.hasRange ? `${ctx.fmt.int(cl.typicalLowC)}–${ctx.fmt.int(cl.typicalHighC)}` : '—', '°C', ctx.t('pdf.kpi.typicalRange')],
        [ctx.fmt.dec(cl.totalRainMm, 1), ctx.t('pdf.unit.mm'), ctx.t('pdf.kpi.totalRainDays', { n: cl.rainDays })],
        [cl.goodKnown ? `${cl.goodDays} / ${cl.goodKnown}` : '—', '', ctx.t('pdf.kpi.goodDays')],
      ];
      if (cl.hasWind) k.push([ctx.fmt.dec(cl.meanWindMs, 1), ctx.t('pdf.unit.ms'), ctx.t('pdf.kpi.wind', { head: cl.headwindDays, tail: cl.tailwindDays })]);
      if (F.land) {
        // Chart left, key figures stacked at the right.
        const kw = 52;
        const cw = F.w - kw - 8;
        C.climateChart(ctx, { x: F.x, y, w: cw, h: 60 }, m);
        climateLegend(ctx, F.x + 8, y + 61);
        k.forEach((v, i) => C.kpi(ctx, F.x + cw + 8, y + i * 13, kw, v[0], v[1], v[2]));
        y += Math.max(68, k.length * 13) + 3;
      } else {
        C.climateChart(ctx, { x: F.x, y, w: F.w, h: 62 }, m);
        y += 63;
        climateLegend(ctx, F.x + 8, y);
        y += 9;
        const kw = (F.w - (k.length - 1) * 5) / k.length;
        k.forEach((v, i) => C.kpi(ctx, F.x + i * (kw + 5), y, kw, v[0], v[1], v[2]));
        y += 19;
      }
      // Table by day; continues on further pages for long tours.
      const cols = climateColumns(ctx);
      const head = { day: '#', date: ctx.t('pdf.col.date'), stage: ctx.t('pdf.col.route'), icon: '', temp: '°C', range: ctx.t('pdf.col.range'), rain: ctx.t('pdf.unit.mm'), wind: ctx.t('pdf.unit.ms'), good: '✓' };
      const tableHead = (ty) => {
        for (const c of cols) L.text(ctx, head[c.k], c.right ? c.x + c.w : c.x, ty, 'kicker', { align: c.right ? 'right' : 'left', type: { color: 'muted' } });
        return ty + 4.6;
      };
      y += C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.climateByDay'));
      y = tableHead(y);
      const flow = new L.Flow(ctx, { meta: { section: label }, header: (c) => tableHead(runningHeader(c, label)) });
      flow.started = true;
      flow.y = y;
      const rowH = 5.8;
      m.days.forEach((d, i) => {
        const ry = flow.place(rowH) + 0.9;
        if (i % 2 === 0) { C.fillC(ctx, 'panelAlt'); ctx.doc.rect(F.x, ry - 0.9, F.w, rowH, 'F'); }
        const cy = ry + rowH / 2 - 2.0;
        const col = (key) => cols.find((q) => q.k === key);
        L.text(ctx, d.ride ? String(d.number) : ctx.t('pdf.restShort'), col('day').x, cy, 'small', { type: { color: 'ink', weight: 'semibold' } });
        L.text(ctx, ctx.fmt.dayMonthWeekday(d.dateIso), col('date').x, cy, 'small');
        L.text(ctx, d.ride ? stageTitle(ctx, d) : ctx.t('pdf.restDayAt', { place: placeName(ctx, d.end) }), col('stage').x, cy, 'small', { type: { color: 'text' }, maxWidth: col('stage').w });
        if (d.icon) C.weatherIcon(ctx, col('icon').x + 3.5, ry + rowH / 2 - 0.8, 4.4, d.icon);
        const r = (key, v) => { const c = col(key); L.text(ctx, v, c.x + c.w, cy, 'small', { align: 'right', type: { color: 'ink' } }); };
        r('temp', isNum(d.tempC) ? ctx.fmt.dec(d.tempC, 1) : '—');
        r('range', isNum(d.tempLowC) && isNum(d.tempHighC) ? `${ctx.fmt.dec(d.tempLowC, 0)}–${ctx.fmt.dec(d.tempHighC, 0)}` : '—');
        r('rain', isNum(d.rainMm) ? ctx.fmt.dec(d.rainMm, 1) : '—');
        r('wind', isNum(d.windMs) ? ctx.fmt.dec(d.windMs, 1) : '—');
        r('good', d.goodWeather === true ? '✓' : (d.goodWeather === false ? '·' : ''));
      });
      flow.gap(5);
      // Wind along the route, where the page has room for it.
      if (cl.hasWind && flow.remaining() >= 44) {
        const wy = flow.place(40);
        windChart(ctx, { x: F.x, y: wy, w: F.w, h: 38 }, m);
        flow.gap(4);
      }
      L.setType(ctx, 'micro');
      const about = L.wrap(ctx, ctx.t('pdf.climateAbout'), F.w, 4);
      const ah = L.textHeight(ctx, about.length, 'micro');
      if (flow.remaining() >= ah) L.textBlock(ctx, about, F.x, flow.place(ah), 'micro');
    },
  });

  function climateColumns(ctx) {
    const F = frameOf(ctx);
    const stageW = F.w - 118;
    const defs = [['day', 9], ['date', 20], ['stage', stageW], ['icon', 8], ['temp', 15, true], ['range', 18, true], ['rain', 14, true], ['wind', 12, true], ['good', 8, true]];
    let x = F.x;
    return defs.map(([k, w, right]) => { const c = { k, x, w, right: !!right }; x += w + 2; return c; });
  }

  /** Effective wind per riding day: tailwind up, headwind down (m/s along the route). */
  function windChart(ctx, box, model) {
    const doc = ctx.doc;
    const rides = model.rides.filter((d) => isNum(d.windMs));
    if (!rides.length) return;
    C.sectionTitle(ctx, box.x, box.y, box.w, ctx.t('pdf.windTitle'), { note: ctx.t('pdf.windNote') });
    const plot = { x: box.x + 9, y: box.y + 9, w: box.w - 10, h: box.h - 14 };
    const vals = rides.map((d) => (isNum(d.windEffect) ? d.windEffect * d.windMs : 0));
    const vmax = Math.max(1, ...vals.map((v) => Math.abs(v)));
    const mid = plot.y + plot.h / 2;
    C.drawC(ctx, 'ruleStrong', 0.22);
    doc.line(plot.x, mid, plot.x + plot.w, mid);
    L.text(ctx, `+${ctx.fmt.int(vmax)}`, plot.x - 1.4, plot.y - 1, 'micro', { align: 'right' });
    L.text(ctx, `−${ctx.fmt.int(vmax)}`, plot.x - 1.4, plot.y + plot.h - 1.8, 'micro', { align: 'right' });
    const bw = plot.w / rides.length;
    rides.forEach((d, i) => {
      const v = vals[i];
      const h = (Math.abs(v) / vmax) * (plot.h / 2);
      doc.setFillColor(v >= 0 ? '#2e8b57' : '#d9734e');
      if (h > 0.05) doc.rect(plot.x + i * bw + bw * 0.2, v >= 0 ? mid - h : mid, bw * 0.6, h, 'F');
      if (bw >= 3.2 || i % Math.ceil(3.2 / bw) === 0) L.text(ctx, String(d.number), plot.x + i * bw + bw / 2, plot.y + plot.h + 0.8, 'micro', { align: 'center' });
    });
    C.legend(ctx, plot.x, box.y + box.h - 1.4, [
      { kind: 'bar', color: '#2e8b57', label: ctx.t('pdf.windTail') },
      { kind: 'bar', color: '#d9734e', label: ctx.t('pdf.windHead') },
    ]);
  }

  // ======================================================= 5. terrain & difficulty ===
  register({
    id: 'terrain',
    labelKey: 'pdf.section.terrain',
    available: (m) => !!m.elevation,
    render(ctx) {
      const m = ctx.model;
      const F = frameOf(ctx);
      const label = ctx.t('pdf.section.terrain');
      ctx.newPage({ section: label });
      let y = runningHeader(ctx, label);
      y += C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.terrainTitle'), { style: 'h1', rule: false }) + 4;
      const items = m.rides.map((d) => ({
        label: ctx.t('pdf.stageShort', { n: d.number }),
        value: d.gainM,
        valueLabel: `${ctx.fmt.int(d.gainM)} ${ctx.t('unit.ascent')} · ${isNum(d.climbDensity) ? ctx.fmt.dec(d.climbDensity, 1) : '—'} ${ctx.t('pdf.unit.mPerKm')}`,
        color: 'teal',
      }));
      const total = m.gradients.reduce((s, b) => s + b.km, 0) || 1;
      const gItems = m.gradients.map((b) => ({
        label: ctx.t(`pdf.grad.${b.key}`), value: b.km,
        valueLabel: `${ctx.fmt.int(b.km)} ${ctx.t('pdf.unit.km')} · ${ctx.fmt.int((b.km / total) * 100)} %`,
        color: b.key.startsWith('down') ? 'tealLight' : (b.key === 'flat' ? 'ruleStrong' : 'teal'),
      }));
      const aBins = m.altitudes.filter((b) => b.km > 0.05 || b.from === 0);
      const aItems = aBins.map((b) => ({ label: `${ctx.fmt.int(b.from)}–${ctx.fmt.int(b.to)} ${ctx.t('pdf.unit.m')}`, value: b.km, valueLabel: `${ctx.fmt.int(b.km)} ${ctx.t('pdf.unit.km')}`, color: 'tealMid' }));
      if (F.land) {
        // Stage difficulty left; gradients and altitude stacked at the right.
        const lw = (F.w - 10) * 0.52, rx = F.x + lw + 10, rw = F.r - rx;
        C.sectionTitle(ctx, F.x, y, lw, ctx.t('pdf.stageDifficulty'), { note: ctx.t('pdf.stageDifficultyNote') });
        const rowH = Math.max(2.6, Math.min(4.6, 80 / Math.max(1, items.length)));
        const bh = items.length * rowH;
        C.bars(ctx, { x: F.x, y: y + 7.5, w: lw, h: bh }, items, { labelW: 16, valueW: 34, rowH });
        let ry = y;
        C.sectionTitle(ctx, rx, ry, rw, ctx.t('pdf.gradientDist'));
        C.bars(ctx, { x: rx, y: ry + 7.5, w: rw, h: gItems.length * 4.2 }, gItems, { labelW: 19, valueW: 24, rowH: 4.2 });
        ry += 7.5 + gItems.length * 4.2 + 4;
        C.sectionTitle(ctx, rx, ry, rw, ctx.t('pdf.altitudeDist'));
        const aRow = Math.min(4.2, Math.max(2.6, (y + 7.5 + Math.max(bh, 80) - ry - 7.5) / Math.max(1, aItems.length)));
        C.bars(ctx, { x: rx, y: ry + 7.5, w: rw, h: aItems.length * aRow }, aItems.slice().reverse(), { labelW: 23, valueW: 14, rowH: aRow });
        ry += 7.5 + aItems.length * aRow;
        y = Math.max(y + 7.5 + bh, ry) + 6;
      } else {
        y += C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.stageDifficulty'), { note: ctx.t('pdf.stageDifficultyNote') });
        const bh = Math.min(items.length * 4.6, 70);
        C.bars(ctx, { x: F.x, y, w: F.w, h: bh }, items, { labelW: 16, valueW: 34, rowH: 4.6 });
        y += bh + 6;
        const half = (F.w - 8) / 2;
        C.sectionTitle(ctx, F.x, y, half, ctx.t('pdf.gradientDist'));
        C.sectionTitle(ctx, F.x + half + 8, y, half, ctx.t('pdf.altitudeDist'));
        y += 7.5;
        const dh = Math.max(gItems.length, aItems.length) * 4.4;
        C.bars(ctx, { x: F.x, y, w: half, h: gItems.length * 4.4 }, gItems, { labelW: 19, valueW: 24, rowH: 4.4 });
        C.bars(ctx, { x: F.x + half + 8, y, w: half, h: aItems.length * 4.4 }, aItems.slice().reverse(), { labelW: 23, valueW: 14, rowH: 4.4 });
        y += dh + 6;
      }
      // Climbs.
      const climbs = m.climbs.slice().sort((a, b) => b.gainM - a.gainM).slice(0, 10).sort((a, b) => a.fromKm - b.fromKm);
      if (climbs.length && y < ctx.theme.footerY - 30) {
        y += C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.longestClimbs'), { note: ctx.t('pdf.climbsNote') });
        const k = F.w / 180;
        const cols = [
          { k: 'stage', x: 0, w: 14, h: ctx.t('pdf.col.stage') }, { k: 'km', x: 16, w: 30, h: ctx.t('pdf.col.atKm') },
          { k: 'len', x: 48, w: 22, h: ctx.t('pdf.col.length'), right: true }, { k: 'gain', x: 72, w: 22, h: ctx.t('pdf.col.gain'), right: true },
          { k: 'avg', x: 96, w: 22, h: ctx.t('pdf.col.avgGrade'), right: true }, { k: 'max', x: 120, w: 26, h: ctx.t('pdf.col.maxGrade'), right: true },
          { k: 'top', x: 148, w: 32, h: ctx.t('pdf.col.top'), right: true },
        ].map((c) => ({ ...c, x: F.x + c.x * k, w: c.w * k }));
        for (const c of cols) L.text(ctx, c.h, c.right ? c.x + c.w : c.x, y, 'kicker', { align: c.right ? 'right' : 'left', type: { color: 'muted' } });
        y += 4.6;
        const rowH = 5.2;
        for (const [i, cb] of climbs.entries()) {
          if (y + rowH > ctx.theme.footerY - 12) break;
          if (i % 2 === 0) { C.fillC(ctx, 'panelAlt'); ctx.doc.rect(F.x, y - 0.9, F.w, rowH, 'F'); }
          const v = {
            stage: String(cb.stage || '–'), km: `${ctx.fmt.int(cb.fromKm)}–${ctx.fmt.int(cb.toKm)}`,
            len: `${ctx.fmt.dec(cb.lengthKm, 1)} ${ctx.t('pdf.unit.km')}`, gain: `${ctx.fmt.int(cb.gainM)} ${ctx.t('unit.ascent')}`,
            avg: `${ctx.fmt.dec(cb.avgGradePct, 1)} %`, max: `${ctx.fmt.dec(cb.maxKmGradePct, 1)} %`, top: `${ctx.fmt.int(cb.topM)} ${ctx.t('pdf.unit.m')}`,
          };
          for (const c of cols) L.text(ctx, v[c.k], c.right ? c.x + c.w : c.x, y + 0.2, 'small', { align: c.right ? 'right' : 'left', type: { color: c.k === 'gain' ? 'ink' : 'text', weight: c.k === 'gain' ? 'semibold' : 'normal' } });
          y += rowH;
        }
        y += 3;
      }
      L.setType(ctx, 'micro');
      const about = L.wrap(ctx, ctx.t('pdf.terrainAbout'), F.w, 4);
      if (y + L.textHeight(ctx, about.length, 'micro') < ctx.theme.footerY - 7) L.textBlock(ctx, about, F.x, y, 'micro');
    },
  });

  // ============================================================= 6. travel journal ===
  register({
    id: 'journal',
    labelKey: 'pdf.section.journal',
    available: () => true,
    render(ctx) {
      const m = ctx.model;
      const F = frameOf(ctx);
      const label = ctx.t('pdf.section.journal');
      const flow = new L.Flow(ctx, { meta: { section: label }, header: (c) => runningHeader(c, label) });
      let y = flow.place(9);
      C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.journalTitle'), { style: 'h1', rule: false });
      y = flow.place(8, 10);
      C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.accommodation'));
      const infoX = F.x + 59, infoW = F.r - infoX;
      for (const d of m.days) {
        const has = d.overnight.length > 0;
        const lines = has ? d.overnight.map((o) => [o.name, ctx.fmt.overnightStatus(o.status), o.address, o.phone, o.website].filter(Boolean).join(' · ')) : [];
        L.setType(ctx, 'small');
        const wrapped = lines.flatMap((s) => L.wrap(ctx, s, infoW - 1, 2));
        const h = Math.max(7.2, L.textHeight(ctx, wrapped.length, 'small') + 3.4);
        const ry = flow.place(h);
        L.text(ctx, ctx.t('pdf.nightAfter', { n: d.index + 1 }), F.x, ry + 1.2, 'smallStrong', { maxWidth: 24 });
        L.text(ctx, ctx.fmt.dayMonthWeekday(d.dateIso), F.x, ry + 4.2, 'micro');
        L.text(ctx, placeName(ctx, d.end), F.x + 26, ry + 1.2, 'smallStrong', { maxWidth: 30, type: { color: 'ink' } });
        if (has) L.textBlock(ctx, wrapped, infoX, ry + 1.2, 'small', { type: { color: 'text' } });
        else C.ruledLines(ctx, infoX, ry - 0.4, infoW, 5.6, 5.6);
        C.drawC(ctx, 'rule', 0.18);
        ctx.doc.line(F.x, ry + h, F.r, ry + h);
      }
      const withNotes = m.days.filter((d) => d.notes);
      if (withNotes.length) {
        flow.gap(5);
        y = flow.place(8, 10);
        C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.stageNotes'));
        for (const d of withNotes) {
          L.setType(ctx, 'small');
          const ls = L.wrap(ctx, d.notes, F.w - 30);
          const h = L.textHeight(ctx, ls.length, 'small') + 3;
          const ry = flow.place(h);
          L.text(ctx, d.ride ? ctx.t('pdf.stageN', { n: d.number }) : ctx.t('pdf.restShort'), F.x, ry + 0.2, 'smallStrong');
          L.textBlock(ctx, ls, F.x + 30, ry + 0.2, 'small', { type: { color: 'text' } });
        }
      }
      // Contacts and observations: ruled space (side by side in landscape; observations
      // fill the last page).
      flow.gap(5);
      if (F.land) {
        if (flow.remaining() < 50) flow.newPage();
        y = flow.y;
        const half = (F.w - 10) / 2;
        C.sectionTitle(ctx, F.x, y, half, ctx.t('pdf.contacts'));
        C.ruledLines(ctx, F.x, y + 6, half, flow.bottom - y - 8, 7);
        C.sectionTitle(ctx, F.x + half + 10, y, half, ctx.t('pdf.observations'));
        C.ruledLines(ctx, F.x + half + 10, y + 6, half, flow.bottom - y - 8, 7);
        flow.y = flow.bottom;
        return;
      }
      y = flow.place(8 + 28);
      C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.contacts'));
      C.ruledLines(ctx, F.x, y + 6, F.w, 28, 7);
      flow.gap(5);
      if (flow.remaining() < 50) flow.newPage();
      y = flow.y;
      C.sectionTitle(ctx, F.x, y, F.w, ctx.t('pdf.observations'));
      C.ruledLines(ctx, F.x, y + 6, F.w, flow.bottom - y - 8, 7);
      flow.y = flow.bottom;
    },
  });

  NS.pages = { MODULES, ORDER, register, frameOf, placeName, stageTitle, highlightCards, practicalNotes, rbColumns, routeNotesHeight };
})(typeof window !== 'undefined' ? window : globalThis);

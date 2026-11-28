/* Touracle TourBook PDF — 4. page modules.
 *
 * Each module renders one section of the TourBook through the shared layout and
 * components. Modules are registered in order; the renderer runs the ones selected
 * in the export options. New sections are added by registering another module
 * ({ id, labelKey, available(model), render(ctx) }) — nothing else changes.
 */
(function (root) {
  'use strict';
  const NS = (root.TouracleTourBook = root.TouracleTourBook || {});
  const L = NS.layout;
  const C = NS.components;
  const isNum = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
  const MODULES = [];

  function register(mod) {
    const i = MODULES.findIndex((m) => m.id === mod.id);
    if (i >= 0) MODULES.splice(i, 1, mod); else MODULES.push(mod);
  }

  // ------------------------------------------------------------- shared bits ---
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
    const cl = ctx.model.climate;
    return ctx.fmt.weatherBasis(cl);
  }

  // ======================================================== 1. overview / cover ===
  register({
    id: 'overview',
    labelKey: 'pdf.section.overview',
    available: () => true,
    render(ctx) {
      const { doc, theme: th, model: m } = ctx;
      ctx.newPage({ section: ctx.t('pdf.section.overview'), cover: true });
      const W = th.page.w;
      const heroH = 92;
      const hero = { x: 0, y: 0, w: W, h: heroH };
      // Hero: a cover photo when one was chosen, else the real route on a dark map,
      // else a plain panel.
      const photo = ctx.cover && ctx.cover.data ? ctx.cover : null;
      if (photo) {
        coverPhoto(ctx, hero, photo);
      } else if (m.route) {
        C.mapView(ctx, hero, m, {
          style: 'hero', focus: { x: 96, y: 9, w: W - 96 - 9, h: heroH - 18 },
          stageMarkers: 'dots', labels: 'ends', countries: true,
          reserve: [{ x: 0, y: heroH - 52, w: 100, h: 52 }, { x: 0, y: 0, w: 70, h: 16 }],
        });
      } else {
        C.fillC(ctx, 'heroSea');
        doc.rect(hero.x, hero.y, hero.w, hero.h, 'F');
      }
      // Legibility scrim behind the title block (left edge, fading out).
      // Fade from the left edge behind the title: a gradient image, or nested
      // translucent panels (no seams) when no canvas is available.
      const span = photo ? 135 : 112;
      if (!C.fade(ctx, { x: 0, y: 0, w: span, h: heroH }, 'heroSea', photo ? 0.9 : 0.82, 'right', photo ? 1.05 : 1)) {
        const steps = 40;
        C.fillC(ctx, 'heroSea');
        C.alpha(ctx, 1 - Math.pow(1 - 0.8, 1 / steps));
        for (let i = 0; i < steps; i++) doc.rect(0, 0, span * (1 - i / steps), heroH, 'F');
      }
      C.alpha(ctx, 1);
      if (photo) photoCredit(ctx, hero, photo);
      const x = th.margin.left;
      L.text(ctx, 'Touracle', x, 9, 'h3', { type: { color: 'paper', size: 10 } });
      L.text(ctx, ctx.t('pdf.coverKicker'), x, 14.2, 'kicker', { type: { color: 'tealLight' } });
      // Title (shrinks to fit two lines).
      const title = m.titleShort;
      let size = 28;
      let lines;
      for (; size >= 18; size -= 1) {
        L.setType(ctx, 'display', { size });
        lines = L.wrap(ctx, title, 92, 3);
        if (lines.length <= 2) break;
      }
      const tH = L.textHeight(ctx, lines.length, 'display') * (size / th.type.display.size);
      let y = heroH - 16 - tH - 9;
      L.textBlock(ctx, lines, x, y, 'display', { type: { size } });
      y += tH + 3.2;
      const countries = m.countries.map((cn) => ctx.fmt.country(cn.code)).filter(Boolean);
      if (countries.length) {
        L.text(ctx, countries.join('  ·  '), x, y, 'h3', { type: { color: 'tealLight', size: 9.5 }, maxWidth: 100 });
        y += 5.4;
      }
      C.icon(ctx, 'calendar', x, y - 0.2, 3.2, 'paper');
      L.text(ctx, ctx.fmt.dateRange(m.dateFrom, m.dateTo), x + 4.6, y, 'small', { type: { color: 'paper', weight: 'semibold' }, maxWidth: 95 });
      y += 4.4;
      L.text(ctx, `${ctx.plural('pdf.rideDays', m.rideDays)} · ${ctx.plural('pdf.restDays', m.restDays)}`, x + 4.6, y, 'small', { type: { color: 'tealLight' } });

      // Tour at a glance.
      let top = heroH + 7;
      top += C.sectionTitle(ctx, x, top, 180, ctx.t('pdf.atAGlance'), { rule: false });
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
      const colW = (180 - 3 * 6) / 4;
      kpis.slice(0, 8).forEach((k, i) => {
        const cx = x + (i % 4) * (colW + 6);
        const cy = top + Math.floor(i / 4) * 14;
        C.kpi(ctx, cx, cy, colW, k.v, k.u, k.l, { icon: k.icon });
      });
      top += Math.ceil(Math.min(8, kpis.length) / 4) * 14 + 2;
      const missing = [];
      if (!m.route) missing.push(ctx.t('pdf.missing.route'));
      if (!m.elevation) missing.push(ctx.t('pdf.missing.elevation'));
      if (!m.climate.available) missing.push(ctx.t('pdf.missing.weather'));
      if (missing.length) {
        const h = 8 + missing.length * 4;
        C.fillC(ctx, 'panel');
        doc.roundedRect(x, top, 180, h, 1.6, 1.6, 'F');
        L.text(ctx, ctx.t('pdf.missing.title'), x + 4, top + 2.6, 'kicker', { type: { color: 'muted' } });
        missing.forEach((line, i) => L.text(ctx, line, x + 4, top + 6.6 + i * 4, 'small', { maxWidth: 172 }));
        top += h + 5;
      }

      // Elevation profile.
      if (m.elevation) {
        top += C.sectionTitle(ctx, x, top, 180, ctx.t('pdf.elevationProfile'), { note: m.water.length ? ctx.t('pdf.waterLegend') : '' });
        C.elevationChart(ctx, { x, y: top, w: 180, h: 42 }, m, { stages: true, maxMarker: true, compact: true });
        top += 42 + 4;
      }
      // Climate overview.
      if (m.climate.available) {
        top += C.sectionTitle(ctx, x, top, 180, ctx.t('pdf.climateOverview'), { note: weatherNote(ctx) });
        C.climateChart(ctx, { x, y: top, w: 180, h: 41 }, m);
        top += 41 + 0.8;
        C.legend(ctx, x + 8, top, [
          { kind: 'line', color: 'temp', label: ctx.t('pdf.legend.temp') },
          ...(m.climate.hasRange ? [{ kind: 'band', color: 'tempWash', label: ctx.t('pdf.legend.range') }] : []),
          { kind: 'bar', color: 'rain', label: ctx.t('pdf.legend.rain') },
        ]);
        top += 6;
      }
      // Highlights.
      // The highest point is already a key figure above.
      const cards = highlightCards(ctx).filter((c) => !(m.highest && c.kind === 'highest')).slice(0, 4);
      const room = th.footerY - 7 - top;
      if (cards.length && room >= 24) {
        top += C.sectionTitle(ctx, x, top, 180, ctx.t('pdf.highlights'), { rule: false });
        const n = cards.length;
        const cw = (180 - 3 * 4) / 4;
        // One label style for the whole row: capitals only when every label fits.
        L.setType(ctx, 'kicker');
        const caps = cards.every((card) => L.spacedWidth(ctx, String(card.kicker).toUpperCase(), 0.3) <= cw - 12);
        cards.forEach((card, i) => highlightCard(ctx, { x: x + i * (cw + 4), y: top, w: cw, h: Math.min(25, th.footerY - 7 - top) }, card, caps));
      }
    },
  });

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

  // ========================================================= 2. daily roadbook ===
  const RB = {
    no: { x: 15, w: 15 },
    route: { x: 32, w: 64 },
    profile: { x: 99, w: 36 },
    dist: { x: 138, w: 24 },
    wx: { x: 165, w: 30 },
  };

  function roadbookColumns(ctx, y) {
    const lab = (k, key, align) => L.text(ctx, ctx.t(key), align === 'right' ? RB[k].x + RB[k].w : RB[k].x, y, 'kicker', { align, type: { color: 'muted' } });
    lab('no', 'pdf.col.stage');
    lab('route', 'pdf.col.route');
    lab('profile', 'pdf.col.profile');
    lab('dist', 'pdf.col.distance', 'right');
    lab('wx', 'pdf.col.weather');
    C.drawC(ctx, 'ruleStrong', 0.3);
    ctx.doc.line(15, y + 4, 195, y + 4);
    return y + 5.5;
  }

  function stageRowLayout(ctx, d) {
    L.setType(ctx, 'bodyStrong');
    const title = d.ride ? stageTitle(ctx, d) : ctx.t('pdf.restDayAt', { place: placeName(ctx, d.end) });
    const titleLines = L.wrap(ctx, title, RB.route.w, 2);
    L.setType(ctx, 'small');
    const noteLines = d.notes ? L.wrap(ctx, d.notes, 195 - RB.route.x - 12, 4) : [];
    const overnight = d.overnight.map((o) => [o.name, ctx.fmt.overnightStatus(o.status)].filter(Boolean).join(' · ')).join('  |  ');
    const overnightLine = overnight ? L.wrap(ctx, overnight, RB.route.w - 4.5, 1) : [];
    const titleH = L.textHeight(ctx, titleLines.length, 'bodyStrong');
    let left = 3 + titleH + 1.6 + 3.2; // title + km line
    if (d.waterKm >= 2) left += 4.2;
    if (overnightLine.length) left += 3.8;
    const main = Math.max(d.ride ? 19 : 11, left + 2.4);
    const notesH = noteLines.length ? L.textHeight(ctx, noteLines.length, 'small') + 2.2 : (d.ride ? 5 : 0);
    return { titleLines, noteLines, overnightLine, main, notesH, h: main + notesH + 1.8 };
  }

  function stageRow(ctx, y, d, lay, scale) {
    const doc = ctx.doc;
    if (!d.ride) {
      C.fillC(ctx, 'panelAlt');
      doc.rect(15, y + 0.6, 180, lay.h - 1.2, 'F');
    }
    // Number and date.
    L.text(ctx, d.ride ? String(d.number).padStart(2, '0') : ctx.t('pdf.restShort'), RB.no.x, y + 3, 'stageNo', { type: d.ride ? {} : { color: 'muted', size: 11 } });
    L.text(ctx, ctx.fmt.weekday(d.dateIso), RB.no.x, y + 10, 'micro', { type: { color: 'muted', weight: 'semibold' } });
    L.text(ctx, ctx.fmt.dayMonth(d.dateIso), RB.no.x, y + 13, 'micro', { type: { color: 'muted' } });
    // Route column.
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
    // Profile.
    if (d.ride && d.profile && d.profile.x.length > 1) {
      C.miniProfile(ctx, { x: RB.profile.x, y: y + 3.2, w: RB.profile.w, h: 10.5 }, ctx.model, d, scale);
      if (isNum(d.maxElevM)) L.text(ctx, ctx.t('pdf.maxElev', { m: ctx.fmt.int(d.maxElevM) }), RB.profile.x, y + 14.6, 'micro');
    }
    // Distance / ascent.
    if (d.ride) {
      const vx = RB.dist.x + RB.dist.w;
      const w1 = L.text(ctx, ctx.t('pdf.unit.km'), vx, y + 4.3, 'kpiUnit', { align: 'right', type: { size: 7 } });
      L.text(ctx, ctx.fmt.km(d.distanceKm), vx - w1 - 0.8, y + 2.8, 'value', { align: 'right' });
      L.text(ctx, `↑ ${ctx.fmt.int(d.gainM)} ${ctx.t('unit.ascent')}`, vx, y + 8.6, 'bodyStrong', { align: 'right' });
      if (isNum(d.descentM)) L.text(ctx, `↓ ${ctx.fmt.int(d.descentM)} ${ctx.t('unit.ascent')}`, vx, y + 12.4, 'micro', { align: 'right' });
    }
    // Weather.
    const wx = RB.wx.x;
    if (isNum(d.tempC) || isNum(d.rainMm)) {
      if (d.icon) C.weatherIcon(ctx, wx + 3.4, y + 6.2, 6.4, d.icon);
      const tx = wx + 8.6;
      if (isNum(d.tempC)) L.text(ctx, ctx.fmt.temp(d.tempC), tx, y + 2.8, 'value');
      if (isNum(d.tempLowC) && isNum(d.tempHighC)) L.text(ctx, ctx.fmt.tempRange(d.tempLowC, d.tempHighC), tx, y + 7.6, 'micro');
      if (isNum(d.rainMm)) L.text(ctx, `${ctx.fmt.dec(d.rainMm, 1)} ${ctx.t('pdf.unit.mm')}`, tx, y + 10.6, 'micro', { type: { color: 'rain', weight: 'semibold' } });
      if (d.goodWeather === true) C.pill(ctx, tx, y + 14, ctx.t('pdf.goodWeather'));
    } else {
      L.text(ctx, '—', wx + 8.6, y + 3, 'value', { type: { color: 'faint' } });
    }
    // Notes.
    const ny = y + lay.main;
    if (lay.noteLines.length) {
      L.text(ctx, ctx.t('pdf.notes'), RB.route.x, ny, 'micro', { type: { color: 'teal', weight: 'semibold' } });
      L.textBlock(ctx, lay.noteLines, RB.route.x + 12, ny - 0.4, 'small', { type: { color: 'text' } });
    } else if (d.ride) {
      L.text(ctx, ctx.t('pdf.notes'), RB.route.x, ny, 'micro', { type: { color: 'faint' } });
      C.ruledLines(ctx, RB.route.x + 12, ny - 4.6, 195 - RB.route.x - 12, 6.6, 6.6);
    }
    C.drawC(ctx, 'rule', 0.22);
    doc.line(15, y + lay.h, 195, y + lay.h);
  }

  register({
    id: 'roadbook',
    labelKey: 'pdf.section.roadbook',
    available: (m) => m.days.length > 0,
    render(ctx) {
      const m = ctx.model;
      const label = ctx.t('pdf.section.roadbook');
      let first = true;
      const flow = new L.Flow(ctx, {
        meta: { section: label },
        header: (c) => {
          let y = runningHeader(c, label);
          if (first) {
            y += C.sectionTitle(c, 15, y, 180, ctx.t('pdf.dailyStages'), { style: 'h1', rule: false,
              note: m.equalSplit ? ctx.t('pdf.equalSplitNote') : '' }) + 1;
            first = false;
          }
          return roadbookColumns(c, y);
        },
      });
      const longest = Math.max(1, ...m.rides.map((d) => d.endKm - d.startKm));
      const scale = { mmPerKm: RB.profile.w / longest, minM: m.elevation ? Math.min(0, m.elevation.min) : 0, maxM: m.elevation ? Math.max(200, m.elevation.max) : 200 };
      for (const d of m.days) {
        const lay = stageRowLayout(ctx, d);
        const y = flow.place(lay.h);
        stageRow(ctx, y, d, lay, scale);
      }
      // Summary: key numbers and practical notes (kept together).
      const notes = practicalNotes(ctx);
      L.setType(ctx, 'small');
      const noteLines = notes.map((n) => L.wrap(ctx, n, 180 - 4));
      const notesH = noteLines.reduce((s, ls) => s + L.textHeight(ctx, ls.length, 'small') + 1.8, 0);
      const h = 8 + 7.5 + 16 + 6 + 7.5 + notesH;
      flow.gap(6);
      let y = flow.place(h);
      y += C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.keyNumbers'));
      const cl = m.climate;
      const key = [
        [ctx.fmt.km(m.totals.distanceKm), ctx.t('pdf.unit.km'), ctx.t('pdf.kpi.distance')],
        [ctx.fmt.int(m.totals.gainM), ctx.t('unit.ascent'), ctx.t('pdf.kpi.gain')],
        [isNum(cl.meanTempC) ? ctx.fmt.dec(cl.meanTempC, 1) : '—', '°C', ctx.t('pdf.kpi.meanTemp')],
        [isNum(cl.totalRainMm) ? ctx.fmt.dec(cl.totalRainMm, 1) : '—', ctx.t('pdf.unit.mm'), ctx.t('pdf.kpi.totalRain')],
        [cl.goodKnown ? `${cl.goodDays} / ${cl.goodKnown}` : '—', '', ctx.t('pdf.kpi.goodDays')],
      ];
      const kw = (180 - 4 * 5) / 5;
      key.forEach((k, i) => C.kpi(ctx, 15 + i * (kw + 5), y + 1, kw, k[0], k[1], k[2]));
      y += 16 + 6;
      y += C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.practicalNotes'));
      noteLines.forEach((ls) => {
        C.fillC(ctx, 'teal');
        ctx.doc.circle(16, y + 1.3, 0.55, 'F');
        L.textBlock(ctx, ls, 19, y, 'small', { type: { color: 'text' } });
        y += L.textHeight(ctx, ls.length, 'small') + 1.8;
      });
    },
  });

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

  // =============================================================== 3. route map ===
  register({
    id: 'map',
    labelKey: 'pdf.section.map',
    available: (m) => !!m.route,
    render(ctx) {
      const m = ctx.model;
      const label = ctx.t('pdf.section.map');
      ctx.newPage({ section: label });
      let y = runningHeader(ctx, label);
      y += C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.routeMap'), { style: 'h1', rule: false, note: ctx.t('pdf.mapSource') }) + 1;
      // Stage list height decides the map height.
      const rows = Math.ceil(m.rides.length / 2);
      const listH = Math.min(rows, 26) * 4.6 + 10;
      const mapH = Math.max(110, ctx.theme.footerY - 8 - y - listH);
      const box = { x: 15, y, w: 180, h: mapH };
      const proj = C.mapView(ctx, box, m, { style: 'light', stageMarkers: 'numbered', labels: 'all', countries: true });
      C.drawC(ctx, 'ruleStrong', 0.25);
      ctx.doc.rect(box.x, box.y, box.w, box.h, 'S');
      if (proj) scaleBar(ctx, box, proj);
      y += mapH + 6;
      // Stage index in two columns.
      const half = Math.ceil(m.rides.length / 2);
      m.rides.forEach((d, i) => {
        const colX = i < half ? 15 : 108;
        const ry = y + (i < half ? i : i - half) * 4.6;
        if (ry > ctx.theme.footerY - 9) return;
        C.fillC(ctx, i % 2 ? 'tealMid' : 'teal');
        ctx.doc.circle(colX + 1.8, ry + 1.4, 1.7, 'F');
        L.text(ctx, String(d.number), colX + 1.8, ry + 0.25, 'micro', { align: 'center', type: { color: 'paper', weight: 'bold', size: 5.4 } });
        L.text(ctx, stageTitle(ctx, d), colX + 5, ry + 0.1, 'small', { type: { color: 'text' }, maxWidth: 64 });
        L.text(ctx, `${ctx.fmt.km(d.distanceKm)} ${ctx.t('pdf.unit.km')}`, colX + 87, ry + 0.1, 'small', { align: 'right', type: { color: 'ink', weight: 'semibold' } });
      });
    },
  });

  function scaleBar(ctx, box, proj) {
    const kmPerMm = 111.32 / proj.scale;
    const target = 28 * kmPerMm;
    const km = C.niceStep(target, 1);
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

  // ============================================================ 4. climate report ===
  register({
    id: 'climate',
    labelKey: 'pdf.section.climate',
    available: (m) => m.climate.available,
    render(ctx) {
      const m = ctx.model;
      const cl = m.climate;
      const label = ctx.t('pdf.section.climate');
      ctx.newPage({ section: label });
      let y = runningHeader(ctx, label);
      y += C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.climateReport'), { style: 'h1', rule: false }) + 0.5;
      L.text(ctx, weatherNote(ctx), 15, y, 'small', { type: { color: 'teal', weight: 'semibold' }, maxWidth: 180 });
      y += 7;
      C.climateChart(ctx, { x: 15, y, w: 180, h: 62 }, m);
      y += 63;
      C.legend(ctx, 23, y, [
        { kind: 'line', color: 'temp', label: ctx.t('pdf.legend.temp') },
        ...(cl.hasRange ? [{ kind: 'band', color: 'tempWash', label: ctx.t('pdf.legend.range') }] : []),
        { kind: 'bar', color: 'rain', label: ctx.t('pdf.legend.rain') },
      ]);
      y += 9;
      const k = [
        [isNum(cl.meanTempC) ? ctx.fmt.dec(cl.meanTempC, 1) : '—', '°C', ctx.t('pdf.kpi.meanTemp')],
        [cl.hasRange ? `${ctx.fmt.int(cl.typicalLowC)}–${ctx.fmt.int(cl.typicalHighC)}` : '—', '°C', ctx.t('pdf.kpi.typicalRange')],
        [ctx.fmt.dec(cl.totalRainMm, 1), ctx.t('pdf.unit.mm'), ctx.t('pdf.kpi.totalRainDays', { n: cl.rainDays })],
        [cl.goodKnown ? `${cl.goodDays} / ${cl.goodKnown}` : '—', '', ctx.t('pdf.kpi.goodDays')],
      ];
      if (cl.hasWind) k.push([ctx.fmt.dec(cl.meanWindMs, 1), ctx.t('pdf.unit.ms'), ctx.t('pdf.kpi.wind', { head: cl.headwindDays, tail: cl.tailwindDays })]);
      const kw = (180 - (k.length - 1) * 5) / k.length;
      k.forEach((v, i) => C.kpi(ctx, 15 + i * (kw + 5), y, kw, v[0], v[1], v[2]));
      y += 19;
      // Table by day.
      y += C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.climateByDay'));
      const cols = [
        { k: 'day', x: 15, w: 9 }, { k: 'date', x: 25, w: 20 }, { k: 'stage', x: 46, w: 62 },
        { k: 'icon', x: 110, w: 8 }, { k: 'temp', x: 120, w: 15, right: true }, { k: 'range', x: 137, w: 18, right: true },
        { k: 'rain', x: 157, w: 14, right: true }, { k: 'wind', x: 173, w: 12, right: true }, { k: 'good', x: 187, w: 8, right: true },
      ];
      const head = { day: '#', date: ctx.t('pdf.col.date'), stage: ctx.t('pdf.col.route'), icon: '', temp: '°C', range: ctx.t('pdf.col.range'), rain: ctx.t('pdf.unit.mm'), wind: ctx.t('pdf.unit.ms'), good: '✓' };
      for (const c of cols) L.text(ctx, head[c.k], c.right ? c.x + c.w : c.x, y, 'kicker', { align: c.right ? 'right' : 'left', type: { color: 'muted' } });
      y += 4.6;
      const rowH = Math.min(6.4, (ctx.theme.footerY - 10 - y - 8) / Math.max(1, m.days.length));
      m.days.forEach((d, i) => {
        const ry = y + i * rowH;
        if (i % 2 === 0) { C.fillC(ctx, 'panelAlt'); ctx.doc.rect(15, ry - 0.9, 180, rowH, 'F'); }
        const cy = ry + rowH / 2 - 2.0;
        L.text(ctx, d.ride ? String(d.number) : ctx.t('pdf.restShort'), 15, cy, 'small', { type: { color: 'ink', weight: 'semibold' } });
        L.text(ctx, ctx.fmt.dayMonthWeekday(d.dateIso), 25, cy, 'small');
        L.text(ctx, d.ride ? stageTitle(ctx, d) : ctx.t('pdf.restDayAt', { place: placeName(ctx, d.end) }), 46, cy, 'small', { type: { color: 'text' }, maxWidth: 62 });
        if (d.icon) C.weatherIcon(ctx, 113.5, ry + rowH / 2 - 0.8, Math.min(4.6, rowH * 0.8), d.icon);
        const r = (key, v) => { const c = cols.find((q) => q.k === key); L.text(ctx, v, c.x + c.w, cy, 'small', { align: 'right', type: { color: 'ink' } }); };
        r('temp', isNum(d.tempC) ? ctx.fmt.dec(d.tempC, 1) : '—');
        r('range', isNum(d.tempLowC) && isNum(d.tempHighC) ? `${ctx.fmt.dec(d.tempLowC, 0)}–${ctx.fmt.dec(d.tempHighC, 0)}` : '—');
        r('rain', isNum(d.rainMm) ? ctx.fmt.dec(d.rainMm, 1) : '—');
        r('wind', isNum(d.windMs) ? ctx.fmt.dec(d.windMs, 1) : '—');
        r('good', d.goodWeather === true ? '✓' : (d.goodWeather === false ? '·' : ''));
      });
      y += m.days.length * rowH + 3;
      L.setType(ctx, 'micro');
      const about = L.wrap(ctx, ctx.t('pdf.climateAbout'), 180, 4);
      if (y + L.textHeight(ctx, about.length, 'micro') < ctx.theme.footerY - 7) L.textBlock(ctx, about, 15, y, 'micro');
    },
  });

  // ======================================================= 5. terrain & difficulty ===
  register({
    id: 'terrain',
    labelKey: 'pdf.section.terrain',
    available: (m) => !!m.elevation,
    render(ctx) {
      const m = ctx.model;
      const label = ctx.t('pdf.section.terrain');
      ctx.newPage({ section: label });
      let y = runningHeader(ctx, label);
      y += C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.terrainTitle'), { style: 'h1', rule: false }) + 4;
      // Stage difficulty.
      y += C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.stageDifficulty'), { note: ctx.t('pdf.stageDifficultyNote') });
      const items = m.rides.map((d) => ({
        label: ctx.t('pdf.stageShort', { n: d.number }),
        value: d.gainM,
        valueLabel: `${ctx.fmt.int(d.gainM)} ${ctx.t('unit.ascent')} · ${isNum(d.climbDensity) ? ctx.fmt.dec(d.climbDensity, 1) : '—'} ${ctx.t('pdf.unit.mPerKm')}`,
        color: 'teal',
      }));
      const bh = Math.min(items.length * 4.6, 70);
      C.bars(ctx, { x: 15, y, w: 180, h: bh }, items, { labelW: 16, valueW: 34, rowH: 4.6 });
      y += bh + 6;
      // Distributions side by side.
      const half = (180 - 8) / 2;
      const gy = y;
      C.sectionTitle(ctx, 15, gy, half, ctx.t('pdf.gradientDist'));
      C.sectionTitle(ctx, 15 + half + 8, gy, half, ctx.t('pdf.altitudeDist'));
      y += 7.5;
      const total = m.gradients.reduce((s, b) => s + b.km, 0) || 1;
      const gItems = m.gradients.map((b) => ({
        label: ctx.t(`pdf.grad.${b.key}`), value: b.km,
        valueLabel: `${ctx.fmt.int(b.km)} ${ctx.t('pdf.unit.km')} · ${ctx.fmt.int((b.km / total) * 100)} %`,
        color: b.key.startsWith('down') ? 'tealLight' : (b.key === 'flat' ? 'ruleStrong' : 'teal'),
      }));
      const aBins = m.altitudes.filter((b) => b.km > 0.05 || b.from === 0);
      const aItems = aBins.map((b) => ({ label: `${ctx.fmt.int(b.from)}–${ctx.fmt.int(b.to)} ${ctx.t('pdf.unit.m')}`, value: b.km, valueLabel: `${ctx.fmt.int(b.km)} ${ctx.t('pdf.unit.km')}`, color: 'tealMid' }));
      const dh = Math.max(gItems.length, aItems.length) * 4.4;
      C.bars(ctx, { x: 15, y, w: half, h: gItems.length * 4.4 }, gItems, { labelW: 19, valueW: 24, rowH: 4.4 });
      C.bars(ctx, { x: 15 + half + 8, y, w: half, h: aItems.length * 4.4 }, aItems.slice().reverse(), { labelW: 23, valueW: 14, rowH: 4.4 });
      y += dh + 6;
      // Climbs.
      const climbs = m.climbs.slice().sort((a, b) => b.gainM - a.gainM).slice(0, 10).sort((a, b) => a.fromKm - b.fromKm);
      if (climbs.length && y < ctx.theme.footerY - 30) {
        y += C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.longestClimbs'), { note: ctx.t('pdf.climbsNote') });
        const cols = [
          { k: 'stage', x: 15, w: 14, h: ctx.t('pdf.col.stage') }, { k: 'km', x: 31, w: 30, h: ctx.t('pdf.col.atKm') },
          { k: 'len', x: 63, w: 22, h: ctx.t('pdf.col.length'), right: true }, { k: 'gain', x: 87, w: 22, h: ctx.t('pdf.col.gain'), right: true },
          { k: 'avg', x: 111, w: 22, h: ctx.t('pdf.col.avgGrade'), right: true }, { k: 'max', x: 135, w: 26, h: ctx.t('pdf.col.maxGrade'), right: true },
          { k: 'top', x: 163, w: 32, h: ctx.t('pdf.col.top'), right: true },
        ];
        for (const c of cols) L.text(ctx, c.h, c.right ? c.x + c.w : c.x, y, 'kicker', { align: c.right ? 'right' : 'left', type: { color: 'muted' } });
        y += 4.6;
        const rowH = 5.2;
        for (const [i, cb] of climbs.entries()) {
          if (y + rowH > ctx.theme.footerY - 12) break;
          if (i % 2 === 0) { C.fillC(ctx, 'panelAlt'); ctx.doc.rect(15, y - 0.9, 180, rowH, 'F'); }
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
      const about = L.wrap(ctx, ctx.t('pdf.terrainAbout'), 180, 4);
      if (y + L.textHeight(ctx, about.length, 'micro') < ctx.theme.footerY - 7) L.textBlock(ctx, about, 15, y, 'micro');
    },
  });

  // ============================================================= 6. travel journal ===
  register({
    id: 'journal',
    labelKey: 'pdf.section.journal',
    available: () => true,
    render(ctx) {
      const m = ctx.model;
      const label = ctx.t('pdf.section.journal');
      const flow = new L.Flow(ctx, { meta: { section: label }, header: (c) => runningHeader(c, label) });
      let y = flow.place(9);
      C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.journalTitle'), { style: 'h1', rule: false });
      // Accommodation by night.
      // One night per calendar day (rest days included).
      const nights = m.days;
      y = flow.place(8, 10);
      C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.accommodation'));
      for (const d of nights) {
        const has = d.overnight.length > 0;
        const lines = has ? d.overnight.map((o) => [o.name, ctx.fmt.overnightStatus(o.status), o.address, o.phone, o.website].filter(Boolean).join(' · ')) : [];
        L.setType(ctx, 'small');
        const wrapped = lines.flatMap((s) => L.wrap(ctx, s, 120, 2));
        const h = Math.max(7.2, L.textHeight(ctx, wrapped.length, 'small') + 3.4);
        const ry = flow.place(h);
        L.text(ctx, ctx.t('pdf.nightAfter', { n: d.index + 1 }), 15, ry + 1.2, 'smallStrong', { maxWidth: 24 });
        L.text(ctx, ctx.fmt.dayMonthWeekday(d.dateIso), 15, ry + 4.2, 'micro');
        L.text(ctx, placeName(ctx, d.end), 41, ry + 1.2, 'smallStrong', { maxWidth: 30, type: { color: 'ink' } });
        if (has) L.textBlock(ctx, wrapped, 74, ry + 1.2, 'small', { type: { color: 'text' } });
        else C.ruledLines(ctx, 74, ry - 0.4, 121, 5.6, 5.6);
        C.drawC(ctx, 'rule', 0.18);
        ctx.doc.line(15, ry + h, 195, ry + h);
      }
      // Stage notes collected.
      const withNotes = m.days.filter((d) => d.notes);
      if (withNotes.length) {
        flow.gap(5);
        y = flow.place(8, 10);
        C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.stageNotes'));
        for (const d of withNotes) {
          L.setType(ctx, 'small');
          const ls = L.wrap(ctx, d.notes, 150);
          const h = L.textHeight(ctx, ls.length, 'small') + 3;
          const ry = flow.place(h);
          L.text(ctx, d.ride ? ctx.t('pdf.stageN', { n: d.number }) : ctx.t('pdf.restShort'), 15, ry + 0.2, 'smallStrong');
          L.textBlock(ctx, ls, 45, ry + 0.2, 'small', { type: { color: 'text' } });
        }
      }
      // Contacts and observations: ruled space (observations fill the last page).
      flow.gap(5);
      y = flow.place(8 + 28);
      C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.contacts'));
      C.ruledLines(ctx, 15, y + 6, 180, 28, 7);
      flow.gap(5);
      if (flow.remaining() < 50) flow.newPage();
      y = flow.y;
      C.sectionTitle(ctx, 15, y, 180, ctx.t('pdf.observations'));
      C.ruledLines(ctx, 15, y + 6, 180, flow.bottom - y - 8, 7);
      flow.y = flow.bottom;
    },
  });

  NS.pages = { MODULES, register, placeName, stageTitle, highlightCards, practicalNotes };
})(typeof window !== 'undefined' ? window : globalThis);

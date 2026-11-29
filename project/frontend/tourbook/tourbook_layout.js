/* Touracle TourBook PDF — 2. layout system.
 *
 * Theme tokens (page, grid, colours, type scale, spacing), text measurement with
 * wrapping and ellipsis, and the page flow that paginates blocks: a block is placed
 * only when it fits completely; otherwise the flow starts a new page (with the
 * section's running header) — nothing is clipped, split or orphaned.
 * Units: millimetres for geometry, points for font sizes (jsPDF convention).
 */
(function (root) {
  'use strict';
  const NS = (root.TouracleTourBook = root.TouracleTourBook || {});

  const PT = 0.352778; // mm per point

  const THEME = {
    format: 'portrait',
    orientation: 'portrait',
    page: { w: 210, h: 297 },
    margin: { top: 15, right: 15, bottom: 17, left: 15 },
    gutter: 5,
    footerY: 287.5,
    font: 'Inter',
    color: {
      ink: '#14212b',         // dark navy / charcoal — headings, values
      text: '#33414e',        // body text
      muted: '#6b7883',       // secondary labels
      faint: '#9aa5ae',       // tertiary, axis labels
      rule: '#e3e6e8',        // dividers
      ruleStrong: '#cfd5d9',
      panel: '#f5f4f1',       // warm light-grey panels
      panelAlt: '#fafaf8',
      paper: '#ffffff',
      teal: '#0f766e',        // Touracle primary accent
      tealDark: '#0b4f4a',
      tealMid: '#2a9d8f',
      tealLight: '#a8dcd4',
      tealWash: '#e5f3f0',
      heroSea: '#0d2730',
      heroLand: '#1b3d45',
      heroCoast: '#2c5660',
      heroRoute: '#7fe0d0',
      sea: '#e9eff2',
      land: '#fbfaf6',
      coast: '#c5ced4',
      temp: '#d9734e',        // temperature (data colour)
      tempWash: '#f6dfd4',
      rain: '#4f8fc0',        // precipitation (data colour)
      rainWash: '#dce9f3',
      water: '#cfe2ee',       // water crossing band
      sun: '#e0a030',
      cloud: '#9aa8b3',
    },
    // Type scale (pt): one family, few sizes, weight carries hierarchy.
    type: {
      display: { size: 30, weight: 'bold', color: 'paper', lh: 1.08 },
      h1: { size: 17, weight: 'bold', color: 'ink', lh: 1.15 },
      h2: { size: 11.5, weight: 'bold', color: 'ink', lh: 1.2 },
      h3: { size: 9, weight: 'semibold', color: 'ink', lh: 1.25 },
      kicker: { size: 6.6, weight: 'semibold', color: 'teal', lh: 1.2, charSpace: 0.45, upper: true },
      body: { size: 8.4, weight: 'normal', color: 'text', lh: 1.38 },
      bodyStrong: { size: 8.4, weight: 'semibold', color: 'ink', lh: 1.3 },
      small: { size: 7.2, weight: 'normal', color: 'muted', lh: 1.32 },
      smallStrong: { size: 7.2, weight: 'semibold', color: 'text', lh: 1.3 },
      micro: { size: 6.2, weight: 'normal', color: 'faint', lh: 1.25 },
      kpi: { size: 16, weight: 'bold', color: 'ink', lh: 1.0 },
      kpiUnit: { size: 8, weight: 'semibold', color: 'muted', lh: 1.0 },
      value: { size: 11, weight: 'bold', color: 'ink', lh: 1.0 },
      stageNo: { size: 15, weight: 'bold', color: 'teal', lh: 1.0 },
    },
    space: { xxs: 1, xs: 2, s: 3, m: 5, l: 8, xl: 12 },
  };

  /** Output formats. Orientation is a layout parameter: page size, margins, footer and
   *  the composition of every page module depend on it (no scaling or rotation).
   *  'ridebook' uses the landscape system with one page per riding stage. */
  const FORMATS = {
    portrait: { orientation: 'portrait', page: { w: 210, h: 297 }, margin: { top: 15, right: 15, bottom: 17, left: 15 }, footerY: 287.5 },
    landscape: { orientation: 'landscape', page: { w: 297, h: 210 }, margin: { top: 13, right: 16, bottom: 14, left: 16 }, footerY: 201.5 },
    ridebook: { orientation: 'landscape', page: { w: 297, h: 210 }, margin: { top: 13, right: 16, bottom: 14, left: 16 }, footerY: 201.5 },
  };

  function makeTheme(format) {
    const f = FORMATS[format] || FORMATS.portrait;
    const theme = JSON.parse(JSON.stringify(THEME));
    theme.format = FORMATS[format] ? format : 'portrait';
    theme.orientation = f.orientation;
    theme.page = { ...f.page };
    theme.margin = { ...f.margin };
    theme.footerY = f.footerY;
    return theme;
  }

  function contentBox(theme = THEME) {
    const m = theme.margin;
    return { x: m.left, y: m.top, w: theme.page.w - m.left - m.right, h: theme.footerY - 6 - m.top };
  }

  /** Grid column span: col(0, 6) = left half of the content width (12 columns). */
  function col(start, span, theme = THEME) {
    const c = contentBox(theme);
    const cw = (c.w - theme.gutter * 11) / 12;
    return { x: c.x + start * (cw + theme.gutter), w: span * cw + (span - 1) * theme.gutter };
  }

  // ------------------------------------------------------------------- text ---
  function color(theme, name) {
    return theme.color[name] || name;
  }

  function setType(ctx, style, overrides = {}) {
    const s = { ...(ctx.theme.type[style] || ctx.theme.type.body), ...overrides };
    ctx.doc.setFont(ctx.theme.font, s.weight || 'normal');
    ctx.doc.setFontSize(s.size);
    ctx.doc.setTextColor(color(ctx.theme, s.color || 'text'));
    ctx.doc.setCharSpace(s.charSpace || 0);
    return s;
  }

  function lineHeight(s) {
    return s.size * PT * (s.lh || 1.3);
  }

  /** Ascent of the current size: distance from the top of a text box to its baseline. */
  function ascent(s) {
    return s.size * PT * 0.76;
  }

  function measure(ctx, text) {
    return ctx.doc.getTextWidth(String(text));
  }

  /** Wrap `text` to `width`; at most `maxLines` lines, the last one ellipsised. */
  function wrap(ctx, text, width, maxLines = Infinity) {
    const raw = String(text == null ? '' : text).replace(/\s+/g, ' ').trim();
    if (!raw) return [];
    let lines = ctx.doc.splitTextToSize(raw, width);
    // splitTextToSize leaves over-long single words intact: hard-break them.
    const out = [];
    for (const line of lines) {
      if (measure(ctx, line) <= width + 0.01) { out.push(line); continue; }
      let cur = '';
      for (const ch of line) {
        if (measure(ctx, cur + ch) > width && cur) { out.push(cur); cur = ch; } else cur += ch;
      }
      if (cur) out.push(cur);
    }
    lines = out;
    if (lines.length > maxLines) {
      lines = lines.slice(0, maxLines);
      lines[maxLines - 1] = ellipsis(ctx, `${lines[maxLines - 1]}…`, width);
    }
    return lines;
  }

  function ellipsis(ctx, text, width) {
    let s = String(text);
    if (measure(ctx, s) <= width) return s;
    while (s.length > 1 && measure(ctx, `${s.replace(/…$/, '')}…`) > width) s = s.replace(/…$/, '').slice(0, -1);
    return `${s.replace(/…$/, '').trimEnd()}…`;
  }

  /** Draw text lines with their top at `y`; returns the height used. */
  function textBlock(ctx, lines, x, y, style, opts = {}) {
    const s = setType(ctx, style, opts.type || {});
    const lh = lineHeight(s);
    lines.forEach((line, i) => {
      const str = s.upper ? String(line).toUpperCase() : String(line);
      ctx.doc.text(str, x, y + ascent(s) + i * lh, { align: opts.align || 'left', baseline: 'alphabetic' });
    });
    ctx.doc.setCharSpace(0);
    return lines.length ? (lines.length - 1) * lh + s.size * PT * 1.0 : 0;
  }

  /** Width of a string including letter spacing (jsPDF's own width ignores it). */
  function spacedWidth(ctx, str, charSpace) {
    const n = Array.from(String(str)).length;
    return measure(ctx, str) + (charSpace || 0) * Math.max(0, n - 1);
  }

  /** Single line of text with its top at y. */
  function text(ctx, str, x, y, style, opts = {}) {
    const s = setType(ctx, style, opts.type || {});
    let t = s.upper ? String(str).toUpperCase() : String(str);
    if (opts.maxWidth) t = ellipsis(ctx, t, opts.maxWidth - (s.charSpace ? s.charSpace * t.length : 0));
    const w = spacedWidth(ctx, t, s.charSpace);
    const align = opts.align || 'left';
    // Align manually so letter-spaced labels end exactly at x.
    const left = align === 'right' ? x - w : (align === 'center' ? x - w / 2 : x);
    ctx.doc.text(t, left, y + ascent(s), { baseline: 'alphabetic' });
    ctx.doc.setCharSpace(0);
    return w;
  }

  function textHeight(ctx, nLines, style) {
    const s = { ...(ctx.theme.type[style] || ctx.theme.type.body) };
    return nLines ? (nLines - 1) * lineHeight(s) + s.size * PT : 0;
  }

  // -------------------------------------------------------------- pagination ---
  /** Vertical flow over pages. `header(ctx)` runs on each page the flow starts and
   *  returns the y where content begins. */
  class Flow {
    constructor(ctx, opts = {}) {
      this.ctx = ctx;
      this.header = opts.header || null;
      this.meta = opts.meta || {};
      this.box = contentBox(ctx.theme);
      this.bottom = this.box.y + this.box.h;
      this.started = false;
      this.y = this.box.y;
    }

    newPage() {
      this.ctx.newPage(this.meta);
      this.started = true;
      this.y = this.header ? this.header(this.ctx) : this.box.y;
      return this.y;
    }

    remaining() {
      return this.bottom - this.y;
    }

    /** Reserve `h` mm (plus `keepWith` mm that must follow on the same page). */
    place(h, keepWith = 0) {
      if (!this.started) this.newPage();
      else if (this.y + h + keepWith > this.bottom + 0.01) this.newPage();
      const top = this.y;
      this.y += h;
      if (Array.isArray(this.ctx.placements)) this.ctx.placements.push({ page: this.ctx.doc.getNumberOfPages(), top, h, bottom: this.bottom });
      return top;
    }

    gap(h) {
      if (this.started) this.y = Math.min(this.bottom, this.y + h);
    }
  }

  NS.layout = { THEME, FORMATS, makeTheme, PT, contentBox, col, color, setType, lineHeight, ascent, measure, spacedWidth, wrap, ellipsis, textBlock, text, textHeight, Flow };
})(typeof window !== 'undefined' ? window : globalThis);

/* Touracle TourBook PDF — 3. visual components.
 *
 * Stateless drawing functions on a jsPDF document: (ctx, box, data, opts). ctx holds
 * { doc, theme, t, fmt }. Everything is vector (paths, text); no raster images, so the
 * PDF is print-ready at any size. Components draw only what their data contains:
 * missing values leave a component out or show an em dash, never a made-up number.
 */
(function (root) {
  'use strict';
  const NS = (root.TouracleTourBook = root.TouracleTourBook || {});
  const L = NS.layout;
  const isNum = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));

  // -------------------------------------------------------------- primitives ---
  function c(ctx, name) { return L.color(ctx.theme, name); }
  function fillC(ctx, name) { ctx.doc.setFillColor(c(ctx, name)); }
  function drawC(ctx, name, width) {
    ctx.doc.setDrawColor(c(ctx, name));
    if (width !== undefined) ctx.doc.setLineWidth(width);
  }
  const _gs = new WeakMap();
  function alpha(ctx, a) {
    const doc = ctx.doc;
    if (!_gs.has(doc)) _gs.set(doc, {});
    const cache = _gs.get(doc);
    const k = String(Math.round(a * 10000));
    if (!cache[k]) cache[k] = new doc.GState({ opacity: a, 'stroke-opacity': a });
    doc.setGState(cache[k]);
  }
  /** Linear fade of one colour from opacity `a0` to 0 as a PNG with alpha (drawn on a
   *  canvas), stretched over the box: smooth in every viewer. dir 'right' or 'up'.
   *  Returns false without a canvas (the caller then uses stepped panels). */
  function fade(ctx, box, colorName, a0, dir, ease = 1.6) {
    try {
      const doc = root.document;
      if (!doc || !doc.createElement) return false;
      const n = 512;
      const cv = doc.createElement('canvas');
      cv.width = dir === 'up' ? 1 : n;
      cv.height = dir === 'up' ? n : 1;
      const g = cv.getContext('2d');
      const hex = c(ctx, colorName).replace('#', '');
      const [r, gg, b] = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16));
      const img = g.createImageData(cv.width, cv.height);
      for (let i = 0; i < n; i++) {
        const t = i / (n - 1);                          // 0 at the opaque edge
        const a = a0 * Math.pow(1 - t, ease);
        const k = (dir === 'up' ? n - 1 - i : i) * 4;
        img.data[k] = r; img.data[k + 1] = gg; img.data[k + 2] = b; img.data[k + 3] = Math.round(a * 255);
      }
      g.putImageData(img, 0, 0);
      ctx.doc.addImage(cv.toDataURL('image/png'), 'PNG', box.x, box.y, box.w, box.h, `fade-${colorName}-${dir}-${a0}-${ease}`, 'FAST');
      return true;
    } catch (_) {
      return false;
    }
  }

  function dash(ctx, pattern) { ctx.doc.setLineDashPattern(pattern || [], 0); }

  function path(ctx, pts, closed) {
    const doc = ctx.doc;
    if (!pts || pts.length < 2) return false;
    doc.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) doc.lineTo(pts[i][0], pts[i][1]);
    if (closed) doc.close();
    return true;
  }

  function clip(ctx, box, fn) {
    const doc = ctx.doc;
    doc.saveGraphicsState();
    doc.rect(box.x, box.y, box.w, box.h, null);
    doc.clip();
    doc.discardPath();
    try { fn(); } finally { doc.restoreGraphicsState(); }
  }

  /** Douglas–Peucker on projected points (mm). */
  function simplify(pts, tol) {
    if (pts.length <= 2) return pts.slice();
    const keep = new Uint8Array(pts.length);
    keep[0] = keep[pts.length - 1] = 1;
    const stack = [[0, pts.length - 1]];
    const t2 = tol * tol;
    while (stack.length) {
      const [a, b] = stack.pop();
      const [ax, ay] = pts[a], [bx, by] = pts[b];
      const dx = bx - ax, dy = by - ay;
      const len2 = dx * dx + dy * dy || 1e-12;
      let best = -1, bestD = t2;
      for (let i = a + 1; i < b; i++) {
        const px = pts[i][0] - ax, py = pts[i][1] - ay;
        const tt = Math.max(0, Math.min(1, (px * dx + py * dy) / len2));
        const ex = px - tt * dx, ey = py - tt * dy;
        const d = ex * ex + ey * ey;
        if (d > bestD) { bestD = d; best = i; }
      }
      if (best >= 0) { keep[best] = 1; stack.push([a, best], [best, b]); }
    }
    return pts.filter((_, i) => keep[i]);
  }

  /** Sutherland–Hodgman: clip a closed ring (projected mm) to a rectangle. */
  function clipRing(pts, r) {
    const edges = [
      (p) => p[0] >= r.x0, (p) => p[0] <= r.x1, (p) => p[1] >= r.y0, (p) => p[1] <= r.y1,
    ];
    const cut = [
      (a, b) => { const t = (r.x0 - a[0]) / (b[0] - a[0]); return [r.x0, a[1] + t * (b[1] - a[1])]; },
      (a, b) => { const t = (r.x1 - a[0]) / (b[0] - a[0]); return [r.x1, a[1] + t * (b[1] - a[1])]; },
      (a, b) => { const t = (r.y0 - a[1]) / (b[1] - a[1]); return [a[0] + t * (b[0] - a[0]), r.y0]; },
      (a, b) => { const t = (r.y1 - a[1]) / (b[1] - a[1]); return [a[0] + t * (b[0] - a[0]), r.y1]; },
    ];
    let out = pts;
    for (let e = 0; e < 4 && out.length; e++) {
      const inp = out;
      out = [];
      for (let i = 0; i < inp.length; i++) {
        const cur = inp[i], prev = inp[(i + inp.length - 1) % inp.length];
        const ci = edges[e](cur), pi = edges[e](prev);
        if (ci) {
          if (!pi) out.push(cut[e](prev, cur));
          out.push(cur);
        } else if (pi) {
          out.push(cut[e](prev, cur));
        }
      }
    }
    return out;
  }

  function niceStep(range, target) {
    const raw = range / Math.max(1, target);
    const p = Math.pow(10, Math.floor(Math.log10(raw)));
    const f = raw / p;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
  }

  function ticks(lo, hi, target) {
    const step = niceStep(hi - lo || 1, target);
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(Math.round(v * 1e6) / 1e6);
    return out;
  }

  // ------------------------------------------------------------------- icons ---
  /** Small line icons (size ~ 3.6 mm), stroke in `col`. */
  function icon(ctx, name, x, y, size, col) {
    const doc = ctx.doc;
    const s = size / 10;
    drawC(ctx, col || 'teal', 0.32);
    fillC(ctx, col || 'teal');
    doc.setLineCap('round');
    doc.setLineJoin('round');
    const P = (pts) => pts.map(([px, py]) => [x + px * s, y + py * s]);
    switch (name) {
      case 'route':
        path(ctx, P([[1, 8.5], [3.5, 4], [6, 6.5], [9, 1.5]]));
        doc.stroke();
        doc.circle(x + 1 * s, y + 8.5 * s, 0.9 * s, 'F');
        doc.circle(x + 9 * s, y + 1.5 * s, 0.9 * s, 'F');
        break;
      case 'mountain':
        path(ctx, P([[0.5, 9], [4, 2.5], [6, 6], [7.2, 4.5], [9.5, 9]]), true);
        doc.stroke();
        break;
      case 'calendar':
        doc.roundedRect(x + 1 * s, y + 2 * s, 8 * s, 7 * s, 0.8 * s, 0.8 * s, 'S');
        doc.line(x + 1 * s, y + 4.3 * s, x + 9 * s, y + 4.3 * s);
        doc.line(x + 3.2 * s, y + 1 * s, x + 3.2 * s, y + 3 * s);
        doc.line(x + 6.8 * s, y + 1 * s, x + 6.8 * s, y + 3 * s);
        break;
      case 'gauge':
        path(ctx, P([[1, 7.5], [1.3, 5.5], [2.5, 3.6], [4, 2.6], [5, 2.4], [6, 2.6], [7.5, 3.6], [8.7, 5.5], [9, 7.5]]));
        doc.stroke();
        doc.line(x + 5 * s, y + 7.5 * s, x + 7 * s, y + 4.2 * s);
        doc.circle(x + 5 * s, y + 7.5 * s, 0.7 * s, 'F');
        break;
      case 'peak':
        path(ctx, P([[0.5, 9.2], [5, 2.8], [9.5, 9.2]]), true);
        doc.stroke();
        doc.line(x + 5 * s, y + 2.8 * s, x + 5 * s, y + 0.6 * s);
        path(ctx, P([[5, 0.6], [7.2, 1.2], [5, 1.9]]), true);
        doc.fill();
        break;
      case 'water':
        for (const yy of [3.2, 5.8, 8.4]) {
          path(ctx, P([[0.8, yy], [2.4, yy - 1], [4.2, yy], [5.8, yy - 1], [7.6, yy], [9.2, yy - 1]]));
          doc.stroke();
        }
        break;
      case 'stage':
        doc.circle(x + 2 * s, y + 8 * s, 1.1 * s, 'S');
        doc.circle(x + 8 * s, y + 2 * s, 1.1 * s, 'S');
        dash(ctx, [0.5, 0.6]);
        path(ctx, P([[2.8, 7.2], [5, 6.4], [5, 3.6], [7.2, 2.8]]));
        doc.stroke();
        dash(ctx);
        break;
      case 'bed':
        doc.line(x + 0.8 * s, y + 2.5 * s, x + 0.8 * s, y + 8.8 * s);
        doc.line(x + 0.8 * s, y + 7 * s, x + 9.2 * s, y + 7 * s);
        doc.line(x + 9.2 * s, y + 7 * s, x + 9.2 * s, y + 8.8 * s);
        doc.roundedRect(x + 4 * s, y + 4.4 * s, 5.2 * s, 2.6 * s, 0.6 * s, 0.6 * s, 'S');
        doc.circle(x + 2.6 * s, y + 5.4 * s, 0.9 * s, 'S');
        break;
      default:
        doc.circle(x + 5 * s, y + 5 * s, 3 * s, 'S');
    }
    doc.setLineCap('butt');
    doc.setLineJoin('miter');
  }

  /** Weather symbol centred at (cx, cy); `icon` is the app's icon class. */
  function weatherIcon(ctx, cx, cy, size, kind) {
    const doc = ctx.doc;
    const s = size / 10;
    const sun = (x, y, r, rays) => {
      fillC(ctx, 'sun');
      doc.circle(x, y, r, 'F');
      if (rays) {
        drawC(ctx, 'sun', 0.35 * s * 1.6);
        doc.setLineCap('round');
        for (let k = 0; k < 8; k++) {
          const a = (k * Math.PI) / 4;
          doc.line(x + Math.cos(a) * r * 1.45, y + Math.sin(a) * r * 1.45, x + Math.cos(a) * r * 1.95, y + Math.sin(a) * r * 1.95);
        }
        doc.setLineCap('butt');
      }
    };
    const cloud = (x, y, w, col) => {
      fillC(ctx, col || 'cloud');
      const h = w * 0.5;
      doc.circle(x - w * 0.22, y + h * 0.08, h * 0.42, 'F');
      doc.circle(x + w * 0.05, y - h * 0.14, h * 0.55, 'F');
      doc.circle(x + w * 0.27, y + h * 0.1, h * 0.38, 'F');
      doc.roundedRect(x - w * 0.42, y + h * 0.02, w * 0.84, h * 0.46, h * 0.23, h * 0.23, 'F');
    };
    const drops = (x, y, n) => {
      drawC(ctx, 'rain', 0.42 * s * 1.5);
      doc.setLineCap('round');
      const gap = 1.7 * s;
      const x0 = x - ((n - 1) * gap) / 2;
      for (let k = 0; k < n; k++) doc.line(x0 + k * gap + 0.35 * s, y, x0 + k * gap - 0.25 * s, y + 1.6 * s);
      doc.setLineCap('butt');
    };
    switch (String(kind || '')) {
      case 'sunny':
        sun(cx, cy, 2.3 * s, true);
        break;
      case 'partly_cloudy':
        sun(cx + 1.4 * s, cy - 1.4 * s, 1.9 * s, true);
        fillC(ctx, 'paper');
        doc.circle(cx - 0.6 * s, cy + 0.6 * s, 2.6 * s, 'F');
        cloud(cx - 0.6 * s, cy + 1.2 * s, 6.4 * s);
        break;
      case 'light_rain':
        cloud(cx, cy - 1 * s, 7 * s);
        drops(cx, cy + 1.9 * s, 2);
        break;
      case 'rain':
        cloud(cx, cy - 1 * s, 7 * s, 'muted');
        drops(cx, cy + 1.9 * s, 3);
        break;
      case 'cloudy':
        cloud(cx, cy, 7.4 * s);
        break;
      default:
        drawC(ctx, 'rule', 0.3);
        doc.line(cx - 1.5 * s, cy, cx + 1.5 * s, cy);
    }
  }

  // --------------------------------------------------------------- building ---
  function sectionTitle(ctx, x, y, w, title, opts = {}) {
    let h = 0;
    if (opts.kicker) {
      L.text(ctx, opts.kicker, x, y, 'kicker');
      h += 3.6;
    }
    L.text(ctx, title, x, y + h, opts.style || 'h2', { maxWidth: w });
    h += opts.style === 'h1' ? 7 : 5;
    if (opts.note) {
      L.text(ctx, opts.note, x + w, y + h - (opts.style === 'h1' ? 5.4 : 4.1), 'micro', { align: 'right', maxWidth: w * 0.55 });
    }
    if (opts.rule !== false) {
      drawC(ctx, 'rule', 0.25);
      ctx.doc.line(x, y + h + 0.6, x + w, y + h + 0.6);
      h += 2.2;
    }
    return h;
  }

  function kpi(ctx, x, y, w, value, unit, label, opts = {}) {
    if (opts.icon) icon(ctx, opts.icon, x, y + 0.6, 3.6, 'teal');
    const ix = opts.icon ? x + 5.4 : x;
    const vw = L.text(ctx, value, ix, y, 'kpi');
    if (unit) L.text(ctx, unit, ix + vw + 1, y + 2.05, 'kpiUnit');
    const lines = (() => { L.setType(ctx, 'small'); return L.wrap(ctx, label, w - (ix - x), 2); })();
    L.textBlock(ctx, lines, ix, y + 7, 'small');
    return 7 + L.textHeight(ctx, lines.length, 'small');
  }

  function pill(ctx, x, y, str, opts = {}) {
    const s = L.setType(ctx, 'micro', { color: opts.color || 'teal', weight: 'semibold' });
    const w = L.measure(ctx, str) + 3;
    const h = s.size * L.PT + 1.9;
    fillC(ctx, opts.fill || 'tealWash');
    ctx.doc.roundedRect(x, y, w, h, h / 2, h / 2, 'F');
    L.text(ctx, str, x + 1.5, y + 0.95, 'micro', { type: { color: opts.color || 'teal', weight: 'semibold' } });
    return w;
  }

  // -------------------------------------------------------------------- map ---
  function projection(bbox, box, focus) {
    const latMid = ((bbox.minLat + bbox.maxLat) / 2) * (Math.PI / 180);
    const kx = Math.cos(latMid);
    const f = focus || box;
    const w = Math.max(1e-6, (bbox.maxLon - bbox.minLon) * kx);
    const h = Math.max(1e-6, bbox.maxLat - bbox.minLat);
    const scale = Math.min(f.w / w, f.h / h);
    const cx = f.x + f.w / 2, cy = f.y + f.h / 2;
    const lon0 = (bbox.minLon + bbox.maxLon) / 2, lat0 = (bbox.minLat + bbox.maxLat) / 2;
    const px = (lon, lat) => [cx + (lon - lon0) * kx * scale, cy - (lat - lat0) * scale];
    return { px, scale, kx, lonAt: (x) => lon0 + (x - cx) / (kx * scale), latAt: (y) => lat0 - (y - cy) / scale };
  }

  function routeBBox(route) {
    let minLon = Infinity, maxLon = -Infinity, minLat = Infinity, maxLat = -Infinity;
    for (const [lon, lat] of route.coords) {
      if (lon < minLon) minLon = lon;
      if (lon > maxLon) maxLon = lon;
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
    }
    return { minLon, maxLon, minLat, maxLat };
  }

  function routeSlice(route, fromKm, toKm) {
    const out = [];
    for (let i = 0; i < route.coords.length; i++) {
      const k = route.km[i];
      if (k >= fromKm - 1e-9 && k <= toKm + 1e-9) out.push(route.coords[i]);
    }
    return out;
  }

  /** Map of the real route geometry over Natural Earth coastlines.
   *  style 'hero' (dark, full-bleed) or 'light'. Returns the projection. */
  function mapView(ctx, box, model, opts = {}) {
    const doc = ctx.doc;
    const style = opts.style || 'light';
    const hero = style === 'hero';
    const route = model.route;
    if (!route) return null;
    const bb = opts.bbox || routeBBox(route);
    const padLon = (bb.maxLon - bb.minLon) * 0.06 + 0.05, padLat = (bb.maxLat - bb.minLat) * 0.06 + 0.04;
    const proj = projection({ minLon: bb.minLon - padLon, maxLon: bb.maxLon + padLon, minLat: bb.minLat - padLat, maxLat: bb.maxLat + padLat }, box, opts.focus);
    fillC(ctx, hero ? 'heroSea' : 'sea');
    doc.rect(box.x, box.y, box.w, box.h, 'F');
    clip(ctx, box, () => {
      // Land.
      const land = model.land && Array.isArray(model.land.rings) ? model.land.rings : [];
      const tol = 0.2;
      fillC(ctx, hero ? 'heroLand' : 'land');
      drawC(ctx, hero ? 'heroCoast' : 'coast', hero ? 0.18 : 0.15);
      const margin = 4;
      const view = { x0: box.x - margin, x1: box.x + box.w + margin, y0: box.y - margin, y1: box.y + box.h + margin };
      for (const ring of land) {
        // Clip to the visible area first: only what is seen goes into the PDF.
        const pts = simplify(clipRing(ring.map(([lon, lat]) => proj.px(lon, lat)), view), tol);
        if (pts.length < 3) continue;
        let a = Infinity, b = -Infinity, cc = Infinity, d = -Infinity;
        for (const p of pts) { if (p[0] < a) a = p[0]; if (p[0] > b) b = p[0]; if (p[1] < cc) cc = p[1]; if (p[1] > d) d = p[1]; }
        if (b < box.x - margin || a > box.x + box.w + margin || d < box.y - margin || cc > box.y + box.h + margin) continue;
        if (b - a < 0.8 && d - cc < 0.8) continue;
        path(ctx, pts, true);
        doc.fillStroke();
      }
      // Route, stage by stage.
      const rides = model.rides;
      const water = model.water || [];
      const draw = (coords, col, width, a) => {
        const pts = simplify(coords.map(([lon, lat]) => proj.px(lon, lat)), 0.06);
        if (pts.length < 2) return;
        if (a !== undefined) alpha(ctx, a);
        drawC(ctx, col, width);
        doc.setLineCap('round');
        doc.setLineJoin('round');
        path(ctx, pts);
        doc.stroke();
        if (a !== undefined) alpha(ctx, 1);
        doc.setLineCap('butt');
        doc.setLineJoin('miter');
      };
      if (hero) draw(route.coords, 'heroRoute', 2.4, 0.18);
      const segs = rides.length ? rides.map((d) => [d.startKm, d.endKm]) : [[0, Infinity]];
      segs.forEach(([a, b], i) => {
        const col = hero ? 'heroRoute' : (i % 2 ? 'tealMid' : 'teal');
        draw(routeSlice(route, a, b), col, hero ? 0.75 : 0.85);
      });
      // Water crossings dashed over a sea-coloured base.
      for (const w of water) {
        const coords = routeSlice(route, w.fromKm, w.toKm);
        draw(coords, hero ? 'heroSea' : 'sea', hero ? 0.9 : 1.0);
        dash(ctx, [0.8, 0.8]);
        draw(coords, hero ? 'heroRoute' : 'rain', 0.45);
        dash(ctx);
      }
      // Stage ends.
      if (opts.stageMarkers) {
        rides.forEach((d, i) => {
          if (i === rides.length - 1 || !d.endLatLon) return;
          const [x, y] = proj.px(d.endLatLon[1], d.endLatLon[0]);
          fillC(ctx, hero ? 'heroSea' : 'paper');
          drawC(ctx, hero ? 'heroRoute' : 'tealDark', 0.3);
          doc.circle(x, y, opts.stageMarkers === 'numbered' ? 1.7 : 0.75, 'FD');
          if (opts.stageMarkers === 'numbered') {
            L.text(ctx, String(d.number), x, y - 1.05, 'micro', { align: 'center', type: { color: 'tealDark', weight: 'bold', size: 5.4 } });
          }
        });
      }
      // Start and finish.
      const first = route.coords[0], last = route.coords[route.coords.length - 1];
      const [sx, sy] = proj.px(first[0], first[1]);
      const [fx, fy] = proj.px(last[0], last[1]);
      const ring = hero ? 'heroSea' : 'paper';
      fillC(ctx, ring);
      drawC(ctx, hero ? 'paper' : 'tealDark', 0.5);
      doc.circle(sx, sy, 1.6, 'FD');
      fillC(ctx, hero ? 'paper' : 'tealDark');
      doc.circle(sx, sy, 0.7, 'F');
      fillC(ctx, hero ? 'paper' : 'tealDark');
      drawC(ctx, ring, 0.5);
      doc.rect(fx - 1.45, fy - 1.45, 2.9, 2.9, 'FD');
      if (opts.labels) labels(ctx, box, proj, model, opts, [sx, sy], [fx, fy]);
    });
    return proj;
  }

  function haloText(ctx, str, x, y, style, opts = {}) {
    const doc = ctx.doc;
    const s = L.setType(ctx, style, opts.type || {});
    const t = s.upper ? String(str).toUpperCase() : String(str);
    const by = y + L.ascent(s);
    if (opts.halo) {
      doc.setDrawColor(c(ctx, opts.halo));
      doc.setLineWidth(opts.haloWidth || 0.9);
      doc.setLineJoin('round');
      doc.text(t, x, by, { align: opts.align || 'left', renderingMode: 'stroke' });
      doc.setLineJoin('miter');
    }
    doc.text(t, x, by, { align: opts.align || 'left', renderingMode: 'fill' });
    doc.setCharSpace(0);
    return L.measure(ctx, t);
  }

  /** Place labels for stage ends and countries without overlaps. */
  function labels(ctx, box, proj, model, opts, startXY, finishXY) {
    const hero = opts.style === 'hero';
    const placed = [];
    const free = (r) => placed.every((q) => r.x + r.w < q.x || q.x + q.w < r.x || r.y + r.h < q.y || q.y + q.h < r.y)
      && r.x >= box.x + 1 && r.x + r.w <= box.x + box.w - 1 && r.y >= box.y + 1 && r.y + r.h <= box.y + box.h - 1;
    // Reserve the marker positions.
    const rides = model.rides;
    for (const d of rides) {
      if (!d.endLatLon) continue;
      const [x, y] = proj.px(d.endLatLon[1], d.endLatLon[0]);
      placed.push({ x: x - 1.8, y: y - 1.8, w: 3.6, h: 3.6 });
    }
    placed.push({ x: startXY[0] - 1.8, y: startXY[1] - 1.8, w: 3.6, h: 3.6 });
    for (const r of opts.reserve || []) placed.push(r);
    const style = hero ? 'small' : 'micro';
    const put = (str, x, y, weight, colorName) => {
      if (!str) return false;
      L.setType(ctx, style, { weight });
      const w = L.measure(ctx, str);
      const h = ctx.theme.type[style].size * L.PT;
      for (const [dx, dy, align] of [[2.4, -h / 2, 'left'], [-2.4 - w, -h / 2, 'left'], [-w / 2, -h - 2.4, 'left'], [-w / 2, 2.4, 'left']]) {
        const r = { x: x + dx, y: y + dy, w, h };
        if (!free(r)) continue;
        placed.push({ x: r.x - 0.6, y: r.y - 0.6, w: r.w + 1.2, h: r.h + 1.2 });
        haloText(ctx, str, r.x, r.y, style, { align, halo: hero ? null : 'land', haloWidth: 0.9, type: { weight, color: colorName } });
        return true;
      }
      return false;
    };
    const nameOf = (p) => (p.isCoordinate ? '' : p.name);
    put(nameOf(model.startPlace), startXY[0], startXY[1], 'bold', hero ? 'paper' : 'ink');
    put(nameOf(model.endPlace), finishXY[0], finishXY[1], 'bold', hero ? 'paper' : 'ink');
    if (opts.labels === 'all') {
      const seen = new Set([nameOf(model.startPlace), nameOf(model.endPlace)]);
      for (const d of rides.slice(0, -1)) {
        const n = nameOf(d.end);
        if (!n || seen.has(n) || !d.endLatLon) continue;
        seen.add(n);
        const [x, y] = proj.px(d.endLatLon[1], d.endLatLon[0]);
        put(n, x, y, 'semibold', hero ? 'tealLight' : 'text');
      }
    }
    // Country names (Intl display names in the export language).
    if (opts.countries) {
      for (const cn of model.countries || []) {
        if (!cn.centroid) continue;
        const name = ctx.fmt.country(cn.code);
        const [x, y] = proj.px(cn.centroid[0], cn.centroid[1]);
        L.setType(ctx, 'kicker');
        const w = L.spacedWidth(ctx, name.toUpperCase(), ctx.theme.type.kicker.charSpace);
        const h = 2.6;
        for (const [dx, dy] of [[-w - 6, -h / 2], [6, -h / 2], [-w / 2, -9], [-w / 2, 7], [-w - 12, -h / 2], [12, -h / 2]]) {
          const r = { x: x + dx, y: y + dy, w, h };
          if (!free(r)) continue;
          placed.push(r);
          haloText(ctx, name, r.x, r.y, 'kicker', { type: { color: hero ? 'tealLight' : 'faint' } });
          break;
        }
      }
    }
  }

  // ------------------------------------------------------------------ charts ---
  /** Elevation profile. opts: stages (bool), water (bool), maxMarker (bool), compact,
   *  range ({ fromKm, toKm }: one stage, with its own scale and highest point). */
  function elevationChart(ctx, box, model, opts = {}) {
    const doc = ctx.doc;
    const el = model.elevation;
    if (!el) return false;
    const xs = el.series.x, ys = el.series.y;
    const range = opts.range || null;
    const x0 = range ? range.fromKm : xs[0], x1 = range ? range.toKm : xs[xs.length - 1];
    let localMax = null;
    if (range) {
      for (let i = 0; i < xs.length; i++) {
        if (xs[i] < x0 || xs[i] > x1) continue;
        if (!localMax || ys[i] > localMax.elevM) localMax = { km: xs[i], elevM: ys[i] };
      }
    }
    const yMax = Math.max(100, range ? (localMax ? localMax.elevM : 100) : el.max);
    const yStep = niceStep(yMax, opts.compact ? 3 : 4);
    const top = Math.ceil((yMax * 1.04) / yStep) * yStep;
    const yTicks = [];
    for (let v = 0; v <= top + 1e-6; v += yStep) yTicks.push(v);
    const axisW = 9;
    const headroom = opts.stages || range ? 4.2 : 1;
    const plot = { x: box.x + axisW, y: box.y + headroom, w: box.w - axisW - 1, h: box.h - headroom - 5.5 };
    const X = (v) => plot.x + ((v - x0) / (x1 - x0 || 1)) * plot.w;
    const Y = (v) => plot.y + plot.h - (Math.max(0, v) / top) * plot.h;
    // Grid + y labels.
    drawC(ctx, 'rule', 0.18);
    for (const t of yTicks) {
      dash(ctx, t === 0 ? [] : [0.4, 0.8]);
      doc.line(plot.x, Y(t), plot.x + plot.w, Y(t));
      L.text(ctx, ctx.fmt.int(t), plot.x - 1.4, Y(t) - 1.1, 'micro', { align: 'right' });
    }
    dash(ctx);
    L.text(ctx, ctx.t('pdf.unit.m'), plot.x - 1.4, plot.y - 4.2 + (headroom > 1 ? 0 : 3.2), 'micro', { align: 'right' });
    // Water crossings.
    if (opts.water !== false) {
      for (const w of model.water || []) {
        const a = Math.max(x0, w.fromKm), b = Math.min(x1, w.toKm);
        if (b <= a) continue;
        fillC(ctx, 'water');
        doc.rect(X(a), plot.y, Math.max(0.3, X(b) - X(a)), plot.h, 'F');
      }
    }
    // Area (min/max per 0.25 mm column keeps peaks).
    const cols = Math.max(50, Math.round(plot.w / 0.25));
    const pts = [];
    let j = 0;
    for (let k = 0; k < cols; k++) {
      const a = x0 + ((x1 - x0) * k) / cols, b = x0 + ((x1 - x0) * (k + 1)) / cols;
      let lo = Infinity, hi = -Infinity, first = null;
      while (j < xs.length && xs[j] < b) {
        if (xs[j] >= a) { lo = Math.min(lo, ys[j]); hi = Math.max(hi, ys[j]); if (first === null) first = ys[j]; }
        j++;
      }
      if (hi === -Infinity) continue;
      const xm = X((a + b) / 2);
      pts.push([xm, Y(hi)]);
      if (lo < hi - 1) pts.push([xm + 0.01, Y(lo)]);
    }
    if (pts.length > 1) {
      const area = [[pts[0][0], Y(0)], ...pts, [pts[pts.length - 1][0], Y(0)]];
      fillC(ctx, 'tealLight');
      alpha(ctx, 0.55);
      path(ctx, area, true);
      doc.fill();
      alpha(ctx, 1);
      drawC(ctx, 'teal', 0.28);
      doc.setLineJoin('round');
      path(ctx, pts);
      doc.stroke();
      doc.setLineJoin('miter');
    }
    // Stage boundaries.
    if (opts.stages && !range) {
      const rides = model.rides;
      L.setType(ctx, 'micro');
      rides.forEach((d, i) => {
        if (i > 0) {
          drawC(ctx, 'ruleStrong', 0.18);
          dash(ctx, [0.3, 0.6]);
          doc.line(X(d.startKm), plot.y - 0.5, X(d.startKm), plot.y + plot.h);
          dash(ctx);
        }
        const mid = X((d.startKm + d.endKm) / 2);
        if (X(d.endKm) - X(d.startKm) > 3.2) L.text(ctx, String(d.number), mid, plot.y - 3.9, 'micro', { align: 'center', type: { weight: 'semibold', color: 'muted' } });
      });
    }
    // x axis.
    drawC(ctx, 'ruleStrong', 0.22);
    doc.line(plot.x, plot.y + plot.h, plot.x + plot.w, plot.y + plot.h);
    const xt = ticks(x0, x1, opts.compact ? 5 : 8);
    const unitW = (() => { L.setType(ctx, 'micro', { weight: 'semibold' }); return L.measure(ctx, ctx.t('pdf.unit.km')); })();
    for (const t of xt) {
      L.setType(ctx, 'micro');
      const half = L.measure(ctx, ctx.fmt.int(t)) / 2;
      if (X(t) + half > plot.x + plot.w - unitW - 1.5) continue;
      L.text(ctx, ctx.fmt.int(t), X(t), plot.y + plot.h + 1.3, 'micro', { align: 'center' });
    }
    L.text(ctx, ctx.t('pdf.unit.km'), plot.x + plot.w, plot.y + plot.h + 1.3, 'micro', { align: 'right', type: { weight: 'semibold' } });
    // Highest point.
    const highest = range ? localMax : model.highest;
    if (opts.maxMarker && highest) {
      const hx = X(highest.km), hy = Y(highest.elevM);
      fillC(ctx, 'tealDark');
      doc.circle(hx, hy, 0.75, 'F');
      const label = `${ctx.fmt.int(highest.elevM)} ${ctx.t('pdf.unit.m')}`;
      L.setType(ctx, 'micro', { weight: 'bold' });
      const w = L.measure(ctx, label) + 2.4;
      const bx = Math.min(plot.x + plot.w - w, Math.max(plot.x, hx - w / 2));
      const by = Math.max(box.y - 0.5, hy - 5.2);
      fillC(ctx, 'paper');
      drawC(ctx, 'tealDark', 0.2);
      doc.roundedRect(bx, by, w, 3.4, 0.8, 0.8, 'FD');
      L.text(ctx, label, bx + w / 2, by + 0.75, 'micro', { align: 'center', type: { weight: 'bold', color: 'tealDark' } });
    }
    return true;
  }

  /** Climate by day: typical range band, mean temperature, precipitation bars and
   *  weather symbols. Days without weather values are left empty. */
  function climateChart(ctx, box, model, opts = {}) {
    const doc = ctx.doc;
    const days = model.days;
    const n = days.length;
    if (!n || !model.climate.available) return false;
    const temps = [];
    for (const d of days) for (const v of [d.tempC, d.tempLowC, d.tempHighC]) if (isNum(v)) temps.push(v);
    const tLo = Math.floor(Math.min(0, ...temps) / 5) * 5;
    const tHi = Math.max(tLo + 10, Math.ceil(Math.max(...temps, 10) / 5) * 5);
    const rains = days.map((d) => d.rainMm).filter(isNum);
    const rTop = Math.max(5, Math.ceil(Math.max(0, ...rains) / 5) * 5);
    const iconH = opts.icons === false ? 0 : 8.5;
    const plot = { x: box.x + 8, y: box.y + iconH, w: box.w - 16, h: box.h - iconH - 6 };
    const slot = plot.w / n;
    const X = (i) => plot.x + slot * (i + 0.5);
    const YT = (v) => plot.y + plot.h - ((v - tLo) / (tHi - tLo)) * plot.h;
    const YR = (v) => plot.y + plot.h - (v / rTop) * plot.h;
    // Grid on the temperature scale.
    const tt = ticks(tLo, tHi, 4);
    drawC(ctx, 'rule', 0.18);
    for (const t of tt) {
      dash(ctx, t === tLo ? [] : [0.4, 0.8]);
      doc.line(plot.x, YT(t), plot.x + plot.w, YT(t));
      L.text(ctx, ctx.fmt.int(t), plot.x - 1.4, YT(t) - 1.1, 'micro', { align: 'right', type: { color: 'temp' } });
    }
    dash(ctx);
    for (const r of ticks(0, rTop, 4)) {
      L.text(ctx, ctx.fmt.int(r), plot.x + plot.w + 1.4, YR(r) - 1.1, 'micro', { type: { color: 'rain' } });
    }
    L.text(ctx, '°C', plot.x - 1.4, plot.y - 3.2 - (iconH ? 0 : 0), 'micro', { align: 'right', type: { color: 'temp', weight: 'semibold' } });
    L.text(ctx, ctx.t('pdf.unit.mm'), plot.x + plot.w + 1.4, plot.y - 3.2, 'micro', { type: { color: 'rain', weight: 'semibold' } });
    // Rain bars.
    const bw = Math.min(5.5, slot * 0.42);
    days.forEach((d, i) => {
      if (!isNum(d.rainMm) || d.rainMm <= 0) return;
      fillC(ctx, 'rain');
      alpha(ctx, 0.8);
      doc.rect(X(i) - bw / 2, YR(d.rainMm), bw, plot.y + plot.h - YR(d.rainMm), 'F');
      alpha(ctx, 1);
    });
    // Typical range band.
    const band = days.map((d, i) => (isNum(d.tempLowC) && isNum(d.tempHighC) ? [X(i), YT(d.tempLowC), YT(d.tempHighC)] : null));
    let run = [];
    const flush = () => {
      if (run.length >= 2) {
        const poly = [...run.map((p) => [p[0], p[2]]), ...run.slice().reverse().map((p) => [p[0], p[1]])];
        fillC(ctx, 'tempWash');
        alpha(ctx, 0.9);
        path(ctx, poly, true);
        doc.fill();
        alpha(ctx, 1);
      }
      run = [];
    };
    band.forEach((p) => { if (p) run.push(p); else flush(); });
    flush();
    // Mean temperature line.
    const line = days.map((d, i) => (isNum(d.tempC) ? [X(i), YT(d.tempC)] : null));
    drawC(ctx, 'temp', 0.45);
    doc.setLineJoin('round');
    let seg = [];
    const flushLine = () => { if (seg.length >= 2) { path(ctx, seg); doc.stroke(); } seg = []; };
    line.forEach((p) => { if (p) seg.push(p); else flushLine(); });
    flushLine();
    doc.setLineJoin('miter');
    fillC(ctx, 'paper');
    drawC(ctx, 'temp', 0.35);
    line.forEach((p) => { if (p) doc.circle(p[0], p[1], 0.65, 'FD'); });
    // Weather symbols and x labels.
    const labelEvery = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(plot.w / 11))));
    days.forEach((d, i) => {
      if (iconH && d.icon) weatherIcon(ctx, X(i), box.y + 3.6, Math.min(5.2, slot * 0.75), d.icon);
      if (i % labelEvery === 0 || i === n - 1) {
        L.text(ctx, ctx.fmt.dayMonth(d.dateIso), X(i), plot.y + plot.h + 1.4, 'micro', { align: 'center', type: { color: d.ride ? 'muted' : 'teal' } });
      }
    });
    drawC(ctx, 'ruleStrong', 0.22);
    doc.line(plot.x, plot.y + plot.h, plot.x + plot.w, plot.y + plot.h);
    return true;
  }

  function legend(ctx, x, y, items) {
    let cx = x;
    for (const it of items) {
      if (it.kind === 'line') {
        drawC(ctx, it.color, 0.5);
        ctx.doc.line(cx, y + 1.3, cx + 4, y + 1.3);
        fillC(ctx, 'paper');
        drawC(ctx, it.color, 0.35);
        ctx.doc.circle(cx + 2, y + 1.3, 0.6, 'FD');
      } else if (it.kind === 'band') {
        fillC(ctx, it.color);
        ctx.doc.rect(cx, y + 0.3, 4, 2, 'F');
      } else {
        fillC(ctx, it.color);
        ctx.doc.rect(cx + 1, y + 0.1, 2, 2.4, 'F');
      }
      const w = L.text(ctx, it.label, cx + 5.2, y + 0.15, 'micro', { type: { color: 'muted' } });
      cx += 5.2 + w + 4.5;
    }
    return cx - x;
  }

  /** Mini profile of one stage on the document-wide scale (x: km per mm shared by
   *  all stages, y: the tour's elevation range). */
  function miniProfile(ctx, box, model, day, scale) {
    const doc = ctx.doc;
    const p = day.profile;
    if (!p || p.x.length < 2) return false;
    const w = Math.max(4, Math.min(box.w, (day.endKm - day.startKm) * scale.mmPerKm));
    const yLo = scale.minM, yHi = scale.maxM;
    const X = (v) => box.x + ((v - day.startKm) / Math.max(1e-6, day.endKm - day.startKm)) * w;
    const Y = (v) => box.y + box.h - ((v - yLo) / Math.max(1, yHi - yLo)) * box.h;
    fillC(ctx, 'panel');
    doc.rect(box.x, box.y, w, box.h, 'F');
    for (const wc of day.waterCrossings || []) {
      const a = Math.max(day.startKm, wc.fromKm), b = Math.min(day.endKm, wc.toKm);
      fillC(ctx, 'water');
      doc.rect(X(a), box.y, Math.max(0.3, X(b) - X(a)), box.h, 'F');
    }
    const cols = Math.max(20, Math.round(w / 0.3));
    const pts = [];
    let j = 0;
    for (let k = 0; k < cols; k++) {
      const a = day.startKm + ((day.endKm - day.startKm) * k) / cols, b = day.startKm + ((day.endKm - day.startKm) * (k + 1)) / cols;
      let hi = -Infinity;
      while (j < p.x.length && p.x[j] < b) { if (p.x[j] >= a) hi = Math.max(hi, p.y[j]); j++; }
      if (hi > -Infinity) pts.push([X((a + b) / 2), Y(hi)]);
    }
    if (pts.length > 1) {
      fillC(ctx, 'tealLight');
      path(ctx, [[pts[0][0], box.y + box.h], ...pts, [pts[pts.length - 1][0], box.y + box.h]], true);
      doc.fill();
      drawC(ctx, 'teal', 0.25);
      doc.setLineJoin('round');
      path(ctx, pts);
      doc.stroke();
      doc.setLineJoin('miter');
    }
    return w;
  }

  /** Horizontal bars: items [{label, value, valueLabel, color}]. */
  function bars(ctx, box, items, opts = {}) {
    const max = Math.max(1e-9, ...items.map((i) => i.value));
    const labelW = opts.labelW || 22;
    const valueW = opts.valueW || 15;
    const rowH = Math.min(opts.rowH || 5, box.h / Math.max(1, items.length));
    items.forEach((it, i) => {
      const y = box.y + i * rowH;
      L.text(ctx, it.label, box.x, y + rowH / 2 - 1.2, 'micro', { type: { color: 'text' }, maxWidth: labelW - 1 });
      const bw = ((box.w - labelW - valueW) * it.value) / max;
      fillC(ctx, 'panel');
      ctx.doc.rect(box.x + labelW, y + rowH * 0.2, box.w - labelW - valueW, rowH * 0.6, 'F');
      if (bw > 0) {
        fillC(ctx, it.color || 'teal');
        ctx.doc.rect(box.x + labelW, y + rowH * 0.2, Math.max(0.3, bw), rowH * 0.6, 'F');
      }
      L.text(ctx, it.valueLabel, box.x + box.w, y + rowH / 2 - 1.2, 'micro', { align: 'right', type: { color: 'ink', weight: 'semibold' } });
    });
    return items.length * rowH;
  }

  /** Ruled lines for handwritten notes. */
  function ruledLines(ctx, x, y, w, h, spacing = 7) {
    drawC(ctx, 'rule', 0.2);
    dash(ctx, [0.3, 0.9]);
    for (let yy = y + spacing; yy <= y + h + 0.01; yy += spacing) ctx.doc.line(x, yy, x + w, yy);
    dash(ctx);
  }

  NS.components = {
    c, fillC, drawC, alpha, fade, dash, path, clip, simplify, ticks, niceStep,
    icon, weatherIcon, sectionTitle, kpi, pill, mapView, projection, haloText,
    elevationChart, climateChart, legend, miniProfile, bars, ruledLines,
  };
})(typeof window !== 'undefined' ? window : globalThis);

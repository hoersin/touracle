/* Touracle TourBook PDF — topographic maps.
 *
 * The maps of the TourBook (cover inset, main route map, Ride Book stage maps) are
 * OpenTopoMap raster images (backend /api/map_image: tiles fetched once and cached,
 * see backend/map_tiles.py) with the tour drawn on top as vectors: route by stage,
 * stage numbers, start / finish, scale bar, north arrow and the attribution.
 *
 * Map frames are planned before the pages are laid out (`plan`), because images
 * have to be fetched asynchronously and page modules draw synchronously. The frame
 * geometry (`boxes`) is shared by planning and drawing, per output format.
 * A tile pixel is placed at 0.15–0.30 mm on paper, so the map's own labels keep the
 * size they were designed for (OpenTopoMap has no print resolution). Without an image
 * (offline, unavailable) the callers fall back to the vector map.
 */
(function (root) {
  'use strict';
  const NS = (root.TouracleTourBook = root.TouracleTourBook || {});
  const L = NS.layout;
  const C = NS.components;

  const TILE = 256;
  const MIN_MM_PER_PX = 0.15;
  const MAX_MM_PER_PX = 0.3;
  const MAX_TILES = 110;
  const ATTRIBUTION = 'Map data: © OpenStreetMap contributors, SRTM | Map style: © OpenTopoMap (CC-BY-SA)';
  const ROUTE = ['#c0177e', '#5b2a96'];           // stage colours on the topographic map
  const deg = Math.PI / 180;

  // --------------------------------------------------------------- mercator ---
  function mx(lon, z) { return ((lon + 180) / 360) * TILE * 2 ** z; }
  function my(lat, z) {
    const s = Math.sin(Math.max(-85, Math.min(85, lat)) * deg);
    return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * TILE * 2 ** z;
  }

  function bboxOf(coords) {
    let minLon = Infinity, maxLon = -Infinity, minLat = Infinity, maxLat = -Infinity;
    for (const [lon, lat] of coords) {
      if (lon < minLon) minLon = lon;
      if (lon > maxLon) maxLon = lon;
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
    }
    return { minLon, maxLon, minLat, maxLat };
  }

  function tileCount(f) {
    return (Math.floor((f.x + f.w - 1) / TILE) - Math.floor(f.x / TILE) + 1) * (Math.floor((f.y + f.h - 1) / TILE) - Math.floor(f.y / TILE) + 1);
  }

  /** Zoom and pixel window that show `bbox` in `box` (mm) at print scale. */
  function frame(bbox, box, opts = {}) {
    const pad = opts.pad === undefined ? 0.07 : opts.pad;
    const minD = opts.minMmPerPx || MIN_MM_PER_PX, maxD = opts.maxMmPerPx || MAX_MM_PER_PX;
    for (let z = opts.maxZoom || 13; z >= 2; z--) {
      const x0 = mx(bbox.minLon, z), x1 = mx(bbox.maxLon, z);
      const y0 = my(bbox.maxLat, z), y1 = my(bbox.minLat, z);
      const sx = Math.max(1, (x1 - x0) * (1 + 2 * pad)), sy = Math.max(1, (y1 - y0) * (1 + 2 * pad));
      const dmax = Math.min(box.w / sx, box.h / sy);
      if (dmax < minD && z > 2) continue;
      const d = Math.min(dmax, maxD);
      const w = Math.round(box.w / d), h = Math.round(box.h / d);
      const f = { z, x: Math.round((x0 + x1) / 2 - w / 2), y: Math.round((y0 + y1) / 2 - h / 2), w, h };
      if (tileCount(f) > MAX_TILES && z > 2) continue;
      return f;
    }
    return null;
  }

  function projectionFor(f, box) {
    const kx = box.w / f.w, ky = box.h / f.h;
    return {
      px: (lon, lat) => [box.x + (mx(lon, f.z) - f.x) * kx, box.y + (my(lat, f.z) - f.y) * ky],
      mmPerPx: kx,
      kmPerMm: (lat) => (156543.034 * Math.cos(lat * deg)) / 2 ** f.z / kx / 1000,
    };
  }

  // --------------------------------------------------------------- geometry ---
  /** Frames of the maps, per format. Page modules draw exactly these boxes. */
  const boxes = {
    heroH(theme) { return theme.orientation === 'landscape' ? 82 : 92; },
    coverInset(theme) {
      const heroH = boxes.heroH(theme);
      const land = theme.orientation === 'landscape';
      const w = land ? 64 : 56, h = land ? 44 : 39;
      return { x: theme.page.w - theme.margin.right - w, y: heroH - 8.5 - h, w, h };
    },
    /** Main route map: below the section title; the stage index sits under it
     *  (portrait) or beside it (landscape). */
    mainMap(theme, model, extraH = 0) {
      const x = theme.margin.left, top = 31;
      const W = theme.page.w - theme.margin.left - theme.margin.right;
      if (theme.orientation === 'landscape') {
        return { x, y: top, w: W - 66, h: theme.footerY - 8 - top };
      }
      const rows = Math.ceil((model.rides.length || 1) / 2);
      const listH = Math.min(rows, 26) * 4.6 + 9;
      return { x, y: top, w: W, h: Math.max(110, theme.footerY - 8 - top - listH - extraH) };
    },
    stageMap(theme) {
      return { x: theme.margin.left, y: 41, w: 172, h: 104 };
    },
  };

  function routeSlice(route, fromKm, toKm) {
    const out = [];
    for (let i = 0; i < route.coords.length; i++) {
      const k = route.km[i];
      if (k >= fromKm - 1e-9 && k <= toKm + 1e-9) out.push(route.coords[i]);
    }
    return out;
  }

  /** Map images a document needs: [{ key, z, x, y, w, h }]. */
  function plan(model, theme, opts = {}) {
    const out = [];
    const route = model.route;
    if (!route) return out;
    const ids = new Set(opts.modules || []);
    const all = bboxOf(route.coords);
    if (ids.has('overview') && opts.coverPhoto) {
      const f = frame(all, boxes.coverInset(theme), { pad: 0.12 });
      if (f) out.push({ key: 'cover', ...f });
    }
    if (ids.has('map')) {
      const f = frame(all, boxes.mainMap(theme, model, opts.mapExtraH || 0), { pad: 0.05 });
      if (f) out.push({ key: 'main', ...f });
    }
    if (ids.has('roadbook') && theme.format === 'ridebook') {
      for (const d of model.rides) {
        const coords = routeSlice(route, d.startKm, d.endKm);
        if (coords.length < 2) continue;
        const f = frame(bboxOf(coords), boxes.stageMap(theme), { pad: 0.1, maxZoom: 12 });
        if (f) out.push({ key: `stage-${d.number}`, ...f });
      }
    }
    return out;
  }

  // ---------------------------------------------------------------- drawing ---
  function roundedLabel(ctx, str, x, y, style, opts = {}) {
    const s = L.setType(ctx, style, opts.type || {});
    const w = L.measure(ctx, str);
    const h = s.size * L.PT;
    const left = opts.align === 'right' ? x - w : x;
    C.fillC(ctx, 'paper');
    C.alpha(ctx, opts.bgAlpha === undefined ? 0.88 : opts.bgAlpha);
    ctx.doc.roundedRect(left - 1.1, y - 0.8, w + 2.2, h + 1.6, 0.8, 0.8, 'F');
    C.alpha(ctx, 1);
    L.text(ctx, str, left, y, style, { type: opts.type || {} });
    return { x: left - 1.1, y: y - 0.8, w: w + 2.2, h: h + 1.6 };
  }

  function northArrow(ctx, x, y, size) {
    const doc = ctx.doc;
    C.fillC(ctx, 'paper');
    C.alpha(ctx, 0.88);
    doc.circle(x, y, size * 0.95, 'F');
    C.alpha(ctx, 1);
    doc.setFillColor('#14212b');
    doc.triangle(x, y - size * 0.7, x - size * 0.32, y + size * 0.42, x, y + size * 0.18, 'F');
    doc.setFillColor('#9aa5ae');
    doc.triangle(x, y - size * 0.7, x + size * 0.32, y + size * 0.42, x, y + size * 0.18, 'F');
    L.text(ctx, 'N', x, y - size * 0.7 - 2.6, 'micro', { align: 'center', type: { color: 'ink', weight: 'bold', size: 5.6 } });
  }

  function scaleBar(ctx, box, proj, lat) {
    const kmPerMm = proj.kmPerMm(lat);
    const target = Math.min(32, box.w * 0.22) * kmPerMm;
    const km = C.niceStep(target, 1);
    const w = km / kmPerMm;
    const x = box.x + 4, y = box.y + box.h - 6;
    C.fillC(ctx, 'paper');
    C.alpha(ctx, 0.88);
    ctx.doc.roundedRect(x - 2, y - 3.4, w + 4 + 15, 6.4, 0.8, 0.8, 'F');
    C.alpha(ctx, 1);
    ctx.doc.setFillColor('#14212b');
    ctx.doc.rect(x, y - 0.5, w / 2, 1, 'F');
    ctx.doc.setFillColor('#ffffff');
    ctx.doc.rect(x + w / 2, y - 0.5, w / 2, 1, 'F');
    C.drawC(ctx, 'ink', 0.2);
    ctx.doc.rect(x, y - 0.5, w, 1, 'S');
    L.text(ctx, `${ctx.fmt.int(km)} ${ctx.t('pdf.unit.km')}`, x + w + 2, y - 1.3, 'micro', { type: { color: 'ink', weight: 'semibold' } });
  }

  function attribution(ctx, box, compact) {
    const str = compact ? '© OpenStreetMap, OpenTopoMap (CC-BY-SA)' : ATTRIBUTION;
    L.setType(ctx, 'micro', { size: compact ? 4.2 : 5 });
    const w = L.measure(ctx, str);
    const h = (compact ? 4.2 : 5) * L.PT;
    C.fillC(ctx, 'paper');
    C.alpha(ctx, 0.85);
    ctx.doc.rect(box.x + box.w - w - 2.4, box.y + box.h - h - 1.6, w + 2.4, h + 1.6, 'F');
    C.alpha(ctx, 1);
    L.text(ctx, str, box.x + box.w - 1.2, box.y + box.h - h - 0.8, 'micro', { align: 'right', type: { size: compact ? 4.2 : 5, color: 'muted' } });
  }

  function badge(ctx, x, y, n, r, colour) {
    const doc = ctx.doc;
    doc.setFillColor('#ffffff');
    doc.setDrawColor(colour);
    doc.setLineWidth(Math.max(0.25, r * 0.22));
    doc.circle(x, y, r, 'FD');
    L.text(ctx, String(n), x, y - r * 0.62, 'micro', { align: 'center', type: { color: colour, weight: 'bold', size: r * 3.1 } });
  }

  /** Topographic map: the image of `frameKey` with the tour drawn on top.
   *  opts: kind 'main' | 'inset' | 'stage', stage (ride day) for stage maps.
   *  Returns false when there is no image (the caller draws its fallback). */
  function topoMap(ctx, box, model, mapKey, opts = {}) {
    const img = ctx.maps && ctx.maps[mapKey];
    if (!img || !img.data || !model.route) return false;
    const doc = ctx.doc;
    const kind = opts.kind || 'main';
    const proj = projectionFor(img, box);
    const route = model.route;
    const inset = kind === 'inset';
    C.clip(ctx, box, () => {
      doc.addImage(img.data, 'JPEG', box.x, box.y, box.w, box.h, `map-${mapKey}-${img.z}-${img.x}-${img.y}`, 'NONE');
      // A light wash calms the colours so the route stays the strongest element.
      C.fillC(ctx, 'paper');
      C.alpha(ctx, inset ? 0.32 : (kind === 'stage' ? 0.1 : 0.14));
      doc.rect(box.x, box.y, box.w, box.h, 'F');
      C.alpha(ctx, 1);
      const lw = inset ? 0.6 : 1.05;
      const draw = (coords, colour, width, dashed) => {
        const pts = C.simplify(coords.map(([lon, lat]) => proj.px(lon, lat)), inset ? 0.12 : 0.05);
        if (pts.length < 2) return;
        doc.setDrawColor(colour);
        doc.setLineWidth(width);
        doc.setLineCap('round');
        doc.setLineJoin('round');
        if (dashed) C.dash(ctx, dashed);
        C.path(ctx, pts);
        doc.stroke();
        if (dashed) C.dash(ctx);
      };
      const rides = model.rides.length ? model.rides : [{ number: 1, startKm: 0, endKm: Infinity }];
      const focus = opts.stage || null;
      // White casing under the whole route, then the stages in alternating colours.
      draw(route.coords, '#ffffff', lw + (inset ? 0.7 : 1.1));
      rides.forEach((d, i) => {
        const col = focus ? (d.number === focus.number ? ROUTE[0] : '#8a8f98') : ROUTE[i % 2];
        draw(routeSlice(route, d.startKm, d.endKm), col, focus && d.number !== focus.number ? lw * 0.7 : lw);
      });
      for (const w of model.water || []) {
        const coords = routeSlice(route, w.fromKm, w.toKm);
        draw(coords, '#ffffff', lw + 0.4);
        draw(coords, '#2f6fa3', lw * 0.7, [1.2, 1]);
      }
      // Stage boundaries and numbers (number at the middle of its stage).
      const r = inset ? 1.35 : 2.05;
      const every = inset ? Math.max(1, Math.ceil(rides.length / 14)) : 1;
      rides.forEach((d, i) => {
        if (focus && d.number !== focus.number) return;
        if (i < rides.length - 1 && d.endLatLon && !inset) {
          const [x, y] = proj.px(d.endLatLon[1], d.endLatLon[0]);
          doc.setFillColor('#ffffff');
          doc.setDrawColor('#14212b');
          doc.setLineWidth(0.3);
          doc.circle(x, y, 0.95, 'FD');
        }
        if (focus || (i % every === 0 && rides.length > 1)) {
          const mid = NS.model.pointAtKm(route, (d.startKm + d.endKm) / 2);
          if (mid) {
            const [x, y] = proj.px(mid[0], mid[1]);
            if (!focus) badge(ctx, x, y, d.number, r, ROUTE[i % 2]);
          }
        }
      });
      // Start and finish (stage maps: the stage's own ends).
      const a = focus ? NS.model.pointAtKm(route, focus.startKm) : route.coords[0];
      const b = focus ? NS.model.pointAtKm(route, focus.endKm) : route.coords[route.coords.length - 1];
      const [sx, sy] = proj.px(a[0], a[1]);
      const [fx, fy] = proj.px(b[0], b[1]);
      const mr = inset ? 1.2 : 1.9;
      doc.setFillColor('#ffffff');
      doc.setDrawColor('#14212b');
      doc.setLineWidth(inset ? 0.35 : 0.5);
      doc.circle(sx, sy, mr, 'FD');
      doc.setFillColor('#1a7f37');
      doc.circle(sx, sy, mr * 0.55, 'F');
      doc.setFillColor('#14212b');
      doc.setDrawColor('#ffffff');
      doc.rect(fx - mr * 0.85, fy - mr * 0.85, mr * 1.7, mr * 1.7, 'FD');
      if (!inset) {
        const name = (p) => (p && !p.isCoordinate ? p.name : '');
        const startName = focus ? name(focus.start) : name(model.startPlace);
        const endName = focus ? name(focus.end) : name(model.endPlace);
        const lab = (str, x, y) => {
          if (!str) return;
          // At most 45 % of the frame wide; placed to the side that has room, inside the map.
          L.setType(ctx, 'smallStrong');
          const text = L.ellipsis(ctx, str, box.w * 0.45);
          const w = L.measure(ctx, text) + 2.2;
          const right = x + 3 + w > box.x + box.w - 12;
          const ax = right ? Math.max(box.x + 1.5 + w, x - 3) : Math.max(box.x + 2, x + 3);
          const ay = Math.min(box.y + box.h - 14, Math.max(box.y + 2, y - 1.5));   // clear of the scale bar
          roundedLabel(ctx, text, ax, ay, 'smallStrong', { align: right ? 'right' : 'left', type: { color: 'ink' } });
        };
        lab(startName, sx, sy);
        if (Math.hypot(fx - sx, fy - sy) > 8) lab(endName, fx, fy);
      }
    });
    C.drawC(ctx, inset ? 'paper' : 'ruleStrong', inset ? 0.9 : 0.25);
    doc.rect(box.x, box.y, box.w, box.h, 'S');
    if (!inset) {
      const lat = model.route.coords[Math.floor(model.route.coords.length / 2)][1];
      scaleBar(ctx, box, proj, opts.stage ? (NS.model.pointAtKm(route, (opts.stage.startKm + opts.stage.endKm) / 2) || [0, lat])[1] : lat);
      northArrow(ctx, box.x + box.w - 6, box.y + 8, 3.2);
    }
    attribution(ctx, box, inset);
    return proj;
  }

  NS.maps = { TILE, ATTRIBUTION, ROUTE, mx, my, bboxOf, frame, tileCount, projectionFor, boxes, plan, topoMap, routeSlice };
})(typeof window !== 'undefined' ? window : globalThis);

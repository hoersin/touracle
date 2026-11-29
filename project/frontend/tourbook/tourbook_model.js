/* Touracle TourBook PDF — 1. data preparation.
 *
 * Pure functions only: buildModel(input, env) turns the TourBook input collected by
 * map.js (_tourBookCollectInput) into the document model the layout uses. Nothing in
 * here draws, measures text or touches app state, so it is deterministic and testable.
 *
 * Single source of truth: stage distances, ascent, dates, weather and notes are the
 * TourBook values (the same rows as the Excel / CSV export). Everything derived here
 * (descent, climbs, gradient and altitude distributions, water crossings) is computed
 * from the route's own elevation series and geometry and is labelled as derived.
 */
(function (root) {
  'use strict';
  const NS = (root.TouracleTourBook = root.TouracleTourBook || {});

  const num = (v) => (v === null || v === undefined || v === '' ? NaN : Number(v));
  const isNum = (v) => Number.isFinite(num(v));
  const sum = (a) => a.reduce((s, v) => s + v, 0);
  const mean = (a) => (a.length ? sum(a) / a.length : NaN);

  // ------------------------------------------------------------------ labels ---
  const COORD_LABEL = /^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$/;

  /** "Larvik, NO" / "Larvik (NO)" -> { name: "Larvik", country: "NO" }; raw coordinates
   *  ("60.370, 7.491", the app's label when no named place is within reach) -> coord. */
  function parsePlace(label) {
    const s = String(label || '').trim();
    const c = s.match(COORD_LABEL);
    if (c) return { name: '', country: '', lat: Number(c[1]), lon: Number(c[2]), isCoordinate: true, raw: s };
    let m = s.match(/^(.*?),\s*([A-Z]{2})$/);
    if (!m) m = s.match(/^(.*?)\s*\(([A-Z]{2})\)$/);
    if (m) return { name: m[1].trim(), country: m[2], isCoordinate: false, raw: s };
    return { name: s, country: '', isCoordinate: false, raw: s };
  }

  // ---------------------------------------------------------------- geometry ---
  function interpolateRoute(route, km) {
    const coords = route.coords, kms = route.km;
    let lo = 0, hi = kms.length - 1;
    if (km <= kms[0]) return coords[0];
    if (km >= kms[hi]) return coords[hi];
    while (lo < hi - 1) {
      const mid = (lo + hi) >> 1;
      if (kms[mid] <= km) lo = mid; else hi = mid;
    }
    const t = kms[hi] > kms[lo] ? (km - kms[lo]) / (kms[hi] - kms[lo]) : 0;
    return [coords[lo][0] + (coords[hi][0] - coords[lo][0]) * t, coords[lo][1] + (coords[hi][1] - coords[lo][1]) * t];
  }

  /** Route stretches over water — ferries or bridges — from the land mask sampled
   *  along the route ({ stepKm, land: [bool] }, see /api/land_mask). Gaps of land up
   *  to `bridgeKm` inside a crossing (piers, small islands) are merged; crossings
   *  shorter than `minKm` are ignored, and so are stretches without open water on both
   *  sides (mask.open): beaches and shore roads at the mask's 1 km resolution. */
  function detectWaterCrossings(route, mask, opts = {}) {
    const minKm = opts.minKm || 2;
    const bridgeKm = opts.mergeKm !== undefined ? opts.mergeKm : 1.5;
    if (!mask || !Array.isArray(mask.land) || !isNum(mask.stepKm) || mask.land.length < 2) return [];
    const step = num(mask.stepKm);
    const total = route && Array.isArray(route.km) && isNum(route.km[route.km.length - 1]) ? num(route.km[route.km.length - 1]) : (mask.land.length - 1) * step;
    const runs = [];
    let start = -1;
    mask.land.forEach((isLand, i) => {
      if (!isLand && start < 0) start = i;
      if (isLand && start >= 0) { runs.push([start, i - 1]); start = -1; }
    });
    if (start >= 0) runs.push([start, mask.land.length - 1]);
    const merged = [];
    for (const r of runs) {
      const prev = merged[merged.length - 1];
      if (prev && (r[0] - prev[1] - 1) * step <= bridgeKm) prev[1] = r[1]; else merged.push(r.slice());
    }
    const open = Array.isArray(mask.open) ? mask.open : null;
    return merged
      .filter(([a, b]) => !open || open.slice(a, b + 1).some(Boolean))
      .map(([a, b]) => {
        const fromKm = Math.max(0, (a - 0.5) * step), toKm = Math.min(total, (b + 0.5) * step);
        const out = { fromKm, toKm, lengthKm: toKm - fromKm };
        if (route && Array.isArray(route.coords) && Array.isArray(route.km)) {
          out.from = interpolateRoute(route, fromKm);
          out.to = interpolateRoute(route, toKm);
        }
        return out;
      })
      .filter((w) => w.lengthKm >= minKm);
  }

  function overlapKm(a0, a1, b0, b1) {
    return Math.max(0, Math.min(a1, b1) - Math.max(a0, b0));
  }

  // --------------------------------------------------------------- elevation ---
  /** Elevation on a regular distance grid (linear interpolation, gaps bridged). */
  function resample(distKm, elevM, stepKm) {
    const xs = [], ys = [];
    for (let i = 0; i < Math.min(distKm.length, elevM.length); i++) {
      if (isNum(distKm[i]) && isNum(elevM[i])) { xs.push(num(distKm[i])); ys.push(num(elevM[i])); }
    }
    if (xs.length < 2) return null;
    const out = { step: stepKm, start: xs[0], x: [], y: [] };
    let j = 0;
    for (let d = xs[0]; d <= xs[xs.length - 1] + 1e-9; d += stepKm) {
      while (j < xs.length - 2 && xs[j + 1] < d) j++;
      const t = xs[j + 1] > xs[j] ? Math.max(0, Math.min(1, (d - xs[j]) / (xs[j + 1] - xs[j]))) : 0;
      out.x.push(d);
      out.y.push(ys[j] + (ys[j + 1] - ys[j]) * t);
    }
    return out;
  }

  function smooth(ys, halfWindow) {
    if (halfWindow <= 0) return ys.slice();
    const out = new Array(ys.length);
    let acc = 0, n = 0, lo = 0, hi = -1;
    for (let i = 0; i < ys.length; i++) {
      const a = Math.max(0, i - halfWindow), b = Math.min(ys.length - 1, i + halfWindow);
      while (hi < b) { hi++; acc += ys[hi]; n++; }
      while (lo < a) { acc -= ys[lo]; lo++; n--; }
      out[i] = acc / n;
    }
    return out;
  }

  /** Sustained climbs on the smoothed profile: a climb runs from a low point to the
   *  highest point reached before the road drops by more than max(25 m, 10 % of the
   *  climb). Kept when it gains >= minGainM at >= minGradePct on average. */
  function detectClimbs(series, opts = {}) {
    const minGain = opts.minGainM || 120;
    const minGrade = opts.minGradePct || 3;
    if (!series || series.y.length < 3) return [];
    const ys = smooth(series.y, Math.round((opts.smoothKm || 0.4) / series.step));
    const xs = series.x;
    const climbs = [];
    let lowIdx = 0, highIdx = 0;
    const flush = () => {
      // The climb starts where the road leaves the valley floor, not at the start of
      // the flat stretch before it.
      const floor = ys[lowIdx] + Math.max(2, 0.01 * (ys[highIdx] - ys[lowIdx]));
      for (let k = lowIdx; k < highIdx; k++) if (ys[k] <= floor) lowIdx = k;
      const gain = ys[highIdx] - ys[lowIdx];
      const len = xs[highIdx] - xs[lowIdx];
      if (gain >= minGain && len > 0 && (gain / (len * 1000)) * 100 >= minGrade) {
        let maxKmGrade = 0;
        const w = Math.max(1, Math.round(1 / series.step));
        for (let i = lowIdx; i + w <= highIdx; i++) maxKmGrade = Math.max(maxKmGrade, ((ys[i + w] - ys[i]) / (w * series.step * 1000)) * 100);
        climbs.push({
          fromKm: xs[lowIdx], toKm: xs[highIdx], lengthKm: len, gainM: gain,
          avgGradePct: (gain / (len * 1000)) * 100, maxKmGradePct: maxKmGrade,
          topM: ys[highIdx], bottomM: ys[lowIdx],
        });
      }
    };
    for (let i = 1; i < ys.length; i++) {
      if (ys[i] > ys[highIdx]) { highIdx = i; continue; }
      if (highIdx === lowIdx) {                       // not climbing: follow the valley floor
        if (ys[i] < ys[lowIdx]) { lowIdx = i; highIdx = i; }
        continue;
      }
      const gain = ys[highIdx] - ys[lowIdx];
      if (ys[highIdx] - ys[i] > Math.max(25, gain * 0.1)) {
        flush();
        lowIdx = i; highIdx = i;
      }
    }
    if (highIdx !== lowIdx) flush();
    return climbs;
  }

  const GRADIENT_BINS = [
    { key: 'down6', min: -Infinity, max: -6 }, { key: 'down2', min: -6, max: -2 },
    { key: 'flat', min: -2, max: 2 }, { key: 'up2', min: 2, max: 4 }, { key: 'up4', min: 4, max: 6 },
    { key: 'up6', min: 6, max: 8 }, { key: 'up8', min: 8, max: 10 }, { key: 'up10', min: 10, max: Infinity },
  ];

  /** Riding distance per gradient class (200 m segments of the smoothed profile). */
  function gradientDistribution(series, water) {
    const bins = GRADIENT_BINS.map((b) => ({ ...b, km: 0 }));
    if (!series) return bins;
    const ys = smooth(series.y, Math.round(0.2 / series.step));
    const w = Math.max(1, Math.round(0.2 / series.step));
    for (let i = 0; i + w < ys.length; i += w) {
      const x0 = series.x[i], x1 = series.x[i + w];
      if (water.some((c) => overlapKm(x0, x1, c.fromKm, c.toKm) > 0)) continue;
      const g = ((ys[i + w] - ys[i]) / ((x1 - x0) * 1000)) * 100;
      const bin = bins.find((b) => g >= b.min && g < b.max) || bins[2];
      bin.km += x1 - x0;
    }
    return bins;
  }

  /** Riding distance per altitude band. */
  function altitudeDistribution(series, water, bandM) {
    if (!series) return [];
    const maxY = Math.max(...series.y);
    const top = Math.max(bandM, Math.ceil(maxY / bandM) * bandM);
    const bins = [];
    for (let lo = 0; lo < top; lo += bandM) bins.push({ from: lo, to: lo + bandM, km: 0 });
    for (let i = 0; i + 1 < series.y.length; i++) {
      const x0 = series.x[i], x1 = series.x[i + 1];
      if (water.some((c) => overlapKm(x0, x1, c.fromKm, c.toKm) > 0)) continue;
      const y = (series.y[i] + series.y[i + 1]) / 2;
      const idx = Math.max(0, Math.min(bins.length - 1, Math.floor(y / bandM)));
      bins[idx].km += x1 - x0;
    }
    return bins;
  }

  function slice(series, fromKm, toKm) {
    const out = { x: [], y: [] };
    if (!series) return out;
    for (let i = 0; i < series.x.length; i++) {
      const x = series.x[i];
      if (x < fromKm - 1e-9 || x > toKm + 1e-9) continue;
      out.x.push(x);
      out.y.push(series.y[i]);
    }
    return out;
  }

  function descent(ys) {
    let d = 0;
    for (let i = 1; i < ys.length; i++) if (ys[i] < ys[i - 1]) d += ys[i - 1] - ys[i];
    return d;
  }

  // ------------------------------------------------------------------- model ---
  function buildModel(input, env = {}) {
    if (!input || !Array.isArray(input.days) || !input.days.length) throw new Error('TourBook input has no days');
    const days = input.days.map((d, i) => {
      const ride = d.type !== 'rest';
      return {
        index: i,
        key: String(d.key || `day-${i}`),
        number: isNum(d.number) ? num(d.number) : i + 1,
        ride,
        dateIso: String(d.dateIso || ''),
        start: parsePlace(d.start),
        end: parsePlace(d.end),
        startLabel: String(d.start || ''),
        endLabel: String(d.end || ''),
        startKm: num(d.startKm) || 0,
        endKm: num(d.endKm) || 0,
        startLatLon: Array.isArray(d.startLatLon) ? d.startLatLon : null,
        endLatLon: Array.isArray(d.endLatLon) ? d.endLatLon : null,
        distanceKm: ride && isNum(d.distanceKm) ? num(d.distanceKm) : 0,
        gainM: ride && isNum(d.gainM) ? num(d.gainM) : 0,
        cumulativeKm: isNum(d.cumulativeKm) ? num(d.cumulativeKm) : NaN,
        cumulativeGainM: isNum(d.cumulativeGainM) ? num(d.cumulativeGainM) : NaN,
        tempC: isNum(d.tempC) ? num(d.tempC) : NaN,
        tempLowC: isNum(d.tempLowC) ? num(d.tempLowC) : NaN,
        tempHighC: isNum(d.tempHighC) ? num(d.tempHighC) : NaN,
        rainMm: isNum(d.rainMm) ? num(d.rainMm) : NaN,
        icon: String(d.icon || ''),
        goodWeather: typeof d.lucky === 'boolean' ? d.lucky : null,
        windMs: isNum(d.windMs) ? num(d.windMs) : NaN,
        windEffect: isNum(d.windEffect) ? num(d.windEffect) : NaN,
        notes: String(d.notes || '').trim(),
        overnight: Array.isArray(d.overnight) ? d.overnight.filter((o) => o && String(o.name || '').trim()) : [],
      };
    });
    const rides = days.filter((d) => d.ride);

    // Elevation (the TourBook's own series) and route geometry.
    const elev = input.elevation && Array.isArray(input.elevation.distKm) ? input.elevation : null;
    const series = elev ? resample(elev.distKm, elev.elevM, 0.1) : null;
    const route = input.route && Array.isArray(input.route.coords) && input.route.coords.length >= 2 ? input.route : null;
    const water = env.skipWater ? [] : detectWaterCrossings(route, input.landMask, { minKm: 2 });

    // Per-stage derived values.
    const elevMin = series ? Math.min(...series.y) : NaN;
    const elevMax = series ? Math.max(...series.y) : NaN;
    for (const d of rides) {
      const s = slice(series, d.startKm, d.endKm);
      d.profile = s;
      d.maxElevM = s.y.length ? Math.max(...s.y) : NaN;
      d.minElevM = s.y.length ? Math.min(...s.y) : NaN;
      d.descentM = s.y.length ? descent(s.y) : NaN;
      d.waterKm = sum(water.map((w) => overlapKm(d.startKm, d.endKm, w.fromKm, w.toKm)));
      d.waterCrossings = water.filter((w) => overlapKm(d.startKm, d.endKm, w.fromKm, w.toKm) > 0.5);
      d.ridingKm = Math.max(0, d.distanceKm - d.waterKm);
      d.climbDensity = d.ridingKm > 0 ? d.gainM / d.ridingKm : NaN;
    }
    const climbs = detectClimbs(series).map((c) => ({
      ...c,
      stage: (rides.find((d) => c.fromKm >= d.startKm - 1e-6 && c.fromKm < d.endKm) || rides[rides.length - 1] || {}).number,
    }));
    for (const d of rides) {
      const own = climbs.filter((c) => c.stage === d.number);
      d.longestClimb = own.sort((a, b) => b.gainM - a.gainM)[0] || null;
    }

    // Highest point.
    let highest = null;
    if (series) {
      let bi = 0;
      for (let i = 1; i < series.y.length; i++) if (series.y[i] > series.y[bi]) bi = i;
      const km = series.x[bi];
      const stage = rides.find((d) => km >= d.startKm - 1e-6 && km <= d.endKm + 1e-6);
      highest = { km, elevM: series.y[bi], stage: stage ? stage.number : null };
    }

    // Totals: TourBook values; checks compare them with the route itself.
    const totalKm = sum(rides.map((d) => d.distanceKm));
    const totalGain = sum(rides.map((d) => d.gainM));
    const waterKm = sum(water.map((w) => w.lengthKm));
    const ridingKm = Math.max(0, totalKm - waterKm);
    const checks = [];
    if (isNum(input.routeLengthKm)) {
      const diff = Math.abs(totalKm - num(input.routeLengthKm));
      checks.push({ key: 'distance_matches_route', ok: diff <= Math.max(0.2, num(input.routeLengthKm) * 0.001), detail: diff });
    }
    if (isNum(input.routeAscentM) && num(input.routeAscentM) > 0 && rides.length) {
      // Stage values are rounded to whole metres: allow 1 m per stage.
      const diff = Math.abs(totalGain - num(input.routeAscentM));
      checks.push({ key: 'gain_matches_route', ok: diff <= Math.max(rides.length, num(input.routeAscentM) * 0.002), detail: diff });
    }
    let cum = 0, cumG = 0, cumOk = true;
    for (const d of days) {
      cum += d.distanceKm;
      cumG += d.gainM;
      if (isNum(d.cumulativeKm) && Math.abs(d.cumulativeKm - cum) > 0.15) cumOk = false;
      if (isNum(d.cumulativeGainM) && Math.abs(d.cumulativeGainM - cumG) > 1.5) cumOk = false;
    }
    checks.push({ key: 'cumulative_consistent', ok: cumOk });
    let contiguous = true;
    for (let i = 1; i < rides.length; i++) if (Math.abs(rides[i].startKm - rides[i - 1].endKm) > 0.05) contiguous = false;
    checks.push({ key: 'stages_contiguous', ok: contiguous });
    const lengths = rides.map((d) => d.distanceKm);
    const equalSplit = rides.length > 2 && Math.max(...lengths) - Math.min(...lengths) < 0.15;

    // Climate.
    const wx = days.filter((d) => isNum(d.tempC) || isNum(d.rainMm));
    const rideWx = rides.filter((d) => isNum(d.tempC) || isNum(d.rainMm));
    const pick = (list, key, dir) => list.filter((d) => isNum(d[key])).sort((a, b) => dir * (a[key] - b[key]))[0] || null;
    const lows = days.map((d) => d.tempLowC).filter(isNum);
    const highs = days.map((d) => d.tempHighC).filter(isNum);
    const goodKnown = rides.filter((d) => d.goodWeather !== null);
    let bestRun = null;
    for (let i = 0; i < rides.length; i++) {
      if (rides[i].goodWeather !== true) continue;
      let j = i;
      while (j + 1 < rides.length && rides[j + 1].goodWeather === true) j++;
      if (!bestRun || j - i > bestRun.to - bestRun.from) bestRun = { from: i, to: j };
      i = j;
    }
    const climate = {
      available: wx.length > 0,
      mode: input.weather && input.weather.mode || 'historical-median',
      modeLabel: input.weather && input.weather.label || '',
      year: input.weather && input.weather.year,
      years: input.weather && Array.isArray(input.weather.years) ? input.weather.years : [],
      meanTempC: mean(rideWx.map((d) => d.tempC).filter(isNum)),
      minDay: pick(rideWx, 'tempC', 1),
      maxDay: pick(rideWx, 'tempC', -1),
      typicalLowC: lows.length ? Math.min(...lows) : NaN,
      typicalHighC: highs.length ? Math.max(...highs) : NaN,
      hasRange: lows.length > 0 && highs.length > 0,
      totalRainMm: sum(rideWx.map((d) => d.rainMm).filter(isNum)),
      meanRainMm: mean(rideWx.map((d) => d.rainMm).filter(isNum)),
      rainDays: rideWx.filter((d) => isNum(d.rainMm) && d.rainMm >= 1).length,
      wettest: pick(rideWx, 'rainMm', -1),
      driest: pick(rideWx, 'rainMm', 1),
      goodDays: goodKnown.filter((d) => d.goodWeather).length,
      goodKnown: goodKnown.length,
      bestRun: bestRun ? { from: rides[bestRun.from], to: rides[bestRun.to], days: bestRun.to - bestRun.from + 1 } : null,
      meanWindMs: mean(rideWx.map((d) => d.windMs).filter(isNum)),
      headwindDays: rides.filter((d) => isNum(d.windEffect) && d.windEffect < -0.33).length,
      tailwindDays: rides.filter((d) => isNum(d.windEffect) && d.windEffect > 0.33).length,
      hasWind: rides.some((d) => isNum(d.windMs)),
    };

    // Countries in route order.
    const countries = (Array.isArray(input.countries) ? input.countries : [])
      .map((c) => {
        const s = Array.isArray(c.samples) ? c.samples : [];
        const kms = s.map((p) => num(p[2])).filter(isNum);
        return {
          code: String(c.code || '').toUpperCase(),
          firstKm: kms.length ? Math.min(...kms) : Infinity,
          samples: s.length,
          centroid: s.length ? [mean(s.map((p) => num(p[0]))), mean(s.map((p) => num(p[1])))] : null,
        };
      })
      .filter((c) => /^[A-Z]{2}$/.test(c.code))
      .sort((a, b) => a.firstKm - b.firstKm || b.samples - a.samples);

    // Highlights: facts already in the TourBook, in priority order.
    const highlights = [];
    if (highest && isNum(highest.elevM)) highlights.push({ kind: 'highest', value: highest.elevM, km: highest.km, stage: highest.stage });
    const toughest = rides.filter((d) => d.gainM > 0).sort((a, b) => b.gainM - a.gainM)[0];
    if (toughest) highlights.push({ kind: 'toughest', stage: toughest });
    const longestClimb = climbs.slice().sort((a, b) => b.gainM - a.gainM)[0];
    if (longestClimb) highlights.push({ kind: 'climb', climb: longestClimb });
    if (climate.bestRun && climate.bestRun.days >= 2) highlights.push({ kind: 'weather', run: climate.bestRun });
    const bigWater = water.slice().sort((a, b) => b.lengthKm - a.lengthKm)[0];
    if (bigWater && bigWater.lengthKm >= 5) {
      const stage = rides.find((d) => overlapKm(d.startKm, d.endKm, bigWater.fromKm, bigWater.toKm) > 0);
      highlights.push({ kind: 'water', crossing: bigWater, stage: stage ? stage.number : null });
    }
    const booked = days.reduce((n, d) => n + d.overnight.length, 0);
    if (booked) highlights.push({ kind: 'overnight', count: booked });

    return {
      title: String(input.title || ''),
      startPlace: rides.length ? rides[0].start : (days[0] ? days[0].start : parsePlace('')),
      endPlace: rides.length ? rides[rides.length - 1].end : (days[days.length - 1] ? days[days.length - 1].end : parsePlace('')),
      dateFrom: String(input.dateFrom || (days[0] && days[0].dateIso) || ''),
      dateTo: String(input.dateTo || (days[days.length - 1] && days[days.length - 1].dateIso) || ''),
      days,
      rides,
      rideDays: rides.length,
      restDays: days.length - rides.length,
      totals: {
        distanceKm: totalKm,
        gainM: totalGain,
        descentM: series ? descent(series.y) : NaN,
        waterKm,
        ridingKm,
        avgStageKm: rides.length ? totalKm / rides.length : NaN,
        avgGainM: rides.length ? totalGain / rides.length : NaN,
        climbDensity: ridingKm > 0 ? totalGain / ridingKm : NaN,
        longestStage: rides.slice().sort((a, b) => b.distanceKm - a.distanceKm)[0] || null,
      },
      elevation: series ? { series, min: elevMin, max: elevMax, source: elev.source || '', points: elev.points || null } : null,
      route,
      land: input.land && Array.isArray(input.land.rings) ? input.land : null,
      water,
      climbs,
      highest,
      gradients: gradientDistribution(series, water),
      altitudes: altitudeDistribution(series, water, elevMax > 1500 ? 250 : (elevMax > 600 ? 100 : 50)),
      climate,
      countries,
      highlights,
      checks,
      equalSplit,
      exportedAt: String(input.exportedAt || ''),
      sourceFile: String(input.sourceFile || ''),
    };
  }

  NS.model = {
    pointAtKm: interpolateRoute,
    buildModel, parsePlace, detectWaterCrossings, detectClimbs, resample, smooth,
    gradientDistribution, altitudeDistribution, GRADIENT_BINS,
  };
})(typeof window !== 'undefined' ? window : globalThis);

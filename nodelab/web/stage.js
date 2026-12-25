// Draws one energy node. Every vehicle, count, level and flow comes from the simulated day.
// Routes, which spot a vehicle takes and the speed of the dots are only drawing.
const NS = 'http://www.w3.org/2000/svg';
export const COL = {sun: '#ffc21a', bat: '#8b5cf6', grid: '#1f6bff', queue: '#ff7a1a'};
const PAINT = ['#e9edf2', '#aab4c0', '#20262e', '#cdd5de', '#5d6b7c'];
const kW = v => Math.round(v).toLocaleString('sv-SE') + ' kW';
const el = (p, n, a = {}) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); p.append(e); return e; };

// Largest spots that fit: n spots in a box, `ar` height per width, `ai` drive lane per spot height.
function pack(n, w, h, ar, ai, max) {
  for (let b = max; b > 3; b -= .5) {
    const p = Math.floor(w / b), rows = Math.ceil(n / p);
    if (p && rows * (b * ar * (1 + ai) + 14) <= h) return {b, h: b * ar, lane: b * ar * ai, rows, per: Math.ceil(n / rows)};
  }
  return {b: 3, h: 3 * ar, lane: 3 * ar * ai, rows: 1, per: n};
}
// A line with corners, measured once so that dots can be placed along it.
function line(pts) {
  const at = [0];
  for (let i = 1; i < pts.length; i++) at.push(at[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
  return {len: at.at(-1), d: 'M' + pts.map(p => p.join(' ')).join('L'), pos(s) {
    let i = 1;
    while (i < at.length - 1 && at[i] < s) i++;
    const f = (s - at[i - 1]) / (at[i] - at[i - 1] || 1), a = pts[i - 1], b = pts[i];
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
  }};
}

export class Stage {
  constructor(svg) { this.svg = svg; this.cars = new Map(); this.phase = 0; }

  // The node as configured, without any results.
  configure(c, width, height) {
    const S = this.svg, H = 720, W = this.W = Math.max(900, Math.min(3600, H * width / height)), k = Math.min(width / W, height / H);
    this.c = c; this.fs = Math.min(46, 13.5 / k); this.cars.clear(); this.flows = []; this.day = null;
    S.setAttribute('viewBox', `0 0 ${W} ${H}`); S.replaceChildren();
    el(S, 'rect', {width: W, height: H, fill: '#cbd8c4'});
    const trees = (x0, x1, y0, y1, seed) => {
      for (let i = 0, x = x0 + 18; x < x1 - 12; i++, x += 46 + (i * 37 + seed) % 40) {
        const y = y0 + ((i * 61 + seed * 13) % 100) / 100 * (y1 - y0), r = 15 + (i * 29 + seed) % 13;
        el(S, 'circle', {cx: x + 4, cy: y + 6, r, fill: '#000', opacity: .12}); el(S, 'circle', {cx: x, cy: y, r, fill: '#8aa383'}); el(S, 'circle', {cx: x - r * .25, cy: y - r * .3, r: r * .55, fill: '#a3ba9b'});
      }
    };
    // roads and yard
    el(S, 'rect', {y: 672, width: W, height: 48, fill: '#39414c'}); el(S, 'path', {d: `M0 696H${W}`, stroke: '#fff', 'stroke-width': 2.5, 'stroke-dasharray': '26 20', opacity: .7});
    el(S, 'path', {d: `M46 250H${W - 46}Q${W - 20} 250 ${W - 20} 276V556H${W}V596H${W - 20}V664H20V276Q20 250 46 250Z`, fill: '#4b5461'});
    el(S, 'path', {d: `M${W - 84} 660H${W - 30}L${W - 6} 674H${W - 60}Z`, fill: '#4b5461'});
    el(S, 'path', {d: `M96 600H${W - 100}`, stroke: '#fff', 'stroke-width': 2, opacity: .35}); el(S, 'path', {d: `M96 632H${W - 100}`, stroke: '#fff', 'stroke-width': 1.5, 'stroke-dasharray': '12 12', opacity: .3});
    // spots: the split between cars and trucks that gives the largest spots
    const x0 = 78, w = W - 156, top = 268, h = 292, nc = c.car_spots, nt = c.truck_spots;
    let best = null;
    for (let f = nc ? nt ? .25 : 1 : 0; f <= (nt ? nc ? .85 : 0 : 1); f += .025) {
      const a = nc && pack(nc, f * w - 20, h, 2.05, .62, 64), b = nt && pack(nt, (1 - f) * w - 20, h, 2.75, .34, 74), s = Math.min(a ? a.b / 64 : 1, b ? b.b / 74 : 1);
      if (!best || s > best.s + 1e-9) best = {s, f, a, b};
    }
    const gap = this.gapX = nc && nt ? x0 + best.f * w : nc ? W - 72 : 72;
    this.bays = [[], []]; const feeds = [];
    const zone = (g, n, k, xa, xb) => {
      if (!g || !n) return;
      const pitch = g.h + g.lane + 14, y0 = top + 8 + Math.max(0, (h - g.rows * pitch) / 2), xm = (xa + xb) / 2;
      for (let r = 0, i = 0; r < g.rows; r++) {
        const m = Math.min(g.per, n - i), xs = xm - g.per * g.b / 2, y = y0 + r * pitch, ln = y + g.h + g.lane / 2 + 2;
        let d = `M${xs} ${y}`;
        for (let j = 0; j <= m; j++) d += `M${xs + j * g.b} ${y}V${y + g.h}`;
        el(S, 'path', {d: d + `M${xs} ${y}H${xs + m * g.b}`, stroke: '#fff', 'stroke-width': 2, opacity: .85, fill: 'none'});
        const from = i;
        for (let j = 0; j < m; j++, i++) this.bays[k].push({x: xs + (j + .5) * g.b, y: y + g.h / 2 + g.h * .04, ln, side: k ? gap + 4 : 52, out: k ? W - 50 : gap - 4, g});
        feeds.push({k, from, to: i, y: y - 6, x1: gap, x2: k ? xs + (m - .5) * g.b : xs + .5 * g.b});
      }
    };
    zone(best.a, nc, 0, x0, x0 + best.f * w - 14); zone(best.b, nt, 1, x0 + best.f * w + 14, x0 + w);
    // energy: solar park, battery containers and grid connection share one bus, as in the model
    this.src = {}; const bus = 236, fs = this.fs, badgeH = fs * 1.75, ty = 10 + badgeH + 10, by = 208;
    const sun = c.solar_area_m2 > 0, bat = c.battery_kwh > 0, sx = [24, W * .43], bx = [W * .46, W * .7], gx = W * .86;
    if (sun) {
      const unit = Math.max(1000, Math.ceil(c.solar_area_m2 / 60 / 1000) * 1000), n = Math.ceil(c.solar_area_m2 / unit), g = pack(n, sx[1] - sx[0], by - ty, .62, .12, 62), xs = (sx[0] + sx[1] - g.per * g.b) / 2;
      this.glow = [];
      for (let i = 0; i < n; i++) {
        const x = xs + (i % g.per) * g.b, y = ty + 2 + Math.floor(i / g.per) * (g.h * 1.12 + 14), pw = g.b - 4;
        el(S, 'path', {d: `M${x + 6} ${y}H${x + pw + 4}L${x + pw - 2} ${y + g.h}H${x}Z`, fill: '#1d3557'});
        el(S, 'path', {d: `M${x + 6} ${y}H${x + pw + 4}L${x + pw + 1} ${y + g.h * .5}H${x + 3}Z`, fill: '#2f5486'});
        el(S, 'path', {d: `M${x + 3 + pw * .33} ${y}L${x + pw * .3} ${y + g.h}M${x + 4 + pw * .67} ${y}L${x + pw * .64} ${y + g.h}M${x + 3} ${y + g.h / 2}H${x + pw + 1}`, stroke: '#bfd2ec', 'stroke-width': 1.2, opacity: .8});
        this.glow.push(el(S, 'path', {d: `M${x + 6} ${y}H${x + pw + 4}L${x + pw - 2} ${y + g.h}H${x}Z`, fill: COL.sun, opacity: 0}));
      }
      this.src.sun = this.badge((sx[0] + sx[1]) / 2, COL.sun, 'M-5 0a5 5 0 1 0 10 0a5 5 0 1 0 -10 0M0 -9V-7M0 9V7M-9 0H-7M9 0H7M-6.4 -6.4L-5 -5M6.4 6.4L5 5M-6.4 6.4L-5 5M6.4 -6.4L5 -5', `${Math.round(c.solar_area_m2).toLocaleString('sv-SE')} m²`);
    } else trees(20, sx[1], 60, 190, 3);
    if (sun && W > 1500 && W < 2300 && c.solar_area_m2 <= 30000) trees(sx[1] - 6, sx[1] + 46, 70, 180, 11);
    trees(W * .7, W * .8, 70, 190, 21); trees(W * .92, W + 10, 120, 210, 5);
    this.level = [];
    if (bat) {
      const n = Math.max(1, Math.min(12, Math.ceil(c.battery_kwh / 2500))), g = pack(n, bx[1] - bx[0], by - ty, .5, .1, 116), xs = (bx[0] + bx[1] - g.per * g.b) / 2;
      for (let i = 0; i < n; i++) {
        const x = xs + (i % g.per) * g.b, y = ty + 2 + Math.floor(i / g.per) * (g.h * 1.1 + 14), cw = g.b - 8;
        el(S, 'rect', {x: x + 4, y: y + 5, width: cw, height: g.h, rx: 3, fill: '#000', opacity: .14}); el(S, 'rect', {x, y, width: cw, height: g.h, rx: 3, fill: '#f4f6f9', stroke: '#7d8896', 'stroke-width': 2});
        let d = ''; for (let q = 1; q < 8; q++) d += `M${x + cw * q / 8} ${y + 4}V${y + g.h * .42}`;
        el(S, 'path', {d, stroke: '#c4ccd6', 'stroke-width': 1.6});
        el(S, 'rect', {x: x + 6, y: y + g.h * .52, width: cw - 12, height: g.h * .34, rx: 2, fill: '#2a323d'});
        this.level.push({r: el(S, 'rect', {x: x + 8, y: y + g.h * .52 + 2, width: 0, height: g.h * .34 - 4, rx: 1, fill: COL.bat}), w: cw - 16});
      }
      this.src.bat = this.badge((bx[0] + bx[1]) / 2, COL.bat, 'M-8 -5H6V5H-8ZM6 -2H9V2H6', `${Math.round(c.battery_kwh).toLocaleString('sv-SE')} kWh`);
    } else trees(bx[0], bx[1] + 20, 60, 190, 8);
    el(S, 'path', {d: `M${gx - 26} ${by}L${gx - 8} ${ty + 4}H${gx + 8}L${gx + 26} ${by}M${gx - 20} ${by - 26}H${gx + 20}M${gx - 20} ${by - 26}L${gx + 13} ${ty + 34}M${gx + 20} ${by - 26}L${gx - 13} ${ty + 34}M${gx - 44} ${ty + 20}H${gx + 44}M${gx - 34} ${ty + 34}H${gx + 34}`, stroke: '#3a4450', 'stroke-width': 4, fill: 'none', 'stroke-linejoin': 'round', 'stroke-linecap': 'round'});
    el(S, 'path', {d: `M${gx - 44} ${ty + 20}Q${gx + 40} ${ty + 46} ${W} ${ty + 16}M${gx + 44} ${ty + 20}Q${(gx + W) / 2} ${ty + 34} ${W} ${ty + 8}`, stroke: '#3a4450', 'stroke-width': 1.6, fill: 'none', opacity: .7});
    this.src.grid = this.badge(gx, COL.grid, 'M-5 9L-1.5 -8H1.5L5 9M-7 -4H7M-3.5 3H3.5', c.import_limit_kw > 0 ? `högst ${kW(c.import_limit_kw)}` : 'inget nät');
    // flow lines
    const G = this.fl = el(S, 'g'), add = (id, pts, want) => { const l = line(pts), g = el(G, 'g'); el(g, 'path', {d: l.d, stroke: '#1b222b', 'stroke-width': 7, opacity: .35, fill: 'none', 'stroke-linejoin': 'round'}); const p = el(g, 'path', {d: l.d, 'stroke-width': 4, fill: 'none', 'stroke-linejoin': 'round', stroke: '#8a94a1'}); this.flows.push({id, l, g, p, dots: [], ...want}); };
    const hub = [gap, bus];
    if (sun) add('sun', [[(sx[0] + sx[1]) / 2, by + 4], [(sx[0] + sx[1]) / 2, bus - 8], [gap, bus - 8], hub]);
    if (bat) add('bat', [[(bx[0] + bx[1]) / 2, by + 4], [(bx[0] + bx[1]) / 2, bus], hub]);
    add('grid', [[gx, by + 4], [gx, bus + 8], [gap, bus + 8], hub]);
    for (const f of feeds) add('load', [hub, [gap, f.y], [f.x2, f.y]], f);
    el(S, 'circle', {cx: gap, cy: bus, r: 11, fill: '#fff', stroke: '#161d26', 'stroke-width': 4});
    for (const k of [0, 1]) for (const b of this.bays[k]) b.led = el(S, 'rect', {x: b.x - b.g.b * .16, y: b.y - b.g.h * .54 - 4, width: b.g.b * .32, height: Math.max(4, b.g.b * .2), rx: 2, fill: '#7d8896', stroke: '#161d26', 'stroke-width': 1});
    this.vg = el(S, 'g');
    this.size = [Math.min(1.6, best.a ? best.a.b / 34 : 1), Math.min(1.1, best.b ? best.b.b / 44 : 1)];
    el(S, 'text', {x: 66, y: 632 + this.fs * .35, 'text-anchor': 'middle', fill: '#fff', 'font-size': this.fs, 'font-weight': 700, opacity: .85}).textContent = 'KÖ';
    this.more = [0, 1].map(k => { const t = el(S, 'text', {x: W - 92, y: this.laneY(k) + this.fs * .35, 'text-anchor': 'end', fill: '#fff', 'font-size': this.fs, 'font-weight': 700}); return t; });
  }
  laneSize(k) { return Math.min(this.size[k], k ? 1.1 : 1.3); }
  laneY(k) { return k ? 648 : 616; }
  badge(x, color, icon, text) {
    const g = el(this.svg, 'g'), fs = this.fs, h = fs * 1.75, box = el(g, 'rect', {y: 10, height: h, rx: 6, fill: '#161d26'}), i = el(g, 'path', {d: icon, fill: 'none', stroke: color, 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round'}), t = el(g, 'text', {y: 10 + h * .69, fill: '#fff', 'font-size': fs, 'font-weight': 700});
    const set = s => {
      if (t.textContent === s) return;
      t.textContent = s;
      const w = Math.max(s.length * fs * .6, 10) + fs * 2.5, l = Math.max(6, Math.min(this.W - w - 6, x - w / 2));
      box.setAttribute('x', l); box.setAttribute('width', w); i.setAttribute('transform', `translate(${l + fs * 1.05} ${10 + h / 2}) scale(${fs / 17})`); t.setAttribute('x', l + fs * 1.95);
    };
    set(text); return set;
  }

  load(day) {
    this.day = day; for (const p of this.cars.values()) p.g.remove(); this.cars.clear();
    this.v = day.vehicles.map(([k, a, b, e], i) => ({k, a, b: b ?? 1e9, e: e ?? 1e9, i, bay: -1}));
    // The model counts occupied spots and does not number them. Here the first free one is used.
    for (const k of [0, 1]) {
      const free = this.bays[k].map(() => -1e9);
      for (const v of this.v.filter(v => v.k === k).sort((x, y) => x.b - y.b || x.a - y.a || x.i - y.i)) { const j = free.findIndex(f => f <= v.b); if (j >= 0) { v.bay = j; free[j] = v.e; } }
    }
  }
  body(v) {
    const g = el(this.vg, 'g'), f = this.size[v.k];
    if (v.k) { el(g, 'rect', {x: -13 * f, y: -27 * f, width: 26 * f, height: 72 * f, rx: 2.5 * f, fill: '#f6f8fa', stroke: '#8a94a1', 'stroke-width': 1.2}); v.p = el(g, 'rect', {x: -12.5 * f, y: -44 * f, width: 25 * f, height: 15 * f, rx: 3.5 * f, stroke: '#6b7784', 'stroke-width': 1}); el(g, 'rect', {x: -10 * f, y: -41 * f, width: 20 * f, height: 4.5 * f, rx: 1.5, fill: '#1b222b'}); }
    else { v.p = el(g, 'rect', {x: -10 * f, y: -21 * f, width: 20 * f, height: 42 * f, rx: 6.5 * f, stroke: '#161d26', 'stroke-width': .8}); el(g, 'path', {d: `M${-7.5 * f} ${-8 * f}Q0 ${-13 * f} ${7.5 * f} ${-8 * f}L${6 * f} ${-2 * f}H${-6 * f}ZM${-6 * f} ${9 * f}H${6 * f}L${7 * f} ${14 * f}H${-7 * f}Z`, fill: '#53616f'}); }
    // Shape as well as colour: a bolt while charging, two bars while waiting.
    const y0 = v.k ? 8 * f : 3 * f, z = f * (v.k ? 1.5 : 1.15);
    v.bolt = el(g, 'path', {d: 'M2 -7L-5 1.5H-.5L-2 7L5 -1.5H.5Z', transform: `translate(0 ${y0}) scale(${z})`, fill: COL.sun, stroke: '#161d26', 'stroke-width': 1.4, 'paint-order': 'stroke'});
    v.bars = el(g, 'path', {d: 'M-5 -3H5M-5 3H5', transform: `translate(0 ${y0}) scale(${z})`, stroke: '#161d26', 'stroke-width': 3, 'stroke-linecap': 'round'});
    return g;
  }
  // Minute m of the day. dt seconds since the last picture, `jump` puts everything in place at once.
  draw(m, dt = 0, speed = 5, jump = true) {
    const d = this.day, W = this.W;
    if (!d) return;
    const want = new Map(), q = [[], []], used = [new Set(), new Set()];
    for (const v of this.v) {
      if (v.a > m || v.e <= m) continue;
      if (m < v.b) q[v.k].push(v); else if (v.bay >= 0) { used[v.k].add(v.bay); want.set(v, 'bay'); }
    }
    q.forEach((l, k) => {
      l.sort((x, y) => x.a - y.a || x.i - y.i);
      const L = (k ? 96 : 48) * this.laneSize(k), fits = Math.floor((W - 230) / L), room = Math.max(1, l.length > fits ? Math.floor((W - 230 - this.fs * 2.4) / L) : fits);
      l.slice(0, room).forEach((v, i) => { v.slot = 112 + L * (i + .5); want.set(v, 'q'); });
      this.more[k].textContent = l.length > room ? '+' + (l.length - room) : '';
    });
    for (const k of [0, 1]) this.bays[k].forEach((b, i) => { const on = used[k].has(i); if (b.on !== on) { b.on = on; b.led.setAttribute('fill', on ? '#fff' : '#7d8896'); } });
    const V = Math.max(260, Math.min(2600, 130 * speed)) * dt;
    for (const [v, s] of want) {
      let p = this.cars.get(v);
      const y = this.laneY(v.k), b = this.bays[v.k][v.bay];
      const end = s === 'q' ? [v.slot, y] : [b.x, b.y];
      if (!p) { p = {g: this.body(v), x: W + 60, y: 684, r: 270, way: [[W - 62, 684], [W - 100, y]]}; this.cars.set(v, p); }
      if (jump) Object.assign(p, {x: end[0], y: end[1], r: s === 'q' ? 270 : 0, way: [], s});
      else if (p.s !== s) { p.s = s; p.way = p.way.filter(w => w[1] >= 640 || w[0] > W - 110); if (s === 'bay') p.way.push([50, y], [50, 578], [b.side, 578], [b.side, b.ln], [b.x, b.ln], end); }
      if (s === 'q' && !jump) { p.way = p.way.filter(w => w[0] > W - 110); p.way.push(end); }
      v.bolt.setAttribute('visibility', s === 'bay' && !p.way.length ? 'visible' : 'hidden'); v.bars.setAttribute('visibility', s === 'q' ? 'visible' : 'hidden');
      v.p.setAttribute('fill', s === 'q' ? COL.queue : PAINT[(v.i * 7 + v.k) % 5]);
    }
    for (const [v, p] of this.cars) {
      if (!want.has(v)) {
        if (jump || v.e > m || p.x > W + 50) { p.g.remove(); this.cars.delete(v); continue; }
        if (p.s !== 'out') { p.s = 'out'; v.bolt.setAttribute('visibility', 'hidden'); const b = this.bays[v.k][v.bay]; p.way = [[b.x, b.ln, 1], [b.out, b.ln], [b.out, 578], [W + 60, 578]]; }
      }
      let left = V;
      while (left > 0 && p.way.length) {
        const [x, y, back] = p.way[0], dx = x - p.x, dy = y - p.y, n = Math.hypot(dx, dy);
        if (n > 1 && !back) { const a = Math.atan2(dy, dx) * 180 / Math.PI + 90; p.r += ((a - p.r + 540) % 360 - 180) * Math.min(1, dt * 10 * Math.max(1, speed / 8)); }
        if (n <= left) { p.x = x; p.y = y; left -= n; p.way.shift(); } else { p.x += dx / n * left; p.y += dy / n * left; left = 0; }
      }
      if (!p.way.length && want.has(v)) { const a = p.s === 'q' ? 270 : 0; p.r += ((a - p.r + 540) % 360 - 180) * Math.min(1, dt * 8 * Math.max(1, speed / 8)); }
    }
    // Vehicles driving along a waiting lane or out of the yard keep their distance.
    if (!jump) for (const k of [0, 1]) {
      const L = (k ? 94 : 46) * this.laneSize(k), y = this.laneY(k);
      let ahead = -1e9;
      for (const [, p] of [...this.cars].filter(([v, p]) => v.k === k && Math.abs(p.y - y) < 2 && p.x < W - 90).sort((a, b) => a[1].x - b[1].x)) { if (p.x < ahead + L) p.x = Math.min(ahead + L, W - 91); ahead = p.x; }
    }
    if (!jump) {
      let ahead = 1e9;
      for (const [v, p] of [...this.cars].filter(([, p]) => p.s === 'out' && Math.abs(p.y - 578) < 2).sort((a, b) => b[1].x - a[1].x)) { const L = v.k ? 96 * this.size[1] : 50 * this.size[0]; if (p.x > ahead - L) p.x = Math.max(ahead - L, this.bays[v.k][v.bay].out); ahead = p.x; }
    }
    for (const [v, p] of this.cars) { const z = p.y > 600 ? this.laneSize(v.k) / this.size[v.k] : 1; p.z = jump || !p.z ? z : p.z + (z - p.z) * Math.min(1, dt * 8); p.g.setAttribute('transform', `translate(${p.x.toFixed(1)} ${p.y.toFixed(1)}) rotate(${p.r.toFixed(0)}) scale(${p.z.toFixed(2)})`); }
    this.energy(m, dt, speed);
  }
  energy(m, dt, speed) {
    const d = this.day, c = this.c, sun = d.sun_load[m] + d.sun_batt[m] + d.sun_grid[m], buy = d.grid_load[m] + d.grid_batt[m];
    this.src.sun?.(kW(d.solar[m])); if (this.glow) { const o = (Math.min(1, d.solar[m] / Math.max(1, c.solar_area_m2 * .1)) * .28).toFixed(2); for (const g of this.glow) if (c.solar_area_m2 > 0 && g.isConnected) g.setAttribute('opacity', o); }
    if (this.src.bat) { const l = d.batt_kwh[m] / c.battery_kwh; this.src.bat(`${Math.round(l * 100)} %`); for (const x of this.level) x.r.setAttribute('width', Math.max(0, x.w * l)); }
    this.src.grid(c.import_limit_kw <= 0 && d.grid_out[m] < .5 ? 'inget nät' : d.grid_out[m] >= .5 ? `säljer ${kW(d.grid_out[m])}` : kW(d.grid_in[m]) + (d.grid_in[m] >= c.import_limit_kw - 1 && d.grid_in[m] > 0 ? ', max' : ''));
    this.phase += dt * 70 * Math.max(.5, Math.min(2, Math.sqrt(speed / 5)));
    const mix = {sun: [[COL.sun, sun]], grid: d.sun_grid[m] >= .5 ? [[COL.sun, d.sun_grid[m]]] : [[COL.grid, buy]],
      bat: d.batt_out[m] >= .5 ? [[COL.bat, d.batt_out[m]]] : [[COL.sun, d.sun_batt[m]], [COL.grid, d.grid_batt[m]]],
      load: [[COL.sun, d.sun_load[m]], [COL.bat, d.batt_out[m]], [COL.grid, d.grid_load[m]]]};
    const back = {bat: d.batt_out[m] < .5, grid: d.sun_grid[m] >= .5}, ref = Math.max(500, c.installed_kw);
    for (const f of this.flows) {
      const parts = mix[f.id], sum = parts.reduce((a, x) => a + x[1], 0);
      let on = sum >= .5;
      if (f.id === 'load') on = on && this.bays[f.k].slice(f.from, f.to).some(b => b.on);
      const n = on ? Math.max(1, Math.round(f.l.len / (110 - 72 * Math.min(1, sum / ref)))) : 0;
      f.p.setAttribute('stroke', on ? parts.reduce((a, x) => x[1] > a[1] ? x : a)[0] : '#8a94a1');
      while (f.dots.length < n) f.dots.push(el(f.g, 'circle', {r: 5.5, stroke: '#161d26', 'stroke-width': 1.2}));
      f.dots.forEach((o, i) => {
        if (i >= n) { o.setAttribute('visibility', 'hidden'); return; }
        // Colours share the dots in proportion to the power from each source.
        let u = ((i * .618034) % 1) * sum, j = 0; while (j < parts.length - 1 && u >= parts[j][1]) u -= parts[j++][1];
        let s = (i / n * f.l.len + this.phase) % f.l.len; if (back[f.id]) s = f.l.len - s;
        const [x, y] = f.l.pos(s);
        o.setAttribute('visibility', 'visible'); o.setAttribute('fill', parts[j][0]); o.setAttribute('cx', x.toFixed(1)); o.setAttribute('cy', y.toFixed(1));
      });
    }
  }
  // What is drawn now, for tests: vehicles in spots and waiting, per type.
  count(m) { const r = {bay: [0, 0], q: [0, 0]}; for (const v of this.cars.keys()) if (v.a <= m && m < v.e) r[m < v.b ? 'q' : 'bay'][v.k]++; for (const k of [0, 1]) r.q[k] += +(this.more[k].textContent || 0); return r; }
}

#!/usr/bin/env node
// Golden arc tool: calculate and verify outlines built from circular arcs on one golden-ratio ladder.
// Self-contained (Node 18+, no dependencies, no network). Identical copies ship in other skill folders.
//   ladder --base R                                   radii R * phi^-n
//   bridge --base R --step N --a x,y,r --b x,y,r      arc of radius R/phi^N tangent to two circles
//   check FILE.svg [--base R] [--corners "x,y x,y"]   every segment, radius and join; exit 3 on failure
import { readFileSync, writeFileSync, realpathSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export const PHI = (1 + Math.sqrt(5)) / 2;
const DEG = 180 / Math.PI, NUM = /[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?/iy;
const round = (v, n = 4) => Number(v.toFixed(n));
const fail = msg => { throw new Error(msg); };
const apply = (m, [x, y]) => [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
const mul = (a, b) => [a[0]*b[0]+a[2]*b[1], a[1]*b[0]+a[3]*b[1], a[0]*b[2]+a[2]*b[3], a[1]*b[2]+a[3]*b[3], a[0]*b[4]+a[2]*b[5]+a[4], a[1]*b[4]+a[3]*b[5]+a[5]];
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

export const ladder = (base, steps = 8) => Array.from({ length: steps + 1 }, (_, n) => ({ step: n, radius: base / PHI ** n }));

/** Nearest rung: radius = base / phi^step. A negative step is a rung above the base. */
export function rung(radius, base) {
  const step = Math.round(Math.log(base / radius) / Math.log(PHI)) || 0;
  const golden = base / PHI ** step;
  return { step, golden, error: Math.abs(radius - golden) / golden };
}

/** Circles of radius r tangent to circles a and b ([x,y,r]). 'inside' = the new circle lies in (or around) that circle. */
export function bridge(a, b, r, sideA = 'inside', sideB = 'inside') {
  const reach = (c, side) => side === 'inside' ? Math.abs(c[2] - r) : c[2] + r;
  const da = reach(a, sideA), db = reach(b, sideB), d = dist(a, b);
  if (d < 1e-9 || da < 1e-9 || db < 1e-9) return [];
  const t = (da * da - db * db + d * d) / (2 * d), h2 = da * da - t * t;
  if (h2 < -1e-9) return [];
  const h = Math.sqrt(Math.max(0, h2)), u = [(b[0] - a[0]) / d, (b[1] - a[1]) / d];
  const join = (c, side, m) => {
    const s = side === 'inside' ? (c[2] > r ? 1 : -1) : 1, l = dist(c, m);
    return [c[0] + s * (m[0] - c[0]) / l * c[2], c[1] + s * (m[1] - c[1]) / l * c[2]];
  };
  return (h < 1e-9 ? [1] : [1, -1]).map(s => {
    const center = [a[0] + t * u[0] - s * h * u[1], a[1] + t * u[1] + s * h * u[0]];
    return { center, radius: r, joins: [join(a, sideA, center), join(b, sideB, center)] };
  });
}

function matrixOf(text) {
  let m = [1, 0, 0, 1, 0, 0];
  const rest = text.replace(/(\w+)\s*\(([^)]*)\)/g, (_, name, args) => {
    const n = args.trim().split(/[\s,]+/).map(Number), c = Math.cos(n[0] / DEG), s = Math.sin(n[0] / DEG);
    if (n.some(v => !Number.isFinite(v))) fail('Unreadable transform');
    const t = name === 'translate' ? [1, 0, 0, 1, n[0], n[1] ?? 0] : name === 'scale' ? [n[0], 0, 0, n[1] ?? n[0], 0, 0]
      : name === 'matrix' && n.length === 6 ? n
      : name === 'rotate' ? mul([1, 0, 0, 1, n[1] ?? 0, n[2] ?? 0], mul([c, s, -s, c, 0, 0], [1, 0, 0, 1, -(n[1] ?? 0), -(n[2] ?? 0)]))
      : fail(`Unsupported transform ${name}`);
    m = mul(m, t); return '';
  });
  if (rest.replace(/[\s,]/g, '')) fail('Unreadable transform');
  return m;
}

const line = (a, b) => { const l = dist(a, b), u = [(b[0] - a[0]) / l, (b[1] - a[1]) / l]; return { kind: 'line', from: a, to: b, t0: u, t1: u }; };

/** SVG circular arc -> centre, effective radius and end tangents. */
export function arc(a, b, r, large, sweep) {
  const half = dist(a, b) / 2;
  const R = Math.max(r, half), h = Math.sqrt(Math.max(0, R * R - half * half)) * (large === sweep ? -1 : 1);
  const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, ux = (b[0] - a[0]) / (2 * half), uy = (b[1] - a[1]) / (2 * half);
  const c = [mx - uy * h, my + ux * h], s = sweep ? 1 : -1;
  const tan = p => [-s * (p[1] - c[1]) / R, s * (p[0] - c[0]) / R];
  return { kind: 'arc', from: a, to: b, center: c, radius: R, large, sweep, t0: tan(a), t1: tan(b) };
}

/** Path data -> subpaths of { segs, closed }. Curves stay in the list as kind 'curve' so they can be rejected. */
export function parsePath(d) {
  let i = 0, cmd = '', cur = [0, 0], start = [0, 0], sub = null, started = false; const subs = [];
  const skip = () => { while (i < d.length && /[\s,]/.test(d[i])) i++; };
  const num = () => { skip(); NUM.lastIndex = i; const m = NUM.exec(d); if (!m) fail(`Malformed path data at ${i}`); i = NUM.lastIndex; return Number(m[0]); };
  const flag = () => { skip(); const c = d[i++]; return c === '0' ? 0 : c === '1' ? 1 : fail(`Malformed arc flag at ${i}`); };
  const begin = () => { if (!sub) subs.push(sub = { segs: [], closed: false, start }); return sub; };
  const add = seg => begin().segs.push(seg);
  for (skip(); i < d.length; skip()) {
    if (/[a-z]/i.test(d[i])) cmd = d[i++]; else if (!cmd || /z/i.test(cmd)) fail(`Malformed path data at ${i}`);
    const C = cmd.toUpperCase(), o = cmd === C ? [0, 0] : cur, pt = () => [num() + o[0], num() + o[1]];
    if (!started && C !== 'M') fail('Path must start with M');
    let to;
    if (C === 'M') { cur = start = pt(); started = true; sub = null; cmd = cmd === 'M' ? 'L' : 'l'; continue; }
    if (C === 'Z') { begin().closed = true; sub = null; cur = start; continue; }
    if (C === 'L' || C === 'H' || C === 'V') {
      to = C === 'L' ? pt() : C === 'H' ? [num() + o[0], cur[1]] : [cur[0], num() + o[1]];
      if (dist(cur, to) > 0) add(line(cur, to));
    } else if (C === 'A') {
      const rx = Math.abs(num()), ry = Math.abs(num()); num(); const large = flag(), sweep = flag(); to = pt();
      if (dist(cur, to) > 0) add(!rx || !ry ? line(cur, to) : Math.abs(rx - ry) > 1e-6 * rx ? { kind: 'ellipse', from: cur, to } : arc(cur, to, rx, large, sweep));
    } else if ('CSQT'.includes(C)) {
      for (let k = { C: 2, S: 1, Q: 1, T: 0 }[C]; k > 0; k--) pt();
      to = pt(); add({ kind: 'curve', from: cur, to });
    } else fail(`Unknown path command ${cmd}`);
    cur = to;
  }
  return subs;
}

const INERT = new Set(['svg', 'g', 'defs', 'title', 'desc', 'metadata', 'lineargradient', 'radialgradient', 'stop']);
const attrsOf = raw => Object.fromEntries([...raw.matchAll(/([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/g)].map(m => [m[1], m[2] ?? m[3]]));
const styled = (a, key) => new RegExp(`(?:^|;)\\s*${key}\\s*:\\s*([^;]+)`, 'i').exec(a.style ?? '')?.[1].trim() ?? a[key];

/** Visible shapes as outlines in final SVG coordinates. Anything not understood is listed, never skipped. */
export function outlines(svg) {
  const shapes = [], unsupported = [], src = svg.replace(/<!--[\s\S]*?-->|<\?[\s\S]*?\?>|<!DOCTYPE[^>]*>/gi, '').replace(/<(title|desc|metadata)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, '');
  if (!/<svg[\s>]/i.test(src)) fail('Not an SVG');
  const stack = [{ m: [1, 0, 0, 1, 0, 0], fill: 'black', stroke: 'none' }]; let strokes = 0, n = 0, box = null, background = false;
  for (const [, close, name, raw, self] of src.matchAll(/<(\/?)([\w:-]+)((?:[^<>"']|"[^"]*"|'[^']*')*?)(\/?)>/g)) {
    const tag = name.toLowerCase();
    if (close) { if (stack.length > 1) stack.pop(); continue; }
    const a = attrsOf(raw), up = stack.at(-1), id = a.id ?? `${tag}#${++n}`, own = { ...up };
    const css = /(?:^|;)\s*(?:transform|d|r|rx|ry|cx|cy|x|y|width|height|clip-path|mask|filter)\s*:/i.test(a.style ?? '');
    if (css || ['clip-path', 'mask', 'filter'].some(k => a[k] && a[k] !== 'none')) unsupported.push(`${id}: style, clip, mask or filter changes the outline`);
    own.m = a.transform ? mul(up.m, matrixOf(a.transform)) : up.m;
    own.fill = styled(a, 'fill') ?? up.fill; own.stroke = styled(a, 'stroke') ?? up.stroke;
    if (tag === 'svg') { box ??= (a.viewBox ?? `0 0 ${a.width} ${a.height}`).trim().split(/[\s,]+/).map(parseFloat); if (stack.length > 1) unsupported.push(`${id}: nested svg`); }
    if (!self) stack.push(own);
    if (INERT.has(tag)) continue;
    const v = (k, def = 0) => { const x = a[k] === undefined ? def : Number(String(a[k]).replace(/px$/, '')); return Number.isFinite(x) ? x : fail(`${id}: unreadable ${k}`); };
    let subs;
    if (tag === 'path') subs = parsePath(a.d ?? '');
    else if (tag === 'polygon' || tag === 'polyline') subs = parsePath('M' + (a.points ?? fail(`${id}: no points`)) + (tag === 'polygon' ? 'Z' : ''));
    else if (tag === 'line') subs = parsePath(`M${v('x1')} ${v('y1')}L${v('x2')} ${v('y2')}`);
    else if (tag === 'circle' || tag === 'ellipse') {
      const rx = tag === 'circle' ? v('r') : v('rx'), ry = tag === 'circle' ? rx : v('ry'), x = v('cx'), y = v('cy');
      subs = parsePath(`M${x - rx} ${y}A${rx} ${ry} 0 0 1 ${x + rx} ${y}A${rx} ${ry} 0 0 1 ${x - rx} ${y}Z`);
    } else if (tag === 'rect') {
      if (!shapes.length && own.m === stack[0].m && !a.rx && !a.ry && ['x', 'y', 'width', 'height'].every((k, i) => parseFloat(a[k] ?? 0) === box?.[i])) { background = true; continue; }
      const x = v('x'), y = v('y'), w = v('width'), h = v('height'), rx = Math.min(v('rx', v('ry')), w / 2), ry = Math.min(v('ry', v('rx')), h / 2);
      subs = parsePath(rx && ry ? `M${x + rx} ${y}H${x + w - rx}a${rx} ${ry} 0 0 1 ${rx} ${ry}V${y + h - ry}a${rx} ${ry} 0 0 1 ${-rx} ${ry}H${x + rx}a${rx} ${ry} 0 0 1 ${-rx} ${-ry}V${y + ry}a${rx} ${ry} 0 0 1 ${rx} ${-ry}Z` : `M${x} ${y}h${w}v${h}h${-w}Z`);
    } else { unsupported.push(`${id}: <${tag}> is not checked geometry`); continue; }
    if (own.stroke !== 'none') strokes++;
    const m = own.m, sx = Math.hypot(m[0], m[1]), sy = Math.hypot(m[2], m[3]), det = m[0] * m[3] - m[1] * m[2];
    const similar = sx > 0 && Math.abs(sx - sy) < 1e-6 * sx && Math.abs(m[0] * m[2] + m[1] * m[3]) < 1e-6 * sx * sy;
    subs.forEach((s, k) => shapes.push({
      id: subs.length > 1 ? `${id}/${k + 1}` : id, closed: s.closed || own.fill !== 'none',
      segs: s.segs.map(g => {
        const from = apply(m, g.from), to = apply(m, g.to);
        if (g.kind === 'line') return line(from, to);
        if (g.kind !== 'arc') return { ...g, from, to };
        return similar ? arc(from, to, g.radius * sx, g.large, det < 0 ? 1 - g.sweep : g.sweep) : { kind: 'ellipse', from, to };
      }),
    }));
  }
  return { shapes, unsupported, strokes, background };
}

export function check(svg, { base = null, corners = [], radiusTol = 0.005, angleTol = 1 } = {}) {
  const { shapes, unsupported, strokes, background } = outlines(svg), failures = unsupported.map(detail => ({ rule: 'unsupported', detail }));
  const radii = shapes.flatMap(s => s.segs.filter(g => g.kind === 'arc').map(g => g.radius));
  const declared = base !== null;
  if (!radii.length) failures.push({ rule: 'no-arcs', detail: 'No circular arc found, so nothing here is golden-ratio geometry' });
  base ??= radii.length ? Math.max(...radii) : 1;
  const gap = base * 1e-4, unused = corners.map(p => ({ p, hit: false })), segments = [];
  let joins = 0;
  for (const s of shapes) {
    const segs = [...s.segs];
    if (!segs.length) continue;
    const first = segs[0].from, last = segs.at(-1).to;
    if (s.closed && dist(first, last) > gap) segs.push(line(last, first));
    segs.forEach((g, i) => {
      const at = `${s.id} segment ${i + 1}`, out = { at, kind: g.kind };
      if (g.kind === 'curve' || g.kind === 'ellipse') failures.push({ rule: 'not-an-arc', at, detail: g.kind === 'curve' ? 'Freehand Bezier segment' : 'Elliptical arc, no single radius', from: g.from.map(v => round(v)), to: g.to.map(v => round(v)) });
      if (g.kind === 'arc') {
        const r = rung(g.radius, base); Object.assign(out, { radius: round(g.radius), step: r.step, golden: round(r.golden), errorPct: round(r.error * 100, 2), center: g.center.map(v => round(v)), ok: r.error <= radiusTol });
        if (!out.ok) failures.push({ rule: 'off-ladder', at, radius: out.radius, use: out.golden, step: r.step, errorPct: out.errorPct });
      }
      segments.push(out);
      const next = segs[i + 1] ?? (s.closed ? segs[0] : null);
      if (!next || !g.t1 || !next.t0) return;
      joins++;
      const angle = Math.abs(Math.atan2(g.t1[0] * next.t0[1] - g.t1[1] * next.t0[0], g.t1[0] * next.t0[0] + g.t1[1] * next.t0[1])) * DEG;
      // Two straight pieces get almost no slack: a chain of tiny lines is a hidden freehand curve.
      if (angle <= (g.kind === 'line' && next.kind === 'line' ? 0.05 : angleTol)) return;
      const corner = unused.find(c => dist(c.p, g.to) <= base * 0.005);
      if (corner) corner.hit = true;
      else failures.push({ rule: 'kink', at, point: g.to.map(v => round(v)), angle: round(angle, 2), detail: 'Join is not tangent and not a declared corner' });
    });
  }
  for (const c of unused) if (!c.hit) failures.push({ rule: 'unused-corner', point: c.p, detail: 'Declared corner matches no corner in the drawing' });
  const notes = [];
  if (!declared) notes.push('Base radius was taken from the largest arc. Declare --base for a final check.');
  if (strokes) notes.push(`${strokes} stroked shape(s): only the centre line was checked. Outline strokes before the final check.`);
  if (background) notes.push('A plain background rectangle the size of the canvas was not checked.');
  return { schema: 'golden-arcs/1', status: failures.length ? 'FAIL' : 'GEOMETRY_OK', base: round(base), baseSource: declared ? 'declared' : 'inferred', counts: { segments: segments.length, arcs: radii.length, joins, corners: corners.length }, failures, notes, segments };
}

/** Review drawing: the art in grey, the full circle behind every arc, its radius and rung; off-ladder arcs in red. */
export function overlay(svg, report) {
  const arcs = report.segments.filter(s => s.kind === 'arc'), pts = outlines(svg).shapes.flatMap(s => s.segs.flatMap(g => [g.from, g.to]));
  const xs = [...pts.map(p => p[0]), ...arcs.flatMap(s => [s.center[0] - s.radius, s.center[0] + s.radius])], ys = [...pts.map(p => p[1]), ...arcs.flatMap(s => [s.center[1] - s.radius, s.center[1] + s.radius])];
  const x = Math.min(...xs), y = Math.min(...ys), w = Math.max(...xs) - x, h = Math.max(...ys) - y, u = Math.max(w, h) / 400, f = v => round(v, 3);
  const draw = outlines(svg).shapes.map(s => s.segs.map((g, i) => `${i ? '' : `M${f(g.from[0])} ${f(g.from[1])}`}${g.kind === 'arc' ? `A${f(g.radius)} ${f(g.radius)} 0 ${g.large} ${g.sweep} ` : 'L'}${f(g.to[0])} ${f(g.to[1])}`).join('')).join('');
  const seen = new Set(), rings = arcs.filter(s => { const k = [...s.center, s.radius].map(v => v.toFixed(1)).join(); return !seen.has(k) && seen.add(k); })
    .map(s => `<circle cx="${f(s.center[0])}" cy="${f(s.center[1])}" r="${f(s.radius)}" fill="none" stroke="${s.ok ? '#d9a400' : '#e02020'}" stroke-width="${f(u)}"/><text x="${f(s.center[0])}" y="${f(s.center[1] - s.radius + 12 * u)}" font-size="${f(9 * u)}" font-family="sans-serif" text-anchor="middle" fill="${s.ok ? '#8a6800' : '#e02020'}">${s.ok ? `R/φ^${s.step} = ${f(s.radius)}` : `${f(s.radius)} → ${f(s.golden)}`}</text>`).join('\n');
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${f(x - 10 * u)} ${f(y - 10 * u)} ${f(w + 20 * u)} ${f(h + 20 * u)}"><path d="${draw}" fill="none" stroke="#222" stroke-width="${f(3 * u)}"/>\n${rings}\n</svg>\n`;
}

const point = (s, n) => { const v = String(s).split(',').map(Number); return v.length === n && v.every(Number.isFinite) ? v : fail(`Expected ${n} comma-separated numbers, got "${s}"`); };
const positive = (s, name) => Number(s) > 0 && Number.isFinite(Number(s)) ? Number(s) : fail(`--${name} must be a positive number`);
export function main([cmd, ...rest]) {
  const file = cmd === 'check' ? rest.shift() : null, f = {};
  const known = { ladder: ['base'], bridge: ['base', 'step', 'a', 'b', 'side-a', 'side-b'], check: ['base', 'corners', 'report', 'overlay'] }[cmd];
  if (!known || (cmd === 'check' && !file)) fail('Use: ladder | bridge | check FILE.svg');
  for (let i = 0; i < rest.length; i += 2) { const k = rest[i].slice(2); if (!rest[i].startsWith('--') || !known.includes(k) || rest[i + 1] === undefined) fail(`Unknown or incomplete option ${rest[i]}`); f[k] = rest[i + 1]; }
  if (cmd === 'ladder') return { code: 0, out: ladder(positive(f.base, 'base')).map(r => ({ ...r, radius: round(r.radius) })) };
  if (cmd === 'bridge') {
    const step = Number(f.step ?? 1); if (!Number.isInteger(step)) fail('--step must be a whole number');
    for (const k of ['side-a', 'side-b']) if (f[k] && !['inside', 'outside'].includes(f[k])) fail(`--${k} must be inside or outside`);
    const [a, b] = [f.a, f.b].map(v => { const c = point(v, 3); positive(c[2], 'circle radius'); return c; });
    const found = bridge(a, b, positive(f.base, 'base') / PHI ** step, f['side-a'], f['side-b']);
    return { code: found.length ? 0 : 3, out: found.length ? found.map(s => ({ center: s.center.map(v => round(v)), radius: round(s.radius), joins: s.joins.map(p => p.map(v => round(v))) })) : { status: 'NO_SOLUTION', detail: 'No circle of that rung touches both. Try another step or move a circle.' } };
  }
  const svg = readFileSync(file, 'utf8');
  const report = check(svg, { base: f.base === undefined ? null : positive(f.base, 'base'), corners: f.corners ? f.corners.trim().split(/\s+/).map(p => point(p, 2)) : [] });
  if (f.report) writeFileSync(f.report, JSON.stringify(report, null, 2) + '\n', { flag: 'wx' });
  if (f.overlay) writeFileSync(f.overlay, overlay(svg, report), { flag: 'wx' });
  return { code: report.status === 'FAIL' ? 3 : 0, out: report };
}
if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  try { const r = main(process.argv.slice(2)); console.log(JSON.stringify(r.out, null, 2)); process.exitCode = r.code; }
  catch (e) { console.error(JSON.stringify({ status: 'ERROR', message: e.message })); process.exitCode = 2; }
}

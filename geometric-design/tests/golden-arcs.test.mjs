import test from 'node:test';
import assert from 'node:assert/strict';
import { PHI, arc, bridge, check, ladder, main, overlay, parsePath } from '../scripts/golden/arcs.mjs';
const wrap = (d, attrs = 'fill="none"') => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300"><path ${attrs} d="${d}"/></svg>`;
const rules = r => r.failures.map(f => f.rule);
// Measured from the rejected smoke-swirl outline: 219.8 / 107.1 / 219.8, middle arc pinched.
const PINCHED = 'M119.2 0A219.8 219.8 0 0 0 93.3 74.6A107.1 107.1 0 0 0 101.5 134.1A219.8 219.8 0 0 0 176 225';

test('pinched bulge fails and names the golden radius to use', () => {
  const r = check(wrap(PINCHED), { base: 219.8 }), bad = r.failures.find(f => f.rule === 'off-ladder');
  assert.equal(r.status, 'FAIL'); assert.equal(bad.radius, 107.1); assert.ok([1, 2].includes(bad.step));
});
test('bridge rebuilds that bulge as a tangent R/phi arc that passes the check', () => {
  const R = 219.8, A = [310.47, 108.25, R], B = [302.67, 45.33, R], s = bridge(A, B, R / PHI).sort((p, q) => p.center[0] - q.center[0])[0];
  for (const c of [A, B]) assert.ok(Math.abs(Math.hypot(s.center[0] - c[0], s.center[1] - c[1]) - (R - R / PHI)) < 1e-9);
  const on = ([x, y, r], py) => [x - Math.sqrt(r * r - (py - y) ** 2), py], p = v => v.map(n => n.toFixed(4)).join(' ');
  const good = wrap(`M${p(on(A, 0))}A${R} ${R} 0 0 0 ${p(s.joins[0])}A${(R / PHI).toFixed(4)} ${(R / PHI).toFixed(4)} 0 0 0 ${p(s.joins[1])}A${R} ${R} 0 0 0 ${p(on(B, 225))}`);
  const r = check(good, { base: R }); assert.deepEqual(r.failures, []); assert.equal(r.status, 'GEOMETRY_OK');
  assert.match(overlay(good, r), /R\/φ\^1/);
});
test('bridge covers outside tangency and reports no solution', () => {
  const s = bridge([0, 0, 10], [40, 0, 10], 15, 'outside', 'outside');
  assert.equal(s.length, 2); for (const v of s) assert.ok(Math.abs(Math.hypot(...v.joins[0]) - 10) < 1e-9);
  assert.deepEqual(bridge([0, 0, 10], [400, 0, 10], 15, 'outside', 'outside'), []);
});
test('freehand, elliptical, skewed, clipped and unknown geometry never passes', () => {
  assert.ok(rules(check(wrap('M0 0A50 50 0 0 1 100 0C120 0 130 5 140 9'))).includes('not-an-arc'));
  assert.ok(rules(check(wrap('M0 0A50 40 0 0 1 100 0'))).includes('not-an-arc'));
  assert.ok(rules(check(wrap('M0 0A50 50 0 0 1 100 0', 'fill="none" transform="scale(2 1)"'))).includes('not-an-arc'));
  for (const x of ['<use href="#a"/>', '<style>path{d:none}</style>', '<circle r="9" clip-path="url(#c)"/>'])
    assert.ok(rules(check(`<svg xmlns="http://www.w3.org/2000/svg"><circle r="9"/>${x}</svg>`)).includes('unsupported'), x);
  assert.ok(rules(check(wrap('M0 0H10V10'))).includes('no-arcs'));
});
test('joins must be tangent; only declared corners may be sharp, and tiny lines cannot hide a curve', () => {
  const half = wrap('M0 0A50 50 0 0 1 100 0Z', '');
  assert.deepEqual(rules(check(half)), ['kink', 'kink']);
  assert.equal(check(half, { corners: [[0, 0], [100, 0]] }).status, 'GEOMETRY_OK');
  assert.deepEqual(rules(check(half, { corners: [[0, 0], [100, 0], [50, 50]] })), ['unused-corner']);
  assert.ok(rules(check(wrap('M0 0A50 50 0 0 1 100 0L100 5L99.95 10'))).includes('kink'));
  assert.equal(check(wrap('M0 0A50 50 0 0 1 100 0', '')).failures.length, 2, 'an open filled path gets its hidden closing edge checked');
});
test('transforms, circles, rounded rects and compact arc flags use real final radii', () => {
  const r = check(`<svg xmlns="http://www.w3.org/2000/svg"><g transform="translate(5 5) scale(2)"><circle r="50"/></g><rect width="200" height="200" rx="${100 / PHI}"/></svg>`, { base: 100 });
  assert.deepEqual(r.failures, []); assert.equal(r.segments[0].radius, 100);
  assert.equal(parsePath('M0 0a5 5 0 0110 0')[0].segs[0].radius, 5);
  const a = arc([0, 0], [10, 10], 10, 0, 1); assert.ok(Math.abs(a.center[0]) < 1e-9 && Math.abs(a.center[1] - 10) < 1e-9);
  assert.ok(Math.abs(a.t0[0] - 1) < 1e-9 && Math.abs(a.t1[1] - 1) < 1e-9);
});
test('ladder, inferred base and bad input are reported plainly', () => {
  assert.ok(Math.abs(ladder(219.8)[1].radius - 135.844) < 1e-3);
  assert.equal(check(wrap(PINCHED)).baseSource, 'inferred');
  assert.throws(() => main(['ladder', '--base', '-1'])); assert.throws(() => main(['check', 'x.svg', '--nope', '1']));
});
test('only a first, canvas-sized plain rectangle counts as background', () => {
  const svg = (bg, after = '') => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300">${bg}<circle cx="150" cy="150" r="100"/>${after}</svg>`, full = '<rect width="300" height="300" fill="#fff"/>';
  assert.equal(check(svg(full)).status, 'GEOMETRY_OK');
  assert.equal(check(svg('', full)).status, 'FAIL'); assert.equal(check(svg('<rect width="299" height="300"/>')).status, 'FAIL');
});

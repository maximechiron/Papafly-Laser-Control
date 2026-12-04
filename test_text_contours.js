'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const page = fs.readFileSync(require.resolve('./index.html'), 'utf8');
const code = page.slice(page.indexOf('function simplifyGlyph'), page.indexOf("$('cut-text-form').onsubmit"));
const context = vm.createContext({});
vm.runInContext(code, context);

function trace(width, height, opacity) {
  const pixels = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) pixels[(y * width + x) * 4 + 3] = opacity(x, y);
  }
  return vm.runInContext('traceGlyphAlpha', context)(pixels, width, height);
}

const coverage = distance => 255 * Math.max(0, Math.min(1, distance + 0.5));
const [diagonal] = trace(110, 75, (x, y) => coverage(Math.min(
  x - 5, 100 - x, y - x / 2 - 7.25, x / 2 + 17.25 - y
)));
const longEdges = diagonal.flatMap(([x, y], i) => {
  const [nextX, nextY] = diagonal[(i+1) % diagonal.length];
  return Math.abs(nextX - x) > 80 ? [(nextY - y) / (nextX - x)] : [];
});
assert.equal(longEdges.length, 2, 'each long diagonal should stay a single segment');
assert.ok(longEdges.every(slope => Math.abs(slope + 0.5) < 0.01));
assert.ok(diagonal.length <= 6, 'corners should retain only a short join');
assert.ok(diagonal.some(([x, y]) => x % 1 !== 0 || y % 1 !== 0));

const rings = trace(72, 72, (x, y) => {
  const radius = Math.hypot(x - 36, y - 36);
  return coverage(Math.min(radius - 14, 24 - radius));
});
assert.equal(rings.length, 2, 'the hole survives contour extraction');
for (const path of rings) {
  const radius = Math.hypot(path[0][0] - 36, path[0][1] + 36);
  const target = radius < 19 ? 14 : 24;
  for (const [x, y] of path) assert.ok(Math.abs(Math.hypot(x - 36, y + 36) - target) < 0.25);
}
console.log('Text contours: clean diagonal, subpixel interpolation and circular hole verified.');

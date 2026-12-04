'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const zlib = require('node:zlib');

const page = fs.readFileSync(require.resolve('./index.html'), 'utf8');
const code = page.slice(page.indexOf('function curveDistance'), page.indexOf("$('cut-text-form').onsubmit"));
const context = vm.createContext({});
vm.runInContext(code, context);
const trace = vm.runInContext('vectorTextContours', context);
const fonts = JSON.parse(zlib.gunzipSync(fs.readFileSync(require.resolve('./text-fonts.json.gz'))));

for (const font of Object.values(fonts)) {
  const small = trace('O', font, 20), large = trace('O', font, 120);
  assert.equal(small.length, 2, 'the inner and outer contours are retained');
  assert.equal(large.length, 2);
  assert.ok(large[0].length > small[0].length, 'larger output gets finer subdivision');
  assert.ok(trace('Été — aéro', font, 20).length > 8, 'French text has vector outlines');
  assert.throws(() => trace('🙂', font, 20), /ne contient pas/);
}
const flatten = vm.runInContext('flattenGlyphCurve', context);
const path = [[0, 0]];
flatten([[0, 0], [5, 5], [10, 10]], path, 0.015);
assert.deepEqual(path, [[0, 0], [10, 10]], 'a straight diagonal stays straight');
console.log('Text vectors: three fonts, holes, French accents, exact diagonals and adaptive curves verified.');

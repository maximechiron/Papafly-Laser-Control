'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const zlib = require('node:zlib');

const page = fs.readFileSync(require.resolve('./index.html'), 'utf8');
const code = page.slice(page.indexOf('function glyphsFromFont'), page.indexOf("$('cut-text-form').onsubmit"));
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
for (const weight of ['light', 'bold']) {
  const alternate = JSON.parse(zlib.gunzipSync(fs.readFileSync(require.resolve('./text-fonts-' + weight + '.json.gz'))));
  for (const [family, glyphs] of Object.entries(alternate)) {
    assert.notDeepEqual(glyphs.O, fonts[family].O, weight + ' uses distinct vector contours');
  }
}
const convert = vm.runInContext('glyphsFromFont', context);
const imported = {
  charToGlyph: char => char === 'O' ? {
    index: 4, advanceWidth: 820, path: {commands: [
      {type: 'M', x: 0, y: 0}, {type: 'L', x: 30, y: 0},
      {type: 'Q', x1: 40, y1: 20, x: 30, y: 40},
      {type: 'C', x1: 25, y1: 50, x2: 5, y2: 50, x: 0, y: 40}, {type: 'Z'},
    ]},
  } : {index: 0},
};
assert.ok(trace('O', convert('O', imported), 20)[0].length > 8);
assert.throws(() => trace('X', convert('X', imported), 20), /ne contient pas/);
const flatten = vm.runInContext('flattenGlyphCurve', context);
const path = [[0, 0]];
flatten([[0, 0], [5, 5], [10, 10]], path, 0.015);
assert.deepEqual(path, [[0, 0], [10, 10]], 'a straight diagonal stays straight');
console.log('Text vectors: three fonts, holes, French accents, exact diagonals and adaptive curves verified.');

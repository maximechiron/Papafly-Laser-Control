'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const zlib = require('node:zlib');

const page = fs.readFileSync(require.resolve('./index.html'), 'utf8');
const code = page.slice(page.indexOf('function glyphsFromFont'), page.indexOf('async function textGeometry'));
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


const weights=['light','regular','medium','semibold','bold'];
const fredoka=weights.map(weight=>JSON.parse(zlib.gunzipSync(fs.readFileSync(
  require.resolve('./text-fonts-fredoka-' + weight + '.json.gz')
))));
for (let i=0;i<fredoka.length;i++) {
  const {glyphs,kerning}=fredoka[i];
  assert.equal(trace('A',glyphs,35).length,2);
  assert.equal(trace('é',glyphs,35).length,3);
  assert.equal(trace('O',glyphs,35).length,2);
  assert.notDeepEqual(trace('AV',glyphs,35,kerning),trace('AV',glyphs,35));
  if(i)assert.notDeepEqual(glyphs.A,fredoka[i-1].glyphs.A);
}
console.log('Fredoka: five distinct native weights, kerning, accents and counters verified.');

const fuse = vm.runInContext('mergeTextOutlines', context);
const box = (x1,y1,x2,y2) => [[x1,y1],[x2,y1],[x2,y2],[x1,y2]];
const area = ring => ring.reduce((sum,[x,y],i) => {
  const [nextX,nextY] = ring[(i+1)%ring.length];
  return sum+(x*nextY-y*nextX)/2;
},0);
const blended = fuse([box(0,0,10,10),box(5,-3,8,13),box(1,1,3,3).reverse()]);
assert.equal(blended.length,2);
assert.deepEqual(Array.from(blended,area).sort((a,b)=>a-b),[-4,118]);
assert.equal(fuse([box(0,0,10,10),box(10,0,20,10)]).length,1);
assert.equal(fuse([box(0,0,10,10),box(10,10,20,20)]).length,2);
for (const {glyphs,kerning} of fredoka) {
  const raw = trace('Papafly',glyphs,35,kerning);
  assert.equal(raw.length,14);
  const merged = fuse(raw.map(ring=>ring.map(([x,y])=>[x/200,y/200])));
  assert.equal(merged.length,11, 'only 7 exteriors and 4 counters should be cut');
  assert.equal(merged.filter(ring=>area(ring)>0).length,7);
  assert.equal(merged.filter(ring=>area(ring)<0).length,4);
}
console.log('Overlapping outlines fused in all five Fredoka styles; holes retained.');

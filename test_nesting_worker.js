'use strict';

const assert = require('node:assert/strict');

global.self = {postMessage() {}};
require('./nesting-worker.js');

const rectangle = (id, x, y, quantity = 1) => ({
  id, quantity, outline: [[0, 0], [x, 0], [x, y], [0, y], [0, 0]],
});

function pack(pieces, options = {}) {
  const events = [];
  self.postMessage = (data) => events.push(data);
  self.onmessage({data: {pieces, width: 20, length: 20, gap: 1,
    margin: 0, angles: [0], effort: 0.2, ...options}});
  assert.equal(events.at(-1).type, 'result');
  return events.at(-1);
}

{
  const outline = [[0, 0], [10, 0], [10, 3], [3, 3], [3, 10], [0, 10], [0, 0]];
  const result = pack([{id: 'L', outline, quantity: 1}, rectangle('inner', 4, 4)], {width: 11, length: 11});
  assert.equal(result.placements.length, 2, 'The square should fit in the concavity.');
  assert.equal(result.unplaced.length, 0);
  const a = result.placements.find(piece => piece.id === 'L');
  const b = result.placements.find(piece => piece.id === 'inner');
  assert.ok(b.x - a.x >= 4 && b.y - a.y >= 4, 'Keep at least 1 mm clearance inside the notch.');
}

{
  const result = pack([rectangle('strip', 15, 2)], {width: 8, length: 18, margin: 1, angles: [0, 90]});
  assert.deepEqual(result.unplaced, []);
  assert.equal(result.placements[0].angle, 90);
  assert.equal(result.usedLength, 17, 'Used length includes both margins.');
}

{
  const result = pack([rectangle('square', 4, 4, 3), rectangle('large', 25, 25)], {margin: 1, gap: 2});
  assert.deepEqual(result.unplaced, ['large']);
  for (const [index, a] of result.placements.entries()) {
    assert.ok(a.x >= 1 && a.y >= 1 && a.x + 4 <= 19 && a.y + 4 <= 19);
    for (const b of result.placements.slice(index + 1)) {
      assert.ok(Math.max(Math.abs(a.x - b.x), Math.abs(a.y - b.y)) >= 6);
    }
  }
}

{
  const result = pack([rectangle('slice', 4, 13, 3), rectangle('does-not-fit', 2, 25)], {
    mode: 'tables-x', width: 14, length: 16, margin: 1, gap: 1.5, angles: [0]
  });
  assert.equal(result.sheets.length, 2);
  assert.deepEqual(result.unplaced, ['does-not-fit']);
  for (const sheet of result.sheets) {
    for (const [index, a] of sheet.placements.entries()) {
      assert.ok(a.x >= 1 && a.y >= 1 && a.x + 4 <= 13 && a.y + 13 <= 15);
      for (const b of sheet.placements.slice(index + 1)) assert.ok(Math.abs(a.x - b.x) >= 5.5);
    }
    assert.equal(sheet.usedLength, Math.max(...sheet.placements.map(p => p.x + 4)) + 1);
  }
  assert.equal(result.usedLength, result.sheets.reduce((sum, sheet) => sum + sheet.usedLength, 0));
}

{
  const result = pack([rectangle('rotated-strip', 15, 2)], {
    mode: 'tables-x', width: 8, length: 18, margin: 1, angles: [0, 90]
  });
  assert.deepEqual(result.unplaced, []);
  assert.equal(result.sheets[0].placements[0].angle, 90);
  assert.equal(result.usedLength, 4);
}

{
  // Compare joint search to per-sheet nesting with the same X objective.
  const dimensions = [[9,17],[18,12],[9,10],[7,9],[13,5],[4,15],[7,3],[10,7],[12,17]];
  const pieces = dimensions.map(([x, y], i) => rectangle(String(i), x, y));
  let remaining = pieces, separateLength = 0;
  while (remaining.length) {
    const next = pack(remaining.map(piece => ({...piece, outline: piece.outline.map(([x, y]) => [y, x])})), {
      width: 22, length: 27, margin: 1, effort: .5
    });
    assert.ok(next.placements.length > 0);
    separateLength += next.usedLength;
    const placed = new Set(next.placements.map(piece => piece.id));
    remaining = remaining.filter(piece => !placed.has(piece.id));
  }
  const combined = pack(pieces, {mode: 'tables-x', width: 27, length: 22, margin: 1, effort: .5});
  assert.equal(combined.unplaced.length, 0);
  assert.ok(combined.usedLength < separateLength, 'Joint search must reduce the total X used on this fixture.');
}

{
  const actualClock=global.performance;
  let calls=0;
  global.performance={now:()=>calls++ === 0 ? 0 : 1000};
  try {
    const result=pack([rectangle('fits',4,4,4),rectangle('not-tall-enough',4,31)],{
      mode:'tables-x',width:20,length:20,margin:1,gap:2,effort:0.1
    });
    assert.equal(result.attempt,0,'The search clock elapsed before rasterization.');
    assert.deepEqual(result.unplaced,['not-tall-enough']);
    assert.deepEqual(result.unplacedDetails,[{id:'not-tall-enough',reason:'dimensions'}]);
    assert.equal(result.sheets.length,1,'The complete seed still groups all feasible pieces.');
    assert.equal(result.sheets[0].placements.length,4);
    for(const [index,a] of result.sheets[0].placements.entries()){
      for(const b of result.sheets[0].placements.slice(index+1)) {
        assert.ok(Math.max(Math.abs(a.x-b.x),Math.abs(a.y-b.y))>=6);
      }
    }
  } finally {
    global.performance=actualClock;
  }
}

console.log('Nesting worker: concavity, rotation, margins, clearance and unplaced copies verified.');

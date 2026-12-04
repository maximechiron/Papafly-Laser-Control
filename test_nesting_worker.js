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

console.log('Nesting worker: concavity, rotation, margins, clearance and unplaced copies verified.');

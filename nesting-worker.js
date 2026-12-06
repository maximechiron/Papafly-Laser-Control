/* A bounded bottom-left search on conservative polygon masks. */
'use strict';

const EPSILON = 1e-8;
const ROTATIONS = new Map([
  [0, (x, y) => [x, y]],
  [90, (x, y) => [-y, x]],
  [180, (x, y) => [-x, -y]],
  [270, (x, y) => [y, -x]],
]);

function boundedNumber(value, label, min, max) {
  if (!Number.isFinite(value) || value < min || value > max) {
    throw new Error(label + ' hors plage.');
  }
  return value;
}

function readProblem(input) {
  const {pieces, angles} = input;
  const width = boundedNumber(input.width, 'Largeur', 1, 20000);
  const length = boundedNumber(input.length, 'Longueur', 1, 50000);
  const multiTable = input.mode === 'tables-x';
  const margin = boundedNumber(input.margin, 'Marge', 0, Math.min(width, length) / (multiTable ? 1 : 2));
  const gap = boundedNumber(input.gap, 'Écart', 0, 1000);
  const effort = boundedNumber(input.effort ?? 5, 'Temps de calcul', 0.1, 60);
  const reserved = margin * (multiTable ? 1 : 2);
  if (reserved >= width || reserved >= length) {
    throw new Error('La marge ne laisse aucune surface disponible.');
  }
  if (!Array.isArray(angles) || !angles.length || angles.some(angle => !ROTATIONS.has(angle))) {
    throw new Error('Choisis au moins un angle parmi 0°, 90°, 180° et 270°.');
  }
  if (!Array.isArray(pieces) || !pieces.length) {
    throw new Error('Sélectionne au moins une pièce.');
  }
  let copies = 0;
  let vertices = 0;
  const ids = new Set();
  for (const {id, quantity, outline} of pieces) {
    if (typeof id !== 'string' || !id || ids.has(id) || !Number.isInteger(quantity) || quantity < 1 ||
        !Array.isArray(outline) || outline.length < 3 || outline.some(point => !Array.isArray(point) ||
        point.length !== 2 || point.some(value => !Number.isFinite(value) || Math.abs(value) > 50000))) {
      throw new Error('Contour ou quantité de pièce invalide.');
    }
    ids.add(id);
    copies += quantity;
    vertices += outline.length;
  }
  if (copies > 400 || vertices > 100000) {
    throw new Error('Réduis la sélection à 400 copies et 100 000 sommets au maximum.');
  }
  return {pieces, angles: [...new Set(angles)], width, length, margin, gap, effort};
}

function mergeRanges(ranges) {
  ranges.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const [left, right] of ranges) {
    const last = merged.at(-1);
    if (last && last[1] + 1 >= left) last[1] = Math.max(last[1], right);
    else merged.push([left, right]);
  }
  return merged;
}

function rotatedOutline(outline, angle, transpose, mirror = false) {
  const rotation = ROTATIONS.get(angle);
  const points = outline.map(([x, y]) => {
    const [a, b] = rotation(mirror ? -x : x, y);
    return transpose ? [b, a] : [a, b];
  });
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const [x, y] of points) {
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);
  }
  const normalized = points.map(([x, y]) => [x - minX, y - minY]);
  const first = normalized[0], last = normalized.at(-1);
  if (first[0] !== last[0] || first[1] !== last[1]) normalized.push(first);
  return {points: normalized, width: maxX - minX, height: maxY - minY};
}

function fits(variant, width, length) {
  return variant.width > EPSILON && variant.height > EPSILON &&
    variant.width <= width + EPSILON && variant.height <= length + EPSILON;
}

function rasterize({points, width, height, angle}, step, deadline) {
  const mask = [];
  const bottom = (x) => Math.floor(x / step - EPSILON);
  const top = (x) => Math.floor(x / step + EPSILON);
  for (let row = 0; row <= top(height); row++) {
    if ((row & 7) === 0 && performance.now() >= deadline) return null;
    const low = row * step, high = (row + 1) * step, mid = (low + high) / 2;
    const boundaries = [];
    const ranges = [];
    for (let i = 1; i < points.length; i++) {
      const [x0, y0] = points[i - 1], [x1, y1] = points[i];
      if (Math.max(y0, y1) < low || Math.min(y0, y1) > high) continue;
      if (y0 === y1) {
        ranges.push([bottom(Math.min(x0, x1)), top(Math.max(x0, x1))]);
        continue;
      }
      const at = (y) => x0 + (x1 - x0) * (y - y0) / (y1 - y0);
      if ((y0 > mid) !== (y1 > mid)) boundaries.push(at(mid));
      const a = at(Math.max(low, Math.min(y0, y1)));
      const b = at(Math.min(high, Math.max(y0, y1)));
      ranges.push([bottom(Math.min(a, b)), top(Math.max(a, b))]);
    }
    boundaries.sort((a, b) => a - b);
    for (let index = 1; index < boundaries.length; index += 2) {
      ranges.push([bottom(boundaries[index - 1]), top(boundaries[index])]);
    }
    const merged = mergeRanges(ranges);
    if (merged.length) mask.push({row, ranges: merged});
  }
  // Test fuller rows first. A collision typically eliminates several X positions.
  const span = ({ranges}) => ranges.reduce((sum, [a, b]) => sum + b - a + 1, 0);
  mask.sort((a, b) => span(b) - span(a));
  return {angle, width, height, mask};
}

function collisionJump(occupied, variant, x, y, direction) {
  for (const {row, ranges} of variant.mask) {
    const strip = occupied.get(y + row);
    if (!strip) continue;
    for (const [a, b] of ranges) {
      for (const [left, right] of strip) {
        if (right < x + a) continue;
        if (left > x + b) break;
        // Every intermediate position still intersects this pair of ranges.
        return direction > 0 ? right - a + 1 : left - b - 1;
      }
    }
  }
  return null;
}

function reserve(occupied, candidate, gapCells) {
  const {x, y, variant} = candidate;
  const changes = new Map();
  for (const {row, ranges} of variant.mask) {
    for (let yy = y + row - gapCells; yy <= y + row + gapCells; yy++) {
      if (yy < 0) continue;
      if (!changes.has(yy)) changes.set(yy, []);
      const strip = changes.get(yy);
      for (const [a, b] of ranges) strip.push([x + a - gapCells, x + b + gapCells]);
    }
  }
  for (const [row, ranges] of changes) {
    occupied.set(row, mergeRanges([...(occupied.get(row) ?? []), ...ranges]));
  }
}

function firstPosition(variants, occupied, limits, direction, deadline) {
  const {width, length, step, gapCells, highest} = limits;
  let best = null, checks = 0;
  for (const variant of variants) {
    const right = Math.floor((width - variant.width) / step + EPSILON);
    let lastY = Math.min(Math.floor((length - variant.height) / step + EPSILON), highest + gapCells + 2);
    if (best) lastY = Math.min(lastY, Math.floor((best.top - variant.height) / step + EPSILON));
    for (let y = 0; y <= lastY; y++) {
      let x = direction > 0 ? 0 : right;
      while (x >= 0 && x <= right) {
        if ((++checks & 255) === 0 && performance.now() >= deadline) return best;
        const jump = collisionJump(occupied, variant, x, y, direction);
        if (jump !== null) {
          x = jump;
          continue;
        }
        const top = y * step + variant.height;
        if (!best || top < best.top - EPSILON || Math.abs(top - best.top) <= EPSILON &&
            (y < best.y || y === best.y && x * direction < best.x * direction)) {
          best = {x, y, top, variant};
        }
        break;
      }
      // This angle's first successful row is also its lowest.
      if (x >= 0 && x <= right) break;
    }
  }
  return best;
}

function compareResults(a, b) {
  return a.unplaced.length - b.unplaced.length || a.usedLength - b.usedLength;
}

function placePieces(order, limits, direction, deadline) {
  const occupied = new Map();
  const placements = [], unplaced = [];
  let top = 0, highest = 0;
  for (const [index, piece] of order.entries()) {
    if (performance.now() >= deadline) {
      unplaced.push(...order.slice(index).map(item => item.id));
      break;
    }
    const placement = firstPosition(piece.variants, occupied, {...limits, highest}, direction, deadline);
    if (!placement) {
      unplaced.push(piece.id);
      continue;
    }
    reserve(occupied, placement, limits.gapCells);
    top = Math.max(top, placement.top);
    highest = Math.max(highest, Math.ceil(placement.top / limits.step));
    // Grid pitch is a multiple of 0.25 mm, independent of incoming DXF precision.
    placements.push({id: piece.id, x: limits.margin + placement.x * limits.step,
      y: limits.margin + placement.y * limits.step, angle: placement.variant.angle});
  }
  return {placements, unplaced, usedLength: placements.length ? top + 2 * limits.margin : 0};
}

function tablePosition(piece, position, limits) {
  return {id: piece.id, x: position.y, y: position.x,
    angle: position.variant.angle, ...(piece.mirror ? {mirror:true} : {})};
}

function tableResult(tables, unplaced, margin) {
  const sheets=tables.map(({placements,top})=>({placements,usedLength:top+margin}));
  return {sheets, unplaced, usedLength:sheets.reduce((sum,sheet)=>sum+sheet.usedLength,0),
    unplacedDetails:unplaced.map(id=>({id,reason:'dimensions'}))};
}

// This rectangle-based seed completes independently of the search clock.
// Existing shelves keep a fixed height, so each placed rectangle is separated
// from other shelves along length and from its neighbours across the roll.
function shelfLayout(order, limits) {
  const tables=[], unplaced=[];
  for(const piece of order){
    if(!piece.variants.length){unplaced.push(piece.id);continue;}
    let best=null, growth=Infinity, waste=Infinity;
    for(const table of tables){
      for(const variant of piece.variants){
        for(const shelf of table.shelves){
          const x=shelf.right+limits.gap;
          const available=limits.width-x-variant.width;
          if(variant.height<=shelf.height+EPSILON&&available>=-EPSILON&&(growth>0||available<waste)){
            best={table,shelf,x,y:shelf.y,variant};growth=0;waste=available;
          }
        }
        const y=table.top+limits.gap;
        const added=y+variant.height-table.top;
        if(y+variant.height<=limits.length+EPSILON&&added<growth){
          best={table,x:0,y,variant};growth=added;waste=limits.width-variant.width;
        }
      }
    }
    const shortest=piece.variants.reduce((a,b)=>a.height<=b.height?a:b);
    if(!best||shortest.height+limits.margin<growth-EPSILON){
      const table={placements:[],shelves:[],top:0};
      tables.push(table);
      best={table,x:0,y:0,variant:shortest};
    }
    const {table,x,y,variant}=best;
    if(best.shelf)best.shelf.right=x+variant.width;
    else{
      table.shelves.push({right:x+variant.width,y,height:variant.height});
      table.top=y+variant.height;
    }
    table.placements.push(tablePosition(piece,best,limits));
  }
  return tableResult(tables,unplaced,limits.margin);
}

function orientationKey({id, mirror}) {
  return JSON.stringify([id, Boolean(mirror)]);
}

function compactSingletons(result, byId, limits) {
  const singletons=result.sheets.filter(sheet=>sheet.placements.length===1);
  if(singletons.length<2)return result;
  const order=singletons.map(sheet=>byId.get(orientationKey(sheet.placements[0])))
    .sort((a,b)=>b.longest-a.longest);
  const compact=shelfLayout(order,limits);
  const priorLength=singletons.reduce((length,sheet)=>length+sheet.usedLength,0);
  if(compact.unplaced.length||compact.sheets.length>=singletons.length||
      compact.usedLength>priorLength+EPSILON)return result;
  return {...result,sheets:[...result.sheets.filter(sheet=>sheet.placements.length!==1),...compact.sheets],
    usedLength:result.usedLength-priorLength+compact.usedLength};
}

function winsMultiTable(candidate, current) {
  const difference=compareResults(candidate,current);
  return difference<-EPSILON||(Math.abs(difference)<=EPSILON&&candidate.sheets.length<current.sheets.length);
}

function placeTables(order, limits, direction, deadline, policy) {
  const tables = [], unplaced = [];
  for (const piece of order) {
    if(performance.now()>=deadline)return null;
    if (!piece.variants.length) {
      unplaced.push(piece.id);
      continue;
    }
    let chosen = null, bestCost = Infinity;
    const pieceDeadline = Math.min(deadline, performance.now() + 85);
    for (const table of tables) {
      if (performance.now() >= pieceDeadline) break;
      const highest = Math.ceil(table.top / limits.step);
      const position = firstPosition(piece.variants, table.occupied, {...limits, highest}, direction, pieceDeadline);
      if (!position) continue;
      const growth = Math.max(0, position.top - table.top);
      if (growth < bestCost) {
        chosen = {table, position};
        bestCost = growth;
      }
      if (policy === 'first' || bestCost === 0 || performance.now() >= deadline) break;
    }
    if(performance.now()>=deadline)return null;
    if (!chosen || policy === 'length') {
      const variant = piece.variants.reduce((a,b)=>a.height<=b.height?a:b);
      const x = direction > 0 ? 0 : Math.max(0, Math.floor((limits.width-variant.width)/limits.step+EPSILON));
      const position = {variant,x,y:0,top:variant.height};
      const freshCost = variant.height + limits.margin;
      if (freshCost < bestCost) {
        const table = {occupied: new Map(), placements: [], top: 0};
        tables.push(table);
        chosen = {table, position};
      }
    }
    const {table, position} = chosen;
    reserve(table.occupied, position, limits.gapCells);
    table.top = Math.max(table.top, position.top);
    // Internally the roll runs up the raster. Map back to machine X/Y.
    table.placements.push(tablePosition(piece,{...position,x:position.x*limits.step,y:position.y*limits.step},limits));
  }
  return tableResult(tables,unplaced,limits.margin);
}

function runNesting(input, update) {
  const start = performance.now();
  const {pieces, angles, width, length, margin, gap, effort} = readProblem(input);
  const multiTable = input.mode === 'tables-x';
  const reserved = margin * (multiTable ? 1 : 2);
  const usableWidth = (multiTable ? length : width) - reserved;
  const usableLength = (multiTable ? width : length) - reserved;
  const step = Math.ceil(4 * Math.max(0.5, Math.sqrt(usableWidth * usableLength / 2000000),
    Math.max(usableWidth, usableLength) / 2000, gap / 16)) / 4;
  const deadline = start + effort * 1000;
  const limits = {width: usableWidth, length: usableLength, margin, gap, step, gapCells: Math.ceil(gap / step)};
  const order = [];
  if(multiTable)update({type:'search',phase:'outline'});
  for (const piece of pieces) {
    let area = 0;
    for (let i = 0; i < piece.outline.length; i++) {
      const [x, y] = piece.outline[i], [a, b] = piece.outline[(i + 1) % piece.outline.length];
      area += x * b - y * a;
    }
    const orientations = (multiTable && input.mirrorCopies !== false && piece.quantity > 1 ? [false, true] : [false]).map(mirror => {
      const variants = angles.map(angle => ({...rotatedOutline(piece.outline, angle, multiTable, mirror), angle}))
        .filter(variant => fits(variant, usableWidth, usableLength));
      const longest = variants[0] ? Math.max(variants[0].width, variants[0].height) : 0;
      const square = variants[0] ? variants[0].width * variants[0].height : 0;
      return {id: piece.id, mirror, variants, area: Math.abs(area), longest, square};
    });
    for (let i = 0; i < piece.quantity; i++) order.push(orientations[i % orientations.length]);
  }
  let best = {placements:[], unplaced:order.map(piece=>piece.id), usedLength:0};
  if(multiTable){
    const byHeight=[...order].sort((a,b)=>b.longest-a.longest);
    best=shelfLayout(byHeight,limits);
    update({type:'progress',...best,elapsed:performance.now()-start,step,attempt:0});
    if(performance.now()<deadline){
      const byArea=[...order].sort((a,b)=>b.area-a.area);
      const alternate=shelfLayout(byArea,limits);
      if(winsMultiTable(alternate,best)){
        best=alternate;
        update({type:'progress',...best,elapsed:performance.now()-start,step,attempt:0});
      }
    }
  }
  const masks=new Map(), variations=[...new Set(order)];
  let lastReport=0;
  for(const [index,piece] of variations.entries()){
    if(multiTable&&(index===0||performance.now()-lastReport>=180)){
      update({type:'search',phase:'grid',done:index,total:variations.length});
      lastReport=performance.now();
    }
    const variants=piece.variants.map(variant=>rasterize(variant,step,deadline));
    if(variants.some(variant=>variant===null)){
      return {type:'result',...best,elapsed:performance.now()-start,step,attempt:0};
    }
    masks.set(piece,variants);
  }
  for(const [piece,variants] of masks)piece.variants=variants;
  const byId=new Map(order.map(piece=>[orientationKey(piece),piece]));
  let seed = 85423;
  const random = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  let attempt = 0;
  for (; attempt < 64 && performance.now() < deadline; attempt++) {
    if(multiTable&&(attempt===0||performance.now()-lastReport>=180)){
      update({type:'search',phase:'search',attempt:attempt+1});
      lastReport=performance.now();
    }
    const metric = ['area', 'longest', 'square'][Math.floor(attempt / 2) % 3];
    const priority = order.map(piece => ({piece, score: piece[metric] * (attempt < 6 ? 1 : 0.65 + random() * 0.7)}));
    priority.sort((a, b) => b.score - a.score);
    const sorted = priority.map(entry => entry.piece), direction = attempt % 2 ? -1 : 1;
    const policy = ['first', 'best', 'length'][attempt % 3];
    let result = multiTable ? placeTables(sorted, limits, direction, deadline, policy)
      : placePieces(sorted, limits, direction, deadline);
    if(!result)break;
    if(multiTable)result=compactSingletons(result,byId,limits);
    if(multiTable?winsMultiTable(result,best):compareResults(result,best)<-EPSILON){
      best = result;
      update({type: 'progress', ...best, elapsed: performance.now() - start, step, attempt: attempt + 1});
    }
  }
  return {type: 'result', ...best, elapsed: performance.now() - start, step, attempt};
}

self.onmessage = ({data}) => {
  try {
    self.postMessage(runNesting(data, update => self.postMessage(update)));
  } catch (error) {
    self.postMessage({type: 'error', message: error.message});
  }
};

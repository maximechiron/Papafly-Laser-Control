'use strict';

const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');

const html=fs.readFileSync(require.resolve('./nesting.html'),'utf8');
const elements=Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(([,id])=>[id,{
  value:'',add(){},replaceChildren(){},querySelectorAll:()=>[],addEventListener(){},
  getContext:()=>({}),classList:{toggle(){}},checkValidity:()=>true
}]));
for(const [id,value] of Object.entries({width:100,length:100,margin:5,gap:5})){
  elements[id].value=String(value);elements[id].valueAsNumber=value;
}
elements.angles.value='0,180';elements.effort.value='2';

const workers=[];
class Worker {
  constructor(){workers.push(this);}
  postMessage(data){this.job=data;}
  terminate(){}
  result(placements,unplaced){this.onmessage({data:{type:'result',placements,unplaced}});}
}
class Path2D {moveTo(){} lineTo(){} closePath(){}}
class Option {constructor(text,value){Object.assign(this,{text,value});}}
const app=vm.createContext({
  document:{documentElement:{dataset:{}},getElementById:id=>elements[id],addEventListener(){}},
  localStorage:{getItem:()=>null},requestAnimationFrame(){},Worker,Path2D,Option,
  fetch:async()=>({ok:true,json:async()=>({materials:[]})})
});
vm.runInContext(fs.readFileSync(require.resolve('./nesting.js'),'utf8'),app);
vm.runInContext(`
  const testPieces = ['p1','p2','p3'].map((id,i)=>({
    id,label:id,origin:[i*20,0],outline:[[0,0],[10,0],[10,10],[0,10],[0,0]],marks:[]
  }));
  model={pieces:testPieces};
  piecesById=new Map(testPieces.map(p=>[p.id,p]));
  quantities=new Map(testPieces.map(p=>[p.id,1]));
  assignments=new Map([['p1','Spi'],['p2','Spi'],['p3','Ripstop']]);
  $('run').onclick();
`,app);
assert.equal(workers.length,1);
assert.deepEqual(Array.from(workers[0].job.pieces,p=>p.id),['p1','p2']);
workers[0].result([{id:'p1',x:5,y:5,angle:0}],['p2']);
assert.deepEqual(Array.from(workers[1].job.pieces,p=>p.id),['p2']);
workers[1].result([{id:'p2',x:5,y:5,angle:0}],[]);
assert.deepEqual(Array.from(workers[2].job.pieces,p=>p.id),['p3']);
workers[2].result([{id:'p3',x:5,y:5,angle:0}],[]);
assert.equal(vm.runInContext('JSON.stringify(sheets.map(s=>[s.material,s.number]))',app),
  '[["Spi",1],["Spi",2],["Ripstop",1]]');
assert.equal(vm.runInContext('unplaced.length',app),0);
assert.equal(elements['plot-title'].textContent,'Planche 1 · Spi');
console.log('Nesting : matières séparées et planches successives vérifiées.');

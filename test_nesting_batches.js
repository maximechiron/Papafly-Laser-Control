'use strict';

const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');

const html=fs.readFileSync(require.resolve('./nesting.html'),'utf8');
const elements=Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(([,id])=>[id,{
  value:'',dataset:{},add(){},replaceChildren(){},querySelectorAll:()=>[],addEventListener(){},setAttribute(){},focus(){},
  getBoundingClientRect:()=>({left:0,top:0}),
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
  result(sheets,unplaced){this.onmessage({data:{type:'result',sheets,unplaced,usedLength:30}});}
}
class Path2D {moveTo(){} lineTo(){} closePath(){}}
class Option {constructor(text,value){Object.assign(this,{text,value});}}
const app=vm.createContext({
  document:{createElement:()=>({append(){}}),documentElement:{dataset:{}},getElementById:id=>elements[id],addEventListener(){}},
  localStorage:{getItem:()=>null},requestAnimationFrame(){},Worker,Path2D,Option,
  performance:{now:()=>200},setInterval:()=>1,clearInterval(){},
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
assert.equal(workers[0].job.mode,'tables-x');
assert.deepEqual(Array.from(workers[0].job.pieces,p=>p.id),['p1','p2']);
workers[0].onmessage({data:{type:'search',phase:'grid',done:1,total:2}});
assert.match(elements['search-details'].textContent,/1 \/ 2 variantes/);
workers[0].onmessage({data:{type:'progress',sheets:[
  {placements:[{id:'p1',x:5,y:5,angle:0}]},
  {placements:[{id:'p2',x:5,y:40,angle:0}]}
],usedLength:40,attempt:1}});
assert.equal(vm.runInContext('displayedSheets().length',app),2);
assert.match(elements['search-details'].textContent,/Essai 1/);
workers[0].result([
  {placements:[{id:'p1',x:5,y:5,angle:0}]},
  {placements:[{id:'p2',x:5,y:40,angle:0}]}
],[]);
assert.deepEqual(Array.from(workers[1].job.pieces,p=>p.id),['p3']);
workers[1].result([{placements:[{id:'p3',x:15,y:60,angle:0}]}],[]);
assert.equal(vm.runInContext('JSON.stringify(sheets.map(s=>[s.material,s.number]))',app),
  '[["Spi",1],["Spi",2],["Ripstop",1]]');
assert.equal(vm.runInContext('unplaced.length',app),0);
assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(sheetTiles().map(t=>[t.width,t.height]))',app)),
  [[20,100],[20,100],[30,100]]);
assert.equal(elements['plot-title'].textContent,'Toutes les planches');
vm.runInContext('showSheet(1); setPointerMode("pan")',app);
const event={clientX:10,clientY:20,button:0,pointerId:1,shiftKey:false};
elements.preview.setPointerCapture=()=>{};
elements.preview.getContext().save=()=>{};
vm.runInContext('Object.assign(ctx,{save(){},restore(){},resetTransform(){},isPointInPath(){return true;}})',app);
elements.preview.onpointerdown(event);
elements.preview.onpointermove({...event,clientX:50,clientY:31});
elements.preview.onpointerup(event);
assert.equal(vm.runInContext('view.x',app),40);
assert.equal(vm.runInContext('view.y',app),11);
vm.runInContext('setPointerMode("direct")',app);
elements.preview.onpointerdown(event);
elements.preview.onpointermove({...event,clientX:20,clientY:30});
elements.preview.onpointerup(event);
assert.equal(vm.runInContext('placements[0].x',app),15);
assert.equal(vm.runInContext('placements[0].y',app),30);
vm.runInContext('showOverview(); setPointerMode("lasso"); view.x=0; view.y=0;',app);
elements.preview.onpointerdown({...event,clientX:-1,clientY:1});
elements.preview.onpointermove({...event,clientX:32,clientY:-11});
elements.preview.onpointerup({...event,clientX:32,clientY:-11});
assert.equal(vm.runInContext('JSON.stringify([...overviewSelection])',app),'["p1","p2"]');
elements['quantity-p1']={value:1};
elements['quantity-p2']={value:1};
elements['assign-material'].value='profile:Ripstop';
Object.assign(elements['assign-quantity'],{value:'3',valueAsNumber:3,reportValidity:()=>true});
elements['assign-selected'].onclick();
assert.equal(vm.runInContext('quantities.get("p1")',app),3);
assert.equal(vm.runInContext('quantities.get("p2")',app),3);
assert.equal(vm.runInContext('quantities.get("p3")',app),1);
assert.equal(vm.runInContext('assignments.get("p1")',app),'Ripstop');
assert.equal(vm.runInContext('assignments.get("p2")',app),'Ripstop');
assert.equal(vm.runInContext('JSON.stringify(finishPath(25,100,"roll"))',app),'[[25,0],[25,100]]');
assert.equal(vm.runInContext('JSON.stringify(finishPath(25,100,"frame"))',app),
  '[[0,0],[25,0],[25,100],[0,100],[0,0]]');
assert.match(html,/<option value="0,90,180,270" selected>/);
assert.match(html,/<option value="roll" selected>/);
vm.runInContext(`
  piecesById.set('asym',{id:'asym',outline:[[0,0],[8,0],[1,6],[0,0]],
    marks:[{layer:'MARK_LASER',points:[[1,1]]}]});
`,app);
assert.equal(vm.runInContext('JSON.stringify(geometry("asym",0,true).points)',app),'[[8,0],[0,0],[7,6],[8,0]]');
assert.equal(vm.runInContext('JSON.stringify(geometry("asym",90,true).marks[0].points)',app),'[[5,7]]');
elements['exclude-selection'].onclick();
assert.equal(vm.runInContext('quantities.get("p1")',app),0);
assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(activeSourcePlacements().map(p=>p.id))',app)),['p3']);
elements['restore-exclusion'].onclick();
assert.equal(vm.runInContext('quantities.get("p1")',app),3);
assert.equal(vm.runInContext('quantities.get("p2")',app),3);
console.log('Nesting : matières séparées, consommation sur X, glisser, rectangle et quantités groupées vérifiés.');

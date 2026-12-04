'use strict';

const $ = id => document.getElementById(id);
const canvas = $('preview');
const ctx = canvas.getContext('2d');
const view = {scale:1, x:0, y:0, width:0, height:0};
const settingIds = ['width','length','margin','gap','angles','effort'];
const geometryIds = settingIds.slice(0,5);
const storageKey = 'papafly:nesting-roll:v1';
let model = null, source = null, piecesById = new Map(), quantities = new Map();
let selectedLayers = new Set(), layerInputs = new Map();
let placements = [], unplaced = [], selected = -1, previous = null;
let worker = null, dragging = null, busy = false, importSequence = 0, activeUpload = null;
const shapeCache = new Map();
let profiles=[], assignments=new Map(), overviewSelection=new Set();
let sheets=[], sheetIndex=-1, overviewMode=true, batch=null, exportMaterial=null;

async function post(path, body, asBinary=false) {
  const response = await fetch(path, {method:'POST', headers:{'X-Papafly-Request':'1'}, body});
  if (!response.ok) {
    const failure = await response.json().catch(()=>({}));
    throw new Error(failure.error || 'La demande a échoué.');
  }
  return asBinary ? response.blob() : response.json();
}
function row(tag, className='', text='') {
  const element=document.createElement(tag);
  element.className=className;
  element.textContent=text;
  return element;
}
function status(id, message, error=false) {
  const element=$(id);
  element.textContent=message;
  element.classList.toggle('error',error);
}
function options() {
  const n=id=>$(id).valueAsNumber;
  return {width:n('width'),length:n('length'),margin:n('margin'),gap:n('gap'),
    angles:$('angles').value.split(',').map(Number),effort:Number($('effort').value)};
}
function validOptions(show=false) {
  for(const id of ['width','length','margin','gap']){
    if(!$(id).checkValidity()){
      if(show)$(id).reportValidity();
      return false;
    }
  }
  const {width,length,margin}=options();
  if(width<=2*margin||length<=2*margin){
    if(show)status('run-status','La marge doit laisser une zone utilisable sur le rouleau.',true);
    return false;
  }
  return true;
}
function totalCopies(){
  return [...quantities.values()].reduce((total,quantity)=>total+quantity,0);
}
function updateButtons(){
  $('run').disabled=busy||Boolean(worker)||!model||!totalCopies()||!validOptions();
  $('cancel').disabled=!worker;
  $('rotate').disabled=busy||Boolean(worker)||overviewMode||selected<0||options().angles.length<2;
  $('export').disabled=$('prepare').disabled=busy||Boolean(worker)||overviewMode||sheetIndex<0||!placements.length||!validOptions();
  $('overview').disabled=!model||Boolean(worker);
  $('sheet').disabled=Boolean(worker)||busy;
  $('assign-selected').disabled=busy||Boolean(worker)||!overviewSelection.size;
  $('select-shapes').disabled=busy||Boolean(worker)||!model;
  for(const id of [...settingIds,'source-file','all-pieces','no-pieces','use-table'])$(id).disabled=busy||Boolean(worker);
  for(const input of $('pieces').querySelectorAll('input'))input.disabled=busy||Boolean(worker);
}
function outlinePath(points) {
  const path = new Path2D();
  path.moveTo(...points[0]);
  for (const point of points.slice(1))path.lineTo(...point);
  path.closePath();
  return path;
}
function geometry(id, angle) {
  const key=id+':'+angle;
  if(shapeCache.has(key))return shapeCache.get(key);
  const piece=piecesById.get(id);
  const rotate=([x,y])=>angle===90?[-y,x]:angle===180?[-x,-y]:angle===270?[y,-x]:[x,y];
  const rotated=piece.outline.map(rotate);
  const least=[Infinity,Infinity], greatest=[-Infinity,-Infinity];
  for(const point of rotated)for(let axis=0;axis<2;axis++){
    least[axis]=Math.min(least[axis],point[axis]);
    greatest[axis]=Math.max(greatest[axis],point[axis]);
  }
  const local=([x,y])=>[x-least[0],y-least[1]];
  const shape={path:outlinePath(rotated.map(local)),width:greatest[0]-least[0],height:greatest[1]-least[1],
    marks:(piece.marks||[]).map(mark=>({layer:mark.layer,points:mark.points.map(point=>local(rotate(point)))}))};
  shapeCache.set(key,shape);
  return shape;
}
function drawThumb(item, piece){
  const draw=item.getContext('2d'), shape=geometry(piece.id,0);
  const scale=Math.min(34/Math.max(1,shape.width),24/Math.max(1,shape.height));
  draw.translate((40-shape.width*scale)/2,(30+shape.height*scale)/2);
  draw.scale(scale,-scale);draw.fillStyle='#779f82';draw.fill(shape.path);
}
function rebuildSelection(){
  $('pieces').replaceChildren();
  $('layers').replaceChildren();layerInputs=new Map();
  for(const piece of model.pieces){
    const wrapper=row('div','piece'), icon=document.createElement('canvas'), name=row('button','',piece.label);
    icon.width=40;icon.height=30;icon.setAttribute('aria-hidden','true');
    const input=document.createElement('input');
    input.type='number';input.min=0;input.max=99;input.step=1;input.value=quantities.get(piece.id);
    input.id='quantity-'+piece.id;input.setAttribute('aria-label','Quantité de '+piece.label);
    wrapper.dataset.piece=piece.id;
    name.type='button';
    name.onclick=event=>selectSourcePiece(piece.id,event.shiftKey);
    name.append(row('small','',assignments.get(piece.id)||'Sans profil'));
    input.onchange=()=>{
      quantities.set(piece.id,input.checkValidity()?input.valueAsNumber:0);
      clearLayout();
    };
    wrapper.append(icon,name,input);$('pieces').append(wrapper);drawThumb(icon,piece);
  }
  const outline=row('p','compact','CUT_OUTLINE · contour de toutes les pièces');
  $('layers').append(outline);
  let outside=0;
  for(const layer of model.layers){
    if(layer.name==='CUT_OUTLINE')continue;
    outside+=layer.unassigned||0;
    const label=row('label','layer'), input=document.createElement('input');
    input.type='checkbox';input.checked=selectedLayers.has(layer.name);
    input.disabled=!(layer.count>(layer.unassigned||0));
    input.onchange=()=>{
      if(input.checked)selectedLayers.add(layer.name);
      else selectedLayers.delete(layer.name);
      draw();
    };
    layerInputs.set(layer.name,input);
    label.append(input,row('span','',layer.name),row('span','compact',String(layer.count-(layer.unassigned||0))));
    $('layers').append(label);
  }
  $('layer-note').textContent=outside
    ?outside+' éléments hors des pièces ou de référence restent hors placement.'
    :'Les calques sélectionnés suivent les pièces.';
  $('selection').hidden=false;
  displaySelection();
}
function displaySelection(){
  for(const item of $('pieces').querySelectorAll('[data-piece]')){
    item.dataset.selected=String(overviewSelection.has(item.dataset.piece));
    item.querySelector('small').textContent=assignments.get(item.dataset.piece)||'Sans profil';
  }
  $('material-assign-status').textContent=overviewSelection.size+' sélectionnée(s)';
  updateButtons();
}
function selectSourcePiece(id, extend){
  if(worker||busy)return;
  if(!extend)overviewSelection.clear();
  if(id){
    if(overviewSelection.has(id))overviewSelection.delete(id);
    else overviewSelection.add(id);
  }
  if(!overviewMode)showOverview();
  else{displaySelection();draw();}
}
function sourcePlacements(){
  return (model?.pieces||[]).map(piece=>({id:piece.id,x:piece.origin?.[0]??0,y:piece.origin?.[1]??0,angle:0}));
}
function colorFor(id){
  const color=profiles.find(profile=>profile.name===assignments.get(id))?.color;
  return /^#[a-f0-9]{6}$/i.test(color||'')?color:'#7eb58c';
}
function showOverview(){
  overviewMode=true;selected=-1;dragging=null;
  $('plot-title').textContent='Patron complet';
  $('plot-help').textContent='Clique sur une pièce · Maj + clic pour en sélectionner plusieurs';
  $('sheet').value='';
  $('sheet-material').textContent='';
  displaySelection();updateMetrics();fit();
}
$('overview').onclick=showOverview;
$('select-shapes').onclick=()=>{
  overviewSelection=new Set([...quantities].filter(([,quantity])=>quantity>0).map(([id])=>id));
  showOverview();
};
$('assign-selected').onclick=()=>{
  const material=$('assign-material').value;
  for(const id of overviewSelection)assignments.set(id,material);
  clearLayout();
  displaySelection();
};
async function loadProfiles(){
  try{
    const response=await fetch('/api/settings');
    if(!response.ok)throw new Error('Profils matière indisponibles.');
    const data=await response.json();
    profiles=data.materials||[];
    for(const entry of profiles)$('assign-material').add(new Option(entry.name,entry.name));
  }catch(error){status('material-assign-status',error.message,true);}
}
function usedLength(){
  if(!placements.length)return 0;
  return Math.max(...placements.map(p=>p.y+geometry(p.id,p.angle).height))+options().margin;
}
function updateMetrics(){
  const length=usedLength();
  $('metrics').textContent=overviewMode?(model?model.pieces.length+' pièces · '+totalCopies()+' copies actives':'Aucun patron importé'):placements.length
    ?placements.length+' placées · '+unplaced.length+' restantes · '+length.toFixed(1)+' mm de tissu'
    :'Aucune pièce placée';
  showRemaining();
}
function showRemaining(){
  $('remaining').hidden=Boolean(worker)||!unplaced.length;
  const counts=new Map();
  for(const item of unplaced){
    const id=typeof item==='string'?item:item.id;
    counts.set(id,(counts.get(id)||0)+1);
  }
  $('remaining-list').textContent='Hors planches : '+[...counts].map(([id,count])=>
    (piecesById.get(id)?.label||id)+(count>1?' × '+count:'')).join(' · ');
}
function showSheet(index){
  const sheet=sheets[index];
  if(!sheet){showOverview();return;}
  sheetIndex=index;overviewMode=false;selected=-1;dragging=null;previous=null;
  placements=sheet.placements;
  $('sheet').value=String(index);
  $('plot-title').textContent='Planche '+sheet.number+' · '+(sheet.material||'Sans profil');
  $('plot-help').textContent='Glisse une pièce pour la déplacer · Molette pour zoomer';
  $('sheet-material').textContent=sheet.material||'Sans profil matière';
  $('open-prepared').hidden=true;
  if(exportMaterial!==sheet.material){
    const profile=profiles.find(entry=>entry.name===sheet.material);
    $('cut-feed').value=profile?.feed??'';
    $('cut-power').value=profile?.power_cap??'';
    $('travel').value=profile?.travel??3000;
    exportMaterial=sheet.material;
  }
  updateMetrics();fit();updateButtons();
}
function listSheets(){
  const select=$('sheet');
  select.replaceChildren(new Option('Choisir une planche',''));
  sheets.forEach(({material,number,placements},index)=>{
    select.add(new Option((material||'Sans profil')+' · '+number+' · '+placements.length+' pièces',String(index)));
  });
  $('sheet-control').hidden=!sheets.length;
  const usage=new Map(), margin=options().margin;
  for(const sheet of sheets){
    const length=Math.max(...sheet.placements.map(p=>p.y+geometry(p.id,p.angle).height))+margin;
    usage.set(sheet.material,(usage.get(sheet.material)||0)+length);
  }
  $('material-usage').textContent=[...usage].map(([material,length])=>
    (material||'Sans profil')+' : '+(length/1000).toLocaleString('fr-FR',{maximumFractionDigits:2})+' m').join(' · ');

}
$('sheet').onchange=()=>{if($('sheet').value==='')showOverview();else showSheet(Number($('sheet').value));};
function fit(){
  if(!view.width)return;
  if(overviewMode&&model?.pieces.length){
    const items=sourcePlacements();
    const x0=Math.min(...items.map(p=>p.x)), y0=Math.min(...items.map(p=>p.y));
    const dx=Math.max(...items.map(p=>p.x+geometry(p.id,0).width))-x0;
    const dy=Math.max(...items.map(p=>p.y+geometry(p.id,0).height))-y0;
    view.scale=Math.min(Math.max(1,view.width-36)/Math.max(1,dx),Math.max(1,view.height-36)/Math.max(1,dy));
    view.x=(view.width-dx*view.scale)/2-x0*view.scale;
    view.y=(view.height+dy*view.scale)/2+y0*view.scale;
    draw();
    return;
  }
  const {width,length}=options();
  const rollWidth=Number.isFinite(width)&&width>0?width:1930;
  const rollLength=Number.isFinite(length)&&length>0?length:1575;
  const extent=Math.max(rollWidth*.32,Math.min(rollLength,usedLength()||rollLength));
  view.scale=Math.min(Math.max(1,view.width-36)/rollWidth,Math.max(1,view.height-36)/extent);
  view.x=(view.width-rollWidth*view.scale)/2;
  view.y=(view.height+extent*view.scale)/2;
  draw();
}
function draw(){
  if(!view.width)return;
  ctx.clearRect(0,0,view.width,view.height);
  if(!overviewMode&&!validOptions())return;
  const {width,length,margin}=options();
  ctx.save();
  ctx.translate(view.x,view.y);ctx.scale(view.scale,-view.scale);
  if(!overviewMode){
  ctx.fillStyle='#182722';ctx.fillRect(0,0,width,length);
  ctx.strokeStyle='#637c70';ctx.lineWidth=1/view.scale;ctx.strokeRect(0,0,width,length);
  ctx.strokeStyle='#40594f';ctx.setLineDash([5/view.scale,4/view.scale]);
  ctx.strokeRect(margin,margin,width-2*margin,length-2*margin);ctx.setLineDash([]);
  }
  const displayed=overviewMode?sourcePlacements():placements;
  for(const [index, placement] of displayed.entries()){
    const shape=geometry(placement.id,placement.angle);
    ctx.save();ctx.translate(placement.x,placement.y);
    const active=overviewMode?overviewSelection.has(placement.id):index===selected;
    const color=colorFor(placement.id);
    const inactive=overviewMode&&!(quantities.get(placement.id)>0);
    ctx.globalAlpha=active ? .85 : inactive ? .18 : .44;
    ctx.fillStyle=color;ctx.fill(shape.path);ctx.globalAlpha=1;
    ctx.strokeStyle=active?'#e4ffdf':color;ctx.lineWidth=(active?2:1)/view.scale;
    ctx.stroke(shape.path);
    ctx.strokeStyle='#e2bc83';ctx.fillStyle='#e2bc83';ctx.lineWidth=1/view.scale;
    for(const mark of shape.marks){
      if(!selectedLayers.has(mark.layer)||!mark.points.length)continue;
      ctx.beginPath();
      if(mark.points.length===1){
        ctx.arc(...mark.points[0],1.3/view.scale,0,Math.PI*2);ctx.fill();
      }else{
        ctx.moveTo(...mark.points[0]);
        for(const point of mark.points.slice(1))ctx.lineTo(...point);
        ctx.stroke();
      }
    }
    ctx.restore();
  }
  ctx.restore();
}
function resize(){
  const {width,height}=canvas.getBoundingClientRect();
  const ratio=Math.min(2,window.devicePixelRatio||1);
  view.width=width;view.height=height;
  canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
  ctx.setTransform(ratio,0,0,ratio,0,0);fit();
}
function clearLayout(){
  sheets=[];sheetIndex=-1;placements=[];unplaced=[];selected=-1;previous=null;overviewMode=true;
  listSheets();showOverview();
  status('run-status',model?'Lance l’optimisation pour placer la sélection.':'');
  status('export-status','');$('open-prepared').hidden=true;updateMetrics();fit();updateButtons();
}
function readBase64(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(String(reader.result).split(',',2)[1]);
    reader.onerror=()=>reject(reader.error);
    reader.readAsDataURL(file);
  });
}
function uploadDXF(file, report) {
  const request=new XMLHttpRequest();
  request.open('POST','/api/nesting-import');
  request.setRequestHeader('X-Papafly-Request','1');
  request.responseType='json';
  request.timeout=90000;
  request.upload.onprogress=event=>{
    if(event.lengthComputable&&event.total)report(Math.round(100*event.loaded/event.total));
  };
  request.upload.onload=()=>report(null);
  const completed=new Promise((resolve,reject)=>{
    request.onload=()=>{
      if(request.status===200&&Array.isArray(request.response?.pieces)&&Array.isArray(request.response?.layers)){
        resolve(request.response);
      }else{
        reject(new Error(request.response?.error||'Le Pi n’a pas renvoyé un résultat d’import valide.'));
      }
    };
    request.onerror=()=>reject(new Error('Connexion au Pi interrompue pendant l’import.'));
    request.ontimeout=()=>reject(new Error('Le Pi n’a pas terminé l’import dans le délai prévu.'));
    request.onabort=()=>reject(new Error('Import annulé.'));
  });
  return {request,completed};
}
function importProgress(value){
  const progress=$('source-meter');
  if(value===null)progress.removeAttribute('value');
  else progress.value=value;
  $('source-percent').textContent=value===null?'':value+' %';
}
$('source-file').onchange=async()=>{
  const file=$('source-file').files[0];
  const sequence=++importSequence;
  if(activeUpload)activeUpload.abort();
  activeUpload=null;
  model=null;source=null;piecesById.clear();shapeCache.clear();assignments=new Map();overviewSelection=new Set();
  $('source-progress').hidden=true;$('selection').hidden=true;clearLayout();
  if(!file){
    status('source-status','L’import démarre dès que tu choisis un DXF.');
    return;
  }
  if(file.size>8*1024*1024){
    status('source-status','Le DXF ne doit pas dépasser 8 Mio.',true);
    return;
  }
  $('source-progress').hidden=false;
  importProgress(0);
  status('source-status','Envoi de '+file.name+' au Pi…');
  try{
    const {request,completed}=uploadDXF(file,value=>{
      if(sequence!==importSequence)return;
      importProgress(value);
      if(value===null)status('source-status','Analyse des calques et des contours de '+file.name+'…');
    });
    activeUpload=request;
    request.send(file);
    const parsed=await completed;
    if(sequence!==importSequence)return;
    model=parsed;source=file;piecesById=new Map(model.pieces.map(piece=>[piece.id,piece]));
    quantities=new Map(model.pieces.map(piece=>[piece.id,1]));
    selectedLayers=new Set(model.layers.filter(layer=>layer.name==='CUT_INNER').map(layer=>layer.name));
    rebuildSelection();
    importProgress(100);
    status('source-status',file.name+' importé · '+model.pieces.length+' pièces');
    clearLayout();
  }catch(error){
    if(sequence===importSequence){
      $('source-progress').hidden=true;
      status('source-status',error.message,true);
    }
  }finally{if(sequence===importSequence)activeUpload=null;}
};
for(const [id,value] of [['all-pieces',1],['no-pieces',0]]){
  $(id).onclick=()=>{
    for(const piece of model.pieces){
      quantities.set(piece.id,value);$('quantity-'+piece.id).value=value;
    }
    clearLayout();
  };
}
try{
  const saved=JSON.parse(localStorage.getItem(storageKey)||'{}');
  for(const id of settingIds)if(typeof saved[id]==='string'){
    const initial=$(id).value;$(id).value=saved[id];
    if(!$(id).value||!$(id).checkValidity())$(id).value=initial;
  }
}catch(error){}
for(const id of settingIds)$(id).onchange=()=>{
  try{localStorage.setItem(storageKey,JSON.stringify(Object.fromEntries(settingIds.map(key=>[key,$(key).value]))));}
  catch(error){}
  if(geometryIds.includes(id))clearLayout();
};
$('use-table').onclick=async()=>{
  busy=true;updateButtons();
  try{
    const response=await fetch('/api/settings');
    if(!response.ok)throw new Error('Dimensions de la table indisponibles.');
    const {table}=await response.json();
    $('width').value=table.x;$('length').value=table.y;
    $('width').onchange();
  }catch(error){status('run-status',error.message,true);}
  finally{busy=false;updateButtons();}
};
function piecesRemaining(ids){
  const counts=new Map();
  for(const id of ids)counts.set(id,(counts.get(id)||0)+1);
  return [...counts].map(([id,quantity])=>({id,outline:piecesById.get(id).outline,quantity}));
}
function taskIds(task){
  return task.pieces.flatMap(piece=>Array(piece.quantity).fill(piece.id));
}
$('run').onclick=()=>{
  if(!validOptions(true)||!model||!totalCopies())return;
  if(totalCopies()>500){
    status('run-status','Prépare jusqu’à 500 copies par optimisation.',true);return;
  }
  const byMaterial=new Map();
  for(const piece of model.pieces){
    const quantity=quantities.get(piece.id);
    if(!(quantity>0))continue;
    const material=assignments.get(piece.id)||'';
    if(!byMaterial.has(material))byMaterial.set(material,[]);
    byMaterial.get(material).push({id:piece.id,outline:piece.outline,quantity});
  }
  sheets=[];sheetIndex=-1;selected=-1;previous=null;placements=[];overviewMode=false;unplaced=[];
  batch={queue:[...byMaterial].map(([material,pieces])=>({material,pieces,number:1})),
    current:null,best:null,missed:[],options:options()};
  listSheets();runNextSheet();
};
function runNextSheet(){
  if(!batch.queue.length){
    finishBatch('');return;
  }
  const task=batch.current=batch.queue.shift();
  batch.best=null;placements=[];
  try{worker=new Worker('/nesting-worker.js');}
  catch(error){finishBatch(error.message);return;}
  const running=worker;
  const title=(task.material||'Sans profil')+' · planche '+task.number;
  $('plot-title').textContent=title;
  $('plot-help').textContent='Recherche du placement dans le navigateur';
  status('run-status','Optimisation · '+title+'…');updateButtons();updateMetrics();
  running.onmessage=({data})=>{
    if(worker!==running)return;
    if(data.type==='error'){finishBatch(data.message);return;}
    if(data.type!=='progress'&&data.type!=='result')return;
    if(Array.isArray(data.placements)){
      batch.best=data;placements=data.placements;updateMetrics();fit();
    }
    if(data.type==='result'){
      worker.terminate();worker=null;
      if(data.placements.length){
        sheets.push({...task,placements:data.placements});
        if(data.unplaced.length)batch.queue.unshift({material:task.material,number:task.number+1,pieces:piecesRemaining(data.unplaced)});
      }else{
        batch.missed.push(...data.unplaced);
      }
      batch.current=null;batch.best=null;
      runNextSheet();
    }
  };
  running.onerror=event=>finishBatch(event.message||'Le moteur de placement a été interrompu.');
  running.postMessage({...batch.options,pieces:task.pieces});
}
function finishBatch(error, stopped=false){
  if(worker){worker.terminate();worker=null;}
  const {current,best,queue,missed}=batch;
  if(current&&best?.placements.length)sheets.push({...current,placements:best.placements});
  unplaced=[...missed,...queue.flatMap(taskIds),...(current?(best?.unplaced??taskIds(current)):[])];
  batch=null;
  listSheets();
  if(sheets.length)showSheet(0);
  else{placements=[];sheetIndex=-1;showOverview();}
  const summary=sheets.length
    ?sheets.length+' planche(s) · '+sheets.reduce((total,sheet)=>total+sheet.placements.length,0)+' pièces placées'
    :'Aucune pièce placée';
  status('run-status',error||((stopped?'Recherche arrêtée · ':'')+summary+(unplaced.length?' · '+unplaced.length+' hors planches':'')),Boolean(error));
  showRemaining();updateButtons();
}
$('cancel').onclick=()=>{if(batch)finishBatch('',true);};
$('fit').onclick=fit;
function pointerWorldPosition(event){
  const bounds=canvas.getBoundingClientRect();
  return [(event.clientX-bounds.left-view.x)/view.scale,(view.y-event.clientY+bounds.top)/view.scale];
}
function withinRoll(p, shape){
  const {width,length,margin}=options();
  return shape.width<=width-2*margin&&shape.height<=length-2*margin&&
    p.x>=margin-1e-8&&p.y>=margin-1e-8&&p.x+shape.width<=width-margin+1e-8&&p.y+shape.height<=length-margin+1e-8;
}
canvas.onpointerdown=event=>{
  if(worker||busy||event.button!==0)return;
  const [x,y]=pointerWorldPosition(event);
  selected=-1;
  const displayed=overviewMode?sourcePlacements():placements;
  for(let i=displayed.length-1;i>=0;i--){
    const p=displayed[i], shape=geometry(p.id,p.angle);
    ctx.save();ctx.resetTransform();
    const hit=ctx.isPointInPath(shape.path,x-p.x,y-p.y);
    ctx.restore();
    if(hit){selected=i;break;}
  }
  if(overviewMode){selectSourcePiece(displayed[selected]?.id,event.shiftKey);return;}
  if(selected>=0){
    const p=placements[selected];
    dragging={index:selected,dx:x-p.x,dy:y-p.y,before:{...p}};
    canvas.setPointerCapture(event.pointerId);
  }
  updateButtons();draw();
};
canvas.onpointermove=event=>{
  if(!dragging)return;
  const [x,y]=location(event), p=placements[dragging.index], shape=geometry(p.id,p.angle);
  const {width,length,margin}=options();
  p.x=Math.min(width-margin-shape.width,Math.max(margin,Math.round((x-dragging.dx)*10)/10));
  p.y=Math.min(length-margin-shape.height,Math.max(margin,Math.round((y-dragging.dy)*10)/10));
  updateMetrics();draw();
};
canvas.onpointerup=()=>{
  if(!dragging)return;
  previous={index:dragging.index,placement:dragging.before};
  dragging=null;
  status('export-status','Les recouvrements et l’écart seront revérifiés avant l’export.');
};
canvas.onpointercancel=()=>{
  if(!dragging)return;
  placements[dragging.index]=dragging.before;dragging=null;updateMetrics();draw();
};
$('rotate').onclick=()=>{
  if(selected<0||worker||busy)return;
  const angles=options().angles, current=placements[selected];
  const angle=angles[(angles.indexOf(current.angle)+1)%angles.length];
  const rotated={...current,angle}, shape=geometry(current.id,angle);
  if(!withinRoll(rotated,shape)){
    status('export-status','Déplace la pièce vers l’intérieur du rouleau avant de la tourner.',true);return;
  }
  previous={index:selected,placement:current};
  placements[selected]=rotated;updateMetrics();draw();
};
document.addEventListener('keydown',event=>{
  if((event.ctrlKey||event.metaKey)&&event.key==='z'&&previous&&!busy&&!worker&&
     !['INPUT','SELECT','TEXTAREA'].includes(document.activeElement?.tagName)){
    event.preventDefault();
    placements[previous.index]=previous.placement;previous=null;updateMetrics();draw();
  }
});
canvas.addEventListener('wheel',event=>{
  event.preventDefault();
  const bounds=canvas.getBoundingClientRect(), x=event.clientX-bounds.left, y=event.clientY-bounds.top;
  const next=Math.max(.02,Math.min(40,view.scale*(event.deltaY<0?1.15:1/1.15)));
  const relative=next/view.scale;
  view.x=x+(view.x-x)*relative;view.y=y+(view.y-y)*relative;view.scale=next;draw();
},{passive:false});
async function transfer(dxf){
  if(busy||worker||overviewMode||sheetIndex<0||!placements.length||!validOptions(true))return;
  const sheet=sheets[sheetIndex];
  const {width,length,margin,gap}=options();
  const layers=[...selectedLayers];
  const job={placements,layers,width,length,margin,gap,material:sheet.material,sheet:sheet.number};
  if(!dxf){
    const hasMarks=layers.some(layer=>layer!=='CUT_INNER'&&layer!=='CUT_OUTLINE');
    const ids=['cut-feed','cut-power','travel',...(hasMarks?['mark-feed','mark-power']:[])];
    for(const id of ids){
      if(!$(id).reportValidity()||!Number.isSafeInteger($(id).valueAsNumber)||$(id).valueAsNumber<=0){
        status('export-status','Renseigne les vitesses et puissances nécessaires.',true);return;
      }
    }
    Object.assign(job,{feed:$('cut-feed').valueAsNumber,power:$('cut-power').valueAsNumber,
      mark_feed:hasMarks?$('mark-feed').valueAsNumber:null,mark_power:hasMarks?$('mark-power').valueAsNumber:null,
      travel:$('travel').valueAsNumber});
  }
  busy=true;updateButtons();$('open-prepared').hidden=true;status('export-status','Vérification de la planche…');
  try{
    job.source=await readBase64(source);
    const result=await post(dxf?'/api/nesting-export':'/api/nesting-prepare',JSON.stringify(job),dxf);
    if(dxf){
      const url=URL.createObjectURL(result), link=document.createElement('a');
      link.href=url;link.download='Papafly-'+(sheet.material||'sans-profil').replace(/[^\p{L}\p{N}_-]+/gu,'-')+'-'+sheet.number+'.dxf';link.click();
      window.setTimeout(()=>URL.revokeObjectURL(url),2000);
      status('export-status','DXF vérifié et téléchargé.');
    }else{
      status('export-status',result.filename+' préparé.');
      $('open-prepared').hidden=false;
    }
  }catch(error){status('export-status',error.message,true);}
  finally{busy=false;updateButtons();}
}
$('export').onclick=()=>transfer(true);
$('prepare').onclick=()=>transfer(false);
document.documentElement.dataset.nestingReady='true';
status('source-status','L’import démarre dès que tu choisis un DXF.');
updateButtons();
loadProfiles();
requestAnimationFrame(()=>{
  new ResizeObserver(resize).observe(canvas);
  updateButtons();
});

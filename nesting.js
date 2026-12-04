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
  $('export').disabled=$('prepare').disabled=busy||Boolean(worker)||!placements.length||!validOptions();
  $('rotate').disabled=busy||Boolean(worker)||selected<0||options().angles.length<2;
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
    const wrapper=row('div','piece'), icon=document.createElement('canvas'), name=row('label','',piece.label);
    icon.width=40;icon.height=30;icon.setAttribute('aria-hidden','true');
    const input=document.createElement('input');
    input.type='number';input.min=0;input.max=99;input.step=1;input.value=quantities.get(piece.id);
    input.id='quantity-'+piece.id;name.htmlFor=input.id;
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
}
function usedLength(){
  if(!placements.length)return 0;
  return Math.max(...placements.map(p=>p.y+geometry(p.id,p.angle).height))+options().margin;
}
function updateMetrics(){
  const length=usedLength();
  $('metrics').textContent=placements.length
    ?placements.length+' placées · '+unplaced.length+' restantes · '+length.toFixed(1)+' mm de tissu'
    :'Aucune pièce placée';
  showRemaining();
}
function remainingCounts(){
  const counts=new Map();
  for(const id of unplaced)counts.set(id,(counts.get(id)||0)+1);
  return counts;
}
function showRemaining(){
  const counts=remainingCounts();
  $('remaining').hidden=Boolean(worker)||!counts.size;
  $('remaining-list').textContent=[...counts].map(([id,count])=>
    (piecesById.get(id)?.label||id)+(count>1?' × '+count:'')).join(' · ');
}
$('remaining-next').onclick=()=>{
  if(worker||busy||!unplaced.length)return;
  if(placements.length&&!confirm('Remplacer la planche affichée par la sélection restante ? Exporte d’abord la planche si tu veux la conserver.'))return;
  const counts=remainingCounts();
  for(const piece of model.pieces){
    const quantity=counts.get(piece.id)||0;
    quantities.set(piece.id,quantity);$('quantity-'+piece.id).value=quantity;
  }
  clearLayout();
};
function fit(){
  if(!view.width)return;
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
  if(!validOptions())return;
  const {width,length,margin}=options();
  ctx.save();
  ctx.translate(view.x,view.y);ctx.scale(view.scale,-view.scale);
  ctx.fillStyle='#182722';ctx.fillRect(0,0,width,length);
  ctx.strokeStyle='#637c70';ctx.lineWidth=1/view.scale;ctx.strokeRect(0,0,width,length);
  ctx.strokeStyle='#40594f';ctx.setLineDash([5/view.scale,4/view.scale]);
  ctx.strokeRect(margin,margin,width-2*margin,length-2*margin);ctx.setLineDash([]);
  for(const [index, placement] of placements.entries()){
    const shape=geometry(placement.id,placement.angle);
    ctx.save();ctx.translate(placement.x,placement.y);
    ctx.fillStyle=index===selected?'#749e7c':'#395847';ctx.fill(shape.path);
    ctx.strokeStyle=index===selected?'#e4ffdf':'#a9daba';ctx.lineWidth=(index===selected?2:1)/view.scale;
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
  placements=[];unplaced=[];selected=-1;previous=null;
  status('run-status',model?'Lance l’optimisation pour placer la sélection.':'');
  status('export-status','');updateMetrics();fit();updateButtons();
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
  model=null;source=null;piecesById.clear();shapeCache.clear();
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
$('run').onclick=()=>{
  if(!validOptions(true)||!model||!totalCopies())return;
  const selectedPieces=model.pieces.filter(piece=>quantities.get(piece.id)>0)
    .map(piece=>({id:piece.id,outline:piece.outline,quantity:quantities.get(piece.id)}));
  if(totalCopies()>500){
    status('run-status','Prépare jusqu’à 500 copies par planche.',true);return;
  }
  try{
    worker=new Worker('/nesting-worker.js');
  }catch(error){
    status('run-status',error.message,true);return;
  }
  placements=[];unplaced=selectedPieces.flatMap(piece=>Array(piece.quantity).fill(piece.id));
  selected=-1;previous=null;updateMetrics();draw();
  status('run-status','Recherche du placement dans le navigateur…');updateButtons();
  worker.onmessage=({data})=>{
    if(data.type==='error'){finishWorker(data.message,true);return;}
    if(data.type!=='progress'&&data.type!=='result')return;
    if(Array.isArray(data.placements)){
      placements=data.placements;unplaced=data.unplaced||[];updateMetrics();fit();
    }
    if(data.type==='result'){
      const message=placements.length
        ?(unplaced.length?'Placement partiel. Ajuste le rouleau ou la sélection pour placer le reste.':'Placement prêt. Tu peux déplacer les pièces à la main.')
        :'Aucune pièce ne tient dans cette configuration.';
      finishWorker(message,!placements.length);
    }
  };
  worker.onerror=event=>finishWorker(event.message||'Le moteur de placement a été interrompu.',true);
  worker.postMessage({...options(),pieces:selectedPieces});
};
function finishWorker(message,error=false){
  if(worker){worker.terminate();worker=null;}
  status('run-status',message,error);
  showRemaining();updateButtons();
}
$('cancel').onclick=()=>finishWorker(placements.length?'Meilleur placement conservé.':'Recherche arrêtée.');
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
  for(let i=placements.length-1;i>=0;i--){
    const p=placements[i], shape=geometry(p.id,p.angle);
    ctx.save();ctx.resetTransform();
    const hit=ctx.isPointInPath(shape.path,x-p.x,y-p.y);
    ctx.restore();
    if(hit){selected=i;break;}
  }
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
  if(busy||worker||!placements.length||!validOptions(true))return;
  if(unplaced.length&&!confirm(unplaced.length+' pièces sont encore hors planche. Continuer avec les '+placements.length+' pièces placées ?'))return;
  const {width,length,margin,gap}=options();
  const layers=[...selectedLayers];
  const job={placements,layers,width,length,margin,gap};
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
  busy=true;updateButtons();status('export-status','Vérification de la planche…');
  try{
    job.source=await readBase64(source);
    const result=await post(dxf?'/api/nesting-export':'/api/nesting-prepare',JSON.stringify(job),dxf);
    if(dxf){
      const url=URL.createObjectURL(result), link=document.createElement('a');
      link.href=url;link.download='Papafly-nesting.dxf';link.click();
      window.setTimeout(()=>URL.revokeObjectURL(url),2000);
      status('export-status','DXF vérifié et téléchargé.');
    }else{
      status('export-status',result.filename+' préparé.');
      window.location.assign('/');
    }
  }catch(error){status('export-status',error.message,true);}
  finally{busy=false;updateButtons();}
}
$('export').onclick=()=>transfer(true);
$('prepare').onclick=()=>transfer(false);
document.documentElement.dataset.nestingReady='true';
status('source-status','L’import démarre dès que tu choisis un DXF.');
updateButtons();
requestAnimationFrame(()=>{
  new ResizeObserver(resize).observe(canvas);
  updateButtons();
});

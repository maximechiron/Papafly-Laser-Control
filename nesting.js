'use strict';

const $ = id => document.getElementById(id);
const canvas = $('preview');
const ctx = canvas.getContext('2d');
const view = {scale:1, x:0, y:0, width:0, height:0};
const settingIds = ['width','length','margin','gap','angles','effort','finish'];
const geometryIds = settingIds.slice(0,5);
const storageKey = 'papafly:nesting-roll:v3';
let editableProject=null;
let model = null, sources = [], groups = [], nextGroup = 1, piecesById = new Map(), quantities = new Map();
let selectedLayers = new Set(), layerInputs = new Map();
let placements = [], unplaced = [], selected = -1, previous = null;
let worker = null, dragging = null, busy = false;
const shapeCache = new Map();
let profiles=[], tableY=null, assignments=new Map(), overviewSelection=new Set();
let sheets=[], sheetIndex=-1, overviewMode=true, allSheetsMode=false, batch=null;
let pointerMode='direct', excludedSelection=null, searchTimer=0;

async function post(path, body, asBinary=false) {
  const response = await fetch(path, {method:'POST', headers:{'X-Papafly-Request':'1','Content-Type':'application/json'}, body});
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
    angles:$('angles').value.split(',').map(Number),effort:Number($('effort').value),mirrorCopies:$('mirror-copies').checked!==false};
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
  return (model?.pieces??[]).reduce((total,piece)=>total+(quantities.get(piece.id)??0),0);
}
function updateButtons(){
  $('run').disabled=busy||Boolean(worker)||!model||!totalCopies()||!validOptions();
  $('cancel').disabled=!worker;
  $('rotate').disabled=busy||Boolean(worker)||overviewMode||allSheetsMode||selected<0||options().angles.length<2;
  $('export').disabled=$('prepare').disabled=busy||Boolean(worker)||overviewMode||allSheetsMode||sheetIndex<0||!placements.length||!validOptions();
  $('overview').disabled=!model||Boolean(worker);
  $('project-save').disabled=$('project-save-copy').disabled=busy||Boolean(worker)||!sheets.length;
  $('project-save-copy').hidden=!editableProject;
  $('project-save').textContent=editableProject?'Mettre à jour le projet':'Enregistrer toutes les planches';
  $('nesting-project-picker').disabled=busy||Boolean(worker);
  $('nesting-project-open').disabled=busy||Boolean(worker)||!$('nesting-project-picker').value;
  $('all-sheets').disabled=!sheets.length||Boolean(worker)||busy;
  $('sheet').disabled=Boolean(worker)||busy;
  $('assign-selected').disabled=busy||Boolean(worker)||!overviewSelection.size;
  $('group-selection').disabled=busy||Boolean(worker)||!canGroupSelection();
  $('ungroup-selection').disabled=busy||Boolean(worker)||!selectedGroup();
  $('select-shapes').disabled=busy||Boolean(worker)||!model;
  $('exclude-selection').disabled=busy||Boolean(worker)||![...overviewSelection].some(id=>quantities.get(id)>0);
  $('restore-exclusion').hidden=!excludedSelection;
  $('restore-exclusion').disabled=busy||Boolean(worker);
  $('pan-tool').disabled=!model||busy||Boolean(worker);
  $('lasso-tool').disabled=!model||!overviewMode||busy||Boolean(worker);
  $('source-reset').disabled=busy||Boolean(worker)||!sources.length;
  for(const id of [...settingIds,'source-file','all-pieces','no-pieces','use-table','mirror-copies'])$(id).disabled=busy||Boolean(worker);
  for(const input of $('pieces').querySelectorAll('input'))input.disabled=busy||Boolean(worker);
}
function outlinePath(points) {
  const path = new Path2D();
  path.moveTo(...points[0]);
  for (const point of points.slice(1))path.lineTo(...point);
  path.closePath();
  return path;
}
function geometry(id, angle, mirror=false) {
  const key=id+':'+angle+':'+Number(mirror);
  if(shapeCache.has(key))return shapeCache.get(key);
  const piece=piecesById.get(id);
  const transform=([x,y])=>{
    const a=mirror?-x:x;
    return angle===90?[-y,a]:angle===180?[-a,-y]:angle===270?[y,-a]:[a,y];
  };
  const rotated=piece.outline.map(transform);
  const least=[Infinity,Infinity], greatest=[-Infinity,-Infinity];
  for(const point of rotated)for(let axis=0;axis<2;axis++){
    least[axis]=Math.min(least[axis],point[axis]);
    greatest[axis]=Math.max(greatest[axis],point[axis]);
  }
  const local=([x,y])=>[x-least[0],y-least[1]];
  const points=rotated.map(local);
  const shape={path:outlinePath(points),points,width:greatest[0]-least[0],height:greatest[1]-least[1],
    cutOutlines:piece.cut_outlines?.map(path=>outlinePath(path.map(point=>local(transform(point))))),
    marks:(piece.marks||[]).map(mark=>({layer:mark.layer,points:mark.points.map(point=>local(transform(point)))}))};
  shapeCache.set(key,shape);
  return shape;
}
function drawThumb(item, piece){
  const draw=item.getContext('2d'), shape=geometry(piece.id,0);
  const scale=Math.min(34/Math.max(1,shape.width),24/Math.max(1,shape.height));
  draw.translate((40-shape.width*scale)/2,(30+shape.height*scale)/2);
  draw.scale(scale,-scale);draw.fillStyle='#779f82';
  for(const path of shape.cutOutlines??[shape.path])draw.fill(path);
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
  const outline=row('p','compact',(model.outline_layer||'CUT_OUTLINE')+' · contour de toutes les pièces');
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
  $('selection').hidden=$('step-pattern').getAttribute?.('aria-pressed')==='false';
  displaySelection();
}
function displaySelection(){
  for(const item of $('pieces').querySelectorAll('[data-piece]')){
    item.dataset.selected=String(overviewSelection.has(item.dataset.piece));
    item.querySelector('small').textContent=assignments.get(item.dataset.piece)||'Sans profil';
  }
  const copies=[...overviewSelection].reduce((total,id)=>total+(quantities.get(id)||0),0);
  status('material-assign-status',overviewSelection.size+' sélectionnée(s) · '+copies+' copie(s)');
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
function activeSourcePlacements(){
  return sourcePlacements().filter(piece=>quantities.get(piece.id)>0);
}
function excludeSelection(){
  if(worker||busy)return;
  const removed=[...overviewSelection].filter(id=>quantities.get(id)>0).map(id=>[id,quantities.get(id)]);
  if(!removed.length)return;
  excludedSelection=removed;
  for(const [id] of removed){
    quantities.set(id,0);$('quantity-'+id).value=0;
    overviewSelection.delete(id);
  }
  closeMaterialMenu();
  clearLayout();
  status('material-assign-status',removed.length+' pièce(s) exclue(s) de la composition.');
}
$('exclude-selection').onclick=excludeSelection;
$('restore-exclusion').onclick=()=>{
  if(!excludedSelection||worker||busy)return;
  for(const [id,quantity] of excludedSelection){
    if(quantities.get(id)===0){quantities.set(id,quantity);$('quantity-'+id).value=quantity;}
  }
  excludedSelection=null;clearLayout();
};
function colorFor(id){
  const color=profiles.find(profile=>profile.name===assignments.get(id))?.color;
  return /^#[a-f0-9]{6}$/i.test(color||'')?color:'#7eb58c';
}
function showOverview(){
  overviewMode=true;allSheetsMode=false;selected=-1;dragging=null;
  $('plot-title').textContent='Patron complet';
  $('plot-help').textContent='Glisse pour sélectionner · Maj : ajouter · Clic droit : matière et quantité';
  $('sheet').value='';
  $('sheet-material').textContent='';
  displaySelection();updateMetrics();fit();
}
$('overview').onclick=showOverview;
$('select-shapes').onclick=()=>{
  overviewSelection=new Set(activeSourcePlacements().map(piece=>piece.id));
  showOverview();
};
function applySelection(option,quantityField){
  if(worker||busy||!overviewSelection.size||!quantityField.reportValidity())return;
  const quantity=quantityField.value===''?null:quantityField.valueAsNumber;
  if(quantity!==null&&(!Number.isInteger(quantity)||quantity<0||quantity>99))return;
  if(!option&&quantity===null){
    status('material-assign-status','Choisis une matière ou un nombre de copies.',true);return;
  }
  for(const id of overviewSelection){
    if(option)assignments.set(id,option.slice('profile:'.length));
    if(quantity!==null){
      quantities.set(id,quantity);
      $('quantity-'+id).value=quantity;
    }
  }
  closeMaterialMenu();
  clearLayout();
  displaySelection();
}
$('assign-selected').onclick=()=>applySelection($('assign-material').value,$('assign-quantity'));
async function loadProfiles(){
  try{
    const response=await fetch('/api/settings');
    if(!response.ok)throw new Error('Profils matière indisponibles.');
    const data=await response.json();
    profiles=data.materials||[];tableY=data.table?.y??null;
    updateMetrics();fit();
    for(const entry of profiles)$('assign-material').add(new Option(entry.name,'profile:'+entry.name));
  }catch(error){status('material-assign-status',error.message,true);}
}
function usedLength(items=placements){
  if(!items.length)return 0;
  return Math.max(...items.map(p=>p.x+geometry(p.id,p.angle,p.mirror).width))+options().margin;
}
function finishPath(used,height,mode){
  if(used<=0||height<=0)return [];
  if(mode==='roll')return [[used,0],[used,height]];
  if(mode==='frame')return [[0,0],[used,0],[used,height],[0,height],[0,0]];
  return [];
}
function finishHeight(fabricHeight){
  return $('finish').value==='roll'?(tableY??fabricHeight):fabricHeight;
}
function drawFinish(used,height){
  const points=finishPath(used,finishHeight(height),$('finish').value);
  if(!points.length)return;
  ctx.save();
  ctx.strokeStyle='#ffc779';ctx.lineWidth=2/view.scale;
  ctx.setLineDash([6/view.scale,4/view.scale]);
  ctx.beginPath();ctx.moveTo(...points[0]);
  for(const point of points.slice(1))ctx.lineTo(...point);
  ctx.stroke();ctx.restore();
}
function sheetTiles(){
  const {length}=options();
  const extent=Math.max(length,finishHeight(length));
  const gap=Math.max(24,length*.075), groups=new Map();
  displayedSheets().forEach((sheet,index)=>{
    const material=sheet.material;
    if(!groups.has(material))groups.set(material,[]);
    const row=groups.get(material);
    const previous=row.at(-1), x=previous?previous.x+previous.width+gap:0;
    row.push({index,sheet,x,width:usedLength(sheet.placements),height:length});
  });
  return [...groups.values()].flatMap((row,line)=>row.map(tile=>({
    ...tile,y:(groups.size-1-line)*(extent+gap*2)
  })));
}
function metres(length){
  return (length/1000).toLocaleString('fr-FR',{maximumFractionDigits:2})+' m';
}
function displayedSheets(){
  if(!batch?.best?.sheets?.length)return sheets;
  return [...sheets,...batch.best.sheets.map((plan,index)=>({
    material:batch.current.material,number:index+1,placements:plan.placements
  }))];
}
function materialUsage(){
  const usage=new Map();
  for(const sheet of displayedSheets()){
    const material=sheet.material||'Sans profil';
    usage.set(material,(usage.get(material)||0)+usedLength(sheet.placements));
  }
  return [...usage].map(([material,length])=>material+' : '+metres(length)).join(' · ');
}
function showAllSheets(){
  if(!sheets.length)return;
  overviewMode=false;allSheetsMode=true;sheetIndex=-1;selected=-1;dragging=null;previous=null;
  setPointerMode('direct');
  $('sheet').value='';
  $('plot-title').textContent='Toutes les planches';
  $('plot-help').textContent='Clique sur une planche pour l’ouvrir · X : longueur consommée';
  $('sheet-material').textContent='';
  $('open-prepared').hidden=true;
  updateMetrics();fit();updateButtons();
}
$('all-sheets').onclick=showAllSheets;
function updateMetrics(){
  const length=usedLength();
  $('metrics').textContent=allSheetsMode?displayedSheets().length+' planche(s) · '+materialUsage():overviewMode?(model?model.pieces.length+' pièces · '+totalCopies()+' copies actives':'Aucun patron importé'):placements.length
    ?placements.length+' placées · '+placements.filter(piece=>piece.mirror).length+' en miroir · '+length.toFixed(1)+' mm de tissu'
    :'Aucune pièce placée';
  $('material-usage').textContent=materialUsage();
  const mode=$('finish').value;
  $('finish-status').textContent=sheetIndex<0||overviewMode||allSheetsMode||mode==='none'?''
    :options().margin<=0?'Une marge positive est nécessaire pour ajouter la finition.'
    :(mode==='roll'?'Coupe droite':'Cadre')+' en fin de planche · X '+length.toFixed(1)+' mm'+(mode==='roll'&&tableY?' · Y '+tableY+' mm (table)':'');
  showRemaining();
}
function dimensionReason(id){
  if(!piecesById.has(id))return 'ne tient dans aucune rotation autorisée';
  const {width,length,margin,angles}=options();
  const fits=angle=>{
    const item=geometry(id,angle);
    return item.width<=width-2*margin+1e-6&&item.height<=length-2*margin+1e-6;
  };
  if([90,270].some(angle=>!angles.includes(angle)&&fits(angle))){
    const shape=geometry(id,0);
    return 'Y d’origine '+Math.round(shape.height)+' mm · tient avec un quart de tour';
  }
  return 'ne tient dans aucune rotation autorisée';
}
function showRemaining(){
  $('remaining').hidden=Boolean(worker)||!unplaced.length;
  const counts=new Map();
  for(const item of unplaced){
    const id=typeof item==='string'?item:item.id;
    const reason=typeof item==='string'?'interrupted':item.reason;
    const key=JSON.stringify([id,reason]);
    counts.set(key,(counts.get(key)||0)+1);
  }
  $('remaining-list').textContent='Hors planches : '+[...counts].map(([key,count])=>{
    const [id,reason]=JSON.parse(key);
    const label=piecesById.get(id)?.label||id;
    const material=assignments.get(id)||'Sans profil';
    const detail=reason==='dimensions'?dimensionReason(id):'calcul interrompu ou placement à revoir';
    return material+' · '+label+(count>1?' × '+count:'')+' ('+detail+')';
  }).join(' / ');
}
const recipeFields={
  feed:'cut-feed',power:'cut-power',travel:'travel',
  mark_feed:'mark-feed',mark_power:'mark-power',mark_duration:'mark-duration',
};
function defaultSheetRecipe(sheet){
  const profile=profiles.find(entry=>entry.name===sheet.material);
  return {feed:profile?.feed,power:profile?.power_cap,travel:profile?.travel??3000,
    mark_feed:profile?.mark_feed,mark_power:profile?.mark_power,mark_duration:profile?.mark_duration};
}
for(const id of Object.values(recipeFields))$(id).addEventListener('input',()=>{
  const sheet=sheets[sheetIndex];
  if(sheet)sheet.recipe=Object.fromEntries(Object.entries(recipeFields).map(([key,id])=>[key,$(id).value?$(id).valueAsNumber:null]));
});
function showSheet(index){
  const sheet=sheets[index];
  if(!sheet){showOverview();return;}
  sheetIndex=index;overviewMode=false;allSheetsMode=false;selected=-1;dragging=null;previous=null;
  setPointerMode('direct');
  placements=sheet.placements;
  $('sheet').value=String(index);
  $('plot-title').textContent='Planche '+sheet.number+' · '+(sheet.material||'Sans profil');
  $('plot-help').textContent='Glisse une pièce pour la déplacer · Glisse le fond pour déplacer la vue';
  $('sheet-material').textContent=sheet.material||'Sans profil matière';
  $('open-prepared').hidden=true;
  const recipe=sheet.recipe??defaultSheetRecipe(sheet);
  for(const [key,id] of Object.entries(recipeFields))$(id).value=recipe[key]??'';
  updateMetrics();fit();updateButtons();
}
function listSheets(){
  const select=$('sheet');
  select.replaceChildren(new Option('Vue d’ensemble',''));
  sheets.forEach(({material,number,placements},index)=>{
    select.add(new Option((material||'Sans profil')+' · '+number+' · '+placements.length+' pièces',String(index)));
  });
  const rows=sheets.map(sheet=>{
    const label=document.createElement('label'), input=document.createElement('input');
    label.textContent=(sheet.material||'Sans profil')+' · Planche '+sheet.number+' · Coupes';
    Object.assign(input,{type:'number',min:1,max:99,required:true,value:sheet.copies??1});
    input.onchange=()=>{sheet.copies=input.valueAsNumber;};
    label.append(input);
    return label;
  });
  $('project-copies').replaceChildren(...rows);
  $('sheet-control').hidden=!sheets.length;
  $('material-usage').textContent=materialUsage();

}
$('sheet').onchange=()=>{if($('sheet').value==='')showAllSheets();else showSheet(Number($('sheet').value));};
function fit(){
  if(!view.width)return;
  if(allSheetsMode){
    const tiles=sheetTiles();
    const width=Math.max(...tiles.map(tile=>tile.x+tile.width));
    const height=Math.max(...tiles.map(tile=>tile.y+Math.max(tile.height,finishHeight(tile.height))));
    view.scale=Math.min(Math.max(1,view.width-36)/width,Math.max(1,view.height-70)/height);
    view.x=(view.width-width*view.scale)/2;
    view.y=(view.height+height*view.scale)/2+8;
    draw();
    return;
  }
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
  const rollHeight=Number.isFinite(length)&&length>0?Math.max(length,finishHeight(length)):1560;
  view.scale=Math.min(Math.max(1,view.width-36)/rollWidth,Math.max(1,view.height-36)/rollHeight);
  view.x=(view.width-rollWidth*view.scale)/2;
  view.y=(view.height+rollHeight*view.scale)/2;
  draw();
}
function drawPiece(placement,active,compact=false){
  const shape=geometry(placement.id,placement.angle,placement.mirror);
  ctx.save();ctx.translate(placement.x,placement.y);
  const color=colorFor(placement.id);
  const inactive=overviewMode&&!(quantities.get(placement.id)>0);
  ctx.globalAlpha=active ? .85 : inactive ? .18 : .44;
  ctx.fillStyle=color;
  const paths=shape.cutOutlines??[shape.path];
  for(const path of paths)ctx.fill(path);
  ctx.globalAlpha=1;
  ctx.strokeStyle=active?'#e4ffdf':color;ctx.lineWidth=(active?2:1)/view.scale;
  for(const path of paths)ctx.stroke(path);
  if(shape.cutOutlines){
    ctx.setLineDash([5/view.scale,4/view.scale]);ctx.stroke(shape.path);ctx.setLineDash([]);
  }
  ctx.strokeStyle='#e2bc83';ctx.fillStyle='#e2bc83';ctx.lineWidth=1/view.scale;
  for(const mark of compact?[]:shape.marks){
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
function draw(){
  if(!view.width)return;
  ctx.clearRect(0,0,view.width,view.height);
  if(!overviewMode&&!validOptions())return;
  const {width,length,margin}=options();
  const tiles=allSheetsMode?sheetTiles():[];
  ctx.save();
  ctx.translate(view.x,view.y);ctx.scale(view.scale,-view.scale);
  if(allSheetsMode){
    for(const tile of tiles){
      ctx.save();ctx.translate(tile.x,tile.y);
      ctx.fillStyle='#182722';ctx.fillRect(0,0,tile.width,tile.height);
      ctx.strokeStyle='#637c70';ctx.lineWidth=1/view.scale;ctx.strokeRect(0,0,tile.width,tile.height);
      for(const placement of tile.sheet.placements)drawPiece(placement,false,true);
      if(margin>0)drawFinish(tile.width,tile.height);
      ctx.restore();
    }
  }else{
    if(!overviewMode){
      ctx.fillStyle='#182722';ctx.fillRect(0,0,width,length);
      ctx.strokeStyle='#637c70';ctx.lineWidth=1/view.scale;ctx.strokeRect(0,0,width,length);
      ctx.strokeStyle='#40594f';ctx.setLineDash([5/view.scale,4/view.scale]);
      ctx.strokeRect(margin,margin,width-2*margin,length-2*margin);ctx.setLineDash([]);
    }
    const displayed=overviewMode?activeSourcePlacements():placements;
    for(const [index,placement] of displayed.entries()){
      drawPiece(placement,overviewMode?overviewSelection.has(placement.id):index===selected);
    }
    if(!overviewMode&&margin>0&&placements.length)drawFinish(usedLength(),length);
  }
  if(dragging?.kind==='lasso'&&dragging.moved){
    const [x,y,width,height]=selectionRect(dragging.start,dragging.end);
    ctx.fillStyle='#b1e6b930';ctx.fillRect(x,y,width,height);
    ctx.setLineDash([5/view.scale,3/view.scale]);ctx.strokeStyle='#b1e6b9';
    ctx.lineWidth=1/view.scale;ctx.strokeRect(x,y,width,height);
  }
  ctx.restore();
  if(allSheetsMode){
    ctx.fillStyle='#c9e6d2';ctx.font='12px system-ui, sans-serif';
    for(const {sheet,x,y,width,height} of tiles){
      const {material,number}=sheet;
      const label=width*view.scale>=110?(material||'Sans profil')+' · '+number+' · '+metres(width):String(number);
      ctx.fillText(label,view.x+x*view.scale+3,view.y-(y+Math.max(height,finishHeight(height)))*view.scale-6,Math.max(12,width*view.scale-4));
    }
  }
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
function uploadNesting(report) {
  const request=new XMLHttpRequest();
  request.open('POST','/api/nesting-import');
  request.setRequestHeader('X-Papafly-Request','1');
  request.setRequestHeader('Content-Type','application/json');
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
const sourceHelp='Ajoute un ou plusieurs DXF ou G-code.';
$('source-file').onchange=async()=>{
  const files=Array.from($('source-file').files);
  $('source-file').value='';
  if(!files.length||busy||worker)return;
  busy=true;updateButtons();
  $('source-progress').hidden=false;
  importProgress(0);
  status('source-status','Lecture des fichiers…');
  try{
    if(sources.length+files.length>24)throw Error('Ajoute jusqu’à 24 fichiers par projet.');
    const additions=[];
    for(const file of files){
      if(file.size>8*1024*1024)throw Error(file.name+' · fichier de plus de 8 Mio.');
      additions.push({name:file.name,content:await readBase64(file)});
    }
    const candidate=[...sources,...additions], payload=JSON.stringify({sources:candidate,groups});
    if(new Blob([payload]).size>11*1024*1024)throw Error('Les fichiers dépassent la taille maximale du projet.');
    status('source-status','Envoi de '+files.length+' fichier(s) au Pi…');
    const {request,completed}=uploadNesting(value=>{
      importProgress(value);
      if(value===null)status('source-status','Analyse des contours et des calques…');
    });
    request.send(payload);
    const parsed=await completed;
    if(!sources.length)$('mirror-copies').checked=files.every(file=>/\.dxf$/i.test(file.name));
    sources=candidate;applyNestingModel(parsed);
    if(model.layers.some(layer=>layer.name==='CUT_INNER'))selectedLayers.add('CUT_INNER');
    rebuildSelection();
    importProgress(100);
    status('source-status',sources.map(file=>file.name).join(' · ')+' · '+model.pieces.length+' pièces');
    clearLayout();
  }catch(error){
    $('source-progress').hidden=true;
    status('source-status',error.message+(sources.length?' Les fichiers déjà importés sont conservés.':''),true);
  }finally{busy=false;updateButtons();}
};
$('source-reset').onclick=()=>{
  if(busy||worker)return;
  editableProject=null;$('project-name').value='';
  model=null;sources=[];groups=[];nextGroup=1;piecesById.clear();shapeCache.clear();quantities.clear();selectedLayers.clear();
  assignments=new Map();overviewSelection=new Set();excludedSelection=null;
  $('source-progress').hidden=true;$('selection').hidden=true;clearLayout();
  status('source-status',sourceHelp);status('group-status','');
};
function applyNestingModel(parsed){
  model=parsed;piecesById=new Map(model.pieces.map(piece=>[piece.id,piece]));
  shapeCache.clear();excludedSelection=null;
  for(const piece of model.pieces)if(!quantities.has(piece.id))quantities.set(piece.id,1);
  overviewSelection=new Set([...overviewSelection].filter(id=>piecesById.has(id)));
}
function canGroupSelection(){
  return overviewMode&&overviewSelection.size>=2&&[...overviewSelection].every(id=>
    quantities.get(id)>0&&!piecesById.get(id)?.cut_outlines);
}
function selectedGroup(){
  return overviewMode&&overviewSelection.size===1
    ?groups.find(group=>overviewSelection.has(group.id)):null;
}
async function setGroups(candidate,selection,material,success){
  busy=true;closeMaterialMenu();updateButtons();
  status('group-status','Mise à jour des groupes…');
  try{
    const parsed=await post('/api/nesting-import',JSON.stringify({sources,groups:candidate}));
    groups=candidate;applyNestingModel(parsed);
    if(material)assignments.set(selection[0],material);
    overviewSelection=new Set(selection);
    rebuildSelection();clearLayout();
    status('group-status',success);
  }catch(error){status('group-status',error.message,true);}
  finally{busy=false;updateButtons();}
}
$('group-selection').onclick=()=>{
  if(busy||worker||!canGroupSelection())return;
  const members=[...overviewSelection], id='group-'+nextGroup++;
  const commonMaterial=assignments.get(members[0]);
  const material=members.every(member=>assignments.get(member)===commonMaterial)?commonMaterial:'';
  return setGroups([...groups,{id,members}],[id],material,'Groupe créé · règle sa quantité comme pour une pièce.');
};
$('ungroup-selection').onclick=()=>{
  const group=selectedGroup();
  if(busy||worker||!group)return;
  return setGroups(groups.filter(entry=>entry!==group),group.members,'','Groupe dissocié.');
};
$('mirror-copies').onchange=clearLayout;
for(const [id,value] of [['all-pieces',1],['no-pieces',0]]){
  $(id).onclick=()=>{
    for(const piece of model.pieces){
      quantities.set(piece.id,value);$('quantity-'+piece.id).value=value;
    }
    clearLayout();
  };
}
try{
  const existing=localStorage.getItem(storageKey), previous=localStorage.getItem('papafly:nesting-roll:v2');
  const saved=JSON.parse(existing||previous||localStorage.getItem('papafly:nesting-roll:v1')||'{}');
  if(!existing){delete saved.angles;delete saved.finish;}
  if(!existing&&!previous)delete saved.length;
  for(const id of settingIds)if(typeof saved[id]==='string'){
    const initial=$(id).value;$(id).value=saved[id];
    if(!$(id).value||!$(id).checkValidity())$(id).value=initial;
  }
}catch(error){}
for(const id of settingIds)$(id).onchange=()=>{
  try{localStorage.setItem(storageKey,JSON.stringify(Object.fromEntries(settingIds.map(key=>[key,$(key).value]))));}
  catch(error){}
  if(geometryIds.includes(id))clearLayout();
  else if(id==='finish'){updateMetrics();fit();}
};
$('use-table').onclick=async()=>{
  busy=true;updateButtons();
  try{
    const response=await fetch('/api/settings');
    if(!response.ok)throw new Error('Dimensions de la table indisponibles.');
    const {table}=await response.json();
    $('width').value=table.x;
    $('width').onchange();
  }catch(error){status('run-status',error.message,true);}
  finally{busy=false;updateButtons();}
};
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
  if([...byMaterial.values()].some(pieces=>pieces.reduce((total,piece)=>total+piece.quantity,0)>400)){
    status('run-status','Prépare jusqu’à 400 copies par matière.',true);return;
  }
  sheets=[];sheetIndex=-1;selected=-1;previous=null;placements=[];overviewMode=false;allSheetsMode=false;unplaced=[];
  batch={queue:[...byMaterial].map(([material,pieces])=>({material,pieces})),
    current:null,best:null,missed:[],options:options()};
  listSheets();runNextMaterial();
};
function storeSheets(task,result){
  for(const [index,sheet] of (result?.sheets||[]).entries()){
    sheets.push({material:task.material,number:index+1,placements:sheet.placements});
  }
}
function updateSearchTime(){
  if(!batch?.current)return;
  const limit=batch.options.effort, elapsed=(performance.now()-batch.started)/1000;
  $('search-meter').max=limit;
  $('search-meter').value=Math.min(limit,elapsed);
  $('search-time').textContent=elapsed.toFixed(1)+' / '+limit+' s';
}
function showSearchDetails(event){
  const stages={outline:'Préparation des contours',grid:'Construction de la grille',search:'Comparaison des placements'};
  const details=[stages[event.phase]||'Recherche'];
  if(event.phase==='grid'&&event.total)details.push(event.done+' / '+event.total+' variantes');
  if(event.attempt>0)details.push('Essai '+event.attempt);
  if(batch.best){
    const count=batch.best.sheets.reduce((total,sheet)=>total+sheet.placements.length,0);
    details.push('Meilleur : '+count+' pièces · '+metres(batch.best.usedLength));
  }
  $('search-details').textContent=details.join(' · ');
}
function runNextMaterial(){
  if(!batch.queue.length){
    finishBatch('');return;
  }
  const task=batch.current=batch.queue.shift();
  batch.best=null;placements=[];batch.started=performance.now();
  allSheetsMode=Boolean(sheets.length);
  $('search-live').hidden=false;updateSearchTime();
  clearInterval(searchTimer);searchTimer=setInterval(updateSearchTime,200);
  showSearchDetails({phase:'outline'});
  try{worker=new Worker('/nesting-worker.js');}
  catch(error){finishBatch(error.message);return;}
  const running=worker;
  const title=task.material||'Sans profil';
  $('plot-title').textContent=title;
  $('plot-help').textContent='Recherche du placement dans le navigateur';
  status('run-status','Optimisation · '+title+'…');updateButtons();updateMetrics();
  running.onmessage=({data})=>{
    if(worker!==running)return;
    if(data.type==='error'){finishBatch(data.message);return;}
    if(data.type==='search'){showSearchDetails(data);return;}
    if(data.type!=='progress'&&data.type!=='result')return;
    if(Array.isArray(data.sheets)){
      batch.best=data;allSheetsMode=Boolean(displayedSheets().length);updateMetrics();fit();
      showSearchDetails({phase:data.attempt?'search':'grid',attempt:data.attempt});
      status('run-status','Optimisation · '+title+' · '+data.sheets.length+' planche(s) · '+metres(data.usedLength));
    }
    if(data.type==='result'){
      worker.terminate();worker=null;
      storeSheets(task,data);
      batch.missed.push(...reportedUnplaced(data));
      batch.current=null;batch.best=null;
      runNextMaterial();
    }
  };
  running.onerror=event=>finishBatch(event.message||'Le moteur de placement a été interrompu.');
  running.postMessage({...batch.options,pieces:task.pieces,mode:'tables-x'});
}
function reportedUnplaced(result){
  return result.unplacedDetails||result.unplaced.map(id=>({id,reason:'interrupted'}));
}
function finishBatch(error, stopped=false){
  if(worker){worker.terminate();worker=null;}
  clearInterval(searchTimer);searchTimer=0;
  $('search-live').hidden=true;$('search-details').textContent='';
  const {current,best,queue,missed}=batch;
  if(current&&best)storeSheets(current,best);
  unplaced=[...missed,...queue.flatMap(taskIds),...(current?(best?reportedUnplaced(best):taskIds(current)):[])];
  batch=null;
  listSheets();
  if(sheets.length)showAllSheets();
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
function setPointerMode(mode){
  pointerMode=mode;
  canvas.dataset.mode=mode;
  $('pan-tool').setAttribute('aria-pressed',String(mode==='pan'));
  $('lasso-tool').setAttribute('aria-pressed',String(mode==='lasso'));
}
$('pan-tool').onclick=()=>setPointerMode(pointerMode==='pan'?'direct':'pan');
$('lasso-tool').onclick=()=>setPointerMode(pointerMode==='lasso'?'direct':'lasso');

function selectionRect(a,b){
  return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.abs(a[0]-b[0]),Math.abs(a[1]-b[1])];
}
function edgeIntersectsBox(a,b,x,y,w,h){
  const [dx,dy]=[b[0]-a[0],b[1]-a[1]];
  let low=0, high=1;
  for(const [delta,distance] of [[-dx,a[0]-x],[dx,x+w-a[0]],[-dy,a[1]-y],[dy,y+h-a[1]]]){
    if(delta===0){
      if(distance<0)return false;
    }else if(delta<0)low=Math.max(low,distance/delta);
    else high=Math.min(high,distance/delta);
    if(low>high)return false;
  }
  return true;
}
function piecesInSelection(items,rect){
  const [x,y,w,h]=rect;
  return items.filter(item=>{
    const {width,height,points,path}=geometry(item.id,item.angle,item.mirror);
    const left=x-item.x, bottom=y-item.y;
    if(left>width||bottom>height||left+w<0||bottom+h<0)return false;
    for(let i=0;i<points.length;i++){
      if(edgeIntersectsBox(points[i],points[(i+1)%points.length],left,bottom,w,h))return true;
    }
    ctx.save();ctx.resetTransform();
    const inside=ctx.isPointInPath(path,left,bottom);
    ctx.restore();
    return inside;
  }).map(item=>item.id);
}
function pickPiece(items,x,y){
  ctx.save();ctx.resetTransform();
  let index=items.length-1;
  for(;index>=0;index--){
    const p=items[index];
    if(ctx.isPointInPath(geometry(p.id,p.angle,p.mirror).path,x-p.x,y-p.y))break;
  }
  ctx.restore();
  return index;
}
function closeMaterialMenu(){
  $('material-menu').hidden=true;
}
canvas.oncontextmenu=event=>{
  if(!overviewMode||!model||worker||busy)return;
  event.preventDefault();
  const items=activeSourcePlacements(), index=pickPiece(items,...pointerWorldPosition(event));
  if(index>=0&&!overviewSelection.has(items[index].id))selectSourcePiece(items[index].id,false);
  if(!overviewSelection.size)return;
  const menu=$('material-menu');
  menu.replaceChildren(row('p','compact',overviewSelection.size+' pièce(s) sélectionnée(s)'));
  const label=row('label','','Copies par pièce');
  const quantity=document.createElement('input');
  quantity.type='number';quantity.min=0;quantity.max=99;quantity.step=1;quantity.placeholder='Conserver';
  label.append(quantity);menu.append(label);
  const choices=[['','Appliquer la quantité seule'],['profile:','Sans profil'],...profiles.map(p=>['profile:'+p.name,p.name])];
  for(const [value,name] of choices){
    const button=row('button','',name);
    button.type='button';button.setAttribute('role','menuitem');
    button.onclick=()=>applySelection(value,quantity);
    menu.append(button);
  }
  if(canGroupSelection()||selectedGroup()){
    const grouping=canGroupSelection();
    const button=row('button','',grouping?'Grouper la sélection':'Dissocier le groupe');
    button.type='button';button.setAttribute('role','menuitem');
    button.onclick=()=>$(grouping?'group-selection':'ungroup-selection').click();
    menu.append(button);
  }
  const exclude=row('button','error','Exclure la sélection');
  exclude.type='button';exclude.setAttribute('role','menuitem');exclude.onclick=excludeSelection;
  menu.append(exclude);
  menu.hidden=false;
  menu.style.left=Math.max(8,Math.min(event.clientX,window.innerWidth-menu.offsetWidth-8))+'px';
  menu.style.top=Math.max(8,Math.min(event.clientY,window.innerHeight-menu.offsetHeight-8))+'px';
  menu.querySelector('button').focus();
};
document.addEventListener('pointerdown',event=>{
  if(!$('material-menu').contains(event.target))closeMaterialMenu();
});
canvas.onpointerdown=event=>{
  if(worker||busy||event.button!==0||dragging)return;
  canvas.focus({preventScroll:true});
  const point=pointerWorldPosition(event);
  const [x,y]=point;
  const displayed=overviewMode?activeSourcePlacements():placements;
  const index=allSheetsMode?-1:pickPiece(displayed,x,y);
  const tile=allSheetsMode?sheetTiles().find(item=>x>=item.x&&x<=item.x+item.width&&y>=item.y&&y<=item.y+item.height):null;
  if(pointerMode==='pan'||(!overviewMode&&pointerMode==='direct'&&index<0&&!tile)){
    dragging={kind:'pan',clientX:event.clientX,clientY:event.clientY,x:view.x,y:view.y};
  }else if(overviewMode){
    dragging={kind:'lasso',start:point,end:point,extend:event.shiftKey,hit:displayed[index]?.id??null,
      clientX:event.clientX,clientY:event.clientY,moved:false};
  }else if(tile){
    dragging={kind:'open-sheet',index:tile.index,clientX:event.clientX,clientY:event.clientY,x:view.x,y:view.y};
  }else if(index>=0){
    selected=index;
    const p=placements[index];
    dragging={kind:'piece',index,dx:x-p.x,dy:y-p.y,before:{...p}};
  }
  if(dragging)canvas.setPointerCapture(event.pointerId);
  updateButtons();draw();
};
canvas.onpointermove=event=>{
  if(!dragging)return;
  if(dragging.kind==='open-sheet'){
    if(Math.hypot(event.clientX-dragging.clientX,event.clientY-dragging.clientY)<5)return;
    dragging.kind='pan';
  }
  if(dragging.kind==='pan'){
    view.x=dragging.x+event.clientX-dragging.clientX;
    view.y=dragging.y+event.clientY-dragging.clientY;
  }else if(dragging.kind==='lasso'){
    if(!dragging.moved&&Math.hypot(event.clientX-dragging.clientX,event.clientY-dragging.clientY)<4)return;
    dragging.moved=true;
    dragging.end=pointerWorldPosition(event);
  }else{
    const [x,y]=pointerWorldPosition(event), p=placements[dragging.index], shape=geometry(p.id,p.angle,p.mirror);
    const {width,length,margin}=options();
    p.x=Math.min(width-margin-shape.width,Math.max(margin,Math.round((x-dragging.dx)*10)/10));
    p.y=Math.min(length-margin-shape.height,Math.max(margin,Math.round((y-dragging.dy)*10)/10));
    updateMetrics();
  }
  draw();
};
canvas.onpointerup=event=>{
  if(!dragging)return;
  const gesture=dragging;dragging=null;
  if(gesture.kind==='open-sheet'){showSheet(gesture.index);return;}
  if(gesture.kind==='lasso'){
    if(!gesture.moved){selectSourcePiece(gesture.hit,gesture.extend);return;}
    if(!gesture.extend)overviewSelection.clear();
    const rect=selectionRect(gesture.start,pointerWorldPosition(event));
    for(const id of piecesInSelection(activeSourcePlacements(),rect))overviewSelection.add(id);
    displaySelection();
  }else if(gesture.kind==='piece'){
    previous={index:gesture.index,placement:gesture.before};
    status('export-status','Les recouvrements et l’écart seront revérifiés avant l’export.');
  }
  draw();
};
canvas.onpointercancel=()=>{
  if(!dragging)return;
  if(dragging.kind==='piece')placements[dragging.index]=dragging.before;
  if(dragging.kind==='pan'){view.x=dragging.x;view.y=dragging.y;}
  dragging=null;updateMetrics();draw();
};
$('rotate').onclick=()=>{
  if(selected<0||worker||busy)return;
  const angles=options().angles, current=placements[selected];
  const angle=angles[(angles.indexOf(current.angle)+1)%angles.length];
  const rotated={...current,angle}, shape=geometry(current.id,angle,current.mirror);
  if(!withinRoll(rotated,shape)){
    status('export-status','Déplace la pièce vers l’intérieur du rouleau avant de la tourner.',true);return;
  }
  previous={index:selected,placement:current};
  placements[selected]=rotated;updateMetrics();draw();
};
document.addEventListener('keydown',event=>{
  if((event.key==='Delete'||event.key==='Backspace')&&overviewMode&&
     document.activeElement===canvas&&overviewSelection.size){
    event.preventDefault();excludeSelection();
  }
  if(event.key==='Escape'){
    if(dragging)canvas.onpointercancel();
    closeMaterialMenu();
  }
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
  if(busy||worker||overviewMode||allSheetsMode||sheetIndex<0||!placements.length||!validOptions(true))return;
  const sheet=sheets[sheetIndex];
  const {width,length,margin,gap}=options();
  const layers=[...selectedLayers];
  const finish=$('finish').value;
  if(finish!=='none'&&margin<=0){
    status('export-status','Augmente la marge périphérique ou désactive la coupe de finition.',true);return;
  }
  const job={placements,layers,width,length,margin,gap,material:sheet.material,sheet:sheet.number,finish};
  if(!dxf){
    const marks=placements.flatMap(({id})=>piecesById.get(id)?.marks??[])
      .filter(mark=>layers.includes(mark.layer)&&mark.layer!=='CUT_INNER'&&mark.layer!=='CUT_OUTLINE');
    const hasMarks=marks.length>0, hasLines=marks.some(mark=>mark.points.length>1);
    const ids=['cut-feed','cut-power','travel',...(hasMarks?['mark-power']:[]),...(hasLines?['mark-feed']:[])];
    if(!$('mark-duration').reportValidity())return;
    for(const id of ids){
      if(!$(id).reportValidity()||!Number.isSafeInteger($(id).valueAsNumber)||$(id).valueAsNumber<=0){
        status('export-status','Renseigne les vitesses et puissances nécessaires.',true);return;
      }
    }
    Object.assign(job,{feed:$('cut-feed').valueAsNumber,power:$('cut-power').valueAsNumber,
      mark_feed:hasLines?$('mark-feed').valueAsNumber:null,mark_power:hasMarks?$('mark-power').valueAsNumber:null,
      mark_duration:$('mark-duration').value?$('mark-duration').valueAsNumber:null,travel:$('travel').valueAsNumber});
  }
  busy=true;updateButtons();$('open-prepared').hidden=true;status('export-status','Vérification de la planche…');
  try{
    job.sources=sources;job.groups=groups;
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
async function saveNestingProject(copy=false){
  if(busy||worker||!sheets.length||!validOptions(true))return;
  const name=$('project-name').value.trim(), config=options();
  if(!name){status('project-status','Saisis un nom de projet.',true);return;}
  if(!$('project-copies').querySelectorAll('input').length||
      [...$('project-copies').querySelectorAll('input')].some(input=>!input.reportValidity()))return;
  if(unplaced.length){status('project-status','Place les pièces restantes avant d’enregistrer le projet.',true);return;}
  const existing=copy?null:editableProject;
  const savedName=copy&&name===editableProject?.name?name.slice(0,92)+' (copie)':name;
  busy=true;updateButtons();
  status('project-status','Vérification de toutes les planches…');
  try{
    const options={width:config.width,length:config.length,margin:config.margin,gap:config.gap,
      layers:[...selectedLayers],finish:$('finish').value};
    const payload={name:savedName,sources,groups,project_id:existing?.id,revision:existing?.revision,
      editor:{quantities:[...quantities],assignments:[...assignments],mirrorCopies:config.mirrorCopies,
        angles:$('angles').value,effort:$('effort').value},
      sheets:sheets.map(sheet=>({...options,...(sheet.recipe??defaultSheetRecipe(sheet)),
        placements:sheet.placements,material:sheet.material,sheet:sheet.number,copies:sheet.copies??1}))};
    const result=await post('/api/nesting-project',JSON.stringify(payload));
    editableProject={id:result.id,revision:result.revision,name:savedName};
    $('project-name').value=savedName;
    status('project-status',savedName+' · '+sheets.length+' planche(s) enregistrées sur le Pi.');
    loadNestingProjects();
  }catch(error){status('project-status',error.message,true);}
  finally{busy=false;updateButtons();}
}
$('project-save').onclick=()=>saveNestingProject();
$('project-save-copy').onclick=()=>saveNestingProject(true);
async function getNestingData(path){
  const response=await fetch(path), data=await response.json();
  if(!response.ok)throw Error(data.error||'Impossible de charger le projet.');
  return data;
}
async function loadNestingProjects(){
  const picker=$('nesting-project-picker');
  try{
    const data=await getNestingData('/api/projects');
    const editable=(data.projects??[]).filter(project=>project.editable);
    picker.replaceChildren(new Option('Choisir un projet',''),...editable.map(project=>new Option(project.name,String(project.id))));
    picker.value=editableProject?String(editableProject.id):'';
  }catch(error){status('nesting-project-load-status',error.message,true);}
  updateButtons();
}
async function openNestingProject(id){
  if(!id||busy||worker)return;
  if(model&&!confirm('Ouvrir ce projet et remplacer le patron affiché ?'))return;
  busy=true;updateButtons();
  status('nesting-project-load-status','Chargement du projet…');
  try{
    const draft=await getNestingData('/api/nesting-drafts/'+encodeURIComponent(id));
    const editor=draft.editor??{}, settings=draft.sheets[0];
    sources=draft.sources??[{name:draft.name+'.dxf',content:draft.source}];
    groups=draft.groups??[];
    nextGroup=1+Math.max(0,...groups.map(group=>Number(group.id.slice(6))||0));
    quantities=new Map(editor.quantities??[]);
    assignments=new Map(editor.assignments??[]);
    overviewSelection=new Set();
    applyNestingModel(draft.model);
    selectedLayers=new Set(settings.layers);
    for(const key of ['width','length','margin','gap','finish'])$(key).value=String(settings[key]);
    if(editor.angles)$('angles').value=editor.angles;
    if(editor.effort)$('effort').value=editor.effort;
    $('mirror-copies').checked=editor.mirrorCopies!==false;
    sheets=draft.sheets.map(sheet=>({material:sheet.material??'',number:sheet.sheet??1,copies:sheet.copies??1,
      placements:sheet.placements,recipe:Object.fromEntries(Object.keys(recipeFields).map(key=>[key,sheet[key]]))}));
    if(!editor.quantities){
      quantities=new Map(model.pieces.map(piece=>[piece.id,0]));
      for(const sheet of sheets)for(const {id} of sheet.placements){
        quantities.set(id,(quantities.get(id)??0)+1);assignments.set(id,sheet.material);
      }
    }
    editableProject={id:draft.id,revision:draft.revision,name:draft.name};
    $('project-name').value=draft.name;
    $('nesting-project-picker').value=String(draft.id);
    previous=null;unplaced=[];selected=-1;
    showNestingStep('pattern');rebuildSelection();listSheets();showAllSheets();
    status('source-status',sources.map(file=>file.name).join(' · ')+' · '+model.pieces.length+' pièces');
    status('nesting-project-load-status','Projet ouvert · '+draft.name);
    status('project-status','');
  }catch(error){status('nesting-project-load-status',error.message,true);}
  finally{busy=false;updateButtons();}
}
$('nesting-project-picker').onchange=updateButtons;
$('nesting-project-open').onclick=()=>openNestingProject($('nesting-project-picker').value);
const steps={
  pattern:['source-panel','selection'],
  layout:['roll-panel'],
  production:['export-panel','project-panel'],
};
function showNestingStep(step){
  for(const [key,panels] of Object.entries(steps)){
    $(`step-${key}`).setAttribute('aria-pressed',String(key===step));
    for(const panel of panels)$(panel).hidden=key!==step||(panel==='selection'&&!model);
  }
}
for(const step of Object.keys(steps))$(`step-${step}`).onclick=()=>showNestingStep(step);
$('export').onclick=()=>transfer(true);
$('prepare').onclick=()=>transfer(false);
document.documentElement.dataset.nestingReady='true';
status('source-status',sourceHelp);
updateButtons();
Promise.all([loadProfiles(),loadNestingProjects()]).then(()=>{
  const projectId=(globalThis.location?.search??'').match(/[?&]project=(\d+)(?:&|$)/)?.[1];
  if(projectId)openNestingProject(projectId);
});
requestAnimationFrame(()=>{
  new ResizeObserver(resize).observe(canvas);
  updateButtons();
});

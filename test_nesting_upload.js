'use strict';

const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');

class Request {
  constructor() {this.upload={};}
  open(method,path) {this.path=path;}
  setRequestHeader() {}
}

async function test(){
  const nodes=Object.fromEntries(['source-meter','source-percent'].map(id=>[id,{
    removeAttribute(){delete this.value;}
  }]));
  const source=fs.readFileSync(require.resolve('./nesting.js'),'utf8');
  const handlers=source.slice(source.indexOf('function uploadDXF'),source.indexOf("$('source-file').onchange"));
  const app=vm.createContext({XMLHttpRequest:Request,$:id=>nodes[id]});
  vm.runInContext(handlers,app);
  const successful=app.uploadDXF({},app.importProgress);
  assert.equal(successful.request.path,'/api/nesting-import');
  successful.request.upload.onprogress({lengthComputable:true,loaded:50,total:200});
  assert.equal(nodes['source-meter'].value,25);
  assert.equal(nodes['source-percent'].textContent,'25 %');
  successful.request.upload.onload();
  assert.equal(nodes['source-meter'].value,undefined);
  assert.equal(nodes['source-percent'].textContent,'');
  successful.request.status=200;
  successful.request.response={pieces:[{id:'p1'}],layers:[]};
  successful.request.onload();
  assert.equal((await successful.completed).pieces[0].id,'p1');
  const failed=app.uploadDXF({},()=>{});
  failed.request.status=400;
  failed.request.response={error:'DXF invalide'};
  failed.request.onload();
  await assert.rejects(failed.completed,/DXF invalide/);
  const stalled=app.uploadDXF({},()=>{});
  stalled.request.ontimeout();
  await assert.rejects(stalled.completed,/délai prévu/);
  console.log('Import DXF : progression mesurée, analyse, succès, refus et délai vérifiés.');
}
test().catch(error=>{console.error(error);process.exitCode=1;});

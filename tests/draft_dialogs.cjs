// Exact packaged standalone UI and WASM; only synthetic file and Engine replies.
const assert=require('node:assert/strict'), fs=require('node:fs'), http=require('node:http');
const path=require('node:path'), os=require('node:os'), {once}=require('node:events');
const {run}=require('./ui.cjs');

async function main(){
  assert.ok(process.argv[3],'Usage: node tests/draft_dialogs.cjs BINARY WASM');
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'dock-draft-dialogs-')), socket=path.join(dir,'engine.sock');
  process.on('exit',()=>fs.rmSync(dir,{recursive:true,force:true}));
  const engine=http.createServer((req,res)=>{
    const fixtures={'/version':{Version:'26.1.0'},'/containers/json?all=1':[],'/images/json':[],'/networks':[],'/volumes':{Volumes:null}};
    const value=req.method==='GET'&&fixtures[req.url];
    res.writeHead(value?200:404,{'Content-Type':'application/json'});
    res.end(JSON.stringify(value||{message:'Unsupported fixture operation'}));
  }).listen(socket);
  await once(engine,'listening');
  await run(check,{args:['--socket',socket,'--allow-actions','--allow-manage'],allow:[/^Failed to load resource: net::ERR_CONNECTION_RESET$/]});
}

async function check({page,host}){
  const origin=`http://${host}`, reads=[], mutations=[];
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url());
    assert.equal(u.origin,origin);
    if(!u.pathname.startsWith('/api/files')) return route.continue();
    if(req.method()==='POST'){
      assert.match(u.pathname,/^\/api\/files\/(fixture\/deploy|brand-new\/create-deploy)$/);
      mutations.push({path:u.pathname+u.search,body:req.postDataJSON()});
      return route.abort('connectionreset'); // Observed the fictional write, then dropped its response.
    }
    reads.push(u.pathname+u.search);
    if(u.pathname==='/api/files/fixture') return route.fulfill({json:{active:true,managed:true,files:[{name:'compose.yaml',id:'a1'},{name:'override.yaml',id:'b2'}]}});
    if(u.pathname==='/api/files/fixture/show') return route.fulfill({json:{text:'services: {}\n',sha:'sha-'+u.searchParams.get('id')}});
    assert.fail('Unplanned fixture read '+u.href);
  });
  await page.evaluate(()=>history.replaceState(null,'','#files/fixture'));
  const receipt=page.waitForResponse(r=>r.url()===origin+'/client-v1.wasm'&&r.ok());
  const doc=await page.reload();
  assert.match(doc.headers()['content-security-policy'],/script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
  const asset=await receipt;
  assert.equal(asset.headers()['content-type'],'application/wasm');
  assert.deepEqual(await asset.body(),fs.readFileSync(process.argv[3]));
  const btn=(name,scope=page)=>scope.getByRole('button',{name,exact:true});
  const modal=page.locator('dialog.kit[open]'), editor=page.locator('.file-editor textarea');
  const cmd=modal.getByRole('textbox',{name:'Command'});
  const error=text=>modal.getByRole('alert').filter({hasText:text}).waitFor();
  const cancel=async()=>{await btn('Cancel',modal).click();await modal.waitFor({state:'hidden'});};
  const stale='Selection changed. Open the action again to review it.';
  const draft='services:\n  démo: 🐙 e\u0301\n';
  const command='docker run --mystery --extra=ignored -e "X=🐙 e\u0301" example.invalid/demo';
  const converted='services:\n  app:\n    image: "example.invalid/demo"\n    environment: ["X=🐙 e\u0301"]\n';
  const setDraft=text=>editor.evaluate((el,text)=>{el.value=text;el.dispatchEvent(new Event('input',{bubbles:true}));},text);
  await btn('Convert docker run').waitFor();
  await btn('override.yaml').click();
  await page.getByRole('textbox',{name:'override.yaml'}).waitFor();
  assert.equal(await btn('Convert docker run').count(),0);
  await btn('compose.yaml').click();
  await btn('Convert docker run').waitFor();
  const readCount=reads.length;
  await editor.fill(draft);
  await btn('Convert docker run').click();
  await modal.getByText('This replaces the editor text. It does not run the command.',{exact:true}).waitFor();
  await cmd.fill(command); await cancel();
  assert.equal(await editor.inputValue(),draft);

  await btn('Convert docker run').click();
  await cmd.fill('docker ps'); await btn('Convert',modal).click(); await error('Start with docker run.');
  assert.equal(await editor.inputValue(),draft);
  await cmd.fill(command); await setDraft(draft+'# newer\n');
  await btn('Convert',modal).click(); await error(stale);
  assert.equal(await editor.inputValue(),draft+'# newer\n');
  await cancel();
  await btn('Convert docker run').click();
  await cmd.fill(command); await btn('Convert',modal).click(); await modal.waitFor({state:'hidden'});
  assert.equal(await editor.inputValue(),converted);
  await page.getByRole('status').filter({hasText:'Not converted: --mystery, --extra. Review the image and options.'}).waitFor();
  assert.equal(reads.length,readCount); assert.deepEqual(mutations,[]);
  console.log('PASS conversion visibility, explicit replacement, cancellation, invalid command, stale draft and exact Unicode; no file requests');

  await btn('Save and deploy').click();
  await modal.getByText('Docker will start or replace containers using these files.',{exact:true}).waitFor();
  await cancel();
  await btn('Save and deploy').click(); await setDraft(draft);
  await btn('Deploy',modal).click(); await error(stale); await cancel();
  assert.deepEqual(mutations,[]);
  await btn('Save and deploy').click(); await btn('Deploy',modal).click();
  await error(/The action result is unknown/);
  await btn('Deploy',modal).click(); await error(stale);
  assert.equal(await editor.inputValue(),draft);
  const existing={path:'/api/files/fixture/deploy?id=a1',body:{text:draft,sha:'sha-a1'}};
  assert.deepEqual(mutations,[existing]);
  await cancel();

  page.once('dialog',d=>d.accept()); // Explicitly discard the old drawer's draft for this unrelated test.
  await page.evaluate(()=>HD.go('files/+'));
  const name=page.getByRole('textbox',{name:'Stack name',exact:true});
  await name.fill('../bad'); await btn('Save and deploy').click();
  await btn('Deploy',modal).click(); await error(/Use lowercase letters/); await cancel();
  await name.fill('first-name'); await btn('Save and deploy').click();
  await name.evaluate(el=>{el.value='brand-new';el.dispatchEvent(new Event('input',{bubbles:true}));});
  await btn('Deploy',modal).click(); await error(stale); await cancel();
  assert.deepEqual(mutations,[existing]);
  await editor.fill(converted);
  await btn('Save and deploy').click(); await btn('Deploy',modal).click(); await error(/The action result is unknown/);
  await btn('Deploy',modal).click(); await error(stale);
  assert.equal(await editor.inputValue(),converted);
  await cancel();
  await page.clock.install(); await page.clock.fastForward(5000);
  assert.deepEqual(mutations,[existing,{path:'/api/files/brand-new/create-deploy',body:{text:converted,sha:''}}]);
  console.log('PASS deploy cancellation, stale draft/name, invalid new name, and two exact confirmed payloads; two lost acknowledgements, no retry');
}

main().catch(e=>{console.error(e);process.exit(1);});

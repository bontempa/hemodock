// Compose workspace access and read-only opening in the exact packaged Chromium UI.
const assert=require('node:assert/strict'), fs=require('node:fs'), http=require('node:http');
const path=require('node:path'), os=require('node:os'), {once}=require('node:events');
const {run}=require('./ui.cjs');
const starter='services:\n  web:\n    image: nginx:alpine\n    ports:\n      - "8080:80"\n';
const prefix='/api/files/fixture';
const note='Synthetic metadata: <keep literal>.';
async function main(){
  assert.ok(process.argv[3],'Usage: node tests/file_workspace.cjs BINARY WASM');
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'dock-file-workspace-')), socket=path.join(dir,'engine.sock');
  process.on('exit',()=>fs.rmSync(dir,{recursive:true,force:true}));
  const engine=http.createServer((req,res)=>{
    const fixtures={'/version':{Version:'26.1.0'},'/containers/json?all=1':[],'/images/json':[],'/networks':[],'/volumes':{Volumes:null}};
    const value=req.method==='GET'&&fixtures[req.url];
    res.writeHead(value?200:404,{'Content-Type':'application/json'});
    res.end(JSON.stringify(value||{message:'Unsupported fixture operation'}));
  }).listen(socket);
  await once(engine,'listening');
  await run(check,{args:['--socket',socket,'--allow-actions','--allow-manage']});
}

async function check({page,host}){
  const origin=`http://${host}`, reads=[], writes=[];
  let manager=true, overviewPolls=0;
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url()), p=u.pathname;
    assert.equal(u.origin,origin);
    if(p==='/api/overview') {
      const response=await route.fetch();
      assert.ok(response.ok());
      overviewPolls++;
      return route.fulfill({response,json:{...await response.json(),manage_allowed:manager,level:manager?5:1}});
    }
    if(!p.startsWith('/api/files')) return route.continue();
    if(req.method()!=='GET'){
      writes.push([req.method(),p]);
      return route.fulfill({status:403,json:{error:'No mutations allowed in this fixture'}});
    }
    reads.push(p+u.search);
    if(p==='/api/files') return route.fulfill({json:['fixture']});
    if(p===prefix) return route.fulfill({json:{active:true,managed:true,notes:[note],files:[{name:'compose.yaml',id:'a1'},{name:'override.yaml',id:'b2'}]}});
    if(p===prefix+'/show') {
      assert.equal(manager,true,'viewer must not request contents');
      const id=u.searchParams.get('id'); assert.ok(['a1','b2'].includes(id));
      return route.fulfill({json:{text:id==='a1'?'services: {}\n':'# Override 🐙\n',sha:'sha-'+id}});
    }
    assert.fail('Unplanned file read '+u.href);
  });
  await page.evaluate(()=>history.replaceState(null,'','#files'));
  const getting=page.waitForResponse(r=>r.url()===origin+'/client-v1.wasm'&&r.ok());
  const doc=await page.reload();
  assert.match(doc.headers()['content-security-policy'],/script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
  const asset=await getting;
  assert.equal(asset.headers()['content-type'],'application/wasm');
  assert.deepEqual(await asset.body(),fs.readFileSync(process.argv[3]));
  const button=name=>page.getByRole('button',{name,exact:true});
  const textbox=name=>page.getByRole('textbox',{name,exact:true});
  const status=text=>page.getByRole('status').filter({hasText:text});
  const nav=to=>page.evaluate(to=>HD.go(to),to);
  const draft='services:\n  démo: 🐙 e\u0301\n';
  const freshHint='Write your Compose file or convert a docker run command.';
  await button('fixture').waitFor();
  assert.deepEqual(reads,['/api/files']);
  await button('New stack').click();
  await status(freshHint).waitFor();
  assert.equal(await textbox('compose.yaml').inputValue(),starter);
  assert.equal(await textbox('Stack name').getAttribute('maxlength'),'128');
  assert.equal(await textbox('Stack name').inputValue(),'');
  await button('Create stack').waitFor();
  assert.deepEqual(reads,['/api/files']);
  await textbox('Stack name').fill('draft-only');
  await textbox('compose.yaml').fill(draft);
  const afterPoll=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/overview'&&r.ok());
  await afterPoll;
  assert.equal(await textbox('Stack name').inputValue(),'draft-only');
  assert.equal(await textbox('compose.yaml').inputValue(),draft);
  let cancelled=page.waitForEvent('dialog');
  const back=button('All stacks').click();
  const question=await cancelled;
  assert.equal(question.message(),'Discard unsaved changes?'); await question.dismiss(); await back;
  await page.waitForURL('**/#files/+');
  assert.equal(await textbox('compose.yaml').inputValue(),draft);
  assert.deepEqual(reads,['/api/files']);
  page.once('dialog',d=>d.accept()); await button('All stacks').click();
  await button('fixture').click();
  await textbox('compose.yaml').waitFor();
  assert.equal(await textbox('compose.yaml').inputValue(),'services: {}\n');
  assert.deepEqual(reads,['/api/files','/api/files',prefix,prefix+'/show?id=a1']);
  assert.equal(await button('compose.yaml').getAttribute('aria-pressed'),'true');
  await button('override.yaml').click();
  assert.equal(await textbox('override.yaml').inputValue(),'# Override 🐙\n');
  assert.equal(await button('override.yaml').getAttribute('aria-pressed'),'true');
  await textbox('override.yaml').fill(draft);
  const before=overviewPolls;
  await page.waitForResponse(r=>new URL(r.url()).pathname==='/api/overview'&&r.ok());
  assert.ok(overviewPolls>before);
  assert.equal(await textbox('override.yaml').inputValue(),draft);
  assert.equal(await button('override.yaml').getAttribute('aria-pressed'),'true');
  assert.deepEqual(writes,[]);
  console.log('PASS manager catalog, exact local starter, default and explicit file selection, cancelled navigation and draft retention; no open writes');

  await button('Save and deploy').click();
  await page.getByRole('dialog').getByText('Save and deploy?',{exact:true}).waitFor();
  const viewerReads=reads.length;
  manager=false;
  await status('You need permission to manage stacks to open these files.').waitFor();
  await page.getByRole('dialog').waitFor({state:'hidden'});
  assert.equal(await page.locator('.file-editor').count(),0);
  assert.equal(await button('compose.yaml').count(),0);
  await page.getByText('compose.yaml',{exact:true}).waitFor();
  await page.getByText(note,{exact:true}).waitFor();
  assert.equal(await button('New stack').count(),0);
  assert.deepEqual(reads.slice(viewerReads),[prefix]);
  await nav('files/+');
  await status('You need permission to manage stacks.').waitFor();
  assert.equal(await textbox('Stack name').count(),0);
  assert.deepEqual(reads.slice(viewerReads),[prefix]);
  await nav('files/INVALID');
  await page.getByRole('heading',{name:'Invalid stack name'}).waitFor();
  assert.deepEqual(reads.slice(viewerReads),[prefix]);
  assert.deepEqual(writes,[]);
  console.log('PASS viewer metadata only, downgrade removed draft and closed confirmation, new stack and invalid route issue no file call; zero writes');
}
main().catch(e=>{console.error(e);process.exit(1);});

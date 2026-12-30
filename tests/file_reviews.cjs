// Packaged Chromium exercising the real files drawer with fictional Engine and API replies.
const assert=require('node:assert/strict'), fs=require('node:fs'), http=require('node:http');
const path=require('node:path'), os=require('node:os'), {once}=require('node:events');
const {run}=require('./ui.cjs');
const opts={a:'1750000000000000000',b:'1740000000000000000',forged:'1730000000000000000'};
const files=[{id:'a1',name:'compose.yaml'},{id:'b2',name:'override.yaml'}];
const hold=()=>{
  let enter,release;
  const entered=new Promise(r=>{enter=r;}), released=new Promise(r=>{release=r;});
  return {entered,enter,released,release};
};

async function main(){
  assert.ok(process.argv[3],'Usage: node tests/file_reviews.cjs BINARY WASM');
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'dock-file-reviews-')), socket=path.join(dir,'engine.sock');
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
  const origin=`http://${host}`, reads=[], writes=[];
  let pendingVersion, pendingPreview, empty=false;
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url());
    assert.equal(u.origin,origin);
    if(!u.pathname.startsWith('/api/files')) return route.continue();
    const [, , ,stack,op]=u.pathname.split('/'), id=u.searchParams.get('id'), version=u.searchParams.get('version');
    assert.ok(['fixture','rescue','idle'].includes(stack));
    if(req.method()==='POST'){
      writes.push({path:u.pathname+u.search,body:req.postDataJSON()});
      return route.abort('connectionreset'); // Fixture recorded the effect, then lost the acknowledgement.
    }
    reads.push({stack,op,id,version});
    if(!op) return route.fulfill({json:{files,active:stack!=='idle',managed:true,recover:stack==='rescue'}});
    if(op==='versions') return route.fulfill({json:empty?[]:[opts.a,'malformed',opts.b]});
    if(op==='show'){
      assert.ok(files.some(f=>f.id===id));
      if(version===opts.a&&pendingVersion){pendingVersion.enter();await pendingVersion.released;}
      assert.ok(!version||[opts.a,opts.b].includes(version));
      return route.fulfill({json:{sha:'sha-'+id,text:version?(version===opts.a?'# 旧\n':'# 🐙 e\u0301\n'):'services: {}\n'}});
    }
    if(op==='preview'){
      if(pendingPreview){pendingPreview.enter();await pendingPreview.released;}
      return route.fulfill({json:['Keep the named volume <literal>.']});
    }
    assert.fail('Unplanned fixture read '+u.href);
  });
  const go=stack=>page.evaluate(stack=>HD.go('files/'+stack),stack);
  const btn=(name,scope=page)=>scope.getByRole('button',{name,exact:true});
  const modal=page.locator('dialog.kit[open]');
  const editor=page.locator('.file-editor textarea');
  const cancel=async()=>{await btn('Cancel',modal).click();await modal.waitFor({state:'hidden'});};
  const error=text=>modal.getByRole('alert').filter({hasText:text}).waitFor();
  const stale='Selection changed. Open the action again to review it.';
  await page.evaluate(()=>history.replaceState(null,'','#files/fixture'));
  const fetching=page.waitForResponse(r=>r.url()===origin+'/client-v1.wasm'&&r.ok());
  const doc=await page.reload();
  assert.match(doc.headers()['content-security-policy'],/script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
  const asset=await fetching;
  assert.equal(asset.headers()['content-type'],'application/wasm');
  assert.deepEqual(await asset.body(),fs.readFileSync(process.argv[3]));
  await editor.waitFor();

  empty=true;
  await btn('Versions').click();
  await page.getByText('No previous versions yet.',{exact:true}).waitFor();
  empty=false;
  pendingVersion=hold();
  await btn('Versions').click();
  await pendingVersion.entered;
  const picker=modal.getByRole('combobox',{name:'Saved before'}), approve=btn('Restore version',modal);
  assert.deepEqual(await picker.locator('option').evaluateAll(nodes=>nodes.map(n=>n.value)),[opts.a,opts.b]);
  assert.equal(await approve.isDisabled(),true);
  await picker.selectOption(opts.b);
  const diff=modal.locator('.file-diff');
  await diff.getByText('+# 🐙 e\u0301',{exact:true}).waitFor();
  const drained=page.waitForResponse(r=>r.url().endsWith('&version='+opts.a));
  pendingVersion.release(); await drained;
  await diff.getByText('+# 🐙 e\u0301',{exact:true}).waitFor();
  await picker.evaluate((el,v)=>{el.append(new Option('forged version',v));el.value=v;el.dispatchEvent(new Event('change'));},opts.forged);
  await modal.getByText('Choose a saved version from this file.',{exact:true}).waitFor();
  assert.equal(await approve.isDisabled(),true);
  assert.ok(!reads.some(x=>x.version===opts.forged));
  await cancel();

  pendingPreview=hold();
  await btn('Duplicate').click(); await pendingPreview.entered;
  await btn('override.yaml').click();
  await page.getByRole('textbox',{name:'override.yaml'}).waitFor();
  pendingPreview.release(); pendingPreview=null;
  await page.getByText(stale,{exact:true}).waitFor();
  assert.equal(await modal.count(),0);
  await btn('compose.yaml').click();
  await btn('Duplicate').click();
  await modal.getByText('Keep the named volume <literal>.',{exact:true}).waitFor();
  let target=modal.getByRole('textbox',{name:'New stack name'});
  await target.fill('../../bad'); await btn('Duplicate',modal).click(); await error(/Use lowercase letters/);
  await target.fill('fixture'); await btn('Duplicate',modal).click(); await error(/Choose a different stack name/);
  await cancel();
  await btn('Rename').click();
  await modal.getByText(/Shared variables follow the stack/).waitFor();
  await cancel();
  await go('rescue');
  await btn('Recover rename').click();
  await modal.getByText(/Both folders and all volumes are kept/).waitFor();
  await cancel();
  await go('idle');
  await btn('Delete folder').click();
  await modal.getByText('Remove the managed folder and its files: compose.yaml, override.yaml. Saved versions are kept.',{exact:true}).waitFor();
  await go('rescue');
  await btn('Recover rename').waitFor({state:'attached'});
  await btn('Delete folder',modal).click(); await error(stale); await cancel();
  await go('idle'); await btn('Delete folder').click(); await cancel();
  assert.deepEqual(writes,[]);
  console.log('PASS all five review cancellations, stale preview and stale confirmation, invalid names/version; zero mutation requests');

  const expected=[];
  async function lose(op,label,accept,body,stack='fixture',version=''){
    await btn(label).click();
    if(body.target) await modal.getByRole('textbox',{name:'New stack name'}).fill('  '+body.target+'  ');
    if(version){await picker.selectOption(version);await diff.getByText('+# 🐙 e\u0301',{exact:true}).waitFor();}
    const url=`/api/files/${stack}/${op}?id=a1`+(version?'&version='+version:'');
    await btn(accept,modal).click();
    await error(/The action result is unknown/);
    expected.push({path:url,body});
    assert.deepEqual(writes,expected);
    await btn(accept,modal).click(); await error(stale); // Same review cannot dispatch again.
    assert.deepEqual(writes,expected);
    assert.equal(await editor.inputValue(),'services: {}\n');
    await cancel();
  }
  await go('fixture');
  await lose('restore','Versions','Restore version',{sha:'sha-a1'},'fixture',opts.b);
  await lose('duplicate','Duplicate','Duplicate',{target:'fictional-copy',sha:'sha-a1'});
  await lose('rename','Rename','Rename',{target:'fictional-rename',sha:'sha-a1'});
  await go('rescue'); await lose('recover','Recover rename','Restore stack',{confirm:'rescue'},'rescue');
  await go('idle'); await lose('delete','Delete folder','Delete folder',{confirm:'idle'},'idle');
  assert.equal(writes.length,5);
  console.log('PASS five exact confirmed payloads; five lost acknowledgements; zero automatic or same-review resubmissions');
}

main().catch(e=>{console.error(e);process.exit(1);});

// Exercise the shipped embedded page and its matching WASM against fictional replies only.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const net=require('node:net');
const http=require('node:http');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const {chromium}=require('playwright');

async function freePort(){
  const socket=net.createServer().listen(0,'127.0.0.1');
  await once(socket,'listening');
  const port=socket.address().port;
  await new Promise(resolve=>socket.close(resolve));
  return port;
}
async function shipped(binary,wasm){
  const state=fs.mkdtempSync(path.join(os.tmpdir(),'dock-inventory-'));
  const ui=await freePort();
  const token = path.join(state, 'token');
  fs.writeFileSync(token, 'a'.repeat(64) + '\n', {mode:0o600});
  const child=spawn(binary,['--socket',path.join(state,'absent.sock'),'--state',state,'serve',
    '--port', String(ui), '--token-file', token, '--allow-host', 'fixture.test','--passkey-origin','https://fixture.test'],{stdio:'ignore'});
  const exited=once(child,'exit');
  const get=url=>new Promise(resolve=>{
    http.get({hostname:'127.0.0.1',port:ui,path:url,headers:{Host:'fixture.test'}},res=>{
      const data=[];res.on('data',x=>data.push(x));res.on('end',()=>resolve([res.statusCode,res.headers,Buffer.concat(data)]));
    }).on('error',()=>resolve(null));
  });
  try{
    let main;
    for(let i=0;!main&&i<100;i++){
      assert.equal(child.exitCode,null);
      main=await get('/');
      if(!main)await new Promise(resolve=>setTimeout(resolve,30));
    }
    assert.equal(main?.[0],200);
    const csp=main[1]['content-security-policy'];
    assert.match(csp, /script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
    const [code,headers,bytes]=await get('/client-v1.wasm');
    assert.equal(code,200);
    assert.equal(headers['content-type'],'application/wasm');
    assert.deepEqual(bytes,fs.readFileSync(wasm));
    assert.deepEqual(WebAssembly.Module.imports(new WebAssembly.Module(bytes)),[]);
    return {html:main[2],csp,wasm:bytes};
  }finally{child.kill();await exited;fs.rmSync(state,{recursive:true,force:true})}
}

const backup='fixture&last.tar.gz', saved=Buffer.from('not a real backup');
async function check(page,asset,origin){
  const mount='/fixture/dock/', archive=Buffer.from('not a real image archive');
  const writes=[], imports=[], errors=[], jobs=[];
  let review=0, wasmLoads=0, pending=['web'], df=0, follow=0, refreshed=0;
  const c={name:'web',image:'fixture:v1',state:'exited',ports:[],stack:''};
  const published='registry.invalid/team/fixture:v2';
  const image={id:'sha256:'+'a'.repeat(64),tags:['fixture:v1',published],size:22,created:2,used:false};
  const overview={docker:'fixture',level:5,actions_allowed:true,manage_allowed:true,shell_allowed:false,
    stacks:[],containers:[c],usage:[],cores:2,memory:1000,step:5,now:10,
    dashboard:{children:[],loose:[0],loose_running:0,running:[],stopped:[0],attention:[],engine_attention:[],unhealthy:0,engine_unhealthy:0,restarting:0,blocked:0}};
  const config={Image:'fixture:v1',Env:['MODE=fixture'],Healthcheck:{Test:['CMD','true']},
    HostConfig:{Memory:1048576,NanoCpus:250000000,RestartPolicy:{Name:'always'},Privileged:true,PortBindings:{'80/tcp':[{HostPort:'8080'}]}}};
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',async r=>{
    const req=r.request(),u=new URL(req.url()),key=u.pathname,post=req.method()==='POST';
    const json=(data,status=200)=>r.fulfill({status,json:data});
    if(u.origin!==origin){errors.push(u.origin);return r.abort()}
    if(key===mount)return r.fulfill({contentType:'text/html',body:asset.html,headers:{'content-security-policy':asset.csp}});
    if(key===mount+'client-v1.wasm'){wasmLoads++;return r.fulfill({contentType:'application/wasm',body:asset.wasm})}
    if(key==='/passkey/activity'||key==='/api/stream')return r.fulfill({status:204});
    if(key==='/api/transfer/image'&&post){
      assert.equal(req.headers()['x-hemodock'],'1');
      assert.deepEqual(req.postDataBuffer(),archive);
      const token=u.searchParams.get('replace');
      imports.push(token);
      if(!token||token==='fixture-second'){
        const id=++review;
        return json({error:id===3?'Tags changed. Review again.':'Confirm the archive tags.',
          confirmation:id===1?'fixture-first':id===2?'fixture-second':'fixture-third',tags:['fixture:v1'],
          moves:[{tag:'fixture:v1',old:id===3?'other':'before',incoming:'after'}]},409);
      }
      assert.equal(token,'fixture-third');
      return json({created:['new:v1'],moved:['fixture:v1'],unchanged:['kept:v1']});
    }
    if(key==='/api/transfer/volume-backup'){
      assert.equal(u.searchParams.get('file'),backup);
      if(post){assert.equal(req.headers()['x-hemodock'],'1');assert.deepEqual(req.postDataBuffer(),saved);writes.push([key,backup]);return json({});}
      return r.continue();
    }
    if(!post){
      if(req.method()==='GET'&&key==='/passkey/status'&&u.search==='')return json({setup:true,signed:false,token:false,back:''});
      if(key==='/api/overview')return json(overview);
      if(key==='/api/control/pending')return json(pending);
      if(key==='/api/control/gpu')return json(true);
      if(key==='/api/control/config/web')return json({id:'fixture-id',config,running:false,missing:true});
      if(key==='/api/images')return json([image]);
      if(key==='/api/inventory/image/users'||key==='/api/inventory/image/history'){
        assert.equal(u.searchParams.get('name'),image.id);
        return json(key.endsWith('/users')?[]:[{id:image.id,created:2,size:10}]);
      }
      if(key==='/api/inventory/volume/backups')return json({directory:'/fixture/backups',files:[backup]});
      if(key==='/api/inventory/system/df'){
        if(u.searchParams.has('refresh'))refreshed++;
        if(++df===1)return json(null);
        return json([{kind:'volume',id:'volume:data',name:'data',bytes:8,available:true,stack:'demo'}]);
      }
      if(key==='/api/jobs'){
        if(jobs.some(j=>j.action==='clean')){
          follow++;
          return json([{id:900,state:'ok',action:'clean',output:'Wrong sibling'},...jobs.map(j=>j.action==='clean'&&follow===1?{...j,state:'running'}:j)]);
        }
        return json(jobs);
      }
      if(key==='/api/job')return json(jobs.find(j=>String(j.id)===u.searchParams.get('id'))||null);
      if(key==='/api/icons')return json({});
      if(['/api/volumes','/api/networks','/api/history','/api/updates/available','/api/servers'].includes(key))return json([]);
    }else if(['/api/control/recreate','/api/control/recover','/api/inventory/image/push','/api/inventory/volume/restore','/api/inventory/system/clean'].includes(key)){
      const value=req.postDataJSON(),action=key.split('/').at(-1);
      const job={id:jobs.length+1,state:'ok',action,kind:'fixture',target:'fixture',seconds:0,output:'Done'};
      if(action==='recover')pending=[];
      writes.push([key,value]);jobs.push(job);return json(job);
    }
    errors.push(req.method()+' '+key);
    return r.abort();
  });
  const btn=(name,root=page)=>root.getByRole('button',{name,exact:true});
  const modal=page.locator('dialog[open]').last();
  const field=name=>modal.locator(`[name=${name}]`);
  const title=name=>modal.getByRole('heading',{name,exact:true}).waitFor();
  const error=text=>modal.getByRole('alert').filter({hasText:text}).waitFor();
  const click=name=>btn(name,modal).click();
  const cancel=()=>click('Cancel');
  const upload=async(label,name,buffer)=>{
    const next=page.waitForEvent('filechooser');
    await btn(label).click();
    await (await next).setFiles({name,mimeType:'application/octet-stream',buffer});
  };
  const post=async(label,key)=>{
    const next=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===key);
    await click(label);
    assert.equal((await next).status(),200);
  };
  await page.goto(origin+mount+'#create');
  await upload('Upload image','fixture.tar',archive);
  await title('Review image import');
  assert.match(await modal.innerText(),/Archive tags: fixture:v1[\s\S]*Current: before[\s\S]*Incoming: after/);
  await cancel();
  assert.deepEqual(imports,[null]);
  await upload('Upload image','fixture.tar',archive);
  await title('Review image import');
  await click('Replace tags');
  await modal.getByText('Current: other',{exact:true}).waitFor();
  assert.deepEqual(imports,[null,null,'fixture-second']);
  await post('Replace tags','/api/transfer/image');
  await title('Image uploaded');
  assert.match(await modal.innerText(),/Created: new:v1[\s\S]*Moved: fixture:v1[\s\S]*Unchanged: kept:v1/);
  await click('Done');
  assert.deepEqual(imports,[null,null,'fixture-second','fixture-third']);

  await page.evaluate(()=>HD.go('images'));
  await btn('Manage image fixture:v1').click();
  assert.match(await modal.innerText(),/Layer history[\s\S]*sha256:aaaaaaaaaaaa\b/);
  await modal.getByRole('button',{name:'Remove '+published,exact:true}).waitFor();
  await click('Push');await title('Push image');await field('ref').selectOption(published);
  await click('Continue');await title('Push image?');
  assert.match(await modal.innerText(),/to registry\.invalid\/team\/fixture:v2\?/);
  await post('Push','/api/inventory/image/push');
  assert.deepEqual(writes.at(-1),['/api/inventory/image/push',{name:published}]);
  await page.evaluate(()=>HD.go('create'));

  await upload('Upload backup',backup,saved);
  await page.getByText('Saved '+backup+'.',{exact:true}).waitFor();
  await btn('Download backup').click();
  await title('Download a volume backup');
  const downloading=page.waitForEvent('download');
  await click('Download');
  const file=await downloading;
  assert.equal(file.suggestedFilename(),backup);
  assert.deepEqual(fs.readFileSync(await file.path()),saved);
  await btn('Restore a volume').click();
  await title('Restore a volume');
  assert.match(await modal.innerText(),/Backups on this machine: \/fixture\/backups/);
  await field('name').fill('replacement');
  await post('Restore','/api/inventory/volume/restore');
  assert.deepEqual(writes.at(-1),['/api/inventory/volume/restore',{name:'replacement',value:backup}]);

  await btn('Recover web').click();
  await title('Recover web?');
  assert.match(await modal.innerText(),/Restore the original container/);
  await cancel();
  assert.equal(writes.filter(([p])=>p.endsWith('/recover')).length,0);
  await btn('Recover web').click();
  await post('Recover','/api/control/recover');
  assert.deepEqual(writes.at(-1),['/api/control/recover',{name:'web'}]);

  // Use the shipped container action hook; only its container record is fictional.
  await page.evaluate(c=>HD.hooks.containerAction.find(x=>x.title==='Configure').run(c),c);
  await btn('Edit and recreate',modal).click();
  await title('Edit and recreate web');
  assert.equal(await field('Memory').inputValue(),'1');
  assert.equal(await field('NanoCpus').inputValue(),'0.25');
  assert.equal(await field('gpu').inputValue(),'keep');
  assert.equal(await field('keepDefaults').getAttribute('required'),'');
  await field('keepDefaults').check();
  await click('Replace container');await error('Change a setting first.');
  await field('PortBindings').fill('{');
  await click('Replace container');await error('Check the JSON in Published ports.');
  await field('PortBindings').fill('{"443/tcp":[{"HostPort":"8443"}]}');
  await field('gpu').selectOption('count');await field('gpuValue').fill('1025');
  await click('Replace container');await error('Enter a GPU count from 1 to 1024.');
  await field('gpu').selectOption('ids');await field('gpuValue').fill('foo,foo');
  await click('Replace container');await error('Enter distinct GPU IDs.');
  await field('gpuValue').fill('foo, bar');
  await field('Memory').fill('1.5');await field('Healthcheck').fill('');
  assert.equal(writes.filter(([p])=>p.endsWith('/recreate')).length,0);
  await post('Replace container','/api/control/recreate');
  assert.deepEqual(writes.at(-1),['/api/control/recreate',{name:'web',id:'fixture-id',start:false,keepDefaults:true,
    config:{ExposedPorts:{'443/tcp':{}},Healthcheck:{Test:['NONE']},HostConfig:{Memory:1572864,PortBindings:{'443/tcp':[{HostPort:'8443'}]},DeviceRequests:[{Count:0,DeviceIDs:['foo','bar'],Capabilities:[['gpu']]}]}}}]);
  await title('Container actions');await click('Done');

  await page.evaluate(()=>HD.go('cleanup'));
  await page.getByRole('checkbox',{name:/data/}).check();
  await btn('Remove selected').click();
  await field('confirm').fill('Delete');await click('Remove selected');await error('Type delete to confirm.');
  await field('confirm').fill('delete');await post('Remove selected','/api/inventory/system/clean');
  await page.getByText('Clean up complete. Done',{exact:true}).waitFor();
  assert.deepEqual(writes.at(-1),['/api/inventory/system/clean',{ids:['volume:data'],confirm:'delete'}]);
  assert.ok(follow>=2);assert.equal(refreshed,1);
  assert.equal(writes.length,6);
  assert.equal(wasmLoads,1);
  assert.deepEqual(errors,[]);
}

(async()=>{
  const [binary,wasm]=process.argv.slice(2);
  assert.ok(binary&&wasm,'Usage: node tests/dock_inventory.cjs BINARY WASM');
  const asset=await shipped(path.resolve(binary),path.resolve(wasm));
  const browser=await chromium.launch({executablePath:process.env.HEMODOCK_TEST_BROWSER});
  // Chrome can issue an anchor download outside Playwright's page routing.
  let downloaded=0;
  const server=http.createServer((req,res)=>{
    const u=new URL(req.url,'http://fixture.test');
    if(req.method!=='GET'||u.pathname!=='/api/transfer/volume-backup'||u.searchParams.get('file')!==backup){res.writeHead(404).end();return}
    downloaded++;
    res.writeHead(200,{'content-type':'application/octet-stream','content-disposition':`attachment; filename="${backup}"`}).end(saved);
  }).listen(0,'127.0.0.1');
  try{
    await once(server,'listening');
    const page=await browser.newPage({viewport:{width:820,height:900}});
    page.setDefaultTimeout(7000);
    await check(page,asset,`http://127.0.0.1:${server.address().port}`);
    assert.equal(downloaded,1);
    console.log('PASS embedded Blood inventory: image approval and changed plan, backup upload/download/restore, recovery, replacement diff and cleanup job');
  }finally{await browser.close();await new Promise(resolve=>server.close(resolve))}
})().catch(e=>{console.error(e);process.exitCode=1});

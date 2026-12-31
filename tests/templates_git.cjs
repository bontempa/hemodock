// Exercise the packaged Apps and Git UI against recording, synthetic API replies.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const {chromium} = require('playwright');

async function freePort() {
  const server = net.createServer().listen(0, '127.0.0.1');
  await once(server,'listening');
  const {port} = server.address();
  await new Promise(resolve=>server.close(resolve));
  return port;
}

async function packaged(binary, wasmPath) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'dock-templates-git-'));
  const upstream = await freePort();
  const token = path.join(dir, 'token');
  fs.writeFileSync(token, 'a'.repeat(64) + '\n', {mode:0o600});
  const child = spawn(binary,['--socket',path.join(dir,'absent.sock'),'--state',dir,'serve',
    '--port', String(upstream), '--token-file', token, '--allow-host', 'fixture.test','--passkey-origin','https://fixture.test'],
  {stdio:['ignore','ignore','inherit']});
  const done = once(child,'exit');
  const get = pathname => new Promise(resolve=>{
    http.get({hostname:'127.0.0.1',port:upstream,path:pathname,headers:{Host:'fixture.test'}},res=>{
      const b=[];
      res.on('data',x=>b.push(x));
      res.on('end',()=>resolve({status:res.statusCode,headers:res.headers,body:Buffer.concat(b)}));
    }).on('error',()=>resolve(null));
  });
  try {
    let html;
    for(let i=0;i<100&&!html;i++) {
      assert.equal(child.exitCode,null);
      html=await get('/');
      if(!html)await new Promise(resolve=>setTimeout(resolve,30));
    }
    assert.equal(html?.status,200);
    const {status,headers,body}=await get('/client-v1.wasm');
    assert.equal(status,200);
    assert.equal(headers['content-type'],'application/wasm');
    const csp=html.headers['content-security-policy'];
    assert.match(csp,/script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
    assert.deepEqual(body,fs.readFileSync(wasmPath));
    assert.deepEqual(WebAssembly.Module.imports(new WebAssembly.Module(body)),[]);
    return {html:html.body,csp,wasm:body};
  } finally { child.kill('SIGTERM'); await done; fs.rmSync(dir,{force:true,recursive:true}); }
}

const host='http://127.0.0.1:1', mount='/fixture/dock/';
const prefix='/api/git/fixture-source/';
const hex = n => n.repeat(40);
const tip=hex('a'), old=hex('b'), deployed=hex('c'), foreign=hex('d');
const pass='fictional_pass_123', token='synthetic-token-test', envPath='/synthetic/env-host-only';
const inline='services: {}\n# synthetic-inline-body';
const envValue='synthetic-value-"\n☃';
const template={name:'Demo Kit',description:'Fictional café preview',category:'Local',site:'http://fixture.invalid',notes:'Preview only.',port:'8080',
  text:"# 🧪 synthetic-opaque-template\nports: ['127.0.0.1:{{PORT}}:80']\n{{DATA}} {{TZ}}\n{{PASSWORD}} {{SECRET}} {{SECRET}} {{DBPASS}} {{UNTOUCHED}}"};
const source={name:'fixture-source',url:'https://fixture.invalid/unreachable/repo.git',env:envPath,branch:'main',folder:'.',file:'compose.yaml',
  minutes:0,auto:false,webhook:true,credential:true,checked:10,head:tip,deployed,history:[deployed,old],behind:2,
  commits:`${tip} tip\n${old} older <img src=x>\n${'A'.repeat(40)} invalid case\ninvalid fragment`,files:'M compose.yaml',conflict:true};

function abi(wasm) {
  const ex=new WebAssembly.Instance(new WebAssembly.Module(wasm)).exports;
  ex.__wasm_call_ctors?.();
  const row=i=>({title:`Synthetic ${i}`,name:'',kind:1,files:[],image:'fixture/'+('a'.repeat(240)),manual:[],ports:[],env:[]});
  const input=Buffer.from(JSON.stringify({parsed:true,version:'2',templates:Array.from({length:101},(_,i)=>row(i)),existing:[]}));
  const p=ex.blood_alloc(input.length,16), tiny=ex.blood_alloc(1,16);
  new Uint8Array(ex.memory.buffer,p,input.length).set(input);
  new Uint8Array(ex.memory.buffer,tiny,1)[0]=37;
  const n=Number(ex.hd_client_v1(92,p,input.length,tiny,1));
  assert.ok(n>16384);
  assert.equal(new Uint8Array(ex.memory.buffer,tiny,1)[0],37);
  const a=ex.blood_alloc(n,16), b=ex.blood_alloc(n,16);
  assert.equal(Number(ex.hd_client_v1(92,p,input.length,a,n)),n);
  assert.equal(Number(ex.hd_client_v1(92,p,input.length,b,n)),n);
  const output=Buffer.from(ex.memory.buffer,a,n);
  assert.deepEqual(output,Buffer.from(ex.memory.buffer,b,n));
  const result=JSON.parse(output);
  assert.equal(result.apps.length,100);
  assert.match(result.report,/Skipped: Synthetic 100: import limit/);
  console.log('PASS compiled import limit and deterministic short-buffer retry');
}

async function drive(page, shipped) {
  const jobs=[], writes=[], issues=[];
  let wasmLoads=0, gitJobReads=0, failGit=true;
  const view = {docker:'fixture',level:5,actions_allowed:true,manage_allowed:true,shell_allowed:false,stacks:[],containers:[],usage:[],
    cores:2,memory:100,step:5,now:10,dashboard:{children:[],loose:[],loose_running:0,running:[],stopped:[],attention:[],engine_attention:[]}};
  page.on('pageerror',e=>issues.push(e.message));
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url()), key=u.pathname;
    if(u.origin!==host){issues.push(u.origin);return route.abort();}
    const json=value=>route.fulfill({json:value});
    if(key===mount)return route.fulfill({contentType:'text/html; charset=utf-8',body:shipped.html,headers:{'content-security-policy':shipped.csp}});
    if(key===mount+'client-v1.wasm'){wasmLoads++;return route.fulfill({contentType:'application/wasm',body:shipped.wasm});}
    if(key==='/api/stream'||key==='/passkey/activity')return route.fulfill({status:204});
    if(req.method()==='GET') {
      if(key==='/passkey/status'&&u.search==='')return json({setup:true,signed:false,token:false,back:''});
      if(key==='/api/overview')return json(view);
      if(key==='/api/templates')return json([template]);
      if(key==='/api/git')return json([source]);
      if(key==='/api/jobs'){
        if(jobs.at(-1)?.action==='edit'&&++gitJobReads>1)jobs.at(-1).state=failGit?'failed':'ok';
        return json(jobs);
      }
      if(key==='/api/job')return json(jobs.find(j=>String(j.id)===u.searchParams.get('id'))||null);
      if(key==='/api/icons')return json({});
      if(key==='/api/alerts')return json({muted:0,incidents:[],rules:[],channels:[]});
      if(['/api/updates/available','/api/images','/api/networks','/api/volumes','/api/history','/api/schedules','/api/servers','/api/control/pending'].includes(key))return json([]);
    } else if(req.method()==='POST'&&['/api/templates/save','/api/files/demo-kit/create-deploy',prefix+'edit',prefix+'deploy',prefix+'rollback'].includes(key)) {
      writes.push([key,req.postDataJSON()]);
      const action=key.split('/').at(-1), edit=action==='edit';
      if(edit)gitJobReads=0;
      const id=jobs.length+1;
      const j={id,kind:edit?'git':'fixture',action,target:'fixture',state:edit?'running':'ok',seconds:0,
        output:edit&&failGit?'Synthetic refusal from the server':`Synthetic completion ${id}`};
      jobs.push(j);
      return json(j);
    }
    issues.push(req.method()+' '+key); return route.abort();
  });
  const nav=id=>page.evaluate(id=>HD.go(id),id);
  const modal=page.locator('dialog[open]').last();
  const btn=(name,root=page)=>root.getByRole('button',{name,exact:true});
  const field=name=>modal.locator(`[name=${name}]`);
  const alert=text=>modal.getByRole('alert').filter({hasText:text}).waitFor();
  const watchDismissal=gesture=>modal.evaluate((d,gesture)=>{
    const code=d.querySelector('.git-copy div:last-child code');
    const sample=()=>({open:d.open,attached:d.isConnected,cleared:code.textContent===''});
    const record=()=>{
      window.webhookDismissal={event:sample()};
      queueMicrotask(()=>{window.webhookDismissal.afterHandler=sample();});
    };
    if(gesture==='Done') d.querySelector('form').addEventListener('submit',record,{once:true});
    else if(gesture==='Cancel') d.querySelector('button[type=button]:not(.git-copy button)').addEventListener('click',record,{once:true});
    else d.addEventListener('cancel',record,{once:true});
  },gesture);
  const dismissal=()=>page.evaluate(()=>window.webhookDismissal);
  const sent=async (label,key)=>{
    const [posted]=await Promise.all([
      page.waitForRequest(r=>r.method()==='POST'&&new URL(r.url()).pathname===key,{timeout:6000}),
      btn(label,modal).click()
    ]);
    return posted.postDataJSON();
  };
  const waitForEditReceipt=async job=>{
    // The one-time dialog uses history; the tray can still be polling this same job.
    await page.locator('#job.done #result').getByText('Edit git “fixture” · done',{exact:true}).waitFor();
    await page.locator('#job.done #transcript').getByText(job.output,{exact:true}).waitFor();
  };
  await page.goto(host+mount+'#apps');
  await btn('Choose').waitFor();
  await page.evaluate(()=>{
    window.policyCalls=[];
    const run=DockClient.run;
    DockClient.run=(op,d)=>{if(op>=90&&op<=99)policyCalls.push([op,JSON.stringify(d)]);return run(op,d);};
  });
  await page.getByRole('searchbox',{name:'Search apps'}).fill('CAFÉ');
  await btn('Choose').click();
  assert.equal(await field('name').inputValue(),'demo-kit');
  assert.equal(await field('port').inputValue(),'8080');
  assert.equal(await field('address').isVisible(),false);
  await field('lan').check();
  await field('address').fill('172.32.0.1');
  await field('password').fill(pass);
  await btn('Preview',modal).click(); await alert('Enter a private IPv4 address');
  await field('address').fill('172.31.0.9');
  await field('password').fill('bad$');
  await btn('Preview',modal).click(); await alert('Use at least 12 letters');
  await field('password').fill(pass);
  await btn('Preview',modal).click();
  await modal.getByRole('heading',{name:'Preview demo-kit'}).waitFor();
  const preview=await field('text').inputValue();
  assert.ok(preview.startsWith('# 🧪 synthetic-opaque-template\n'));
  assert.match(preview,/172\.31\.0\.9:8080:80/);
  assert.match(preview,/\.\/data [^\n]+/);
  assert.match(preview,/fictional_pass_123 ([0-9a-f]{48}) \1 [0-9a-f]{48} \{\{UNTOUCHED\}\}/);
  assert.deepEqual(await sent('Create and deploy','/api/files/demo-kit/create-deploy'),{text:preview});
  await modal.waitFor({state:'hidden'});
  assert.equal(writes.filter(([url])=>url.endsWith('/create-deploy')).length,1);
  console.log('PASS packaged template preview, invalid LAN and password, opaque secrets and exact deploy payload');

  await btn('Import').click();
  await field('doc').fill('{'); await btn('Review',modal).click(); await alert('Paste a JSON document.');
  await field('doc').fill(JSON.stringify({version:3,templates:[
    {title:'Translated',type:1,image:'fixture/app:1',ports:['8081:80','53/udp'],env:[{name:'DEMO',value:envValue}]},
    {title:'Inline',type:3,compose:inline}, {title:'Demo KIT',type:3,compose:'duplicate'},
    {title:'Remote only',type:3,repository:{url:'https://fixture.invalid/never-fetch'}},
    {title:'Privileged',type:1,image:'fixture/app',privileged:true}, {title:'Bad port',type:1,image:'fixture/app',ports:['1/icmp']}
  ]}));
  await btn('Review',modal).click();
  await modal.getByRole('heading',{name:'2 ready · 4 skipped'}).waitFor();
  assert.match(await modal.innerText(),/Remote only: needs an inline Compose file/);
  assert.match(await modal.innerText(),/Privileged: needs manual configuration/);
  assert.match(await modal.innerText(),/Bad port: unsupported port/);
  assert.match(await modal.innerText(),/Demo KIT: missing or duplicate name/);
  assert.equal(writes.length,1);
  assert.deepEqual(await sent('Save apps','/api/templates/save'),[
    {name:'Translated',text:JSON.stringify({services:{app:{image:'fixture/app:1',restart:'unless-stopped',ports:['127.0.0.1:8081:80/tcp','127.0.0.1:53:53/udp'],environment:['DEMO='+envValue]}}},null,2)},
    {name:'Inline',text:inline}
  ]);
  await modal.waitFor({state:'hidden'});
  console.log('PASS packaged import review, duplicate/manual/remote rejection, and opaque inline/env payload');

  await nav('git');
  const card=page.locator('.git-source');
  await card.getByText('2 commits behind',{exact:true}).waitFor();
  await btn('Edit',card).click();
  assert.equal(await field('branch').inputValue(),'main');
  assert.equal(await field('env').inputValue(),envPath);
  await field('token').fill(token);
  await field('generate').check(); await field('disable').check();
  await btn('Save',modal).click(); await alert('Choose either replace or disable.');
  assert.equal(writes.length,2);
  await field('disable').uncheck();
  await sent('Save',prefix+'edit');
  await alert('Synthetic refusal from the server');
  await page.locator('#job.failed #result').getByText('Edit git “fixture” · failed',{exact:true}).waitFor();
  assert.equal(await page.getByRole('heading',{name:'Connect your webhook'}).count(),0);
  failGit=false;
  const save=await sent('Save',prefix+'edit');
  await modal.getByRole('heading',{name:'Connect your webhook'}).waitFor();
  const shown=await modal.locator('code').last().textContent();
  assert.match(shown,/^[a-f0-9]{64}$/);
  assert.deepEqual(save,{branch:'main',folder:'.',file:'compose.yaml',minutes:0,auto:false,url:source.url,env:envPath,token,key:'',disable:false,clear:false,secret:shown});
  await watchDismissal('Done');
  await btn('Done',modal).click();
  assert.equal((await page.locator('body').textContent()).includes(shown),false);
  const doneProbe=await dismissal();
  assert.equal(doneProbe.event.cleared,true,`Done must scrub within submit: ${JSON.stringify(doneProbe)}`);
  await waitForEditReceipt(jobs.at(-1));
  console.log('PASS packaged Git edit: mutually exclusive effects, failed job, successful one-time secret');

  await btn('Deploy',card).click();
  assert.deepEqual(await field('commit').locator('option').evaluateAll(rows=>rows.map(o=>o.value)),[tip,old]);
  assert.equal(await field('commit').locator('img').count(),0);
  await btn('Cancel',modal).click();
  assert.equal(writes.length,4);
  await btn('Deploy',card).click();
  await field('commit').selectOption(old); await field('confirm_replace').check();
  // Inject an unavailable revision into the DOM to exercise the policy at submission, not just in the menu.
  await field('commit').evaluate((select,value)=>{select.add(new Option('foreign',value));select.value=value;},foreign);
  await btn('Deploy',modal).click(); await alert('Choose an available commit.');
  await field('commit').selectOption(old);
  assert.deepEqual(await sent('Deploy',prefix+'deploy'),{commit:old,confirm_replace:true});
  await modal.waitFor({state:'hidden'});
  await btn('Roll back',card).click();
  assert.deepEqual(await field('commit').locator('option').evaluateAll(rows=>rows.map(o=>o.value)),[old]);
  assert.equal(await field('confirm_replace').isChecked(),false);
  await field('confirm_replace').check();
  assert.deepEqual(await sent('Roll back',prefix+'rollback'),{commit:old,confirm_replace:true});
  await modal.waitFor({state:'hidden'});
  console.log('PASS packaged Git deploy/rollback admission, cancel and exact confirmation payloads');

  const dismissedSecrets=[];
  for(const gesture of ['Cancel','Escape','close()']){
    const before=writes.length;
    await btn('Edit',card).click(); await field('generate').check();
    const rotated=await sent('Save',prefix+'edit');
    await modal.getByRole('heading',{name:'Connect your webhook'}).waitFor();
    const visible=await modal.locator('code').last().textContent();
    assert.equal(visible===rotated.secret,true);
    dismissedSecrets.push(visible);
    await waitForEditReceipt(jobs.at(-1));
    if(gesture==='close()'){
      const state=await modal.evaluate(d=>{
        const code=d.querySelector('.git-copy div:last-child code');
        d.close();
        return {open:d.open,cleared:code.textContent===''};
      });
      assert.deepEqual(state,{open:false,cleared:true});
    } else {
      await watchDismissal(gesture);
      if(gesture==='Cancel') await btn('Cancel',modal).click();
      else await page.keyboard.press('Escape');
      assert.equal((await dismissal()).event.cleared,true,`${gesture} must scrub within the dismissal event`);
    }
    assert.equal((await page.locator('body').textContent()).includes(visible),false);
    assert.equal(writes.length,before+1);
  }
  console.log('PASS webhook DOM cleared during Done, Cancel, Escape and direct close(), not on a later close event');

  const calls=await page.evaluate(()=>policyCalls);
  assert.deepEqual([...new Set(calls.map(([op])=>op))].sort(),Array.from({length:10},(_,i)=>90+i));
  for(const value of [pass,token,shown,...dismissedSecrets,envPath,source.url,'synthetic-opaque-template','synthetic-inline-body','synthetic-value','Synthetic refusal from the server'])
    assert.equal(calls.some(([,input])=>input.includes(value)),false);
  assert.equal(wasmLoads,1);
  assert.deepEqual(issues,[]);
  console.log('PASS opcodes 90–99 called by embedded UI; sensitive fields and raw outcome never sent to WASM');
}

(async()=>{
  assert.ok(process.argv[2]&&process.argv[3],'Usage: node tests/templates_git.cjs BINARY WASM');
  const shipped=await packaged(path.resolve(process.argv[2]),process.argv[3]);
  abi(shipped.wasm);
  const browser=await chromium.launch({executablePath:process.env.HEMODOCK_TEST_BROWSER});
  try {
    const page=await browser.newPage({viewport:{width:820,height:900},serviceWorkers:'block'});
    page.setDefaultTimeout(6000);
    await drive(page,shipped);
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});

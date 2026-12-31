// Chromium drives the packaged terminal assets using fictional HTTP and SSE.
// No Engine connection or executable is available in the packaging subprocess.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {chromium} = require('playwright');

async function listen(handler) {
  const server = http.createServer(handler).listen(0, '127.0.0.1');
  await once(server,'listening');
  return server;
}
const port = s => s.address().port;
const delay = ms => new Promise(resolve => setTimeout(resolve,ms));
async function spare() {
  const s = await listen(), n = port(s);
  await new Promise(resolve => s.close(resolve));
  return n;
}
async function packaged(binary) {
  const openssl=process.env.PATH.split(path.delimiter).map(dir=>path.resolve(dir,'openssl')).find(p=>fs.existsSync(p));
  assert.ok(openssl,'The passkey shell fixture needs openssl');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'dock-terminal-'));
  fs.symlinkSync(openssl,path.join(dir,'openssl'));
  const health = await spare(), upstream = await spare();
  const token = path.join(dir, 'token');
  fs.writeFileSync(token, 'a'.repeat(64) + '\n', {mode:0o600});
  const child = spawn(path.resolve(binary), ['--socket',path.join(dir,'absent.sock'),'--state',dir,'serve',
    '--port', String(upstream), '--token-file', token, '--allow-host', 'fixture.test','--passkey-origin','https://fixture.test'],
    {env:{PATH:dir,HOME:dir},stdio:['ignore','ignore','inherit']});
  const done = once(child,'exit');
  const get = pathname => new Promise((resolve,reject)=>{
    http.get({host:'127.0.0.1',port:upstream,path:pathname,headers:{Host:'fixture.test'}},async response=>{
      const chunks=[];for await(const c of response)chunks.push(c);
      resolve({status:response.statusCode,headers:response.headers,body:Buffer.concat(chunks)});
    }).on('error',reject);
  });
  try {
    let html;
    for(let i=0;i<100&&!html;i++) {
      assert.equal(child.exitCode,null,'packaging server exited');
      try{html=await get('/');}catch{await delay(35);}
    }
    assert.equal(html?.status,200);
    assert.match(html.headers['content-security-policy'],/wasm-unsafe-eval/);
    const wasm=await get('/client-v1.wasm');
    assert.equal(wasm.status,200);
    assert.equal(wasm.headers['content-type'],'application/wasm');
    assert.ok(wasm.body.equals(fs.readFileSync(process.argv[3])));
    return {html,wasm};
  }finally{
    child.kill();await done;fs.rmSync(dir,{recursive:true,force:true});
  }
}

(async()=>{
  assert.ok(process.argv[2] && process.argv[3],'Usage: node tests/terminal_browser.cjs BINARY WASM');
  assert.ok(fs.statSync(process.argv[2]).isFile());
  const {html,wasm}=await packaged(process.argv[2]);
  const name='fixture-alpha', id='alpha-id', mount='/dock/';
  const issues=[], inputs=[], opened=[], closed=[], resized=[], streams=new Map();
  let wasmRequests=0, followRequests=0, heldReply;
  const server=await listen(async(req,res)=>{
    const u=new URL(req.url,'http://127.0.0.1'), p=u.pathname;
    const end=(status,content='',headers={})=>{res.writeHead(status,headers);res.end(content);};
    const json=x=>end(200,JSON.stringify(x),{'Content-Type':'application/json'});
    if(p===mount)return end(200,html.body,{'Content-Type':'text/html; charset=utf-8','Content-Security-Policy':html.headers['content-security-policy']});
    if(p===mount+'client-v1.wasm'){wasmRequests++;return end(200,wasm.body,{'Content-Type':wasm.headers['content-type']});}
    if(p==='/favicon.ico'||p==='/passkey/activity')return end(204);
    if(req.method==='GET'&&p==='/passkey/status'&&u.search==='')return json({setup:true,signed:false,token:false,back:''});
    if(p==='/api/overview')return json({containers:[{name,id,state:'running',status:'Up',ports:[],image:'example',created:1}],stacks:[],
      usage:[],now:10,cores:2,step:5,level:1,actions_allowed:true,shell_allowed:true,
      dashboard:{children:[],loose:[0],loose_running:1,running:[0],stopped:[],attention:[],engine_attention:[]}});
    if(p==='/api/icons')return json({});
    if(['/api/images','/api/volumes','/api/networks','/api/history','/api/servers','/api/updates/available'].includes(p))return json([]);
    if(p==='/api/containers/'+name)return json({id,command:[],mounts:[],environment:[],networks:[]});
    if(p==='/api/containers/'+name+'/logs')return json({name,lines:[]});
    if(p==='/api/stream'){
      const topic=u.searchParams.get('topic');
      if(topic==='events')return end(204);
      res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-cache'});
      res.write(': fixture\n\n');streams.set(topic,res);
      res.on('close',()=>{if(streams.get(topic)===res)streams.delete(topic);});return;
    }
    if(req.method==='POST'&&p.startsWith('/api/terminal/')){
      const chunks=[];for await(const c of req)chunks.push(c);
      const body=JSON.parse(Buffer.concat(chunks));
      const method=p.split('/').at(-1);
      if(method==='open'){opened.push(body);return json({id:'shell'+opened.length,topic:'term'+opened.length});}
      if(method==='follow'){followRequests++;return json({topic:'logs'});}
      if(method==='processes')return json({topic:'ps'});
      if(method==='resize'){resized.push(body);return json({});}
      if(method==='close'){closed.push(p);return json({});}
      if(method==='input'){
        inputs.push({p,seq:body.seq,data:Buffer.from(body.data,'base64')});
        if(inputs.length===1){heldReply=()=>{heldReply=null;json({});};return;}
        return json({});
      }
    }
    issues.push(`${req.method} ${p}`);end(404);
  });
  let browser;
  try{
    browser=await chromium.launch({executablePath:process.env.HEMODOCK_TEST_BROWSER});
    const origin=`http://127.0.0.1:${port(server)}`;
    const page=await browser.newPage({viewport:{width:1000,height:850},acceptDownloads:true});
    await page.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort());
    page.setDefaultTimeout(8000);
    page.on('pageerror',e=>issues.push(e.message));
    const wait=async check=>{for(let i=0;i<200;i++){if(check())return;await delay(25);}throw Error('fixture transport did not advance: '+JSON.stringify(issues));};
    const out=(topic,data)=>streams.get(topic).write(`event: out\ndata: ${Buffer.from(data).toString('base64')}\n\n`);
    const click=label=>page.getByRole('button',{name:label,exact:true}).click();
    const see=(where,text)=>page.locator(where).getByText(text,{exact:false}).first().waitFor();
    await page.goto(origin+mount+'#containers');
    await page.evaluate(()=>{
      const run=DockClient.run;
      window.vtRequests=[];
      DockClient.run=(op,value)=>{
        if(op===11||op===16)window.vtRequests.push({op,data:typeof value.data,bytes:Object.hasOwn(value,'bytes')});
        return run(op,value);
      };
    });
    await page.getByRole('link',{name,exact:true}).click();await click('Terminal');await click('Connect');
    await wait(()=>streams.has('term1'));
    const payload=Buffer.from('界\x1b[?2004h\x1b[6n');
    out('term1',payload.subarray(0,2));out('term1',payload.subarray(2));
    await see('.hd-vt','界');await wait(()=>heldReply);
    const digits='0123456789'.repeat(20);
    await page.evaluate(digits=>{
      const kbd=document.querySelector('.hd-key');
      for(const key of [...digits,'Escape',':','q','Enter','ArrowUp','F1'])kbd.dispatchEvent(new KeyboardEvent('keydown',{key}));
      const clipboardData=new DataTransfer();clipboardData.setData('text/plain','界');
      kbd.dispatchEvent(new ClipboardEvent('paste',{clipboardData}));
    },digits);
    await page.setViewportSize({width:460,height:780});
    await page.waitForFunction(old=>!document.querySelector('.hd-console small').textContent.includes(` ${old} ×`),opened[0].cols);
    assert.equal(inputs.length,1);assert.equal(resized.length,0);
    heldReply();await wait(()=>inputs.length===4&&resized.length===1);
    assert.deepEqual(inputs.map(r=>r.seq),[1,2,3,4]);
    assert.deepEqual(inputs.map(r=>r.data.toString()),['\x1b[1;3R',digits,'\x1b',':q\r\x1b[A\x1bOP\x1b[200~界\x1b[201~']);
    await click('Disconnect');await wait(()=>closed.length===1&&!streams.has('term1'));
    await click('Connect');await wait(()=>streams.has('term2'));out('term2','\x1b[6n');await wait(()=>inputs.length===5);
    assert.equal(inputs[4].seq,1);assert.equal(inputs[4].data.toString(),'\x1b[1;1R');
    streams.get('term2').write('event: end\ndata: {"code":0}\n\n');
    await see('.hd-console','Terminal ended');await wait(()=>!streams.has('term2'));assert.equal(closed.length,1);
    await click('Live');await wait(()=>streams.has('logs'));
    const log=(s)=>JSON.stringify([name,'now',s])+'\n';
    const batch=Buffer.from('corrupt\n'+log('WARN <img src=x> 界')+log('ready'));
    const split=batch.indexOf(Buffer.from('界'))+1;
    out('logs',batch.subarray(0,split));out('logs',batch.subarray(split));
    await see('.hd-log','WARN <img src=x> 界');assert.equal(await page.locator('.hd-log img').count(),0);
    const tone = text => page.locator('.hd-log').getByText(text,{exact:true}).evaluate(n=>n.style.color);
    assert.equal(await tone('WARN <img src=x> 界'),'var(--orange)');
    assert.equal(await tone('ready'),'');
    await click('Pause');await page.getByLabel('Search logs').fill('warn');
    out('logs',log('WARN after pause'));
    assert.doesNotMatch(await page.locator('.hd-log').innerText(),/ready|after pause/);
    await click('Resume');await see('.hd-log','WARN after pause');assert.equal(followRequests,1);
    const downloaded=page.waitForEvent('download');await click('Download');
    assert.equal(fs.readFileSync(await (await downloaded).path(),'utf8'),`${name} now WARN <img src=x> 界\n${name} now WARN after pause`);
    await click('Processes');await wait(()=>streams.has('ps')&&!streams.has('logs'));
    const sample={time:1000,incoming:0,outgoing:10,read:0,written:0,processes:[['1','fake','1','2','example process']]};
    out('ps',JSON.stringify(sample)+'\n'+JSON.stringify({...sample,time:2000,incoming:2048,outgoing:0})+'\n');
    await see('.hd-console','example process');await see('.hd-rates','/s');
    const vtRequests=await page.evaluate(()=>window.vtRequests);
    assert.ok(vtRequests.some(r=>r.op===11),'terminal stream fed the client');
    assert.ok(vtRequests.some(r=>r.op===16),'log stream fed the client');
    assert.ok(vtRequests.every(r=>r.data==='string'&&!r.bytes),'stream bytes cross the client ABI as base64 strings');
    assert.equal(wasmRequests,1);assert.deepEqual(issues,[]);
    console.log('PASS packaged Chromium terminal: split SSE bytes, queued wire order, resize, session reset, pause/filter/download, process rates');
  }finally{
    heldReply?.();await browser?.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));
  }
})().catch(e=>{console.error(e);process.exitCode=1;});

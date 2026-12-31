// Exercise the packaged browser against synthetic filesystem responses only.
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs');
const net = require('node:net');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');

async function port() {
  const s = net.createServer().listen(0, '127.0.0.1');
  await once(s, 'listening');
  const p = s.address().port;
  await new Promise(resolve => s.close(resolve));
  return p;
}

async function assets(binary, expectedWasm) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dock-browser-'));
  const upstream = await port(), origin = `http://127.0.0.1:${upstream}`;
  const token = path.join(dir, 'token');
  fs.writeFileSync(token, 'a'.repeat(64) + '\n', {mode:0o600});
  const child = spawn(binary, ['--socket', path.join(dir, 'absent.sock'), '--state', dir, 'serve',
    '--port', String(upstream), '--token-file', token, '--allow-host', 'fixture.test', '--passkey-origin', 'https://fixture.test'],
  {stdio: ['ignore', 'ignore', 'inherit']});
  const done = once(child, 'exit');
  const get = pathname => new Promise(resolve => {
    const req = http.get(origin + pathname,{headers:{Host:'fixture.test'}}, res => {
      const chunks = [];
      res.on('data', chunk => chunks.push(chunk));
      res.on('end', () => resolve({status:res.statusCode,headers:res.headers,body:Buffer.concat(chunks)}));
    });
    req.on('error',()=>resolve(null));
  });
  try {
    let html;
    for (let i = 0; i < 100 && !html; i++) {
      assert.equal(child.exitCode, null);
      html = await get('/');
      if (!html) await new Promise(resolve => setTimeout(resolve, 30));
    }
    assert.equal(html?.status, 200);
    const csp = html.headers['content-security-policy'];
    assert.match(csp, /script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
    const asset = await get('/client-v1.wasm');
    assert.equal(asset.status, 200);
    const type = asset.headers['content-type'];
    assert.equal(type, 'application/wasm');
    const wasm = asset.body;
    assert.deepEqual(WebAssembly.Module.imports(new WebAssembly.Module(wasm)), []);
    if (expectedWasm) assert.deepEqual(wasm, fs.readFileSync(expectedWasm));
    return {html: html.body, csp, type, wasm};
  } finally {
    child.kill('SIGTERM');
    await done;
    fs.rmSync(dir, {recursive: true, force: true});
  }
}

async function check(page, shipped, fixture) {
  const origin = `http://127.0.0.1:${fixture.address().port}`, mount = '/nested/dock/';
  const base = '/api/browse/', transfer = '/api/transfer/browse';
  const target = 'volume:fixture';
  const b64 = s => Buffer.from(s).toString('base64');
  const row = (name, kind, id = b64(name)) => ({id, name, kind, size:6, changed:1, owner:'1:1', mode:'0644', link:'', version:'v1'});
  const folder = row('Étage', 'folder', b64([255, 131]));
  const file = row('live.DB-wal', 'file');
  const dirKey = b64([47, 255, 131]);
  const fileKey = b64(Buffer.concat([Buffer.from([47, 255, 131, 47]), Buffer.from(file.name)]));
  const posts = [], lists = [], jobs = [], errors = [];
  let wasmLoads = 0, revision = 'v1', nextWrite = 'conflict', saved = 'a\r\nb\r\n', readonly = false;
  let deleted = false, missingHelper = false;
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async route => {
    const req = route.request(), u = new URL(req.url()), verb = req.method(), key = u.pathname;
    const json = data => route.fulfill({json:data});
    if (u.origin !== origin) { errors.push(u.origin); return route.abort(); }
    if (key === mount) return route.fulfill({contentType:'text/html; charset=utf-8', body:shipped.html,
      headers:{'content-security-policy':shipped.csp}});
    if (key === mount+'client-v1.wasm') { wasmLoads++; return route.fulfill({contentType:shipped.type, body:shipped.wasm}); }
    if (key === '/passkey/activity' || key === '/api/stream') return route.fulfill({status:204});
    if (verb === 'GET' && key === '/passkey/status' && u.search === '') return json({setup:true,signed:false,token:false,back:''});
    if (key === '/api/overview') return json({docker:'fixture',level:5,actions_allowed:true,manage_allowed:true,containers:[],stacks:[],usage:[],
      dashboard:{children:[],loose:[],loose_running:0,running:[],stopped:[],attention:[],engine_attention:[],unhealthy:0,engine_unhealthy:0,restarting:0,blocked:0}});
    if (key === '/api/jobs') return json(jobs);
    if (key === '/api/job') return json(jobs.find(j=>String(j.id)===u.searchParams.get('id')) || null);
    // Chromium can perform its download outside Playwright's request interception.
    if (verb === 'GET' && key === transfer) return route.continue();
    if (verb === 'POST' && key === transfer) {
      posts.push({key,query:Object.fromEntries(u.searchParams),text:req.postDataBuffer().toString('utf8')});
      if (nextWrite === 'conflict') return route.fulfill({status:409,json:{error:'File changed or already exists. Refresh before saving.'}});
      if (nextWrite === 'lost') {
        saved = posts.at(-1).text; revision = 'v2';
        return route.abort('failed'); // The fixture committed the bytes, then lost the reply.
      }
      return route.fulfill({status:204});
    }
    if (verb === 'POST' && key.startsWith(base)) {
      posts.push({key, body:req.postDataJSON()});
      if (key === base+'close') return json({});
      if (key === base+'rm') deleted = true;
      const job = {id:jobs.length+1,state:'ok',kind:'browse',action:key.slice(base.length),target,seconds:0,output:'Done'};
      jobs.push(job);
      return json(job);
    }
    if (key === base+'ls') {
      if (missingHelper) return route.fulfill({status:409,json:{error:'Install a trusted hemodock-helper:1; python:3.13-slim is not a Files helper.'}});
      const {id,page} = Object.fromEntries(u.searchParams);
      lists.push([u.searchParams.get('target'),id,Number(page)]);
      if (id === b64('/')) return json({writable:!readonly,in_use:true,total:1,entries:[folder]});
      if (id === dirKey) return json({writable:!readonly,in_use:true,total:101,entries:page === '1' ? [row('last','file')] :
        [...(!deleted ? [{...file,version:revision}] : []), {...row('link','link'),link:'ignored'}]});
    }
    if (key === base+'cat' && u.searchParams.get('id') === fileKey) return json({text:saved,version:revision});
    if (key === base+'count' && u.searchParams.get('id') === fileKey) return json({count:1,version:'review-tag'});
    if (verb === 'GET' && !key.startsWith(base)) return json(key === '/api/icons' ? {} : []);
    errors.push(verb+' '+key);
    return route.abort();
  });
  const box = page.locator('.hd-files');
  const modal = page.locator('dialog[open]').last();
  const btn = (name, root=box) => root.getByRole('button',{name,exact:true});
  const editor = () => modal.getByRole('textbox',{name:/UTF-8 text/});
  const save = () => btn('Save',modal).click();
  const cancel = () => btn('Cancel',modal).click();
  const error = regex => modal.getByRole('alert').filter({hasText:regex}).waitFor();
  const open = () => page.evaluate(()=>HD.volumeFiles('fixture'));
  await page.goto(origin+mount);
  await page.waitForFunction(()=>window.HD?.data?.docker === 'fixture');
  await open();
  await btn(folder.name).click();
  assert.deepEqual(lists.slice(0,2), [[target,b64('/'),0],[target,dirKey,0]]);
  const link = box.getByRole('link',{name:'Download '+file.name});
  const href = new URL(await link.getAttribute('href'),origin);
  assert.equal(href.pathname,transfer);
  assert.deepEqual(Object.fromEntries(href.searchParams),{target,id:fileKey,version:'v1'});
  const download = page.waitForEvent('download');
  await link.click();
  const fileDownload = await download;
  assert.equal(fileDownload.url(),href.href);
  const chunks = [];
  for await (const chunk of await fileDownload.createReadStream()) chunks.push(chunk);
  assert.equal(Buffer.concat(chunks).toString(),'fixture download');
  assert.equal(await box.getByRole('link',{name:'Download link'}).count(),0);
  await box.getByText('Possible live database.',{exact:false}).waitFor();
  await btn('Next').click();
  await btn('last').waitFor();
  await btn('Previous').click();
  await btn(file.name).click();
  assert.equal(await editor().inputValue(),'a\nb\n');
  await editor().fill('💧'.repeat(262145));
  await save(); await error(/larger than 1 MiB/);
  assert.equal(posts.length,0);
  await editor().fill('é\nfirst\n');
  await save(); await error(/File changed or already exists/);
  assert.deepEqual(posts[0],{key:transfer,query:{target,id:fileKey,version:'v1'},text:'é\r\nfirst\r\n'});
  await save(); await error(/review the latest version/);
  assert.equal(posts.length,1);
  await cancel();
  await btn('Refresh').click();
  await btn(file.name).click();
  nextWrite='lost';
  await editor().fill('new\ncontent');
  await save(); await error(/File action not confirmed/);
  await save(); await error(/review the latest version/);
  assert.equal(posts.length,2);
  await cancel();
  await btn('Refresh').click();
  await btn(file.name).click();
  assert.equal(await editor().inputValue(),'new\ncontent');
  await editor().fill('');
  await save(); await editor().waitFor({state:'hidden'});
  assert.deepEqual(posts[2],{key:base+'put',body:{target,path:fileKey,version:'v2',dest:'',confirm:''}});
  await btn('New folder').click();
  await modal.getByRole('textbox',{name:'Name'}).fill('../bad');
  await btn('Create',modal).click(); await error(/single file name/);
  assert.equal(posts.length,3);
  await cancel();
  await btn('Rename '+file.name).click();
  await modal.getByRole('textbox',{name:'Name'}).fill('renamed');
  await btn('Rename',modal).click();
  await btn('Rename',modal).waitFor({state:'hidden'});
  assert.deepEqual(posts[3],{key:base+'mv',body:{target,path:fileKey,version:'v2',
    dest:b64(Buffer.concat([Buffer.from([47,255,131,47]),Buffer.from('renamed')])),confirm:''}});
  await btn('Delete '+file.name).click();
  const confirm = modal.getByRole('textbox',{name:'Type delete to confirm'});
  await confirm.fill('Delete'); await btn('Delete',modal).click(); await error(/Type delete to confirm/);
  await confirm.fill('delete'); await btn('Delete',modal).click();
  await btn(file.name).waitFor({state:'hidden'});
  assert.deepEqual(posts[4],{key:base+'rm',body:{target,path:fileKey,version:'review-tag',dest:'',confirm:'delete'}});
  const choose = page.waitForEvent('filechooser');
  await btn('Upload').click();
  await (await choose).setFiles({name:'ñ.txt',mimeType:'text/plain',buffer:Buffer.from('upload')});
  nextWrite='ok';
  await btn('Upload',modal).click();
  await page.getByRole('heading',{name:'Upload ñ.txt?'}).waitFor({state:'hidden'});
  assert.deepEqual(posts[5],{key:transfer,query:{target,id:b64(Buffer.concat([Buffer.from([47,255,131,47]),Buffer.from('ñ.txt')]))},text:'upload'});
  await btn('Up').click();
  await btn(folder.name).waitFor();
  readonly=true; deleted=false;
  await btn('Refresh').click();
  await btn(folder.name).click();
  await btn(file.name).click();
  assert.equal(await editor().isEditable(),false);
  await btn('Done',modal).click();
  assert.equal(await btn('Replace '+file.name).count(),0);
  assert.equal(posts.length,6);
  const closing = page.waitForResponse(r=>new URL(r.url()).pathname===base+'close');
  await btn('Done',modal).click();
  await box.waitFor({state:'detached'});
  assert.equal((await closing).status(),200);
  assert.deepEqual(posts.at(-1),{key:base+'close',body:{target,path:b64('/'),version:'',dest:'',confirm:''}});
  assert.equal(posts.filter(p=>p.key===transfer).length,3);
  missingHelper = true;
  await open();
  await box.getByRole('status').filter({hasText:'Install a trusted hemodock-helper:1'}).waitFor();
  assert.equal(await box.getByRole('button',{name:/pull/i}).count(),0);
  await btn('Done',modal).click();
  await box.waitFor({state:'detached'});
  assert.equal(wasmLoads,1);
  assert.deepEqual(errors,[]);
}

(async () => {
  assert.ok(process.argv[2], 'Usage: node tests/browse_wasm.cjs PATH_TO_BINARY [EXPECTED_WASM]');
  const shipped = await assets(path.resolve(process.argv[2]), process.argv[3]);
  const browser = await chromium.launch({executablePath:process.env.HEMODOCK_TEST_BROWSER});
  const fixture = http.createServer((req,res)=>{
    if (req.method === 'GET' && req.url.startsWith('/api/transfer/browse?')) {
      res.writeHead(200,{'content-type':'application/octet-stream','content-disposition':'attachment; filename="fictional.txt"'});
      res.end('fixture download');
    } else { res.writeHead(404); res.end(); }
  }).listen(0,'127.0.0.1');
  try {
    await once(fixture,'listening');
    const page = await browser.newPage({viewport:{width:390,height:844}});
    page.setDefaultTimeout(6500);
    await check(page,shipped,fixture);
    console.log('PASS packaged Files browser: byte paths, pages, read-only, CRLF and size, uploads, versioned edits, delete, conflicts and uncertain writes without retries');
  } finally {
    await browser.close();
    await new Promise(resolve=>fixture.close(resolve));
  }
})().catch(e=>{console.error(e);process.exitCode=1});

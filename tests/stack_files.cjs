// Exact packaged standalone document and WASM; synthetic Engine and file replies only.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { once } = require('node:events');
const { run } = require('./ui.cjs');

const initial = 'services:\n  demo:\n    image: example.invalid/demo\n';
const draft = 'services:\n  démo: 🐙 e\u0301/é 中\n  # 👩🏾‍💻\nFOO=𝄞\n';
const filePath = '/api/files/fixture';
const volumes = ['fixture_z', 'fixture_a']; // Do not reorder the native snapshot.
const files = [{id:'9',name:'compose.yaml'}, {id:'5',name:'override.yaml'}];

async function main() {
  assert.ok(process.argv[3], 'Usage: node tests/stack_files.cjs PATH_TO_BINARY EXPECTED_WASM');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'dock-stack-fixture-'));
  const socket = path.join(dir,'engine.sock');
  process.on('exit',()=>fs.rmSync(dir,{recursive:true,force:true}));
  const engine = http.createServer((req,res)=>{
    const values = {'/version':{Version:'26.1.0'},'/containers/json?all=1':[],'/images/json':[],'/networks':[],'/volumes':{Volumes:null}};
    const value = req.method === 'GET' && values[req.url];
    res.writeHead(value ? 200 : 404, {'Content-Type':'application/json'});
    res.end(JSON.stringify(value || {message:'unsupported fixture operation'}));
  }).listen(socket);
  await once(engine,'listening');
  await run(check,{args:['--socket',socket,'--allow-actions','--allow-manage'],allow:[/^Failed to load resource: net::ERR_CONNECTION_RESET$/]});
}

async function check({page,host}) {
  const origin = `http://${host}`;
  let stored = initial, stamp = 'original-sha', holdVolumes, onVolumes, invalid = false, volumeReads = 0;
  const writes = [], checks = [], jobs = [];
  await page.route('**/*',async route=>{
    const req = route.request(), url = new URL(req.url()), p = url.pathname;
    assert.equal(url.origin,origin);
    if (p === '/api/overview') {
      const response = await route.fetch();
      const overview = await response.json();
      // Catalog is the first view after reload; use distinct discovered and saved sets.
      const stacks = ['live','fixture','fixture'].map((name,i)=>({name,state:['Running','Partial','Stopped'][i],children:[],running:1,total:2,loose:false}));
      return route.fulfill({response,json:{...overview,stacks}});
    }
    if (p === '/api/jobs') return route.fulfill({json:jobs});
    if (!p.startsWith('/api/files')) return route.continue();
    if (p === '/api/files') return route.fulfill({json:['saved','fixture','saved']});
    if (p === filePath) return route.fulfill({json:{files,active:true,managed:true}});
    if (p === filePath+'/show') {
      const id = url.searchParams.get('id');
      assert.ok(files.some(f=>f.id === id));
      return route.fulfill({json:{sha:stamp,text:id==='9'?stored:'services: {}\n'}});
    }
    if (p === filePath+'/check') {
      assert.equal(req.method(),'POST');
      checks.push({id:url.searchParams.get('id'),...req.postDataJSON()});
      return route.fulfill({json:{key:'fictional-check'}});
    }
    if (p === filePath+'/result') {
      assert.equal(url.searchParams.get('key'),'fictional-check');
      return invalid ? route.fulfill({status:422,json:{error:'Fictional validation failure'}}) : route.fulfill({json:{ok:true}});
    }
    if (p === filePath+'/volumes') {
      assert.equal(req.method(),'GET');
      volumeReads++;
      if (holdVolumes) { onVolumes(); await holdVolumes; }
      return route.fulfill({json:volumes});
    }
    assert.equal(req.method(),'POST');
    const body = req.postDataJSON();
    writes.push({path:p+url.search,body});
    if (p === filePath+'/save') {
      assert.equal(body.sha,stamp);
      stored = body.text; stamp = 'committed-sha';
      return route.abort('connectionreset'); // Simulate commitment before the acknowledgement is lost.
    }
    if (p === filePath+'/down') {
      const job = {id:1,kind:'stack',action:'down',target:'fixture',state:'ok',seconds:0,output:''};
      jobs.push(job);
      return route.fulfill({status:202,json:job});
    }
    return route.fulfill({status:403,json:{error:'Unplanned fixture write'}});
  });
  await page.evaluate(()=>history.replaceState(null,'','#files'));
  const pendingAsset = page.waitForResponse(r=>r.url()===origin+'/client-v1.wasm' && r.ok());
  const doc = await page.reload();
  assert.match(doc.headers()['content-security-policy'], /script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
  const asset = await pendingAsset;
  assert.equal(asset.headers()['content-type'],'application/wasm');
  const wasm = await asset.body();
  assert.deepEqual(wasm,fs.readFileSync(process.argv[3]));
  assert.deepEqual(WebAssembly.Module.imports(new WebAssembly.Module(wasm)),[]);

  const button = name => page.getByRole('button',{name,exact:true});
  const modal = page.locator('dialog.kit[open]');
  await button('saved').waitFor();
  const rows = page.getByRole('table').getByRole('row');
  assert.deepEqual(await rows.allTextContents(),['StackStatus','fixturePartial','liveRunning','savedDown']);
  await button('fixture').click();
  const editor = page.locator('.file-editor textarea');
  await editor.waitFor();
  await button('Take down').click();
  await modal.getByText('Remove containers and the stack network. Keep the files.').waitFor();
  await modal.getByRole('checkbox',{name:'Also delete volumes: fixture_z, fixture_a'}).check();
  await modal.getByRole('button',{name:'Take down',exact:true}).click();
  await modal.getByRole('alert').getByText('Type delete to confirm.').waitFor();
  await modal.getByRole('button',{name:'Cancel',exact:true}).click();
  await modal.waitFor({state:'hidden'});
  assert.deepEqual(writes,[]);

  let release;
  holdVolumes = new Promise(resolve=>{release=resolve;});
  const entered = new Promise(resolve=>{onVolumes=resolve;});
  await button('Take down').click();
  await entered;
  await button('override.yaml').click();
  await page.getByRole('textbox',{name:'override.yaml',exact:true}).waitFor();
  holdVolumes = undefined;
  release();
  await page.getByText('Selection changed. Open Take down again to review it.',{exact:true}).waitFor();
  assert.equal(await modal.count(),0);
  assert.deepEqual(writes,[]);

  invalid = true;
  await button('Take down').click();
  await modal.getByText(/Remove every container with this project label/).waitFor();
  await modal.getByRole('button',{name:'Take down anyway',exact:true}).waitFor();
  // Browser history/navigation can change the drawer while a native dialog is open.
  await page.evaluate(()=>HD.go('files'));
  await page.waitForURL('**/#files');
  await button('fixture').waitFor({state:'attached'});
  await modal.getByRole('button',{name:'Take down anyway',exact:true}).click();
  await modal.getByRole('alert').getByText('Selection changed. Open Take down again to review it.').waitFor();
  await modal.getByRole('button',{name:'Cancel',exact:true}).click();
  assert.deepEqual(writes,[]);
  assert.deepEqual(checks.map(x=>x.id),['9','9','5']);
  assert.equal(volumeReads,3);
  console.log('PASS stack catalog + take down: 3 validations, 3 volume reads, 0 writes after cancellation and 2 stale selections');

  await button('fixture').click();
  await button('Take down').click();
  await modal.getByRole('checkbox').check();
  await modal.getByRole('textbox',{name:'To delete volumes, type delete'}).fill('delete');
  const refreshed = page.waitForResponse(r=>r.url()===origin+filePath && r.ok());
  await modal.getByRole('button',{name:'Take down anyway',exact:true}).click();
  await refreshed;
  await modal.waitFor({state:'hidden'});
  const down = {path:filePath+'/down?id=9',body:{volumes,confirm:'delete',confirm_invalid:'fixture'}};
  assert.deepEqual(writes,[down]);
  console.log('PASS exact typed confirmation authorizes 1 fictional take-down with the reviewed volume order');

  await editor.waitFor();
  await editor.fill(draft);
  const ink = page.locator('.file-editor pre:not(.numbers)');
  assert.equal(await ink.textContent(),draft+'\n\n');
  assert.deepEqual(await ink.locator('.key,.comment').allTextContents(),['services:','  # 👩🏾‍💻','FOO=']);
  await button('Save').click();
  await page.getByText(/The action result is unknown. Check the action history before trying again./).waitFor();
  assert.equal(await editor.inputValue(),draft);
  assert.equal(await editor.isEditable(),true);
  assert.equal(stored,draft);
  assert.deepEqual(writes,[down,{path:filePath+'/save?id=9',body:{text:draft,sha:'original-sha'}}]);
  await page.clock.install();
  await page.clock.fastForward(5000);
  assert.equal(writes.length,2);
  assert.equal(await editor.inputValue(),draft);
  console.log('PASS joined browser editor: exact Unicode in ink, draft and 1 save; committed fixture with lost acknowledgement, no retry');
}

main().catch(e=>{console.error(e);process.exit(1);});

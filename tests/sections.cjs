// Drive packaged HTML and WASM with independent synthetic replies; no Docker or SSH.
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
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dock-sections-'));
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

async function check(page, shipped) {
  const origin = 'http://127.0.0.1:1', mount = '/synthetic/dock/';
  const issues = [], writes = [], jobs = [];
  let wasmLoads = 0, watches = 0;
  const usage = [{ name: 'web', cpu: [12, 20], memory: [100, 200], limit: [1200, 1200] }];
  const overview = { docker:'fixture', level:5, actions_allowed:true, manage_allowed:true, shell_allowed:false,
    stacks:[], containers:[{name:'web', image:'demo', state:'running', ports:[]}], usage, cores:2, memory:400,
    step:5, now:10, dashboard:{children:[], loose:[0], loose_running:1, running:[0], stopped:[], attention:[], engine_attention:[], unhealthy:0, engine_unhealthy:0, restarting:0, blocked:0} };
  const policy = {name:'front', mode:'off', days:'Mon,Tue', start:2, end:8, wait:4, skip:'rc*'};
  const update = (name, overrides = {}) => ({ name, target:'front', stack:true, state:'available', image:'fixture',
    blocked:false, label:'', dependents:[], ...overrides });
  const updates = { stamp:'fixture-stamp', busy:false, error:'', book:{ last:2, pending:'', clock:{hours:12,timeout:120},
    policies:[policy], rows:[update('blocked',{blocked:true}), update('web',{label:'auto',dependents:[{name:'sidecar'}],
      source:'https://source.invalid/project',version:'v1',next_version:'v2',old:'sha256:1234567890abcdef',digest:'sha256:abcdef1234567890'}),
      update('proxy',{dependents:[{name:'web'},{name:'sidecar'}],source:'https://source.invalid/project?private=fictional'}),
      update('local',{stack:false,target:'local'})], history:[] } };
  const schedule = {plan:{name:'morning',enabled:true,cron:'0 3 * * *',steps:[{action:'wait',seconds:9}]},
    label:'Every day', steps_label:'Wait', times:['fixture date'], needs_shell:false,
    runs:[{result:'Earlier run',at:10},{result:'Latest run',at:20}]};
  const disk = [{id:'container:x',kind:'container',name:'old',bytes:-1,available:true},
    {id:'volume:z',kind:'volume',name:'data',bytes:1200,available:true,stack:'front'},
    {id:'cache:z',kind:'cache',name:'builder',bytes:2000,available:false}];
  const remote = {name:'backup',host:'fixture.invalid',user:'operator',port:22,key:'',socket:'/var/run/docker.sock',enabled:true,fingerprint:'OLD'};
  page.on('pageerror', e => issues.push(e.message));
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url()), verb = req.method(), key = url.pathname;
    if (url.origin !== origin) { issues.push(url.origin); return route.abort(); }
    if (key === mount) return route.fulfill({contentType:'text/html; charset=utf-8', body:shipped.html,
      headers:{'content-security-policy':shipped.csp}});
    if (key === mount+'client-v1.wasm') { wasmLoads++; return route.fulfill({contentType:shipped.type, body:shipped.wasm}); }
    if (key === '/passkey/activity' || key === '/api/stream') return route.fulfill({status:204});
    const json = data => route.fulfill({json:data});
    if (verb === 'GET') {
      if (key === '/passkey/status' && url.search === '') return json({setup:true,signed:false,token:false,back:''});
      if (key === '/api/overview') return json(overview);
      if (key === '/api/updates') return json(updates);
      if (key === '/api/schedules/status') return json('');
      if (key === '/api/schedules') return json([schedule]);
      if (key === '/api/alerts') return json({muted:0,incidents:[],rules:[],channels:[]});
      if (key === '/api/variables') return json({warnings:[],stale:[],items:[]});
      if (key === '/api/jobs') return json(jobs);
      if (key === '/api/job') return json(jobs.find(j => String(j.id) === url.searchParams.get('id')) || null);
      if (key === '/api/inventory/system/df') return json(disk);
      if (key === '/api/servers') {
        if (url.searchParams.get('watch') === '1') watches++;
        return json([{name:'backup', status:'Connecting', docker:'', config:remote}]);
      }
      if (key === '/api/icons') return json({});
      if (['/api/updates/available','/api/images','/api/volumes','/api/networks','/api/history','/api/control/pending'].includes(key)) return json([]);
    } else if (verb === 'POST') {
      const value = req.postDataJSON();
      writes.push([key, value]);
      if (key === '/api/schedules/next') return json({label:value, times:['fixture date']});
      if (key === '/api/servers/scan') return json('NEW');
      if (key === '/api/servers/test') return json('27-fixture');
      if (['/api/updates/policy','/api/updates/schedule','/api/schedules/add','/api/inventory/network/create','/api/inventory/system/clean','/api/servers/edit','/api/alerts/rule','/api/variables/set','/api/control/restart'].includes(key)) {
        const job = {id:jobs.length+1, state:'ok', action:key.split('/').at(-1), kind:'fixture', target:'fixture', seconds:0, output:'Done'};
        jobs.push(job);
        return json(job);
      }
    }
    issues.push(verb+' '+key);
    return route.abort();
  });
  const nav = id => page.evaluate(id => HD.go(id), id);
  const modal = page.locator('dialog[open]').last();
  const btn = (name, root = page) => root.getByRole('button',{name,exact:true});
  const submit = async (name, key) => {
    const sent = page.waitForRequest(r => r.method() === 'POST' && new URL(r.url()).pathname === key);
    await btn(name, modal).click();
    const request = await sent;
    await modal.waitFor({state:'hidden'});
    return request.postDataJSON();
  };
  await page.goto(origin + mount + '#updates');
  await btn('Update all').click();
  assert.match(await modal.innerText(), /web, sidecar, proxy/);
  assert.doesNotMatch(await modal.innerText(), /blocked|local/);
  await btn('Cancel', modal).click();
  assert.equal(writes.length, 0);
  const sources=page.getByRole('link',{name:'Source',exact:true});
  assert.equal(await sources.count(),1);
  assert.equal(await sources.getAttribute('href'),'https://source.invalid/project');
  assert.equal(await sources.getAttribute('rel'),'noopener noreferrer');
  await page.getByText('1234567890ab → abcdef123456',{exact:true}).waitFor();
  await btn('Policy: Automatic').click();
  assert.equal(await modal.locator('[name=mode]').inputValue(), 'off');
  await modal.locator('[name=mode]').selectOption('notify');
  assert.deepEqual(await submit('Save','/api/updates/policy'), {...policy,mode:'notify'});
  await btn('Schedule').click();
  assert.equal(Number(await modal.locator('[name=hours]').inputValue()),12);
  await modal.locator('[name=hours]').fill('0');
  await modal.locator('[name=timeout]').fill('180');
  assert.deepEqual(await submit('Save','/api/updates/schedule'),{hours:0,timeout:180});

  await nav('schedules');
  await page.getByText('Next: fixture date',{exact:true}).waitFor();
  await page.getByText(/Last run: Latest run/).click();
  assert.deepEqual(await page.locator('.timed-editor details p').allTextContents().then(xs=>xs.map(x=>x.split(' · ').at(-1))), ['Latest run','Earlier run']);
  await btn('Remove').click();
  assert.match(await modal.innerText(),/Stop scheduling morning\? Past runs are kept\./);
  await btn('Cancel',modal).click();
  assert.equal(writes.filter(([u])=>u==='/api/schedules/remove/morning').length,0);
  await btn('Add schedule').click();
  await modal.locator('[name=name]').fill('weekly');
  await modal.locator('[name=when]').selectOption('week');
  await modal.locator('[name=day]').selectOption('Friday');
  await modal.locator('[name=time]').fill('09:07');
  await modal.getByRole('status').filter({hasText:'7 9 * * 5. Next: fixture date'}).waitFor();
  await modal.locator('.timed-editor .card select').selectOption('stack-restart');
  await modal.locator('.timed-editor .card input:not([type=number])').fill('  front  ');
  await btn('Add step',modal).click();
  await modal.locator('.timed-editor .card input[type=number]').last().fill('13');
  await btn('Move up',modal).last().click();
  assert.equal(await modal.locator('option[value=exec]').count(), 0);
  assert.deepEqual(await submit('Save','/api/schedules/add'), {name:'weekly', enabled:true, catchup:false, keepGoing:false,
    cron:'7 9 * * 5', steps:[{action:'wait',stack:false,target:'',seconds:13,args:[]},
      {action:'restart',stack:true,target:'front',seconds:0,args:[]}]});

  await nav('create');
  await btn('Network').click();
  await modal.locator('[name=name]').fill('demo');
  await modal.locator('[name=labels]').fill('invalid');
  await btn('Create network',modal).click();
  await modal.getByRole('alert').filter({hasText:'Use key=value for each label.'}).waitFor();
  await modal.locator('[name=labels]').fill('owner=first\n__proto__=text\nowner=café=x');
  await modal.locator('[name=gateway]').fill('172.30.0.1');
  await btn('Create network',modal).click();
  await modal.getByRole('alert').filter({hasText:'Add the subnet for this gateway.'}).waitFor();
  assert.equal(writes.filter(([u]) => u.endsWith('/create')).length, 0);
  await modal.locator('[name=subnet]').fill('172.30.0.0/24');
  await modal.locator('[name=internal]').check();
  assert.deepEqual(await submit('Create network','/api/inventory/network/create'), {name:'demo',config:{
    Labels:{['__proto__']:'text',owner:'café=x'}, Internal:true, Attachable:false,
    IPAM:{Config:[{Subnet:'172.30.0.0/24',Gateway:'172.30.0.1'}]}}});
  await nav('cleanup');
  assert.equal(await page.getByRole('checkbox',{name:/builder/}).isDisabled(), true);
  await page.getByRole('checkbox',{name:/data/}).check();
  await btn('Remove selected').click();
  await modal.locator('[name=confirm]').fill('Delete');
  await btn('Remove selected',modal).click();
  await modal.getByRole('alert').filter({hasText:'Type delete to confirm.'}).waitFor();
  assert.equal(writes.filter(([u]) => u.endsWith('/clean')).length, 0);
  await modal.locator('[name=confirm]').fill('delete');
  assert.deepEqual(await submit('Remove selected','/api/inventory/system/clean'), {ids:['volume:z'],confirm:'delete'});

  await nav('servers');
  await page.getByText('1 of 1 running',{exact:true}).waitFor();
  assert.ok(watches > 0);
  await btn('Test connection').click();
  await page.getByText('backup answered · Docker 27-fixture',{exact:true}).waitFor();
  assert.deepEqual(writes.find(([u])=>u==='/api/servers/test')?.[1],{name:'backup'});
  await btn('Remove').click();
  assert.match(await modal.innerText(),/Containers on the server keep running/);
  await btn('Cancel',modal).click();
  assert.equal(writes.filter(([u])=>u==='/api/servers/remove').length,0);
  await btn('Edit').click();
  assert.equal(await modal.locator('[name=name]').getAttribute('readonly'), '');
  await btn('Check host key',modal).click();
  await modal.getByRole('heading',{name:'SSH host key changed'}).waitFor();
  const {fingerprint,...scan}=remote;
  assert.deepEqual(writes.find(([u])=>u==='/api/servers/scan')?.[1],scan);
  await btn('Cancel',modal).click();
  assert.equal(writes.filter(([u]) => u.endsWith('/edit')).length, 0);
  await btn('Edit').click();
  await btn('Check host key',modal).click();
  assert.deepEqual(await submit('Trust and save','/api/servers/edit'), {...remote,fingerprint:'NEW'});
  await nav('alerts');
  await btn('Add channel').click();
  await modal.locator('[name=url]').fill('fictional');
  await modal.locator('[name=kind]').selectOption('email');
  assert.equal(await modal.locator('[name=url]').isVisible(), false);
  assert.equal(await modal.locator('[name=url]').inputValue(), '');
  assert.equal(await modal.locator('[name=server]').isVisible(), true);
  await btn('Cancel',modal).click();
  await btn('Add rule').click();
  await modal.locator('[name=name]').fill('high');
  await modal.locator('[name=kind]').selectOption('cpu');
  await modal.locator('[name=containers]').fill('web,,web proxy');
  const rule=await submit('Save','/api/alerts/rule');
  assert.deepEqual(rule.containers,['web','web','proxy']);
  assert.deepEqual(rule.stacks,[]);

  await nav('variables');
  await btn('Add variable').click();
  await modal.locator('[name=name]').fill('DEMO_TOKEN');
  await modal.locator('[name=all]').check();
  await modal.locator('[name=secret]').check();
  assert.equal(await modal.locator('[name=all]').isChecked(), false);
  assert.equal(await modal.locator('[name=all]').isDisabled(), true);
  await modal.locator('[name=value]').fill('fictional');
  await modal.locator('[name=stacks]').fill('front,front,backup/front');
  const variable=await submit('Save','/api/variables/set');
  assert.equal(variable.secret,true);
  assert.deepEqual(variable.stacks,['front','backup/front']);

  await nav('create');
  await btn('Manage several containers').click();
  await btn('Review',modal).click();
  await modal.getByRole('alert').filter({hasText:'Choose at least one container.'}).waitFor();
  await modal.locator('[name=action]').selectOption('restart');
  await modal.locator('[name=n0]').check();
  await btn('Review',modal).click();
  assert.deepEqual(await submit('Restart','/api/control/restart'),{name:'web',others:[]});
  assert.equal(wasmLoads, 1);
  assert.deepEqual(issues, []);
}

(async () => {
  assert.ok(process.argv[2], 'Usage: node tests/sections.cjs PATH_TO_BINARY [EXPECTED_WASM]');
  const shipped = await assets(path.resolve(process.argv[2]), process.argv[3]);
  const browser = await chromium.launch({executablePath:process.env.HEMODOCK_TEST_BROWSER});
  try {
    const page = await browser.newPage({viewport:{width:820,height:900}});
    page.setDefaultTimeout(6000);
    await check(page, shipped);
    console.log('PASS packaged sections: update policy and batch preview; weekly ordered schedule; network validation and cleanup guard; SSH fingerprint confirmation; alerts, variables and bulk container forms');
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });

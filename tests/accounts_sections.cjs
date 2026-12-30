// The exact packaged standalone page and WASM; fixture replies only for the section APIs.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { once } = require('node:events');
const ui = require('./ui.cjs');

async function main() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'dock-accounts-engine-')), socket = path.join(dir,'engine.sock');
  process.on('exit',()=>fs.rmSync(dir,{recursive:true,force:true}));
  const engine = http.createServer((req,res)=>{
    const fixtures = new Map([['/version',{Version:'26.1.0'}],['/containers/json?all=1',[]],['/images/json',[]],['/networks',[]],['/volumes',{Volumes:null}]]);
    const value = req.method === 'GET' ? fixtures.get(req.url) : undefined;
    res.writeHead(value === undefined ? 404 : 200,{'Content-Type':'application/json'});
    res.end(JSON.stringify(value ?? {message:'unsupported fixture operation'}));
  }).listen(socket);
  await once(engine,'listening');
  await ui.run(check,{args:['--socket',socket,'--allow-actions','--allow-manage']});
}

async function check({page, host}) {
  const origin = `http://${host}`;
  const replies = new Map(), reads = [], writes = [], jobs = [];
  let level = 5, limited = false;
  const me = {name:'demo', role:'shell', two_step:true, stacks:[], created:1, last:2};
  replies.set('/api/users/me', {info:me, keys:[], sessions:[]});
  replies.set('/api/users/list', [me, {...me, name:'worker', disabled:true}]);
  replies.set('/api/users/audit', [{at:2, person:'demo', address:'loopback', action:'old', target:'front', outcome:'ok'},
    {at:3, person:'demo', address:'loopback', action:'new', target:'worker', outcome:'ok'}]);
  replies.set('/api/registries', [{address:'registry.invalid', user:'sample', result:'rejected', tested:3, password_set:true}]);
  replies.set('/api/alerts', {muted:0, rules:[], channels:[{name:'fixture',kind:'webhook',url:true,token:true,recipient:false,waiting:0,outcome:''}],
    incidents:[{target:'earlier',kind:'crash',rule:'fixture',since:1,sent:1,ended:0}, {target:'later',kind:'crash',rule:'fixture',since:2,sent:2,ended:0},
      {target:'cleared',kind:'crash',rule:'fixture',since:1,sent:1,ended:2}, {target:'never sent',kind:'crash',rule:'fixture',since:2,sent:0,ended:0}]});
  replies.set('/api/variables', {warnings:[], stale:['front','copy/front'], items:[{id:'saved',revision:'rev-2',name:'FIXTURE_VAR',note:'',secret:true,stacks:['front'],all:false,changed:2}]});
  await page.route('**/api/**', async route => {
    const req = route.request(), url = new URL(req.url());
    assert.equal(url.origin, origin);
    if (req.method() === 'GET' && url.pathname === '/api/overview') {
      const response = await route.fetch();
      if (!response.ok()) return route.fulfill({response});
      return route.fulfill({json:{...await response.json(),level,limited,user:'demo',manage_allowed:true}});
    }
    if (req.method() === 'GET' && replies.has(url.pathname)) {
      reads.push(url.pathname);
      return route.fulfill({json:replies.get(url.pathname)});
    }
    if (req.method() === 'GET' && url.pathname === '/api/jobs') return route.fulfill({json:jobs});
    if (req.method() === 'POST' && ['/api/variables/set','/api/registries/add'].includes(url.pathname)) {
      writes.push([url.pathname, req.postDataJSON()]);
      const job = {id:jobs.length+1, kind:'fixture', action:'save', state:'ok', target:'fixture', started:1, seconds:0, output:''};
      jobs.push(job);
      return route.fulfill({status:202,json:job});
    }
    if (req.method() === 'POST' && /^\/api\/(alerts|users|variables|registries)(?:\/|$)/.test(url.pathname)) {
      writes.push([url.pathname, req.postDataJSON()]);
      return route.fulfill({status:403,json:{error:'Unexpected write in fixture'}});
    }
    return route.continue();
  });
  async function reload(hash) {
    await page.evaluate(hash => history.replaceState(null,'',hash),hash);
    const pending = page.waitForResponse(r => r.url() === origin+'/client-v1.wasm' && r.status() === 200);
    const doc = await page.reload();
    assert.match(doc.headers()['content-security-policy'], /script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
    const asset = await pending;
    assert.equal(asset.headers()['content-type'], 'application/wasm');
    const wasm = await asset.body();
    assert.deepEqual(wasm,fs.readFileSync(process.env.DOCK_CLIENT_WASM));
    assert.deepEqual(WebAssembly.Module.imports(new WebAssembly.Module(wasm)), []);
    await page.waitForFunction(() => HD.data.user === 'demo').catch(e => { throw Error('Overview did not render at '+hash,{cause:e}); });
  }
  const nav = id => page.evaluate(id => HD.go(id),id);
  const modal = page.locator('dialog[open]').last();
  const btn = (name, root = page) => root.getByRole('button',{name,exact:true});
  const field = name => modal.locator(`[name=${name}]`);
  const hidden = async locator => assert.equal(await locator.count(), 0, 'Unexpected control: '+locator);
  const row = text => page.locator('tr').filter({hasText:text});

  await reload('#people');
  assert.equal(await page.locator('a[href="#people"]').evaluate(n=>n.hidden), false);
  await row('worker · Disabled').getByRole('button',{name:'Enable',exact:true}).waitFor();
  await hidden(btn('Set password',row('demo')));
  await btn('Set password',row('worker · Disabled')).waitFor();
  await page.getByRole('searchbox',{name:'Filter activity'}).fill('NEW');
  await page.getByRole('cell',{name:'new',exact:true}).waitFor();
  await hidden(page.getByRole('cell',{name:'old',exact:true}));
  await Promise.all([
    page.waitForRequest(r=>new URL(r.url()).pathname==='/api/users/list'),
    btn('Refresh',page.locator('#custom')).click(),
  ]);
  await page.getByRole('cell',{name:'old',exact:true}).waitFor();
  await nav('account');
  await btn('New key').click();
  assert.deepEqual(await field('role').locator('option').evaluateAll(xs=>xs.map(x=>x.value)),['viewer','operator','manager','shell']);
  await btn('Cancel',modal).click();

  await nav('registries');
  await btn('Replace password').click();
  await hidden(field('address'));
  assert.equal(await field('password').inputValue(),'');
  await field('password').fill('fixture-only');
  await btn('Test and save',modal).click();
  await modal.waitFor({state:'hidden'});
  assert.deepEqual(writes,[['/api/registries/add',{user:'sample',password:'fixture-only',anyway:false,address:'registry.invalid'}]]);

  await nav('alerts');
  await page.getByRole('cell',{name:'later',exact:true}).waitFor();
  assert.deepEqual(await page.locator('.alert-grid tbody tr td:first-child').allTextContents(),['later','earlier','fixture','cleared']);
  await hidden(page.getByRole('cell',{name:'never sent',exact:true}));
  await btn('Mute').click();
  await field('minutes').fill('0');
  await btn('Save',modal).click();
  await modal.getByRole('alert').filter({hasText:'Choose at least one minute.'}).waitFor();
  await btn('Cancel',modal).click();
  assert.equal(writes.length,1);

  await nav('variables');
  await page.getByText('Secret set').waitFor();
  assert.equal(await btn('Deploy now').count(),1);
  await btn('Edit',row('FIXTURE_VAR')).click();
  assert.equal(await field('value').inputValue(),'');
  assert.equal(await field('secret').isDisabled(),true);
  await field('stacks').fill(' , ');
  await btn('Save',modal).click();
  await modal.getByRole('alert').filter({hasText:'Choose at least one stack for the secret.'}).waitFor();
  assert.equal(writes.length,1);
  await field('stacks').fill('front, front, copy/front');
  await btn('Save',modal).click();
  await modal.waitFor({state:'hidden'});
  assert.deepEqual(writes[1],['/api/variables/set',{name:'FIXTURE_VAR',secret:true,value:'',note:'',all:false,stacks:['front','copy/front'],id:'saved',revision:'rev-2'}]);

  level=3;
  await reload('#stacks');
  assert.equal(await page.locator('a[href="#people"]').evaluate(n=>n.hidden),true);
  await nav('registries');
  await page.getByText('registry.invalid',{exact:true}).waitFor();
  for (const action of ['Add registry','Replace password','Test','Remove']) await hidden(btn(action));
  await nav('alerts');
  await btn('Add rule').waitFor();
  await hidden(btn('Add channel')); await hidden(btn('Send a test'));
  await nav('variables');
  await page.getByText('Administrator only',{exact:true}).waitFor();
  await hidden(btn('Edit'));
  await btn('Add variable').click();
  await hidden(field('secret'));
  await btn('Cancel',modal).click();
  assert.equal(writes.length,2);

  limited=true;
  await reload('#stacks');
  const variableReads=reads.filter(x=>x==='/api/variables').length;
  await nav('variables');
  await page.getByText('Open this machine with unrestricted manage access to edit variables.').waitFor();
  assert.equal(reads.filter(x=>x==='/api/variables').length,variableReads);
}

main().catch(e=>{console.error(e);process.exit(1);});

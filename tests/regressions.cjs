const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { chromium } = require('playwright');
const [host, dir] = process.argv.slice(2);
assert.match(host, /^127\.0\.0\.1:\d+$/);
const base = `http://${host}`;
const token = fs.readFileSync(0, 'utf8');
const hold = () => { let resolve; const promise = new Promise((ok) => { resolve = ok; }); return {promise, resolve}; };

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.HEMODOCK_TEST_BROWSER });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'dark' });
  const shared = fs.readFileSync(path.join(__dirname, '../hemocore/ui.blood'), 'utf8').match(/<script>[\s\S]*?<\/script>/)[0];
  const peer = http.createServer((req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/html' });
    res.end(`<!doctype html><head>${shared}</head><body><button id="theme"></button><script>Hemo.theme(document.getElementById('theme'))</script>`);
  });
  const errors = [];
  const login = async () => {
    const p = await context.newPage();
    p.setDefaultTimeout(7000);
    p.on('pageerror', (e) => errors.push(e.message));
    await p.goto(base);
    await p.waitForFunction(() => !document.getElementById('gate').hidden || window.HD?.data.actions_allowed);
    if (await p.isVisible('#token')) {
      await p.fill('#token', token);
      await p.press('#token', 'Enter');
    }
    await p.waitForFunction(() => window.HD?.data.actions_allowed);
    return p;
  };
  const text = (p, selector, value) => p.locator(selector).filter({ hasText: value }).first().waitFor();
  try {
    const staticContext = await browser.newContext({javaScriptEnabled:false});
    try {
      const staticPage = await staticContext.newPage();
      await staticPage.goto(base);
      assert.deepEqual(await staticPage.locator('#views a').evaluateAll(links=>links.map(a=>a.hash)),
        ['#stacks','#containers','#images','#volumes','#networks','#history']);
      assert.equal(await staticPage.locator('#moreList a[href="#schedules"]').count(), 1);
      assert.equal(await staticPage.locator('#moreList a[href="#passkeys"]').count(), 0);
      assert.equal(await staticPage.locator('#reload').getAttribute('aria-label'), 'Refresh');
      const keys=JSON.parse(await staticPage.locator('#dock-terminal-keys').textContent());
      assert.equal(keys.cursor.ArrowUp,'A');
      assert.equal(keys.sequences.F1,'\x1bOP');
      assert.equal(keys.sequences.F12,'\x1b[24~');
      assert.equal(keys.sequences.F13,undefined);
      assert.equal((await staticPage.request.get(base+'/api/overview',{headers:{'X-Hemodock-View':'1'}})).status(), 401);
    } finally { await staticContext.close(); }
    const a = await login(), b = await login();
    const projection = await a.evaluate(async () => {
      const old = await fetch('/api/overview').then(r=>r.json());
      const {containers,stacks,dashboard} = HD.data;
      return {
        ordinaryHasProjection: Object.hasOwn(old,'dashboard'),
        names: dashboard.loose.map(i=>containers[i].name),
        stackNames: stacks.flatMap(s=>s.children.map(c=>c.name)),
        slotsValid: dashboard.running.every(i=>containers[i].state==='running')
      };
    });
    assert.equal(projection.ordinaryHasProjection,false);
    assert.ok(projection.names.includes('alpha') && projection.names.includes('bravo'));
    assert.deepEqual(projection.stackNames,[]);
    assert.equal(projection.slotsValid,true);
    await a.evaluate(()=>HD.go('#schedules'));
    await text(a,'#custom h2','Schedules');
    const preview = await a.evaluate(()=>HD.api('/api/schedules/next','15 5 * * 2'));
    assert.equal(preview.label,'Every Tuesday at 05:15');
    assert.equal(preview.times.length,3);
    assert.ok(preview.times.every(t=>t.endsWith('05:15')));
    await assert.rejects(a.evaluate(()=>HD.api('/api/schedules/next','not a cron')), /valid five-part cron/);
    await a.evaluate(()=>HD.go('#stacks'));
    await a.locator('#views a[href="#stacks"][aria-current="page"]').waitFor();
    console.log('PASS native shell, dashboard projection and schedule preview');
    const start = async (p, name) => {
      await p.bringToFront();
      const accepted = p.waitForResponse((r) => r.url() === `${base}/api/containers/${name}/start`);
      await p.evaluate((name) => { HD.act('start', 'container', name); }, name);
      const res = await accepted;
      assert.equal(res.status(), 202);
      const job = await res.json();
      await text(p, '#result', `“${name}”`);
      return job;
    };
    const first = await start(a, 'alpha');
    const second = await start(b, 'bravo');
    assert.notEqual(first.id, second.id);
    await assert.rejects(a.evaluate(() => HD.job('/api/control/stop', { name: 'charlie' })), /Wait for the current job/);
    const get = async (url, options) => (await context.request.get(base + url, options)).json();
    assert.equal(await get('/api/job?id=99999999'), null);
    await text(b, '#result', '“bravo” · failed');
    await a.bringToFront();
    assert.equal((await get('/api/job')).id, first.id, 'legacy lookup should prefer a running job');
    assert.equal((await get(`/api/job?id=${second.id}`)).state, 'failed');
    fs.writeFileSync(path.join(dir, 'release'), '');
    await text(a, '#result', '“alpha” · done');
    assert.equal((await get('/api/job')).id, second.id, 'newest-job lookup is the adversarial control');
    assert.equal((await get(`/api/job?id=${first.id}`)).state, 'ok');
    await a.evaluate(() => HD.refresh());
    await b.bringToFront();
    await b.evaluate(() => HD.refresh());
    await text(b, '#result', '“bravo” · failed');
    await a.bringToFront();
    await text(a, '#result', '“alpha” · done');
    console.log('PASS two real action tabs retain their distinct accepted terminal outcomes');

    await a.evaluate(() => HD.go('containers/alpha'));
    await a.click('#detailTab');
    await text(a, '#fields', '1'.repeat(64));
    const firstImage = 'sha256:' + 'b'.repeat(64), nextImage = 'sha256:' + 'a'.repeat(64);
    await text(a, '#fields', firstImage);
    let staleSends = 0;
    const staleRoute = r => { if (r.method() === 'POST' && r.url() === `${base}/api/containers/alpha/restart`) staleSends++; };
    a.on('request', staleRoute);
    await a.evaluate(() => HD.act('restart', 'container', 'alpha'));
    await a.locator('#ask[open]').waitFor();
    fs.writeFileSync(path.join(dir, 'replace'), '');
    await a.evaluate(() => HD.refresh());
    await text(a, '#status', 'Replacement running');
    await a.locator('#ask[open]').waitFor({state:'hidden'});
    await a.locator('#accept').evaluate(n=>n.click());
    assert.equal(staleSends, 0, 'same-name replacement must invalidate the reviewed action');
    assert.ok(!(await a.locator('#fields').textContent()).includes(firstImage), 'old image next to new status');
    await text(a, '#fields', '4'.repeat(64));
    await text(a, '#fields', nextImage);
    await a.click('#close');
    console.log('PASS same-name container replacement clears and reloads details');

    const remoteSearch = hold(), remoteStarted = hold(), localSearch = hold(), localStarted = hold();
    const local = await get('/api/overview', {headers: {'X-Hemodock-View': '1'}});
    await a.route('**/api/servers', (r) => r.fulfill({ json: [{ name: 'fixture' }] }));
    await a.locator('#serverChoice').waitFor();
    await a.route('**/api/overview?server=fixture', (r) => r.fulfill({ json: local }));
    await a.route('**/api/search?server=fixture', async (r) => {
      remoteStarted.resolve();
      await remoteSearch.promise;
      await r.fulfill({ json: ['bravo'] });
    });
    let searches = 0;
    await a.route('**/api/search', async (r) => {
      assert.equal(r.request().postDataJSON().query, 'alpa');
      if (++searches === 1) return r.fulfill({ json: ['alpha'] });
      localStarted.resolve();
      await localSearch.promise;
      await r.fulfill({ json: ['alpha'] });
    });
    await a.fill('#filter', 'alpa'); // Not a literal substring of either row.
    await text(a, '#list', 'alpha');
    await a.evaluate(() => HD.refresh());
    await localStarted.promise;
    await a.selectOption('#serverChoice', 'fixture');
    await remoteStarted.promise;
    assert.equal(await a.locator('#empty').textContent(), 'No matches.');
    const late = a.waitForResponse((r) => r.url() === `${base}/api/search`);
    localSearch.resolve();
    await late;
    assert.equal(await a.locator('#empty').textContent(), 'No matches.');
    remoteSearch.resolve();
    await text(a, '#list', 'bravo');
    assert.ok(!(await a.locator('#list').innerText()).includes('alpha'));
    console.log('PASS same-name remote inventory never receives local search results');
    await b.close();
    await a.selectOption('#serverChoice', '');
    await a.waitForFunction(() => HD.data.actions_allowed);
    const batch = await a.evaluate(() => HD.job('/api/control/stop', { name: 'alpha', others: ['bravo', 'charlie'] }));
    assert.equal(batch.count, 3);
    await text(a, '#result', '“alpha” + 2 more · failed');
    await text(a, '#transcript', 'bravo: stop failed');
    await text(a, '#transcript', 'charlie: skipped');

    const theme = async (p, wanted) => p.waitForFunction((x) => document.documentElement.dataset.theme === x, wanted);
    const sizes = [320, 390, 800, 801, 1000, 1440];
    const fits = async (p) => {
      for (const width of sizes) {
        await p.setViewportSize({ width, height: 850 });
        const excess = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        assert.ok(excess <= 0, `Dock overflows at ${width}px by ${excess}px`);
      }
    };
    await theme(a, 'dark');
    await fits(a);
    await a.click('#theme'); // auto → dark → light
    await a.click('#theme');
    await theme(a, 'light');
    assert.equal(await a.locator('html').evaluate((n) => getComputedStyle(n).colorScheme), 'light');
    assert.equal(await a.locator('html').evaluate((n) => getComputedStyle(n).backgroundColor), 'rgb(242, 245, 250)');
    await fits(a);
    await new Promise((ok) => peer.listen(0, '127.0.0.1', ok));
    const other = await context.newPage();
    await other.goto(`http://127.0.0.1:${peer.address().port}/`);
    await theme(other, 'light');
    const clean = await browser.newContext({ colorScheme: 'dark' });
    await clean.addCookies((await context.cookies(base)).filter((cookie) => cookie.name === 'hemo_theme'));
    const fresh = await clean.newPage();
    await fresh.goto(base);
    await fresh.locator('#token').waitFor();
    await theme(fresh, 'light'); // The theme cookie came before the sign-in cookie.
    await fresh.fill('#token', token);
    await fresh.press('#token', 'Enter');
    await fresh.waitForFunction(() => HD.data.actions_allowed);
    await clean.close();
    await other.click('#theme'); // select auto on a different port; dark OS preference
    await theme(other, 'dark');
    await a.bringToFront();
    await a.reload();
    await theme(a, 'dark');
    await a.emulateMedia({ colorScheme: 'light' });
    await theme(a, 'light');
    await a.waitForFunction(() => window.HD?.data.actions_allowed); // auth cookie still works
    console.log('PASS shared Light/Auto and session cookie across loopback ports, 6 widths per theme');
    const restart = `${base}/api/containers/alpha/restart`;
    let sends = 0;
    a.on('request', r => { if (r.url() === restart && r.method() === 'POST') sends++; });
    const confirm = a.getByRole('dialog').filter({hasText:'Restart container “alpha”?'});
    const ask = () => a.evaluate(() => HD.act('restart', 'container', 'alpha'));
    await ask();
    await confirm.waitFor();
    await a.keyboard.press('Escape');
    await confirm.waitFor({state:'hidden'});
    assert.equal(sends, 0);
    await ask();
    const accepted = a.waitForResponse(r => r.url() === restart && r.request().method() === 'POST');
    await confirm.getByRole('button', {name:'Restart', exact:true}).click();
    assert.equal((await accepted).status(), 202);
    await text(a, '#result', '“alpha” · done');
    assert.equal(sends, 1);
    assert.equal(staleSends, 1); // Only the fresh, accepted review sent a restart.
    a.off('request', staleRoute);
    console.log('PASS stale and canceled confirmations send nothing; fresh confirmation sends once');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
    if (peer.listening) peer.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; });

// Chromium regression for the shipped app page with only fictional API replies.
// Run with Playwright on NODE_PATH and HEMODOCK_TEST_BROWSER pointing to Chromium.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const net = require('node:net');
const http = require('node:http');
const { once } = require('node:events');
const { spawn } = require('node:child_process');
const { chromium } = require('playwright');

async function port() {
  const listener = net.createServer().listen(0, '127.0.0.1');
  await once(listener, 'listening');
  const port = listener.address().port;
  await new Promise(resolve => listener.close(resolve));
  return port;
}

// Obtain the exact compiled app shell. The browser below still uses only
// intercepted API replies, including the deliberately interrupted requests.
async function compiledPage() {
  const binary = process.argv[2] || process.env.BINARY;
  assert.ok(binary, 'Usage: node tests/logs.cjs PATH_TO_BINARY');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dock-logs-'));
  const upstream = await port();
  const token = path.join(dir, 'token');
  fs.writeFileSync(token, 'a'.repeat(64) + '\n', {mode:0o600});
  const child = spawn(path.resolve(binary), ['--state', dir, '--socket', path.join(dir, 'no-engine.sock'), 'serve', '--port', String(upstream), '--token-file', token, '--allow-host', 'fixture.test', '--passkey-origin', 'https://fixture.test'], {stdio: ['ignore', 'ignore', 'inherit']});
  const done = once(child, 'exit');
  const get = pathname => new Promise(resolve => {
    const request = http.get({host:'127.0.0.1',port:upstream,path:pathname,headers:{Host:'fixture.test'}}, response => {
      const chunks = [];
      response.on('data', chunk => chunks.push(chunk));
      response.on('end', () => resolve({status: response.statusCode, headers: response.headers, body: Buffer.concat(chunks)}));
    });
    request.on('error', () => resolve(null));
  });
  try {
    for (let attempt=0; attempt<100; attempt++) {
      if (child.exitCode !== null) throw Error('fixture server exited before serving the shell');
      const reply = await get('/');
      if (reply) {
        assert.equal(reply.status, 200);
        assert.match(reply.body.toString('utf8'), /<script>HD\.start\(\)<\/script>/);
        const csp = reply.headers['content-security-policy'];
        assert.equal(reply.headers['content-type'], 'text/html; charset=utf-8');
        assert.match(csp, /(?:^|; )script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
        const wasm = await get('/client-v1.wasm');
        assert.equal(wasm.status, 200);
        assert.equal(wasm.headers['content-type'], 'application/wasm');
        assert.match(wasm.headers['content-security-policy'], /(?:^|; )script-src 'unsafe-inline';/);
        assert.ok(WebAssembly.validate(wasm.body));
        if (process.argv[3]) assert.ok(wasm.body.equals(fs.readFileSync(process.argv[3])), 'binary did not embed the release WASM');
        return {html: reply, wasm};
      }
      await new Promise(resolve => setTimeout(resolve, 40));
    }
    throw Error('fixture server did not make the shell ready');
  } finally {
    child.kill('SIGTERM');
    await done;
    fs.rmSync(dir, {recursive: true, force: true});
  }
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.HEMODOCK_TEST_BROWSER });
  try {
    const origin = 'http://127.0.0.1:1'; // Fulfilled in Chromium; no TCP service or Docker.
    const context = await browser.newContext({ viewport: { width: 320, height: 800 }, colorScheme: 'dark', acceptDownloads: true,
      locale: 'en-US', timezoneId: 'America/Los_Angeles' });
    await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin });
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const issues = [], logRequests = [];
    let clientRequests = 0;
    page.on('pageerror', e => issues.push(e.message));
    const names = ['fixture-alpha', 'fixture-beta'];
    const stack = { name: 'fixture-mixed-stack', state: 'partial', running: 1, total: 2 };
    const containers = names.map((name, i) => ({ name, stack: stack.name, state: i ? 'exited' : 'running',
      status: i ? 'Exited' : 'Up About 2 hours', ports: i ? [] : ['0.0.0.0:5432->5432/tcp', '[::]:8443->443/tcp', '0.0.0.0:8443->443/tcp'],
      image: 'example', created: 1 }));
    const at = '2025-01-01T12:00:00Z';
    const midnight = Date.parse('2025-06-05T07:00:00Z') / 1000;
    const action = (at, target) => ({at, target, kind:'stack', source:'web', action:'deploy', seconds:2, ok:true});
    const observed = {at:midnight, target:'history-replica', source:'docker', action:'recreated', result:'observed',
      before:{at:midnight - 60, cpu:0, memory:200}, after:null};
    const line = (stream, text) => ({ at, stream, text });
    const alpha = [line('out', 'ERROR fixture [a] (stdout)'), line('err', '🌊 fixture [A] [A] <img src=none>'),
      line('err', 'fixture [b]'), line('out', 'fixture a')];
    let hold, offline = false;
    const {html, wasm} = await compiledPage();
    const mount = '/fixture/dock/';
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      const method = route.request().method();
      if (url.origin !== origin) {
        issues.push('Unexpected origin: ' + url.origin);
        return route.abort();
      }
      if (method === 'GET' && url.pathname === mount) {
        return route.fulfill({contentType:html.headers['content-type'], body:html.body,
          headers:{'content-security-policy':html.headers['content-security-policy']}});
      }
      if (method === 'GET' && url.pathname === mount + 'client-v1.wasm') {
        clientRequests++;
        return route.fulfill({contentType:wasm.headers['content-type'], body:wasm.body});
      }
      if (offline) return route.abort('internetdisconnected');
      if (method === 'POST' && url.pathname === '/passkey/activity') return route.fulfill({ status: 204 });
      const json = data => route.fulfill({ json: data });
      if (method === 'GET') {
        if (url.pathname === '/passkey/status' && url.search === '')
          return json({ setup: true, signed: false, token: false, back: '' });
        if (url.pathname === '/api/overview') return json({ containers, stacks: [stack],
          usage: [{name:names[0], cpu:[10,20], memory:[20,40]}], now: 10, cores: 2, step: 5, level: 1, observations:[observed],
          actions_allowed: true, manage_allowed: true,
          dashboard: {children:[[0,1]], loose:[], loose_running:0, running:[0], stopped:[1],
            attention:[1], engine_attention:[1], unhealthy:0, engine_unhealthy:0, restarting:0, blocked:0} });
        if (url.pathname === '/api/icons') return json({});
        if (url.pathname === '/api/updates/available') return json([]);
        if (url.pathname === '/api/history') return json([action(midnight, 'history-new-stack'), action(midnight - 1, 'history-old-stack')]);
        if (['/api/images', '/api/volumes', '/api/networks', '/api/servers'].includes(url.pathname)) return json([]);
        if (url.pathname === '/api/stream' && url.search === '?topic=events') return route.fulfill({ status: 204 });
        for (const name of names) {
          const base = '/api/containers/' + name;
          if (url.pathname === base) return json({ command: [], mounts: [], environment: [], networks: [] });
          if (url.pathname === base + '/logs') {
            logRequests.push({ name, query: url.search });
            if (hold) await hold;
            return json({ name, lines: name === names[0] ? alpha : [line('out', 'other container')] });
          }
        }
      }
      issues.push('Unexpected request: ' + method + ' ' + url.pathname);
      return route.abort();
    });
    await page.clock.install();
    await page.goto(origin + mount + '#containers');
    assert.equal(await page.locator('html').getAttribute('data-theme'), 'dark');
    const table = page.locator('table.containers');
    const namesInOrder = () => table.locator('tbody tr .member > :last-child').allTextContents();
    // The active sort button's accessible name includes the CSS direction arrow.
    await table.getByRole('button', {name:/^Name/}).click();
    assert.deepEqual(await namesInOrder(), [...names].reverse());
    const uptime = table.getByRole('button', {name:/^Uptime/});
    await uptime.click();
    await uptime.click();
    assert.deepEqual(await namesInOrder(), names, 'exited uptime must remain last in descending order');
    assert.equal(await table.getByRole('link', {name:`Open ${names[0]} on port 8443`}).getAttribute('href'), 'https://127.0.0.1:8443');
    assert.equal(await table.getByRole('link', {name:`Open ${names[0]} on port 5432`}).count(), 0);
    await page.getByRole('link', { name: names[0], exact: true }).click();
    const logs = page.getByLabel('Container logs', { exact: true });
    const stream = page.getByRole('combobox', { name: 'Log stream', exact: true });
    const query = page.getByRole('searchbox', { name: 'Filter logs', exact: true });
    const follow = page.getByRole('checkbox', { name: 'Follow', exact: true });
    const count = page.locator('#count');
    const messages = () => logs.locator('div > span').allTextContents();
    const snap = pattern => logs.getByText(pattern).first().waitFor();
    await snap('fixture [b]');
    assert.equal(clientRequests, 1, 'all app UI consumers must use one same-origin module');
    assert.equal(await page.locator('#panelcpu path').last().getAttribute('d'), 'M238.0 30.5L240.0 4.0');
    const slider = page.getByRole('slider', { name:'CPU history', exact:true });
    const chartCaption = () => slider.getAttribute('aria-valuetext');
    assert.equal(await chartCaption(), 'of one core 2.0%');
    await slider.press('ArrowLeft');
    assert.equal(await slider.getAttribute('aria-valuenow'), '0');
    assert.match(await chartCaption(), /1\.0%$/);
    await slider.press('ArrowRight');
    assert.equal(await slider.getAttribute('aria-valuenow'), '1');
    const chartRect = await slider.boundingBox();
    await page.mouse.move(chartRect.x + chartRect.width / 2, chartRect.y + chartRect.height / 2);
    assert.equal(await slider.getAttribute('aria-valuenow'), '0');
    await page.mouse.move(chartRect.x + chartRect.width / 2, chartRect.y - 2);
    assert.equal(await chartCaption(), 'of one core 2.0%');
    assert.deepEqual(await messages(), alpha.map(l => l.text));
    assert.deepEqual(await logs.locator('div').evaluateAll(rows => rows.map(row => row.className)), ['hot','hot','hot','']);
    await follow.uncheck();
    const before = logRequests.length;
    await stream.focus();
    await page.keyboard.press('End');
    assert.equal(await stream.inputValue(), 'err');
    assert.deepEqual(await messages(), [alpha[1].text, alpha[2].text]);
    assert.equal(await count.textContent(), '2 of 4 lines');
    await query.fill('[a]');
    assert.deepEqual(await messages(), [alpha[1].text]);
    assert.deepEqual(await logs.locator('mark').allTextContents(), ['[A]', '[A]']);
    assert.equal(await count.textContent(), '2 matches');
    assert.equal(await logs.locator('img').count(), 0);
    await page.clock.fastForward(3000);
    assert.equal(logRequests.length, before, 'filtering a paused window must stay local');

    const exported = `${at} stderr ${alpha[1].text}`;
    await page.getByRole('button', { name: 'Copy logs', exact: true }).click();
    await page.getByText('Copied', { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), exported);
    const downloaded = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Download logs', exact: true }).click();
    const file = await downloaded;
    assert.equal(file.suggestedFilename(), names[0] + '.txt');
    assert.equal(fs.readFileSync(await file.path(), 'utf8'), exported);
    await query.fill('no-such-line');
    assert.equal(await logs.textContent(), 'No matches.');
    await stream.selectOption('out');
    await query.fill('[a]');
    assert.deepEqual(await messages(), [alpha[0].text]); // Severity words are not stream metadata.

    let release;
    hold = new Promise(resolve => { release = resolve; });
    alpha.push(line('err', 'new stderr [A]'));
    try {
      const requested = page.waitForRequest(r => r.url().includes('/logs?'));
      await follow.check();
      await requested;
      await stream.selectOption('err');
    } finally {
      release();
      hold = null;
    }
    await snap('new stderr');
    assert.deepEqual(await messages(), [alpha[1].text, alpha[4].text]);
    assert.equal(await count.textContent(), '3 matches');
    assert.equal(await query.inputValue(), '[a]');
    alpha.push(line('out', 'hidden [A]'), line('err', 'polled stderr [A]'));
    await page.clock.fastForward(3000);
    await snap('polled stderr');
    assert.deepEqual(await messages(), [alpha[1].text, alpha[4].text, alpha[6].text]);
    assert.ok(logRequests.every(r => r.query === '?tail=200'));

    await page.setViewportSize({ width: 1440, height: 800 });
    const openFind = page.getByRole('button', { name: 'Find', exact: true });
    const find = page.getByRole('searchbox', { name: 'Find in logs', exact: true });
    const next = page.getByRole('button', { name: 'Next match', exact: true });
    const prev = page.getByRole('button', { name: 'Previous match', exact: true });
    const position = page.locator('#logPosition');
    const current = logs.locator('mark.current');
    const match = async (label, value, index) => {
      assert.equal(await position.textContent(), label);
      assert.equal(await current.textContent(), value);
      assert.equal(await logs.locator('mark').nth(index).evaluate(n => n.classList.contains('current')), true);
    };
    await follow.uncheck();
    const beforeFind = logRequests.length;
    offline = true;
    await context.setOffline(true);
    await logs.focus();
    await page.keyboard.press('Control+f');
    assert.equal(await find.evaluate(n => n === document.activeElement), true);
    await find.fill('[a]');
    assert.equal(await logs.locator('mark').count(), 4);
    await match('1 of 4', '[A]', 0);
    await find.press('Shift+Enter');
    await match('4 of 4', '[A]', 3);
    await find.press('Enter');
    await match('1 of 4', '[A]', 0);
    await next.click();
    await match('2 of 4', '[A]', 1); // Two distinct matches on the same line.
    await prev.click();
    await match('1 of 4', '[A]', 0);
    await find.fill('no match in window');
    assert.equal(await position.textContent(), 'No matches');
    assert.equal(await prev.isDisabled(), true);
    assert.equal(await next.isDisabled(), true);
    assert.deepEqual(await messages(), [alpha[1].text, alpha[4].text, alpha[6].text]);
    await find.press('Escape');
    assert.equal(await find.isVisible(), false);
    assert.equal(await openFind.evaluate(n => n === document.activeElement), true);
    assert.equal(await query.inputValue(), '[a]');
    assert.equal(await logs.locator('mark').count(), 4); // Filter highlights restored.
    assert.equal(logRequests.length, beforeFind, 'Find and navigation must stay local');
    await context.setOffline(false);
    offline = false;

    await page.setViewportSize({ width: 320, height: 700 });
    await page.emulateMedia({ colorScheme: 'light' });
    await page.waitForFunction(() => document.documentElement.dataset.theme === 'light');
    await openFind.click();
    await find.fill('stderr');
    await next.click();
    await match('2 of 2', 'stderr', 1);
    await page.getByRole('button', { name: 'Copy logs', exact: true }).click();
    // Copy still includes the first filtered line, which Find did not match.
    const filteredExport = [1, 4, 6].map(i => `${at} stderr ${alpha[i].text}`).join('\n');
    await page.waitForFunction(async expected => (await navigator.clipboard.readText()) === expected, filteredExport);

    let releaseSelection;
    hold = new Promise(resolve => { releaseSelection = resolve; });
    const unmatched = line('err', '[A] nonmatching arrival');
    alpha.push(unmatched);
    try {
      const requested = page.waitForRequest(r => r.url().includes('/logs?'));
      await follow.check();
      const request = await requested;
      await current.evaluate(node => getSelection().selectAllChildren(node));
      releaseSelection();
      hold = null;
      await (await request.response()).finished();
      await page.clock.fastForward(3000);
      assert.equal(await page.evaluate(() => getSelection().toString()), 'stderr');
      assert.equal(await logs.getByText(unmatched.text, { exact: false }).count(), 0);
      await match('2 of 2', 'stderr', 1);
    } finally {
      releaseSelection();
      hold = null;
    }
    await page.evaluate(() => getSelection().removeAllRanges());
    await page.clock.fastForward(3000);
    await snap(unmatched.text);
    await match('2 of 2', 'stderr', 1);
    alpha.push(line('err', '[A] another stderr match'));
    await page.clock.fastForward(3000);
    await snap('another stderr match');
    await match('2 of 3', 'stderr', 1);

    const long = line('err', '[A] ' + 'x'.repeat(1600) + ' end-of-long-line');
    alpha.push(long);
    await page.getByRole('button', { name: 'Refresh logs', exact: true }).click();
    await snap('end-of-long-line');
    await follow.uncheck();
    await find.fill('end-of-long-line');
    await match('1 of 1', 'end-of-long-line', 0);
    assert.equal(await logs.evaluate(n => n.scrollWidth - n.clientWidth), 0, 'long token wraps within the phone viewport');
    const wrap = page.getByRole('button', { name: 'Wrap lines', exact: true });
    await wrap.click();
    await next.click();
    assert.ok(await logs.evaluate(n => n.scrollLeft) > 0, 'find scrolls horizontally in no-wrap mode');
    assert.ok(await current.evaluate(n => {
      const hit = n.getBoundingClientRect(), viewport = n.closest('#logs').getBoundingClientRect();
      return hit.left >= viewport.left && hit.right <= viewport.right && hit.top >= viewport.top && hit.bottom <= viewport.bottom;
    }), 'the offscreen match was revealed on both axes');
    await wrap.click();

    for (const width of [320, 390, 800, 801, 1000, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      assert.equal(await page.locator('#inspect').evaluate(n => n.scrollWidth - n.clientWidth), 0, `drawer overflow at ${width}px`);
      assert.equal(await page.locator('#logFind').evaluate(n => n.scrollWidth - n.clientWidth), 0, `find overflow at ${width}px`);
      const searchRect = await find.boundingBox(), previousRect = await prev.boundingBox(), logRect = await logs.boundingBox();
      assert.ok(searchRect.width >= 64 && searchRect.x + searchRect.width <= previousRect.x, `find input has room at ${width}px`);
      assert.ok(logRect.y >= previousRect.y + previousRect.height && logRect.height >= 180, `logs clear the toolbar at ${width}px`);
      assert.ok(await current.isVisible());
    }
    await page.getByRole('button', { name: 'Close panel', exact: true }).click();
    await page.getByRole('link', { name: names[1], exact: true }).click();
    await snap('other container');
    assert.equal(await stream.inputValue(), '');
    assert.equal(await query.inputValue(), '');
    assert.equal(await find.isVisible(), false);
    await openFind.click();
    assert.equal(await find.inputValue(), '');
    await page.getByRole('button', { name: 'Close find', exact: true }).click();
    await stream.selectOption('err');
    assert.equal(await logs.textContent(), 'No stderr lines in this log window.');
    await page.getByRole('button', { name: 'Close panel', exact: true }).click();
    await page.goto(origin + mount + '#stacks');
    const meta = page.locator('.stack .meta').filter({ has: page.getByRole('heading', { name: stack.name }) });
    const actions = page.locator('.stack .actions').filter({ has: page.getByRole('button', { name: 'Live logs ' + stack.name }) });
    await meta.waitFor();
    assert.equal(await actions.getByRole('button').count(), 6);
    for (const width of [320, 390, 590, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      const title = await meta.getByRole('heading').boundingBox(), status = await meta.getByText('1/2').boundingBox(),
        tools = await actions.boundingBox();
      assert.ok(title.width > 100 && status.width > 0, `stack title and status have room at ${width}px`);
      if (width <= 590) assert.ok(tools.y >= Math.max(title.y + title.height, status.y + status.height),
        `stack actions must be below the title and status at ${width}px`);
    }
    await page.goto(origin + mount + '#history');
    const history = page.getByRole('table', {name:'History', exact:true});
    await history.getByText(/history-old-stack/).waitFor();
    assert.deepEqual(await history.locator('tbody th[scope=rowgroup]').allTextContents(), ['Thursday, June 5, 2025', 'Wednesday, June 4, 2025']);
    const historyRows = history.locator('tbody tr:not(.day)');
    const historyActions = () => historyRows.locator('td:first-child').allTextContents();
    assert.equal(await historyRows.count(), 3);
    const historyText = await historyActions();
    assert.match(historyText[0], /Deploy stack “history-new-stack”/);
    assert.match(historyText[1], /Recreated container “history-replica”Before: 0\.0% CPU · 200\sKB RAM .* · After: unavailable/);
    assert.match(historyText[2], /Deploy stack “history-old-stack”/);
    assert.deepEqual(await historyRows.locator('td:last-child').allTextContents(), ['Done', 'Observed', 'Done']);
    offline = true;
    await context.setOffline(true);
    const historyFilter = page.locator('#filter');
    await historyFilter.fill('history-old-stack');
    assert.deepEqual(await history.locator('tbody th[scope=rowgroup]').allTextContents(), ['Wednesday, June 4, 2025']);
    assert.deepEqual(await historyActions(), [historyText[2]]);
    await historyFilter.fill('history-replica');
    assert.deepEqual(await history.locator('tbody th[scope=rowgroup]').allTextContents(), ['Thursday, June 5, 2025']);
    assert.deepEqual(await historyActions(), [historyText[1]]);
    assert.deepEqual(issues, []);
    console.log('PASS nested shell: log selection/find/export/severity, layout, chart input, local history days and comparisons; offline find and history filter');
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
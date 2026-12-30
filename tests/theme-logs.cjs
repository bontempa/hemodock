// Release binary and public token flow; only the Docker Engine is fictional.
const assert = require('node:assert/strict');
const { once } = require('node:events');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const ui = require('./ui.cjs');

const stack = 'fixture-mixed-stack';
const names = ['fixture-alpha', 'fixture-beta'];
const ids = ['a'.repeat(64), 'b'.repeat(64)];
const at = '2025-01-01T12:00:00Z';
const first = 'ERROR stdout [a]';
const second = 'fixture [A] [A] <img src=none>';
const alpha = [[1, first], [2, second], [2, 'fixture [b]'], [1, 'plain stdout']];
const beta = 'combined TTY output';
const logRequests = [], writes = [];
const frame = ([stream, text]) => {
  const bytes = Buffer.from(`${at} ${text}\n`);
  const header = Buffer.alloc(8);
  header[0] = stream;
  header.writeUInt32BE(bytes.length, 4);
  return Buffer.concat([header, bytes]);
};

async function run() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'dock-ui-'));
  const socket = path.join(dir, 'engine.sock');
  process.on('exit', () => fs.rmSync(dir, { recursive: true, force: true }));
  const rows = names.map((name, i) => ({ Id: ids[i], Names: ['/' + name], Image: 'fixture',
    ImageID: 'sha256:' + ids[i], State: i ? 'exited' : 'running', Status: i ? 'Exited' : 'Up', Ports: [],
    Labels: { 'com.docker.compose.project': stack, 'com.docker.compose.service': name }, Created: 1 }));
  const engine = http.createServer((req, res) => {
    let data;
    if (req.method !== 'GET') writes.push(req.method + ' ' + req.url);
    else data = { '/version': { Version: 'fixture' }, '/containers/json?all=1': rows,
      '/info': {}, '/images/json': [], '/volumes': { Volumes: [] }, '/networks': [] }[req.url];
    for (const [i, id] of ids.entries()) {
      if (req.method !== 'GET') break;
      const base = '/containers/' + id;
      if (req.url === base + '/json') data = { Id: id, Name: '/' + names[i], Image: 'sha256:' + id,
        Config: { Image: 'fixture', Tty: i === 1, Env: [], Cmd: [] }, HostConfig: { RestartPolicy: { Name: 'no' } },
        State: { Status: 'running', StartedAt: at, FinishedAt: '', ExitCode: 0 }, RestartCount: 0,
        Mounts: [], NetworkSettings: { Networks: {} } };
      if (req.url.startsWith(base + '/logs?')) {
        logRequests.push(req.url.slice(base.length));
        data = i === 0 ? Buffer.concat(alpha.map(frame)) : Buffer.from(`${at} ${beta}\n`);
      }
    }
    const body = Buffer.isBuffer(data) ? data : Buffer.from(JSON.stringify(data || {}));
    res.writeHead(data ? 200 : 404, { Connection: 'close', 'Content-Length': body.length });
    res.end(body);
  });
  engine.listen(socket);
  await once(engine, 'listening');
  await ui.run(async ({ page, context, host, token, fits }) => {
    const origin = `http://${host}`;
    const peer = 'http://127.0.0.1:1/theme-fixture';
    const unavailable = [];
    page.on('response', r => { if (r.status() >= 500) unavailable.push(new URL(r.url()).pathname); });
    const theme = page.locator('#theme');
    const cookies = async () => Object.fromEntries((await context.cookies(origin)).map(c => [c.name, c.value]));
    const mode = async (choice, rendered) => {
      await page.waitForFunction(expected => document.documentElement.dataset.theme === expected, rendered);
      assert.equal(await theme.getAttribute('aria-label'), `Theme: ${choice}. Switch to ${{ auto: 'dark', dark: 'light', light: 'auto' }[choice]}`);
      assert.equal(await page.locator('html').evaluate(n => getComputedStyle(n).colorScheme), rendered);
      assert.equal(await page.locator('meta[name=theme-color]').getAttribute('content'), rendered === 'light' ? '#f6f8fc' : '#101319');
    };
    // Reuse the assets actually served in the head on a peer port, with no outside network access.
    const css = await page.locator('head > style').first().textContent();
    const script = await page.locator('head > script').first().textContent();
    assert.match(script, /hemo_theme/);
    assert.match(css, /data-theme=light/);
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin === origin) return route.continue();
      if (url.href !== peer) return route.abort();
      return route.fulfill({ contentType: 'text/html', body: `<!doctype html><head><style>${css}</style><script>${script}</script></head><body><button></button><script>Hemo.theme(document.querySelector('button'))</script></body>` });
    });
    const other = await context.newPage();
    await other.goto(peer);
    await other.getByRole('button', { name: /^Theme: auto/ }).click();
    await other.getByRole('button', { name: /^Theme: dark/ }).click();
    await page.bringToFront();
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.reload();
    await page.locator('#login').waitFor();
    await mode('light', 'light');
    assert.equal((await page.request.get(origin + '/api/overview')).status(), 401);
    await page.locator('#token').fill(token);
    await page.locator('#token').press('Enter');
    await page.waitForFunction(() => document.querySelector('#state').textContent === 'Live');
    const session = (await cookies()).hemodock;
    assert.ok(session);
    assert.deepEqual(await cookies(), { hemodock: session, hemo_theme: 'light' });
    await context.clearCookies({ name: 'hemo_theme' });
    await page.reload();
    await mode('auto', 'dark');
    await page.waitForFunction(() => document.querySelector('#state').textContent === 'Live');
    await theme.focus();
    assert.equal(await theme.evaluate(n => getComputedStyle(n).outlineStyle), 'solid');
    await theme.press('Enter');
    await mode('dark', 'dark');
    await page.emulateMedia({ colorScheme: 'light' });
    await mode('dark', 'dark');
    assert.deepEqual(await cookies(), { hemodock: session, hemo_theme: 'dark' });
    assert.equal((await page.request.get(origin + '/api/overview')).status(), 200);

    const widths = [320, 370, 371, 390, 589, 590, 591, 799, 800, 801, 999, 1000, 1199, 1200, 1201, 1440];
    for (const rendered of ['dark', 'light']) {
      if (rendered === 'light') await theme.click();
      await mode(rendered, rendered);
      const contrast = await page.evaluate(() => {
        const root = getComputedStyle(document.documentElement);
        const canvas = document.createElement('canvas').getContext('2d');
        const luminance = color => {
          canvas.clearRect(0, 0, 1, 1);
          canvas.fillStyle = color;
          canvas.fillRect(0, 0, 1, 1);
          const values = [...canvas.getImageData(0, 0, 1, 1).data].slice(0, 3).map(x => x / 255);
          return values.map(x => x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4)
            .reduce((sum, x, i) => sum + x * [0.2126, 0.7152, 0.0722][i], 0);
        };
        const pairs = ['text', 'muted', 'dim', 'blue', 'red', 'green', 'orange'].flatMap(fg =>
          ['bg', 'card', 'sink', 'raised'].map(bg => [fg, bg]));
        pairs.push(['on-blue', 'blue'], ['bg', 'orange']); // Primary button and log match highlighting.
        return pairs.map(([fg, bg]) => {
          const a = luminance(root.getPropertyValue('--' + fg));
          const b = luminance(root.getPropertyValue('--' + bg));
          return [`${fg}/${bg}`, (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)];
        });
      });
      for (const [pair, ratio] of contrast) assert.ok(ratio >= 4.5, `${rendered} ${pair}: ${ratio.toFixed(2)} contrast`);
      for (const width of widths) {
        await page.setViewportSize({ width, height: 850 });
        await fits();
        const problems = await page.evaluate(() => {
          const rects = [...document.querySelectorAll('header .brand, #views a, #more, #state, #reload, #theme, #logout')]
            .map(n => [n.id || n.textContent, n.getBoundingClientRect()]).filter(([, r]) => r.width && r.height);
          return rects.flatMap(([name, a], i) => [
            ...(a.left < -0.5 || a.right > innerWidth + 0.5 ? [name + ' out of bounds'] : []),
            ...rects.slice(i + 1).filter(([, b]) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 &&
              Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5).map(([other]) => `${name} / ${other}`),
          ]);
        });
        assert.deepEqual(problems, [], `${rendered} at ${width}px`);
      }
      await page.locator('#views a[href="#containers"]').click();
      // Overview also links to this container. Wait for hashchange to reset the old filter first.
      await page.locator('#views a[href="#containers"][aria-current="page"]').waitFor({ state: 'attached' });
      await page.getByRole('link', { name: names[0], exact: true }).waitFor();
      await page.locator('#filter').fill('fictional draft');
      for (let i = 0; i < 3; i++) await theme.click();
      await mode(rendered, rendered);
      assert.equal(await page.locator('#filter').inputValue(), 'fictional draft');
      assert.equal(await page.locator('#views a[href="#containers"]').getAttribute('aria-current'), 'page');
      await page.locator('#filter').clear();

      const more = page.locator('#more');
      const menu = page.locator('#moreList');
      await page.setViewportSize({ width: 800, height: 850 });
      await more.click();
      const focused = await menu.locator('a:focus').getAttribute('href');
      for (const width of [801, 800]) {
        await page.setViewportSize({ width, height: 850 });
        assert.equal(await more.getAttribute('aria-expanded'), 'true');
        assert.equal(await menu.locator('a:focus').getAttribute('href'), focused);
        await fits();
      }
      await page.keyboard.press('Escape');
      assert.equal(await more.getAttribute('aria-expanded'), 'false');
      assert.ok(await more.evaluate(n => document.activeElement === n));
    }
    await other.reload();
    assert.equal(await other.locator('html').getAttribute('data-theme'), 'light');
    await other.close();
    await page.bringToFront();

    await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin });
    await page.setViewportSize({ width: 320, height: 800 });
    await page.clock.install();
    await page.getByRole('link', { name: names[0], exact: true }).click();
    const logs = page.getByLabel('Container logs', { exact: true });
    const stream = page.getByRole('combobox', { name: 'Log stream' });
    const query = page.getByRole('searchbox', { name: 'Filter logs' });
    const follow = page.getByRole('checkbox', { name: 'Follow' });
    const visible = () => logs.locator('div > span').allTextContents();
    await logs.getByText('fixture [b]').waitFor();
    assert.deepEqual(await visible(), alpha.map(([, text]) => text));
    await follow.uncheck();
    const before = logRequests.length;
    await stream.focus();
    await page.keyboard.press('End');
    assert.equal(await stream.inputValue(), 'err');
    assert.deepEqual(await visible(), [second, 'fixture [b]']);
    assert.equal(await page.locator('#count').textContent(), '2 of 4 lines');
    await query.fill('[a]');
    assert.deepEqual(await visible(), [second]);
    assert.deepEqual(await logs.locator('mark').allTextContents(), ['[A]', '[A]']);
    assert.equal(await page.locator('#count').textContent(), '2 matches');
    assert.equal(await logs.locator('img').count(), 0);
    await page.clock.fastForward(3000);
    assert.equal(logRequests.length, before, 'filtering a paused window must stay local');

    const exported = `${at} stderr ${second}`;
    await page.getByRole('button', { name: 'Copy logs' }).click();
    await page.getByText('Copied', { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), exported);
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Download logs' }).click();
    assert.equal(fs.readFileSync(await (await download).path(), 'utf8'), exported);
    await query.fill('no-such-line');
    assert.equal(await logs.textContent(), 'No matches.');
    await stream.selectOption('out');
    await query.fill('[a]');
    assert.deepEqual(await visible(), [first]);

    let release;
    const hold = new Promise(resolve => { release = resolve; });
    await page.route(url => url.origin === origin && url.pathname.endsWith('/logs') && url.search === '?tail=200', async route => {
      await hold;
      await route.continue();
    }, { times: 1 });
    alpha.push([2, 'refreshed stderr [A]']);
    try {
      const requested = page.waitForRequest(r => r.url().includes('/logs?'));
      await follow.check();
      await requested;
      await stream.selectOption('err');
    } finally { release(); }
    await logs.getByText('refreshed stderr').waitFor();
    assert.deepEqual(await visible(), [second, 'refreshed stderr [A]']);
    alpha.push([1, 'hidden [A]'], [2, 'polled stderr [A]']);
    await page.clock.fastForward(3000);
    await logs.getByText('polled stderr').waitFor();
    assert.deepEqual(await visible(), [second, 'refreshed stderr [A]', 'polled stderr [A]']);
    assert.equal(await query.inputValue(), '[a]');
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
    assert.deepEqual(await visible(), [second, 'refreshed stderr [A]', 'polled stderr [A]']);
    await find.press('Escape');
    assert.equal(await find.isVisible(), false);
    assert.equal(await openFind.evaluate(n => n === document.activeElement), true);
    assert.equal(await query.inputValue(), '[a]');
    assert.equal(await logs.locator('mark').count(), 4); // Filter highlights restored.
    assert.equal(logRequests.length, beforeFind, 'Find and navigation must stay local');

    await page.setViewportSize({ width: 320, height: 700 });
    await openFind.click();
    await find.fill('stderr');
    await next.click();
    await match('2 of 2', 'stderr', 1);
    await page.getByRole('button', { name: 'Copy logs', exact: true }).click();
    // Copy still includes the first filtered line, which Find did not match.
    const filteredExport = [second, 'refreshed stderr [A]', 'polled stderr [A]'].map(text => `${at} stderr ${text}`).join('\n');
    await page.waitForFunction(async expected => (await navigator.clipboard.readText()) === expected, filteredExport);
    const findDownload = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Download logs' }).click();
    assert.equal(fs.readFileSync(await (await findDownload).path(), 'utf8'), filteredExport);

    let releaseSelection;
    const selectionHold = new Promise(resolve => { releaseSelection = resolve; });
    await page.route(url => url.origin === origin && url.pathname.endsWith('/logs') && url.search === '?tail=200', async route => {
      await selectionHold;
      await route.continue();
    }, { times: 1 });
    const unmatched = '[A] nonmatching arrival';
    alpha.push([2, unmatched]);
    try {
      const requested = page.waitForRequest(r => r.url().includes('/logs?'));
      await follow.check();
      const request = await requested;
      await current.evaluate(node => getSelection().selectAllChildren(node));
      releaseSelection();
      await (await request.response()).finished();
      await page.clock.fastForward(3000);
      assert.equal(await page.evaluate(() => getSelection().toString()), 'stderr');
      assert.equal(await logs.getByText(unmatched, { exact: false }).count(), 0);
      await match('2 of 2', 'stderr', 1);
    } finally {
      releaseSelection();
    }
    await page.evaluate(() => getSelection().removeAllRanges());
    await page.clock.fastForward(3000);
    await logs.getByText(unmatched).waitFor();
    await match('2 of 2', 'stderr', 1);
    alpha.push([2, '[A] another stderr match']);
    await page.clock.fastForward(3000);
    await logs.getByText('another stderr match').waitFor();
    await match('2 of 3', 'stderr', 1);

    const long = [2, '[A] ' + 'x'.repeat(1600) + ' end-of-long-line'];
    alpha.push(long);
    await page.getByRole('button', { name: 'Refresh logs', exact: true }).click();
    await logs.getByText('end-of-long-line').waitFor();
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

    assert.ok(logRequests.every(url => url === '/logs?stdout=1&stderr=1&timestamps=1&tail=200'));
    for (const width of [320, 390, 800, 801, 1000, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      assert.equal(await page.locator('#inspect').evaluate(n => n.scrollWidth - n.clientWidth), 0, `drawer overflow at ${width}px`);
      assert.equal(await page.locator('#logFind').evaluate(n => n.scrollWidth - n.clientWidth), 0, `find overflow at ${width}px`);
      const searchRect = await find.boundingBox(), previousRect = await prev.boundingBox(), logRect = await logs.boundingBox();
      assert.ok(searchRect.width >= 64 && searchRect.x + searchRect.width <= previousRect.x, `find input has room at ${width}px`);
      assert.ok(logRect.y >= previousRect.y + previousRect.height && logRect.height >= 180, `logs clear the toolbar at ${width}px`);
      assert.ok(await current.isVisible());
    }
    await page.getByRole('button', { name: 'Close panel' }).click();
    await page.getByRole('link', { name: names[1], exact: true }).click();
    await logs.getByText(beta).waitFor();
    assert.equal(await stream.inputValue(), '');
    assert.equal(await query.inputValue(), '');
    assert.equal(await find.isVisible(), false);
    await openFind.click();
    assert.equal(await find.inputValue(), '');
    await page.getByRole('button', { name: 'Close find', exact: true }).click();
    await stream.selectOption('err');
    assert.equal(await logs.textContent(), 'No stderr lines in this log window.');
    await stream.selectOption('out');
    assert.deepEqual(await visible(), [beta]);
    await page.getByRole('button', { name: 'Close panel' }).click();

    await page.evaluate(() => { location.hash = '#stacks'; });
    const meta = page.locator('.stack .meta').filter({ has: page.getByRole('heading', { name: stack }) });
    const actions = page.locator('.stack .actions').filter({ has: page.getByRole('button', { name: 'Live logs ' + stack }) });
    await meta.waitFor();
    await actions.waitFor();
    assert.equal(await actions.getByRole('button').count(), 6);
    for (const width of [320, 390, 590, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      const title = await meta.getByRole('heading').boundingBox(), status = await meta.getByText('1/2').boundingBox(),
        tools = await actions.boundingBox();
      assert.ok(title.width > 100 && status.width > 0, `stack title and status have room at ${width}px`);
      if (width <= 590) assert.ok(tools.y >= Math.max(title.y + title.height, status.y + status.height),
        `stack actions must be below the title and status at ${width}px`);
    }

    await theme.click();
    await mode('auto', 'light');
    await page.emulateMedia({ colorScheme: 'dark' });
    await mode('auto', 'dark');
    await page.reload();
    await mode('auto', 'dark');
    await page.getByRole('button', { name: 'Sign out' }).click();
    await page.locator('#login').waitFor();
    assert.equal((await page.request.get(origin + '/api/overview')).status(), 401);
    assert.deepEqual(await cookies(), { hemo_theme: 'auto' });
    assert.deepEqual(writes, []);
    assert.deepEqual(unavailable, [], 'unexpected unavailable API routes');
  }, { args: ['--socket', socket, '--allow-actions', '--allow-manage'], signIn: false });
}
run().catch(error => { console.error(error); process.exit(1); });

// Optional browser pass, invoked only by the fake Engine harness.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const host = process.argv[2];
assert.match(host, /^127\.0\.0\.1:\d+$/);
(async () => {
  const browser = await chromium.launch({executablePath: process.env.HEMODOCK_TEST_BROWSER});
  try {
    const page = await browser.newPage({viewport: {width: 390, height: 844}});
    page.setDefaultTimeout(4500);
    page.on('pageerror', e => console.error(e.message));
    const ready = page.waitForResponse(r => r.url() === 'http://' + host + '/client-v1.wasm');
    const shell = await page.goto('http://' + host + '/');
    assert.match(shell.headers()['content-security-policy'], /script-src 'unsafe-inline' 'wasm-unsafe-eval';/);
    const asset = await ready;
    assert.equal(asset.status(), 200);
    assert.equal(asset.headers()['content-type'], 'application/wasm');
    assert.ok(WebAssembly.validate(await asset.body()));
    await page.fill('#token', require('node:fs').readFileSync(0,'utf8'));
    await page.press('#token','Enter');
    await page.waitForSelector('#filter');
    for (const [scope,query,found] of [
        ['stacks','lghhs','lighthouse'],['containers','hmdpr','hemodock-e2e-probe'],
        ['images','blwhl','blue-whale'],['history','archive','archive']]) {
      if (scope === 'images') await page.setViewportSize({width: 1280, height: 850});
      await page.evaluate(scope => location.hash = scope, scope);
      await page.waitForFunction(scope => document.querySelector('#title').textContent.toLowerCase() === scope, scope);
      const response = page.waitForResponse(r => r.url().endsWith('/api/search') && r.request().postDataJSON().query === query);
      await page.fill('#filter',query);
      assert.equal((await response).status(),200);
      await page.locator('#list').getByText(found,{exact:false}).first().waitFor();
      await page.fill('#filter','');
    }
    await page.route('**/api/search', route => route.abort());
    await page.fill('#filter','routine');
    await page.locator('#summary').filter({hasText:'Local filter only'}).waitFor();
    await page.locator('#list').getByText('routine',{exact:false}).first().waitFor();
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });

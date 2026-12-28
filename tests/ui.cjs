// Shared headless-browser helper for page tests. Real binary, real page, never the live service.
//   const ui = require('./ui.cjs');
//   ui.run(async ({ page, host, token, shot, server }) => { ... }, { args: ['--allow-actions'] });
// Usage: node tests/NAME.cjs PATH_TO_BINARY   (screenshots go to $HEMODOCK_SHOTS when set)
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const { chromium } = require('playwright');

const freePort = () => new Promise((ok) => {
  const s = net.createServer().listen(0, '127.0.0.1', () => {
    const { port } = s.address();
    s.close(() => ok(port));
  });
});

async function run(test, { args = [], viewport = { width: 1280, height: 850 }, signIn = true, allow = [] } = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hemodock-ui-')),
    key = path.join(dir, 'key'),
    token = crypto.randomBytes(32).toString('hex'),
    port = await freePort(),
    host = '127.0.0.1:' + port,
    problems = [];
  fs.writeFileSync(key, token, { mode: 0o600 });
  const server = spawn(path.resolve(process.argv[2]), ['--state', path.join(dir, 'state'), 'serve', '--port', String(port), '--token-file', key, ...args], { stdio: ['ignore', 'inherit', 'inherit'] });
  let browser, code = 0;
  try {
    for (let i = 0; ; i++) {
      try {
        if ((await fetch(`http://${host}/health`)).ok) break;
      } catch (e) {
        if (i > 100) throw new Error('server did not start');
      }
      await new Promise((r) => setTimeout(r, 50));
    }
    browser = await chromium.launch({ executablePath: process.env.HEMODOCK_TEST_BROWSER });
    const context = await browser.newContext({ viewport }),
      page = await context.newPage();
    page.setDefaultTimeout(8000);
    page.on('pageerror', (e) => problems.push(e.message));
    page.on('console', (m) => {
      if (m.type() === 'error' && !/status of (401|4\d\d)/.test(m.text())) problems.push(m.text());
    });
    await page.goto(`http://${host}/`);
    if (signIn) {
      await page.fill('#token', token);
      await page.press('#token', 'Enter');
      await page.waitForFunction(() => window.HD && Object.keys(HD.data).length > 0);
    }
    const shot = async (name) => {
      if (process.env.HEMODOCK_SHOTS) await page.screenshot({ path: path.join(process.env.HEMODOCK_SHOTS, name + '.png') });
    };
    // Wide content must scroll inside its own box, never push the page sideways.
    const fits = async () => {
      const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      if (over > 0) throw new Error(`page is ${over}px too wide at ${page.viewportSize().width}px`);
    };
    await test({ page, context, host, token, dir, shot, fits, server });
    const left = problems.filter((p) => !allow.some((a) => a.test(p)));
    if (left.length) throw new Error('page errors: ' + left.join(' | '));
    console.log('PASS ' + path.basename(process.argv[1]));
  } catch (e) {
    console.error('FAIL ' + path.basename(process.argv[1]) + ': ' + e.message);
    code = 1;
  } finally {
    await browser?.close();
    server.kill('SIGTERM');
    await new Promise((r) => (server.exitCode !== null ? r() : server.once('exit', r)));
    fs.rmSync(dir, { recursive: true, force: true });
  }
  process.exit(code);
}
module.exports = { run };

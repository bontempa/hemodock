const ui = require('./ui.cjs');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const assert = require('node:assert/strict');

ui.run(async ({page,dir,shot,fits,host}) => {
  const fixture = spawn('python3',['-B',__dirname+'/servers.py','fixture',dir],{stdio:['pipe','pipe','inherit']});
  const button = name => page.getByRole('button',{name,exact:true});
  const submit = name => page.locator('dialog[open]').getByRole('button',{name,exact:true}).click();
  const field = name => page.locator(`dialog[open] [name=${name}]`);
  const wait = async (test) => page.waitForFunction(test,null,{timeout:25000});
  const screens = async label => {
    for (const width of [390,1440]) {
      await page.setViewportSize({width,height:900});
      await fits();
      if (label==='list') {
        const first = await page.locator('#custom tbody td').first().boundingBox();
        assert(first.width>100,'server column is too narrow');
      }
      await shot(`servers-${label}-${width}`);
    }
  };
  try {
    const [bytes] = await once(fixture.stdout,'data');
    const r = JSON.parse(bytes.toString());
    const denied = await fetch(`http://${host}/api/servers`);
    assert.equal(denied.status,401);
    await page.click('#more');
    await page.click('a[href="#servers"]');
    await button('Add server').click();
    assert(await page.isHidden('#serverChoice'));
    for (const k of ['name','host','user','key','port']) await field(k).fill(String(r[k]));
    await field('host').fill('-oProxyCommand=<img src=x onerror=alert(1)>');
    await submit('Check host key');
    await page.locator('dialog [role=alert]').filter({hasText:'SSH user'}).waitFor();
    assert.equal(await page.locator('dialog img').count(),0);
    await field('host').fill(r.host);
    await submit('Check host key');
    await page.getByText(r.fingerprint,{exact:true}).waitFor();
    await screens('verify');
    await submit('Trust and save');
    await wait(() => document.querySelector('#custom').textContent.includes('of') && document.querySelector('#custom tbody')?.rows[1]?.textContent.includes('Connected'));
    await screens('list');
    await button('Test connection').click();
    await page.getByText(/lab answered/).waitFor();
    await page.selectOption('#serverChoice','lab');
    await wait(() => HD.data.server==='lab' && ['containers','stacks','images','volumes','networks'].every(k => Array.isArray(HD.data[k])));
    await page.click('a[href="#containers"]');
    await fits();
    await page.selectOption('#serverChoice','');
    await wait(() => HD.data.server==='');
    await page.evaluate(() => HD.go('servers'));
    await button('Edit').click();
    await field('enabled').uncheck();
    await submit('Check host key');
    await submit('Trust and save');
    await page.getByText('Off',{exact:true}).waitFor();
    fixture.stdin.end();
    await once(fixture,'exit');
    await button('Test connection').click();
    await page.getByRole('alert').filter({hasText:'SSH could not connect'}).waitFor();
    await button('Remove').click();
    await submit('Remove');
    await page.waitForSelector('#serverChoice',{state:'hidden'});
    assert.equal(await page.locator('#custom tbody tr').count(),1);
  } finally {
    if (fixture.exitCode===null) fixture.stdin.end();
    if (fixture.exitCode===null) await once(fixture,'exit');
  }
},{args:['--allow-actions','--allow-manage'],allow:[/status of 503/]});

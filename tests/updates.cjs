const assert = require('node:assert/strict');
const path = require('node:path');
const {spawn} = require('node:child_process');
const ui = require('./ui.cjs');

ui.run(async ({page, dir, fits, shot}) => {
  const click = name => page.getByRole('button',{name,exact:true}).first().click();
  const jobDone = label => page.locator('#job.done #result').getByText(label+' · done',{exact:true}).waitFor();
  const child=spawn('python3',['-B',path.join(__dirname,'updates.py'),path.resolve(process.argv[2])],{
    env:{...process.env,HEMODOCK_UPDATES_UI_STATE:path.join(dir,'state'),HEMODOCK_UPDATES_UI_PIPE:'1'},stdio:['pipe','pipe','inherit'],timeout:180000
  });
  const done=new Promise(resolve=>child.once('close',resolve));
  const lines=require('node:readline').createInterface({input:child.stdout})[Symbol.asyncIterator]();
  async function until(mark) {
    for (;;) {
      const item=await lines.next();
      if (item.done) throw Error('Fixture ended before '+mark);
      console.log(item.value);
      if (item.value===mark) return;
    }
  }
  try {
    await until('READY');
    await page.evaluate(()=>{HD.refresh();HD.go('containers')});
    const badge=page.getByRole('button',{name:'Update available for hemodock-e2e-updates-app',exact:true});
    await badge.waitFor({timeout:15000});
    await badge.click();
    await page.locator('.updates').waitFor();
    await page.evaluate(()=>HD.go('containers'));
    await page.click('#more');
    await page.click('#moreList a[href="#updates"]');
    await page.getByText('Update available',{exact:true}).waitFor();
    await page.getByText('Built here',{exact:true}).waitFor();
    await page.getByText('Pinned',{exact:true}).waitFor();
    await page.getByText('<img src=x onerror=alert(1)>',{exact:true}).waitFor();
    assert.equal(await page.locator('.updates img').count(),0);
    for (const width of [1440,390]) {
      await page.setViewportSize({width,height:880});
      await fits(); await shot('updates-'+width);
      await click('Update all');
      const modal=page.locator('dialog[open]');
      assert.match(await modal.innerText(),/hemodock-e2e-updates-app/);
      assert.match(await modal.innerText(),/hemodock-e2e-updates-side/);
      assert.doesNotMatch(await modal.innerText(),/updates-local|updates-pin/);
      await fits(); await page.keyboard.press('Escape');
    }
    await click('Schedule');
    await page.fill('[name=timeout]','0');
    await click('Save');
    await page.locator('dialog[open] [role=alert]').filter({hasText:'limits'}).waitFor();
    await page.fill('[name=timeout]','60');
    await click('Save');
    await page.getByText(/60 s health check/).waitFor();
    // The book can show the saved schedule before the job tray sees completion.
    // The browser correctly rejects a second submission while that job is busy.
    await jobDone('Schedule update “settings”');
    const app = page.locator('.u-row').filter({has:page.getByText('hemodock-e2e-updates-app',{exact:true})});
    await app.getByRole('button',{name:'Policy: Off',exact:true}).click();
    const policy = page.getByRole('dialog',{name:'Updates for hemodock-e2e-updates',exact:true});
    await policy.locator('[name=mode]').selectOption('notify');
    await policy.getByRole('button',{name:'Save',exact:true}).click();
    await page.locator('.u-row').first().getByText('Policy: Notify').waitFor();
    await jobDone('Policy update “hemodock-e2e-updates”');
    child.stdin.write('interrupt\n');
    await until('INTERRUPTED');
    await click('Resolve interrupted update');
    await page.locator('dialog[open] button.danger').click();
    await page.waitForFunction(()=>document.querySelector('#transcript').textContent.includes('No containers restarted'));
    await page.locator('.u-history').filter({hasText:/Needs attention|Updated/}).waitFor();
    await page.getByRole('button',{name:'Resolve interrupted update'}).waitFor({state:'detached'});
    await fits();
  } finally {
    child.stdin.end();
    assert.equal(await done,0,'fixture failed');
  }
},{args:['--allow-actions','--allow-manage']});

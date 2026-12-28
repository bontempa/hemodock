const ui=require('./ui.cjs');
const assert=require('node:assert/strict');
ui.run(async ({page,shot,fits,dir})=>{
  const click=name=>page.getByRole('button',{name,exact:true}).first().click(),
    field=name=>page.locator(`dialog [name="${name}"]`),
    visible=text=>page.getByText(text,{exact:true}).first().waitFor({state:'visible'}),
    size=width=>page.setViewportSize({width,height:900});
  await page.evaluate(()=>HD.go('#schedules'));
  await size(390);
  const forbidden=await page.evaluate(async()=>{
    try {await HD.api('/api/schedules?server=remote',{});} catch(e) {return e.message;}
  });
  assert.match(forbidden,/machine/);
  await click('Add schedule');
  await field('name').fill('<img src=x>');
  await field('when').selectOption('week');
  await field('day').selectOption('Tuesday');
  await field('time').fill('04:30');
  await page.getByText(/Every Tuesday at 04:30/).waitFor();
  await page.getByLabel('Seconds',{exact:true}).fill('1');
  await click('Add step');
  await page.locator('dialog .timed-editor select').last().selectOption('restart');
  await page.getByLabel('Name of target').last().fill('hemodock-e2e-automation-absent-'+Date.now());
  await fits(); await shot('steps-editor');
  await click('Save'); await page.getByText(/Use a short name/).waitFor();
  await field('name').fill('Morning'); await click('Save'); await visible('Morning');
  await click('Run now'); await page.locator('dialog[open]').getByText('Run now',{exact:true}).click();
  await page.getByText(/Last run: failed at step 2/).waitFor();
  await click('Edit'); await page.getByRole('button',{name:'Remove step'}).last().click();
  await click('Save'); await page.locator('dialog[open]').waitFor({state:'hidden'});
  await click('Run now'); await page.locator('dialog[open]').getByText('Run now',{exact:true}).click();
  await page.getByText(/Last run: ok/).waitFor();
  const fs=require('node:fs'), path=require('node:path').join(dir,'state/conf/schedule.json');
  const before=fs.readFileSync(path);
  fs.writeFileSync(path,'{');
  await page.locator('#custom [role=alert]').filter({hasText:'Schedules need attention'}).waitFor();
  await fits(); await shot('warning-390');
  fs.writeFileSync(path,before);
  await visible('Morning');
  for(const width of [390,1440]) {
    await size(width); await fits(); await shot('schedules-'+width);
  }
},{args:['--allow-actions','--allow-manage'],allow:[/status of 503/]});

const ui=require('./ui.cjs');
const assert=require('node:assert/strict');
ui.run(async ({page,shot,fits})=>{
  const click=name=>page.getByRole('button',{name,exact:true}).first().click(),
    field=name=>page.locator(`dialog [name="${name}"]`),
    visible=text=>page.getByText(text,{exact:true}).first().waitFor({state:'visible'}),
    size=width=>page.setViewportSize({width,height:900});
  await page.evaluate(()=>HD.go('#alerts'));
  await size(390);
  const forbidden=await page.evaluate(async()=>{
    try {await HD.api('/api/alerts?server=remote',{});} catch(e) {return e.message;}
  });
  assert.match(forbidden,/machine/);
  const http=require('node:http');
  const receiver=http.createServer((req,res)=>{req.resume();res.writeHead(req.url==='/test'?204:500);res.end();});
  await new Promise(resolve=>receiver.listen(0,'127.0.0.1',resolve));
  try {
    await click('Add rule');
    await field('name').fill('<img onerror=alert(1)>');
    await click('Save'); await visible('Check the name, settings and scope.');
    await field('name').fill('Outages');
    await field('kind').selectOption('docker');
    await click('Save'); await visible('Outages');
    await click('Add channel');
    await field('name').fill('Phone');
    await field('url').fill(`http://127.0.0.1:${receiver.address().port}/test`);
    await field('token').fill('secret-test-token');
    await fits(); await shot('channel-editor');
    await click('Save'); await visible('Phone');
    await click('Send a test'); await visible('Test sent');
    assert(!(await page.content()).includes('secret-test-token'));
    await click('Mute'); await click('Save'); await visible('Unmute');
    await click('Unmute'); await visible('Mute');
    await click('Replace');
    await field('url').fill(`http://127.0.0.1:${receiver.address().port}/failure`);
    await click('Save'); await page.locator('dialog[open]').waitFor({state:'hidden'});
    await click('Send a test'); await visible('Delivery failed');
    await click('Add channel');
    await field('kind').selectOption('email');
    await field('server').fill('smtp://127.0.0.1');
    await field('port').fill('587');
    await field('name').fill('Mail');
    await field('sender').fill('from@example.test');
    await field('recipient').fill('to@example.test');
    await field('user').fill('tester');
    await field('password').fill('example-password');
    await fits(); await shot('email-390'); await click('Cancel');
    await page.evaluate(async()=>{
      const wait=async(job)=>{
        for(let i=0;i<100;i++) {
          const result=(await HD.api('/api/jobs')).find(v=>v.id===job.id);
          if(result?.state!=='running') return;
          await new Promise(r=>setTimeout(r,100));
        }
        throw Error('Job not finished');
      };
      await wait(await HD.api('/api/alerts/rule',{kind:'failed',name:'Failures'}));
      await wait(await HD.api('/api/schedules/add',{name:'Fail',cron:'@yearly',steps:[{action:'restart',target:'hemodock-e2e-automation-absent-'+Date.now()}]}));
      await wait(await HD.api('/api/schedules/run/Fail',{}));
    });
    await page.getByText(/waiting to deliver/).first().waitFor({timeout:25000});
  } finally { receiver.close(); }
  for(const width of [390,1440]) {
    await size(width); await fits(); await shot('alerts-'+width);
  }
},{args:['--allow-actions','--allow-manage']});

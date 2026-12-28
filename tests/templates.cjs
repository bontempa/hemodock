const ui=require('./ui.cjs'),assert=require('node:assert/strict');
ui.run(async({page,shot,fits})=>{
  const click=name=>page.getByRole('button',{name,exact:true}).click();
  await click('More');await page.getByText('Apps',{exact:true}).click();
  const list=page.locator('.app-choice');await list.first().waitFor();assert.equal(await list.count(),30);
  for(const width of [1440,390]){await page.setViewportSize({width,height:880});await fits();await shot('apps'+width);}
  const search=page.getByLabel('Search apps');await search.fill('postgres');await click('Choose');
  await page.locator('[name=port]').fill('70000');await click('Preview');await page.locator('dialog[open] [role=alert]').filter({hasText:'65535'}).waitFor();
  await page.locator('[name=port]').fill('8888');await click('Preview');const file=await page.locator('dialog[open] textarea').inputValue();assert(file.includes('127.0.0.1:8888:5432')&&!file.includes('{{'));
  await fits();
  // Prove the handoff and error path without ever allowing a deployment to reach the server.
  let sent;
  await page.route('**/api/files/*/create-deploy',async route=>{sent={path:new URL(route.request().url()).pathname,...route.request().postDataJSON()};await route.abort();});
  await click('Create and deploy');await page.locator('dialog[open] [role=alert]').filter({hasText:'Cannot reach'}).waitFor();
  assert(sent?.path==='/api/files/postgresql/create-deploy'&&sent.text===file);
  await click('Cancel');await search.fill('AdGuard');await click('Choose');
  assert(!(await page.locator('[name=lan]').isChecked()));await page.locator('[name=lan]').check();
  for(const invalid of ['0.0.0.0','8.8.8.8',"10.0.0.1':1234:80",'192.168.0.999']){
    await page.locator('[name=address]').fill(invalid);await click('Preview');
    await page.locator('dialog[open] [role=alert]').filter({hasText:'private IPv4'}).waitFor();
  }
  await page.locator('[name=address]').fill('192.168.10.5');await fits();await shot('lan390');await click('Preview');
  const local=await page.locator('dialog[open] textarea').inputValue();assert.equal(local.match(/192\.168\.10\.5:/g).length,3);await click('Cancel');
  await search.fill('paperless');await click('Choose');await page.locator('[name=data]').fill('../bad');await click('Preview');
  await page.locator('dialog[open] [role=alert]').filter({hasText:'folder'}).waitFor();
  await page.locator('[name=data]').fill('./papers');await click('Preview');
  const paper=await page.locator('dialog[open] textarea').inputValue();assert(!paper.includes('{{')&&paper.includes('service_healthy'));
  assert.equal(new Set(paper.match(/[a-f0-9]{48}/g)).size,3);await click('Cancel');
  await search.fill('');await page.getByLabel('Category',{exact:true}).selectOption({label:'Data'});assert.equal(await list.count(),3);
  await click('Import');const doc=page.locator('dialog[open] textarea');await doc.fill('not json');await click('Review');await page.locator('dialog[open] [role=alert]').filter({hasText:'JSON'}).waitFor();
  await doc.fill(JSON.stringify({version:'3',templates:[{type:1,title:'<img onerror=alert(1)>',image:'nginx:1',ports:['80/tcp']},{type:3,title:'Remote',repository:{url:'https://example.invalid'}}]}));
  await click('Review');await page.getByText('1 ready · 1 skipped').waitFor();await click('Save apps');await page.locator('.app-choice h3').filter({hasText:'<img'}).waitFor({timeout:15000});assert.equal(await page.locator('.app-choice img').count(),0);
  await click('Import');await doc.fill(JSON.stringify({version:'2',templates:[{type:3,title:'Example',stackfile:'services: {}'}]}));await click('Review');await page.getByText('1 ready · 0 skipped').waitFor();await click('Cancel');
},{allow:[/net::ERR_FAILED/],args:['--allow-actions','--allow-manage',...(process.env.HEMODOCK_TEST_SOCKET?['--socket',process.env.HEMODOCK_TEST_SOCKET]:[])]});

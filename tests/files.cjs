const ui = require('./ui.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const name='hemodock-e2e-files-ui-'+process.pid;
ui.run(async ({page:p,shot,fits,dir})=>{
  p.setDefaultTimeout(20000);
  const button = text=>p.getByRole('button',{name:text,exact:true}).click();
  const edit=p.locator('.file-editor textarea');
  const status=p.locator('#custom [role=status]');
  const wait=text=>status.filter({hasText:text}).waitFor();
  const go=hash=>p.evaluate(h=>HD.go(h),hash);
  await go('files'); await button('New stack');
  await p.getByLabel('Stack name').fill('../bad'); await button('Check');await wait('lowercase');
  await p.getByLabel('Stack name').fill(name);
  await button('Convert docker run');
  await p.getByLabel('Command',{exact:true}).fill('docker run -d --name demo -p 80:80 -e "FOO=two words" --privileged --skip-me nginx:alpine sleep 60');
  await button('Convert'); await wait('--skip-me');
  const converted=await edit.inputValue();
  for(const part of ['FOO=two words','privileged: true','80:80','sleep'])assert(converted.includes(part));
  await edit.fill('services: [');await button('Check');await wait(/yaml|Compose rejected|line /i);
  const source='services:\n  web:\n    image: alpine:latest\n    command: [sleep, "60"]\n# <img src=x onerror=alert(1)>\n'+Array.from({length:20},(_,i)=>'# unchanged '+i+'\n').join('');
  await edit.fill(source);await edit.press('End');await edit.press('Tab');assert((await edit.inputValue()).includes('  '));
  await edit.fill(source);await button('Check');await wait('passed');
  await button('Create stack');await button('.env');await wait('two spaces');
  await edit.fill('EXAMPLE=first\n');await edit.press('Control+s');
  const env=dir+'/state/stacks/'+name+'/.env';
  await wait('two spaces');assert.equal(fs.readFileSync(env,'utf8'),'EXAMPLE=first\n');
  await button('compose.yaml');await p.waitForFunction(()=>document.querySelector('.file-editor textarea')?.value.startsWith('services:'));
  assert.equal(await p.locator('#custom img').count(),0);
  await p.locator('#dismiss').click();
  for(const width of [1440,390]) {await p.setViewportSize({width,height:900}); await fits(); await shot('files-'+width);}
  await edit.fill('# top\n'+source+'# bottom\n');await button('Save');await wait('two spaces');
  await button('Versions');await p.locator('.file-diff .removed').first().waitFor();
  assert.deepEqual(await p.locator('.file-diff .removed').allTextContents(),['-# top\n','-# bottom\n']);
  const diff=await p.locator('.file-diff').textContent();
  assert.equal(diff.split('@@ -').length,3);assert(!diff.includes('unchanged 10'));assert(diff.includes(' unchanged 19'));
  await button('Restore version');
  await wait('two spaces');assert.equal(await edit.inputValue(),source);
  await edit.fill(source+'# unsaved');await wait('Unsaved');const warning=p.waitForEvent('dialog');await go('stacks');await (await warning).dismiss();
  await p.waitForFunction(n=>location.hash==='#files/'+n,name);assert((await edit.inputValue()).endsWith('unsaved'));
  fs.appendFileSync(dir+'/state/stacks/'+name+'/compose.yaml','# elsewhere');
  await button('Save');await wait('changed');
  assert.equal(await p.evaluate(async n=>(await fetch('/api/files/'+n+'/show?id=../key')).status,name),400);
  assert.equal(await p.evaluate(async n=>(await fetch('/api/files/'+n+'/show',{credentials:'omit'})).status,name),401);
  await edit.fill(source);
  await button('All stacks');await p.locator('#custom').getByText(name,{exact:true}).click();await wait('two spaces');
  const missing=`services:\n  web:\n    image: ${name}-missing:absent\n    pull_policy: never\n    network_mode: none\n    container_name: ${name}\n`;
  await edit.fill(missing);await button('Save and deploy');await button('Deploy');
  const failed=p.locator('#custom [role=alert]').filter({hasText:'Saved, but the deployment failed'});
  await failed.waitFor();await wait('two spaces');assert.match(await failed.textContent(),/service web.*image/);
  assert.equal(await edit.inputValue(),missing);await fits();await shot('files-deploy-failed');
  await button('Delete folder');await p.locator('dialog[open] button.danger').click();await p.waitForURL('**/#files');

  // Real Apps → Files handoff. Select only our random card and check the entire preview
  // before clicking Deploy, so no built-in app or image pull can run here.
  const app='hemodock-e2e-files-app-'+require('node:crypto').randomBytes(6).toString('hex');
  const folder=dir+'/state/stacks/'+app;
  const compose=`services:\n  demo:\n    image: alpine:latest\n    pull_policy: never\n    network_mode: none\n    container_name: ${app}\n    stop_grace_period: 1s\n    command: [sleep, "180"]\n`;
  const docker=(...args)=>require('node:child_process').spawnSync('docker',args,{encoding:'utf8',timeout:15000});
  const inspect=()=>docker('container','inspect','-f','{{index .Config.Labels "com.docker.compose.project"}} {{.State.Running}}',app);
  assert.equal(docker('image','inspect','alpine:latest').status,0);
  assert.match(inspect().stderr,/no such/i);
  const modal=p.locator('dialog[open]');
  const accept=label=>modal.getByRole('button',{name:label,exact:true}).click();
  const deploy=async expected=>{
    const card=p.locator('.app-choice').filter({hasText:app});
    assert.equal(await card.locator('h3').textContent(),app);
    await card.getByRole('button',{name:'Choose'}).click();
    assert.equal(await modal.getByLabel('Stack name').inputValue(),app);
    await accept('Preview');
    assert.equal(await modal.locator('textarea').inputValue(),compose);
    const response=p.waitForResponse(r=>new URL(r.url()).pathname===`/api/files/${app}/create-deploy`);
    await accept('Create and deploy');
    const result=await response;assert.equal(result.status(),expected);
    return result.json();
  };
  try {
    await go('apps');await button('Save an app');
    await modal.getByLabel('App name').fill(app);await modal.locator('textarea').fill(compose);
    await accept('Save');await modal.waitFor({state:'hidden'});
    await p.getByLabel('Search apps').fill(app);
    const task=await deploy(202);assert.equal(task.target,app);
    for(let i=0;;i++) {
      const state=await p.evaluate(async id=>(await HD.api('/api/jobs')).find(j=>j.id===id)?.state,task.id);
      if(state==='ok')break;
      assert.equal(state,'running');assert(i<180,'Apps deployment timed out');await p.waitForTimeout(250);
    }
    assert.equal(inspect().stdout.trim(),app+' true');
    assert.equal(fs.readFileSync(folder+'/compose.yaml','utf8'),compose);
    await deploy(409);await modal.getByRole('alert').filter({hasText:'already exists'}).waitFor();
    await fits();await shot('files-app-conflict');await accept('Cancel');
    await go('files/'+app);await button('Take down');await accept('Take down');
    await button('Delete folder');await accept('Delete folder');await p.waitForURL('**/#files');
    assert.match(inspect().stderr,/no such/i);assert.equal(fs.existsSync(folder),false);
  } finally {
    if (inspect().stdout.startsWith(app+' ')) docker('rm','-f',app);
  }
},{args:['--allow-actions','--allow-manage']});

const {run}=require('./ui.cjs');
const {randomBytes}=require('node:crypto');
const fs=require('node:fs');
const {spawn,spawnSync}=require('node:child_process');
const assert=require('node:assert/strict');
const name='hemodock-e2e-resources-page-'+randomBytes(6).toString('hex');
run(async({page,shot,fits,host,dir})=>{
  const button=title=>page.getByRole('button',{name:title,exact:true});
  const go=hash=>page.evaluate(h=>HD.go(h),hash);
  const docker=(...args)=>spawnSync('docker',args,{encoding:'utf8'});
  const wait=async(target,action,state='ok')=>{
    for(let i=0;i<240;i++){
      const jobs=await page.evaluate(()=>HD.api('/api/jobs'));
      const j=jobs.find(x=>x.target===target&&x.action===action);
      if(j&&j.state!=='running'){
        assert.equal(j.state,state,j.output);await page.evaluate(()=>HD.refresh());return;
      }
      await new Promise(ok=>setTimeout(ok,150));
    }
    throw Error('Job timed out: '+action);
  };
  assert.notEqual(docker('container','inspect',name).status,0);
  assert.notEqual(docker('volume','inspect',name).status,0);
  try{
    assert.equal((await fetch('http://'+host+'/api/inventory/system/df')).status,401);
    await page.click('#more');await page.click('#moreList a[href="#create"]');
    for(const width of [390,1440]){
      await page.setViewportSize({width,height:900});await button('Container').waitFor();await fits();await shot('create-'+width);
      await button('Container').click();await fits();await shot('form-'+width);await button('Cancel').click();
    }
    await button('Volume').click();
    await page.fill('dialog[open] input[name=name]','<img src=x onerror=alert(1)>');
    await button('Create volume').click();await page.locator('dialog[open] [role=alert]').filter({hasText:'Check'}).waitFor();
    assert.equal(await page.locator('dialog[open] img').count(),0);
    await page.fill('dialog[open] textarea[name=labels]','com.docker.compose.project='+name+'-down');
    await page.fill('dialog[open] input[name=name]',name);await button('Create volume').click();await wait(name,'create');
    await go('volumes');await button('Manage volume '+name).click();
    await button('Remove').click();await page.getByText(/permanently lost/).waitFor();await button('Cancel').click();
    assert.equal(docker('volume','inspect',name).status,0,'volume unexpectedly removed');
    await go('create');await button('Container').click();
    await page.fill('dialog[open] input[name=name]',name+'-missing');await page.fill('dialog[open] input[name=Image]',name+':missing');
    await button('Create and start').click();await wait(name+'-missing','create','failed');
    await button('Container').click();await page.fill('dialog[open] input[name=name]',name);
    await page.fill('dialog[open] input[name=Image]','alpine:latest');await page.fill('dialog[open] input[name=NetworkMode]','none');
    await page.fill('dialog[open] textarea[name=Env]','EXAMPLE=visible-only-to-managers');
    await page.fill('dialog[open] textarea[name=Cmd]','sleep\n240');await button('Create and start').click();
    await page.waitForFunction(n=>HD.data.containers.some(x=>x.name===n),name,{timeout:20000});
    await go('containers/'+name);await button('Configure').click();await button('Edit and recreate').click();
    assert.ok((await page.inputValue('dialog.kit[open] textarea[name=Env]')).includes('EXAMPLE=visible-only-to-managers'));
    assert.equal(await page.inputValue('dialog.kit[open] textarea[name=Cmd]'),'sleep\n240');await button('Cancel').click();
    await page.click('#close');
    const original=JSON.parse(docker('container','inspect',name).stdout)[0];
    const worker=spawn(process.argv[2],['--state',dir+'/state','container','recreate',name]);
    worker.stdin.end('{"WorkingDir":"/"}');
    const record=dir+'/state/replacements/'+name+'.json';
    try{
      for(let i=0;i<500;i++){
        if(fs.existsSync(record)&&JSON.parse(fs.readFileSync(record)).step==='verify')break;
        await new Promise(ok=>setTimeout(ok,80));
      }
      assert.equal(JSON.parse(fs.readFileSync(record)).step,'verify');
    }finally{worker.kill('SIGKILL');if(worker.exitCode===null&&!worker.signalCode)await new Promise(ok=>worker.once('exit',ok))}
    await go('create');await button('Recover '+name).click();await button('Recover').click();await wait(name,'recover');
    assert.equal(JSON.parse(docker('container','inspect',name).stdout)[0].Id,original.Id);
    assert.equal(docker('stop','-t','1',name).status,0,'could not stop fixture');
    await go('containers/'+name);await button('Configure').click();await button('Edit and recreate').click();
    assert.equal(await page.getByLabel('Start after saving').isChecked(),false);await button('Cancel').click();
    await page.click('#close');await go('cleanup');
    const group=page.locator('#custom section').filter({hasText:'Belongs to a stack that is down'});
    const tick=group.locator('label.hd-item').filter({hasText:'Stack: '+name+'-down'}).locator('input');
    await tick.waitFor({timeout:60000});assert.equal(await tick.isChecked(),false);
    for(const width of [390,1440]){
      await page.setViewportSize({width,height:900});await fits();await shot('cleanup-'+width);
    }
    await tick.check();await button('Remove selected').click();
    assert.ok((await page.locator('dialog.kit[open]').innerText()).includes('volume: '+name));
    const confirm=page.locator('dialog.kit[open] input[name=confirm]'), remove=page.locator('dialog.kit[open] button.danger');
    await confirm.fill('DELETE');await remove.click();await page.locator('dialog.kit[open] [role=alert]').filter({hasText:'Type delete'}).waitFor();
    assert.equal(docker('volume','inspect',name).status,0,'volume unexpectedly removed');
    await confirm.fill('delete');await remove.click();
    await page.locator('#custom [role=status]').filter({hasText:'Clean up complete'}).waitFor({timeout:30000});
    await group.waitFor({timeout:65000});assert.equal(await tick.count(),0,'removed item reappeared after refresh');
    assert.notEqual(docker('volume','inspect',name).status,0);
    assert.equal(docker('container','inspect',name).status,0,'unchecked container missing');
  }finally{
    for(const x of docker('ps','-a','--filter','name='+name,'--format','{{.Names}}').stdout.trim().split('\n'))if(x.startsWith(name+'-'))docker('rm','-f',x);
    docker('rm','-f',name);docker('rm','-f',name+'-missing');docker('volume','rm',name);
  }
},{args:['--allow-actions','--allow-manage']});

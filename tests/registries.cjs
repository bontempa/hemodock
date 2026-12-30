// The local registry address deliberately has no listener. Never submit a push.
const ui=require('./ui.cjs'), crypto=require('node:crypto'), net=require('node:net');
const {execFileSync}=require('node:child_process'),path=require('node:path');
// Never seed tests from the operator's Docker configuration.
process.env.DOCKER_CONFIG=path.join(require('node:os').tmpdir(),'hemodock-e2e-registries-'+crypto.randomBytes(10).toString('hex'));
ui.run(async({page,shot,fits,dir})=>{
  page.setDefaultTimeout(20000);
  const address=await new Promise(resolve=>{
    const sock=net.createServer().listen(0,'127.0.0.1',()=>{
      const name='127.0.0.1:'+sock.address().port;sock.close(()=>resolve(name));
    });
  });
  const key=crypto.randomBytes(24).toString('hex'),button=name=>page.getByRole('button',{name,exact:true}),
        press=async b=>{await b.press('Enter')};
  await press(page.locator('#more'));await press(page.locator('#moreList a[href="#registries"]'));
  await press(button('Add registry'));
  await page.fill('dialog [name=address]',address);await page.fill('dialog [name=user]','fixture');
  await page.fill('dialog [name=password]',key);await page.check('dialog [name=anyway]');
  await press(button('Test and save'));await page.locator('.registry-card').waitFor();
  if((await page.content()).includes(key))throw Error('secret in page');
  for(const width of [390,1280]){
    await page.setViewportSize({width,height:844});await fits();await shot('registries-'+width);
    await press(button('Replace password'));await fits();
    if(await page.inputValue('dialog [name=password]'))throw Error('prefilled password');
    await shot('registry-form-'+width);await page.keyboard.press('Escape');
  }
  await press(button('Test'));await page.waitForFunction(async()=>{
    const jobs=await HD.api('/api/jobs');return jobs.some(j=>j.action==='test'&&j.state==='failed');
  });
  await press(page.locator('.registry-card').getByRole('button',{name:'Remove'}));
  await press(page.locator('dialog').getByRole('button',{name:'Remove'}));
  await page.locator('.registry-card').waitFor({state:'detached'});
  const name='hemodock-e2e-registries-'+crypto.randomBytes(10).toString('hex')+':demo',
        docker=(...args)=>execFileSync('docker',args,{stdio:['ignore','pipe','pipe']}).toString().trim(),
        archive=path.join(dir,'image.tar'),manage=()=>press(button('Manage image '+name));
  if(docker('images','-q',name))throw Error('image tag collision');
  const layer=execFileSync('tar',['-cf','-','--files-from','/dev/null']);
  const pins=[];
  const id=execFileSync('docker',['import','-',name],{input:layer}).toString().trim();
  try{
    await page.evaluate(()=>location.hash='images');await manage();await press(button('Push'));
    await press(button('Continue'));await page.getByText('Send '+name,{exact:false}).waitFor();await fits();
    await press(page.getByRole('dialog',{name:'Push image?'}).getByRole('button',{name:'Cancel'}));
    await page.locator('dialog.kit').waitFor({state:'detached'});await manage();await press(button('Download image'));
    const download=page.waitForEvent('download');await press(button('Download'));await (await download).saveAs(archive);
    // Keep every displaced image named until cleanup, including on failure.
    const change=label=>{
      const pin=name+'-'+label;
      docker('tag',name,pin);pins.push(pin);
      return execFileSync('docker',['import','--change','LABEL revision='+label,'-',name],{input:layer}).toString().trim();
    };
    const old=change('before');
    await page.evaluate(()=>location.hash='create');await button('Upload image').waitFor();await fits();
    const upload=async()=>{
      const pick=page.waitForEvent('filechooser');await press(button('Upload image'));await (await pick).setFiles(archive);
    };
    const receipts=async(checks,imports=0)=>{
      await page.waitForFunction(async n=>{
        const jobs=await HD.api('/api/jobs');
        return jobs.filter(j=>j.target==='archive'&&j.state!=='running').length>=n;
      },checks+imports);
      const [jobs,history]=await page.evaluate(()=>Promise.all([HD.api('/api/jobs'),HD.api('/api/history')]));
      for(const list of [jobs,history]){
        const rows=list.filter(r=>r.target==='archive');
        if(rows.length!==checks+imports || rows.some(r=>list===jobs?r.state!=='ok':!r.ok) ||
           rows.filter(r=>r.kind==='image-archive'&&r.action==='check').length!==checks ||
           rows.filter(r=>r.kind==='image-import'&&r.action==='upload').length!==imports)throw Error('wrong check/import receipts');
      }
      if((await page.locator('body').innerText()).includes('Transfer failed'))throw Error('false transfer failure');
    };
    await upload();
    const review=page.getByRole('dialog',{name:'Review image import'});
    await review.getByText('Current: '+old).waitFor();await review.getByText('Incoming: '+id).waitFor();
    await receipts(1);await fits();await shot('image-review-1280');
    await page.setViewportSize({width:390,height:844});await fits();await shot('image-review-390');
    await press(review.getByRole('button',{name:'Cancel'}));await review.waitFor({state:'detached'});
    await receipts(1);
    if(docker('image','inspect','-f','{{.Id}}',name)!==old)throw Error('cancel moved tag');
    await upload();await review.getByText('Current: '+old).waitFor();await receipts(2);
    const intervening=change('changed');await press(button('Replace tags'));
    await review.getByText('Current: '+intervening).waitFor();await receipts(3);await fits();
    if(docker('image','inspect','-f','{{.Id}}',name)!==intervening)throw Error('stale review moved tag');
    docker('tag',name,name+'-last');pins.push(name+'-last');
    await press(button('Replace tags'));await page.getByRole('heading',{name:'Image uploaded'}).waitFor();
    await receipts(3,1);
    if(docker('image','inspect','-f','{{.Id}}',name)!==id)throw Error('wrong restored image');
  }finally{for(const tag of [name,...pins])if(docker('images','-q',tag))docker('image','rm',tag)}
},{args:['--allow-actions','--allow-manage']});

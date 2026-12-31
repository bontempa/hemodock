// Chromium drives both real listeners. Only the fictional LAN IP needs translation.
const ui=require('./ui.cjs'), assert=require('node:assert/strict');
const http=require('node:http'), path=require('node:path'), {once}=require('node:events');
const {spawn,execFileSync}=require('node:child_process');
ui.run(async({page,context,shot,fits})=>{
  const binary=path.resolve(process.argv[2]);
  const fixture=spawn('python3',['-B',path.join(__dirname,'passkey.py'),binary],{
    env:{...process.env,PASSKEY_UI:'1'},stdio:['pipe','pipe','inherit']});
  try{
    const lines=require('node:readline').createInterface({input:fixture.stdout});
    const output=lines[Symbol.asyncIterator]();
    const {lan,port,origin,state,clock}=JSON.parse((await output.next()).value);
    await page.route('http://'+lan+'/**',async route=>{
      const r=route.request(),url=new URL(r.url());
      if(r.resourceType()==='eventsource')return route.fulfill({status:204});
      const headers=await r.allHeaders();
      const req=http.request({host:'127.0.0.2',port,localAddress:'127.0.4.1',method:r.method(),
        path:url.pathname+url.search,headers:{...headers,host:lan}},res=>{
        const chunks=[];res.on('data',x=>chunks.push(x));res.on('end',()=>route.fulfill({status:res.statusCode,headers:res.headers,body:Buffer.concat(chunks)}));
      });
      req.on('error',e=>{console.error(e.message);route.abort()});req.end(r.postDataBuffer());
    });
    const cdp=await context.newCDPSession(page);
    await cdp.send('WebAuthn.enable');
    const install=()=>cdp.send('WebAuthn.addVirtualAuthenticator',{options:{protocol:'ctap2',transport:'internal',
      hasResidentKey:true,hasUserVerification:true,isUserVerified:true,automaticPresenceSimulation:true}});
    const {authenticatorId}=await install();
    const button=name=>page.getByRole('button',{name,exact:true});
    const enter=async name=>{await button(name).focus();await page.keyboard.press('Enter');};
    const signed=()=>page.waitForFunction(()=>window.HD?.data.level===5);
    const problems=[];
    const check=(ok,description)=>{if(!ok)problems.push(description);};
    const both=async label=>{
      for(const width of [1280,390]){
        await page.setViewportSize({width,height:850});await fits();await shot(label+width);
      }
    };
    const start=async name=>{
      await button('Set up a passkey').waitFor();await both('lan');
      check(await page.getByRole('link',{name:'Sign in to edit'}).count()===0,'extra sign-in link');
      check(await page.locator('#pk-lan').evaluate(n=>{
        const box=n.getBoundingClientRect(),style=getComputedStyle(n);
        return box.left===10&&innerWidth-box.right===10&&style.paddingLeft==='14px';
      }),'card margins or padding');
      await enter('Set up a passkey');
      const input=page.getByLabel('Passkey name');await input.waitFor().catch(async e=>{await shot('failure');throw e});
      assert.equal(new URL(page.url()).origin,origin);assert.equal(new URL(page.url()).hash,'#stacks');await both('setup');
      check(await input.inputValue()==='Linux device','wrong default device name');
      check(await input.evaluate(n=>{
        const box=x=>x.getBoundingClientRect(),heading=document.querySelector('#login h2');
        return box(n).top-box(n.previousElementSibling).bottom>=8 && box(heading).top-box(document.querySelector('#login h1')).bottom>=10;
      }),'label or heading spacing');
      await input.fill(name);await page.keyboard.press('Enter');await signed();
    };
    await page.goto(origin);
    const link=page.getByRole('link',{name:'Start setup'});await link.waitFor();await shot('direct390');
    assert.equal(await button('Create passkey').count(),0);
    await link.click();await start('First');
    const advance=seconds=>require('node:fs').writeFileSync(clock,String(seconds));
    advance(1600);
    const activity=page.waitForResponse(r=>new URL(r.url()).pathname==='/passkey/activity'&&r.ok());
    await page.keyboard.press('Tab');await activity;
    advance(1850);assert.equal(await page.evaluate(async()=> (await fetch('/api/job')).status),200);
    await enter('Sign out');await button('Sign in with passkey').waitFor();await shot('signin390');
    await cdp.send('WebAuthn.setUserVerified',{authenticatorId,isUserVerified:false});
    await enter('Sign in with passkey');
    await page.locator('#login [role=alert]').filter({hasText:'prompt'}).waitFor();await shot('cancel390');
    await cdp.send('WebAuthn.setUserVerified',{authenticatorId,isUserVerified:true});
    await enter('Sign in with passkey');await signed();
    advance(3700);
    await page.evaluate(() => HD.refresh());
    await button('Sign in with passkey').waitFor();
    await page.getByRole('alert').filter({hasText:'session expired'}).waitFor();
    assert.deepEqual(await page.evaluate(() => ({signed:HD.signed, data:HD.data})), {signed:false,data:{}});
    await enter('Sign in with passkey');await signed();
    await enter('More');await page.getByRole('link',{name:'Passkeys'}).click();
    await button('Add passkey').waitFor();await both('one-key');
    check((await page.locator('#custom').innerText()).includes('another device'),'missing backup hint');
    check((await page.locator('.pk-row').first().innerText()).includes('In use now'),'current key not identified');
    await enter('Add passkey');await page.getByLabel('Passkey name').fill('Spare');await enter('Save');
    await page.getByText('Spare',{exact:true}).waitFor();await both('keys');
    check(await page.locator('.pk-row time[datetime]').count()===2,'missing enrollment dates');
    check(await page.getByText('In use now',{exact:true}).count()===1,'wrong current key count');
    assert.equal((await cdp.send('WebAuthn.getCredentials',{authenticatorId})).credentials.length,2);
    await button('Rename').last().click();await page.getByLabel('Passkey name').fill('Backup');await enter('Save');
    await page.getByText('Backup',{exact:true}).waitFor();await button('Remove').last().click();
    await page.locator('dialog[open] button.danger').click();await button('Remove').first().waitFor({state:'hidden'});
    await page.goto('http://'+lan);await page.getByText('Passkey set',{exact:true}).waitFor();
    assert.equal(await page.getByRole('link',{name:'Sign in to edit'}).getAttribute('href'),origin);
    execFileSync(binary,['--state',state,'passkey','reset']);
    await page.reload();await page.setViewportSize({width:390,height:844});await start('Recovered');
    await page.goto('about:blank');fixture.stdin.write('offline\n');
    const offline=JSON.parse((await output.next()).value);
    // Simulate a browser policy rejecting only the cross-origin probe, not navigation.
    await page.addInitScript(url=>{
      const original=window.fetch;
      window.fetch=(path,...args)=>path===url+'/health'?Promise.reject(new TypeError('blocked')):original(path,...args);
    },offline.origin);
    await page.goto('http://'+lan);await enter('Set up a passkey');
    const error=page.locator('#pk-lan [role=alert]');await error.filter({hasText:/cannot/i}).waitFor();
    assert.match(await error.innerText(),/cannot reach.*https:\/\/dock\.example.*private network.*VPN/i);
    await button('Open anyway').waitFor();await both('unreachable');
    await page.route(offline.origin+'/**',route=>route.fulfill({status:200,contentType:'text/plain',body:'Navigation target'}));
    await enter('Open anyway');await page.waitForURL(url=>url.origin===offline.origin&&url.hash.startsWith('#setup='));
    await page.goto('about:blank');await context.clearCookies();fixture.stdin.write('token\n');
    const {key}=JSON.parse((await output.next()).value);
    await page.goto(origin);await cdp.send('WebAuthn.disable');await cdp.send('WebAuthn.enable');await install();
    await page.getByLabel('Access token').fill(require('node:fs').readFileSync(key,'utf8'));
    await enter('Continue');await page.getByLabel('Passkey name').fill('Token enrollment');await enter('Create passkey');
    await signed().catch(async e=>{await shot('token-failure');console.error(await page.locator('#login [role=alert]').allTextContents());throw e;});await fits();
    await page.route(origin+'/api/overview',route=>route.fulfill({status:503,contentType:'application/json',body:'{"error":"engine unavailable"}'}));
    await page.goto(origin);await button('Sign out').waitFor();
    check(await button('Sign out').isVisible(),'sign out hidden when overview unavailable');
    await page.unroute(origin+'/api/overview');
    assert.deepEqual(problems,[]);
  } finally {
    await page.goto('about:blank');
    fixture.stdin.end();if(fixture.exitCode===null)await once(fixture,'exit');
  }
},{signIn:false,viewport:{width:390,height:844},args:['--socket','/dev/null'],allow:[/status of 503/]});

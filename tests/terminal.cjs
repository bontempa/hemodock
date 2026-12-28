const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {randomBytes} = require('node:crypto');
const fs = require('node:fs');
const ui = require('./ui.cjs');
const source = fs.readFileSync(require.resolve('../ui_terminal.blood'),'utf8');
const VT = new Function(source.slice(source.indexOf('function terminalVT'),source.indexOf('// End VT core'))+';return terminalVT')();
const replies=[], t=VT(10,4,x=>replies.push(x)), put=s=>t.write(Buffer.from(s)),
  line=i=>t.lines[i].map(v=>v?.c??v).join('').trimEnd();
for(const b of Buffer.from('A界é'))t.write(Uint8Array.of(b));
assert.equal(t.x,4);assert.equal(t.lines[0][2],null);
put('\x1b[2;1Habc\x1b[2D\x1b[@x');assert.equal(line(1),'axbc');
put('\x1b[P');assert.equal(line(1),'axc');put('\x1b[K');assert.equal(line(1),'ax');
put('\x1b[38;5;196;48;2;1;2;3mX');assert.match(t.lines[1][2].style,/255,0,0.*1,2,3/);
put('\x1b[0m\x1b[?1049h\x1b[?25l\x1b[?1h\x1b[?2004h');
assert.equal(t.visible,false);assert.equal(t.arrow('A'),'\x1bOA');assert.equal(t.clip('ok'),'\x1b[200~ok\x1b[201~');
put('1\r\n2\r\n3\r\n4\x1b[2;3r\x1b[3;1H\n');assert.deepEqual([0,1,2,3].map(line),['1','3','','4']);
put('\x1b[?1049l\x1b[?25h');assert.equal(line(1),'axX');assert(t.visible);
put('\x1b]52;c;aGVsbG8=\x07\x1b]0;evil\x1b\\\x1b[c\x1bP\x1b[5n\x1b\\\x1b[5n\x1b[6n');
assert.deepEqual(replies,['\x1b[0n','\x1b[2;4R']);put('\r\nx'.repeat(2200));assert.equal(t.back.length,2000);
console.log('PASS offline VT bytes');
if(!process.argv[2])process.exit(0);
const name='hemodock-e2e-terminal-ui-'+randomBytes(3).toString('hex');
const docker=(...args)=>execFileSync('docker',args,{timeout:30000});
ui.run(async({page,shot,fits})=>{
  const click=label=>page.getByRole('button',{name:label,exact:true}).click();
  const wait=(sel,word)=>page.waitForFunction(([sel,word])=>document.querySelector(sel)?.innerText.includes(word),[sel,word])
    .catch(async e=>{throw Error(`no "${word}" in ${sel}: ${JSON.stringify((await page.locator(sel).first().innerText().catch(()=>'missing')).slice(-300))}`);});
  docker('run','--pull=never','-d','--network','none','--name',name,'--label','com.docker.compose.project='+name,'--label','com.docker.compose.service=demo','alpine:latest','sh','-c',`echo 'WARN <img src=x onerror=alert(1)>'; echo 'ready'; exec sleep 300`);
  try{
    await page.evaluate(()=>HD.refresh());
    await page.waitForFunction(n=>HD.data.containers.some(x=>x.name===n),name);
    await page.evaluate(n=>HD.go('containers/'+n),name);
    await page.evaluate(()=>{HD.data.shell_allowed=false;document.querySelectorAll('#inspect .tabs button').forEach(b=>{if(b.textContent==='Terminal')b.click();});});
    await wait('#tabBody','not allowed');
    await page.evaluate(()=>{HD.data.shell_allowed=true;});
    await click('Terminal');
    await page.fill('[aria-label="User (optional)"]','-bad');await click('Connect');await wait('.hd-console','check the container');
    await page.fill('[aria-label="User (optional)"]','');
    // A real raw-mode reader, not the shell's echo. Hold its cursor reply in
    // flight until the browser has queued all the keys behind it.
    const digits=Array.from({length:200},(_,i)=>String(i).padStart(3,'0')).join('');
    const expected=Buffer.from('\x1b[1;6R'+digits+'\x1b:q!\r\x1b[A\x1bOP\x1bx\x1b[200~界\x1b[201~');
    const input='**/api/terminal/*/input',parts=[];
    let release,jitter=true;
    const gate=new Promise(resolve=>{release=resolve;});
    await page.route(input,async route=>{
      const {seq,data}=route.request().postDataJSON();
      parts.push({seq,raw:Buffer.from(data,'base64')});
      if(parts.length===1)await gate;
      if(jitter)await new Promise(resolve=>setTimeout(resolve,[19,83,31,57][seq%4]));
      await route.continue();
    });
    await page.route('**/api/terminal/open',route=>{
      const body=route.request().postDataJSON();
      body.command=['sh','-c',`stty raw -echo; printf 'READ>\\033[?2004h\\033[6n'; dd bs=1 count=${expected.length} of=/home/record 2>/dev/null; printf 'RECORDED'`];
      return route.continue({postData:JSON.stringify(body)});
    },{times:1});
    await page.evaluate(digits=>{
      const screen=document.querySelector('.hd-vt'),kbd=document.querySelector('.hd-key');
      const observer=new MutationObserver(()=>{
        if(!screen.textContent.includes('READ>'))return;
        observer.disconnect();
        const hit=(key,altKey=false)=>kbd.dispatchEvent(new KeyboardEvent('keydown',{key,altKey}));
        for(const key of [...digits,'Escape',':','q','!','Enter','ArrowUp','F1'])hit(key);
        hit('x',true);
        const clipboardData=new DataTransfer();clipboardData.setData('text/plain','界');
        kbd.dispatchEvent(new ClipboardEvent('paste',{clipboardData}));
        window.recordQueued=true;
      });
      observer.observe(screen,{childList:true});
    },digits);
    await click('Connect');
    try{await page.waitForFunction(()=>window.recordQueued);}finally{release();}
    await wait('.hd-vt','RECORDED');await wait('.hd-console','Terminal ended');
    assert.deepEqual(docker('exec',name,'cat','/home/record'),expected);
    assert.deepEqual(Buffer.concat(parts.map(p=>p.raw)),expected);
    assert.deepEqual(parts.map(p=>p.seq),parts.map((_,i)=>i+1));
    assert.deepEqual(parts.slice(0,3).map(p=>p.raw.toString()),['\x1b[1;6R',digits,'\x1b']);
    console.log('PASS ordered raw recording, isolated Esc and complete sequences');
    await click('Connect');await wait('.hd-vt','#');
    const key=page.locator('.hd-key');
    await key.pressSequentially('printf "\\033[32mREADY-%d\\033[0m\\n" 42');await key.press('Enter');await wait('.hd-vt','READY-42');
    await key.pressSequentially('vi /etc/hosts');await key.press('Enter');await wait('.hd-vt','localhost');
    // Enter insert mode and send the helper Esc + :q! in one JS turn,
    // while the insert request is delayed. vi must actually leave its screen.
    await page.evaluate(()=>{
      const hit=key=>document.querySelector('.hd-key').dispatchEvent(new KeyboardEvent('keydown',{key}));
      hit('i');document.querySelector('.hd-keys button').click();
      for(const k of [':','q','!','Enter'])hit(k);
    });
    await wait('.hd-vt','READY-42');jitter=false;
    await key.pressSequentially('top -d 1');await key.press('Enter');await wait('.hd-vt','PID');await key.press('q');
    await key.pressSequentially('less /etc/hosts');await key.press('Enter');await wait('.hd-vt','localhost');await key.press('q');
    for(const width of [1440,390]){
      await page.setViewportSize({width,height:875});await page.waitForTimeout(450);await fits();await shot('terminal-'+width);
    }
    await click('Disconnect');await click('Live');await wait('.hd-log','WARN');
    assert.equal(await page.locator('.hd-log img').count(),0);
    await click('Pause');await page.fill('.hd-bar input','WARN');assert(!(await page.locator('.hd-log').innerText()).includes('ready'));
    await click('Wrap');await click('Resume');await fits();await shot('live-390');
    const download=page.waitForEvent('download');await click('Download');assert.match(fs.readFileSync(await (await download).path(),'utf8'),/WARN/);
    await click('Processes');await wait('.hd-console','sleep');await wait('.hd-rates','/s');await fits();await shot('processes-390');
    await page.evaluate(()=>HD.go('stacks'));await page.getByRole('button',{name:'Live logs '+name}).click();await wait('dialog[open] .hd-log','ready');await fits();await shot('stack-390');
    await page.evaluate(()=>document.querySelector('dialog.kit').close());
    await page.evaluate(n=>HD.go('containers/'+n),name);await click('Terminal');
    await page.fill('[aria-label="User (optional)"]','nonexistent-username');await click('Connect');await wait('.hd-console','Terminal ended');
  }catch(e){await shot('terminal-error');throw e;}finally{docker('rm','-f',name);}
},{args:['--allow-actions','--allow-shell'],viewport:{width:1440,height:875}});

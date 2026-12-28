const ui=require('./ui.cjs'),assert=require('node:assert/strict');
ui.run(async({page,shot,fits,context})=>{
  const press=name=>page.getByRole('button',{name,exact:true}).click(), input=(name,v)=>page.locator(`dialog[open] [name="${name}"]`).fill(v);
  await press('More');await page.getByText('People',{exact:true}).click();
  await press('Add person');await input('name','<script>');await input('password','a secure example password');await press('Save');
  await page.locator('dialog[open] [role=alert]').filter({hasText:'invalid'}).waitFor();
  await input('name','anna');await press('Save');await page.getByRole('cell',{name:'anna',exact:true}).first().waitFor({timeout:40000});
  for(const width of [1440,390]){await page.setViewportSize({width,height:880});await fits();await shot('people'+width);}
  await press('Set password');await input('password','short');await page.locator('dialog[open] .primary').click();
  await page.locator('dialog[open] [role=alert]').filter({hasText:'12'}).waitFor();
  await input('password','reset by an administrator');await page.locator('dialog[open] .primary').click();
  await page.locator('dialog[open]').waitFor({state:'hidden',timeout:40000});
  await context.clearCookies();await page.goto(new URL('/',page.url()).href);
  await page.locator('#accountName').fill('anna');await page.locator('#accountPassword').fill('wrong');await press('Sign in');
  await page.locator('#denied').filter({hasText:'Check your'}).waitFor({timeout:40000});await fits();await shot('signin390');
  await page.locator('#accountPassword').fill('reset by an administrator');await press('Sign in');
  await page.waitForFunction(()=>HD.data.user==='anna',null,{timeout:40000});await press('More');assert.equal(await page.locator('a[href="#people"]').isVisible(),false);
  await page.getByText('My account',{exact:true}).click();await press('Set up two-step sign-in');
  await page.locator('dialog[open] svg').waitFor();await fits();
  const link=await page.locator('dialog[open] a').getAttribute('href');assert.match(link,/^otpauth:\/\/totp\/Hemodock:anna\?secret=[A-Z2-7]{32}/);
  if(process.env.HEMODOCK_TEST_QR){
    const svg=await page.locator('dialog[open] svg path').getAttribute('d');
    const result=require('node:child_process').spawnSync('python3',['-B','-c',`
import zxingcpp,re,sys
from PIL import Image, ImageDraw
image=Image.new('L',(490,490),255)
draw=ImageDraw.Draw(image)
for x,y in re.findall(r'M([0-9]+) ([0-9]+)h',sys.stdin.read()):
    a,b=(int(x)+4)*10,(int(y)+4)*10
    draw.rectangle((a,b,a+9,b+9),fill=0)
print(zxingcpp.read_barcode(image).text)`],{input:svg,encoding:'utf8'});
    assert(result.status===0&&result.stdout.trim()===link,'Authenticator QR did not decode');
  }
  await input('current','<script>');await input('code','abc');await press('Turn on');
  await page.locator('dialog[open] [role=alert]').filter({hasText:'Check your name'}).waitFor();
  await input('current','reset by an administrator');
  const alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZ234567',chars=new URL(link).searchParams.get('secret');
  const bits=[...chars].map(c=>alphabet.indexOf(c).toString(2).padStart(5,'0')).join('');
  const seed=Buffer.from(bits.match(/.{8}/g).map(b=>parseInt(b,2))),counter=Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now()/30000)));
  const digest=require('node:crypto').createHmac('sha1',seed).update(counter).digest();
  await input('code',String((digest.readUInt32BE(digest[19]&15)&0x7fffffff)%1000000).padStart(6,'0'));await press('Turn on');
  await page.getByText('Recovery codes',{exact:true}).waitFor();
  const codes=(await page.locator('dialog[open] .user-code').textContent()).split('\n');assert.equal(codes.length,10);await press('Done');
  await press('New key');await input('name','monitor');await press('Save');await page.locator('dialog[open] .user-code').waitFor();await press('Done');
  await page.getByRole('button',{name:'Revoke'}).waitFor();
  for(const width of [390,1440]){await page.setViewportSize({width,height:880});await fits();await shot('account'+width);}
  await press('Revoke');await page.locator('dialog[open] button.danger').click();await page.getByText('monitor',{exact:true}).waitFor({state:'hidden'});
  await press('Change password');await input('current','reset by an administrator');await input('password','another unique example');await input('code','invalid');await press('Save');
  await page.locator('dialog[open] [role=alert]').filter({hasText:'Check your name'}).waitFor();
  await input('code',codes[0]);await press('Save');await page.locator('#accountName').waitFor({timeout:30000});
},{args:['--allow-actions','--allow-manage',...(process.env.HEMODOCK_TEST_SOCKET?['--socket',process.env.HEMODOCK_TEST_SOCKET]:[])]});

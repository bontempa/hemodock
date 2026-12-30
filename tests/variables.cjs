// Real page and settings worker, no Docker changes.
const {run}=require('./ui.cjs');
const assert=require('node:assert/strict');
const {randomBytes}=require('node:crypto');
const marker=randomBytes(24).toString('hex');
const name='hemodock-e2e-variables-demo';
run(async({page,shot,fits})=>{
  page.on('response',r=>{if(r.status()>=500)console.error('HTTP',r.status(),new URL(r.url()).pathname)});
  const by=(label)=>page.getByRole('button',{name:label,exact:true});
  const field=k=>page.locator('dialog [name="'+k+'"]');
  const submit=async(label,receipt)=>{
    await page.locator('dialog').getByRole('button',{name:label,exact:true}).press('Enter');
    await page.locator('dialog.kit').waitFor({state:'detached'});
    // The settings worker can finish before the dashboard receives its terminal receipt.
    await page.locator('#job.done #result').getByText(receipt+' · done',{exact:true}).waitFor();
  };
  await page.evaluate(()=>HD.go('variables'));
  await by('Add variable').press('Enter');
  await field('name').fill('DATABASE_PASSWORD');
  await field('secret').press('Space');
  assert(await field('all').isDisabled());
  await field('value').fill(marker);
  await field('stacks').fill(name);
  await field('note').fill('Primary database');
  await submit('Save','Set variable “DATABASE_PASSWORD”');
  await page.getByText('Secret set').waitFor();
  await by('Edit').press('Enter');
  assert.equal(await field('value').inputValue(),'');
  assert(!(await page.content()).includes(marker));
  await field('note').fill('Database access');
  await submit('Save','Set variable “DATABASE_PASSWORD”');
  await by('Add variable').press('Enter');
  await field('name').fill('LOG_LEVEL');await field('value').fill('info');
  await field('all').press('Space');await submit('Save','Set variable “LOG_LEVEL”');
  await page.getByText('All stacks',{exact:true}).waitFor();
  assert(!JSON.stringify(await page.evaluate(()=>HD.api('/api/variables'))).includes(marker));
  for(const width of [1280,390]){
    await page.setViewportSize({width,height:880});await fits();
    await shot('variables-'+width);
    await by('Add variable').press('Enter');await fits();await page.keyboard.press('Escape');
  }
  const secret=page.locator('tr').filter({hasText:'DATABASE_PASSWORD'});
  await secret.getByRole('button',{name:'Remove'}).press('Enter');await submit('Remove','Remove variable “DATABASE_PASSWORD”');
  await secret.waitFor({state:'detached'});
  console.log('PASS variables keyboard, add/edit/remove, desktop and phone');
},{args:['--allow-actions','--allow-manage',...(process.env.VARIABLE_SOCKET?['--socket',process.env.VARIABLE_SOCKET]:[])]});

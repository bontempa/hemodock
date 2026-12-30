// Keep the inventory poll isolated, even while a real volume is open.
const {spawnSync}=require('node:child_process');
const {HD_BROWSE_SOCKET:socket,HD_BROWSE_VOLUME:volume,HD_BROWSE_APP:app}=process.env;
if(!socket){
  const p=spawnSync('python3',['-B',__dirname+'/browse.py',process.argv[2]],{stdio:'inherit',env:{...process.env,HD_BROWSE_PAGE:'1'}});
  process.exit(p.status??1);
}
const ui=require('./ui.cjs');
ui.run(async({page,shot,fits})=>{
  page.setDefaultTimeout(18000);
  const button=name=>page.getByRole('button',{name,exact:true}).last();
  const hostile='<img onerror=alert(1)>';
  await page.route('**/api/volumes',route=>route.fulfill({json:[{name:volume,driver:'local',used:true,stack:null}]}));
  await page.evaluate(()=>location.hash='volumes');
  await button('Manage volume '+volume).click();
  await button('Files').focus();await page.keyboard.press('Enter');
  await button(hostile).waitFor();
  if(await page.locator('.hd-files img').count())throw Error('file name parsed as markup');
  for(const width of [1280,390]){
    await page.setViewportSize({width,height:844});await fits();
    await button('Delete '+hostile).waitFor();
    if(await page.locator('.hd-files').evaluate(e=>e.scrollWidth>e.clientWidth+1))throw Error('files overflow at '+width);
    await shot('browse-'+width);
  }
  await button(hostile).focus();await page.keyboard.press('Enter');
  if(await page.getByRole('textbox',{name:/UTF-8 text/}).inputValue()!=='private')throw Error('wrong file');
  const editor=page.getByRole('textbox',{name:/UTF-8 text/});
  await editor.fill('changed by keyboard');await button('Save').click();await editor.waitFor({state:'hidden'});
  await button(hostile).click();if(await editor.inputValue()!=='changed by keyboard')throw Error('edit not saved');
  await page.keyboard.press('Escape');await editor.waitFor({state:'hidden'});
  await button('New folder').click();await page.getByRole('textbox',{name:'Name',exact:true}).fill('sample');
  await button('Create').click();await button('Delete sample').click();await button('Delete').click();
  await button('sample').waitFor({state:'detached'});
  await button('many').click();await button('Next').click();await button('00100').waitFor();
  await button('Done').focus();await page.keyboard.press('Enter');
  await page.locator('.hd-files').waitFor({state:'detached'});
  await page.evaluate(()=>location.hash='containers');
  await page.getByText(app,{exact:true}).first().click();
  await page.locator('#inspect').getByRole('button',{name:'Files',exact:true}).click();
  await button('etc').waitFor();await fits();await shot('container-files-390');
},{args:['--socket',socket,'--allow-actions','--allow-manage']});

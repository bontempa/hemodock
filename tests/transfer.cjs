// Exercise native file selection and browser download, not a buffered JS blob.
const {run}=require('./ui.cjs');
const assert=require('node:assert/strict');
const fs=require('node:fs');
run(async({page,fits})=>{
  const button=name=>page.getByRole('button',{name,exact:true});
  await page.click('#more');await page.click('#moreList a[href="#create"]');
  for(const width of [390,1280]){
    await page.setViewportSize({width,height:850});
    await button('Upload backup').waitFor();await fits();
  }
  const file='fixture.tar.gz',data=Buffer.from([31,139,8,0,0,255]);
  const chooser=page.waitForEvent('filechooser');
  await button('Upload backup').click();
  const saved=page.waitForResponse(r=>r.url().includes('/api/transfer/volume-backup'));
  await (await chooser).setFiles({name:file,mimeType:'application/gzip',buffer:data});
  assert.equal((await saved).status(),200);
  await button('Download backup').click();
  await page.getByRole('combobox',{name:'Backup'}).selectOption(file);
  const downloading=page.waitForEvent('download');
  await button('Download').click();
  const result=await downloading;
  assert.equal(result.suggestedFilename(),file);
  assert.deepEqual(fs.readFileSync(await result.path()),data);
},{args:['--allow-actions','--allow-manage']});

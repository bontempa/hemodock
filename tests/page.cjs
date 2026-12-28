// Every screen opens without errors and fits a phone, a tablet and a desktop.
const ui = require('./ui.cjs');
ui.run(async ({ page, shot, fits }) => {
  const views = await page.evaluate(() => [...document.querySelectorAll('#views a, #moreList a')].map((a) => a.hash.slice(1)));
  if (views.length < 6) throw new Error('views missing');
  for (const [width, height] of [[390, 844], [834, 1112], [1440, 900]]) {
    await page.setViewportSize({ width, height });
    for (const v of views) {
      await page.evaluate((v) => (location.hash = v), v);
      await page.waitForFunction((v) => document.querySelector(`a[href="#${v}"]`).getAttribute('aria-current') === 'page', v);
      await page.waitForTimeout(250);
      await fits();
      await shot(`${width}-${v}`);
    }
    if (await page.isVisible('#more')) {
      await page.click('#more');
      await page.waitForSelector('#moreList a');
      await shot(`${width}-more`);
      await page.keyboard.press('Escape');
      if (await page.isVisible('#moreList')) throw new Error('Escape did not close the menu');
    }
  }
}, { args: ['--allow-actions'] });

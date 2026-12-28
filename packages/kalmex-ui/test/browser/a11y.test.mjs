import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { launch, PKG, RESULTS } from './helpers.mjs';
import { accessibility, keyboard, escapeCloses, trackFocus } from '../../../../tools/journeys/design_checks.mjs';

let browser, page;
before(async () => {
  await build({ entryPoints: [join(PKG, 'test/browser/a11y-app.jsx')], bundle: true, format: 'iife',
    outfile: join(RESULTS, 'a11y-app.js'), jsx: 'automatic', define: { 'process.env.NODE_ENV': '"development"' } });
  const src = pathToFileURL(join(PKG, 'src')).href;
  writeFileSync(join(RESULTS, 'a11y.html'), `<!doctype html><html lang="en"><head><title>Accessibility</title>
    <link rel="stylesheet" href="${src}/tokens.css"><link rel="stylesheet" href="${src}/kit.css"></head>
    <body class="k-stage"><div id="root"></div><script src="a11y-app.js"></script></body></html>`);
  browser = await launch(); page = await browser.newPage();
  await trackFocus(page.context());    // records each dialog's opener, so escapeCloses can check focus goes back to it
  await page.goto(pathToFileURL(join(RESULTS, 'a11y.html')).href);
});
after(async () => { await browser?.close(); });
test('nested dropdown and dialog isolate focus, Escape closes one layer and restores focus', async () => {
  await page.getByRole('button', { name: 'Open dialog', exact: true }).click();
  const choice = page.getByRole('button', { name: 'Pick a value' });
  await choice.click();
  await page.waitForTimeout(100);
  assert.equal(await page.locator('#root').evaluate((e) => e.inert), true);
  assert.deepEqual(await accessibility(page, 'nested choice'), []);
  assert.deepEqual(await escapeCloses(page, 'choice'), []);
  assert.equal(await page.getByRole('dialog').count(), 1);
  assert.equal(await choice.evaluate((e) => e === document.activeElement), true);
  await page.keyboard.press('Enter');
  const list = page.getByRole('dialog', { name: 'Pick a value' });
  await list.waitFor();
  await page.keyboard.press('Tab');
  assert.equal(await list.getByRole('button', { name: 'Two' }).evaluate((e) => e === document.activeElement), true);
  await page.keyboard.press('Tab');
  await list.waitFor({ state: 'detached' });
  assert.equal(await page.getByRole('button', { name: 'After choice' }).evaluate((e) => e === document.activeElement), true);
  assert.equal(await page.locator('#root').evaluate((e) => e.inert), true);
  const dialog = page.getByRole('dialog', { name: 'Dialog' });
  assert.equal(await dialog.count(), 1);
  assert.deepEqual(await keyboard(page, 'dialog'), []);
  assert.deepEqual(await escapeCloses(page, 'dialog'), []);
  assert.equal(await page.locator('#root').evaluate((e) => e.inert), false);
  assert.equal(await page.getByRole('button', { name: 'Open dialog', exact: true }).evaluate((e) => e === document.activeElement), true);
});
test('a dialog with an autoFocus field still hands focus back to its opener', async () => {
  await page.getByRole('button', { name: 'Open typed dialog', exact: true }).click();
  await page.getByLabel('Typed value').waitFor();
  await page.waitForTimeout(100);
  await page.keyboard.press('Escape');
  await page.getByRole('dialog').waitFor({ state: 'detached' });
  assert.equal(await page.getByRole('button', { name: 'Open typed dialog', exact: true }).evaluate((e) => e === document.activeElement), true);
});
test('ordinary Window closes by Escape and leaves the page keyboard accessible', async () => {
  await page.getByRole('button', { name: 'Open window', exact: true }).click();
  assert.deepEqual(await escapeCloses(page, 'window'), []);
  assert.deepEqual(await keyboard(page, 'page'), []);
});
test('inline window layers isolate sibling controls without making their own ancestor inert', async () => {
  await page.getByRole('button', { name: 'Open layer', exact: true }).click();
  await page.waitForTimeout(100);
  assert.equal(await page.getByRole('dialog', { name: 'Layer' }).count(), 1);
  await page.getByRole('button', { name: 'Inside layer', exact: true }).click();
  await page.getByRole('dialog', { name: 'Next layer', exact: true }).waitFor();
  assert.deepEqual(await accessibility(page, 'layer'), []);
  assert.deepEqual(await keyboard(page, 'layer'), []);
  assert.deepEqual(await escapeCloses(page, 'layer'), []);
  assert.equal(await page.getByRole('button', { name: 'Open layer', exact: true }).evaluate((e) => e === document.activeElement), true);
});
test('Tab keeps fields below a sticky window title when the phone page scrolls', async () => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Open window', exact: true }).click();
  assert.deepEqual(await keyboard(page, 'long phone window'), []);
  assert.deepEqual(await escapeCloses(page, 'long phone window'), []);
});

test('every kit window and dialog keeps its title and actions in view through 4,000 words', async () => {
  for (const [width, height] of [[1366, 768], [390, 844]]) {
    await page.setViewportSize({ width, height });
    for (const mode of ['window', 'screen', 'layer', 'question', 'reading']) {
      const label = mode + ' at ' + width;
      await page.goto(pathToFileURL(join(RESULTS, 'a11y.html')).href + '?' + mode);
      const win = page.locator('.k-win');
      await win.locator('[data-end]').waitFor();
      if (width > 720 && mode === 'reading') assert.ok((await win.boundingBox()).width >= 800, label);
      const body = win.locator('.k-win__body');
      assert.ok(await body.evaluate(el => el.scrollHeight > el.clientHeight * 2 && el.scrollWidth <= el.clientWidth + 1), label);
      for (const atEnd of [false, true]) {
        await body.evaluate((el, end) => { el.scrollTop = end ? el.scrollHeight : 0; }, atEnd);
        const controls = ['.k-win__bar', '[data-k-back]', '[data-k-close]', '.k-btn'];
        if (atEnd) controls.push('[data-end]');
        const problems = await win.evaluate((frame, selectors) => {
          const inside = [frame, ...frame.querySelectorAll(selectors.join(','))];
          return inside.flatMap(el => {
            const r = el.getBoundingClientRect();
            const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
            return r.top >= 0 && r.bottom <= innerHeight + 1 && r.left >= 0 && r.right <= innerWidth + 1 &&
              r.height > 0 && el.contains(hit) ? [] : [[el.className, r.toJSON(), hit?.className]];
          });
        }, controls);
        assert.deepEqual(problems, [], label + (atEnd ? ' at end' : ' at start'));
      }
    }
  }
});

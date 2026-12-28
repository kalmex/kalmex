// A small window about one thing: its name, its rows, its switch and its foot, by mouse, by keyboard and for a screen reader.
import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { build } from 'esbuild';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { launch, PKG, RESULTS } from './helpers.mjs';

const AXE = createRequire(import.meta.url).resolve('axe-core/axe.min.js');
let browser, page;
const errors = [];
before(async () => {
  await build({ entryPoints: [join(PKG, 'test/browser/small-window-app.jsx')], bundle: true, format: 'iife',
    outfile: join(RESULTS, 'small-window-app.js'), jsx: 'automatic', define: { 'process.env.NODE_ENV': '"development"' } });
  const src = pathToFileURL(join(PKG, 'src')).href;
  writeFileSync(join(RESULTS, 'small-window.html'), `<!doctype html><html lang="en"><head><title>Small window</title>
    <link rel="stylesheet" href="${src}/tokens.css"><link rel="stylesheet" href="${src}/kit.css"></head>
    <body class="k-stage"><div id="root"></div><script src="small-window-app.js"></script></body></html>`);
  browser = await launch(); page = await browser.newPage();
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => { if (['error', 'warning'].includes(m.type())) errors.push(m.text()); });
});
after(async () => { await browser?.close(); });
const did = () => page.evaluate(() => window.did || []);
const focused = () => page.evaluate(() => document.activeElement.getAttribute('aria-label') || document.activeElement.textContent);
async function violations() {
  await page.addScriptTag({ path: AXE });
  return page.evaluate(async () => (await window.axe.run('[role="dialog"]', { preload: false, runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice'] } }))
    .violations.map((v) => v.id + ': ' + v.nodes.map((n) => n.target.join(' ')).join(' | ')));
}
async function fresh() {
  await page.goto(pathToFileURL(join(RESULTS, 'small-window.html')).href);
  await page.getByRole('button', { name: 'Open', exact: true }).click();
  await page.waitForFunction(() => document.activeElement?.hasAttribute('data-focus-first'));
  return page.getByRole('dialog');
}

test('it starts at the chosen day; the arrows walk and choose nothing; one Tab stop for each row', async () => {
  await fresh();
  assert.equal(await focused(), 'Day 27');
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  assert.equal(await focused(), 'Day 29');
  await page.keyboard.press('Home');
  await page.keyboard.press('ArrowLeft');
  assert.equal(await focused(), 'Day 26');
  assert.deepEqual(await did(), []);
  await page.keyboard.press('Space');
  await page.keyboard.press('Tab');
  assert.equal(await focused(), '08:00');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Tab');
  assert.equal(await focused(), 'Add to calendar', 'past the link beside it');
  assert.deepEqual(await did(), ['d26']);
});

test('a press on the chosen hour takes it off; a taken one can be chosen', async () => {
  const one = await fresh();
  const nine = one.getByRole('button', { name: '09:00' });
  await nine.click();
  assert.equal(await nine.getAttribute('aria-pressed'), 'true');
  await nine.click();
  assert.deepEqual(await did(), ['09', null]);
});

test('the whole row is the switch, except what stands beside it; a held one is reached and does nothing', async () => {
  const one = await fresh();
  const words = await one.getByText('Add to calendar').boundingBox();
  await page.mouse.click(words.x + 5, words.y + 5);
  assert.deepEqual(await did(), [true]);
  await one.getByRole('link', { name: 'There' }).click();
  await one.getByRole('switch', { name: 'Held' }).click({ force: true });
  assert.deepEqual(await did(), [true]);
});

test('the name is changed in place: Enter keeps, Escape and an empty box do not, and the window stays', async () => {
  const one = await fresh();
  const name = one.getByRole('textbox', { name: 'Name' });
  await one.getByRole('button', { name: 'Prepare the release' }).click();
  await name.fill('  Prepare Core 0 ');
  await page.keyboard.press('Enter');
  assert.equal(await focused(), 'Prepare Core 0');
  await page.keyboard.press('Enter');
  await name.fill('Other');
  await page.keyboard.press('Escape');
  await one.getByRole('button', { name: 'Prepare Core 0' }).click();
  await name.fill(' ');
  await one.getByText('Not saved').click();
  await one.getByRole('button', { name: 'Prepare Core 0' }).waitFor();
  assert.deepEqual(await did(), ['name Prepare Core 0']);
  assert.equal(await one.count(), 1);
});

test('Escape ends what is open inside first, then the window', async () => {
  const one = await fresh();
  await one.getByRole('button', { name: 'd27' }).click();
  await one.getByLabel('Exact day').waitFor();
  await page.keyboard.press('Escape');
  assert.equal(await one.getByLabel('Exact day').count(), 0);
  assert.equal(await focused(), 'd27');
  await one.getByRole('button', { name: 'Delete' }).click();
  await page.keyboard.press('Escape');
  assert.equal(await focused(), 'Delete');
  await page.keyboard.press('Escape');
  await one.waitFor({ state: 'detached' });
  assert.deepEqual(await did(), []);
});

test('a double press on the bin deletes nothing: the question begins at Keep, the answer stands at the other end', async () => {
  const one = await fresh();
  const bin = await one.getByRole('button', { name: 'Delete' }).boundingBox();
  await page.mouse.click(bin.x + bin.width / 2, bin.y + bin.height / 2);
  assert.equal(await focused(), 'Keep');
  await page.mouse.click(bin.x + bin.width / 2, bin.y + bin.height / 2);
  assert.equal(await one.getByRole('button', { name: 'Mark done' }).count(), 0, 'one main button at a time');
  assert.deepEqual(await did(), []);
  await one.getByRole('button', { name: 'Delete' }).click();
  await page.waitForTimeout(200);
  assert.deepEqual(await did(), ['deleted']);
});

test('no automatic accessibility failures, on a phone and at 200% text nothing runs out sideways', async () => {
  const one = await fresh();
  assert.deepEqual(await violations(), []);
  await one.getByRole('button', { name: 'Delete' }).click();
  assert.deepEqual(await violations(), []);
  await page.setViewportSize({ width: 390, height: 844 });
  for (const scale of [1, 2]) {
    await page.evaluate((s) => document.documentElement.style.setProperty('font-size', 16 * s + 'px'), scale);
    await page.waitForTimeout(100);
    assert.equal(await page.evaluate(() => [...document.querySelectorAll('.k-win__body, .k-days, .k-wfoot, .k-switchrow')].some((el) => el.scrollWidth > el.clientWidth + 1)), false, scale * 100 + '%');
  }
  assert.deepEqual(errors, []);
});

// Every Choice list opens anchored to its field (S14 round 8, the owner's report: Business profile > Industry
// covered its own field and ran past the window): right under its field or right above it, never over it, wholly
// inside the screen, a long list scrolling inside about eight rows high, the search a line in the panel. Chrome, at
// 1920x1080, 1366x768 and 390x844, left to right and right to left.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { launch, PKG, RESULTS, shot } from "./helpers.mjs";

let browser;
before(async () => {
  await build({ entryPoints: [join(PKG, "test", "browser", "choice-app.jsx")], bundle: true, format: "iife",
    outfile: join(RESULTS, "choice-app.js"), jsx: "automatic", define: { "process.env.NODE_ENV": '"development"' }, logLevel: "error" });
  const src = pathToFileURL(join(PKG, "src")).href;
  for (const dir of ["ltr", "rtl"]) {
    writeFileSync(join(RESULTS, `choice-${dir}.html`), `<!doctype html><html lang="${dir === "rtl" ? "he" : "en"}" dir="${dir}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Choices</title><link rel="stylesheet" href="${src}/tokens.css">
<link rel="stylesheet" href="${src}/kit.css"></head><body class="k-stage"><div id="root"></div><script src="choice-app.js"></script></body></html>`);
  }
  browser = await launch();
});
after(async () => { await browser.close(); });

const SIZES = [[1920, 1080], [1366, 768], [1280, 860], [390, 844]];

for (const [w, h] of SIZES) for (const dir of ["ltr", "rtl"]) {
  test(`every list opens beside its field, never over it, inside the screen (${w}x${h} ${dir})`, async () => {
    const page = await browser.newPage({ viewport: { width: w, height: h } });
    await page.goto(pathToFileURL(join(RESULTS, `choice-${dir}.html`)).href);
    for (const id of ["top-long", "mid-short", "low-long", "low-roll"]) {
      await page.locator(`[data-testid="${id}"] button`).first().click();
      await page.locator("[data-k-pop]").waitFor();
      await page.waitForTimeout(150);
      const g = await page.evaluate((id) => {
        const btn = document.querySelector(`[data-testid="${id}"] button`);
        const pop = document.querySelector("[data-k-pop]");
        const a = btn.getBoundingClientRect(), p = pop.getBoundingClientRect();
        const list = pop.querySelector(".k-pop__list");
        return { a: [a.left, a.top, a.right, a.bottom], p: [p.left, p.top, p.right, p.bottom], vw: innerWidth, vh: innerHeight,
          anchored: btn.getAttribute("data-k-pop-anchor") === pop.getAttribute("data-k-pop"), side: pop.dataset.side,
          rows: list ? list.clientHeight : 0, search: !!pop.querySelector(".k-pop__search"), field: !!pop.querySelector(".k-field") };
      }, id);
      const overlap = g.p[0] < g.a[2] && g.p[2] > g.a[0] && g.p[1] < g.a[3] && g.p[3] > g.a[1];
      assert.ok(!overlap, `${id}: the list covers its field ${JSON.stringify(g)}`);
      assert.ok(g.p[0] >= 0 && g.p[1] >= 0 && g.p[2] <= g.vw + 0.5 && g.p[3] <= g.vh + 0.5, `${id}: the list runs past the screen ${JSON.stringify(g)}`);
      assert.ok(g.anchored, `${id}: the field is not marked as the list's anchor`);
      assert.ok(Math.min(Math.abs(g.p[1] - g.a[3]), Math.abs(g.a[1] - g.p[3])) <= 12, `${id}: the list is not next to its field ${JSON.stringify(g)}`);
      if (id.endsWith("long")) {
        assert.ok(g.search && !g.field, `${id}: the search is a line in the panel, not a second field`);
        assert.ok(g.rows <= 8 * 42 + 16, `${id}: the list shows more than about eight rows (${g.rows}px)`);
      }
      if (id === "low-long") assert.equal(g.side, "above", "a list low on the screen opens above its field");
      await shot(page, `choice-${id}-${w}x${h}-${dir}`);
      await page.keyboard.press("Escape");
      await page.locator("[data-k-pop]").waitFor({ state: "detached" });
    }
    await page.close();
  });
}

for (const [w, h] of SIZES) for (const dir of ["ltr", "rtl"]) {
  test(`long choices scroll and navigate every row (${w}x${h} ${dir})`, async () => {
    const page = await browser.newPage({ viewport: { width: w, height: h }, hasTouch: true });
    await page.goto(pathToFileURL(join(RESULTS, `choice-${dir}.html`)).href);
    const trigger = page.locator('[data-testid="low-long"] button');
    await trigger.click();
    const list = page.locator('.k-pop__list');
    const visible = async (value) => page.locator(`[data-row="${value}"]`).evaluate((e) => {
      const a = e.getBoundingClientRect(), b = e.closest('.k-pop__list').getBoundingClientRect();
      return a.top >= b.top - 1 && a.bottom <= b.bottom + 1;
    });
    await page.waitForTimeout(150);
    assert.ok(await visible('v30'), 'selected row visible on opening');
    assert.equal(await page.locator('[data-row]').count(), 40, 'no result cutoff');
    await page.getByRole('searchbox').press('ArrowDown');
    await page.keyboard.press('Home');
    assert.ok(await visible('v0'));
    await page.keyboard.press('PageDown');
    const middle = await page.locator('[data-row]:focus').getAttribute('data-row');
    assert.notEqual(middle, 'v0');
    assert.ok(await visible(middle));
    await page.keyboard.press('PageUp');
    assert.ok(await visible('v0'));
    await page.keyboard.press('End');
    assert.ok(await visible('v39'));
    await page.keyboard.press('ArrowUp');
    assert.ok(await visible('v38'));
    await page.keyboard.press('Home');
    await list.hover();
    await page.mouse.wheel(0, 2500);
    await page.waitForTimeout(200);
    assert.ok(await visible('v39'), 'wheel reaches last row');
    const beforeTouch = await list.evaluate((e) => e.scrollTop);
    const box = await list.boundingBox();
    const cdp = await page.context().newCDPSession(page);
    const x = box.x + box.width / 2, y = box.y + 30;
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
    for (let d = 20; d <= 140; d += 20) {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y: y + d }] });
      await page.waitForTimeout(20);
    }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await page.waitForTimeout(150);
    assert.ok(await list.evaluate((e) => e.scrollTop) < beforeTouch, 'touch moves the list');
    await cdp.detach();
    await page.getByRole('searchbox').fill('Industry 40');
    assert.equal(await page.locator('[data-row]').count(), 1);
    await page.locator('[data-row="v39"]').click();
    await trigger.click();
    await page.waitForTimeout(150);
    assert.ok(await visible('v39'), 'new selected row restored');
    await page.close();
  });
}

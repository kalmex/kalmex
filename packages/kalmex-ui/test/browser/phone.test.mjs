// Phone, 390px wide: no sideways scrolling, every button at least 44px. (Emulated phone in Chrome.)
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { launch, openDemo } from "./helpers.mjs";

let browser, page;
before(async () => {
  browser = await launch();
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  ({ page } = await openDemo(browser, { context }));
});
after(async () => { await browser.close(); });

test("no sideways scrolling", async () => {
  const r = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, bw: document.body.scrollWidth }));
  assert.ok(r.sw <= r.cw, `page ${r.sw} > ${r.cw}`);
  await page.evaluate(() => scrollBy(500, 0));
  assert.equal(await page.evaluate(() => scrollX), 0);
});

test("every button is at least 44px by 44px", async () => {
  const small = await page.evaluate(() => [...document.querySelectorAll("button, [role=button], a[href], input")]
    .filter((b) => b.offsetParent !== null)
    .map((b) => { const r = b.getBoundingClientRect(); return { name: b.getAttribute("aria-label") || b.textContent.trim() || b.className, w: r.width, h: r.height }; })
    .filter((b) => b.w < 44 || b.h < 44));
  assert.deepEqual(small, []);
});

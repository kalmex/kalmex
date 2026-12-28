// Go / no-go 3. Phone: at 390px wide the windows stack in one column, scroll inside, no sideways
// scrolling, every button at least 44px. (Emulated phone in Chrome; a real phone is still pending.)
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { launch, openDemo, shot } from "./helpers.mjs";

let browser, page;
before(async () => {
  browser = await launch();
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  ({ page } = await openDemo(browser, { context }));
});
after(async () => { await browser.close(); });

test("windows stack in one column, in reading order", async () => {
  assert.equal(await page.evaluate(() => window.__kalmex.deck.stacked), true);
  const boxes = await page.evaluate(() => [...document.querySelectorAll("#deck > .k-win")].map((w) => {
    const r = w.getBoundingClientRect();
    return { id: w.dataset.kId, x: Math.round(r.left), w: Math.round(r.width), top: r.top, bottom: r.bottom };
  }));
  assert.equal(boxes.length, 7);
  assert.equal(new Set(boxes.map((b) => b.x)).size, 1, "same left edge");
  assert.equal(new Set(boxes.map((b) => b.w)).size, 1, "same width");
  for (let i = 1; i < boxes.length; i++) assert.ok(boxes[i].top >= boxes[i - 1].bottom, "one under the other");
  assert.deepEqual(boxes.map((b) => b.id), ["money", "needs", "leads", "today", "insight", "loops", "inbox"]);
  await page.locator("#deck").scrollIntoViewIfNeeded();
  await shot(page, "t3-phone-deck");
  await shot(page, "t3-phone-full", { fullPage: true });
});

test("no sideways scrolling", async () => {
  const r = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, bw: document.body.scrollWidth }));
  assert.ok(r.sw <= r.cw, `page ${r.sw} > ${r.cw}`);
  await page.evaluate(() => scrollBy(500, 0));
  assert.equal(await page.evaluate(() => scrollX), 0);
});

test("a long window scrolls inside itself", async () => {
  const r = await page.evaluate(() => {
    const body = document.querySelector('[data-k-id="today"] .k-win__body');
    for (let i = 0; i < 8; i++) body.insertAdjacentHTML("beforeend", '<div class="k-row"><b>Extra item</b><span class="k-meta">later</span></div>');
    const cs = getComputedStyle(body);
    return { max: cs.maxHeight, overflow: cs.overflowY, sh: body.scrollHeight, ch: body.clientHeight };
  });
  assert.equal(r.max, "260px", "260px at normal text size");
  assert.equal(r.overflow, "auto");
  assert.ok(r.sh > r.ch, "content taller than the window scrolls inside");
});

test("every button is at least 44px by 44px", async () => {
  const small = await page.evaluate(() => [...document.querySelectorAll("button, [role=button], a[href], input")]
    .filter((b) => b.offsetParent !== null)
    .map((b) => { const r = b.getBoundingClientRect(); return { name: b.getAttribute("aria-label") || b.textContent.trim() || b.className, w: r.width, h: r.height }; })
    .filter((b) => b.w < 44 || b.h < 44));
  assert.deepEqual(small, []);
});

test("windows cannot be dragged on the phone, but still open their center", async () => {
  const bar = await page.locator('[data-k-id="leads"] .k-win__bar').boundingBox();
  await page.touchscreen.tap(bar.x + bar.width / 2, bar.y + bar.height / 2);
  const tab = await page.getAttribute('[data-k-id="leads"] .k-win__handle', "tabindex");
  assert.equal(tab, "-1", "the move handle leaves the tab order when stacked");
  const open = page.locator('[data-k-id="leads"] [data-k-open]');
  await open.tap();
  await page.waitForFunction(() => location.hash === "#center=leads");
});

// Right to left: the layout mirrors correctly, cut corners included.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { launch, openDemo, turn, shot } from "./helpers.mjs";

let browser, page;
before(async () => {
  browser = await launch();
  ({ page } = await openDemo(browser, { viewport: { width: 1280, height: 1000 } }));
  await turn(page);
});
after(async () => { await browser.close(); });

const firstPoint = (d) => d.match(/^M([\d.]+),([\d.]+)/).slice(1).map(Number);

test("the page turns right to left", async () => {
  assert.equal(await page.getAttribute("html", "dir"), "rtl");
  await shot(page, "right-to-left");
});

test("cut corners mirror to top-right and bottom-left, with their floating pieces", async () => {
  const r = await page.evaluate(() => {
    const w = document.querySelector('[data-k-id="first"]');
    const d = w.querySelector(":scope > svg.k-fr path.k-edge").getAttribute("d");
    const pieces = [...w.querySelectorAll(":scope > svg.k-fr .k-piece")].map((g) => g.style.transformOrigin);
    return { d, pieces, w: w.offsetWidth, h: w.offsetHeight, clip: w.querySelector(":scope > .k-in").style.clipPath };
  });
  const [x, y] = firstPoint(r.d);
  assert.ok(x > r.w - 40 && y < 5, `outline starts at the top-right cut (${x},${y})`);
  assert.deepEqual(r.pieces, [`${r.w}px 0px`, `0px ${r.h}px`]);
  const nums = (t) => (t.match(/-?[\d.]+/g) || []).slice(0, 8).map((n) => Math.round(parseFloat(n)));
  assert.deepEqual(nums(r.clip), nums(r.d), "the glass is clipped to the same mirrored shape");
});

test("the title bar mirrors: the title at the start (right), its button at the end (left)", async () => {
  const r = await page.evaluate(() => {
    const at = (s) => document.querySelector(`[data-k-id="first"] ${s}`).getBoundingClientRect();
    return { label: at(".k-label"), more: at("[data-k-more]") };
  });
  assert.ok(r.label.left > r.more.left);
});

test("arrow icons point the reading way", async () => {
  const t = await page.evaluate(() => getComputedStyle(document.querySelector("#next .k-ico--arrow")).transform);
  assert.notEqual(t, "none");
});

test("switching back to left to right restores everything", async () => {
  await turn(page);
  const d = await page.evaluate(() => document.querySelector('[data-k-id="first"] > svg.k-fr path.k-edge').getAttribute("d"));
  const [x] = firstPoint(d);
  assert.ok(x < 40, "outline starts at the top-left cut again");
});

// Go / no-go 5. Right to left: the layout mirrors correctly, cut corners included.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { launch, openDemo, layoutOf, noOverlap, shot } from "./helpers.mjs";

let browser, page;
before(async () => {
  browser = await launch();
  ({ page } = await openDemo(browser, { viewport: { width: 1280, height: 1000 } }));
  await page.evaluate(() => window.__kalmex.kit.setPrefs({ dir: "rtl" }));
  await page.waitForTimeout(500);
});
after(async () => { await browser.close(); });

const firstPoint = (d) => d.match(/^M([\d.]+),([\d.]+)/).slice(1).map(Number);

test("the page turns right to left", async () => {
  assert.equal(await page.getAttribute("html", "dir"), "rtl");
  await page.locator("#deck").scrollIntoViewIfNeeded();
  await shot(page, "t5-rtl-deck");
});

test("the grid mirrors: the first column is on the right", async () => {
  const r = await page.evaluate(() => {
    const deck = document.querySelector("#deck").getBoundingClientRect();
    const m = document.querySelector('[data-k-id="money"]').getBoundingClientRect();
    const l = document.querySelector('[data-k-id="leads"]').getBoundingClientRect();
    return { deckRight: deck.right, deckLeft: deck.left, moneyRight: m.right, leadsLeft: l.left };
  });
  assert.ok(Math.abs(r.moneyRight - r.deckRight) < 2, "column 1 sits at the right edge");
  assert.ok(Math.abs(r.leadsLeft - r.deckLeft) < 2, "the last column sits at the left edge");
});

test("cut corners mirror to top-right and bottom-left, with their floating pieces", async () => {
  const r = await page.evaluate(() => {
    const w = document.querySelector('[data-k-id="today"]'); // a large window, so it carries floating corners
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

test("title bar mirrors: title at the start (right), More and Open at the end (left), resize grip bottom-left", async () => {
  const r = await page.evaluate(() => {
    const w = document.querySelector('[data-k-id="money"]');
    const b = (s) => w.querySelector(s).getBoundingClientRect();
    return { label: b(".k-label"), open: b("[data-k-open]"), grip: b(".k-win__grip"), win: w.getBoundingClientRect() };
  });
  assert.ok(r.label.left > r.open.left, "the title is right of the buttons");
  assert.ok(Math.abs(r.grip.left - r.win.left) < 2, "the grip is at the bottom-left");
});

test("dragging and keyboard arrows follow the mirrored direction", async () => {
  await page.locator('[data-k-id="money"] .k-win__handle').focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("ArrowLeft");
  await page.keyboard.press("Enter");
  const money = (await layoutOf(page)).find((o) => o.id === "money");
  assert.equal(money.x, 1, "left arrow moves toward the end of the row in right to left");
  assert.ok(noOverlap(await layoutOf(page)));
  await page.evaluate(() => window.__kalmex.deck.reset());
});

test("arrow icons point the reading way", async () => {
  const t = await page.evaluate(() => getComputedStyle(document.querySelector("[data-k-open] .k-ico--arrow")).transform);
  assert.notEqual(t, "none");
});

test("switching back to left to right restores everything", async () => {
  await page.evaluate(() => window.__kalmex.kit.setPrefs({ dir: "auto" }));
  await page.waitForTimeout(300);
  const d = await page.evaluate(() => document.querySelector('[data-k-id="money"] > svg.k-fr path.k-edge').getAttribute("d"));
  const [x] = firstPoint(d);
  assert.ok(x < 40, "outline starts at the top-left cut again");
});

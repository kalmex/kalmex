// Go / no-go 2. Windows: on the 7-window test screen, drag, resize, reload, reset and click each window.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { launch, openDemo, layoutOf, noOverlap, shot } from "./helpers.mjs";

const DEFAULT = {
  money: [0, 0, 5, 2], needs: [5, 0, 4, 2], leads: [9, 0, 3, 2], today: [0, 2, 5, 4],
  insight: [5, 2, 7, 2], loops: [5, 4, 4, 2], inbox: [9, 4, 3, 2]
};
const asMap = (L) => Object.fromEntries(L.map((o) => [o.id, [o.x, o.y, o.w, o.h]]));

let browser, page;
before(async () => {
  browser = await launch();
  ({ page } = await openDemo(browser, { viewport: { width: 1280, height: 1000 } }));
});
after(async () => { await browser.close(); });

async function box(sel) {
  const el = page.locator(sel).first();
  await el.scrollIntoViewIfNeeded();
  return el.boundingBox();
}
async function cell() {
  return page.evaluate(() => {
    const d = document.querySelector("#deck");
    const cs = getComputedStyle(d);
    const gap = parseFloat(cs.getPropertyValue("--k-deck-gap"));
    const row = parseFloat(cs.getPropertyValue("--k-deck-row")) * parseFloat(getComputedStyle(document.documentElement).fontSize);
    return { cw: (d.clientWidth - gap * 11) / 12 + gap, rh: row + gap };
  });
}

test("the test screen has 7 windows in the default layout", async () => {
  assert.equal(await page.locator("#deck > .k-win").count(), 7);
  assert.deepEqual(asMap(await layoutOf(page)), DEFAULT);
  await shot(page, "t2-default", { fullPage: true });
});

test("drag: a window snaps to the grid, the others make room, nothing overlaps", async () => {
  const { cw, rh } = await cell();
  const b = await box('[data-k-id="inbox"] .k-win__bar');
  const sx = b.x + 40, sy = b.y + b.height / 2;
  await page.mouse.move(sx, sy);
  await page.mouse.down();
  await page.mouse.move(sx - cw * 4.5, sy - rh * 2.2, { steps: 12 });
  assert.equal(await page.locator(".k-deck__ghost.is-on").count(), 1, "the ghost cell shows where it will land");
  await shot(page, "t2-dragging");
  await page.mouse.move(sx - cw * 9.2, sy - rh * 4.3, { steps: 12 });
  await page.mouse.up();
  await page.waitForTimeout(400);
  const L = await layoutOf(page);
  const inbox = L.find((o) => o.id === "inbox");
  assert.deepEqual([inbox.x, inbox.y], [0, 0], "snapped to the top-left cell");
  assert.ok(noOverlap(L), "no overlaps");
  // what is drawn matches the grid
  const drawn = await page.evaluate(() => [...document.querySelectorAll("#deck > .k-win")].map((w) => [w.dataset.kId, w.offsetLeft, w.offsetTop]));
  assert.ok(drawn.find(([id]) => id === "inbox")[1] < 2);
  await shot(page, "t2-after-drag");
});

test("resize: pulling the lower corner snaps the size to whole cells", async () => {
  const { cw, rh } = await cell();
  const before = (await layoutOf(page)).find((o) => o.id === "today");
  const g = await box('[data-k-id="today"] .k-win__grip');
  await page.mouse.move(g.x + 11, g.y + 11);
  await page.mouse.down();
  await page.mouse.move(g.x + 11 + cw * 1.1, g.y + 11 + rh * 1.2, { steps: 10 });
  await page.mouse.up();
  await page.waitForTimeout(400);
  const L = await layoutOf(page);
  const today = L.find((o) => o.id === "today");
  assert.equal(today.w, before.w + 1);
  assert.equal(today.h, before.h + 1);
  assert.ok(noOverlap(L));
});

test("a window dropped into empty space lands where it will stay: the same before and after a reload", async () => {
  const { rh } = await cell();
  const b = await box('[data-k-id="inbox"] .k-win__bar');
  await page.mouse.move(b.x + 40, b.y + b.height / 2);
  await page.mouse.down();
  await page.mouse.move(b.x + 40, b.y + b.height / 2 + rh * 4, { steps: 12 });
  const ghost = await page.evaluate(() => { const g = document.querySelector(".k-deck__ghost").getBoundingClientRect(); return [Math.round(g.left), Math.round(g.top)]; });
  await page.mouse.up();
  await page.waitForTimeout(500);
  const drawn = () => page.evaluate(() => [...document.querySelectorAll("#deck > .k-win")].map((w) => [w.dataset.kId, w.offsetLeft, w.offsetTop, w.offsetWidth, w.offsetHeight].join()).sort().join("|"));
  const placedAt = await page.evaluate(() => { const r = document.querySelector('[data-k-id="inbox"]').getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top)]; });
  assert.deepEqual(placedAt, ghost, "it lands exactly where the ghost showed");
  const before = { layout: asMap(await layoutOf(page)), drawn: await drawn() };
  await page.reload();
  await page.waitForFunction(() => window.__kalmex && document.querySelectorAll("#deck > .k-win > svg.k-fr").length === 7);
  await page.waitForTimeout(400);
  assert.deepEqual(asMap(await layoutOf(page)), before.layout);
  assert.equal(await drawn(), before.drawn);
});

test("the layout is saved per person and survives a reload", async () => {
  const L = await layoutOf(page);
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem("kalmex:layout:v1:home:demo")));
  assert.deepEqual(asMap(saved), asMap(L));
  await page.reload();
  await page.waitForFunction(() => window.__kalmex && document.querySelectorAll("#deck > .k-win > svg.k-fr").length === 7);
  assert.deepEqual(asMap(await layoutOf(page)), asMap(L));
});

test("keyboard: Enter picks a window up, arrows move and resize it, Enter drops it", async () => {
  await page.locator('[data-k-id="money"] .k-win__handle').focus();
  const start = (await layoutOf(page)).find((o) => o.id === "money");
  await page.keyboard.press("Enter");
  assert.equal(await page.getAttribute('[data-k-id="money"] .k-win__handle', "aria-pressed"), "true");
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Shift+ArrowDown");
  const live = await page.locator("#deck .k-sr[aria-live]").textContent({ timeout: 2000 });
  await page.keyboard.press("Enter");
  const L = await layoutOf(page);
  const money = L.find((o) => o.id === "money");
  assert.equal(money.x, Math.min(start.x + 1, 12 - start.w));
  assert.equal(money.h, start.h + 1);
  assert.ok(noOverlap(L));
  assert.equal(await page.evaluate(() => document.activeElement.closest(".k-win")?.dataset.kId), "money", "focus stays on the window");
  assert.ok(live !== null);
  // Escape puts it back
  await page.keyboard.press("Enter");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Escape");
  assert.deepEqual((await layoutOf(page)).find((o) => o.id === "money"), money);
});

test("one reset restores the default layout and forgets the saved one", async () => {
  await page.locator("#reset").click();
  await page.waitForTimeout(400);
  assert.deepEqual(asMap(await layoutOf(page)), DEFAULT);
  assert.equal(await page.evaluate(() => localStorage.getItem("kalmex:layout:v1:home:demo")), null);
  await page.reload();
  await page.waitForFunction(() => window.__kalmex && document.querySelectorAll("#deck > .k-win > svg.k-fr").length === 7);
  assert.deepEqual(asMap(await layoutOf(page)), DEFAULT);
});

test("every window opens its own center (click on the window and on Open)", async () => {
  const centers = await page.evaluate(() => window.__kalmex.WINDOWS.map((w) => [w.id, w.center]));
  for (const [i, [id, center]] of centers.entries()) {
    const target = i % 2 ? `[data-k-id="${id}"] [data-k-open]` : `[data-k-id="${id}"] .k-win__body`;
    const el = page.locator(target).first();
    await el.scrollIntoViewIfNeeded();
    const b = await el.boundingBox();
    await page.mouse.click(b.x + Math.min(30, b.width / 2), b.y + Math.min(20, b.height / 2));
    // The hash changes before its event handler renders the destination. Wait for
    // that rendered route, so a faster frame does not expose the previous title.
    await page.waitForFunction(([cid, title]) => location.hash === "#center=" + cid
      && document.querySelector("#center-title").textContent === title
      && document.querySelector("#home").hidden, [id, center], { timeout: 4000 });
    assert.equal(await page.locator("#center-title").textContent(), center);
    assert.equal(await page.locator("#home").isHidden(), true);
    if (i === 0) await shot(page, "t2-center");
    await page.locator("#back").click();
    await page.waitForFunction(() => (!location.hash || location.hash === "#")
      && !document.querySelector("#home").hidden);
    await page.waitForTimeout(1500); // the window comes back after its vanish
  }
});

test("More shows the text behind the window and says so to screen readers", async () => {
  const more = page.locator('[data-k-id="money"] [data-k-more]');
  await more.click();
  assert.equal(await more.getAttribute("aria-expanded"), "true");
  assert.equal(await page.locator("#k-win-money-more").isVisible(), true);
  await more.click();
  assert.equal(await more.getAttribute("aria-expanded"), "false");
});

test("the ground behind a window's buttons follows the scroll place in every mode; a short window has none", async () => {
  const { page } = await openDemo(browser, {});
  const seen = await page.evaluate(async () => {
    const box = document.createElement("div");
    box.className = "k-layer";
    const win = (id, lines) => `<section class="k k-win" id="${id}" style="width:360px"><div class="k-in" style="max-height:260px;display:flex;flex-direction:column"><div class="k-win__body" style="overflow:auto;flex:1;min-height:0"><p>${"line<br>".repeat(lines)}</p><div class="k-actions"><button class="k k-btn"><span class="k-in">Save</span></button></div></div></div></section>`;
    box.innerHTML = win("ground-short", 2) + win("ground-long", 40);
    document.body.appendChild(box);
    const root = document.documentElement, wait = () => new Promise((done) => setTimeout(done, 150)), out = {};
    for (const [motion, waves] of [["", ""], ["reduce", ""], ["", "unavailable-software"], ["reduce", "unavailable-software"]]) {
      motion ? root.setAttribute("data-k-motion", motion) : root.removeAttribute("data-k-motion");
      waves ? root.setAttribute("data-k-waves", waves) : root.removeAttribute("data-k-waves");
      for (const id of ["ground-short", "ground-long"]) {
        const row = document.querySelector(`#${id} .k-actions`), body = row.closest(".k-win__body"), said = [];
        for (const top of [0, 99999]) { body.scrollTop = top; await wait(); said.push(getComputedStyle(row).backgroundImage === "none" ? "clear" : "ground"); }
        out[`${motion}|${waves}|${id}`] = said.join(" ");
      }
    }
    return out;
  });
  for (const [key, said] of Object.entries(seen)) assert.equal(said, key.endsWith("short") ? "clear clear" : "ground clear", key);
  await page.context().close();
});

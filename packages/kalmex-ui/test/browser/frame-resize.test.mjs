import test, { after } from "node:test";
import assert from "node:assert/strict";
import { launch, openDemo } from "./helpers.mjs";

const browser = await launch();
after(() => browser.close());
test("a new control is framed once; a real resize and explicit refresh still redraw", async () => {
  const { page } = await openDemo(browser, { reducedMotion: "reduce" });
  await page.evaluate(() => {
    window.frameDraws = 0;
    window.KalmexUI.onFrameDrawn((el) => { if (el.id === "resize-probe") window.frameDraws++; });
    const button = document.createElement("button");
    button.id = "resize-probe";
    button.className = "k k-btn";
    button.style.cssText = "width:160px;height:40px";
    button.innerHTML = '<span class="k-in">Probe</span>';
    document.body.appendChild(button);
  });
  await page.waitForFunction(() => window.frameDraws >= 1);
  const settle = () => page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
  await settle();
  assert.equal(await page.evaluate(() => window.frameDraws), 1);
  await page.evaluate(() => { document.getElementById("resize-probe").style.width = "180px"; });
  await page.waitForFunction(() => window.frameDraws === 2);
  await settle();
  assert.equal(await page.evaluate(() => window.frameDraws), 2);
  await page.evaluate(() => window.KalmexUI.refreshFrames());
  await settle();
  assert.equal(await page.evaluate(() => window.frameDraws), 3);
  await page.context().close();
});

for (const motion of ["reduce", "no-preference"]) test(`many controls that appear together cost a few page layouts, not one each (motion: ${motion})`, async () => {
  const { page } = await openDemo(browser, { reducedMotion: motion });
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Performance.enable");
  const layouts = async () => (await cdp.send("Performance.getMetrics")).metrics.find((m) => m.name === "LayoutCount").value;
  const settle = () => page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
  await settle();
  const before = await layouts();
  await page.evaluate(() => {
    const form = document.createElement("div");
    form.id = "many-probe";
    form.innerHTML = Array.from({ length: 80 }, (_, i) => `<button class="k k-btn" style="width:${140 + i}px;height:40px"><span class="k-in">Probe</span></button>`).join("");
    document.body.appendChild(form);
  });
  await page.waitForFunction(() => document.querySelectorAll("#many-probe svg.k-fr path.k-edge").length >= 80);
  await settle();
  const cost = await layouts() - before;
  assert.ok(cost < 20, `80 controls cost ${cost} page layouts`);
  // every one is drawn at its own size
  assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll("#many-probe > .k")].map((el) => el.querySelector(":scope > svg.k-fr").getAttribute("viewBox"))),
    Array.from({ length: 80 }, (_, i) => `0 0 ${140 + i} 40`));
  await page.context().close();
});

test("software frames retain shape, focus and actions without decorative light layers", async () => {
  const { page } = await openDemo(browser, { reducedMotion: "reduce" });
  await page.evaluate(() => {
    document.documentElement.setAttribute("data-k-waves", "unavailable-software");
    const button = document.createElement("button");
    button.id = "software-probe";
    button.className = "k k-btn";
    button.style.cssText = "position:fixed;top:8px;left:8px;width:160px;height:40px;z-index:9999";
    button.innerHTML = '<span class="k-in">Software action</span>';
    button.onclick = () => window.KalmexUI.fire(button, () => { window.softwareAction = true; });
    document.body.appendChild(button);
  });
  const button = page.locator("#software-probe");
  await button.locator("svg.k-fr path.k-edge").first().waitFor();
  assert.equal(await button.locator("filter, svg.k-bl, .k-spot").count(), 0);
  assert.match(await button.locator(".k-in").evaluate((el) => el.style.clipPath), /^path\(/);
  await button.focus();
  assert.equal(await button.evaluate((el) => document.activeElement === el), true);
  await button.press("Enter");
  assert.equal(await page.evaluate(() => window.softwareAction), true);
  await page.context().close();
});

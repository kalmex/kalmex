// Speed: at least 50 frames a second while scrolling with the waves running (45 with the processor slowed 4 times, as
// in a slower laptop or a phone), and with reduced motion nothing is drawn again. Each check takes the median of 3 runs,
// on this machine's graphics card.
import test, { after } from "node:test";
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { launch, openDemo, RESULTS } from "./helpers.mjs";

const browser = await launch();
const report = [];
after(async () => {
  writeFileSync(join(RESULTS, "speed.txt"), report.join("\n") + "\n");
  await browser.close();
});

/** Every drawing of the waves is counted from the page's start. */
async function open(options) {
  const context = await browser.newContext({ deviceScaleFactor: 1, reducedMotion: "no-preference", ...options });
  await context.addInitScript(() => {
    window.waveFrames = 0;
    const draw = WebGLRenderingContext.prototype.drawArrays;
    WebGLRenderingContext.prototype.drawArrays = function (...args) { window.waveFrames++; return draw.apply(this, args); };
  });
  return openDemo(browser, { context });
}
const waves = (page) => page.evaluate(() => window.waveFrames);

/** Frames a second while the page scrolls down and up for 5 seconds; the median of 3 runs. */
async function measure(page, label) {
  const runs = [];
  for (let i = 0; i < 3; i++) {
    runs.push(await page.evaluate(() => new Promise((done) => {
      const start = performance.now(), end = document.documentElement.scrollHeight - innerHeight;
      let frames = 0;
      const step = (now) => {
        frames++;
        const t = now - start;
        scrollTo(0, end * Math.abs(((t / 2500) % 2) - 1));
        if (t < 5000) requestAnimationFrame(step); else done(Math.round(frames / t * 10000) / 10);
      };
      requestAnimationFrame(step);
    })));
  }
  const fps = [...runs].sort((a, b) => a - b)[1];
  report.push(`${label}: median ${fps} fps (runs ${runs.join(", ")})`);
  return fps;
}

test("scrolling with the waves running: 50 frames a second or more", async () => {
  const { page } = await open({ viewport: { width: 1440, height: 900 } });
  const before = await waves(page);
  const fps = await measure(page, "desktop 1440x900");
  assert.ok(await waves(page) - before > 200, "the waves kept drawing during the measurement");
  assert.ok(fps >= 50, `${fps} fps`);
  await page.context().close();
});

for (const [label, options] of [["desktop 1440x900", { viewport: { width: 1440, height: 900 } }],
  ["phone 390x844 at 3x density", { viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true }]]) {
  test(`${label} with the processor slowed 4 times: 45 frames a second or more`, async () => {
    const { page } = await open(options);
    const cdp = await page.context().newCDPSession(page);
    await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
    const fps = await measure(page, `${label}, processor slowed 4 times`);
    assert.ok(fps >= 45, `${fps} fps`);
    await page.context().close();
  });
}

test("reduced motion draws one still frame of the background and stops the travelling lights, until it is turned off", async () => {
  const { page } = await open({ viewport: { width: 1280, height: 900 }, reducedMotion: "reduce" });
  assert.equal(await page.getAttribute("html", "data-k-motion"), "reduce");
  const lights = () => page.evaluate(() => [...document.querySelectorAll(".k-win radialGradient")].map((g) => g.getAttribute("cx")).join());
  const [drawn, at] = [await waves(page), await lights()];
  assert.ok(drawn >= 1, "a still frame is drawn so the stage keeps its look");
  await page.waitForTimeout(1500);
  assert.equal(await waves(page), drawn, "no new frames while paused");
  assert.equal(await lights(), at, "the edge lights stand still");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.waitForTimeout(600);
  assert.ok(await waves(page) > drawn + 3, "the waves move again");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.waitForTimeout(200);
  const stopped = await waves(page);
  await page.waitForTimeout(600);
  assert.equal(await waves(page), stopped);
  await page.context().close();
});

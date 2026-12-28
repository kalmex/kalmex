// Go / no-go 4. Speed: at least 50 frames a second while scrolling with the live, visible waves running;
// the background pauses when reduced motion is on. Each check takes the median of several runs.
// The two extra checks slow the processor 4 times (a slower laptop, a phone-class processor) and use a
// 45 fps floor; the go / no-go check itself keeps 50. Measured on this machine's graphics card; a real
// phone is still to be measured.
import test, { after } from "node:test";
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { execSync } from "node:child_process";
import { join } from "node:path";
import { launch, openDemo, RESULTS } from "./helpers.mjs";

const browser = await launch();
after(async () => {
  writeFileSync(join(RESULTS, "speed.txt"), report.join("\n") + "\n");
  await browser.close();
});
const report = [];

function load() {
  try { return execSync('powershell -NoProfile -Command "(Get-CimInstance Win32_Processor).LoadPercentage"', { timeout: 15000 }).toString().trim() + "%"; } catch { return "unknown"; }
}

/** Median of several runs of page scrolling (down and up) while counting frames. */
async function measure(page, label, { runs = 3, duration = 5000, bodies = false } = {}) {
  const renderer = await page.evaluate(() => {
    const gl = document.createElement("canvas").getContext("webgl");
    const d = gl && gl.getExtension("WEBGL_debug_renderer_info");
    return d ? gl.getParameter(d.UNMASKED_RENDERER_WEBGL).slice(0, 60) : "unknown";
  });
  const got = [];
  for (let i = 0; i < runs; i++) {
    await page.evaluate(() => scrollTo(0, 0));
    await page.waitForTimeout(400);
    const targets = bodies ? "[...document.querySelectorAll('#deck .k-win__body')]" : "[]";
    got.push(await page.evaluate(`window.KalmexUI.measureFrames({ duration: ${duration}, scroll: true, scrollTargets: ${targets} })`));
  }
  const sorted = [...got].sort((a, b) => a.fps - b.fps);
  const med = sorted[Math.floor(sorted.length / 2)];
  report.push(`${label}: median ${med.fps} fps (runs ${got.map((r) => r.fps).join(", ")}), p95 ${med.p95Ms} ms, processor load ${load()} [${renderer}]`);
  return med;
}

const wavesVisible = (page) => page.evaluate(() => {
  const c = document.querySelector("canvas.k-waves");
  const cs = getComputedStyle(c);
  return cs.display !== "none" && cs.visibility !== "hidden" && +cs.opacity > 0 && window.__kalmex.kit.waves.isRunning();
});

test("scrolling with the visible waves running: 50 frames a second or more (median of 3 runs)", async () => {
  const { page } = await openDemo(browser, { viewport: { width: 1440, height: 900 } });
  assert.equal(await wavesVisible(page), true, "the waves are running");
  const w0 = await page.evaluate(() => window.__kalmex.kit.waves.stats().frames);
  const r = await measure(page, "desktop 1440x900, waves visible, page and window bodies scrolling", { bodies: true });
  const w1 = await page.evaluate(() => window.__kalmex.kit.waves.stats().frames);
  assert.ok(w1 - w0 > 200, "the waves kept drawing during the measurement");
  assert.ok(r.fps >= 50, `${r.fps} fps`);
  await page.context().close();
});

test("processor slowed 4 times (a slower laptop): 45 frames a second or more (median of 3 runs)", async () => {
  const { page } = await openDemo(browser, { viewport: { width: 1440, height: 900 } });
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
  const r = await measure(page, "desktop 1440x900, processor slowed 4x");
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 1 });
  assert.ok(r.fps >= 45, `${r.fps} fps`);
  await page.context().close();
});

test("phone size with the processor slowed 4 times: 45 frames a second or more (median of 3 runs)", async () => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true });
  const { page } = await openDemo(browser, { context });
  const cdp = await context.newCDPSession(page);
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
  const r = await measure(page, "phone 390x844 at 3x density, processor slowed 4x");
  report.push("(measured on this desktop's graphics card; a real phone is still to be measured)");
  assert.ok(r.fps >= 45, `${r.fps} fps`);
  await context.close();
});

test("reduced motion pauses the background (one still frame) and stops the travelling lights", async () => {
  const { page } = await openDemo(browser, { reducedMotion: "reduce" });
  assert.equal(await page.getAttribute("html", "data-k-motion"), "reduce");
  const a = await page.evaluate(() => ({ running: window.__kalmex.kit.waves.isRunning(), frames: window.__kalmex.kit.waves.stats().frames }));
  const lights = () => page.evaluate(() => [...document.querySelectorAll("#deck > .k-win")].map((w) => w.querySelector("radialGradient").getAttribute("cx")).join());
  const l0 = await lights();
  await page.waitForTimeout(1500);
  const b = await page.evaluate(() => window.__kalmex.kit.waves.stats().frames);
  assert.equal(a.running, false);
  assert.ok(a.frames >= 1, "a still frame is drawn so the stage keeps its look");
  assert.equal(b, a.frames, "no new frames while paused");
  assert.equal(await lights(), l0, "the edge lights stand still");
  await page.evaluate(() => window.__kalmex.kit.setPrefs({ motion: "full" }));
  assert.equal(await page.evaluate(() => window.__kalmex.kit.waves.isRunning()), true);
  await page.evaluate(() => window.__kalmex.kit.setPrefs({ motion: "reduce" }));
  assert.equal(await page.evaluate(() => window.__kalmex.kit.waves.isRunning()), false);
  report.push("reduced motion: waves paused after one still frame, edge lights still; the person's own setting pauses and resumes them");
  await page.context().close();
});

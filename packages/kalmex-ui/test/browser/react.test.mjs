// The React parts, compiled with esbuild (dev tool) and run in Chrome: frames drawn, no warnings, words passed on, the
// notice, and a main action that shows a brief press and stays in view.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { launch, PKG, RESULTS, shot } from "./helpers.mjs";

let browser, page;
const errors = [];

before(async () => {
  await build({
    entryPoints: [join(PKG, "test", "browser", "react-app.jsx")],
    bundle: true, format: "iife", outfile: join(RESULTS, "react-app.js"),
    jsx: "automatic", define: { "process.env.NODE_ENV": '"development"' }, logLevel: "error"
  });
  const src = pathToFileURL(join(PKG, "src")).href;
  writeFileSync(join(RESULTS, "react.html"), `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kalmex kit in React</title><link rel="stylesheet" href="${src}/tokens.css"><link rel="stylesheet" href="${src}/kit.css"></head>
<body class="k-stage"><div id="root"></div><script src="react-app.js"></script></body></html>`);
  browser = await launch();
  page = await browser.newPage({ viewport: { width: 1280, height: 1000 } });
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error" || m.type() === "warning") errors.push(m.text()); });
  await page.goto(pathToFileURL(join(RESULTS, "react.html")).href);
  await page.waitForFunction(() => document.querySelectorAll(".k-win > svg.k-fr").length === 2);
  await page.waitForTimeout(400);
});
after(async () => { await browser.close(); });

test("every part is framed, no errors or warnings (StrictMode)", async () => {
  const r = await page.evaluate(() => ({
    framed: document.querySelectorAll(".k > svg.k-fr").length,
    parts: document.querySelectorAll(".k").length,
    waves: !!document.querySelector("canvas.k-waves"),
    toasts: document.querySelectorAll(".k-toast").length
  }));
  assert.equal(r.framed, r.parts);
  assert.ok(r.waves);
  assert.equal(r.toasts, 1, "StrictMode mounts the kit once in the end");
  assert.deepEqual(errors, []);
  await shot(page, "react-screen", { fullPage: true });
});

test("Field passes form behavior (autocomplete, enter key) and never a class name", async () => {
  const f = await page.evaluate(() => {
    const input = document.querySelector('input[aria-label="Ask Kalmex"]');
    return { auto: input.getAttribute("autocomplete"), enter: input.getAttribute("enterkeyhint"), cls: input.className };
  });
  assert.deepEqual(f, { auto: "off", enter: "send", cls: "" });
});

test("a window's More opens its note and says so", async () => {
  const more = page.locator('[data-k-id="tasks"] [data-k-more]');
  await more.click();
  assert.equal(await more.getAttribute("aria-expanded"), "true");
  assert.equal(await page.locator("#k-win-tasks-more").isVisible(), true);
  await page.waitForTimeout(200);
  await more.click();
  assert.equal(await more.getAttribute("aria-expanded"), "false");
});

test("a notice shows and is heard", async () => {
  await page.getByRole("button", { name: "Notice" }).click();
  await page.waitForSelector(".k-toast.is-on");
  const notice = page.locator(".k-toast");
  assert.equal(await notice.textContent(), "Saved");
  assert.equal(await notice.getAttribute("aria-live"), "polite");
});

test("the main action: a brief press, the action at once, the button stays in view", async () => {
  const main = page.locator(".k-btn--main");
  const before = await main.boundingBox();
  await main.click();
  await page.waitForFunction(() => window.sent === 1, null, { timeout: 1000 });
  for (const wait of [0, 60, 300]) {
    await page.waitForTimeout(wait);
    const seen = await main.evaluate((el) => {
      let o = 1;
      for (let n = el; n; n = n.parentElement) o *= +getComputedStyle(n).opacity;
      return { o, inner: +getComputedStyle(el.querySelector(".k-in")).opacity, hidden: getComputedStyle(el).visibility };
    });
    assert.ok(seen.o > 0.9 && seen.inner > 0.9 && seen.hidden === "visible", JSON.stringify(seen));
    assert.deepEqual(await main.boundingBox(), before, "same size and place");
  }
});

test("SectionHead wraps long user text inside a scrolling container", async () => {
  const result = await page.evaluate(() => {
    const scroller = document.createElement("div");
    scroller.style.cssText = "inline-size:280px;max-block-size:120px;overflow:auto";
    scroller.innerHTML = window.sectionHeadMarkup;
    document.body.append(scroller);
    const lines = (el) => {
      const range = document.createRange();
      range.selectNodeContents(el);
      return range.getClientRects().length;
    };
    const measure = { extraWidth: scroller.scrollWidth - scroller.clientWidth, titleLines: lines(scroller.querySelector(".k-sechead__title")), noteLines: lines(scroller.querySelector(".k-sechead__note")) };
    scroller.remove();
    return measure;
  });
  assert.equal(result.extraWidth, 0);
  assert.ok(result.titleLines > 1);
  assert.ok(result.noteLines > 1);
});

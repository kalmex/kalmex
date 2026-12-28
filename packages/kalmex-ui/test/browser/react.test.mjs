// The React parts, compiled with esbuild (dev tool) and run in Chrome: same markup as the plain parts,
// frames drawn, windows drag and open their center, the main action shows a brief press and stays in view.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { launch, PKG, RESULTS, shot, noOverlap } from "./helpers.mjs";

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
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.waitForFunction(() => document.querySelectorAll(".k-win > svg.k-fr").length === 7);
  await page.waitForTimeout(400);
});
after(async () => { await browser.close(); });

test("the React Window renders the same markup as the plain-script part", async () => {
  const p = await page.evaluate(() => window.__parity);
  assert.equal(p.react, p.plain);
});

test("React screen: every part framed, no errors or warnings (StrictMode)", async () => {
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

test("React Field passes form behavior (autocomplete, enter key) and never a class name", async () => {
  const f = await page.evaluate(() => {
    const input = document.querySelector('input[aria-label="Tell Kalmex"]');
    return { auto: input.getAttribute("autocomplete"), enter: input.getAttribute("enterkeyhint"), cls: input.className };
  });
  assert.deepEqual(f, { auto: "off", enter: "send", cls: "" });
});

test("React deck: drag snaps without overlaps and saves; reset restores", async () => {
  const bar = await page.locator('[data-k-id="inbox"] .k-win__bar').boundingBox();
  await page.mouse.move(bar.x + 30, bar.y + bar.height / 2);
  await page.mouse.down();
  await page.mouse.move(bar.x - 1100, bar.y - 400, { steps: 15 });
  await page.mouse.up();
  await page.waitForTimeout(300);
  const L = await page.evaluate(() => window.__react.deck.current.layout);
  const inbox = L.find((o) => o.id === "inbox");
  assert.deepEqual([inbox.x, inbox.y], [0, 0]);
  assert.ok(noOverlap(L));
  assert.ok(await page.evaluate(() => !!localStorage.getItem("kalmex:layout:v1:react:tester")));
  await page.locator(".k-bar .k-btn--ghost").click();
  await page.waitForTimeout(900);   // every button runs its light before its action
  const R = await page.evaluate(() => window.__react.deck.current.layout);
  assert.equal(R.find((o) => o.id === "inbox").x, 9);
});

test("React windows: More toggles, Open and a click on the window open the center", async () => {
  const more = page.locator('[data-k-id="money"] [data-k-more]');
  await more.click();
  assert.equal(await more.getAttribute("aria-expanded"), "true");
  assert.equal(await page.locator("#k-win-money-more").isVisible(), true);
  await page.locator('[data-k-id="leads"] [data-k-open]').click();
  await page.waitForFunction(() => window.__react.opened.includes("leads"));
  await page.waitForTimeout(1500);
  await page.locator('[data-k-id="today"] .k-win__body').click({ position: { x: 200, y: 120 } });
  await page.waitForFunction(() => window.__react.opened.includes("today"));
});

test("React main action: a brief press, the action at once, the button stays in view", async () => {
  const main = page.locator(".k-btn--main");
  const before = await main.boundingBox();
  await main.click();
  await page.waitForFunction(() => window.__react.sent === 1, null, { timeout: 1000 });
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

test("React captions and keyboard window moves work", async () => {
  await page.locator(".k-ibtn[aria-label='Talk to Kalmex']").click();
  await page.waitForSelector(".k-captions.is-on");
  await page.locator('[data-k-id="money"] .k-win__handle').focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Enter");
  const L = await page.evaluate(() => window.__react.deck.current.layout);
  assert.equal(L.find((o) => o.id === "money").x, 1);
  assert.ok(noOverlap(L));
});

test("React screen: the stage waves show behind the page", async () => {
  await page.evaluate(() => scrollTo(0, 0));
  await page.mouse.move(2, 2);
  const shotB64 = async () => (await page.screenshot()).toString("base64");
  const on = await shotB64();
  await page.evaluate(() => { document.querySelector("canvas.k-waves").style.visibility = "hidden"; });
  await page.waitForTimeout(120);
  const off = await shotB64();
  await page.evaluate(() => { document.querySelector("canvas.k-waves").style.visibility = ""; });
  const share = await page.evaluate(async ([a, b]) => {
    const load = (u) => new Promise((r) => { const i = new Image(); i.onload = () => r(i); i.src = "data:image/png;base64," + u; });
    const [ia, ib] = await Promise.all([load(a), load(b)]);
    const c = document.createElement("canvas"); c.width = ia.width; c.height = ia.height;
    const x = c.getContext("2d");
    x.drawImage(ia, 0, 0); const da = x.getImageData(0, 0, c.width, c.height).data;
    x.drawImage(ib, 0, 0); const db = x.getImageData(0, 0, c.width, c.height).data;
    let n = 0;
    for (let i = 0; i < da.length; i += 4) if (Math.abs(da[i] - db[i]) + Math.abs(da[i + 1] - db[i + 1]) + Math.abs(da[i + 2] - db[i + 2]) > 6) n++;
    return n / (da.length / 4);
  }, [on, off]);
  assert.ok(share > 0.5, `waves visible (${(share * 100).toFixed(0)}% of pixels)`);
});

test("SectionHead wraps long user text inside a scrolling container", async () => {
  const result = await page.evaluate(() => {
    const scroller = document.createElement("div");
    scroller.style.cssText = "inline-size:280px;max-block-size:120px;overflow:auto";
    scroller.innerHTML = window.__sectionHeadMarkup;
    document.body.append(scroller);
    const title = scroller.querySelector(".k-sechead__title");
    const note = scroller.querySelector(".k-sechead__note");
    const lines = (el) => {
      const range = document.createRange();
      range.selectNodeContents(el);
      return range.getClientRects().length;
    };
    const measure = { extraWidth: scroller.scrollWidth - scroller.clientWidth, titleLines: lines(title), noteLines: lines(note) };
    scroller.remove();
    return measure;
  });
  assert.equal(result.extraWidth, 0);
  assert.ok(result.titleLines > 1);
  assert.ok(result.noteLines > 1);
});

// A saved card's shortened sign (data-card-whole) sits over the content and takes no room of its own: the content box
// is as wide and as tall with it as without it, even in a card narrower than the button (a page narrowed in one step
// draws its twelve columns a few px wide for a frame; a sign that widened the content would restart the screen's fit
// on every step, without end).
test("a saved card's shortened sign never changes its content's room", async () => {
  const rooms = await page.evaluate(() => {
    const out = [];
    for (const [width, row] of [[62, false], [62, true], [240, false], [240, true]]) {
      const grid = document.createElement("div");
      grid.style.cssText = `inline-size:${width}px`;
      grid.innerHTML = `<div class="k-saved-cell" style="--deck-x:1;--deck-y:1;--deck-w:12;--deck-h:2"><section class="k-panel"><div class="k-in">
        <h2 class="k-title">Waiting jobs</h2><div class="k-card-body${row ? " k-card-body--row" : ""}">
        <div class="k-card-content" data-card-content=""><p>1234567.12345678</p></div>
        <div class="k-card-actions"><p class="k-note k-card-source">Jobs</p></div></div></div></section></div>`;
      document.body.append(grid);
      const body = grid.querySelector(".k-card-body"), content = grid.querySelector(".k-card-content");
      const without = `${content.clientWidth}x${content.clientHeight}`;
      const sign = document.createElement("button");
      sign.className = "k k-ibtn"; sign.setAttribute("data-card-whole", ""); sign.setAttribute("aria-label", "Show all");
      sign.innerHTML = '<span class="k-in"><svg width="20" height="20"></svg></span>';
      body.setAttribute("data-card-cut", ""); body.append(sign);
      out.push({ width, row, without, with: `${content.clientWidth}x${content.clientHeight}`, signWidth: sign.getBoundingClientRect().width });
      grid.remove();
    }
    return out;
  });
  for (const r of rooms) assert.equal(r.with, r.without, `${r.width} px${r.row ? " one line" : ""}: ${JSON.stringify(r)}`);
  assert.ok(rooms.some((r) => r.signWidth > Number(r.without.split("x")[0])), "the sign is wider than the narrow card's content (the case that restarted the fit)");
});

// The parts as they are drawn: kit classes only, windows with two cut corners and everything else rounded, floating
// corners where they belong, and the waves behind the page.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { join } from "node:path";
import { launch, openDemo, PKG, shot } from "./helpers.mjs";
import { checkScreens } from "../../scripts/check-screens.mjs";

let browser, demo;
before(async () => {
  browser = await launch();
  ({ page: demo } = await openDemo(browser, { viewport: { width: 1280, height: 900 } }));
});
after(async () => { await browser.close(); });

test("the page is built from kit parts only", async () => {
  const other = await demo.evaluate(() => {
    const framed = ["k-win", "k-panel", "k-btn", "k-ibtn", "k-field", "k-toast"];
    const classes = new Set([...document.querySelectorAll("[class]")].filter((e) => !e.closest("svg")).flatMap((e) => [...e.classList]));
    return { frames: [...document.querySelectorAll(".k")].filter((e) => !framed.some((c) => e.classList.contains(c))).map((e) => e.className),
      classes: [...classes].filter((c) => !c.startsWith("k-") && c !== "k") };
  });
  assert.deepEqual(other, { frames: [], classes: [] });
  assert.deepEqual(checkScreens([join(PKG, "demo")]), []);
  await shot(demo, "parts", { fullPage: true });
});

test("windows keep two cut corners; buttons, icon buttons and fields are rounded", async () => {
  const r = await demo.evaluate(() => {
    const first = (sel) => document.querySelector(sel + " > svg.k-fr path.k-edge").getAttribute("d");
    const cut = (d) => { // does the outline have a diagonal straight segment?
      const pts = [...d.matchAll(/[ML]([\d.]+),([\d.]+)/g)].map((m) => [+m[1], +m[2]]);
      const qs = [...d.matchAll(/Q[\d.]+,[\d.]+ ([\d.]+),([\d.]+)/g)].map((m) => [+m[1], +m[2]]);
      return qs.some((a, i) => { const b = pts[i + 1] || pts[0]; return Math.abs(a[0] - b[0]) > 1 && Math.abs(a[1] - b[1]) > 1; });
    };
    return { win: cut(first(".k-win")), btn: cut(first(".k-btn--main")), ibtn: cut(first(".k-ibtn")), field: cut(first(".k-field")) };
  });
  assert.deepEqual(r, { win: true, btn: false, ibtn: false, field: false });
});

test("floating corners only on large windows (settings --k-corners-min-w and -h) and the main action", async () => {
  const r = await demo.evaluate(() => {
    const cs = getComputedStyle(document.documentElement);
    const pieces = (el) => el.querySelectorAll(":scope > svg.k-fr .k-piece").length;
    return {
      minW: parseFloat(cs.getPropertyValue("--k-corners-min-w")), minH: parseFloat(cs.getPropertyValue("--k-corners-min-h")),
      wins: [...document.querySelectorAll(".k-win, .k-panel")].map((w) => ({ w: w.offsetWidth, h: w.offsetHeight, pieces: pieces(w) })),
      main: pieces(document.querySelector(".k-btn--main")),
      buttons: [...document.querySelectorAll(".k-btn:not(.k-btn--main), .k-ibtn")].map(pieces)
    };
  });
  for (const w of r.wins) assert.equal(w.pieces, w.w >= r.minW && w.h >= r.minH ? 2 : 0, `${w.w}x${w.h}`);
  assert.ok(r.wins.some((w) => w.pieces), "a large window is on the page");
  assert.equal(r.main, 2);
  assert.ok(r.buttons.every((n) => n === 0));
});

test("the stage waves show behind the page", async () => {
  await demo.evaluate(() => scrollTo(0, 0));
  await demo.mouse.move(2, 2);
  const on = (await demo.screenshot()).toString("base64");
  await demo.evaluate(() => { document.querySelector("#waves").style.visibility = "hidden"; });
  await demo.waitForTimeout(120);
  const off = (await demo.screenshot()).toString("base64");
  const share = await demo.evaluate(async ([a, b]) => {
    const pixels = async (u) => {
      const image = await createImageBitmap(await (await fetch("data:image/png;base64," + u)).blob());
      const x = Object.assign(document.createElement("canvas"), { width: image.width, height: image.height }).getContext("2d");
      x.drawImage(image, 0, 0);
      return x.getImageData(0, 0, image.width, image.height).data;
    };
    const [p, q] = [await pixels(a), await pixels(b)];
    let changed = 0;
    for (let i = 0; i < p.length; i += 4) if (Math.abs(p[i] - q[i]) + Math.abs(p[i + 1] - q[i + 1]) + Math.abs(p[i + 2] - q[i + 2]) > 6) changed++;
    return changed / (p.length / 4);
  }, [on, off]);
  assert.ok(share > 0.5, `the waves are visible (${(share * 100).toFixed(0)}% of pixels)`);
});

test("the ground behind a window's buttons follows the scroll place in every mode; a short window has none", async () => {
  const { page } = await openDemo(browser);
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

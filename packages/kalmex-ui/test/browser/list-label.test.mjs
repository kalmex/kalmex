// A list line with a bold label ("Research: ...", the chat's list card) reads as one sentence beside its diamond:
// the label is never cut inside a word (unless one word alone is wider than the line), the text starts on the
// label's line when it fits, nothing scrolls sideways. In a box that breaks words anywhere (the chat's text), at
// 1366x768, 1920x1080 and 390x844, left to right and right to left, at the widest and the narrowest line.
// Plain lines keep their look to the pixel: List's lines against the bare markup it wrote before, and the
// diamond's place (the text 16px from the start, the diamond's middle 5px above the baseline).
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { launch, PKG, RESULTS } from "./helpers.mjs";

const SIZES = [{ width: 1366, height: 768 }, { width: 1920, height: 1080 }, { width: 390, height: 844 }];
const DIRS = ["ltr", "rtl"];
const NARROWEST = 180;   // a narrow chat card on a phone, the line box at its smallest

let browser;
before(async () => {
  await build({
    entryPoints: [join(PKG, "test", "browser", "list-label-app.jsx")],
    bundle: true, format: "iife", outfile: join(RESULTS, "list-label-app.js"),
    jsx: "automatic", define: { "process.env.NODE_ENV": '"production"' }, logLevel: "error"
  });
  const src = pathToFileURL(join(PKG, "src")).href;
  writeFileSync(join(RESULTS, "list-label.html"), `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>List labels</title><link rel="stylesheet" href="${src}/tokens.css"><link rel="stylesheet" href="${src}/kit.css"></head>
<body style="margin:0;padding:0 16px;background:#000;color:#fff"><div id="root"></div><script src="list-label-app.js"></script></body></html>`);
  browser = await launch();
});
after(async () => { await browser.close(); });

async function open(size, dir, width) {
  const page = await browser.newPage({ viewport: size, deviceScaleFactor: 1 });
  await page.goto(pathToFileURL(join(RESULTS, "list-label.html")).href);
  await page.waitForFunction(() => typeof window.__render === "function");
  await page.evaluate(({ dir, width }) => window.__render({ dir, width }), { dir, width });
  await page.evaluate(() => document.fonts && document.fonts.ready);
  await page.waitForTimeout(100);
  return page;
}

/** Per labelled line: the words of the label cut across lines (only words that fit a line count), whether the
 *  text's first word starts on the label's last line when it fits there, whether the label starts on the
 *  diamond's line, and whether anything is wider than its line. */
function readLines(sel) {
  const lineTops = (range) => [...new Set([...range.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top)))];
  const measure = document.createElement("span");
  measure.style.cssText = "position:absolute;visibility:hidden;white-space:nowrap;inset-block-start:0";
  const out = [];
  for (const li of document.querySelectorAll(`${sel} li`)) {
    const label = li.querySelector("strong");
    // the line beside the diamond: the item less the diamond and its gap (16px at the start), whatever boxes the
    // content is in
    const rtl = getComputedStyle(li).direction === "rtl";
    const item = li.getBoundingClientRect();
    const box = { left: item.left + (rtl ? 0 : 16), right: item.right - (rtl ? 16 : 0), width: item.width - 16 };
    const width = (text, font) => { measure.style.font = font; measure.textContent = text; li.appendChild(measure); const w = measure.getBoundingClientRect().width; measure.remove(); return w; };
    const font = getComputedStyle(label).font;
    const cut = [];
    const walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      for (const m of n.textContent.matchAll(/\S+/g)) {
        const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
        if (lineTops(r).length > 1 && width(m[0], font) <= box.width) cut.push(m[0]);
      }
    }
    const labelRange = document.createRange(); labelRange.selectNodeContents(label);
    const labelRects = [...labelRange.getClientRects()].filter((r) => r.width > 0);
    const last = labelRects[labelRects.length - 1];
    // the text's first word: the first word after the label
    let after = label.nextSibling;
    while (after && !(after.textContent || "").trim()) after = after.nextSibling;
    const textNode = after.nodeType === 3 ? after : document.createTreeWalker(after, NodeFilter.SHOW_TEXT).nextNode();
    const first = /\S+/.exec(textNode.textContent);
    const wr = document.createRange(); wr.setStart(textNode, first.index); wr.setEnd(textNode, first.index + first[0].length);
    const wordTop = Math.round([...wr.getClientRects()].filter((r) => r.width > 0)[0].top);
    const used = rtl ? box.right - last.left : last.right - box.left;
    const fits = used + width(" " + first[0], getComputedStyle(textNode.parentElement).font) <= box.width - 1;
    const firstLineTop = Math.round(li.getBoundingClientRect().top);
    out.push({
      label: label.textContent, cut, fits, sameLine: wordTop === Math.round(last.top),
      labelOnFirstLine: Math.abs(Math.round(labelRects[0].top) - firstLineTop) <= 2,
      wider: li.scrollWidth > li.clientWidth + 1 || [...li.querySelectorAll("*")].some((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && (r.left < item.left - 1 || r.right > item.right + 1);
      })
    });
  }
  return out;
}

for (const size of SIZES) {
  for (const dir of DIRS) {
    for (const which of ["widest", "narrowest"]) {
      test(`labelled lines read as one sentence: ${size.width}x${size.height}, ${dir}, ${which} line`, async () => {
        const width = which === "widest" ? `${size.width - 32}px` : `${NARROWEST}px`;
        const page = await open(size, dir, width);
        try {
          for (const sel of ["#labels", "#ordered"]) {
            const lines = await page.evaluate(readLines, sel);
            assert.equal(lines.length, 3, `${sel}: three labelled lines`);
            for (const l of lines) {
              assert.deepEqual(l.cut, [], `${sel} "${l.label}": no label word cut across lines unless wider than the line`);
              if (l.fits) assert.ok(l.sameLine, `${sel} "${l.label}": the text starts on the label's line when it fits`);
              // a numbered line may wrap after its number like any sentence; a label that opens the line starts beside the diamond
              if (sel === "#labels") assert.ok(l.labelOnFirstLine, `${sel} "${l.label}": the label starts on the diamond's line`);
              assert.ok(!l.wider, `${sel} "${l.label}": nothing is wider than its line`);
            }
          }
          const sideways = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
          assert.ok(!sideways, "the page never scrolls sideways");
        } finally {
          await page.close();
        }
      });
    }
  }
}

/** The diamond's middle in a line's start strip, from the pixels: [x from the line's start, y from the baseline]. */
async function diamond(page, liSel, probeSel, rtl) {
  await page.locator(liSel).scrollIntoViewIfNeeded();
  const li = await page.locator(liSel).boundingBox();
  const base = await page.evaluate((s) => { const r = document.querySelector(s).getBoundingClientRect(); return { y: r.top }; }, probeSel);
  const strip = { x: rtl ? li.x + li.width - 14 : li.x, y: li.y, width: 14, height: Math.min(li.height, 30) };
  const png = (await page.screenshot({ clip: strip })).toString("base64");
  const mid = await page.evaluate(async (b64) => {
    const img = new Image(); img.src = "data:image/png;base64," + b64; await img.decode();
    const c = document.createElement("canvas"); c.width = img.width; c.height = img.height;
    const g = c.getContext("2d"); g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, c.width, c.height).data;
    let top = 0;
    for (let i = 0; i < d.length; i += 4) top = Math.max(top, d[i], d[i + 1], d[i + 2]);
    let x0 = 1e9, x1 = -1, y0 = 1e9, y1 = -1;
    for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) {
      const i = (y * c.width + x) * 4;
      if (Math.max(d[i], d[i + 1], d[i + 2]) >= top * 0.6) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
    }
    return { x: (x0 + x1 + 1) / 2, y: (y0 + y1 + 1) / 2 };
  }, png);
  return { x: rtl ? 14 - mid.x : mid.x, y: strip.y + mid.y - base.y };
}

for (const dir of DIRS) {
  test(`plain lines look exactly as before, diamond and text in place: ${dir}`, async () => {
    const page = await open({ width: 1366, height: 768 }, dir, "420px");
    try {
      // List's lines (wrapped) against the bare markup (not wrapped): the same pixels
      const a = await page.locator("#plain-react").screenshot();
      const b = await page.locator("#plain-raw").screenshot();
      assert.ok(a.equals(b), "List's plain lines are pixel-identical to the bare markup");
      // the text starts 16px from the line's start (6px diamond, 10px gap)
      const start = await page.evaluate((rtl) => [...document.querySelectorAll("#plain-react li")].map((li) => {
        const r = document.createRange(); r.selectNodeContents(li.querySelector(".k-list__line"));
        const first = [...r.getClientRects()].filter((x) => x.width > 0)[0];
        const box = li.getBoundingClientRect();
        return Math.round((rtl ? box.right - first.right : first.left - box.left) * 10) / 10;
      }), dir === "rtl");
      for (const s of start) assert.ok(Math.abs(s - 16) <= 0.5, `the text starts 16px from the line's start (${s})`);
      // the diamond: its middle 3px from the start, 5px above the baseline (6px square on the baseline, raised 2px)
      const d = await diamond(page, "#baseline li", "#baseline [data-probe]", dir === "rtl");
      assert.ok(Math.abs(d.x - 3) <= 1, `the diamond's middle is 3px from the line's start (${d.x})`);
      assert.ok(Math.abs(d.y + 5) <= 1, `the diamond's middle is 5px above the baseline (${d.y})`);
    } finally {
      await page.close();
    }
  });
}

// Go / no-go 1. Parts match the reference: every part next to the reference page; colors, glass, glow
// at rest and on hover, type and spacing compared property by property on the live pages; 0 parts
// invented outside the kit. Side-by-side screenshots are saved in test-results.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { existsSync, writeFileSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { launch, openDemo, RESULTS, shot } from "./helpers.mjs";
import { checkScreens } from "../../scripts/check-screens.mjs";

// The approved reference page (the built design page, opened from disk). Set KALMEX_REFERENCE to its
// path to run the comparisons; without it they are skipped.
const REF = process.env.KALMEX_REFERENCE || "";
const haveRef = !!REF && existsSync(REF);
if (!haveRef) console.log("KALMEX_REFERENCE not set: the comparisons with the reference page are skipped");
let browser, ref, demo;
const report = [];

before(async () => {
  browser = await launch();
  ({ page: demo } = await openDemo(browser, { viewport: { width: 1280, height: 900 } }));
  if (haveRef) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
    ref = await ctx.newPage();
    await ref.goto(pathToFileURL(REF).href);
    await ref.evaluate(() => localStorage.clear());
    await ref.reload();
    await ref.waitForFunction(() => document.querySelectorAll(".k.win > svg.fr").length >= 6);
    await ref.evaluate(() => document.fonts.ready);
    await ref.waitForTimeout(400);
  }
});
after(async () => {
  writeFileSync(join(RESULTS, "parts-vs-reference.txt"), report.join("\n") + "\n");
  await browser.close();
});

// [part, reference selector, kit selector, properties]
const CSS_PAIRS = [
  ["window glass", ".k.win:not(.gold) > .in", "#deck .k-win:not(.k-tone-gold) > .k-in", ["backdrop-filter", "background-image"]],
  ["gold window glass", ".k.win.gold > .in", "#deck .k-win.k-tone-gold > .k-in", ["backdrop-filter", "background-image"]],
  ["panel glass", ".k.panel > .in", ".k-panel > .k-in", ["backdrop-filter", "background-image", "padding-top", "padding-left"]],
  ["title bar", ".wh", ".k-win__bar", ["padding-top", "padding-bottom", "padding-left", "padding-right", "gap"]],
  ["window label", ".wh .lbl", ".k-win__bar .k-label", ["font-family", "font-size", "letter-spacing", "text-transform", "color"]],
  ["gold window label", ".win.gold .wh .lbl", ".k-tone-gold .k-win__bar .k-label", ["color"]],
  ["dot", ".dot", ".k-dot", ["width", "height", "background-color", "box-shadow"]],
  ["window body", ".wb", ".k-win__body", ["padding-top", "padding-left", "gap", "overflow-y", "scrollbar-color"]],
  ["big number", ".big", ".k-num", ["font-family", "font-weight", "font-size", "color", "text-shadow", "letter-spacing"]],
  ["number unit", ".big small", ".k-num small", ["font-size", "color"]],
  ["row", ".row", ".k-row", ["font-size", "gap"]],
  ["row strong", ".row b", ".k-row b", ["color", "font-weight"]],
  ["more text", ".more", ".k-win__more", ["font-size", "color", "border-top-color", "padding-top"]],
  ["grip", ".grip", ".k-win__grip", ["width", "height", "cursor"]],
  ["ghost cell", ".ghostcell", ".k-deck__ghost", ["border-top-style", "border-top-color", "background-color"]],
  ["main button fill", ".k.btn.gold > .in", ".k-btn--main > .k-in", ["background-image", "color", "font-weight", "min-height", "padding-left", "backdrop-filter"]],
  ["secondary button fill", ".k.btn[data-demo='Opens the Money center'] > .in", ".k-btn[data-demo='Opens the Money center'] > .k-in", ["background-image", "color", "font-weight", "font-size", "min-height", "padding-left", "gap"]],
  ["ghost button fill", "#resetDeck > .in", "#reset > .k-in", ["background-image", "background-color", "color", "min-height"]],
  ["icon button", ".k.ibtn[aria-label='Talk to Kalmex'] > .in", "#talk > .k-in", ["width", "height", "background-color", "color"]],
  ["chip", ".chip:not(.g):not(.ok):not(.bad):not(.off)", ".k-chip:not([class*='--'])", ["height", "padding-left", "font-size", "font-weight", "letter-spacing", "color", "background-color", "box-shadow", "border-top-left-radius", "text-transform", "backdrop-filter"]],
  ["field", ".fieldk input", ".k-field input", ["height", "padding-left", "font-size", "font-weight", "color"]],
  ["section label", ".sec-h .lbl", ".k-section__head .k-label", ["font-family", "font-size", "letter-spacing", "color"]],
  ["section title", ".sec-h h2", ".k-section__head .k-title", ["font-family", "font-size", "font-weight", "letter-spacing", "line-height", "color"]],
  ["hint", ".hint", ".k-hint", ["font-size", "color"]],
  ["note", ".note", ".k-note", ["font-size", "color"]],
  ["type row", ".tl + .tl", ".k-typerow + .k-typerow", ["padding-top", "border-top-color", "border-top-width", "column-gap"]],
  ["type row name", ".tl > span:first-child", ".k-typerow > span:first-child", ["font-size", "color", "width"]],
  ["list", ".list", ".k-list", ["font-size", "gap"]],
  ["footer", "footer", ".k-foot", ["font-family", "font-size", "letter-spacing", "color"]],
  ["page", ".page", "#home", ["gap", "padding-bottom"]],
  ["stage", "body", "body", ["background-image", "color", "font-family", "font-size", "font-weight"]]
];

// colors made with color-mix serialize as color(srgb ...); turn them into rgba() so equal colors compare equal
const read = (page, sel, props, pseudo) => page.evaluate(([s, ps, pe]) => {
  const el = document.querySelector(s);
  if (!el) return null;
  const cs = getComputedStyle(el, pe || null);
  const norm = (v) => v.replace(/color\(srgb ([\d.]+) ([\d.]+) ([\d.]+)(?: \/ ([\d.]+))?\)/g, (m, r, g, b, a) => {
    const k = (x) => Math.round(parseFloat(x) * 255);
    return a == null ? `rgb(${k(r)}, ${k(g)}, ${k(b)})` : `rgba(${k(r)}, ${k(g)}, ${k(b)}, ${+parseFloat(a).toFixed(3)})`;
  });
  return Object.fromEntries(ps.map((p) => [p, norm(cs.getPropertyValue(p).trim())]));
}, [sel, props, pseudo]);

test("the kit has every part on the reference page", async () => {
  const parts = {
    "stage background (waves)": "canvas.k-waves", "logo": ".k-logo img", "glass window": "#deck .k-win",
    "gold window": "#deck .k-win.k-tone-gold", "title bar dot": ".k-dot", "More button": "[data-k-more]",
    "Open button": "[data-k-open]", "scrolling window body": ".k-win__body", "big number": ".k-num",
    "row": ".k-row", "trend line": "canvas.k-spark", "text behind More": ".k-win__more", "resize grip": ".k-win__grip",
    "ghost cell": ".k-deck__ghost", "panel": ".k-panel", "main action button": ".k-btn--main",
    "secondary button": ".k-btn:not(.k-btn--main):not(.k-btn--ghost)", "ghost button": ".k-btn--ghost",
    "icon button": ".k-ibtn", "chip: in work": ".k-chip:not([class*='--'])", "chip: needs you": ".k-chip--needs",
    "chip: done": ".k-chip--done", "chip: failed": ".k-chip--failed", "chip: paused": ".k-chip--paused",
    "field": ".k-field input", "label": ".k-label", "title": ".k-title", "type rows": ".k-typerow", "lists": ".k-list",
    "swatches": ".k-swatch", "note": ".k-note", "hint": ".k-hint", "footer": ".k-foot", "toast": ".k-toast",
    "floating corners on windows": "#deck .k-win > svg.k-fr .k-piece", "floating corners on the main button": ".k-btn--main > svg.k-fr .k-piece",
    "light behind each part": ".k-win > svg.k-bl .k-back", "two travelling light points": ".k-win > svg.k-fr radialGradient"
  };
  const missing = [];
  for (const [name, sel] of Object.entries(parts)) if (!(await demo.locator(sel).count())) missing.push(name);
  assert.deepEqual(missing, []);
  report.push(`parts present: ${Object.keys(parts).length} of ${Object.keys(parts).length}`);
});

test("0 parts invented outside the kit", async () => {
  const unknown = await demo.evaluate(() => {
    const KIT = ["k-win", "k-panel", "k-btn", "k-ibtn", "k-field", "k-toast", "k-captions"];
    return [...document.querySelectorAll(".k")].filter((e) => !KIT.some((c) => e.classList.contains(c))).map((e) => e.className);
  });
  assert.deepEqual(unknown, []);
  const nonKit = await demo.evaluate(() => {
    const classes = new Set();
    document.querySelectorAll("[class]").forEach((e) => { if (e.closest("svg")) return; e.classList.forEach((c) => classes.add(c)); });
    return [...classes].filter((c) => !c.startsWith("k-") && c !== "k");
  });
  assert.deepEqual(nonKit, [], "the screen uses kit classes only");
  assert.deepEqual(checkScreens([join(RESULTS, "..", "demo")]), []);
});

test("colors, glass, type and spacing match the reference, property by property", { skip: !haveRef && "reference page not found" }, async () => {
  const diffs = [];
  let compared = 0;
  for (const [name, rs, ks, props] of CSS_PAIRS) {
    if (name === "ghost cell") {
      await ref.evaluate(() => { document.querySelector(".ghostcell").style.display = "block"; });
    }
    const a = await read(ref, rs, props), b = await read(demo, ks, props);
    if (!a || !b) { diffs.push(`${name}: missing (${!a ? "reference" : "kit"})`); continue; }
    for (const p of props) {
      compared++;
      if (a[p] !== b[p]) diffs.push(`${name} ${p}: reference "${a[p]}" kit "${b[p]}"`);
    }
  }
  for (const [state, rsel, ksel] of [["in work", ".chip:not(.g):not(.ok):not(.bad):not(.off)", ".k-chip:not([class*='--'])"], ["needs you", ".chip.g", ".k-chip--needs"], ["done", ".chip.ok", ".k-chip--done"], ["failed", ".chip.bad", ".k-chip--failed"], ["paused", ".chip.off", ".k-chip--paused"]]) {
    const a = await read(ref, rsel, ["background-color", "width"], "::before"), b = await read(demo, ksel, ["background-color", "width"], "::before");
    compared += 2;
    if (JSON.stringify(a) !== JSON.stringify(b)) diffs.push(`chip dot ${state}: reference ${JSON.stringify(a)} kit ${JSON.stringify(b)}`);
  }
  report.push(`computed styles compared: ${compared}, different: ${diffs.length}`);
  diffs.forEach((d) => report.push("  " + d));
  assert.deepEqual(diffs, []);
});

async function lights(page, sel, hover) {
  const el = page.locator(sel).first();
  await el.scrollIntoViewIfNeeded();
  if (hover) await el.hover({ force: true }); else await page.mouse.move(2, 2);
  await page.waitForTimeout(450);
  return el.evaluate((n) => {
    const fr = n.querySelector(":scope > svg.k-fr, :scope > svg.fr"), bl = n.querySelector(":scope > svg.k-bl, :scope > svg.bl");
    const op = (s) => { const p = fr.querySelector(s); return p ? (getComputedStyle(p).display === "none" ? "hidden" : +(+getComputedStyle(p).opacity).toFixed(3)) : "absent"; };
    return {
      edge: op(".k-edge, .edge"), glow: op(":scope > .k-glow, :scope > .glow"), spot: op(".k-spot, .hi"), spotGlow: op(".k-spot-glow, .hig"),
      rim: op(".k-rim, .rim"), back: +(+getComputedStyle(bl.querySelector(".k-back, .back")).opacity).toFixed(3),
      edgeWidth: getComputedStyle(fr.querySelector(".k-edge, .edge")).strokeWidth,
      stop: getComputedStyle(fr.querySelector("linearGradient stop")).stopColor
    };
  });
}

test("the edge light matches at rest and on hover (windows, buttons, icon buttons)", { skip: !haveRef && "reference page not found" }, async () => {
  const pairs = [
    ["window", ".k.win:not(.gold)", "#deck .k-win:not(.k-tone-gold)"],
    ["gold window", ".k.win.gold", "#deck .k-win.k-tone-gold"],
    ["secondary button", ".k.btn[data-demo='Opens the Money center']", ".k-btn[data-demo='Opens the Money center']"],
    ["main button", ".k.btn.gold", ".k-btn--main"],
    ["icon button", ".k.ibtn[aria-label='Talk to Kalmex']", "#talk"]
  ];
  const diffs = [];
  for (const [name, rs, ks] of pairs) {
    for (const hover of [false, true]) {
      const a = await lights(ref, rs, hover), b = await lights(demo, ks, hover);
      for (const k of Object.keys(a)) if (a[k] !== b[k]) diffs.push(`${name} ${hover ? "hover" : "rest"} ${k}: reference ${a[k]} kit ${b[k]}`);
      report.push(`${name} ${hover ? "hover" : "rest "}: edge ${b.edge}, glow ${b.glow}, spots ${b.spot}, rim ${b.rim}, back ${b.back}`);
    }
  }
  report.push(`edge-light differences: ${diffs.length}`);
  diffs.forEach((d) => report.push("  " + d));
  assert.deepEqual(diffs, []);
});

test("the approved changes are in: buttons and fields rounded, windows cut", async () => {
  const r = await demo.evaluate(() => {
    const first = (sel) => document.querySelector(sel + " > svg.k-fr path.k-edge").getAttribute("d");
    const diag = (d) => { // does the outline have a diagonal straight segment?
      const pts = [...d.matchAll(/[ML]([\d.]+),([\d.]+)/g)].map((m) => [+m[1], +m[2]]);
      const qs = [...d.matchAll(/Q[\d.]+,[\d.]+ ([\d.]+),([\d.]+)/g)].map((m) => [+m[1], +m[2]]);
      for (let i = 0; i < qs.length; i++) { const a = qs[i], b = pts[i + 1] || pts[0]; if (Math.abs(a[0] - b[0]) > 1 && Math.abs(a[1] - b[1]) > 1) return true; }
      return false;
    };
    return { win: diag(first("#deck .k-win")), btn: diag(first(".k-btn--main")), ibtn: diag(first("#talk")), field: diag(first(".k-field")) };
  });
  assert.deepEqual(r, { win: true, btn: false, ibtn: false, field: false });
  report.push("shape: windows keep two cut corners; buttons, icon buttons and fields are rounded (approved 19 and 22 Oct)");
});

test("side-by-side screenshots against the reference", { skip: !haveRef && "reference page not found" }, async () => {
  const views = [["deck", ".deck, #deck"], ["parts", ".row-parts, .k-cluster"]];
  for (const [name, sel] of views) {
    for (const [page, who] of [[ref, "reference"], [demo, "kit"]]) {
      await page.evaluate((s) => { const e = document.querySelector(s); scrollTo(0, e.getBoundingClientRect().top + scrollY - 120); }, sel);
      await page.mouse.move(2, 2);
      await page.waitForTimeout(400);
      await shot(page, `t1-${name}-${who}`);
    }
    // join the two into one image
    const view = await browser.newPage({ viewport: { width: 2560, height: 900 } });
    const img = (who) => "data:image/png;base64," + readFileSync(join(RESULTS, `t1-${name}-${who}.png`)).toString("base64");
    await view.setContent(`<body style="margin:0;display:flex;background:#000"><img src="${img("reference")}" width="1280"><img src="${img("kit")}" width="1280"></body>`);
    await shot(view, `t1-${name}-side-by-side`);
    await view.close();
  }
});

async function wavesShare(page) {
  await page.evaluate(() => scrollTo(0, 0));
  await page.mouse.move(2, 2);
  await page.waitForTimeout(300);
  const on = (await page.screenshot()).toString("base64");
  await page.evaluate(() => { document.querySelector("canvas.k-waves, #waves").style.visibility = "hidden"; });
  await page.waitForTimeout(120);
  const off = (await page.screenshot()).toString("base64");
  await page.evaluate(() => { document.querySelector("canvas.k-waves, #waves").style.visibility = ""; });
  return page.evaluate(async ([a, b]) => {
    const load = (u) => new Promise((r) => { const i = new Image(); i.onload = () => r(i); i.src = "data:image/png;base64," + u; });
    const [ia, ib] = await Promise.all([load(a), load(b)]);
    const c = document.createElement("canvas"); c.width = ia.width; c.height = ia.height;
    const x = c.getContext("2d");
    x.drawImage(ia, 0, 0); const da = x.getImageData(0, 0, c.width, c.height).data;
    x.drawImage(ib, 0, 0); const db = x.getImageData(0, 0, c.width, c.height).data;
    let changed = 0;
    for (let i = 0; i < da.length; i += 4) if (Math.abs(da[i] - db[i]) + Math.abs(da[i + 1] - db[i + 1]) + Math.abs(da[i + 2] - db[i + 2]) > 6) changed++;
    return changed / (da.length / 4);
  }, [on, off]);
}

test("the stage waves show, like on the reference page", async () => {
  const kit = await wavesShare(demo);
  const refShare = haveRef ? await wavesShare(ref) : null;
  report.push(`waves: hiding them changes ${(kit * 100).toFixed(0)}% of the kit's first screen` + (refShare != null ? ` and ${(refShare * 100).toFixed(0)}% of the reference's` : ""));
  assert.ok(kit > 0.5, `the waves are visible (${(kit * 100).toFixed(0)}% of pixels)`);
});

test("one glow color per window: buttons in a gold window are gold", async () => {
  const r = await demo.evaluate(() => [...document.querySelectorAll("#deck .k-win.k-tone-gold .k-ibtn > svg.k-fr linearGradient stop:first-child")].map((s) => getComputedStyle(s).stopColor));
  const gold = await demo.evaluate(() => getComputedStyle(document.querySelector("#deck .k-win.k-tone-gold > svg.k-fr linearGradient stop")).stopColor);
  assert.ok(r.length === 2 && r.every((c) => c === gold), `icon buttons in the gold window: ${r}`);
  report.push("one glow color per window: More and Open in the gold window glow gold");
});

test("floating corners only on large windows (settings --k-corners-min-w and -h) and the main action", async () => {
  const r = await demo.evaluate(() => {
    const cs = getComputedStyle(document.documentElement);
    const minW = parseFloat(cs.getPropertyValue("--k-corners-min-w")), minH = parseFloat(cs.getPropertyValue("--k-corners-min-h"));
    const wins = [...document.querySelectorAll("#deck > .k-win, .k-panel")].filter((w) => w.offsetParent).map((w) => ({
      id: w.dataset.kId || "panel", w: w.offsetWidth, h: w.offsetHeight, pieces: w.querySelectorAll(":scope > svg.k-fr .k-piece").length
    }));
    return {
      minW, minH, wins,
      main: document.querySelectorAll(".k-btn--main > svg.k-fr .k-piece").length,
      buttons: document.querySelectorAll(".k-btn:not(.k-btn--main) > svg.k-fr .k-piece, .k-ibtn > svg.k-fr .k-piece").length
    };
  });
  for (const w of r.wins) {
    const large = w.w >= r.minW && w.h >= r.minH;
    assert.equal(w.pieces, large ? 2 : 0, `${w.id} ${w.w}x${w.h}`);
  }
  assert.equal(r.main, 2);
  assert.equal(r.buttons, 0);
  report.push(`floating corners: windows of at least ${r.minW} x ${r.minH} px only (${r.wins.filter((w) => w.pieces).map((w) => w.id).join(", ")}), plus the main action`);
});

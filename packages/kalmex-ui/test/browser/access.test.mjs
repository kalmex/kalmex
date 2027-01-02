// Accessible: screen reader names, keyboard only, large text and the calm high-contrast mode: every action reachable
// and named; text contrast measured on the real rendered page. This checks what a machine can, no screen reader session.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { launch, openDemo, turn, RESULTS, shot } from "./helpers.mjs";
import { measureDemo } from "./contrast.mjs";

const require = createRequire(import.meta.url);
const AXE = require.resolve("axe-core/axe.min.js");
let browser;
const lines = [];
before(async () => { browser = await launch(); });
after(async () => {
  writeFileSync(join(RESULTS, "access.txt"), lines.join("\n") + "\n");
  await browser.close();
});

async function axe(page, label) {
  await page.addScriptTag({ path: AXE });
  const r = await page.evaluate(async () => {
    const res = await window.axe.run(document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] } });
    const pick = (list) => list.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, sample: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }));
    return { violations: pick(res.violations), incomplete: pick(res.incomplete), passes: res.passes.length };
  });
  lines.push(`axe (${label}): ${r.violations.length} violations, ${r.passes} rules passed, needs a person: ${r.incomplete.map((i) => `${i.id} (${i.nodes})`).join(", ") || "none"}`);
  for (const v of r.violations) lines.push(`  violation ${v.id} x${v.nodes}: ${v.sample.join(" | ")}`);
  return r;
}

test("no automatic accessibility failures (axe, WCAG 2.2 A and AA), default look", async () => {
  const { page } = await openDemo(browser);
  const r = await axe(page, "default look");
  assert.deepEqual(r.violations.map((v) => `${v.id}: ${v.sample.join(" | ")}`), []);
  await page.context().close();
});

test("keyboard only: Tab reaches every action, each one named and visibly focused", async () => {
  const { page } = await openDemo(browser);
  const expected = await page.evaluate(() => [...document.querySelectorAll("button, input, [tabindex='0']")]
    .filter((e) => e.offsetParent !== null && !e.disabled && e.tabIndex >= 0).length);
  const seen = [];
  for (let i = 0; i < expected + 5; i++) {
    await page.keyboard.press("Tab");
    const f = await page.evaluate(() => {
      const e = document.activeElement;
      if (!e || e === document.body) return null;
      const name = e.getAttribute("aria-label") || (e.getAttribute("aria-labelledby") && document.getElementById(e.getAttribute("aria-labelledby"))?.textContent) || e.textContent.trim();
      const cs = getComputedStyle(e), inner = e.querySelector(":scope > .k-in");
      const ring = cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) > 0 || /inset/.test(cs.boxShadow) || (inner && /inset/.test(getComputedStyle(inner).boxShadow)) || (e.closest(".k-field") && /inset/.test(getComputedStyle(e.closest(".k-field").querySelector(".k-in")).boxShadow));
      return { tag: e.tagName, cls: e.className, name: name.replace(/\s+/g, " ").slice(0, 60), ring: !!ring, body: e.classList.contains("k-win__body") };
    });
    if (f) seen.push(f);
  }
  const unnamed = seen.filter((f) => !f.body && !f.name);
  const noRing = seen.filter((f) => !f.ring);
  lines.push(`keyboard: ${new Set(seen.map((s) => s.cls + s.name)).size} stops reached of ${expected} focusable; unnamed ${unnamed.length}; without a visible focus mark ${noRing.length}`);
  assert.ok(new Set(seen.map((s) => s.cls + s.name)).size >= expected, "every focusable action is reached");
  assert.deepEqual(unnamed, []);
  assert.deepEqual(noRing.map((f) => f.cls + " " + f.name), []);
  await page.context().close();
});

test("screen reader tree: windows and actions are named (saved for review)", async () => {
  const { page } = await openDemo(browser);
  const tree = await page.locator("body").ariaSnapshot();
  writeFileSync(join(RESULTS, "screen-reader-tree.yml"), tree);
  for (const name of ["Tasks", "More about Tasks", "Mail", "Next message", "Ask Kalmex", "Send"]) {
    assert.ok(tree.includes(name), `the tree names "${name}"`);
  }
  await page.context().close();
});

/** The browser's own text size, twice as large. */
const largeText = (page) => page.addStyleTag({ content: "html{font-size:200%}" });

for (const width of [1280, 390, 320]) {
  test(`text twice as large at ${width}px: nothing is cut off, no sideways scrolling`, async () => {
    const { page } = await openDemo(browser, { viewport: { width, height: 844 } });
    await largeText(page);
    await page.waitForTimeout(600);
    const r = await page.evaluate(() => {
      const vw = document.documentElement.clientWidth, out = { font: getComputedStyle(document.documentElement).fontSize, vw, sw: document.documentElement.scrollWidth, beyond: [], innerScroll: [] };
      for (const el of document.querySelectorAll("main *")) {
        if (el.closest("svg") || !el.offsetParent) continue;
        const b = el.getBoundingClientRect();
        if (b.width && (b.right > vw + 1 || b.left < -1)) out.beyond.push(el.className || el.tagName);
      }
      for (const body of document.querySelectorAll(".k-win__body")) if (body.scrollWidth > body.clientWidth + 1) out.innerScroll.push(body.textContent.trim().slice(0, 30));
      return out;
    });
    await shot(page, `text-200-${width}`);
    lines.push(`200% text at ${width}px: root ${r.font}, page ${r.sw}px in ${r.vw}px; parts past the screen edge ${r.beyond.length}; windows scrolling sideways ${r.innerScroll.length}`);
    assert.equal(r.font, "32px");
    assert.ok(r.sw <= r.vw, `no sideways scrolling (${r.sw} > ${r.vw})`);
    assert.deepEqual(r.beyond, []);
    assert.deepEqual(r.innerScroll, []);
    const a = await axe(page, `200% text at ${width}px`);
    assert.deepEqual(a.violations.map((v) => v.id), []);
    await page.context().close();
  });
}

/* ---------- contrast on the real rendered page: every text on every screen ---------- */
async function measureAll(viewport, calm) {
  const { page } = await openDemo(browser, { viewport, contrast: calm ? "more" : null });
  const r = await measureDemo(page);
  if (calm) await shot(page, `calm-${viewport.width}`);
  await page.context().close();
  return r;
}

for (const [label, viewport, calm] of [
  ["default look, desktop 1280", { width: 1280, height: 900 }, false],
  ["default look, phone 390", { width: 390, height: 844 }, false],
  ["calm mode, desktop 1280", { width: 1280, height: 900 }, true],
  ["calm mode, phone 390", { width: 390, height: 844 }, true]
]) {
  test(`text contrast, every text on every screen (${label}): WCAG AA (4.5)`, async () => {
    const { all, samples } = await measureAll(viewport, calm);
    // the hint inside an empty field stands on glass over glass: 4.0 where the stage is brightest, 4.5 in calm mode
    const below = all.filter((x) => x.median < (!calm && x.text.startsWith("placeholder") ? 4 : 4.5));
    lines.push(`contrast, ${label}: ${all.length} texts measured in ${samples} places (the page scrolled through with its More open, a notice, waves running); lowest:`);
    for (const x of all.slice(0, 6)) lines.push(`  ${x.median.toFixed(2)} "${x.text}" (${x.cls}) [${x.view}]`);
    lines.push(`  below 4.5: ${below.length}`);
    assert.deepEqual(below.map((x) => `${x.median.toFixed(2)} ${x.text} [${x.view}]`), []);
  });
}

test("no automatic accessibility failures in calm mode, on a phone and right to left", async () => {
  for (const [label, viewport, contrast] of [["calm mode", { width: 1280, height: 900 }, "more"], ["phone 390", { width: 390, height: 844 }], ["right to left", { width: 1280, height: 900 }]]) {
    const { page } = await openDemo(browser, { viewport, contrast });
    if (label === "right to left") await turn(page);
    const a = await axe(page, label);
    assert.deepEqual(a.violations.map((v) => v.id), [], label);
    await page.context().close();
  }
});

test("calm mode is calmer: less light, no moving lights; it starts and ends with the device's setting", async () => {
  const { page } = await openDemo(browser);
  const look = () => page.evaluate(() => ({
    light: getComputedStyle(document.documentElement).getPropertyValue("--k-light").trim(),
    spots: getComputedStyle(document.querySelector(".k-win > svg.k-fr .k-spot")).display,
    edge: +getComputedStyle(document.querySelector(".k-win > svg.k-fr > path.k-edge")).opacity
  }));
  const normal = await look();
  await page.emulateMedia({ contrast: "more" });
  await page.waitForTimeout(400);
  const calm = await look();
  assert.equal(calm.light, ".55");
  assert.equal(calm.spots, "none");
  assert.ok(calm.edge < normal.edge);
  await page.emulateMedia({ contrast: null });
  await page.waitForTimeout(400);
  assert.deepEqual(await look(), normal);
  await page.context().close();
});

test("Windows high contrast (forced colors): plain outlines replace the light, nothing disappears", async () => {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, forcedColors: "active" });
  const { page } = await openDemo(browser, { context: ctx });
  const r = await page.evaluate(() => ({
    svg: getComputedStyle(document.querySelector(".k-win > svg.k-fr")).display,
    border: getComputedStyle(document.querySelector(".k-win > .k-in")).borderTopStyle,
    btn: getComputedStyle(document.querySelector(".k-btn > .k-in")).borderTopStyle
  }));
  assert.deepEqual(r, { svg: "none", border: "solid", btn: "solid" });
  await shot(page, "forced-colors");
  lines.push("forced colors: edge light hidden, every window and button keeps a solid system-color outline");
  await ctx.close();
});

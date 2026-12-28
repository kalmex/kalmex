// Go / no-go 7. Accessible: screen reader names, keyboard only, 200% text and the calm high-contrast
// mode: every action reachable and named; text contrast measured on the real rendered page.
// A real screen reader session (NVDA, VoiceOver) is still pending; this checks what a machine can.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { launch, openDemo, RESULTS, shot } from "./helpers.mjs";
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

test("screen reader tree: windows, actions and the move help are named (saved for review)", async () => {
  const { page } = await openDemo(browser);
  const tree = await page.locator("body").ariaSnapshot();
  writeFileSync(join(RESULTS, "screen-reader-tree.yml"), tree);
  for (const name of ["Money", "Open Money center", "More about Money", "Reset layout", "Talk to Kalmex", "Tell Kalmex", "Approve and send"]) {
    assert.ok(tree.includes(name), `the tree names "${name}"`);
  }
  assert.ok(await page.locator('[data-k-id="money"]').getAttribute("aria-labelledby"));
  const help = await page.evaluate(() => {
    const h = document.querySelector('[data-k-id="money"] .k-win__handle');
    return document.getElementById(h.getAttribute("aria-describedby"))?.textContent;
  });
  assert.match(help, /arrow keys/i);
  await page.context().close();
});

test("captions: what Kalmex says is written on screen and reaches screen readers", async () => {
  const { page } = await openDemo(browser);
  await page.locator("#talk").click();
  await page.waitForSelector(".k-captions.is-on", { timeout: 3000 });
  const c = await page.evaluate(() => {
    const el = document.querySelector(".k-captions");
    return { role: el.getAttribute("role"), live: el.getAttribute("aria-live"), text: el.textContent };
  });
  assert.equal(c.role, "log");
  assert.equal(c.live, "polite");
  assert.match(c.text, /listening/i);
  await page.evaluate(() => window.__kalmex.kit.setPrefs({ captions: false }));
  assert.equal(await page.locator(".k-captions").isVisible(), false, "the person can turn captions off");
  await page.context().close();
});

test("200% text: everything still fits, no sideways scrolling, every action reachable", async () => {
  const { page } = await openDemo(browser, { viewport: { width: 1280, height: 900 } });
  await page.evaluate(() => window.__kalmex.kit.setPrefs({ textScale: 2 }));
  await page.waitForTimeout(500);
  const r = await page.evaluate(() => ({
    font: getComputedStyle(document.documentElement).fontSize,
    sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
    stacked: window.__kalmex.deck.stacked,
    hidden: [...document.querySelectorAll("#home button")].filter((b) => {
      const r = b.getBoundingClientRect();
      return r.width < 1 || r.height < 1 || r.right > innerWidth + 1 || r.left < -1;
    }).length
  }));
  assert.equal(r.font, "32px");
  assert.ok(r.sw <= r.cw, `no sideways scrolling (${r.sw} > ${r.cw})`);
  assert.equal(r.hidden, 0, "no button is cut off or pushed off screen");
  lines.push(`200% text: root ${r.font}, page ${r.sw}px wide in a ${r.cw}px window, windows ${r.stacked ? "stacked in one column" : "on the grid"}`);
  await page.locator("#deck").scrollIntoViewIfNeeded();
  await shot(page, "t7-text-200");
  const a = await axe(page, "200% text");
  assert.deepEqual(a.violations.map((v) => v.id), []);
  await page.context().close();
});

/* ---------- contrast on the real rendered page: every text on every screen ---------- */
async function measureAll(viewport, calm) {
  const { page } = await openDemo(browser, { viewport });
  if (calm) { await page.evaluate(() => window.__kalmex.kit.setPrefs({ calm: "on" })); await page.waitForTimeout(500); }
  const r = await measureDemo(page);
  if (calm && viewport.width > 600) {
    await page.locator("#deck").scrollIntoViewIfNeeded();
    await shot(page, "t7-calm-deck");
  }
  await page.context().close();
  return r;
}

for (const [label, viewport, calm] of [
  ["default look, desktop 1280", { width: 1280, height: 900 }, false],
  ["default look, phone 390", { width: 390, height: 844 }, false],
  ["calm mode, desktop 1280", { width: 1280, height: 900 }, true],
  ["calm mode, phone 390", { width: 390, height: 844 }, true]
]) {
  test(`text contrast, every text on every screen (${label}): WCAG AA (4.5) for each one`, async () => {
    const { all, samples } = await measureAll(viewport, calm);
    const below = all.filter((x) => x.median < 4.5);
    lines.push(`contrast, ${label}: ${all.length} texts measured in ${samples} places (home page scrolled through with every More open, toast, captions, all 7 centers, waves running); lowest:`);
    for (const x of all.slice(0, 6)) lines.push(`  ${x.median.toFixed(2)} "${x.text}" (${x.cls}) [${x.view}]`);
    lines.push(`  below 4.5: ${below.length}`);
    assert.deepEqual(below.map((x) => `${x.median.toFixed(2)} ${x.text} [${x.view}]`), []);
  });
}

test("no automatic accessibility failures in calm mode, on a phone and right to left", async () => {
  for (const [label, viewport, prefs] of [["calm mode", { width: 1280, height: 900 }, { calm: "on" }], ["phone 390", { width: 390, height: 844 }, {}], ["right to left", { width: 1280, height: 900 }, { dir: "rtl" }]]) {
    const { page } = await openDemo(browser, { viewport });
    await page.evaluate((p) => window.__kalmex.kit.setPrefs(p), prefs);
    await page.waitForTimeout(400);
    const a = await axe(page, label);
    assert.deepEqual(a.violations.map((v) => v.id), [], label);
    await page.context().close();
  }
});

for (const width of [390, 320]) {
  test(`200% text on a ${width}px phone: nothing is cut off, More and Open always visible`, async () => {
    const context = await browser.newContext({ viewport: { width, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
    const { page } = await openDemo(browser, { context });
    await page.evaluate(() => window.__kalmex.kit.setPrefs({ textScale: 2 }));
    await page.waitForTimeout(600);
    const r = await page.evaluate(() => {
      const vw = document.documentElement.clientWidth;
      const out = { vw, sw: document.documentElement.scrollWidth, beyond: [], cutButtons: [], innerScroll: [] };
      for (const el of document.querySelectorAll("#home *")) {
        if (el.closest("svg") || !el.offsetParent) continue;
        const r = el.getBoundingClientRect();
        if (r.width && (r.right > vw + 1 || r.left < -1) && !el.closest(".k-deckwrap")) out.beyond.push(el.className || el.tagName);
      }
      for (const w of document.querySelectorAll("#deck > .k-win")) {
        const wr = w.getBoundingClientRect();
        for (const b of w.querySelectorAll(".k-win__bar button")) {
          const r = b.getBoundingClientRect();
          if (r.right > Math.min(wr.right, vw) + 1 || r.left < Math.max(wr.left, 0) - 1) out.cutButtons.push(w.dataset.kId + " " + (b.getAttribute("aria-label") || "title"));
        }
        const body = w.querySelector(".k-win__body");
        if (body.scrollWidth > body.clientWidth + 1) out.innerScroll.push(w.dataset.kId);
      }
      return out;
    });
    await page.locator("#deck").scrollIntoViewIfNeeded();
    await shot(page, `t7-text-200-phone-${width}`);
    lines.push(`200% text on a ${width}px phone: page ${r.sw}px in ${r.vw}px; parts past the screen edge ${r.beyond.length}; title-bar buttons cut ${r.cutButtons.length}; windows scrolling sideways ${r.innerScroll.length}`);
    assert.ok(r.sw <= r.vw, `no sideways scrolling (${r.sw} > ${r.vw})`);
    assert.deepEqual(r.beyond, []);
    assert.deepEqual(r.cutButtons, []);
    assert.deepEqual(r.innerScroll, []);
    await context.close();
  });
}

test("calm mode is calmer: less light, no moving lights, waves still", async () => {
  const { page } = await openDemo(browser);
  await page.evaluate(() => window.__kalmex.kit.setPrefs({ calm: "on" }));
  await page.waitForTimeout(300);
  const r = await page.evaluate(() => ({
    light: getComputedStyle(document.documentElement).getPropertyValue("--k-light").trim(),
    waves: window.__kalmex.kit.waves.isRunning(),
    spots: getComputedStyle(document.querySelector("#deck .k-win > svg.k-fr .k-spot")).display,
    edge: +getComputedStyle(document.querySelector("#deck .k-win > svg.k-fr > path.k-edge")).opacity
  }));
  assert.equal(r.light, ".55");
  assert.equal(r.waves, false);
  assert.equal(r.spots, "none");
  assert.ok(r.edge < 0.5);
  await page.context().close();
});

test("Windows high contrast (forced colors): plain outlines replace the light, nothing disappears", async () => {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, forcedColors: "active" });
  const { page } = await openDemo(browser, { context: ctx });
  const r = await page.evaluate(() => ({
    svg: getComputedStyle(document.querySelector("#deck .k-win > svg.k-fr")).display,
    border: getComputedStyle(document.querySelector("#deck .k-win > .k-in")).borderTopStyle,
    btn: getComputedStyle(document.querySelector("#reset > .k-in")).borderTopStyle
  }));
  assert.deepEqual(r, { svg: "none", border: "solid", btn: "solid" });
  await page.locator("#deck").scrollIntoViewIfNeeded();
  await shot(page, "t7-forced-colors");
  lines.push("forced colors: edge light hidden, every window and button keeps a solid system-color outline");
  await ctx.close();
});

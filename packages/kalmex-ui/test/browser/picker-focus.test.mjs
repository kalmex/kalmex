import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { launch, PKG, RESULTS } from "./helpers.mjs";

const sizes = [[1920, 1080], [1366, 768], [390, 844]];
const motions = ["no-preference", "reduce"];
const file = join(RESULTS, "picker-focus.html");
let browser;

before(async () => {
  await build({ entryPoints: [join(PKG, "test/browser/picker-focus-app.jsx")], bundle: true, format: "iife",
    outfile: join(RESULTS, "picker-focus.js"), jsx: "automatic" });
  const src = pathToFileURL(join(PKG, "src")).href;
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Picker keyboard test</title>
<link rel="stylesheet" href="${src}/tokens.css"><link rel="stylesheet" href="${src}/kit.css"></head>
<body class="k-stage"><main id="root"></main><script src="picker-focus.js"></script></body></html>`);
  browser = await launch();
});
after(async () => { await browser?.close(); });

async function focusIs(locator, message) {
  assert.equal(await locator.evaluateAll((nodes) => nodes.includes(document.activeElement)), true, message);
}

const staticFold = "[data-static-fold] > .k-menu__fold";

// Every browser context of this file refuses requests that do not go to this machine.
async function isolated(options) {
  const context = await browser.newContext({ serviceWorkers: "block", ...options });
  await context.route((url) => ["http:", "https:"].includes(url.protocol) && !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname), (route) => route.abort());
  await context.routeWebSocket((url) => !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname), (route) => route.close());
  return context;
}

function triggerFor(page, id) {
  return page.locator(`button[data-picker="${id}"], [data-picker="${id}"] > button`);
}

const pickers = [
  { id: "short", initial: "One", down: "Two", up: "One", first: "One", last: "Three", next: "search", previous: "[data-before]" },
  { id: "search", down: "One", up: "Five", first: "One", last: "Five", next: "roll", previous: '[data-picker="short"] > button' },
  { id: "roll", initial: "Two", down: "Three", up: "Two", first: "One", last: "Three", next: "popover", previous: '[data-picker="search"] > button' },
  { id: "popover", initial: "One", down: "Two", up: "One", first: "One", last: "Three", next: "fold", previous: '[data-picker="roll"] > button' },
  { id: "fold", initial: "One", down: "Two", up: "One", first: "One", last: "Three" },
];

for (const [width, height] of sizes) for (const reducedMotion of motions) {
  for (const picker of pickers) {
    const { id, initial, down, up, first, last, next, previous } = picker;
    test(`${id}: keyboard at ${width}x${height}, motion ${reducedMotion}`, async () => {
      const context = await browser.newContext({ viewport: { width, height }, reducedMotion, serviceWorkers: "block" });
      await context.route((url) => ["http:", "https:"].includes(url.protocol) && !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname), (route) => route.abort());
      await context.routeWebSocket((url) => !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname), (route) => route.close());
      try {
        const page = await context.newPage();
        await page.addInitScript(() => {
          window.earlyFocus = [];
          const focus = HTMLElement.prototype.focus;
          HTMLElement.prototype.focus = function (...args) {
            if (this.closest("[data-k-pop], .k-menu__body") &&
                (getComputedStyle(this).visibility !== "visible" || this.closest("[inert], [hidden]"))) {
              window.earlyFocus.push(this.getAttribute("aria-label") || this.textContent.trim());
            }
            return focus.apply(this, args);
          };
        });
        await page.goto(pathToFileURL(file).href);
        await page.locator(`html${reducedMotion === "reduce" ? '[data-k-motion="reduce"]' : ':not([data-k-motion])'}`).waitFor({ state: "attached" });
        const trigger = triggerFor(page, id);
        const panel = page.locator(id === "fold" ? '[data-picker="fold"] > .k-menu__body' : "[data-k-pop]");
        const option = (label) => panel.locator(`[data-row="${label}"], [data-option="${label}"]`);
        const initialTarget = initial ? option(initial) : panel.getByRole("searchbox");
        const open = async (key) => {
          await trigger.and(page.locator(":not(.is-pressed)")).waitFor();
          await trigger.focus();
          await page.keyboard.press(key);
          await panel.waitFor();
          assert.deepEqual(await page.evaluate(() => window.earlyFocus), [], "focus attempted before the panel or row could take it");
          await focusIs(initialTarget, `${key} opens and transfers focus`);
        };

        if (id === "fold") {
          await open("Enter");
          await page.keyboard.press("Shift+Tab");
          await focusIs(trigger, "Shift+Tab reaches the expanded fold trigger");
          await page.keyboard.press("Escape");
          assert.equal(await trigger.getAttribute("aria-expanded"), "false", "Escape closes an expanded fold from its trigger");
          await focusIs(trigger, "Escape keeps focus on the fold trigger");
        }

        await open("Space");
        if (id === "fold") {
          await page.keyboard.press("Shift+Tab");
          await focusIs(trigger, "Shift+Tab returns to the disclosure button");
          await page.keyboard.press("Tab");
          await focusIs(initialTarget, "Tab re-enters the expanded disclosure");
        }
        await page.keyboard.press("Escape");
        await panel.waitFor({ state: "hidden" });
        await focusIs(trigger, "Escape restores focus to the trigger");

        await open("Enter");
        for (const [key, label] of [["ArrowDown", down], ["ArrowUp", up], ["End", last], ["Home", first], ["End", last]]) {
          await page.keyboard.press(key);
          await focusIs(option(label), `${key} moves to ${label}`);
        }
        await page.keyboard.press("Enter");
        await page.waitForFunction((value) => document.querySelector("[data-picked]").textContent === value, `${id} ${last}`);
        if (id === "fold") {
          await page.keyboard.press("Escape");
          await panel.waitFor({ state: "hidden" });
        } else {
          await panel.waitFor({ state: "detached" });
        }
        await focusIs(trigger, "focus returns to the trigger");

        await open("Enter");
        if (id === "search") await page.keyboard.press("ArrowDown");
        await page.keyboard.press("End");
        if (id === "roll") {
          await page.keyboard.press("Tab");
          await focusIs(panel.locator('[data-roll="later"]'), "Tab reaches the rolling list's Later action");
        }
        await page.keyboard.press("Tab");
        await focusIs(next ? triggerFor(page, next) : page.locator(staticFold), "Tab leaves the list in document order");

        if (previous) {
          await open("Space");
          if (initial && id !== "roll") await page.keyboard.press("Home");
          if (id === "roll") {
            await page.keyboard.press("Home");
            await page.keyboard.press("Shift+Tab");
            await focusIs(panel.locator('[data-roll="earlier"]'), "Shift+Tab reaches the rolling list's Earlier action");
          }
          await page.keyboard.press("Shift+Tab");
          await focusIs(page.locator(previous), "Shift+Tab leaves the list in document order");
        } else {
          await page.keyboard.press("Space");
          await page.getByText("A detail").waitFor();
          await focusIs(page.locator(staticFold), "a disclosure with only text keeps focus on its trigger");
          await page.keyboard.press("Tab");
          await focusIs(page.locator("[data-after]"), "Tab passes the text to the next control");
        }
      } finally {
        await context.close();
      }
    });
  }
}

// Round 3: a mouse or pen opening moves the focus inside exactly as a keyboard opening does (Search, else the
// current row), so a click and then typing searches. A touch opening never focuses a text field (no on-screen
// keyboard) but still moves the focus inside: the current row, or the panel itself. No opening leaves the
// focus on the page body.
const pointerCases = [
  { id: "short", row: "One", down: "Two" },
  { id: "search", row: "Two", search: true },
  { id: "roll", row: "Two", down: "Three" },
  { id: "popover", row: "One", down: "Two", touchPanel: true },
];

async function openWith(page, context, trigger, input) {
  if (input === "mouse") return trigger.click();
  if (input === "touch") return trigger.tap();
  // a pen: the same press and release a mouse sends, with the pen pointer type
  const cdp = await context.newCDPSession(page);
  const box = await trigger.boundingBox();
  const at = { x: box.x + box.width / 2, y: box.y + box.height / 2, button: "left", clickCount: 1, pointerType: "pen" };
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", ...at });
  await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", ...at });
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", ...at });
  await cdp.detach();
}

for (const [width, height] of sizes) for (const reducedMotion of motions) {
  for (const { id, row, down, search, touchPanel } of pointerCases) {
    test(`${id}: mouse, pen and touch at ${width}x${height}, motion ${reducedMotion}`, async () => {
      const context = await isolated({ viewport: { width, height }, reducedMotion, hasTouch: true });
      try {
        const page = await context.newPage();
        await page.addInitScript(() => {
          window.earlyFocus = [];
          window.pointerTypes = [];
          document.addEventListener("pointerdown", (e) => window.pointerTypes.push(e.pointerType), true);
          const focus = HTMLElement.prototype.focus;
          HTMLElement.prototype.focus = function (...args) {
            if (this.closest("[data-k-pop]") && getComputedStyle(this).visibility !== "visible") window.earlyFocus.push(this.tagName);
            return focus.apply(this, args);
          };
        });
        await page.goto(pathToFileURL(file).href);
        await page.locator(`html${reducedMotion === "reduce" ? '[data-k-motion="reduce"]' : ':not([data-k-motion])'}`).waitFor({ state: "attached" });
        const trigger = triggerFor(page, id);
        const panel = page.locator("[data-k-pop]");
        const option = (label) => panel.locator(`[data-row="${label}"], [data-option="${label}"]`);
        // Make previous keyboard use distinct from the pointer action opening the picker.
        await page.locator("[data-before]").press("Enter");
        for (const input of ["mouse", "pen", "touch"]) {
          await trigger.and(page.locator(":not(.is-pressed)")).waitFor();
          await openWith(page, context, trigger, input);
          await panel.waitFor();
          await page.waitForFunction(() => document.querySelector("[data-k-pop]")?.contains(document.activeElement), null, { timeout: 2000 }).catch(() => {});
          const where = await page.evaluate(() => {
            const a = document.activeElement;
            return { body: a === document.body, inside: !!document.querySelector("[data-k-pop]")?.contains(a),
              text: a.matches('input:not([type="button"], [type="checkbox"], [type="radio"]), textarea, select, [contenteditable="true"]') };
          });
          assert.equal(where.body, false, `${input} opening leaves the focus on the page body`);
          assert.equal(where.inside, true, `${input} opening moves the focus inside the list`);
          assert.deepEqual(await page.evaluate(() => window.earlyFocus), [], `${input}: focus attempted before the panel could take it`);
          if (input === "touch") {
            assert.equal(where.text, false, "touch opening focuses a text field (raises the on-screen keyboard)");
            await focusIs(touchPanel ? panel : option(row), "touch opening focuses the current row or the panel");
            if (search) {
              await panel.getByRole("searchbox").tap();
              await focusIs(panel.getByRole("searchbox"), "a tap on Search then focuses it as usual");
            }
          } else if (search) {
            await focusIs(panel.getByRole("searchbox"), `${input} opening focuses Search, as a keyboard opening does`);
            await page.keyboard.type("Fo");
            assert.equal(await panel.getByRole("searchbox").inputValue(), "Fo", `${input} opening: typing at once goes into Search`);
          } else {
            await focusIs(option(row), `${input} opening focuses the current row, as a keyboard opening does`);
            await page.keyboard.press("ArrowDown");
            await focusIs(option(down), `${input} opening: ArrowDown moves at once`);
          }
          await page.keyboard.press("Escape");
          await panel.waitFor({ state: "detached" });
          await focusIs(trigger, `${input}: Escape returns the focus to the trigger`);
        }
        assert.ok((await page.evaluate(() => window.pointerTypes)).includes("pen"), "the pen opening sent a pen pointer");
      } finally {
        await context.close();
      }
    });
  }
}

// Escape on a fold inside a kit Window or Dialog closes the fold only; the host stays open.
for (const [width, height] of sizes) for (const reducedMotion of motions) {
  test(`fold inside a Window and a Dialog: Escape closes only the fold at ${width}x${height}, motion ${reducedMotion}`, async () => {
    const context = await isolated({ viewport: { width, height }, reducedMotion });
    try {
      const page = await context.newPage();
      await page.goto(pathToFileURL(file).href);
      await page.locator(`html${reducedMotion === "reduce" ? '[data-k-motion="reduce"]' : ':not([data-k-motion])'}`).waitFor({ state: "attached" });
      for (const host of ["window", "dialog"]) {
        const box = page.locator(host === "window" ? '[data-host="window"]' : '[data-k-dialog="host-dialog"]');
        if (host === "dialog") {
          await page.locator("[data-open-dialog]").click();
          await box.waitFor();
        }
        const trigger = page.locator(`[data-host-fold="${host}"] > .k-menu__fold`);
        const row = page.locator(`[data-host-row="${host}"]`);
        for (const how of ["click", "Enter"]) {
          await trigger.scrollIntoViewIfNeeded();
          if (how === "click") await trigger.click();
          else await trigger.press("Enter");
          assert.equal(await trigger.getAttribute("aria-expanded"), "true", `${host} fold opens by ${how}`);
          if (how === "Enter") await focusIs(row, `${host} fold: Enter moves the focus into the fold`);
          await page.keyboard.press("Escape");
          assert.equal(await box.count(), 1, `${host} fold: Escape on the fold also closed the ${host} (${how})`);
          assert.equal(await trigger.getAttribute("aria-expanded"), "false", `${host} fold: Escape closes the fold (${how})`);
          await focusIs(trigger, `${host} fold: Escape keeps the focus on the fold trigger (${how})`);
        }
        // the host itself still closes with Escape once no fold is open
        await page.keyboard.press("Escape");
        await box.waitFor({ state: "detached" });
      }
    } finally {
      await context.close();
    }
  });
}

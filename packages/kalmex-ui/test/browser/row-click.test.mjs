// A clickable row counts only its own clicks (S18.388 join, 20 Dec): a button inside the row, or a dialog that button
// opened (a portal, outside the row on the page but inside it for React's events), never opens the row as well.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { build } from "esbuild";
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { launch, PKG, RESULTS } from "./helpers.mjs";

let browser;
before(async () => {
  await build({ entryPoints: [join(PKG, "test", "browser", "row-click-app.jsx")], bundle: true, format: "iife",
    outfile: join(RESULTS, "row-click-app.js"), jsx: "automatic", define: { "process.env.NODE_ENV": '"development"' }, logLevel: "error" });
  const src = pathToFileURL(join(PKG, "src")).href;
  writeFileSync(join(RESULTS, "row-click.html"), `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Row</title>
<link rel="stylesheet" href="${src}/tokens.css"><link rel="stylesheet" href="${src}/kit.css"></head>
<body class="k-stage"><div id="root"></div><script src="row-click-app.js"></script></body></html>`);
  browser = await launch();
});
after(async () => { await browser.close(); });

test("a row opens on its own cell, never from its button or the dialog the button opened", async () => {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  await page.goto(pathToFileURL(join(RESULTS, "row-click.html")).href);
  const count = () => page.evaluate(() => [window.rowClicks, window.confirmed]);
  await page.locator('[data-testid="cell"]').click();
  assert.deepEqual(await count(), [1, 0], "a click on the row's cell opens the row");
  await page.locator('[data-testid="trash"]').click();
  await page.locator('[data-testid="confirm"]').waitFor();
  assert.deepEqual(await count(), [1, 0], "the trash button does not open the row");
  await page.locator('[data-testid="confirm"]').click();
  assert.deepEqual(await count(), [1, 1], "the confirm in the dialog does not open the row");
  await page.locator('[data-testid="trash"]').focus();
  await page.keyboard.press("Enter");
  await page.locator('[data-testid="confirm"]').waitFor();
  assert.deepEqual(await count(), [1, 1], "Enter on the trash button does not open the row");
  // Enter on the row itself is not checked here: a row is display: contents, so Chrome never focuses it (FIX-LIST 20 Dec)
  await page.close();
});

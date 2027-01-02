// Shared helpers for the browser checks: a real Chrome or Edge already on this machine, driven
// headless by playwright-core (dev tool only; the kit itself has no dependencies).

import { chromium } from "playwright-core";
import { existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
export const PKG = join(here, "..", "..");
export const RESULTS = join(PKG, "test-results");
mkdirSync(RESULTS, { recursive: true });

const CANDIDATES = [
  process.env.KALMEX_BROWSER,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser"
].filter(Boolean);

export function browserPath() {
  const p = CANDIDATES.find((c) => existsSync(c));
  if (!p) throw new Error("No Chrome or Edge found. Set KALMEX_BROWSER to a Chromium-based browser.");
  return p;
}

export async function launch(opts = {}) {
  return chromium.launch({
    executablePath: browserPath(),
    headless: opts.headless !== false,
    args: ["--allow-file-access-from-files", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", ...(process.env.KALMEX_BROWSER_EXTRA || "").split(" ").filter(Boolean), ...(opts.args || [])]
  });
}

/** Open the demo (or a copy of the kit in another folder). viewport: { width, height }; contrast: "more" is the calm mode. */
export async function openDemo(browser, { viewport = { width: 1280, height: 900 }, pkgDir = PKG, reducedMotion = "no-preference", contrast = null, context } = {}) {
  const ctx = context || await browser.newContext({ viewport, reducedMotion, contrast, deviceScaleFactor: 1 });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto(pathToFileURL(join(pkgDir, "demo", "index.html")).href, { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.waitForFunction(() => window.KalmexUI && document.querySelectorAll(".k-win > svg.k-fr").length === 2);
  await page.evaluate(() => document.fonts && document.fonts.ready);
  await page.waitForTimeout(300);
  return { page, ctx, errors };
}

/** Turn the demo from right to left, or back. */
export async function turn(page) {
  await page.locator("#direction").click();
  await page.waitForTimeout(400);
}

export async function shot(page, name, opts = {}) {
  const path = join(RESULTS, name + ".png");
  await page.screenshot({ path, ...opts });
  return path;
}

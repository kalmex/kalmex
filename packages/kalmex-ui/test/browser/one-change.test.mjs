// Go / no-go 6. One change, everywhere: change the cyan, the glass blur and the edge-light strength
// in the kit settings (tokens.css only) and every screen shows all three.
import test, { before, after } from "node:test";
import assert from "node:assert/strict";
import { cpSync, mkdtempSync, readFileSync, writeFileSync, rmSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { tmpdir } from "node:os";
import { launch, openDemo, PKG, shot } from "./helpers.mjs";
import { checkScreens } from "../../scripts/check-screens.mjs";

const NEW = { cyan: "#ff3df0", blur: "8px", light: ".35" };
let browser, copy;

function listFiles(dir) {
  const out = [];
  const walk = (d) => readdirSync(d).forEach((n) => {
    const p = join(d, n);
    statSync(p).isDirectory() ? walk(p) : out.push(relative(dir, p));
  });
  walk(dir);
  return out.sort();
}

before(async () => {
  browser = await launch();
  copy = mkdtempSync(join(tmpdir(), "kalmex-one-change-"));
  for (const d of ["src", "demo", "dist", "assets"]) cpSync(join(PKG, d), join(copy, d), { recursive: true });
  const file = join(copy, "src", "tokens.css");
  let t = readFileSync(file, "utf8");
  const set = (name, value) => {
    const re = new RegExp(`(\\n  ${name}:\\s*)[^;]+;`);
    assert.ok(re.test(t), `${name} found in the :root block`);
    t = t.replace(re, `$1${value};`);
  };
  set("--k-cyan", NEW.cyan);
  set("--k-glass-blur", NEW.blur);
  set("--k-light", NEW.light);
  writeFileSync(file, t);
});
after(async () => {
  await browser.close();
  rmSync(copy, { recursive: true, force: true });
});

test("only the settings file differs", () => {
  const a = listFiles(join(PKG, "src")).concat(listFiles(join(PKG, "demo")).map((f) => "demo/" + f));
  const changed = [];
  for (const f of listFiles(join(copy, "src"))) {
    if (readFileSync(join(PKG, "src", f), "utf8") !== readFileSync(join(copy, "src", f), "utf8")) changed.push("src/" + f);
  }
  for (const f of listFiles(join(copy, "demo"))) {
    if (readFileSync(join(PKG, "demo", f), "utf8") !== readFileSync(join(copy, "demo", f), "utf8")) changed.push("demo/" + f);
  }
  assert.deepEqual(changed, ["src/tokens.css"]);
  assert.ok(a.length > 5);
});

test("no colors or glass are written in the screens", () => {
  assert.deepEqual(checkScreens([join(copy, "demo")]), []);
});

async function inspect(page) {
  return page.evaluate(() => {
    const cs = (el, p) => getComputedStyle(el).getPropertyValue(p).trim();
    const winStops = [...document.querySelectorAll(".k-win:not(.k-tone-gold) > svg.k-fr linearGradient stop:first-child")].map((s) => getComputedStyle(s).stopColor);
    const labels = [...document.querySelectorAll(".k-win:not(.k-tone-gold) .k-win__bar .k-label, .k-section__head .k-label")].filter((l) => l.offsetParent).map((l) => getComputedStyle(l).color);
    const chipDots = [...document.querySelectorAll(".k-chip:not([class*='--'])")].filter((c) => c.offsetParent).map((c) => getComputedStyle(c, "::before").backgroundColor);
    const glass = [...document.querySelectorAll(".k > .k-in")].filter((n) => n.offsetParent).map((n) => getComputedStyle(n).backdropFilter);
    const winEdges = [...document.querySelectorAll(".k-win > svg.k-fr > path.k-edge, .k-panel > svg.k-fr > path.k-edge")].filter((p) => p.closest(".k").offsetParent).map((p) => +getComputedStyle(p).opacity);
    const btnEdges = [...document.querySelectorAll(".k-btn:not([aria-pressed=true]) > svg.k-fr > path.k-edge")].filter((p) => p.closest(".k").offsetParent).map((p) => +getComputedStyle(p).opacity);
    const backs = [...document.querySelectorAll(".k-win > svg.k-bl .k-back")].filter((p) => p.closest(".k").offsetParent).map((p) => +getComputedStyle(p).opacity);
    return { winStops, labels, chipDots, glass, winEdges, btnEdges, backs, cyan: cs(document.documentElement, "--k-cyan") };
  });
}

test("every screen shows the new cyan, the new glass blur and the new light strength", async () => {
  const { page } = await openDemo(browser, { pkgDir: copy, viewport: { width: 1280, height: 900 } });
  await page.mouse.move(0, 0);
  const screens = [["home", ""], ["center", "#center=money"]];
  for (const [name, hash] of screens) {
    if (hash) { await page.evaluate((h) => { location.hash = h; }, hash); await page.waitForTimeout(500); }
    const r = await inspect(page);
    const pink = "rgb(255, 61, 240)";
    if (name === "home") {
      assert.ok(r.winStops.length >= 6 && r.winStops.every((c) => c === pink), `edges: ${r.winStops}`);
      assert.ok(r.chipDots.length >= 1 && r.chipDots.every((c) => c === pink), `chip dots: ${r.chipDots}`);
      assert.ok(r.btnEdges.length >= 3 && r.btnEdges.every((o) => Math.abs(o - 0.55 * 0.35) < 0.002), `button edges: ${r.btnEdges}`);
      assert.ok(r.backs.every((o) => Math.abs(o - 0.28 * 0.35) < 0.002), `backlights: ${r.backs}`);
    }
    assert.ok(r.labels.length >= 1 && r.labels.every((c) => c === pink), `${name} labels: ${r.labels}`);
    assert.ok(r.glass.length >= 2 && r.glass.every((f) => f.includes(`blur(${NEW.blur})`)), `${name} glass: ${r.glass.slice(0, 3)}`);
    assert.ok(r.winEdges.length >= 1 && r.winEdges.every((o) => Math.abs(o - 0.5 * 0.35) < 0.002), `${name} edges: ${r.winEdges}`);
    await shot(page, `t6-after-${name}`);
  }
  await page.context().close();
});

test("the whole cyan family follows the one setting (no old blue left anywhere)", async () => {
  const { page } = await openDemo(browser, { pkgDir: copy, viewport: { width: 1280, height: 900 } });
  const old = ["31, 212, 255", "21, 146, 255", "127, 230, 255", "184, 241, 255", "239, 252, 255", "30, 200, 255", "29, 200, 255", "217, 248, 255", "217, 247, 255"];
  const found = await page.evaluate((oldList) => {
    const props = ["color", "background-color", "background-image", "border-top-color", "box-shadow", "text-shadow", "outline-color", "stroke", "fill", "stop-color", "scrollbar-color"];
    const re = /color\(srgb ([\d.]+) ([\d.]+) ([\d.]+)(?: \/ [\d.]+)?\)/g;
    const norm = (v) => v.replace(re, (m, r, g, b) => `rgb(${Math.round(r * 255)}, ${Math.round(g * 255)}, ${Math.round(b * 255)})`);
    const hits = new Set();
    for (const el of document.querySelectorAll("*")) {
      for (const pe of [null, "::before", "::after"]) {
        const cs = getComputedStyle(el, pe);
        for (const p of props) {
          const v = norm(cs.getPropertyValue(p));
          for (const o of oldList) if (v.includes(o)) hits.add(`${o} in ${p} of ${el.tagName.toLowerCase()}.${String(el.className.baseVal ?? el.className).split(" ")[0]}${pe || ""}`);
        }
      }
    }
    return [...hits];
  }, old);
  assert.deepEqual(found, []);
  await page.context().close();
});

test("before, for comparison", async () => {
  const { page } = await openDemo(browser, { viewport: { width: 1280, height: 900 } });
  await page.mouse.move(0, 0);
  const r = await inspect(page);
  assert.ok(r.winStops.every((c) => c === "rgb(31, 212, 255)"));
  assert.ok(r.glass.every((f) => f.includes("blur(36px)")));
  assert.ok(r.winEdges.every((o) => Math.abs(o - 0.5) < 0.002));
  await shot(page, "t6-before-home");
  await page.context().close();
});

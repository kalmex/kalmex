// "One source for the whole system": every color, the glass, the edge light, the shapes, the corners
// and the motion live only in tokens.css; parts read them; screens never style themselves.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync, mkdtempSync, writeFileSync, rmSync, existsSync } from "node:fs";
import { join, extname } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { checkScreens } from "../scripts/check-screens.mjs";

const PKG = fileURLToPath(new URL("..", import.meta.url));
const read = (p) => readFileSync(join(PKG, p), "utf8");
const tokens = read("src/tokens.css");
const kit = read("src/kit.css");
// every stylesheet of the kit except the settings: kit.css and the sheets it imports (glass.css, orb-phase.css, ...)
const SHEETS = readdirSync(join(PKG, "src")).filter((n) => n.endsWith(".css") && n !== "tokens.css").sort();
const sheets = SHEETS.map((n) => read("src/" + n)).join("\n");

function files(dir, exts) {
  const out = [];
  const walk = (d) => {
    for (const n of readdirSync(d)) {
      if (["node_modules", "test-results", ".git"].includes(n)) continue;
      const p = join(d, n);
      if (statSync(p).isDirectory()) walk(p);
      else if (!exts || exts.includes(extname(p))) out.push(p);
    }
  };
  walk(dir);
  return out;
}

const stripComments = (css) => css.replace(/\/\*[\s\S]*?\*\//g, "");

test("the kit's stylesheets write no colors themselves: every color comes from a setting", () => {
  for (const n of ["kit.css", "glass.css", "orb-phase.css"]) assert.ok(SHEETS.includes(n), n);
  for (const n of SHEETS) for (const m of read("src/" + n).matchAll(/@import\s+"\.\/([\w.-]+)"/g)) assert.ok(SHEETS.includes(m[1]), `${n} imports ${m[1]}: guarded`);
  for (const n of SHEETS) {
    const css = stripComments(read("src/" + n));
    assert.deepEqual(css.match(/#[0-9a-fA-F]{3,8}\b/g), null, `${n}: no hex colors`);
    assert.deepEqual(css.match(/\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color-mix|color)\(/g), null, `${n}: no color functions`);
  }
});

test("kit.css and glass.css write no glass or light strength themselves", () => {
  const css = stripComments(kit + "\n" + read("src/glass.css"));
  for (const m of css.matchAll(/backdrop-filter\s*:\s*([^;]+);/g)) assert.ok(!/blur\(\d/.test(m[1]), m[0]);
  for (const m of css.matchAll(/\bopacity\s*:\s*calc\(([^;]+)\);/g)) assert.ok(/var\(--k-light\)/.test(m[1]), `light opacity follows --k-light: ${m[0]}`);
});

test("every kit variable used is defined", () => {
  const defined = new Set([...tokens.matchAll(/(--k-[\w-]+)\s*:/g), ...sheets.matchAll(/(--k-[\w-]+)\s*:/g)].map((m) => m[1]));
  // set by the kit's scripts on the fly
  for (const n of ["--k-piece-tx", "--k-piece-ty", "--k-piece-s", "--k-text-scale"]) defined.add(n);
  const used = new Set();
  for (const f of [...files(join(PKG, "src"), [".css", ".js", ".jsx"])]) {
    for (const m of readFileSync(f, "utf8").matchAll(/var\((--k-[\w-]+)/g)) used.add(m[1]);
  }
  const missing = [...used].filter((n) => !defined.has(n));
  assert.deepEqual(missing, []);
});

test("the kit's scripts hold no look values (colors come from tokens.css)", () => {
  for (const f of files(join(PKG, "src"), [".js", ".jsx"])) {
    if (f.endsWith("waves-shader.js")) continue; // the copied HUD shader keeps its own line colors
    const code = readFileSync(f, "utf8").replace(/rgba\(0,0,0,0\)/g, "");
    assert.equal(/#[0-9a-fA-F]{6}\b/.test(code), false, `${f}: hex color`);
    assert.equal(/\brgba?\(\s*\d/.test(code), false, `${f}: rgb color`);
  }
});

test("the test screen is clean: no colors, glass, light, shapes or inline styles", () => {
  assert.deepEqual(checkScreens([join(PKG, "demo")]), []);
});

test("the screen guard catches a screen that styles itself", () => {
  const dir = mkdtempSync(join(tmpdir(), "kalmex-guard-"));
  try {
    writeFileSync(join(dir, "bad.jsx"), [
      'const a = <div style={{ color: "#1fd4ff" }} />;',
      'el.style.boxShadow = "0 0 8px rgba(31,212,255,.5)";',
      ".x { backdrop-filter: blur(20px); border-radius: 4px }",
      "const t = \"wait \u2014 no\";",
      'const ok = document.querySelector("#deck");'
    ].join("\n"));
    const found = checkScreens([dir]);
    const rules = new Set(found.map((f) => f.rule));
    for (const r of ["inline-style", "color-hex", "color-fn", "glass", "light", "shape", "long-dash", "style-prop"]) assert.ok(rules.has(r), r);
    assert.ok(!found.some((f) => f.line === 5), "an id selector is not a color");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("no long dashes and no old product name anywhere in the kit", () => {
  const oldName = new RegExp("(^|[^a-z])" + String.fromCharCode(97, 112, 101, 120) + "([^a-z]|$)", "i");
  const docs = join(PKG, "..", "..", "docs", "kit");
  const all = [...files(PKG), ...(existsSync(docs) ? files(docs) : [])]
    .filter((f) => [".js", ".mjs", ".jsx", ".css", ".html", ".md", ".json"].includes(extname(f)) && !f.includes("package-lock"));
  for (const f of all) {
    const text = readFileSync(f, "utf8");
    assert.equal(/[\u2013\u2014]/.test(text), false, `${f}: long dash`);
    assert.equal(oldName.test(text), false, `${f}: old product name`);
  }
});

test("the tokens file has the calm and reduced-motion overrides", () => {
  assert.match(tokens, /:root\[data-k-calm\]\s*\{[\s\S]*--k-light:/);
  assert.match(tokens, /:root\[data-k-motion="reduce"\]\s*\{[\s\S]*--k-bg-run:\s*0/);
});

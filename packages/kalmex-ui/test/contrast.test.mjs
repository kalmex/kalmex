// Text contrast (WCAG 2.2 AA: 4.5 to 1 for normal text) for every text setting, in a worst-case model:
// the brightest stop of the frosted glass, the grain at full strength, over the brightest part of the
// stage. The calm high-contrast mode must pass even this. The real rendered contrast of the default
// look is measured in the browser check (test/browser/access.test.mjs), which is the one to trust.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { parseColor } from "../src/js/settings.js";

const tokens = readFileSync(new URL("../src/tokens.css", import.meta.url), "utf8");

function block(selector) {
  const i = tokens.indexOf(selector + " {");
  const j = tokens.indexOf("\n}", i);
  return tokens.slice(i, j);
}
function readTokens(text) {
  const out = {};
  for (const m of text.matchAll(/(--k-[\w-]+)\s*:\s*([^;]+);/g)) out[m[1]] = m[2].trim();
  return out;
}
const BASE = readTokens(block(":root"));
const CALM = { ...BASE, ...readTokens(block(":root[data-k-calm]")) };

// Settings may name other settings (var) and mix them (color-mix in srgb, with a color or transparent):
// they are resolved the way the browser does, so derived colors are measured like literal ones.
function rgbaOf(s) {
  s = s.trim();
  if (s === "transparent") return { r: 0, g: 0, b: 0, a: 0 };
  const m = s.match(/^color\(srgb ([^)]*)\)$/);
  if (m) { const p = m[1].trim().split(/\s+/).map(Number); return { r: p[0] * 255, g: p[1] * 255, b: p[2] * 255, a: 1 }; }
  return parseColor(s);
}
const asText = (c) => `color(srgb ${c.r / 255} ${c.g / 255} ${c.b / 255})` + (c.a < 1 ? `@${c.a}` : "");
function resolveValue(T, v) {
  let s = String(v);
  for (let i = 0; i < 8 && /var\(--/.test(s); i++) s = s.replace(/var\((--[\w-]+)\)/g, (_, n) => T[n] ?? "");
  const mix = /color-mix\(in srgb,\s*([^,]+?)\s+([\d.]+)%,\s*([^,()]+(?:\([^()]*\))?)\)/;
  for (let i = 0; i < 20 && mix.test(s); i++) {
    s = s.replace(mix, (_, a, p, b) => {
      const [ca, al] = a.split("@"), A = rgbaOf(ca), B = rgbaOf(b.split("@")[0]), w = Number(p) / 100;
      if (B.a === 0) return asText({ r: A.r, g: A.g, b: A.b, a: (al ? Number(al) : A.a) * w });
      return asText({ r: A.r * w + B.r * (1 - w), g: A.g * w + B.g * (1 - w), b: A.b * w + B.b * (1 - w), a: 1 });
    });
  }
  return s;
}
const colorsIn = (v, T = BASE) => [...resolveValue(T, v).matchAll(/color\(srgb [^)]*\)(?:@[\d.]+)?|rgba?\([^)]*\)|#[0-9a-fA-F]{3,8}\b/g)].map((m) => {
  const [c, al] = m[0].split("@");
  const x = rgbaOf(c);
  return al ? { ...x, a: Number(al) } : x;
});
const over = (top, under) => ({
  r: top.r * top.a + under.r * (1 - top.a),
  g: top.g * top.a + under.g * (1 - top.a),
  b: top.b * top.a + under.b * (1 - top.a), a: 1
});
const lin = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
const lum = (c) => 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };

// the brightest stage color (center of the radial glow), lifted by the glass brightness setting
function backdrop(T) {
  const stage = parseColor(T.__ground || "#122c43");
  const k = parseFloat(T["--k-glass-brightness"]) || 1;
  return { r: Math.min(255, stage.r * k), g: Math.min(255, stage.g * k), b: Math.min(255, stage.b * k), a: 1 };
}
// every stop of the glass tint, with the grain at its strongest (6% white), over the backdrop
function glassSpots(T, tintName = "--k-glass-tint") {
  const tints = colorsIn(T[tintName]);
  const grain = T["--k-glass-grain"] === "none" ? null : { r: 255, g: 255, b: 255, a: 0.06 };
  return tints.map((tint) => {
    let c = backdrop(T);
    if (grain) c = over(grain, c);
    return over(tint, c);
  });
}
const worst = (fg, bgs) => Math.min(...bgs.map((bg) => ratio(fg, bg)));
const col = (T, name) => colorsIn(T[name], T)[0];

function measure(T) {
  const glass = glassSpots(T);
  const goldGlass = glassSpots(T, "--k-glass-tint-gold");
  const stage = [parseColor("#122c43"), parseColor("#0a1c32")];
  const chip = glass.map((g) => over(colorsIn(T["--k-chip-fill"])[0], g));
  const btn = glass.flatMap((g) => colorsIn(T["--k-btn-fill"]).map((f) => over(f, g)));
  const main = glass.flatMap((g) => colorsIn(T["--k-btn-main-fill"], T).map((f) => over(f, g)));
  const ibtn = glass.map((g) => over(colorsIn(T["--k-ibtn-fill"])[0], g));
  return {
    "title text on glass": worst(col(T, "--k-text"), glass),
    "body text on glass": worst(col(T, "--k-body"), glass),
    "muted text on glass": worst(col(T, "--k-muted"), glass),
    "muted text on the stage": worst(col(T, "--k-muted"), stage),
    "footer text on the stage": worst(col(T, "--k-faint"), stage),
    "cyan label on glass": worst(col(T, "--k-cyan"), glass),
    "gold label on gold glass": worst(col(T, "--k-gold"), goldGlass),
    "green label on glass": worst(col(T, "--k-ok"), glass),
    "red label on glass": worst(col(T, "--k-bad"), glass),
    "chip text": worst(col(T, "--k-chip-text"), chip),
    "button text": worst(col(T, "--k-btn-text"), btn),
    "main button text": worst(col(T, "--k-btn-main-text"), main),
    "icon button icon": worst(col(T, "--k-ibtn-text"), ibtn)
  };
}

const AA = 4.5;
const base = measure(BASE);
const calm = measure(CALM);

test("contrast report", () => {
  const rows = Object.keys(base).map((k) => `${k.padEnd(28)} default ${base[k].toFixed(2).padStart(5)}   calm ${calm[k].toFixed(2).padStart(5)}`);
  const report = ["Text contrast, worst case (WCAG AA needs 4.50)", ...rows].join("\n");
  mkdirSync(new URL("../test-results/", import.meta.url), { recursive: true });
  writeFileSync(new URL("../test-results/contrast.txt", import.meta.url), report + "\n");
  console.log(report);
});

test("a printed document: its words, its headings and its links pass WCAG AA on the paper", () => {
  const all = readTokens(tokens);              // the paper has its own block of settings
  for (const name of ["--k-print-ink", "--k-print-muted", "--k-print-accent"]) {
    const got = ratio(col(all, name), col(all, "--k-print-paper"));
    assert.ok(got >= 4.5, `${name}: ${got.toFixed(2)}`);
  }
});

test("calm high-contrast mode: every text passes WCAG AA", () => {
  for (const [k, v] of Object.entries(calm)) assert.ok(v >= AA, `${k}: ${v.toFixed(2)}`);
});

test("default look: titles, body text, labels and buttons pass WCAG AA", () => {
  for (const k of ["title text on glass", "body text on glass", "gold label on gold glass", "green label on glass",
    "chip text", "button text", "main button text", "icon button icon"]) {
    assert.ok(base[k] >= AA, `${k}: ${base[k].toFixed(2)}`);
  }
});

export { measure, BASE, CALM, glassSpots, ratio };

test("derived colors are measured, not skipped: the main button fill resolves to its two shipped colors", () => {
  const fill = colorsIn(BASE["--k-btn-main-fill"]);
  assert.equal(fill.length, 2);
  const near = (c, r, g, b, a) => Math.abs(c.r - r) < 0.6 && Math.abs(c.g - g) < 0.6 && Math.abs(c.b - b) < 0.6 && Math.abs(c.a - a) < 0.001;
  assert.ok(near(fill[0], 236, 198, 124, 0.94), JSON.stringify(fill[0]));
  assert.ok(near(fill[1], 210, 160, 82, 0.92), JSON.stringify(fill[1]));
  for (const [name, hex] of [["--k-gold-soft", "#f6d08a"], ["--k-gold-bright", "#ffd58c"], ["--k-gold-deep", "#f09a2a"], ["--k-gold-ember", "#e8902a"],
    ["--k-gold-ice", "#ffe7b8"], ["--k-gold-core", "#fff4d8"], ["--k-gold-back", "#f0b24a"]]) {
    const c = col(BASE, name), w = parseColor(hex);
    assert.ok(near(c, w.r, w.g, w.b, 1), `${name} ${JSON.stringify(c)} vs ${hex}`);
  }
});

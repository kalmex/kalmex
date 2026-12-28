import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  parseNumber, parseTime, parseLength, parseColor, toRgba, readSettings,
  FRAME_SCHEMA, MOTION_SCHEMA, DECK_SCHEMA, BACKGROUND_SCHEMA
} from "../src/js/settings.js";
import { summarizeFrames } from "../src/js/perf.js";
import { sparkPoints, sparkRange } from "../src/js/spark.js";

const tokens = readFileSync(new URL("../src/tokens.css", import.meta.url), "utf8");
const kit = readFileSync(new URL("../src/kit.css", import.meta.url), "utf8");

test("values from the settings file are read correctly", () => {
  assert.equal(parseNumber(" .42 "), 0.42);
  assert.equal(parseNumber("", 7), 7);
  assert.equal(parseTime("260"), 260);
  assert.equal(parseTime(".38s"), 380);
  assert.equal(parseTime("120ms"), 120);
  assert.equal(parseLength("4.125rem", { rootPx: 16 }), 66);
  assert.equal(parseLength("4.125rem", { rootPx: 32 }), 132, "rows grow with the text size");
  assert.equal(parseLength("16px"), 16);
  assert.equal(parseLength("2em", { rootPx: 16, emPx: 10 }), 20);
});

test("colors resolve for the canvas", () => {
  assert.deepEqual(parseColor("#1fd4ff"), { r: 31, g: 212, b: 255, a: 1 });
  assert.deepEqual(parseColor("#fff"), { r: 255, g: 255, b: 255, a: 1 });
  assert.deepEqual(parseColor("rgba(31, 212, 255, 0.8)"), { r: 31, g: 212, b: 255, a: 0.8 });
  assert.deepEqual(parseColor("rgb(31 212 255 / 50%)"), { r: 31, g: 212, b: 255, a: 0.5 });
  const mix = parseColor("color(srgb 0.121569 0.831373 1 / 0.8)");
  assert.equal(Math.round(mix.g), 212);
  assert.equal(mix.a, 0.8);
  assert.equal(toRgba(parseColor("#1fd4ff")), "rgba(31,212,255,1)");
  assert.equal(parseColor("nonsense"), null);
});

test("every setting the scripts read is defined in tokens.css or set by a part in kit.css", () => {
  const defined = new Set([...tokens.matchAll(/(--k-[\w-]+)\s*:/g), ...kit.matchAll(/(--k-[\w-]+)\s*:/g)].map((m) => m[1]));
  for (const schema of [FRAME_SCHEMA, MOTION_SCHEMA, DECK_SCHEMA, BACKGROUND_SCHEMA]) {
    for (const [name] of Object.values(schema)) assert.ok(defined.has(name), `${name} is defined`);
  }
});

test("schemas read typed values with fallbacks", () => {
  const style = { getPropertyValue: (n) => ({ "--k-deck-row": "4.125rem", "--k-deck-cols": " 12", "--k-spin-timeout": "1.6s" })[n] || "" };
  const d = readSettings(style, DECK_SCHEMA, { rootPx: 16 });
  assert.equal(d.row, 66);
  assert.equal(d.cols, 12);
  assert.equal(d.gap, 16, "fallback when missing");
  assert.equal(readSettings(style, MOTION_SCHEMA).timeout, 1600);
});

test("frame measurement summary", () => {
  const s = summarizeFrames(Array(60).fill(16.67));
  assert.equal(s.fps, 60);
  assert.equal(s.slowFrames, 0);
  const slow = summarizeFrames([...Array(50).fill(16.7), ...Array(10).fill(40)]);
  assert.equal(slow.slowFrames, 10);
  assert.ok(slow.fps < 50);
  assert.equal(summarizeFrames([]).frames, 0);
});

test("trend line matches the reference drawing box", () => {
  const v = [31, 33, 32, 35, 34, 37, 39, 38, 41, 43, 42, 45, 46, 48.2];
  const r = sparkRange(v);
  assert.ok(Math.abs(r.lo - 30) < 0.1 && Math.abs(r.hi - 49) < 0.1, "about 30 to 49 like the reference");
  const pts = sparkPoints(v, 400, 46, { lo: 30, hi: 49 });
  assert.deepEqual(pts[0].map((n) => +n.toFixed(2)), [2, +(3 + 40 - (1 / 19) * 40).toFixed(2)]);
  assert.equal(pts.at(-1)[0], 394);
});

test("the waves follow the kit lights: no change with the shipped lights, a hue turn with another", async () => {
  const { lightShift, toHsv } = await import("../src/js/settings.js");
  const drawn = { r: 31, g: 212, b: 255 };
  assert.deepEqual(lightShift(drawn, { r: 31, g: 212, b: 255 }), [0, 1, 1]);
  assert.deepEqual(lightShift(drawn, { r: 31.2, g: 211.8, b: 255 }), [0, 1, 1]);
  const magenta = lightShift(drawn, { r: 255, g: 61, b: 240 });
  const turned = (toHsv(drawn).h + magenta[0] + 1) % 1;
  assert.ok(Math.abs(turned - toHsv({ r: 255, g: 61, b: 240 }).h) < 1e-9);
  assert.ok(Math.abs(magenta[0]) <= 0.5);
  assert.deepEqual(lightShift(null, drawn), [0, 1, 1]);
});

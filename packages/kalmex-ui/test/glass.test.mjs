// The approved glass variants (DESIGN-BUILD): gold glass only when asked for by name (a pending approval).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { glassClass } from "../src/js/glass.js";

test("glass variants: cyan by default, the message box, gold only by name", () => {
  assert.equal(glassClass(false), "");
  assert.equal(glassClass(true), " k-glass");
  assert.equal(glassClass("input"), " k-glass k-glass--input");
  assert.equal(glassClass("gold"), " k-glass k-glass--gold");
  assert.equal(glassClass(true, "gold"), " k-glass", "a gold tone alone (a question card) stays cyan glass");
});

test("without the blur every window that opens over something is solid, whatever holds it", () => {
  const css = readFileSync(new URL("../src/kit.css", import.meta.url), "utf8");
  const solid = css.split("\n").filter((line) => line.includes(".k-pop, .k-toast, .k-captions"));
  assert.equal(solid.length, 4, "cyan and gold, for software graphics and for a browser without the blur");
  for (const line of solid) {
    for (const holder of [".k-dialog > .k-win", ".k-layer .k-win", ".k-over .k-win"]) assert.ok(line.includes(holder), `${holder} in: ${line}`);
  }
  const hud = readFileSync(new URL("../../../frontend/src/hud/HudScreen.jsx", import.meta.url), "utf8");
  assert.match(hud, /className="hud-windows k-over"/, "the windows over the home screen");
});

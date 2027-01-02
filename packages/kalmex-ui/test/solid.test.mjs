// Without the blur the kit's see-through glass would let the text behind it read through.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

test("without the blur every window that opens over something is solid, whatever holds it", () => {
  const css = readFileSync(new URL("../src/kit.css", import.meta.url), "utf8");
  const solid = css.split("\n").filter((line) => line.includes(".k-pop, .k-toast"));
  assert.equal(solid.length, 2, "for software graphics and for a browser without the blur");
  for (const line of solid) {
    for (const holder of [".k-dialog > .k-win", ".k-layer .k-win", ".k-over .k-win"]) assert.ok(line.includes(holder), `${holder} in: ${line}`);
  }
  const hud = readFileSync(new URL("../../../frontend/src/hud/HudScreen.jsx", import.meta.url), "utf8");
  assert.match(hud, /className="hud-windows k-over"/, "the windows over the home screen");
});

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { bundle } from "../scripts/bundle.mjs";
import * as kit from "../src/js/index.js";

test("dist/kalmex-ui.js is up to date with src/js", () => {
  const lf = (t) => t.replace(/\r\n/g, "\n");
  const cur = readFileSync(new URL("../dist/kalmex-ui.js", import.meta.url), "utf8");
  assert.equal(lf(cur), lf(bundle()), "run: node scripts/bundle.mjs");
});

test("the plain-script build exposes the same parts as the modules", () => {
  const ctx = { console };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(bundle(), ctx);
  assert.deepEqual(Object.keys(ctx.KalmexUI).sort(), Object.keys(kit).sort());
  const L = ctx.KalmexUI.settle([{ id: "a", x: 0, y: 3, w: 2, h: 2 }]);
  assert.equal(L[0].y, 0);
});

test("loading the kit touches no page (safe for server rendering)", () => {
  assert.equal(typeof kit.mountKit, "function");
  assert.equal(typeof globalThis.document, "undefined");
});

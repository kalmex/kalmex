import test from "node:test";
import assert from "node:assert/strict";
import {
  overlaps, clampItem, settle, isValidLayout, rowsUsed, readingOrder, place, moveBy, resizeBy, toRect,
  gridHeight, fromPointer, restoreLayout, sameLayout, copyLayout
} from "../src/js/grid.js";

const LIMITS = { cols: 12, minW: 2, minH: 1, maxH: 8 };
// the test screen's default layout (7 windows)
const DEFAULT = [
  { id: "money", x: 0, y: 0, w: 5, h: 2 }, { id: "needs", x: 5, y: 0, w: 4, h: 2 }, { id: "leads", x: 9, y: 0, w: 3, h: 2 },
  { id: "today", x: 0, y: 2, w: 5, h: 4 }, { id: "insight", x: 5, y: 2, w: 7, h: 2 }, { id: "loops", x: 5, y: 4, w: 4, h: 2 },
  { id: "inbox", x: 9, y: 4, w: 3, h: 2 }
];

function rng(seed) {
  return () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; };
}

test("the default 7-window layout is valid and already settled", () => {
  assert.ok(isValidLayout(DEFAULT, LIMITS));
  assert.ok(sameLayout(settle(DEFAULT), DEFAULT));
  assert.equal(rowsUsed(DEFAULT), 6);
});

test("overlap test", () => {
  assert.ok(overlaps({ x: 0, y: 0, w: 2, h: 2 }, { x: 1, y: 1, w: 2, h: 2 }));
  assert.ok(!overlaps({ x: 0, y: 0, w: 2, h: 2 }, { x: 2, y: 0, w: 2, h: 2 }));
  assert.ok(!overlaps({ x: 0, y: 0, w: 2, h: 2 }, { x: 0, y: 2, w: 2, h: 2 }));
});

test("items stay inside the grid and their size limits", () => {
  assert.deepEqual(clampItem({ id: "a", x: 11, y: -3, w: 5, h: 20 }, LIMITS), { id: "a", x: 7, y: 0, w: 5, h: 8 });
  assert.deepEqual(clampItem({ id: "a", x: -2, y: 1.6, w: 1, h: 0 }, LIMITS), { id: "a", x: 0, y: 2, w: 2, h: 1 });
  assert.deepEqual(clampItem({ id: "a", x: 0, y: 0, w: 30, h: 2 }, LIMITS).w, 12);
});

test("auto-arrange: random drops never overlap, and what is shown is what a reload gives", () => {
  const r = rng(42);
  for (let n = 0; n < 600; n++) {
    const id = DEFAULT[Math.floor(r() * DEFAULT.length)].id;
    const target = {
      id, x: Math.floor(r() * 12), y: Math.floor(r() * 9),
      w: 2 + Math.floor(r() * 10), h: 1 + Math.floor(r() * 8)
    };
    const out = place(DEFAULT, target, LIMITS);
    assert.ok(isValidLayout(out, LIMITS), `case ${n}`);
    const fixed = clampItem(target, LIMITS);
    const got = out.find((o) => o.id === id);
    assert.deepEqual([got.x, got.w, got.h], [fixed.x, fixed.w, fixed.h], "keeps its column and size");
    assert.ok(sameLayout(restoreLayout(out, DEFAULT, LIMITS), out), `case ${n}: a reload shows the same layout`);
    assert.equal(out.length, DEFAULT.length);
  }
});

test("a window dropped into empty space below lands at the first free row, and stays there after a reload", () => {
  const out = place(DEFAULT, { id: "inbox", x: 9, y: 9, w: 3, h: 2 }, LIMITS);
  assert.equal(out.find((o) => o.id === "inbox").y, 4);
  const money = place(DEFAULT, { id: "money", x: 0, y: 8, w: 5, h: 2 }, LIMITS);
  assert.equal(money.find((o) => o.id === "money").y, 4, "right below Today, not floating in empty rows");
  assert.equal(money.find((o) => o.id === "today").y, 0, "Today takes the free space above");
  assert.ok(sameLayout(restoreLayout(money, DEFAULT, LIMITS), money));
});

test("a window dropped onto another takes its place; the other makes room", () => {
  const out = place(DEFAULT, { id: "inbox", x: 0, y: 0, w: 3, h: 2 }, LIMITS);
  assert.deepEqual(out.find((o) => o.id === "inbox"), { id: "inbox", x: 0, y: 0, w: 3, h: 2 });
  assert.ok(out.find((o) => o.id === "money").y >= 2);
  assert.ok(isValidLayout(out, LIMITS));
});

test("auto-arrange floats windows up into free space", () => {
  const gappy = [{ id: "a", x: 0, y: 5, w: 4, h: 2 }, { id: "b", x: 4, y: 9, w: 4, h: 2 }];
  const s = settle(gappy);
  assert.deepEqual(s.map((o) => o.y), [0, 0]);
});

test("keyboard move and resize go one cell at a time and stay valid", () => {
  let L = copyLayout(DEFAULT);
  L = moveBy(L, "money", 1, 0, LIMITS);
  assert.equal(L.find((o) => o.id === "money").x, 1);
  assert.ok(isValidLayout(L, LIMITS));
  L = moveBy(L, "money", -5, 0, LIMITS);
  assert.equal(L.find((o) => o.id === "money").x, 0, "stops at the grid edge");
  const down = moveBy(DEFAULT, "money", 0, 1, LIMITS);
  assert.equal(down.find((o) => o.id === "money").y, 4, "down moves past the window below");
  assert.equal(down.find((o) => o.id === "today").y, 0);
  assert.ok(sameLayout(moveBy(down, "money", 0, 1, LIMITS), down), "at the bottom it stays");
  const up = moveBy(down, "money", 0, -1, LIMITS);
  assert.equal(up.find((o) => o.id === "money").y, 0, "up moves back past it");
  L = resizeBy(L, "leads", 0, 1, LIMITS);
  assert.equal(L.find((o) => o.id === "leads").h, 3);
  L = resizeBy(L, "leads", 5, 0, LIMITS);
  assert.equal(L.find((o) => o.id === "leads").w, 3, "cannot grow past the last column");
  L = resizeBy(L, "leads", -5, -9, LIMITS);
  assert.deepEqual([L.find((o) => o.id === "leads").w, L.find((o) => o.id === "leads").h], [2, 1]);
  assert.ok(isValidLayout(L, LIMITS));
});

test("grid cells to pixels, mirrored for right to left", () => {
  const m = { width: 1156, cols: 12, gap: 16, row: 66 };
  const a = toRect({ x: 0, y: 0, w: 5, h: 2 }, m, false);
  const cw = (1156 - 16 * 11) / 12;
  assert.deepEqual(a, { left: 0, top: 0, width: 5 * cw + 4 * 16, height: 2 * 66 + 16 });
  const r = toRect({ x: 0, y: 0, w: 5, h: 2 }, m, true);
  assert.equal(r.left, 7 * (cw + 16), "starts from the right edge");
  assert.equal(r.left + r.width, 1156);
  assert.equal(gridHeight(DEFAULT, m), 6 * (66 + 16) - 16);
});

test("pointer travel snaps to the nearest cell", () => {
  const m = { width: 1156, cols: 12, gap: 16, row: 66 };
  const cw = (1156 - 16 * 11) / 12;
  const s = { id: "a", x: 2, y: 1, w: 3, h: 2 };
  assert.deepEqual(fromPointer(s, "move", (cw + 16) * 2.4, (66 + 16) * 0.6, m, LIMITS), { ...s, x: 4, y: 2 });
  assert.deepEqual(fromPointer(s, "move", -9999, -9999, m, LIMITS), { ...s, x: 0, y: 0 });
  assert.deepEqual(fromPointer(s, "move", 9999, 0, m, LIMITS), { ...s, x: 9, y: 1 });
  assert.deepEqual(fromPointer(s, "size", (cw + 16) * 1.6, -(66 + 16) * 3, m, LIMITS), { ...s, w: 5, h: 1 });
  assert.deepEqual(fromPointer(s, "size", 9999, 9999, m, LIMITS), { ...s, w: 10, h: 8 });
});

test("saved layouts come back safely", () => {
  const saved = [
    { id: "money", x: 7, y: 0, w: 5, h: 2 },
    { id: "gone", x: 0, y: 0, w: 4, h: 4 },
    { id: "today", x: "bad" },
    null,
    { id: "leads", x: 40, y: 0, w: 3, h: 2 }
  ];
  const out = restoreLayout(saved, DEFAULT, LIMITS);
  assert.ok(isValidLayout(out, LIMITS));
  assert.deepEqual(out.map((o) => o.id), DEFAULT.map((o) => o.id), "every current window, nothing else");
  assert.equal(out.find((o) => o.id === "money").x, 7);
  assert.equal(out.find((o) => o.id === "leads").x, 9, "kept inside the grid");
  assert.ok(sameLayout(restoreLayout(null, DEFAULT, LIMITS), DEFAULT));
  assert.ok(sameLayout(restoreLayout("junk", DEFAULT, LIMITS), DEFAULT));
});

test("reading order is top to bottom, then from the start side", () => {
  assert.deepEqual(readingOrder(DEFAULT), ["money", "needs", "leads", "today", "insight", "loops", "inbox"]);
  const moved = place(DEFAULT, { id: "inbox", x: 0, y: 0, w: 3, h: 2 }, LIMITS);
  assert.equal(readingOrder(moved)[0], "inbox");
});

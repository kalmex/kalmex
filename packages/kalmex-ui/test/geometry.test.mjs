import test from "node:test";
import assert from "node:assert/strict";
import {
  toward, roundedPath, cutOutline, boxOutline, cutDepth, cornerRadius, cornerPieces, frameGeometry,
  seedOf, seeded, initialLights, travel, spinStep, wrap01, mirrorPoints
} from "../src/js/geometry.js";

// The reference page's own path code, kept here as the oracle the kit must match.
const refToward = (v, t, r) => { const dx = t[0] - v[0], dy = t[1] - v[1], L = Math.hypot(dx, dy) || 1, k = Math.min(r, L / 2) / L; return (v[0] + dx * k).toFixed(2) + "," + (v[1] + dy * k).toFixed(2); };
function refPath(pts, r) {
  let d = ""; const n = pts.length;
  for (let i = 0; i < n; i++) { const v = pts[i], p = pts[(i - 1 + n) % n], q = pts[(i + 1) % n]; d += (i ? "L" : "M") + refToward(v, p, r) + "Q" + v[0] + "," + v[1] + " " + refToward(v, q, r); }
  return d + "Z";
}

test("rounded path is the reference path, point for point", () => {
  for (const [w, h, cut] of [[480, 148, 26], [380, 66, 26], [1168, 260, 28], [200, 46, 14], [34, 34, 11]]) {
    const c = Math.min(cut, h / 2.4, w / 3), r = c > 12 ? 5 : 3;
    const pts = [[c, 0], [w, 0], [w, h - c], [w - c, h], [0, h], [0, c]];
    assert.equal(roundedPath(pts, r), refPath(pts, r));
    assert.equal(toward([0, 0], [10, 0], 3), refToward([0, 0], [10, 0], 3));
  }
});

test("window outline: two cut corners, top-left and bottom-right", () => {
  const g = frameGeometry({ shape: "cut", w: 480, h: 148, cut: 26 });
  assert.equal(g.c, 26);
  assert.equal(g.r, 5);
  assert.deepEqual(g.outline, [[26, 0], [480, 0], [480, 122], [454, 148], [0, 148], [0, 26]]);
  assert.ok(g.d.startsWith("M") && g.d.endsWith("Z"));
});

test("cut depth follows the reference limits (height / 2.4, width / 3)", () => {
  assert.equal(cutDepth(26, 480, 148), 26);
  assert.equal(cutDepth(26, 480, 46), 46 / 2.4);
  assert.equal(cutDepth(26, 60, 300), 20);
  assert.equal(cornerRadius({ shape: "cut", cut: 26, round: 5, roundSmall: 3 }), 5);
  assert.equal(cornerRadius({ shape: "cut", cut: 11, round: 5, roundSmall: 3 }), 3);
});

test("buttons are rounded, never cut: box outline, radius 9 or height / 2.6", () => {
  const g = frameGeometry({ shape: "round", w: 180, h: 46, radius: 9, ratio: 2.6 });
  assert.deepEqual(g.outline, boxOutline(180, 46));
  assert.equal(g.r, 9);
  assert.equal(g.c, 0);
  const tiny = frameGeometry({ shape: "round", w: 60, h: 20, radius: 9, ratio: 2.6 });
  assert.equal(tiny.r, 20 / 2.6);
  // no diagonal segment: every straight piece of the outline is horizontal or vertical
  const pts = g.outline;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i], b = pts[(i + 1) % pts.length];
    assert.ok(a[0] === b[0] || a[1] === b[1]);
  }
});

test("right to left mirrors the cut corners to top-right and bottom-left", () => {
  const ltr = cutOutline(300, 100, 20, false);
  const rtl = cutOutline(300, 100, 20, true);
  assert.deepEqual(rtl, mirrorPoints(ltr, 300));
  assert.deepEqual(rtl[0], [280, 0]);
  const g = frameGeometry({ shape: "cut", w: 300, h: 100, cut: 20, rtl: true });
  assert.deepEqual(g.gradient, { x1: 300, y1: 0, x2: 0, y2: 100 });
});

test("floating corner pieces: cut parts float the cut-off triangles", () => {
  const p = cornerPieces({ shape: "cut", w: 300, h: 100, c: 20, r: 5 });
  assert.equal(p.length, 2);
  assert.deepEqual(p.map((x) => x.origin), [[0, 0], [300, 100]]);
  assert.ok(p.every((x) => x.kind === "cut" && x.tx === 0 && x.ty === 0));
  const r = cornerPieces({ shape: "cut", w: 300, h: 100, c: 20, r: 5, rtl: true });
  assert.deepEqual(r.map((x) => x.origin), [[300, 0], [0, 100]]);
});

test("floating corner pieces: the rounded main button floats its own corners outward", () => {
  const p = cornerPieces({ shape: "round", w: 200, h: 46, r: 9, gap: 4, leg: 9 });
  assert.deepEqual(p.map((x) => [x.tx, x.ty]), [[-4, -4], [4, 4]]);
  assert.ok(p[0].d.startsWith("M0,18.00L0,9.00Q0,0 9.00,0"));
  const r = cornerPieces({ shape: "round", w: 200, h: 46, r: 9, gap: 4, leg: 9, rtl: true });
  assert.deepEqual(r.map((x) => [x.tx, x.ty]), [[4, -4], [-4, 4]]);
  // legs never cross the middle of a small button
  const s = cornerPieces({ shape: "round", w: 30, h: 20, r: 7.69, gap: 4, leg: 9 });
  assert.ok(s.every((x) => !x.d.includes("NaN")));
  assert.equal(frameGeometry({ shape: "cut", w: 300, h: 100, corners: false }).pieces.length, 0);
});

test("light placement is stable per part and matches the reference formula", () => {
  let seed = 0; for (const ch of "kf7") seed = (seed * 31 + ch.charCodeAt(0)) % 9973;
  assert.equal(seedOf("kf7"), seed);
  const rnd = (k) => ((Math.sin(seed * 12.9898 + k * 78.233) * 43758.5453) % 1 + 1) % 1;
  assert.equal(seeded(seed, 5), rnd(5));
  const L = initialLights(seed);
  assert.equal(L.a, rnd(5));
  assert.equal(L.b, (rnd(5) + 0.35 + rnd(6) * 0.3) % 1);
  assert.ok(L.a >= 0 && L.a < 1 && L.b >= 0 && L.b < 1);
});

test("lights travel slowly, faster under the pointer", () => {
  const sp = { a: 0.018, b: 0.012, aHover: 0.11, bHover: 0.075 };
  const calm = travel({ a: 0, b: 0.5 }, 1, false, sp);
  const hover = travel({ a: 0, b: 0.5 }, 1, true, sp);
  assert.equal(calm.a, 0.018);
  assert.equal(+calm.b.toFixed(3), 0.512);
  assert.equal(hover.a, 0.11);
  assert.ok(hover.b > calm.b);
});

test("click spin: the two lights run toward each other and meet", () => {
  const cfg = { accel: 5, max: 2.2, travel: 0.6, timeout: 1600 };
  let L = { a: 0.1, b: 0.6 }, spin = { v: 0.4, t0: 0, trav: 0 }, t = 0, done = false;
  while (!done && t < 3000) {
    t += 16.7;
    const r = spinStep(L, spin, 0.0167, t, cfg);
    L = { a: r.a, b: r.b }; spin = r.spin; done = r.done;
  }
  assert.ok(done, "the spin ends");
  assert.equal(L.a, L.b, "the lights meet");
  assert.ok(t < 1600, `meets before the timeout (${t.toFixed(0)} ms)`);
});

test("click spin always ends by the timeout", () => {
  const cfg = { accel: 0, max: 0, travel: 99, timeout: 1600 };
  const r = spinStep({ a: 0, b: 0.5 }, { v: 0, t0: 0, trav: 0 }, 0.016, 1700, cfg);
  assert.ok(r.done);
  assert.equal(r.a, r.b);
  assert.equal(wrap01(-0.25), 0.75);
});

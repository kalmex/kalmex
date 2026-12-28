// Shape math for the Kalmex frame: the outline of every part, its floating corner pieces and the two
// travelling light points. Pure functions, no DOM, so they run in Node tests.

const f2 = (n) => n.toFixed(2);

/** The point on the way from v to t, at distance r (never past half way). Returns "x,y". */
export function toward(v, t, r) {
  const dx = t[0] - v[0], dy = t[1] - v[1];
  const len = Math.hypot(dx, dy) || 1;
  const k = Math.min(r, len / 2) / len;
  return f2(v[0] + dx * k) + "," + f2(v[1] + dy * k);
}

/** A closed SVG path through the points with every corner rounded by r (quadratic curves). */
export function roundedPath(points, r) {
  let d = "";
  const n = points.length;
  for (let i = 0; i < n; i++) {
    const v = points[i], p = points[(i - 1 + n) % n], q = points[(i + 1) % n];
    d += (i ? "L" : "M") + toward(v, p, r) + "Q" + v[0] + "," + v[1] + " " + toward(v, q, r);
  }
  return d + "Z";
}

/** Mirror points left to right inside a box of width w (right-to-left layouts). */
export function mirrorPoints(points, w) {
  return points.map(([x, y]) => [w - x, y]);
}

/** The cut-corner outline: top-left and bottom-right corners cut (top-right and bottom-left when rtl). */
export function cutOutline(w, h, c, rtl = false) {
  const pts = [[c, 0], [w, 0], [w, h - c], [w - c, h], [0, h], [0, c]];
  return rtl ? mirrorPoints(pts, w) : pts;
}

/** The plain box outline, used with rounding for buttons and fields. */
export function boxOutline(w, h) {
  return [[0, 0], [w, 0], [w, h], [0, h]];
}

/** How deep the cut is for a part of this size (the reference rule). */
export function cutDepth(cut, w, h) {
  return Math.max(0, Math.min(cut, h / 2.4, w / 3));
}

/** How round the corners are: cut parts use a small rounding, buttons a radius limited by their height. */
export function cornerRadius({ shape, cut, round, roundSmall, radius, ratio, h }) {
  if (shape === "round") return Math.max(0, Math.min(radius, h / ratio));
  return cut > 12 ? round : roundSmall;
}

/**
 * The floating corner pieces.
 * Cut parts: the cut-off triangles, shown smaller inside the cut and snapping to full size on click.
 * Rounded parts: the rounded corner of the edge itself, floating a little outward and snapping onto the edge on click.
 * Returns [{ d, origin:[x,y], tx, ty, kind }] for the two corners (start-top and end-bottom).
 */
export function cornerPieces({ shape, w, h, c, r, gap = 4, leg = 9, rtl = false }) {
  if (shape === "round") {
    const L = Math.max(0, Math.min(leg, w / 2 - r, h / 2 - r));
    const a = `M0,${f2(r + L)}L0,${f2(r)}Q0,0 ${f2(r)},0L${f2(r + L)},0`;
    const b = `M${w},${f2(h - r - L)}L${w},${f2(h - r)}Q${w},${h} ${f2(w - r)},${h}L${f2(w - r - L)},${h}`;
    if (!rtl) {
      return [
        { d: a, origin: [0, 0], tx: -gap, ty: -gap, kind: "round" },
        { d: b, origin: [w, h], tx: gap, ty: gap, kind: "round" }
      ];
    }
    const ra = `M${w},${f2(r + L)}L${w},${f2(r)}Q${w},0 ${f2(w - r)},0L${f2(w - r - L)},0`;
    const rb = `M0,${f2(h - r - L)}L0,${f2(h - r)}Q0,${h} ${f2(r)},${h}L${f2(r + L)},${h}`;
    return [
      { d: ra, origin: [w, 0], tx: gap, ty: -gap, kind: "round" },
      { d: rb, origin: [0, h], tx: -gap, ty: gap, kind: "round" }
    ];
  }
  const pr = Math.min(2, r);
  if (!rtl) {
    return [
      { d: roundedPath([[0, 0], [c, 0], [0, c]], pr), origin: [0, 0], tx: 0, ty: 0, kind: "cut" },
      { d: roundedPath([[w, h], [w - c, h], [w, h - c]], pr), origin: [w, h], tx: 0, ty: 0, kind: "cut" }
    ];
  }
  return [
    { d: roundedPath([[w, 0], [w - c, 0], [w, c]], pr), origin: [w, 0], tx: 0, ty: 0, kind: "cut" },
    { d: roundedPath([[0, h], [c, h], [0, h - c]], pr), origin: [0, h], tx: 0, ty: 0, kind: "cut" }
  ];
}

/**
 * Everything the frame needs for one part.
 * opts: { shape: "cut"|"round", w, h, cut, round, roundSmall, radius, ratio, rtl, corners, gap, leg }
 */
export function frameGeometry(opts) {
  const { shape = "cut", w, h, rtl = false, corners = false } = opts;
  const c = shape === "cut" ? cutDepth(opts.cut ?? 26, w, h) : 0;
  const r = opts.r != null ? opts.r : cornerRadius({
    shape, cut: c, round: opts.round ?? 5, roundSmall: opts.roundSmall ?? 3,
    radius: opts.radius ?? 9, ratio: opts.ratio ?? 2.6, h
  });
  const outline = shape === "round" ? boxOutline(w, h) : cutOutline(w, h, c, rtl);
  const d = roundedPath(outline, r);
  const pieces = corners ? cornerPieces({ shape, w, h, c, r, gap: opts.gap, leg: opts.leg, rtl }) : [];
  // the edge gradient runs from the start-top corner to the end-bottom corner
  const gradient = rtl ? { x1: w, y1: 0, x2: 0, y2: h } : { x1: 0, y1: 0, x2: w, y2: h };
  return { d, c, r, pieces, gradient, outline };
}

/** A stable small number from a part id: each part gets its own light placement. */
export function seedOf(id) {
  let seed = 0;
  for (const ch of String(id)) seed = (seed * 31 + ch.charCodeAt(0)) % 9973;
  return seed;
}

/** Deterministic 0..1 value for this seed and slot (the reference formula). */
export function seeded(seed, k) {
  return ((Math.sin(seed * 12.9898 + k * 78.233) * 43758.5453) % 1 + 1) % 1;
}

/** Where the two light points start on the edge (0..1 along the outline). */
export function initialLights(seed) {
  const a = seeded(seed, 5);
  return { a, b: (a + 0.35 + seeded(seed, 6) * 0.3) % 1 };
}

/** Wrap any number into 0..1. */
export const wrap01 = (p) => ((p % 1) + 1) % 1;

/** The lights' slow travel. speeds: { a, b, aHover, bHover } in laps per second. */
export function travel(lights, dt, hover, speeds) {
  return {
    a: lights.a + dt * (hover ? speeds.aHover : speeds.a),
    b: lights.b + dt * (hover ? speeds.bHover : speeds.b)
  };
}

/**
 * One step of the click spin: the two lights run toward each other, faster and faster, until they meet.
 * spin: { v, trav, t0 }. cfg: { accel, max, travel, timeout }. Returns { a, b, spin, done }.
 */
export function spinStep(lights, spin, dt, now, cfg) {
  const v = Math.min(cfg.max, spin.v + dt * cfg.accel);
  const step = v * dt;
  const ahead = wrap01(lights.b - lights.a);
  const trav = (spin.trav || 0) + step;
  if ((2 * step >= ahead && trav > cfg.travel) || now - spin.t0 > cfg.timeout) {
    const a = lights.a + ahead / 2;
    return { a, b: a, spin: null, done: true };
  }
  return { a: lights.a + step, b: lights.b - step, spin: { ...spin, v, trav }, done: false };
}

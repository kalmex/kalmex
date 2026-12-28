// The small trend line inside a window (the reference Money window). Colors come from tokens.css.

import { readColor } from "./settings.js";

/** Value range with a little room above and below (matches the reference: 31..48.2 -> 30..49). */
export function sparkRange(values) {
  const lo = Math.min(...values), hi = Math.max(...values);
  const span = hi - lo || 1;
  return { lo: lo - span * 0.06, hi: hi + span * 0.05 };
}

/** Pixel points for the line inside a box w x h (the reference's 2px start, 8px end and 3px top room). */
export function sparkPoints(values, w, h, range = sparkRange(values)) {
  const ih = h - 6;
  const n = values.length;
  return values.map((v, i) => [
    (n > 1 ? i / (n - 1) : 0) * (w - 8) + 2,
    3 + ih - ((v - range.lo) / (range.hi - range.lo)) * ih
  ]);
}

/** Draw the trend line on a canvas (sized to its box, sharp on high-density screens). */
export function drawSpark(canvas, values, { range } = {}) {
  const r = canvas.getBoundingClientRect();
  if (!r.width || !values || values.length < 2) return false;
  const dpr = Math.min(2, globalThis.devicePixelRatio || 1);
  canvas.width = Math.round(r.width * dpr);
  canvas.height = Math.round(r.height * dpr);
  const c = canvas.getContext("2d");
  if (!c) return false;
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  const pts = sparkPoints(values, r.width, r.height, range || sparkRange(values));
  const g = c.createLinearGradient(0, 0, r.width, 0);
  g.addColorStop(0, readColor(canvas, "--k-cyan-deep"));
  g.addColorStop(0.7, readColor(canvas, "--k-cyan"));
  g.addColorStop(1, readColor(canvas, "--k-spark-end"));
  c.shadowColor = readColor(canvas, "--k-spark-shadow");
  c.shadowBlur = 8;
  c.beginPath();
  pts.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)));
  c.strokeStyle = g;
  c.lineWidth = 1.4;
  c.stroke();
  const [ex, ey] = pts[pts.length - 1];
  c.beginPath();
  c.arc(ex, ey, 2.6, 0, Math.PI * 2);
  c.fillStyle = readColor(canvas, "--k-white");
  c.fill();
  return true;
}

/** Keep a trend line drawn as its box changes size. Returns a stop function. */
export function watchSpark(canvas, values, opts) {
  const draw = () => drawSpark(canvas, values, opts);
  draw();
  if (typeof ResizeObserver !== "function") return () => {};
  const ro = new ResizeObserver(draw);
  ro.observe(canvas);
  const onPrefs = () => draw();
  document.addEventListener("k:prefs", onPrefs);
  return () => { ro.disconnect(); document.removeEventListener("k:prefs", onPrefs); };
}

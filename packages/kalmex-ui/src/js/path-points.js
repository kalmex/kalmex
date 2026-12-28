// Cache the browser's own path geometry for the moving lights. Nothing is sampled up front: a point
// is asked of the browser only when a light first reaches its 1 px step, and the lights read
// straight-line interpolation between neighbouring steps after that. A 1 px chord on the kit's
// rounded corners is off the true curve by well under a tenth of a pixel, so the painted light
// stays where the browser would put it (within 1 px). Equal outlines (same `d`) share one entry.
const cache = new Map();
const STEP = 1;
const LIMIT = 64;

export function cachedPath(path) {
  const key = path.getAttribute('d');
  const hit = cache.get(key);
  if (hit) return hit;
  const len = path.getTotalLength();
  const steps = Math.max(1, Math.ceil(len / STEP));
  // x, y per step; NaN marks a step the browser has not been asked for yet
  const xy = new Float64Array((steps + 1) * 2).fill(NaN);
  const sample = i => {
    if (Number.isNaN(xy[i * 2])) {
      const p = path.getPointAtLength(Math.min(i * STEP, len));
      xy[i * 2] = p.x; xy[i * 2 + 1] = p.y;
    }
    return i * 2;
  };
  const result = {
    len,
    getPointAtLength(d) {
      const at = Math.min(Math.max(Number(d) || 0, 0), len);
      const i = Math.min(Math.floor(at / STEP), steps - 1);
      const a = sample(i), b = sample(i + 1);
      const from = i * STEP, span = Math.min((i + 1) * STEP, len) - from;
      const t = span > 0 ? (at - from) / span : 0;
      return { x: xy[a] + (xy[b] - xy[a]) * t, y: xy[a + 1] + (xy[b + 1] - xy[a + 1]) * t };
    }
  };
  if (cache.size >= LIMIT) cache.delete(cache.keys().next().value);
  cache.set(key, result);
  return result;
}

// Reading the kit settings (tokens.css) from scripts. The kit's scripts never hold their own copy of a
// look value: they read the CSS custom properties, so one change in tokens.css reaches the drawn edges too.
// The parsers are pure; the readers take anything with getPropertyValue (a CSSStyleDeclaration).

export function parseNumber(value, fallback = 0) {
  const n = parseFloat(String(value ?? "").trim());
  return Number.isFinite(n) ? n : fallback;
}

/** "260", "260ms", ".26s" -> milliseconds. */
export function parseTime(value, fallback = 0) {
  const s = String(value ?? "").trim();
  const n = parseFloat(s);
  if (!Number.isFinite(n)) return fallback;
  if (/ms$/i.test(s)) return n;
  if (/s$/i.test(s)) return n * 1000;
  return n;
}

/** "16px", "4.125rem", "2em", "16" -> pixels. */
export function parseLength(value, { rootPx = 16, emPx = rootPx } = {}, fallback = 0) {
  const s = String(value ?? "").trim();
  const n = parseFloat(s);
  if (!Number.isFinite(n)) return fallback;
  if (/rem$/i.test(s)) return n * rootPx;
  if (/em$/i.test(s)) return n * emPx;
  return n;
}

/** A trimmed keyword ("cut", "round", "none"). */
export function parseWord(value, fallback = "") {
  const s = String(value ?? "").trim();
  return s || fallback;
}

/**
 * Parse a resolved CSS color: #rgb, #rrggbb, #rrggbbaa, rgb(), rgba(), color(srgb r g b / a).
 * Returns { r, g, b, a } with r, g, b in 0..255 and a in 0..1, or null.
 */
export function parseColor(input) {
  const s = String(input ?? "").trim().toLowerCase();
  let m = s.match(/^#([0-9a-f]{3,8})$/);
  if (m) {
    let h = m[1];
    if (h.length === 3 || h.length === 4) h = h.split("").map((c) => c + c).join("");
    if (h.length !== 6 && h.length !== 8) return null;
    const n = (i) => parseInt(h.slice(i, i + 2), 16);
    return { r: n(0), g: n(2), b: n(4), a: h.length === 8 ? n(6) / 255 : 1 };
  }
  m = s.match(/^rgba?\(([^)]+)\)$/);
  if (m) {
    const parts = m[1].replace(/\//g, " ").split(/[\s,]+/).filter(Boolean);
    if (parts.length < 3) return null;
    const ch = (p) => (p.endsWith("%") ? parseFloat(p) * 2.55 : parseFloat(p));
    const al = parts[3] == null ? 1 : parts[3].endsWith("%") ? parseFloat(parts[3]) / 100 : parseFloat(parts[3]);
    return { r: ch(parts[0]), g: ch(parts[1]), b: ch(parts[2]), a: al };
  }
  m = s.match(/^color\(srgb\s+([^)]+)\)$/);
  if (m) {
    const parts = m[1].replace("/", " ").split(/\s+/).filter(Boolean);
    const ch = (p) => (p.endsWith("%") ? parseFloat(p) * 2.55 : parseFloat(p) * 255);
    const al = parts[3] == null ? 1 : parts[3].endsWith("%") ? parseFloat(parts[3]) / 100 : parseFloat(parts[3]);
    return { r: ch(parts[0]), g: ch(parts[1]), b: ch(parts[2]), a: al };
  }
  if (s === "transparent") return { r: 0, g: 0, b: 0, a: 0 };
  return null;
}

export function toRgba(c) {
  if (!c) return "rgba(0,0,0,0)";
  const k = (v) => Math.round(Math.max(0, Math.min(255, v)));
  return `rgba(${k(c.r)},${k(c.g)},${k(c.b)},${+Math.max(0, Math.min(1, c.a)).toFixed(3)})`;
}

/**
 * Read a set of settings. schema: { key: [cssName, kind, fallback] }, kind: number | time | length | word.
 * style: anything with getPropertyValue. ctx: { rootPx, emPx } for lengths.
 */
export function readSettings(style, schema, ctx = {}) {
  const out = {};
  for (const key of Object.keys(schema)) {
    const [name, kind, fallback] = schema[key];
    const raw = style && style.getPropertyValue ? style.getPropertyValue(name) : "";
    if (kind === "time") out[key] = parseTime(raw, fallback);
    else if (kind === "length") out[key] = parseLength(raw, ctx, fallback);
    else if (kind === "word") out[key] = parseWord(raw, fallback);
    else out[key] = parseNumber(raw, fallback);
  }
  return out;
}

/** Settings each framed part reads from its own computed style. */
export const FRAME_SCHEMA = {
  shape: ["--k-shape", "word", "cut"],
  cut: ["--k-cut", "number", 26],
  round: ["--k-cut-round", "number", 5],
  roundSmall: ["--k-cut-round-small", "number", 3],
  radius: ["--k-radius-button", "number", 9],
  ratio: ["--k-radius-button-ratio", "number", 2.6],
  corners: ["--k-corners", "number", 0],
  moves: ["--k-moves", "number", 1],
  pad: ["--k-frame-pad", "number", 16],
  backPad: ["--k-back-pad", "number", 40],
  edgeBlur: ["--k-edge-blur", "number", 2.5],
  rimBlur: ["--k-rim-blur", "number", 7],
  rimBlurSmall: ["--k-rim-blur-small", "number", 4],
  backBlur: ["--k-back-blur-part", "number", 15],
  reachA: ["--k-spot-reach", "number", 0.38],
  reachB: ["--k-spot-reach-2", "number", 0.26],
  reachSmallA: ["--k-spot-reach-small", "number", 0.42],
  reachSmallB: ["--k-spot-reach-small-2", "number", 0.3],
  smallBelow: ["--k-small-below", "number", 60],
  gap: ["--k-piece-gap", "number", 4],
  cornersMinW: ["--k-corners-min-w", "number", 240],
  cornersMinH: ["--k-corners-min-h", "number", 140],
  leg: ["--k-piece-leg", "number", 9]
};

/** Settings read once from the page root (motion and timing). */
export const MOTION_SCHEMA = {
  fps: ["--k-light-fps", "number", 30],
  a: ["--k-light-speed", "number", 0.018],
  b: ["--k-light-speed-2", "number", 0.012],
  aHover: ["--k-light-speed-hover", "number", 0.11],
  bHover: ["--k-light-speed-2-hover", "number", 0.075],
  spinStart: ["--k-spin-start", "number", 0.4],
  accel: ["--k-spin-accel", "number", 5],
  max: ["--k-spin-max", "number", 2.2],
  travel: ["--k-spin-travel", "number", 0.6],
  timeout: ["--k-spin-timeout", "time", 1600],
  pressMs: ["--k-press-ms", "time", 120],
  toastMs: ["--k-toast-ms", "time", 2300],
  captionMs: ["--k-caption-ms", "time", 6000]
};

export const DECK_SCHEMA = {
  cols: ["--k-deck-cols", "number", 12],
  row: ["--k-deck-row", "length", 66],
  gap: ["--k-deck-gap", "length", 16],
  stackBelow: ["--k-deck-stack-below", "length", 680],
  minW: ["--k-deck-min-w", "number", 2],
  minH: ["--k-deck-min-h", "number", 1],
  maxH: ["--k-deck-max-h", "number", 8]
};

export const BACKGROUND_SCHEMA = {
  opacity: ["--k-bg-opacity", "number", 0.12],
  fps: ["--k-bg-fps", "number", 30],
  cyanLines: ["--k-bg-cyan-lines", "number", 7],
  goldLines: ["--k-bg-gold-lines", "number", 3],
  run: ["--k-bg-run", "number", 1]
};

/** Hue (0..1 turns), saturation and value of a color { r, g, b } in 0..255. */
export function toHsv({ r, g, b }) {
  const R = r / 255, G = g / 255, B = b / 255;
  const max = Math.max(R, G, B), min = Math.min(R, G, B), d = max - min;
  let h = 0;
  if (d > 0) {
    if (max === R) h = ((G - B) / d) % 6;
    else if (max === G) h = (B - R) / d + 2;
    else h = (R - G) / d + 4;
    h /= 6;
    if (h < 0) h += 1;
  }
  return { h, s: max === 0 ? 0 : d / max, v: max };
}

/**
 * How far a light has moved from the color something was drawn for: [hue turn, saturation factor,
 * value factor]. [0, 1, 1] when it has not moved (then drawings use their colors exactly as drawn).
 * drawn, now: { r, g, b } in 0..255.
 */
export function lightShift(drawn, now) {
  if (!drawn || !now) return [0, 1, 1];
  if (Math.abs(drawn.r - now.r) < 0.5 && Math.abs(drawn.g - now.g) < 0.5 && Math.abs(drawn.b - now.b) < 0.5) return [0, 1, 1];
  const a = toHsv(drawn), b = toHsv(now);
  let dh = b.h - a.h;
  if (dh > 0.5) dh -= 1;
  if (dh < -0.5) dh += 1;
  return [dh, a.s > 0 ? b.s / a.s : 1, a.v > 0 ? b.v / a.v : 1];
}

/* ---------- browser helpers ---------- */

export function rootFontPx(doc = globalThis.document) {
  if (!doc || !doc.documentElement || !globalThis.getComputedStyle) return 16;
  return parseFloat(getComputedStyle(doc.documentElement).fontSize) || 16;
}

/** Read a schema from an element's computed style. */
export function readFrom(el, schema) {
  const cs = getComputedStyle(el);
  const rootPx = rootFontPx(el.ownerDocument);
  return readSettings(cs, schema, { rootPx, emPx: parseFloat(cs.fontSize) || rootPx });
}

/** Resolve any CSS color (including color-mix and var) to an rgba() string the canvas understands. */
export function resolveColor(el, value) {
  const doc = el.ownerDocument;
  const probe = doc.createElement("i");
  probe.style.cssText = "position:absolute;width:0;height:0;visibility:hidden";
  probe.style.color = value;
  el.appendChild(probe);
  const c = parseColor(getComputedStyle(probe).color);
  probe.remove();
  return toRgba(c);
}

/** Read a color token as rgba(). */
export function readColor(el, name) {
  const raw = getComputedStyle(el).getPropertyValue(name).trim();
  return raw ? resolveColor(el, raw) : "rgba(0,0,0,0)";
}

/** Is the element laid out right to left? */
export function isRtl(el) {
  return getComputedStyle(el).direction === "rtl";
}

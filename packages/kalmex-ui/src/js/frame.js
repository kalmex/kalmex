// The Kalmex frame: draws the glowing edge, the two light points, the light behind the part and the
// floating corner pieces around any element with the class "k". The look values come from tokens.css:
// colors through CSS variables on the drawn SVG, sizes and blurs read from the part's computed style.

import { frameGeometry, seedOf, initialLights, wrap01 } from "./geometry.js";
import { readFrom, isRtl, FRAME_SCHEMA } from "./settings.js";
import { glassFrame } from "./glass.js";
import { cachedPath } from "./path-points.js";

const NS = "http://www.w3.org/2000/svg";
let counter = 0;

/** Every framed part on the page. */
export const framedParts = new Set();
const listeners = new Set();

/** Called whenever a part is (re)drawn; the light engine uses it to wake up. */
export function onFrameDrawn(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function partState(el) {
  return el._k || (el._k = {});
}

const n2 = (v) => +(+v).toFixed(2);

function edgeStops() {
  return '<stop offset="0" style="stop-color:var(--k-tone-1)"/>' +
    '<stop offset=".45" style="stop-color:var(--k-tone-2)"/>' +
    '<stop offset=".7" style="stop-color:var(--k-tone-3)"/>' +
    '<stop offset="1" style="stop-color:var(--k-tone-4)"/>';
}

function spot(id, R, a) {
  return `<radialGradient id="${id}" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="${n2(R)}">` +
    `<stop offset="0" style="stop-color:var(--k-tone-core);stop-opacity:${n2(a)}"/>` +
    `<stop offset=".22" style="stop-color:var(--k-tone);stop-opacity:${n2(a * 0.95)}"/>` +
    `<stop offset=".6" style="stop-color:var(--k-tone);stop-opacity:${n2(a * 0.35)}"/>` +
    `<stop offset="1" style="stop-color:var(--k-tone);stop-opacity:0"/></radialGradient>`;
}

/** Put the two light points at their places along the edge. */
export function lightPositions(el) {
  const s = el._k;
  const L = s && s.lite;
  if (!L || !L.len) return [];
  const pairs = [[L.gA, s.lights.a], [L.gB, s.lights.b]];
  return pairs.filter(([g]) => g).map(([g, p]) => {
    const pt = L.path.getPointAtLength(wrap01(p) * L.len);
    return [g, pt.x.toFixed(1), pt.y.toFixed(1)];
  });
}

export function writeLights(positions, force = false) {
  for (const [g, x, y] of positions) {
    // Straight edges keep one coordinate fixed. Do not invalidate SVG paint for that axis.
    if (force || g.getAttribute("cx") !== x) g.setAttribute("cx", x);
    if (force || g.getAttribute("cy") !== y) g.setAttribute("cy", y);
  }
}

export function placeLights(el) {
  // A freshly rebuilt SVG must initialize both coordinates, including an unchanged zero.
  // Keep the original initial paint; only animation ticks omit redundant writes.
  writeLights(lightPositions(el), true);
}

/** What the drawing of one part needs from the browser: its size, its settings and its direction. Reads only. */
function measure(el) {
  if (el.classList.contains("k-glass")) return null;      // it draws its own rim
  const w = el.offsetWidth, h = el.offsetHeight;
  return w && h ? { w, h, cfg: readFrom(el, FRAME_SCHEMA), rtl: isRtl(el) } : null;
}

/** Draw (or redraw) the frame of one part. Returns false when the part has no size yet. */
export function drawFrame(el) {
  return paint(el, measure(el));
}

/**
 * Draw many parts: everything is read first, then everything is written. A size read after a write makes the
 * browser lay out the whole page again, so one part after the other costs one layout per part (a form of 400
 * controls stood still for 17 seconds at phone size). One part that fails never stops the others.
 */
export function drawFrames(els) {
  const read = Array.from(els, (el) => [el, measure(el)]);
  let failed = null;
  for (const [el, size] of read) {
    try { paint(el, size); } catch (e) { failed = failed || e; }
  }
  if (failed) throw failed;
}

/** Writes only: nothing in here may ask the page for a size. */
function paint(el, size) {
  if (glassFrame(el)) return true;
  if (!size) return false;
  const { w, h, cfg, rtl } = size;
  const s = partState(el);
  const shape = cfg.shape === "round" ? "round" : "cut";
  const small = h < cfg.smallBelow;
  // floating corners: large windows only (and the main action button, which is rounded)
  const corners = cfg.corners >= 1 && (shape === "round" || (w >= cfg.cornersMinW && h >= cfg.cornersMinH));
  const g = frameGeometry({
    shape, w, h, rtl, corners,
    cut: cfg.cut, round: cfg.round, roundSmall: cfg.roundSmall,
    radius: cfg.radius, ratio: cfg.ratio, gap: cfg.gap, leg: cfg.leg
  });
  const id = s.gid || (s.gid = "kf" + (++counter));

  let svg = el.querySelector(":scope > svg.k-fr");
  if (!svg) {
    svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "k-fr");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    el.appendChild(svg);
  }
  // the part's own size; the light and the floating corners paint outside it (overflow: visible) as ink only,
  // so a framed part never makes a scrolling window wider or taller than its content
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.style.cssText = `left:0;top:0;width:${w}px;height:${h}px;overflow:visible`;

  const reach = Math.max(w, h);
  const rA = reach * (small ? cfg.reachSmallA : cfg.reachA);
  const rB = reach * (small ? cfg.reachSmallB : cfg.reachB);
  const gr = g.gradient;
  const d = g.d;
  // CPU rasterizers cannot afford the blurred, multi-layer frame on every menu item.
  // Keep the same geometry and token colors without constructing unused light layers.
  if (document.documentElement.getAttribute("data-k-waves") === "unavailable-software") {
    svg.innerHTML = `<defs><linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${gr.x1}" y1="${gr.y1}" x2="${gr.x2}" y2="${gr.y2}">${edgeStops()}</linearGradient></defs>` +
      `<path class="k-edge" d="${d}" stroke="url(#${id})"/>` +
      g.pieces.map((pc, i) => `<g class="k-piece k-piece--${i ? "b" : "a"} k-piece--${pc.kind}" style="transform-origin:${n2(pc.origin[0])}px ${n2(pc.origin[1])}px;--k-piece-tx:${pc.tx};--k-piece-ty:${pc.ty}"><g class="k-bob"><path class="k-edge" d="${pc.d}" stroke="url(#${id})"/></g></g>`).join("");
    el.querySelector(":scope > svg.k-bl")?.remove();
    const inner = el.querySelector(":scope > .k-in");
    if (inner) inner.style.clipPath = `path("${d}")`;
    s.lite = null;
    s.moves = false;
    s.hasPieces = g.pieces.length > 0;
    s.w = w; s.h = h; s.rtl = rtl;
    listeners.forEach((fn) => fn(el));
    return true;
  }
  const pieces = g.pieces.map((pc, i) => {
    const cls = `k-piece k-piece--${i ? "b" : "a"} k-piece--${pc.kind}`;
    const style = `transform-origin:${n2(pc.origin[0])}px ${n2(pc.origin[1])}px;--k-piece-tx:${pc.tx};--k-piece-ty:${pc.ty}`;
    return `<g class="${cls}" style="${style}"><g class="k-bob">` +
      `<path class="k-glow" d="${pc.d}" stroke="url(#${id})" filter="url(#${id}b)"/>` +
      `<path class="k-edge" d="${pc.d}" stroke="url(#${id})"/></g></g>`;
  }).join("");

  svg.innerHTML =
    `<defs><linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${gr.x1}" y1="${gr.y1}" x2="${gr.x2}" y2="${gr.y2}">${edgeStops()}</linearGradient>` +
    spot(`${id}A`, rA, 1) + spot(`${id}B`, rB, 0.85) +
    `<clipPath id="${id}c"><path d="${d}"/></clipPath>` +
    `<filter id="${id}b" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="${cfg.edgeBlur}"/></filter>` +
    `<filter id="${id}r" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="${small ? cfg.rimBlurSmall : cfg.rimBlur}"/></filter></defs>` +
    `<g clip-path="url(#${id}c)"><path class="k-rim" d="${d}" stroke="url(#${id}A)" filter="url(#${id}r)"/>` +
    `<path class="k-rim" d="${d}" stroke="url(#${id}B)" filter="url(#${id}r)"/></g>` +
    `<path class="k-glow" d="${d}" stroke="url(#${id})" filter="url(#${id}b)"/>` +
    `<path class="k-edge" d="${d}" stroke="url(#${id})"/>` +
    `<path class="k-spot-glow" d="${d}" stroke="url(#${id}A)" filter="url(#${id}b)"/>` +
    `<path class="k-spot-glow" d="${d}" stroke="url(#${id}B)" filter="url(#${id}b)"/>` +
    `<path class="k-spot" d="${d}" stroke="url(#${id}A)"/>` +
    `<path class="k-spot" d="${d}" stroke="url(#${id}B)"/>` +
    pieces;

  const BP = cfg.backPad;
  let bl = el.querySelector(":scope > svg.k-bl");
  if (!bl) {
    bl = document.createElementNS(NS, "svg");
    bl.setAttribute("class", "k-bl");
    bl.setAttribute("aria-hidden", "true");
    bl.setAttribute("focusable", "false");
  }
  if (el.firstChild !== bl) el.insertBefore(bl, el.firstChild);
  // the layer is the part's own size and paints its blur outside it (overflow: visible): ink only, so a part
  // near the edge of a scrolling window never makes that window wider or taller (the owner's round 4: the
  // Settings window showed scrollbars it did not need). BP only widens the blur's own filter region.
  bl.setAttribute("viewBox", `0 0 ${w} ${h}`);
  bl.style.cssText = `left:0;top:0;width:${w}px;height:${h}px;overflow:visible`;
  bl.innerHTML = `<defs><filter id="${id}k" filterUnits="userSpaceOnUse" x="${-BP}" y="${-BP}" width="${w + 2 * BP}" height="${h + 2 * BP}"><feGaussianBlur stdDeviation="${cfg.backBlur}"/></filter></defs>` +
    `<path class="k-back" d="${d}" filter="url(#${id}k)"/>`;

  const inner = el.querySelector(":scope > .k-in");
  if (inner) inner.style.clipPath = `path("${d}")`;

  // Geometry queries on the painted path lay out the page and synchronize pending SVG style changes.
  // An unattached path has identical geometry without touching the live render tree.
  const animated = cfg.moves >= 1 && document.documentElement.getAttribute('data-k-motion') !== 'reduce';
  const edge = document.createElementNS(NS, "path");
  edge.setAttribute("d", d);
  const path = animated ? cachedPath(edge) : edge;
  s.lite = {
    path,
    len: path.len ?? edge.getTotalLength(),
    gA: svg.querySelector(`#${id}A`),
    gB: svg.querySelector(`#${id}B`)
  };
  if (!s.lights) s.lights = initialLights(seedOf(id));
  s.moves = cfg.moves >= 1;
  s.hasPieces = g.pieces.length > 0;
  s.w = w; s.h = h; s.rtl = rtl;
  placeLights(el);
  listeners.forEach((fn) => fn(el));
  return true;
}

let ro = null, io = null, mo = null;

function observers() {
  if (!ro && typeof ResizeObserver === "function") {
    ro = new ResizeObserver((entries) => drawFrames(entries.map(({ target }) => target).filter((target) => {
      // frame() already drew the initial size. The observer's initial notification must not
      // rebuild both SVGs (and force their layout) again for every newly mounted control.
      // Token, font and direction changes still explicitly redraw through refreshFrames().
      const state = partState(target);
      return target.offsetWidth !== state.w || target.offsetHeight !== state.h;
    })));
  }
  if (!io && typeof IntersectionObserver === "function") {
    io = new IntersectionObserver((entries) => entries.forEach((e) => {
      partState(e.target).off = !e.isIntersecting;
      e.target.toggleAttribute("data-k-offscreen", !e.isIntersecting);
      if (e.isIntersecting) listeners.forEach((fn) => fn(e.target));
    }));
  }
}

/** Start framing these parts (idempotent). Parts that appear together are handed over together: see drawFrames. */
export function frameAll(els) {
  const fresh = [...new Set(els)].filter((el) => el && !framedParts.has(el));
  if (!fresh.length) return;
  observers();
  for (const el of fresh) {
    framedParts.add(el);
    if (ro) ro.observe(el);
    if (io) io.observe(el);
  }
  drawFrames(fresh);
}

/** Start framing one part (idempotent). */
export function frame(el) {
  frameAll([el]);
}

/** Stop framing one part (its drawing stays until the part is removed). */
export function unframe(el) {
  if (!framedParts.has(el)) return;
  framedParts.delete(el);
  if (ro) ro.unobserve(el);
  if (io) io.unobserve(el);
}

/** Redraw every part: after a settings change, a direction change or when fonts arrive. */
export function refreshFrames() {
  drawFrames(framedParts);
}

/** Frame every ".k" part inside root now and whenever new ones are added. */
export function watchFrames(root = document) {
  frameAll(root.querySelectorAll(".k"));
  if (mo || typeof MutationObserver !== "function") return;
  mo = new MutationObserver((records) => {
    const added = [];
    for (const r of records) {
      r.addedNodes.forEach((n) => {
        if (n.nodeType !== 1 || n.namespaceURI === NS || !n.isConnected) return;
        if (n.classList.contains("k")) added.push(n);
        if (n.querySelectorAll) added.push(...n.querySelectorAll(".k"));
      });
      r.removedNodes.forEach((n) => {
        if (n.nodeType !== 1 || n.namespaceURI === NS || n.isConnected) return;
        if (n.classList.contains("k")) unframe(n);
        n.querySelectorAll && n.querySelectorAll(".k").forEach(unframe);
      });
    }
    frameAll(added);
  });
  mo.observe(root.nodeType === 9 ? root.documentElement : root, { childList: true, subtree: true });
}

export function stopWatching() {
  if (mo) mo.disconnect();
  mo = null;
  framedParts.forEach(unframe);
}

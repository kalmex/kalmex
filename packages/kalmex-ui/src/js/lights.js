// The moving light: the two light points travel slowly along each window edge (faster under the
// pointer); on click the part shows a brief press and runs its action, never hiding.
// One shared animation loop for the whole page. Nothing moves when reduced motion is on.

import { framedParts as parts, lightPositions, writeLights, partState, onFrameDrawn } from "./frame.js";
import { travel, spinStep } from "./geometry.js";
import { readFrom, MOTION_SCHEMA } from "./settings.js";

let motion = null;
let rafId = 0;
let last = 0;
let lastTravel = 0;

const root = () => globalThis.document && document.documentElement;

/** Re-read the motion settings from tokens.css (after a settings change). */
export function readMotion() {
  const r = root();
  motion = r ? readFrom(r, MOTION_SCHEMA) : null;
  return motion;
}

export function motionSettings() {
  return motion || readMotion() || {};
}

export function reducedMotion() {
  const r = root();
  return !!r && (r.getAttribute("data-k-motion") === "reduce" || r.getAttribute("data-k-waves") === "unavailable-software");
}

function needsLoop() {
  if (globalThis.document && document.hidden) return false;
  const reduce = reducedMotion();
  for (const el of parts) {
    const s = el._k;
    if (!s || !s.lite) continue;
    if (s.spin) return true;
    if (s.moves && !s.off && !reduce) return true;
  }
  return false;
}

function tick(t) {
  rafId = 0;
  const m = motionSettings();
  const dt = Math.min(0.05, Math.max(0, (t - last) / 1000));
  last = t;
  const reduce = reducedMotion();
  const positions = [];
  for (const el of parts) {
    const s = el._k;
    if (!s || !s.spin) continue;
    const r = spinStep(s.lights, s.spin, dt, t, m);
    s.lights = { a: r.a, b: r.b };
    s.spin = r.spin;
    positions.push(...lightPositions(el));
    if (r.done && s.onSpinDone) { const done = s.onSpinDone; s.onSpinDone = null; done(); }
  }
  const every = 1000 / Math.max(1, m.fps || 30);
  if (!reduce && t - lastTravel >= every - 1 && !(globalThis.document && document.hidden)) {
    const step = Math.min(0.1, (t - lastTravel) / 1000);
    lastTravel = t;
    for (const el of parts) {
      const s = el._k;
      if (!s || !s.lite || s.spin || !s.moves || s.off) continue;
      s.lights = travel(s.lights, step, el.matches(":hover"), m);
      positions.push(...lightPositions(el));
    }
  }
  // Read hover/geometry for every part before touching any live gradient. Interleaving them
  // forced style resolution once per part rather than once for the whole animation frame.
  writeLights(positions);
  if (needsLoop()) schedule();
}

function schedule() {
  if (rafId || typeof requestAnimationFrame !== "function") return;
  rafId = requestAnimationFrame((t) => {
    if (!last) { last = t; lastTravel = t; }
    tick(t);
  });
}

/** Wake the loop when there is something to animate. */
export function startLights() {
  if (needsLoop()) schedule();
}

export function stopLights() {
  if (rafId && typeof cancelAnimationFrame === "function") cancelAnimationFrame(rafId);
  rafId = 0;
  last = 0;
  lastTravel = 0;
}

onFrameDrawn(() => startLights());

/**
 * Click: a brief pressed look (--k-press-ms, about 120 ms) and the action at once. The part never hides,
 * fades or moves: it stays fully visible at its size and place (the owner's round 4; parts used to vanish
 * into their action and come back 1.4 s later). Returns false if the part is still showing its press.
 */
export function fire(el, action) {
  if (!el) return false;
  const s = partState(el);
  if (s.busy) return false;
  s.busy = true;
  el.classList.add("is-pressed");
  setTimeout(() => { el.classList.remove("is-pressed"); s.busy = false; }, motionSettings().pressMs);
  if (action) action();
  return true;
}

// orbScreen.js - ONE home for "where is the gold ring on screen, and how big" (2026-09-16).
//
// The wrapper tagged [data-kalmex-orb] is a FULL-SCREEN flex box (absolute, inset 0) that
// centres the 900x520 ring drawing. Its rect says where the centre is, but nothing about the
// radius. The drawing itself carries [data-orb-ring]. Its bounding box is the
// circle, so half its measured width is the true radius after any dock scaling.

// The ring's radius in the drawing's own units, for a page that holds the wrapper and no measured ring yet.
const RING_R = 155

/** {cx, cy, r, source} in CSS pixels, or null when no orb is on the page. */
export function readOrbScreen() {
  if (typeof document === 'undefined') return null
  const svg = document.querySelector('[data-orb-ring]')
  if (svg) {
    const b = svg.getBoundingClientRect()
    if (b.width > 0) return { cx: b.left + b.width / 2, cy: b.top + b.height / 2, r: b.width / 2, source: 'ring' }
  }
  const el = document.querySelector('[data-kalmex-orb]')
  if (el) {
    const b = el.getBoundingClientRect()
    if (b.width > 0) return { cx: b.left + b.width / 2, cy: b.top + b.height / 2, r: RING_R, source: 'wrapper' }
  }
  return null
}

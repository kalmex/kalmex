// orbScreen.js - ONE home for "where is the gold ring on screen, and how big" (2026-09-16).
//
// The wrapper tagged [data-kalmex-orb] is a FULL-SCREEN flex box (Chat.jsx: absolute, inset 0) that
// centres the 900x520 ring drawing. Its rect says where the centre is, but nothing about the
// radius. The drawing itself carries [data-orb-ring]. Its bounding box is the
// circle, so half its measured width is the true radius after any dock scaling.
//
// In the full (non-frame) orb the ring sits 20 px above the SVG centre (KalmexOrb cy = H/2 - 20);
export const ORB_SVG = { W: 900, H: 520, R: 155 }

// her halo lines, the centre light and the background's near matter then wrap HER HEAD instead of
// the ring. Same shape as a measured ring, so every reader stays as it is. null hands it back.
let anchor = null
export function setOrbAnchor(a) {
  anchor = a && Number.isFinite(a.cx) && Number.isFinite(a.cy) && a.r > 0 ? { cx: a.cx, cy: a.cy, r: a.r, source: 'anchor' } : null
}

/** {cx, cy, r, source} in CSS pixels, or null when no orb is on the page. */
export function readOrbScreen() {
  if (anchor) return anchor
  if (typeof document === 'undefined') return null
  const svg = document.querySelector('[data-orb-ring]')
  if (svg) {
    const b = svg.getBoundingClientRect()
    if (b.width > 0) return { cx: b.left + b.width / 2, cy: b.top + b.height / 2, r: b.width / 2, source: 'ring' }
  }
  const el = document.querySelector('[data-kalmex-orb]')
  if (el) {
    const b = el.getBoundingClientRect()
    if (b.width > 0) return { cx: b.left + b.width / 2, cy: b.top + b.height / 2, r: ORB_SVG.R, source: 'wrapper' }
  }
  return null
}

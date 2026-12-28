// Where the orb's ring is on the screen, for the pointer test of the redraw (usePhaseRedraw.js): its centre and radius
// in CSS pixels, or null when no orb is on the page. The ring's drawing carries [data-orb-ring]; its bounding box is
// the circle, so half its width is the radius after any docking scale. Without the drawing the full-screen wrapper
// [data-kalmex-orb] centres the 900x520 drawing, whose ring has a radius of 155.
const WRAPPER_RADIUS = 155

export function readRingPlace() {
  if (typeof document === 'undefined') return null
  const ring = document.querySelector('[data-orb-ring]')?.getBoundingClientRect()
  if (ring?.width > 0) return { cx: ring.left + ring.width / 2, cy: ring.top + ring.height / 2, r: ring.width / 2 }
  const wrapper = document.querySelector('[data-kalmex-orb]')?.getBoundingClientRect()
  if (wrapper?.width > 0) return { cx: wrapper.left + wrapper.width / 2, cy: wrapper.top + wrapper.height / 2, r: WRAPPER_RADIUS }
  return null
}

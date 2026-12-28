import { useEffect } from 'react'
import { lightGeometry } from './orbVisual.js'

// The light from the orb on the glass panels. Nothing here runs per frame:
// - the orb's state goes on the HUD root once per change (data-k-light); the kit's glass.css turns it into the
//   light's colour, the energy E and the pulse animation (an opacity animation of its own layer);
// - each panel's geometry (rim angle, nearest point, glow and shadow direction, nearness) is measured only on
//   resize, scroll, a panel being added and the orb's docking move, and written to that panel only when it changed.
export function useOrbLight(phase) {
  useEffect(() => {
    const root = document.querySelector('[data-hud="root"]')
    if (!root) return undefined
    root.setAttribute('data-k-light', phase)
    return () => root.removeAttribute('data-k-light')
  }, [phase])

  useEffect(() => {
    const root = document.querySelector('[data-hud="root"]')
    if (!root) return undefined
    let frame = 0
    const panels = new Map()   // panel -> the geometry last written to it
    const measure = () => {
      frame = 0
      const ring = root.querySelector('[data-orb-ring]')
      if (!ring) return
      const rect = ring.getBoundingClientRect()
      const orb = { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 }
      for (const [panel, written] of panels) {
        if (!panel.isConnected) { resize.unobserve(panel); panels.delete(panel); continue }
        const geo = lightGeometry(orb, panel.getBoundingClientRect(), { width: innerWidth, height: innerHeight })
        const values = { '--edge-a': `${geo.angle.toFixed(2)}deg`, '--lx': `${geo.lx.toFixed(1)}%`, '--ly': `${geo.ly.toFixed(1)}%`,
          '--gx': `${geo.gx.toFixed(2)}px`, '--gy': `${geo.gy.toFixed(2)}px`, '--sx': `${geo.sx.toFixed(2)}px`, '--sy': `${geo.sy.toFixed(2)}px`,
          '--k-light-near': (.15 + geo.near ** 2).toFixed(4) }
        for (const [key, value] of Object.entries(values)) {
          if (written[key] !== value) { panel.style.setProperty(key, value); written[key] = value }
        }
        if (!panel.hasAttribute('data-orb-lit')) panel.setAttribute('data-orb-lit', '')
      }
    }
    const schedule = () => { if (!frame) frame = requestAnimationFrame(measure) }
    const resize = new ResizeObserver(schedule)
    resize.observe(root)
    const discover = () => {
      let added = false
      root.querySelectorAll('.k-glass').forEach(panel => { if (!panels.has(panel)) { added = true; panels.set(panel, {}); resize.observe(panel) } })
      if (added) schedule()
    }
    const moved = event => {
      if (event.propertyName !== 'transform') return
      if (event.target.matches('[data-entrance-part="orb"]') || [...panels.keys()].some(panel => event.target.contains(panel))) schedule()
    }
    const mutations = new MutationObserver(discover)
    mutations.observe(root, { childList: true, subtree: true })
    root.addEventListener('scroll', schedule, { passive: true, capture: true })
    root.addEventListener('transitionend', moved)
    root.addEventListener('transitioncancel', moved)
    window.addEventListener('resize', schedule, { passive: true })
    discover(); schedule()
    return () => {
      resize.disconnect(); mutations.disconnect()
      root.removeEventListener('scroll', schedule, true)
      root.removeEventListener('transitionend', moved); root.removeEventListener('transitioncancel', moved)
      window.removeEventListener('resize', schedule)
      cancelAnimationFrame(frame)
    }
  }, [])
}

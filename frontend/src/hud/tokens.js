// The HUD's colors are kit settings: packages/kalmex-ui/src/tokens.css, section "HUD", all named --k-hud-*.
// They are derived from the kit's two lights (--k-cyan, --k-gold), so changing one kit setting recolors
// the HUD with the rest of the app. HUD code never writes a color: it names a setting.
//
//   c('cyan')            var(--k-hud-cyan)
//   a('cyan', 0.2)       the same setting at 20% (for the original's "#22d3ee33" style suffixes)
//   readColor('cyan')    the resolved color for canvas and WebGL, re-read when settings change

/** A HUD color setting. */
export const c = (name) => `var(--k-hud-${name})`

/** A HUD color setting with transparency (0..1). Hex suffixes in the original (33, 66, aa...) map exactly. */
export const a = (name, alpha) => `color-mix(in srgb, var(--k-hud-${name}) ${Math.round(alpha * 10000) / 100}%, transparent)`

/** Hex suffix of the original ("33" = 0x33 / 255) to an alpha. */
export const hx = (suffix) => parseInt(suffix, 16) / 255

/** A HUD color setting with a two-digit hex alpha suffix, the way the original wrote `${GOLD}33`. */
export const ah = (name, suffix) => a(name, hx(suffix))

let probe = null
/** The resolved color of a setting as { r, g, b, a } (0..255, alpha 0..1), for canvas and WebGL drawing. */
export function readColor(name, root) {
  if (typeof document === 'undefined') return { r: 0, g: 0, b: 0, a: 1 }
  const host = root || document.body
  if (!probe || !probe.isConnected) {
    probe = document.createElement('i')
    probe.setAttribute('aria-hidden', 'true')
    probe.hidden = true
    host.appendChild(probe)
  }
  probe.style.color = ''
  probe.style.setProperty('color', `var(--k-hud-${name})`)
  return parseCssColor(getComputedStyle(probe).color)
}

/** rgb(), rgba(), color(srgb r g b / a) to { r, g, b, a }. */
export function parseCssColor(input) {
  const s = String(input || '').trim().toLowerCase()
  let m = s.match(/^rgba?\(([^)]+)\)$/)
  if (m) {
    const p = m[1].replace(/\//g, ' ').split(/[\s,]+/).filter(Boolean).map(Number)
    return { r: p[0], g: p[1], b: p[2], a: p[3] == null ? 1 : p[3] }
  }
  m = s.match(/^color\(srgb\s+([^)]+)\)$/)
  if (m) {
    const p = m[1].replace('/', ' ').split(/\s+/).filter(Boolean).map(Number)
    return { r: p[0] * 255, g: p[1] * 255, b: p[2] * 255, a: p[3] == null ? 1 : p[3] }
  }
  return { r: 0, g: 0, b: 0, a: 1 }
}

/** "#rrggbb" of a resolved color (three.js and canvas take this). */
export function toHex({ r, g, b }) {
  const h = (v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')
  return `#${h(r)}${h(g)}${h(b)}`
}

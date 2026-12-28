// The hand-over from the log-in orb to the main view's orb. Between the two there is a route change, the session
// and business loading screens and the main view's first frames, so nothing inside React can stay on screen
// through it. The bridge is one element on <body>: the main view's ground with its ring on the same spot, placed
// at the end of the fold and lifted by the main view once its own ring is drawn underneath (orb-gate.css).
//   bridgeOrb(size)       cover the page, the ring `size` px across in the middle
//   releaseOrbBridge()    fade it away; also happens by itself, so it can never stay on screen
const ATTR = 'data-orb-bridge'
const FADE_MS = 420
const MAX_MS = 3500
let timer = null

export function releaseOrbBridge() {
  clearTimeout(timer); timer = null
  if (typeof document === 'undefined') return
  const el = document.querySelector(`[${ATTR}]`)
  if (!el || el.hasAttribute('data-leaving')) return
  el.setAttribute('data-leaving', '')
  setTimeout(() => el.remove(), FADE_MS)
}

export function bridgeOrb(size) {
  if (typeof document === 'undefined' || document.querySelector(`[${ATTR}]`)) return
  const el = document.createElement('div')
  el.setAttribute(ATTR, '')
  el.setAttribute('aria-hidden', 'true')
  el.style.setProperty('--orb-bridge-d', `${size}px`)
  el.appendChild(document.createElement('i'))
  document.body.appendChild(el)
  timer = setTimeout(releaseOrbBridge, MAX_MS)
}

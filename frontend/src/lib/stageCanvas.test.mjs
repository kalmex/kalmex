// node src/lib/stageCanvas.test.mjs - the stage pieces that outlived the old humanoid (moved here when the old
// chat page and the humanoid were removed, build S14): a view may centre the world on an anchor (orbScreen), and
// every graphics canvas hides itself while its drawing is lost instead of showing a white sheet (glLoss).
import { setOrbAnchor, readOrbScreen } from './orbScreen.js'
import { hideWhileLost, hideIfLost } from './glLoss.js'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

let pass = 0, fail = 0
const check = (label, cond, extra = '') => { if (cond) { pass++; console.log('PASS', label) } else { fail++; console.log('FAIL', label, extra) } }

check('no anchor and no ring: nothing to centre on', readOrbScreen() === null)
setOrbAnchor({ cx: 400, cy: 230, r: 100 })
const a = readOrbScreen()
check('an anchor becomes the centre of the world', a && a.cx === 400 && a.cy === 230 && a.r === 100 && a.source === 'anchor')
setOrbAnchor({ cx: NaN, cy: 1, r: 5 })
check('a broken anchor is refused (never a NaN centre)', readOrbScreen() === null)
setOrbAnchor({ cx: 1, cy: 1, r: 1 }); setOrbAnchor(null)
check('closing the view hands the centre back', readOrbScreen() === null)

// ── a lost canvas must never show as a white sheet ──
{
  const ls = {}, canvas = { style: {}, addEventListener: (k, f) => { ls[k] = f }, removeEventListener: (k) => { delete ls[k] } }
  let prevented = false, lostSeen = 0, backSeen = 0
  const off = hideWhileLost(canvas, { name: 'test', onLost: () => lostSeen++, onRestored: () => backSeen++ })
  ls.webglcontextlost({ preventDefault: () => { prevented = true } })
  check('a canvas that loses its drawing is hidden at once (the layers under it show, never white)', canvas.style.visibility === 'hidden')
  check('the loss is marked recoverable (without it a loss is permanent)', prevented && lostSeen === 1)
  ls.webglcontextrestored({})
  check('when the drawing comes back the canvas shows again', canvas.style.visibility === '' && backSeen === 1)
  off()
  check('closing the view removes the watch', !ls.webglcontextlost && !ls.webglcontextrestored)
  const dead = { style: {} }
  hideIfLost(dead, { isContextLost: () => true })
  check('a canvas that mounts on an already-dead drawing starts hidden', dead.style.visibility === 'hidden')
  // EVERY graphics canvas in the app carries the rule - a new one cannot forget it
  const SRC = join(dirname(fileURLToPath(import.meta.url)), '..'), files = []
  const walk = (d) => { for (const n of readdirSync(d)) { const p = join(d, n); if (statSync(p).isDirectory()) walk(p); else if (/\.(jsx|js)$/.test(n) && !/\.test\./.test(n)) files.push(p) } }
  walk(SRC)
  const opens = files.filter((f) => { const s = readFileSync(f, 'utf8').replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, ''); return /getContext\(['"]webgl|<Canvas[\s>]|new THREE\.WebGLRenderer/.test(s) })
  const bare = opens.filter((f) => !/\bhideWhileLost\(/.test(readFileSync(f, 'utf8')))
  check('the scan covers the live orb renderer', opens.includes(join(SRC, 'hud', 'orb', 'KalmexCore3D.jsx')))
  check('every file that opens a graphics canvas hides it while lost (' + opens.length + ' files)', bare.length === 0, bare.join(', '))
}

console.log(`\n${pass} passed, ${fail} failed`)
if (fail) throw new Error(`${fail} checks failed`)

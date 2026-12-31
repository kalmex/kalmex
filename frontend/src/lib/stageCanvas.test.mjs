// node src/lib/stageCanvas.test.mjs - the stage pieces: without a ring there is nothing to centre on (orbScreen), and
// every graphics canvas hides itself while its drawing is lost instead of showing a white sheet (glLoss).
import { readOrbScreen } from './orbScreen.js'
import { hideWhileLost } from './glLoss.js'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

let pass = 0, fail = 0
const check = (label, cond, extra = '') => { if (cond) { pass++; console.log('PASS', label) } else { fail++; console.log('FAIL', label, extra) } }

check('no ring on the page: nothing to centre on', readOrbScreen() === null)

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

// The HUD's colors are kit settings that follow the kit's lights and, with the shipped lights, land
// exactly on the copied product's values. Also: nothing in the app writes a color itself, every HUD
// setting the code names exists, and the kit screens pass the kit's own screen guard.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, extname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { HUD, KIT, cssLines } from '../../scripts/derive-hud-tokens.mjs'
import { checkColors } from '../../scripts/check-colors.mjs'
import { checkScreens } from '../../../packages/kalmex-ui/scripts/check-screens.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))
const TOKENS = readFileSync(join(HERE, '..', '..', '..', 'packages', 'kalmex-ui', 'src', 'tokens.css'), 'utf8')

function setting(name) {
  const m = TOKENS.match(new RegExp(`--${name}:\\s*([^;]+);`))
  return m && m[1].trim()
}
const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))

/** Resolve a HUD setting the way the browser does: a hex, a var(), or a color-mix with a color(srgb) partner. */
function resolve(value) {
  value = value.trim()
  let m = value.match(/^#([0-9a-f]{6})$/i)
  if (m) return hex(value)
  m = value.match(/^#([0-9a-f]{3})$/i)
  if (m) return hex('#' + m[1].split('').map((c) => c + c).join(''))
  m = value.match(/^var\(--([\w-]+)\)$/)
  if (m) return resolve(setting(m[1]))
  m = value.match(/^color-mix\(in srgb, var\(--([\w-]+)\) ([\d.]+)%, color\(srgb ([-\d. ]+)\)\)$/)
  if (m) {
    const a = resolve(setting(m[1])), p = Number(m[2]) / 100, b = m[3].trim().split(/\s+/).map((v) => Number(v) * 255)
    return a.map((v, i) => p * v + (1 - p) * b[i])
  }
  return null
}

test('the kit lights are what the HUD colors were derived from', () => {
  assert.equal(setting('k-cyan').toLowerCase(), KIT.cyan)
  assert.equal(setting('k-gold').toLowerCase(), KIT.gold)
})

test('with the shipped lights every HUD color is exactly the copied product\'s value', () => {
  for (const [name, value, light] of HUD) {
    const got = resolve(setting(`k-hud-${name}`))
    assert.ok(got, `--k-hud-${name} is set`)
    const want = hex(value)
    got.forEach((v, i) => assert.ok(Math.abs(v - want[i]) < 0.5, `--k-hud-${name}: ${got.map((x) => x.toFixed(2))} vs ${value}`))
    if (light) assert.match(setting(`k-hud-${name}`), new RegExp(`var\\(--k-${light}\\)`), `--k-hud-${name} follows --k-${light}`)
  }
})

test('tokens.css carries the derivation script\'s current lines (regenerate after changing the table)', () => {
  for (const line of cssLines()) assert.ok(TOKENS.includes(line.trim()), line.trim().slice(0, 90))
})

test('every HUD color setting the code names exists in tokens.css', () => {
  const files = (dir, out = []) => { for (const n of readdirSync(dir)) { const p = join(dir, n); if (statSync(p).isDirectory()) files(p, out); else if (['.js', '.jsx', '.css'].includes(extname(p))) out.push(p) } return out }
  const code = files(HERE).filter((f) => !f.endsWith('.test.mjs')).map((f) => readFileSync(f, 'utf8')).join('\n')
  const names = new Set([...code.matchAll(/\b(?:c|a|ah|readColor)\('([a-z0-9-]+)'/g), ...code.matchAll(/var\(--k-hud-([a-z0-9-]+)/g)].map((m) => m[1]))
  // names chosen in a table (state pill tones, menu row colors)
  for (const m of code.matchAll(/tone:\s*'([a-z-]+)'|ACCENT = '([a-z-]+)'|CYAN = '([a-z-]+)'|accent = '([a-z-]+)'/g)) names.add(m[1] || m[2] || m[3] || m[4])
  const missing = [...names].filter((n) => !setting(`k-hud-${n}`))
  assert.deepEqual(missing, [])
})

test('0 hard-coded colors in the app: shell, HUD and the page (color guard)', () => {
  const root = join(HERE, '..', '..')
  const found = checkColors([join(root, 'src', 'shell'), join(root, 'src', 'hud'), join(root, 'index.html')])
  assert.deepEqual(found.map((f) => `${f.file}:${f.line} ${f.rule}`), [])
})

test('the kit screens pass the kit\'s own screen guard (no colors, glass, light, shapes or styles)', () => {
  const found = checkScreens([join(HERE, '..', 'shell')])
  assert.deepEqual(found.map((f) => `${f.file}:${f.line} ${f.rule}`), [])
})

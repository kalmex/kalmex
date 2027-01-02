// The HUD's colors are kit settings: every one the code names exists, nothing in the app writes a color itself, and the
// kit screens pass the kit's own screen guard.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, extname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { checkColors } from '../../scripts/check-colors.mjs'
import { checkScreens } from '../../../packages/kalmex-ui/scripts/check-screens.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))
const TOKENS = readFileSync(join(HERE, '..', '..', '..', 'packages', 'kalmex-ui', 'src', 'tokens.css'), 'utf8')

function setting(name) {
  const m = TOKENS.match(new RegExp(`--${name}:\\s*([^;]+);`))
  return m && m[1].trim()
}

test('every HUD color setting the code names exists in tokens.css', () => {
  const files = (dir, out = []) => { for (const n of readdirSync(dir)) { const p = join(dir, n); if (statSync(p).isDirectory()) files(p, out); else if (['.js', '.jsx', '.css'].includes(extname(p))) out.push(p) } return out }
  const code = files(HERE).filter((f) => !f.endsWith('.test.mjs')).map((f) => readFileSync(f, 'utf8')).join('\n')
  const names = new Set([...code.matchAll(/\b(?:c|a|ah|readColor)\('([a-z0-9-]+)'/g), ...code.matchAll(/var\(--k-hud-([a-z0-9-]+)/g)].map((m) => m[1]))
  for (const m of code.matchAll(/ACCENT = '([a-z-]+)'/g)) names.add(m[1])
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

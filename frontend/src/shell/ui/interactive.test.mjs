// The kit's interaction rule (packages/kalmex-ui/README.md): every clickable thing in a screen is a kit
// part (Button, IconButton, MenuItem, MenuFold, TableRow with onClick), never a bare <button> or a
// clickable <div>. This reads every screen of the shell and refuses a bare click handler.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname, extname } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const SHELL = join(HERE, '..')
const HISTORY = join(HERE, '..', '..', 'components', 'history')

function files(dir, out = []) {
  for (const n of readdirSync(dir)) {
    const p = join(dir, n)
    if (statSync(p).isDirectory()) files(p, out)
    else if (extname(p) === '.jsx') out.push(p)
  }
  return out
}

test('every clickable element of a screen is a kit part', () => {
  const offenders = []
  for (const f of [...files(SHELL), ...files(HISTORY)]) {
    const src = readFileSync(f, 'utf8').replace(/\{\/\*[\s\S]*?\*\/\}/g, '').replace(/\/\/.*$/gm, '')
    const name = f.split(/[\\/]/).slice(-2).join('/')
    for (const m of src.matchAll(/<button\b/g)) offenders.push(`${name}: a bare <button> at ${src.slice(0, m.index).split('\n').length}`)
    for (const m of src.matchAll(/<(div|span|li|a|p|section)\b[^>]*\bonClick=/g)) offenders.push(`${name}: <${m[1]} onClick> at ${src.slice(0, m.index).split('\n').length}`)
    for (const m of src.matchAll(/role="button"/g)) offenders.push(`${name}: role="button" on a bare element at ${src.slice(0, m.index).split('\n').length}`)
  }
  assert.deepEqual(offenders, [])
})

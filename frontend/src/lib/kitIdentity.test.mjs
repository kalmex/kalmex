// One interface kit per app (journey P, he chats: the chats window's X said "Close" in English). The HUD
// imports the kit's files by path (src/lib/kit.js), the shell by package name ("@kalmex/ui/react"). When
// node_modules/@kalmex/ui links to another checkout's kit (a copied node_modules), the two were different
// modules: the HUD's Window read another KalmexProvider than the app's, found none, and fell back to the
// kit's English words. vite.config.js now maps "@kalmex/ui" to this checkout's kit whatever the link says
// (kit-alias.mjs).
import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, realpathSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const APP = resolve(HERE, '..', '..')
const KIT_DIR = realpathSync(resolve(APP, '..', 'packages', 'kalmex-ui'))
const same = (a, b) => realpathSync(a).toLowerCase() === realpathSync(b).toLowerCase()

function aliasFor(aliases, name) {
  const hit = aliases.find((a) => (a.find instanceof RegExp ? a.find.test(name) : a.find === name))
  return hit ? name.replace(hit.find, hit.replacement) : null
}

test('"@kalmex/ui" always resolves to this checkout\'s kit, never to what node_modules links to', async () => {
  const { KIT, kitAliases: aliases } = await import('../../kit-alias.mjs')
  assert.ok(same(KIT, KIT_DIR), KIT)
  // the app's build uses them (read as text: vite.config.js is old code, see tools/guards/old-code.json)
  const vite = readFileSync(join(APP, 'vite.config.js'), 'utf8')
  assert.match(vite, /from '\.\/kit-alias\.mjs'/)
  assert.match(vite, /alias: kitAliases/)
  assert.ok(Array.isArray(aliases) && aliases.length >= 3)
  const pkg = JSON.parse(readFileSync(join(KIT_DIR, 'package.json'), 'utf8'))
  // every entry the app imports maps to the file the kit's own package.json names for it
  for (const [name, sub] of [['@kalmex/ui', '.'], ['@kalmex/ui/react', './react'], ['@kalmex/ui/tokens.css', './tokens.css'],
    ['@kalmex/ui/kit.css', './kit.css']]) {
    const to = aliasFor(aliases, name)
    assert.ok(to, `${name} has no alias`)
    assert.ok(existsSync(to), `${name} -> ${to}`)
    assert.ok(same(to, join(KIT_DIR, pkg.exports[sub])), `${name} -> ${to}`)
  }
  assert.equal(aliasFor(aliases, '@kalmex/ui-other'), null)
  assert.equal(aliasFor(aliases, '@kalmex/ui/reactive'), null)
})

test('the HUD\'s kit parts and the shell\'s provider are the same files', () => {
  const lib = readFileSync(join(HERE, 'kit.js'), 'utf8')
  const parts = /from '([^']*kalmex-ui\/src\/react\/parts\.jsx)'/.exec(lib)
  assert.ok(parts, 'src/lib/kit.js imports the kit parts by path')
  assert.ok(same(resolve(HERE, parts[1]), join(KIT_DIR, 'src', 'react', 'parts.jsx')))
  const index = readFileSync(join(KIT_DIR, 'src', 'react', 'index.js'), 'utf8')
  assert.match(index, /from ["']\.\/parts\.jsx["']/)
  assert.match(index, /from ["']\.\/KalmexProvider\.jsx["']/)
})

// Every provider key the backend can send, read from the backend's own lists (not from fixtures), gets a mark
// or a letter tile through markOf and the kit's ProviderMark: never an empty slot.
//   backend/services/connections.py   the AI provider key names (ANTHROPIC_API_KEY, OPENAI_API_KEY, ...)
//   backend/services/ai/models.json   the providers of the model lists (AI models window)
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import React from 'react'
import { create } from 'react-test-renderer'
import { build } from 'esbuild'
import { createRequire } from 'node:module'
import vm from 'node:vm'
import { markOf } from './marks.js'
import { PROVIDER_MARKS, ICON_BODY } from '@kalmex/ui'

const ROOT = fileURLToPath(new URL('../../../../', import.meta.url))
const read = (p) => readFileSync(ROOT + p, 'utf8')

const connections = read('backend/services/connections.py')
const keyNames = [...connections.matchAll(/'([A-Z0-9_]+_API_KEY)': Field\('ai_providers'/g)].map((m) => m[1])
const models = JSON.parse(read('backend/services/ai/models.json'))
const modelProviders = [...new Set([...Object.keys(models.providers), ...Object.values(models.models).map((m) => m.provider)])]
const routerNames = Object.keys(Object.fromEntries([...read('backend/services/ai/router.py').matchAll(/'([a-z_]+)': '[A-Z][A-Za-z ]+'/g)].map((m) => [m[1], 1])))
const ALL = [...new Set([...keyNames, ...modelProviders, 'local', 'openai_compatible', ...routerNames])]

const require = createRequire(import.meta.url)
const out = await build({
  stdin: { resolveDir: ROOT + 'frontend', loader: 'js', contents: "export { ProviderMark } from '@kalmex/ui/react'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', loader: { '.css': 'empty' }, external: ['react', 'react/jsx-runtime'],
  plugins: [{ name: 'portal', setup(b) {
    b.onResolve({ filter: /^react-dom$/ }, (a) => ({ path: a.path, namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, () => ({ contents: 'export const createPortal = (n) => n' }))
  } }]
})
const mod = { exports: {} }
vm.runInNewContext(out.outputFiles[0].text, { module: mod, exports: mod.exports, require, console })
const { ProviderMark } = mod.exports

test('the backend lists were read (not fixtures)', () => {
  for (const k of ['ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GOOGLE_API_KEY']) assert.ok(keyNames.includes(k), k)
  // 'local': a model on the owner's own computer; its mark is checked below with the rest
  assert.deepEqual([...modelProviders].sort(), ['anthropic', 'google', 'local', 'openai'])
  console.log(`provider keys checked: ${ALL.join(', ')}`)
})

test('every real provider key renders a mark or a letter tile, never an empty slot', () => {
  for (const key of ALL) {
    const ui = create(React.createElement(ProviderMark, { provider: markOf(key) }))
    const span = ui.root.findByProps({ className: 'k-mark' })
    const svg = span.findAll((n) => n.type === 'svg')
    const text = span.children.filter((c) => typeof c === 'string').join('')
    const drawn = svg.some((s) => (s.props.dangerouslySetInnerHTML?.__html || '').length > 10)
    assert.ok(drawn || text.trim().length > 0, `${key} -> ${markOf(key)}: empty mark`)
    assert.equal(span.props['aria-hidden'], 'true')
  }
})

test('the known providers get their own marks; Google AI its Gemini logo', () => {
  assert.equal(markOf('OPENAI_API_KEY'), 'openai')
  assert.equal(markOf('GOOGLE_API_KEY'), 'googleai')
  assert.equal(markOf('google'), 'googleai')
  assert.equal(markOf('gemini'), 'googleai')
  assert.equal(markOf('google_ai'), 'googleai')
  assert.equal(markOf('gpt'), 'openai')
  assert.equal(markOf('OPENAI_COMPATIBLE_API_KEY'), 'local')
  assert.equal(markOf('Anthropic'), 'anthropic')
  assert.ok(PROVIDER_MARKS.googleai.svg && PROVIDER_MARKS.anthropic.svg)
  assert.equal(PROVIDER_MARKS.openai.letter, 'O')
  assert.ok(ICON_BODY[PROVIDER_MARKS.local.icon])
})

test('a mark entry without a drawing, an icon or a letter still shows a tile', () => {
  const ui = create(React.createElement(ProviderMark, { provider: 'unheard-of' }))
  assert.equal(ui.root.findByProps({ className: 'k-mark' }).children.join(''), 'U')
})

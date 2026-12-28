// S18.387: the saved line under an answer and its Undo. The line's words come from the answer's stored note and its state
// from the fact store (the server's GET .../facts); the press asks the server (POST .../undo) and the line is read again.
import test from 'node:test'
import { newParts } from './kitFakes.mjs'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const en = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'))
const KIT = ['Data', 'Button', 'Cluster', 'Hint']   // the newer parts stand in kitFakes.mjs
const out = await build({
  stdin: { resolveDir: root, loader: 'js', contents: "export { SavedFacts, savedFactsOf } from './src/hud/chat2/rows/SavedFacts.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'], logLevel: 'silent',
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^@kalmex\/ui\/react$/ }, a => ({ path: a.path, namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, () => ({ loader: 'js', contents: `import { createElement } from 'react'
      const part = (tag, name) => ({ children, variant, compact, ...rest }) => createElement(tag, { ...rest, 'data-kit': name }, children)
      ${newParts}
      ${KIT.map(n => `export const ${n} = part(${n === 'Button' ? "'button'" : n === 'Data' ? "'bdi'" : "'div'"}, '${n}')`).join('\n')}` }))
  } }],
})
const mod = { exports: {} }
new Function('module', 'exports', 'require', out.outputFiles[0].text)(mod, mod.exports, (n) => require(n))
const { SavedFacts, savedFactsOf } = mod.exports

const t = (k, o = {}) => String(en[k] ?? k).replace(/{{(\w+)}}/g, (_, n) => o[n] ?? '')
const NOTES = [{ origins: {} }, { key: 'fact.saved', facts: [{ id: 'f2', label: 'Age', value: '33', in_force: true, old: { id: 'f1', label: 'Age', value: '32' } }] }]
const textOf = (n) => (typeof n === 'string' ? n : (n.children || []).map(textOf).join(''))
const byId = (ui, id) => ui.root.findAll(n => typeof n.type === 'string' && n.props['data-testid'] === id)

function server(states) {
  const calls = []
  return {
    calls,
    request: async (path, init = {}) => {
      calls.push([init.method || 'GET', path])
      if (path.endsWith('/undo')) {
        states.f2 = { id: 'f2', state: 'undone', may_undo: false }
        return { ok: true, json: async () => ({ state: 'undone', undone: true }) }
      }
      return { ok: true, json: async () => ({ facts: Object.values(states) }) }
    },
  }
}
async function draw(props) {
  let ui
  await act(async () => { ui = create(React.createElement(SavedFacts, { t, rid: 'r1', notes: NOTES, ...props })) })
  return ui
}

test('the saved note is drawn as "Saved: what, replaces old" and the store decides the button', async () => {
  const backend = server({ f2: { id: 'f2', state: 'saved', may_undo: true } })
  const ui = await draw({ backend, chat: 'c1' })
  assert.equal(textOf(byId(ui, 'chat2-saved-line')[0]).replace(/\s+/g, ' ').trim(), 'Saved: Age 33, replaces 32')
  assert.deepEqual(backend.calls[0], ['GET', '/brain/v2/chats/c1/requests/r1/facts'])
  assert.equal(byId(ui, 'chat2-undo-fact').length, 1)
})

test('a saved sentence or handle already containing its label stands once', async () => {
  const facts = [
    { id: '1', label: "Dog's name", value: 'my dogs name is Pip' },
    { id: '2', label: 'my dogs name is Pip', value: 'my dogs name is Pip.' },
    { id: '3', label: 'shop_123', value: '@shop_123' },
    { id: '4', label: 'Code', value: 'postcode' },
  ]
  const ui = await draw({ notes: [{ key: 'fact.saved', facts }] })
  assert.deepEqual(byId(ui, 'chat2-saved-line').map(textOf), [
    'Saved: my dogs name is Pip', 'Saved: my dogs name is Pip.', 'Saved: @shop_123', 'Saved: Code postcode',
  ])
})

test('Undo asks the server, then the line reads Undone and the button is gone; no second post', async () => {
  const backend = server({ f2: { id: 'f2', state: 'saved', may_undo: true } })
  const ui = await draw({ backend, chat: 'c1' })
  await act(async () => { await byId(ui, 'chat2-undo-fact')[0].props.onClick() })
  assert.deepEqual(backend.calls.filter(c => c[0] === 'POST'), [['POST', '/brain/v2/chats/c1/requests/r1/facts/f2/undo']])
  assert.equal(byId(ui, 'chat2-saved-fact')[0].props['data-state'], 'undone')
  assert.match(textOf(byId(ui, 'chat2-saved-line')[0]), /^Undone:/)
  assert.equal(byId(ui, 'chat2-undo-fact').length, 0)
})

test('a person who may not change the fact, or who did not ask, sees the line and no button', async () => {
  const noRights = server({ f2: { id: 'f2', state: 'saved', may_undo: false } })
  assert.equal(byId(await draw({ backend: noRights, chat: 'c1' }), 'chat2-undo-fact').length, 0)
  const reader = server({})
  const ui = await draw({ backend: reader, chat: null })
  assert.equal(reader.calls.length, 0)
  assert.equal(byId(ui, 'chat2-saved-fact').length, 1)
  assert.equal(byId(ui, 'chat2-undo-fact').length, 0)
})

test('a refused Undo says so in words and the line keeps what the store says', async () => {
  const backend = server({ f2: { id: 'f2', state: 'saved', may_undo: true } })
  backend.request = async (path, init = {}) => init.method === 'POST' ? { ok: false, json: async () => ({}) }
    : { ok: true, json: async () => ({ facts: [{ id: 'f2', state: 'saved', may_undo: true }] }) }
  const ui = await draw({ backend, chat: 'c1' })
  await act(async () => { await byId(ui, 'chat2-undo-fact')[0].props.onClick() })
  assert.equal(byId(ui, 'chat2-undo-failed').length, 1)
  assert.equal(byId(ui, 'chat2-saved-fact')[0].props['data-state'], 'saved')
})

test('only the note of this feature is read: no note, no facts, nothing drawn', async () => {
  assert.deepEqual(savedFactsOf([{ key: 'chat.action' }, null, { origins: {} }]), [])
  const ui = await draw({ backend: server({}), chat: 'c1', notes: [{ key: 'chat.action' }] })
  assert.equal(ui.toJSON(), null)
})

test('an already saved receipt has the same line and no Undo or state request', async () => {
  const line = 'Already saved: Answer length, Five sentences.'
  const backend = server({})
  const ui = await draw({ backend, chat: 'c', notes: [{ key: 'fact.already', lines: [line] }] })
  assert.deepEqual(byId(ui, 'chat2-saved-line').map(textOf), [line])
  assert.equal(byId(ui, 'chat2-undo-fact').length, 0)
  assert.deepEqual(backend.calls, [])
})


for (const kind of ['style_confirm', 'forget_confirm']) {
  test('Confirm and Keep answer only this open question: ' + kind, async () => {
    const calls = []
    const confirmation = { question: 'r1', kind }
    const ui = await draw({ notes: [], confirmation, confirm: (...args) => calls.push(args) })
    const buttons = ui.root.findAllByType('button')
    assert.deepEqual(buttons.map(textOf), ['Keep', 'Confirm'])          // the quiet way out stands first, the decision at the end
    for (const button of buttons) await act(async () => { button.props.onClick() })
    assert.deepEqual(calls, [
      ['Keep', 0, { confirmation: { ...confirmation, accept: false } }],
      ['Confirm', 0, { confirmation: { ...confirmation, accept: true } }],
    ])
  })
}


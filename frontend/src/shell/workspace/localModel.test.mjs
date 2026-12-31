// The model on this computer, as the AI models window and the first setup draw it: looking, nothing there, a server without a
// model, a server that wants its key and a refused address are five different sentences, looking again and another address stay
// in reach while there is no model to choose, and a typed key goes to the address it was typed for alone.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const en = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url), 'utf8'))
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.translate = (k, o = {}) => String(en[k] ?? k).replace(/{{(\w+)}}/g, (_, n) => o[n] ?? '')
const PLAIN = ['DoneLight', 'Data', 'Dot', 'Cluster', 'Hint', 'KeyValue', 'Label', 'Menu', 'Note', 'Text', 'Segments', 'Labelled', 'RefusalText', 'Stack']
const PRESSED = ['Button', 'MenuItem', 'QuietButton', 'Segment']
const FAKES = `import { createElement } from 'react'
  export const useTranslation = () => ({ t: globalThis.translate }), announceAiChange = () => {}
  export const Field = ({ value, onChange, name }) => createElement('input', { value, onChange, name })
  export const FormRow = ({ children, action }) => createElement('div', null, children, action), SwitchRow = () => null
  export const WindowFoot = ({ away, children }) => createElement('footer', null, away, children)
  export const Refusal = ({ value }) => (value ? createElement('p', null, value.text) : null)
  ${PLAIN.map(n => `export const ${n} = ({ children }) => createElement('div', null, children)`).join('\n')}
  ${PRESSED.map(n => `export const ${n} = ({ children, onClick, disabled, type }) => createElement('button', { onClick, disabled, type }, children)`).join('\n')}`
const out = await build({
  stdin: { resolveDir: root, loader: 'js', contents:
    "export { LocalModelBody, useLocalModel } from './src/shell/workspace/LocalModelBlock.jsx'; export { LocalSetup } from './src/shell/selfHost/LocalSetup.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'], logLevel: 'silent', define: { 'import.meta.env': '{}' },
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: /^react-i18next$|^@kalmex\/ui\/react$|ui\/pieces\.jsx$|aiState\.js$/ }, a => ({ path: a.path, namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, () => ({ loader: 'js', contents: FAKES, resolveDir: root }))
  } }],
})
const mod = { exports: {} }
new Function('module', 'exports', 'require', out.outputFiles[0].text)(mod, mod.exports, n => require(n))
const { LocalModelBody, LocalSetup, useLocalModel } = mod.exports
const Body = ({ client }) => React.createElement(LocalModelBody, { L: useLocalModel(client, { look: true }), openMore: true })

const HOME = 'http://127.0.0.1:11434/v1', OTHER = 'http://127.0.0.1:8080/v1'
const none = { models: [], other: [], count: 0, cloud_left_out: 0, runtime: '' }
const one = { state: 'found', code: 'found', ...none, models: [{ id: 'local:qwen3:8b', name: 'qwen3:8b', license_checked: true, offered: true }], count: 1 }
const textOf = n => (typeof n === 'string' ? n : (n?.children || []).map(textOf).join(' '))
const settle = () => act(async () => { await new Promise(r => setTimeout(r, 15)) })

/** One of the two screens over a client whose Detect answers `find(address, key)`. */
async function screen(View, find, saved = {}) {
  const calls = []
  let state = { self_hosted: true, default_address: HOME, address: '', model: '', saved: false, allowed: true, key_set: false, ...saved }
  let locked = saved.locked
  const client = { local: async () => state, localTest: async () => { calls.push(['test']); return locked ? { ok: false, status: 409, error: { code: 'key_wanted' } } : { ok: true } },
    localDetect: async (address, key) => { calls.push(['detect', address, key || '']); const got = await find(address, key); if (got instanceof Error) throw got; return { ...got, address } },
    localSave: async (address, model, key) => { calls.push(['save', address, key || '']); state = { ...state, saved: true, address, model, name: 'qwen3:8b', key_set: !!key, capabilities: saved.locked ? null : {} }; return state },
    localKeySave: async key => { calls.push(['key', state.address, key]); locked = false; state = { ...state, key_set: true }; return state } }
  let ui
  await act(async () => { ui = create(React.createElement(View, { client })) })
  await settle(); await settle()
  const button = name => ui.root.findAllByType('button').find(b => textOf(b).trim() === name)
  return { calls, text: () => textOf(ui.toJSON()), button, field: name => ui.root.findAllByType('input').find(i => i.props.name === name),
    async press(name) { await act(async () => { button(name).props.onClick({ preventDefault() {} }) }); await settle() },
    async type(name, value) { await act(async () => { this.field(name).props.onChange({ target: { value } }) }) }, close: () => act(async () => ui.unmount()) }
}
const VIEWS = [['the AI models window', Body], ['the first setup', LocalSetup]]

for (const [where, View] of VIEWS) {
  test(`${where}: each state has its own sentence, and with no model looking again and another address stay in reach`, async () => {
    const said = new Map()
    for (const [state, answer] of Object.entries({ looking: new Promise(() => {}), nothing: { state: 'nothing', ...none }, empty: { state: 'found', ...none },
      key: { state: 'key', code: 'key_wanted', ...none }, refused: { state: 'refused', code: 'public', ...none }, failed: new Error('away') })) {
      const s = await screen(View, () => answer)
      const line = { looking: 'Looking for a model server', nothing: 'No model server answers', empty: 'has no model yet', key: 'answers only with its key',
        refused: 'A public address cannot be used', failed: 'could not find models at this address' }[state]
      assert.ok(s.text().includes(line), `${state}: ${s.text()}`)
      if (state !== 'looking') {
        if (state !== 'key') assert.ok(s.button('Detect'), state)
        if (View === LocalSetup) { await s.press('Another address') }
        assert.ok(s.field('local-address'), `${state}: another address`)
      }
      said.set(state, line)
      for (const [other, words] of said) if (other !== state) assert.ok(!s.text().includes(words), `${state} says ${other} as well`)
      await s.close()
    }
  })

  test(`${where}: a server that wants its key gets the one typed for it, with the lookup and with the model`, async () => {
    const s = await screen(View, (address, key) => (key === 'k-1' ? one : { state: 'key', code: key ? 'key_wrong' : 'key_wanted', ...none }))
    assert.ok(!s.calls.some(c => c[2]), 'none is sent before one is typed')
    await s.type('local-key', 'wrong'); await s.press('Use this key')
    assert.match(s.text(), /did not accept this key/)
    await s.type('local-key', 'k-1'); await s.press('Use this key')
    await s.press('qwen3:8b')
    assert.deepEqual(s.calls.slice(1), [['detect', HOME, 'wrong'], ['detect', HOME, 'k-1'], ['save', HOME, 'k-1']])
    await s.close()
  })
}

test('another address drops the key that was typed, and the stored key is offered only for the server in use', async () => {
  const s = await screen(Body, address => (address === HOME ? one : { state: 'key', code: 'key_wanted', ...none }), { saved: true, address: HOME, model: 'local:qwen3:8b', name: 'qwen3:8b' })
  await s.type('local-key', 'for-home')
  await s.type('local-address', OTHER)
  assert.equal(s.field('local-key'), undefined)
  await s.type('local-address', HOME)
  assert.equal(s.field('local-key').props.value, '')
  assert.ok(!JSON.stringify(s.calls).includes('for-home'))
  await s.close()
})

test('a server that lists its models to everybody and answers nobody without its key: the test says so and asks for it there', async () => {
  for (const [, View] of VIEWS) {
    const s = await screen(View, () => one, { locked: true })
    await s.press('qwen3:8b')
    assert.match(s.text(), /answers only with its key/)
    await s.type('local-key', 'k-2'); await s.press('Use this key')
    assert.deepEqual(s.calls.slice(1), [['save', HOME, ''], ['test'], ['key', HOME, 'k-2'], ['test']])
    assert.doesNotMatch(s.text(), /answers only with its key/)
    await s.close()
  }
})

test('the other models on this computer and the chats that still use another model are two sentences', async () => {
  const s = await screen(Body, () => ({ ...one, other: [{ id: 'local:x', name: 'x', license_checked: false }], count: 2 }),
    { saved: true, address: HOME, model: 'local:qwen3:8b', name: 'qwen3:8b', chat_on: true, others: true })
  assert.match(s.text(), /Other models on this computer/)
  assert.equal(s.text().split('Some earlier chats or jobs still use another model.').length, 2)
  await s.close()
  const setup = await screen(LocalSetup, () => ({ ...one, other: [{ id: 'local:x', name: 'x', license_checked: false }], count: 2 }))
  assert.match(setup.text(), /Other models on this computer/)
  assert.doesNotMatch(setup.text(), /Some earlier chats/)
  await setup.close()
})

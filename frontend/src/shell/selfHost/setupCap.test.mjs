// The key screen tells the month's limit this installation starts with, as the server holds it, before a key is saved.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import React from 'react'
import { act, create } from 'react-test-renderer'

const require = createRequire(import.meta.url)
const en = JSON.parse(readFileSync(new URL('../i18n/locales/en.json', import.meta.url), 'utf8'))
globalThis.translate = (k, o = {}) => String(en[k] ?? k).replace(/{{(\w+)}}/g, (_, n) => o[n] ?? '')
const FAKED = /^react-i18next$|^@kalmex\/ui\/react$|WorkspaceProvider\.jsx$|ui\/(pieces|AuthScreen|ResultLine)\.jsx$|entrance\/handover\.js$|LocalSetup\.jsx$|aiState\.js$|^\.\.\/config\.js$/
const FAKES = `import { createElement } from 'react'
  const part = tag => ({ children, options, onChange, onClick }) => createElement(tag, { ...(onChange && options ? { onChange } : {}), ...(onClick ? { onClick } : {}) }, children)
  export const useTranslation = () => ({ t: globalThis.translate }), useWorkspace = () => ({}), beginHandOver = () => {},
    announceAiChange = () => {}, stateOf = () => '', config = { selfHost: true }
  export const Button = part('button'), Choice = part('select'), Field = part('input'), Loading = part('i'), Labelled = part('label'),
    AuthScreen = part('form'), ResultLine = part('p'), ResultHint = part('p'), LocalSetup = part('section'),
    QuietButton = part('button'), Picks = part('div'), Pick = part('button'), WindowFoot = ({ away, children }) => createElement('footer', null, away, children)`
const out = await build({
  stdin: { resolveDir: fileURLToPath(new URL('../../..', import.meta.url)), loader: 'js', contents:
    "export { KeyScreen } from './src/shell/selfHost/Setup.jsx'" },
  bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', external: ['react', 'react/jsx-runtime'], logLevel: 'silent',
  define: { 'import.meta.env': '{}' },
  plugins: [{ name: 'fakes', setup(b) {
    b.onResolve({ filter: FAKED }, a => ({ path: a.path, namespace: 'fake' }))
    b.onLoad({ filter: /.*/, namespace: 'fake' }, () => ({ loader: 'js', contents: FAKES, resolveDir: fileURLToPath(new URL('../../..', import.meta.url)) }))
  } }],
})
const mod = { exports: {} }
new Function('module', 'exports', 'require', out.outputFiles[0].text)(mod, mod.exports, n => require(n))
const { KeyScreen } = mod.exports
const textOf = n => (typeof n === 'string' ? n : (n?.children || []).map(textOf).join(' '))

async function screen(usage, provider = 'Anthropic') {
  let ui
  await act(async () => { ui = create(React.createElement(KeyScreen, { models: { usage }, client: {}, onDone() {} })) })
  // the first page asks whose AI; its row leads to the key
  await act(async () => { ui.root.findAllByType('button').find(b => textOf({ children: b.children.map(c => (typeof c === 'string' ? c : '')) }).includes(provider)).props.onClick() })
  return ui
}

test('the limit stands under the key field, as the server holds it', async () => {
  for (const cap of [150, 40]) {
    const text = textOf((await screen(async () => ({ cap_usd: cap, cost_currency: 'USD' }))).toJSON())
    assert.match(text, new RegExp(`bills you for what Kalmex uses\\. +Kalmex stops at \\$${cap}(\\.00)? a month\\. Change it in Usage and spending\\.`))
  }
})

test('a limit that could not be read is not told, and the key can still be saved', async () => {
  const text = textOf((await screen(async () => { throw new Error('away') })).toJSON())
  assert.match(text, /bills you for what Kalmex uses\./)
  assert.doesNotMatch(text, /stops at/)
  assert.match(text, /Save key/)
})

test('a model on this computer costs nothing, so no limit is told there', async () => {
  const ui = await screen(async () => ({ cap_usd: 150, cost_currency: 'USD' }), 'on this computer')
  assert.doesNotMatch(textOf(ui.toJSON()), /stops at/)
})

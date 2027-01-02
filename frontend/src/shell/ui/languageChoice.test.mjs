// The language shows where a person looks for it: English with the globe, aria-disabled (focusable, never opens). The
// app's own controls name the note that more languages are coming; the business settings show just the language.
// The real pieces.jsx is bundled with the kit's real Choice and FormRow; only i18next and react-dom's portal are stand-ins.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import vm from 'node:vm'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import React from 'react'
import { act, create } from 'react-test-renderer'
import { ICON_BODY } from '@kalmex/ui'

const require = createRequire(import.meta.url)
const root = fileURLToPath(new URL('../../..', import.meta.url))
const locales = fileURLToPath(new URL('../i18n/locales/', import.meta.url))
const en = JSON.parse(readFileSync(locales + 'en.json', 'utf8'))

async function load() {
  const out = await build({
    stdin: { resolveDir: root, loader: 'js', contents: "export { LanguageButton, LanguageChoice, LanguageSwitch } from './src/shell/ui/pieces.jsx'" },
    bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', loader: { '.json': 'json', '.css': 'empty' },
    external: ['react', 'react/jsx-runtime', 'react-router-dom'],
    plugins: [{ name: 'stand-ins', setup(b) {
      b.onResolve({ filter: /^(react-dom|react-i18next)$/ }, (a) => ({ path: a.path, namespace: 'fake' }))
      b.onLoad({ filter: /.*/, namespace: 'fake' }, (a) => ({ contents: a.path === 'react-dom'
        ? 'export const createPortal = (node) => node'
        : 'export const useTranslation = () => globalThis.i18nFake; export const initReactI18next = { type: "3rdParty", init() {} }' }))
    } }]
  })
  const t = (k, v = {}) => String(en[k] ?? k).replace(/\{\{(\w+)\}\}/g, (_, n) => v[n])
  const mod = { exports: {} }
  vm.runInNewContext(out.outputFiles[0].text, { module: mod, exports: mod.exports, require, document: { body: {} },
    i18nFake: { t }, console,
    requestAnimationFrame: (fn) => setTimeout(fn, 0), cancelAnimationFrame: clearTimeout })
  return mod.exports
}

const all = (ui, pred) => ui.root.findAll((n) => typeof n.type === 'string' && pred(n))
const choiceButton = (ui) => all(ui, (n) => n.type === 'button' && /k-choice__btn/.test(n.props.className || ''))[0]
const text = (node) => (typeof node === 'string' ? node : (node.children || []).map(text).join(''))

test('the language of the app shows, disabled, with the globe and the note', async () => {
  const { LanguageSwitch } = await load()
  let ui
  await act(async () => { ui = create(React.createElement(LanguageSwitch, {})) })
  const btn = choiceButton(ui)
  assert.ok(btn, 'the control is on screen')
  assert.equal(btn.props['aria-disabled'], 'true')
  assert.equal(btn.props.disabled, undefined, 'not the native disabled: it stays focusable')
  assert.equal(btn.props['aria-haspopup'], undefined)
  assert.equal(btn.props['aria-label'], 'Language: English')
  assert.match(text(btn), /English/)
  const icons = all(ui, (n) => n.props.className === 'k-choice__icon')
  assert.equal(icons.length, 1)
  assert.equal(icons[0].props['aria-hidden'], 'true')
  assert.equal(icons[0].findByType('svg').props.dangerouslySetInnerHTML.__html, ICON_BODY.globe, 'the kit globe icon')
  const note = all(ui, (n) => n.props.className === 'k-formrow__note')[0]
  assert.equal(text(note), 'More languages coming soon.')
  assert.ok(note.props.id && btn.props['aria-describedby'] === note.props.id, 'the control names the note for screen readers')
  assert.equal(all(ui, (n) => n.props.className === 'k-formrow__label').map(text).join(), 'Language')
  // a click opens nothing and changes nothing
  await act(async () => { btn.props.onClick() })
  assert.equal(all(ui, (n) => n.props['data-k-pop'] !== undefined).length, 0)
  assert.equal(choiceButton(ui).props['aria-expanded'], undefined)
})

test('the language of the business is named without the note', async () => {
  const { LanguageChoice } = await load()
  let ui
  await act(async () => {
    ui = create(React.createElement(LanguageChoice, { label: en['ws.settings.language'], 'data-choice': 'language' }))
  })
  const row = all(ui, (n) => n.props.className === 'k-formrow')[0]
  assert.equal(row.props['data-choice'], 'language')
  assert.equal(all(ui, (n) => n.props.className === 'k-formrow__note').length, 0)
  assert.equal(choiceButton(ui).props['aria-describedby'], undefined)
  const btn = choiceButton(ui)
  assert.equal(btn.props['aria-disabled'], 'true')
  assert.equal(btn.props['aria-label'], `${en['ws.settings.language']}: English`)
})

const button = (ui) => all(ui, (n) => n.type === 'button' && n.props['data-language-button'] !== undefined)[0]

test('the corner button: globe and EN, disabled, a visible note when pressed or focused', async () => {
  const { LanguageButton } = await load()
  let ui
  await act(async () => { ui = create(React.createElement(LanguageButton, {})) })
  const b = button(ui)
  assert.equal(b.props['aria-disabled'], 'true')
  assert.equal(b.props.disabled, undefined, 'focusable')
  assert.equal(b.props['aria-haspopup'], undefined)
  assert.equal(b.props['aria-label'], 'Language: English. More languages coming soon.')
  assert.match(text(b), /EN/)
  assert.equal(all(ui, (n) => n.type === 'svg' && n.props.dangerouslySetInnerHTML && n.props.dangerouslySetInnerHTML.__html === ICON_BODY.globe).length, 1)
  assert.equal(all(ui, (n) => n.props['data-language-note'] !== undefined).length, 0, 'no note before a press')
  await act(async () => { b.props.onClick({}) })
  const note = all(ui, (n) => n.props['data-language-note'] !== undefined)
  assert.equal(note.length, 1)
  assert.equal(text(note[0]), 'More languages coming soon.')
  await act(async () => { button(ui).props.onBlur() })
  assert.equal(all(ui, (n) => n.props['data-language-note'] !== undefined).length, 0)
  await act(async () => { button(ui).props.onFocus() })
  assert.equal(all(ui, (n) => n.props['data-language-note'] !== undefined).length, 1, 'keyboard focus shows it too')
})

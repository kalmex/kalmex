// Every language choice shows, even with one language (the owner wants to see where the language is chosen):
// with one enabled language it is the current language with the globe, aria-disabled (focusable, never
// opens). The app switch names the availability note. Business settings show just the value.
// With two or more it works as before: a test registry turns Hebrew on and the same code offers both.
// The real pieces.jsx is bundled with the kit's real Choice and FormRow; only the registry, i18next and
// react-dom's portal are stand-ins.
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
const he = JSON.parse(readFileSync(locales + 'he.json', 'utf8'))
const realRegistry = readFileSync(fileURLToPath(new URL('../i18n/registry.js', import.meta.url)), 'utf8')

async function load({ hebrewOn }) {
  // the real registry with only Hebrew's flag changed
  const registry = realRegistry.replace("dir: 'rtl', enabled: false", `dir: 'rtl', enabled: ${hebrewOn}`)
  assert.match(registry, new RegExp(`code: 'he', native: 'עברית', dir: 'rtl', enabled: ${hebrewOn}`))
  const out = await build({
    stdin: { resolveDir: root, loader: 'js', contents: "export { LanguageButton, LanguageChoice, LanguageSwitch } from './src/shell/ui/pieces.jsx'" },
    bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic', loader: { '.json': 'json', '.css': 'empty' },
    external: ['react', 'react/jsx-runtime', 'react-router-dom'],
    plugins: [{ name: 'stand-ins', setup(b) {
      b.onResolve({ filter: /^(react-dom|react-i18next)$/ }, (a) => ({ path: a.path, namespace: 'fake' }))
      b.onLoad({ filter: /.*/, namespace: 'fake' }, (a) => ({ contents: a.path === 'react-dom'
        ? 'export const createPortal = (node) => node'
        : 'export const useTranslation = () => globalThis.i18nFake; export const initReactI18next = { type: "3rdParty", init() {} }' }))
      b.onLoad({ filter: /[\\/]i18n[\\/]registry\.js$/ }, () => ({ contents: registry, loader: 'js', resolveDir: locales + '..' }))
    } }]
  })
  const changed = []
  const i18n = { language: 'en', changeLanguage(c) { changed.push(c); i18n.language = c } }
  const t = (k, v = {}) => String(en[k] ?? k).replace(/\{\{(\w+)\}\}/g, (_, n) => v[n])
  const store = new Map()
  const localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) }
  const mod = { exports: {} }
  vm.runInNewContext(out.outputFiles[0].text, { module: mod, exports: mod.exports, require, document: { body: {} }, localStorage,
    i18nFake: { t, i18n }, URLSearchParams, console,
    requestAnimationFrame: (fn) => setTimeout(fn, 0), cancelAnimationFrame: clearTimeout })
  return { ...mod.exports, changed, store, i18n }
}

const all = (ui, pred) => ui.root.findAll((n) => typeof n.type === 'string' && pred(n))
const choiceButton = (ui) => all(ui, (n) => n.type === 'button' && /k-choice__btn/.test(n.props.className || ''))[0]
const text = (node) => (typeof node === 'string' ? node : (node.children || []).map(text).join(''))

test('the translations hold the new note in English and Hebrew', () => {
  assert.equal(en['app.languageSoon'], 'More languages coming soon.')
  assert.match(he['app.languageSoon'], /[֐-׿]/)
  assert.equal(he['app.languageNow'], en['app.languageNow'])
})

test('one enabled language: the app language shows, disabled, with the globe and the note', async () => {
  const { LanguageSwitch, changed } = await load({ hebrewOn: false })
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
  assert.deepEqual(changed, [])
})

test('one enabled language: the business language is named and read only without a promotional note', async () => {
  const { LanguageChoice } = await load({ hebrewOn: false })
  let ui, got = null
  await act(async () => {
    ui = create(React.createElement(LanguageChoice, { label: en['ws.settings.language'], showSoon: false, value: 'en',
      onChange: (v) => { got = v }, 'data-choice': 'language' }))
  })
  const row = all(ui, (n) => n.props.className === 'k-formrow')[0]
  assert.equal(row.props['data-choice'], 'language')
  assert.equal(all(ui, (n) => n.props.className === 'k-formrow__note').length, 0)
  assert.equal(choiceButton(ui).props['aria-describedby'], undefined)
  const btn = choiceButton(ui)
  assert.equal(btn.props['aria-disabled'], 'true')
  assert.equal(btn.props['aria-label'], `${en['ws.settings.language']}: English`)
  await act(async () => { btn.props.onClick() })
  assert.equal(got, null)
})

test('two enabled languages (Hebrew on in a test registry): the choice opens, lists both and switches', async () => {
  const { LanguageSwitch, changed, store, i18n } = await load({ hebrewOn: true })
  const saved = []
  let ui
  await act(async () => { ui = create(React.createElement(LanguageSwitch, { save: async (c) => { saved.push(c) } })) })
  const btn = choiceButton(ui)
  assert.equal(btn.props['aria-disabled'], undefined)
  assert.equal(btn.props['aria-haspopup'], 'dialog')
  assert.equal(btn.props['aria-label'], 'Language')
  assert.equal(all(ui, (n) => n.props.className === 'k-formrow__note').length, 0, 'no coming-soon note')
  await act(async () => { btn.props.onClick() })
  assert.equal(choiceButton(ui).props['aria-expanded'], 'true')
  const rows = all(ui, (n) => n.type === 'button' && n.props['data-row'] !== undefined)
  assert.deepEqual(rows.map((r) => r.props['data-row']), ['en', 'he'])
  assert.deepEqual(rows.map(text), ['English', 'עברית'])
  await act(async () => { rows[1].props.onClick({}) })
  assert.deepEqual(changed, ['he'])
  assert.equal(i18n.language, 'he')
  assert.equal(store.get('kalmex.lang'), 'he')
  assert.deepEqual(saved, ['he'])
})

test('two enabled languages: the business language row offers both and reports the pick', async () => {
  const { LanguageChoice } = await load({ hebrewOn: true })
  let ui, got = null
  await act(async () => {
    ui = create(React.createElement(LanguageChoice, { label: en['ws.settings.language'], showSoon: false, value: 'en', onChange: (v) => { got = v } }))
  })
  assert.equal(all(ui, (n) => n.props.className === 'k-formrow__note').length, 0)
  await act(async () => { choiceButton(ui).props.onClick() })
  const rows = all(ui, (n) => n.type === 'button' && n.props['data-row'] !== undefined)
  await act(async () => { rows.find((r) => r.props['data-row'] === 'he').props.onClick({}) })
  assert.equal(got, 'he')
})

test('a person who may not change the business settings gets the read-only choice when two are enabled', async () => {
  const { LanguageChoice } = await load({ hebrewOn: true })
  let ui
  await act(async () => { ui = create(React.createElement(LanguageChoice, { label: 'L', value: 'he', disabled: true, onChange() {} })) })
  assert.equal(choiceButton(ui).props.disabled, true)
  assert.match(text(choiceButton(ui)), /עברית/)
})

const button = (ui) => all(ui, (n) => n.type === 'button' && n.props['data-language-button'] !== undefined)[0]

test('the HUD corner button with one language: globe and EN, disabled, a visible note when pressed or focused', async () => {
  const { LanguageButton, changed } = await load({ hebrewOn: false })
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
  assert.deepEqual(changed, [])
})

test('the HUD corner button with two languages: a menu of both that switches', async () => {
  const { LanguageButton, changed, store } = await load({ hebrewOn: true })
  const saved = []
  let ui
  await act(async () => { ui = create(React.createElement(LanguageButton, { save: async (c) => { saved.push(c) } })) })
  const b = button(ui)
  assert.equal(b.props['aria-disabled'], undefined)
  assert.equal(b.props['aria-haspopup'], 'menu')
  await act(async () => { b.props.onClick({}) })
  const rows = all(ui, (n) => n.type === 'button' && n.props['data-row'] !== undefined)
  assert.deepEqual(rows.map((r) => r.props['data-row']), ['en', 'he'])
  await act(async () => { rows[1].props.onClick({}) })
  assert.deepEqual(changed, ['he'])
  assert.equal(store.get('kalmex.lang'), 'he')
  assert.deepEqual(saved, ['he'])
})

// The version check in the web app, rendered for real: the please-update screen (interface kit parts only), the
// version gate in front of the app, and the active workspace flag hook.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import vm from 'node:vm'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { act, create } from 'react-test-renderer'

const require = createRequire(import.meta.url)
const here = fileURLToPath(new URL('.', import.meta.url))
const repo = fileURLToPath(new URL('../../../../', import.meta.url))
globalThis.IS_REACT_ACT_ENVIRONMENT = true

async function bundle(contents, fakes = {}) {
  const out = await build({
    stdin: { resolveDir: here, loader: 'js', contents },
    bundle: true, write: false, format: 'cjs', platform: 'node', jsx: 'automatic',
    loader: { '.css': 'empty' },
    external: ['react', 'react/jsx-runtime', 'react-dom', 'react-dom/server'],
    plugins: [{ name: 'fakes', setup(b) {
      // a fake replaces every relative import whose last path part is one of the names ('../../lib/backend')
      const names = Object.keys(fakes)
      if (!names.length) return
      b.onResolve({ filter: /^\.\.?\/|^react-i18next$/ }, (a) => {
        const last = a.path.split('/').pop()
        return names.includes(last) ? { path: last, namespace: 'fake' } : undefined
      })
      b.onLoad({ filter: /.*/, namespace: 'fake' }, (a) => ({ contents: fakes[a.path], loader: 'jsx', resolveDir: here }))
    } }],
  })
  return out.outputFiles[0].text
}

function load(code, extra = {}) {
  const module = { exports: {} }
  const listeners = new Map()
  const document = {
    visibilityState: 'visible',
    addEventListener: (k, fn) => listeners.set(k, fn),
    removeEventListener: (k) => listeners.delete(k),
  }
  vm.runInNewContext(code, { module, exports: module.exports, require, console, setTimeout, clearTimeout, setInterval,
    clearInterval, Promise, Date, document, globalThis: {}, ...extra })
  return { mod: module.exports, listeners }
}

const WORDS = JSON.parse(readFileSync(new URL('../../shell/i18n/locales/en.json', import.meta.url), 'utf8'))
const FAKE_WORDS = `const words = ${JSON.stringify(Object.fromEntries(Object.entries(WORDS).filter(([k]) => /^(update|app)\./.test(k))))}
export const useTranslation = () => ({ t: (key, vars = {}) => words[key].replace(/{{(\\w+)}}/g, (_, name) => vars[name]) })`

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)) })
const text = (tree) => JSON.stringify(tree.toJSON())

// ------------------------------------------------------------------ the please-update screen

test('the please-update screen is built from kit parts and says exactly what to do', async () => {
  const { mod } = load(await bundle(`export { default as UpdateRequired } from './UpdateRequired.jsx'`, { 'react-i18next': FAKE_WORDS }))
  const draw = answer => renderToStaticMarkup(React.createElement(mod.UpdateRequired, { answer }))
  let html = draw({ status: 'update_required', version: '1.0.0', minimum_version: '1.2.0' })
  for (const part of ['k-page', 'k-page--screen', 'k-section', 'k k-panel', 'k-chip k-chip--needs', 'k k-btn k-btn--main', 'k-lead', 'k-note', 'k-waves']) {
    assert.ok(html.includes(part), `missing kit part ${part}`)
  }
  assert.ok(html.includes('Please update Kalmex'))
  assert.match(html, /Reload it to get the new version/)
  assert.ok(html.includes('Reload Kalmex'))
  assert.ok(html.includes('Your version: 1.0.0. Needed: 1.2.0 or newer.'))
  assert.ok(html.includes('role="status"') && html.includes('aria-live="assertive"'))
  assert.equal((html.match(/k-btn--main/g) || []).length, 1, 'one main action per screen')
  assert.ok(!/style=/.test(html), 'no inline styles')
  // what the release itself says wins
  html = draw({ version: '1.0.0', title: 'A new Kalmex', message: 'The chat was rebuilt.' })
  assert.ok(html.includes('A new Kalmex') && html.includes('The chat was rebuilt.') && !html.includes('Please update Kalmex'))
})

test('the release screens write no colors, glass, shapes or styles of their own (kit screen guard)', async () => {
  const { checkScreens } = await import(new URL('packages/kalmex-ui/scripts/check-screens.mjs', `file:///${repo.replace(/\\/g, '/')}`).href)
  const found = checkScreens([here])
  assert.deepEqual(found.map((f) => `${f.file}:${f.line} ${f.rule}`), [])
})

// ------------------------------------------------------------------ the version gate

const FAKE_UPDATE = `export default function UpdateRequired({ answer }) { return <p data-update={answer.minimum_version}>update screen</p> }`
const FAKE_BACKEND = `export const BACKEND = 'https://api.kalmex.test'`

async function gate() {
  const code = await bundle(`export { default as VersionGate } from './VersionGate.jsx'`,
    { 'UpdateRequired.jsx': FAKE_UPDATE, backend: FAKE_BACKEND })
  return load(code).mod.VersionGate
}

async function renderGate(VersionGate, check) {
  let tree
  await act(async () => {
    tree = create(React.createElement(VersionGate, { check, version: '1.0.0' },
      React.createElement('main', null, 'the app')))
  })
  await settle()
  return tree
}

test('an outdated app gets the please-update screen instead of the app', async () => {
  const VersionGate = await gate()
  const asked = []
  const tree = await renderGate(VersionGate, async (args) => {
    asked.push(args)
    return { status: 'update_required', minimum_version: '1.2.0', version: '1.0.0' }
  })
  assert.match(text(tree), /update screen/)
  assert.doesNotMatch(text(tree), /the app/)
  assert.equal(asked[0].base, 'https://api.kalmex.test')
  assert.equal(asked[0].version, '1.0.0')
  await act(async () => tree.unmount())
})

test('the app shows at once and stays when the server says ok, says nothing or fails', async () => {
  const VersionGate = await gate()
  let release
  const pending = new Promise((r) => { release = r })
  let tree
  await act(async () => {
    tree = create(React.createElement(VersionGate, { check: () => pending, version: '1' },
      React.createElement('main', null, 'the app')))
  })
  assert.match(text(tree), /the app/)          // not waiting for the server
  release({ status: 'ok' })
  await settle()
  assert.match(text(tree), /the app/)
  await act(async () => tree.unmount())
  for (const check of [async () => null, async () => ({ status: 'update_available' }), async () => { throw new Error('offline') },
    () => { throw new Error('broken') }]) {
    const t = await renderGate(VersionGate, check)
    assert.match(text(t), /the app/)
    assert.doesNotMatch(text(t), /update screen/)
    await act(async () => t.unmount())
  }
})

// ------------------------------------------------------------------ a feature behind a flag

async function flagged(answer) {
  const code = await bundle(`export { useFlag } from '../../hooks/useFlag'; export { setFlagFetcher } from '../../lib/flags'`, {
    workspace: `export const getWorkspaceId = () => 'ws-active'; export const subscribeWorkspace = () => () => {}`,
  })
  const calls = []
  const { mod } = load(code)
  mod.setFlagFetcher(async (path) => { calls.push(path); if (answer instanceof Error) throw answer; return answer })
  function FlagState({ flag }) { return mod.useFlag(flag).on ? 'on' : 'off' }
  return { FlagState, calls }
}

function show(FlagState, flag) {
  return React.createElement(FlagState, { flag })
}

test('a feature shows only where its switch is on', async () => {
  const ok = { ok: true, status: 200, json: async () => ({ flags: { new_inbox: 'on' } }) }
  const { FlagState, calls } = await flagged(ok)
  let tree
  await act(async () => {
    tree = create(React.createElement('div', null, show(FlagState, 'new_inbox'), show(FlagState, 'hidden_one')))
  })
  await settle()
  assert.deepEqual(tree.toJSON().children, ['on', 'off'])
  assert.deepEqual(calls, ['/flags'])     // two screens, one request
  await act(async () => tree.unmount())
})

test('flags are off when their state cannot be read', async () => {
  for (const answer of [new Error('offline'), { ok: false, status: 503, json: async () => ({}) }]) {
    const { FlagState } = await flagged(answer)
    let tree
    await act(async () => { tree = create(show(FlagState, 'new_inbox')) })
    await settle()
    assert.equal(tree.toJSON(), 'off')
    await act(async () => tree.unmount())
  }
})
